import os
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from scripts import test_org_hierarchy
from apps.web import dot_console, dot_operations
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import ChatStore
from core.models import AdminAudit, Tenant
from core.org_core import Mission, MissionContract, MissionEvent, ORG_ID
from core.org_hierarchy import members, mission_access


class WebOperationsTests(test_org_hierarchy.HierarchyTests):
    def setUp(self):
        super().setUp()
        directory = self.enterContext(TemporaryDirectory())
        self.store = ChatStore(Path(directory) / "chat.sqlite3")
        migrate(self.store.path, target=7)
        self.enterContext(patch.object(dot_operations, "session_scope", self.sessions))
        self.enterContext(patch.dict(os.environ, {
            "ADVISOR24_DOT_WEB_OPERATIONS": "1", "ADVISOR24_DOT_STAGING_TOOLS_ENABLED": "1",
            "AI_CHAT_DB_PATH": str(self.store.path),
        }))
        if self._testMethodName.startswith("test_web_"):
            with self.sessions() as db:
                Tenant.__table__.create(db.connection(), checkfirst=True)
            self.people = self.structure()

    def post(self, identity, path, csrf, pairs, **headers):
        return self.call(identity, "POST", path,
                         content=urlencode([("csrf", csrf), *pairs], doseq=True),
                         headers={"Content-Type": "application/x-www-form-urlencoded", **headers},
                         follow_redirects=False)

    def test_web_filing_execution_two_sessions(self):
        mission_id = dot_operations.FILING_PILOT
        with self.sessions() as db:
            db.add(Mission(id=mission_id, organization_id=ORG_ID, assignee="filing",
                           title="Filing pilot", brief="Review synthetic evidence"))
            db.flush()
            db.add(MissionContract(mission_id=mission_id, actor=self.ceo,
                                   request_key="web-ops:filing-fixture", fingerprint="fixture",
                                   details={"reference": "MT-REAL-FILING-01"}))
            db.execute(insert(mission_access).values(mission_id=mission_id, member_id=self.people["manager"]))
        app = FastAPI()
        app.include_router(dot_operations.router)
        origin = "https://" + dot_console.CLOUD_HOST
        ceo = TestClient(app, base_url=origin, client=("127.0.0.1", 1))
        filing = TestClient(app, base_url=origin, client=("127.0.0.1", 1))
        self.addCleanup(ceo.close)
        self.addCleanup(filing.close)
        ceo.cookies.set(dot_console.COOKIE, "ceo")
        query = "?mission_id=" + mission_id
        ceo_path = "/dot-console/ceo" + query
        filing_path = "/dot-console/filing" + query
        form_tokens = {}

        def post(client, path, action, revision, **data):
            page = client.get(path)
            self.assertEqual(page.status_code, 200)
            match = re.search(r'name="csrf" value="([^"]+)', page.text)
            if match:
                form_tokens[path] = match[1]
            csrf = form_tokens[path]
            body = urlencode(dict(csrf=csrf, action=action, revision=revision, **data), doseq=True)
            return client.post(path, content=body, follow_redirects=False,
                               headers={"Origin": origin, "Content-Type": "application/x-www-form-urlencoded"})

        with patch.dict(os.environ, {"ADVISOR24_FILING_EXECUTION_PILOT": "1",
                                     "ADVISOR24_DOT_CLOUD_ENABLED": "1"}):
            probe_path = dot_operations.PROBE_PATH + query
            self.assertEqual(ceo.get(probe_path).status_code, 403)
            probe_grant = post(ceo, ceo_path, "grant_read_probe", 1)
            self.assertEqual(probe_grant.status_code, 303)
            self.assertEqual(probe_grant.headers["location"], probe_path)
            filing.cookies.update(probe_grant.cookies)
            response = filing.get(probe_path)
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual(result["mission"]["id"], mission_id)
            self.assertEqual(result["role"], "FILING_MANAGER")
            self.assertEqual(filing.get(probe_path + "&property=STG-P002").status_code, 403)
            with self.sessions() as db:
                audit = db.get(AdminAudit, result["audit_id"])
                self.assertEqual(audit.owner_id, self.identities["manager"]["owner_id"])
                self.assertEqual(audit.target, mission_id)
                self.assertEqual(audit.action, "organization.filing_read_probe")
                self.assertEqual(db.get(Mission, mission_id).revision, 1)
            self.assertEqual(post(ceo, ceo_path, "revoke_read_probe", 1).status_code, 303)
            self.assertEqual(filing.get(probe_path).status_code, 403)
            self.assertEqual(filing.get(filing_path).status_code, 403)
            self.assertEqual(ceo.get(filing_path).status_code, 403)
            grant = post(ceo, ceo_path, "grant_execution", 1)
            self.assertEqual(grant.status_code, 303)
            self.assertEqual(ceo.cookies.get(dot_console.COOKIE), "ceo")
            self.assertIsNone(filing.cookies.get(dot_console.COOKIE))
            filing.cookies.update(grant.cookies)
            self.assertEqual(filing.get("/dot-console/filing?mission_id=" + "0" * 32).status_code, 403)
            self.assertIn("matching properties", filing.get(filing_path).text)
            self.assertIn("STG-P001 details", filing.get(filing_path + "&property=STG-P001").text)
            self.assertIn("data:image/svg+xml", filing.get(filing_path + "&property=STG-P001&gallery=1").text)
            self.assertEqual(post(filing, filing_path, "start", 1).status_code, 303)
            report = dict(note="Five conditional options", property_id=[f"STG-P{i:03}" for i in range(1, 6)],
                          score=[50]*5, reason=["Follow up"]*5, weakness=["Unverified"]*5)
            self.assertEqual(post(filing, filing_path, "complete", 2, **report).status_code, 303)
            self.assertEqual(post(filing, filing_path, "complete", 2, **report).status_code, 409)
            view = ceo.get(ceo_path)
            self.assertIn("Five conditional options", view.text)
            self.assertIn("Ready for visit: 0", view.text)
            self.assertEqual(post(ceo, ceo_path, "return_report", 3, note="Revise report").status_code, 303)
            self.assertEqual(post(filing, filing_path, "complete", 4, **report).status_code, 303)
            self.assertEqual(post(ceo, ceo_path, "revoke_execution", 5).status_code, 303)
            self.assertEqual(filing.get(filing_path).status_code, 403)
            renewed = post(ceo, ceo_path, "grant_execution", 5)
            self.assertEqual(renewed.status_code, 303)
            filing.cookies.update(renewed.cookies)
            self.assertEqual(filing.get(filing_path).status_code, 200)
            with self.sessions() as db:
                row = db.get(MissionContract, mission_id)
                row.details = {**row.details, "filing_execution": {**row.details["filing_execution"], "expires": 0}}
            self.assertEqual(filing.get(filing_path).status_code, 403)
        with self.sessions() as db:
            events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == mission_id,
                                                           MissionEvent.status == "completed")).all()
            self.assertEqual(len(events), 2)
            self.assertTrue(all(len(json.loads(item.report.removeprefix("web-ops:"))["ranked"]) == 5
                                for item in events))
            audits = db.scalars(select(AdminAudit).where(AdminAudit.target == mission_id)).all()
            actors = {(item.action, item.owner_id) for item in audits}
            self.assertIn(("organization.web_ops_grant_execution", self.identities["ceo"]["owner_id"]), actors)
            self.assertIn(("organization.web_ops_complete", self.identities["manager"]["owner_id"]), actors)

    def test_web_filing_workflow_and_permissions(self):
        page = self.call("ceo", "GET", "/ceo")
        self.assertEqual(page.status_code, 200, page.text)
        token = re.search(r'name="csrf" value="([^"]+)', page.text)[1]
        fields = [("manager", self.people["manager"]), ("title", "Synthetic filing"),
                  ("reference", "MT-BG-FILING-01"), ("brief", "Review synthetic listings"), ("key", "c" * 32)]
        self.assertEqual(self.post("ceo", "/ceo", token, fields, Origin="https://invalid.test").status_code, 403)
        self.assertEqual(self.post("ceo", "/ceo", token, fields, Origin="null",
                                   **{"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        created = self.post("ceo", "/ceo", token, fields, Origin="null",
                            **{"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(created.status_code, 303, created.text)
        self.assertEqual(self.post("ceo", "/ceo", token, fields).headers["location"], created.headers["location"])
        query = created.headers["location"].split("?")[1]
        path = "/filing?" + query
        self.assertEqual(self.call("marketing", "GET", path).status_code, 403)
        self.assertEqual(self.call("marketing", "GET", "/marketing?" + query).status_code, 404)
        filing = self.call("manager", "GET", path)
        self.assertIn("36 matching properties", filing.text)
        self.assertIn("Next page", filing.text)
        token = re.search(r'name="csrf" value="([^"]+)', filing.text)[1]
        self.assertEqual(self.post("manager", path, token, [("revision", "1"), ("action", "start")]).status_code, 303)
        choices = [f"STG-P{i:03}" for i in range(1, 11)]
        fields = [("revision", "2"), ("action", "complete"), ("note", "Synthetic analysis"),
                  ("property_id", choices), ("score", [50] * 10), ("reason", ["Reason"] * 10),
                  ("weakness", ["Weakness"] * 10)]
        self.assertEqual(self.post("manager", path, token, fields[:-1]).status_code, 422)
        self.assertEqual(self.post("manager", path, token, fields).status_code, 303)
        self.assertEqual(self.post("manager", path, token, fields).status_code, 409)
        view = self.call("ceo", "GET", "/ceo?" + query)
        self.assertIn("Synthetic analysis", view.text)
        self.assertIn("Report #", view.text)
        self.assertIn("STG-P010", view.text)
        self.assertIn("organization.web_ops_complete", view.text)
        with self.sessions() as db:
            db.add(Tenant(bot_id="synthetic-bound-account", display_name="Test tenant",
                          environment="staging", owner_id=self.identities["manager"]["owner_id"]))
        self.assertEqual(self.call("manager", "GET", path).status_code, 403)

    def test_web_customer_visit_is_internal_and_idempotent(self):
        with self.sessions() as db:
            db.execute(update(members).where(members.c.id == self.people["b"]).values(
                kind="manager", unit_id="customer-relations", manager_id=self.ceo))
        ceo = self.call("ceo", "GET", "/ceo")
        token = re.search(r'name="csrf" value="([^"]+)', ceo.text)[1]
        created = self.post("ceo", "/ceo", token, [
            ("manager", self.people["b"]), ("title", "Synthetic visit"), ("reference", "MT-BG-CUSTOMER-01"),
            ("brief", "Record the synthetic request"), ("key", "d" * 32)])
        self.assertEqual(created.status_code, 303, created.text)
        query = created.headers["location"].split("?")[1]
        path = "/customer-relations?" + query
        view = self.call("b", "GET", path)
        self.assertIn("I am ready and consent", view.text)
        token = re.search(r'name="csrf" value="([^"]+)', view.text)[1]
        self.assertEqual(self.post("b", path, token, [("revision", "1"), ("action", "start")]).status_code, 303)
        self.assertEqual(self.post("b", path, token, [("revision", "2"), ("action", "reply"),
                                                    ("note", "Synthetic reply")]).status_code, 303)
        visit = [("revision", "3"), ("action", "visit"), ("date", "2099-01-01"),
                 ("time", "12:00"), ("consent", "yes")]
        self.assertEqual(self.post("b", path, token, visit).status_code, 303)
        self.assertEqual(self.post("b", path, token, visit).status_code, 409)
        self.assertEqual(self.post("b", path, token, [("revision", "4"), ("action", "complete"),
                                                    ("note", "Visit recorded")]).status_code, 303)
        with self.store.connect() as db:
            self.assertEqual(db.execute("select status,advisor_tenant_id from chat_central_visits").fetchall(),
                             [("pending_assignment", None)])
            self.assertEqual(db.execute("select count(*) from chat_central_visit_outbox").fetchone(), (0,))
        self.assertIn("Visit recorded", self.call("ceo", "GET", "/ceo?" + query).text)
