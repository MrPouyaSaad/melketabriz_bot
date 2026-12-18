"""Unified mission checks (T01-T15 style) for AI Chat + CRM recovery.

Runs fully isolated on a temporary SQLite database and temporary SQLite
engine. No production database, network or live AI calls are used.
"""
from __future__ import annotations

import json
import re
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from ai_chat.core.ai_chat_flow import MAIN_MENU_BUTTONS, new_state, transition
from ai_chat.core.ai_chat_crm import ChatCRM
from core.central_customer import CentralCRM, NOTICE
from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core import ai_chat_story_access as story


ROOT = Path(__file__).resolve().parents[1]


class UnifiedBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "chat.sqlite3"
        self.store = ChatStore(self.path)
        migrate(self.path, target=len(MIGRATIONS))
        self.crm = ChatCRM(self.store)
        self.central = CentralCRM(self.store)
        self.key = Fernet.generate_key()
        self.index = b"test-index-key-" * 4

    def tearDown(self):
        try:
            self.tmp.cleanup()
        except PermissionError:
            pass

    def _customer_and_conversation(self, token):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT id, customer_id FROM chat_conversations WHERE session_id=?",
                (self.store.digest(token),),
            ).fetchone()
            return row[1], row[0]

    def _add_visit(self, token, code="400400", status="pending_assignment"):
        customer_id, conv_id = self._customer_and_conversation(token)
        now = time.time()
        vid = "visit-" + secrets.token_hex(6)
        with self.store.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO chat_central_cases(conversation_id,requirements,preferences,updated_at) VALUES (?,?,?,?)",
                (conv_id, "{}", "{}", now),
            )
            db.execute(
                "INSERT OR IGNORE INTO chat_central_suggestions(conversation_id,property_code,needs_updated_at,created_at) "
                "VALUES (?,?,?,?)", (conv_id, code, now, now),
            )
            db.execute(
                "INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,advisor_tenant_id,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (vid, CENTRAL_WORKSPACE, conv_id, customer_id, code, status, None, now),
            )
            db.execute(
                "INSERT INTO chat_central_visit_groups(visit_id,workspace,conversation_id,customer_id,selection_key,status,created_at,completed_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (vid, CENTRAL_WORKSPACE, conv_id, customer_id, "k:" + code, status, now, None),
            )
            db.execute(
                "INSERT INTO chat_central_visit_items(visit_id,conversation_id,property_code,summary_json,selected_at) "
                "VALUES (?,?,?,?,?)",
                (vid, conv_id, code, json.dumps({"code": code, "title": "ملک"}, ensure_ascii=False), now),
            )
        return vid

    # T01: exactly four home options, rent hidden
    def test_t01_home_menu_has_four_options(self):
        labels = list(MAIN_MENU_BUTTONS)
        self.assertEqual(len(labels), 4)
        self.assertIn("خرید", labels[0])
        self.assertIn("فروش", labels[1])
        self.assertIn("خرید و فروش همزمان", labels)
        self.assertIn("جست‌وجو با کد آگهی", labels)
        joined = " ".join(labels)
        self.assertNotIn("اجاره", joined)
        self.assertNotIn("رهن", joined)

    # T02: code lookup prompt and Persian/Arabic/English digits
    def test_t02_code_lookup_prompt_and_digits(self):
        state = new_state("central-test")
        state["current_step"] = "route"
        state["chat_step"] = "route"
        nxt, res = transition(state, "جست‌وجو با کد آگهی", input_id="i1")
        self.assertEqual(nxt["current_step"], "code_lookup")
        self.assertIn("کد آگهی موردنظرت رو وارد کن", res["text"])
        self.assertIn("مشاهده آگهی", res["buttons"])
        self.assertIn("بازگشت", res["buttons"])
        _, found_fa = transition(nxt, "۱۲۳۴۵۶", input_id="i2")
        self.assertEqual(found_fa.get("code"), "123456")
        self.assertTrue(found_fa.get("code_lookup"))
        _, found_ar = transition(nxt, "٠٩٨٧٦٥", input_id="i3")
        self.assertEqual(found_ar.get("code"), "098765")
        _, bad = transition(nxt, "۱۲", input_id="i4")
        self.assertFalse(bad.get("code_lookup"))
        self.assertIn("عدد", bad.get("text", ""))

    # T03: registration by exact normalized name+mobile is stable across sessions
    def test_t03_public_registration_stable_customer(self):
        tok1 = self.store.create(CENTRAL_WORKSPACE, "visitor-a")
        tok2 = self.store.create(CENTRAL_WORKSPACE, "visitor-b")
        r1 = self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "علی  رضایی", "0912 111 2233",
            encryption_key=self.key, index_key=self.index,
        )
        r2 = self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok2, " علی رضایی ", "۰۹۱۲۱۱۱۲۲۳۳",
            encryption_key=self.key, index_key=self.index,
        )
        c1, _ = self._customer_and_conversation(tok1)
        c2, _ = self._customer_and_conversation(tok2)
        self.assertEqual(c1, c2)
        self.assertEqual(r2.get("identity_state"), "asserted")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_customers").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_customer_intake").fetchone()[0], 1)
            convs = db.execute(
                "SELECT customer_id FROM chat_conversations WHERE workspace=?",
                (CENTRAL_WORKSPACE,),
            ).fetchall()
            self.assertEqual(len(convs), 2)
            self.assertTrue(all(c[0] == c1 for c in convs))

    # T04: same mobile + different name must not merge or hijack the customer
    def test_t04_conflicting_contact_is_not_merged(self):
        tok1 = self.store.create(CENTRAL_WORKSPACE, "v1")
        tok2 = self.store.create(CENTRAL_WORKSPACE, "v2")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "مریم احمدی", "09120001111",
            encryption_key=self.key, index_key=self.index,
        )
        r2 = self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok2, "نام کاملاً متفاوت", "09120001111",
            encryption_key=self.key, index_key=self.index,
        )
        c1, _ = self._customer_and_conversation(tok1)
        c2, _ = self._customer_and_conversation(tok2)
        self.assertNotEqual(c1, c2)
        self.assertTrue(r2.get("conflict"))

    # T05: likes restore across conversations and devices of the same customer
    def test_t05_likes_scope_across_devices(self):
        tok1 = self.store.create(CENTRAL_WORKSPACE, "v1")
        r1 = self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "حسن کریمی", "09123334455",
            encryption_key=self.key, index_key=self.index,
        )
        self.store.record_property_cards(tok1, CENTRAL_WORKSPACE, [{"code": "1001", "title": "ملک"}])
        self.store.set_property_like(tok1, CENTRAL_WORKSPACE, "1001", True)
        tok2 = self.store.create(CENTRAL_WORKSPACE, "v2")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok2, "حسن کریمی", "09123334455",
            encryption_key=self.key, index_key=self.index,
        )
        self.assertIn("1001", self.store.liked_property_codes(tok2, CENTRAL_WORKSPACE))
        cards = self.store.property_cards_by_codes(tok2, CENTRAL_WORKSPACE, ["1001"])
        self.assertIn("1001", cards)

    # T06: activity restoration endpoint/function returns customer history
    def test_t06_customer_activity_restores_history(self):
        tok1 = self.store.create(CENTRAL_WORKSPACE, "v1")
        r1 = self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "زهرا نوری", "09125556677",
            encryption_key=self.key, index_key=self.index,
        )
        self.store.record_property_cards(tok1, CENTRAL_WORKSPACE, [{"code": "2002", "title": "آپارتمان"}])
        self.store.set_property_like(tok1, CENTRAL_WORKSPACE, "2002", True)
        tok2 = self.store.create(CENTRAL_WORKSPACE, "v2")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok2, "زهرا نوری", "09125556677",
            encryption_key=self.key, index_key=self.index,
        )
        cid, _ = self._customer_and_conversation(tok1)
        data = self.central.customer_activity(tok2)
        self.assertEqual(data["customer_id"], cid)
        self.assertEqual(len(data["conversations"]), 2)
        self.assertIn("2002", [x["code"] for x in data["viewed"]])
        self.assertIn("2002", [x["code"] for x in data["liked"]])
        self.assertIn("activities", data)

    # T07: latest visit request restores across devices
    def test_t07_visit_request_restore_across_devices(self):
        tok1 = self.store.create(CENTRAL_WORKSPACE, "v1")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "رضا محمدی", "09127778899",
            encryption_key=self.key, index_key=self.index,
        )
        self._add_visit(tok1, "300300")
        tok2 = self.store.create(CENTRAL_WORKSPACE, "v2")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok2, "رضا محمدی", "09127778899",
            encryption_key=self.key, index_key=self.index,
        )
        latest = self.central.latest_visit_request(tok2)
        self.assertIsNotNone(latest)
        self.assertEqual(latest["items"], 1)

    # T08: public campaign list filters deleted/inactive/draft/zero count
    def test_t08_campaign_public_list_filters(self):
        src = (ROOT / "ai_chat" / "core" / "ai_chat_crm_campaigns.py").read_text(encoding="utf-8-sig")
        self.assertIn("campaigns.c.deleted_at.is_(None)", src)
        self.assertIn("campaigns.c.is_active.is_(True)", src)
        self.assertIn('if status in ("draft", "inactive"):', src)
        self.assertIn("if count <= 0:", src)
        self.assertIn('"status_label":', src)
        js = (ROOT / "ai_chat/web/static/js/ai-chat.js").read_text(encoding="utf-8")
        self.assertIn("renderCampaignsPanel", js)
        self.assertNotIn("el('button', 'btn', 'مشاهده آگهی‌ها')", js)
        self.assertIn("'مشاهده آگهی‌ها', 'tab-card-action'", js)
        self.assertIn("tab-card-title", js)

    # T09/T10: story allowlist CRUD, enable/disable/delete, bale link, OTP gate
    def test_t09_story_access_crud_and_schema_cache(self):
        eng = create_engine("sqlite:///" + str(Path(self.tmp.name) / "story.sqlite3"))
        t0 = time.perf_counter()
        story.ensure_schema(eng)
        story.ensure_schema(eng)
        story.ensure_schema(eng)
        self.assertLess(time.perf_counter() - t0, 2.0)
        row = story.allowlist_add(eng, "۰۹۱۲۹۹۹۸۸۷۷", "admin", int(time.time()), full_name="تست", notes="")
        self.assertEqual(row["phone"], "09129998877")
        self.assertEqual(row["enabled"], True)
        with self.assertRaises(ValueError):
            story.allowlist_add(eng, "09129998877", "admin", int(time.time()))
        upd = story.allowlist_update(eng, "09129998877", enabled=False, now=int(time.time()))
        self.assertEqual(upd["enabled"], False)
        upd2 = story.allowlist_update(eng, "09129998877", enabled=True, full_name="نام جدید", now=int(time.time()))
        self.assertEqual(upd2["enabled"], True)
        self.assertEqual(upd2["full_name"], "نام جدید")
        raw, url = story.create_bale_link(eng, "09129998877", int(time.time()), 3600, "bot")
        self.assertTrue(raw and url)
        self.assertTrue(story.allowlist_delete(eng, "09129998877"))
        self.assertIsNone(story.allowlist_get(eng, "09129998877"))
        eng.dispose()

    def test_t10_story_otp_flow(self):
        eng = create_engine("sqlite:///" + str(Path(self.tmp.name) / "story2.sqlite3"))
        try:
            story.ensure_schema(eng)
            story.allowlist_add(eng, "09121110000", "admin", int(time.time()))
            code = story.otp_create(eng, "09121110000", "bale-1", "1.2.3.4", int(time.time()))
            self.assertTrue(re.fullmatch(r"\d{4,8}", code or ""))
            token = story.otp_verify(eng, "09121110000", code, "1.2.3.4", int(time.time()))
            self.assertTrue(token)
            sess = story.session_validate(eng, token, int(time.time()))
            self.assertEqual(sess["phone"], "09121110000")
            story.revoke_sessions_for_phone(eng, "09121110000", int(time.time()))
            self.assertIsNone(story.session_validate(eng, token, int(time.time())))
        finally:
            eng.dispose()

    # T11: CRM visit stats in overview
    def test_t11_overview_visit_stats(self):
        eng = create_engine("sqlite:///" + str(Path(self.tmp.name) / "crm.sqlite3"))
        data = CRMData(eng, env={}, chat_path=str(self.path))
        tok1 = self.store.create(CENTRAL_WORKSPACE, "v1")
        self.central.register_chat_contact(
            CENTRAL_WORKSPACE, tok1, "سارا اکبری", "09124445566",
            encryption_key=self.key, index_key=self.index,
        )
        self.central.consent(CENTRAL_WORKSPACE, tok1, "advisor_share", "melketabriz-visit-v1", grant=True)
        self._add_visit(tok1, "400400")
        ov = data.overview()
        self.assertEqual(ov["visits_total"], 1)
        self.assertEqual(ov["visits_new"], 1)
        self.assertEqual(ov["visits_completed"], 0)
        self.assertEqual(ov["visit_conversion_rate"], 0)
        for key in ("visits_pending", "visits_scheduled", "visits_cancelled",
                    "visits_no_result", "visit_results_recorded", "visits_daily"):
            self.assertIn(key, ov)
        eng.dispose()

    # T12/T13/T14/T15: UI/static contracts for code lookup, share icon, Persian panels
    def test_static_ui_contracts(self):
        js = (ROOT / "ai_chat/web/static/js/ai-chat.js").read_text(encoding="utf-8-sig")
        css = (ROOT / "ai_chat/web/static/css/ai-chat.css").read_text(encoding="utf-8-sig")
        html = (ROOT / "ai_chat/web/templates/ai_chat.html").read_text(encoding="utf-8-sig")
        self.assertIn("کد آگهی موردنظرت رو وارد کن", js)
        self.assertIn("'جست‌وجو', 'code-lookup-submit'", js)
        self.assertIn("normalizeLookupCode", js)
        self.assertIn("appendCodeLookupForm", js)
        self.assertIn("isCodeLookupPrompt", js)
        self.assertIn("code-lookup-input", css)
        self.assertIn("amadi-v2-66" if False else "ahmadi-v2-66", html)
        self.assertNotIn("ahmadi-v2-65", html)
        self.assertIn("api('activity')", js)
        self.assertIn("history-new-chat-card", css)
        self.assertIn("flex-direction: row", css)
        # manager/advisor/superadmin Persian dashboard additions
        mgr = (ROOT / "ai_chat/panels/manager/panel.js").read_text(encoding="utf-8-sig")
        adv = (ROOT / "ai_chat/panels/advisor/panel.js").read_text(encoding="utf-8-sig")
        sa = (ROOT / "ai_chat/panels/superadmin/panel.js").read_text(encoding="utf-8-sig")
        self.assertIn("visits_completed", mgr)
        self.assertIn("بازدید انجام‌شده", mgr)
        self.assertIn("visits_completed", adv)
        self.assertIn("نرخ تبدیل بازدید", adv)
        self.assertIn("contact_type", (ROOT / "ai_chat/web/ai_chat_crm_auth_app.py").read_text(encoding="utf-8-sig"))
        self.assertIn("دیده‌شده", sa)
        self.assertIn("پسندیده", sa)
        self.assertIn("اظهارشده", sa)
        self.assertNotIn("esc(u.mobile_verified?'b-s':'b-f')", sa)


