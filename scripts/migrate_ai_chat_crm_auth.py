"""Check or create the isolated AI Chat CRM authentication tables.

Default mode is a read-only check. Pass --apply only after backup and owner
approval. This script never touches existing Advisor24 tables.
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import inspect

from ai_chat.core.ai_chat_crm_advisors import ADVISOR_TABLES, _metadata as _advisor_metadata
from ai_chat.core.ai_chat_crm_auth import AUTH_TABLES, _metadata
from core.db import engine


def missing_tables() -> list[str]:
    inspector = inspect(engine)
    return [t.name for t in (*AUTH_TABLES, *ADVISOR_TABLES) if not inspector.has_table(t.name)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="create missing AI Chat CRM auth tables")
    options = parser.parse_args(argv)
    missing = missing_tables()
    if not missing:
        print("AI Chat CRM auth schema is ready")
        return 0
    print("Missing AI Chat CRM auth tables: " + ", ".join(missing))
    if not options.apply:
        print("Read-only check. Re-run with --apply after backup and owner approval.")
        return 1
    _metadata.create_all(engine, tables=list(AUTH_TABLES), checkfirst=True)
    _advisor_metadata.create_all(engine, tables=list(ADVISOR_TABLES), checkfirst=True)
    remaining = missing_tables()
    if remaining:
        print("Failed to create: " + ", ".join(remaining), file=sys.stderr)
        return 1
    print("AI Chat CRM auth tables created: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
