"""Independent bot runtime worker. Web only queues commands in the database."""
import asyncio
import ctypes
import os
from pathlib import Path

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:
    import fcntl

from core.db import init_db
from core.app_logging import install_database_logging
from core.runtime import RuntimeSupervisor
from core.tenant_dimensions import normalize_tenant_dimensions


def _acquire_worker_lock() -> object | None:
    """Allow only one local worker process to consume runtime commands."""
    if os.name == "nt":
        mutex = _kernel32.CreateMutexW(None, False, "Global\\MelketabrizPlatformWorker")
        if not mutex:
            return None
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            _kernel32.CloseHandle(mutex)
            return None
        return mutex

    lock_path = Path(__file__).resolve().parent / "runtime.worker.lock"
    handle = lock_path.open("a+")
    handle.seek(0)
    if handle.tell() == 0:
        handle.write("0")
        handle.flush()
    handle.seek(0)
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        handle.close()
        return None
    return handle


def _release_worker_lock(handle: object) -> None:
    try:
        if os.name == "nt":
            _kernel32.ReleaseMutex(handle)
            _kernel32.CloseHandle(handle)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


async def main() -> None:
    lock_handle = _acquire_worker_lock()
    if lock_handle is None:
        return
    init_db()
    install_database_logging()
    normalize_tenant_dimensions()
    try:
        await RuntimeSupervisor().run_forever()
    finally:
        _release_worker_lock(lock_handle)


if __name__ == "__main__":
    asyncio.run(main())