class UnifiedHttpScenario(unittest.TestCase):
    """End-to-end HTTP scenario on the isolated store (T15 flow)."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        path = Path(self.temporary.name) / "chat.sqlite3"
        self.store = ChatStore(path)
        migrate(path, target=len(MIGRATIONS))
        self.owner = patch.object(app.state, "ai_chat_public_owner", lambda row: True, create=True)
        self.owner.start()
        self.patches = [
            patch.object(routes, "store", return_value=self.store),
            patch.object(routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()),
            patch.object(routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            patch.dict("os.environ", {
                "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0",
            }),
        ]
        for item in self.patches:
            item.start()
        self.client = TestClient(app, headers={"X-AI-Chat": "1"})

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        self.owner.stop()
        try:
            self.temporary.cleanup()
        except PermissionError:
            pass

    def _register(self, client, name, mobile):
        resp = client.post("/ai-chat/contact", json={"name": name, "mobile": mobile})
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp

    def test_end_to_end_history_and_activity_api(self):
        self.client.get("/ai-chat/session")
        self._register(self.client, "کاربر سناریو", "09121230000")
        sess = self.client.get("/ai-chat/session").json()
        self.assertFalse(sess["contact_required"])
        token = self.client.cookies.get("advisor24_org_chat_session")
        self.store.record_property_cards(token, CENTRAL_WORKSPACE, [{"code": "5551", "title": "آپارتمان"}])
        like = self.client.post("/ai-chat/cards/5551/like", json={"liked": True})
        self.assertEqual(like.status_code, 200, like.text)
        self.assertIn("5551", self.store.liked_property_codes(token, CENTRAL_WORKSPACE))
        with TestClient(app, headers={"X-AI-Chat": "1"}) as second:
            second.get("/ai-chat/session")
            self._register(second, "کاربر سناریو", "۰۹۱۲۱۲۳۰۰۰۰")
            session = second.get("/ai-chat/session").json()
            self.assertFalse(session["contact_required"])
            act = second.get("/ai-chat/activity")
            self.assertEqual(act.status_code, 200, act.text)
            body = act.json()
            self.assertTrue(body.get("registered"))
            self.assertGreaterEqual(len(body.get("conversations", [])), 1)
            self.assertIn("5551", [x["code"] for x in body.get("liked", [])])
            self.assertIsInstance(body.get("viewed"), list)
            self.assertIsInstance(body.get("visits"), list)
        reg = self.client.post("/ai-chat/contact", json={"name": "کاربر سناریو", "mobile": "09121230000"})
        self.assertEqual(reg.status_code, 200)

    def test_story_otp_rejects_non_allowlisted_phone(self):
        eng = create_engine("sqlite:///" + str(Path(self.temporary.name) / "story_http.sqlite3"))
        try:
            with patch.object(routes, "_story_engine", return_value=eng):
                denied = self.client.post("/api/ai-chat/story/otp/request",
                                          json={"phone": "09120009999"})
                self.assertEqual(denied.status_code, 403, denied.text)
                story.allowlist_add(eng, "09120009999", "admin", int(time.time()))
                pending = self.client.post("/api/ai-chat/story/otp/request",
                                           json={"phone": "09120009999"})
                self.assertEqual(pending.status_code, 200, pending.text)
                self.assertEqual(pending.json().get("status"), "needs_bale_connect")
        finally:
            eng.dispose()

    def test_campaigns_public_endpoint_returns_items_list(self):
        resp = self.client.get("/ai-chat/campaigns")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get("ok"))
        self.assertIsInstance(data.get("items"), list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
