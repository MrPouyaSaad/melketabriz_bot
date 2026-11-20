"""Run the saved property-link cache refresh outside the web process."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.db import init_db
from core.search_link_refresh import refresh_status, run_refresh, run_scheduled_if_due


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scheduled", action="store_true", help="run only when the persisted Tehran schedule is due")
    parser.add_argument("--bot-id", default=None, help="manual maintenance scope; scheduled runs always refresh all eligible links")
    args = parser.parse_args()
    init_db()
    result = run_scheduled_if_due() if args.scheduled else run_refresh(bot_id=args.bot_id)
    payload = {"due": result is not None, "state": refresh_status()}
    if result is not None:
        payload["result"] = result.__dict__
    print(json.dumps(payload, ensure_ascii=False, default=str))
    if result is None:
        return 0
    if not result.acquired:
        return 3
    return 1 if result.failed_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
