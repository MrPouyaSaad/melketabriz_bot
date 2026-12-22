"""Server-side sequential delivery + typed budget/area acceptance.

Exercises the real scripted route with a temporary SQLite store. Only the
upstream property lookup is faked (two source pages); search ordering,
pagination state, idempotency, refresh persistence, Like and the exact
exhaustion message are all real.
"""
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ai_chat.core.ai_chat_flow import (NEXT_PROPERTY_LABEL, SEQUENTIAL_EXHAUSTED_TEXT,
                               new_state, parse_area_range, parse_money,
                               text_allowed_for_action, transition)
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, ChatStore
from core.central_customer import CentralCRM
from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes

PAGE_1 = [{"code": str(100 + i), "title": f"Property {i}", "price": 2_000_000_000,
           "price_text": "۲ میلیارد تومان", "space": 100,
           "space_text": "۱۰۰ متر", "area_name": "ولیعصر", "rooms": 2,
           "floor": 1, "images": [], "display_text": f"Home {i}"} for i in (1, 2, 3)]
PAGE_2 = [{"code": str(100 + i), "title": f"Property {i}", "price": 3_000_000_000,
           "price_text": "۳ میلیارد تومان", "space": 120,
           "space_text": "۱۲۰ متر", "area_name": "ولیعصر", "rooms": 3,
           "floor": 2, "images": [], "display_text": f"Home {i}"} for i in (4, 5)]


def _parse_cards(text):
    found = []
    for block in text.split("\n\n"):
        if block.startswith("event: cards"):
            found = [c["code"] for c in json.loads(block.split("data: ", 1)[1])["cards"]]
    return found


