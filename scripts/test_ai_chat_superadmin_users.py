# -*- coding: utf-8 -*-
"""Superadmin AI Chat users directory tests (isolated SQLite only).

Covers:
- Conflicting contact registrations (different names, same mobile) never
  hijack each other's CRM file, never create a phone-less customer, and are
  labelled with a consistent Persian phone state.
- Duplicate / phone-less customer rows are consolidated into one canonical
  user without losing conversations, consents, demands or visits.
- Status vocabulary is consistent across the users list and profile detail.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("ADVISOR24_CENTRAL_CHAT_ENABLED", "1")

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_data import CRMData
from ai_chat.core.ai_chat_crm_superadmin_users import SuperadminUsersView
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes as chat_routes
from ai_chat.web.ai_chat_app import app as chat_app

WS = "org:melketabriz"


class SuperadminUsersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.chat_path = Path(cls.tmp.name) / "chat.sqlite3"
        store = ChatStore(cls.chat_path)
        migrate(store.path, target=len(MIGRATIONS))
        cls.contact_key = Fernet.generate_key().decode()
        cls.patches = [
            patch.object(chat_routes, "store", return_value=store),
            patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", cls.contact_key),
            patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True),
            patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                    "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}),
        ]
        for item in cls.patches:
            item.start()
        cls.store = store

        def contact(name, mobile, *, consent=False):
            client = TestClient(chat_app, headers={"X-AI-Chat": "1"})
            client.get("/ai-chat/session")
            r = client.post("/ai-chat/contact", json={"name": name, "mobile": mobile})
            assert r.status_code == 200, r.json()
            if consent:
                for purpose in ("advisor_share", "phone_contact", "viewing"):
                    assert client.post("/ai-chat/organization/consent", json={
                        "purpose": purpose, "version": "melketabriz-visit-v1", "grant": True}).status_code == 200
            token = client.cookies.get("advisor24_org_chat_session")
            client.close()
            return token

        # Canonical verified customer + a phone-less conflict duplicate of the
        # same name (the legacy defect seen on production).
        contact("حسین احمدی", "09143148717", consent=True)
        db = sqlite3.connect(cls.chat_path)
        dupe = "d" + secrets.token_hex(15)
        conv = "c" + secrets.token_hex(15)
        now = __import__("time").time()
        from cryptography.fernet import Fernet as _F
        f = _F(cls.contact_key.encode())
        db.execute("INSERT INTO chat_customers VALUES (?,?,?)", (dupe, WS, now + 10))
        db.execute("INSERT INTO chat_customer_intake VALUES (?,?,?,?,?,?)",
                   (WS, dupe, conv, f.encrypt("حسین احمدی".encode()).decode(), "AI Chat", now + 10))
        db.commit()
        db.close()
        cls.dupe_id = dupe

        # Same phone asserted under a different name by a fresh session ->
        # 2 distinct customers, both with a visible (conflict) phone.
        cls.conflict_token = contact("نام متفاوت", "09143148717")

        # Genuinely different people sharing a first name but different numbers.
        contact("علی", "09147695951")
        contact("علی", "09364941075")

    @classmethod
    def tearDownClass(cls):
        for item in reversed(cls.patches):
            item.stop()
        cls.tmp.cleanup()

    def setUp(self):
        env = {
            "BOT_ENVIRONMENT": "test",
            "AI_CHAT_CONTACT_ENCRYPTION_KEY": self.contact_key,
            "AI_CHAT_DB_PATH": str(self.chat_path),
        }
        self.data = CRMData(create_engine("sqlite://"), env=env)
        self.view = SuperadminUsersView(self.data)

    def test_conflict_creates_no_phone_less_customer(self):
        db = sqlite3.connect(self.chat_path)
        no_identity = [r[0] for r in db.execute(
            "SELECT customer_id FROM chat_customer_intake WHERE customer_id NOT IN "
            "(SELECT customer_id FROM chat_identities)")]
        db.close()
        # Only the intentionally seeded legacy duplicate has no identity.
        self.assertEqual(no_identity, [self.dupe_id])

    def test_dedupe_and_consistent_labels(self):
        res = self.view.users()
        items = res["items"]
        self.assertTrue(res["ok"])
        # 5 raw customers -> 4 canonical users (2 حسین احمدی rows merged).
        self.assertEqual(res["kpis"]["total"], 4)
        self.assertEqual(res["kpis"]["merged_duplicates"], 1)
        self.assertEqual(res["kpis"]["without_phone"], 0)
        by_name = {}
        for item in items:
            by_name.setdefault(item["customer_label"], []).append(item)
        self.assertEqual(len(by_name["حسین احمدی"]), 1)
        self.assertEqual(by_name["حسین احمدی"][0]["status_fa"], "مشتری CRM")
        # Both people claiming the same mobile are flagged as a name conflict.
        self.assertEqual(by_name["حسین احمدی"][0]["phone_state_fa"], "تضاد نام")
        self.assertEqual(len(by_name["علی"]), 2)
        self.assertEqual({i["status_fa"] for i in by_name["علی"]}, {"ثبت‌نام‌شده"})
        self.assertEqual({i["phone_state_fa"] for i in by_name["علی"]}, {"اظهارشده"})
        conflict = by_name["نام متفاوت"][0]
        self.assertEqual(conflict["phone_state_fa"], "تضاد نام")
        self.assertTrue(conflict["phone"])
        self.assertNotEqual(conflict["customer_id"], by_name["حسین احمدی"][0]["customer_id"])
        for item in items:
            self.assertIn(item["phone_state_fa"], ("تأیید‌شده", "اظهارشده", "بدون شماره", "تضاد نام"))
            self.assertIn(item["status_fa"], ("مشتری CRM", "ثبت‌نام‌شده"))

    def test_profile_matches_list_and_includes_merged_history(self):
        res = self.view.users()
        crm_user = next(i for i in res["items"] if i["customer_label"] == "حسین احمدی")
        profile = self.view.profile(crm_user["customer_id"])
        self.assertEqual(profile["status_fa"], crm_user["status_fa"])
        self.assertEqual(profile["phone_state_fa"], crm_user["phone_state_fa"])
        self.assertEqual(profile["phone"], crm_user["phone"])
        self.assertEqual(profile["conversations"], crm_user["conversations"])

    def test_search_is_persian_friendly(self):
        res = self.view.users(q="حسین")
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["items"][0]["customer_label"], "حسین احمدی")


if __name__ == "__main__":
    unittest.main()
