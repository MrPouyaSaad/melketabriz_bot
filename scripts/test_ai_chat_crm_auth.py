"""Acceptance tests for AI Chat CRM panel authentication (isolated env).

The CRM panels use internal username/password accounts stored in SQLite.
This suite uses synthetic test accounts only. The fake OIDC provider is kept
for the strict panel config, JWT helper and realm template checks.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import secrets
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update

from ai_chat.web.ai_chat_crm_auth_app import create_app
from ai_chat.core.ai_chat_crm_accounts import AccountRepository, InternalAuthService, subject_for
from ai_chat.core.ai_chat_crm_auth import (
    CRM_REALM,
    EVENT_ACCOUNT_CREATED,
    EVENT_ACCOUNT_DISABLED,
    EVENT_LOGIN_FAILURE,
    EVENT_LOGIN_SUCCESS,
    EVENT_LOGOUT,
    EVENT_ROLE_CHANGED,
    EVENT_SECURITY_SETTINGS_CHANGED,
    EVENT_SESSION_REVOKED,
    EVENT_UNAUTHORIZED_ACCESS,
    ROLE_ADVISOR,
    ROLE_MANAGER,
    ROLE_SUPER_ADMIN,
    AuthConfigError,
    AuthError,
    AuthRepository,
    OIDCClient,
    OIDCError,
    _decrypt,
    sessions_table,
    build_panel_config,
    record_security_event,
    roles_from_claims,
    verify_jwt,
)
from ai_chat.core.ai_chat_crm_authorization import (
    AdvisorInvitationContract,
    CaseResource,
    CustomerResource,
    authorize_case_access,
    authorize_customer_access,
    can,
    can_assign_role,
    require_role_assignment,
    validate_advisor_invitation,
)
from scripts.ai_chat_crm_keycloak import (
    REALM_NAME,
    TEMPLATE_PATH,
    load_template,
    realm_plan,
    render_realm,
)

TEST_FERNET_KEY = Fernet.generate_key().decode()
SENSITIVE_CLIENT_SECRETS = {
    "YMExLWFpLWNoYXQtY3JtLXRlc3QtbWFuYWdlci1zZWNyZXQ": "manager-secret",
}
MANAGER_SECRET = "test-manager-secret-do-not-print"
ADVISOR_SECRET = "test-advisor-secret-do-not-print"
SUPERADMIN_SECRET = "test-superadmin-secret-do-not-print"


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class FakeOIDCState:
    def __init__(self):
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.private_key.public_key().public_numbers()
        self.jwk = {
            "kty": "RSA",
            "kid": "test-key-1",
            "use": "sig",
            "alg": "RS256",
            "n": _b64(public.n.to_bytes((public.n.bit_length() + 7) // 8, "big")),
            "e": _b64(public.e.to_bytes((public.e.bit_length() + 7) // 8, "big")),
        }
        self.clients = {
            "advisor24-ai-chat-crm-manager": {
                "secret": MANAGER_SECRET,
                "redirect_uri": "https://axis-m4.advisor24.ir/auth/callback",
            },
            "advisor24-ai-chat-crm-advisor": {
                "secret": ADVISOR_SECRET,
                "redirect_uri": "https://orbit-c9.advisor24.ir/auth/callback",
            },
            "advisor24-ai-chat-crm-superadmin": {
                "secret": SUPERADMIN_SECRET,
                "redirect_uri": "https://nexus-k7.advisor24.ir/auth/callback",
            },
        }
        self.accounts = {
            "manager-1": {"username": "manager1", "roles": [ROLE_MANAGER], "active": True},
            "advisor-1": {"username": "advisor1", "roles": [ROLE_ADVISOR], "active": True},
            "advisor-2": {"username": "advisor2", "roles": [ROLE_ADVISOR], "active": True},
            "other-role-1": {"username": "other1", "roles": ["OTHER_ROLE"], "active": True},
            "dual-role-1": {"username": "dual1", "roles": [ROLE_MANAGER, ROLE_ADVISOR], "active": True},
            "super-1": {"username": "super1", "roles": [ROLE_SUPER_ADMIN], "active": True},
        }
        self.codes: dict[str, dict] = {}
        self.access_tokens: dict[str, dict] = {}
        self.refresh_tokens: dict[str, dict] = {}
        self.fail_authorize = False
        self.next_account = "manager-1"
        self.access_ttl = 300

    def sign(self, claims: dict) -> str:
        header = {"alg": "RS256", "typ": "JWT", "kid": "test-key-1"}
        head = _b64(json.dumps(header, separators=(",", ":")).encode())
        body = _b64(json.dumps(claims, separators=(",", ":")).encode())
        signature = self.private_key.sign(f"{head}.{body}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{_b64(signature)}"

    def issue_tokens(self, client_id: str, subject: str, nonce: str | None) -> dict:
        account = self.accounts[subject]
        now = int(time.time())
        claims = {
            "iss": None,
            "aud": [client_id],
            "azp": client_id,
            "sub": subject,
            "preferred_username": account["username"],
            "realm_access": {"roles": list(account["roles"])},
            "iat": now,
            "exp": now + self.access_ttl,
        }
        base = claims["iss"]
        access_claims = {**claims, "iss": base, "typ": "Bearer", "jti": secrets.token_hex(8)}
        id_claims = {**claims, "iss": base, "typ": "ID", "jti": secrets.token_hex(8)}
        if nonce:
            id_claims["nonce"] = nonce
        # Phase 10: super-admin tokens must carry MFA proof (amr=otp).
        if "AI_CHAT_CRM_SUPER_ADMIN" in account["roles"]:
            claims["amr"] = ["otp"]
            access_claims["amr"] = ["otp"]
            id_claims["amr"] = ["otp"]
        access = self.sign(access_claims)
        id_token = self.sign(id_claims)
        refresh = "rt_" + secrets.token_urlsafe(32)
        family = secrets.token_hex(8)
        self.access_tokens[access] = {
            "claims": access_claims,
            "client_id": client_id,
            "family": family,
            "expires_at": now + self.access_ttl,
        }
        self.refresh_tokens[refresh] = {
            "subject": subject,
            "client_id": client_id,
            "used": False,
            "revoked": False,
            "family": family,
            "expires_at": now + 3600,
        }
        return {
            "access_token": access,
            "id_token": id_token,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": self.access_ttl,
        }

    def introspect(self, token: str, client_id: str) -> dict:
        entry = self.access_tokens.get(token)
        if not entry:
            return {"active": False}
        account = self.accounts.get(entry["claims"]["sub"])
        family_revoked = any(
            item["family"] == entry["family"] and item["revoked"]
            for item in self.refresh_tokens.values()
        )
        if (
            entry["client_id"] != client_id
            or not account
            or not account["active"]
            or family_revoked
            or entry["expires_at"] <= time.time()
        ):
            return {"active": False}
        return {**entry["claims"], "active": True, "token_type": "Bearer"}


class FakeOIDCHandler(BaseHTTPRequestHandler):
    state: FakeOIDCState
    issuer: str

    def log_message(self, format, *args):  # noqa: A002
        return

    def _send(self, status: int, payload=None, *, location: str | None = None, content_type="application/json"):
        body = b""
        if payload is not None:
            body = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode() if length else ""
        parsed = parse_qs(raw)
        return {key: values[0] for key, values in parsed.items()}

    def _client_valid(self, form: dict) -> tuple[str, str] | None:
        client_id = form.get("client_id", "")
        client = self.state.clients.get(client_id)
        if not client or form.get("client_secret") != client["secret"]:
            return None
        return client_id, client["secret"]

    def do_GET(self):  # noqa: N802
        parts = urlsplit(self.path)
        if parts.path == f"/realms/{CRM_REALM}/.well-known/openid-configuration":
            base = self.issuer.rsplit("/realms/", 1)[0]
            self._send(
                200,
                {
                    "issuer": self.issuer,
                    "authorization_endpoint": base + f"/realms/{CRM_REALM}/protocol/openid-connect/auth",
                    "token_endpoint": base + f"/realms/{CRM_REALM}/protocol/openid-connect/token",
                    "jwks_uri": base + f"/realms/{CRM_REALM}/protocol/openid-connect/certs",
                    "introspection_endpoint": base + f"/realms/{CRM_REALM}/protocol/openid-connect/token/introspect",
                    "revocation_endpoint": base + f"/realms/{CRM_REALM}/protocol/openid-connect/revoke",
                    "end_session_endpoint": base + f"/realms/{CRM_REALM}/protocol/openid-connect/logout",
                },
            )
            return
        if parts.path == f"/realms/{CRM_REALM}/protocol/openid-connect/certs":
            self._send(200, {"keys": [self.state.jwk]})
            return
        if parts.path == f"/realms/{CRM_REALM}/protocol/openid-connect/auth":
            query = {key: values[0] for key, values in parse_qs(parts.query).items()}
            client_id = query.get("client_id", "")
            client = self.state.clients.get(client_id)
            redirect_uri = query.get("redirect_uri", "")
            state = query.get("state", "")
            valid = bool(
                client
                and redirect_uri == client["redirect_uri"]
                and query.get("response_type") == "code"
                and query.get("code_challenge_method") == "S256"
                and query.get("code_challenge")
                and query.get("nonce")
                and state
            )
            if not valid or self.state.fail_authorize:
                separator = "&" if "?" in redirect_uri else "?"
                self._send(302, location=f"{redirect_uri}{separator}error=access_denied&state={state}", content_type="text/plain")
                return
            account = self.state.accounts.get(self.state.next_account)
            if not account or not account["active"]:
                self._send(404, {"error": "unknown_account"})
                return
            code = "code_" + secrets.token_urlsafe(24)
            self.state.codes[code] = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": query["code_challenge"],
                "nonce": query["nonce"],
                "subject": self.state.next_account,
                "expires_at": time.time() + 120,
                "used": False,
            }
            separator = "&" if "?" in redirect_uri else "?"
            self._send(
                302,
                location=f"{redirect_uri}{separator}code={code}&state={state}",
                content_type="text/plain",
            )
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self):  # noqa: N802
        parts = urlsplit(self.path)
        if parts.path == f"/realms/{CRM_REALM}/protocol/openid-connect/token":
            form = self._json_body()
            if not self._client_valid(form):
                self._send(401, {"error": "invalid_client"})
                return
            client_id = form["client_id"]
            grant = form.get("grant_type")
            if grant == "authorization_code":
                code = self.state.codes.get(form.get("code", ""))
                verifier = form.get("code_verifier", "")
                if (
                    not code
                    or code["used"]
                    or code["expires_at"] <= time.time()
                    or code["client_id"] != client_id
                    or code["redirect_uri"] != form.get("redirect_uri")
                    or _b64(hashlib.sha256(verifier.encode()).digest()) != code["code_challenge"]
                ):
                    self._send(400, {"error": "invalid_grant"})
                    return
                code["used"] = True
                tokens = self.state.issue_tokens(client_id, code["subject"], code["nonce"])
                self._send(200, tokens)
                return
            if grant == "refresh_token":
                refresh = self.state.refresh_tokens.get(form.get("refresh_token", ""))
                if (
                    not refresh
                    or refresh["used"]
                    or refresh["revoked"]
                    or refresh["client_id"] != client_id
                    or refresh["expires_at"] <= time.time()
                ):
                    self._send(400, {"error": "invalid_grant"})
                    return
                account = self.state.accounts.get(refresh["subject"])
                if not account or not account["active"]:
                    self._send(400, {"error": "invalid_grant"})
                    return
                refresh["used"] = True
                tokens = self.state.issue_tokens(client_id, refresh["subject"], None)
                self._send(200, tokens)
                return
            self._send(400, {"error": "unsupported_grant_type"})
            return
        if parts.path == f"/realms/{CRM_REALM}/protocol/openid-connect/token/introspect":
            form = self._json_body()
            if not self._client_valid(form):
                self._send(401, {"error": "invalid_client"})
                return
            self._send(200, self.state.introspect(form.get("token", ""), form["client_id"]))
            return
        if parts.path == f"/realms/{CRM_REALM}/protocol/openid-connect/revoke":
            form = self._json_body()
            if not self._client_valid(form):
                self._send(401, {"error": "invalid_client"})
                return
            token = form.get("token", "")
            entry = self.state.refresh_tokens.get(token)
            family = entry["family"] if entry else None
            if family:
                for item in self.state.refresh_tokens.values():
                    if item["family"] == family:
                        item["revoked"] = True
            self._send(200, "")
            return
        self._send(404, {"error": "not_found"})


class FakeOIDCServer:
    def __init__(self):
        self.state = FakeOIDCState()
        handler = type("BoundHandler", (FakeOIDCHandler,), {"state": self.state})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.issuer = f"{self.base}/realms/{CRM_REALM}"
        handler.issuer = self.issuer
        self.state.accounts["manager-1"]["issuer"] = self.issuer
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        # patch issue claims to use real issuer
        original_issue = self.state.issue_tokens

        def issue(client_id, subject, nonce):
            account = self.state.accounts[subject]
            now = int(time.time())
            base_claims = {
                "iss": self.issuer,
                "aud": [client_id],
                "azp": client_id,
                "sub": subject,
                "preferred_username": account["username"],
                "realm_access": {"roles": list(account["roles"])},
                "iat": now,
                "exp": now + self.state.access_ttl,
            }
            access_claims = {**base_claims, "typ": "Bearer", "jti": secrets.token_hex(8)}
            id_claims = {**base_claims, "typ": "ID", "jti": secrets.token_hex(8)}
            if nonce:
                id_claims["nonce"] = nonce
            if "AI_CHAT_CRM_SUPER_ADMIN" in account["roles"]:
                access_claims["amr"] = ["otp"]
                id_claims["amr"] = ["otp"]
            access = self.state.sign(access_claims)
            id_token = self.state.sign(id_claims)
            refresh = "rt_" + secrets.token_urlsafe(32)
            family = secrets.token_hex(8)
            self.state.access_tokens[access] = {
                "claims": access_claims,
                "client_id": client_id,
                "family": family,
                "expires_at": now + self.state.access_ttl,
            }
            self.state.refresh_tokens[refresh] = {
                "subject": subject,
                "client_id": client_id,
                "used": False,
                "revoked": False,
                "family": family,
                "expires_at": now + 3600,
            }
            return {
                "access_token": access,
                "id_token": id_token,
                "refresh_token": refresh,
                "token_type": "Bearer",
                "expires_in": self.state.access_ttl,
            }

        self.state.issue_tokens = issue  # type: ignore[method-assign]
        _ = original_issue

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


MANAGER_PASSWORD = "ManagerLocalTest1!"
ADVISOR_PASSWORD = "AdvisorLocalTest1!"
SUPERADMIN_PASSWORD = "SuperAdminLocalTest1!"
ACCOUNTS = {
    "manager-1": ("manager1", MANAGER_PASSWORD, ROLE_MANAGER),
    "manager-2": ("manager2", MANAGER_PASSWORD, ROLE_MANAGER),
    "advisor-1": ("advisor1", ADVISOR_PASSWORD, ROLE_ADVISOR),
    "advisor-2": ("advisor2", ADVISOR_PASSWORD, ROLE_ADVISOR),
    "super-1": ("super1", SUPERADMIN_PASSWORD, ROLE_SUPER_ADMIN),
}


class AuthTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.idp = FakeOIDCServer()
        cls.prefix = "test_" + secrets.token_hex(6)

    @classmethod
    def tearDownClass(cls):
        cls.idp.close()

    def setUp(self):
        self.tmpdir = Path(self._tmp())
        self.engine = create_engine("sqlite:///" + (self.tmpdir / "auth.sqlite3").as_posix())
        self.repo = AuthRepository(self.engine)
        self.accounts_repo = AccountRepository(self.engine, self.repo)
        self.account_ids = {}
        for key, (username, password, role) in ACCOUNTS.items():
            account, _plain = self.accounts_repo.create_with_password(
                username=username, password=password, role=role, now=1700000000)
            self.account_ids[key] = int(account["id"])
        self.env = {
            "BOT_ENVIRONMENT": "test",
            "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": TEST_FERNET_KEY,
            "AI_CHAT_CRM_MANAGER_OIDC_ISSUER": self.idp.issuer,
            "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-manager",
            "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_SECRET": MANAGER_SECRET,
            "AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI": "https://axis-m4.advisor24.ir/auth/callback",
            "AI_CHAT_CRM_ADVISOR_OIDC_ISSUER": self.idp.issuer,
            "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-advisor",
            "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_SECRET": ADVISOR_SECRET,
            "AI_CHAT_CRM_ADVISOR_OIDC_REDIRECT_URI": "https://orbit-c9.advisor24.ir/auth/callback",
        }
        self.env.update({
            "AI_CHAT_CRM_SUPERADMIN_OIDC_ISSUER": self.idp.issuer,
            "AI_CHAT_CRM_SUPERADMIN_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-superadmin",
            "AI_CHAT_CRM_SUPERADMIN_OIDC_CLIENT_SECRET": SUPERADMIN_SECRET,
            "AI_CHAT_CRM_SUPERADMIN_OIDC_REDIRECT_URI": "https://nexus-k7.advisor24.ir/auth/callback",
        })
        self.manager_app = create_app("manager", repository=self.repo, env=self.env)
        self.advisor_app = create_app("advisor", repository=self.repo, env=self.env)
        self.superadmin_app = create_app("superadmin", repository=self.repo, env=self.env)
        self.ip_counter = 0

    def tearDown(self):
        self.engine.dispose()
        for item in self.tmpdir.glob("*"):
            item.unlink(missing_ok=True)
        self.tmpdir.rmdir()

    def _tmp(self) -> str:
        import tempfile

        return tempfile.mkdtemp(prefix="aiccrm_auth_")

    def client(self, app, host="axis-m4.advisor24.ir"):
        return TestClient(app, base_url=f"https://{host}", raise_server_exceptions=False)

    def next_ip(self) -> str:
        self.ip_counter += 1
        return f"198.51.100.{self.ip_counter}"

    def account_id(self, account="manager-1"):
        return self.account_ids[account]

    def subject(self, account="manager-1"):
        return subject_for(self.account_id(account))

    def perform_login(self, client, account="manager-1", *, ip=None, expect_status=200):
        username, password, _role = ACCOUNTS[account]
        ip = ip or self.next_ip()
        result = client.post(
            "/api/auth/login",
            json={"username": username, "password": password},
            headers={"X-Forwarded-For": ip},
        )
        self.assertEqual(result.status_code, expect_status)
        return result

    def set_cookie_header(self, response, name):
        matches = [value for value in response.headers.get_list("set-cookie") if value.startswith(name + "=")]
        return matches[0] if matches else ""

    def session_cookies(self, client):
        return {cookie.name: cookie.value for cookie in client.cookies.jar}

def _origins_patch(self, host="axis-m4.advisor24.ir"):
    return {"Origin": f"https://{host}"}


class ConfigurationAndTemplateTests(AuthTestBase):
    def test_panel_config_is_strict_and_fail_closed(self):
        self.assertEqual(build_panel_config("manager", self.env).client_id, "advisor24-ai-chat-crm-manager")
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", {})
        self.assertEqual(build_panel_config("superadmin", self.env).client_id, "advisor24-ai-chat-crm-superadmin")
        with self.assertRaises(AuthConfigError):
            build_panel_config("superadmin", {})
        bad = dict(self.env)
        bad["AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI"] = "https://axis-m4.advisor24.ir/auth/*"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)
        bad = dict(self.env)
        bad["AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI"] = "https://evil.example/auth/callback"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)
        bad = dict(self.env)
        bad["AI_CHAT_CRM_MANAGER_OIDC_ISSUER"] = self.idp.base + "/realms/advisor24"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)
        bad = dict(self.env)
        bad["AI_CHAT_CRM_MANAGER_ALLOWED_ORIGINS"] = "*"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)
        bad = dict(self.env)
        bad["AI_CHAT_CRM_MANAGER_ALLOWED_ORIGINS"] = "https://evil.example"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)
        # Plain HTTP is accepted only in test environment on loopback.
        bad = dict(self.env)
        bad["BOT_ENVIRONMENT"] = "production"
        with self.assertRaises(AuthConfigError):
            build_panel_config("manager", bad)

    def test_realm_template_is_secret_free_and_complete(self):
        template = load_template(TEMPLATE_PATH)
        raw = TEMPLATE_PATH.read_text(encoding="utf-8")
        for secret in (MANAGER_SECRET, ADVISOR_SECRET, SUPERADMIN_SECRET):
            self.assertNotIn(secret, raw)
        self.assertEqual(template["realm"], REALM_NAME)
        self.assertEqual(template["users"], [])
        self.assertFalse(template["registrationAllowed"])
        self.assertTrue(template["bruteForceProtected"])
        self.assertTrue(template["revokeRefreshToken"])
        self.assertEqual(template["refreshTokenMaxReuse"], 0)
        self.assertEqual(template["otpPolicyType"], "totp")
        self.assertTrue(template["eventsEnabled"])
        self.assertIn("length(12)", template["passwordPolicy"])
        self.assertEqual(
            {role["name"] for role in template["roles"]["realm"]},
            {ROLE_SUPER_ADMIN, ROLE_MANAGER, ROLE_ADVISOR},
        )
        actions = {item["alias"]: item for item in template["requiredActions"]}
        self.assertTrue(actions["CONFIGURE_TOTP"]["enabled"])
        self.assertTrue(actions["CONFIGURE_TOTP"]["defaultAction"])
        clients = {item["clientId"]: item for item in template["clients"]}
        self.assertEqual(
            set(clients),
            {
                "advisor24-ai-chat-crm-manager",
                "advisor24-ai-chat-crm-advisor",
                "advisor24-ai-chat-crm-superadmin",
            },
        )
        self.assertTrue(clients["advisor24-ai-chat-crm-superadmin"]["enabled"])
        self.assertTrue(clients["advisor24-ai-chat-crm-superadmin"]["standardFlowEnabled"])
        for name, client in clients.items():
            self.assertFalse(client["publicClient"])
            self.assertEqual(client["attributes"]["pkce.code.challenge.method"], "S256")
            self.assertFalse(client["implicitFlowEnabled"])
            self.assertFalse(client["directAccessGrantsEnabled"])
            self.assertTrue(all("*" not in uri for uri in client["redirectUris"]))
            self.assertTrue(all(not origin.endswith("*") and "*" not in origin for origin in client["webOrigins"]))
        self.assertEqual(clients["advisor24-ai-chat-crm-manager"]["redirectUris"], ["https://axis-m4.advisor24.ir/auth/callback"])
        self.assertEqual(clients["advisor24-ai-chat-crm-advisor"]["redirectUris"], ["https://orbit-c9.advisor24.ir/auth/callback"])
        self.assertEqual(clients["advisor24-ai-chat-crm-superadmin"]["redirectUris"], ["https://nexus-k7.advisor24.ir/auth/callback"])
        self.assertEqual(
            {item["client"]: item["roles"] for item in template["scopeMappings"]},
            {
                "advisor24-ai-chat-crm-manager": [ROLE_MANAGER],
                "advisor24-ai-chat-crm-advisor": [ROLE_ADVISOR],
                "advisor24-ai-chat-crm-superadmin": [ROLE_SUPER_ADMIN],
            },
        )
        for client in clients.values():
            role_mapper = next(
                (item for item in client["protocolMappers"] if item["name"] == "ai-chat-crm-realm-roles"),
                None,
            )
            self.assertIsNotNone(role_mapper)
            self.assertEqual(role_mapper["config"]["claim.name"], "realm_access.roles")
            self.assertEqual(role_mapper["config"]["id.token.claim"], "true")
            self.assertEqual(role_mapper["config"]["access.token.claim"], "true")
        env = {
            "AI_CHAT_CRM_MANAGER_CLIENT_SECRET": "m-secret",
            "AI_CHAT_CRM_ADVISOR_CLIENT_SECRET": "a-secret",
            "AI_CHAT_CRM_SUPERADMIN_CLIENT_SECRET": "s-secret",
        }
        rendered = render_realm(template, env)
        self.assertEqual(rendered["clients"][0]["secret"], "m-secret")
        with self.assertRaises(ValueError):
            render_realm(template, {})
        plan_text = json.dumps(realm_plan(template))
        self.assertNotIn("m-secret", plan_text)
        self.assertNotIn("__AI_CHAT_CRM", plan_text)


class AuthenticationFlowTests(AuthTestBase):
    def test_valid_manager_login_and_session_isolation_attributes(self):
        client = self.client(self.manager_app)
        result = self.perform_login(client, "manager-1")
        self.assertEqual(result.json().get("panel"), "manager")
        self.assertEqual(result.json().get("username"), "manager1")
        set_cookies = result.headers.get_list("set-cookie")
        session_cookie = self.set_cookie_header(result, "aiccrm_manager_session")
        csrf_cookie = self.set_cookie_header(result, "aiccrm_manager_csrf")
        self.assertIn("aiccrm_manager_session=", session_cookie)
        self.assertIn("HttpOnly", session_cookie)
        if os.environ.get("AI_CHAT_CRM_REQUIRE_SECURE_COOKIE"):
            self.assertIn("Secure", session_cookie)
        self.assertIn("SameSite=lax", session_cookie)
        self.assertNotIn("Domain=", session_cookie)
        self.assertIn("Path=/", session_cookie)
        self.assertIn("Path=/", csrf_cookie)
        self.assertNotIn("Domain=", csrf_cookie)
        if os.environ.get("AI_CHAT_CRM_REQUIRE_SECURE_COOKIE"):
            self.assertIn("Secure", csrf_cookie)
        self.assertNotIn("HttpOnly", csrf_cookie)
        # No OIDC flow cookies or tokens are ever set.
        flow_names = [item.split("=", 1)[0] for item in set_cookies if item.startswith("aiccrm_manager_")]
        self.assertFalse(any(name.endswith("_state") for name in flow_names))
        all_cookie_text = " ".join(set_cookies)
        self.assertNotIn(TEST_FERNET_KEY, all_cookie_text)
        self.assertNotIn("eyJ", all_cookie_text)
        session = client.get("/api/auth/session")
        self.assertEqual(session.status_code, 200)
        body = session.json()
        self.assertEqual(body["panel"], "manager")
        self.assertEqual(body["role"], ROLE_MANAGER)
        self.assertEqual(body["subject"], self.subject("manager-1"))
        self.assertEqual(body["username"], "manager1")
        self.assertNotIn("access_token", body)
        self.assertNotIn("refresh_token", body)
        self.assertEqual(client.get("/api/manager/access-check").status_code, 200)
        rows = self.repo.find_audit(event=EVENT_LOGIN_SUCCESS)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["username"], "manager1")
        self.assertNotIn("eyJ", rows[0]["detail_json"])
        # Session token is stored only as a hash; ciphertext rows stay empty.
        with self.engine.begin() as conn:
            row = conn.execute(select(sessions_table)).mappings().first()
        raw_session = self.session_cookies(client)["aiccrm_manager_session"]
        self.assertNotEqual(row["session_hash"], raw_session)
        self.assertNotIn(raw_session, json.dumps(dict(row), default=str))
        self.assertNotIn("eyJ", row["access_token_ciphertext"])
        self.assertNotIn("eyJ", row["refresh_token_ciphertext"])
        self.assertEqual(row["access_token_ciphertext"], "")
        self.assertEqual(row["refresh_token_ciphertext"], "")
        self.assertEqual(row["panel"], "manager")
        # Legacy OIDC callback no longer performs a token exchange.
        callback = client.get("/auth/callback?code=abc&state=wrong", follow_redirects=False)
        self.assertEqual(callback.status_code, 302)
        self.assertEqual(callback.headers["location"], "/login")

    def test_valid_advisor_login_and_panel_boundaries(self):
        advisor = self.client(self.advisor_app, "orbit-c9.advisor24.ir")
        self.perform_login(advisor, "advisor-1")
        session = advisor.get("/api/auth/session")
        self.assertEqual(session.status_code, 200)
        self.assertEqual(session.json()["role"], ROLE_ADVISOR)
        self.assertEqual(session.json()["subject"], self.subject("advisor-1"))
        self.assertEqual(advisor.get("/api/advisor/access-check").status_code, 200)
        # Manager endpoint does not exist on the advisor application.
        self.assertEqual(advisor.get("/api/manager/access-check").status_code, 404)
        # Copy advisor's cookie value into manager panel cookie name: rejected.
        advisor_token = self.session_cookies(advisor)["aiccrm_advisor_session"]
        manager = self.client(self.manager_app, "axis-m4.advisor24.ir")
        manager.cookies.set("aiccrm_manager_session", advisor_token)
        self.assertEqual(manager.get("/api/auth/session").status_code, 401)
        self.assertEqual(manager.get("/api/manager/access-check").status_code, 401)
        # Advisor account cannot log in through the manager panel.
        manager2 = self.client(self.manager_app, "axis-m4.advisor24.ir")
        self.perform_login(manager2, "advisor-1", expect_status=401)
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(manager2))
        events = self.repo.find_audit(event=EVENT_LOGIN_FAILURE)
        self.assertTrue(events)
        self.assertIn("invalid_credentials", events[-1]["detail_json"])

    def test_wrong_password_and_legacy_oidc_callback_rejected(self):
        client = self.client(self.manager_app)
        bad = client.post(
            "/api/auth/login",
            json={"username": "manager1", "password": "wrong-password"},
            headers={"X-Forwarded-For": self.next_ip()},
        )
        self.assertEqual(bad.status_code, 401)
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(client))
        self.assertTrue(self.repo.find_audit(event=EVENT_LOGIN_FAILURE))
        # Unknown username gets the same generic rejection.
        unknown = client.post(
            "/api/auth/login",
            json={"username": "no-such-user", "password": MANAGER_PASSWORD},
            headers={"X-Forwarded-For": self.next_ip()},
        )
        self.assertEqual(unknown.status_code, 401)
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(client))
        # Invalid request body is rejected.
        invalid = client.post(
            "/api/auth/login",
            content="not-json",
            headers={"Content-Type": "text/plain", "X-Forwarded-For": self.next_ip()},
        )
        self.assertEqual(invalid.status_code, 400)
        # The removed OIDC callback just redirects to the login page.
        callback = client.get("/auth/callback?code=abc&state=wrong", follow_redirects=False)
        self.assertEqual(callback.status_code, 302)
        self.assertEqual(callback.headers["location"], "/login")
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(client))

    def test_no_session_and_invalid_tokens_rejected(self):
        client = self.client(self.manager_app)
        for path in ("/api/auth/session", "/api/auth/me", "/api/manager/access-check"):
            self.assertEqual(client.get(path).status_code, 401)
        self.assertEqual(client.post("/api/auth/logout").status_code, 401)
        client.cookies.set("aiccrm_manager_session", "ps1_not-a-real-session")
        self.assertEqual(client.get("/api/auth/session").status_code, 401)
        events = self.repo.find_audit(event=EVENT_UNAUTHORIZED_ACCESS)
        self.assertTrue(any("missing_or_invalid_session" in item["detail_json"] for item in events))

    def test_expired_and_wrong_audience_tokens_rejected_and_session_expiry(self):
        # Direct JWT validation helper rules (used by external tooling) stay strict.
        config = build_panel_config("manager", self.env)
        oidc = OIDCClient(config, env=self.env)
        now = int(time.time())
        base_claims = {
            "iss": self.idp.issuer,
            "aud": ["advisor24-ai-chat-crm-manager"],
            "azp": "advisor24-ai-chat-crm-manager",
            "sub": "manager-1",
            "iat": now,
            "exp": now + 300,
            "nonce": "n1",
            "realm_access": {"roles": [ROLE_MANAGER]},
        }
        jwks = [self.idp.state.jwk]
        token = self.idp.state.sign(base_claims)
        self.assertEqual(verify_jwt(token, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-manager", nonce="n1", now=now)["sub"], "manager-1")
        with self.assertRaises(OIDCError):
            verify_jwt(token, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-advisor", now=now)
        with self.assertRaises(OIDCError):
            verify_jwt(token, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-manager", nonce="wrong", now=now)
        expired = self.idp.state.sign({**base_claims, "iat": now - 600, "exp": now - 1})
        with self.assertRaises(OIDCError):
            verify_jwt(expired, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-manager", now=now)
        tampered = token[:-3] + ("aaa" if not token.endswith("aaa") else "bbb")
        with self.assertRaises(OIDCError):
            verify_jwt(tampered, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-manager", now=now)
        alg_none = _b64(json.dumps({"alg": "none", "kid": "test-key-1"}).encode()) + "." + _b64(json.dumps(base_claims).encode()) + "."
        with self.assertRaises(OIDCError):
            verify_jwt(alg_none, jwks=jwks, issuer=self.idp.issuer, audience="advisor24-ai-chat-crm-manager", now=now)
        # Advisor client cannot validate manager-client ID token (audience mismatch).
        advisor_config = build_panel_config("advisor", self.env)
        advisor_oidc = OIDCClient(advisor_config, env=self.env)
        with self.assertRaises(OIDCError):
            advisor_oidc.verify_id_token(token)
        # Stored session expiry is enforced server-side.
        client = self.client(self.manager_app)
        self.perform_login(client, "manager-1")
        with self.engine.begin() as conn:
            conn.execute(update(sessions_table).values(expires_at=int(time.time()) - 1))
        self.assertEqual(client.get("/api/auth/session").status_code, 401)
        # Idle expiry is enforced server-side too.
        client2 = self.client(self.manager_app)
        self.perform_login(client2, "manager-1")
        self.assertEqual(client2.get("/api/auth/session").status_code, 200)
        with self.engine.begin() as conn:
            conn.execute(update(sessions_table).values(idle_expires_at=int(time.time()) - 1))
        self.assertEqual(client2.get("/api/auth/session").status_code, 401)
        # A fresh login replaces the previous session token (old cookie replay fails).
        client3 = self.client(self.manager_app)
        self.perform_login(client3, "manager-1")
        old_cookie = self.session_cookies(client3)["aiccrm_manager_session"]
        self.perform_login(client3, "manager-1")
        new_cookie = self.session_cookies(client3)["aiccrm_manager_session"]
        self.assertNotEqual(old_cookie, new_cookie)
        replay = self.client(self.manager_app)
        replay.cookies.set("aiccrm_manager_session", old_cookie)
        self.assertEqual(replay.get("/api/auth/session").status_code, 401)

    def test_invalid_role_and_role_revocation(self):
        # Accounts of another panel role cannot log in.
        manager = self.client(self.manager_app)
        self.perform_login(manager, "advisor-1", expect_status=401)
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(manager))
        self.perform_login(self.client(self.manager_app), "super-1", expect_status=401)
        advisor = self.client(self.advisor_app, "orbit-c9.advisor24.ir")
        self.perform_login(advisor, "manager-2", expect_status=401)
        self.assertNotIn("aiccrm_advisor_session", self.session_cookies(advisor))
        self.perform_login(advisor, "super-1", expect_status=401)
        super_client = self.client(self.superadmin_app, "nexus-k7.advisor24.ir")
        self.perform_login(super_client, "manager-1", expect_status=401)
        self.perform_login(super_client, "advisor-1", expect_status=401)
        # Role changed after login: existing session fails closed.
        client = self.client(self.manager_app)
        self.perform_login(client, "manager-1")
        self.assertEqual(client.get("/api/manager/access-check").status_code, 200)
        self.accounts_repo.set_role(self.account_id("manager-1"), ROLE_ADVISOR, int(time.time()))
        self.assertEqual(client.get("/api/manager/access-check").status_code, 401)
        self.assertEqual(client.get("/api/auth/session").status_code, 401)
        self.assertTrue(self.repo.find_audit(event=EVENT_SESSION_REVOKED) or self.repo.find_audit(event=EVENT_UNAUTHORIZED_ACCESS))

    def test_superadmin_panel_login_and_role_isolation(self):
        super_client = self.client(self.superadmin_app, "nexus-k7.advisor24.ir")
        self.assertEqual(super_client.get("/api/superadmin/access-check").status_code, 401)
        self.assertEqual(super_client.get("/api/auth/session").status_code, 401)
        fresh = self.client(self.superadmin_app, "nexus-k7.advisor24.ir")
        panel_resp = fresh.get("/panel", follow_redirects=False)
        self.assertIn(panel_resp.status_code, (302, 303))
        # Manager/advisor accounts cannot log in to the superadmin panel.
        self.perform_login(super_client, "manager-1", expect_status=401)
        self.assertIn(super_client.get("/api/superadmin/access-check").status_code, (401, 403))
        # Manager has no super-admin route on its own app.
        manager = self.client(self.manager_app)
        self.perform_login(manager, "manager-1")
        self.assertEqual(manager.get("/api/superadmin/access-check").status_code, 404)
        # Super-admin account logs in and uses only its own panel.
        super_ok = self.client(self.superadmin_app, "nexus-k7.advisor24.ir")
        self.perform_login(super_ok, "super-1")
        session = super_ok.get("/api/auth/session")
        self.assertEqual(session.status_code, 200)
        self.assertEqual(session.json()["role"], ROLE_SUPER_ADMIN)
        self.assertEqual(super_ok.get("/api/superadmin/access-check").status_code, 200)
        self.perform_login(self.client(self.manager_app), "super-1", expect_status=401)

    def test_superadmin_mfa_required(self):
        from ai_chat.core.ai_chat_crm_auth import authorize_panel_role
        self.assertFalse(authorize_panel_role("superadmin", {"realm_access": {"roles": [ROLE_SUPER_ADMIN]}}))
        self.assertTrue(authorize_panel_role("superadmin", {"realm_access": {"roles": [ROLE_SUPER_ADMIN]}, "amr": ["otp"]}))
        self.assertTrue(authorize_panel_role("manager", {"realm_access": {"roles": [ROLE_MANAGER]}}))

    def test_logout_csrf_and_cors(self):
        client = self.client(self.manager_app)
        self.perform_login(client, "manager-1")
        session_cookie = self.session_cookies(client)["aiccrm_manager_session"]
        csrf = self.session_cookies(client)["aiccrm_manager_csrf"]
        # Missing CSRF rejected, session remains valid.
        self.assertEqual(client.post("/api/auth/logout").status_code, 403)
        self.assertEqual(client.get("/api/auth/session").status_code, 200)
        # Wrong origin rejected.
        self.assertEqual(
            client.post(
                "/api/auth/logout",
                headers={"X-CSRF-Token": csrf, "Origin": "https://evil.example"},
            ).status_code,
            403,
        )
        # Cross-site fetch metadata rejected.
        self.assertEqual(
            client.post(
                "/api/auth/logout",
                headers={"X-CSRF-Token": csrf, "Sec-Fetch-Site": "cross-site"},
            ).status_code,
            403,
        )
        # Wrong CSRF token rejected.
        self.assertEqual(
            client.post("/api/auth/logout", headers={"X-CSRF-Token": "wrong"}).status_code,
            403,
        )
        # Correct CSRF and allowed origin accepted.
        response = client.post(
            "/api/auth/logout",
            headers={"X-CSRF-Token": csrf, "Origin": "https://axis-m4.advisor24.ir"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("aiccrm_manager_session=", self.set_cookie_header(response, "aiccrm_manager_session"))
        self.assertIn("Max-Age=0", self.set_cookie_header(response, "aiccrm_manager_session"))
        self.assertTrue(self.repo.find_audit(event=EVENT_LOGOUT))
        # Replay of the old session cookie is rejected.
        replay = self.client(self.manager_app)
        replay.cookies.set("aiccrm_manager_session", session_cookie)
        replay.cookies.set("aiccrm_manager_csrf", csrf)
        self.assertEqual(replay.get("/api/auth/session").status_code, 401)
        # CORS preflight allows only the exact panel origin.
        preflight = self.client(self.manager_app).options(
            "/api/auth/session",
            headers={
                "Origin": "https://axis-m4.advisor24.ir",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-CSRF-Token",
            },
        )
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), "https://axis-m4.advisor24.ir")
        allowed = self.client(self.manager_app).options(
            "/api/auth/logout",
            headers={"Origin": "https://orbit-c9.advisor24.ir", "Access-Control-Request-Method": "POST"},
        )
        self.assertNotEqual(allowed.headers.get("access-control-allow-origin"), "https://orbit-c9.advisor24.ir")
        self.assertIn(allowed.status_code, (400, 403))

    def test_session_revocation_and_account_disable(self):
        client = self.client(self.manager_app)
        self.perform_login(client, "manager-1")
        self.assertEqual(client.get("/api/auth/session").status_code, 200)
        # Server-side revocation by subject.
        service = InternalAuthService(
            "manager", self.accounts_repo, self.repo,
            allowed_origins=("https://axis-m4.advisor24.ir",))
        count = service.revoke_subject_sessions(self.subject("manager-1"), reason="admin_revoked")
        self.assertGreaterEqual(count, 1)
        self.assertEqual(client.get("/api/auth/session").status_code, 401)
        self.assertTrue(self.repo.find_audit(event=EVENT_SESSION_REVOKED))
        # Disable account: active session rejected on next request.
        client2 = self.client(self.manager_app)
        self.perform_login(client2, "manager-1")
        self.assertEqual(client2.get("/api/auth/session").status_code, 200)
        self.accounts_repo.set_enabled(self.account_id("manager-1"), False, int(time.time()))
        self.assertEqual(client2.get("/api/auth/session").status_code, 401)
        # Logging in with a disabled account is rejected with the generic error.
        disabled_client = self.client(self.manager_app)
        self.perform_login(disabled_client, "manager-1", expect_status=401)
        self.assertNotIn("aiccrm_manager_session", self.session_cookies(disabled_client))

    def test_failed_login_rate_limit(self):
        client = self.client(self.manager_app)
        ip = "203.0.113.77"
        headers = {"X-Forwarded-For": ip}
        for _ in range(5):
            response = client.post(
                "/api/auth/login",
                json={"username": "manager1", "password": "wrong-password"},
                headers=headers,
            )
            self.assertEqual(response.status_code, 401)
        blocked = client.post(
            "/api/auth/login",
            json={"username": "manager1", "password": MANAGER_PASSWORD},
            headers=headers,
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertTrue(self.repo.login_blocked("manager", ip))
        events = [item for item in self.repo.find_audit(event=EVENT_LOGIN_FAILURE) if item["outcome"] == "blocked"]
        self.assertTrue(events)
        # Another address is unaffected.
        other_ip = self.client(self.manager_app)
        ok = other_ip.post(
            "/api/auth/login",
            json={"username": "manager1", "password": MANAGER_PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.78"},
        )
        self.assertEqual(ok.status_code, 200)

    def test_audit_events_and_no_secrets_in_logs(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            client = self.client(self.manager_app)
            self.perform_login(client, "manager-1")
            csrf = self.session_cookies(client)["aiccrm_manager_csrf"]
            client.post(
                "/api/auth/logout",
                headers={"X-CSRF-Token": csrf, "Origin": "https://axis-m4.advisor24.ir"},
            )
            self.repo.record_audit(
                event=EVENT_SECURITY_SETTINGS_CHANGED,
                outcome="success",
                panel="manager",
                actor_subject="manager-1",
                detail={
                    "password": "super-secret-password",
                    "access_token": "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.signature",
                    "refresh_token": "rt_secret_value",
                    "client_secret": MANAGER_SECRET,
                    "safe": "ok",
                },
            )
            for event in (
                EVENT_ACCOUNT_CREATED,
                EVENT_ROLE_CHANGED,
                EVENT_ACCOUNT_DISABLED,
                EVENT_SESSION_REVOKED,
                EVENT_UNAUTHORIZED_ACCESS,
                EVENT_LOGIN_FAILURE,
            ):
                record_security_event(self.repo, event, outcome="success", panel="manager", subject="advisor-1")
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        logged = stream.getvalue()
        audit_text = json.dumps(self.repo.find_audit())
        for forbidden in (
            MANAGER_SECRET,
            MANAGER_PASSWORD,
            ADVISOR_PASSWORD,
            SUPERADMIN_PASSWORD,
            "super-secret-password",
            "rt_secret_value",
            "eyJhbGciOiJSUzI1NiJ9",
            "code_",
        ):
            if forbidden == "code_":
                continue
            self.assertNotIn(forbidden, logged)
            self.assertNotIn(forbidden, audit_text)
        self.assertIn("[redacted]", audit_text)
        detail_row = [
            item for item in self.repo.find_audit(event=EVENT_SECURITY_SETTINGS_CHANGED)
        ][0]
        detail = json.loads(detail_row["detail_json"])
        self.assertEqual(detail["password"], "[redacted]")
        self.assertEqual(detail["access_token"], "[redacted]")
        self.assertEqual(detail["refresh_token"], "[redacted]")
        self.assertEqual(detail["client_secret"], "[redacted]")
        self.assertEqual(detail["safe"], "ok")
        for event in (
            EVENT_ACCOUNT_CREATED,
            EVENT_ROLE_CHANGED,
            EVENT_ACCOUNT_DISABLED,
            EVENT_SESSION_REVOKED,
            EVENT_UNAUTHORIZED_ACCESS,
            EVENT_LOGIN_FAILURE,
        ):
            self.assertTrue(self.repo.find_audit(event=event))

class AuthorizationContractTests(AuthTestBase):
    def _context(self, subject, role, panel="manager"):
        from ai_chat.core.ai_chat_crm_auth import SessionContext

        return SessionContext(
            session_hash="h",
            panel=panel,
            subject=subject,
            username=subject,
            role=role,
            expires_at=1,
            idle_expires_at=1,
        )

    def test_role_permissions_and_panel_access(self):
        manager = self._context("manager-1", ROLE_MANAGER, "manager")
        advisor = self._context("advisor-1", ROLE_ADVISOR, "advisor")
        self.assertTrue(can(manager, "customers.manage"))
        self.assertTrue(can(manager, "advisors.manage"))
        self.assertFalse(can(manager, "panel.superadmin.access"))
        self.assertTrue(can(advisor, "customers.read_assigned"))
        self.assertFalse(can(advisor, "customers.manage"))
        self.assertFalse(can(advisor, "advisors.manage"))
        self.assertFalse(can(advisor, "roles.assign_advisor"))
        self.assertTrue(can(ROLE_SUPER_ADMIN, "panel.superadmin.access"))

    def test_resource_level_customer_and_case_contract(self):
        manager = self._context("manager-1", ROLE_MANAGER, "manager")
        advisor = self._context("advisor-1", ROLE_ADVISOR, "advisor")
        other_advisor = self._context("advisor-2", ROLE_ADVISOR, "advisor")
        customer = CustomerResource("c-1", assigned_advisor_subject="advisor-1")
        case = CaseResource("case-1", customer_id="c-1", assigned_advisor_subject="advisor-1")
        self.assertTrue(authorize_customer_access(manager, customer, "manage"))
        self.assertTrue(authorize_customer_access(advisor, customer, "read"))
        self.assertFalse(authorize_customer_access(other_advisor, customer, "read"))
        self.assertFalse(authorize_customer_access(advisor, CustomerResource("c-2", None), "read"))
        self.assertFalse(authorize_customer_access(advisor, customer, "manage"))
        self.assertTrue(authorize_case_access(manager, case, "refer"))
        self.assertTrue(authorize_case_access(advisor, case, "read"))
        self.assertFalse(authorize_case_access(other_advisor, case, "read"))
        self.assertFalse(authorize_case_access(advisor, CaseResource("case-2", "c-2", "advisor-2"), "read"))
        self.assertFalse(authorize_case_access(advisor, case, "refer"))
        self.assertFalse(authorize_customer_access(ROLE_SUPER_ADMIN, customer, "read"))

    def test_role_escalation_prevention(self):
        manager = self._context("manager-1", ROLE_MANAGER, "manager")
        advisor = self._context("advisor-1", ROLE_ADVISOR, "advisor")
        self.assertTrue(can_assign_role(manager, ROLE_ADVISOR))
        self.assertFalse(can_assign_role(manager, ROLE_MANAGER))
        self.assertFalse(can_assign_role(manager, ROLE_SUPER_ADMIN))
        self.assertFalse(can_assign_role(manager, "unknown"))
        self.assertFalse(can_assign_role(advisor, ROLE_ADVISOR))
        self.assertFalse(can_assign_role(advisor, ROLE_MANAGER))
        self.assertFalse(can_assign_role(advisor, ROLE_SUPER_ADMIN))
        with self.assertRaises(AuthError):
            require_role_assignment(manager, ROLE_SUPER_ADMIN)
        with self.assertRaises(AuthError):
            require_role_assignment(advisor, ROLE_ADVISOR)

    def test_advisor_invitation_contract_for_future_phase(self):
        token_hash = hashlib.sha256(b"one-time-token").hexdigest()
        expires = datetime.now(timezone.utc) + timedelta(hours=1)
        contract = validate_advisor_invitation(
            advisor_username="advisor.new",
            role=ROLE_ADVISOR,
            bale_user_id="123456789",
            one_time_token_hash=token_hash,
            expires_at=expires,
        )
        self.assertIsInstance(contract, AdvisorInvitationContract)
        self.assertEqual(contract.role, ROLE_ADVISOR)
        self.assertEqual(contract.panel_url, "https://orbit-c9.advisor24.ir/")
        with self.assertRaises(ValueError):
            validate_advisor_invitation(
                advisor_username="advisor.new",
                role=ROLE_MANAGER,
                bale_user_id="123456789",
                one_time_token_hash=token_hash,
                expires_at=expires,
            )
        with self.assertRaises(ValueError):
            validate_advisor_invitation(
                advisor_username="advisor.new",
                role=ROLE_ADVISOR,
                bale_user_id="123456789",
                one_time_token_hash=token_hash,
                expires_at=expires,
                permanent_password="secret",
            )
        with self.assertRaises(ValueError):
            validate_advisor_invitation(
                advisor_username="advisor.new",
                role=ROLE_ADVISOR,
                bale_user_id="not-numeric",
                one_time_token_hash=token_hash,
                expires_at=expires,
            )
        with self.assertRaises(ValueError):
            validate_advisor_invitation(
                advisor_username="advisor.new",
                role=ROLE_ADVISOR,
                bale_user_id="123456789",
                one_time_token_hash=token_hash,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=25),
            )


class SuperadminSalesPanelTests(AuthTestBase):
    """Sale files registered in AI Chat must be visible and assignable in the
    superadmin panel (isolated SQLite; synthetic accounts only)."""

    def test_superadmin_sales_section_assign_and_stage(self):
        import sqlite3
        from unittest.mock import patch
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient as _TC
        from ai_chat.web.ai_chat_app import app as chat_app
        from ai_chat.web import ai_chat_routes as chat_routes
        from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
        from ai_chat.core.ai_chat_store import ChatStore
        from ai_chat.core.ai_chat_flow import new_state, transition, sale_request_payload, REGION_CONFIRM
        from ai_chat.core.ai_chat_crm_data import CRMData
        from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
        from core.central_customer import CentralCRM

        chat_path = self.tmpdir / "chat-sales.sqlite3"
        store = ChatStore(chat_path)
        migrate(chat_path, target=len(MIGRATIONS))
        crm = CentralCRM(store)
        state = new_state("conv-sa")
        answers = ["می‌خوام فروش انجام بدم", "آپارتمان مسکونی", "فوری",
                   "رشدیه", "۱۲۵ متر دوخوابه", "4.5 میلیارد"]
        for index, answer in enumerate(answers, 1):
            state, _ = transition(state, answer, input_id=f"sa{index}")
        payload = sale_request_payload(state)
        with patch.object(chat_app.state, "ai_chat_public_owner", lambda row: True, create=True), \
             patch.object(chat_routes, "store", return_value=store), \
             patch.object(chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()), \
             patch.object(chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)), \
             patch.dict(os.environ, {"ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                                     "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0"}):
            with _TC(chat_app, headers={"X-AI-Chat": "1"}) as client:
                client.get("/ai-chat/session")
                token = client.cookies.get("advisor24_org_chat_session")
                self.assertEqual(client.post("/ai-chat/contact",
                                             json={"name": "فروشنده تست", "mobile": "09121230000"}).status_code, 200)
                for purpose in ("advisor_share", "phone_contact", "viewing"):
                    self.assertEqual(client.post("/ai-chat/organization/consent",
                                                 json={"purpose": purpose, "version": "melketabriz-visit-v1",
                                                       "grant": True}).status_code, 200)
        sale = crm.save_sale_request(token, payload)
        self.assertTrue(sale["qualified"])

        env = {**self.env, "AI_CHAT_DB_PATH": str(chat_path)}
        sa_app = create_app("superadmin", repository=self.repo, env=env)
        subject = self.subject("advisor-1")
        AdvisorRepository(self.engine).create({
            "first_name": "مشاور", "last_name": "فروش", "mobile": "09120000000",
            "username": "saleadv", "keycloak_subject": subject, "status": "active",
            "created_by_subject": self.subject("manager-1"),
            "created_at": 1700000000, "updated_at": 1700000000,
        })
        CRMData(self.engine, env=env).link_owner("advisor", subject, 7, 1700000000, arm_tenant_id=11)

        client = self.client(sa_app, "nexus-k7.advisor24.ir")
        self.perform_login(client, "super-1")
        csrf = self.session_cookies(client)["aiccrm_superadmin_csrf"]
        headers = {"X-CSRF-Token": csrf, "Origin": "https://nexus-k7.advisor24.ir"}

        listing = client.get("/api/superadmin/sections/sales")
        self.assertEqual(listing.status_code, 200, listing.text)
        items = listing.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["sale_id"], sale["id"])
        self.assertEqual(items[0]["sale"]["sell_area"], "رشدیه")

        assigned = client.post(f"/api/superadmin/sales/{sale['id']}/assign",
                               json={"advisor_username": "saleadv"}, headers=headers)
        self.assertEqual(assigned.status_code, 200, assigned.text)
        with sqlite3.connect(chat_path) as db:
            row = db.execute("SELECT status, advisor_tenant_id FROM chat_central_sale_requests WHERE id=?",
                             (sale["id"],)).fetchone()
        db.close()
        self.assertEqual(row, ("assigned", 11))
        # Repeating the same assignment is idempotent, not an error.
        again = client.post(f"/api/superadmin/sales/{sale['id']}/assign",
                            json={"advisor_username": "saleadv"}, headers=headers)
        self.assertEqual(again.status_code, 200, again.text)

        staged = client.post(f"/api/superadmin/sales/{sale['id']}/stage",
                             json={"stage": "contacted"}, headers=headers)
        self.assertEqual(staged.status_code, 200, staged.text)
        bad = client.post(f"/api/superadmin/sales/{sale['id']}/stage",
                          json={"stage": "not_a_stage"}, headers=headers)
        self.assertEqual(bad.status_code, 400)
        listing = client.get("/api/superadmin/sections/sales")
        self.assertEqual(listing.json()["items"][0]["workflow_status"], "contacted")


class PanelLoginExperienceTests(AuthTestBase):
    def test_all_three_panel_logins_have_password_reveal_toggle(self):
        for app, host in (
            (self.manager_app, "axis-m4.advisor24.ir"),
            (self.advisor_app, "orbit-c9.advisor24.ir"),
            (self.superadmin_app, "nexus-k7.advisor24.ir"),
        ):
            response = self.client(app, host).get("/login")
            self.assertEqual(response.status_code, 200, response.text[:300])
            html = response.text
            self.assertIn('class="pw-eye" type="button" data-for="lp"', html)
            self.assertIn('data-for="lnp"', html)
            self.assertIn('data-for="lcp"', html)
            self.assertIn("document.querySelectorAll('.pw-eye')", html)
            self.assertIn("input.type=show?'text':'password'", html)

    def test_activation_page_has_password_reveal_toggle(self):
        page = (Path(__file__).resolve().parents[1] / "ai_chat/panels/advisor/activate.html")
        html = page.read_text(encoding="utf-8")
        self.assertIn('class="pw-eye" type="button" data-for="p"', html)
        self.assertIn("input.type=show?'text':'password'", html)

    def test_panel_session_thirty_days(self):
        from ai_chat.core.ai_chat_crm_auth import SESSION_IDLE_SECONDS, SESSION_TTL_SECONDS

        self.assertEqual(SESSION_TTL_SECONDS, 30 * 24 * 60 * 60)
        self.assertEqual(SESSION_IDLE_SECONDS, SESSION_TTL_SECONDS)
        client = self.client(self.manager_app)
        result = self.perform_login(client, "manager-1")
        for path in ("/", "/login"):
            response = client.get(path, follow_redirects=False)
            self.assertEqual(response.headers.get("location"), "/panel")
        self.assertIn("Max-Age=2592000", self.set_cookie_header(result, "aiccrm_manager_session"))
        with self.engine.begin() as conn:
            row = conn.execute(select(sessions_table)).mappings().first()
        self.assertIsNotNone(row)
        self.assertEqual(int(row["expires_at"]), int(row["idle_expires_at"]))
        self.assertGreaterEqual(int(row["expires_at"]) - int(row["created_at"]), 30 * 24 * 60 * 60 - 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
