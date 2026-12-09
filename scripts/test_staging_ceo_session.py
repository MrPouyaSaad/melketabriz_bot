import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.web import dot_console, org_hierarchy_routes as hierarchy
from core import db as database, security
from core.models import AdminAudit, Owner, PanelSession
from scripts.test_org_hierarchy import HierarchyTests

read_real_session = security.read_session


class CEOSessionTests(HierarchyTests):
    def test_fixed_lifetime_and_browser_cookie(self):
        ceo_id = self.identities["ceo"]["owner_id"]
        with self.sessions() as db:
            PanelSession.__table__.create(db.connection(), checkfirst=True)
            db.get(Owner, ceo_id).username = "staging-dot-ceo"
        origin = "https://" + dot_console.CLOUD_HOST
        headers = {"Origin": origin, "X-Dot-Console": "1"}
        app = FastAPI()
        app.include_router(dot_console.router)
        app.include_router(hierarchy.router)
        client = TestClient(app, base_url=origin, client=("127.0.0.1", 1))
        self.addCleanup(client.close)
        with (patch.dict(os.environ, {"ADVISOR24_DOT_CLOUD_ENABLED": "1"}),
              patch.object(database, "session_scope", self.sessions),
              patch.object(hierarchy.security, "read_session", side_effect=read_real_session),
              patch.object(security, "verify_password", return_value=True)):
            def login(username):
                return client.post("/dot-console/login", headers=headers,
                                   json={"username": username, "password": "fixture"})

            other = login("manager")
            self.assertEqual(other.status_code, 200)
            self.assertIn("Max-Age=3600", other.headers["set-cookie"])
            first = login("staging-dot-ceo")
            self.assertEqual(first.status_code, 200)
            cookie = first.headers["set-cookie"]
            for flag in ("Max-Age=2592000", "Secure", "HttpOnly", "SameSite=strict"):
                self.assertIn(flag, cookie)
            path = "/dot-console/organization/chart"
            with self.sessions() as db:
                session = db.scalar(select(PanelSession).where(PanelSession.owner_id == ceo_id))
                self.assertAlmostEqual((session.expires_at - session.created_at).total_seconds(),
                                       2592000, delta=1)
                session.created_at -= timedelta(minutes=61)
                session.expires_at -= timedelta(minutes=61)
                unchanged_expiry = session.expires_at
            read = client.get(path)
            self.assertEqual(read.status_code, 200)
            self.assertNotIn("set-cookie", read.headers)
            with self.sessions() as db:
                session = db.scalar(select(PanelSession).where(PanelSession.owner_id == ceo_id))
                self.assertEqual(session.expires_at, unchanged_expiry)
                audit = db.scalars(select(AdminAudit).where(AdminAudit.owner_id == ceo_id)
                                   .order_by(AdminAudit.id)).all()
                self.assertEqual(len([item for item in audit if item.action == "dot_console.login"]), 1)
                self.assertEqual(audit[0].detail.split("session_ref=")[1],
                                 audit[-1].detail.split("session_ref=")[1])
                session.created_at = datetime.now(timezone.utc) - timedelta(days=30)
                session.expires_at = session.created_at + timedelta(days=30)
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(login("staging-dot-ceo").status_code, 200)
            old_cookie = client.cookies.get(dot_console.COOKIE)
            self.assertEqual(client.post("/dot-console/logout", headers=headers).status_code, 200)
            self.assertEqual(client.get(path, headers={"Cookie": f"{dot_console.COOKIE}={old_cookie}"}).status_code, 401)
            self.assertEqual(login("staging-dot-ceo").status_code, 200)
            with self.sessions() as db:
                db.get(Owner, ceo_id).is_active = False
            self.assertEqual(client.get(path).status_code, 401)
