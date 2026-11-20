"""Isolated owner-recognition and delivery regressions for the central reporter."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-reporter-owner-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'reporter-owner.sqlite').as_posix()}",
    REPORTER_BACKUP_DIR=str(DATA / "backups"),
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
)
sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select
from baleRobot import Forbidden
from fastapi.testclient import TestClient

from bot.reporter_handler import handle_update
from core.db import engine, init_db, session_scope
from core.models import AdminAudit, BaleOwnerIdentity, Owner, ReporterBot, ReporterDeliveryLog, Tenant
from core.security import encrypt_token, issue_session
from core.settings import SESSION_COOKIE
from apps.web.main import app
import core.reporter as reporter
import reporter_worker


class FakeReporterClient:
    sent: list[tuple[str, str]] = []
    fail_forbidden = False

    async def send_message(self, chat_id, text, **_kwargs):
        if type(self).fail_forbidden:
            type(self).fail_forbidden = False
            raise Forbidden("bot was blocked")
        type(self).sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


class FakePollingClient(FakeReporterClient):
    def __init__(self, update, stop):
        self.update = update
        self.stop = stop

    async def get_me(self):
        return SimpleNamespace(id="reporter-24")

    async def get_updates(self, **_kwargs):
        self.stop.set()
        return [self.update]


class ReporterOwnerRecognition(unittest.TestCase):
    def setUp(self):
        if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (DATA / "reporter-owner.sqlite").resolve():
            raise RuntimeError("Refusing to test against a non-isolated database")
        init_db()
        with session_scope() as db:
            for model in (ReporterDeliveryLog, AdminAudit, BaleOwnerIdentity, Tenant, ReporterBot, Owner):
                db.execute(delete(model))
        FakeReporterClient.sent.clear()
        FakeReporterClient.fail_forbidden = False
        reporter.default_client_factory = lambda _token: FakeReporterClient()
        with session_scope() as db:
            db.add(ReporterBot(
                singleton_key="central", bale_bot_id="reporter-24",
                token_ciphertext=encrypt_token("isolated-reporter-token"),
                connection_status="verified", status="active",
            ))
            db.flush()
            admin = Owner(username="isolated-admin", password_hash="unused", role="superadmin")
            owner_a = Owner(username="owner-a", password_hash="unused", role="owner")
            owner_b = Owner(username="owner-b", password_hash="unused", role="owner")
            db.add_all((admin, owner_a, owner_b))
            db.flush()
            self.admin_id, self.owner_a_id, self.owner_b_id = admin.id, owner_a.id, owner_b.id
            self.tenant_a = self._tenant(db, "advisor-a", "Advisor A", owner_a.id)
            self.tenant_a2 = self._tenant(db, "advisor-a2", "Advisor A2", owner_a.id)
            self.tenant_b = self._tenant(db, "advisor-b", "Advisor B", owner_b.id)
            db.add_all((
                self._mapping(self.tenant_a.id, owner_a.id, "user-a", admin.id),
                self._mapping(self.tenant_b.id, owner_b.id, "user-b", admin.id),
            ))
            self.ids = {
                "tenant_a": self.tenant_a.id,
                "tenant_a2": self.tenant_a2.id,
                "tenant_b": self.tenant_b.id,
            }

    @staticmethod
    def _tenant(db, bot_id, name, owner_id):
        tenant = Tenant(
            bot_id=bot_id, display_name=name, bot_type="advisor",
            environment="production", status="connection_verified",
            owner_id=owner_id, config_json="{}",
        )
        db.add(tenant)
        db.flush()
        return tenant

    @staticmethod
    def _mapping(tenant_id, owner_id, user_id, verified_by):
        return BaleOwnerIdentity(
            tenant_id=tenant_id, owner_id=owner_id, bale_user_id=user_id,
            status="verified", verification_method="superadmin_mapping",
            verified_by=verified_by,
        )

    @staticmethod
    def _update(user_id, chat_id, text="/start", chat_type="private"):
        return SimpleNamespace(message=SimpleNamespace(
            text=text,
            from_user=SimpleNamespace(id=user_id, is_bot=False),
            chat=SimpleNamespace(id=chat_id, type=chat_type),
        ))

    def _owner_identity(self, user_id):
        with session_scope() as db:
            return db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == user_id))

    def test_verified_start_links_all_owner_bots_idempotently_and_restarts(self):
        client = FakeReporterClient()
        update = self._update("user-a", "private-chat-a")
        self.assertTrue(asyncio.run(handle_update(update, client, expected_reporter_id="reporter-24")))
        self.assertTrue(client.sent[-1][1].startswith(
            "✅ به مشاور ۲۴ خوش آمدید!\n\n"
            "حساب شما به‌عنوان مدیر بات شناسایی و\n"
            "با موفقیت به مرکز گزارش‌ها متصل شد.\n\n"
            "از این پس، اعلان‌ها و درخواست‌های مربوط\n"
            "به بات‌های شما به‌صورت خودکار از همین‌جا\n"
            "ارسال می‌شوند. 🤝"
        ))
        self.assertIn("حساب شما به‌عنوان مدیر بات شناسایی و", client.sent[-1][1])
        self.assertIn("Advisor A", client.sent[-1][1])
        self.assertIn("Advisor A2", client.sent[-1][1])
        self.assertNotIn("صاحب بات", client.sent[-1][1])
        identity = self._owner_identity("user-a")
        self.assertEqual(identity.reporter_chat_id, "private-chat-a")
        self.assertTrue(identity.reporter_enabled)

        asyncio.run(handle_update(update, client, expected_reporter_id="reporter-24"))
        with session_scope() as db:
            self.assertEqual(db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "user-a")).reporter_chat_id, "private-chat-a")

        engine.dispose()
        self.assertTrue(self._owner_identity("user-a").reporter_enabled)
        first = asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a"], event_type="visit.request", text="گزارش A", idempotency_key="owner-a-1"))
        second = asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a2"], event_type="visit.request", text="گزارش A2", idempotency_key="owner-a-2"))
        self.assertTrue(first and second)
        self.assertEqual([chat for chat, _ in FakeReporterClient.sent[-2:]], ["private-chat-a", "private-chat-a"])
        self.assertIn("Advisor A", FakeReporterClient.sent[-2][1])
        self.assertIn("Advisor A2", FakeReporterClient.sent[-1][1])

    def test_unknown_and_non_private_sender_are_not_linked(self):
        client = FakeReporterClient()
        asyncio.run(handle_update(self._update("unknown-user", "unknown-chat"), client, expected_reporter_id="reporter-24"))
        self.assertIn("هویت", client.sent[-1][1])
        self.assertIsNone(self._owner_identity("unknown-user"))
        asyncio.run(handle_update(self._update("user-a", "group-chat", chat_type="group"), client, expected_reporter_id="reporter-24"))
        self.assertFalse(self._owner_identity("user-a").reporter_enabled)

    def test_bale_chat_type_enum_value_is_accepted(self):
        client = FakeReporterClient()
        update = self._update("user-a", "private-chat-enum")
        update.message.chat.type = SimpleNamespace(value="private")
        asyncio.run(handle_update(update, client, expected_reporter_id="reporter-24"))
        self.assertTrue(self._owner_identity("user-a").reporter_enabled)

    def test_mocked_polling_recognizes_owner_and_subscription_survives_reload(self):
        update = self._update("user-a", "polled-private-chat")
        update.update_id = 1
        stop = asyncio.Event()
        client = FakePollingClient(update, stop)
        _, ciphertext, reporter_id = asyncio.run(reporter_worker._reporter_credentials())
        asyncio.run(reporter_worker._poll_registered_reporter(client, stop, ciphertext, reporter_id))
        self.assertEqual(self._owner_identity("user-a").reporter_chat_id, "polled-private-chat")
        engine.dispose()
        credentials = asyncio.run(reporter_worker._reporter_credentials())
        self.assertIsNotNone(credentials)
        self.assertEqual(credentials[2], "reporter-24")
        self.assertTrue(self._owner_identity("user-a").reporter_enabled)

    def test_owner_isolation_stop_restart_and_destination_refresh(self):
        client = FakeReporterClient()
        asyncio.run(handle_update(self._update("user-a", "chat-a"), client, expected_reporter_id="reporter-24"))
        asyncio.run(handle_update(self._update("user-b", "chat-b"), client, expected_reporter_id="reporter-24"))
        self.assertTrue(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a"], event_type="consultation.request", text="A", idempotency_key="isolation-a")))
        self.assertTrue(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_b"], event_type="consultation.request", text="B", idempotency_key="isolation-b")))
        self.assertEqual([row[0] for row in FakeReporterClient.sent[-2:]], ["chat-a", "chat-b"])

        asyncio.run(handle_update(self._update("user-a", "chat-a", text="/stop"), client, expected_reporter_id="reporter-24"))
        self.assertFalse(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a"], event_type="consultation.request", text="stopped", idempotency_key="isolation-a-stop")))
        self.assertTrue(self._owner_identity("user-b").reporter_enabled)
        asyncio.run(handle_update(self._update("user-a", "new-chat-a"), client, expected_reporter_id="reporter-24"))
        self.assertEqual(self._owner_identity("user-a").reporter_chat_id, "new-chat-a")
        self.assertTrue(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a"], event_type="consultation.request", text="restarted", idempotency_key="isolation-a-restart")))
        self.assertEqual(FakeReporterClient.sent[-1][0], "new-chat-a")

    def test_existing_verified_identity_can_reconnect_after_reporter_replacement(self):
        client = FakeReporterClient()
        asyncio.run(handle_update(self._update("user-a", "old-reporter-chat"), client, expected_reporter_id="reporter-24"))
        with session_scope() as db:
            central = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
            central.bale_bot_id = "reporter-replacement"
        asyncio.run(handle_update(
            self._update("user-a", "replacement-private-chat"),
            client,
            expected_reporter_id="reporter-replacement",
        ))
        identity = self._owner_identity("user-a")
        self.assertTrue(identity.reporter_enabled)
        self.assertEqual(identity.reporter_bot_id, "reporter-replacement")
        self.assertEqual(identity.reporter_chat_id, "replacement-private-chat")

    def test_owner_change_revokes_old_destination_and_blocked_chat_is_disabled(self):
        client = FakeReporterClient()
        asyncio.run(handle_update(self._update("user-a", "old-owner-chat"), client, expected_reporter_id="reporter-24"))
        with session_scope() as db:
            tenant = db.get(Tenant, self.ids["tenant_a"])
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "user-a"))
            tenant.owner_id = self.owner_b_id
            identity.owner_id = self.owner_b_id
            identity.reporter_chat_id = None
            identity.reporter_bot_id = None
            identity.reporter_enabled = False
        self.assertFalse(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_a"], event_type="consultation.request", text="revoked", idempotency_key="owner-changed")))

        with session_scope() as db:
            tenant = db.get(Tenant, self.ids["tenant_b"])
            tenant.status = "connection_verified"
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == "user-b"))
            identity.reporter_chat_id = "blocked-chat"
            identity.reporter_bot_id = "reporter-24"
            identity.reporter_enabled = True
        FakeReporterClient.fail_forbidden = True
        self.assertFalse(asyncio.run(reporter.deliver_report(tenant_id=self.ids["tenant_b"], event_type="consultation.request", text="blocked", idempotency_key="blocked-chat")))
        self.assertFalse(self._owner_identity("user-b").reporter_enabled)

    def test_unconfigured_reporter_and_customer_messages(self):
        client = FakeReporterClient()
        with session_scope() as db:
            central = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
            central.status = "inactive"
        asyncio.run(handle_update(self._update("user-a", "chat-a"), client, expected_reporter_id="reporter-24"))
        self.assertIn("آماده نیست", client.sent[-1][1])
        self.assertFalse(self._owner_identity("user-a").reporter_enabled)
        self.assertFalse(asyncio.run(handle_update(self._update("user-a", "chat-a", text="سلام"), client, expected_reporter_id="reporter-24")))

    def test_admin_page_shows_owner_connection_without_private_chat_id(self):
        client = FakeReporterClient()
        asyncio.run(handle_update(self._update("user-a", "admin-private-chat"), client, expected_reporter_id="reporter-24"))
        with session_scope() as db:
            admin = db.get(Owner, self.admin_id)
            session = issue_session(admin.id, admin.role, 300)
        with TestClient(app) as web_client:
            web_client.cookies.set(SESSION_COOKIE, session)
            page = web_client.get("/admin/reporter")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Advisor A", page.text)
        self.assertIn("اعلان‌ها فعال", page.text)
        self.assertNotIn("admin-private-chat", page.text)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        engine.dispose()
        TEMP.cleanup()
