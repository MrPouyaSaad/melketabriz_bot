"""Isolated checks for the advisor-bot sharing entry point."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


DATA = tempfile.TemporaryDirectory(prefix="advisor24-share-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{os.path.join(DATA.name, 'share.sqlite')}",
    APP_SECRET_KEY="isolated-share-test-key",
    TOKEN_ENCRYPTION_KEY="v8r7R7vO4vVv0V9k2s2W7V5x7z8f2n3m4a5b6c7d8e9=",
    BOT_RUNTIME_ID="share_fixture",
    APP_BASE_URL="https://share.example.test",
)

from core.db import Base, engine, init_db, session_scope
from core.models import BaleBotIdentity, CatalogSettings, Tenant
from core.share import share_logo_bytes_for_bot, share_payload_for_bot, share_payload_for_username, share_stats
import json
from bot import keyboards
from bot.flows import share
from bot import config_loader as CFG
from bot import handler
from bot.texts import TEXTS


class AssistantShareSmoke(unittest.TestCase):
    @staticmethod
    def _logo(color):
        from PIL import Image
        image = Image.new("RGBA", (40, 20), color)
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(engine)
        init_db()
        with session_scope() as db:
            tenant = Tenant(bot_id="share_fixture", display_name="مشاور آزمایشی", environment="test", status="active")
            db.add(tenant)
            db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="bale-share-fixture", username="advisor_fixture", display_name="مشاور آزمایشی"))
            second = Tenant(bot_id="share_fixture_two", display_name="دستیار دوم", environment="test", status="active")
            db.add(second)
            db.flush()
            db.add(BaleBotIdentity(tenant_id=second.id, bale_bot_id="bale-share-fixture-two", username="advisor_fixture_two", display_name="دستیار دوم"))
            cls.logo_one = cls._logo((220, 40, 70, 255))
            cls.logo_two = cls._logo((30, 90, 210, 255))
            db.add_all([
                CatalogSettings(tenant_id=tenant.id, logo_png=base64.b64encode(cls.logo_one).decode("ascii")),
                CatalogSettings(tenant_id=second.id, logo_png=base64.b64encode(cls.logo_two).decode("ascii")),
            ])

    @classmethod
    def tearDownClass(cls):
        from core.app_logging import shutdown_database_logs
        if not shutdown_database_logs():
            raise RuntimeError("share smoke logging worker did not stop")
        engine.dispose()
        DATA.cleanup()

    def test_main_keyboard_contains_share_for_default_and_custom_menu(self):
        old = CFG.MAIN_MENU_CFG
        try:
            CFG.MAIN_MENU_CFG = []
            default_rows = keyboards.main_reply().keyboard
            default_labels = [getattr(x, "text", "") for row in default_rows for x in row]
            self.assertIn(TEXTS["menu_share_assistant"], default_labels)
            self.assertTrue(any(
                TEXTS["btn_restart_bot"] in [getattr(button, "text", "") for button in row]
                and TEXTS["menu_share_assistant"] in [getattr(button, "text", "") for button in row]
                for row in default_rows
            ))
            CFG.MAIN_MENU_CFG = [{"action": "menu_search", "title": "جستجو"}]
            custom_rows = keyboards.main_reply().keyboard
            custom_labels = [getattr(x, "text", "") for row in custom_rows for x in row]
            self.assertIn(TEXTS["menu_share_assistant"], custom_labels)
        finally:
            CFG.MAIN_MENU_CFG = old

    def test_payload_is_tenant_specific_and_contains_no_secret(self):
        payload = share_payload_for_bot("share_fixture")
        self.assertEqual(payload["official_url"], "https://ble.ir/advisor_fixture")
        self.assertEqual(payload["share_url"], "https://share.example.test/share/advisor_fixture")
        self.assertEqual(share_payload_for_username("@advisor_fixture")["bot_id"], "share_fixture")
        self.assertEqual(share_payload_for_bot("share_fixture_two")["official_url"], "https://ble.ir/advisor_fixture_two")
        self.assertNotIn("token", payload["message"].lower())
        self.assertNotIn("session", payload["message"].lower())
        self.assertIn("🏡", payload["message"])
        self.assertIn("جست‌وجوی ملک", payload["message"])

    def test_send_share_sends_one_real_photo_with_caption_and_no_webview(self):
        fake_photo = AsyncMock(return_value=SimpleNamespace(message_id=9001))
        fake_text = AsyncMock()
        from core.db import session_scope
        with session_scope() as db:
            before = share_stats(db, "share_fixture")
        # Use a dedicated user so the bounded event dedupe cannot collide with
        # another test in this isolated database.
        with patch.object(share, "send_photo", fake_photo), patch.object(share, "send_text", fake_text):
            self.assertTrue(asyncio.run(share.send_share(100, "share_fixture", bale_user_id="photo-user")))
        self.assertEqual(fake_photo.await_count, 1)
        self.assertEqual(fake_text.await_count, 0)
        photo = fake_photo.await_args.args[1]
        self.assertEqual(getattr(photo, "filename", ""), "assistant-logo.png")
        self.assertEqual(getattr(photo, "content_type", ""), "image/png")
        self.assertTrue(getattr(photo, "content", b"").startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(getattr(photo, "content", b""), self.logo_one)
        caption = fake_photo.await_args.kwargs["caption"]
        self.assertIn("https://ble.ir/advisor_fixture", caption)
        self.assertNotIn("web_app", fake_photo.await_args.kwargs)
        self.assertNotIn("photo-user", caption)
        markup = fake_photo.await_args.kwargs["reply_markup"]
        buttons = [button for row in markup.inline_keyboard for button in row]
        self.assertTrue(all(getattr(button, "web_app", None) is None for button in buttons))
        self.assertTrue(any(getattr(button, "url", None) for button in buttons))
        self.assertTrue(any(getattr(button, "copy_text", None) is not None for button in buttons))
        self.assertFalse(any("variant=logo" in str(getattr(button, "url", "") or "") for button in buttons))

        with session_scope() as db:
            after = share_stats(db, "share_fixture")
        self.assertGreaterEqual(after["share_request"], before["share_request"] + 1)
        self.assertGreaterEqual(after["share_photo_sent"], before["share_photo_sent"] + 1)

    def test_logo_is_tenant_specific_and_no_generated_card_is_used(self):
        self.assertEqual(share_logo_bytes_for_bot("share_fixture"), self.logo_one)
        self.assertEqual(share_logo_bytes_for_bot("share_fixture_two"), self.logo_two)
        self.assertNotEqual(self.logo_one, self.logo_two)
        source = Path("bot/flows/share.py").read_text(encoding="utf-8")
        self.assertNotIn("render_share_card", source)
        self.assertNotIn("qrcode", source.lower())

    def test_missing_logo_sends_full_text_without_image_or_webview(self):
        fake_photo = AsyncMock()
        fake_text = AsyncMock(return_value=SimpleNamespace(message_id=9002))
        with patch.object(share, "share_logo_bytes_for_bot", return_value=None), \
                patch.object(share, "send_photo", fake_photo), patch.object(share, "send_text", fake_text):
            self.assertTrue(asyncio.run(share.send_share(101, "share_fixture", bale_user_id="fallback-user")))
        fake_photo.assert_not_awaited()
        fake_text.assert_awaited_once()
        self.assertIn("https://ble.ir/advisor_fixture", fake_text.await_args.args[1])

    def test_bale_photo_transport_passes_input_file_and_caption(self):
        from bot import send as transport
        from baleRobot import InputFile

        class FakeClient:
            def __init__(self):
                self.calls = []

            async def send_photo(self, chat_id, photo, **kwargs):
                self.calls.append((chat_id, photo, kwargs))
                return SimpleNamespace(message_id=9003)

        fake_client = FakeClient()
        old_client = transport.get_client()
        transport.set_client(fake_client)
        try:
            result = asyncio.run(transport.send_photo(
                102, InputFile(b"synthetic-image", filename="card.png", content_type="image/png"),
                caption="کپشن آزمایشی https://ble.ir/advisor_fixture",
            ))
        finally:
            transport.set_client(old_client)
        self.assertIsNotNone(result)
        self.assertEqual(len(fake_client.calls), 1)
        chat_id, photo, kwargs = fake_client.calls[0]
        self.assertEqual(chat_id, 102)
        self.assertEqual(photo.filename, "card.png")
        self.assertEqual(kwargs["caption"], "کپشن آزمایشی https://ble.ir/advisor_fixture")

    def test_backend_flag_hides_menu_but_keeps_owner_reenable_state(self):
        with session_scope() as db:
            tenant = db.query(Tenant).filter(Tenant.bot_id == "share_fixture").one()
            tenant.config_json = json.dumps({"share_enabled": False}, ensure_ascii=False)
        try:
            self.assertIsNone(share_payload_for_bot("share_fixture"))
            disabled = share_payload_for_bot("share_fixture", include_disabled=True)
            self.assertFalse(disabled["share_enabled"])
            old = CFG.MAIN_MENU_CFG
            CFG.MAIN_MENU_CFG = []
            labels = [getattr(x, "text", "") for row in keyboards.main_reply().keyboard for x in row]
            self.assertNotIn(TEXTS["menu_share_assistant"], labels)
            CFG.MAIN_MENU_CFG = old
        finally:
            with session_scope() as db:
                tenant = db.query(Tenant).filter(Tenant.bot_id == "share_fixture").one()
                tenant.config_json = "{}"

    def test_public_page_has_open_graph_and_needs_no_session(self):
        from fastapi.testclient import TestClient
        from apps.web.main import app
        with TestClient(app) as client:
            response = client.get("/share/advisor_fixture")
            self.assertEqual(response.status_code, 200)
            self.assertIn('property="og:title"', response.text)
            self.assertIn("https://ble.ir/advisor_fixture", response.text)
            self.assertIn("یک انتخاب هوشمند", response.text)
            self.assertIn("پیش‌نمایش پیام", response.text)
            self.assertIn("با قدرت مشاور ۲۴", response.text)
            self.assertNotIn("share-referral-summary", response.text)
            self.assertIn("data-logo-url", response.text)
            self.assertIn("navigator.canShare", Path("apps/web/static/js/share.js").read_text(encoding="utf-8"))
            self.assertIn("share_sheet_request", response.text + Path("apps/web/static/js/share.js").read_text(encoding="utf-8"))
            logo = client.get("/share/advisor_fixture/image", params={"variant": "logo"})
            self.assertEqual(logo.status_code, 200)
            self.assertEqual(logo.headers.get("content-type"), "image/png")
            self.assertEqual(logo.content, self.logo_one)
        self.assertIn("navigator.share", (Path("apps/web/static/js/share.js")).read_text(encoding="utf-8"))


    def test_handler_routes_share_button(self):
        old = CFG.MAIN_MENU_CFG
        CFG.MAIN_MENU_CFG = [{"action": "menu_share_assistant", "title": TEXTS["menu_share_assistant"]}]
        message = SimpleNamespace(
            text=TEXTS["menu_share_assistant"],
            chat_id=777,
            message_id=778,
            from_user=SimpleNamespace(id="share-user", first_name="Test", username="", last_name=""),
        )
        try:
            routed = AsyncMock()
            with patch.object(handler, "resolve_verified_owner"), \
                    patch.object(handler, "_save_user", return_value=False), \
                    patch.object(handler, "_save_message"), \
                    patch.object(handler, "record_interaction"), \
                    patch.object(handler, "verified_owner", return_value=False), \
                    patch.object(handler, "notify_admins", new_callable=AsyncMock), \
                    patch.object(handler, "record_button_click"), \
                    patch.object(handler.flow_share, "send_share", routed):
                asyncio.run(handler.handle_message(message, update_key="share-route"))
            routed.assert_awaited_once_with(777, bale_user_id="share-user")
        finally:
            CFG.MAIN_MENU_CFG = old


if __name__ == "__main__":
    unittest.main()
