"""Single runtime/scheduler owner. Schema preparation is an operator step."""
import asyncio
import os
import sys

from core import db
from core.db import engine
from core.app_logging import install_database_logging
from core.runtime import RuntimeSupervisor
from core.tenant_dimensions import normalize_tenant_dimensions
from core.runtime_guards import (
    RuntimeGuardError, install_stop_signals, runtime_environment,
    supervisor_lock, watch_ownership, validate_runtime_database,
)


async def main() -> None:
    if os.getenv("ADVISOR24_LOCAL_WORKER_DIAGNOSTICS", "").strip().lower() in {"1", "true", "yes", "on"}:
        print(
            f"[LOCAL WORKER] pid={os.getpid()} parent={os.getppid()} argv={sys.argv!r}",
            flush=True,
        )
    runtime_environment()
    ownership = supervisor_lock(engine)
    if not ownership.acquire():
        raise RuntimeGuardError("another supervisor owns this database")
    stop = asyncio.Event()
    restore_signals = None
    tasks = []
    try:
        validate_runtime_database()
        if db.AUTO_SCHEMA:
            normalize_tenant_dimensions()
        restore_signals = install_stop_signals(stop)
        install_database_logging("worker")
        supervisor = RuntimeSupervisor()
        tasks = [
            asyncio.create_task(supervisor.run_forever(ownership=ownership)),
            asyncio.create_task(watch_ownership(ownership)),
            asyncio.create_task(stop.wait()),
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if restore_signals is not None:
                restore_signals()
        finally:
            ownership.release()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeGuardError as exc:
        raise SystemExit(str(exc)) from None
