"""Additive, repeatable migration for multi-recipient reporter tables.

It uses the application's existing ``init_db``/SQLAlchemy metadata.  No rows
are deleted or rewritten; existing Owner and BaleOwnerIdentity subscriptions
remain the legacy delivery path.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.db import engine, init_db  # noqa: E402
from sqlalchemy import inspect  # noqa: E402


def main() -> None:
    init_db()
    tables = set(inspect(engine).get_table_names())
    required = {"reporter_recipients", "reporter_recipient_deliveries"}
    missing = required - tables
    if missing:
        raise RuntimeError(f"migration incomplete: {sorted(missing)}")
    print("REPORTER_RECIPIENT_MIGRATION: PASS (additive tables present; existing data untouched)")


if __name__ == "__main__":
    main()
