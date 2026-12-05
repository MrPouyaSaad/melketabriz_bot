"""Grant the staging runtime role DML access without schema or migration control."""
from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.bootstrap_staging_postgres import (
    BootstrapError,
    parse_env_file,
    validate_passfile,
    validate_staging_url,
)


ADMIN_ROLE = "advisor24_staging_admin"
APP_ROLE = "advisor24_staging"
DATABASE = "advisor24_staging"
CONTROL_TABLES = ("advisor24_schema_baseline", "advisor24_schema_migrations")
REHEARSAL_DATABASE_PATTERN = re.compile(
    r"^advisor24_staging_rehearsal_(?:source|restore)_[0-9a-f]{12}$"
)


def is_allowed_staging_database(database: str) -> bool:
    return database == DATABASE or REHEARSAL_DATABASE_PATTERN.fullmatch(database) is not None


def validate_runtime_role(
    role: Mapping[str, object] | None, membership_count: int
) -> None:
    if role is None or not role["rolcanlogin"] or any(
        role[column]
        for column in (
            "rolsuper",
            "rolcreatedb",
            "rolcreaterole",
            "rolreplication",
            "rolbypassrls",
        )
    ):
        raise BootstrapError(
            "the staging runtime role must exist, allow login, and have no administrative attributes"
        )
    if membership_count:
        raise BootstrapError(
            "the staging runtime role must not inherit privileges from other roles"
        )


def staging_access_plan(connection) -> dict:
    identity = connection.execute(
        text(
            "SELECT current_database() AS database, current_user AS role, "
            "(SELECT pg_get_userbyid(datdba) FROM pg_database "
            " WHERE datname = current_database()) AS owner"
        )
    ).mappings().one()
    if (
        not is_allowed_staging_database(identity["database"])
        or identity["role"] != ADMIN_ROLE
        or identity["owner"] != ADMIN_ROLE
    ):
        raise BootstrapError("connection identity is not the isolated staging migration owner")
    database = identity["database"]

    role = connection.execute(
        text(
            "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
            "rolreplication, rolbypassrls "
            "FROM pg_roles WHERE rolname = :role"
        ),
        {"role": APP_ROLE},
    ).mappings().first()
    membership_count = connection.execute(
        text(
            "SELECT count(*) FROM pg_auth_members "
            "WHERE member = (SELECT oid FROM pg_roles WHERE rolname = :role)"
        ),
        {"role": APP_ROLE},
    ).scalar_one()
    validate_runtime_role(role, int(membership_count))

    preparer = connection.dialect.identifier_preparer
    quoted_tables = ", ".join(
        f"public.{preparer.quote(table)}" for table in CONTROL_TABLES
    )
    present = connection.execute(
        text(
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename IN ('advisor24_schema_baseline', "
            "'advisor24_schema_migrations')"
        )
    ).scalar_one()
    if present != len(CONTROL_TABLES):
        raise BootstrapError("run the baseline and additive migrations before granting app access")

    table_count = connection.execute(
        text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
    ).scalar_one()
    runtime_owned_tables = connection.execute(
        text(
            "SELECT count(*) FROM pg_tables "
            "WHERE schemaname = 'public' AND tableowner = :role"
        ),
        {"role": APP_ROLE},
    ).scalar_one()
    runtime_owned_sequences = connection.execute(
        text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_roles r ON r.oid = c.relowner "
            "WHERE n.nspname = 'public' AND c.relkind = 'S' AND r.rolname = :role"
        ),
        {"role": APP_ROLE},
    ).scalar_one()
    runtime_owns_schema = connection.execute(
        text(
            "SELECT n.nspowner = r.oid FROM pg_namespace n "
            "JOIN pg_roles r ON r.rolname = :role WHERE n.nspname = 'public'"
        ),
        {"role": APP_ROLE},
    ).scalar_one()
    sequence_count = connection.execute(
        text("SELECT count(*) FROM pg_sequences WHERE schemaname = 'public'")
    ).scalar_one()
    access = connection.execute(
        text(
            "SELECT has_schema_privilege(:role, 'public', 'USAGE') AS schema_usage, "
            "has_schema_privilege(:role, 'public', 'CREATE') AS schema_create, "
            "has_database_privilege(:role, current_database(), 'CREATE') AS database_create, "
            "(has_table_privilege(:role, 'public.advisor24_schema_baseline', 'SELECT') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_baseline', 'INSERT') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_baseline', 'UPDATE') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_baseline', 'DELETE')) "
            "AS baseline_access, "
            "(has_table_privilege(:role, 'public.advisor24_schema_migrations', 'SELECT') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_migrations', 'INSERT') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_migrations', 'UPDATE') "
            " OR has_table_privilege(:role, 'public.advisor24_schema_migrations', 'DELETE')) "
            "AS ledger_access, "
            "(SELECT count(*) FROM pg_tables t WHERE t.schemaname = 'public' "
            "AND t.tablename NOT IN ('advisor24_schema_baseline', "
            "'advisor24_schema_migrations') AND NOT ("
            "has_table_privilege(:role, quote_ident(t.schemaname) || '.' || quote_ident(t.tablename), 'SELECT') "
            "AND has_table_privilege(:role, quote_ident(t.schemaname) || '.' || quote_ident(t.tablename), 'INSERT') "
            "AND has_table_privilege(:role, quote_ident(t.schemaname) || '.' || quote_ident(t.tablename), 'UPDATE') "
            "AND has_table_privilege(:role, quote_ident(t.schemaname) || '.' || quote_ident(t.tablename), 'DELETE'))) "
            "AS tables_without_dml, "
            "(SELECT count(*) FROM pg_sequences s WHERE s.schemaname = 'public' "
            "AND NOT (has_sequence_privilege(:role, quote_ident(s.schemaname) || '.' || quote_ident(s.sequencename), 'USAGE') "
            "AND has_sequence_privilege(:role, quote_ident(s.schemaname) || '.' || quote_ident(s.sequencename), 'SELECT') "
            "AND has_sequence_privilege(:role, quote_ident(s.schemaname) || '.' || quote_ident(s.sequencename), 'UPDATE'))) "
            "AS sequences_without_access"
        ),
        {"role": APP_ROLE},
    ).mappings().one()
    return {
        "database": database,
        "runtime_role_memberships": int(membership_count),
        "table_count": table_count,
        "sequence_count": sequence_count,
        "runtime_owned_tables": runtime_owned_tables,
        "runtime_owned_sequences": runtime_owned_sequences,
        "runtime_owns_schema": bool(runtime_owns_schema),
        "schema_usage": bool(access["schema_usage"]),
        "schema_create": bool(access["schema_create"]),
        "database_create": bool(access["database_create"]),
        "baseline_access": bool(access["baseline_access"]),
        "migration_ledger_access": bool(access["ledger_access"]),
        "tables_without_dml": int(access["tables_without_dml"]),
        "sequences_without_access": int(access["sequences_without_access"]),
        "control_identifiers": quoted_tables,
    }


