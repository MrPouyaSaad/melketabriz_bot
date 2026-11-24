"""Isolated schema, publisher-scope and log-sanitization deployment checks."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
temporary = tempfile.TemporaryDirectory(prefix="advisor24-deployment-core-")
os.environ["DATABASE_URL"] = "sqlite:///" + (Path(temporary.name) / "test.sqlite").as_posix()
os.environ["ADVISOR24_AUTO_SCHEMA"] = "1"
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable, CreateIndex
from core import db, models, golden_models, publishing
from core.models import PublishingJob, Tenant, utcnow
from core.app_logging import redact_log_value


def main():
    db.init_db()
    db.validate_schema()
    # PostgreSQL DDL compilation is not a substitute for live DB rehearsal.
    for table in db.Base.metadata.sorted_tables:
        str(CreateTable(table).compile(dialect=postgresql.dialect()))
        for index in table.indexes:
            str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    now = utcnow()
    with db.session_scope() as session:
        a = Tenant(bot_id="scope_a", display_name="A", environment="production")
        b = Tenant(bot_id="scope_b", display_name="B", environment="test")
        session.add_all([a, b])
        session.flush()
        scheduled = [PublishingJob(tenant_id=t.id, status="scheduled", next_run_at=now-timedelta(seconds=1)) for t in (a, b)]
        stale = [PublishingJob(tenant_id=t.id, status="running", lease_expires_at=now-timedelta(seconds=1)) for t in (a, b)]
        session.add_all(scheduled + stale)
        session.flush()
        ids = [j.id for j in scheduled + stale]
    assert publishing._claim_due_jobs(now, 10, bot_ids={"scope_a"})[0][0] == ids[0]
    assert publishing.recover_stale_claims(now, bot_ids={"scope_a"}) == 1
    def no_network(_):
        raise AssertionError("No client may be created for an empty scope")
    assert asyncio.run(publishing.process_due_jobs(now=now, bot_ids=set(), client_factory=no_network)) == 0
    with db.session_scope() as session:
        assert session.get(PublishingJob, ids[1]).status == "scheduled"
        assert session.get(PublishingJob, ids[3]).status == "running"
    raw = "https://example.com/app?launch=challenge-private 123456:secret-token-value cookie=session-private"
    safe = redact_log_value(raw)
    assert all(secret not in safe for secret in ("challenge-private", "secret-token-value", "session-private"))
    # AUTO_SCHEMA=0 validates only, even for a missing column/table.
    from sqlalchemy import text
    with db.engine.begin() as connection:
        connection.execute(text('DROP TABLE platform_administrators'))
    db.AUTO_SCHEMA = False
    try:
        db.init_db()
    except RuntimeError as exc:
        assert "platform_administrators" in str(exc)
    else:
        raise AssertionError("Missing schema must stop startup")
    from sqlalchemy import inspect
    assert not inspect(db.engine).has_table("platform_administrators")
    print("DEPLOYMENT_CORE: PASS (PostgreSQL DDL compile, scoped claims/recovery, empty dispatch, no startup DDL, sanitization)")


if __name__ == "__main__":
    try:
        main()
    finally:
        db.engine.dispose()
        temporary.cleanup()
