"""Independent central-visit worker; never processes advisor chat reports."""
import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from ai_chat.core.ai_chat_crm import CRMError
from ai_chat.core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.db import session_scope
from core.org_reporting import notify_visit_ready
from core.reporter import deliver_report


logger = logging.getLogger(__name__)
DELIVERY_TIMEOUT = 30


async def process_visits(crm, *, source_bot_id, sessions, delivery, limit=10, stopping=None):
    """Claim before delivery and finish only with the exact lease."""
    if not source_bot_id:
        return 0
    processed = 0
    for _ in range(max(0, min(limit, 100))):
        if stopping is not None and stopping.is_set():
            break
        claim = crm.claim_visit_report()
        if claim is None:
            break
        visit_id, lease = claim
        sent, error = False, "delivery_not_confirmed"
        try:
            async with asyncio.timeout(DELIVERY_TIMEOUT):
                sent = await notify_visit_ready(visit_id, crm=crm, source_bot_id=source_bot_id,
                                                sessions=sessions, delivery=delivery, include_contact=False)
        except TimeoutError:
            error = "delivery_timeout"
        except Exception as exc:
            # No remote response body, contact data, or exception text in storage/logs.
            error = "delivery_exception"
            logger.error("visit_delivery_exception type=%s", type(exc).__name__)
        try:
            crm.finish_visit_report(visit_id, lease, sent, error=error)
        except CRMError as exc:
            if exc.detail["code"] != "report_lease_lost":
                raise
            logger.warning("visit_report_lease_lost visit=%s", visit_id)
        else:
            if sent:
                logger.info("visit_report_sent visit=%s", visit_id)
            else:
                logger.warning("visit_report_failed visit=%s reason=%s", visit_id, error)
        processed += 1
    return processed


async def supervise(crm, *, source_bot_id, sessions, delivery, stopping, poll_seconds=5):
    while not stopping.is_set():
        try:
            await process_visits(crm, source_bot_id=source_bot_id, sessions=sessions,
                                 delivery=delivery, stopping=stopping)
        except Exception as exc:
            logger.error("visit_worker_iteration_failed type=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(stopping.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    options = parser.parse_args()
    source = os.getenv("ADVISOR24_CENTRAL_REPORTER_SOURCE_BOT_ID")
    if os.getenv("ADVISOR24_CENTRAL_REPORTER_ENABLED") != "1" or not source:
        parser.error("Central Reporter and authorized source must be explicitly configured")
    if not options.database.is_file():
        parser.error("Use an existing central AI Chat database")
    crm = CentralCRM(ChatStore(options.database))
    with crm.store.connect() as db:
        if "last_error" not in {row[1] for row in db.execute("PRAGMA table_info(chat_central_visit_outbox)")}:
            parser.error("Install central AI Chat migration 006 first")
    logging.basicConfig(level=logging.INFO)

    async def run():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def request_stop(_signum, _frame):
            loop.call_soon_threadsafe(stop.set)

        previous = {signum: signal.signal(signum, request_stop) for signum in (signal.SIGINT, signal.SIGTERM)}
        try:
            await supervise(crm, source_bot_id=source, sessions=session_scope,
                            delivery=deliver_report, stopping=stop)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)

    asyncio.run(run())


if __name__ == "__main__":
    main()
