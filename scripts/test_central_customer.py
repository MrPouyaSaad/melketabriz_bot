import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from ai_chat.web import ai_chat_routes as chat
from apps.web import central_customer_routes as routes, org_core_routes, org_executive_routes
from ai_chat.core.ai_chat_crm import ChatCRM
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, ChatStore
from core.central_customer import CentralCRM, NOTICE
from core.central_phone_provider import PhoneVerificationProvider
from core.models import Owner, Tenant
from core.org_core import ORG_ID, Organization, Role
from core.org_reporting import notify_visit_ready
from scripts.test_org_core import OrgCoreFixture
from scripts.org_mcp import build_server


class AreaDirectoryCacheTests(unittest.TestCase):
    def test_customer_area_directory_uses_cached_snapshot_only(self):
        with patch.object(
            routes,
            "area_options_for_bot",
            return_value={"areas": [{"id": "area-1", "name": "ولیعصر"}]},
        ) as area_source:
            directory = routes._area_directory()

        area_source.assert_called_once_with("tenant_001", cached_only=True)
        self.assertEqual(directory["area-1"]["name"], "ولیعصر")


class CentralCustomerTests(OrgCoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bind_fixture()
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(temporary) / "synthetic-chat.sqlite3"
        self.store = ChatStore(path)
        migrate(path, target=len(MIGRATIONS))
        self.crm = CentralCRM(self.store)
        self.enterContext(patch.object(chat, "store", lambda: self.store))
        self.enterContext(patch.object(routes, "session_scope", self.sessions))
        self.enterContext(patch.object(org_executive_routes, "session_scope", self.sessions))
        self.enterContext(patch.dict(os.environ, {
            "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
            # These legacy conversation tests exercise the LLM-backed central
            # pipeline. Scripted-flow behavior has dedicated tests; keep the
            # local developer .env flag from changing this suite's contract.
            "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0",
            "ADVISOR24_CENTRAL_CONTACT_KEY": Fernet.generate_key().decode(),
            "ADVISOR24_CENTRAL_CONTACT_INDEX_KEY": "synthetic-fixture-index-key-for-tests",
        }))
        with self.sessions() as db:
            Tenant.__table__.create(db.connection())
            self.owner_id = db.get(Organization, ORG_ID).owner_id
            advisor = Tenant(bot_id="synthetic-advisor", bot_type="advisor", status="active",
                             display_name="Synthetic Advisor", owner_id=self.owner_id)
            other = Owner(username="other-synthetic", password_hash="unused", role="superadmin", is_active=True)
            db.add_all([advisor, other])
            db.flush()
            self.advisor_id, self.other_id = advisor.id, other.id
        advisor_service = ChatCRM(self.store).configure_service(
            self.advisor_id, "synthetic-advisor", "fake-bale", self.owner_id, "fixture",
            enabled=True, link_enabled=True)
        self.advisor_key = advisor_service["public_key"]
        self.store_advisor_id = advisor_service["id"]

        def panel_session(request: Request):
            fixture_user = request.headers.get("x-test-owner")
            if not fixture_user:
                raise HTTPException(401)
            return {"owner_id": int(fixture_user)}

        platform = SimpleNamespace(current_session=panel_session, CSRF_COOKIE="fixture-csrf",
                                   _csrf_ok=lambda token, cookie: token == cookie == "synthetic-csrf")
        self.app = FastAPI()
        self.app.state.ai_chat_public_owner = lambda service: service["id"] == self.store_advisor_id
        self.app.include_router(chat.router)
        self.app.include_router(routes.public)
        self.app.include_router(routes.internal)
        self.app.include_router(org_core_routes.router)
        self.app.include_router(org_executive_routes.router)
        self.app.include_router(org_executive_routes.owner_router(platform))
        self.app.include_router(routes.owner_router(platform))
        self.client = self.enterContext(TestClient(self.app, base_url="https://testserver"))
        self.headers = {"X-AI-Chat": "1", "Origin": "https://testserver"}
        self.base = "/ai-chat/organization/"

    def public(self, method, operation, **kwargs):
        return self.client.request(method, self.base + operation, headers=self.headers, **kwargs)

    def register_public_chat_contact(self):
        token = self.client.cookies.get("advisor24_org_chat_session")
        return self.store.register_contact(token, CENTRAL_WORKSPACE, "Synthetic Customer", "09123456789",
            encryption_key=os.environ["ADVISOR24_CENTRAL_CONTACT_KEY"].encode(),
            index_key=os.environ["ADVISOR24_CENTRAL_CONTACT_INDEX_KEY"].encode())

    def register_public_chat_name_only(self):
        from ai_chat.core.ai_chat_store import ChatStore
        token = self.client.cookies.get("advisor24_org_chat_session")
        customer_id = self.store.central_customer_id(token)
        conversation_id = self.store.central_conversation_id(token)
        ciphertext = Fernet.generate_key()
        key = Fernet(ciphertext)
        with self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO chat_customer_intake VALUES (?,?,?,?,?,?)",
                (CENTRAL_WORKSPACE, customer_id, conversation_id,
                 key.encrypt(b"Synthetic Customer").decode(), "AI Chat", time.time()))

    def qualifies(self, conversation):
        async def verifier(reference, proof):
            if reference == conversation and proof == "synthetic-proof":
                return "09123456789"
            return None

        self.assertEqual(self.public("POST", "phone-proof", json={"proof": "synthetic-proof"}).status_code, 503)
        self.app.state.central_phone_verifier = verifier
        self.assertEqual(self.public("POST", "phone-proof", json={"proof": "wrong-proof"}).status_code, 422)
        self.assertEqual(self.public("POST", "phone-proof", json={"proof": "synthetic-proof"}).status_code, 200)

    def test_visit_selection_group_routes_persist_remove_and_confirm_once(self):
        from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
        migrate(self.store.path, target=len(MIGRATIONS))
        session = self.public("GET", "session")
        self.assertEqual(session.status_code, 200, session.text)
        token = self.client.cookies.get("advisor24_org_chat_session")
        case_id = self.store.central_conversation_id(token)
        self.qualifies(case_id)
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            self.assertEqual(self.grant(purpose).status_code, 200)
        self.crm.save_needs(token,
                            {"transaction":"buy","budget_max":15_000_000_000},
                            {"contact_method":"chat","priorities":[]})
        case = self.crm.customer_case(token)
        codes = ["913901", "913902"]
        cards = [{"code":code,"title":"Verified test listing","area_name":"Valiasr","space":90,
                  "price":2_000_000_000,"price_text":"2 billion","images":[]} for code in codes]
        self.store.record_property_cards(token, CENTRAL_WORKSPACE, cards)
        self.crm.suggest_for_customer(self.client.cookies.get("advisor24_org_chat_session"), case["needs_updated_at"], codes)
        with patch.object(routes, "lookup_filing_property", return_value={"status":"found","specifications":{"is_published":True}}):
            for code in codes:
                response = self.public("POST", f"visit-selections/selection/{code}", json={"selected":True})
                self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(self.public("GET", "visit-selections").json()["selections"]), 2)
            removed = self.public("POST", f"visit-selections/selection/{codes[1]}", json={"selected":False})
            self.assertEqual(removed.status_code, 200, removed.text)
            self.assertEqual([row["code"] for row in removed.json()["selections"]], [codes[0]])
            self.public("POST", f"visit-selections/selection/{codes[1]}", json={"selected":True})
            first = self.public("POST", "visit-selections/confirm", json={})
            second = self.public("POST", "visit-selections/confirm", json={})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertTrue(second.json()["duplicate"])
        request_status = self.public("GET", "visit-selections/request-status")
        self.assertEqual(request_status.status_code, 200, request_status.text)
        self.assertEqual(request_status.json()["request"]["id"], first.json()["id"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_groups").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_items").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_outbox").fetchone()[0], 1)
        reports = []
        async def capture_report(**payload):
            reports.append(payload)
            return True
        result = asyncio.run(notify_visit_ready(first.json()["id"], crm=self.crm,
            source_bot_id="synthetic-advisor", sessions=self.sessions, delivery=capture_report))
        self.assertTrue(result)
        self.assertIn(codes[0], reports[0]["text"])
        self.assertIn(codes[1], reports[0]["text"])
        visit_id = first.json()["id"]
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT reporter_route FROM chat_central_visit_outbox WHERE visit_id=?",(visit_id,)).fetchone()[0], "ai_chat")
        from ai_chat.core import ai_chat_visit_worker
        delivered = []
        async def dedicated_delivery(request_id, **_kwargs):
            delivered.append(request_id)
            return True
        with patch.dict("os.environ", {"ADVISOR24_AI_CHAT_REPORTER_ENABLED":"1"}), \
             patch.object(ai_chat_visit_worker, "notify_ai_chat_visit_ready", dedicated_delivery):
            self.assertEqual(asyncio.run(ai_chat_visit_worker.process_visits(self.crm, source_bot_id="synthetic-advisor")), 1)
        self.assertEqual(delivered,[visit_id])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM chat_central_visit_outbox WHERE visit_id=?",(visit_id,)).fetchone()[0], "sent")
        self.client.cookies.set("fixture-csrf", "synthetic-csrf")
        owner_headers = {**self.headers, "x-test-owner": str(self.owner_id), "x-csrf-token": "synthetic-csrf"}
        assigned = self.client.post(f"/api/org/visit-inbox/{visit_id}/assignment", headers=owner_headers,
                                    json={"advisor_tenant_id":self.advisor_id})
        self.assertEqual(assigned.status_code, 200, assigned.text)
        completed = self.client.post(f"/api/org/visit-inbox/{visit_id}/complete", headers=owner_headers)
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(self.crm.visits()[0]["request_status"], "completed")

    def grant(self, purpose, grant=True):
        return self.public("POST", "consent", json={"purpose": purpose, "version": NOTICE, "grant": grant})

    def test_ai_chat_like_does_not_create_visit(self):
        self.assertEqual(self.public("GET", "session").status_code, 200)
        token = self.client.cookies.get("advisor24_org_chat_session")
        self.store.record_property_cards(token, CENTRAL_WORKSPACE, [
            {"code": "123", "sent": True, "liked": False},
        ])

        liked = self.public("POST", "cards/123/like")

        self.assertEqual(liked.status_code, 200, liked.text)
        self.assertTrue(liked.json()["liked"])
        self.assertEqual(self.request("GET", "/visit-inbox", Role.CEO).json()["items"], [])

    def test_explicit_visit_is_registered_once_without_assignment(self):
        self.assertEqual(self.public("GET", "session").status_code, 200)
        token = self.client.cookies.get("advisor24_org_chat_session")
        self.crm.save_needs(token, {"transaction": "buy", "budget_max": 500}, {})
        case = self.crm.customer_case(token)
        self.crm.suggest_for_customer(token, case["needs_updated_at"], ["123"])
        case_id = self.crm.customer_case(token)["conversation_id"]

        self.qualifies(case_id)
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            self.assertEqual(self.grant(purpose).status_code, 200)

        unconfirmed = self.public("POST", "visit", json={
            "property_code": "123", "explicitly_confirmed": False})
        self.assertEqual(unconfirmed.status_code, 422)
        self.assertEqual(self.request("GET", "/visit-inbox", Role.CEO).json()["items"], [])

        with patch.object(routes, "lookup_filing_property", return_value={
                "status": "found", "specifications": {"is_published": True}}):
            first = self.public("POST", "visit", json={
                "property_code": "123", "explicitly_confirmed": True})
            second = self.public("POST", "visit", json={
                "property_code": "123", "explicitly_confirmed": True})

        self.assertEqual(first.status_code, 200, first.text)
        self.assertTrue(first.json()["registered"])
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["id"], first.json()["id"])
        inbox = self.request("GET", "/visit-inbox", Role.CEO).json()["items"]
        self.assertEqual(len(inbox), 1)
        self.assertIsNone(inbox[0]["advisor_tenant_id"])

    def test_central_workflow_with_revocation_owner_and_reporter(self):
        self.assertEqual(self.public("GET", "session").status_code, 200)
        self.assertEqual(self.public("GET", "intake-form").status_code, 200)
        needs = {"transaction": "buy", "area_ids": ["test-area"], "budget_max": 500, "area_min": 80}
        with patch.object(routes, "area_options_for_bot", return_value={"areas":[{"id":"test-area","source_id":"test-area","name":"Synthetic"}]}), \
             patch("core.area_source.area_options_for_bot", return_value={"areas":[{"id":"test-area","source_id":"test-area","name":"Synthetic"}]}):
            first = self.public("PUT", "intake", json=needs)
        self.assertEqual(first.status_code, 200, first.text)
        case_id = first.json()["conversation_id"]
        with patch.object(routes, "area_options_for_bot", return_value={"areas":[{"id":"test-area","source_id":"test-area","name":"Synthetic"}]}), \
             patch("core.area_source.area_options_for_bot", return_value={"areas":[{"id":"test-area","source_id":"test-area","name":"Synthetic"}]}):
            self.assertEqual(self.public("PUT", "intake", json=needs).json()["conversation_id"], case_id)
        relations, ceo = Role.CUSTOMER_RELATIONS_MANAGER, Role.CEO
        case_path = "/customer-cases/" + case_id
        self.assertEqual(self.request("GET", case_path, relations).status_code, 404)
        selection = SimpleNamespace(freshness="fresh", properties=[
            SimpleNamespace(code="123", area_name="Synthetic", price=400, area=100),
            SimpleNamespace(code="456", area_name="Synthetic", price=400, area=70),
            SimpleNamespace(code="789", area_name="Synthetic", price=600, area=100),
        ])
        listing = {"specifications": {"is_published": True}}
        payload = {"property_code": "123", "explicitly_confirmed": True}
        with patch.object(routes, "area_options_for_bot", return_value={
            "areas": [{"id": "test-area", "source_id": "test-area", "name": "Synthetic"}]}), patch("core.area_source.area_options_for_bot", return_value={
            "areas": [{"id": "test-area", "source_id": "test-area", "name": "Synthetic"}]},
        ), patch("core.property_selection.select_filters", return_value=selection), patch.object(
            routes, "lookup_filing_property", return_value=listing,
        ):
            self.assertEqual(self.public("POST", "suggestions").json()["suggested_codes"], ["123"])
            self.assertEqual(self.public("POST", "visit", json=payload).status_code, 409)
            self.qualifies(case_id)
            for purpose in ("advisor_share", "phone_contact"):
                self.assertEqual(self.grant(purpose).status_code, 200)
            self.assertEqual(self.public("POST", "visit", json=payload).status_code, 409)
            self.assertEqual(self.grant("viewing").status_code, 200)
            self.assertEqual(self.request("GET", case_path, ceo).status_code, 403)
            self.assertEqual(self.request("GET", case_path, relations).json()["requirements"]["budget_max"], 500)
            self.assertEqual(self.request("POST", case_path + "/suggestions", relations).json()["suggested_codes"], ["123"])
            self.assertEqual(self.request("POST", case_path + "/outcome", relations,
                                          json={"next_action": "await_customer"}).status_code, 200)
            self.assertEqual(self.public("POST", "visit", json={**payload, "explicitly_confirmed": False}).status_code, 422)
            visit = self.public("POST", "visit", json=payload).json()
            self.assertEqual(visit["status"], "pending_assignment")
            self.assertEqual(self.public("POST", "visit", json=payload).json(), visit)
        self.assertEqual(self.request("GET", "/visit-inbox", relations).status_code, 403)
        inbox = self.request("GET", "/visit-inbox", ceo).json()["items"]
        self.assertEqual(len(inbox), 1)
        self.assertIsNone(inbox[0]["advisor_tenant_id"])
        self.assertNotIn("09123456789", str(inbox))
        calls = {}

        async def deliver(**kwargs):
            calls.setdefault(kwargs["idempotency_key"], kwargs)
            return True

        def notice():
            return asyncio.run(notify_visit_ready(visit["id"], crm=self.crm, source_bot_id="synthetic-advisor",
                                                   sessions=self.sessions, delivery=deliver))

        self.assertTrue(notice())
        self.assertTrue(notice())
        self.assertEqual(len(calls), 1)
        # The full number is allowed only in the private owner delivery payload;
        # public inbox views and logs continue to redact it.
        self.assertIn("09123456789", str(calls))
        assign_url = "/api/org/visit-inbox/" + visit["id"] + "/assignment"
        body = {"advisor_tenant_id": self.advisor_id}
        self.client.cookies.set("fixture-csrf", "synthetic-csrf")
        owner_headers = {**self.headers, "x-test-owner": str(self.owner_id), "x-csrf-token": "synthetic-csrf"}
        self.assertEqual(self.client.post(assign_url, json=body, headers=self.headers).status_code, 401)
        self.assertEqual(self.client.post(assign_url, json=body, headers={
            **owner_headers, "x-test-owner": str(self.other_id)}).status_code, 403)
        self.assertEqual(self.client.post(assign_url, json=body, headers={
            **owner_headers, "x-csrf-token": "wrong"}).status_code, 403)
        self.grant("viewing", False)
        self.assertFalse(notice())
        self.assertEqual(self.client.post(assign_url, json=body, headers=owner_headers).status_code, 409)
        self.grant("viewing")
        self.assertEqual(self.client.post(assign_url, json=body, headers=owner_headers).json()["status"], "assigned")
        self.assertEqual(self.client.post(assign_url, json=body, headers=owner_headers).status_code, 409)
        contact_url = "/api/org/visit-inbox/" + visit["id"] + "/contact"
        self.assertEqual(self.client.post(contact_url, headers=owner_headers).json()["phone"], "09123456789")
        self.grant("phone_contact", False)
        self.assertEqual(self.client.post(contact_url, headers=owner_headers).status_code, 409)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_assignments").fetchone()[0], 1)

    def test_advisor_sessions_remain_isolated(self):
        advisor = "/ai-chat/s/" + self.advisor_key + "/session"
        self.assertEqual(self.client.get(advisor, headers=self.headers).status_code, 200)
        advisor_token = self.client.cookies.get("advisor24_ai_scoped_session")
        self.assertIsNone(self.store.read(advisor_token, CENTRAL_WORKSPACE))
        with patch.object(chat, "stream_answer", side_effect=AssertionError("External provider used")):
            self.assertEqual(self.public("GET", "session").status_code, 200)
            # The public central chat now requires a complete contact record;
            # a name-only intake row must not bypass that privacy gate.
            self.register_public_chat_contact()
            reply = self.public("POST", "messages", json={"message": "Synthetic customer"})
            self.assertIn("event: done", reply.text)
        central_token = self.client.cookies.get("advisor24_org_chat_session")
        self.assertIsNone(self.store.read(central_token, self.store_advisor_id))
        self.assertIsNotNone(self.store.read(advisor_token, self.store_advisor_id))

    def test_mcp_cannot_assign_or_confirm(self):
        fixture = self

        class Backend:
            def get(self, path):
                return self.request("GET", path)

            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, Role.CUSTOMER_RELATIONS_MANAGER, **kwargs)

        async def check():
            server = build_server(Role.CUSTOMER_RELATIONS_MANAGER, Backend(), remote=True, restricted=True)
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                names = {tool.name for tool in (await session.list_tools()).tools}
                self.assertTrue({"list_customer_cases", "get_customer_case", "suggest_customer_properties",
                                 "record_customer_outcome"} <= names)
                listed = await session.call_tool("list_customer_cases", {})
                self.assertFalse(listed.isError, listed.content)
                for name in ("assign_visit", "confirm_visit", "list_visit_inbox"):
                    self.assertTrue((await session.call_tool(name, {})).isError)

        asyncio.run(check())

    def test_conversation_to_reporter_retry_and_assignment(self):
        from ai_chat.core.ai_chat_reporting import process_due_reports

        self.assertEqual(self.public("GET", "session").status_code, 200)
        case_id = self.public("GET", "intake").json()["conversation_id"]
        extracts = iter([
            {"transaction": "buy", "budget_max": 500, "property_type": "apartment"},
            {"area_names": ["Synthetic"], "area_min": 80, "priorities": ["location"]},
            {"budget_max": 450},
            {"visit_intent": True},
        ])

        async def model(messages, **_kwargs):
            self.assertNotIn("09123456789", messages[0]["content"])
            self.assertNotIn("fake@example.test", messages[0]["content"])
            # The production pipeline uses the same provider for structured
            # extraction and optional customer-facing wording. Keep the mock
            # contract explicit for the wording call instead of returning the
            # next extraction fixture as chat copy.
            try:
                request_payload = json.loads(messages[-1]["content"])
            except (ValueError, TypeError):
                request_payload = {}
            if "response_goal" in request_payload:
                yield {"text": "برای ثبت درخواست بازدید، لطفاً فرم را تکمیل و درخواست را صریحاً تأیید کنید."}
                return
            try:
                extraction = next(extracts)
            except StopIteration:
                latest = messages[-1]["content"] if messages else ""
                extraction = {"visit_intent": "بازدید" in latest}
            yield {"text": json.dumps(extraction)}

        result = SimpleNamespace(freshness="fresh", properties=[
            SimpleNamespace(code="123", area_name="Synthetic", price=400, area=90),
            SimpleNamespace(code="456", area_name="Synthetic", price=440, area=105),
            SimpleNamespace(code="789", area_name="Synthetic", price=480, area=90),
        ])
        with patch.dict(os.environ, {"ADVISOR24_CENTRAL_AI_ENABLED": "1"}), patch(
                "apps.web.central_conversation.stream_answer", model), patch(
                "apps.web.central_conversation.area_options_for_bot", return_value={
                    "areas": [{"id": "synthetic", "source_id": "synthetic", "name": "Synthetic"}]}), patch(
                "apps.web.central_customer_routes.area_options_for_bot", return_value={
                    "areas": [{"id": "synthetic", "source_id": "synthetic", "name": "Synthetic"}]}), patch(
                "core.area_source.area_options_for_bot", return_value={
                    "areas": [{"id": "synthetic", "source_id": "synthetic", "name": "Synthetic"}]}), patch(
                "core.property_selection.select_filters", return_value=result), patch.object(
                routes, "lookup_filing_property", return_value={"status":"found","specifications": {"is_published": True}}), patch(
                "apps.web.central_conversation._load_chat_share_assets", return_value=(None, [])):
            self.register_public_chat_contact()
            first = self.public("POST", "messages", json={"message": "خرید، ۵۰۰ تومان 09123456789 fake@example.test"})
            self.assertIn("محله", first.text)
            self.assertNotIn("سقف بودجه‌تان", first.text)
            second = self.public("POST", "messages", json={"message": "Synthetic، حداقل ۸۰ متر"})
            second_codes = [card["code"] for block in second.text.split("\n\n") if block.startswith("event: cards")
                            for card in json.loads(block.split("data: ",1)[1])["cards"]]
            self.assertIn("123", second_codes)
            self.assertIn("456", second_codes)
            third = self.public("POST", "messages", json={"message": "سقف بودجه ۴۵۰ تومان"})
            third_codes = [card["code"] for block in third.text.split("\n\n") if block.startswith("event: cards")
                           for card in json.loads(block.split("data: ",1)[1])["cards"]]
            self.assertNotIn("789", third_codes)
            intent = self.public("POST", "messages", json={"message": "برای بازدید فایل اول آماده‌ام"})
            self.assertIn("صریحاً تأیید", intent.text)
            self.assertEqual(self.request("GET", "/visit-inbox", Role.CEO).json()["items"], [])
            self.qualifies(case_id)
            for purpose in ("advisor_share", "phone_contact", "viewing"):
                self.assertEqual(self.grant(purpose).status_code, 200)
            request = self.public("POST", "visit", json={"property_code": "123", "explicitly_confirmed": True})
            self.assertEqual(request.status_code, 200, request.text)
        visit_id = request.json()["id"]
        inbox = self.request("GET", "/visit-inbox", Role.CEO).json()["items"][0]
        self.assertEqual(inbox["conversation_id"], case_id)
        self.assertEqual(inbox["requirements_summary"]["budget_max"], 450)
        self.assertIsNone(inbox["advisor_tenant_id"])
        deliveries = []

        async def delivery(**message):
            deliveries.append(message)
            return len(deliveries) > 1

        def dispatch():
            return asyncio.run(process_due_reports(ChatCRM(self.store), central_crm=self.crm,
                central_source_bot_id="synthetic-advisor", platform_session_scope=self.sessions, delivery=delivery))

        self.assertEqual(dispatch(), 1)
        self.assertEqual(dispatch(), 0)
        now = time.time()
        # Simulate a failed event becoming due and the next worker losing its lease.
        with self.store.connect() as db:
            db.execute("UPDATE chat_central_visit_outbox SET next_attempt_at=0 WHERE visit_id=?", (visit_id,))
        self.assertIsNotNone(self.crm.claim_visit_report(now=now - 601))
        self.assertEqual(dispatch(), 1)
        self.assertEqual(dispatch(), 0)
        self.assertEqual(len({message["idempotency_key"] for message in deliveries}), 1)
        self.assertIn(case_id, deliveries[-1]["text"])
        self.assertIn("123", deliveries[-1]["text"])
        self.assertIn('"budget_max": 450', deliveries[-1]["text"])
        self.assertNotIn("09123456789", deliveries[-1]["text"])
        self.assertNotIn("fake@example.test", deliveries[-1]["text"])
        self.client.cookies.set("fixture-csrf", "synthetic-csrf")
        assigned = self.client.post(f"/api/org/visit-inbox/{visit_id}/assignment",
            json={"advisor_tenant_id": self.advisor_id},
            headers={**self.headers, "x-test-owner": str(self.owner_id), "x-csrf-token": "synthetic-csrf"})
        self.assertEqual(assigned.json()["status"], "assigned")

    def test_phone_adapter_rejects_unbound_or_unconsumed_proof(self):
        provider = PhoneVerificationProvider("https://verifier.test/consume", "synthetic-secret", "fixture-idp")
        result = {"verified_and_consumed": True, "issuer": "fixture-idp", "conversation_id": "case-a",
                  "verified_phone": "09123456789", "verified_at": int(time.time())}

        def verify(request):
            self.assertEqual(json.loads(request.content), {
                "conversation_id": "case-a", "proof": "synthetic", "consume": True})
            return httpx.Response(200, json=result)

        async def check():
            async with httpx.AsyncClient(transport=httpx.MockTransport(verify)) as client:
                self.assertEqual(await provider.verify("case-a", "synthetic", client), "09123456789")
                for field, value in (("verified_and_consumed", False), ("conversation_id", "case-b"),
                                     ("issuer", "other"), ("verified_at", 0)):
                    with patch.dict(result, {field: value}):
                        self.assertIsNone(await provider.verify("case-a", "synthetic", client))

        asyncio.run(check())

    def _queue_worker_visit(self, property_code="123"):
        token = self.store.create(CENTRAL_WORKSPACE, "synthetic-worker-visitor")
        self.crm.link_verified_identity(CENTRAL_WORKSPACE, token, "mobile", "09123456789",
                                        encryption_key=Fernet.generate_key(), index_key=b"x" * 32)
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            self.crm.consent(CENTRAL_WORKSPACE, token, purpose, NOTICE, grant=True)
        self.crm.save_needs(token, {"transaction": "buy", "budget_max": 500}, {})
        snapshot = self.crm.customer_case(token)
        self.crm.suggest_for_customer(token, snapshot["needs_updated_at"], [property_code])
        return self.crm.request_visit(token, property_code)["id"]

    def test_ceo_daily_coordination_across_three_roles_and_owner(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from core.filing_review import CRITERIA

        ceo, marketing, filing, relations = (Role.CEO, Role.MARKETING_MANAGER, Role.FILING_MANAGER,
                                             Role.CUSTOMER_RELATIONS_MANAGER)
        day = datetime.now(ZoneInfo("Asia/Tehran")).date().isoformat()
        deadline = "2099-01-01T00:00:00Z"
        daily = "/executive/daily"
        payload = {"day": day, "deadline": deadline}
        self.assertEqual(self.request("POST", daily, marketing, json=payload).status_code, 403)
        started = self.request("POST", daily, ceo, json=payload)
        self.assertEqual(started.status_code, 200, started.text)
        flow = started.json()
        self.assertEqual(self.request("POST", daily, ceo, json=payload).json(), flow)
        run, crm_mission = flow["run_id"], flow["relations_mission_id"]
        run_path = daily + "/" + run
        filing_input = {"signal_id": "reel-engagement", "area": "محله آزمایشی", "max_budget": 500}
        self.assertEqual(self.request("POST", run_path + "/filing", ceo, json=filing_input).status_code, 409)
        self.assertTrue(any(item["id"] == crm_mission for item in self.request("GET", "/missions", relations).json()["items"]))
        analysis = {"source": "metricool", "source_reference": "synthetic", "start": day, "end": day, "items": [
            {"content_id": str(i), "format": "reel", "topic": "budget" if i < 3 else "general",
             "reach": 100, "interactions": 20 if i < 3 else 2} for i in range(1, 5)]}
        response = self.request("PUT", f"/missions/{run}/marketing-analysis", marketing, json=analysis)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.request("POST", f"/missions/{run}/file-request", marketing, json={
            **filing_input, "request_key": "synthetic-bypass-test", "deadline": deadline}).status_code, 403)
        handoff = self.request("POST", run_path + "/filing", ceo, json=filing_input)
        self.assertEqual(handoff.status_code, 200, handoff.text)
        filing_id = handoff.json()["filing_mission_id"]
        self.assertEqual(self.request("POST", run_path + "/filing", ceo, json=filing_input).json(), handoff.json())
        listing = {"code": "123", "status": "found", "queried_at": deadline, "source": {"id": "fixture"},
                   "specifications": {"is_published": True, "trade_type": "فروش", "area": "محله آزمایشی",
                                      "price": 400, "images": [{"image": "https://example.test/123.jpg"}]}}
        with patch.object(org_core_routes, "lookup_filing_property", return_value=listing):
            approved = self.request("POST", f"/missions/{filing_id}/marketing-file-approval", filing, json={
                "revision": 1, "codes": {"123": {key: {"result": "acceptable", "reference": "fixture"}
                                              for key in CRITERIA}}})
            self.assertEqual(approved.status_code, 200, approved.text)
            plan = self.request("POST", f"/missions/{run}/marketing-plan", marketing, json={
                "revision": 1, "filing_mission_id": filing_id})
            self.assertEqual(plan.status_code, 200, plan.text)
        visit = self._queue_worker_visit()
        self.assertEqual(self.request("GET", "/visit-inbox", relations).status_code, 403)
        progress = f"/missions/{crm_mission}/progress"
        self.assertEqual(self.request("POST", progress, relations, json={"status": "running", "revision": 1}).status_code, 200)
        self.assertEqual(self.request("POST", progress, relations, json={
            "status": "completed", "revision": 2, "report": f"Pending visit reference {visit}"}).status_code, 200)
        review = self.request("POST", f"/missions/{crm_mission}/review", ceo, json={
            "revision": 3, "decision": "accepted", "feedback": "Reference confirmed in inbox",
            "quality": 4, "criteria_met": True})
        self.assertEqual(review.status_code, 200, review.text)
        self.assertEqual(self.request("POST", f"/missions/{run}/review", ceo, json={
            "revision": 2, "decision": "changes_requested", "feedback": "Clarify the visual treatment",
            "quality": 3, "criteria_met": False}).status_code, 200)
        proposal = self.request("POST", run_path + "/decisions", ceo, json={
            "request_key": "owner-publish-review-001", "topic": "publication", "justification": "Review draft only",
            "review_by": marketing, "deadline": deadline}).json()
        delegate = f"/executive/decisions/{proposal['id']}/delegate-review"
        self.assertEqual(self.request("POST", delegate, ceo).status_code, 403)
        owner_url = f"/api/org/executive/decisions/{proposal['id']}"
        self.client.cookies.set("fixture-csrf", "synthetic-csrf")
        owner_headers = {**self.headers, "x-test-owner": str(self.owner_id), "x-csrf-token": "synthetic-csrf"}
        self.assertEqual(self.client.post(owner_url, headers={**owner_headers, "x-test-owner": str(self.other_id)},
                                          json={"approved": True}).status_code, 403)
        self.assertTrue(self.client.post(owner_url, headers=owner_headers, json={"approved": True}).json()["approved"])
        task = self.request("POST", delegate, ceo).json()
        self.assertEqual(self.request("POST", delegate, ceo).json()["id"], task["id"])
        final = self.client.get(f"/api/org/executive/daily/{run}", headers=owner_headers)
        self.assertEqual(final.status_code, 200, final.text)
        report = final.json()
        self.assertEqual(report["run_id"], run)
        self.assertEqual(report["marketing_output"]["filing_mission_id"], filing_id)
        self.assertFalse(report["marketing_output"]["published"])
        self.assertEqual(report["pending_visits"], [{"id": visit, "property_code": "123", "status": "pending_assignment"}])
        self.assertEqual(report["manager_metrics"][relations]["quality_average"], 4)
        self.assertEqual(report["manager_metrics"][marketing]["returned"], 1)
        self.assertIn("No execution.", task["contract"]["acceptance_criteria"])

        fixture = self

        class Backend:
            def get(self, path):
                return self.request("GET", path)

            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, Role.CEO, **kwargs)

        async def verify_mcp():
            server = build_server(ceo, Backend(), remote=True, restricted=True)
            async with create_connected_server_and_client_session(server._mcp_server) as client:
                result = await client.call_tool("get_daily_management_report", {"run_id": run})
                self.assertFalse(result.isError, result.content)
                self.assertEqual((result.structuredContent or json.loads(result.content[0].text))["pending_visits"][0]["id"],
                                 visit)
                registered = {tool.name for tool in (await client.list_tools()).tools}
                self.assertFalse({"assign_visit", "publish", "approve_owner_decision", "contact_customer"} & registered)
        asyncio.run(verify_mcp())

    def test_worker_bounds_attempts_and_fences_expired_lease(self):
        from ai_chat.core.ai_chat_crm import CRMError
        from core.central_customer import VISIT_REPORT_MAX_ATTEMPTS

        visit = self._queue_worker_visit()
        now = time.time()
        first = self.crm.claim_visit_report(now=now)
        self.assertIsNotNone(first)
        for attempt in range(1, VISIT_REPORT_MAX_ATTEMPTS):
            now += 601
            self.assertEqual(self.crm.claim_visit_report(now=now)[0], visit)
            with self.assertRaises(CRMError):
                self.crm.finish_visit_report(*first, True, now=now)
        self.assertIsNone(self.crm.claim_visit_report(now=now + 601))
        with self.store.connect() as db:
            row = db.execute("SELECT status,attempts,last_error FROM chat_central_visit_outbox").fetchone()
        self.assertEqual(row, ("failed", VISIT_REPORT_MAX_ATTEMPTS, "lease_expired_at_limit"))

    def test_independent_workers_restart_after_reporter_delivery_without_resending(self):
        from contextlib import contextmanager
        from sqlalchemy.orm import Session
        from core import reporter
        from core.central_visit_worker import process_visits, supervise
        from core.models import BaleOwnerIdentity, ReporterBot, ReporterDeliveryLog

        visit = self._queue_worker_visit()
        with self.sessions() as db:
            engine = db.get_bind()
            for model in (ReporterBot, ReporterDeliveryLog, BaleOwnerIdentity):
                model.__table__.create(db.connection())
            db.add(ReporterBot(status="active", connection_status="verified",
                               token_ciphertext="synthetic-ciphertext", bale_bot_id="synthetic-reporter"))
            db.add(BaleOwnerIdentity(tenant_id=self.advisor_id, owner_id=self.owner_id,
                bale_user_id="synthetic-owner", status="verified", verification_method="superadmin_mapping",
                verified_by=self.other_id, reporter_enabled=True, reporter_bot_id="synthetic-reporter",
                reporter_chat_id="synthetic-ceo-destination"))

        @contextmanager
        def reporting_sessions():
            with Session(engine, expire_on_commit=False) as db, db.begin():
                yield db

        deliveries = []

        async def exercise():
            started, release, stopping = asyncio.Event(), asyncio.Event(), asyncio.Event()

            class Transport:
                async def send_message(self, destination, text, reply_markup=None):
                    deliveries.append((destination, text))
                    started.set()
                    await release.wait()

                async def aclose(self):
                    return None

            with patch.object(reporter, "session_scope", reporting_sessions), patch.object(
                    reporter, "default_client_factory", return_value=Transport()), patch.object(
                    reporter, "decrypt_token", return_value="synthetic-decrypted-token"), patch.object(
                    reporter, "record_log"):
                args = dict(source_bot_id="synthetic-advisor", sessions=self.sessions,
                            delivery=reporter.deliver_report)
                # Reporter has committed its delivery when the process loses
                # the ability to acknowledge the corresponding outbox lease.
                with patch.object(self.crm, "finish_visit_report", side_effect=RuntimeError("simulated shutdown")):
                    task = asyncio.create_task(process_visits(self.crm, **args))
                    await asyncio.wait_for(started.wait(), timeout=2)
                    self.assertEqual(await process_visits(CentralCRM(self.store), **args), 0)
                    release.set()
                    with self.assertRaisesRegex(RuntimeError, "simulated shutdown"):
                        await task
                with self.store.connect() as db:
                    db.execute("UPDATE chat_central_visit_outbox SET updated_at=? WHERE visit_id=?",
                               (time.time() - 601, visit))
                restarted = CentralCRM(ChatStore(self.store.path))
                async def stop_after_processed():
                    await asyncio.sleep(0.05)
                    stopping.set()
                await asyncio.gather(supervise(restarted, **args, stopping=stopping), stop_after_processed())
                self.assertEqual(await process_visits(restarted, **args), 0)

        asyncio.run(exercise())
        self.assertEqual(len(deliveries), 1)
        destination, text = deliveries[0]
        self.assertEqual(destination, "synthetic-ceo-destination")
        self.assertIn(visit, text)
        self.assertIn('"budget_max": 500', text)
        self.assertNotIn("09123456789", text)
        self.assertEqual(self.request("GET", "/visit-inbox", Role.CEO).json()["items"][0]["report_status"], "sent")

        uncertain = self._queue_worker_visit("456")
        class AmbiguousTransport:
            async def send_message(self, destination, text, reply_markup=None):
                deliveries.append((destination, text))
                raise TimeoutError("synthetic lost acknowledgement")

            async def aclose(self):
                return None

        async def check_uncertain():
            with patch.object(reporter, "session_scope", reporting_sessions), patch.object(
                    reporter, "default_client_factory", return_value=AmbiguousTransport()), patch.object(
                    reporter, "decrypt_token", return_value="synthetic-decrypted-token"), patch.object(
                    reporter, "record_log"):
                args = dict(source_bot_id="synthetic-advisor", sessions=self.sessions, delivery=reporter.deliver_report)
                self.assertEqual(await process_visits(self.crm, **args), 1)
                with self.store.connect() as db:
                    db.execute("UPDATE chat_central_visit_outbox SET next_attempt_at=0 WHERE visit_id=?", (uncertain,))
                self.assertEqual(await process_visits(CentralCRM(self.store), **args), 1)
        asyncio.run(check_uncertain())
        self.assertEqual(len(deliveries), 2, "a retry must not resend an ambiguous delivery")
