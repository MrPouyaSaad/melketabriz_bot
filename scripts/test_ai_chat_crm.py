"""Ownership and migration tests; all databases, identities and transports are fixtures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, sentinel

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from ai_chat.web import ai_chat_routes as routes
from ai_chat.web.ai_chat_management import register_ai_chat_management
from ai_chat.core.ai_chat_crm import BUDGET_MICROS, ChatCRM, CRMError
from ai_chat.core.ai_chat_integrations import search_inventory
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import ChatStore
from core.models import BaleBotIdentity, Owner, Tenant


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.store = ChatStore(Path(temp) / "chat.sqlite3")
        migrate(self.store.path)
        self.crm = ChatCRM(self.store)
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        Owner.__table__.create(self.engine)
        Tenant.__table__.create(self.engine)
        BaleBotIdentity.__table__.create(self.engine)
        self.session_scope = sessionmaker(self.engine, expire_on_commit=False).begin
        with self.session_scope() as db:
            for key in (1, 2, 3):
                db.add(Owner(id=key, username=f"account-{key}", password_hash="fixture", role="owner"))
            for key, name in ((11, "alpha"), (22, "beta")):
                db.add(Tenant(id=key, owner_id=key // 11, bot_id=name, display_name=name, status="active",
                              bot_type="advisor", environment="test"))
            db.flush()
            for key in (11, 22):
                db.add(BaleBotIdentity(tenant_id=key, bale_bot_id=str(key * 100)))

        def current_session(request: Request):
            account = request.headers.get("x-fixture-account")
            if not account:
                raise HTTPException(401)
            return {"role": "superadmin" if account == "3" else "owner", "owner_id": int(account)}

        platform = SimpleNamespace(
            current_session=current_session, session_scope=self.session_scope, CSRF_COOKIE="csrf",
            SESSION_TTL_SECONDS=100, verify_csrf=lambda value: value == "fixture",
            issue_csrf=lambda: "fixture", _csrf_ok=lambda token, cookie: token == cookie == "fixture",
            _user_template=lambda request, session, title, **values: JSONResponse(values),
        )
        app = FastAPI()
        app.include_router(routes.router)
        register_ai_chat_management(app, platform)
        self.enterContext(patch.object(routes, "store", return_value=self.store))
        self.client = self.enterContext(TestClient(app))
        self.alpha = self.configure(1, "alpha")
        self.beta = self.configure(2, "beta")

    @staticmethod
    def headers(account):
        return {"x-fixture-account": str(account)}

    def configure(self, account, name, *, enabled=True, link_enabled=True):
        path = "/panel/ai-chat/" + name
        form = {"action": "service", "csrf_token": "fixture", "enabled": str(enabled).lower(),
                "link_enabled": str(link_enabled).lower(), "owner_id": 999, "assistant_id": 999}
        response = self.client.get(path, headers=self.headers(account))
        self.assertEqual(response.status_code, 200)
        result = self.client.post(path, headers=self.headers(account), data=form, follow_redirects=False)
        self.assertEqual(result.status_code, 303, result.text)
        return self.client.get(path, headers=self.headers(account)).json()["service"]

    @staticmethod
    def path(service):
        return "/ai-chat/s/" + service["public_key"]

    def lead(self, service, request_id="test-request-123"):
        workspace = service["id"]
        token = self.store.create(workspace, "same-visitor")
        identity = self.crm.link_verified_identity(workspace, token, "bale", "123",
                                                   encryption_key=None, index_key=b"a" * 32)
        self.crm.consent(workspace, token, "advisor_share", "v1", grant=True)
        lead = self.crm.create_or_update_lead(workspace, token, request_id, {"transaction": "buy"})
        return token, identity, lead

    def test_public_links_and_cookie_isolation(self):
        a, b = self.path(self.alpha), self.path(self.beta)
        self.assertNotEqual(a, b)
        self.assertEqual(self.client.get("/ai-chat").status_code, 404)
        self.assertEqual(self.client.get(a).status_code, 200)
        self.assertEqual(self.client.get(b).status_code, 200)
        headers = {"X-AI-Chat": "1"}
        self.client.get(a + "/session?advisor_id=22", headers=headers)
        token = self.client.cookies.get("advisor24_ai_scoped_session", path=a)
        messages, _, answer = self.store.begin(token, "alpha private", "", self.alpha["id"])
        self.store.save(token, messages, answer, True)
        self.assertEqual(self.client.get(a + "/session", headers=headers).json()["messages"][0]["content"],
                         "alpha private")
        self.assertEqual(self.client.get(b + "/session", headers=headers).json()["messages"], [])
        self.assertNotEqual(token, self.client.cookies.get("advisor24_ai_scoped_session", path=b))
        injected = {**headers, "Cookie": f"advisor24_ai_scoped_session={token}"}
        self.assertEqual(self.client.post(b + "/messages", headers=injected,
                                          json={"message": "wrong owner"}).status_code, 401)
        self.assertIsNone(self.store.read(token, self.beta["id"]))
        self.assertIsNone(self.store.read(token))
        with self.store.connect() as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE chat_conversations SET workspace=? WHERE session_id=?",
                       (self.beta["id"], self.store.digest(token)))
        self.assertEqual(self.client.delete(a + "/session", headers=headers).status_code, 200)
        self.assertEqual(self.client.get(a + "/session", headers=headers).json()["messages"], [])
        with self.store.connect() as db:
            visitors = db.execute("SELECT DISTINCT visitor_id FROM chat_conversations WHERE workspace=?",
                                  (self.alpha["id"],)).fetchall()
        self.assertEqual(len(visitors), 1)

    def test_server_owner_activation_and_drift(self):
        self.assertEqual((self.alpha["owner_id"], self.alpha["assistant_id"]), (1, 11))
        path = self.path(self.alpha)
        headers = {"X-AI-Chat": "1"}
        self.client.get(path + "/session", headers=headers)
        self.configure(1, "alpha", enabled=False)
        self.assertEqual(self.client.get(path + "/session", headers=headers).status_code, 404)
        self.assertEqual(self.client.post(path + "/messages", headers=headers, json={"message": "test"}).status_code, 404)
        self.configure(1, "alpha", link_enabled=False)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.configure(1, "alpha")
        self.assertEqual(self.client.get(path).status_code, 200)
        with self.session_scope() as db:
            db.get(Tenant, 11).owner_id = 2
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/panel/ai-chat/alpha", headers=self.headers(2)).status_code, 409)
        with self.assertRaisesRegex(CRMError, "ownership_changed"):
            self.crm.configure_service(11, "alpha", "1100", 2, "test", enabled=True, link_enabled=True)

    def test_unverified_assistant_and_second_service_are_denied(self):
        with self.session_scope() as db:
            db.add(Tenant(id=33, owner_id=1, bot_id="other", display_name="Other", status="active",
                          bot_type="advisor", environment="test"))
        path = "/panel/ai-chat/other"
        self.assertEqual(self.client.get(path, headers=self.headers(1)).status_code, 404)
        with self.session_scope() as db:
            db.add(BaleBotIdentity(tenant_id=33, bale_bot_id="3300"))
        self.assertIsNone(self.client.get(path, headers=self.headers(1)).json()["service"])
        self.assertEqual(self.client.post(path, headers=self.headers(1), data={
            "action": "service", "csrf_token": "fixture", "enabled": "true", "link_enabled": "true",
        }).json()["detail"]["code"], "owner_already_has_service")
        admin = self.client.get("/panel/ai-chat", headers=self.headers(3)).json()
        self.assertEqual({row["assistant_bot_id"] for row in admin["services"]}, {"alpha", "beta"})

    def test_customer_lead_report_and_management_are_service_scoped(self):
        token, a, lead = self.lead(self.alpha)
        _, b, second_lead = self.lead(self.beta)
        self.assertNotEqual(a["customer_id"], b["customer_id"])
        self.assertNotEqual(lead, second_lead)
        with self.assertRaisesRegex(CRMError, "conversation_unavailable"):
            self.crm.link_verified_identity(self.beta["id"], token, "bale", "123",
                                            encryption_key=None, index_key=b"a" * 32)
        own = "/panel/ai-chat/alpha"
        other = "/panel/ai-chat/beta"
        self.assertEqual(self.client.get(other, headers=self.headers(1)).status_code, 404)
        self.assertEqual(self.client.get(other, headers=self.headers(3)).status_code, 200)
        overview = self.client.get(own, headers=self.headers(1)).json()
        self.assertEqual([x["id"] for x in overview["customers"]], [a["customer_id"]])
        self.assertFalse(any(x["lead_id"] == second_lead for x in overview["activities"]))
        self.assertEqual(self.client.get(own + "/reports/" + second_lead, headers=self.headers(1)).status_code, 404)
        self.assertEqual(self.client.get(own + "/reports/" + lead, headers=self.headers(2)).status_code, 404)
        self.assertEqual(self.client.get(own + "/reports/" + lead, headers=self.headers(1)).json(), {
            "service_id": self.alpha["id"], "owner_advisor_id": 1, "assistant_id": 11,
            "assistant_bot_id": "alpha", "customer_id": a["customer_id"], "conversation_id": a["conversation_id"],
            "lead_id": lead, "bale_bot_id": "1100",
        })
        self.assertEqual(self.client.post(other, headers=self.headers(1), data={
            "action": "service", "csrf_token": "fixture", "enabled": "false",
        }).status_code, 404)
        self.assertEqual(self.client.post(own, headers=self.headers(1), data={
            "action": "service", "csrf_token": "wrong",
        }).status_code, 403)

    def test_concurrent_idempotent_intake_and_budget(self):
        token, _, lead = self.lead(self.alpha)
        workspace = self.alpha["id"]

        def retry(_):
            return self.crm.create_or_update_lead(workspace, token, "test-request-123", {"transaction": "buy"})

        with ThreadPoolExecutor(3) as pool:
            self.assertEqual(list(pool.map(retry, range(3))), [lead] * 3)
        self.crm.reserve_usage(workspace, token, "first", "2026-12", "fixture", BUDGET_MICROS)
        other_token, _, _ = self.lead(self.beta)
        with self.assertRaisesRegex(CRMError, "budget_exhausted"):
            self.crm.reserve_usage(self.beta["id"], other_token, "second", "2026-12", "fixture", 1)


class CompatibilityTests(unittest.TestCase):
    def test_legacy_assignment_rows_are_preserved_and_not_claimed(self):
        with TemporaryDirectory() as temp:
            store = ChatStore(Path(temp) / "chat.sqlite3")
            old_token = store.create()
            migrate(store.path, target=1)
            with store.connect() as db:
                db.execute("INSERT INTO chat_visitors VALUES ('old-visitor','digest',0)")
                db.execute("INSERT INTO chat_customers VALUES ('old-customer','alpha',0)")
                db.execute("INSERT INTO chat_conversations VALUES ('old-conversation','old-visitor',?,'alpha','old-customer',0)",
                           (store.digest(old_token),))
                db.execute("INSERT INTO chat_stages VALUES ('alpha','new','new',0,0,3)")
                db.execute("INSERT INTO chat_leads VALUES ('old-lead','alpha','old-customer','old-conversation','new',22,NULL,0)")
            migrate(store.path)
            migrate(store.path)
            service = ChatCRM(store)
            new = service.configure_service(11, "alpha", "1100", 1, "test", enabled=True, link_enabled=True)
            self.assertEqual(service.snapshot(new["id"])["leads"], [])
            self.assertIsNone(store.read(old_token, new["id"]))
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT advisor_id FROM chat_leads WHERE id='old-lead'").fetchone(), (22,))
                self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone(), (1,))
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_shared_property_lookup_is_delegated(self):
        with patch("core.property_selection.select_filters", return_value=sentinel.result) as search:
            self.assertIs(search_inventory("authorized", {"area_ids": ["42"]}, page=2), sentinel.result)
        search.assert_called_once_with("authorized", {"area_ids": ["42"]}, page=2, page_size=12)
