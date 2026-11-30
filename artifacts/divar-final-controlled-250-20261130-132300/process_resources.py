"""Windows process-tree working set/private bytes and CPU, without dependencies."""
import ctypes as c
from ctypes import wintypes as w
import os
import time


class Entry(c.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', c.c_size_t),
        ('module', w.DWORD), ('threads', w.DWORD), ('parent', w.DWORD), ('priority', w.LONG),
        ('flags', w.DWORD), ('exe', w.WCHAR * 260)]


class Counters(c.Structure):
    _fields_ = [('cb', w.DWORD), ('faults', w.DWORD)] + [(name, c.c_size_t) for name in
        ('peak_working', 'working', 'peak_paged', 'paged', 'peak_nonpaged', 'nonpaged',
         'pagefile', 'peak_pagefile', 'private')]


class ProcessTreeSampler:
    def __init__(self, root=None):
        self.root = root or os.getpid()
        self.handles = {}
        self.previous = None
        self.names = {}
        self.previous_groups = {}
        self.kernel = c.WinDLL('kernel32', use_last_error=True)
        self.psapi = c.WinDLL('psapi', use_last_error=True)
        self.kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        self.kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
        self.kernel.Process32FirstW.argtypes = [w.HANDLE, c.POINTER(Entry)]
        self.kernel.Process32NextW.argtypes = [w.HANDLE, c.POINTER(Entry)]
        self.kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.kernel.OpenProcess.restype = w.HANDLE
        self.kernel.CloseHandle.argtypes = [w.HANDLE]
        self.kernel.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
        self.kernel.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
        self.psapi.GetProcessMemoryInfo.argtypes = [w.HANDLE, c.POINTER(Counters), w.DWORD]

    def _tree(self):
        snap = self.kernel.CreateToolhelp32Snapshot(2, 0)
        if snap == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        entries = []
        try:
            entry = Entry()
            entry.size = c.sizeof(entry)
            more = self.kernel.Process32FirstW(snap, c.byref(entry))
            while more:
                entries.append((entry.pid, entry.parent))
                self.names[entry.pid] = entry.exe
                more = self.kernel.Process32NextW(snap, c.byref(entry))
        finally:
            self.kernel.CloseHandle(snap)
        owned = {self.root} | set(self.handles)
        while True:
            expanded = owned | {pid for pid, parent in entries if parent in owned}
            if expanded == owned:
                return owned
            owned = expanded

    def sample(self):
        for pid in self._tree():
            if pid not in self.handles:
                handle = self.kernel.OpenProcess(0x1010, False, pid)
                if handle:
                    self.handles[pid] = handle
        groups = {name: dict(cpu_seconds_cumulative=0, working_set_sum_mib=0, private_bytes_sum_mib=0, live_process_count=0) for name in ('main', 'browser', 'driver')}
        cpu = 0
        working = private = live = 0
        failed_memory = []
        for pid, handle in self.handles.items():
            group_name = 'main' if pid == self.root else ('browser' if any(s in self.names.get(pid, '').lower() for s in ('chrome', 'msedge')) else 'driver')
            group = groups[group_name]
            times = [w.FILETIME() for _ in range(4)]
            if self.kernel.GetProcessTimes(handle, *(c.byref(t) for t in times)):
                process_cpu = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
                cpu += process_cpu
                group['cpu_seconds_cumulative'] += process_cpu
            code = w.DWORD()
            if self.kernel.GetExitCodeProcess(handle, c.byref(code)) and code.value == 259:
                live += 1
                group['live_process_count'] += 1
                mem = Counters()
                mem.cb = c.sizeof(mem)
                if self.psapi.GetProcessMemoryInfo(handle, c.byref(mem), mem.cb):
                    working += mem.working
                    private += mem.private
                    group['working_set_sum_mib'] += mem.working / 1048576
                    group['private_bytes_sum_mib'] += mem.private / 1048576
                else:
                    failed_memory.append(pid)
        stamp = time.perf_counter()
        percent = None if self.previous is None else max(0, (cpu - self.previous[1]) / (stamp - self.previous[0]) * 100)
        for name, group in groups.items():
            old = self.previous_groups.get(name)
            pct = None if old is None else max(0, (group['cpu_seconds_cumulative']-old[1])/(stamp-old[0])*100)
            group['cpu_percent_machine_capacity'] = None if pct is None else pct/(os.cpu_count() or 1)
            self.previous_groups[name] = (stamp, group['cpu_seconds_cumulative'])
        self.previous = (stamp, cpu)
        return {'groups': groups, 'monotonic': stamp, 'cpu_seconds_cumulative': cpu,
            'cpu_percent_one_core': percent,
            'cpu_percent_machine_capacity': None if percent is None else percent / (os.cpu_count() or 1),
            'working_set_sum_mib': working / 1048576, 'private_bytes_sum_mib': private / 1048576,
            'live_process_count': live, 'tracked_process_count': len(self.handles), 'memory_read_failed_pids': failed_memory}

    def close(self):
        for handle in self.handles.values():
            self.kernel.CloseHandle(handle)
        self.handles.clear()
