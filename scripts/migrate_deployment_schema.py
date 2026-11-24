"""Explicit additive schema preparation. Default is a read-only plan.

Never seeds tenants, enrolls administrators, or copies data between databases.
Missing columns on existing tables require their reviewed feature migrations.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

EXPLICIT_DATABASE = bool(os.environ.get("DATABASE_URL", "").strip())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import inspect
from core.db import Base, engine
from core import models, golden_models  # noqa: F401


def plan():
    inspector = inspect(engine)
    present = set(inspector.get_table_names())
    tables, columns = [], []
    for table in Base.metadata.sorted_tables:
        if table.name not in present:
            tables.append(table.name)
        else:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            columns.extend(f"{table.name}.{c.name}" for c in table.columns if c.name not in existing)
    return {"dialect": engine.dialect.name, "missing_tables": tables, "missing_columns": columns}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Create missing tables only after reviewing backup/plan")
    args = parser.parse_args()
    if args.apply and not EXPLICIT_DATABASE:
        print("Set DATABASE_URL explicitly before --apply; no schema changes made")
        return 2
    report = plan()
    if args.apply:
        if report["missing_columns"]:
            print(json.dumps({**report, "blocked": "Run reviewed feature column migrations first"}))
            return 2
        with engine.begin() as connection:
            Base.metadata.create_all(connection, checkfirst=True)
        report = {**plan(), "applied": True}
    print(json.dumps(report, sort_keys=True))
    return 0 if not report["missing_columns"] else 2


if __name__ == "__main__":
    try:
        try:
            result = main()
        except Exception:
            print("Schema inspection/migration failed; verify selected database and reviewed backup (details suppressed)", file=sys.stderr)
            result = 2
        raise SystemExit(result)
    finally:
        engine.dispose()
