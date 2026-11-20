"""Deterministic mocked smoke test for advisor -> central reporter events."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

# Set the isolated database before importing any project module or DB engine.
_TEST_DB_DIR = tempfile.TemporaryDirectory(prefix="advisor24-reporter-events-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TEST_DB_DIR.name) / 'events.sqlite').as_posix()}"
os.environ["REPORTER_BACKUP_DIR"] = str(Path(_TEST_DB_DIR.name) / "backups")
from cryptography.fernet import Fernet
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.db import engine, init_db, session_scope
from core.models import BaleOwnerIdentity, Owner, ReporterBot, ReporterDeliveryLog, Tenant
from core.reporter import capture_reporter_start
from core.security import encrypt_token, hash_password
import core.reporter as reporter_module
from bot.leads import notify_admins


class FakeReporterClient:
    sent: list[tuple[str, str]] = []
    fail_next = False

    async def send_message(self, chat_id, text, **_kwargs):
        if self.fail_next:
            type(self).fail_next = False
            raise RuntimeError("temporary reporter outage")
        self.sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


def main() -> None:
    if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (Path(_TEST_DB_DIR.name) / "events.sqlite").resolve():
        raise RuntimeError("Refusing to test against a non-isolated database")
    init_db()
    ids = {"owner": "event-smoke-owner", "owner-b": "event-smoke-owner-b",
           "tenant": "event_smoke_a", "tenant-b": "event_smoke_b"}
    with session_scope() as db:
        owner = Owner(username=ids["owner"], display_name="Event Owner", password_hash=hash_password("x"), role="owner")
        owner_b = Owner(username=ids["owner-b"], display_name="Event Owner B", password_hash=hash_password("x"), role="owner")
        db.add_all([owner, owner_b]); db.flush()
        tenant = Tenant(bot_id=ids["tenant"], display_name="A", bot_type="advisor", environment="test", execution_mode="central", status="active", owner_id=owner.id, config_json="{}")
        tenant_b = Tenant(bot_id=ids["tenant-b"], display_name="B", bot_type="advisor", environment="test", execution_mode="central", status="active", owner_id=owner_b.id, config_json="{}")
        db.add_all([tenant, tenant_b]); db.flush()
        db.add_all([
            BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner.id, bale_user_id="event-user-a", bale_chat_id=None, status="verified", verification_method="admin_mapping", verified_by=owner.id),
            BaleOwnerIdentity(tenant_id=tenant_b.id, owner_id=owner_b.id, bale_user_id="event-user-b", bale_chat_id="chat-b", status="verified", verification_method="admin_mapping", verified_by=owner_b.id),
        ])
        db.flush()
        reporter = db.scalar(__import__("sqlalchemy").select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        original_reporter = None
        if reporter is None:
            reporter = ReporterBot(singleton_key="central", bale_bot_id="mock-reporter", token_ciphertext=encrypt_token("fixture"), status="active", connection_status="verified")
            db.add(reporter)
        else:
            original_reporter = (reporter.token_ciphertext, reporter.status, reporter.connection_status, reporter.bale_bot_id, reporter.username, reporter.display_name)
            reporter.token_ciphertext = encrypt_token("fixture"); reporter.status = "active"; reporter.connection_status = "verified"
        db.flush()
        tenant_id, tenant_b_id = tenant.id, tenant_b.id
        owner_id, owner_b_id = owner.id, owner_b.id

    reporter_module.default_client_factory = lambda _token: FakeReporterClient()
    os.environ["BOT_RUNTIME_ID"] = ids["tenant"]
    assert capture_reporter_start(bale_user_id="event-user-a", bale_chat_id="chat-a", chat_type="private")
    assert capture_reporter_start(bale_user_id="event-user-b", bale_chat_id="chat-b", chat_type="private")
    assert not capture_reporter_start(bale_user_id="event-user-a", bale_chat_id="group-a", chat_type="group")
    assert not asyncio.run(reporter_module.deliver_report(
        tenant_id=tenant_id, event_type="reporter.test", text="unprivileged test",
        idempotency_key="unprivileged-reporter-test",
    ))
    with session_scope() as db:
        reporter = db.scalar(__import__("sqlalchemy").select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        db.add(ReporterDeliveryLog(
            reporter_id=reporter.id, tenant_id=tenant_id, event_type="visit.request",
            status="delivered", payload_text="legacy report", attempts=1,
            idempotency_key="legacy-visit",
        ))
    before_legacy_replay = len(FakeReporterClient.sent)
    assert asyncio.run(notify_admins("do not duplicate", event_type="visit.request", idempotency_key="legacy-visit")) == 1
    assert len(FakeReporterClient.sent) == before_legacy_replay
    assert asyncio.run(notify_admins("visit", event_type="visit.request", idempotency_key="event-visit-a")) == 1
    assert asyncio.run(notify_admins("visit retry", event_type="visit.request", idempotency_key="event-visit-a")) == 1
    assert FakeReporterClient.sent[0][0] == "chat-a" and "visit" in FakeReporterClient.sent[0][1] and "بات منبع" in FakeReporterClient.sent[0][1]
    os.environ["BOT_RUNTIME_ID"] = ids["tenant-b"]
    assert asyncio.run(notify_admins("consult", event_type="consultation.request", idempotency_key="event-consult-b")) == 1
    assert FakeReporterClient.sent[-1][0] == "chat-b" and "consult" in FakeReporterClient.sent[-1][1] and "بات منبع" in FakeReporterClient.sent[-1][1]
    os.environ["BOT_RUNTIME_ID"] = ids["tenant"]
    before_blocked = len(FakeReporterClient.sent)
    assert asyncio.run(notify_admins("search", event_type="property.search", idempotency_key="event-search-blocked")) == 0
    assert len(FakeReporterClient.sent) == before_blocked
    FakeReporterClient.fail_next = True
    assert asyncio.run(notify_admins("retry", event_type="consultation.request", idempotency_key="event-retry")) == 0
    assert asyncio.run(notify_admins("retry", event_type="consultation.request", idempotency_key="event-retry")) == 1

    with session_scope() as db:
        reporter = db.scalar(__import__("sqlalchemy").select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        db.add(ReporterDeliveryLog(
            reporter_id=reporter.id, tenant_id=tenant_id, event_type="property.search",
            status="failed", payload_text="legacy search report", attempts=1,
            idempotency_key="legacy-search-failed",
        ))
    before_retry = len(FakeReporterClient.sent)
    assert asyncio.run(reporter_module.retry_failed_reports()) == 0
    assert len(FakeReporterClient.sent) == before_retry

    with session_scope() as db:
        reporter = db.scalar(__import__("sqlalchemy").select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        log_keys = [
            f"tenant:{tenant_id}:event-visit-a",
            f"tenant:{tenant_b_id}:event-consult-b",
            f"tenant:{tenant_id}:event-retry",
            f"tenant:{tenant_id}:legacy-visit",
        ]
        logs = db.query(ReporterDeliveryLog).filter(ReporterDeliveryLog.idempotency_key.in_(log_keys)).all()
        assert len(logs) == 4 and all(row.status == "delivered" for row in logs)
        identity = db.get(BaleOwnerIdentity, db.query(BaleOwnerIdentity).filter_by(tenant_id=tenant_id).one().id)
        identity_b = db.query(BaleOwnerIdentity).filter_by(tenant_id=tenant_b_id).one()
        db.delete(identity); db.delete(identity_b); db.delete(db.get(Tenant, tenant_id)); db.delete(db.get(Tenant, tenant_b_id))
        db.delete(db.get(Owner, owner_id)); db.delete(db.get(Owner, owner_b_id))
        for row in db.query(ReporterDeliveryLog).filter(
            ReporterDeliveryLog.reporter_id == reporter.id,
            ReporterDeliveryLog.idempotency_key.in_(log_keys + ["legacy-search-failed"]),
        ).all(): db.delete(row)
        if original_reporter is None:
            db.delete(reporter)
        else:
            reporter.token_ciphertext, reporter.status, reporter.connection_status, reporter.bale_bot_id, reporter.username, reporter.display_name = original_reporter
    print("REPORTER_EVENTS_SMOKE: PASS (visit/consult allowlist, private chat capture, isolation, idempotency)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        _TEST_DB_DIR.cleanup()
