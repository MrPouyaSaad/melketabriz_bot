import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from apps.web import org_core_routes
from core.filing_review import CRITERIA
from core.org_core import Role
from scripts.org_mcp import build_server
from scripts.test_org_core import OrgCoreFixture


class MarketingWorkflowTests(OrgCoreFixture, unittest.TestCase):
    def test_metricool_snapshot_to_ceo_without_manual_copy(self):
        self.bind_fixture()
        listing = {"code": "123", "status": "found", "queried_at": "2026-12-04T10:00:00Z",
                   "source": {"bot_id": "tenant_001", "version": "fixture"},
                   "specifications": {"is_published": True, "trade_type": "فروش", "ptype": "آپارتمان",
                                      "price": 9_000_000_000, "area": "محله آزمایشی", "space": 120,
                                      "images": [{"image": "https://example.test/fixture.jpg"}]}}
        with patch.object(org_core_routes, "lookup_filing_property", return_value=listing):
            asyncio.run(self.workflow(listing))

    async def workflow(self, listing):
        fixture = self

        class Backend:
            def __init__(self, role):
                self.role = role

            def get(self, path):
                return self.request("GET", path)

            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, self.role, **kwargs)

        async def invoke(role, name, *, error=False, **args):
            server = build_server(role, Backend(role), remote=True, restricted=True)
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                tools = {item.name for item in (await session.list_tools()).tools}
                self.assertFalse(any("publish" in tool for tool in tools))
                result = await session.call_tool(name, args)
                self.assertEqual(bool(result.isError), error, result.content)
                if not error:
                    return result.structuredContent or json.loads(result.content[0].text)

        ceo, marketing, filing = Role.CEO, Role.MARKETING_MANAGER, Role.FILING_MANAGER
        deadline = "2099-01-01T00:00:00Z"
        parent = await invoke(ceo, "create_specialist_mission", assignee=marketing, title="برنامه آزمایشی",
                              objective="طرح روزانه", priority="normal", deadline=deadline, request_key="marketing-test-001")
        observations = [
            {"content_id": str(i), "format": "reel", "topic": "بودجه زیر ۱۰ میلیارد" if i < 3 else "عمومی",
             "reach": 100, "interactions": 20 if i < 3 else 3, "campaign": "Synthetic"}
            for i in range(1, 5)
        ]
        observations.append({"content_id": "story-one", "format": "story", "topic": "آزمایشی", "views": 60})
        analysis = await invoke(marketing, "analyze_campaign_metrics", mission_id=parent["id"], snapshot={
            "source": "metricool", "source_reference": "Synthetic Metricool fixture",
            "start": "2026-12-01", "end": "2026-12-03", "items": observations})
        self.assertIsNone(analysis["formats"]["story"]["totals"]["reach"])
        self.assertIsNone(analysis["formats"]["reel"]["totals"]["saves"])
        self.assertEqual(analysis["signals"][0]["test_evidence"]["engagement_per_100_reached"], 20)
        child = await invoke(marketing, "request_filing_files", mission_id=parent["id"],
                             area="محله آزمایشی", max_budget=10_000_000_000, deadline=deadline,
                             request_key="filing-test-001", signal_id=analysis["signals"][0]["id"])
        with patch("core.area_source.area_options_for_bot", return_value={
            "areas": [{"id": "fixture-area", "name": "محله آزمایشی"}],
        }), patch("core.property_selection.select_filters", return_value=SimpleNamespace(
                freshness="fresh", has_more=False, properties=[
                    SimpleNamespace(code="123", area_name="محله آزمایشی", price=9_000_000_000)])):
            candidates = await invoke(filing, "find_requested_files", mission_id=child["id"])
        self.assertEqual([item["code"] for item in candidates["items"]], ["123"])
        plan_args = {"mission_id": parent["id"], "filing_mission_id": child["id"], "revision": parent["revision"]}
        await invoke(marketing, "submit_marketing_plan", error=True, **plan_args)
        approval_args = {"mission_id": child["id"], "revision": child["revision"], "codes": {
            "123": {key: {"result": "acceptable", "reference": "synthetic-evidence"} for key in CRITERIA}}}
        await invoke(marketing, "approve_marketing_files", error=True, **approval_args)
        await invoke(filing, "approve_marketing_files", **approval_args)
        with patch.object(org_core_routes, "lookup_filing_property", return_value={
                **listing, "specifications": {**listing["specifications"], "price": 9_500_000_000}}):
            await invoke(marketing, "submit_marketing_plan", error=True, **plan_args)
        plan = await invoke(marketing, "submit_marketing_plan", **plan_args)
        self.assertFalse(plan["published"])
        self.assertEqual(plan["proposals"][0]["assets"], listing["specifications"]["images"])
        self.assertIn("9000000000", plan["proposals"][0]["caption"])
        report = await invoke(ceo, "get_mission_report", mission_id=parent["id"])
        self.assertEqual(report["history"][-1]["report"], plan)
