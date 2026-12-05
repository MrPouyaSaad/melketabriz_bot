import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from apps.web import org_core_routes
from core.filing_review import CRITERIA
from core.org_core import Role
from scripts.org_mcp import build_server
from scripts.test_org_core import OrgCoreFixture


class OrgMCPTests(OrgCoreFixture, unittest.TestCase):
    def test_role_separated_protocol_workflow(self):
        self.bind_fixture()
        with patch.object(org_core_routes, "lookup_filing_property", side_effect=lambda code, **_: {
            "code": code, "status": "found", "source": {"id": "synthetic"}, "queried_at": "2026-12-04T12:00:00Z",
            "specifications": {"is_published": True, "price": 100},
        }):
            asyncio.run(self.workflow())

    @asynccontextmanager
    async def connection(self, role, credential=None):
        fixture = self

        class Transport:
            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, credential or role, **kwargs)

            def get(self, path):
                return self.request("GET", path)

        server = build_server(role, Transport())
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            yield session

    async def workflow(self):
        async def invoke(session, name, args):
            result = await session.call_tool(name, args)
            self.assertFalse(result.isError, result.content)
            return result.structuredContent or json.loads(result.content[0].text)

        codes = ["123", "456", "789"]
        async with self.connection(Role.CEO) as ceo:
            self.assertEqual({tool.name for tool in (await ceo.list_tools()).tools},
                             {"list_missions", "get_mission", "create_filing_mission", "review_filing_report"})
            initial = await invoke(ceo, "create_filing_mission", {
                "title": "Synthetic filing", "objective": "Review three files", "codes": codes,
                "priority": "high", "deadline": "2099-01-01T00:00:00Z", "acceptance_criteria": "Cover all codes",
            })
            mission = {"mission_id": initial["id"]}
            async with self.connection(Role.FILING_MANAGER) as filing:
                self.assertEqual({tool.name for tool in (await filing.list_tools()).tools},
                    {"list_missions", "get_mission", "lookup_mission_properties",
                     "update_mission_status", "submit_filing_report"})
                self.assertEqual((await invoke(filing, "list_missions", {}))["items"][0]["id"], initial["id"])
                self.assertTrue((await filing.call_tool("review_filing_report", {})).isError)
                listing = await invoke(filing, "lookup_mission_properties", mission)
                self.assertEqual([item["code"] for item in listing["items"]], codes)
                evidence = {"123": {key: {"result": "acceptable", "reference": "fixture"} for key in CRITERIA},
                            "456": {}, "789": {"valuation": {"result": "adverse", "reference": "fixture"}}}
                for version in (1, 2):
                    current = await invoke(filing, "get_mission", mission)
                    started = await invoke(filing, "update_mission_status", {
                        **mission, "revision": current["revision"], "status": "running"})
                    report_args = {**mission, "revision": started["revision"], "evidence": evidence,
                                   "gaps": "Open verification", "advice": "Review evidence"}
                    report = await invoke(filing, "submit_filing_report", report_args)
                    self.assertEqual(report["version"], version)
                    self.assertTrue((await filing.call_tool("submit_filing_report", report_args)).isError)
                    visible = await invoke(ceo, "get_mission", mission)
                    self.assertEqual(visible["history"][-1]["report"], report)
                    reviewed = await invoke(ceo, "review_filing_report", {
                        **mission, "revision": visible["revision"], "feedback": "Synthetic CEO review",
                        "decision": "accepted" if version == 2 else "changes_requested",
                    })
                self.assertEqual(reviewed["status"], "accepted")
                history = (await invoke(ceo, "get_mission", mission))["history"]
                self.assertEqual([e["report"]["version"] for e in history if e["status"] == "completed"], [1, 2])
        async with self.connection(Role.CEO, Role.FILING_MANAGER) as wrong_role:
            self.assertTrue((await wrong_role.call_tool("list_missions", {})).isError)
