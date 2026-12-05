import os
import contextlib
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from apps.web import dot_console, main as web, org_hierarchy_routes as hierarchy
from core.models import AdminAudit, Owner, Tenant
from core.org_core import Mission, MissionContract, ORG_ID, Role
from core.org_hierarchy import members, mission_access
from scripts.test_org_core import OrgCoreFixture
from scripts import bind_staging_hierarchy_ceo as binder


class HierarchyTests(OrgCoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bind_fixture()
        self.enterContext(patch.dict(os.environ, {
            "ADVISOR24_DOT_CONSOLE_ENABLED": "1", "ADVISOR24_ORG_HIERARCHY_ENABLED": "1",
            "BOT_ENVIRONMENT": "staging", "WEB_HOST": "127.0.0.1",
            "DATABASE_URL": "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging",
        }))
        self.enterContext(patch.object(hierarchy, "session_scope", self.sessions))
        self.enterContext(patch.object(dot_console, "session_scope", self.sessions))
        self.enterContext(patch.object(web, "session_scope", self.sessions))
        self.enterContext(patch.object(web, "record_log"))
        self.identities = {}
        self.enterContext(patch.object(hierarchy.security, "read_session", side_effect=self.identities.get))
        self.enterContext(patch.object(web, "read_session", side_effect=self.identities.get))
        migration = Path("deploy/migrations/20261205_0001_org_hierarchy.sql").read_text(encoding="utf-8")
        with self.sessions() as db:
            AdminAudit.__table__.create(db.connection())
            for statement in migration.split(";"):
                if statement.strip():
                    db.connection().exec_driver_sql(statement)
            for name in ("ceo", "manager", "a", "b", "marketing"):
                role = "dot_ceo" if name == "ceo" else "dot_member"
                account = Owner(username=name, role=role, password_hash="fixture")
                db.add(account)
                db.flush()
                self.identities[name] = {"owner_id": account.id, "role": role}
            self.ceo = "a" * 32
            db.execute(insert(members).values(id=self.ceo, organization_id=ORG_ID,
                       account_id=self.identities["ceo"]["owner_id"], display_name="CEO",
                       kind="ceo", position="CEO", active=True))
        # Use the real production-shaped app without firing startup/database hooks.
        self.console = TestClient(web.app, base_url="http://127.0.0.1", client=("127.0.0.1", 1))
        self.addCleanup(self.console.close)

    def call(self, identity, method, path, **kwargs):
        self.console.cookies.set(dot_console.COOKIE, identity)
        headers = {"Origin": "http://127.0.0.1", "X-Dot-Console": "1", **kwargs.pop("headers", {})}
        return self.console.request(method, "/dot-console" + path, headers=headers, **kwargs)

    def structure(self):
        path = "/organization/units/initialize"
        self.assertEqual(len(self.call("ceo", "POST", path).json()["created"]), 6)
        self.assertEqual(self.call("ceo", "POST", path).json()["created"], [])
        result = {}
        for name, kind, department in (("manager", "manager", "filing"), ("a", "specialist", "filing"),
                                       ("b", "specialist", "filing"), ("marketing", "manager", "marketing-content")):
            added = self.call("ceo", "POST", "/organization/members", json={
                "account_id": self.identities[name]["owner_id"], "display_name": name, "kind": kind,
                "unit_id": department, "manager_id": self.ceo if kind == "manager" else result["manager"],
                "position": name})
            self.assertEqual(added.status_code, 201, added.text)
            self.assertEqual(self.call("ceo", "POST", "/organization/members", json={
                "account_id": self.identities[name]["owner_id"], "display_name": name, "kind": kind,
                "unit_id": department, "manager_id": self.ceo if kind == "manager" else result["manager"],
                "position": name}).status_code, 409)
            result[name] = added.json()["id"]
        return result

    def test_scoped_report_and_mission_visibility(self):
        ids = self.structure()
        manager = self.call("manager", "GET", "/organization/chart").json()
        self.assertEqual({row["id"] for row in manager["members"]}, {ids["manager"], ids["a"], ids["b"]})
        self.assertEqual(self.call("manager", "GET", "/organization/chart?unit_id=marketing-content").status_code, 403)
        self.assertEqual(len(self.call("ceo", "GET", "/organization/chart").json()["units"]), 6)
        self.assertIn("Organization Management", self.call("ceo", "GET", "/organization").text)
        with self.sessions() as db:
            mission = Mission(organization_id=ORG_ID, assignee=Role.FILING_MANAGER, title="Synthetic", brief="Fixture")
            db.add(mission)
            db.flush()
            mission_id = mission.id
            db.execute(insert(mission_access).values(mission_id=mission.id, member_id=ids["a"]))
            db.add(MissionContract(mission_id=mission_id, actor=Role.CEO, request_key="dotbridge-scope-fixture",
                                   fingerprint="fixture", details={}))
        endpoint = "/organization/missions/" + mission_id
        self.assertEqual(self.call("a", "GET", endpoint).status_code, 200)
        self.assertEqual(self.call("b", "GET", endpoint).status_code, 404)
        self.assertEqual(self.call("marketing", "GET", endpoint).status_code, 404)
        self.assertEqual(self.call("manager", "GET", endpoint).status_code, 200)
        self.assertEqual(self.call("ceo", "GET", endpoint).status_code, 200)
        self.assertEqual(self.call("a", "GET", "/missions").status_code, 401)
        self.assertEqual(self.call("ceo", "GET", "/missions/" + mission_id).status_code, 404)
        self.assertFalse(any(item["id"] == mission_id for item in self.call("ceo", "GET", "/missions").json()["items"]))
        for role in Role:
            self.assertEqual(self.request("GET", "/missions/" + mission_id, role).status_code, 404)
            self.assertFalse(any(item["id"] == mission_id for item in self.request("GET", "/missions", role).json()["items"]))
        self.assertEqual(self.request("GET", f"/missions/{mission_id}/properties", Role.FILING_MANAGER).status_code, 404)
        self.assertEqual(self.request("POST", f"/missions/{mission_id}/progress", Role.FILING_MANAGER,
                                      json={"revision": 1, "status": "running"}).status_code, 404)
        self.assertEqual(self.request("POST", f"/missions/{mission_id}/filing-report", Role.FILING_MANAGER,
                                      json={"revision": 1, "evidence": {}, "gaps": "None", "advice": "Wait"}).status_code, 404)
        self.assertEqual(self.request("POST", f"/missions/{mission_id}/review", Role.CEO,
                                      json={"revision": 1, "decision": "accepted", "feedback": "Test"}).status_code, 404)
        self.assertEqual(self.request("GET", f"/missions/{mission_id}/file-candidates",
                                      Role.FILING_MANAGER).status_code, 404)
        self.console.cookies.set(web.SESSION_COOKIE, "a")
        self.assertEqual(self.console.get("/api/me").status_code, 401)
        with patch.dict(os.environ, {"ADVISOR24_ORG_HIERARCHY_ENABLED": "0"}):
            self.assertEqual(self.request("GET", "/missions/" + mission_id, Role.FILING_MANAGER).status_code, 404)

    def test_structure_writes_require_ceo_origin_and_valid_ancestry(self):
        ids = self.structure()
        path = "/organization/members/" + ids["manager"] + "/manager"
        self.assertEqual(self.call("ceo", "POST", path, json={"manager_id": ids["a"]}).status_code, 422)
        self.assertEqual(self.call("a", "POST", path, json={"manager_id": self.ceo},
                                   headers={"X-Role": "CEO"}).status_code, 403)
        path = "/organization/members/" + ids["a"] + "/manager"
        self.assertEqual(self.call("ceo", "POST", path, json={"manager_id": ids["a"]}).status_code, 422)
        self.assertEqual(self.call("ceo", "POST", path, json={"manager_id": ids["marketing"]},
                                   headers={"Origin": "https://example.test"}).status_code, 403)
        self.assertEqual(self.call("ceo", "POST", path, json={"manager_id": ids["marketing"]}).json()["unit_id"],
                         "marketing-content")
        self.assertEqual(self.call("ceo", "PUT", "/organization/units/filing",
                                   json={"name": "Filing", "active": False}).status_code, 409)
        self.assertEqual(self.call("ceo", "POST", f"/organization/members/{ids['a']}/deactivate").status_code, 200)
        self.assertEqual(self.call("a", "GET", "/organization/chart").status_code, 403)
        with self.sessions() as db:
            actions = db.scalars(select(AdminAudit.action).where(AdminAudit.action.like("organization.%"))).all()
        self.assertEqual(actions.count("organization.unit_created"), 6)
        self.assertIn("organization.manager_changed", actions)
        self.assertIn("organization.member_deactivated", actions)

    def test_production_and_disabled_are_hidden(self):
        for env in ({"BOT_ENVIRONMENT": "production"}, {"ADVISOR24_ORG_HIERARCHY_ENABLED": "0"}):
            with patch.dict(os.environ, env):
                self.assertEqual(self.call("ceo", "GET", "/organization/chart").status_code, 404)

    def test_bind_refuses_arbitrary_dot_ceo_even_in_staging(self):
        with self.sessions() as db:
            Tenant.__table__.create(db.connection())
            key = self.identities["ceo"]["owner_id"]
        with (patch.dict(os.environ, {"PGPASSFILE": "/etc/advisor24-staging/app.pgpass"}),
              patch.object(binder, "session_scope", self.sessions),
              patch("sys.argv", ["bind", "--ceo-account-id", str(key)]),
              contextlib.redirect_stderr(io.StringIO()) as stderr):
            with self.assertRaises(SystemExit):
                binder.main()
            self.assertIn("existing active Staging Dot CEO", stderr.getvalue())
            with self.sessions() as db:
                db.get(Owner, key).username = "staging-dot-ceo"
            with contextlib.redirect_stdout(io.StringIO()):
                binder.main()
            with self.sessions() as db:
                db.add(Tenant(bot_id="synthetic-bound-tenant", owner_id=key, display_name="Synthetic"))
            with self.assertRaises(SystemExit):
                binder.main()
            with patch.dict(os.environ, {"BOT_ENVIRONMENT": "production"}):
                with self.assertRaises(SystemExit):
                    binder.main()
            self.assertIn("Staging database and app passfile required", stderr.getvalue())
