"""Reporter and deep-link regressions with a temporary DB and blocked network."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-reporter-links-")
DATA = Path(TEMP.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{(DATA / 'test.sqlite').as_posix()}",
    BOT_RUNTIME_ID="regression_a", BOT_CONFIG_PATH=str(DATA / "config.json"),
    BOT_DATA_DIR=str(DATA), BOT_SOURCE_CONFIG_FILE=str(DATA / "source.json"),
    BOT_SHARE_CACHE_FILE=str(DATA / "share.json"), IMAGES_DIR=str(DATA / "images"),
)
from cryptography.fernet import Fernet
os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
import dotenv
dotenv.load_dotenv = lambda *_args, **_kwargs: False
config = ModuleType("config")
config.IMAGES_DIR = str(DATA / "images")
config.IMAGE_PROXY = config.CDN_BASE = config.API_BASE_URL = "https://example.invalid"
sys.modules["config"] = config

from sqlalchemy import select
from core.db import Base, engine, init_db, session_scope
from core.models import BaleOwnerIdentity, BotSearchLink, Owner, ReporterBot, ReporterDeliveryLog, Tenant
from core.security import encrypt_token
import core.reporter as reporter
import bot.reporter_handler as reporter_handler
from bot import callbacks, share_links
from bot.flows import search
from bot.state import get_state, user_state


class ReporterLinks(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        init_db()
        user_state.clear()
        self.sent = []
        client = SimpleNamespace(send_message=AsyncMock(side_effect=lambda target, text: self.sent.append((target, text))), aclose=AsyncMock())
        self.client = client
        self.addCleanup(patch.stopall)
        patch.object(reporter, "default_client_factory", return_value=client).start()
        patch.object(reporter, "record_log").start()
        patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")).start()
        with session_scope() as db:
            db.add(ReporterBot(singleton_key="central", bale_bot_id="reporter", status="active", connection_status="verified", token_ciphertext=encrypt_token("fixture")))
            self.tenants = []
            for suffix in ("a", "b"):
                owner = Owner(username=suffix, password_hash="unused")
                db.add(owner); db.flush()
                tenant = Tenant(bot_id="regression_" + suffix, display_name=suffix, owner_id=owner.id, status="active", config_json="{}")
                db.add(tenant); db.flush()
                db.add(BaleOwnerIdentity(tenant_id=tenant.id, owner_id=owner.id, bale_user_id="owner_" + suffix, status="verified", verification_method="admin_mapping", verified_by=owner.id, reporter_chat_id="chat_" + suffix, reporter_bot_id="reporter", reporter_enabled=True))
                self.tenants.append(tenant.id)

    def test_empty_reporter_updates_are_ignored(self):
        for text in (None, "", "   ", "hello"):
            with self.subTest(text=text):
                self.assertFalse(asyncio.run(reporter_handler.handle_update(SimpleNamespace(text=text), self.client)))

    def test_reporter_timeout_is_durable_and_retryable(self):
        async def slow(*_args):
            await asyncio.sleep(60)
        self.client.send_message.side_effect = slow
        async def cancel():
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(reporter.deliver_report(tenant_id=self.tenants[0], event_type="visit.request", text="fixture", idempotency_key="cancel"), 0.02)
        asyncio.run(cancel())
        with session_scope() as db:
            row = db.scalar(select(ReporterDeliveryLog))
            self.assertEqual(row.status, "failed")
        self.client.send_message.side_effect = lambda target, text: self.sent.append((target, text))
        self.assertEqual(asyncio.run(reporter.retry_failed_reports()), 1)
        self.assertEqual(len(self.sent), 1)

    def test_idempotency_is_tenant_scoped(self):
        for tenant_id in self.tenants:
            self.assertTrue(asyncio.run(reporter.deliver_report(tenant_id=tenant_id, event_type="visit.request", text="fixture", idempotency_key="same-user-and-update")))
        for tenant_id in self.tenants:
            self.assertTrue(asyncio.run(reporter.deliver_report(tenant_id=tenant_id, event_type="visit.request", text="fixture", idempotency_key="same-user-and-update")))
        self.assertEqual([target for target, _ in self.sent], ["chat_a", "chat_b"])

    def test_missing_reporter_destination_is_rejected(self):
        with session_scope() as db:
            identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == self.tenants[0]))
            identity.reporter_chat_id = None
        self.assertFalse(asyncio.run(reporter.deliver_report(tenant_id=self.tenants[0], event_type="visit.request", text="fixture", idempotency_key="invalid-destination")))

    def test_expiring_links_survive_sqlite_round_trip(self):
        for suffix, delta, expected in (("future", 60, "active"), ("past", -60, "expired")):
            with session_scope() as db:
                db.add(BotSearchLink(bot_id="regression_a", short_id=suffix, title=suffix, filters_json='{"mode":"codes","codes":["1"]}', expires_at=datetime.now(timezone.utc) + timedelta(seconds=delta)))
            self.assertEqual(share_links.load_link(suffix, "regression_a")[0], expected)

    def test_code_link_continue_drains_current_buffer(self):
        self._assert_buffer_continues("codes")

    def test_filter_link_continue_drains_current_buffer(self):
        self._assert_buffer_continues("filters")

    def _assert_buffer_continues(self, mode):
        state = get_state(123)
        state.share_link = {"filters": {"mode": mode}}
        state.send_buffer = [{"code": "11"}]
        state.send_link_has_more = mode == "filters"
        call = SimpleNamespace(from_user=SimpleNamespace(id=123), message=SimpleNamespace(chat=SimpleNamespace(id=456)))
        async def check():
            with patch.object(callbacks, "answer", new_callable=AsyncMock), patch.object(callbacks, "set_markup", new_callable=AsyncMock), patch.object(search, "load_next_link_page", new_callable=AsyncMock, return_value=False) as load, patch.object(search, "run_send_session", new_callable=AsyncMock) as send:
                await callbacks.handle_continue_yes(call)
                await asyncio.sleep(0)
                send.assert_awaited_once_with(123, 456)
                if mode == "codes":
                    load.assert_not_awaited()
                else:
                    load.assert_awaited_once_with(123, 456, state)
        asyncio.run(check())

    def test_failed_page_load_keeps_retry_button(self):
        state = get_state(123)
        state.share_link = {"filters": {"mode": "filters"}}
        state.send_buffer = []
        state.send_link_has_more = True
        call = SimpleNamespace(from_user=SimpleNamespace(id=123), message=SimpleNamespace(chat=SimpleNamespace(id=456)))
        async def check():
            with patch.object(callbacks, "answer", new_callable=AsyncMock), patch.object(callbacks, "set_markup", new_callable=AsyncMock) as markup, patch.object(search, "load_next_link_page", new_callable=AsyncMock, return_value=False), patch.object(search, "run_send_session", new_callable=AsyncMock) as send:
                await callbacks.handle_continue_yes(call)
                await asyncio.sleep(0)
                send.assert_not_awaited()
                markup.assert_not_awaited()
        asyncio.run(check())


if __name__ == "__main__":
    try:
        result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
    finally:
        engine.dispose()
        TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
