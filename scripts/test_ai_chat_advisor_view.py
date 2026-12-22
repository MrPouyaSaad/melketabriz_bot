# -*- coding: utf-8 -*-
"""Advisor panel view tests (isolated SQLite only).

Covers the two advisor-facing regressions:
1. Sale files are scoped to the advisor who owns the assignment, even when
   several advisors share one ARM tenant.
2. Advisor payloads carry Persian, human-readable fields instead of raw ids,
   property codes and database keys.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_advisor_view import AdvisorView, requirements_text
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app
from core.central_customer import CentralCRM

WS = "org:melketabriz"


class AdvisorViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.chat_path = Path(cls.tmp.name) / "chat.sqlite3"
        store = ChatStore(cls.chat_path)
        migrate(store.path, target=len(MIGRATIONS))
        cls.contact_key = Fernet.generate_key().decode()
        patches = [
            patch.object(chat_routes, "store", return_value=store),
            patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", cls.contact_key),
            patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
            patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                    "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
        ]
        for item in patches:
            item.start()
        cls._patches = patches
        crm = CentralCRM(store)
        now = time.time()

        def new_customer(name, mobile):
            client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
            client.get("/ai-chat/session")
            token = client.cookies.get("advisor24_org_chat_session")
            assert client.post("/ai-chat/contact", json={"name": name, "mobile": mobile}).status_code == 200
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                assert client.post("/ai-chat/organization/consent", json={
                    "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
            client.close()
            return token

        token_a = new_customer("مشتری نمونه", "09121234567")
        crm.save_needs(token_a, {"transaction": "buy", "budget_max": 5_000_000_000,
                                 "property_type": "apartment"},
                       {"flow_answers": {"motivation": "خرید مسکن"}, "contact_method": "chat"})
        cls.sale_a = crm.save_sale_request(token_a, {
            "sell_property_type": "apartment", "sell_property_label": "آپارتمان مسکونی",
            "sell_area_names": ["رشدیه"], "sell_price_min": 4_500_000_000,
            "sell_price_max": 4_500_000_000, "sell_specs": "۱۲۵ متر، دو خواب، ساخت ۱۳۹۸، پارکینگ",
            "sell_timing": "هرچه زودتر", "source_path": "sell"})
        crm.assign_sale(cls.sale_a["id"], 7, 11)

        token_b = new_customer("مشتری دوم", "09121112233")
        crm.save_needs(token_b, {"transaction": "buy", "budget_max": 12_000_000_000,
                                 "property_type": "house"},
                       {"flow_answers": {"motivation": "خرید ویلا"}, "contact_method": "chat"})
        cls.sale_b = crm.save_sale_request(token_b, {
            "sell_property_type": "villa_garden", "sell_property_label": "ویلای دوبلکس ائل‌گلی",
            "sell_area_names": ["ائل گلی"], "sell_price_min": 9_000_000_000,
            "sell_price_max": 9_000_000_000, "sell_specs": "۲۶۰ متر، چهار خواب",
            "sell_timing": "تا سه ماه آینده", "source_path": "sell"})
        # Same ARM tenant (11) for both advisors: only the owner id differs.
        crm.assign_sale(cls.sale_b["id"], 8, 11)

        db = sqlite3.connect(cls.chat_path)
        cls.conv_a, cls.cust_a = db.execute(
            "SELECT c.id, c.customer_id FROM chat_conversations c "
            "JOIN chat_central_sale_requests s ON s.conversation_id=c.id WHERE s.id=?",
            (cls.sale_a["id"],)).fetchone()
        cls.conv_b, cls.cust_b = db.execute(
            "SELECT c.id, c.customer_id FROM chat_conversations c "
            "JOIN chat_central_sale_requests s ON s.conversation_id=c.id WHERE s.id=?",
            (cls.sale_b["id"],)).fetchone()
        cls.property_code = "123456789"
        db.execute("INSERT INTO chat_property_cards(workspace,conversation_id,property_code,card_json,sent_at) "
                   "VALUES(?,?,?,?,?)",
                   (WS, cls.conv_a, cls.property_code,
                    '{"code":"123456789","title":"آپارتمان ۱۲۵ متری رشدیه","area_name":"رشدیه",'
                    '"price":4500000000,"images":[],"rooms":2,"space":125}', now))
        cls.visit_a = "v" + secrets.token_hex(15)
        db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,"
                   "status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (cls.visit_a, WS, cls.conv_a, cls.cust_a, cls.property_code, "assigned", 11, now))
        db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,status,attempts,"
                   "next_attempt_at,updated_at,reporter_route) VALUES(?,?,?,?,?,?,?)",
                   (cls.visit_a, '{"purchase_timing":"تا یک ماه آینده"}', "sent", 1, 0, now, "central"))
        db.execute("INSERT INTO chat_central_assignments(visit_id,owner_id,advisor_tenant_id,created_at) "
                   "VALUES(?,?,?,?)", (cls.visit_a, 7, 11, now))
        # Another visit of the SAME customer (so it is inside advisor A's
        # assigned customer scope) but assigned to a different advisor owner.
        cls.visit_other = "v" + secrets.token_hex(15)
        db.execute("INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,"
                   "status,advisor_tenant_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (cls.visit_other, WS, cls.conv_a, cls.cust_a, "987654321", "assigned", 11, now))
        db.execute("INSERT INTO chat_central_assignments(visit_id,owner_id,advisor_tenant_id,created_at) "
                   "VALUES(?,?,?,?)", (cls.visit_other, 8, 11, now))
        db.commit()
        db.close()

        cls.engine = create_engine("sqlite:///" + str(Path(cls.tmp.name) / "auth.sqlite3"))
        cls.env = {"BOT_ENVIRONMENT": "test", "AI_CHAT_CONTACT_ENCRYPTION_KEY": cls.contact_key,
                   "AI_CHAT_DB_PATH": str(cls.chat_path),
                   "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode()}
        cls.data = CRMData(cls.engine, env=cls.env)
        cls.data.link_owner("advisor", "subj-a", 7, int(now), arm_tenant_id=11)
        cls.data.link_owner("advisor", "subj-b", 8, int(now), arm_tenant_id=11)
        cls.data.assign_customer(cls.cust_a, "subj-a", "advisorA", "manager", int(now))
        cls.data.assign_customer(cls.cust_b, "subj-b", "advisorB", "manager", int(now))
        from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
        cls.work = AdvisorWorkRepository(cls.engine)
        cls.note = cls.work.create_note("subj-a", {
            "kind": "call_result", "customer_ref": cls.cust_a,
            "body": "تماس گرفته شد؛ مشتری هماهنگ است.",
            "next_followup_at": int(now) + 86400}, int(now))

    @classmethod
    def tearDownClass(cls):
        for item in reversed(cls._patches):
            item.stop()
        cls.engine.dispose()
        try:
            cls.tmp.cleanup()
        except PermissionError:
            pass

    def view(self):
        return AdvisorView(CRMData(self.engine, env=self.env))

    # -- sale scoping --------------------------------------------------
    def test_sales_are_scoped_by_assignment_owner_not_shared_tenant(self):
        a = self.data.sale_requests("subj-a")
        b = self.data.sale_requests("subj-b")
        self.assertEqual([i["sale_id"] for i in a["items"]], [self.sale_a["id"]])
        self.assertEqual([i["sale_id"] for i in b["items"]], [self.sale_b["id"]])
        self.assertEqual(a["items"][0]["assigned_owner_id"], 7)
        self.assertEqual(b["items"][0]["assigned_owner_id"], 8)

    def test_advisor_sales_view_is_readable_and_scoped(self):
        items = self.view().sales("subj-a")["items"]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["sale_id"], self.sale_a["id"])
        self.assertEqual(item["stage_fa"], "ثبت اولیه")
        self.assertEqual(item["stage_group"], "active")
        self.assertEqual(item["kind_fa"], "فروش")
        self.assertEqual(item["property_label"], "آپارتمان مسکونی")
        self.assertEqual(item["area_text"], "رشدیه")
        self.assertTrue(item["price_text"])
        self.assertIn("۱۲۵ متر", item["specs_list"])
        self.assertEqual(item["customer"]["display_name"], "مشتری نمونه")
        self.assertNotIn(self.cust_a, item["customer"]["display_name"])
        self.assertNotIn(self.sale_a["id"], str(item["property_label"]))

    # -- visits --------------------------------------------------------
    def test_visits_view_hides_other_advisors_visits_and_raw_codes(self):
        items = self.view().visits("subj-a")["items"]
        ids = [v["visit_id"] for v in items]
        self.assertIn(self.visit_a, ids)
        self.assertNotIn(self.visit_other, ids)
        v = next(x for x in items if x["visit_id"] == self.visit_a)
        self.assertEqual(v["customer_label"], "مشتری نمونه")
        self.assertEqual(v["property_title"], "آپارتمان ۱۲۵ متری رشدیه")
        self.assertEqual(v["property_area"], "رشدیه")
        self.assertIn("میلیارد", v["property_price_text"])
        self.assertEqual(v["purchase_timing"], "تا یک ماه آینده")
        self.assertTrue(v["can_record_result"])
        self.assertEqual(v["status_fa"], "تخصیص‌یافته")

    # -- customers / demands / dashboard -------------------------------
    def test_customers_view_has_friendly_name_and_readable_demand(self):
        items = self.view().customers("subj-a")["items"]
        self.assertEqual(len(items), 1)
        c = items[0]
        self.assertEqual(c["display_name"], "مشتری نمونه")
        self.assertTrue(c["phone"])
        self.assertIn("خرید آپارتمان", c["demand_summary"])
        self.assertIn("بودجه", c["demand_summary"])
        self.assertNotIn("budget_max", c["demand_summary"])
        self.assertEqual(c["latest_visit"]["property"]["title"], "آپارتمان ۱۲۵ متری رشدیه")
        # Search by name and by phone digits both work.
        self.assertEqual(len(self.view().customers("subj-a", q="نمونه")["items"]), 1)
        self.assertEqual(len(self.view().customers("subj-a", q="0912")["items"]), 1)
        self.assertEqual(len(self.view().customers("subj-a", q="ناموجود")["items"]), 0)

    def test_dashboard_puts_assignments_first_with_friendly_labels(self):
        d = self.view().dashboard("subj-a")
        self.assertTrue(d["ok"])
        self.assertEqual(d["stats"]["sales_total"], 1)
        self.assertEqual(d["stats"]["sales_active"], 1)
        self.assertEqual(len(d["sales"]), 1)
        self.assertEqual([v["visit_id"] for v in d["visits"]], [self.visit_a])
        self.assertTrue(d["visits"][0]["can_record_result"])
        self.assertTrue(d["upcoming"])
        self.assertEqual(d["upcoming"][0]["customer_label"], "مشتری نمونه")
        self.assertNotIn("[call]", d["upcoming"][0]["body"])
        self.assertGreaterEqual(d["unread_notifications"], 0)

    def test_report_breakdown_is_persian(self):
        r = self.view().report("subj-a")
        self.assertEqual(r["sales_total"], 1)
        self.assertEqual(r["sales_active"], 1)
        self.assertTrue(r["visit_breakdown"])
        labels = {b["key"]: b["label"] for b in r["visit_breakdown"]}
        self.assertEqual(labels.get("assigned"), "در انتظار بازدید")

    def test_notes_are_cleaned_and_customer_ref_is_friendly(self):
        items = self.view().notes("subj-a")["items"]
        self.assertTrue(items)
        n = next(x for x in items if x["id"] == self.note["id"])
        self.assertEqual(n["kind_fa"], "نتیجه تماس")
        self.assertEqual(n["customer_label"], "مشتری نمونه")
        self.assertEqual(n["body"], "تماس گرفته شد؛ مشتری هماهنگ است.")

    def test_requirements_text_is_persian_sentence(self):
        text = requirements_text({"transaction": "buy", "property_type": "apartment",
                                  "budget_max": 5e9, "area_min": 80, "area_max": 120,
                                  "rooms_min": 2, "parking": True,
                                  "area_names": ["رشدیه"]}, {})
        for part in ("خرید آپارتمان", "در رشدیه", "بودجه", "متراژ", "اتاق", "پارکینگ"):
            self.assertIn(part, text)
        self.assertNotIn("budget", text)
        self.assertNotIn("=", text)


class SharedArmIdentityTests(unittest.TestCase):
    """Several advisors of one office share the same ARM owner/tenant id.

    Production data looks like this: five advisors all linked to owner 2 /
    tenant 2.  Sale visibility must follow the CRM assignment (history, then
    customer assignment) and never the shared ARM ids.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.chat_path = Path(cls.tmp.name) / "chat.sqlite3"
        store = ChatStore(cls.chat_path)
        migrate(store.path, target=len(MIGRATIONS))
        cls.contact_key = Fernet.generate_key().decode()
        patches = [
            patch.object(chat_routes, "store", return_value=store),
            patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", cls.contact_key),
            patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
            patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                    "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
        ]
        for item in patches:
            item.start()
        cls._patches = patches
        crm = CentralCRM(store)
        now = int(time.time())

        def new_customer(name, mobile):
            client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
            client.get("/ai-chat/session")
            token = client.cookies.get("advisor24_org_chat_session")
            assert client.post("/ai-chat/contact", json={"name": name, "mobile": mobile}).status_code == 200
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                assert client.post("/ai-chat/organization/consent", json={
                    "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
            client.close()
            return token

        def new_sale(name, mobile, label):
            token = new_customer(name, mobile)
            crm.save_needs(token, {"transaction": "buy", "budget_max": 5_000_000_000,
                                   "property_type": "apartment"},
                           {"flow_answers": {"motivation": "خرید مسکن"}, "contact_method": "chat"})
            sale = crm.save_sale_request(token, {
                "sell_property_type": "apartment", "sell_property_label": label,
                "sell_area_names": ["رشدیه"], "sell_price_min": 4_500_000_000,
                "sell_price_max": 4_500_000_000, "sell_specs": "۱۲۵ متر",
                "sell_timing": "هرچه زودتر", "source_path": "sell"})
            # Every advisor shares the same ARM owner (2) and tenant (2).
            crm.assign_sale(sale["id"], 2, 2)
            db = sqlite3.connect(cls.chat_path)
            cust = db.execute("SELECT customer_id FROM chat_central_sale_requests WHERE id=?",
                              (sale["id"],)).fetchone()[0]
            db.close()
            return sale["id"], cust

        cls.sale_1, cls.cust_1 = new_sale("مشتری یک", "09120000001", "آپارتمان یک")
        cls.sale_2, cls.cust_2 = new_sale("مشتری دو", "09120000002", "آپارتمان دو")
        cls.sale_3, cls.cust_3 = new_sale("مشتری سه", "09120000003", "آپارتمان سه")
        cls.sale_legacy, cls.cust_legacy = new_sale("مشتری چهار", "09120000004", "آپارتمان چهار")

        cls.engine = create_engine("sqlite:///" + str(Path(cls.tmp.name) / "auth.sqlite3"))
        cls.env = {"BOT_ENVIRONMENT": "test", "AI_CHAT_CONTACT_ENCRYPTION_KEY": cls.contact_key,
                   "AI_CHAT_DB_PATH": str(cls.chat_path),
                   "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode()}
        cls.data = CRMData(cls.engine, env=cls.env)
        for i in (1, 2, 3):
            cls.data.link_owner("advisor", f"subj-{i}", 2, now, arm_tenant_id=2)
        # sale_1: explicit history to subj-1.
        cls.data.record_assignment("sale", cls.sale_1, "subj-1", "adv1", "manager", "assign", now)
        # sale_2: assigned to subj-1, then reassigned to subj-2 (latest wins).
        cls.data.record_assignment("sale", cls.sale_2, "subj-1", "adv1", "manager", "assign", now - 10)
        cls.data.record_assignment("sale", cls.sale_2, "subj-2", "adv2", "manager", "reassign", now)
        # sale_3: no sale history; falls back to the customer's CRM assignment.
        cls.data.assign_customer(cls.cust_3, "subj-3", "adv3", "manager", now)
        # sale_legacy: no history and no customer assignment, shared ARM ids
        # cannot attribute it -> must stay hidden from every advisor.
        cls.data.assign_customer(cls.cust_1, "subj-1", "adv1", "manager", now)
        cls.data.assign_customer(cls.cust_2, "subj-2", "adv2", "manager", now)

    @classmethod
    def tearDownClass(cls):
        for item in reversed(cls._patches):
            item.stop()
        cls.engine.dispose()
        try:
            cls.tmp.cleanup()
        except PermissionError:
            pass

    def ids(self, subject):
        return [i["sale_id"] for i in self.data.sale_requests(subject)["items"]]

    def test_each_advisor_sees_only_their_own_sale(self):
        self.assertEqual(self.ids("subj-1"), [self.sale_1])
        self.assertEqual(self.ids("subj-2"), [self.sale_2])
        self.assertEqual(self.ids("subj-3"), [self.sale_3])

    def test_unattributable_legacy_sale_is_hidden_from_every_advisor(self):
        for subject in ("subj-1", "subj-2", "subj-3"):
            self.assertNotIn(self.sale_legacy, self.ids(subject))
        # Manager (no subject) still sees every sale.
        self.assertEqual(len(self.data.sale_requests()["items"]), 4)

    def test_advisor_view_sales_follow_the_same_scope(self):
        view = AdvisorView(CRMData(self.engine, env=self.env))
        items = view.sales("subj-2")["items"]
        self.assertEqual([i["sale_id"] for i in items], [self.sale_2])
        self.assertEqual(items[0]["customer"]["display_name"], "مشتری دو")


if __name__ == "__main__":
    unittest.main()
