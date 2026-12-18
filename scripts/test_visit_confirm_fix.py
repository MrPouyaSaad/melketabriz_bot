"""Focused regression tests for the visit-confirm 409 bug.

Covers: success, duplicate confirm, duplicate across conversations/devices,
concurrent confirms, missing legacy mobile identity (production orphan), and
missing consent. Isolated SQLite only; no production or network calls.
"""
from __future__ import annotations

import os
import secrets
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from apps.web import central_customer_routes as customer_routes
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore, CENTRAL_WORKSPACE
from core.central_customer import CentralCRM

CODE = "60787"
NAME = "کاربر بازدید"
MOBILE = "09121230000"


class VisitConfirmFixTests(unittest.TestCase):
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
            patch.object(customer_routes, "lookup_filing_property",
                         return_value={"status": "found", "specifications": {"is_published": True}}),
            patch.dict(os.environ, {
                "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0",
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

    def _register_and_prepare(self, client, code=CODE, name=NAME, mobile=MOBILE, consents=True):
        client.get("/ai-chat/session")
        resp = client.post("/ai-chat/contact", json={"name": name, "mobile": mobile})
        self.assertEqual(resp.status_code, 200, resp.text)
        token = client.cookies.get("advisor24_org_chat_session")
        self.crm.save_needs(token, {"transaction": "buy", "budget_max": 15_000_000_000},
                            {"contact_method": "chat", "priorities": []})
        self.store.record_property_cards(token, CENTRAL_WORKSPACE, [
            {"code": code, "title": "آپارتمان تست", "area_name": "ولیعصر",
             "price": 2_000_000_000, "price_text": "۲ میلیارد", "images": []},
        ])
        case = self.crm.customer_case(token)
        self.crm.suggest_for_customer(token, case["needs_updated_at"], [code])
        if consents:
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                r = client.post("/ai-chat/organization/consent",
                                json={"purpose": purpose, "version": "melketabriz-visit-v1", "grant": True})
                self.assertEqual(r.status_code, 200, r.text)
        return token

    def _select(self, client, code=CODE):
        resp = client.post(f"/ai-chat/organization/visit-selections/selection/{code}",
                           json={"selected": True})
        self.assertEqual(resp.status_code, 200, resp.text)

    def _confirm(self, client):
        return client.post("/ai-chat/organization/visit-selections/confirm", json={})

    def _counts(self):
        with self.store.connect() as db:
            return {
                "visits": db.execute("SELECT COUNT(*) FROM chat_central_visits").fetchone()[0],
                "groups": db.execute("SELECT COUNT(*) FROM chat_central_visit_groups").fetchone()[0],
                "items": db.execute("SELECT COUNT(*) FROM chat_central_visit_items").fetchone()[0],
                "outbox": db.execute("SELECT COUNT(*) FROM chat_central_visit_outbox").fetchone()[0],
                "selections": db.execute("SELECT COUNT(*) FROM chat_central_visit_selections").fetchone()[0],
            }

    def test_success_then_duplicate_confirm_is_idempotent(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        self._register_and_prepare(client)
        self._select(client)
        first = self._confirm(client)
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertTrue(body["registered"])
        self.assertFalse(body["duplicate"])
        self.assertEqual(body["status"], "pending_assignment")
        second = self._confirm(client)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["id"], body["id"])
        self.assertTrue(second.json()["duplicate"])
        self.assertEqual(self._counts(), {"visits": 1, "groups": 1, "items": 1,
                                         "outbox": 1, "selections": 0})

    def test_legacy_customer_without_identity_row_is_not_false_409(self):
        """Production repro: consents + case + selection + intake exist, but the
        chat_identities row was skipped by old INSERT OR IGNORE."""
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        token = self._register_and_prepare(client)
        conv_row = self.store.central_conversation_id(token)
        with self.store.connect() as db:
            customer = db.execute("SELECT customer_id FROM chat_conversations WHERE id=?",
                                  (conv_row,)).fetchone()[0]
            db.execute("DELETE FROM chat_identities WHERE customer_id=?", (customer,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_identities WHERE customer_id=?",
                                        (customer,)).fetchone()[0], 0)
        self._select(client)
        resp = self._confirm(client)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertTrue(resp.json()["registered"])
        self.assertFalse(resp.json()["duplicate"])
        self.assertEqual(self._counts()["visits"], 1)

    def test_confirm_without_consent_still_rejected(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        self._register_and_prepare(client, consents=False)
        self._select(client)
        resp = self._confirm(client)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json().get("detail"), "visit_not_qualified")
        self.assertEqual(self._counts()["visits"], 0)
        self.assertEqual(self._counts()["selections"], 1)

    def test_duplicate_same_property_in_another_conversation_returns_existing(self):
        first_client = TestClient(app, headers={"X-AI-Chat": "1"})
        self._register_and_prepare(first_client)
        self._select(first_client)
        first = self._confirm(first_client)
        self.assertEqual(first.status_code, 200, first.text)
        visit_id = first.json()["id"]

        second_client = TestClient(app, headers={"X-AI-Chat": "1"})
        token2 = self._register_and_prepare(second_client)
        self.assertNotEqual(
            self.store.central_conversation_id(first_client.cookies.get("advisor24_org_chat_session")),
            self.store.central_conversation_id(token2),
        )
        self._select(second_client)
        second = self._confirm(second_client)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["id"], visit_id)
        self.assertTrue(second.json()["duplicate"])
        self.assertEqual(self._counts(), {"visits": 1, "groups": 1, "items": 1,
                                         "outbox": 1, "selections": 0})

    def test_concurrent_confirms_create_one_visit(self):
        client = TestClient(app, headers={"X-AI-Chat": "1"})
        self._register_and_prepare(client)
        self._select(client)
        cookie = client.cookies.get("advisor24_org_chat_session")
        barrier = threading.Barrier(2)

        def worker():
            c = TestClient(app, headers={"X-AI-Chat": "1"})
            c.cookies.set("advisor24_org_chat_session", cookie)
            barrier.wait(timeout=10)
            return self._confirm(c)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: worker(), range(2)))
        for r in results:
            self.assertEqual(r.status_code, 200, r.text)
        ids = {r.json()["id"] for r in results}
        self.assertEqual(len(ids), 1)
        self.assertEqual(sum(1 for r in results if not r.json()["duplicate"]), 1)
        self.assertEqual(sum(1 for r in results if r.json()["duplicate"]), 1)
        self.assertEqual(self._counts(), {"visits": 1, "groups": 1, "items": 1,
                                         "outbox": 1, "selections": 0})

    def test_frontend_does_not_confirm_from_stale_request_status(self):
        js = Path(__file__).resolve().parents[1].joinpath(
            "ai_chat/web/static/js/ai-chat.js").read_text(encoding="utf-8-sig")
        start = js.index("async function confirmVisitRequest")
        end = js.index("function showConfirmedVisit", start)
        block = js[start:end]
        self.assertNotIn("organization/visit-selections/request-status", block)
        self.assertIn("organization/visit-selections/confirm", block)
        self.assertIn("const retry = await api('organization/visit-selections/confirm'", block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
