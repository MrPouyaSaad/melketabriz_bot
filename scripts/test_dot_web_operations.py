import os
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode

from sqlalchemy import update

from scripts import test_org_hierarchy
from apps.web import dot_operations
from core.ai_chat_schema import migrate
from core.ai_chat_store import ChatStore
from core.models import Tenant
from core.org_hierarchy import members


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
