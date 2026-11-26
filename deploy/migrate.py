#!/usr/bin/env python3
"""Explicit, additive PostgreSQL migration runner for Advisor24 releases.

The runner never imports the application.  Migration files must contain the
review marker ``-- advisor24: additive``.  Unknown, destructive, or malformed
SQL is rejected before a transaction is opened.  The ledger is created only by
an explicit ``--apply --approval`` invocation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


VERSION_RE = re.compile(r"^[0-9]{8}_[0-9]{4}_[A-Za-z0-9._-]+\.sql$")
DATABASE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
DESTRUCTIVE_RE = re.compile(r"\b(drop|truncate|delete|update|alter\s+table\s+[^;]+\s+(drop|rename)|create\s+or\s+replace)\b", re.I)
LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS advisor24_schema_migrations (
    version TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approval TEXT NOT NULL
)
"""


class MigrationError(RuntimeError):
    pass


def parse_env(path: Path) -> dict[str, str]:
    result = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def migration_files(root: Path) -> list[Path]:
    directory = root / "migrations"
    if not directory.is_dir():
        return []
    files = sorted(directory.glob("*.sql"))
    for path in files:
        if not VERSION_RE.fullmatch(path.name):
            raise MigrationError(f"migration filename is invalid: {path.name}")
    return files


def validate_file(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    first_lines = "\n".join(text.splitlines()[:5]).lower()
    if "-- advisor24: additive" not in first_lines:
        raise MigrationError(f"migration is not marked additive: {path.name}")
    if DESTRUCTIVE_RE.search(text):
        raise MigrationError(f"destructive or unknown SQL is blocked: {path.name}")
    uncommented = re.sub(r"(?m)^\s*--.*$", "", text)
    statements = [part.strip() for part in uncommented.split(";") if part.strip()]
    if not statements:
        raise MigrationError(f"migration is empty: {path.name}")
    allowed = (
        re.compile(r"^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+[A-Za-z_][\w.]*\s*\(", re.I | re.S),
        re.compile(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+[A-Za-z_][\w.]*\s+ON\s+", re.I | re.S),
        re.compile(r"^ALTER\s+TABLE\s+[A-Za-z_][\w.]*\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+", re.I | re.S),
    )
    if any(not any(pattern.match(statement) for pattern in allowed) for statement in statements):
        raise MigrationError(f"migration contains unapproved SQL form: {path.name}")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return path.name, digest


def connect(env: dict[str, str], database: str | None = None):
    service = os.getenv("PGSERVICE") or env.get("PGSERVICE", "")
    if not service:
        raise MigrationError("PGSERVICE is required; credentials must not be passed on the command line")
    if database is not None and not DATABASE_NAME_RE.fullmatch(database):
        raise MigrationError("database name is invalid")
    try:
        import psycopg
        arguments = {"service": service}
        passfile = os.getenv("PGPASSFILE")
        if passfile:
            arguments["passfile"] = passfile
        if database:
            arguments["dbname"] = database
        return psycopg.connect(**arguments)
    except Exception as exc:
        raise MigrationError(f"PostgreSQL connection failed: {type(exc).__name__}") from None


def plan(env_file: Path, root: Path, database: str | None = None) -> dict:
    env = parse_env(env_file)
    files = [validate_file(path) for path in migration_files(root)]
    connection = None
    applied: dict[str, str] = {}
    try:
        connection = connect(env, database)
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.advisor24_schema_migrations')")
            exists = cursor.fetchone()[0] is not None
            if exists:
                cursor.execute("SELECT version, checksum FROM advisor24_schema_migrations ORDER BY version")
                applied = {row[0]: row[1] for row in cursor.fetchall()}
        connection.rollback()
    finally:
        if connection is not None:
            connection.close()
    pending = [name for name, digest in files if name not in applied]
    changed = [name for name, digest in files if name in applied and applied[name] != digest]
    return {
        "runner": "advisor24-migrate-1",
        "ledger_exists": exists,
        "available": [name for name, _ in files],
        "available_checksums": {name: digest for name, digest in files},
        "applied": applied,
        "pending": pending,
        "changed": changed,
    }


def apply(env_file: Path, root: Path, approval: str, database: str | None = None) -> dict:
    if not approval.strip() or len(approval.strip()) > 120:
        raise MigrationError("a non-empty operator approval reference is required")
    env = parse_env(env_file)
    files = [(path, *validate_file(path)) for path in migration_files(root)]
    connection = connect(env, database)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('advisor24:release:migrations'))")
            cursor.execute(LEDGER_SQL)
            cursor.execute("SELECT version, checksum FROM advisor24_schema_migrations ORDER BY version")
            applied = {row[0]: row[1] for row in cursor.fetchall()}
            for path, name, digest in files:
                if name in applied and applied[name] != digest:
                    raise MigrationError(f"applied migration changed: {name}")
                if name in applied:
                    continue
                sql = path.read_text(encoding="utf-8")
                cursor.execute(sql)
                cursor.execute("INSERT INTO advisor24_schema_migrations(version, checksum, approval) VALUES (%s, %s, %s)", (name, digest, approval.strip()))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return plan(env_file, root, database)


def self_test() -> int:
    import tempfile
    with tempfile.TemporaryDirectory(prefix="advisor24-migrations-") as folder:
        root = Path(folder)
        migrations = root / "migrations"
        migrations.mkdir()
        good = migrations / "20261123_0001_add_index.sql"
        good.write_text("-- advisor24: additive\nCREATE INDEX IF NOT EXISTS test_idx ON sample(id);\n", encoding="utf-8")
        assert validate_file(good)[0] == good.name
        bad = migrations / "20261123_0002_drop.sql"
        bad.write_text("-- advisor24: additive\nDROP TABLE sample;\n", encoding="utf-8")
        try:
            validate_file(bad)
        except MigrationError:
            pass
        else:
            raise AssertionError("destructive migration was accepted")
        try:
            connect({"PGSERVICE": "test-service"}, "invalid-name!")
        except MigrationError as exc:
            assert "database name is invalid" in str(exc)
        else:
            raise AssertionError("invalid database name was accepted")
    print("MIGRATION_RUNNER_SELF_TEST: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--database", help="Override the database name while retaining the configured service credentials")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--approval", default="")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.env_file or not (args.plan or args.apply) or (args.plan and args.apply):
        parser.error("choose exactly one of --plan or --apply and provide --env-file")
    try:
        result = apply(args.env_file, args.root, args.approval, args.database) if args.apply else plan(args.env_file, args.root, args.database)
        print(json.dumps(result, sort_keys=True))
        if result.get("changed"):
            return 2
        return 0
    except MigrationError as exc:
        print(f"MIGRATION BLOCKED: {str(exc)[:300]}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"MIGRATION FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
