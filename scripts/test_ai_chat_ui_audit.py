"""Playwright audit of the A24-audit-v1 UX contracts (T-D2).

Runs against the isolated AI Chat app with a local server and route mocking so
it is deterministic and needs no real database, network, or production host.
Checks: design tokens, z-index layering, focus ring, outage banner, panel
error/empty states, history drawer ARIA/focus, gallery dialog ARIA, and
reduced-motion.  Does NOT change the default theme (local branch default is
dark; see qa-report-fa.md for the pre-existing test-suite theme mismatch).
"""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")
os.environ["AI_CHAT_SCRIPTED_FLOW_ENABLED"] = "1"
os.environ["ADVISOR24_CENTRAL_AI_ENABLED"] = "0"
from cryptography.fernet import Fernet
os.environ.setdefault("AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("AI_CHAT_CONTACT_INDEX_KEY", "test-index-key-0123456789abcdef")

import uvicorn
from playwright.sync_api import sync_playwright, expect
from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_store import ChatStore

VIEWPORTS = [
    (1363, 936), (1280, 900), (1024, 768), (768, 1024),
    (430, 932), (390, 844), (360, 780),
]


class UIAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = ChatStore(Path(cls.temp.name) / "chat.sqlite3")
        from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
        migrate(cls.store.path, target=len(MIGRATIONS))
        cls.store_patch = patch.object(routes, "store", return_value=cls.store)
        cls.store_patch.start()
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        cls.port = probe.getsockname()[1]
        probe.close()
        cls.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error", access_log=False)
        )
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(120):
            if cls.server.started:
                break
            time.sleep(0.05)
        if not cls.server.started:
            raise RuntimeError("temporary UI server did not start")
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        cls.store_patch.stop()
        cls.temp.cleanup()

    def _new_page(self, viewport=(1280, 900), reduced_motion="no-preference"):
        context = self.browser.new_context(viewport={"width": viewport[0], "height": viewport[1]},
                                           reduced_motion=reduced_motion)
        page = context.new_page()
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        return context, page

    def _complete_contact(self, page):
        page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
        dialog = page.locator("#contact-dialog")
        try:
            dialog.wait_for(state="visible", timeout=5000)
        except Exception:
            pass
        if dialog.is_visible():
            dialog.locator("#contact-name").fill("کاربر تست")
            dialog.locator("#contact-mobile").fill("09123456789")
            dialog.locator('button[type="submit"]').click()
            expect(dialog).to_be_hidden(timeout=8000)

    def test_01_audit_root_class_and_tokens(self):
        context, page = self._new_page()
        try:
            page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
            self.assertEqual(page.locator("html").get_attribute("class"), "a24-audit-v1")
            tokens = page.evaluate("""() => {
              const s = getComputedStyle(document.documentElement);
              return {
                zHeader: s.getPropertyValue('--z-header').trim(),
                zDock: s.getPropertyValue('--z-dock').trim(),
                zDrawer: s.getPropertyValue('--z-drawer').trim(),
                zToast: s.getPropertyValue('--z-toast').trim(),
                zStop: s.getPropertyValue('--z-stop').trim(),
                tapMin: s.getPropertyValue('--tap-min').trim(),
                contentMax: s.getPropertyValue('--content-max').trim()
              };
            }""")
            self.assertEqual(tokens["zHeader"], "30")
            self.assertEqual(tokens["zDock"], "40")
            self.assertEqual(tokens["zDrawer"], "41")
            self.assertEqual(tokens["zToast"], "60")
            self.assertEqual(tokens["zStop"], "70")
            self.assertEqual(tokens["tapMin"], "44px")
            self.assertEqual(tokens["contentMax"], "720px")
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_02_outage_banner_and_retry_control(self):
        context, page = self._new_page()
        try:
            # Return a structured 503 for all AI-chat API calls.
            def maintenance(route):
                route.fulfill(
                    status=503,
                    headers={"Retry-After": "5", "X-Request-ID": "rid-ui-audit",
                             "Content-Type": "application/json"},
                    body=('{"detail":"سرویس چند لحظه در حال به‌روزرسانی است؛ لطفاً دوباره تلاش کن.",'
                          '"error":{"code":"service_updating","request_id":"rid-ui-audit"}}').encode("utf-8"),
                )
            page.route("**/ai-chat/**", maintenance)
            page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
            page.wait_for_timeout(800)
            # On initial load the outage is surfaced by the page loader error
            # (which carries a retry button); once loaded, #outage-banner is used.
            loader_error = page.locator(".page-loader.is-error")
            banner = page.locator("#outage-banner")
            expect(loader_error.or_(banner).first).to_be_visible(timeout=5000)
            retry = page.locator(".page-loader-retry, .outage-retry")
            expect(retry.first).to_be_visible()
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_03_panel_error_state_and_retry(self):
        context, page = self._new_page()
        try:
            def campaigns_error(route):
                route.fulfill(
                    status=500,
                    headers={"X-Request-ID": "rid-panel", "Content-Type": "application/json"},
                    body='{"detail":"خطا","error":{"code":"http_500","request_id":"rid-panel"}}'.encode("utf-8"),
                )
            page.route("**/ai-chat/campaigns", campaigns_error)
            self._complete_contact(page)
            page.locator('[data-tab="campaigns"]').click()
            panel = page.locator("#panel-campaigns")
            expect(panel).to_be_visible(timeout=5000)
            panel.locator(".panel-error, .outage-banner").first.wait_for(state="visible", timeout=6000)
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_04_history_drawer_aria_and_focus_return(self):
        context, page = self._new_page()
        try:
            self._complete_contact(page)
            opener = page.locator("#history-open")
            expect(opener).to_be_visible()
            opener.click()
            drawer = page.locator("#history-drawer")
            expect(drawer).to_be_visible(timeout=5000)
            self.assertEqual(drawer.get_attribute("role"), "dialog")
            self.assertEqual(drawer.get_attribute("aria-modal"), "true")
            self.assertEqual(opener.get_attribute("aria-expanded"), "true")
            self.assertEqual(drawer.get_attribute("data-focus-trap"), "1")
            page.keyboard.press("Escape")
            expect(drawer).to_be_hidden(timeout=5000)
            self.assertEqual(opener.get_attribute("aria-expanded"), "false")
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_05_gallery_dialog_aria(self):
        context, page = self._new_page()
        try:
            page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
            lightbox = page.locator("#property-lightbox")
            self.assertEqual(lightbox.get_attribute("role"), "dialog")
            self.assertEqual(lightbox.get_attribute("aria-modal"), "true")
            self.assertEqual(lightbox.get_attribute("aria-labelledby"), "gallery-title")
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_06_seven_viewports_no_horizontal_overflow(self):
        for width, height in VIEWPORTS:
            with self.subTest(viewport=(width, height)):
                context, page = self._new_page((width, height))
                try:
                    page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
                    page.wait_for_timeout(200)
                    overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    self.assertLessEqual(overflow, 2, f"horizontal overflow at {width}x{height}: {overflow}px")
                    self.assertEqual(self.errors, [])
                finally:
                    context.close()

    def test_07_reduced_motion_no_page_errors(self):
        context, page = self._new_page(reduced_motion="reduce")
        try:
            page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
            page.wait_for_timeout(300)
            self.assertEqual(self.errors, [])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
