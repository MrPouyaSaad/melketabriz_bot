"""Chromium acceptance for the six AI Chat fixes (isolated temporary SQLite).

Covers:
1. Opening an old empty conversation from history and choosing buy (no 409).
2. A single in-chat loading indicator; none on choices/cards/bottom.
3. Auto-scroll reaches the end of forms/cards so bottom CTAs stay visible,
   but never yanks the user down while they intentionally read earlier messages.
4. Four main card buttons are 44px tall.
5. Construction year in gallery details is Persian «۱۳۹۶» (no thousands separator).
6. Menu icon is a hamburger.
"""
import asyncio
import json
import os
import secrets
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes
from ai_chat.web.ai_chat_app import app


class ChatFixesUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="ai-chat-fixes-ui-")
        cls.path = Path(cls.temp.name) / "chat.sqlite3"
        cls.store = ChatStore(cls.path)
        migrate(cls.path, target=len(MIGRATIONS))
        cls.env = patch.dict(os.environ, {
            "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
            "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1",
        })
        cls.env.start()
        cls.store_patch = patch.object(ai_chat_routes, "store", return_value=cls.store)
        cls.store_patch.start()
        from cryptography.fernet import Fernet
        cls.crypto_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode())
        cls.index_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", "i" * 40)
        cls.crypto_patch.start()
        cls.index_patch.start()
        cls.no_llm = [
            patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("LLM called")),
            patch("ai_chat.core.ai_chat_provider.stream_answer", side_effect=AssertionError("LLM called")),
        ]
        for item in cls.no_llm:
            item.start()
        cls.card = {
            "code": "8101396", "title": "آپارتمان تست ۱۳۹۶", "price": 10_000_000_000,
            "price_text": "۱۰ میلیارد تومان", "space": 120, "space_text": "۱۲۰ متر",
            "area_name": "ولیعصر", "rooms": 2, "floor": 2, "year": 1396,
            "price_per_meter": 83_333_333,
            "description": "توضیحات کامل آزمایشی ملک با سال ساخت ۱۳۹۶.",
            "advantages": "مزیت آزمایشی",
            "amenity_items": ["elevator", "آسانسور", "storage", "انباری"],
            "display_text": "Fixture 1396",
            "images": ["data:image/gif;base64,R0lGODdhCAAIAIEAAMgeHgAAAAAAAAAAACwAAAAACAAIAAAIDwABCBxIsKDBgwgTKkwYEAA7"],
        }

        async def fake_search(token, store_, state):
            from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE
            from core.central_customer import CentralCRM
            store_.record_property_cards(token, CENTRAL_WORKSPACE, [cls.card])
            crm = CentralCRM(store_)
            case = crm.customer_case(token)
            crm.suggest_for_customer(token, case["needs_updated_at"], [cls.card["code"]])
            return [cls.card], None

        cls.search_patch = patch("apps.web.central_conversation.scripted_search_page", side_effect=fake_search)
        cls.search_patch.start()

        def fake_details_lookup(code, include_images=False):
            if str(code) != cls.card["code"]:
                return {"status": "not_found", "specifications": {}}
            return {"status": "found", "specifications": {
                "title": cls.card["title"], "price": cls.card["price"],
                "space": cls.card["space"], "rooms": cls.card["rooms"],
                "floor": cls.card["floor"], "year": cls.card["year"],
                "area": cls.card["area_name"], "is_published": True,
                "images": [{"image": cls.card["images"][0], "thumbnail": cls.card["images"][0]}],
                "details": [
                    {"name": "space", "label": "متراژ", "value": cls.card["space"], "unit": "متر"},
                    {"name": "year", "label": "سال ساخت", "value": cls.card["year"]},
                    {"name": "room_whole", "label": "تعداد اتاق", "value": cls.card["rooms"]},
                ],
                "descriptions": [cls.card["description"]],
            }}

        cls.details_patch = patch("core.filing_review.lookup_filing_property", side_effect=fake_details_lookup)
        cls.details_patch.start()
        probe = socket.socket(); probe.bind(("127.0.0.1", 0)); cls.port = probe.getsockname()[1]; probe.close()
        cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error", access_log=False))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(120):
            if cls.server.started:
                break
            time.sleep(.05)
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
        cls.details_patch.stop()
        cls.search_patch.stop()
        for item in reversed(cls.no_llm):
            item.stop()
        cls.index_patch.stop()
        cls.crypto_patch.stop()
        cls.store_patch.stop()
        cls.env.stop()
        cls.temp.cleanup()

    def _token(self, context):
        return next((c["value"] for c in context.cookies() if c["name"] == "advisor24_org_chat_session"), "")

    def _complete_contact(self, page):
        page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
        expect(page.locator("#contact-dialog")).to_be_visible(timeout=5000)
        page.locator("#contact-name").fill("کاربر تست")
        page.locator("#contact-mobile").fill("09123456789")
        page.locator("#contact-form button[type=submit]").click()
        expect(page.locator("#contact-dialog")).to_be_hidden(timeout=5000)
        expect(page.locator(".welcome-bubble")).to_be_visible(timeout=5000)

    def _assert_bottom_cta_visible(self, page, selector):
        page.wait_for_timeout(650)
        info = page.evaluate("""(sel) => {
          const area = document.getElementById('scroll-area');
          const control = document.querySelector(sel);
          if (!area || !control) return null;
          const a = area.getBoundingClientRect();
          const c = control.getBoundingClientRect();
          const stop = document.getElementById('stop');
          const stopTop = stop && !stop.hidden ? stop.getBoundingClientRect().top : Infinity;
          return {
            atEnd: area.scrollHeight - area.clientHeight - area.scrollTop,
            bottomGap: a.bottom - c.bottom,
            stopGap: c.bottom - stopTop,
            areaBottom: a.bottom,
            controlBottom: c.bottom,
          };
        }""", selector)
        self.assertIsNotNone(info, f"missing bottom control {selector}")
        self.assertLessEqual(info["atEnd"], 40, f"scroll did not reach end: {info}")
        self.assertGreaterEqual(info["bottomGap"], 0, f"bottom CTA clipped: {info}")
        self.assertLessEqual(info["stopGap"], 0, f"bottom CTA covered by stop button: {info}")

    def test_history_old_empty_buy_loading_scroll_card_and_year(self):
        context = self.browser.new_context(viewport={"width": 393, "height": 852})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        conflicts = []
        page.on("response", lambda response: conflicts.append(response.url)
                if response.status == 409 and "/messages" in response.url else None)

        # Delay the «خرید» response on the server side so Playwright's sync
        # event loop stays free to poll for the single loading indicator.
        real_db_call = ai_chat_routes.db_call

        async def slow_buy_db_call(method, *args, **kwargs):
            if method == "begin" and len(args) > 1 and "می‌خوام خرید انجام بدم" in str(args[1]):
                await asyncio.sleep(2.5)
            return await real_db_call(method, *args, **kwargs)

        slow_call = patch.object(ai_chat_routes, "db_call", side_effect=slow_buy_db_call)
        slow_call.start()
        self.addCleanup(slow_call.stop)
        page.route("**/ai-chat/story/access/me", lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"status":"allowed"}'))

        self._complete_contact(page)

        # 6) Hamburger menu icon in header.
        self.assertEqual(page.locator('#history-open svg path[d="M4 6h16M4 12h16M4 18h16"]').count(), 1)
        self.assertEqual(page.locator("#history-open svg circle").count(), 0)

        # Produce an old empty (no user turn) conversation via «گفت‌وگوی جدید».
        page.locator("#history-open").click()
        expect(page.locator("#history-drawer")).to_be_visible()
        page.locator("#new-chat").click()
        previous_token = self._token(context)
        page.locator("#confirm-reset").click()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            token = self._token(context)
            if token and token != previous_token and self.store.read_central_state(token):
                break
            time.sleep(.1)
        expect(page.locator(".welcome-bubble")).to_be_visible(timeout=5000)
        page.keyboard.press("Escape")
        expect(page.locator("#history-drawer")).to_be_hidden(timeout=5000)

        # Put the current conversation on an action-only step with a live lease
        # so buying without activation would fail with HTTP 409.
        cur_id = self.store.central_conversation_id(token)
        stale = self.store.read_central_state(token)
        self.assertIsNotNone(cur_id)
        self.assertIsNotNone(stale)
        stale["current_step"] = "area"
        stale["selected_path"] = "buy"
        self.store.save_central_state(token, cur_id, stale)
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET active=?,lease=? WHERE id=?",
                       ("in-flight", 1e12, ChatStore.digest(token)))

        page.locator("#history-open").click()
        expect(page.locator("#history-drawer")).to_be_visible()
        old_item = page.locator(".history-item:not(.is-current) .history-item-main").last
        expect(old_item).to_be_visible()
        old_item.click()
        expect(page.locator("#history-drawer")).to_be_hidden(timeout=5000)
        expect(page.locator(".welcome-bubble")).to_be_visible(timeout=5000)

        # 1) Buy on the old empty conversation must behave like a fresh chat.
        page.get_by_role("button", name="می‌خوام خرید انجام بدم", exact=True).click()
        # 2) Exactly one loading indicator, in chat; none on choices/cards/bottom.
        page.wait_for_function(
            "() => document.querySelectorAll('#messages .typing, #messages .search-loading, #messages .next-page-loading').length > 0",
            timeout=8000,
        )
        loading = page.evaluate("""() => ({
          inChat: document.querySelectorAll('#messages .typing, #messages .search-loading, #messages .next-page-loading').length,
          pendingChoice: document.querySelectorAll('.flow-choice.is-pending-click, .flow-choice.is-loading, .message.is-choices-pending').length,
          loadingCardBtn: document.querySelectorAll('.next-property-btn.is-loading').length,
          bottomToast: document.querySelectorAll('.chat-toast.is-visible').length,
          halo: getComputedStyle(document.querySelector('.message.is-responding .mini-mark') || document.body).animationName,
        })""")
        self.assertEqual(loading["inChat"], 1, loading)
        self.assertEqual(loading["pendingChoice"], 0, loading)
        self.assertEqual(loading["loadingCardBtn"], 0, loading)
        self.assertEqual(loading["bottomToast"], 0, loading)
        self.assertEqual(loading["halo"], "none", loading)

        expect(page.locator(".message.assistant").last).to_contain_text("هدف", timeout=8000)
        self.assertEqual(conflicts, [], f"unexpected HTTP 409: {conflicts}")
        token = self._token(context)
        self.assertEqual(self.store.read_central_state(token)["current_step"], "motivation")

        # 3) Auto-scroll reaches bottom of tall forms (budget + region).
        page.get_by_role("button", name="سرمایه‌گذاری", exact=True).click()
        expect(page.locator(".message.assistant").last).to_contain_text("نوع", timeout=5000)
        page.get_by_role("button", name="آپارتمان", exact=True).click()
        expect(page.locator(".budget-range-selector")).to_be_visible(timeout=5000)
        self._assert_bottom_cta_visible(page, ".budget-range-selector .br-submit")
        page.locator(".budget-range-selector .br-submit").click()
        expect(page.locator(".region-selector")).to_be_visible(timeout=5000)
        self._assert_bottom_cta_visible(page, ".region-selector .region-btn-primary")

        # Jump to results step to inspect card buttons, menu icon and gallery year.
        state = self.store.read_central_state(token)
        state.update(current_step="results", collected_answers={
            "property_type": "apartment", "budget_min": 0,
            "budget_max": 15_000_000_000, "area_name": "ولیعصر",
        }, source_page=1)
        self.store.save_central_state(token, state["conversation_id"], state)
        with self.store.connect() as db:
            row = db.execute("SELECT messages FROM sessions WHERE id=?", (ChatStore.digest(token),)).fetchone()
            msgs = json.loads(row[0])
            msgs.append({"id": "ui-results-step", "role": "assistant", "content": "فایل‌ها",
                         "status": "complete", "buttons": ["جست‌وجوی فایل‌ها"]})
            db.execute("UPDATE sessions SET messages=? WHERE id=?",
                       (json.dumps(msgs, ensure_ascii=False), ChatStore.digest(token)))
        page.reload()
        page.get_by_role("button", name="جست‌وجوی فایل‌ها", exact=True).click()
        expect(page.locator(".property-card")).to_have_count(1, timeout=10000)
        page.wait_for_timeout(600)

        # 4) Four main card buttons at 44px; 3) bottom card CTA visible.
        heights = page.evaluate("""() => {
          const card = document.querySelector('.property-card');
          return ['.visit-card-btn', '.like-card-btn', '.next-property-btn', '.listing-open']
            .map(sel => {
              const btn = card.querySelector(sel);
              return btn ? Math.round(parseFloat(getComputedStyle(btn).height)) : null;
            });
        }""")
        self.assertEqual(heights, [44, 44, 44, 44], heights)
        self._assert_bottom_cta_visible(page, ".property-card .property-card-actions-second .visit-card-btn")

        # 6) Hamburger card menu icon.
        self.assertEqual(page.locator('.card-menu-btn svg path[d="M4 6h16M4 12h16M4 18h16"]').count(), 1)

        # 5) Gallery year is Persian «۱۳۹۶» without thousands separator.
        page.locator(".property-card .listing-open").click()
        expect(page.locator("#property-lightbox")).to_be_visible(timeout=5000)
        year_value = page.evaluate("""() => {
          const rows = [...document.querySelectorAll('#gallery-facts-section .pd-fact, #property-lightbox .pd-fact')];
          const row = rows.find(r => r.textContent.includes('سال ساخت'));
          if (!row) return null;
          const val = row.querySelector('.pd-fact-value');
          return val ? val.textContent.trim() : row.textContent.trim();
        }""")
        self.assertEqual(year_value, "۱۳۹۶", f"year displayed as {year_value!r}")
        self.assertEqual(errors, [], errors)
        context.close()

    def test_manual_upward_scroll_is_not_overridden(self):
        """Scrolling up to read earlier messages must not be yanked to bottom
        by background sync/poll/rendering."""
        context = self.browser.new_context(viewport={"width": 393, "height": 560})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        self._complete_contact(page)

        # Build a tall scrollable conversation with a rendered card directly
        # (no backend flow transition needed for this scroll regression).
        token = self._token(context)
        with self.store.connect() as db:
            row = db.execute("SELECT messages FROM sessions WHERE id=?", (ChatStore.digest(token),)).fetchone()
            msgs = json.loads(row[0])
            for i in range(12):
                msgs.append({"id": f"ui-scroll-{i}", "role": "assistant",
                             "content": f"پیام قبلی شماره {i} " + "متن بلند برای ایجاد ارتفاع " * 4,
                             "status": "complete"})
            msgs.append({"id": "ui-scroll-results", "role": "assistant", "content": "فایل‌ها",
                         "status": "complete", "cards": [self.card]})
            db.execute("UPDATE sessions SET messages=?,active=NULL,lease=0 WHERE id=?",
                       (json.dumps(msgs, ensure_ascii=False), ChatStore.digest(token)))
        page.reload()
        expect(page.locator(".property-card")).to_have_count(1, timeout=10000)
        page.wait_for_timeout(700)

        # Arm the server-side active lease so the SPA's 1s poll calls sync()
        # while the customer is reading earlier messages.
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET active='test-poll', lease=? WHERE id=?",
                       (time.time() + 120, ChatStore.digest(token)))

        # Scroll up intentionally with a real wheel gesture.
        page.locator("#scroll-area").hover()
        page.mouse.wheel(0, -900)
        page.wait_for_timeout(250)
        before = page.evaluate("""() => {
          const a = document.getElementById('scroll-area');
          return {top: a.scrollTop, max: a.scrollHeight - a.clientHeight};
        }""")
        self.assertGreater(before["max"], 200, before)
        self.assertLess(before["top"], before["max"] - 60, before)

        # Let the 1s poll (sync -> alignLatestQuestion), visualViewport resize
        # and any pending settle timers run; none may yank the reading position.
        page.evaluate("() => window.visualViewport.dispatchEvent(new Event('resize'))")
        page.wait_for_timeout(1500)
        after = page.evaluate("""() => {
          const a = document.getElementById('scroll-area');
          return {top: a.scrollTop, max: a.scrollHeight - a.clientHeight};
        }""")
        self.assertLessEqual(
            abs(after["top"] - before["top"]), 30,
            f"intentional reading position was overridden: before={before} after={after}")
        self.assertEqual(errors, [], errors)
        context.close()


if __name__ == "__main__":
    unittest.main()
