"""Dedicated AI Chat reporter worker (visit + sale requests); never falls back to central."""
from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

from ai_chat.core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.central_visit_worker import DELIVERY_TIMEOUT
from core.db import session_scope
from core.org_reporting import notify_ai_chat_sale_ready, notify_ai_chat_visit_ready


async def process_visits(crm, *, source_bot_id, sessions=session_scope, limit=10):
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"} or not source_bot_id:
        return 0
    processed = 0
    for _ in range(max(0, min(limit, 100))):
        claim = crm.claim_visit_report(reporter_route="ai_chat")
        if claim is None:
            break
        visit_id, lease = claim
        sent, error = False, "dedicated_reporter_unavailable"
        try:
            async with asyncio.timeout(DELIVERY_TIMEOUT):
                sent = await notify_ai_chat_visit_ready(
                    visit_id, crm=crm, source_bot_id=source_bot_id, sessions=sessions)
        except TimeoutError:
            error = "delivery_timeout"
        except Exception:
            error = "delivery_exception"
        crm.finish_visit_report(visit_id, lease, sent, error=error)
        processed += 1
    return processed


async def process_sales(crm, *, source_bot_id, sessions=session_scope, limit=10):
    """Drain the sale-file outbox for the dedicated AI Chat reporter route.

    A sale request whose customer is not registered/qualified yet keeps its
    outbox row parked (attempts at the maximum) and is skipped here; it is
    released later through ``CentralCRM.release_parked_sales``.
    """
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"} or not source_bot_id:
        return 0
    processed = 0
    for _ in range(max(0, min(limit, 100))):
        claim = crm.claim_sale_report(reporter_route="ai_chat")
        if claim is None:
            break
        sale_id, lease = claim
        sent, error = False, "dedicated_reporter_unavailable"
        try:
            async with asyncio.timeout(DELIVERY_TIMEOUT):
                sent = await notify_ai_chat_sale_ready(
                    sale_id, crm=crm, source_bot_id=source_bot_id, sessions=sessions)
        except TimeoutError:
            error = "delivery_timeout"
        except Exception:
            error = "delivery_exception"
        crm.finish_sale_report(sale_id, lease, sent, error=error)
        processed += 1
    return processed


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, nargs="?", default=Path(os.getenv(
        "AI_CHAT_DB_PATH", str(Path(__file__).resolve().parents[2] / "runtime_data" / "ai_chat.sqlite3"))))
    args = parser.parse_args()
    source = os.getenv("ADVISOR24_AI_CHAT_VISIT_SOURCE_BOT_ID", "").strip()
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"} or not source:
        parser.error("AI Chat Reporter and authorized source must be explicitly configured")
    if not args.database.is_file():
        parser.error("Use an existing AI Chat database")
    crm = CentralCRM(ChatStore(args.database))
    asyncio.run(run(crm, source_bot_id=source))


async def supervise(crm, *, source_bot_id, stopping, poll_seconds=5):
    while not stopping.is_set():
        try:
            await process_visits(crm, source_bot_id=source_bot_id)
        except Exception as exc:
            logging.getLogger(__name__).error("ai_chat_visit_iteration_failed type=%s", type(exc).__name__)
        try:
            await process_sales(crm, source_bot_id=source_bot_id)
        except Exception as exc:
            logging.getLogger(__name__).error("ai_chat_sale_iteration_failed type=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(stopping.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass


async def run(crm, *, source_bot_id):
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    def request_stop(_signum, _frame):
        loop.call_soon_threadsafe(stopping.set)
    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        await supervise(crm, source_bot_id=source_bot_id, stopping=stopping)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
