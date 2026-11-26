"""Mocked regression smoke test for the platform-level reporter."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

# Never allow this destructive smoke scenario to touch the configured database.
_TEST_DB_DIR = tempfile.TemporaryDirectory(prefix="advisor24-reporter-smoke-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TEST_DB_DIR.name) / 'reporter.sqlite').as_posix()}"
os.environ["REPORTER_BACKUP_DIR"] = str(Path(_TEST_DB_DIR.name) / "backups")
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apps.web.main as web  # noqa: E402
import core.reporter as reporter_module  # noqa: E402
from core.bale import BotVerification  # noqa: E402
from core.app_logging import shutdown_database_logs  # noqa: E402
from core.db import engine, init_db, session_scope  # noqa: E402
from core.models import BaleOwnerIdentity, BaleBotIdentity, Owner, ReporterBot, ReporterDeliveryLog, Tenant  # noqa: E402
from core.security import hash_password  # noqa: E402


BOT_ID = "reporter_smoke_tenant"
BOT_B_ID = "reporter_smoke_tenant_b"
ADMIN = "reporter-smoke-admin"
OWNER = "reporter-smoke-owner"
OWNER_B = "reporter-smoke-owner-b"


async def fake_verify(token: str, **_kwargs) -> BotVerification:
    if token == "bad-reporter-token":
        return BotVerification(False, "invalid_token", "invalid")
    return BotVerification(True, "verified", "ok", "reporter-bale-id", "central_reporter", "Central Reporter")


class FakeClient:
    sent: list[tuple[str, str]] = []

    async def send_message(self, chat_id, text, **_kwargs):
        self.sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


def main() -> None:
    if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (Path(_TEST_DB_DIR.name) / "reporter.sqlite").resolve():
        raise RuntimeError("Refusing to test against a non-isolated database")
    init_db()
    web.verify_token = fake_verify
    web._ensure_builtin_bots  # keep the test importing the real panel path
    with session_scope() as db:
        admin = db.scalar(select(Owner).where(Owner.username == ADMIN))
        if admin is None:
            admin = Owner(username=ADMIN, display_name="Reporter Smoke", password_hash=hash_password("reporter-smoke-password"), role="superadmin")
            db.add(admin)
            db.flush()
        owner_account = db.scalar(select(Owner).where(Owner.username == OWNER))
        if owner_account is None:
            owner_account = Owner(username=OWNER, display_name="Reporter Owner", password_hash=hash_password("reporter-owner-password"), role="owner")
            db.add(owner_account)
            db.flush()
        owner_b = db.scalar(select(Owner).where(Owner.username == OWNER_B))
        if owner_b is None:
            owner_b = Owner(username=OWNER_B, display_name="Reporter Owner B", password_hash=hash_password("reporter-owner-b-password"), role="owner")
            db.add(owner_b)
            db.flush()
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == BOT_ID))
        if tenant is None:
            tenant = Tenant(bot_id=BOT_ID, display_name="Reporter Smoke Tenant", bot_type="advisor", environment="test", execution_mode="central", status="active", config_json=json.dumps({"bot_type": "advisor", "environment": "test"}))
            db.add(tenant)
            db.flush()
        tenant.owner_id = owner_account.id
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        if identity is None:
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="advisor-smoke-id", username="advisor_smoke", display_name="Advisor Smoke"))
        owner_identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
        if owner_identity is None:
            db.add(BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner_account.id, bale_user_id="owner-user-smoke", bale_chat_id="owner-chat-smoke", status="verified", verification_method="superadmin_mapping", verified_by=admin.id))
        tenant_b = db.scalar(select(Tenant).where(Tenant.bot_id == BOT_B_ID))
        if tenant_b is None:
            tenant_b = Tenant(bot_id=BOT_B_ID, display_name="Reporter Smoke Tenant B", bot_type="advisor", environment="test", execution_mode="central", status="active", owner_id=owner_b.id, config_json=json.dumps({"bot_type": "advisor", "environment": "test"}))
            db.add(tenant_b)
            db.flush()
        tenant_b.owner_id = owner_b.id
        if db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant_b.id)) is None:
            db.add(BaleBotIdentity(tenant_id=tenant_b.id, bale_bot_id="advisor-smoke-id-b", username="advisor_smoke_b", display_name="Advisor Smoke B"))
        if db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant_b.id)) is None:
            db.add(BaleOwnerIdentity(tenant_id=tenant_b.id, owner_id=owner_b.id, bale_user_id="owner-user-smoke-b", bale_chat_id="owner-chat-smoke-b", status="verified", verification_method="superadmin_mapping", verified_by=admin.id))
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if reporter:
            for log in db.scalars(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key.in_(["reporter-smoke-1", "reporter-smoke-2"]))).all():
                db.delete(log)
            reporter.status = "inactive"
            reporter.token_ciphertext = None
            reporter.bale_bot_id = None

    from apps.web.main import app
    with TestClient(app) as client:
        assert client.get("/admin/reporter").status_code == 401
        assert client.post("/api/login", json={"username": ADMIN, "password": "reporter-smoke-password"}).status_code == 200
        page = client.get("/admin/reporter")
        assert page.status_code == 200 and "بات گزارشگر مرکزی" in page.text and "توکن" in page.text
        assert "fixture-token" not in page.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        failed = client.post("/api/admin/reporter/token", data={"token": "bad-reporter-token", "csrf_token": csrf}, follow_redirects=False)
        assert failed.status_code == 303 and "invalid_token" in failed.headers["location"]
        ok = client.post("/api/admin/reporter/token", data={"token": "reporter-secret-token", "csrf_token": csrf}, follow_redirects=False)
        assert ok.status_code == 303
        with session_scope() as db:
            central = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
            assert central and central.status == "active" and central.token_ciphertext != "reporter-secret-token"
            assert "reporter-secret-token" not in central.token_ciphertext
        duplicate = client.post("/api/admin/reporter/token", data={"token": "reporter-secret-token", "csrf_token": csrf}, follow_redirects=False)
        assert duplicate.status_code == 409
        client.post("/api/logout")
        assert client.post("/api/login", json={"username": OWNER, "password": "reporter-owner-password"}).status_code == 200
        assert client.get("/admin/reporter").status_code == 403
        assert client.get("/api/admin/reporter").status_code == 403

    reporter_module.default_client_factory = lambda _token: FakeClient()
    assert reporter_module.capture_reporter_start(bale_user_id="owner-user-smoke", bale_chat_id="owner-chat-smoke")
    assert reporter_module.capture_reporter_start(bale_user_id="owner-user-smoke-b", bale_chat_id="owner-chat-smoke-b")
    delivered = asyncio.run(reporter_module.deliver_report(tenant_id=tenant.id, event_type="visit.request", text="گزارش آزمایشی", idempotency_key="reporter-smoke-1"))
    assert delivered and FakeClient.sent == [("owner-chat-smoke", "🤖 بات منبع: Reporter Smoke Tenant (reporter_smoke_tenant)\nگزارش آزمایشی")]
    delivered_b = asyncio.run(reporter_module.deliver_report(tenant_id=tenant_b.id, event_type="visit.request", text="گزارش آزمایشی B", idempotency_key="reporter-smoke-2"))
    assert delivered_b and FakeClient.sent[-1] == ("owner-chat-smoke-b", "🤖 بات منبع: Reporter Smoke Tenant B (reporter_smoke_tenant_b)\nگزارش آزمایشی B")
    again = asyncio.run(reporter_module.deliver_report(tenant_id=tenant.id, event_type="visit.request", text="نباید تکرار شود", idempotency_key="reporter-smoke-1"))
    assert again and len(FakeClient.sent) == 2

    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        logs = db.scalars(select(ReporterDeliveryLog).where(ReporterDeliveryLog.reporter_id == reporter.id)).all()
        assert reporter.last_delivery_status == "delivered" and len(logs) == 2
        identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
        identity_b = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant_b.id))
        db.delete(identity)
        db.delete(identity_b)
        db.delete(db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)))
        db.delete(db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant_b.id)))
        db.delete(tenant)
        db.delete(tenant_b)
        for log in db.scalars(select(ReporterDeliveryLog).where(ReporterDeliveryLog.reporter_id == reporter.id)).all():
            db.delete(log)
        db.delete(reporter)
        db.delete(owner_account)
        db.delete(owner_b)
        db.delete(admin)
    print("REPORTER_SMOKE: PASS (mocked getMe, singleton, encrypted token, scoped delivery, idempotency)")


if __name__ == "__main__":
    try:
        main()
    finally:
        logging_stopped = shutdown_database_logs(timeout=5.0)
        if any(thread.name == "advisor24-app-log-writer" and thread.is_alive() for thread in threading.enumerate()):
            raise RuntimeError("Reporter smoke logging thread is still alive before SQLite cleanup")
        engine.dispose()
        if not logging_stopped:
            raise RuntimeError("Reporter smoke logging worker did not stop before SQLite cleanup")
        temp_dir = Path(_TEST_DB_DIR.name)
        _TEST_DB_DIR.cleanup()
        if temp_dir.exists():
            raise RuntimeError("Reporter smoke temporary directory was not removed")
