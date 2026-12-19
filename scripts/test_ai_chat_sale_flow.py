"""Sale-file pipeline tests: scripted sell flow -> sale request -> outbox ->
assignment / workflow status (isolated SQLite only)."""
from __future__ import annotations

import os
import sqlite3
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ai_chat.core.ai_chat_flow import (
    REGION_CONFIRM, SALE_SUBMITTED_TEXT, new_state, sale_request_payload, transition,
)
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from ai_chat.web import ai_chat_routes as routes
from ai_chat.web.ai_chat_app import app
from core.central_customer import CentralCRM, CRMError, format_sale_price_text


def _run_sell_flow(conversation_id="conv-1"):
    state = new_state(conversation_id)
    answers = ["می‌خوام فروش انجام بدم", "آپارتمان مسکونی", "فوری",
               "رشدیه، خیابان لاله، کوچه ۵", "۱۲۵ متر دوخوابه طبقه سوم", "4.5 میلیارد"]
    result = None
    for index, answer in enumerate(answers, 1):
        state, result = transition(state, answer, input_id=f"i{index}")
    return state, result


class SaleFlowTests(unittest.TestCase):
    def test_sell_path_completes_and_builds_payload(self):
        state, result = _run_sell_flow()
        self.assertEqual(state["current_step"], "complete")
        self.assertTrue(result["done"])
        self.assertTrue(result.get("sale_registered"))
        self.assertEqual(result["text"], SALE_SUBMITTED_TEXT)
        self.assertEqual(result["buttons"], [])
        payload = sale_request_payload(state)
        self.assertEqual(payload["sell_property_type"], "apartment")
        self.assertEqual(payload["sell_property_label"], "آپارتمان مسکونی")
        self.assertEqual(payload["sell_area"], "رشدیه، خیابان لاله، کوچه ۵")
        self.assertEqual(payload["sell_area_names"], ["رشدیه، خیابان لاله، کوچه ۵"])
        self.assertEqual(payload["sell_price_min"], 4_500_000_000)
        self.assertEqual(payload["sell_price_max"], 4_500_000_000)
        self.assertIn("دوخوابه", payload["sell_specs"])
        self.assertIn("متراژ", payload["sell_specs_list"])
        self.assertEqual(payload["sell_timing"], "فوری")
        self.assertEqual(payload["source_path"], "sell")
        self.assertEqual(payload["flow_conversation_id"], "conv-1")

    def test_sell_type_grid_has_twelve_categories(self):
        state = new_state("conv-2")
        state, result = transition(state, "می‌خوام فروش انجام بدم", input_id="a1")
        self.assertEqual([b for b in result["buttons"] if b != "بازگشت"], [
            "آپارتمان مسکونی", "حیاط ویلایی", "زمین / ملک کلنگی", "ساختمان یکجا",
            "ویلا / زمین ویلایی", "باغ / زمین کشاورزی", "مغازه / تجاری", "دفتر کار",
            "کارخانه", "سوله / صنعتی", "پیش فروش", "سایر املاک",
        ])

    def test_sell_step_order_and_no_button_extras(self):
        from ai_chat.core.ai_chat_flow import PATH_STEPS
        expected_sale = ["sell_type", "sell_timing", "sell_area", "sell_specs", "sell_price"]
        self.assertEqual(PATH_STEPS["sell"][:5], expected_sale)
        self.assertEqual(PATH_STEPS["buy_sell"][:5], expected_sale)
        state = new_state("conv-order")
        state, r = transition(state, "می‌خوام فروش انجام بدم", input_id="o1")
        self.assertEqual(state["current_step"], "sell_type")
        state, r = transition(state, "مغازه / تجاری", input_id="o2")
        self.assertEqual(state["current_step"], "sell_timing")
        self.assertEqual([b for b in r["buttons"] if b != "بازگشت"],
                         ["هرچه زودتر", "تا یک ماه آینده", "تا سه ماه آینده", "عجله‌ای ندارم"])
        state, r = transition(state, "عجله‌ای ندارم", input_id="o3")
        self.assertEqual(state["current_step"], "sell_area")
        # Region category buttons are gone: only the back button remains.
        self.assertEqual(r["buttons"], ["بازگشت"])
        self.assertNotIn("مناطق ممتاز", r["buttons"])
        state, r = transition(state, "ولیعصر، کوچه ۱۲", input_id="o4")
        self.assertEqual(state["current_step"], "sell_specs")
        self.assertEqual(r["buttons"], ["بازگشت"])
        self.assertNotIn("نمی‌دانم", r["buttons"])
        state, r = transition(state, "نمی‌دانم", input_id="o4b")
        self.assertEqual(state["current_step"], "sell_specs")
        state, r = transition(state, "۸۰ متر، بازسازی‌شده، ویترین شیشه‌ای", input_id="o5")
        self.assertEqual(state["current_step"], "sell_price")
        self.assertEqual(r["buttons"], ["بازگشت"])
        self.assertNotIn("درخواست راهنمایی مشاور", r["buttons"])

    def test_price_only_accepts_billions(self):
        from ai_chat.core.ai_chat_flow import parse_sell_price_billion
        self.assertEqual(parse_sell_price_billion("۵"), {"budget_min": 5_000_000_000, "budget_max": 5_000_000_000})
        self.assertEqual(parse_sell_price_billion("۴.۵ میلیارد تومان")["budget_min"], 4_500_000_000)
        self.assertEqual(parse_sell_price_billion("5/5 میلیارد")["budget_min"], 5_500_000_000)
        self.assertEqual(parse_sell_price_billion("۵ میلیارد و ۵۰۰ میلیون")["budget_min"], 5_500_000_000)
        for bad in ("500 میلیون", "۵۰۰ میلیون تومان", "نمی‌دانم", "کارشناسی می‌خواهم", "هنوز مشخص نیست", "خیلی", "0"):
            self.assertIsNone(parse_sell_price_billion(bad), bad)
        state = new_state("conv-price")
        state, _ = transition(state, "می‌خوام فروش انجام بدم", input_id="q1")
        state, _ = transition(state, "ویلا / زمین ویلایی", input_id="q2")
        state, _ = transition(state, "هرچه زودتر", input_id="q3")
        state, _ = transition(state, "ایل‌گلی، خیابان اصلی", input_id="q4")
        state, _ = transition(state, "۳۰۰ متر ویلا با حیاط ۵۰۰ متری", input_id="q5")
        self.assertEqual(state["current_step"], "sell_price")
        for bad in ("۵۰۰ میلیون", "نمی‌دانم"):
            same, r = transition(state, bad, input_id="q-bad-" + bad)
            self.assertEqual(same["current_step"], "sell_price")
            self.assertIn("واضح‌تر", r["text"])
        state, r = transition(state, "۵ میلیارد", input_id="q6")
        self.assertTrue(r["done"])
        payload = sale_request_payload(state)
        self.assertEqual(payload["sell_property_type"], "villa_garden")
        self.assertEqual(payload["sell_price_min"], 5_000_000_000)
        self.assertNotIn("sell_price_unknown", payload)

    def test_million_amount_never_registers_unknown_price(self):
        state = new_state("conv-3")
        answers = ["می‌خوام فروش انجام بدم", "مغازه / تجاری", "عجله‌ای ندارم",
                   "بازار تبریز، راسته کوچه", "۴۰ متر مغازه", "500 میلیون"]
        result = None
        for index, answer in enumerate(answers, 1):
            state, result = transition(state, answer, input_id=f"z{index}")
        self.assertEqual(state["current_step"], "sell_price")
        self.assertNotIn("done", result)
        payload = sale_request_payload(state)
        self.assertEqual(payload["sell_property_type"], "shop")
        self.assertNotIn("sell_price_min", payload)
        self.assertNotIn("sell_price_unknown", payload)
        self.assertEqual(format_sale_price_text(payload), None)

    def test_payload_is_empty_before_the_last_step(self):
        state = new_state("conv-4")
        state, _ = transition(state, "می‌خوام فروش انجام بدم", input_id="p1")
        state, _ = transition(state, "آپارتمان مسکونی", input_id="p2")
        self.assertEqual(state["current_step"], "sell_timing")
        self.assertIsNone(sale_request_payload(state))


class SalePipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "chat.sqlite3"
        self.store = ChatStore(self.path)
        migrate(self.path, target=len(MIGRATIONS))
        self.crm = CentralCRM(self.store)
        self.owner = patch.object(app.state, "ai_chat_public_owner", lambda row: True, create=True)
        self.owner.start()
        self.patches = [
            patch.object(routes, "store", return_value=self.store),
            patch.object(routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()),
            patch.object(routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            patch.dict(os.environ, {
                "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0",
                "AI_CHAT_CONTACT_ENCRYPTION_KEY": "",
            }),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.owner.stop()
        try:
            self.tmp.cleanup()
        except PermissionError:
            pass

    def _token(self, client, *, register=True, consents=True, mobile="09121230000"):
        client.get("/ai-chat/session")
        token = client.cookies.get("advisor24_org_chat_session")
        if register:
            resp = client.post("/ai-chat/contact", json={"name": "فروشنده تست", "mobile": mobile})
            self.assertEqual(resp.status_code, 200, resp.text)
        if consents:
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                r = client.post("/ai-chat/organization/consent",
                                json={"purpose": purpose, "version": "melketabriz-visit-v1", "grant": True})
                self.assertEqual(r.status_code, 200, r.text)
        return token

    def _payload(self, **overrides):
        state, _ = _run_sell_flow()
        payload = sale_request_payload(state)
        payload.update(overrides)
        return payload

    def test_manager_bale_report(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock
        from core.org_reporting import notify_sale_ready
        token = self._token(TestClient(app, headers={"X-AI-Chat": "1"}))
        sale = self.crm.save_sale_request(token, self._payload(source_path="buy_sell"))
        sessions = MagicMock()
        db = sessions.return_value.__enter__.return_value
        db.get.side_effect = [SimpleNamespace(owner_id=7), SimpleNamespace(id=7, role="owner", is_active=True)]
        db.scalar.return_value = SimpleNamespace(id=11, owner_id=7, bot_type="advisor")
        send = AsyncMock(return_value=True)
        self.assertTrue(asyncio.run(notify_sale_ready(sale["id"], crm=self.crm,
            source_bot_id="fixture", sessions=sessions, delivery=send)))
        payload = send.await_args.kwargs
        self.assertIn("خرید و فروش هم‌زمان", payload["text"])
        self.assertIn("رشدیه", payload["text"])
        self.assertIn("#sales", payload["text"])
        self.assertIn("ai_sale:", str(payload["reply_markup"]))

    def test_combined_http_sale_before_buy_and_panel(self):
        from ai_chat.core.ai_chat_flow import ROUTES
        from ai_chat.core.ai_chat_crm_data import CRMData
        with patch.dict(os.environ, {"AI_CHAT_SCRIPTED_FLOW_ENABLED": "1"}), TestClient(app, headers={"X-AI-Chat": "1"}) as client:
            token = self._token(client, consents=False)
            time.sleep(2.1)
            for answer in (ROUTES["buy_sell"], "آپارتمان مسکونی", "تا سه ماه آینده", "رشدیه، خیابان لاله",
                           "۱۲۵ متر دوخوابه طبقه سوم", "4.5 میلیارد"):
                response = client.post("/ai-chat/messages", json={"message": answer, "message_id": secrets.token_hex(12)})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn("خطای موقت", response.text)
            self.assertEqual(self.store.read_central_state(token)["current_step"], "motivation", response.text)
            data = CRMData(None, chat_path=str(self.path))
            sale, = data.sale_requests()["items"]
            self.assertEqual(sale["sale"]["source_path"], "buy_sell")
            self.assertIn("رشدیه", sale["sale"]["sell_area"])
            self.assertIsNotNone(self.crm.claim_sale_report(reporter_route="ai_chat"))
            self.crm.assign_sale(sale["sale_id"], 7, 11)
            with patch.object(data, "arm_link_for", return_value={"arm_tenant_id": 12, "arm_owner_id": 8}):
                self.assertFalse(data.sale_requests("other")["items"])
            with patch.object(data, "arm_link_for", return_value={"arm_tenant_id": 11, "arm_owner_id": 7}):
                self.assertEqual(len(data.sale_requests("assigned")["items"]), 1)

    def test_qualified_sale_is_idempotent_and_reportable(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client)
        first = self.crm.save_sale_request(token, self._payload())
        self.assertTrue(first["registered"])
        self.assertFalse(first["duplicate"])
        self.assertTrue(first["qualified"])
        self.assertEqual(first["status"], "pending_assignment")
        second = self.crm.save_sale_request(token, self._payload(sell_timing="تا یک ماه آینده"))
        self.assertEqual(second["id"], first["id"])
        self.assertTrue(second["duplicate"])
        with self.store.connect() as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_sale_requests").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_sale_outbox").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_activities WHERE action='sale_request_submitted'").fetchone()[0], 1)
        listed = self.crm.sale_requests()
        self.assertEqual(len(listed), 1)
        item = listed[0]
        self.assertTrue(item["sale_code"].startswith("SELL-"))
        self.assertEqual(item["requirements_summary"]["sell_timing"], "تا یک ماه آینده")
        self.assertEqual(item["report_status"], "pending")
        self.assertFalse(item["report_retry_exhausted"])
        claim = self.crm.claim_sale_report(reporter_route="ai_chat")
        self.assertEqual(claim[0], first["id"])
        self.assertIsNone(self.crm.claim_sale_report(reporter_route="ai_chat"))
        self.crm.finish_sale_report(first["id"], claim[1], True)
        with self.assertRaises(CRMError):
            self.crm.finish_sale_report(first["id"], claim[1], True)
        self.assertEqual(self.crm.sale_requests()[0]["report_status"], "sent")

    def test_unqualified_sale_is_parked_until_consents_then_released(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client, consents=False)
        result = self.crm.save_sale_request(token, self._payload())
        self.assertFalse(result["qualified"])
        self.assertEqual(result["status"], "pending_assignment")
        with self.store.connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT status, attempts, last_error FROM chat_central_sale_outbox WHERE sale_id=?",
                             (result["id"],)).fetchone()
        self.assertEqual(row["attempts"], 5)
        self.assertEqual(row["last_error"], "sale_not_qualified")
        self.assertIsNone(self.crm.claim_sale_report(reporter_route="ai_chat"))
        # Not qualified => summary hidden from owner-facing listings.
        self.assertIsNone(self.crm.sale_requests()[0]["requirements_summary"])
        self.assertEqual(self.crm.release_parked_sales(), 0)
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            r = client.post("/ai-chat/organization/consent",
                            json={"purpose": purpose, "version": "melketabriz-visit-v1", "grant": True})
            self.assertEqual(r.status_code, 200, r.text)
        released = self.crm.release_parked_sales()
        self.assertEqual(released, 1)
        claim = self.crm.claim_sale_report(reporter_route="ai_chat")
        self.assertEqual(claim[0], result["id"])
        self.crm.finish_sale_report(result["id"], claim[1], True)
        self.assertEqual(self.crm.sale_requests()[0]["report_status"], "sent")

    def test_conversation_without_customer_can_still_register(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client, register=False, consents=False)
        result = self.crm.save_sale_request(token, self._payload())
        self.assertFalse(result["qualified"])
        self.assertEqual(len(self.crm.sale_requests()), 1)

    def test_assign_reassign_and_workflow_status(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client)
        sale = self.crm.save_sale_request(token, self._payload())
        sale_id = sale["id"]
        assigned = self.crm.assign_sale(sale_id, owner_id=7, advisor_tenant_id=11)
        self.assertEqual(assigned["status"], "assigned")
        with self.assertRaises(CRMError) as ctx:
            self.crm.assign_sale(sale_id, owner_id=7, advisor_tenant_id=12)
        self.assertEqual(ctx.exception.detail["code"], "sale_not_assignable")
        moved = self.crm.reassign_sale(sale_id, owner_id=7, advisor_tenant_id=12)
        self.assertTrue(moved["reassigned"])
        self.assertEqual(moved["advisor_tenant_id"], 12)
        with self.assertRaises(CRMError) as ctx:
            self.crm.update_sale_status(sale_id, 7, "not_a_status")
        self.assertEqual(ctx.exception.detail["code"], "invalid_sale_status")
        updated = self.crm.update_sale_status(sale_id, 7, "contacted")
        self.assertEqual(updated["workflow_status"], "contacted")
        item = self.crm.sale_requests(include_assignment=True)[0]
        self.assertEqual(item["status"], "assigned")
        self.assertEqual(item["advisor_tenant_id"], 12)
        self.assertEqual(item["workflow_status"], "contacted")
        self.assertEqual(item["assigned_by"], 7)
        self.assertIn("assigned_at", item)
        with self.store.connect() as db:
            db.row_factory = sqlite3.Row
            actions = [r[0] for r in db.execute(
                "SELECT action FROM chat_activities WHERE customer_id IS NOT NULL ORDER BY id").fetchall()]
        self.assertEqual(actions[-3:], ["sale_assigned", "sale_reassigned", "sale_status_changed"])

    def test_unqualified_sale_is_not_assignable(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client, consents=False)
        sale = self.crm.save_sale_request(token, self._payload())
        with self.assertRaises(CRMError) as ctx:
            self.crm.assign_sale(sale["id"], owner_id=7, advisor_tenant_id=11)
        self.assertEqual(ctx.exception.detail["code"], "sale_not_assignable")
        with self.assertRaises(CRMError) as ctx:
            self.crm.assign_sale("0" * 32, owner_id=7, advisor_tenant_id=11)
        self.assertEqual(ctx.exception.detail["code"], "sale_not_found")

    def test_invalid_payload_rejected(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client)
        with self.assertRaises(CRMError) as ctx:
            self.crm.save_sale_request(token, {"sell_property_type": "BAD TYPE!"})
        self.assertEqual(ctx.exception.detail["code"], "invalid_requirements")

    def test_failed_delivery_retries_with_backoff_then_exhausts(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client)
        sale = self.crm.save_sale_request(token, self._payload())
        now = time.time()
        for attempt in range(1, 6):
            claim = self.crm.claim_sale_report(now=now, reporter_route="ai_chat")
            self.assertIsNotNone(claim, f"attempt {attempt}")
            self.crm.finish_sale_report(sale["id"], claim[1], False, error="delivery_failed", now=now)
            with self.store.connect() as db:
                db.row_factory = sqlite3.Row
                row = db.execute("SELECT status, attempts, next_attempt_at FROM chat_central_sale_outbox WHERE sale_id=?",
                                 (sale["id"],)).fetchone()
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["attempts"], attempt)
            self.assertGreater(row["next_attempt_at"], now)
            now = row["next_attempt_at"] + 1
        self.assertIsNone(self.crm.claim_sale_report(now=now, reporter_route="ai_chat"))
        item = self.crm.sale_requests()[0]
        self.assertTrue(item["report_retry_exhausted"])
        self.assertEqual(item["report_last_error"], "delivery_failed")

    def test_central_route_is_not_claimed_by_ai_chat_worker(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._token(client)
        self.crm.save_sale_request(token, self._payload(), reporter_route="central")
        self.assertIsNone(self.crm.claim_sale_report(reporter_route="ai_chat"))
        claim = self.crm.claim_sale_report(reporter_route="central")
        self.assertIsNotNone(claim)


if __name__ == "__main__":
    unittest.main(verbosity=2)
