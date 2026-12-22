"""Authentication, session isolation and audit primitives for AI Chat CRM.

Phase 03 provides the server-side authentication infrastructure only. Each
panel is a separate ASGI application with its own OIDC client, host-only
cookie, server-side session record and role. The super-admin panel is
intentionally unavailable (fail closed).

No access token, refresh token, ID token, password, secret or cookie value is
ever returned to a browser, written to logs or stored outside encrypted
server-side columns.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlencode, urlsplit

import requests
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    delete,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine

CRM_REALM = "advisor24-ai-chat-crm"

ROLE_SUPER_ADMIN = "AI_CHAT_CRM_SUPER_ADMIN"
ROLE_MANAGER = "AI_CHAT_CRM_MANAGER"
ROLE_ADVISOR = "AI_CHAT_CRM_ADVISOR"
CRM_ROLES = (ROLE_SUPER_ADMIN, ROLE_MANAGER, ROLE_ADVISOR)

PANEL_MANAGER = "manager"
PANEL_ADVISOR = "advisor"
PANEL_SUPERADMIN = "superadmin"

EVENT_LOGIN_SUCCESS = "login_success"
EVENT_LOGIN_FAILURE = "login_failure"
EVENT_LOGOUT = "logout"
EVENT_UNAUTHORIZED_ACCESS = "unauthorized_access"
EVENT_ACCOUNT_CREATED = "account_created"
EVENT_ROLE_CHANGED = "role_changed"
EVENT_ACCOUNT_DISABLED = "account_disabled"
EVENT_SESSION_REVOKED = "session_revoked"
EVENT_SECURITY_SETTINGS_CHANGED = "security_settings_changed"
SECURITY_EVENTS = (
    EVENT_LOGIN_SUCCESS,
    EVENT_LOGIN_FAILURE,
    EVENT_LOGOUT,
    EVENT_UNAUTHORIZED_ACCESS,
    EVENT_ACCOUNT_CREATED,
    EVENT_ROLE_CHANGED,
    EVENT_ACCOUNT_DISABLED,
    EVENT_SESSION_REVOKED,
    EVENT_SECURITY_SETTINGS_CHANGED,
)

# Panel sessions stay signed in for a full week; the idle window matches the
# absolute lifetime so an inactive user is not asked to log in again earlier.
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
SESSION_IDLE_SECONDS = SESSION_TTL_SECONDS
OIDC_STATE_TTL_SECONDS = 300
MAX_LOGIN_FAILURES = 5
LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60
LOGIN_BLOCK_SECONDS = 15 * 60

_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|verifier|assertion|credential|code)",
    re.IGNORECASE,
)
_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


class AuthConfigError(ValueError):
    """Raised when authentication configuration is missing or unsafe."""


class AuthError(Exception):
    """Safe, non-sensitive authentication failure."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class OIDCError(ValueError):
    """Safe OIDC validation failure; never contains tokens or secrets."""


@dataclass(frozen=True)
class PanelDefinition:
    name: str
    host: str
    role: str
    client_id: str
    session_cookie: str
    csrf_cookie: str
    enabled: bool = True
    login_enabled: bool = True


PANELS: dict[str, PanelDefinition] = {
    PANEL_MANAGER: PanelDefinition(
        name=PANEL_MANAGER,
        host="axis-m4.advisor24.ir",
        role=ROLE_MANAGER,
        client_id="advisor24-ai-chat-crm-manager",
        session_cookie="aiccrm_manager_session",
        csrf_cookie="aiccrm_manager_csrf",
    ),
    PANEL_ADVISOR: PanelDefinition(
        name=PANEL_ADVISOR,
        host="orbit-c9.advisor24.ir",
        role=ROLE_ADVISOR,
        client_id="advisor24-ai-chat-crm-advisor",
        session_cookie="aiccrm_advisor_session",
        csrf_cookie="aiccrm_advisor_csrf",
    ),
    PANEL_SUPERADMIN: PanelDefinition(
        name=PANEL_SUPERADMIN,
        host="nexus-k7.advisor24.ir",
        role=ROLE_SUPER_ADMIN,
        client_id="advisor24-ai-chat-crm-superadmin",
        session_cookie="aiccrm_superadmin_session",
        csrf_cookie="aiccrm_superadmin_csrf",
        enabled=True,
        login_enabled=True,
    ),
}


@dataclass(frozen=True)
class PanelOIDCConfig:
    panel: str
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    allowed_origins: tuple[str, ...]


@dataclass(frozen=True)
class OIDCTokens:
    claims: dict
    id_token: str
    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class SessionContext:
    session_hash: str
    panel: str
    subject: str
    username: str
    role: str
    expires_at: int
    idle_expires_at: int


@dataclass(frozen=True)
class LoginCallbackResult:
    session_token: str
    csrf_token: str
    context: SessionContext


def _is_loopback(hostname: str | None) -> bool:
    return hostname in {"127.0.0.1", "localhost", "::1"}


def _test_http_allowed(env: Mapping[str, str]) -> bool:
    return env.get("BOT_ENVIRONMENT", "").strip().lower() == "test"


