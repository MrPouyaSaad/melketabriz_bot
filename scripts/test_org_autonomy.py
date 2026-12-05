import asyncio
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import select

from apps.web import org_autonomy, org_core_routes, org_executive_routes
from core.filing_review import CRITERIA
from core.org_core import ExecutiveCycle, Role
from core.org_marketing import MarketingSnapshot
from core.org_metricool_reader import MetricoolReader, READ_TOOL
from core.org_schedule import Schedule, TEHRAN
from scripts.test_org_core import OrgCoreFixture


class ExecutiveAutonomyTests(OrgCoreFixture, unittest.TestCase):
    def test_automatic_multi_day_restart_and_correction(self):
        self.bind_fixture()
        self.enterContext(patch("apps.web.org_executive_routes.session_scope", self.sessions))
        self.enterContext(patch.dict("os.environ", {"ADVISOR24_CENTRAL_CHAT_ENABLED": "0"}))
        executions = []

        class FixtureReader:
            async def fetch(self, day):
                executions.append(day)
                return MarketingSnapshot.model_validate({
                    "source": "metricool", "source_reference": "synthetic fixture", "start": day, "end": day,
                    "items": [{"content_id": str(i), "format": "reel", "topic": "a" if i < 3 else "b",
                               "reach": 100, "interactions": 10 if i < 3 else 1} for i in range(1, 5)],
                })

        now = datetime(2099, 1, 5, 9, tzinfo=TEHRAN)
        schedule = Schedule(daily_at="08:00", weekly_at="11:00", weekly_weekday=(now + timedelta(days=1)).weekday(),
                            area="آزمایشی", max_budget=500)
        reader = FixtureReader()

        def tick(at):
            return asyncio.run(org_autonomy.tick(schedule, at, self.sessions, reader=reader))

        real_open = org_executive_routes.open_daily_cycle
        def crash_after_open(payload):
            real_open(payload)
            raise asyncio.CancelledError()
        with patch.object(org_executive_routes, "open_daily_cycle", crash_after_open):
            with self.assertRaises(asyncio.CancelledError):
                tick(now)
        with self.sessions() as db:
            self.assertEqual(db.get(ExecutiveCycle, "daily:" + now.date().isoformat()).status, "processing")
        self.assertEqual(tick(now + timedelta(seconds=20)), 0)
        recovered = now + timedelta(minutes=6)
        self.assertEqual(tick(recovered), 1)
        self.assertEqual(tick(recovered), 0)
        with self.sessions() as db:
            previous = db.get(ExecutiveCycle, "daily:" + now.date().isoformat())
            run = previous.run_id
            report = previous.report
        self.assertEqual(len(report["missions"]), 3)
        tasks = {row["assignee"]: row for row in report["missions"]}
        mid = tasks[Role.MARKETING_MANAGER]["id"]
        fid = tasks[Role.FILING_MANAGER]["id"]
        rid = tasks[Role.CUSTOMER_RELATIONS_MANAGER]["id"]
        # API bindings in the standalone fixture use the existing role router.
        listing = {"code": "123", "status": "found", "queried_at": "synthetic", "source": {"id": "fixture"},
                   "specifications": {"is_published": True, "trade_type": "فروش", "area": "آزمایشی", "price": 400}}
        with patch.object(org_core_routes, "lookup_filing_property", return_value=listing):
            filed = self.request("POST", f"/missions/{fid}/marketing-file-approval", Role.FILING_MANAGER, json={
                "revision": 1, "codes": {"123": {key: {"result": "acceptable", "reference": "fixture"} for key in CRITERIA}}})
            self.assertEqual(filed.status_code, 200, filed.text)
            planned = self.request("POST", f"/missions/{mid}/marketing-plan", Role.MARKETING_MANAGER,
                                   json={"revision": 1, "filing_mission_id": fid})
            self.assertEqual(planned.status_code, 200, planned.text)
        self.assertEqual(self.request("POST", f"/missions/{rid}/progress", Role.CUSTOMER_RELATIONS_MANAGER,
                                      json={"revision": 1, "status": "running"}).status_code, 200)
        self.assertEqual(self.request("POST", f"/missions/{rid}/progress", Role.CUSTOMER_RELATIONS_MANAGER,
                                      json={"revision": 2, "status": "completed", "report": "synthetic"}).status_code, 200)
        self.assertEqual(self.request("POST", f"/missions/{rid}/review", Role.CEO, json={
            "revision": 3, "decision": "changes_requested", "feedback": "Improve clarity"}).status_code, 200)
        following = now + timedelta(days=1, hours=3, minutes=1)
        tick(following)
        tick(following + timedelta(minutes=2))
        with self.sessions() as db:
            rows = db.scalars(select(ExecutiveCycle).order_by(ExecutiveCycle.key)).all()
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1].run_id, rows[2].run_id)
            self.assertTrue(rows[2].report["weekly_runs"])
            recent = rows[0].report
        self.assertEqual(executions, [now.date(), following.date()])
        self.assertEqual(recent["marketing_output"]["filing_mission_id"], fid)
        self.assertEqual([x["corrects_mission_id"] for x in recent["missions"] if x["corrects_mission_id"]], [rid])
        self.assertTrue(any(item["action"] == "follow_up" for item in recent["automation_decisions"]))
        self.assertTrue(any(item["mode"] == "owner_required" for item in recent["automation_decisions"]))

    def test_authorized_metricool_contract_keeps_missing_metrics_unknown(self):
        reader = MetricoolReader("https://metricool.test/mcp", "synthetic", "synthetic-only")
        seen = []
        class FakeSession:
            def __init__(self, *_streams):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            async def initialize(self):
                pass

            async def call_tool(self, name, params):
                seen.append((name, params))
                return SimpleNamespace(isError=False, structuredContent={"items": [
                    {"content_id": "a", "format": "story", "topic": "fixture", "views": 12}]})

        @asynccontextmanager
        async def connect(url, *, http_client):
            self.assertEqual(url, "https://metricool.test/mcp")
            self.assertEqual(http_client.headers["authorization"], "Bearer synthetic-only")
            yield None, None, None

        with patch("mcp.ClientSession", FakeSession), patch("mcp.client.streamable_http.streamable_http_client", connect):
            snapshot = asyncio.run(reader.fetch(datetime(2099, 1, 1).date()))
        self.assertEqual(seen[0][0], READ_TOOL)
        self.assertEqual(seen[0][1]["brandId"], "synthetic")
        self.assertIsNone(snapshot.items[0].reach)
