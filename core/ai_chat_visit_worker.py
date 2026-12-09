"""Dedicated AI Chat visit reporter worker; it never falls back to central."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.central_visit_worker import DELIVERY_TIMEOUT
from core.db import session_scope
from core.org_reporting import notify_ai_chat_visit_ready


async def process_visits(crm, *, source_bot_id, sessions=session_scope, limit=10):
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED") != "1" or not source_bot_id:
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


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    source = os.getenv("ADVISOR24_AI_CHAT_VISIT_SOURCE_BOT_ID", "").strip()
    if not args.database.is_file():
        parser.error("Use an existing AI Chat database")
    asyncio.run(process_visits(CentralCRM(ChatStore(args.database)), source_bot_id=source))


if __name__ == "__main__":
    main()
