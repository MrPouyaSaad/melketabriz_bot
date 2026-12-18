"""Rehearse empty-database staging migrations, synthetic compatibility, and restore."""
from __future__ import annotations

import argparse
import configparser
from contextlib import closing
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile

import psycopg
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.bootstrap_staging_postgres import (
    BootstrapError,
    apply_baseline,
    load_core_metadata,
    schema_issues,
    validate_passfile,
)


SERVICE = "advisor24-staging-admin"
ADMIN_USER = "advisor24_staging_admin"
HOST = "127.0.0.1"
PORT = 55432


class RehearsalError(RuntimeError):
    pass


def validate_service_files() -> tuple[Path, Path, Path, Path]:
    service_file_value = os.environ.get("PGSERVICEFILE", "")
    passfile_value = os.environ.get("PGPASSFILE", "")
    if not service_file_value or not passfile_value:
        raise RehearsalError("PGSERVICEFILE and PGPASSFILE must be set outside the release")
    service_file = Path(service_file_value).expanduser().resolve()
    if not service_file.is_file():
        raise RehearsalError("PGSERVICEFILE is missing")
    try:
        service_file.relative_to(ROOT)
    except ValueError:
        pass
    else:
        raise RehearsalError("PGSERVICEFILE must be stored outside the release tree")
    passfile = validate_passfile(passfile_value)

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(service_file, encoding="utf-8")
    except (OSError, configparser.Error) as exc:
        raise RehearsalError("PGSERVICEFILE could not be read") from exc
    if not parser.has_section(SERVICE):
        raise RehearsalError("the isolated staging admin service is not configured")
    section = parser[SERVICE]
    if (
        section.get("host") != HOST
        or section.get("port") != str(PORT)
        or section.get("user") != ADMIN_USER
        or section.get("dbname") != "postgres"
        or section.get("hostaddr")
        or section.get("password")
    ):
        raise RehearsalError("the admin service must target the staging loopback listener")

    pg_dump = shutil.which("pg_dump")
    pg_restore = shutil.which("pg_restore")
    if not pg_dump or not pg_restore:
        raise RehearsalError("pg_dump and pg_restore must be installed before rehearsal")
    return service_file, passfile, Path(pg_dump), Path(pg_restore)


def _admin_connection():
    connection = psycopg.connect(
        service=SERVICE,
        dbname="postgres",
        connect_timeout=3,
        autocommit=True,
    )
    info = connection.info
    if info.host != HOST or info.port != PORT or info.user != ADMIN_USER:
        connection.close()
        raise RehearsalError("connected PostgreSQL identity differs from the staging allowlist")
    return connection


def _create_database(admin, name: str) -> None:
    if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
        raise RehearsalError("generated rehearsal database name already exists")
    admin.execute(
        sql.SQL("CREATE DATABASE {} OWNER {}").format(
            sql.Identifier(name), sql.Identifier(ADMIN_USER)
        )
    )


def _drop_database(admin, name: str, created: set[str]) -> None:
    if name not in created:
        return
    if not name.startswith("advisor24_staging_rehearsal_"):
        raise RehearsalError("refusing cleanup outside generated rehearsal database names")
    admin.execute(
        sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    )


def _test_database_url(name: str) -> URL:
    return URL.create(
        "postgresql+psycopg",
        database=name,
        query={"service": SERVICE},
    )


