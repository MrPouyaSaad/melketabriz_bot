"""Phase-3 comparison workflow; isolated SQLite and mocked Bale/property API."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-comparison-")
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'compare.db').as_posix()}",
                  BOT_DATA_DIR=TEMP.name, BOT_RUNTIME_ID="compare_a",
                  APP_SECRET_KEY="comparison-test-only")

from core.db import Base, engine, init_db, session_scope  # noqa: E402
from core.models import Owner, Tenant  # noqa: E402
from core.feature_flags import enabled_for_bot, set_feature  # noqa: E402
from core import search_link_cache  # noqa: E402
from bot import api_client, callbacks, handler, keyboards, send  # noqa: E402
from bot.flows import comparison  # noqa: E402
from bot.state import UserState, get_state, user_state  # noqa: E402


def raw(code: str, *, price=6_000_000_000, area=100, year=1400,
        amenities=None, image=False):
    return {"code": code, "title": f"آپارتمان {code}", "city": {"name": "تبریز"},
            "area": {"name": "ولیعصر" if code == "11111" else "رشدیه"},
            "space": area, "totalPrice": price, "isRental": False,
            "isPublished": True, "description": f"توضیحات {code}",
            "images": [{"image": "https://images.example.invalid/a.jpg"}] if image else [],
            "inputs": {"rooms": 2 if code == "11111" else 3, "year": year,
                       "floor": 2, "parking": True, "elevator": code == "22222",
                       "amenities": amenities or []}}


class FakeBale:
    def __init__(self):
        self.messages = []
        self.photos = []
        self.answers = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text, kwargs))

    async def send_photo(self, chat_id, image, **kwargs):
        self.photos.append((chat_id, kwargs.get("caption", "")))

    async def answer_callback_query(self, callback_id, text=""):
        self.answers.append((callback_id, text))


def reply_texts(markup):
    return [str(button.text) for row in getattr(markup, "keyboard", []) for button in row]


def message(text, user=91):
    return SimpleNamespace(text=text, chat_id=user, message_id=1,
                           from_user=SimpleNamespace(id=user, first_name="کاربر", last_name="", username=""))


def callback(data, user=91):
    return SimpleNamespace(data=data, id="callback-1", from_user=message("", user).from_user,
                           message=SimpleNamespace(chat=SimpleNamespace(id=user), chat_id=user,
                                                   message_id=7))


class Comparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with session_scope() as db:
            admin = Owner(username="comparison-admin", password_hash="unused", role="superadmin")
            db.add(admin); db.flush()
            cls.admin_id = admin.id
            db.add_all([Tenant(bot_id="compare_a", display_name="A", bot_type="advisor", environment="test"),
                        Tenant(bot_id="compare_b", display_name="B", bot_type="advisor", environment="test")])

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        TEMP.cleanup()

    def setUp(self):
        user_state.clear()
        self.client = FakeBale()
        send.set_client(self.client)
        self.sources = {bot: {"source_id": bot, "source_version": "1",
                              "site_base": f"https://{bot}.example.invalid"}
                        for bot in ("compare_a", "compare_b")}
        self.source_patch = patch.object(search_link_cache, "_source", side_effect=self.sources.__getitem__)
        self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        with session_scope() as db:
            for bot in ("compare_a", "compare_b"):
                tenant = db.query(Tenant).filter_by(bot_id=bot).one()
                set_feature(db, tenant, "property_comparison", bot == "compare_a", self.admin_id)
        self.lookup_calls = []

        def lookup(code, source):
            self.lookup_calls.append((code, source["__cache_bot_id"]))
            if code == "99999":
                return None
            if code == "88888":
                return {"source_unavailable": True}
            return raw(code, price=6_000_000_000 if code == "11111" else 8_000_000_000,
                       area=100 if code == "11111" else 120,
                       year=1398 if code == "11111" else 1403,
                       amenities=["انباری"] if code == "11111" else ["آسانسور", "لابی"])

        self.lookup_patch = patch.object(api_client, "fetch_property_by_code", side_effect=lookup)
        self.lookup_patch.start()
        self.addCleanup(self.lookup_patch.stop)
        self.addCleanup(lambda: send.set_client(None))

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def test_menu_is_additive_enabled_and_tenant_scoped(self):
        from bot import config_loader as cfg
        old = cfg.MAIN_MENU_CFG
        cfg.MAIN_MENU_CFG = [
            {"action": "menu_visit", "title": "بازدید"},
            {"action": "menu_search", "title": "جستجو"},
            {"action": "menu_search_code", "title": "کد"},
            {"action": "menu_support", "title": "مشاوره"},
            {"action": "menu_start", "title": "شروع"},
        ]
        try:
            with patch("bot.keyboards.runtime_bot_id", return_value="compare_a"):
                self.assertEqual(reply_texts(keyboards.main_reply())[:6],
                                 ["بازدید", "جستجو", "کد", "مشاوره", "شروع", "🧰 ابزارهای هوشمند"])
            with patch("bot.keyboards.runtime_bot_id", return_value="compare_b"):
                self.assertEqual(reply_texts(keyboards.main_reply())[:5],
                                 ["بازدید", "جستجو", "کد", "مشاوره", "شروع"])
                self.assertNotIn("🧰 ابزارهای هوشمند", reply_texts(keyboards.main_reply()))
        finally:
            cfg.MAIN_MENU_CFG = old

    def test_complete_workflow_and_actual_bale_messages(self):
        state = get_state(91)
        self.run_async(comparison.start(91, state))
        self.run_async(comparison.handle_text(91, state, "۱۱۱۱۱"))
        self.run_async(comparison.handle_text(91, state, "22222"))
        self.assertEqual(state.comparison_step, "priority")
        self.run_async(comparison.choose_priority(91, state, "area"))
        self.assertEqual(state.comparison_step, "done")
        texts = [entry[1] for entry in self.client.messages]
        cards = [text for text in texts if text.startswith("ملک اول") or text.startswith("ملک دوم")]
        self.assertEqual(len(cards), 2)
        self.assertIn("کد: ۱۱۱۱۱", cards[0])
        self.assertIn("https://compare_a.example.invalid/p/11111", cards[0])
        self.assertIn("کد: ۲۲۲۲۲", cards[1])
        self.assertEqual(len([text for text in texts if text.startswith("⚖️ مقایسه دو ملک")]), 1)
        self.assertEqual(len([text for text in texts if text.startswith("🧭 جمع‌بندی کارشناسی")]), 1)
        self.assertIn("گزینهٔ ۲", texts[-1])
        self.assertEqual([code for code, _ in self.lookup_calls], ["11111", "22222"])
        self.assertTrue(all(len(text) < 1800 for text in texts))

    def test_real_handler_submenu_and_priority_callback(self):
        with patch.object(handler, "_save_user"), patch.object(handler, "_save_message"), \
             patch.object(handler, "has_bot_user", return_value=True), \
             patch.object(handler, "record_interaction"), \
             patch.object(handler, "resolve_verified_owner"), \
             patch.object(handler, "verified_owner", return_value=False), \
             patch.object(handler, "notify_admins", new_callable=AsyncMock), \
             patch.object(callbacks, "upsert_user"), patch.object(callbacks, "record_interaction"), \
             patch.object(callbacks, "record_button_click"), \
             patch.object(callbacks, "resolve_verified_owner"):
            self.run_async(handler.handle_message(message("🧰 ابزارهای هوشمند")))
            self.assertIn("⚖️ مقایسه دو ملک", reply_texts(self.client.messages[-1][2]["reply_markup"]))
            self.assertIn("بازگشت به منوی اصلی", reply_texts(self.client.messages[-1][2]["reply_markup"]))
            self.run_async(handler.handle_message(message("⚖️ مقایسه دو ملک")))
            self.run_async(handler.handle_message(message("11111")))
            self.run_async(handler.handle_message(message("22222")))
            self.assertEqual(get_state(91).comparison_step, "priority")
            self.run_async(callbacks.handle_callback(callback("comparison_priority_price")))
            self.assertEqual(get_state(91).comparison_step, "done")
            self.assertIn("قیمت مناسب‌تر", self.client.messages[-1][1])
            self.assertTrue(self.client.answers)
            self.assertEqual([code for code, _ in self.lookup_calls], ["11111", "22222"])

    def test_invalid_missing_duplicate_and_outage(self):
        state = UserState()
        self.run_async(comparison.start(91, state))
        for code in ("abc", "99999", "88888"):
            self.run_async(comparison.handle_text(91, state, code))
            self.assertEqual(state.comparison_step, "first")
        self.run_async(comparison.handle_text(91, state, "11111"))
        self.run_async(comparison.handle_text(91, state, "۱۱۱۱۱"))
        self.assertEqual(state.comparison_step, "second")
        self.assertEqual(len([c for c, _ in self.lookup_calls if c == "11111"]), 1)
        self.assertIn("کدهای متفاوت", self.client.messages[-1][1])

    def test_priority_analysis_is_grounded_and_missing_data_visible(self):
        from core.property_selection import _property
        source = self.sources["compare_a"]
        first = _property(raw("11111", price=0, amenities=["پارکینگ"]), source)
        second = _property(raw("22222", price=0, amenities=["آسانسور"]), source)
        card = comparison.property_card(first, "ملک اول")
        self.assertIn("توافقی", card)
        self.assertIn("قیمت هر متر: ثبت نشده", card)
        self.assertIn("امکانات فقط در ۱: پارکینگ", comparison.comparison_text(first, second))
        self.assertNotIn("ارزان‌تر", comparison.analysis_text(first, second, "price"))
        self.assertIn("داده", comparison.analysis_text(first, second, "location"))
        priced = _property(raw("11111", price=6_000_000_000, area=100), source)
        self.assertEqual(priced.price_per_square_meter, 60_000_000)
        self.assertIn("قیمت هر متر کمتر", comparison.analysis_text(priced,
                      _property(raw("22222", price=8_000_000_000, area=100), source), "price"))
        for key, _ in comparison.PRIORITIES:
            self.assertIn("جمع‌بندی", comparison.analysis_text(priced, second, key))

    def test_back_cancel_restart_and_old_callback_guard(self):
        state = get_state(91)
        self.run_async(comparison.start(91, state))
        self.run_async(comparison.handle_text(91, state, "11111"))
        self.run_async(comparison.control(91, state, "back"))
        self.assertEqual(state.comparison_step, "first")
        self.run_async(comparison.control(91, state, "restart"))
        self.assertIsNone(state.comparison_first)
        self.run_async(comparison.control(91, state, "cancel"))
        self.assertEqual(state.comparison_step, "idle")
        self.run_async(comparison.start(91, state))
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="compare_a").one()
            set_feature(db, tenant, "property_comparison", False, self.admin_id)
        self.run_async(callbacks.handle_callback(callback("comparison_priority_general")))
        self.assertIn("غیرفعال", self.client.answers[-1][1])
        self.assertEqual(state.comparison_step, "idle")

    def test_second_tenant_uses_its_own_source_and_flag(self):
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="compare_b").one()
            set_feature(db, tenant, "property_comparison", True, self.admin_id)
        previous = os.environ["BOT_RUNTIME_ID"]
        os.environ["BOT_RUNTIME_ID"] = "compare_b"
        try:
            self.assertIn("🧰 ابزارهای هوشمند", reply_texts(keyboards.main_reply()))
            state = UserState()
            self.run_async(comparison.start(92, state))
            self.run_async(comparison.handle_text(92, state, "11111"))
            self.assertEqual(self.lookup_calls, [("11111", "compare_b")])
            self.assertIn("https://compare_b.example.invalid/p/11111", self.client.messages[-2][1])
        finally:
            os.environ["BOT_RUNTIME_ID"] = previous

    def test_future_unimplemented_flag_does_not_expose_tools(self):
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="compare_a").one()
            set_feature(db, tenant, "property_comparison", False, self.admin_id)
            set_feature(db, tenant, "property_favorites", True, self.admin_id)
        self.assertFalse(enabled_for_bot("compare_a", "property_comparison"))
        self.assertNotIn("🧰 ابزارهای هوشمند", reply_texts(keyboards.main_reply()))

    def test_active_flow_disabled_and_direct_text_blocked(self):
        state = get_state(91)
        self.run_async(comparison.start(91, state))
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="compare_a").one()
            set_feature(db, tenant, "property_comparison", False, self.admin_id)
        with patch.object(handler, "_save_user"), patch.object(handler, "_save_message"), \
             patch.object(handler, "has_bot_user", return_value=True), \
             patch.object(handler, "record_interaction"), \
             patch.object(handler, "resolve_verified_owner"), \
             patch.object(handler, "verified_owner", return_value=False), \
             patch.object(handler, "notify_admins", new_callable=AsyncMock):
            self.run_async(handler.handle_message(message("11111")))
            self.assertEqual(state.comparison_step, "idle")
            self.assertIn("غیرفعال", self.client.messages[-1][1])
            self.run_async(handler.handle_message(message("⚖️ مقایسه دو ملک")))
            self.assertIn("غیرفعال", self.client.messages[-1][1])
        self.assertEqual(self.lookup_calls, [])

    def test_primary_image_is_sent_when_cached_download_available(self):
        from core.property_selection import _property
        prop = _property(raw("11111", image=True), self.sources["compare_a"])
        image = Path(TEMP.name) / "fake-image.jpg"
        image.write_bytes(b"mocked-image")
        with patch("bot.images.download_property_images_sync", return_value=([str(image)], "")):
            self.run_async(comparison._send_card(91, prop, "ملک اول"))
        self.assertEqual(len(self.client.photos), 1)
        self.assertIn("کد: ۱۱۱۱۱", self.client.photos[0][1])
        self.assertLess(len(self.client.photos[0][1]), 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
