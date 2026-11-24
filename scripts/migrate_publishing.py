"""Repeatable additive migration for Phase 5 public publishing tables.

The application already uses SQLAlchemy ``create_all`` for additive local
migrations. This script is an explicit operational check and creates only the
three new tables; it does not modify or delete existing rows.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.db import engine, init_db  # noqa: E402
from core.models import PublishingDelivery, PublishingDestination, PublishingJob  # noqa: E402
from sqlalchemy import inspect  # noqa: E402


def main() -> None:
    init_db()
    for model in (PublishingDestination, PublishingJob, PublishingDelivery):
        model.__table__.create(engine, checkfirst=True)
    tables = set(inspect(engine).get_table_names())
    required = {"publishing_destinations", "publishing_jobs", "publishing_deliveries"}
    missing = required - tables
    if missing:
        raise RuntimeError(f"migration incomplete: {sorted(missing)}")
    print("PUBLISHING_MIGRATION: PASS (three additive tables present; existing data untouched)")


if __name__ == "__main__":
    main()
