"""Stage 5 acceptance: isolated database, fake Bale transport, real handlers/HTTP.

Run directly; --serve exposes only synthetic fixtures on localhost for browser QA.
Never imports project settings before installing the temporary environment.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-stage5-")
DATA = Path(TEMP.name)
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA / 'test.db').as_posix()}",
                  APP_SECRET_KEY="stage5-isolated-session-secret", BOT_RUNTIME_ID="audit_a",
                  BOT_CONFIG_PATH=str(DATA / "config.json"), BOT_DATA_DIR=str(DATA),
                  APP_BASE_URL="http://127.0.0.1:8097", ADMIN_LOGIN_PATH="/login")
from cryptography.fernet import Fernet
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

from sqlalchemy import func, select
from fastapi.testclient import TestClient
from core.db import engine, init_db, session_scope
from core.models import AdminAudit, BaleOwnerIdentity, BotUser, CentralUser, Event, Owner, Tenant
from core.security import encrypt_token, hash_password, issue_csrf
import apps.web.main as web
from bot import config_loader as cfg, owner_features as features, user_registry as registry
from bot import handler as bot_handler
from bot.keyboards import main_reply
from bot.state import get_state, user_state

ACTIONS = [("menu_search", "💰 با بودجه‌ام چی بخرم؟"), ("menu_search_code", "🔢 جستجو با کد"),
           ("menu_support", "📞 صحبت با مشاور"), ("menu_visit", "📅 درخواست بازدید"), ("menu_start", "🔄 شروع دوباره"),
           ("menu_share_assistant", "📤 اشتراک‌گذاری دستیار")]


def seed():
    init_db()
    with session_scope() as db:
        admin = Owner(username="stage5-admin", display_name="مدیر آزمایشی", password_hash=hash_password("stage5-demo-password"), role="superadmin")
        owner_a = Owner(username="stage5-owner", password_hash=hash_password("stage5-owner-password"), role="owner")
        owner_b = Owner(username="stage5-owner-b", password_hash=hash_password("stage5-owner-password"), role="owner")
        db.add_all([admin, owner_a, owner_b]); db.flush()
        for key, owner, uid in (("audit_a", owner_a, "101"), ("audit_b", owner_b, "202")):
            tenant = Tenant(bot_id=key, display_name="بات آزمایشی " + key, owner_id=owner.id, environment="test", bot_type="advisor", execution_mode="central", token_ciphertext=encrypt_token("fixture-token-never-expose"), config_json=json.dumps({"bot_type": "advisor", "environment": "test", "execution_mode": "central", "bale_owner_id": uid, "advisor_name": "مشاور " + key, "advisor_phone": "09120000001"}))
            db.add(tenant); db.flush()
            db.add(BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner.id, bale_user_id=uid, status="verified", verification_method="superadmin_mapping", verified_by=admin.id))
    config = {"admins": [{"is_primary": True, "user_id": 101, "chat_id": 9001, "name": "مشاور audit_a", "phone": "09120000001"}], "main_menu": [{"action": a, "title": t} for a, t in ACTIONS]}
    (DATA / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    cfg.load_config()
    for bid, uid, chat, name in (("audit_a", "101", "9001", "مالک الف"), ("audit_b", "202", "9002", "مالک ب"), ("audit_a", "303", "9303", "کاربر مشترک"), ("audit_b", "303", "9403", "کاربر مشترک")):
        registry.upsert_user(bot_id=bid, bale_user_id=uid, chat_id=chat, first_name=name, phone="09120000002" if uid == "303" and bid == "audit_a" else None, phone_source="user_submitted_visit")
    registry.record_interaction(bot_id="audit_a", bale_user_id="101", chat_id="9001", update_key="seen101")
    registry.record_interaction(bot_id="audit_b", bale_user_id="202", chat_id="9002", update_key="seen202")


def labels():
    return [b.text for row in main_reply().keyboard for b in row]


class Stage5(unittest.TestCase):
    def setUp(self):
        os.environ["BOT_RUNTIME_ID"] = "audit_a"
        features.set_current_user("101")
        user_state.clear()

    def login(self, client, owner=False):
        response = client.post("/api/login", json={"username": "stage5-owner" if owner else "stage5-admin", "password": "stage5-owner-password" if owner else "stage5-demo-password"})
        self.assertEqual(response.status_code, 200)

    def test_01_menu_roles_and_chat_not_identity(self):
        features.set_current_user("303")
        self.assertEqual(labels(), [t for _, t in ACTIONS])
        features.set_current_user("101")
        self.assertEqual(len(labels()), 7)
        with patch.object(features, "_runtime_primary", return_value={"chat_id": 101}):
            # Persisted explicit user mapping, not a runtime chat id, is proof.
            self.assertTrue(features.verified_owner("101"))
            self.assertFalse(features.verified_owner("9001"))
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "audit_a"))
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
            identity.status = "revoked"
        self.assertFalse(features.verified_owner("101"))
        with session_scope() as db:
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "101"))
            identity.status = "verified"

    def test_02_cross_tenant_and_profile_service_auth(self):
        self.assertFalse(features.verified_owner("202"))
        features.set_current_user("303")
        self.assertFalse(features.save_owner_profile("INTRUDER", "09120000009"))
        features.set_current_user("101")
        self.assertTrue(features.save_owner_profile("مشاور جدید", "09120000003"))
        cfg.load_config()
        from bot.formatting import format_property_local
        text = format_property_local({"code": "777", "title": "آگهی نمونه"})
        self.assertIn("مشاور جدید", text)
        self.assertIn("۰۹۱۲۰۰۰۰۰۰۳", text)
        with session_scope() as db:
            other = db.scalar(select(Tenant).where(Tenant.bot_id == "audit_b"))
            self.assertNotIn("مشاور جدید", other.config_json)

    def test_03_session_revocation_and_private_pages(self):
        with TestClient(web.app) as client:
            for path in ("/admin/users", "/api/admin/users", "/api/admin/users/303", "/admin/bots/audit_a"):
                self.assertEqual(client.get(path).status_code, 401)
            self.login(client, owner=True)
            for path in ("/admin/users", "/api/admin/users", "/admin/bots/audit_b", "/api/tenants/audit_b/users"):
                self.assertEqual(client.get(path).status_code, 403)
            self.login(client)
            with session_scope() as db:
                ciphertext = db.scalar(select(Tenant.token_ciphertext).where(Tenant.bot_id == "audit_a"))
            for path in ("/admin/users", "/api/admin/users", "/admin/bots/audit_a", "/admin/bots/audit_b", "/admin/advisors"):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertNotIn("fixture-token-never-expose", response.text)
                self.assertNotIn("token_ciphertext", response.text)
                self.assertNotIn(ciphertext, response.text)
            with session_scope() as db:
                admin = db.scalar(select(Owner).where(Owner.username == "stage5-admin")); admin.is_active = False
            try:
                self.assertEqual(client.get("/api/admin/users").status_code, 401)
            finally:
                with session_scope() as db:
                    admin = db.scalar(select(Owner).where(Owner.username == "stage5-admin")); admin.is_active = True

    def test_04_search_pagination_details_and_audit(self):
        with TestClient(web.app) as client:
            self.login(client)
            response = client.get("/api/admin/users?q=303&page_size=1")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["total"], 1)
            self.assertEqual(len(response.json()["users"][0]["bots"]), 2)
            self.assertEqual(client.get("/api/admin/users?q=09120000002").json()["total"], 1)
            self.assertEqual(len(client.get("/api/admin/users?page_size=1&page=2").json()["users"]), 1)
            self.assertEqual(client.get("/api/admin/users?bot_id=audit_b").json()["total"], 2)
            page = client.get("/admin/users?q=303&page_size=1")
            self.assertIn("09120000002", page.text)
            self.assertIn("/admin/users/303", page.text)
            detail = client.get("/admin/users/303")
            self.assertEqual(detail.status_code, 200)
            self.assertIn("9403", detail.text)
            self.assertIn("9303", detail.text)
            self.assertIn("no-store", detail.headers.get("cache-control", ""))
        with session_scope() as db:
            self.assertGreater(db.scalar(select(func.count()).select_from(AdminAudit).where(AdminAudit.action == "admin.user.detail.viewed")), 0)

    def test_05_identity_mapping_requires_observed_sender_and_revokes_old(self):
        with TestClient(web.app) as client:
            self.login(client)
            csrf = issue_csrf(); client.cookies.set(web.CSRF_COOKIE, csrf)
            path = "/api/admin/bots/audit_a/owner-identity"
            self.assertEqual(client.post(path, data={"bale_user_id": "555", "csrf_token": csrf}).status_code, 409)
            registry.record_interaction(bot_id="audit_a", bale_user_id="303", chat_id="9303", update_key="seen303")
            response = client.post(path, data={"bale_user_id": "303", "csrf_token": csrf}, follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertFalse(features.verified_owner("101"))
            self.assertTrue(features.verified_owner("303"))
            self.assertEqual(client.post(path, data={"bale_user_id": "101", "csrf_token": "bad"}).status_code, 403)
            self.assertEqual(client.post(path, data={"bale_user_id": "101", "csrf_token": csrf}, follow_redirects=False).status_code, 303)

    def test_06_phone_preservation_and_dedupe(self):
        registry.upsert_user(bot_id="audit_a", bale_user_id="303", phone="")
        registry.upsert_user(bot_id="audit_a", bale_user_id="303", phone="bogus", phone_source="unverified")
        registry.upsert_user(bot_id="audit_b", bale_user_id="404", first_name="کاربر مشترک", phone="09120000002", phone_source="user_submitted_visit")
        for _ in range(2):
            registry.record_interaction(bot_id="audit_b", bale_user_id="404", chat_id="9404", update_key="duplicate")
        with session_scope() as db:
            self.assertEqual(db.scalar(select(CentralUser).where(CentralUser.bale_user_id == "303")).phone, "09120000002")
            self.assertEqual(db.scalar(select(func.count()).select_from(BotUser).where(BotUser.bale_user_id == "303")), 2)
            self.assertEqual(db.scalar(select(func.count()).select_from(Event).where(Event.dedupe_key == "runtime:audit_b:duplicate")), 1)

    def test_07_stats_and_navigation_authorization(self):
        import bot.handler as handler
        async def send(uid, text):
            message = SimpleNamespace(text=text, chat_id=9000 + uid, message_id=uid, from_user=SimpleNamespace(id=uid, first_name="نمونه", username="", last_name=""))
            await handler.handle_message(message, update_key=f"test:{uid}:{text}")
        with patch.object(handler, "send_text", new_callable=AsyncMock) as output, patch.object(handler, "_save_user"), patch.object(handler, "_save_message"), patch("bot.flows.start.send_text", new_callable=AsyncMock) as start_output:
            asyncio.run(send(303, "📊 آمار بات"))
            self.assertNotIn("تعداد کاربران یکتا", output.call_args.args[1])
            get_state(101).step = "owner_settings_name"
            asyncio.run(send(101, "/start"))
            self.assertEqual(get_state(101).step, "idle")
            self.assertTrue(start_output.called)

    def test_08_crafted_callback_is_not_privileged(self):
        import bot.callbacks as callbacks
        call = SimpleNamespace(data="owner_settings_phone", id="forged", from_user=SimpleNamespace(id=303), message=SimpleNamespace(chat_id=9303, chat=SimpleNamespace(id=9303), message_id=99))
        with patch.object(callbacks, "answer", new_callable=AsyncMock):
            asyncio.run(callbacks.handle_callback(call))
        self.assertFalse(features.verified_owner("303"))

    def test_09_missing_mapping_does_not_auto_verify_config(self):
        with session_scope() as db:
            owner = db.scalar(select(Owner).where(Owner.username == "stage5-owner"))
            db.add(Tenant(bot_id="unverified", display_name="Unverified", owner_id=owner.id,
                config_json='{"bale_owner_id":"909"}'))
        os.environ["BOT_RUNTIME_ID"] = "unverified"
        self.assertFalse(features.verified_owner("909"))
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "unverified"))
            self.assertIsNone(db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id)))

    def test_10_all_five_customer_routes_for_both_roles(self):
        import bot.handler as handler
        for uid in (101, 303):
            for action, title in ACTIONS:
                get_state(uid).reset_forms()
                msg = SimpleNamespace(text=title, chat_id=9000 + uid, message_id=uid,
                    from_user=SimpleNamespace(id=uid, first_name="نمونه", username="", last_name=""))
                with patch.object(handler, "_save_user"), patch.object(handler, "_save_message"), patch.object(handler, "send_text", new_callable=AsyncMock) as sent, patch.object(handler.flow_search, "start_budget_search", new_callable=AsyncMock) as search, patch.object(handler.flow_visit, "start", new_callable=AsyncMock) as visit, patch.object(handler.flow_handoff, "start", new_callable=AsyncMock) as consult, patch("bot.flows.start.send_text", new_callable=AsyncMock) as start:
                    asyncio.run(handler.handle_message(msg, update_key=f"menu:{uid}:{action}"))
                    if action == "menu_search": self.assertEqual(search.await_count, 1)
                    if action == "menu_visit": self.assertEqual(visit.await_count, 1)
                    if action == "menu_support": self.assertEqual(consult.await_count, 1)
                    if action == "menu_start": self.assertEqual(start.await_count, 1)
                    if action == "menu_search_code":
                        self.assertEqual(get_state(uid).code_step, "waiting")
                        self.assertTrue(sent.await_count)

    def test_11_concurrent_users_and_duplicate_updates(self):
        from concurrent.futures import ThreadPoolExecutor
        def worker(index):
            registry.upsert_user(bot_id="audit_a" if index % 2 else "audit_b", bale_user_id="505", chat_id="9505", phone="09120000005", phone_source="user_submitted_visit")
            return registry.record_interaction(bot_id="audit_a", bale_user_id="505", chat_id="9505", update_key="concurrent")
        with ThreadPoolExecutor(max_workers=4) as pool:
            inserted = list(pool.map(worker, range(8)))
        self.assertEqual(sum(inserted), 1)
        with session_scope() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(CentralUser).where(CentralUser.bale_user_id == "505")), 1)
            self.assertEqual(db.scalar(select(func.count()).select_from(BotUser).where(BotUser.bale_user_id == "505")), 2)

    def test_12_backfill_is_repeatable_and_preserves_conflicting_phones(self):
        from core.user_directory import backfill_users
        with session_scope() as db:
            db.add_all([BotUser(bot_id="audit_a", bale_user_id="606", chat_id="9606", phone="09120000006", phone_source="legacy"),
                        BotUser(bot_id="audit_b", bale_user_id="606", chat_id="9706", phone="09120000007", phone_source="legacy")])
        with session_scope() as db:
            backfill_users(db)
            backfill_users(db)
        with session_scope() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(CentralUser).where(CentralUser.bale_user_id == "606")), 1)
            self.assertEqual(set(db.scalars(select(BotUser.phone).where(BotUser.bale_user_id == "606"))), {"09120000006", "09120000007"})

    def test_13_owner_stats_are_scoped_and_not_double_counted(self):
        features.set_current_user("101")
        before = features.owner_stats(DATA)
        registry.record_interaction(bot_id="audit_a", bale_user_id="101", chat_id="9001", update_key="stat1")
        registry.record_interaction(bot_id="audit_a", bale_user_id="101", chat_id="9001", update_key="stat1")
        registry.record_interaction(bot_id="audit_b", bale_user_id="202", chat_id="9002", update_key="otherstat")
        after = features.owner_stats(DATA)
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[1], before[1] + 1)
        activity = features.owner_activity()
        self.assertIsNotNone(activity)
        cutoff = datetime.now(timezone.utc) - timedelta(days=6)
        with session_scope() as db:
            real_events = db.scalar(select(func.count()).select_from(Event).where(
                Event.bot_id == "audit_a",
                Event.event_type.in_(("message.received", "callback.received")),
                Event.occurred_at >= cutoff,
                Event.occurred_at.is_not(None),
            ))
        self.assertEqual(sum(count for _, count in activity), real_events)

        sent = []

        async def fake_send(_chat_id, text, **_kwargs):
            sent.append(text)

        message = SimpleNamespace(
            text="📊 آمار بات", chat_id=9001, message_id=1301,
            from_user=SimpleNamespace(id="101", first_name="مدیر", last_name="", username=""),
        )
        with patch.object(bot_handler, "send_text", fake_send):
            asyncio.run(bot_handler.handle_message(message, update_key=1301))
        self.assertIn("👥 *تعداد کاربران:*", sent[-1])
        self.assertIn("💬 *تعداد تعاملات:*", sent[-1])
        self.assertNotIn("کاربران یکتا", sent[-1])
        self.assertIn("روند تعاملات ثبت‌شده", sent[-1])

        customer_message = SimpleNamespace(
            text="📊 آمار بات", chat_id=9303, message_id=1302,
            from_user=SimpleNamespace(id="303", first_name="کاربر", last_name="", username=""),
        )

        async def no_report(*_args, **_kwargs):
            return 0

        with patch.object(bot_handler, "send_text", fake_send), patch.object(bot_handler, "notify_admins", no_report):
            asyncio.run(bot_handler.handle_message(customer_message, update_key=1302))
        self.assertIn("دقیق متوجه نشدم", sent[-1])
        self.assertNotIn("تعداد کاربران", sent[-1])

        with session_scope() as db:
            admin = db.scalar(select(Owner).where(Owner.username == "stage5-admin"))
            empty_owner = Owner(username="stage5-empty-owner", password_hash="unused", role="owner")
            db.add(empty_owner)
            db.flush()
            empty_tenant = Tenant(
                bot_id="audit_empty", display_name="بات بدون رویداد",
                owner_id=empty_owner.id, bot_type="advisor", environment="test",
                status="active", config_json='{"bale_owner_id":"404"}',
            )
            db.add(empty_tenant)
            db.flush()
            db.add(BaleOwnerIdentity(
                tenant_id=empty_tenant.id, owner_id=empty_owner.id,
                bale_user_id="404", status="verified",
                verification_method="superadmin_mapping", verified_by=admin.id,
            ))
            db.add(BotUser(bot_id="audit_empty", bale_user_id="404"))
        os.environ["BOT_RUNTIME_ID"] = "audit_empty"
        features.set_current_user("404")
        self.assertEqual(features.owner_activity(), [])
        empty_stats_message = SimpleNamespace(
            text="📊 آمار بات", chat_id=9404, message_id=1303,
            from_user=SimpleNamespace(id="404", first_name="مدیر", last_name="", username=""),
        )
        with patch.object(bot_handler, "send_text", fake_send), \
                patch.object(bot_handler, "record_interaction", lambda **_kwargs: None), \
                patch.object(bot_handler, "notify_admins", no_report):
            asyncio.run(bot_handler.handle_message(empty_stats_message, update_key=1303))
        self.assertIn("تعداد کاربران", sent[-1])
        self.assertNotIn("روند تعاملات ثبت‌شده", sent[-1])

        os.environ["BOT_RUNTIME_ID"] = "audit_a"
        features.set_current_user("202")
        self.assertEqual(features.owner_stats(DATA), (None, None))
        self.assertIsNone(features.owner_activity())

    def test_14_demoted_admin_and_forged_owner_session_role(self):
        with TestClient(web.app) as client:
            self.login(client)
            with session_scope() as db:
                admin = db.scalar(select(Owner).where(Owner.username == "stage5-admin")); admin.role = "owner"
            try:
                self.assertEqual(client.get("/api/admin/users").status_code, 403)
            finally:
                with session_scope() as db:
                    admin = db.scalar(select(Owner).where(Owner.username == "stage5-admin")); admin.role = "superadmin"

    def test_15_user_id_must_not_match_another_users_chat_id(self):
        from core.user_directory import user_detail
        registry.upsert_user(bot_id="audit_a", bale_user_id="707", chat_id="708")
        registry.upsert_user(bot_id="audit_a", bale_user_id="708", chat_id="9708")
        registry.record_interaction(bot_id="audit_a", bale_user_id="708", chat_id="9708", update_key="collision")
        with session_scope() as db:
            detail = user_detail(db, "707")
            self.assertEqual(detail["total"], 0)
            db.add(Event(bot_id="audit_a", bale_user_id="708", event_type="message.received",
                dedupe_key="legacy-test", payload_json='{"source": "messages.jsonl"}'))
        with session_scope() as db:
            self.assertEqual(user_detail(db, "707")["total"], 1)
            self.assertEqual(user_detail(db, "708")["total"], 1)

    def test_16_historical_menu_features_stay_disabled(self):
        with patch.object(cfg, "MAIN_MENU_CFG", cfg.MAIN_MENU_CFG + [{"action": "menu_sale", "title": "hidden"}, {"action": "menu_story", "title": "hidden-story"}, cfg.MAIN_MENU_CFG[0]]):
            features.set_current_user("303")
            self.assertEqual(len(labels()), 6)
            self.assertNotIn("hidden", labels())

    def test_17_changed_tenant_account_revokes_previous_owner(self):
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "audit_a"))
            old_owner = tenant.owner_id
            other = db.scalar(select(Owner).where(Owner.username == "stage5-owner-b"))
            tenant.owner_id = other.id
        try:
            self.assertFalse(features.verified_owner("101"))
            self.assertFalse(features.save_owner_profile("must-not-save", "09120000009"))
        finally:
            with session_scope() as db:
                tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "audit_a")); tenant.owner_id = old_owner

    def test_18_session_role_is_read_from_account_not_cookie(self):
        from core.security import issue_session
        with session_scope() as db:
            owner = db.scalar(select(Owner).where(Owner.username == "stage5-owner"))
            owner_id = owner.id
        with TestClient(web.app) as client:
            client.cookies.set(web.SESSION_COOKIE, issue_session(owner_id, "superadmin", 600))
            self.assertEqual(client.get("/api/admin/users").status_code, 403)


if __name__ == "__main__":
    seed()
    if "--serve" in sys.argv:
        import uvicorn
        uvicorn.run(web.app, host="127.0.0.1", port=8097, access_log=False)
    else:
        try:
            result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
        finally:
            engine.dispose()
            TEMP.cleanup()
        sys.exit(0 if result.wasSuccessful() else 1)
