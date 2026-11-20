"""Isolated acceptance tests and optional synthetic UI preview (no live Bale)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WORK = tempfile.TemporaryDirectory(prefix="advisor24-unified-bots-")
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(WORK.name) / 'test.sqlite').as_posix()}",
                  REPORTER_BACKUP_DIR=str(Path(WORK.name) / "backups"),
                  TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
                  APP_BASE_URL="http://127.0.0.1:8104", ADMIN_LOGIN_PATH="/login",
                  ADVISOR24_TEST_TRANSPORT="1",
                  APP_SECRET_KEY="isolated-unified-bots-test-only")

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from apps.web import main as web
from core import reporter as reports
from core.bale import BotVerification, verify_token
from core.db import engine, init_db, session_scope
from core.models import AdminAudit, BaleBotIdentity, BaleOwnerIdentity, BotUser, Order, Owner, ReporterBot, ReporterDeliveryLog, Tenant
from core.reporter_admin import known_reporter_fixture_ids
from core.security import decrypt_token, encrypt_token, hash_password


async def mock_verification(token, **kwargs):
    if token.startswith("invalid"):
        return BotVerification(False, "invalid_token", "invalid")
    if token.startswith("network"):
        return BotVerification(False, "network_error", "unavailable")
    if token.startswith("conflict"):
        return BotVerification(True, "verified", "ok", "99101", "synthetic_advisor", "مشاور نمونه")
    return BotVerification(True, "verified", "ok", "99202", "synthetic_reporter", "گزارشگر نمایشی")


class MockTransport:
    sent = []
    async def send_message(self, chat_id, text):
        self.sent.append(str(chat_id))
    async def aclose(self):
        pass
    async def get_me(self):
        return SimpleNamespace(id=99202, username="synthetic_reporter", first_name="گزارشگر", last_name="", is_bot=True)


def main():
    if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (Path(WORK.name) / "test.sqlite").resolve():
        raise RuntimeError("Refusing to test against a non-isolated database")
    init_db()
    # No historical customer file is read by this entirely synthetic scenario.
    web.backfill_users = lambda db: None
    web.verify_token = mock_verification
    reports.default_client_factory = lambda token: MockTransport()
    with session_scope() as db:
        admin = Owner(username="unified-admin", display_name="مدیر آزمایشی", role="superadmin", password_hash=hash_password("isolated-password"))
        owner = Owner(username="unified-owner", display_name="مشاور آزمایشی", role="owner", password_hash=hash_password("isolated-password"))
        db.add_all([admin, owner]); db.flush()
        advisor = Tenant(bot_id="synthetic_advisor", display_name="مشاور نمونه", owner_id=owner.id, config_json=json.dumps({"advisor_name":"مشاور نمونه", "environment":"production", "execution_mode":"external"}), bot_type="advisor", environment="production", execution_mode="external", status="active", token_ciphertext=encrypt_token("advisor-secret-preserved"))
        sales = Tenant(bot_id="sales_bot", display_name="فروش مشاور ۲۴", bot_type="sales", environment="production", config_json=json.dumps({"bot_type":"sales", "environment":"production"}), token_ciphertext=encrypt_token("sales-secret-preserved"))
        db.add_all([advisor, sales]); db.flush()
        db.add(BaleBotIdentity(tenant_id=advisor.id, bale_bot_id="99101", username="synthetic_advisor", display_name="مشاور نمونه"))
        db.add(BaleOwnerIdentity(tenant_id=advisor.id, owner_id=owner.id, bale_user_id="77101", bale_chat_id="advisor-chat-not-reporter", status="verified", verified_by=admin.id))
        db.add(BotUser(bot_id=advisor.bot_id, bale_user_id="88101", first_name="مشتری آزمایشی"))
        order = Order(bot_id=sales.bot_id, final_amount=300000, status="pending", snapshot_json="{}")
        db.add(order)
        for suffix, identity in (("", "advisor-smoke-id"), ("_b", "advisor-smoke-id-b")):
            fixture = Tenant(bot_id="reporter_smoke_tenant"+suffix, display_name="Reporter Smoke Tenant"+suffix, environment="test", config_json='{"environment":"test"}', bot_type="advisor")
            db.add(fixture); db.flush()
            db.add(BaleBotIdentity(tenant_id=fixture.id, bale_bot_id=identity))
        ambiguous = Tenant(bot_id="reporter_like_legitimate", display_name="Reporter legitimate advisor", bot_type="advisor", environment="test", config_json='{"environment":"test"}', token_ciphertext=encrypt_token("preserve-ambiguous"))
        db.add(ambiguous)
        central = ReporterBot(singleton_key="central", bale_bot_id="reporter-bale-id", username="central_reporter", display_name="Central Reporter", token_ciphertext=encrypt_token("old-fixture-preserve-in-backup"), status="active", connection_status="verified")
        db.add(central); db.flush()
        db.add(ReporterDeliveryLog(reporter_id=central.id, tenant_id=advisor.id, event_type="fixture.event", status="delivered", idempotency_key="historical-fixture", payload_text="historical", created_at=datetime.now(timezone.utc)-timedelta(days=1)))
        db.add(ReporterDeliveryLog(reporter_id=central.id, tenant_id=advisor.id, event_type="fixture.failed", status="failed", idempotency_key="historical-failed", payload_text="do not replay", created_at=datetime.now(timezone.utc)-timedelta(days=1)))
        advisor_id, owner_id = advisor.id, owner.id
        protected_tokens = advisor.token_ciphertext, sales.token_ciphertext, ambiguous.token_ciphertext

    with TestClient(web.app) as client:
        assert client.get("/admin/bots?category=reporter").status_code == 401
        assert client.post("/api/login", json={"username":"unified-admin", "password":"isolated-password"}).status_code == 200
        advisor_page=client.get("/admin/bots?category=advisor&environment=production")
        assert advisor_page.status_code == 200 and "مشاور نمونه" in advisor_page.text
        sales_page=client.get("/admin/bots?category=sales&environment=production")
        assert sales_page.status_code == 200 and "فروش مشاور ۲۴" in sales_page.text and "/admin/orders" in sales_page.text
        test_page=client.get("/admin/bots?category=advisor&environment=test")
        assert "Reporter Smoke Tenant" not in test_page.text and "Reporter legitimate advisor" in test_page.text
        page=client.get("/admin/bots?category=reporter")
        assert "پیکربندی آزمایشی شناسایی شد" in page.text and "ساختگی / تست داخلی" in page.text
        client.cookies.set("advisor24_csrf", "stale-invalid-cookie", domain="testserver.local", path="/")
        page=client.get("/admin/reporter")
        csrf=re.search(r'name="csrf_token" value="([^"]+)"',page.text).group(1)
        assert "advisor24_csrf=" in page.headers.get("set-cookie", "")
        original_backup = web.backup_reporter_database
        def failed_backup():
            raise OSError("simulated backup failure")
        web.backup_reporter_database = failed_backup
        assert client.post("/api/admin/reporter/reset",data={"csrf_token":csrf,"confirmation":"RESET_CENTRAL_REPORTER"}).status_code == 503
        with session_scope() as db:
            assert db.scalar(select(ReporterBot)).token_ciphertext
        web.backup_reporter_database = original_backup
        assert client.post("/api/admin/reporter/reset",data={"csrf_token":"bad", "confirmation":"RESET_CENTRAL_REPORTER"}).status_code == 403
        assert client.post("/api/admin/reporter/reset",data={"csrf_token":csrf}).status_code == 400
        assert client.post("/api/admin/reporter/reset",data={"csrf_token":csrf,"confirmation":"RESET_CENTRAL_REPORTER"},follow_redirects=False).status_code == 303
        assert "هنوز بات گزارشگر ثبت نشده است" in client.get("/admin/reporter").text
        assert "Reporter Smoke Tenant" not in client.get("/dashboard?environment=test").text
        with session_scope() as db:
            central=db.scalar(select(ReporterBot)); assert central and not central.token_ciphertext
            assert db.scalar(select(func.count()).select_from(ReporterDeliveryLog)) == 2
            assert db.scalar(select(func.count()).select_from(Order)) == 1
            assert db.scalar(select(func.count()).select_from(BotUser)) == 1
            assert all(db.get(Tenant,id).status == "archived" for id in known_reporter_fixture_ids(db))
            assert db.scalar(select(Tenant).where(Tenant.bot_id=="synthetic_advisor")).token_ciphertext == protected_tokens[0]
            assert db.scalar(select(Tenant).where(Tenant.bot_id=="sales_bot")).token_ciphertext == protected_tokens[1]
            assert db.scalar(select(Tenant).where(Tenant.bot_id=="reporter_like_legitimate")).token_ciphertext == protected_tokens[2]
            assert db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id==advisor_id)).bale_chat_id == "advisor-chat-not-reporter"
        backup=next((Path(WORK.name)/"backups").glob("*.sqlite"))
        with closing(sqlite3.connect(backup)) as conn:
            assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
            assert conn.execute("select token_ciphertext from reporter_bots").fetchone()[0]
        assert client.post("/api/admin/reporter/reset",data={"csrf_token":csrf,"confirmation":"RESET_CENTRAL_REPORTER"},follow_redirects=False).status_code == 303
        for token,error in (("invalid-reporting-token", "invalid_token"),("network-reporting-token", "network_error")):
            response=client.post("/api/admin/reporter/token",data={"csrf_token":csrf,"token":token},follow_redirects=False)
            assert response.status_code == 303 and error in response.headers["location"]
        oversized = "private-test-token-" * 50
        response = client.post("/api/admin/reporter/token",data={"csrf_token":csrf,"token":oversized},follow_redirects=False)
        assert response.status_code == 303 and oversized not in response.text
        assert client.post("/api/admin/reporter/token",data={"csrf_token":csrf,"token":"conflict-reporting-token"},follow_redirects=False).status_code == 409
        response=client.post("/api/admin/reporter/token",data={"csrf_token":csrf,"token":"synthetic-reporting-secret","label":"آزمایش ایزوله"},follow_redirects=False)
        assert response.status_code == 303
        with session_scope() as db:
            central=db.scalar(select(ReporterBot)); assert decrypt_token(central.token_ciphertext)=="synthetic-reporting-secret"
            assert central.bale_bot_id=="99202" and db.scalar(select(func.count()).select_from(ReporterBot))==1
        assert client.post("/api/admin/reporter/token",data={"csrf_token":csrf,"token":"synthetic-reporting-secret"},follow_redirects=False).status_code == 409
        assert client.post("/api/admin/reporter/verify",data={"csrf_token":csrf},follow_redirects=False).status_code == 303
        assert client.post("/api/admin/reporter/deactivate",data={"csrf_token":csrf},follow_redirects=False).status_code == 303
        assert client.post("/api/admin/reporter/enable",data={"csrf_token":csrf},follow_redirects=False).status_code == 303
        assert not asyncio.run(reports.deliver_report(tenant_id=advisor_id,event_type="consultation.request",text="test",idempotency_key="no-reporter-destination"))
        assert not reports.capture_reporter_start(bale_user_id="unknown",bale_chat_id="unknown")
        assert reports.capture_reporter_start(bale_user_id="77101",bale_chat_id="verified-reporter-chat")
        with session_scope() as db:
            assert db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id==advisor_id)).bale_chat_id == "advisor-chat-not-reporter"
        assert not reports.capture_reporter_start(bale_user_id="77101",bale_chat_id="wrong-old-reporter-chat",expected_reporter_id="previous-reporter")
        assert asyncio.run(reports.deliver_report(tenant_id=advisor_id,event_type="consultation.request",text="test",idempotency_key="verified-destination"))
        assert MockTransport.sent == ["verified-reporter-chat"]
        asyncio.run(reports.retry_failed_reports())
        assert len(MockTransport.sent)==2 and "advisor-chat-not-reporter" not in MockTransport.sent
        response=client.get("/api/admin/reporter")
        assert "synthetic-reporting-secret" not in response.text and "token_ciphertext" not in response.text
        assert "synthetic-reporting-secret" not in client.get("/admin/reporter").text
        assert "پیکربندی قبلی؛ سابقهٔ محفوظ" in client.get("/admin/reporter").text
        assert client.get("/admin/orders?environment=production").status_code==200
        assert client.get("/admin/bots/synthetic_advisor").status_code==200
        client.post("/api/logout")
        assert client.post("/api/login",json={"username":"unified-owner","password":"isolated-password"}).status_code==200
        assert client.get("/admin/reporter").status_code==403
        assert client.get("/admin/bots?category=sales").status_code==403
        for endpoint in ("reset","token","verify","enable","deactivate"):
            assert client.post("/api/admin/reporter/"+endpoint,data={"csrf_token":csrf,"token":"synthetic-reporting-secret","confirmation":"RESET_CENTRAL_REPORTER"}).status_code==403
    assert asyncio.run(verify_token("synthetic", client_factory=lambda token:MockTransport(), require_bot=True)).ok
    class NotABot(MockTransport):
        async def get_me(self):
            return SimpleNamespace(id=99202, is_bot=False)
    assert not asyncio.run(verify_token("synthetic", client_factory=lambda token:NotABot(), require_bot=True)).ok
    print("UNIFIED_BOTS: PASS (categories, preservation, fixture detection, backup/reset/idempotency, getMe, singleton, encryption, CSRF/RBAC, reporter destination, historical retry isolation)")
    if "--serve" in sys.argv:
        import uvicorn
        uvicorn.run(web.app,host="127.0.0.1",port=8104,access_log=False)


if __name__=="__main__":
    try:
        main()
    finally:
        engine.dispose()
        WORK.cleanup()
