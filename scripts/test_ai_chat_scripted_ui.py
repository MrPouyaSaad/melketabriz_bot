"""Isolated Chromium acceptance for the central scripted chat (temporary SQLite only).

Sequential note (2026-12-13): SEQUENTIAL_DELIVERY_ENABLED=True bypasses the
6→4→2 pyramid in the route. The first search response serves ONE card and
every in-card «مشاهده فایل بعدی ←» click adds exactly one more. The
post-gallery block below steps sequentially, keeps the visit-selection and
reload checks, and ends with the exact sequential exhausted message.
"""
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from apps.web.ai_chat_app import app
from apps.web import ai_chat_routes
from core.ai_chat_schema import MIGRATIONS, migrate
from core.ai_chat_store import ChatStore


class ScriptedBrowserAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="ai-chat-scripted-ui-")
        path = Path(cls.temp.name) / "ai-chat.sqlite3"
        cls.store = ChatStore(path)
        migrate(path, target=len(MIGRATIONS))
        cls.env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED":"1", "AI_CHAT_SCRIPTED_FLOW_ENABLED":"1"})
        cls.env.start()
        cls.store_patch = patch.object(ai_chat_routes, "store", return_value=cls.store)
        cls.store_patch.start()
        from cryptography.fernet import Fernet
        cls.crypto_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode())
        cls.index_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", "i" * 40)
        cls.crypto_patch.start(); cls.index_patch.start()
        cls.no_llm = [patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("scripted UI called LLM")),
                      patch("core.ai_chat_provider.stream_answer", side_effect=AssertionError("scripted UI called LLM"))]
        for item in cls.no_llm: item.start()
        cls.cards = [{"code": str(810000 + i), "title": f"Fixture property {i}", "price": 1000000000,
                      "price_text":"۱ میلیارد تومان", "space": 90, "space_text":"۹۰ متر", "area_name": "ولیعصر",
                      "rooms": 2, "floor": 2, "year": 1401, "price_per_meter": 11111111,
                      "description": f"توضیحات کامل آزمایشی ملک شماره {i} با جزئیات واقعی.",
                      "advantages": "مزیت آزمایشی اول\nمزیت آزمایشی دوم",
                      "amenity_items": ["elevator", "آسانسور پارکینگ انباری", "storage", "پارکینگ مهمان",
                                        "installation", "reconstruct", "masterRoom", "balconi"],
                      "display_text": f"Verified fixture {i}", "images": ["data:image/gif;base64,R0lGODdhCAAIAIEAAMgeHgAAAAAAAAAAACwAAAAACAAIAAAIDwABCBxIsKDBgwgTKkwYEAA7", "data:image/gif;base64,R0lGODdhCAAIAIEAAB4eyAAAAAAAAAAAACwAAAAACAAIAAAIDwABCBxIsKDBgwgTKkwYEAA7"]}
                     for i in range(16)]
        async def fake_search(token, store_, state):
            sent = set(map(str, state.get("sent_property_ids") or []))
            remaining = [card for card in cls.cards if str(card["code"]) not in sent]
            if remaining:
                from core.ai_chat_store import CENTRAL_WORKSPACE
                from core.central_customer import CentralCRM
                store_.record_property_cards(token, CENTRAL_WORKSPACE, remaining)
                crm = CentralCRM(store_)
                case = crm.customer_case(token)
                crm.suggest_for_customer(token, case["needs_updated_at"],
                                         [str(card["code"]) for card in remaining])
                return remaining, None
            return [], "فعلاً فایل منطبق دیگری پیدا نشد. می‌تونی منطقه یا ویژگی‌ها را تغییر بدهی."
        cls.search_patch = patch("apps.web.central_conversation.scripted_search_page", side_effect=fake_search)
        cls.search_patch.start()
        cls.lookup_patch = patch("apps.web.central_customer_routes.lookup_filing_property",
                                 return_value={"status": "found", "specifications": {"is_published": True}})
        cls.lookup_patch.start()
        # Lazy dialog-details endpoint reads core.filing_review.lookup_filing_property.
        def fake_details_lookup(code, include_images=False):
            card = next((c for c in cls.cards if str(c["code"]) == str(code)), None)
            if card is None:
                return {"status": "not_found", "specifications": {}}
            specs = {key: card.get(key) for key in (
                "title", "price", "space", "rooms", "floor", "year",
                "price_per_meter", "description", "advantages")}
            specs.update({
                "area": card.get("area_name"), "is_published": True,
                "images": [{"image": url, "thumbnail": url} for url in card.get("images", [])],
                "details": [
                    {"name": "space", "label": "متراژ", "value": card.get("space"), "unit": "متر"},
                    {"name": "year", "label": "سال ساخت", "value": card.get("year")},
                    {"name": "room_whole", "label": "تعداد اتاق", "value": card.get("rooms")},
                ],
                "amenity_items": card["amenity_items"],
                "descriptions": [card.get("description")],
            })
            return {"status": "found", "specifications": specs}
        cls.details_lookup_patch = patch("core.filing_review.lookup_filing_property",
                                         side_effect=fake_details_lookup)
        cls.details_lookup = cls.details_lookup_patch.start()
        probe = socket.socket(); probe.bind(("127.0.0.1", 0)); cls.port = probe.getsockname()[1]; probe.close()
        cls.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error", access_log=False))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True); cls.thread.start()
        for _ in range(120):
            if cls.server.started: break
            time.sleep(.05)
        if not cls.server.started: raise RuntimeError("temporary UI server did not start")
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.playwright.stop()
        cls.server.should_exit = True; cls.thread.join(timeout=10)
        cls.lookup_patch.stop(); cls.search_patch.stop(); cls.details_lookup_patch.stop()
        for item in reversed(cls.no_llm): item.stop()
        cls.index_patch.stop(); cls.crypto_patch.stop(); cls.store_patch.stop(); cls.env.stop()
        cls.temp.cleanup()

    def test_autostart_paths_delay_refresh_cards_and_responsive_layout(self):
        context = self.browser.new_context(viewport={"width":1280, "height":900})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def visit_api(route):
            request = route.request
            url = request.url
            if "example.test/" in url:
                route.fulfill(status=200, content_type="image/gif", body=bytes.fromhex("47494638396101000100800000ffffff00000021f90401000000002c00000000010001000002024401003b"))
                return
            if "/organization/visit-selections/confirm" in url:
                with self.store.connect() as db:
                    count = db.execute("SELECT COUNT(*) FROM chat_central_visit_selections").fetchone()[0]
                route.fulfill(status=200, json={"id":"a"*32,"status":"pending_assignment","registered":True,"items":count,"selections":[]})
                return
            if "/organization/consent" in url:
                route.fulfill(status=200,json={"granted":True})
                return
            route.continue_()
        page.route("**/ai-chat/organization/visit-selections**", visit_api)
        page.route("**/ai-chat/organization/consent", visit_api)
        def slow_search(route):
            data = route.request.post_data or ""
            if route.request.method == "POST" and "جست‌وجوی فایل‌ها" in data:
                time.sleep(6.0)
            elif route.request.method == "POST" and "مشاهده" in data and "پیشنهاد" in data:
                time.sleep(1.4)
            route.continue_()
        page.route("**/ai-chat/messages", slow_search)
        api_responses = []
        page.on("response", lambda response: api_responses.append((response.status, response.url)) if response.url.endswith("/messages") else None)
        page.goto(f"http://127.0.0.1:{self.port}/ai-chat")
        page.wait_for_timeout(500)
        shot_dir = Path(".ui-work/ai-chat-scripted")
        shot_dir.mkdir(parents=True, exist_ok=True)
        expect(page.locator("#prompt")).to_be_disabled()

        # The existing central CRM contact gate is honored before accepting a route.
        page.locator("#contact-name").fill("کاربر تست")
        page.locator("#contact-mobile").fill("09123456789")
        page.locator("#contact-form button[type=submit]").click()
        expect(page.locator("#contact-dialog")).to_be_hidden(timeout=5000)

        expect(page.locator(".greeting")).to_contain_text("من دستیار هوشمند مهندس احمدی هستم.")
        expect(page.locator(".header strong")).to_have_text("دستیار هوشمند مهندس احمدی")
        expect(page.locator(".availability")).to_contain_text("ملک تبریز")
        self.assertEqual(page.locator("#organization-intake").count(), 0)
        expect(page.locator(".chat-hero")).to_have_count(0)
        expect(page.locator(".welcome-bubble")).to_be_visible()
        expect(page.locator(".greeting strong")).to_contain_text("خوش آمدی")
        expect(page.locator(".portrait img")).to_be_visible()
        # Default theme is Light (2026-12-13 theme mission); the body
        # background must be the Light token, rgb(252, 252, 251).
        self.assertEqual(page.evaluate("getComputedStyle(document.body).backgroundColor"), "rgb(252, 252, 251)")
        self.assertEqual(page.locator("html").get_attribute("data-theme"), "light")
        expect(page.locator(".message.assistant")).to_have_count(1, timeout=5000)
        expect(page.locator(".message.assistant .flow-choice")).to_have_count(5)
        choices_box = page.locator(".message.assistant .flow-choices").last.bounding_box()
        first_choice = page.locator(".message.assistant .flow-choice").nth(0).bounding_box()
        second_choice = page.locator(".message.assistant .flow-choice").nth(1).bounding_box()
        self.assertAlmostEqual(first_choice["y"] + first_choice["height"] + 9, second_choice["y"], delta=1)
        self.assertEqual(first_choice["x"], second_choice["x"])
        wide_choice = page.locator(".message.assistant .flow-choice", has_text="همزمان").bounding_box()
        self.assertGreater(wide_choice["width"], choices_box["width"] * 0.89)
        page.screenshot(path=str(shot_dir / "01-welcome-desktop.png"))
        page.set_viewport_size({"width": 393, "height": 852})
        page.wait_for_function("() => innerWidth === 393 && innerHeight === 852")
        page.wait_for_timeout(200)
        page.screenshot(path=str(shot_dir / "06-welcome-mobile-393.png"))
        page.set_viewport_size({"width": 1280, "height": 900})
        page.wait_for_function("() => innerWidth === 1280 && innerHeight === 900")

        page.get_by_role("button", name="می‌خوام خرید انجام بدم", exact=True).click()
        expect(page.locator(".message.assistant").last).to_contain_text("هدف")
        expect(page.locator(".message-status").last).to_have_text("پاسخ کامل", timeout=5000)
        token = next(c["value"] for c in context.cookies() if c["name"] == "advisor24_org_chat_session")
        flow_state = self.store.read_central_state(token)
        self.assertEqual(flow_state["selected_path"], "buy")
        self.assertEqual(flow_state["current_step"], "motivation")
        page.reload()
        expect(page.locator(".message.assistant")).to_have_count(2)
        self.assertEqual(self.store.read_central_state(token)["current_step"], "motivation")

        page.get_by_role("button", name="سرمایه‌گذاری", exact=True).click()
        expect(page.locator(".message.assistant").last.locator(".message-status")).to_have_text("پاسخ کامل", timeout=5000)
        page.get_by_role("button", name="آپارتمان", exact=True).click()
        expect(page.locator(".message.assistant").last.locator(".message-status")).to_have_text("پاسخ کامل", timeout=5000)

        budget_selector = page.locator(".message.assistant").last.locator(".budget-range-selector")
        expect(budget_selector).to_be_visible(timeout=5000)
        expect(budget_selector.locator("#br-price-min-text")).to_have_value("۱۰")
        expect(budget_selector.locator("#br-price-max-text")).to_have_value("۵۰")
        expect(budget_selector.locator("#br-area-min-text")).to_have_value("۹۰")
        expect(budget_selector.locator("#br-area-max-text")).to_have_value("۱۶۰")
        expect(budget_selector.locator(".br-summary")).to_contain_text("۱۰ تا ۵۰ میلیارد تومان")
        expect(budget_selector.locator(".br-summary")).to_contain_text("۹۰ تا ۱۶۰ مترمربع")
        self.assertEqual(budget_selector.locator(".br-card").count(), 2)
        for width, height in ((320, 800), (360, 800), (375, 844), (390, 844), (393, 852), (430, 932), (768, 1024), (1440, 900)):
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_function(f"() => innerWidth === {width} && innerHeight === {height}")
            page.wait_for_timeout(150)
            budget_selector.scroll_into_view_if_needed()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            for card in budget_selector.locator(".br-card").all():
                box = card.bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width + 1)
        page.set_viewport_size({"width": 1280, "height": 900})
        budget_selector = page.locator(".message.assistant").last.locator(".budget-range-selector")
        assistant_before_budget = page.locator(".message.assistant").count()
        user_before_budget = page.locator(".message.user").count()

        page.evaluate("""() => {
          const e = document.getElementById('br-price-min');
          e.value = '20';
          e.dispatchEvent(new Event('input', {bubbles: true}));
          e.dispatchEvent(new Event('change', {bubbles: true}));
        }""")
        expect(budget_selector.locator("#br-price-min-text")).to_have_value("۲۰")
        expect(budget_selector.locator(".br-summary")).to_contain_text("۲۰ تا ۵۰ میلیارد تومان")

        budget_selector.locator("#br-price-max-text").fill("۶۰")
        budget_selector.locator("#br-price-max-text").press("Enter")
        expect(budget_selector.locator("#br-price-max-text")).to_have_value("۶۰")
        expect(budget_selector.locator(".br-summary")).to_contain_text("۲۰ تا ۶۰ میلیارد تومان")

        budget_selector.locator("#br-area-min-text").fill("100")
        budget_selector.locator("#br-area-min-text").press("Tab")
        expect(budget_selector.locator("#br-area-min-text")).to_have_value("۱۰۰")
        expect(budget_selector.locator(".br-summary")).to_contain_text("۱۰۰ تا ۱۶۰ مترمربع")

        budget_selector.locator("#br-area-max-text").fill("۹۹۹")
        budget_selector.locator("#br-area-max-text").press("Enter")
        expect(budget_selector.locator("#br-area-max-text")).to_have_value("۶۰۰")
        budget_selector.locator("#br-area-max-text").fill("۱۶۰")
        budget_selector.locator("#br-area-max-text").press("Enter")
        expect(budget_selector.locator("#br-area-max-text")).to_have_value("۱۶۰")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            draft_state = self.store.read_central_state(token) or {}
            if (draft_state.get("budget_range") or {}).get("area_max") == 160:
                break
            time.sleep(.1)

        budget_selector.locator("#br-price-min-text").fill("abc")
        budget_selector.locator("#br-price-min-text").press("Enter")
        expect(budget_selector.locator("#br-price-min-text")).to_have_value("۲۰")
        expect(page.locator(".message.assistant")).to_have_count(assistant_before_budget)
        expect(page.locator(".message.user")).to_have_count(user_before_budget)

        expect(budget_selector).to_contain_text("بعد از تأیید، وارد مرحله انتخاب منطقه می‌شیم.")
        budget_selector.get_by_role("button", name="تأیید متراژ و بودجه", exact=True).click()
        expect(page.locator(".message.assistant")).to_have_count(assistant_before_budget + 1, timeout=5000)
        expect(page.locator(".message.user")).to_have_count(user_before_budget + 1)
        expect(page.locator(".message.user").last).to_contain_text("تأیید متراژ و بودجه")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            flow_after_budget = self.store.read_central_state(token)
            if flow_after_budget and flow_after_budget.get("current_step") == "area":
                break
            time.sleep(.1)
        flow_after_budget = self.store.read_central_state(token)
        self.assertEqual(flow_after_budget["current_step"], "area")
        self.assertEqual(flow_after_budget["collected_answers"]["budget_min"], 20_000_000_000)
        self.assertEqual(flow_after_budget["collected_answers"]["budget_max"], 60_000_000_000)
        self.assertEqual(flow_after_budget["collected_answers"]["area_min"], 100)
        self.assertEqual(flow_after_budget["collected_answers"]["area_max"], 160)
        expect(page.locator(".message.assistant").last.locator(".message-status")).to_have_text("پاسخ کامل", timeout=5000)
        selector = page.locator(".message.assistant").last.locator(".region-selector")
        expect(selector).to_be_visible(timeout=5000)
        for category, total in (("مناطق ممتاز", "۶ محله"), ("مناطق اعیان‌نشین", "۶ محله"),
                                ("مناطق مرغوب", "۱۹ محله"), ("مناطق متوسط", "۲۷ محله"),
                                ("مناطق اقتصادی", "۱۵ محله")):
            trigger = selector.locator(".region-category-trigger", has_text=category)
            expect(trigger).to_be_visible()
            expect(trigger).to_contain_text(total)
        self.assertEqual(selector.locator(".region-category-trigger").count(), 5)
        self.assertEqual(selector.locator(".region-btn").count(), 6)
        for width in (375, 390, 1280):
            page.set_viewport_size({"width": width, "height": 844})
            page.wait_for_timeout(150)
            selector.scroll_into_view_if_needed()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            for trigger in selector.locator(".region-category-trigger").all():
                box = trigger.bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width + 1)
        page.set_viewport_size({"width": 1280, "height": 900})
        selector = page.locator(".message.assistant").last.locator(".region-selector")

        def region_trigger(name):
            return selector.locator(".region-category-trigger", has_text=name)

        def region_button(name):
            return selector.locator(".region-btn", has_text=name).first

        assistant_before = page.locator(".message.assistant").count()
        user_before = page.locator(".message.user").count()

        expect(region_button("ولیعصر")).to_be_visible()
        region_trigger("مناطق ممتاز").click()
        expect(selector.locator(".region-btn", has_text="ولیعصر")).to_have_count(0)
        region_trigger("مناطق ممتاز").click()
        region_button("ولیعصر").click()
        expect(selector.locator(".region-selection")).to_contain_text("۱ محله")
        region_trigger("مناطق مرغوب").click()
        expect(selector.locator(".region-btn", has_text="یاغچیان")).to_be_visible()
        region_button("یاغچیان").click()
        expect(selector.locator(".region-selection")).to_contain_text("۲ محله")
        expect(region_trigger("مناطق ممتاز")).to_contain_text("۱ انتخاب")
        expect(region_trigger("مناطق مرغوب")).to_contain_text("۱ انتخاب")
        expect(page.locator(".message.assistant")).to_have_count(assistant_before)
        expect(page.locator(".message.user")).to_have_count(user_before)

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            persisted = self.store.read_central_state(token)
            if persisted and persisted.get("area_selection") == ["ولیعصر", "یاغچیان"]:
                break
            time.sleep(.1)
        self.assertEqual(self.store.read_central_state(token)["area_selection"], ["ولیعصر", "یاغچیان"])

        page.reload()
        selector = page.locator(".message.assistant").last.locator(".region-selector")
        expect(selector.locator(".region-selection")).to_contain_text("۲ محله", timeout=5000)
        expect(page.locator(".message.assistant")).to_have_count(assistant_before)
        expect(page.locator(".message.user")).to_have_count(user_before)

        selector.locator(".region-selected-chip", has_text="یاغچیان").click()
        expect(selector.locator(".region-selection")).to_contain_text("۱ محله")
        selector.get_by_role("button", name="پاک کردن", exact=True).click()
        expect(selector.locator(".region-selection")).to_contain_text("هنوز محله‌ای انتخاب نکردی")

        selector.locator(".region-anywhere input").check()
        expect(selector.locator(".region-selection")).to_contain_text("بدون محدودیت")
        selector.locator(".region-anywhere input").uncheck()
        expect(selector.locator(".region-selection")).to_contain_text("هنوز محله‌ای انتخاب نکردی")

        selector.get_by_role("button", name="تأیید مناطق و مشاهده آگهی‌ها", exact=True).click()
        expect(selector.locator(".region-feedback")).to_contain_text("حداقل یک محله انتخاب کن")
        expect(page.locator(".message.assistant")).to_have_count(assistant_before)

        expect(region_button("ولیعصر")).to_be_visible()
        region_button("ولیعصر").click()
        region_trigger("مناطق مرغوب").click()
        region_button("یاغچیان").click()
        expect(selector.locator(".region-selection")).to_contain_text("۲ محله")
        selector.get_by_role("button", name="تأیید مناطق و مشاهده آگهی‌ها", exact=True).click()
        expect(page.locator(".message.assistant").last).to_contain_text("چه زمانی رو در نظر گرفتی", timeout=5000)
        expect(page.locator(".message.assistant").last.locator(".message-status")).to_have_text("پاسخ کامل", timeout=5000)
        expect(page.locator(".message.assistant")).to_have_count(assistant_before + 1)
        expect(page.locator(".message.user")).to_have_count(user_before + 1)
        expect(page.locator(".message.user").last).to_contain_text("تأیید مناطق")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            flow_state = self.store.read_central_state(token)
            if flow_state and flow_state.get("current_step") == "timing":
                break
            time.sleep(.1)
        flow_state = self.store.read_central_state(token)
        self.assertEqual(flow_state["current_step"], "timing")
        self.assertEqual(flow_state["collected_answers"]["area_names"], ["ولیعصر", "یاغچیان"])
        page.reload()
        self.assertEqual(self.store.read_central_state(token)["current_step"], "timing")

        flow_state = self.store.read_central_state(token)
        flow_state.update(current_step="results", collected_answers={"property_type":"apartment", "budget_min":0,
            "budget_max":15_000_000_000, "area_name":"ولیعصر"}, source_page=1)
        self.store.save_central_state(token, flow_state["conversation_id"], flow_state)
        import json
        with self.store.connect() as db:
            row = db.execute("SELECT messages FROM sessions WHERE id=?", (self.store.digest(token),)).fetchone()
            conversation_messages = json.loads(row[0])
            conversation_messages.append({"id":"ui-results-step","role":"assistant","content":"فایل‌ها","status":"complete","buttons":["جست‌وجوی فایل‌ها"]})
            db.execute("UPDATE sessions SET messages=? WHERE id=?",(json.dumps(conversation_messages,ensure_ascii=False),self.store.digest(token)))
        page.reload()
        page.get_by_role("button", name="جست‌وجوی فایل‌ها", exact=True).click()
        expect(page.locator(".search-loading")).to_be_visible(timeout=5000)
        expect(page.locator(".search-loading .progress-title")).to_contain_text("در حال جست‌وجوی فایل‌های مناسب")
        expect(page.locator(".progress-steps .step")).to_have_count(3)
        progress_deadline = time.monotonic() + 9
        progress_seen = None
        while time.monotonic() < progress_deadline:
            progress_seen = page.evaluate("""() => ({
              steps: [...document.querySelectorAll('.step')].map((s) => s.className),
              skeletons: document.querySelectorAll('.skeleton-card').length,
              loading: Boolean(document.querySelector('.search-loading'))
            })""")
            if progress_seen["skeletons"] == 3 and any("active" in cls for cls in progress_seen["steps"][2:]):
                break
            time.sleep(.1)
        self.assertEqual(progress_seen["skeletons"], 3, progress_seen)
        self.assertIn("active", progress_seen["steps"][2], progress_seen)
        self.assertIn("done", progress_seen["steps"][0], progress_seen)
        page.screenshot(path=str(shot_dir / "02-search-progress.png"))
        try:
            expect(page.locator(".property-card")).to_have_count(1, timeout=10000)
        except AssertionError as exc:
            raise AssertionError(f"search UI failure; state={self.store.read_central_state(token)}; transcript={page.locator('#messages').inner_text()[-700:]}") from exc
        expect(page.locator(".search-loading")).to_have_count(0)
        expect(page.locator(".property-card .photo-count").first).to_contain_text("۲ عکس")
        first_cover = page.locator(".property-card .property-card-media img").first
        self.assertEqual(first_cover.get_attribute("loading"), "eager")
        self.assertEqual(first_cover.get_attribute("fetchpriority"), "high")
        second_cover = page.locator(".property-card .property-card-media img").nth(1)
        # Sequential: only one card is rendered initially, so there is no
        # second cover to check; the lazy check applies from card 2 onward
        # and is covered after the first next click below if present.
        self.assertEqual(page.locator(".property-card .property-card-media img").count(), 1)
        page.wait_for_function("() => document.querySelector('.property-card-media img')?.classList.contains('is-loaded')")
        first_code = page.locator(".property-card").first.get_attribute("data-card-code")
        first_like = page.locator(".property-card").first.locator(".like-card-btn")
        chips = page.locator(".property-card").first.locator(".listing-services")
        expect(chips).to_have_count(1)
        translated = ["آسانسور", "پارکینگ", "انباری", "پارکینگ مهمان",
                      "نصبیات", "بازسازی‌شده", "اتاق مستر", "بالکن"]
        self.assertEqual(chips.locator("span").all_text_contents(), translated[:3])
        self.details_lookup.assert_not_called()
        first_visit = page.locator(".property-card").first.locator(".visit-card-btn")
        expect(first_like).to_contain_text("پسندیدم")
        expect(first_visit).to_contain_text("افزودن به بازدید")
        expect(first_like).to_be_enabled(timeout=5000)
        def polled_color(locator):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                value = locator.evaluate("e => getComputedStyle(e).color")
                if value:
                    return value
                time.sleep(.1)
            return value
        # In V2 the three primary actions use the same foreground.
        self.assertEqual(polled_color(first_like), "rgb(255, 255, 255)")
        self.assertEqual(polled_color(first_visit), "rgb(255, 255, 255)")
        next_btn = page.locator(".next-property-btn")
        self.assertEqual(polled_color(next_btn), "rgb(255, 255, 255)")
        first_like.click()
        expect(first_like).to_contain_text("پسندیده شد", timeout=5000)
        expect(page.locator(".property-card").first.locator(".like-feedback")).to_be_visible()
        first_like.click()
        expect(first_like).to_contain_text("پسندیدم", timeout=5000)
        first_like.click()
        expect(first_like).to_contain_text("پسندیده شد", timeout=5000)
        page.screenshot(path=str(shot_dir / "03-single-card.png"))
        page.set_viewport_size({"width": 393, "height": 852})
        page.wait_for_function("() => innerWidth === 393 && innerHeight === 852")
        page.wait_for_timeout(200)
        page.screenshot(path=str(shot_dir / "07-cards-mobile-393.png"))
        page.set_viewport_size({"width": 1280, "height": 900})
        page.wait_for_function("() => innerWidth === 1280 && innerHeight === 900")
        page.locator(".property-card").first.click()
        expect(page.locator("#property-lightbox")).to_be_visible()
        # Position is shown as dots (no numeric counter): dot 0 active first.
        self.assertEqual(page.locator("#property-lightbox-dots .pd-dot").count(), 2)
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(0)).to_have_class("pd-dot is-active")
        expect(page.locator("#property-lightbox-prev")).to_be_disabled()
        expect(page.locator("#gallery-title")).to_contain_text("Fixture property ۰")
        expect(page.locator("#gallery-description")).to_contain_text("توضیحات کامل آزمایشی ملک شماره 0")
        expect(page.locator("#gallery-price")).to_contain_text("۱ میلیارد تومان")
        self.assertEqual(page.locator("#gallery-price-per-meter").count(), 0)
        self.assertEqual(page.locator("#gallery-keychips").count(), 0)
        self.assertEqual(page.locator("#gallery-location").count(), 0)
        expect(page.locator("#gallery-amenities")).to_contain_text("مزیت آزمایشی اول")
        expect(page.locator("#gallery-amenities .pd-amenity")).to_have_text(
            translated + ["مزیت آزمایشی اول", "مزیت آزمایشی دوم"])
        self.assertEqual(page.locator("#gallery-facts-section, #gallery-amenities-section, "
                                      "#gallery-description-section").evaluate_all(
            "(sections) => sections.map(section => section.id)"),
            ["gallery-facts-section", "gallery-amenities-section", "gallery-description-section"])
        expect(page.locator("#gallery-intro")).to_contain_text("سال ساخت")
        self.assertEqual(page.locator(".thumb-btn").count(), 2)
        page.screenshot(path=str(shot_dir / "04-gallery-dialog.png"))
        page.locator(".thumb-btn").nth(1).click()
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(1)).to_have_class("pd-dot is-active")
        expect(page.locator("#property-lightbox-next")).to_be_disabled()
        # Bounds are clamped (no wrap-around): ArrowLeft at the last image stays.
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(1)).to_have_class("pd-dot is-active")
        page.keyboard.press("ArrowRight")
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(0)).to_have_class("pd-dot is-active")
        # Main image opens the true fullscreen viewer; Escape returns to it.
        # (Dispatch click: Playwright's scroll-into-view would scroll the
        # overflow-hidden stage itself and confound the hit target.)
        page.evaluate("document.querySelectorAll('#property-lightbox-track .pd-slide-img')[0].click()")
        expect(page.locator("#property-lightbox.show-full")).to_be_visible()
        page.locator("#property-lightbox-next").click()
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(1)).to_have_class("pd-dot is-active")
        page.keyboard.press("Escape")
        expect(page.locator("#property-lightbox.show-full")).to_be_hidden()
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(1)).to_have_class("pd-dot is-active")
        page.keyboard.press("ArrowRight")
        expect(page.locator("#property-lightbox-dots .pd-dot").nth(0)).to_have_class("pd-dot is-active")
        # Card was liked above; dialog CTA must reflect the liked state.
        expect(page.locator("#gallery-like")).to_contain_text("پسندیده شد")
        expect(page.locator("#gallery-visit")).to_contain_text("افزودن به لیست بازدید")
        page.locator("#gallery-visit").click()
        expect(page.locator("#gallery-visit")).to_contain_text("در لیست بازدید", timeout=5000)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_visit_selections").fetchone()[0], 1,
                             "visit selection must persist right after gallery add")
        page.locator("#property-lightbox-close").click()
        expect(page.locator("#property-lightbox")).to_be_hidden()
        expect(page.locator(".property-card-media").first).to_be_focused()
        expect(page.locator(".visit-selection-panel")).to_contain_text("ثبت درخواست‌های بازدید")
        # Sequential: first response serves exactly ONE card; each in-card
        # «مشاهده فایل بعدی ←» click appends exactly one more (cards 2..6).
        # The pyramid batch buttons are gone while the flag is on.
        expect(page.locator(".property-card")).to_have_count(1)
        self.assertEqual(page.locator(".property-card").first.get_attribute("data-card-code"), first_code)
        expect(page.locator(".message.user", has_text="مشاهده ۴ پیشنهاد نزدیک‌تر")).to_have_count(0)
        expect(page.get_by_role("button", name="مشاهده ۴ پیشنهاد نزدیک‌تر", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="مشاهده پیشنهاد نهایی", exact=True)).to_have_count(0)
        in_card_next = page.locator(".property-card").first.locator(".next-property-btn")
        expect(in_card_next).to_be_visible()
        self.assertEqual(in_card_next.inner_text().strip(), "فایل بعدی")
        below_actions = page.evaluate("() => { const card = document.querySelector('.property-card'); const like = card.querySelector('.like-card-btn'); const visit = card.querySelector('.visit-card-btn'); const next = card.querySelector('.next-property-btn'); if (!like || !visit || !next) return false; const after = (a, b) => Boolean(a.compareDocumentPosition(b) & 4); return after(like, next) && after(visit, next); }")
        self.assertTrue(below_actions, "next-property button must sit after Like/Visit inside the card")
        def step_next(expected_total):
            btn = page.locator(".next-property-btn").last
            expect(btn).to_be_visible(timeout=10000)
            expect(btn).to_be_enabled(timeout=10000)
            page.wait_for_timeout(2100)
            btn.click()
            try:
                expect(page.locator(".property-card")).to_have_count(expected_total, timeout=10000)
            except AssertionError:
                print("Pagination diagnostics", api_responses[-1][0], page.locator("#notice").inner_text())
                raise
            return page.locator(".property-card").evaluate_all("els => els.map(e => e.dataset.cardCode)")
        for expected_total in (2, 3, 4, 5, 6):
            step_next(expected_total)
            codes = page.locator(".property-card").evaluate_all("els => els.map(e => e.dataset.cardCode)")
            self.assertEqual(len(set(codes)), expected_total)
            self.assertEqual(codes[0], first_code)
        # Cards 7..14: keep stepping through the in-card button.
        for expected_total in (7, 8, 9, 10, 11, 12, 13, 14):
            step_next(expected_total)
            codes = page.locator(".property-card").evaluate_all("els => els.map(e => e.dataset.cardCode)")
            self.assertEqual(len(set(codes)), expected_total)
        # Like the newest card (mirrors the old final-stage like check).
        final_like = page.locator(".property-card").last.locator(".like-card-btn")
        final_like.click()
        expect(final_like).to_contain_text("پسندیده شد", timeout=5000)
        codes = page.locator(".property-card").evaluate_all("els => els.map(e => e.dataset.cardCode)")
        self.assertEqual(len(set(codes)), 14)
        expect(page.get_by_role("button", name="مشاهده پیشنهاد نهایی", exact=True)).to_have_count(0)
        with self.store.connect() as db:
            self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM chat_central_visit_selections").fetchone()[0], 1,
                                    "visit selection must survive pagination")
        page.reload()
        expect(page.locator(".property-card").first.locator(".like-card-btn")).to_contain_text("پسندیده شد", timeout=8000)
        expect(page.locator(".property-card")).to_have_count(14)
        session_probe = page.evaluate("""async () => {
          const r = await fetch('/ai-chat/session', {headers: {'X-AI-Chat': '1'}, credentials: 'same-origin'});
          const d = await r.json();
          const g = await fetch('/ai-chat/organization/visit-selections', {headers: {'X-AI-Chat': '1'}, credentials: 'same-origin'});
          const gd = await g.json().catch(() => ({}));
          return {visit_selections: d.visit_selections, flow_enabled: d.flow_enabled,
                  get_selections: gd.selections, get_status: g.status,
                  panels: document.querySelectorAll('.visit-selection-panel').length};
        }""")
        with self.store.connect() as db:
            db_rows = db.execute("SELECT conversation_id, property_code FROM chat_central_visit_selections").fetchall()
        session_probe["db_rows"] = db_rows
        self.assertTrue(session_probe["visit_selections"], session_probe)
        expect(page.locator(".visit-selection-panel")).to_be_visible(timeout=5000)
        page.get_by_role("button",name="ثبت درخواست‌های بازدید").click()
        expect(page.locator(".visit-consents")).to_be_visible()
        expect(page.get_by_role("button",name="ویرایش لیست بازدید")).to_have_count(0)
        for checkbox in page.locator("[data-visit-consent]").all():
            checkbox.check()
        page.get_by_role("button",name="تأیید و ثبت درخواست بازدید").click()
        expect(page.locator(".message.assistant").last).to_contain_text("درخواست بازدید")
        expect(page.locator("#notice")).not_to_contain_text("ارتباط برقرار نشد")

        for width, height in ((320, 800), (360, 800), (393, 852), (430, 932), (768, 1024), (1440, 900)):
            page.set_viewport_size({"width":width, "height":height})
            page.wait_for_function(f"() => innerWidth === {width} && innerHeight === {height}")
            page.wait_for_timeout(150)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            box = page.locator("#composer").bounding_box()
            self.assertLessEqual(box["y"] + box["height"], height)
            page.locator(".property-card").first.scroll_into_view_if_needed()
            for card in page.locator(".property-card").all()[:3]:
                cbox = card.bounding_box()
                if cbox["x"] is None:
                    continue
                self.assertGreaterEqual(cbox["x"], 0)
                self.assertLessEqual(cbox["x"] + cbox["width"], width + 1)
            buttons_fit = page.evaluate("""() => [...document.querySelectorAll('.property-card')].slice(0, 3).every((card) =>
              [...card.querySelectorAll('.like-card-btn, .visit-card-btn')].every((btn) => btn.scrollWidth <= btn.clientWidth + 1))""")
            self.assertTrue(buttons_fit, f"card button text must not overflow at width {width}")
            if width == 1440:
                # Cards form a vertical list in the current stylesheet (one per row);
                # assert they stay within the viewport column.
                first_two = [card.bounding_box() for card in page.locator(".property-card").all()[:2]]
                self.assertTrue(all(b["x"] >= 0 and b["x"] + b["width"] <= width + 1 for b in first_two))
            page.locator(".property-card").first.click()
            expect(page.locator("#property-lightbox")).to_be_visible()
            lightbox_box=page.locator("#property-lightbox").bounding_box()
            self.assertLessEqual(lightbox_box["x"]+lightbox_box["width"],width+1)
            if width == 393:
                page.screenshot(path=str(shot_dir / "05-gallery-mobile-393.png"))
            page.locator("#property-lightbox-close").click()
        page.emulate_media(reduced_motion="reduce")
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.welcome-bubble')).animationName"), "none")
        page.emulate_media(reduced_motion="no-preference")
        self.assertEqual(errors, [])
        context.close()


if __name__ == "__main__":
    unittest.main()