class SequentialDeliveryTests(unittest.TestCase):
    def test_all_selector_areas_survive_validation(self):
        from ai_chat.core.ai_chat_flow import canonical_region_names, REGION_DISPLAY_NAMES
        from ai_chat.core.ai_chat_crm import validate_requirements
        for n in (28, len(canonical_region_names(REGION_DISPLAY_NAMES))):
            ids = [str(i+1) for i in range(n)]
            data = validate_requirements(dict(transaction="buy",area_ids=ids), require_transaction=True)
            self.assertEqual(data["area_ids"], ids)

    def _setup(self):
        tmp = tempfile.TemporaryDirectory(prefix="ai-chat-sequential-")
        path = Path(tmp.name) / "chat.sqlite3"
        store = ChatStore(path)
        migrate(path, target=len(MIGRATIONS))
        pages_seen = []

        async def fake_search(token, store_, state):
            page_no = int(state.get("source_page") or 1)
            pages_seen.append(page_no)
            sent = set(map(str, state.get("sent_property_ids") or []))
            pool = PAGE_1 if page_no <= 1 else PAGE_2
            remaining = [c for c in pool if str(c["code"]) not in sent]
            if not remaining:
                return [], "فعلاً فایل منطبق دیگری پیدا نشد."
            store_.record_property_cards(token, CENTRAL_WORKSPACE, remaining)
            crm = CentralCRM(store_)
            case = crm.customer_case(token)
            crm.suggest_for_customer(token, case["needs_updated_at"],
                                     [str(c["code"]) for c in remaining])
            return [dict(c) for c in remaining], None

        env = patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                      "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1"})

        def enter():
            env.start()
            self._patches = [
                patch.object(ai_chat_routes, "store", return_value=store),
                patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY",
                             Fernet.generate_key().decode()),
                patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY",
                             secrets.token_urlsafe(32)),
                patch("apps.web.central_conversation.central_answer",
                      side_effect=AssertionError("LLM path called")),
                patch("ai_chat.core.ai_chat_provider.stream_answer",
                      side_effect=AssertionError("LLM path called")),
                patch("apps.web.central_conversation.scripted_search_page",
                      side_effect=fake_search),
                patch("apps.web.central_customer_routes.lookup_filing_property",
                      return_value={"status": "found",
                                    "specifications": {"is_published": True}}),
            ]
            for p in self._patches:
                p.start()
            return store, pages_seen

        def exit_():
            for p in reversed(self._patches):
                p.stop()
            env.stop()
            tmp.cleanup()

        return enter, exit_

    def _client_at_results(self, client, store):
        client.get("/ai-chat/session")
        contact = client.post("/ai-chat/contact",
                              json={"name": "کاربر آزمایشی", "mobile": "09123456789"})
        self.assertEqual(contact.status_code, 200, contact.text)
        token = client.cookies.get("advisor24_org_chat_session")
        conversation_id = store.central_conversation_id(token)
        state = new_state(conversation_id)
        state.update(selected_path="buy", current_step="results",
                     collected_answers={"property_type": "apartment",
                                        "budget_min": 0, "budget_max": 15_000_000_000,
                                        "area_min": 80, "area_max": 150,
                                        "area_name": "ولیعصر"},
                     search_filters={})
        store.save_central_state(token, conversation_id, state)
        return token

    def test_scripted_and_shared_use_only_minute_limits(self):
        enter, exit_ = self._setup()
        store, _ = enter()
        try:
            with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                token = self._client_at_results(client, store)
                with patch.object(store, "quota", wraps=store.quota) as quota:
                    response = client.post("/ai-chat/messages", json={"message": "جست‌وجوی فایل‌ها"})
                    self.assertEqual(_parse_cards(response.text), ["101"])
                    self.assertEqual(client.get("/ai-chat/shared/invalid").status_code, 422)
                    calls = [c.args for c in quota.call_args_list]
                    self.assertEqual([(k.split(":")[0], n, t) for k,n,t in calls],
                                     [("send-minute", 20, 60), ("shared-read", 60, 60)])
                    for key, maximum, period in calls:
                        for _ in range(maximum - 1):
                            store.quota(key, maximum, period)
                    for blocked in (client.post("/ai-chat/messages", json={"message": NEXT_PROPERTY_LABEL}),
                                    client.get("/ai-chat/shared/invalid")):
                        self.assertEqual(blocked.status_code, 429)
                        self.assertEqual(blocked.headers["Retry-After"], "60")
        finally:
            exit_()

    def test_session_poll_does_not_lose_card(self):
        enter, exit_ = self._setup()
        store, _ = enter()
        try:
            with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                token = self._client_at_results(client, store)
                messages, _, answer = store.begin(token, NEXT_PROPERTY_LABEL, "", CENTRAL_WORKSPACE)
                self.assertTrue(client.get("/ai-chat/session").json()["active"])
                answer.update(status="complete", cards=[PAGE_1[0]])
                store.save(token, messages, answer, True)
                again = client.get("/ai-chat/session").json()
                self.assertEqual(again["messages"][-1]["cards"][0]["code"], "101")
                self.assertFalse(again["active"])
        finally:
            exit_()

    def test_one_card_per_click_no_repeats_pagination_and_exact_end(self):
        enter, exit_ = self._setup()
        store, pages_seen = enter()
        try:
            with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                token = self._client_at_results(client, store)

                def post(payload):
                    response = client.post("/ai-chat/messages", json=payload)
                    self.assertEqual(response.status_code, 200, response.text)
                    return _parse_cards(response.text), response.text

                first, first_text = post({"message": "جست‌وجوی فایل‌ها"})
                self.assertEqual(first, ["101"])
                self.assertIn(NEXT_PROPERTY_LABEL, first_text)
                self.assertNotIn("مشاهده ۴ پیشنهاد نزدیک‌تر", first_text)

                shown = list(first)
                for expected in ("102", "103", "104", "105"):
                    codes, _ = post({"message": NEXT_PROPERTY_LABEL})
                    self.assertEqual(codes, [expected])
                    shown.append(expected)
                self.assertEqual(shown, ["101", "102", "103", "104", "105"])
                self.assertEqual(len(set(shown)), 5)
                self.assertEqual(set(pages_seen), {1, 2})  # real pagination fetched

                # Exhaustion: exact owner-approved message, no card, no repeat.
                codes, text = post({"message": NEXT_PROPERTY_LABEL})
                self.assertEqual(codes, [])
                self.assertIn(SEQUENTIAL_EXHAUSTED_TEXT, text)

                # Refresh: history and progress survive; nothing restarts.
                session = client.get("/ai-chat/session").json()
                session_cards = [c["code"] for m in session["messages"]
                                 for c in (m.get("cards") or [])]
                self.assertEqual(session_cards, ["101", "102", "103", "104", "105"])
                state = store.read_central_state(token)
                self.assertEqual([str(c) for c in state["sent_property_ids"]],
                                 ["101", "102", "103", "104", "105"])
                # Pyramid stage untouched while sequential is active.
                self.assertEqual(state["rec_stage"], "discovery")
                self.assertFalse(state["rec_final_reached"])

                # Token retry returns the same single card (no duplicate click).
                retry_codes, _ = post({"message": NEXT_PROPERTY_LABEL,
                                       "batch_token": "retry-1"})
                again_codes, _ = post({"message": NEXT_PROPERTY_LABEL,
                                       "batch_token": "retry-1"})
                self.assertEqual(retry_codes, [])  # exhausted stays exhausted
                self.assertEqual(again_codes, [])
        finally:
            exit_()

    def test_token_retry_mid_sequence_and_like_visit_survive_refresh(self):
        enter, exit_ = self._setup()
        store, _pages = enter()
        try:
            with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
                token = self._client_at_results(client, store)

                def post(payload):
                    response = client.post("/ai-chat/messages", json=payload)
                    self.assertEqual(response.status_code, 200, response.text)
                    return _parse_cards(response.text), response.text

                first, _ = post({"message": "جست‌وجوی فایل‌ها"})
                self.assertEqual(first, ["101"])
                second, _ = post({"message": NEXT_PROPERTY_LABEL,
                                  "batch_token": "tok-seq-1"})
                self.assertEqual(second, ["102"])
                retry, _ = post({"message": NEXT_PROPERTY_LABEL,
                                 "batch_token": "tok-seq-1"})
                self.assertEqual(retry, ["102"])  # same token -> same card

                like = client.post("/ai-chat/organization/cards/102/like",
                                   json={"liked": True})
                self.assertEqual(like.status_code, 200, like.text)
                self.assertTrue(like.json()["liked"])

                # Visit needs a stored case + suggestion row (both created by
                # the faked search page bookkeeping).
                visit = client.post("/ai-chat/organization/visit-selections/selection/102",
                                    json={"selected": True})
                self.assertEqual(visit.status_code, 200, visit.text)

                refreshed = client.get("/ai-chat/session").json()
                self.assertEqual(refreshed["input_mode"], "action_only")
                cards = [c for m in refreshed["messages"] for c in (m.get("cards") or [])]
                unique_codes = list(dict.fromkeys(c["code"] for c in cards))
                self.assertEqual(unique_codes, ["101", "102"])
                self.assertTrue(next(c for c in cards if c["code"] == "102")["liked"])
                self.assertIn("102", [str(s.get("code")) for s in refreshed["visit_selections"]])

                # Next click after refresh continues the sequence, no restart.
                third, _ = post({"message": NEXT_PROPERTY_LABEL})
                self.assertEqual(third, ["103"])
        finally:
            exit_()

    def test_typed_budget_and_area_range_accepted_and_preserved(self):
        state = new_state("conv-typed")
        state.update(selected_path="buy", current_step="budget")
        state, result = transition(state, "۱۲ میلیارد تومان", input_id="in-1")
        self.assertNotIn("needs_assessment", result.get("text", ""))
        self.assertEqual(state["current_step"], "area")
        self.assertEqual(state["collected_answers"]["budget_max"], 12_000_000_000)
        self.assertEqual(state["collected_answers"]["budget_min"], 0)

        both = new_state("conv-both")
        both.update(selected_path="buy", current_step="budget")
        both, _ = transition(both, "از ۸ تا ۱۲ میلیارد تومان، ۱۲۰ تا ۱۵۰ متر", input_id="in-2")
        self.assertEqual(both["collected_answers"]["budget_min"], 8_000_000_000)
        self.assertEqual(both["collected_answers"]["budget_max"], 12_000_000_000)
        self.assertEqual(both["collected_answers"]["area_min"], 120)
        self.assertEqual(both["collected_answers"]["area_max"], 150)
        self.assertEqual(both["current_step"], "area")

        area_only = new_state("conv-area")
        area_only.update(selected_path="buy", current_step="budget")
        area_only, _ = transition(area_only, "۱۲۰ تا ۱۵۰ متر", input_id="in-3")
        self.assertEqual(area_only["collected_answers"], {"area_min": 120, "area_max": 150})

        # Parsers themselves.
        self.assertEqual(parse_money("۱۲ میلیارد تومان"),
                         {"budget_min": 12_000_000_000, "budget_max": 12_000_000_000})
        self.assertEqual(parse_area_range("۱۲۰ تا ۱۵۰ متر"),
                         {"area_min": 120, "area_max": 150})
        self.assertIsNone(parse_area_range("۱۲ میلیارد تومان"))

        # Composer contract: budget step is free text; results accepts only
        # the presented next-property label (plus existing stage labels).
        self.assertTrue(text_allowed_for_action("۱۲ میلیارد تومان",
                                                {"current_step": "budget"}))
        self.assertTrue(text_allowed_for_action("۱۲۰ تا ۱۵۰ متر",
                                                {"current_step": "budget"}))
        self.assertTrue(text_allowed_for_action(NEXT_PROPERTY_LABEL,
                                                {"current_step": "results"}))
        self.assertFalse(text_allowed_for_action("یه خونه دیگه نشونم بده",
                                                 {"current_step": "results"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
