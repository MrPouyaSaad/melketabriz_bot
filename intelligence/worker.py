"""One independent supervisor + one killable child per task, globally bounded."""
from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import json
import multiprocessing
import os
from pathlib import Path
import signal
import threading
import time
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from . import queue
from .ingestion import complete
from .source import MelketabrizAdapter, Observation, SourceError, normalize
from .store import encode


def child_entry(connection,code,config,fixture=None,maximum=524288):
    """Child owns all retrieval/normalization memory; it never opens a DB session."""
    try:
        if fixture is not None:
            mode=fixture.get("mode")
            if mode=="crash": os._exit(19)
            if mode=="sleep": time.sleep(float(fixture.get("seconds",5)))
            if mode=="error": raise SourceError(fixture["code"],retry_after=fixture.get("retry_after",0))
            observation=Observation(status=fixture.get("status","observed"),raw=fixture.get("raw"),observed_at=datetime.now(timezone.utc).isoformat())
        else:
            observation=MelketabrizAdapter().fetch(code,config)
        data={"ok":True,"observation":{"status":observation.status,"observed_at":observation.observed_at},
              "normalized":normalize(observation.raw,config) if observation.status=="observed" else None}
        content=encode(data).encode()
        if len(content)>maximum*3: raise SourceError("payload_limit",retryable=False)
        connection.send_bytes(content)
    except SourceError as exc:
        connection.send_bytes(encode({"ok":False,"code":exc.code,"retryable":exc.retryable,"retry_after":exc.retry_after}).encode())
    except MemoryError:
        connection.send_bytes(b'{"ok":false,"code":"memory_limit","retryable":false}')
    except Exception:
        connection.send_bytes(b'{"ok":false,"code":"extractor_error","retryable":false}')
    finally:
        connection.close()


def rss_bytes(pid):
    if os.name=="nt":
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[("cb",wintypes.DWORD),("PageFaultCount",wintypes.DWORD),
                ("PeakWorkingSetSize",ctypes.c_size_t),("WorkingSetSize",ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage",ctypes.c_size_t),("QuotaPagedPoolUsage",ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage",ctypes.c_size_t),("QuotaNonPagedPoolUsage",ctypes.c_size_t),
                ("PagefileUsage",ctypes.c_size_t),("PeakPagefileUsage",ctypes.c_size_t)]
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.OpenProcess.restype=wintypes.HANDLE
        handle=kernel.OpenProcess(0x0400|0x0010,False,pid)
        if not handle: return 0
        try:
            value=Counters(); value.cb=ctypes.sizeof(value)
            psapi=ctypes.WinDLL("psapi",use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
            return value.WorkingSetSize if psapi.GetProcessMemoryInfo(handle,ctypes.byref(value),value.cb) else 0
        finally:
            kernel.CloseHandle.argtypes=[wintypes.HANDLE]; kernel.CloseHandle(handle)
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"): return int(line.split()[1])*1024
    except (OSError,ValueError): pass
    return 0


def run_child(store,job,stop,fixture=None):
    context=multiprocessing.get_context("spawn")
    parent,child=context.Pipe(duplex=False)
    process=context.Process(target=child_entry,args=(child,job["code"],job["config"],fixture,store.limits.max_payload_bytes),daemon=True)
    started=time.monotonic(); process.start(); child.close(); peak=0
    try:
        while time.monotonic()-started<store.limits.deadline_seconds:
            if stop.is_set(): raise SourceError("worker_shutdown")
            peak=max(peak,rss_bytes(process.pid))
            if peak>store.limits.memory_mb*1024*1024: raise SourceError("memory_limit",retryable=False)
            if parent.poll(.05):
                try: result=json.loads(parent.recv_bytes(maxlength=store.limits.max_payload_bytes*3))
                except (EOFError,OSError,ValueError): raise SourceError("child_crash") from None
                result["peak_rss_bytes"]=peak
                return result
            if not process.is_alive(): raise SourceError("child_crash")
        raise SourceError("task_deadline")
    finally:
        if process.is_alive(): process.terminate()
        process.join(timeout=2)
        if process.is_alive(): process.kill(); process.join(timeout=1)
        parent.close(); process.close()


class Worker:
    def __init__(self,store,*,guard,fixtures=None,identifier=None):
        self.store=store; self.guard=guard; self.fixtures=fixtures
        self.id=identifier or uuid4().hex; self.stop=threading.Event()
        self.last_result=None
        self.last_prune=0

    def log(self,event,**values):
        print(encode({"component":"analytics","worker":self.id,"event":event,**values}),flush=True)

    def once(self):
        queue.recover(self.store)
        if time.monotonic()-self.last_prune>300:
            queue.prune_tasks(self.store,days=30,limit=100)
            self.last_prune=time.monotonic()
        queue.heartbeat(self.store,self.id,"idle",0)
        job=queue.claim(self.store,self.id)
        if job is None: return False
        queue.heartbeat(self.store,self.id,"running",1)
        started=time.monotonic()
        try:
            if not self.guard(job): raise SourceError("scope_access_changed",retryable=False)
            wait=queue.rate_wait(self.store,job)
            if wait:
                queue.defer(self.store,job,wait); return True
            fixture=self.fixtures.get(job["code"]) if self.fixtures is not None else None
            # A mock worker must never fall through to a live source.
            if self.fixtures is not None and fixture is None: raise SourceError("mock_missing",retryable=False)
            data=run_child(self.store,job,self.stop,fixture)
            if not data.get("ok"):
                raise SourceError(data.get("code","extractor_error"),retryable=data.get("retryable",False),retry_after=data.get("retry_after",0))
            if not self.guard(job): raise SourceError("scope_access_changed",retryable=False)
            self.last_result=complete(self.store,job,data["observation"],data.get("normalized"))
            self.log("task_succeeded",task_id=job["id"],duration_ms=int((time.monotonic()-started)*1000),peak_rss_bytes=data["peak_rss_bytes"])
        except SourceError as exc:
            queue.fail(self.store,job,exc.code,retryable=exc.retryable,retry_after=exc.retry_after)
            self.log("task_failed",task_id=job["id"],error_code=exc.code)
        except queue.QueueError as exc:
            if exc.status!=409: queue.fail(self.store,job,"snapshot_limit" if exc.status==507 else "invalid_observation",retryable=False)
            self.log("task_fenced" if exc.status==409 else "task_invalid",task_id=job["id"])
        finally:
            queue.heartbeat(self.store,self.id,"idle",0)
        return True

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    worked=self.once()
                    self.stop.wait(.1 if worked else .5)
                except SQLAlchemyError:
                    # No error text/connection strings are logged.
                    self.log("database_unavailable"); self.store.engine.dispose(); self.stop.wait(2)
        finally:
            try: queue.heartbeat(self.store,self.id,"stopped",0)
            except SQLAlchemyError: pass
