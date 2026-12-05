"""Create and verify the SQLAlchemy core baseline on an empty staging database."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    UniqueConstraint,
    func,
    inspect,
    insert,
    select,
    text,
)
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.dialects import postgresql


ROOT = Path(__file__).resolve().parents[1]
BASELINE_VERSION = "advisor24-core-metadata-v1"
BASELINE_TABLE_NAME = "advisor24_schema_baseline"
STAGING_HOST = "127.0.0.1"
STAGING_PORT = 55432
STAGING_DATABASE = "advisor24_staging"
STAGING_USER = "advisor24_staging_admin"

_baseline_metadata = MetaData()
_baseline_table = Table(
    BASELINE_TABLE_NAME,
    _baseline_metadata,
    Column("version", String(80), primary_key=True),
    Column("metadata_sha256", String(64), nullable=False),
    Column("approval_reference", String(120), nullable=False),
    Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    ),
)


class BootstrapError(RuntimeError):
    """A safe, actionable staging-baseline precondition failed."""


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def validate_staging_url(value: str) -> URL:
    try:
        url = make_url(value)
    except ArgumentError as exc:
        raise BootstrapError("DATABASE_URL is invalid") from exc
    if (
        url.drivername != "postgresql+psycopg"
        or url.host != STAGING_HOST
        or url.port != STAGING_PORT
        or url.database != STAGING_DATABASE
        or url.username != STAGING_USER
        or url.password is not None
        or url.query
    ):
        raise BootstrapError(
            "DATABASE_URL must be the password-free loopback staging Advisor24 URL"
        )
    return url


def validate_passfile(path_value: str) -> Path:
    path = Path(path_value).expanduser()
    try:
        info = path.stat()
    except OSError as exc:
        raise BootstrapError("PGPASSFILE is missing or unreadable") from exc
    if not stat.S_ISREG(info.st_mode):
        raise BootstrapError("PGPASSFILE must be a regular file")
    if os.name == "posix" and stat.S_IMODE(info.st_mode) != 0o600:
        raise BootstrapError("PGPASSFILE must have mode 0600")
    if os.name == "posix" and info.st_uid != os.getuid():
        raise BootstrapError("PGPASSFILE must be owned by the staging service user")
    resolved = path.resolve()
    try:
        resolved.relative_to(ROOT)
    except ValueError:
        return resolved
    raise BootstrapError("PGPASSFILE must be stored outside the release tree")


def load_core_metadata():
    sys.path.insert(0, str(ROOT))
    importlib.import_module("core.models")
    importlib.import_module("core.golden_models")
    from core.db import Base

    return Base.metadata


def _column_type(column, dialect) -> str:
    return re.sub(r"\s+", "", column.type.compile(dialect=dialect)).lower()


def _check_expression(value: str) -> str:
    expression = value.lower().replace('"', "")
    expression = re.sub(
        r"::(?:character varying|double precision|timestamp with time zone|"
        r"timestamp without time zone|[a-z_][a-z0-9_]*)(?:\([^)]*\))?",
        "",
        expression,
    )
    expression = re.sub(
        r"(?P<column>\b[a-z_][a-z0-9_]*)\s+between\s+"
        r"(?P<lower>[+-]?\d+)\s+and\s+(?P<upper>[+-]?\d+)",
        lambda match: (
            f"{match.group('column')} >= {match.group('lower')} and "
            f"{match.group('column')} <= {match.group('upper')}"
        ),
        expression,
    )
    expression = re.sub(
        r"(?P<column>\b[a-z_][a-z0-9_]*)\s*=\s*any\s*\(\s*array\s*"
        r"\[(?P<values>[^\]]*)\]\s*(?:\[\])?\s*\)",
        lambda match: (
            f"{match.group('column')} in ({match.group('values')})"
        ),
        expression,
    )
    expression = re.sub(
        r"\bor\s*\(([^()]*)\)",
        lambda match: (
            f" or {match.group(1)}"
            if re.search(r"\band\b", match.group(1))
            and not re.search(r"\bor\b", match.group(1))
            else match.group(0)
        ),
        expression,
    )
    expression = re.sub(r"\s+", "", expression)
    while expression.startswith("(") and expression.endswith(")"):
        depth = 0
        encloses_all = True
        for index, character in enumerate(expression):
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0 and index != len(expression) - 1:
                    encloses_all = False
                    break
        if not encloses_all or depth != 0:
            break
        expression = expression[1:-1]
    return expression


def metadata_fingerprint(metadata: MetaData) -> str:
    dialect = postgresql.dialect()
    tables = []
    for table in sorted(metadata.tables.values(), key=lambda item: item.fullname):
        columns = []
        for column in table.columns:
            columns.append(
                {
                    "name": column.name,
                    "type": column.type.compile(dialect=dialect),
                    "nullable": bool(column.nullable and not column.primary_key),
                    "primary_key": bool(column.primary_key),
                    "server_default": (
                        str(column.server_default.arg)
                        if column.server_default is not None
                        else None
                    ),
                }
            )
        constraints = []
        for constraint in table.constraints:
            item = {"kind": type(constraint).__name__, "name": constraint.name}
            if isinstance(constraint, ForeignKeyConstraint):
                item.update(
                    {
                        "columns": list(constraint.column_keys),
                        "targets": [
                            element.target_fullname for element in constraint.elements
                        ],
                        "ondelete": constraint.ondelete,
                        "onupdate": constraint.onupdate,
                    }
                )
            elif isinstance(constraint, CheckConstraint):
                item["expression"] = str(constraint.sqltext)
            elif isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint)):
                item["columns"] = list(constraint.columns.keys())
            constraints.append(item)
        indexes = []
        for index in table.indexes:
            indexes.append(
                {
                    "name": index.name,
                    "unique": bool(index.unique),
                    "expressions": [
                        expression.compile(
                            dialect=dialect, compile_kwargs={"literal_binds": True}
                        ).string
                        for expression in index.expressions
                    ],
                }
            )
        tables.append(
            {
                "name": table.fullname,
                "columns": columns,
                "constraints": sorted(
                    constraints,
                    key=lambda item: json.dumps(item, sort_keys=True, default=str),
                ),
                "indexes": sorted(
                    indexes,
                    key=lambda item: json.dumps(item, sort_keys=True, default=str),
                ),
            }
        )
    canonical = json.dumps(tables, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def metadata_counts(metadata: MetaData) -> dict[str, int]:
    tables = list(metadata.tables.values())
    return {
        "tables": len(tables),
        "columns": sum(len(table.columns) for table in tables),
        "indexes": sum(len(table.indexes) for table in tables),
        "constraints": sum(len(table.constraints) for table in tables),
    }


def _inspection_schema(connection) -> str | None:
    return "public" if connection.dialect.name == "postgresql" else None


def _has_user_objects(connection) -> bool:
    inspector = inspect(connection)
    schema = _inspection_schema(connection)
    if connection.dialect.name == "postgresql":
        schemas = set(inspector.get_schema_names())
        user_schemas = {
            name
            for name in schemas
            if name != "information_schema" and not name.startswith("pg_")
        }
        if user_schemas - {"public"}:
            return True
    if inspector.get_table_names(schema=schema) or inspector.get_view_names(schema=schema):
        return True
    if connection.dialect.name == "postgresql":
        if inspector.get_materialized_view_names(schema=schema):
            return True
        if inspector.get_sequence_names(schema=schema):
            return True
        custom_objects = connection.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_type t "
                "JOIN pg_namespace n ON n.oid = t.typnamespace "
                "WHERE n.nspname = 'public' AND t.typtype IN ('d', 'e', 'c')) "
                "OR EXISTS (SELECT 1 FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public') "
                "OR EXISTS (SELECT 1 FROM pg_extension e "
                "JOIN pg_namespace n ON n.oid = e.extnamespace "
                "WHERE n.nspname = 'public')"
            )
        ).scalar_one()
        if custom_objects:
            return True
    return False


def schema_issues(connection, metadata: MetaData) -> list[str]:
    inspector = inspect(connection)
    schema = _inspection_schema(connection)
    dialect = connection.dialect
    available_tables = set(inspector.get_table_names(schema=schema))
    issues: list[str] = []

    for table in sorted(metadata.tables.values(), key=lambda item: item.fullname):
        if table.name not in available_tables:
            issues.append(f"missing table {table.fullname}")
            continue
        actual_columns = {
            column["name"]: column
            for column in inspector.get_columns(table.name, schema=schema)
        }
        for column in table.columns:
            actual = actual_columns.get(column.name)
            if actual is None:
                issues.append(f"missing column {table.fullname}.{column.name}")
                continue
            if _column_type(column, dialect) != re.sub(
                r"\s+", "", actual["type"].compile(dialect=dialect)
            ).lower():
                issues.append(f"type mismatch {table.fullname}.{column.name}")
            expected_nullable = bool(column.nullable and not column.primary_key)
            if bool(actual["nullable"]) != expected_nullable:
                issues.append(f"nullability mismatch {table.fullname}.{column.name}")

        expected_pk = tuple(table.primary_key.columns.keys())
        actual_pk = tuple(
            inspector.get_pk_constraint(table.name, schema=schema).get(
                "constrained_columns"
            )
            or ()
        )
        if expected_pk != actual_pk:
            issues.append(f"primary key mismatch {table.fullname}")

        expected_fks = Counter()
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                expected_fks[
                    (
                        tuple(constraint.column_keys),
                        constraint.elements[0].column.table.name,
                        tuple(element.column.name for element in constraint.elements),
                    )
                ] += 1
        actual_fks = Counter(
            (
                tuple(item.get("constrained_columns") or ()),
                item.get("referred_table"),
                tuple(item.get("referred_columns") or ()),
            )
            for item in inspector.get_foreign_keys(table.name, schema=schema)
        )
        if expected_fks - actual_fks:
            issues.append(f"foreign key mismatch {table.fullname}")

        expected_unique = Counter(
            tuple(constraint.columns.keys())
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        )
        actual_unique = Counter(
            tuple(item.get("column_names") or ())
            for item in inspector.get_unique_constraints(table.name, schema=schema)
        )
        if expected_unique - actual_unique:
            issues.append(f"unique constraint mismatch {table.fullname}")

        expected_checks = Counter(
            _check_expression(str(constraint.sqltext))
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        )
        actual_checks = Counter(
            _check_expression(item.get("sqltext", ""))
            for item in inspector.get_check_constraints(table.name, schema=schema)
        )
        if expected_checks - actual_checks:
            issues.append(f"check constraint mismatch {table.fullname}")

        expected_indexes = Counter(
            (
                tuple(expression.name for expression in index.expressions),
                bool(index.unique),
            )
            for index in table.indexes
        )
        actual_indexes = Counter(
            (
                tuple(item.get("column_names") or ()),
                bool(item.get("unique")),
            )
            for item in inspector.get_indexes(table.name, schema=schema)
        )
        if expected_indexes - actual_indexes:
            issues.append(f"index mismatch {table.fullname}")

    return issues


def plan_baseline(engine: Engine, metadata: MetaData) -> dict:
    fingerprint = metadata_fingerprint(metadata)
    with engine.connect() as connection:
        inspector = inspect(connection)
        schema = _inspection_schema(connection)
        has_marker = inspector.has_table(BASELINE_TABLE_NAME, schema=schema)
        if has_marker:
            rows = connection.execute(
                select(_baseline_table.c.version, _baseline_table.c.metadata_sha256)
            ).all()
            issues = schema_issues(connection, metadata)
            valid = (
                len(rows) == 1
                and rows[0].version == BASELINE_VERSION
                and re.fullmatch(r"[a-f0-9]{64}", rows[0].metadata_sha256) is not None
                and not issues
            )
            return {
                "status": "initialized" if valid else "blocked",
                "baseline_marker": True,
                "baseline_metadata_sha256": (
                    rows[0].metadata_sha256 if len(rows) == 1 else None
                ),
                "schema_issues": issues,
                "current_metadata_sha256": fingerprint,
                **metadata_counts(metadata),
            }
        empty = not _has_user_objects(connection)
        return {
            "status": "ready" if empty else "blocked",
            "baseline_marker": False,
            "database_empty": empty,
            "schema_issues": schema_issues(connection, metadata),
            "current_metadata_sha256": fingerprint,
            **metadata_counts(metadata),
        }


def apply_baseline(engine: Engine, metadata: MetaData, approval: str) -> dict:
    approval = approval.strip()
    if not approval.startswith("staging:") or len(approval) > 120:
        raise BootstrapError("apply requires an explicit staging:<change-id> reference")
    if BASELINE_TABLE_NAME in metadata.tables:
        raise BootstrapError("baseline marker name collides with application metadata")
    fingerprint = metadata_fingerprint(metadata)
    schema = "public" if engine.dialect.name == "postgresql" else None

    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended(:lock_key, 0))"
                ),
                {"lock_key": "advisor24:staging:core-baseline"},
            )
        inspector = inspect(connection)
        if inspector.has_table(BASELINE_TABLE_NAME, schema=schema):
            rows = connection.execute(
                select(
                    _baseline_table.c.version,
                    _baseline_table.c.metadata_sha256,
                )
            ).all()
            if (
                len(rows) != 1
                or rows[0].version != BASELINE_VERSION
                or re.fullmatch(r"[a-f0-9]{64}", rows[0].metadata_sha256) is None
            ):
                raise BootstrapError(
                    "baseline marker is invalid; no repair attempted"
                )
            issues = schema_issues(connection, metadata)
            if issues:
                raise BootstrapError(
                    "baseline schema drift detected; no DDL attempted: "
                    + "; ".join(issues[:20])
                )
            return {
                "status": "already_initialized",
                "baseline_metadata_sha256": rows[0].metadata_sha256,
                "current_metadata_sha256": fingerprint,
                **metadata_counts(metadata),
            }

        if _has_user_objects(connection):
            raise BootstrapError(
                "database is not empty and has no baseline marker; refusing to alter it"
            )

        metadata.create_all(connection, checkfirst=True)
        _baseline_table.create(connection)
        connection.execute(
            insert(_baseline_table).values(
                version=BASELINE_VERSION,
                metadata_sha256=fingerprint,
                approval_reference=approval,
            )
        )
        issues = schema_issues(connection, metadata)
        if issues:
            raise BootstrapError(
                "created schema failed verification; transaction rolled back: "
                + "; ".join(issues[:20])
            )

    return {
        "status": "initialized",
        "baseline_metadata_sha256": fingerprint,
        "current_metadata_sha256": fingerprint,
        **metadata_counts(metadata),
    }


def _load_runtime(env_file: Path):
    values = parse_env_file(env_file)
    raw_url = values.get("DATABASE_URL", "")
    url = validate_staging_url(raw_url)
    passfile = values.get("PGPASSFILE") or os.environ.get("PGPASSFILE", "")
    if not passfile:
        raise BootstrapError("PGPASSFILE must be configured outside the release")
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    os.environ["PGPASSFILE"] = str(validate_passfile(passfile))
    os.environ.setdefault("ADVISOR24_AUTO_SCHEMA", "0")
    metadata = load_core_metadata()
    from core.db import engine

    return engine, metadata


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--plan", action="store_true")
    actions.add_argument("--apply", action="store_true")
    parser.add_argument("--approval", default="")
    args = parser.parse_args(argv)

    engine = None
    try:
        engine, metadata = _load_runtime(args.env_file)
        if args.plan:
            result = plan_baseline(engine, metadata)
        else:
            result = apply_baseline(engine, metadata, args.approval)
        print(json.dumps(result, sort_keys=True))
        return 0
    except BootstrapError as exc:
        print(f"BASELINE BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (OSError, SQLAlchemyError) as exc:
        print(
            f"BASELINE FAILED: {type(exc).__name__}; verify only the isolated staging database",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
