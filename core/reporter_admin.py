"""Non-destructive reporter administration and private database backups."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select, text

from .db import engine
from .models import BaleBotIdentity, ReporterBot, Tenant
from .settings import BASE_DIR


def backup_reporter_database() -> Path:
    """Fail closed: no reset without a restorable, non-public backup first."""
    root = Path(os.getenv("REPORTER_BACKUP_DIR", str(BASE_DIR / "runtime_data" / "private_backups"))).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = datetime.now(timezone.utc).strftime("reporter-%Y%m%dT%H%M%S-") + uuid.uuid4().hex[:8]
    if engine.dialect.name == "sqlite":
        source = Path(engine.url.database).resolve()
        target = root / (name + ".sqlite")
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("backup validation failed")
    elif engine.dialect.name == "postgresql":
        target = root / (name + ".dump")
        env = dict(os.environ)
        env.update(PGHOST=engine.url.host or "localhost", PGPORT=str(engine.url.port or 5432),
                   PGUSER=engine.url.username or "", PGPASSWORD=engine.url.password or "",
                   PGDATABASE=engine.url.database or "")
        try:
            subprocess.run(["pg_dump", "--format=custom", "--no-owner", "--file", str(target)],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError("database backup failed") from None
    else:
        raise RuntimeError("unsupported backup database")
    target.chmod(0o600)
    return target


def known_reporter_fixture_ids(db) -> list[int]:
    """Require exact script IDs, source identities, test environment and no token."""
    expected = {"reporter_smoke_tenant": "advisor-smoke-id", "reporter_smoke_tenant_b": "advisor-smoke-id-b"}
    return [tenant.id for tenant, identity in db.execute(
        select(Tenant, BaleBotIdentity).join(BaleBotIdentity, BaleBotIdentity.tenant_id == Tenant.id)
        .where(Tenant.bot_id.in_(expected), Tenant.bot_type == "advisor", Tenant.environment == "test")
    ) if not tenant.token_ciphertext and identity.bale_bot_id == expected[tenant.bot_id]]


def lock_central_reporter(db):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    elif db.get_bind().dialect.name == "postgresql":
        # Serialize even the first registration, when no central row exists yet.
        db.execute(text("SELECT pg_advisory_xact_lock(24002401)"))
    return db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central").with_for_update())


def reset_central_reporter(db, reporter) -> list[str]:
    """Keep the row and its FK history. Archive only proven reporter fixtures."""
    if reporter:
        reporter.token_ciphertext = None
        reporter.bale_bot_id = None
        reporter.username = reporter.display_name = ""
        reporter.connection_status = "not_configured"
        reporter.status = "inactive"
        reporter.verified_at = None
        reporter.last_delivery_at = None
        reporter.last_delivery_status = "never"
        reporter.last_error = None
    archived = []
    for tenant_id in known_reporter_fixture_ids(db):
        tenant = db.get(Tenant, tenant_id)
        if tenant.status != "archived":
            config = json.loads(tenant.config_json or "{}")
            config["reporter_fixture_archived"] = True
            tenant.config_json = json.dumps(config, ensure_ascii=False)
            tenant.status = "archived"
            archived.append(tenant.bot_id)
    return archived
