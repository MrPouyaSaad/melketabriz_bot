from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from baleRobot import NetworkError, ServerError, Unauthorized

_TEST_DB_DIR = tempfile.TemporaryDirectory(prefix="advisor24-admin-bots-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TEST_DB_DIR.name) / 'test.sqlite').as_posix()}"
os.environ["REPORTER_BACKUP_DIR"] = str(Path(_TEST_DB_DIR.name) / "backups")
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["ADMIN_LOGIN_PATH"] = "/login"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import apps.web.main as web  # noqa: E402
from apps.web.main import app  # noqa: E402
from core.bale import BotVerification, verify_token as real_verify_token  # noqa: E402
from core.db import engine, init_db, session_scope  # noqa: E402
from core.models import BaleBotIdentity, Owner, Tenant  # noqa: E402
from core.security import hash_password  # noqa: E402

SMOKE_BOT_ID = "smoke_sales_bot"


async def fake_verify(token: str) -> BotVerification:
    if token == "invalid-token":
        return BotVerification(False, "invalid_token", "توکن نامعتبر است.")
    if token == "network-token":
        return BotVerification(False, "network_error", "خطای شبکه.")
    identities = {
        "sales-token": ("4001", SMOKE_BOT_ID, "بات فروش آزمایشی"),
        "duplicate-token": ("4001", SMOKE_BOT_ID, "بات فروش آزمایشی"),
        "consultant-token": ("2002", "consultant_demo", "مشاور آزمایشی"),
        "test-token": ("3003", "test_bot", "بات تست آزمایشی"),
    }
    bot_id, username, name = identities.get(token, ("3003", "test_bot", "بات تست آزمایشی"))
    return BotVerification(True, "verified", "اتصال با موفقیت تأیید شد.", bot_id, username, name)


class FakeClient:
    def __init__(self) -> None:
        self.get_me_calls = 0
        self.get_updates_calls = 0

    async def get_me(self):
        self.get_me_calls += 1
        return SimpleNamespace(id=777, username="fake_bot", first_name="Fake", last_name="Bot")

    async def get_updates(self, **_kwargs):
        self.get_updates_calls += 1
        raise AssertionError("connection verification must not start polling")

    async def aclose(self):
        return None


class FailingClient(FakeClient):
    def __init__(self, error):
        super().__init__()
        self.error = error

    async def get_me(self):
        self.get_me_calls += 1
        raise self.error


def main() -> None:
    if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (Path(_TEST_DB_DIR.name) / "test.sqlite").resolve():
        raise RuntimeError("Refusing to test against a non-isolated database")
    import asyncio

    fake_client = FakeClient()
    result = asyncio.run(real_verify_token("any-token", lambda _token: fake_client))
    assert result.ok and result.bale_bot_id == "777" and fake_client.get_me_calls == 1 and fake_client.get_updates_calls == 0
    for error, code in ((Unauthorized("invalid", error_code=401), "invalid_token"), (NetworkError("offline"), "network_error"), (ServerError("down", error_code=503), "bale_unavailable")):
        result = asyncio.run(real_verify_token("any-token", lambda _token, error=error: FailingClient(error)))
        assert not result.ok and result.code == code
    web.verify_token = fake_verify
    init_db()
    with session_scope() as db:
        old_tenant = db.query(Tenant).filter_by(bot_id="consultant_987654321").one_or_none()
        if old_tenant:
            old_identity = db.query(BaleBotIdentity).filter_by(tenant_id=old_tenant.id).one_or_none()
            if old_identity:
                db.delete(old_identity)
            db.delete(old_tenant)
        for username, display_name, password, role in (("smoke-admin", "Smoke Admin", "smoke-admin-password", "superadmin"), ("smoke-owner", "Smoke Owner", "smoke-owner-password", "owner")):
            owner = db.query(Owner).filter_by(username=username).one_or_none()
            if owner is None:
                db.add(Owner(username=username, display_name=display_name, password_hash=hash_password(password), role=role))
            else:
                owner.display_name = display_name
                owner.password_hash = hash_password(password)
                owner.role = role
                owner.is_active = True
        smoke_tenant = db.query(Tenant).filter_by(bot_id=SMOKE_BOT_ID).one_or_none()
        if smoke_tenant is None:
            db.add(Tenant(bot_id=SMOKE_BOT_ID, display_name="بات فروش دودویی", bot_type="sales", environment="test", execution_mode="central", status="pending_token", config_json='{"bot_type":"sales","environment":"test","execution_mode":"central"}'))

    with TestClient(app) as client:
        assert client.get("/admin/bots").status_code == 401
        assert client.post("/api/login", json={"username": "smoke-admin", "password": "smoke-admin-password"}).status_code == 200
        page = client.get("/admin/bots?environment=production")
        assert page.status_code == 200
        assert 'href="/admin/bots/tenant_001"' in page.text and 'href="/admin/bots/sales_bot"' not in page.text
        sales_page = client.get("/admin/bots?category=sales&environment=production")
        assert sales_page.status_code == 200 and 'href="/admin/bots/sales_bot"' in sales_page.text
        test_page = client.get("/admin/bots?environment=test")
        assert test_page.status_code == 200 and "test_bot" in test_page.text
        assert 'href="/admin/bots/tenant_001"' not in test_page.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        client.cookies.delete("advisor24_csrf")
        page = client.get("/admin/bots")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        client.cookies.set("advisor24_csrf", csrf)
        response = client.post("/api/admin/bots/test_bot/runtime/start", data={"csrf_token": csrf}, follow_redirects=False)
        assert response.status_code in {303, 409}
        if response.status_code == 303:
            runtime = client.get("/api/admin/bots/test_bot/runtime")
            assert runtime.status_code == 200 and runtime.json()["last_command"] in {"queued", "done"}
        assert client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/token", data={"token": "invalid-token", "csrf_token": "invalid"}).status_code == 403
        response = client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/token", data={"token": "invalid-token", "csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303 and "invalid_token" in response.headers.get("location", "")
        response = client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/token", data={"token": "sales-token", "csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303
        response = client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/verify", data={"csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303
        with session_scope() as db:
            current_sales_ciphertext = db.query(Tenant).filter_by(bot_id=SMOKE_BOT_ID).one().token_ciphertext
        response = client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/token", data={"token": "network-token", "csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303 and "network_error" in response.headers.get("location", "")
        response = client.post("/api/admin/bots/test_bot/token", data={"token": "duplicate-token", "csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303 and "duplicate_bot" in response.headers.get("location", "")
        response = client.post("/api/admin/bots/consultant", data={"advisor_name": "مشاور آزمایشی", "bale_owner_id": "987654321", "token": "consultant-token", "csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 303
        with session_scope() as db:
            sales = db.query(Tenant).filter_by(bot_id=SMOKE_BOT_ID).one()
            consultant = db.query(Tenant).filter_by(bot_id="consultant_987654321").one()
            assert sales.token_ciphertext == current_sales_ciphertext and sales.token_ciphertext != "sales-token"
            assert consultant.token_ciphertext and consultant.token_ciphertext != "consultant-token"
            assert sales.status == "connection_verified"
            assert "last_verified_at" in sales.config_json and SMOKE_BOT_ID in sales.config_json
        client.post("/api/logout")
        form_login = client.post("/login", data={"username": "smoke-admin", "password": "smoke-admin-password"}, follow_redirects=False)
        assert form_login.status_code == 303 and form_login.headers.get("location") == "/dashboard"
        client.post("/api/logout")
        assert client.post("/api/login", json={"username": "smoke-owner", "password": "smoke-owner-password"}).status_code == 200
        assert client.get("/admin/bots").status_code == 403
        assert client.post(f"/api/admin/bots/{SMOKE_BOT_ID}/token", data={"token": "owner-must-not-write", "csrf_token": csrf}).status_code == 403
    with session_scope() as db:
        smoke_tenants = [db.query(Tenant).filter_by(bot_id=SMOKE_BOT_ID).one_or_none(), db.query(Tenant).filter_by(bot_id="consultant_987654321").one_or_none()]
        for smoke_tenant in smoke_tenants:
            if not smoke_tenant:
                continue
            identity = db.query(BaleBotIdentity).filter_by(tenant_id=smoke_tenant.id).one_or_none()
            if identity:
                db.delete(identity)
            db.delete(smoke_tenant)
    print("ADMIN_BOTS_SMOKE: PASS")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        _TEST_DB_DIR.cleanup()