def _validate_url(value: str, *, env: Mapping[str, str], what: str) -> str:
    if not value or not value.isascii():
        raise AuthConfigError(f"{what} is not configured")
    parts = urlsplit(value)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise AuthConfigError(f"{what} is not an allowed URL")
    if parts.scheme == "https":
        return value
    if parts.scheme == "http" and _test_http_allowed(env) and _is_loopback(parts.hostname):
        return value
    raise AuthConfigError(f"{what} must use HTTPS")


def panel_prefix(panel: str) -> str:
    return f"AI_CHAT_CRM_{panel.upper()}_"


def build_panel_config(panel: str, env: Mapping[str, str] | None = None) -> PanelOIDCConfig:
    """Build and validate one panel's OIDC configuration (fail closed)."""
    env = os.environ if env is None else env
    definition = PANELS.get(panel)
    if definition is None or not definition.enabled:
        raise AuthConfigError("panel is not enabled")
    prefix = panel_prefix(panel)
    issuer = env.get(prefix + "OIDC_ISSUER", "").strip()
    client_id = env.get(prefix + "OIDC_CLIENT_ID", "").strip()
    client_secret = env.get(prefix + "OIDC_CLIENT_SECRET", "").strip()
    redirect_uri = env.get(prefix + "OIDC_REDIRECT_URI", "").strip()
    if not all((issuer, client_id, client_secret, redirect_uri)):
        raise AuthConfigError("panel OIDC configuration is incomplete")
    issuer = _validate_url(issuer, env=env, what="issuer")
    expected_issuer = ("http://" if issuer.startswith("http://") else "https://") + (
        (urlsplit(issuer).netloc or "") + f"/realms/{CRM_REALM}"
    )
    if issuer.rstrip("/") != expected_issuer:
        raise AuthConfigError("issuer must be the dedicated AI Chat CRM realm")
    if client_id != definition.client_id:
        raise AuthConfigError("client_id does not match the panel")
    if "*" in redirect_uri:
        raise AuthConfigError("wildcard redirect URI is forbidden")
    redirect_uri = _validate_url(redirect_uri, env=env, what="redirect URI")
    redirect = urlsplit(redirect_uri)
    expected_scheme = "http" if redirect_uri.startswith("http://") else "https"
    if (
        redirect.scheme != expected_scheme
        or redirect.path != "/auth/callback"
        or redirect.fragment
    ):
        raise AuthConfigError("redirect URI must exactly match the panel host")
    # Local test mode only (BOT_ENVIRONMENT=test): a loopback redirect such as
    # http://localhost:8085/auth/callback is allowed, like the real panel host.
    if redirect.hostname != definition.host and not (
        _test_http_allowed(env) and _is_loopback(redirect.hostname)
    ):
        raise AuthConfigError("redirect URI must exactly match the panel host")
    raw_origins = env.get(prefix + "ALLOWED_ORIGINS", f"https://{definition.host}")
    origins: list[str] = []
    for raw in raw_origins.split(","):
        origin = raw.strip().rstrip("/")
        if not origin:
            continue
        if "*" in origin:
            raise AuthConfigError("wildcard CORS origin is forbidden")
        parsed = urlsplit(origin)
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise AuthConfigError("CORS origins must be exact origins")
        allowed = origin == f"https://{definition.host}" or (
            _test_http_allowed(env)
            and parsed.scheme == "http"
            and _is_loopback(parsed.hostname)
        )
        if not allowed:
            raise AuthConfigError("CORS origin is not allowed for this panel")
        origins.append(origin)
    if not origins:
        raise AuthConfigError("no allowed CORS origin")
    return PanelOIDCConfig(
        panel=panel,
        issuer=issuer.rstrip("/"),
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        allowed_origins=tuple(dict.fromkeys(origins)),
    )


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value or ""):
        raise OIDCError("invalid token encoding")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _rsa_public_key(jwk: Mapping[str, Any]):
    if jwk.get("kty") != "RSA" or not jwk.get("n") or not jwk.get("e"):
        raise OIDCError("unsupported JWK")
    numbers = rsa.RSAPublicNumbers(
        int.from_bytes(_b64url_decode(str(jwk["e"])), "big"),
        int.from_bytes(_b64url_decode(str(jwk["n"])), "big"),
    )
    return numbers.public_key()


