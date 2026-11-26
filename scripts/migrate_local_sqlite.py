"""Apply the additive Advisor24 schema sync to a local SQLite database only.

This is deliberately separate from ``deploy/migrate.py``.  The deployment
runner targets PostgreSQL and the production migration files are not valid
SQLite syntax.  This command is idempotent and never uses ``create_all`` to
alter an existing table.
"""
from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


MIGRATION_ID = "20261125_local_sqlite_schema_sync_v1"

# These declarations intentionally mirror the two already-reviewed additive
# PostgreSQL migrations and include the model indexes that those SQL files do
# not create (component and error_type).
COLUMNS: dict[str, dict[str, str]] = {
    "app_logs": {
        "service": "VARCHAR(32) NOT NULL DEFAULT 'unknown'",
        "component": "VARCHAR(80) NOT NULL DEFAULT 'application'",
        "error_type": "VARCHAR(160)",
        "http_status": "INTEGER",
        "release_version": "VARCHAR(100) NOT NULL DEFAULT 'unknown'",
        "duration_ms": "INTEGER",
    },
    "bot_search_links": {
        "created_by_bale_id": "VARCHAR(100) NOT NULL DEFAULT ''",
        "content_version": "INTEGER NOT NULL DEFAULT 1",
    },
}

INDEXES: dict[str, dict[str, tuple[str, ...]]] = {
    "app_logs": {
        "ix_app_logs_service_created": ("service", "created_at"),
        "ix_app_logs_status_created": ("http_status", "created_at"),
        "ix_app_logs_component": ("component",),
        "ix_app_logs_error_type": ("error_type",),
    }
}


def _quote(identifier: str) -> str:
    if not identifier.replace("_", "").isalnum() or identifier[:1].isdigit():
        raise ValueError(f"unsafe identifier: {identifier}")
    return '"' + identifier.replace('"', '""') + '"'


def _connect(database_url: str):
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise RuntimeError("local SQLite migration refused: database URL is not SQLite")
    return create_engine(database_url, connect_args={"check_same_thread": False}, pool_pre_ping=True)


def _plan(engine) -> dict[str, list[dict[str, Any] | str]]:
    inspector = inspect(engine)
    plan: dict[str, list[dict[str, Any] | str]] = {"columns": [], "indexes": []}
    for table, columns in COLUMNS.items():
        if not inspector.has_table(table):
            raise RuntimeError(f"required existing table is missing: {table}")
        present = {column["name"] for column in inspector.get_columns(table)}
        for name, declaration in columns.items():
            if name not in present:
                plan["columns"].append({"table": table, "name": name, "declaration": declaration})
    for table, indexes in INDEXES.items():
        present = {index["name"] for index in inspector.get_indexes(table)}
        for name, columns in indexes.items():
            if name not in present:
                plan["indexes"].append({"table": table, "name": name, "columns": list(columns)})
    return plan


def _integrity_and_counts(path: Path) -> tuple[str, dict[str, int]]:
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
            counts = {}
            for table in COLUMNS:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if exists:
                    counts[table] = int(connection.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0])
            return integrity, counts


def _verify_backup(database: Path, backup: Path) -> None:
    if database.resolve() == backup.resolve():
        raise RuntimeError("backup must be a different file")
    if not backup.is_file():
        raise RuntimeError("backup file does not exist")
    integrity, backup_counts = _integrity_and_counts(backup)
    if integrity != "ok":
        raise RuntimeError("backup integrity check failed")
    source_integrity, source_counts = _integrity_and_counts(database)
    if source_integrity != "ok":
        raise RuntimeError("source integrity check failed")
    if source_counts != backup_counts:
        raise RuntimeError("backup row counts do not match the source")


def apply(database_url: str, backup: Path) -> dict[str, Any]:
    engine = _connect(database_url)
    try:
        database = Path(make_url(database_url).database).resolve()
        _verify_backup(database, backup.resolve())
        before = _plan(engine)
        with engine.begin() as connection:
            for item in before["columns"]:
                connection.execute(
                    text(
                        f"ALTER TABLE {_quote(str(item['table']))} "
                        f"ADD COLUMN {_quote(str(item['name']))} {item['declaration']}"
                    )
                )
            for item in before["indexes"]:
                columns = ", ".join(_quote(str(column)) for column in item["columns"])
                connection.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS {_quote(str(item['name']))} "
                        f"ON {_quote(str(item['table']))} ({columns})"
                    )
                )
        after = _plan(engine)
        if after["columns"] or after["indexes"]:
            raise RuntimeError("schema sync did not converge")
        return {"migration": MIGRATION_ID, "before": before, "applied": before, "after": after}
    finally:
        engine.dispose()


def run_plan(database_url: str) -> dict[str, Any]:
    engine = _connect(database_url)
    try:
        return {"migration": MIGRATION_ID, "plan": _plan(engine)}
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="explicit local sqlite URL; defaults to Advisor24 settings")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path, help="verified pre-change SQLite backup required with --apply")
    args = parser.parse_args(argv)
    if args.plan == args.apply:
        parser.error("choose exactly one of --plan or --apply")
    database_url = args.database_url
    if not database_url:
        from core.settings import DATABASE_URL

        database_url = DATABASE_URL
    try:
        if args.plan:
            result = run_plan(database_url)
        else:
            if args.backup is None:
                raise RuntimeError("--backup is required for --apply")
            result = apply(database_url, args.backup)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except Exception as exc:
        print(f"LOCAL_SQLITE_MIGRATION_BLOCKED: {type(exc).__name__}: {str(exc)[:240]}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
