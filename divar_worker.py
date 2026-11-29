"""Independent Divar collector worker entrypoint (systemd-friendly).

Modes:
  --once     run a single claim/process cycle and exit
  --loop     run continuously until SIGTERM/SIGINT (default)
  --status   print a JSON status snapshot and exit

Importing this module never starts the worker. Live fetching stays disabled
unless DIVAR_COLLECTOR_ENABLED and DIVAR_COLLECTOR_LIVE_FETCH are both set.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))


def _store():
    from divar_collector.store import Store, Limits
    from core.settings import DATABASE_URL
    limits = Limits(
        slots=1,
        request_interval=float(os.getenv("DIVAR_COLLECTOR_REQUEST_INTERVAL", "2")),
        max_pages_per_job=int(os.getenv("DIVAR_COLLECTOR_MAX_PAGES", "30")),
        max_posts_per_job=int(os.getenv("DIVAR_COLLECTOR_MAX_POSTS", "500")),
    )
    return Store(os.getenv("DIVAR_COLLECTOR_DATABASE_URL", DATABASE_URL), limits)


def _worker(store):
    from divar_collector.worker import Worker, RunLimits
    limits = RunLimits(
        max_pages=store.limits.max_pages_per_job,
        max_posts=store.limits.max_posts_per_job,
        max_runtime_seconds=float(os.getenv("DIVAR_COLLECTOR_MAX_RUNTIME", "600")),
    )
    return Worker(store, limits=limits)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="خزنده عمومی دیوار")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="یک چرخه و خروج")
    mode.add_argument("--loop", action="store_true", help="اجرای پیوسته (پیش‌فرض)")
    mode.add_argument("--status", action="store_true", help="نمایش وضعیت")
    args = parser.parse_args(argv)

    store = _store()
    try:
        if args.status:
            from divar_collector import queue, monitor
            print(json.dumps({"health": queue.health(store),
                              "workers_online": monitor.worker_online(store)},
                             ensure_ascii=False))
            return 0
        worker = _worker(store)
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: worker.stop.set())
        if args.once:
            worker.once()
        else:
            worker.run()
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())