import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.web import org_core_routes as routes
from core.models import Owner
from core.org_core import ORG_ID, Organization, Role, migrate_org_core


class OrgCoreFixture:
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_engine("sqlite:///" + (Path(temp) / "isolated.sqlite").as_posix())
        self.addCleanup(engine.dispose)
        Owner.__table__.create(engine)
        migrate_org_core(engine)
        migrate_org_core(engine)

        @contextmanager
        def sessions():
            with Session(engine) as db, db.begin():
                yield db

        self.sessions = sessions
        self.enterContext(patch.object(routes, "session_scope", sessions))
        self.keys = {role: "synthetic-organization-test-only-" + role.value for role in Role}
        self.enterContext(patch.dict(os.environ, {
            "ADVISOR24_ORG_CORE_ENABLED": "1",
            "PROPERTY_LOOKUP_API_KEY": "legacy-test-key",
            **{f"ADVISOR24_ORG_TOKEN_{role}": key for role, key in self.keys.items()},
        }))
        app = FastAPI()
        app.include_router(routes.router)
        self.client = self.enterContext(TestClient(app))

    def bind_fixture(self):
        with self.sessions() as db:
            owner = Owner(username="synthetic-owner", password_hash="unused", role="owner", is_active=True)
            db.add(owner)
            db.flush()
            db.get(Organization, ORG_ID).owner_id = owner.id

    def request(self, method, path, role=None, **kwargs):
        headers = {"Authorization": "Bearer " + self.keys.get(role, role)} if role else {}
        return self.client.request(method, "/api/internal/org/v1" + path, headers=headers, **kwargs)

