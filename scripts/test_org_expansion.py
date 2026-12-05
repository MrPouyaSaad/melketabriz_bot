import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from core.org_core import Role
from core.models import Tenant
from core.org_core import ORG_ID, Organization
from core.org_reporting import notify_mission_report
from scripts.org_keycloak_realm import realm
from scripts.org_mcp import build_server
from scripts.org_mcp_oauth import ROLE_SCOPES
from scripts.test_org_core import OrgCoreFixture


class OrganizationExpansionTests(OrgCoreFixture, unittest.TestCase):
    def test_keycloak_template_has_no_users_or_real_secrets(self):
        config = realm()
        self.assertEqual(config["users"], [])
        self.assertTrue(config["revokeRefreshToken"])
        self.assertEqual(config["refreshTokenMaxReuse"], 0)
        self.assertEqual({scope["name"] for scope in config["clientScopes"]}, set(ROLE_SCOPES.values()))
        interactive = [client for client in config["clients"] if client["standardFlowEnabled"]]
        self.assertEqual(len(interactive), 4)
        self.assertTrue(all(client["attributes"]["pkce.code.challenge.method"] == "S256"
                            and not client["directAccessGrantsEnabled"] and not client["implicitFlowEnabled"]
                            for client in interactive))
        self.assertEqual(len({c["clientId"] for c in config["clients"]}), 8)

    def test_linked_request_and_general_review(self):
        self.bind_fixture()
        ceo, marketing, filing, relations = (Role.CEO, Role.MARKETING_MANAGER,
                                             Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER)
        deadline = "2099-01-01T00:00:00Z"
        brief = {"assignee": marketing, "title": "Campaign", "brief": "Synthetic",
                 "request_key": "campaign-mission-001", "priority": "high", "deadline": deadline}
        mission = self.request("POST", "/missions", ceo, json=brief).json()
        self.assertEqual(self.request("POST", "/missions", ceo, json=brief).json()["id"], mission["id"])
        reused = self.request("POST", "/missions", ceo, json={**brief, "title": "Different"})
        self.assertEqual(reused.status_code, 409)
        request_path = "/missions/" + mission["id"] + "/file-request"
        request = {"request_key": "filing-request-001", "area": "Synthetic", "max_budget": 500, "deadline": deadline}
        self.assertEqual(self.request("POST", request_path, relations, json=request).status_code, 403)
        child = self.request("POST", request_path, marketing, json=request).json()
        self.assertEqual(child["contract"]["parent_id"], mission["id"])
        self.assertEqual(self.request("POST", request_path, marketing, json=request).json()["id"], child["id"])
        child_path = "/missions/" + child["id"]
        with patch("core.area_source.area_options_for_bot", return_value={
            "areas": [{"id": "a1", "name": "Synthetic"}]},
        ), patch("core.property_selection.select_filters", return_value=SimpleNamespace(
            freshness="fresh", has_more=False, properties=[
                SimpleNamespace(code="123", area_name="Synthetic", price=200),
                SimpleNamespace(code="456", area_name="Wrong region", price=200),
                SimpleNamespace(code="789", area_name="Synthetic", price=600),
            ])) as source:
            self.assertEqual(self.request("GET", child_path + "/file-candidates", marketing).status_code, 403)
            candidates = self.request("GET", child_path + "/file-candidates", filing).json()
            self.assertEqual([item["code"] for item in candidates["items"]], ["123"])
            source.assert_called_once_with("tenant_001", {
                "trade": "خرید", "area_ids": ["a1"], "price_max": 500}, page_size=12)
        self.assertEqual(self.request("GET", child_path, relations).status_code, 404)
        asyncio.run(self.finish_request(child, mission))

    async def finish_request(self, child, parent):
        fixture = self

        class Backend:
            def __init__(self, role):
                self.role = role

            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, self.role, **kwargs)

            def get(self, path):
                return self.request("GET", path)

        async def invoke(role, tool, **args):
            server = build_server(role, Backend(role), remote=True, restricted=True)
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                reply = await session.call_tool(tool, args)
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent or json.loads(reply.content[0].text)

        await invoke(Role.FILING_MANAGER, "submit_file_request_result", mission_id=child["id"],
                     revision=1, report="Synthetic candidate: 123")
        result = await invoke(Role.MARKETING_MANAGER, "get_mission", mission_id=child["id"])
        self.assertEqual(result["history"][-1]["report"], "Synthetic candidate: 123")
        await invoke(Role.MARKETING_MANAGER, "submit_mission_report", mission_id=parent["id"],
                     revision=1, report="Synthetic campaign proposal for 123")
        await invoke(Role.CEO, "request_mission_revision", mission_id=parent["id"], revision=3,
                     feedback="Add a caption outline")
        await invoke(Role.MARKETING_MANAGER, "submit_mission_report", mission_id=parent["id"],
                     revision=4, report="Synthetic revision with outline")
        accepted = await invoke(Role.CEO, "review_mission", mission_id=parent["id"], revision=6,
                                feedback="Accepted")
        self.assertEqual(accepted["status"], "accepted")

    def test_reporter_reference_is_owner_bound_and_stable(self):
        self.bind_fixture()
        with self.sessions() as db:
            Tenant.__table__.create(db.connection())
            tenant = Tenant(bot_id="synthetic-reporter-source", display_name="Synthetic reporter",
                            owner_id=db.get(Organization, ORG_ID).owner_id)
            db.add(tenant)
        mission = self.request("POST", "/missions", Role.CEO, json={
            "assignee": Role.MARKETING_MANAGER, "title": "Synthetic", "brief": "Synthetic",
        }).json()
        path = f"/missions/{mission['id']}/progress"
        self.assertEqual(self.request("POST", path, Role.MARKETING_MANAGER,
                                      json={"revision": 1, "status": "running"}).status_code, 200)
        self.assertEqual(self.request("POST", path, Role.MARKETING_MANAGER, json={
            "revision": 2, "status": "completed", "report": "fixture detail not for notifications",
        }).status_code, 200)
        delivered = {}

        async def delivery(**kwargs):
            delivered.setdefault(kwargs["idempotency_key"], kwargs)
            return True

        async def verify():
            notify = lambda source: notify_mission_report(mission["id"], 3,
                source_bot_id=source, sessions=self.sessions, delivery=delivery)
            self.assertFalse(await notify("unmapped"))
            self.assertTrue(await notify("synthetic-reporter-source"))
            self.assertTrue(await notify("synthetic-reporter-source"))
            self.assertEqual(len(delivered), 1)
            self.assertNotIn("fixture detail", next(iter(delivered.values()))["text"])

        asyncio.run(verify())
