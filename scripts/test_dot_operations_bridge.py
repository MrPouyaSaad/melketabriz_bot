"""Focused browser authorization checks; gateway response is mocked, not live data."""
import os
import json
import re
from unittest.mock import patch
from urllib.parse import urlencode

from sqlalchemy import select
from fastapi import HTTPException

from apps.web import dot_operations_bridge as bridge
from apps.web import org_tool_gateway as gateway
from core.models import AdminAudit, Tenant
from core.org_core import Mission, MissionContract, MissionEvent, Role, ORG_ID
from scripts.test_org_hierarchy import HierarchyTests


class BridgeTests(HierarchyTests):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {
            "ADVISOR24_DOT_WEB_OPERATIONS": "1", "ADVISOR24_ORG_CORE_ENABLED": "1"}))
        self.enterContext(patch.object(bridge, "session_scope", self.sessions))
        self.enterContext(patch.object(gateway, "session_scope", self.sessions))
        with self.sessions() as db:
            Tenant.__table__.create(db.connection(), checkfirst=True)

    def post_bridge(self, identity, csrf, **fields):
        return self.call(identity, "POST", "/bridge", content=urlencode({"csrf": csrf, **fields}),
                         headers={"Content-Type": "application/x-www-form-urlencoded"},
                         follow_redirects=False)

    def test_ceo_browser_manager_gateway_and_idempotency(self):
        people = self.structure()
        page = self.call("ceo", "GET", "/bridge")
        self.assertEqual(page.status_code, 200, page.text)
        csrf = re.search(r'name="csrf" value="([^"]+)', page.text)[1]
        fields = {"action": "create", "manager": people["manager"], "key": "a" * 32,
                  "title": "Find ten files", "brief": "Read published files"}
        self.assertEqual(self.post_bridge("manager", csrf, **fields).status_code, 403)
        self.assertEqual(self.post_bridge("ceo", "wrong", **fields).status_code, 403)
        created = self.post_bridge("ceo", csrf, **fields)
        self.assertEqual(created.status_code, 303, created.text)
        self.assertEqual(self.post_bridge("ceo", csrf, **fields).headers["location"],
                         created.headers["location"])
        mission_id = created.headers["location"].split("=")[-1]
        self.assertEqual(self.call("manager", "GET", f"/bridge?mission_id={mission_id}").status_code, 403)
        run = {"action": "run", "mission_id": mission_id, "tool": "search_properties",
               "arguments": '{"filters":{},"page":1,"limit":10}'}
        self.assertEqual(self.post_bridge("ceo", csrf, **{**run, "tool": "get_customer_case"}).status_code, 403)
        self.assertEqual(self.post_bridge("ceo", csrf, **{**run, "mission_id": "0" * 32}).status_code, 404)
        fake = {"items": [{"code": "P001"}], "source": "Advisor24 bot property search adapter"}
        with patch.object(bridge, "_gateway", return_value=fake) as gateway:
            progressed = self.post_bridge("ceo", csrf, **run)
            self.assertEqual(progressed.status_code, 303, progressed.text)
            self.assertEqual(self.post_bridge("ceo", csrf, **run).status_code, 409)
            gateway.assert_called_once_with(Role.FILING_MANAGER, "search_properties",
                                            {"filters": {}, "page": 1, "limit": 10},
                                            mission_id=mission_id)
        report = self.call("ceo", "GET", f"/bridge?mission_id={mission_id}")
        self.assertIn("P001", report.text)
        with self.sessions() as db:
            self.assertEqual(db.get(Mission, mission_id).status, "running")
            self.assertEqual(len(db.scalars(select(MissionEvent).where(
                MissionEvent.mission_id == mission_id)).all()), 2)
            self.assertEqual(len(db.scalars(select(AdminAudit).where(
                AdminAudit.action == "organization.bridge_step")).all()), 1)

    def test_monitoring_reads_existing_queue_and_audit_only(self):
        metrics = gateway._organization_metrics()
        audit = gateway._organization_audit({"limit": 10})
        self.assertEqual(metrics["organization"], "melketabriz")
        self.assertIn("mission_counts", metrics)
        self.assertLessEqual(audit["count"], 10)
        self.assertTrue(all(item["action"].startswith("organization.") for item in audit["items"]))
        self.assertIn("get_organization_metrics", gateway.TOOLS)
        self.assertIn(Role.MONITORING_MANAGER, gateway.TOOLS["get_organization_metrics"]["roles"])

    def test_search_rejects_silently_ignored_filter(self):
        with self.assertRaises(HTTPException) as raised:
            gateway._search({"filters": {"area": "ولیعصر"}})
        self.assertEqual(raised.exception.status_code, 422)

    def test_gateway_checks_domain_before_dispatch(self):
        requests = [
            (Role.CEO, "get_property", {}),
            (Role.FILING_MANAGER, "search_properties", {}),
            (Role.SALES_MANAGER, "get_customer_case", {}),
            (Role.MONITORING_MANAGER, "list_organization_audit", {}),
        ]
        with patch.object(gateway, "_staging_only"), patch.object(gateway, "_dispatch") as dispatch:
            for role, tool, arguments in requests:
                with self.assertRaises(HTTPException) as denied:
                    gateway.call_tool(gateway.ToolCall(tool=tool, arguments=arguments), role)
                self.assertEqual(denied.exception.status_code, 403)
            dispatch.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(AdminAudit).where(
                AdminAudit.action == "organization.gateway_denied")).all()), len(requests))

    def test_synthetic_visit_replay_never_opens_crm(self):
        self.structure()
        with self.sessions() as db:
            row = Mission(organization_id=ORG_ID, assignee="customer-relations",
                          title="Synthetic visit", brief="Fixture only")
            db.add(row)
            db.flush()
            mission_id = row.id
            db.add(MissionContract(mission_id=mission_id, actor="fixture", request_key="synthetic-visit",
                                   fingerprint="fixture", details={}))
        args = {"mission_id": mission_id, "fixture": "staging-visit-ready-v1",
                "request_key": "test-visit-12345"}
        role = Role.CUSTOMER_RELATIONS_MANAGER
        with patch.object(gateway, "_crm", side_effect=AssertionError("CRM opened")), \
                patch.object(gateway, "machine_visible", side_effect=lambda db, mid, _: (
                    db.get(Mission, mid), {"id": "test-manager", "account_id": None})):
            with self.assertRaises(HTTPException) as denied:
                gateway._dispatch(Role.CEO, "record_synthetic_visit", args)
            self.assertEqual(denied.exception.status_code, 403)
            with self.assertRaises(HTTPException) as invalid:
                gateway._dispatch(role, "record_synthetic_visit", {**args, "phone": "not permitted"})
            self.assertEqual(invalid.exception.status_code, 422)
            first = gateway._dispatch(role, "record_synthetic_visit", args)
            replay = gateway._dispatch(role, "record_synthetic_visit", args)
        self.assertEqual(first["status"], "pending_assignment")
        self.assertEqual(first["external_delivery"], "disabled")
        self.assertFalse(first["advisor_assigned"])
        self.assertEqual(first["visit_id"], replay["visit_id"])
        self.assertTrue(replay["replayed"])
        visible = gateway.synthetic_visit_inbox
        with patch.object(gateway, "_staging_only"):
            self.assertEqual(visible(mission_id, Role.CEO)["visit_id"], first["visit_id"])
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(MissionEvent).where(
                MissionEvent.mission_id == mission_id)).all()), 1)

    def test_multiple_evidence_steps_report_and_ceo_review(self):
        people = self.structure()
        page = self.call("ceo", "GET", "/bridge")
        csrf = re.search(r'name="csrf" value="([^"]+)', page.text)[1]
        created = self.post_bridge("ceo", csrf, action="create", manager=people["manager"],
                                   key="b" * 32, title="Filing review", brief="Compare listings",
                                   criteria="Check property and gallery", deadline="2030-01-01T12:00:00+03:30")
        mission_id = created.headers["location"].split("=")[-1]
        run = {"action": "run", "mission_id": mission_id, "tool": "search_properties",
               "arguments": '{"filters":{},"page":1}'}
        with patch.object(bridge, "_gateway", side_effect=HTTPException(503)):
            self.assertEqual(self.post_bridge("ceo", csrf, **run).status_code, 303)
        self.assertEqual(self.post_bridge("ceo", csrf, **run).status_code, 409)
        self.assertEqual(self.post_bridge("ceo", csrf, action="resume", mission_id=mission_id,
                                          reason="Retry unavailable source").status_code, 303)
        for tool, arguments in (("search_properties", '{"filters":{},"page":1}'),
                                ("get_property", '{"code":"P001"}'),
                                ("get_property_gallery", '{"code":"P001"}')):
            with patch.object(bridge, "_gateway", return_value={"items": [], "source": "test"}):
                response = self.post_bridge("ceo", csrf, action="run", mission_id=mission_id,
                                            tool=tool, arguments=arguments)
            self.assertEqual(response.status_code, 303, response.text)
        invalid = self.post_bridge("ceo", csrf, action="report", mission_id=mission_id,
                                   report="Evidence reviewed. " * 8)
        self.assertEqual(invalid.status_code, 422)
        submitted = self.post_bridge("ceo", csrf, action="report", mission_id=mission_id,
                                     report=json.dumps({"summary": "No eligible options after search.",
                                                        "options": []}))
        self.assertEqual(submitted.status_code, 303, submitted.text)
        review = {"action": "review", "mission_id": mission_id, "decision": "accepted",
                  "feedback": "Evidence accepted"}
        self.assertEqual(self.post_bridge("ceo", csrf, **review).status_code, 422)
        reviewed = self.post_bridge("ceo", csrf, **review, criteria_met="yes")
        self.assertEqual(reviewed.status_code, 303, reviewed.text)
        with self.sessions() as db:
            mission = db.get(Mission, mission_id)
            events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == mission_id)
                                .order_by(MissionEvent.revision)).all()
            self.assertEqual(mission.status, "accepted")
            self.assertEqual([event.status for event in events],
                             ["queued", "blocked", "running", "running", "running", "running",
                              "completed", "accepted"])
