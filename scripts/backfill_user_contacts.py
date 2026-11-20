"""Explicit additive DB backfill; default is a read-only inventory."""
from __future__ import annotations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.db import engine, session_scope
from core.user_directory import backfill_users
from audit_user_contacts import inventory


if __name__ == "__main__":
    try:
        before = inventory()
        if "--apply" in sys.argv:
            with session_scope() as db:
                processed = backfill_users(db)
            after = inventory()
            print(json.dumps({"applied": True, "memberships_processed": processed,
                              "before": before["tables"], "after": after["tables"]}, indent=2))
        else:
            print(json.dumps({"applied": False, "inventory": before,
                              "next_step": "Use --apply for additive backfill of existing DB leads/memberships; no original files are modified."}, indent=2))
    finally:
        engine.dispose()
