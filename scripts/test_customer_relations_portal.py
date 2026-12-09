import unittest
from datetime import datetime
from tempfile import NamedTemporaryFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import update
import hashlib

from core.customer_relations_portal import SessionStore, authorized, previous_tehran_day, redact
from apps.web import customer_relations_portal_routes as routes


class PortalTests(unittest.TestCase):
    def test_account_role_and_org_required(self):
        claims = {"iss": "https://id.test/realm", "sub": "manager-1",
                  "roles": ["CUSTOMER_RELATIONS_MANAGER"], "organizations": ["org:melketabriz"]}
        self.assertTrue(authorized(claims, issuer=claims["iss"], subject=claims["sub"]))
        self.assertFalse(authorized({**claims, "sub": "other"}, issuer=claims["iss"], subject=claims["sub"]))
        self.assertFalse(authorized({**claims, "organizations": ["org:other"]}, issuer=claims["iss"], subject=claims["sub"]))

    def test_direct_url_has_no_identity(self):
        # No token/cookie means the server-side session lookup cannot authenticate.
        self.assertIsNone(SessionStore().get(""))

    def test_redaction_and_tehran_previous_day(self):
        self.assertEqual(redact("تماس 09123456789 a@b.com"), "تماس [شماره حذف شد] [شناسه حذف شد]")
        start, end = previous_tehran_day(datetime.fromisoformat("2026-12-08T12:00:00+03:30"))
        self.assertEqual(end - start, 86400)

    def test_renew_revoke_and_absolute_expiration(self):
        store = SessionStore()
        token = store.create("manager-1", now=100)
        self.assertTrue(store.renew(token, now=200))
        self.assertEqual(store.get(token, now=200).expires_at, 86400 + 200)
        store.revoke(token)
        self.assertIsNone(store.get(token, now=201))
        token = store.create("manager-1", now=100)
        self.assertFalse(store.renew(token, now=100 + 30 * 86400))

    def test_http_oidc_gate(self):
        class FakeOIDC:
            issuer = expected_issuer = "https://issuer.test/realm"
            subject = expected_subject = "manager-1"
            identity = "manager-1"
            def authorization_url(self, state, nonce):
                return f"https://issuer.test/auth?state={state}&nonce={nonce}"
            def exchange(self, code, nonce):
                identity = self.identity
                return {"iss": self.issuer, "sub": identity,
                        "roles": ["CUSTOMER_RELATIONS_MANAGER"],
                        "organizations": ["org:melketabriz"] if identity == "manager-1" else ["org:other"]}, {
                            "access_token": "short-lived-test-token", "refresh_token": "server-only-test-refresh"}

        temp = NamedTemporaryFile(suffix=".sqlite3", delete=False)
        temp.close()
        old_engine = routes.engine
        test_engine = create_engine("sqlite:///" + temp.name)
        routes.engine = test_engine
        app = FastAPI()
        app.include_router(routes.router)
        app.state.customer_relations_oidc_provider = FakeOIDC()
        try:
            with TestClient(app) as client:
                anon_response = client.get("/customer/review-check", follow_redirects=False)
                self.assertEqual(anon_response.status_code, 401)
                login = client.get("/customer/login", follow_redirects=False)
                self.assertEqual(login.status_code, 302)
                self.assertIn("issuer.test/auth", login.headers["location"])
                self.assertEqual(client.get("/customer/callback?code=x&state=bad").status_code, 400)
                state = client.cookies["cr_oidc_state"]
                callback = client.get(f"/customer/callback?code=valid&state={state}", follow_redirects=False)
                self.assertEqual(callback.status_code, 303)
                self.assertEqual(client.get("/customer/review-check").status_code, 200)
                self.assertIn("دسترسی مدیر تأیید شد", client.get("/customer/review-check").text)
                self.assertNotIn("short-lived-test-token", str(client.cookies))
                self.assertNotIn("server-only-test-refresh", str(client.cookies))
                # Renewal is applied server-side on a subsequent authenticated request.
                self.assertEqual(client.get("/customer/review-check").status_code, 200)
                client.post("/customer/logout", follow_redirects=False)
                self.assertEqual(client.get("/customer/review-check").status_code, 401)

                expiring = TestClient(app)
                state = expiring.get("/customer/login", follow_redirects=False)
                oidc_state = expiring.cookies["cr_oidc_state"]
                expiring.get(f"/customer/callback?code=x&state={oidc_state}", follow_redirects=False)
                token = expiring.cookies["cr_portal_session"]
                with test_engine.begin() as conn:
                    conn.execute(update(routes._sessions).where(routes._sessions.c.token_hash == hashlib.sha256(token.encode()).hexdigest()).values(expires_at=0))
                self.assertEqual(expiring.get("/customer/review-check").status_code, 401)

                other = TestClient(app)
                fake = app.state.customer_relations_oidc_provider
                fake.identity = "other-manager"
                start = other.get("/customer/login", follow_redirects=False)
                state = other.cookies["cr_oidc_state"]
                rejected = other.get(f"/customer/callback?code=x&state={state}")
                self.assertEqual(rejected.status_code, 403)
                self.assertEqual(other.get("/customer/review-check").status_code, 401)
        finally:
            routes.engine = old_engine
            test_engine.dispose()
            import os
            os.unlink(temp.name)


if __name__ == "__main__":
    unittest.main()
