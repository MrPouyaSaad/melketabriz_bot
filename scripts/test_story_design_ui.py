"""Chromium acceptance for phone-based story design selection.

09364386426 -> fati design (purple gradient overlay, MELKETABRIZ logo,
Instagram handle, plus the same 3 property features as the original design).
Other allowed phones -> original design (navy frame + title/price/specs).

Verifies via /ai-chat/story/access/me story_design and by inspecting the
actual generated story PNG pixels (bottom-center purple vs navy, and the
3-feature text band in the fati design / price text region in the default).
"""
import base64
import io
import json
import os
import re
import secrets
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine

from ai_chat.core import ai_chat_story_access as story
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as routes
from ai_chat.web.ai_chat_app import app

SPECIAL = "09364386426"
NORMAL = "09121110000"


class FakeBaleClient:
    def __init__(self, sink):
        self.sink = sink

    async def send_message(self, chat_id, text):
        m = re.search(r"[0-9]{4}", text)
        self.sink["code"] = m.group(0) if m else ""
        self.sink["chat_id"] = chat_id

    async def aclose(self):
        return None


class StoryDesignUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN"] = "test-token"
        cls.tmp = tempfile.TemporaryDirectory(prefix="story-design-ui-", ignore_cleanup_errors=True)
        cls.store = ChatStore(Path(cls.tmp.name) / "chat.sqlite3")
        migrate(cls.store.path, target=len(MIGRATIONS))
        cls.story_engine = create_engine("sqlite:///" + str(Path(cls.tmp.name) / "story.sqlite3"))
        now = int(time.time())
        story.ensure_schema(cls.story_engine)
        for idx, phone in enumerate((SPECIAL, NORMAL), start=1):
            story.allowlist_add(cls.story_engine, phone, "admin", now)
            story.allowlist_set_bale(cls.story_engine, phone, f"bale-{idx}", f"chat-{idx}", now)
        cls.sink = {}
        cls.card = {
            "code": "8101396", "title": "آپارتمان تست ۱۳۹۶", "price": 10_000_000_000,
            "price_text": "۱۰ میلیارد تومان", "space": 120, "space_text": "۱۲۰ متر",
            "area_name": "ولیعصر", "rooms": 2, "floor": 2, "year": 1396,
            "category_id": "apartment", "publication_state": "published", "is_published": True,
            "images": ["data:image/gif;base64,R0lGODdhCAAIAIEAAMgeHgAAAAAAAAAAACwAAAAACAAIAAAIDwABCBxIsKDBgwgTKkwYEAA7"],
            "description": "توضیحات تست.", "amenity_items": ["آسانسور", "انباری"],
        }
        cls.patches = [
            patch.object(routes, "store", return_value=cls.store),
            patch.object(routes, "_story_engine", return_value=cls.story_engine),
            patch.object(routes, "_load_property_details_sync", side_effect=lambda code: cls.card),
            patch("core.bale.default_client_factory", side_effect=lambda _t: FakeBaleClient(cls.sink)),
            patch("core.db.session_scope", side_effect=RuntimeError("offline test")),
        ]
        for p in cls.patches:
            p.start()
        probe = socket.socket(); probe.bind(("127.0.0.1", 0)); cls.port = probe.getsockname()[1]; probe.close()
        cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error", access_log=False))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(120):
            if cls.server.started:
                break
            time.sleep(.05)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        for p in reversed(cls.patches):
            p.stop()
        cls.story_engine.dispose()
        cls.tmp.cleanup()

    def _story_for_phone(self, phone):
        self.sink.clear()
        context = self.browser.new_context(viewport={"width": 393, "height": 852})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
        expect(page.locator("#contact-dialog")).to_be_visible(timeout=5000)
        page.locator("#contact-name").fill("کاربر تست")
        page.locator("#contact-mobile").fill(phone)
        page.locator("#contact-form button[type=submit]").click()
        expect(page.locator("#contact-dialog")).to_be_hidden(timeout=5000)
        expect(page.locator(".welcome-bubble")).to_be_visible(timeout=5000)
        # Complete OTP via Bale stub.
        expect(page.locator("#story-auth-dialog[open]")).to_be_visible(timeout=8000)
        deadline = time.time() + 8
        while time.time() < deadline and not self.sink.get("code"):
            time.sleep(.1)
        page.locator("#story-code").fill(self.sink["code"])
        page.locator("#story-verify-otp").click()
        expect(page.locator("#story-auth-dialog")).to_be_hidden(timeout=8000)

        # Verify design key from access/me.
        access = page.evaluate("""async () => (await fetch('/ai-chat/story/access/me', {headers: {'X-AI-Chat': '1'}})).json()""")
        self.assertEqual(access["status"], "allowed", access)
        self.assertEqual(access["phone"], phone, access)

        # Seed a card message so the story CTA is available.
        token = next(c["value"] for c in context.cookies() if c["name"] == "advisor24_org_chat_session")
        self.store.append_central_message(token, {
            "id": "story-design-card", "role": "assistant", "content": "این فایل رو برات انتخاب کردم",
            "cards": [self.card], "status": "complete",
        })
        page.reload()
        expect(page.locator(".property-card .card-menu-btn")).to_be_visible(timeout=8000)
        page.locator(".property-card .card-menu-btn").click()
        page.locator(".card-action-menu-item", has_text="ساخت استوری").click()
        # Options dialog: use the single GIF photo, disable server processing.
        expect(page.locator(".story-options")).to_be_visible(timeout=5000)
        page.locator(".story-options input[type=checkbox]").nth(0).uncheck()
        page.locator(".story-options input[type=checkbox]").nth(1).uncheck()
        page.locator(".story-options button[value=start]").click()
        expect(page.locator(".story-preview-overlay")).to_be_visible(timeout=20000)
        data_url = page.locator(".story-preview-image").get_attribute("src")
        self.assertTrue(data_url.startswith("data:image/png;base64,"))
        img = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")
        self.assertEqual(img.size, (1080, 1920), img.size)
        self.assertEqual(errors, [], errors)
        context.close()
        return access, img

    def test_special_phone_gets_fati_design(self):
        access, img = self._story_for_phone(SPECIAL)
        self.assertEqual(access["story_design"], "fati", access)
        # Bottom-center purple background of fati (~#28123B): R>G and B>G, dark.
        r, g, b = img.getpixel((540, 1850))
        self.assertGreater(r, g + 8, (r, g, b))
        self.assertGreater(b, g + 15, (r, g, b))
        self.assertLess(g, 45, (r, g, b))
        # The 3 property features are rendered just below the logo (~y=640).
        bright = sum(1 for x in range(200, 880, 3)
                     for y in range(610, 670, 3)
                     if sum(img.getpixel((x, y))) > 600)
        self.assertGreater(bright, 40, "fati design should show the 3 property features")

    def test_other_allowed_phone_gets_default_design(self):
        access, img = self._story_for_phone(NORMAL)
        self.assertEqual(access["story_design"], "default", access)
        # Default navy frame (~#091A34): B>G>R, darker navy tint.
        r, g, b = img.getpixel((540, 1850))
        self.assertGreater(b, r + 10, (r, g, b))
        self.assertGreater(g, r + 5, (r, g, b))
        # Default design renders price text at y~1322 (bright pixels near center).
        bright = sum(1 for x in range(300, 780, 6)
                     if sum(img.getpixel((x, 1322))) > 600)
        self.assertGreater(bright, 10, "default design should show price text")


if __name__ == "__main__":
    unittest.main()