def verify_jwt(
    token: str,
    *,
    jwks: list[dict],
    issuer: str,
    audience: str,
    nonce: str | None = None,
    now: float | None = None,
    require_nonce: bool = False,
) -> dict:
    """Verify a signed RS256 JWT and return its claims."""
    if not isinstance(token, str) or len(token) > 16384:
        raise OIDCError("invalid token")
    try:
        header_raw, body_raw, signature_raw = token.split(".")
        header = json.loads(_b64url_decode(header_raw))
        claims = json.loads(_b64url_decode(body_raw))
    except Exception as exc:  # noqa: BLE001 - safe conversion below
        raise OIDCError("invalid token") from exc
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise OIDCError("invalid token")
    if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
        raise OIDCError("unsupported signing algorithm")
    jwk = next(
        (item for item in jwks if item.get("kid") == header["kid"] and item.get("kty") == "RSA"),
        None,
    )
    if jwk is None:
        raise OIDCError("unknown signing key")
    try:
        public_key = _rsa_public_key(jwk)
        public_key.verify(
            _b64url_decode(signature_raw),
            f"{header_raw}.{body_raw}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except OIDCError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OIDCError("invalid signature") from exc
    current = time.time() if now is None else float(now)
    if claims.get("iss") != issuer:
        raise OIDCError("issuer mismatch")
    aud = claims.get("aud")
    aud_values = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
    if audience not in aud_values:
        raise OIDCError("audience mismatch")
    if claims.get("azp") not in (None, audience):
        raise OIDCError("authorized party mismatch")
    exp = claims.get("exp")
    iat = claims.get("iat")
    if type(exp) is not int or exp <= current:
        raise OIDCError("expired token")
    if type(iat) is not int or iat > current + 60:
        raise OIDCError("invalid token time")
    nbf = claims.get("nbf")
    if nbf is not None and (type(nbf) is not int or nbf > current + 60):
        raise OIDCError("token not valid yet")
    if require_nonce and not nonce:
        raise OIDCError("nonce missing")
    if nonce is not None and claims.get("nonce") != nonce:
        raise OIDCError("nonce mismatch")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise OIDCError("subject missing")
    return claims


def roles_from_claims(claims: Mapping[str, Any]) -> tuple[str, ...]:
    raw = claims.get("realm_access", {}).get("roles") if isinstance(claims.get("realm_access"), dict) else None
    if not isinstance(raw, list):
        raw = claims.get("roles") if isinstance(claims.get("roles"), list) else []
    roles: list[str] = []
    for item in raw:
        if isinstance(item, str) and item and item not in roles:
            roles.append(item)
    return tuple(roles)


def _mfa_satisfied(claims: Mapping[str, Any]) -> bool:
    """True when the token proves a second factor (OTP/WebAuthn/MFA)."""
    amr = claims.get("amr")
    if isinstance(amr, (list, tuple)) and {str(x).lower() for x in amr} & {"otp", "mfa", "hwk", "webauthn"}:
        return True
    acr = str(claims.get("acr") or "").lower()
    return acr in {"2", "loa2", "mfa", "high"} or "mfa" in acr


def authorize_panel_role(panel: str, claims: Mapping[str, Any], *, check_mfa: bool = True) -> bool:
    """Exactly one AI Chat CRM role is allowed, and it must match the panel.

    The super-admin panel additionally requires MFA proof in the token
    claims. ``check_mfa=False`` is only for pure role/panel mapping checks
    (``can()``); real logins and session revalidation always enforce it.
    """
    definition = PANELS.get(panel)
    if definition is None or not definition.enabled or not definition.login_enabled:
        return False
    crm_roles = [role for role in roles_from_claims(claims) if role in CRM_ROLES]
    if crm_roles != [definition.role]:
        return False
    if panel == PANEL_SUPERADMIN and check_mfa and not _mfa_satisfied(claims):
        return False
    return True


class OIDCClient:
    """Minimal OIDC authorization-code + PKCE client (server-side only)."""

    def __init__(
        self,
        config: PanelOIDCConfig,
        *,
        http: Any = requests,
        clock=time.time,
        env: Mapping[str, str] | None = None,
        discovery: Mapping[str, Any] | None = None,
    ):
        self.config = config
        self.http = http
        self.clock = clock
        self.env = os.environ if env is None else env
        self._discovery = dict(discovery) if discovery is not None else None
        self._jwks_cache: list[dict] | None = None

    def _discover(self) -> dict:
        if self._discovery is not None:
            return self._discovery
        url = self.config.issuer + "/.well-known/openid-configuration"
        try:
            response = self.http.get(url, timeout=10)
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise AuthConfigError("OIDC discovery unavailable") from exc
        if not isinstance(payload, dict) or payload.get("issuer") != self.config.issuer:
            raise AuthConfigError("OIDC discovery issuer mismatch")
        self._discovery = payload
        return payload

    def _endpoint(self, name: str) -> str:
        payload = self._discover()
        value = payload.get(name)
        if not isinstance(value, str):
            raise AuthConfigError(f"OIDC endpoint {name} missing")
        return _validate_url(value, env=self.env, what=f"OIDC endpoint {name}")

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        endpoint = self._endpoint("authorization_endpoint")
        params = {
            "client_id": self.config.client_id,
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": self.config.redirect_uri,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            # Never silently reuse a Keycloak SSO session across panels.
            "prompt": "login",
        }
        return endpoint + "?" + urlencode(params)

    def _fetch_jwks(self) -> list[dict]:
        if self._jwks_cache is None:
            url = _validate_url(self._endpoint("jwks_uri"), env=self.env, what="JWKS URI")
            try:
                response = self.http.get(url, timeout=10)
                response.raise_for_status()
                payload = response.json()
            except Exception as exc:  # noqa: BLE001
                raise OIDCError("identity provider keys unavailable") from exc
            keys = payload.get("keys") if isinstance(payload, dict) else None
            if not isinstance(keys, list) or not keys:
                raise OIDCError("identity provider keys invalid")
            self._jwks_cache = keys
        return self._jwks_cache

    def verify_id_token(self, token: str, *, nonce: str | None = None) -> dict:
        try:
            return verify_jwt(
                token,
                jwks=self._fetch_jwks(),
                issuer=self.config.issuer,
                audience=self.config.client_id,
                nonce=nonce,
                now=self.clock(),
                require_nonce=nonce is not None,
            )
        except OIDCError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise OIDCError("invalid ID token") from exc

    def _token_request(self, data: dict) -> dict:
        endpoint = self._endpoint("token_endpoint")
        form = dict(data)
        form["client_id"] = self.config.client_id
        form["client_secret"] = self.config.client_secret
        try:
            response = self.http.post(endpoint, data=form, timeout=15)
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise OIDCError("token exchange failed") from exc
        if not isinstance(payload, dict):
            raise OIDCError("token exchange failed")
        return payload

    def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> OIDCTokens:
        payload = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.config.redirect_uri,
                "code_verifier": code_verifier,
            }
        )
        id_token = payload.get("id_token")
        access_token = payload.get("access_token")
        refresh_token = payload.get("refresh_token")
        if not all(isinstance(item, str) and item for item in (id_token, access_token, refresh_token)):
            raise OIDCError("incomplete token response")
        claims = self.verify_id_token(id_token, nonce=nonce)
        return OIDCTokens(claims=claims, id_token=id_token, access_token=access_token, refresh_token=refresh_token)

    def refresh(self, refresh_token: str) -> OIDCTokens:
        payload = self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )
        access_token = payload.get("access_token")
        new_refresh = payload.get("refresh_token") or refresh_token
        id_token = payload.get("id_token") or ""
        if not all(isinstance(item, str) for item in (access_token, new_refresh, id_token)) or not access_token:
            raise OIDCError("incomplete refresh response")
        claims = self.verify_id_token(id_token) if id_token else {}
        return OIDCTokens(
            claims=claims,
            id_token=id_token,
            access_token=access_token,
            refresh_token=new_refresh,
        )

    def introspect(self, token: str, *, token_type_hint: str = "access_token") -> dict | None:
        endpoint = self._endpoint("introspection_endpoint")
        try:
            response = self.http.post(
                endpoint,
                data={
                    "token": token,
                    "token_type_hint": token_type_hint,
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                },
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise OIDCError("token introspection failed") from exc
        if not isinstance(payload, dict):
            raise OIDCError("token introspection invalid")
        if payload.get("active") is not True:
            return None
        if payload.get("iss") != self.config.issuer:
            return None
        aud = payload.get("aud")
        aud_values = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
        if self.config.client_id not in aud_values:
            return None
        if payload.get("azp") not in (None, self.config.client_id):
            return None
        exp = payload.get("exp")
        if type(exp) is not int or exp <= self.clock():
            return None
        return payload

    def revoke(self, token: str, *, token_type_hint: str = "refresh_token") -> None:
        try:
            endpoint = self._endpoint("revocation_endpoint")
            self.http.post(
                endpoint,
                data={
                    "token": token,
                    "token_type_hint": token_type_hint,
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                },
                timeout=10,
            )
        except Exception:  # noqa: BLE001 - logout must never fail open or leak tokens
            return

    def logout_url(self, *, id_token_hint: str | None = None, post_logout_redirect_uri: str | None = None) -> str | None:
        try:
            endpoint = self._endpoint("end_session_endpoint")
        except AuthConfigError:
            return None
        params = {"client_id": self.config.client_id}
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        if post_logout_redirect_uri:
            params["post_logout_redirect_uri"] = post_logout_redirect_uri
        return endpoint + "?" + urlencode(params)


def _derive_fernet(env: Mapping[str, str] | None = None) -> Fernet:
    env = os.environ if env is None else env
    configured = env.get("AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY", "").strip()
    if configured:
        try:
            return Fernet(configured.encode())
        except Exception as exc:  # noqa: BLE001
            raise AuthConfigError("AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY is invalid") from exc
    from core.security import APP_SECRET_KEY

    digest = hmac.new(
        APP_SECRET_KEY.encode(), b"advisor24/ai-chat-crm-token/v1", hashlib.sha256
    ).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _encrypt(value: str | None, env: Mapping[str, str] | None = None) -> str | None:
    if not value:
        return None
    return _derive_fernet(env).encrypt(value.encode()).decode()


def _decrypt(value: str | None, env: Mapping[str, str] | None = None) -> str:
    if not value:
        raise OIDCError("missing server-side token")
    try:
        return _derive_fernet(env).decrypt(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        raise OIDCError("server-side token is unreadable") from exc


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _ip_hash(ip: str | None) -> str | None:
    if not ip:
        return None
    from core.security import APP_SECRET_KEY

    return hmac.new(APP_SECRET_KEY.encode(), f"aiccrm-ip:{ip}".encode(), hashlib.sha256).hexdigest()


def redact_text(value: str) -> str:
    return _JWT_PATTERN.sub("[redacted-token]", str(value or ""))


def redact_detail(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned = {}
        for key, item in value.items():
            name = str(key)
            if _SENSITIVE_KEY.search(name):
                cleaned[name] = "[redacted]"
            else:
                cleaned[name] = redact_detail(item)
        return cleaned
    if isinstance(value, list):
        return [redact_detail(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)[:1000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))[:1000]


_metadata = MetaData()

sessions_table = Table(
    "ai_chat_crm_auth_sessions",
    _metadata,
    Column("session_hash", String(64), primary_key=True),
    Column("panel", String(32), nullable=False, index=True),
    Column("subject", String(255), nullable=False, index=True),
    Column("username", String(255), nullable=False, default=""),
    Column("role", String(64), nullable=False),
    Column("issuer", String(512), nullable=False),
    Column("client_id", String(255), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("last_seen_at", Integer, nullable=False),
    Column("idle_expires_at", Integer, nullable=False),
    Column("expires_at", Integer, nullable=False),
    Column("revoked_at", Integer),
    Column("revoke_reason", String(120)),
    Column("csrf_hash", String(64), nullable=False),
    Column("access_token_ciphertext", Text, nullable=False),
    Column("refresh_token_ciphertext", Text, nullable=False),
    Column("id_token_ciphertext", Text),
)

audit_table = Table(
    "ai_chat_crm_audit_events",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("occurred_at", Integer, nullable=False, index=True),
    Column("event", String(80), nullable=False),
    Column("outcome", String(32), nullable=False),
    Column("panel", String(32)),
    Column("subject", String(255)),
    Column("username", String(255)),
    Column("role", String(64)),
    Column("actor_subject", String(255)),
    Column("ip_hash", String(64)),
    Column("correlation_id", String(64)),
    Column("detail_json", Text, nullable=False, default="{}"),
)

throttle_table = Table(
    "ai_chat_crm_login_throttles",
    _metadata,
    Column("throttle_key", String(64), primary_key=True),
    Column("window_started_at", Integer, nullable=False),
    Column("failures", Integer, nullable=False, default=0),
    Column("blocked_until", Integer, nullable=False, default=0),
)

AUTH_TABLES = (sessions_table, audit_table, throttle_table)


class AuthRepository:
    """Durable storage for panel sessions, login throttles and audit events."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self._ensured = False

    def ensure_schema(self) -> None:
        if self._ensured:
            return
        _metadata.create_all(self.engine, tables=list(AUTH_TABLES), checkfirst=True)
        self._ensured = True

    def create_session(self, values: dict) -> None:
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(insert(sessions_table).values(**values))

    def get_session(self, session_hash: str) -> dict | None:
        self.ensure_schema()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(sessions_table).where(sessions_table.c.session_hash == session_hash)
            ).mappings().first()
        return dict(row) if row else None

    def update_session(self, session_hash: str, values: dict) -> None:
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(
                update(sessions_table)
                .where(sessions_table.c.session_hash == session_hash)
                .values(**values)
            )

    def revoke_session(self, session_hash: str, reason: str, now: int) -> None:
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(
                update(sessions_table)
                .where(
                    and_(
                        sessions_table.c.session_hash == session_hash,
                        sessions_table.c.revoked_at.is_(None),
                    )
                )
                .values(revoked_at=now, revoke_reason=reason)
            )

    def revoke_subject_sessions(self, subject: str, reason: str, now: int) -> int:
        self.ensure_schema()
        with self.engine.begin() as conn:
            result = conn.execute(
                update(sessions_table)
                .where(
                    and_(
                        sessions_table.c.subject == subject,
                        sessions_table.c.revoked_at.is_(None),
                    )
                )
                .values(revoked_at=now, revoke_reason=reason)
            )
            return int(result.rowcount or 0)

    def find_audit(self, **filters: Any) -> list[dict]:
        self.ensure_schema()
        query = select(audit_table)
        for key, value in filters.items():
            column = audit_table.c.get(key)
            if column is None:
                raise ValueError("unknown audit column")
            query = query.where(column == value)
        query = query.order_by(audit_table.c.id)
        with self.engine.begin() as conn:
            rows = conn.execute(query).mappings().all()
        return [dict(row) for row in rows]

    def record_audit(
        self,
        *,
        event: str,
        outcome: str,
        panel: str | None = None,
        subject: str | None = None,
        username: str | None = None,
        role: str | None = None,
        actor_subject: str | None = None,
        ip: str | None = None,
        correlation_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        if event not in SECURITY_EVENTS:
            raise ValueError("unknown security event")
        cleaned = redact_detail(detail or {})
        record = {
            "occurred_at": int(time.time() if now is None else now),
            "event": event,
            "outcome": outcome,
            "panel": panel,
            "subject": subject,
            "username": username,
            "role": role,
            "actor_subject": actor_subject,
            "ip_hash": _ip_hash(ip),
            "correlation_id": correlation_id,
            "detail_json": json.dumps(cleaned, ensure_ascii=False, sort_keys=True),
        }
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(insert(audit_table).values(**record))

    def login_blocked(self, panel: str, ip: str | None, now: int | None = None) -> bool:
        self.ensure_schema()
        current = int(time.time() if now is None else now)
        key = _hash(f"{panel}:{ip or 'unknown'}")
        with self.engine.begin() as conn:
            row = conn.execute(
                select(throttle_table).where(throttle_table.c.throttle_key == key)
            ).mappings().first()
        if not row:
            return False
        if row["blocked_until"] > current:
            return True
        if row["window_started_at"] + LOGIN_FAILURE_WINDOW_SECONDS <= current:
            with self.engine.begin() as conn:
                conn.execute(delete(throttle_table).where(throttle_table.c.throttle_key == key))
        return False

    def record_login_failure(self, panel: str, ip: str | None, now: int | None = None) -> None:
        self.ensure_schema()
        current = int(time.time() if now is None else now)
        key = _hash(f"{panel}:{ip or 'unknown'}")
        with self.engine.begin() as conn:
            row = conn.execute(
                select(throttle_table).where(throttle_table.c.throttle_key == key)
            ).mappings().first()
            if not row or row["window_started_at"] + LOGIN_FAILURE_WINDOW_SECONDS <= current:
                conn.execute(delete(throttle_table).where(throttle_table.c.throttle_key == key))
                conn.execute(
                    insert(throttle_table).values(
                        throttle_key=key,
                        window_started_at=current,
                        failures=1,
                        blocked_until=0,
                    )
                )
                return
            failures = int(row["failures"]) + 1
            blocked_until = current + LOGIN_BLOCK_SECONDS if failures >= MAX_LOGIN_FAILURES else 0
            conn.execute(
                update(throttle_table)
                .where(throttle_table.c.throttle_key == key)
                .values(failures=failures, blocked_until=blocked_until)
            )

    def clear_login_failures(self, panel: str, ip: str | None) -> None:
        self.ensure_schema()
        key = _hash(f"{panel}:{ip or 'unknown'}")
        with self.engine.begin() as conn:
            conn.execute(delete(throttle_table).where(throttle_table.c.throttle_key == key))


class AuthService:
    """Panel authentication service. Tokens never leave the server."""

    def __init__(
        self,
        panel: str,
        config: PanelOIDCConfig,
        repository: AuthRepository,
        oidc: OIDCClient,
        *,
        clock=time.time,
        env: Mapping[str, str] | None = None,
        session_ttl: int = SESSION_TTL_SECONDS,
        idle_ttl: int = SESSION_IDLE_SECONDS,
    ):
        self.panel = panel
        self.definition = PANELS[panel]
        self.config = config
        self.repository = repository
        self.oidc = oidc
        self.clock = clock
        self.env = os.environ if env is None else env
        self.session_ttl = session_ttl
        self.idle_ttl = idle_ttl

    def audit(self, event: str, outcome: str, **kwargs: Any) -> None:
        kwargs.setdefault("panel", self.panel)
        self.repository.record_audit(event=event, outcome=outcome, **kwargs)

    def state_cookie_names(self) -> tuple[str, str, str]:
        base = f"aiccrm_{self.panel}_"
        return base + "state", base + "nonce", base + "verifier"

    def login_start(self, *, ip: str | None = None) -> tuple[str, dict[str, str]]:
        if self.repository.login_blocked(self.panel, ip, now=int(self.clock())):
            self.audit(
                EVENT_LOGIN_FAILURE,
                "blocked",
                ip=ip,
                detail={"reason": "login_throttled"},
            )
            raise AuthError(429, "too many failed login attempts")
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        url = self.oidc.authorization_url(state=state, nonce=nonce, code_challenge=challenge)
        state_name, nonce_name, verifier_name = self.state_cookie_names()
        cookies = {state_name: state, nonce_name: nonce, verifier_name: verifier}
        return url, cookies

    def login_callback(
        self,
        *,
        code: str | None,
        state: str | None,
        error: str | None,
        cookies: Mapping[str, str],
        ip: str | None = None,
        correlation_id: str | None = None,
        existing_session_token: str | None = None,
    ) -> LoginCallbackResult:
        now = int(self.clock())
        if self.repository.login_blocked(self.panel, ip, now=now):
            self.audit(
                EVENT_LOGIN_FAILURE,
                "blocked",
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "login_throttled"},
            )
            raise AuthError(429, "too many failed login attempts")
        state_name, nonce_name, verifier_name = self.state_cookie_names()
        expected_state = cookies.get(state_name, "")
        nonce = cookies.get(nonce_name, "")
        verifier = cookies.get(verifier_name, "")
        if error or not code or not state or not expected_state or not secrets.compare_digest(state, expected_state):
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(
                EVENT_LOGIN_FAILURE,
                "denied",
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "invalid_state_or_provider_error"},
            )
            raise AuthError(401, "authentication failed")
        if not nonce or not verifier:
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(
                EVENT_LOGIN_FAILURE,
                "denied",
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "missing_oidc_flow_cookie"},
            )
            raise AuthError(401, "authentication failed")
        try:
            tokens = self.oidc.exchange_code(code=code, code_verifier=verifier, nonce=nonce)
        except OIDCError:
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(
                EVENT_LOGIN_FAILURE,
                "denied",
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "token_exchange_failed"},
            )
            raise AuthError(401, "authentication failed") from None
        claims = tokens.claims
        subject = str(claims.get("sub", ""))
        username = str(claims.get("preferred_username") or claims.get("email") or "")
        roles = roles_from_claims(claims)
        if not authorize_panel_role(self.panel, claims):
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(
                EVENT_UNAUTHORIZED_ACCESS,
                "denied",
                subject=subject,
                username=username,
                role=next((role for role in roles if role in CRM_ROLES), None),
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "role_not_allowed_for_panel", "requested_panel": self.panel},
            )
            raise AuthError(403, "not authorized for this panel")
        try:
            introspection = self.oidc.introspect(tokens.access_token, token_type_hint="access_token")
        except OIDCError:
            introspection = None
        if not introspection or introspection.get("sub") != subject:
            self.repository.record_login_failure(self.panel, ip, now=now)
            self.audit(
                EVENT_LOGIN_FAILURE,
                "denied",
                subject=subject,
                username=username,
                role=self.definition.role,
                ip=ip,
                correlation_id=correlation_id,
                detail={"reason": "account_inactive_or_introspection_failed"},
            )
            raise AuthError(401, "account is not active")
        if existing_session_token:
            old = self.repository.get_session(_hash(existing_session_token))
            if old and old["panel"] == self.panel and old["revoked_at"] is None:
                self.repository.revoke_session(old["session_hash"], "replaced_by_new_login", now)
        raw_session = secrets.token_urlsafe(48)
        csrf_token = secrets.token_urlsafe(32)
        session_hash = _hash(raw_session)
        expires_at = now + self.session_ttl
        idle_expires_at = min(now + self.idle_ttl, expires_at)
        self.repository.create_session(
            {
                "session_hash": session_hash,
                "panel": self.panel,
                "subject": subject,
                "username": username,
                "role": self.definition.role,
                "issuer": self.config.issuer,
                "client_id": self.config.client_id,
                "created_at": now,
                "last_seen_at": now,
                "idle_expires_at": idle_expires_at,
                "expires_at": expires_at,
                "revoked_at": None,
                "revoke_reason": None,
                "csrf_hash": _hash(csrf_token),
                "access_token_ciphertext": _encrypt(tokens.access_token, self.env),
                "refresh_token_ciphertext": _encrypt(tokens.refresh_token, self.env),
                "id_token_ciphertext": _encrypt(tokens.id_token, self.env),
            }
        )
        self.repository.clear_login_failures(self.panel, ip)
        self.audit(
            EVENT_LOGIN_SUCCESS,
            "success",
            subject=subject,
            username=username,
            role=self.definition.role,
            ip=ip,
            correlation_id=correlation_id,
            detail={"panel": self.panel, "client_id": self.config.client_id},
        )
        context = SessionContext(
            session_hash=session_hash,
            panel=self.panel,
            subject=subject,
            username=username,
            role=self.definition.role,
            expires_at=expires_at,
            idle_expires_at=idle_expires_at,
        )
        return LoginCallbackResult(session_token=raw_session, csrf_token=csrf_token, context=context)

    def _validated_session_record(self, row: Mapping[str, Any], now: int) -> bool:
        return bool(
            row["panel"] == self.panel
            and row["issuer"] == self.config.issuer
            and row["client_id"] == self.config.client_id
            and row["role"] == self.definition.role
            and row["revoked_at"] is None
            and int(row["expires_at"]) > now
            and int(row["idle_expires_at"]) > now
        )

    def _claims_match(self, claims: Mapping[str, Any], subject: str) -> bool:
        if not claims or claims.get("sub") != subject:
            return False
        if claims.get("iss") is not None and claims.get("iss") != self.config.issuer:
            return False
        if not authorize_panel_role(self.panel, claims):
            return False
        return True

    def authenticate(
        self,
        session_token: str | None,
        *,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> SessionContext | None:
        if not session_token or len(session_token) > 200:
            return None
        now = int(self.clock())
        session_hash = _hash(session_token)
        row = self.repository.get_session(session_hash)
        if row is None:
            return None
        if not self._validated_session_record(row, now):
            if row["revoked_at"] is None:
                self.repository.revoke_session(session_hash, "session_expired_or_mismatch", now)
            return None
        subject = row["subject"]
        active_claims: Mapping[str, Any] | None = None
        try:
            access_token = _decrypt(row["access_token_ciphertext"], self.env)
            introspection = self.oidc.introspect(access_token, token_type_hint="access_token")
        except OIDCError:
            introspection = None
        if introspection and self._claims_match(introspection, subject):
            active_claims = introspection
        if active_claims is None:
            # Access token may simply be expired. Rotate the refresh token once.
            try:
                refresh_token = _decrypt(row["refresh_token_ciphertext"], self.env)
                rotated = self.oidc.refresh(refresh_token)
                refreshed_claims = rotated.claims
                if not refreshed_claims:
                    refreshed_claims = self.oidc.introspect(rotated.access_token, token_type_hint="access_token") or {}
                if not self._claims_match(refreshed_claims, subject):
                    self.repository.revoke_session(session_hash, "role_or_account_changed", now)
                    self.repository.revoke_subject_sessions(subject, "role_or_account_changed", now)
                    self.audit(
                        EVENT_UNAUTHORIZED_ACCESS,
                        "denied",
                        subject=subject,
                        username=row["username"],
                        role=row["role"],
                        ip=ip,
                        correlation_id=correlation_id,
                        detail={"reason": "role_or_account_no_longer_valid"},
                    )
                    return None
                self.repository.update_session(
                    session_hash,
                    {
                        "access_token_ciphertext": _encrypt(rotated.access_token, self.env),
                        "refresh_token_ciphertext": _encrypt(rotated.refresh_token, self.env),
                        "id_token_ciphertext": _encrypt(rotated.id_token, self.env)
                        if rotated.id_token
                        else row["id_token_ciphertext"],
                    },
                )
                active_claims = refreshed_claims
            except OIDCError:
                self.repository.revoke_session(session_hash, "refresh_failed_or_revoked", now)
                self.audit(
                    EVENT_SESSION_REVOKED,
                    "revoked",
                    subject=subject,
                    username=row["username"],
                    role=row["role"],
                    ip=ip,
                    correlation_id=correlation_id,
                    detail={"reason": "refresh_failed_or_revoked"},
                )
                return None
        idle_expires_at = min(now + self.idle_ttl, int(row["expires_at"]))
        self.repository.update_session(
            session_hash,
            {"last_seen_at": now, "idle_expires_at": idle_expires_at},
        )
        return SessionContext(
            session_hash=session_hash,
            panel=row["panel"],
            subject=subject,
            username=row["username"],
            role=row["role"],
            expires_at=int(row["expires_at"]),
            idle_expires_at=idle_expires_at,
        )

    def verify_csrf(
        self,
        context: SessionContext,
        *,
        header_token: str | None,
        cookie_token: str | None,
        origin: str | None = None,
        sec_fetch_site: str | None = None,
    ) -> None:
        if sec_fetch_site and sec_fetch_site.strip().lower() == "cross-site":
            raise AuthError(403, "cross-site request rejected")
        if origin:
            normalized = origin.strip().rstrip("/")
            if normalized not in self.config.allowed_origins:
                raise AuthError(403, "origin not allowed")
        if not header_token or not cookie_token or not secrets.compare_digest(header_token, cookie_token):
            raise AuthError(403, "invalid csrf token")
        row = self.repository.get_session(context.session_hash)
        if not row or row["revoked_at"] is not None:
            raise AuthError(401, "authentication required")
        if not secrets.compare_digest(_hash(header_token), row["csrf_hash"]):
            raise AuthError(403, "invalid csrf token")

    def logout(
        self,
        context: SessionContext,
        *,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> str | None:
        now = int(self.clock())
        row = self.repository.get_session(context.session_hash)
        logout_url = None
        if row:
            try:
                refresh_token = _decrypt(row["refresh_token_ciphertext"], self.env)
                self.oidc.revoke(refresh_token, token_type_hint="refresh_token")
            except OIDCError:
                pass
            try:
                id_token = _decrypt(row["id_token_ciphertext"], self.env)
                logout_url = self.oidc.logout_url(
                    id_token_hint=id_token,
                    post_logout_redirect_uri=f"https://{self.definition.host}/auth/logged-out",
                )
            except OIDCError:
                logout_url = None
            self.repository.revoke_session(context.session_hash, "logout", now)
        self.audit(
            EVENT_LOGOUT,
            "success",
            subject=context.subject,
            username=context.username,
            role=context.role,
            ip=ip,
            correlation_id=correlation_id,
            detail={"panel": self.panel},
        )
        return logout_url

    def revoke_subject_sessions(
        self,
        subject: str,
        *,
        reason: str,
        actor_subject: str | None = None,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        now = int(self.clock())
        count = self.repository.revoke_subject_sessions(subject, reason, now)
        self.audit(
            EVENT_SESSION_REVOKED,
            "success",
            subject=subject,
            actor_subject=actor_subject,
            ip=ip,
            correlation_id=correlation_id,
            detail={"reason": reason, "revoked_count": count},
        )
        return count


def record_security_event(
    repository: AuthRepository,
    event: str,
    *,
    outcome: str = "success",
    panel: str | None = None,
    subject: str | None = None,
    username: str | None = None,
    role: str | None = None,
    actor_subject: str | None = None,
    ip: str | None = None,
    correlation_id: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> None:
    """Public audit entry point for future account/security management code."""
    repository.record_audit(
        event=event,
        outcome=outcome,
        panel=panel,
        subject=subject,
        username=username,
        role=role,
        actor_subject=actor_subject,
        ip=ip,
        correlation_id=correlation_id,
        detail=detail,
    )
