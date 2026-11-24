"""Repeatable additive migration for per-tenant feature overrides.

Creates only the new table; existing tenants, subscriptions and owner mappings
are untouched. Run with the production DATABASE_URL before starting new code.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import inspect  # noqa: E402
from core.db import engine  # noqa: E402
from core.models import TenantFeature  # noqa: E402


def main() -> None:
    TenantFeature.__table__.create(engine, checkfirst=True)
    if "tenant_features" not in inspect(engine).get_table_names():
        raise RuntimeError("tenant_features table was not created")
    print("BOT_FEATURE_MIGRATION: PASS (additive table present; existing rows untouched)")


if __name__ == "__main__":
    main()