def _run_client(command: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RehearsalError(
            f"{Path(command[0]).name} failed with exit code {result.returncode}; "
            "captured output withheld"
        )


def _exercise_ai_chat(path: Path, folder: Path) -> None:
    from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
    from ai_chat.core.ai_chat_store import ChatStore, central_available

    store = ChatStore(path)
    migrate(path, target=len(MIGRATIONS))
    migrate(path, target=len(MIGRATIONS))
    with store.connect() as database:
        if not central_available(database):
            raise RehearsalError("central AI Chat schema is incomplete")
        versions = database.execute(
            "SELECT version FROM chat_schema_versions ORDER BY version"
        ).fetchall()
        if [row[0] for row in versions] != list(range(1, len(MIGRATIONS) + 1)):
            raise RehearsalError("AI Chat migrations did not reach the current version")
        database.execute(
            "CREATE TABLE rehearsal_backup_probe (value TEXT NOT NULL)"
        )
        database.execute(
            "INSERT INTO rehearsal_backup_probe(value) VALUES ('synthetic-staging-only')"
        )

    backup_path = folder / "ai-chat-backup.sqlite3"
    restored_path = folder / "ai-chat-restored.sqlite3"
    with closing(sqlite3.connect(path)) as source, closing(
        sqlite3.connect(backup_path)
    ) as backup:
        source.backup(backup)
    with closing(sqlite3.connect(backup_path)) as backup, closing(
        sqlite3.connect(restored_path)
    ) as restored:
        backup.backup(restored)
        result = restored.execute(
            "SELECT value FROM rehearsal_backup_probe"
        ).fetchone()
    if result != ("synthetic-staging-only",):
        raise RehearsalError("AI Chat SQLite backup/restore verification failed")


def run_rehearsal() -> None:
    service_file, passfile, pg_dump, pg_restore = validate_service_files()
    os.environ["PGSERVICEFILE"] = str(service_file)
    os.environ["PGPASSFILE"] = str(passfile)
    os.environ["PGSERVICE"] = SERVICE

    token = secrets.token_hex(6)
    source_name = f"advisor24_staging_rehearsal_source_{token}"
    restore_name = f"advisor24_staging_rehearsal_restore_{token}"
    created: set[str] = set()
    engines = []
    admin = None
    results: list[str] = []

    try:
        admin = _admin_connection()
        permissions = admin.execute(
            "SELECT rolsuper, rolcreatedb FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        if permissions is None or permissions[0] or not permissions[1]:
            raise RehearsalError(
                "rehearsal requires a non-superuser migration role with temporary CREATEDB"
            )
        _create_database(admin, source_name)
        created.add(source_name)

        app_url = _test_database_url(source_name)
        os.environ["DATABASE_URL"] = app_url.render_as_string(hide_password=False)
        os.environ["ADVISOR24_AUTO_SCHEMA"] = "0"
        metadata = load_core_metadata()
        from core.db import engine as app_engine
        from core.org_core import (
            ORG_ID,
            Mission,
            OrgBase,
            Organization,
            migrate_org_core,
        )
        from sqlalchemy.orm import Session

        engines.append(app_engine)
        baseline = apply_baseline(
            app_engine, metadata, f"staging:synthetic-rehearsal-{token}"
        )
        results.append(f"core baseline: {baseline['status']}")

        migration_env = Path(tempfile.gettempdir()) / f"advisor24-migrate-{token}.env"
        migration_env.write_text(f"PGSERVICE={SERVICE}\n", encoding="utf-8")
        try:
            from deploy import migrate as pg_migrations

            plan = pg_migrations.plan(migration_env, ROOT / "deploy", source_name)
            if plan["changed"] or not plan["pending"]:
                raise RehearsalError("unexpected additive migration plan for an empty database")
            applied = pg_migrations.apply(
                migration_env,
                ROOT / "deploy",
                f"staging:synthetic-rehearsal-{token}",
                source_name,
            )
            repeated = pg_migrations.apply(
                migration_env,
                ROOT / "deploy",
                f"staging:synthetic-rehearsal-{token}",
                source_name,
            )
            if applied["pending"] or applied["changed"] or repeated["pending"] or repeated["changed"]:
                raise RehearsalError("additive migration rerun was not a no-op")
            results.append(f"PostgreSQL additive migrations: PASS ({len(plan['pending'])} applied; rerun clean)")
        finally:
            migration_env.unlink(missing_ok=True)

        migrate_org_core(app_engine)
        migrate_org_core(app_engine)
        with Session(app_engine) as session, session.begin():
            org = session.get(Organization, ORG_ID)
            if org is None or org.owner_id is not None:
                raise RehearsalError("staging organization unexpectedly has a bound owner")
            synthetic_mission_id = f"rehearsal{token}"
            synthetic_mission = Mission(
                id=synthetic_mission_id,
                organization_id=ORG_ID,
                assignee="CEO",
                title="Synthetic schema rehearsal",
                brief="Synthetic staging-only row for backup verification",
                status="queued",
                revision=1,
            )
            session.add(synthetic_mission)
            session.flush()
        results.append("organization identity and synthetic CEO mission: PASS")

        from divar_collector.store import Store as DivarStore
        from intelligence.store import Store as AnalyticsStore

        divar_store = DivarStore(str(app_url))
        analytics_store = AnalyticsStore(str(app_url))
        try:
            divar_store.migrate()
            divar_store.migrate()
            analytics_store.migrate()
            analytics_store.migrate()
        finally:
            divar_store.close()
            analytics_store.close()

        from divar_collector.models import Base as DivarBase
        from intelligence.models import Base as AnalyticsBase

        from scripts.grant_staging_app_access import (
            apply_staging_grants,
            staging_access_plan,
        )

        with app_engine.begin() as connection:
            apply_staging_grants(connection)
            access = staging_access_plan(connection)
            if (
                not access["schema_usage"]
                or access["schema_create"]
                or access["database_create"]
                or access["baseline_access"]
                or access["migration_ledger_access"]
                or access["tables_without_dml"]
                or access["sequences_without_access"]
            ):
                raise RehearsalError("staging runtime grants failed least-privilege verification")

        with app_engine.connect() as connection:
            metadata_sets = (
                ("core", metadata),
                ("organization", OrgBase.metadata),
                ("Divar", DivarBase.metadata),
                ("analytics", AnalyticsBase.metadata),
            )
            for label, model_metadata in metadata_sets:
                issues = schema_issues(connection, model_metadata)
                if issues:
                    raise RehearsalError(
                        f"{label} PostgreSQL schema verification failed: "
                        + "; ".join(issues[:20])
                    )
            if "reporter_bots" not in metadata.tables:
                raise RehearsalError("Reporter schema is missing")
        results.append(
            "core, organization/CEO, Reporter, Divar, and analytics metadata verification: PASS"
        )
        results.append("runtime PostgreSQL privileges and control-table isolation: PASS")

        with tempfile.TemporaryDirectory(
            prefix=f"advisor24-ai-chat-{token}-"
        ) as ai_chat_folder:
            ai_chat_path = Path(ai_chat_folder) / "chat.sqlite3"
            _exercise_ai_chat(ai_chat_path, Path(ai_chat_folder))
        results.append("AI Chat central SQLite migrations and backup/restore: PASS")

        admin.close()
        admin = None
        restore_admin = _admin_connection()
        try:
            _create_database(restore_admin, restore_name)
        finally:
            restore_admin.close()
        created.add(restore_name)
        dump_path = Path(tempfile.gettempdir()) / f"advisor24-pg-{token}.dump"
        try:
            client_env = os.environ.copy()
            service_dsn = f"service={SERVICE} dbname={source_name}"
            restore_dsn = f"service={SERVICE} dbname={restore_name}"
            _run_client(
                [
                    str(pg_dump),
                    "--dbname",
                    service_dsn,
                    "--format=custom",
                    "--no-owner",
                    "--file",
                    str(dump_path),
                ],
                client_env,
            )
            _run_client(
                [
                    str(pg_restore),
                    "--exit-on-error",
                    "--no-owner",
                    "--no-privileges",
                    "--single-transaction",
                    "--dbname",
                    restore_dsn,
                    str(dump_path),
                ],
                client_env,
            )
            restored_engine = create_engine(_test_database_url(restore_name), pool_pre_ping=True)
            engines.append(restored_engine)
            with restored_engine.connect() as connection:
                restored_title = connection.execute(
                    text("SELECT title FROM org_missions WHERE id = :mission_id"),
                    {"mission_id": synthetic_mission_id},
                ).scalar_one()
                if restored_title != "Synthetic schema rehearsal":
                    raise RehearsalError("PostgreSQL backup restore data verification failed")
                for label, model_metadata in metadata_sets:
                    if schema_issues(connection, model_metadata):
                        raise RehearsalError(
                            f"PostgreSQL restored {label} schema verification failed"
                        )
        finally:
            if dump_path.exists():
                dump_path.unlink()
        results.append("PostgreSQL pg_dump/pg_restore into a fresh synthetic DB: PASS")

        for result in results:
            print(f"PASS: {result}")
    finally:
        for engine in engines:
            engine.dispose()
        if admin is None and created:
            admin = _admin_connection()
        if admin is not None:
            try:
                _drop_database(admin, restore_name, created)
            finally:
                try:
                    _drop_database(admin, source_name, created)
                finally:
                    admin.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run",
        action="store_true",
        help="explicitly create and clean up uniquely named synthetic staging databases",
    )
    args = parser.parse_args(argv)
    if not args.run:
        parser.error("use --run only after confirming the isolated staging service files")
    try:
        run_rehearsal()
        return 0
    except (
        BootstrapError,
        RehearsalError,
        OSError,
        psycopg.Error,
        SQLAlchemyError,
        RuntimeError,
    ) as exc:
        print(f"STAGING POSTGRES REHEARSAL FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