def apply_staging_grants(connection) -> None:
    state = staging_access_plan(connection)
    if (
        state["runtime_owned_tables"]
        or state["runtime_owned_sequences"]
        or state["runtime_owns_schema"]
    ):
        raise BootstrapError(
            "runtime role owns schema objects; transfer ownership manually before granting"
        )

    quote = connection.dialect.identifier_preparer.quote
    app_role = quote(APP_ROLE)
    admin_role = quote(ADMIN_ROLE)
    database = quote(state["database"])
    statements = (
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"REVOKE CREATE ON SCHEMA public FROM {app_role}",
        f"REVOKE CREATE ON DATABASE {database} FROM {app_role}",
        f"GRANT CONNECT ON DATABASE {database} TO {app_role}",
        f"GRANT USAGE ON SCHEMA public TO {app_role}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
        f"TO {app_role}",
        f"REVOKE ALL PRIVILEGES ON TABLE {state['control_identifiers']} FROM {app_role}",
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public "
        f"TO {app_role}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE "
        f"{admin_role} IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES "
        f"TO {app_role}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE "
        f"{admin_role} IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES "
        f"TO {app_role}",
    )
    for statement in statements:
        connection.exec_driver_sql(statement)


def _load_engine(env_file: Path) -> Engine:
    values = parse_env_file(env_file)
    url = validate_staging_url(values.get("DATABASE_URL", ""))
    passfile_value = values.get("PGPASSFILE", "") or os.environ.get("PGPASSFILE", "")
    if not passfile_value:
        raise BootstrapError("PGPASSFILE must be configured outside the release")
    os.environ["PGPASSFILE"] = str(validate_passfile(passfile_value))
    return create_engine(url, connect_args={"connect_timeout": 3}, pool_pre_ping=True)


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
        if args.apply and (
            not args.approval.strip().startswith("staging:")
            or len(args.approval.strip()) > 120
        ):
            raise BootstrapError("apply requires an explicit staging:<change-id> reference")
        engine = _load_engine(args.env_file)
        context = engine.begin() if args.apply else engine.connect()
        with context as connection:
            if args.apply:
                apply_staging_grants(connection)
            result = staging_access_plan(connection)
            if args.apply and (
                not result["schema_usage"]
                or result["schema_create"]
                or result["database_create"]
                or result["baseline_access"]
                or result["migration_ledger_access"]
                or result["runtime_owned_tables"]
                or result["runtime_owned_sequences"]
                or result["runtime_owns_schema"]
                or result["runtime_role_memberships"]
                or result["tables_without_dml"]
                or result["sequences_without_access"]
            ):
                raise BootstrapError("staging runtime privilege verification failed")
            result["status"] = "granted" if args.apply else "plan"
            print(json.dumps(result, sort_keys=True))
        return 0
    except BootstrapError as exc:
        print(f"STAGING GRANTS BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (OSError, SQLAlchemyError) as exc:
        print(
            f"STAGING GRANTS FAILED: {type(exc).__name__}; verify only the isolated staging database",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
