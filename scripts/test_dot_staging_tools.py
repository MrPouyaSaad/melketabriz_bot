import asyncio
import json
import os
import sqlite3
import ssl
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from apps.web.dot_staging_routes import router
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.org_core import Role
from scripts.org_remote_mcp import build_app
from scripts.test_org_core import OrgCoreFixture
from scripts import test_org_mcp_oauth
from scripts.test_org_remote_mcp import certificate, https_server


SEARCH = "/dot-staging/properties/search"
VISITS = "/dot-staging/visits"
CUSTOMER = Role.CUSTOMER_RELATIONS_MANAGER
PAYLOAD = {
    "synthetic_customer_id": "STG-C001", "synthetic_property_id": "STG-P001",
    "requested_date": "2099-01-10", "requested_time": "14:30:00",
    "customer_message": "Synthetic customer explicitly requests this visit.",
    "readiness_confirmed": True, "consent_confirmed": True,
    "idempotency_key": "fixture-visit-0001", "dot_mission_id": "MT-BG-CUSTOMER-01",
}


class DotStagingTests(OrgCoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client.app.include_router(router)
        self.bind_fixture()
        directory = self.enterContext(TemporaryDirectory())
        self.chat = ChatStore(Path(directory) / "chat.sqlite3")
        migrate(self.chat.path, target=7)
        self.enterContext(patch.dict(os.environ, {
            "BOT_ENVIRONMENT": "staging", "ADVISOR24_DOT_STAGING_TOOLS_ENABLED": "1",
            "AI_CHAT_DB_PATH": str(self.chat.path),
        }))

    def test_search_filters_and_stable_pagination(self):
        first = self.request("POST", SEARCH, Role.FILING_MANAGER, json={"limit": 20}).json()
        next_page = self.request("POST", SEARCH, Role.FILING_MANAGER,
                                 json={"cursor": first["next_cursor"]}).json()
        rows = first["properties"] + next_page["properties"]
        self.assertEqual(len({row["id"] for row in rows}), 36)
        self.assertEqual([row["id"] for row in rows], sorted(row["id"] for row in rows))
        self.assertTrue(all(not ({"owner", "phone", "customer"} & row.keys()) for row in rows))
        self.assertIsNone(rows[10]["total_price"])
        self.assertIsNone(rows[10]["price_per_sqm"])
        query = {"region": "STG-North", "min_price": 2_000_000_000, "max_area": 150}
        result = self.request("POST", SEARCH, Role.FILING_MANAGER, json=query).json()["properties"]
        self.assertTrue(result)
        for row in result:
            self.assertEqual(row["region"], query["region"])
            self.assertGreaterEqual(row["total_price"], query["min_price"])
            self.assertLessEqual(row["area"], query["max_area"])
        changed = self.request("POST", SEARCH, Role.FILING_MANAGER, json={**query, "cursor": first["next_cursor"]})
        self.assertEqual(changed.json()["detail"], "invalid_cursor")

    def test_environment_auth_role_and_fixture_guards(self):
        for env in ("production", ""):
            with patch.dict(os.environ, {"BOT_ENVIRONMENT": env}):
                self.assertEqual(self.request("POST", SEARCH, Role.FILING_MANAGER, json={}).status_code, 404)
                self.assertEqual(self.request("POST", VISITS, CUSTOMER, json=PAYLOAD).status_code, 404)
        self.assertEqual(self.request("POST", SEARCH, json={}).status_code, 401)
        self.assertEqual(self.request("POST", VISITS, json=PAYLOAD).status_code, 401)
        for role in (Role.CEO, Role.FILING_MANAGER, Role.MARKETING_MANAGER):
            self.assertEqual(self.request("POST", VISITS, role, json=PAYLOAD).status_code, 403)
        for changes, status in [
            ({"workspace": "tenant:123"}, 422), ({"dot_agent_id": "ceo"}, 422),
            ({"synthetic_customer_id": "STG-C999"}, 409), ({"synthetic_property_id": "STG-P999"}, 409),
            ({"readiness_confirmed": False}, 409), ({"consent_confirmed": 1}, 422),
        ]:
            self.assertEqual(self.request("POST", VISITS, CUSTOMER, json={**PAYLOAD, **changes}).status_code, status)

    def test_concurrent_retries_and_no_delivery_or_assignment(self):
        def create():
            return self.request("POST", VISITS, CUSTOMER, json=PAYLOAD).json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = [future.result() for future in [pool.submit(create), pool.submit(create)]]
        self.assertEqual({row["idempotency_result"] for row in rows}, {"created", "replayed"})
        visit_id = rows[0]["id"]
        for row in rows:
            self.assertEqual(row["id"], visit_id)
            self.assertEqual(row["external_delivery"], "disabled")
            self.assertEqual(row["status"], "pending_assignment")
        for change in ({"customer_message": "Changed"}, {"idempotency_key": "fixture-visit-0002"}):
            self.assertEqual(self.request("POST", VISITS, CUSTOMER, json={**PAYLOAD, **change}).status_code, 409)
        crm = CentralCRM(self.chat)
        self.assertEqual([row["id"] for row in crm.visits()], [visit_id])
        self.assertIsNone(crm.claim_visit_report())
        with self.chat.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_visits").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_assignments").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_identities").fetchone()[0], 0)
            audit = db.execute("SELECT action,actor,details FROM chat_activities ORDER BY id").fetchall()
            self.assertEqual([row[0] for row in audit], ["dot_staging_visit_created", "dot_staging_visit_replayed"])
            self.assertEqual(audit[0][1], "dot-staging:CUSTOMER_RELATIONS_MANAGER")
            self.assertEqual(json.loads(audit[0][2])["dot_mission_id"], PAYLOAD["dot_mission_id"])
            with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be assigned"):
                db.execute("UPDATE chat_central_visits SET status='assigned',advisor_tenant_id=1")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be reported"):
                db.execute("""
                    INSERT INTO chat_central_visit_outbox(visit_id,requirements,next_attempt_at,updated_at)
                    VALUES (?, '{}', 0, 0)
                """, (visit_id,))

    def test_audit_failure_rolls_back_and_retry_recovers(self):
        with self.chat.connect() as db:
            db.execute("""
                CREATE TRIGGER reject_visit_audit BEFORE INSERT ON chat_activities
                BEGIN SELECT RAISE(ABORT, 'test audit failure'); END
            """)
        response = self.request("POST", VISITS, CUSTOMER, json=PAYLOAD)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("test audit failure", response.text)
        with self.chat.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_central_visits").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_dot_staging_visits").fetchone()[0], 0)
            db.execute("DROP TRIGGER reject_visit_audit")
        self.assertEqual(self.request("POST", VISITS, CUSTOMER, json=PAYLOAD).json()["idempotency_result"], "created")

    def test_subject_bound_mcp_client_over_https(self):
        fixture = self
        tokens = {role: f"synthetic-{role}" for role in (CUSTOMER, Role.FILING_MANAGER)}
        oauth_fixture = test_org_mcp_oauth.OAuthMCPTests
        configs = {role: oauth_fixture.configuration(self, role) for role in tokens}

        def introspect(request):
            for role, token in tokens.items():
                if f"token={token}".encode() in request.content:
                    return httpx.Response(200, json=oauth_fixture.claims(configs[role]))
            return httpx.Response(200, json={"active": False})

        class Backend:
            def __init__(self, role):
                self.role = role

            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, self.role, **kwargs)

            def get(self, path):
                return self.request("GET", path)

        async def check(url, context, role):
            headers = {"Authorization": "Bearer " + tokens[role]}
            async with httpx.AsyncClient(verify=context, headers=headers, trust_env=False) as client:
                async with streamable_http_client(url, http_client=client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = {tool.name for tool in (await session.list_tools()).tools}
                        expected = {"search_staging_properties"}
                        if role == CUSTOMER:
                            expected.add("create_staging_visit_request")
                        self.assertEqual(tools, expected)
                        page = await session.call_tool("search_staging_properties", {"query": {"limit": 20}})
                        self.assertFalse(page.isError, page)
                        self.assertEqual(len(page.structuredContent["properties"]), 20)
                        if role == CUSTOMER:
                            created = await session.call_tool("create_staging_visit_request", {"request": PAYLOAD})
                            self.assertFalse(created.isError, created)
                            replay = await session.call_tool("create_staging_visit_request", {"request": PAYLOAD})
                            self.assertEqual(replay.structuredContent["id"], created.structuredContent["id"])
                            self.assertEqual(replay.structuredContent["idempotency_result"], "replayed")

        with TemporaryDirectory() as directory:
            cert, key = certificate(directory)
            context = ssl.create_default_context(cafile=str(cert))
            for role, config in configs.items():
                verifier = httpx.AsyncClient(transport=httpx.MockTransport(introspect))
                try:
                    gateway = build_app(role, Backend(role), oauth=config, introspection_client=verifier,
                                        dot_staging_tools=True)
                    with https_server(gateway, cert, key) as url:
                        other = CUSTOMER if role != CUSTOMER else Role.FILING_MANAGER
                        response = httpx.post(url, verify=context, trust_env=False,
                                              headers={"Authorization": "Bearer " + tokens[other]})
                        self.assertEqual(response.status_code, 401)
                        asyncio.run(check(url, context, role))
                finally:
                    asyncio.run(verifier.aclose())
