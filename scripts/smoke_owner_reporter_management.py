"""Isolated Owner & Reporter management regressions; never contacts Bale."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-owner-management-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'owners.db').as_posix()}",
    APP_SECRET_KEY="isolated-owner-management-key",
    APP_BASE_URL="http://testserver",
    BOT_DATA_DIR=str(DATA),
)

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from core.db import Base, engine, init_db, session_scope
from core.models import (
    AdminAudit, BaleOwnerIdentity, BotUser, Event, Owner, ReporterBot,
    ReporterDeliveryLog, RuntimeCommand, Tenant,
)
from core.security import hash_password, issue_csrf, issue_session, verify_password
from core.settings import CSRF_COOKIE, SESSION_COOKIE
from apps.web import main as web


class OwnerReporterManagement(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        init_db()
        with session_scope() as db:
            admin = Owner(username="admin", display_name="مدیر", password_hash=hash_password("admin-password"), role="superadmin")
            owner_a = Owner(username="advisor-owner", display_name="مهندس احمدی", password_hash=hash_password("owner-password"), role="owner")
            owner_b = Owner(username="advisor-b", display_name="آقای رضایی", password_hash=hash_password("owner-password"), role="owner")
            db.add_all([admin, owner_a, owner_b]); db.flush()
            tenant_a = Tenant(bot_id="tenant_001", display_name="بات احمدی", bot_type="advisor", status="active", owner_id=owner_a.id,
                config_json=json.dumps({"bale_owner_id":"460550453", "bale_owner_chat_id":"460550453"}))
            tenant_b = Tenant(bot_id="tenant_002", display_name="بات رضایی", bot_type="advisor", status="active", owner_id=owner_b.id, config_json="{}")
            db.add_all([tenant_a, tenant_b]); db.flush()
            reporter = ReporterBot(singleton_key="central", bale_bot_id="reporter-1", username="advisor24_reporter",
                token_ciphertext="test-ciphertext", connection_status="verified", status="active")
            db.add(reporter); db.flush()
            identity_a = BaleOwnerIdentity(tenant_id=tenant_a.id, owner_id=owner_a.id, bale_user_id="460550453",
                bale_chat_id="460550453", status="verified", verification_method="superadmin_mapping", verified_by=admin.id,
                verified_at=datetime.now(timezone.utc), reporter_chat_id="reporter-chat-a", reporter_bot_id="reporter-1", reporter_enabled=True)
            identity_b = BaleOwnerIdentity(tenant_id=tenant_b.id, owner_id=owner_b.id, bale_user_id="222",
                bale_chat_id="222", status="verified", verification_method="superadmin_mapping", verified_by=admin.id)
            db.add_all([identity_a, identity_b])
            for bot_id, user_id, name in (("tenant_001", "460550453", "حسین"), ("tenant_001", "333", "کاربر جدید"), ("tenant_002", "222", "رضایی")):
                db.add(BotUser(bot_id=bot_id, bale_user_id=user_id, chat_id=user_id, first_name=name, last_name="آزمایشی"))
                db.add(Event(bot_id=bot_id, bale_user_id=user_id, event_type="message.received", outcome="ok",
                    dedupe_key=f"runtime:{bot_id}:{user_id}", payload_json=json.dumps({"chat_id": user_id})))
            db.add_all([
                ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=tenant_a.id, bale_owner_id="460550453",
                    event_type="consultation.request", status="delivered", attempts=1, payload_text="fixture"),
                ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=tenant_b.id, bale_owner_id="222",
                    event_type="visit.request", status="failed", attempts=2, error="fixture-error", payload_text="fixture"),
            ])
            self.admin_id, self.owner_a_id, self.owner_b_id = admin.id, owner_a.id, owner_b.id
        self.client = TestClient(web.app, raise_server_exceptions=False)
        self.csrf = issue_csrf()
        self.client.cookies.set(CSRF_COOKIE, self.csrf)
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.admin_id, "superadmin", 600))

    def tearDown(self):
        self.client.close()

    def post(self, path, data):
        return self.client.post(path, data={**data, "csrf_token": self.csrf}, follow_redirects=False)

    def test_01_create_owner_is_hashed_and_immediately_selectable(self):
        response = self.post("/api/admin/owners", {"display_name":"خانم محمدی", "username":"mohammadi",
            "password":"safe-password", "password_confirm":"safe-password", "is_active":"1"})
        self.assertEqual(response.status_code, 303)
        with session_scope() as db:
            owner = db.scalar(select(Owner).where(Owner.username == "mohammadi"))
            self.assertEqual(owner.role, "owner"); self.assertTrue(verify_password("safe-password", owner.password_hash))
            self.assertNotIn("safe-password", owner.password_hash)
        detail = self.client.get("/admin/bots/tenant_001")
        self.assertEqual(detail.status_code, 200); self.assertIn("خانم محمدی", detail.text)

    def test_02_duplicate_username_is_rejected_case_insensitively(self):
        response = self.post("/api/admin/owners", {"display_name":"تکراری", "username":"ADVISOR-OWNER",
            "password":"safe-password", "password_confirm":"safe-password", "is_active":"1"})
        self.assertEqual(response.status_code, 303); self.assertIn("duplicate_username", response.headers["location"])
        with session_scope() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(Owner).where(func.lower(Owner.username) == "advisor-owner")), 1)

    def test_03_edit_display_name_and_reset_password_without_logging_secret(self):
        edited = self.post(f"/api/admin/owners/{self.owner_a_id}/update", {"display_name":"مهندس احمدی جدید",
            "username":"advisor-owner", "is_active":"1"})
        reset = self.post(f"/api/admin/owners/{self.owner_a_id}/password", {"password":"new-password",
            "password_confirm":"new-password", "confirm_reset":"yes"})
        self.assertEqual((edited.status_code, reset.status_code), (303, 303))
        with session_scope() as db:
            owner = db.get(Owner, self.owner_a_id)
            self.assertEqual(owner.display_name, "مهندس احمدی جدید"); self.assertTrue(verify_password("new-password", owner.password_hash))
            audit = db.scalar(select(AdminAudit).where(AdminAudit.action == "owner.password_reset"))
            self.assertNotIn("new-password", audit.detail)

    def test_03b_account_status_change_requires_confirmation_and_is_editable(self):
        denied = self.post(f"/api/admin/owners/{self.owner_a_id}/update", {"display_name":"مهندس احمدی",
            "username":"advisor-owner"})
        self.assertEqual(denied.status_code, 409)
        changed = self.post(f"/api/admin/owners/{self.owner_a_id}/update", {"display_name":"مهندس احمدی",
            "username":"advisor-owner", "confirm_status_change":"yes"})
        self.assertEqual(changed.status_code, 303)
        with session_scope() as db:
            self.assertFalse(db.get(Owner, self.owner_a_id).is_active)

    def test_04_owner_change_requires_confirmation(self):
        denied = self.post("/api/admin/bots/tenant_001/owner-account", {"owner_id":str(self.owner_b_id)})
        self.assertEqual(denied.status_code, 409)
        with session_scope() as db:
            self.assertEqual(db.scalar(select(Tenant.owner_id).where(Tenant.bot_id == "tenant_001")), self.owner_a_id)

    def test_05_real_owner_change_revokes_only_tenant_identity_without_runtime_command(self):
        response = self.post("/api/admin/bots/tenant_001/owner-account", {"owner_id":str(self.owner_b_id), "confirm_change":"yes"})
        self.assertEqual(response.status_code, 303)
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "tenant_001"))
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
            other = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "222"))
            self.assertEqual(tenant.owner_id, self.owner_b_id)
            self.assertEqual(identity.status, "revoked"); self.assertFalse(identity.reporter_enabled); self.assertIsNone(identity.reporter_chat_id)
            self.assertEqual(other.status, "verified")
            self.assertEqual(db.scalar(select(func.count()).select_from(RuntimeCommand)), 0)

    def test_06_same_mapping_preserves_reporter_subscription(self):
        response = self.post("/api/admin/bots/tenant_001/owner-identity", {"bale_user_id":"460550453", "bale_chat_id":"460550453"})
        self.assertEqual(response.status_code, 303)
        with session_scope() as db:
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "460550453"))
            self.assertTrue(identity.reporter_enabled); self.assertEqual(identity.reporter_chat_id, "reporter-chat-a")

    def test_07_cross_tenant_bale_user_is_rejected(self):
        response = self.post("/api/admin/bots/tenant_001/owner-identity", {"bale_user_id":"222", "bale_chat_id":"222"})
        self.assertEqual(response.status_code, 409)

    def test_08_new_same_bot_sender_can_replace_identity_and_chat_is_observed(self):
        response = self.post("/api/admin/bots/tenant_001/owner-identity", {"bale_user_id":"333", "bale_chat_id":"333"})
        self.assertEqual(response.status_code, 303)
        with session_scope() as db:
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "333"))
            self.assertEqual(identity.bale_chat_id, "333"); self.assertFalse(identity.reporter_enabled)

    def test_09_status_check_is_read_only_for_mapping_and_sends_nothing(self):
        with session_scope() as db:
            before = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "460550453"))
            snapshot = (before.reporter_chat_id, before.reporter_enabled, before.reporter_bot_id)
        response = self.client.get("/api/tenants/tenant_001/reporter-status")
        self.assertEqual(response.status_code, 200); self.assertTrue(response.json()["ready"])
        with session_scope() as db:
            after = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "460550453"))
            self.assertEqual((after.reporter_chat_id, after.reporter_enabled, after.reporter_bot_id), snapshot)
            self.assertEqual(db.scalar(select(func.count()).select_from(RuntimeCommand)), 0)

    def test_10_history_is_tenant_scoped_and_contains_real_delivery_fields(self):
        response = self.client.get("/api/tenants/tenant_001/reporter-history")
        self.assertEqual(response.status_code, 200)
        rows = response.json()["rows"]
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["event_type"], "مشاوره")
        self.assertEqual(rows[0]["status"], "موفق"); self.assertEqual(rows[0]["owner"], "مهندس احمدی")

    def test_11_owner_cannot_read_another_tenant_status_or_history(self):
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.owner_a_id, "owner", 600))
        self.assertEqual(self.client.get("/api/tenants/tenant_001/reporter-status").status_code, 200)
        self.assertEqual(self.client.get("/api/tenants/tenant_002/reporter-status").status_code, 403)
        self.assertEqual(self.client.get("/api/tenants/tenant_002/reporter-history").status_code, 403)
        self.assertEqual(self.client.get("/admin/owners").status_code, 403)

    def test_12_owner_page_and_bot_detail_render_complete_controls(self):
        owners = self.client.get("/admin/owners")
        detail = self.client.get("/admin/bots/tenant_001")
        self.assertEqual((owners.status_code, detail.status_code), (200, 200))
        for text in ("افزودن مالک جدید", "مهندس احمدی", "بازنشانی رمز"):
            self.assertIn(text, owners.text)
        for text in ("مالک سامانه", "هویت بله مالک", "وضعیت گزارشگر", "تاریخچه ارسال گزارش‌ها", "بررسی وضعیت اتصال"):
            self.assertIn(text, detail.text)

    def test_13_critical_queries_compile_for_postgresql_without_schema_changes(self):
        statements = [
            select(Owner).where(Owner.role == "owner", func.lower(Owner.username) == "advisor-owner"),
            select(ReporterDeliveryLog).where(ReporterDeliveryLog.tenant_id == 1,
                ReporterDeliveryLog.event_type.in_(("consultation.request", "visit.request"))),
            select(BaleOwnerIdentity).where(BaleOwnerIdentity.owner_id == 1).order_by(BaleOwnerIdentity.verified_at.desc()),
        ]
        for statement in statements:
            self.assertTrue(str(statement.compile(dialect=postgresql.dialect())))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        engine.dispose()
        TEMP.cleanup()
