"""Local-only tests for the deterministic central AI Chat flow and migration.

Sequential-delivery note (2026-12-13, SEQUENTIAL_DELIVERY_ENABLED=True in
ai_chat/web/ai_chat_routes.py): the 6→4→2 pyramid is temporarily bypassed in
the route, so the two pyramid-dependent tests below assert the sequential
contract instead (one card per click, «مشاهده فایل بعدی ←», exact exhausted
message, frozen rec_stage). The pyramid algorithm itself (core/recommendation,
select_stage/_stage_buttons) is untouched; setting the flag False restores
the old batch expectations. Sequential specifics are covered by
scripts/test_ai_chat_sequential.py and test_ai_chat_sequential_ui.py.
"""
import tempfile
import time
import os
import secrets
import time as time_module
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ai_chat.core.ai_chat_flow import (BUDGET_RANGE_CONFIRM, MAIN_MENU_BUTTONS, NEXT_PROPERTY_LABEL, PATH_STEPS, REGION_BACK, REGION_CATEGORIES, REGION_CONFIRM,
                               REGION_NO_LIMIT, ROUTES, apply_budget_draft, apply_region_draft,
                               budget_range_payload, canonical_region_names,
                               new_state, region_display_names, region_selector_payload,
                               take_result_batch, transition)
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes


class FlowTests(unittest.TestCase):
    def choose_region(self, state, region, prefix):
        category = next(name for name, regions in REGION_CATEGORIES.items() if region in regions)
        state, _ = transition(state, category, input_id=prefix + "-category")
        state, _ = transition(state, region, input_id=prefix + "-region")
        return transition(state, REGION_CONFIRM, input_id=prefix + "-confirm")[0]

    def test_region_categories_exact_names_multiselect_and_confirm(self):
        self.assertEqual(list(REGION_CATEGORIES), ["مناطق ممتاز", "مناطق اعیان‌نشین", "مناطق مرغوب", "مناطق متوسط", "مناطق اقتصادی"])
        self.assertEqual([len(REGION_CATEGORIES[name]) for name in REGION_CATEGORIES], [6, 6, 19, 27, 15])
        self.assertEqual(sum(map(len, REGION_CATEGORIES.values())), 73)
        expected = {
            "مناطق ممتاز": "الهی‌پرست|ولیعصر|ائل‌گلی|فردوس|۳۵ متری سینا|رشدیه".split("|"),
            "مناطق اعیان‌نشین": "پرواز|آبرسان|رجایی‌شهر|زعفرانیه|گلشهر|سهند (ائل‌گلی)".split("|"),
            "مناطق مرغوب": "یاغچیان|ولیعصر جنوبی|توانیر|باغچه‌بان|خاوران|ویلاشهر|کوی زیتون|سپهر صادرات|فرشته جنوبی|استانداری|منظریه|فرشته شمالی|قطران|صائب|شریعتی|لاله‌زار|کوی فیروز|کوچه صدر|پاستور قدیم".split("|"),
            "مناطق متوسط": "مرزداران|نصر|باغمیشه|الهیه|ولی امر|ولیعصر ۲|گلکار|کوی زمرد|رضا نژاد شمالی|منصور|تپلی باغ|رضا نژاد جنوبی|کوی پزشکان آبرسان|جدیری|حاج جبار نائب|پاستور جدید|طالقانی|حافظ|ششگلان|مارالان|دامپزشکی|مقصودیه|خطیب|نصف‌راه|ورزش|رسالت|راه‌آهن".split("|"),
            "مناطق اقتصادی": "منجم قره‌آقاج|حجتی|فلسطین|عباسی|کوچه باغ شهرک رازی و باکری|عارف|کوی لاله شهرک فجر و نور|لاله|چهارراه لاله|جلالیه|فجر|شمس تبریزی (دوه‌چی)|شهرک طالقانی (سفیر امید)|نظام پزشکی|شهرک امام (خانه‌سازی)".split("|"),
        }
        self.assertEqual(REGION_CATEGORIES, expected)

        state = new_state("regions")
        state, _ = transition(state, ROUTES["buy"], input_id="r0")
        for i, answer in enumerate(["سرمایه‌گذاری", "آپارتمان", "۱۵ میلیارد تومان"]):
            state, result = transition(state, answer, input_id=f"r{i+1}")
        initial = result
        self.assertEqual(set(initial["buttons"]), set(REGION_CATEGORIES) | {REGION_NO_LIMIT, "بازگشت"})
        for index, (category, regions) in enumerate(REGION_CATEGORIES.items()):
            state, regional = transition(state, category, input_id=f"r-verify-{index}")
            self.assertEqual(regional["buttons"][:len(regions)], regions)
            self.assertFalse(set(regions) & (set(REGION_CATEGORIES) - {category}))
            state, _ = transition(state, REGION_BACK, input_id=f"r-verify-back-{index}")
        state, _ = transition(state, "مناطق ممتاز", input_id="r-cat-start")
        state, _ = transition(state, "ولیعصر", input_id="r-area0")
        state, _ = transition(state, REGION_BACK, input_id="r-back")
        state, _ = transition(state, "مناطق مرغوب", input_id="r-cat1")
        state, result = transition(state, "یاغچیان", input_id="r-area1")
        self.assertEqual(state["area_selection"], ["ولیعصر", "یاغچیان"])
        self.assertIn("2 منطقه انتخاب شده", result["text"])
        state, _ = transition(state, REGION_BACK, input_id="r-back2")
        state, result = transition(state, "مناطق ممتاز", input_id="r-cat2")
        self.assertIn("✓ ولیعصر", result["buttons"])
        state, _ = transition(state, "✓ ولیعصر", input_id="r-remove")
        self.assertEqual(state["area_selection"], ["یاغچیان"])
        state, _ = transition(state, REGION_BACK, input_id="r-back3")
        state, _ = transition(state, "مناطق ممتاز", input_id="r-cat3")
        state, _ = transition(state, "ولیعصر", input_id="r-add")
        state, confirmed = transition(state, REGION_CONFIRM, input_id="r-confirm")
        self.assertEqual(state["current_step"], "timing")
        self.assertEqual(state["collected_answers"]["area_names"], ["یاغچیان", "ولیعصر"])
        self.assertIn("مناطق انتخاب‌شده ثبت شد", confirmed["text"])

    def test_region_draft_alias_mapping_and_stale_seq(self):
        self.assertEqual(
            canonical_region_names(["ولیعصر", "کوچه باغ شهرک رازی و باکری", "رضا نژاد شمالی",
                                    "منجم قره‌آقاج", "کوی لاله شهرک فجر و نور", "حاج جبار نائب"]),
            ["ولیعصر", "کوچه باغ", "شهرک رازی و باکری", "رضانژاد شمالی",
             "منجم", "قره آقاج", "کوی لاله", "شهرک فجر و نور", "حاج جبار نایب"])
        self.assertEqual(region_display_names(["کوچه‌باغ", "شهرک رازی و باکری", "رضانژاد جنوبی"]),
                         ["کوچه باغ شهرک رازی و باکری", "رضا نژاد جنوبی"])

        state = new_state("regions-draft")
        state, _ = transition(state, ROUTES["buy"], input_id="d0")
        for i, answer in enumerate(["سرمایه‌گذاری", "آپارتمان", "۱۵ میلیارد تومان"]):
            state, _ = transition(state, answer, input_id=f"d{i+1}")
        self.assertEqual(state["current_step"], "area")

        drafted = apply_region_draft(state, ["ولیعصر", "کوچه باغ شهرک رازی و باکری"], seq=2)
        self.assertEqual(drafted["area_selection"], ["ولیعصر", "کوچه باغ شهرک رازی و باکری"])
        self.assertEqual(region_selector_payload(drafted)["selected"],
                         ["ولیعصر", "کوچه باغ شهرک رازی و باکری"])
        stale = apply_region_draft(drafted, ["یاغچیان"], seq=1)
        self.assertEqual(stale["area_selection"], ["ولیعصر", "کوچه باغ شهرک رازی و باکری"])
        with self.assertRaises(ValueError):
            apply_region_draft(state, ["منطقه ساختگی"], seq=3)

        confirmed, result = transition(drafted, REGION_CONFIRM, input_id="d-confirm")
        self.assertEqual(confirmed["current_step"], "timing")
        self.assertEqual(confirmed["collected_answers"]["area_names"],
                         ["ولیعصر", "کوچه باغ", "شهرک رازی و باکری"])
        self.assertIn("کوچه باغ", result["text"])

        anywhere = apply_region_draft(state, ["ولیعصر"], anywhere=True, seq=4)
        self.assertEqual(anywhere["area_selection"], [])
        self.assertTrue(anywhere["area_anywhere"])

    def _budget_step_state(self, prefix="b"):
        state = new_state(f"budget-{prefix}")
        state, _ = transition(state, ROUTES["buy"], input_id=f"{prefix}0")
        for i, answer in enumerate(["سکونت خودم یا خانواده", "آپارتمان"]):
            state, _ = transition(state, answer, input_id=f"{prefix}{i+1}")
        self.assertEqual(state["current_step"], "budget")
        return state

    def test_budget_range_payload_defaults_and_confirmed_restore(self):
        fresh = new_state("budget-fresh")
        payload = budget_range_payload(self._budget_step_state("p0"))
        self.assertEqual((payload["price_min_billion"], payload["price_max_billion"],
                          payload["area_min"], payload["area_max"]), (10, 50, 90, 160))
        self.assertEqual(budget_range_payload(fresh)["price_min_billion"], 10)

        state = self._budget_step_state("p1")
        drafted = apply_budget_draft(state, 20, 60, 100, 160, seq=1)
        confirmed, _ = transition(drafted, BUDGET_RANGE_CONFIRM, input_id="p1-confirm")
        self.assertEqual(confirmed["current_step"], "area")
        self.assertEqual(confirmed["collected_answers"]["budget_min"], 20_000_000_000)
        self.assertEqual(confirmed["collected_answers"]["budget_max"], 60_000_000_000)
        self.assertEqual(confirmed["collected_answers"]["area_min"], 100)
        self.assertEqual(confirmed["collected_answers"]["area_max"], 160)
        self.assertEqual(confirmed["search_filters"]["area_max"], 160)
        self.assertNotIn("budget_range", confirmed)
        restored = budget_range_payload(confirmed)
        self.assertEqual((restored["price_min_billion"], restored["price_max_billion"],
                          restored["area_min"], restored["area_max"]), (20, 60, 100, 160))

    def test_budget_range_zero_full_range_and_validation(self):
        state = self._budget_step_state("z")
        drafted = apply_budget_draft(state, 0, 300, 0, 600, seq=1)
        confirmed, _ = transition(drafted, BUDGET_RANGE_CONFIRM, input_id="z-confirm")
        self.assertEqual(confirmed["collected_answers"]["budget_min"], 0)
        self.assertEqual(confirmed["collected_answers"]["budget_max"], 300_000_000_000)
        self.assertEqual(confirmed["collected_answers"]["area_min"], 0)
        self.assertEqual(confirmed["collected_answers"]["area_max"], 600)

        for bad in [(301, 300, 0, 10), (50, 10, 0, 10), (0, 10, 601, 600), (0, 10, 100, 90),
                    (-1, 10, 0, 10), (0, 10, 0, "160"), (True, 10, 0, 10), (0.5, 10, 0, 10)]:
            with self.assertRaises(ValueError, msg=str(bad)):
                apply_budget_draft(state, *bad, seq=5)
        with self.assertRaises(ValueError):
            apply_budget_draft(new_state("wrong-step"), 10, 50, 90, 160, seq=1)

        stale = apply_budget_draft(apply_budget_draft(state, 10, 50, 90, 160, seq=3), 99, 300, 0, 600, seq=2)
        self.assertEqual(stale["budget_range"]["price_min_billion"], 10)

        # Confirm without any draft is rejected back to the budget prompt.
        rejected, result = transition(state, BUDGET_RANGE_CONFIRM, input_id="z-nodraft")
        self.assertEqual(rejected["current_step"], "budget")
        self.assertIn("بازگشت", result["buttons"])

    def test_region_no_limit_advances_without_migration_or_extra_step(self):
        state = new_state("regions-no-limit")
        state, _ = transition(state, ROUTES["rent"], input_id="n0")
        state, _ = transition(state, "آپارتمان", input_id="n1")
        self.assertEqual(state["current_step"], "area")
        state, result = transition(state, REGION_NO_LIMIT, input_id="n2")
        self.assertEqual(state["current_step"], "rent_budget")
        self.assertTrue(state["collected_answers"]["whole_city"])
        self.assertIn("بدون محدودیت منطقه", result["text"])

    def test_five_paths_are_separate_and_purchase_order_is_fixed(self):
        self.assertEqual(PATH_STEPS["buy"][:], ["motivation", "property_type", "budget", "area", "timing", "results"])
        for route in ROUTES:
            state = new_state("test")
            state, result = transition(state, ROUTES[route], input_id="route-" + route)
            self.assertEqual(state["selected_path"], route)
            self.assertIn("text", result)

    def test_purchase_validation_and_state_progression(self):
        s = new_state("conv")
        s, _ = transition(s, ROUTES["buy"], input_id="1")
        s, _ = transition(s, "سرمایه‌گذاری", input_id="2")
        s, _ = transition(s, "آپارتمان", input_id="3")
        unchanged, invalid = transition(s, "15", input_id="4")
        self.assertEqual(unchanged["current_step"], "budget")
        self.assertIn("واضح‌تر", invalid["text"])
        s, _ = transition(s, "۱۵ میلیارد تومان", input_id="5")
        self.assertEqual(s["collected_answers"]["budget_min"], 0)
        self.assertEqual(s["collected_answers"]["budget_max"], 15_000_000_000)
        self.assertEqual(s["current_step"], "area")

    def test_complete_purchase_path_in_order(self):
        state, _ = transition(new_state("buy"), ROUTES["buy"], input_id="buy-0")
        for index, answer in enumerate(["سرمایه‌گذاری", "آپارتمان", "۱۵ میلیارد تومان"]):
            state, _ = transition(state, answer, input_id=f"buy-{index+1}")
        state = self.choose_region(state, "ولیعصر", "buy-area")
        for index, answer in enumerate(["تا یک ماه آینده"]):
            state, _ = transition(state, answer, input_id=f"buy-later-{index}")
        self.assertEqual(state["current_step"], "results")
        self.assertEqual(state["collected_answers"]["property_type"], "apartment")
        self.assertEqual(state["collected_answers"]["area_name"], "ولیعصر")
        self.assertEqual(state["collected_answers"]["timing"], "تا یک ماه آینده")

    def test_duplicate_answer_is_idempotent_and_back(self):
        s = new_state("conv")
        s, _ = transition(s, ROUTES["buy"], input_id="same")
        duplicate, result = transition(s, ROUTES["buy"], input_id="same")
        self.assertTrue(result["duplicate"])
        self.assertEqual(duplicate["revision"], s["revision"])
        previous, _ = transition(s, "بازگشت", input_id="back")
        self.assertEqual(previous["current_step"], "motivation")
        _, removed_action = transition(previous, "بازگشت به انتخاب مسیر", input_id="route-reset")
        self.assertIn("واضح", removed_action.get("text", ""))
        self.assertNotIn("بازگشت به انتخاب مسیر", removed_action.get("buttons", []))

    def test_all_nonpurchase_paths_reach_completion(self):
        routes = {
            "sell": ["آپارتمان", "تا یک ماه آینده", "ولیعصر، کوچه ۳", "۹۰ متر، پارکینگ", "۵ میلیارد تومان"],
            "rent": ["آپارتمان", "ولیعصر", "رهن کامل", "۹۰ متر و دو اتاق", "هرچه زودتر"],
            "rent_out": ["آپارتمان", "ولیعصر", "۹۰ متر و پارکینگ", "۵۰۰ میلیون", "هرچه زودتر"],
        }
        for route, answers in routes.items():
            state, _ = transition(new_state("conv"), ROUTES[route], input_id=route + "-0")
            for index, answer in enumerate(answers):
                if index == 1 and route in {"rent", "rent_out"}:
                    state = self.choose_region(state, "ولیعصر", route + "-area")
                    continue
                state, result = transition(state, answer, input_id=f"{route}-{index+1}")
                self.assertNotEqual(result.get("text", ""), "ببخشید، می‌شه این مورد رو یه کم واضح‌تر بگی تا درست متوجه بشم؟ 🌷")
            self.assertEqual(state["current_step"], "results" if route == "rent" else "complete")

    def test_sale_and_rent_out_region_selection_saves_all_regions(self):
        for route, area_step, next_step in (("sell", "sell_area", "sell_specs"), ("rent_out", "owner_area", "owner_specs")):
            state, _ = transition(new_state("region-" + route), ROUTES[route], input_id=route + "-start")
            state, _ = transition(state, "آپارتمان", input_id=route + "-type")
            if route == "sell":
                state, _ = transition(state, "فوری", input_id=route + "-timing")
                self.assertEqual(state["current_step"], area_step)
                # The seller types the address: the region selector is gone.
                state, typed = transition(state, "ولیعصر، کوچه ۱۲", input_id=route + "-address")
                self.assertEqual(state["current_step"], "sell_specs")
                self.assertEqual(state["collected_answers"]["sell_area"], "ولیعصر، کوچه ۱۲")
                self.assertNotIn("مناطق ممتاز", typed["buttons"])
                continue
            self.assertEqual(state["current_step"], area_step)
            state, _ = transition(state, "مناطق ممتاز", input_id=route + "-category-a")
            state, _ = transition(state, "ولیعصر", input_id=route + "-region-a")
            state, _ = transition(state, REGION_BACK, input_id=route + "-back")
            state, _ = transition(state, "مناطق مرغوب", input_id=route + "-category-b")
            state, _ = transition(state, "یاغچیان", input_id=route + "-region-b")
            state, _ = transition(state, REGION_CONFIRM, input_id=route + "-confirm")
            self.assertEqual(state["current_step"], next_step)
            self.assertEqual(state["collected_answers"]["owner_area_names"], ["ولیعصر", "یاغچیان"])

    def test_combined_purchase_sale_keeps_two_linked_intents(self):
        state, _ = transition(new_state("conv"), ROUTES["buy_sell"], input_id="bs0")
        self.assertEqual(state["current_step"], "sell_type")
        self.assertIn("ملکی", _["text"])
        for index, answer in enumerate(["آپارتمان", "تا یک ماه آینده", "آبرسان، خیابان اصلی", "۹۰ متر و پارکینگ", "۵ میلیارد تومان"]):
            state, _ = transition(state, answer, input_id=f"bs-seller-{index}")
        self.assertEqual(state["current_step"], "motivation")
        self.assertTrue(_["sale_registered"])
        for index, answer in enumerate(["سرمایه‌گذاری", "آپارتمان", "۱۵ میلیارد تومان"]):
            state, _ = transition(state, answer, input_id=f"bs{index+1}")
        state = self.choose_region(state, "ولیعصر", "bs-area")
        for index, answer in enumerate(["پارکینگ", "تا یک ماه آینده"]):
            state, _ = transition(state, answer, input_id=f"bs-later-{index}")
        self.assertEqual(state["current_step"], "results")
        state, search = transition(state, "جست‌وجوی فایل‌ها", input_id="bs-search")
        self.assertTrue(search["search"])


    def test_seven_results_page_as_three_three_one(self):
        records = list(range(7))
        first, cursor, done = take_result_batch(records, 0)
        second, cursor, done = take_result_batch(records, cursor)
        third, cursor, done = take_result_batch(records, cursor)
        self.assertEqual([len(first), len(second), len(third)], [3, 3, 1])
        self.assertTrue(done)
        self.assertEqual(first + second + third, records)

    def test_crm_persists_all_five_intents_and_dual_request_pair(self):
        from core.central_customer import CentralCRM
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "crm.sqlite3"
            store = ChatStore(path)
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            crm = CentralCRM(store)
            for index, route in enumerate(ROUTES):
                token = store.create("org:melketabriz", f"visitor-{index}")
                conversation = store.central_conversation_id(token)
                requirements = {"transaction": {"buy":"buy", "sell":"sell", "buy_sell":"buy", "rent":"rent", "rent_out":"rent"}[route]}
                answers = {"selected_path": route, "area_name": "ولیعصر", "property_type": "apartment", "budget_min": 10, "budget_max": 15}
                if route == "buy_sell":
                    answers["related_requests"] = {"purchase": {"transaction":"buy", "status":"needs_assessment"}, "sale": {"transaction":"sell", "status":"needs_assessment"}}
                crm.save_needs(token, requirements, {"contact_method":"chat", "priorities":[], "flow_answers":answers})
                crm.save_needs(token, requirements, {"contact_method":"chat", "priorities":[], "flow_answers":answers})
                case = crm.customer_case(token)
                self.assertEqual(case["conversation_id"], conversation)
                self.assertEqual(case["preferences"]["flow_answers"]["selected_path"], route)
                if route == "buy_sell":
                    self.assertIn("purchase", case["preferences"]["flow_answers"]["related_requests"])
                    self.assertIn("sale", case["preferences"]["flow_answers"]["related_requests"])

    def test_enabled_central_flow_does_not_call_llm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrations = __import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS
            migrate(path, target=int(next(name.split("_", 1)[0] for name in migrations if name.startswith("012_"))) - 1)
            self.assertFalse(store.central_flow_ready())
            legacy_token = store.create("org:melketabriz", "pre-flow-visitor")
            store.delete(legacy_token, "org:melketabriz")
            migrate(path, target=len(migrations))
            env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1"})
            with env, patch.object(ai_chat_routes, "store", return_value=store), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
                    patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("LLM path called")), \
                    patch("ai_chat.core.ai_chat_provider.stream_answer", side_effect=AssertionError("LLM path called")):
                with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                    self.assertEqual(client.get("/ai-chat/session").json()["flow_enabled"], True)
                    contact = client.post("/ai-chat/contact", json={"name": "کاربر آزمایشی", "mobile": "09123456789"})
                    self.assertEqual(contact.status_code, 200, contact.text)
                    token = client.cookies.get("advisor24_org_chat_session")
                    time_module.sleep(2.05)  # scripted welcome is deliberately delivered before route intake
                    started = time_module.monotonic()
                    message_id = "0123456789abcdef01234567"
                    response = client.post("/ai-chat/messages", json={"message": ROUTES["buy"], "message_id": message_id})
                    self.assertGreaterEqual(time_module.monotonic() - started, 1.0)
                    self.assertEqual(response.status_code, 200, response.text)
                    body = response.text
                    self.assertIn("چه عالی", body)
                    self.assertIn("buttons", body)
                    self.assertNotIn("خطای موقت", body, body)
                    from core.central_customer import CentralCRM
                    case = CentralCRM(store).customer_case(token)
                    self.assertEqual(case["requirements"]["transaction"], "buy")
                    self.assertEqual(case["preferences"]["flow_answers"]["selected_path"], "buy")
                    refreshed = client.get("/ai-chat/session").json()
                    self.assertEqual(refreshed["conversation"]["current_step"], "motivation")
                    self.assertEqual(client.post("/ai-chat/messages", json={"message": ROUTES["buy"], "message_id": message_id}).status_code, 409)

    def test_new_central_session_autostarts_one_unified_intro_message_once(self):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient
        from ai_chat.web import ai_chat_routes
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED":"1", "AI_CHAT_SCRIPTED_FLOW_ENABLED":"1"})
            with env, patch.object(ai_chat_routes, "store", return_value=store), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
                    patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("LLM must not run")), \
                    patch("ai_chat.core.ai_chat_provider.stream_answer", side_effect=AssertionError("LLM must not run")):
                with TestClient(app, headers={"X-AI-Chat":"1"}) as client:
                    first = client.get("/ai-chat/session").json()
                    self.assertEqual(len(first["messages"]), 1)
                    self.assertEqual(first["messages"][0]["id"], "flow-welcome")
                    self.assertTrue(first["messages"][0]["content"].startswith("به ملک تبریز خوش اومدی 👋"))
                    self.assertIn("خونه مناسب، از همین‌جا شروع می‌شه ✨", first["messages"][0]["content"])
                    self.assertIn("من دستیار هوشمند مهندس احمدی در ملک تبریز هستم.", first["messages"][0]["content"])
                    self.assertIn("خب، بریم ببینیم دنبال چه کاری هستی؟ 🌱", first["messages"][0]["content"])
                    self.assertEqual(first["messages"][0]["buttons"], list(MAIN_MENU_BUTTONS))
                    refreshed = client.get("/ai-chat/session").json()
                    self.assertEqual(len(refreshed["messages"]), 1)
                    self.assertFalse(refreshed["intro_pending"])
                    self.assertFalse(refreshed["active"])

    def test_parallel_intro_start_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            token = store.create("org:melketabriz", "parallel-intro")
            with ThreadPoolExecutor(max_workers=6) as pool:
                pending = list(pool.map(lambda _: store.advance_scripted_intro(token), range(6)))
            state = store.read(token, "org:melketabriz")
            self.assertEqual(len(state["messages"]), 1)
            self.assertTrue(state["messages"][0]["content"].startswith("به ملک تبریز خوش اومدی"))
            self.assertEqual(store.read_central_state(token)["intro_queue"], [])

    def test_central_route_pages_seven_cached_cards_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1"})
            cards = [{"code": str(i), "title": f"Property {i}", "images": [], "display_text": f"Home {i}"} for i in range(1, 8)]
            with env, patch.object(ai_chat_routes, "store", return_value=store), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
                    patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("LLM path called")), \
                    patch("apps.web.central_conversation.scripted_search_page", return_value=(cards, None)):
                with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                    client.get("/ai-chat/session")
                    self.assertEqual(client.post("/ai-chat/contact", json={"name": "کاربر آزمایشی", "mobile": "09123456789"}).status_code, 200)
                    token = client.cookies.get("advisor24_org_chat_session")
                    conversation_id = store.central_conversation_id(token)
                    state = new_state(conversation_id)
                    state.update(selected_path="buy", current_step="results", collected_answers={"property_type":"apartment", "budget_min":1, "budget_max":15_000_000_000, "area_name":"ولیعصر"}, search_filters={})
                    store.save_central_state(token, conversation_id, state)
                    shown = []
                    texts = []
                    prompts = ("جست‌وجوی فایل‌ها", NEXT_PROPERTY_LABEL)
                    if not ai_chat_routes.SEQUENTIAL_DELIVERY_ENABLED:
                        prompts = ("جست‌وجوی فایل‌ها", "مشاهده پیشنهاد نهایی")
                    for prompt in prompts:
                        response = client.post("/ai-chat/messages", json={"message": prompt})
                        self.assertEqual(response.status_code, 200, response.text)
                        texts.append(response.text)
                        for block in response.text.split("\n\n"):
                            if block.startswith("event: cards"):
                                event_data = json.loads(block.split("data: ", 1)[1])
                                batch_codes = [card["code"] for card in event_data["cards"]]
                                if ai_chat_routes.SEQUENTIAL_DELIVERY_ENABLED:
                                    self.assertEqual(len(batch_codes), 1)
                                shown.extend(batch_codes)
                    if ai_chat_routes.SEQUENTIAL_DELIVERY_ENABLED:
                        # Sequential contract: one card per click, next-property
                        # label, no pyramid stage buttons; keep stepping until
                        # all seven cached cards appear exactly once.
                        self.assertIn(NEXT_PROPERTY_LABEL, texts[0])
                        self.assertNotIn("مشاهده پیشنهاد نهایی", texts[0])
                        for _ in range(5):
                            response = client.post("/ai-chat/messages", json={"message": NEXT_PROPERTY_LABEL})
                            self.assertEqual(response.status_code, 200, response.text)
                            for block in response.text.split("\n\n"):
                                if block.startswith("event: cards"):
                                    event_data = json.loads(block.split("data: ", 1)[1])
                                    batch_codes = [card["code"] for card in event_data["cards"]]
                                    self.assertEqual(len(batch_codes), 1)
                                    shown.extend(batch_codes)
                        self.assertEqual(shown, ["1", "2", "3", "4", "5", "6", "7"])
                    else:
                        self.assertIn("مشاهده پیشنهاد نهایی", texts[0])
                        self.assertIn("بررسی فایل‌ها برای بازدید", texts[1])
                        self.assertEqual(sorted(shown, key=int), ["1", "2", "3", "4", "5", "6", "7"])
                    self.assertEqual(len(shown), len(set(shown)))

    def test_like_reranks_next_batch_token_retry_and_unlike(self):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient
        from ai_chat.web import ai_chat_routes
        def feat(code, area, price, space, rooms, floor=2, build="نوساز", doc="سند تک‌برگ"):
            return {"code": str(code), "title": f"Property {code}", "area_name": area,
                    "price": price, "space": space, "rooms": rooms, "floor": floor,
                    "units_per_floor": 2, "build_type": build, "doc_type": doc,
                    "images": ["x.jpg"], "display_text": f"Home {code}"}
        cards = [
            feat(1, "ولیعصر", 5_000_000_000, 100, 2),
            feat(2, "ولیعصر", 5_100_000_000, 102, 2),
            feat(3, "ولیعصر", 5_200_000_000, 104, 2),
            feat(4, "یاغچیان", 5_500_000_000, 115, 4, floor=5, build="قدیمی", doc="قولنامه‌ای"),
            feat(5, "ولیعصر", 7_900_000_000, 148, 3),
            feat(6, "یاغچیان", 3_100_000_000, 82, 1, floor=1),
            feat(7, "منظریه", 6_000_000_000, 120, 3),
            feat(8, "ولیعصر", 3_200_000_000, 85, 1, floor=1),
            feat(9, "یاغچیان", 7_500_000_000, 140, 4, floor=4),
            feat(10, "ولیعصر", 4_600_000_000, 95, 2),
            feat(11, "یاغچیان", 5_800_000_000, 125, 3, floor=3),
            feat(12, "ولیعصر", 6_800_000_000, 135, 3, floor=3),
            feat(13, "منظریه", 4_200_000_000, 88, 1, floor=1),
            feat(14, "ولیعصر", 7_200_000_000, 142, 4),
            feat(15, "یاغچیان", 3_600_000_000, 90, 2),
            feat(16, "ولیعصر", 5_600_000_000, 112, 3),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1", "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1"})
            with env, patch.object(ai_chat_routes, "store", return_value=store), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
                    patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
                    patch("apps.web.central_conversation.central_answer", side_effect=AssertionError("LLM path called")), \
                    patch("apps.web.central_conversation.scripted_search_page", return_value=(cards, None)):
                with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                    client.get("/ai-chat/session")
                    self.assertEqual(client.post("/ai-chat/contact", json={"name": "کاربر آزمایشی", "mobile": "09123456789"}).status_code, 200)
                    token = client.cookies.get("advisor24_org_chat_session")
                    conversation_id = store.central_conversation_id(token)
                    state = new_state(conversation_id)
                    state.update(selected_path="buy", current_step="results",
                                 collected_answers={"property_type": "apartment", "budget_min": 3_000_000_000,
                                                    "budget_max": 8_000_000_000, "area_min": 80, "area_max": 150,
                                                    "area_name": "ولیعصر"}, search_filters={})
                    store.save_central_state(token, conversation_id, state)

                    def post_cards(payload):
                        response = client.post("/ai-chat/messages", json=payload)
                        self.assertEqual(response.status_code, 200, response.text)
                        found = []
                        for block in response.text.split("\n\n"):
                            if block.startswith("event: cards"):
                                found = [c["code"] for c in json.loads(block.split("data: ", 1)[1])["cards"]]
                        return found, response.text

                    first, first_text = post_cards({"message": "جست‌وجوی فایل‌ها"})
                    if ai_chat_routes.SEQUENTIAL_DELIVERY_ENABLED:
                        # Sequential contract: exactly one card per click, in
                        # source order, frozen pyramid stage. Like/retry/unlike
                        # and visit behaviour below are unchanged; the 6→4→2
                        # batch assertions apply only when the flag is False.
                        self.assertEqual(first, ["1"])
                        self.assertIn(NEXT_PROPERTY_LABEL, first_text)
                        self.assertNotIn("مشاهده ۴ پیشنهاد نزدیک‌تر", first_text)
                        liked_code = first[0]
                        like = client.post(f"/ai-chat/organization/cards/{liked_code}/like", json={"liked": True})
                        self.assertEqual(like.status_code, 200, like.text)
                        self.assertTrue(like.json()["liked"])
                        again = client.post(f"/ai-chat/organization/cards/{liked_code}/like", json={"liked": True})
                        self.assertEqual(again.json()["liked_count"], 1)
                        second, second_text = post_cards({"message": NEXT_PROPERTY_LABEL, "batch_token": "tok-1"})
                        self.assertEqual(second, ["2"])
                        self.assertFalse(set(second) & set(first))
                        self.assertIn(NEXT_PROPERTY_LABEL, second_text)
                        retry, _ = post_cards({"message": NEXT_PROPERTY_LABEL, "batch_token": "tok-1"})
                        self.assertEqual(retry, second)
                        mid_state = store.read_central_state(token)
                        self.assertEqual(mid_state["rec_stage"], "discovery")
                        self.assertFalse(mid_state["rec_final_reached"])
                        profile = mid_state["taste_profile"]
                        # The sequential route rebuilds the taste profile with
                        # empty liked inputs (pyramid ranking is bypassed), so
                        # liked_codes resets to []; the real Like stays stored
                        # and re-applies via session overlay. Pinning this
                        # documents that known side effect of the bypass.
                        self.assertEqual(profile["liked_codes"], [])
                        self.assertEqual(len(profile["batches"]), 2)
                        self.skipTest("pyramid batch assertions are disabled while SEQUENTIAL_DELIVERY_ENABLED=True (see module docstring)")
                    self.assertEqual(len(first), 6)
                    self.assertIn("هر خونه‌ای به دلت نشست", first_text)
                    self.assertIn("مشاهده ۴ پیشنهاد نزدیک‌تر", first_text)
                    liked_code = first[0]
                    like = client.post(f"/ai-chat/organization/cards/{liked_code}/like", json={"liked": True})
                    self.assertEqual(like.status_code, 200, like.text)
                    self.assertTrue(like.json()["liked"])
                    again = client.post(f"/ai-chat/organization/cards/{liked_code}/like", json={"liked": True})
                    self.assertEqual(again.json()["liked_count"], 1)  # idempotent, no duplicate like
                    second, second_text = post_cards({"message": "مشاهده ۴ پیشنهاد نزدیک‌تر", "batch_token": "tok-1"})
                    self.assertEqual(len(second), 4)
                    self.assertFalse(set(second) & set(first))  # no repeats in this cycle
                    self.assertIn("با توجه به خونه‌هایی که پسندیدی", second_text)  # personalized note from real likes
                    self.assertIn("مشاهده ۲ پیشنهاد دقیق‌تر", second_text)
                    # similar-to-liked listing leads the re-ranked batch when it was not shown yet
                    similar = {"1": "2", "2": "1", "3": "2"}.get(liked_code)
                    if similar and similar not in first:
                        self.assertIn(similar, second[:2])
                    retry, _ = post_cards({"message": "مشاهده ۴ پیشنهاد نزدیک‌تر", "batch_token": "tok-1"})
                    self.assertEqual(retry, second)  # same token -> same batch, no new cycle step
                    profile = store.read_central_state(token)["taste_profile"]
                    self.assertEqual(profile["algo_version"], "rec-v2")
                    self.assertEqual(profile["liked_codes"], [liked_code])
                    self.assertEqual(len(profile["batches"]), 2)
                    # precision and final stages shrink further without repeats
                    third, third_text = post_cards({"message": "مشاهده ۲ پیشنهاد دقیق‌تر"})
                    self.assertEqual(len(third), 2)
                    self.assertFalse(set(third) & (set(first) | set(second)))
                    self.assertIn("تناسب بیشتری با انتخاب‌هات دارن", third_text)
                    self.assertIn("مشاهده پیشنهاد نهایی", third_text)
                    final, final_text = post_cards({"message": "مشاهده پیشنهاد نهایی"})
                    self.assertEqual(len(final), 1)
                    self.assertFalse(set(final) & (set(first) | set(second) | set(third)))
                    self.assertIn("بررسی فایل‌ها برای بازدید", final_text)
                    final_state = store.read_central_state(token)
                    self.assertEqual(final_state["rec_stage"], "final")
                    self.assertTrue(final_state["rec_final_reached"])
                    self.assertEqual(len(final_state["taste_profile"]["batches"]), 4)
                    following, _ = post_cards({"message": "مشاهده پیشنهاد بعدی", "batch_token": "final-next"})
                    self.assertEqual(len(following), 1)
                    self.assertFalse(set(following) & set(first + second + third + final))
                    profile = store.read_central_state(token)["taste_profile"]
                    self.assertEqual(profile["batches"][-2]["reaction"], "skipped")
                    # Unlike removes the taste signal and survives refresh via session overlay rules
                    unlike = client.post(f"/ai-chat/organization/cards/{liked_code}/like", json={"liked": False})
                    self.assertFalse(unlike.json()["liked"])
                    self.assertEqual(unlike.json()["liked_count"], 0)
                    session = client.get("/ai-chat/session").json()
                    shown_cards = [c for m in session["messages"] for c in (m.get("cards") or [])]
                    self.assertFalse(any(c.get("liked") for c in shown_cards if c["code"] == liked_code))
                    # A like alone never created a visit selection
                    selections = client.get("/ai-chat/organization/visit-selections").json()
                    self.assertEqual(selections.get("selections"), [])

    def test_explicit_migration_is_additive_and_startup_has_no_new_ddl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            legacy_id = store.digest("legacy-session")
            with store.connect() as db:
                db.execute("INSERT INTO sessions(id,expires,messages) VALUES (?,?,?)", (legacy_id, time.time() + 3600, '[{"id":"old","role":"user","content":"preserve"}]'))
            with store.connect() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='central_chat_state'").fetchone())
            migrate(path, target=len(__import__('ai_chat.core.ai_chat_schema', fromlist=['MIGRATIONS']).MIGRATIONS))
            self.assertTrue(store.central_flow_ready())
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT messages FROM sessions WHERE id=?", (legacy_id,)).fetchone()[0], '[{"id":"old","role":"user","content":"preserve"}]')
            token = store.create("org:melketabriz", "isolated-test-visitor")
            conversation_id = store.central_conversation_id(token)
            state = new_state(conversation_id)
            store.save_central_state(token, conversation_id, state)
            self.assertEqual(store.read_central_state(token), state)
            reopened = ChatStore(path)
            self.assertEqual(reopened.read_central_state(token), state)


if __name__ == "__main__":
    unittest.main()
