"""Local mock for the Advisor24 reporter bot workers.

In local development no real Bale/Telegram message may leave the machine.
This process proves that reporter modules import cleanly and verifies that
no real messaging token is loaded from the environment, then stays alive as
the "Reporter: LOCAL MOCK" service.
"""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TOKEN_KEYS = (
    "BALE_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "AI_CHAT_CRM_BALE_BOT_TOKEN",
    "AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN",
)


def main() -> int:
    for key in TOKEN_KEYS:
        if os.getenv(key, "").strip():
            print(f"[reporter-mock] refusing to start: real token present in {key}", flush=True)
            return 2
    database = os.getenv("DATABASE_URL", "")
    if not database.startswith("sqlite:///"):
        print("[reporter-mock] refusing to start: DATABASE_URL is not local SQLite", flush=True)
        return 2
    # Import the real reporter modules to keep them covered without any polling.
    import bot.reporter_handler  # noqa: F401
    import core.reporter  # noqa: F401
    import ai_chat.core.ai_chat_visit_worker  # noqa: F401
    import core.org_reporting  # noqa: F401

    stop = False

    def _stop(*_args):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    print("[reporter-mock] LOCAL MOCK reporter running. No external messages are sent.", flush=True)
    while not stop:
        time.sleep(1)
    print("[reporter-mock] stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
