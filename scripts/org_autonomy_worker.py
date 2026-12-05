"""Opt-in executive schedule worker. No publishing, messaging or visit assignment."""
import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from apps.web.org_autonomy import supervise
from core.db import session_scope
from core.org_metricool_reader import MetricoolReader
from core.org_schedule import Schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schedule", type=Path)
    args = parser.parse_args()
    if os.getenv("ADVISOR24_ORG_AUTONOMY_ENABLED") != "1" or os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
        parser.error("Executive scheduling and the organization core must be explicitly enabled")
    try:
        schedule = Schedule.model_validate_json(args.schedule.read_bytes())
        reader = MetricoolReader.configured()
    except (OSError, ValueError):
        parser.error("Invalid scheduler or Metricool configuration")
    if schedule.daily_at is None and schedule.weekly_at is None:
        parser.error("Configure at least one schedule slot")
    logging.basicConfig(level=logging.INFO)

    async def run():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def request_stop(_signum, _frame):
            loop.call_soon_threadsafe(stop.set)

        handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            await supervise(schedule, session_scope, reader=reader, stop=stop)
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
    asyncio.run(run())


if __name__ == "__main__":
    main()
