"""Explicit additive Divar-collector-only migration. No runtime rows changed.

Mirrors scripts/migrate_analytics_foundation.py: it initializes only the
collector's own metadata on the configured database and never imports or mutates
runtime/bot/CRM tables. Production schema changes are applied through the
reviewed release migration runner, not create_all.
"""
import os
from pathlib import Path
import sys

# Append (not prepend) so a stray root-level inspect.py never shadows the
# stdlib inspect module that SQLAlchemy imports during startup.
sys.path.append(str(Path(__file__).resolve().parents[1]))


def main():
    from divar_collector.store import Store
    from core.settings import DATABASE_URL
    store = Store(os.getenv("DIVAR_COLLECTOR_DATABASE_URL", DATABASE_URL))
    try:
        store.migrate()
        print("DIVAR_MIGRATION: PASS (divar_collector metadata only; no runtime rows changed)")
    finally:
        store.close()


if __name__ == "__main__":
    main()