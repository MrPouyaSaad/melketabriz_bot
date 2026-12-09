"""Dedicated, read-only customer-relations portal primitives."""
from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

MAX_SESSION_AGE = 30 * 24 * 60 * 60
TEHRAN = ZoneInfo("Asia/Tehran")
PHONE = re.compile(r"(?<!\d)(?:\+98|0098|98|0)[\s-]*9(?:[\s-]*\d){9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


@dataclass
class PortalSession:
    subject: str
    created_at: int
    expires_at: int
    revoked: bool = False


class SessionStore:
    """Replaceable storage boundary; production should use shared durable storage."""
    def __init__(self):
        self.sessions: dict[str, PortalSession] = {}

    def create(self, subject: str, now: int | None = None) -> str:
        now = int(time.time() if now is None else now)
        token = secrets.token_urlsafe(32)
        self.sessions[token] = PortalSession(subject, now, now + MAX_SESSION_AGE)
        return token

    def get(self, token: str, now: int | None = None):
        now = int(time.time() if now is None else now)
        item = self.sessions.get(token)
        if not item or item.revoked or item.expires_at <= now:
            self.sessions.pop(token, None)
            return None
        return item

    def renew(self, token: str, now: int | None = None) -> bool:
        now = int(time.time() if now is None else now)
        item = self.get(token, now)
        if not item: return False
        item.expires_at = min(now + 86400, item.created_at + MAX_SESSION_AGE)
        return True

    def revoke(self, token: str):
        item = self.sessions.get(token)
        if item: item.revoked = True


def authorized(claims: dict, *, issuer: str, subject: str) -> bool:
    return bool(claims and claims.get("iss") == issuer and claims.get("sub") == subject
                and "CUSTOMER_RELATIONS_MANAGER" in claims.get("roles", [])
                and "org:melketabriz" in claims.get("organizations", []))


def redact(text: str) -> str:
    return EMAIL.sub("[شناسه حذف شد]", PHONE.sub("[شماره حذف شد]", str(text or "")))


def previous_tehran_day(now: datetime | None = None) -> tuple[float, float]:
    local = (now or datetime.now(TEHRAN)).astimezone(TEHRAN)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight - timedelta(days=1)
    return start.timestamp(), midnight.timestamp()


def anon(identifier: str) -> str:
    return hashlib.sha256(identifier.encode()).hexdigest()[:16]


class OIDCError(ValueError):
    pass


def oidc_config(env=os.environ):
    """Fail closed unless all OIDC endpoints and the fixed identity are configured."""
    keys = ("CR_OIDC_ISSUER", "CR_OIDC_CLIENT_ID", "CR_OIDC_CLIENT_SECRET",
            "CR_OIDC_AUTHORIZATION_ENDPOINT", "CR_OIDC_TOKEN_ENDPOINT", "CR_OIDC_JWKS_URI",
            "CR_OIDC_REDIRECT_URI", "CR_MANAGER_SUBJECT")
    config = {key: env.get(key, "").strip() for key in keys}
    if not all(config.values()):
        return None
    if not config["CR_OIDC_ISSUER"].startswith("https://"):
        return None
    for key in ("CR_OIDC_AUTHORIZATION_ENDPOINT", "CR_OIDC_TOKEN_ENDPOINT", "CR_OIDC_JWKS_URI", "CR_OIDC_REDIRECT_URI"):
        if not config[key].startswith("https://"):
            return None
    return config


def _b64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class KeycloakOIDC:
    """Authorization-code OIDC client; only verified ID-token claims are returned."""
    def __init__(self, config, http=requests):
        self.config, self.http = config, http
        self._jwks = None

    def authorization_url(self, state, nonce):
        params = {"client_id": self.config["CR_OIDC_CLIENT_ID"],
                  "response_type": "code", "scope": "openid", "redirect_uri": self.config["CR_OIDC_REDIRECT_URI"],
                  "state": state, "nonce": nonce}
        return self.config["CR_OIDC_AUTHORIZATION_ENDPOINT"] + "?" + urlencode(params)

    def exchange(self, code, nonce):
        response = self.http.post(self.config["CR_OIDC_TOKEN_ENDPOINT"], data={
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": self.config["CR_OIDC_REDIRECT_URI"],
            "client_id": self.config["CR_OIDC_CLIENT_ID"],
            "client_secret": self.config["CR_OIDC_CLIENT_SECRET"]}, timeout=10)
        response.raise_for_status()
        payload = response.json()
        claims = self.verify_id_token(payload.get("id_token", ""), nonce)
        return claims, payload

    def verify_id_token(self, token, nonce):
        try:
            header_raw, body_raw, sig_raw = token.split(".")
            header, claims = json.loads(_b64(header_raw)), json.loads(_b64(body_raw))
            if header.get("alg") != "RS256" or not header.get("kid"): raise OIDCError("unsupported signing key")
            if self._jwks is None:
                response = self.http.get(self.config["CR_OIDC_JWKS_URI"], timeout=10)
                response.raise_for_status(); self._jwks = response.json().get("keys", [])
            jwk = next(k for k in self._jwks if k.get("kid") == header["kid"] and k.get("kty") == "RSA")
            pub = rsa.RSAPublicNumbers(int.from_bytes(_b64(jwk["e"]), "big"), int.from_bytes(_b64(jwk["n"]), "big")).public_key()
            pub.verify(_b64(sig_raw), f"{header_raw}.{body_raw}".encode(), padding.PKCS1v15(), hashes.SHA256())
            now = time.time()
            if claims.get("iss") != self.config["CR_OIDC_ISSUER"] or self.config["CR_OIDC_CLIENT_ID"] not in claims.get("aud", []):
                raise OIDCError("issuer or audience mismatch")
            if float(claims.get("exp", 0)) <= now or float(claims.get("iat", 0)) > now + 60 or claims.get("nonce") != nonce:
                raise OIDCError("expired token or nonce mismatch")
            return claims
        except OIDCError: raise
        except Exception as exc: raise OIDCError("invalid ID token") from exc
