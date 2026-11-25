"""Offline security/runtime regressions; all state lives in a temporary directory."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-security-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'security.db').as_posix()}",
    APP_SECRET_KEY="isolated-security-regression-key",
    APP_BASE_URL="http://127.0.0.1:8097", ADMIN_LOGIN_PATH="/login",
    BOT_DATA_DIR=str(DATA), BOT_CONFIG_PATH=str(DATA / "config.json"),
    RECEIPT_STORAGE_ROOT=str(DATA / "receipts"),
)
from cryptography.fernet import Fernet
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

from fastapi.testclient import TestClient
from sqlalchemy import select
from core.db import Base, engine, init_db, session_scope
from core.models import BaleBotIdentity, Order, Owner, ReporterBot, RuntimeCommand, SalesActivationInvite, Subscription, Tenant
from core.runtime import RuntimeSupervisor
from core.security import encrypt_token, issue_csrf, issue_session
from core.settings import CSRF_COOKIE, SESSION_COOKIE
from apps.web import main as web


class SecurityRelease(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        TEMP.cleanup()

    def setUp(self):
        self.assertEqual(Path(engine.url.database).resolve(), (DATA / "security.db").resolve())
        Base.metadata.drop_all(engine)
        init_db()

    def seed_activation(self, *, paid=True, subscription=True):
        raw = "isolated-invite"
        with session_scope() as db:
            db.add(Tenant(bot_id="test_sales_bot", display_name="Sales", bot_type="sales", environment="test"))
            order = Order(bot_id="test_sales_bot", status="paid" if paid else "pending", base_amount=1,
                          final_amount=1, snapshot_json=json.dumps({"name": "Fixture", "phone": "09120000000", "environment": "test"}))
            db.add(order)
            db.flush()
            db.add(SalesActivationInvite(order_id=order.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            if subscription:
                db.add(Subscription(bot_id="test_sales_bot", order_id=order.id, status="active",
                                    ends_at=datetime.now(timezone.utc) + timedelta(days=30)))
        return raw

    def activation_request(self, raw, identity="new-identity"):
        verification = SimpleNamespace(ok=True, message="Verified", bale_bot_id=identity, username="fixture_bot", display_name="Fixture")
        with closing(TestClient(web.app, raise_server_exceptions=False)) as client:
            with patch.object(web, "verify_token", AsyncMock(return_value=verification)):
                return client.post(f"/activate/{raw}", data={"token": "fixture-token", "advisor_name": "Changed", "advisor_phone": "09120000001"})

    def test_restore_rejects_expired_and_suspended_subscriptions(self):
        with session_scope() as db:
            for bid, status, days in (("expired", "active", -1), ("suspended", "suspended", 30), ("active", "active", 30)):
                tenant = Tenant(bot_id=bid, display_name=bid, environment="test", token_ciphertext=encrypt_token("fixture"),
                                config_json=json.dumps({"desired_status": "running", "connection_status": "verified"}))
                db.add(tenant)
                db.flush()
                db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=bid))
                db.add(Subscription(bot_id=bid, status=status, ends_at=datetime.now(timezone.utc) + timedelta(days=days)))
        launched = []
        def launch(tenant, token):
            launched.append(tenant.bot_id)
            return SimpleNamespace(pid=0, poll=lambda: None)
        with patch.dict(os.environ, {
            "BOT_ENVIRONMENT": "test",
            "ADVISOR24_PUBLISHING_DRY_RUN": "true",
            "BOT_RUNTIME_ALLOWED_IDS": "expired,suspended,active",
            "BOT_RUNTIME_DISABLED_IDS": "",
        }, clear=False):
            supervisor = RuntimeSupervisor(launcher=launch, base_dir=DATA)
            outcomes = asyncio.run(supervisor.restore_desired_runtimes())
        self.assertEqual(launched, ["active"])
        self.assertEqual(outcomes["expired"], "error_subscription")
        self.assertEqual(outcomes["suspended"], "error_subscription")

    def test_activation_cannot_reassign_registered_identity(self):
        raw = self.seed_activation()
        with session_scope() as db:
            tenant = Tenant(bot_id="existing-production", display_name="Existing", environment="production",
                            config_json=json.dumps({"advisor_name": "Original", "advisor_phone": "09120000002"}))
            db.add(tenant)
            db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="taken"))
        result = self.activation_request(raw, "taken")
        self.assertEqual(result.status_code, 409)
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "existing-production"))
            self.assertEqual(json.loads(tenant.config_json)["advisor_name"], "Original")
            self.assertIsNone(db.scalar(select(SalesActivationInvite)).used_at)
            self.assertEqual(db.scalar(select(Subscription)).bot_id, "test_sales_bot")
            self.assertIsNone(db.scalar(select(RuntimeCommand)))

    def test_activation_cannot_claim_reporter_identity(self):
        raw = self.seed_activation()
        with session_scope() as db:
            db.add(ReporterBot(bale_bot_id="reporter-identity"))
        result = self.activation_request(raw, "reporter-identity")
        self.assertEqual(result.status_code, 409)
        with session_scope() as db:
            self.assertIsNone(db.scalar(select(SalesActivationInvite)).used_at)
            self.assertIsNone(db.scalar(select(BaleBotIdentity)))

    def test_activation_requires_paid_order_and_active_subscription(self):
        raw = self.seed_activation(paid=False, subscription=False)
        result = self.activation_request(raw)
        self.assertEqual(result.status_code, 409)

    def test_create_tenant_requires_csrf_before_network_verification(self):
        with session_scope() as db:
            owner = Owner(username="admin", password_hash="not-used", role="superadmin")
            db.add(owner)
            db.flush()
            # Server-side sessions must share the uncommitted owner transaction.
            cookie = issue_session(owner.id, owner.role, 300, db=db)
        with closing(TestClient(web.app)) as client:
            client.cookies.set(SESSION_COOKIE, cookie)
            fake_verify = AsyncMock(return_value=SimpleNamespace(ok=False, message="fixture rejected"))
            with patch.object(web, "verify_token", fake_verify):
                payload = {"bot_id": "new_bot", "display_name": "Fixture", "token": "fixture"}
                denied = client.post("/api/tenants", json=payload)
                self.assertEqual(denied.status_code, 403)
                fake_verify.assert_not_awaited()
                csrf = issue_csrf()
                client.cookies.set(CSRF_COOKIE, csrf)
                accepted = client.post("/api/tenants", json={**payload, "csrf_token": csrf})
                self.assertEqual(accepted.status_code, 422)
                fake_verify.assert_awaited_once()

    def test_private_and_activation_responses_are_not_cacheable(self):
        with closing(TestClient(web.app)) as client:
            for path in ("/api/me", "/private/receipts/999", "/activate/invalid", "/login"):
                result = client.get(path)
                self.assertIn("no-store", result.headers.get("cache-control", ""), path)
                self.assertEqual(result.headers.get("x-content-type-options"), "nosniff", path)
            self.assertEqual(client.get("/activate/invalid").headers.get("referrer-policy"), "no-referrer")


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        engine.dispose()
        TEMP.cleanup()