class OrgCoreTests(OrgCoreFixture, unittest.TestCase):
    def test_disabled_unbound_and_shared_key_denied(self):
        with patch.dict(os.environ, {"ADVISOR24_ORG_CORE_ENABLED": "0"}):
            self.assertEqual(self.request("GET", "/missions", Role.CEO).status_code, 404)
        self.assertEqual(self.request("GET", "/missions").status_code, 401)
        self.assertEqual(self.request("GET", "/missions", "legacy-test-key").status_code, 401)
        self.assertEqual(self.request("GET", "/missions", Role.CEO).status_code, 503)

    def test_workflow_and_cross_role_isolation(self):
        self.bind_fixture()
        payload = {"assignee": Role.FILING_MANAGER, "title": "Find files", "brief": "Synthetic data"}
        self.assertEqual(self.request("POST", "/missions", Role.MARKETING_MANAGER, json=payload).status_code, 403)
        result = self.request("POST", "/missions", Role.CEO, json=payload)
        self.assertEqual(result.status_code, 201, result.text)
        path = "/missions/" + result.json()["id"]
        for role in (Role.MARKETING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER):
            self.assertEqual(self.request("GET", path, role).status_code, 404)
            self.assertEqual(self.request("GET", "/missions", role).json()["items"], [])
        start = {"status": "running", "revision": 1}
        self.assertEqual(self.request("POST", path + "/progress", Role.CEO, json=start).status_code, 403)
        self.assertEqual(self.request("POST", path + "/progress", Role.FILING_MANAGER, json=start).status_code, 200)
        self.assertEqual(self.request("POST", path + "/progress", Role.FILING_MANAGER, json=start).status_code, 409)
        done = {"status": "completed", "revision": 2, "report": "Files found"}
        self.assertEqual(self.request("POST", path + "/progress", Role.FILING_MANAGER, json=done).status_code, 200)
        history = self.request("GET", path, Role.CEO).json()["history"]
        self.assertEqual([e["status"] for e in history], ["queued", "running", "completed"])
        self.assertEqual(history[-1]["report"], "Files found")

    def test_filing_read_only_and_no_chat_or_publish_endpoints(self):
        self.bind_fixture()
        with patch.object(routes, "_lookup_property", return_value=("found", {
            "code": "123", "price": 123, "phone": "private", "images": ["private"],
        })) as lookup:
            self.assertEqual(self.request("GET", "/properties/123", Role.MARKETING_MANAGER).status_code, 403)
            lookup.assert_not_called()
            self.assertEqual(self.request("GET", "/properties/123", Role.FILING_MANAGER).json(),
                             {"data": {"code": "123", "price": 123}})
        self.assertEqual(self.request("POST", "/properties/123", Role.FILING_MANAGER).status_code, 405)
        self.assertEqual(self.request("POST", "/publish", Role.FILING_MANAGER).status_code, 404)
        self.assertEqual(self.request("GET", "/conversations", Role.CUSTOMER_RELATIONS_MANAGER).status_code, 404)

    def test_filing_plan_accepts_variable_option_count(self):
        self.bind_fixture()
        result = self.request("POST", "/missions", Role.CEO, json={
            "assignee": Role.FILING_MANAGER, "title": "Variable filing set",
            "brief": "Review the supplied set without a fixed five-item cap",
            "filing": {"codes": ["101", "102", "103", "104", "105", "106"],
                       "priority": "normal", "deadline": "2099-01-01T00:00:00Z",
                       "acceptance_criteria": "Record evidence for every supplied code"}})
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()["filing"]["codes"],
                         ["101", "102", "103", "104", "105", "106"])

    def test_filing_mission_report_and_revision(self):
        from core.filing_review import CRITERIA

        self.bind_fixture()
        ceo, filing = Role.CEO, Role.FILING_MANAGER
        codes = ["123", "456", "789"]
        created = self.request("POST", "/missions", ceo, json={
            "assignee": filing, "title": "Filing review", "brief": "Review three fixture listings",
            "filing": {"codes": codes, "priority": "high", "deadline": "2099-01-01T00:00:00Z",
                       "acceptance_criteria": "Classify each code"},
        })
        self.assertEqual(created.status_code, 201, created.text)
        mission_id = created.json()["id"]
        path = "/missions/" + mission_id
        self.assertEqual(self.request("GET", "/missions", filing).json()["items"][0]["filing"]["codes"], codes)
        self.assertEqual(self.request("GET", path + "/properties", ceo).status_code, 403)

        def source_result(params, *, source):
            self.assertEqual(source["source_id"], "synthetic")
            return {"status": True, "data": [{"code": params["code"], "totalPrice": 123,
                    "description": "Synthetic detail 09123456789", "amenities": "Elevator",
                    "images": ["https://example.test/gallery.webp"], "isPublished": True}]}

        with patch("core.property_selection.delivery_source", return_value={
                "source_id": "synthetic", "source_version": "test"}) as source, patch(
                "bot.api_client._property_api_get", side_effect=source_result):
            self.assertEqual(self.request("GET", path + "/properties?code=999", filing).status_code, 404)
            batch = self.request("GET", path + "/properties?images=true", filing).json()["items"]
            self.assertEqual([item["code"] for item in batch], codes)
            self.assertEqual(batch[0]["specifications"]["price"], 123)
            self.assertNotIn("09123456789", batch[0]["specifications"]["description"])
            source.assert_called_with("tenant_001")
            evidence = {"123": {key: {"result": "acceptable", "reference": "fixture"} for key in CRITERIA},
                        "456": {}, "789": {"purchase_condition": {"result": "adverse", "reference": "fixture"}}}
            for version, revision in [(1, 1), (2, 4)]:
                self.assertEqual(self.request("POST", path + "/progress", filing,
                    json={"status": "running", "revision": revision}).status_code, 200)
                payload = {"revision": revision + 1, "evidence": evidence, "gaps": "Open checks", "advice": "Review"}
                self.assertEqual(self.request("POST", path + "/filing-report", ceo, json=payload).status_code, 403)
                report = self.request("POST", path + "/filing-report", filing, json=payload)
                self.assertEqual(report.status_code, 200, report.text)
                self.assertEqual(report.json()["mission_id"], mission_id)
                self.assertEqual(report.json()["version"], version)
                self.assertEqual(report.json()["counts"], {"ready": 1, "needs_review": 1, "do_not_recommend": 1})
                decision = "changes_requested" if version == 1 else "accepted"
                reviewed = self.request("POST", path + "/review", ceo, json={
                    "revision": revision + 2, "decision": decision, "feedback": "CEO feedback"})
                self.assertEqual(reviewed.status_code, 200, reviewed.text)
        history = self.request("GET", path, ceo).json()["history"]
        self.assertEqual([e["report"]["version"] for e in history if e["status"] == "completed"], [1, 2])
