"""Durable queue: CAS leases, SKIP LOCKED on PostgreSQL, fenced completions."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4
from urllib.parse import urlsplit

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from .models import Budget, Scope, Slot, SourceRate, Task, TaskEvent, WorkerState, now
from .source import codes_from, source_config
from .store import digest, encode


class QueueError(ValueError):
    def __init__(self,message,status=422):
        super().__init__(message); self.status=status


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def enqueue(store,tenant_id,bot_id,config,codes,submission_key):
    codes = codes_from(codes,store.limits.batch)
    if not isinstance(submission_key,str) or not 8<=len(submission_key)<=64 or not submission_key.isascii() or not all(c.isalnum() or c in "_-" for c in submission_key):
        raise QueueError("کلید تکرارپذیری ۸ تا ۶۴ نویسه لازم است")
    config = source_config(config)
    fingerprint = digest(config)
    try:
        with store.session() as db:
            # Budget lock serializes submissions only, never source retrieval.
            budget = db.scalar(select(Budget).where(Budget.id==1).with_for_update())
            if budget is None: raise QueueError("زیرساخت تحلیل هنوز آماده نشده است",503)
            # SQLite needs an actual write to serialize concurrent enqueue transactions.
            db.execute(update(Budget).where(Budget.id==1).values(outstanding=Budget.outstanding))
            scope = db.scalar(select(Scope).where(Scope.tenant_id==tenant_id,Scope.fingerprint==fingerprint))
            if scope is None:
                scope = Scope(id=uuid4().hex,tenant_id=tenant_id,bot_id=bot_id,source_id=config["source_id"],
                    source_version=config["source_version"],fingerprint=fingerprint,config_json=encode(config))
                db.add(scope); db.flush()
            rate_key = digest(urlsplit(config["api_base_url"]).netloc.casefold())
            if db.get(SourceRate,rate_key) is None: db.add(SourceRate(key=rate_key))
            existing = {t.code:t for t in db.scalars(select(Task).where(Task.scope_id==scope.id,Task.submission_key==submission_key)).all()}
            if existing and set(existing)!=set(codes): raise QueueError("این کلید قبلاً برای فهرست دیگری مصرف شده است",409)
            if existing: return [task_view(existing[c]) for c in codes]
            count = db.scalar(select(func.count()).select_from(Task).join(Scope).where(Scope.tenant_id==tenant_id,Task.status.in_(["pending","running","retry"])))
            if count+len(codes)>store.limits.per_tenant: raise QueueError("بودجه صف این بات/مالک پر است",429)
            reserved = db.execute(update(Budget).where(Budget.id==1,Budget.outstanding+len(codes)<=Budget.capacity).values(outstanding=Budget.outstanding+len(codes)))
            if reserved.rowcount!=1: raise QueueError("صف تحلیل پر است؛ بعداً تلاش کنید",429)
            rows=[]
            for code in codes:
                task=Task(id=uuid4().hex,scope_id=scope.id,submission_key=submission_key,code=code,status="pending",attempts=0,max_attempts=3,created_at=now(),available_at=now())
                db.add(task); rows.append(task)
            db.flush()
            return [task_view(task) for task in rows]
    except IntegrityError:
        raise QueueError("ثبت هم‌زمان درخواست؛ با همان کلید دوباره تلاش کنید",409) from None


def task_view(task):
    return {"id":task.id,"code":task.code,"status":task.status,"attempts":task.attempts,"error_code":task.error_code,
            "result":json.loads(task.result_json) if task.result_json else None,
            "created_at":utc(task.created_at).isoformat(),"duration_ms":task.duration_ms,"queue_lag_ms":task.queue_lag_ms}


def claim(store,worker_id):
    current=now(); token=uuid4().hex
    with store.session() as db:
        slot=db.scalar(select(Slot).where(Slot.id<=store.limits.slots,Slot.task_id.is_(None)).order_by(Slot.id).with_for_update(skip_locked=True).limit(1))
        if slot is None: return None
        expires=current+timedelta(seconds=store.limits.lease_seconds)
        locked=db.execute(update(Slot).where(Slot.id==slot.id,Slot.task_id.is_(None)).values(token=token,expires_at=expires))
        if locked.rowcount!=1: return None
        task=db.scalar(select(Task).where(Task.status.in_(["pending","retry"]),Task.available_at<=current).order_by(Task.available_at,Task.id).with_for_update(skip_locked=True).limit(1))
        if task is None:
            slot.token=None; slot.expires_at=None
            return None
        changed=db.execute(update(Task).where(Task.id==task.id,Task.status.in_(["pending","retry"])).values(
            status="running",attempts=Task.attempts+1,lease_token=token,lease_until=expires,started_at=current,
            queue_lag_ms=max(0,int((current-utc(task.created_at)).total_seconds()*1000))).execution_options(synchronize_session=False))
        if changed.rowcount!=1:
            db.execute(update(Slot).where(Slot.id==slot.id,Slot.token==token).values(token=None,expires_at=None)); return None
        db.execute(update(Slot).where(Slot.id==slot.id,Slot.token==token).values(task_id=task.id))
        scope=db.get(Scope,task.scope_id)
        return {"id":task.id,"scope_id":scope.id,"tenant_id":scope.tenant_id,"bot_id":scope.bot_id,"code":task.code,
                "source_fingerprint":scope.fingerprint,"config":json.loads(scope.config_json),"token":token,
                "attempt":task.attempts+1,"worker_id":worker_id}


def rate_wait(store,job):
    current=now(); key=digest(urlsplit(job["config"]["api_base_url"]).netloc.casefold())
    with store.session() as db:
        reserved=db.execute(update(SourceRate).where(SourceRate.key==key,SourceRate.next_at<=current).values(next_at=current+timedelta(seconds=store.limits.request_interval)))
        if reserved.rowcount==1: return 0
        row=db.get(SourceRate,key)
        return max(.01,(utc(row.next_at)-current).total_seconds()) if row else 1


def _release(db,task,*,terminal):
    db.execute(update(Slot).where(Slot.task_id==task.id,Slot.token==task.lease_token).values(task_id=None,token=None,expires_at=None))
    if terminal: db.execute(update(Budget).where(Budget.id==1,Budget.outstanding>0).values(outstanding=Budget.outstanding-1))
    task.lease_token=None; task.lease_until=None


def owned(db,job):
    task=db.scalar(select(Task).where(Task.id==job["id"],Task.status=="running",Task.lease_token==job["token"],Task.lease_until>now()).with_for_update())
    if task is None: raise QueueError("اجاره اجرای کار منقضی شده است",409)
    # CAS write fences SQLite too before any snapshot mutations.
    result=db.execute(update(Task).where(Task.id==task.id,Task.lease_token==job["token"],Task.status=="running",Task.lease_until>now()).values(status="running").execution_options(synchronize_session=False))
    if result.rowcount!=1: raise QueueError("اجاره کار تغییر کرده است",409)
    return task


def fail(store,job,code,*,retryable=True,retry_after=0):
    with store.session() as db:
        task=owned(db,job)
        terminal=not retryable or task.attempts>=task.max_attempts
        task.status="failed" if terminal else "retry"
        task.error_code=code[:40]; task.finished_at=now()
        task.duration_ms=max(0,int((now()-utc(task.started_at)).total_seconds()*1000))
        db.add(TaskEvent(task_id=task.id,attempt=task.attempts,code=code[:40],duration_ms=task.duration_ms))
        delay=max(min(2**task.attempts,60),min(max(retry_after,0),3600))
        task.available_at=now()+timedelta(seconds=delay)
        if code=="rate_limited":
            key=digest(urlsplit(job["config"]["api_base_url"]).netloc.casefold())
            db.execute(update(SourceRate).where(SourceRate.key==key,SourceRate.next_at<task.available_at).values(next_at=task.available_at))
        _release(db,task,terminal=terminal)


def defer(store,job,seconds):
    with store.session() as db:
        task=owned(db,job)
        task.status="retry"; task.available_at=now()+timedelta(seconds=min(max(seconds,.01),3600))
        task.attempts-=1  # No API call was made; throttling is not an attempt.
        _release(db,task,terminal=False)


def recover(store,limit=20):
    recovered=0
    with store.session() as db:
        rows=db.scalars(select(Task).where(Task.status=="running",Task.lease_until<=now()).order_by(Task.lease_until).with_for_update(skip_locked=True).limit(min(limit,100))).all()
        for task in rows:
            result=db.execute(update(Task).where(Task.id==task.id,Task.status=="running",Task.lease_token==task.lease_token,Task.lease_until<=now()).values(error_code="worker_crash").execution_options(synchronize_session=False))
            if result.rowcount!=1: continue
            terminal=task.attempts>=task.max_attempts
            task.status="failed" if terminal else "retry"; task.error_code="worker_crash"
            task.available_at=now()+timedelta(seconds=min(2**task.attempts,60)); task.finished_at=now()
            db.add(TaskEvent(task_id=task.id,attempt=task.attempts,code="worker_crash"))
            _release(db,task,terminal=terminal); recovered+=1
    return recovered


def heartbeat(store,worker_id,state,active):
    with store.session() as db:
        worker=db.get(WorkerState,worker_id)
        if worker is None: db.add(WorkerState(id=worker_id,state=state,active_tasks=active))
        else: worker.heartbeat_at=now(); worker.state=state; worker.active_tasks=active


def prune_tasks(store,days=30,limit=100):
    """Bounded operational retention; NEVER deletes historical evidence/datasets."""
    if not 1<=days<=3650 or not 1<=limit<=500: raise ValueError("محدوده نگهداری نامعتبر است")
    with store.session() as db:
        ids=db.scalars(select(Task.id).where(Task.status.in_(["succeeded","failed"]),Task.finished_at<now()-timedelta(days=days)).order_by(Task.finished_at).limit(limit)).all()
        if ids: db.execute(delete(Task).where(Task.id.in_(ids)))
        return len(ids)
