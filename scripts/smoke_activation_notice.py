"""Isolated activation-notice lifecycle tests with a mocked Bale client."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-activation-notice-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'activation.sqlite').as_posix()}",
    REPORTER_BACKUP_DIR=str(DATA / "backups"),
    BOT_ENVIRONMENT="production",
    BOT_RUNTIME_ALLOWED_IDS="activation-once,activation-legacy,activation-concurrent,activation-uncertain,activation-client-retry",
    BOT_RUNTIME_DISABLED_IDS="",
)
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from core.db import Base, engine, init_db, session_scope
from core.models import BotActivationNotice, Order, Subscription, Tenant
from core.security import encrypt_token
from core import runtime


class FakeClient:
    sent: list[tuple[str, str]] = []
    fail_next = False

    async def send_message(self, chat_id, text):
        await asyncio.sleep(0.01)
        if type(self).fail_next:
            type(self).fail_next = False
            raise RuntimeError("mock send failure")
        type(self).sent.append((str(chat_id), str(text)))

    async def aclose(self):
        return None


class FakeProcess:
    def poll(self):
        return None


class ActivationNotices(unittest.TestCase):
    def setUp(self):
        if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != (DATA / "activation.sqlite").resolve():
            raise RuntimeError("Refusing to test against a non-isolated database")
        Base.metadata.drop_all(engine)
        init_db()
        FakeClient.sent.clear()
        FakeClient.fail_next = False
        self.factory = runtime.default_client_factory
        runtime.default_client_factory = lambda _token: FakeClient()
        self.addCleanup(self._restore_factory)

    def _restore_factory(self):
        runtime.default_client_factory = self.factory

    @staticmethod
    def _add_tenant(db, bot_id, *, config=None):
        tenant = Tenant(
            bot_id=bot_id, display_name=bot_id, bot_type="advisor",
            environment="production", status="active", token_ciphertext=encrypt_token("mock-token"),
            config_json=json.dumps(config or {}),
        )
        db.add(tenant)
        db.flush()
        order = Order(bot_id=bot_id, snapshot_json='{"bale_user_id":"buyer-private-id"}')
        db.add(order)
        db.flush()
        db.add(Subscription(bot_id=bot_id, order_id=order.id, status="active"))
        return tenant

    @staticmethod
    def _supervisor(bot_id):
        supervisor = runtime.RuntimeSupervisor(base_dir=DATA)
        supervisor.processes[bot_id] = FakeProcess()
        return supervisor

    @staticmethod
    def _write_poll_event(bot_id):
        event_dir = DATA / "runtime_data" / bot_id
        event_dir.mkdir(parents=True, exist_ok=True)
        (event_dir / "runtime_events.jsonl").write_text(
            '{"event":"polling_active"}\n', encoding="utf-8",
        )

    def test_poll_delivers_once_and_restart_reuses_durable_marker(self):
        with session_scope() as db:
            self._add_tenant(db, "activation-once")
        self._write_poll_event("activation-once")

        asyncio.run(self._supervisor("activation-once").refresh_runtime())
        self.assertEqual(len(FakeClient.sent), 1)
        asyncio.run(self._supervisor("activation-once").refresh_runtime())
        self.assertEqual(len(FakeClient.sent), 1)

        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "activation-once"))
            self.assertEqual(notice.status, "delivered")
            self.assertEqual(notice.attempts, 1)
            self.assertIn("ready_notified_at", json.loads(tenant.config_json))

    def test_legacy_active_tenant_is_suppressed(self):
        with session_scope() as db:
            tenant = self._add_tenant(
                db, "activation-legacy",
                config={"last_successful_poll_at": "2025-01-01T00:00:00+00:00"},
            )
            should_send = runtime.RuntimeSupervisor._register_ready_notice(
                db, tenant, was_previously_active=True,
            )
            self.assertFalse(should_send)
        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            self.assertEqual(notice.status, "suppressed_legacy")
        self.assertEqual(FakeClient.sent, [])

    def test_concurrent_workers_claim_one_delivery(self):
        with session_scope() as db:
            tenant = self._add_tenant(db, "activation-concurrent")
            self.assertTrue(runtime.RuntimeSupervisor._register_ready_notice(
                db, tenant, was_previously_active=False,
            ))
        first = self._supervisor("activation-concurrent")
        second = self._supervisor("activation-concurrent")
        async def send_concurrently():
            await asyncio.gather(
                first._notify_ready("activation-concurrent"),
                second._notify_ready("activation-concurrent"),
            )
        asyncio.run(send_concurrently())
        self.assertEqual(len(FakeClient.sent), 1)
        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            self.assertEqual(notice.status, "delivered")
            self.assertEqual(notice.attempts, 1)

    def test_unknown_send_outcome_is_not_replayed(self):
        with session_scope() as db:
            tenant = self._add_tenant(db, "activation-uncertain")
            runtime.RuntimeSupervisor._register_ready_notice(
                db, tenant, was_previously_active=False,
            )
        FakeClient.fail_next = True
        supervisor = self._supervisor("activation-uncertain")
        asyncio.run(supervisor._notify_ready("activation-uncertain"))
        asyncio.run(supervisor._notify_ready("activation-uncertain"))
        self.assertEqual(FakeClient.sent, [])
        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            self.assertEqual(notice.status, "uncertain")
            self.assertEqual(notice.attempts, 1)

    def test_client_creation_failure_remains_retryable(self):
        with session_scope() as db:
            tenant = self._add_tenant(db, "activation-client-retry")
            runtime.RuntimeSupervisor._register_ready_notice(
                db, tenant, was_previously_active=False,
            )

        def unavailable(_token):
            raise RuntimeError("mock client unavailable")

        runtime.default_client_factory = unavailable
        supervisor = self._supervisor("activation-client-retry")
        asyncio.run(supervisor._notify_ready("activation-client-retry"))
        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            self.assertEqual(notice.status, "pending")
            self.assertEqual(notice.attempts, 1)

        runtime.default_client_factory = lambda _token: FakeClient()
        asyncio.run(supervisor._notify_ready("activation-client-retry"))
        self.assertEqual(len(FakeClient.sent), 1)
        with session_scope() as db:
            notice = db.scalar(select(BotActivationNotice))
            self.assertEqual(notice.status, "delivered")
            self.assertEqual(notice.attempts, 2)


if __name__ == "__main__":
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
    finally:
        engine.dispose()
        TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
