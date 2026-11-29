"""Additive Phase D migration for the Divar collector admin panel.

Scope (collector metadata only; never touches runtime/bot/CRM tables):
  * create the new ``divar_searches`` and ``divar_settings`` tables
  * add the nullable ``divar_crawl_jobs.search_id`` column if it is missing

This is purely additive and backward compatible: existing Phase A/B/C rows and
code keep working (search_id is nullable, new tables are independent). It is
idempotent and safe to run repeatedly. Production schema changes are applied
through the reviewed release migration runner; this mirrors that style and only
uses ``create_all`` plus an ``ALTER TABLE ... ADD COLUMN`` guarded by a column
introspection check.
"""
import os
from pathlib import Path
import sys

# Append (not prepend) so a stray root-level inspect.py never shadows the
# stdlib inspect module that SQLAlchemy imports during startup.
sys.path.append(str(Path(__file__).resolve().parents[1]))


def _has_column(connection, table, column):
    from sqlalchemy import inspect
    inspector = inspect(connection)
    return any(col["name"] == column for col in inspector.get_columns(table))


def main():
    from sqlalchemy import text
    from divar_collector.store import Store
    from core.settings import DATABASE_URL

    store = Store(os.getenv("DIVAR_COLLECTOR_DATABASE_URL", DATABASE_URL))
    try:
        # Creates divar_searches + divar_settings (and any other missing table).
        store.migrate()
        with store.engine.connect() as connection:
            if not _has_column(connection, "divar_crawl_jobs", "search_id"):
                connection.execute(text("ALTER TABLE divar_crawl_jobs ADD COLUMN search_id VARCHAR(32)"))
                connection.commit()
        print("DIVAR_MIGRATION_D: PASS (additive: divar_searches, divar_settings, divar_crawl_jobs.search_id)")
    finally:
        store.close()


if __name__ == "__main__":
    main()