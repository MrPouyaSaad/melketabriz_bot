"""Security primitives for the Bale management Mini App.

The browser never receives a bot token or a panel credential.  A launch URL
contains only a short-lived, one-time management challenge.  The challenge is
redeemed after Bale ``initData`` is verified (or, for old clients, as the
documented one-time private-chat fallback).  Subsequent requests use a short
signed cookie, while RBAC is re-evaluated against the database on every call.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from baleRobot import InvalidInitData, parse_init_data, validate_init_data
from cryptography.fernet import InvalidToken
from fastapi import HTTPException, Request
from sqlalchemy import select

from . import management_access as access
from .db import session_scope
from .models import ManagementChallenge, Tenant
from .security import decrypt_token, issue_csrf, verify_csrf
from .settings import APP_SECRET_KEY, MINIAPP_BASE_URL

SESSION_COOKIE = "advisor24_miniapp_session"
CENTRAL_SESSION_COOKIE = "advisor24_miniapp_central_session"
CSRF_COOKIE = "advisor24_miniapp_csrf"
LAUNCH_TTL_SECONDS = 120
SESSION_TTL_SECONDS = 15 * 60
MAX_INIT_DATA_FUTURE_SKEW_SECONDS = 30
FEATURE_PERMISSIONS = {
    "publishing": "publishing.view",
    "links": "links.view",
    "central": "platform.manage",
}


@dataclass(frozen=True)
class MiniAppIdentity:
    bot_id: str
    bale_user_id: str
    feature: str
    expires_at: int
    source_bot_id: str | None = None


def launch_url(feature: str, token: str) -> str:
    if feature not in FEATURE_PERMISSIONS:
        raise ValueError("invalid mini app feature")
    return f"{MINIAPP_BASE_URL}/miniapp/{feature}?launch={quote(token, safe='')}"


def is_bale_web_app_url(url: str | None = None) -> bool:
    """Return whether a URL is eligible for a Bale ``web_app`` button.

    Bale documents ``WebAppInfo.url`` as HTTPS-only.  Loopback/private hosts
    are rejected too because a remote Bale client cannot fetch them.  This is
    only a URL-shape check; it does not prove endpoint reachability.
    """
    value = str(url or MINIAPP_BASE_URL).strip()
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").rstrip(".").lower()
        if (parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password
                or parsed.fragment or parsed.port == 0):
            return False
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".lan")):
            return False
        try:
            address = ipaddress.ip_address(host)
        except (InvalidToken, RuntimeError, ValueError):
            return "." in host and not host.endswith(".localhost")
        return address.is_global
    except ValueError:
        return False


def _require_feature(db, tenant, actor, feature):
    from .platform_admin import is_platform_admin
    if feature == "central":
        if not is_platform_admin(db, actor):
            raise access.AccessDenied("دسترسی مدیریت مرکزی لغو شده یا تأیید نشده است")
    else:
        access.require(db, tenant, actor, FEATURE_PERMISSIONS[feature])


def issue_launch(db, tenant, actor, feature, *, source_bot_id=None,
                 source_runtime_fingerprint: bytes | None = None) -> str:
    """Issue an actor/target/source-bound one-time launch; never send it here."""
    if feature not in FEATURE_PERMISSIONS or not actor.bale_id:
        raise access.AccessDenied("هویت تأییدشدهٔ بله برای ورود لازم است")
    _require_feature(db, tenant, actor, feature)
    source_id = source_bot_id or tenant.bot_id
    source = db.scalar(select(Tenant).where(Tenant.bot_id == source_id))
    if not source or not source.token_ciphertext:
        raise access.AccessDenied("بات مبدأ برای احراز هویت آماده نیست")
    try:
        source_token = decrypt_token(source.token_ciphertext)
    except Exception:
        raise access.AccessDenied("بات مبدأ برای احراز هویت آماده نیست") from None
    if source_runtime_fingerprint is not None:
        current_fingerprint = hashlib.sha256(source_token.encode("utf-8")).digest()
        if not hmac.compare_digest(source_runtime_fingerprint, current_fingerprint):
            raise access.AccessDenied("بات مبدأ نیاز به راه‌اندازی دوباره دارد؛ مینی‌اپ را از دکمهٔ جدید همان بات باز کنید.")
    if source_id != tenant.bot_id:
        from .platform_admin import is_platform_admin
        if not is_platform_admin(db, actor):
            raise access.AccessDenied("انتخاب بات دیگر مجاز نیست")
    token = access.challenge(db, tenant, "miniapp_launch", actor.bale_id, {
        "feature": feature, "bot_id": tenant.bot_id, "source_bot_id": source_id,
        "source_credential_tag": _sign("miniapp-source-token:" + source_token),
        "issued_at": int(time.time()),
    })
    access.audit(db, tenant, actor, "miniapp.launch_issued", feature)
    return launch_url(feature, token)


def issue_session(identity: MiniAppIdentity) -> str:
    payload = {
        "bot_id": identity.bot_id,
        "bale_user_id": identity.bale_user_id,
        "feature": identity.feature,
        "exp": identity.expires_at,
        "nonce": secrets.token_urlsafe(12),
        "source_bot_id": identity.source_bot_id or identity.bot_id,
    }
    raw = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())
    return f"m1_{raw}_{_sign(raw)}"


def read_session(value: str | None) -> MiniAppIdentity | None:
    if not isinstance(value, str) or len(value) > 900:
        return None
    parts = value.split("_")
    if len(parts) != 3 or parts[0] != "m1":
        return None
    raw, signature = parts[1], parts[2]
    if not hmac.compare_digest(signature, _sign(raw)):
        return None
    try:
        data = json.loads(_unb64(raw).decode("utf-8"))
        identity = MiniAppIdentity(
            bot_id=str(data["bot_id"]),
            bale_user_id=str(data["bale_user_id"]),
            feature=str(data["feature"]),
            expires_at=int(data["exp"]),
            source_bot_id=str(data.get("source_bot_id") or data["bot_id"]),
        )
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (identity.feature not in FEATURE_PERMISSIONS or
            not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identity.bot_id) or
            not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identity.source_bot_id or "") or
            not re.fullmatch(r"[1-9][0-9]{0,30}", identity.bale_user_id) or
            identity.expires_at <= int(time.time())):
        return None
    return identity


def csrf_token() -> str:
    return issue_csrf()


def csrf_valid(request: Request, value: str | None) -> bool:
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get("x-csrf-token")
    candidate = value or header or ""
    return bool(cookie) and hmac.compare_digest(candidate, cookie) and verify_csrf(candidate)


def peek_launch(token: str) -> tuple[Tenant, str, dict] | None:
    """Read, but do not consume, a launch challenge."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{32}", token or ""):
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    with session_scope() as db:
        row = db.get(ManagementChallenge, digest)
        expires_at = row.expires_at if row else None
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=_utcnow().tzinfo)
        if not row or row.purpose != "miniapp_launch" or row.consumed_at or expires_at <= _utcnow():
            return None
        try:
            payload = json.loads(row.payload_json or "{}")
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("issued_at"), int):
            return None
        if int(time.time()) - payload["issued_at"] > LAUNCH_TTL_SECONDS:
            return None
        tenant = db.get(Tenant, row.tenant_id)
        if not tenant:
            return None
        return tenant, row.subject, payload


def _auth_diagnostic(*, reason: str, feature: str, target_bot_id: str | None = None,
                     source_bot_id: str | None = None, init_data_present: bool = False,
                     challenge_found: bool | None = None, token_lookup: str = "unknown",
                     auth_age_seconds: int | None = None) -> None:
    """Persist only a bounded, secret-free Mini App authentication diagnostic."""
    try:
        from .app_logging import record_log
        fields = {
            "reason": reason,
            "feature": feature,
            "target_bot_id": target_bot_id or "unknown",
            "source_bot_id": source_bot_id or "unknown",
            "init_data_present": bool(init_data_present),
            "challenge_found": challenge_found,
            "token_lookup": token_lookup,
            "auth_age_seconds": auth_age_seconds,
        }
        record_log(level="WARNING", category="miniapp.auth",
                   bot_id=target_bot_id or source_bot_id,
                   component="miniapp.auth", message=json.dumps(fields, separators=(",", ":"), sort_keys=True),
                   queued=True)
    except Exception:
        # Diagnostics must never change the authentication decision.
        return


def _unverified_auth_age(init_data: str | None) -> int | None:
    """Read only auth_date for diagnostics; never use it for authorization."""
    if not init_data:
        return None
    try:
        value = parse_init_data(init_data).get("auth_date")
        return int(time.time()) - int(value) if value is not None else None
    except (TypeError, ValueError, InvalidInitData):
        return None


def redeem_launch(*, token: str, init_data: str | None, feature: str) -> tuple[MiniAppIdentity, str]:
    peeked = peek_launch(token)
    if not peeked:
        _auth_diagnostic(reason="challenge_missing_expired_or_replayed", feature=feature,
                         init_data_present=bool(init_data), challenge_found=False)
        raise HTTPException(401, "این پیوند ورود منقضی شده یا قبلاً استفاده شده است.")
    tenant, subject, payload = peeked
    target_bot_id = tenant.bot_id
    if payload.get("feature") != feature or payload.get("bot_id") != tenant.bot_id:
        _auth_diagnostic(reason="challenge_feature_or_target_mismatch", feature=feature,
                         target_bot_id=target_bot_id, source_bot_id=payload.get("source_bot_id"),
                         init_data_present=bool(init_data), challenge_found=True)
        raise HTTPException(403, "این مینی‌اپ به بات انتخاب‌شده تعلق ندارد.")

    bale_user_id = subject
    verified_init_data = bool(init_data)
    source_bot_id = payload.get("source_bot_id", tenant.bot_id)
    if not isinstance(source_bot_id, str):
        _auth_diagnostic(reason="invalid_source_binding", feature=feature,
                         target_bot_id=target_bot_id, init_data_present=bool(init_data),
                         challenge_found=True)
        raise HTTPException(403, "بات مبدأ معتبر نیست.")
    with session_scope() as db:
        source = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id))
        source_token = source.token_ciphertext if source else None
    credential_tag = payload.get("source_credential_tag")
    if credential_tag is not None:
        try:
            current_tag = _sign("miniapp-source-token:" + decrypt_token(source_token)) if source_token else ""
        except Exception:
            current_tag = ""
        if not isinstance(credential_tag, str) or not hmac.compare_digest(credential_tag, current_tag):
            _auth_diagnostic(reason="source_credential_changed", feature=feature,
                             target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                             init_data_present=bool(init_data), challenge_found=True)
            raise HTTPException(401, "دکمهٔ ورود قدیمی شده است؛ مینی‌اپ را از دکمهٔ جدید همان بات در بله باز کنید.")
    if init_data:
        if not source_token:
            _auth_diagnostic(reason="source_token_missing", feature=feature,
                             target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                             init_data_present=True, challenge_found=True, token_lookup="missing")
            raise HTTPException(503, "توکن امن بات برای اعتبارسنجی مینی‌اپ آماده نیست.")
        try:
            parsed = validate_init_data(init_data, decrypt_token(source_token), max_age=LAUNCH_TTL_SECONDS)
            auth_age = int(time.time()) - int(parsed.auth_date or 0)
            if auth_age < -MAX_INIT_DATA_FUTURE_SKEW_SECONDS:
                _auth_diagnostic(reason="init_data_from_future", feature=feature,
                                 target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                                 init_data_present=True, challenge_found=True,
                                 token_lookup="success", auth_age_seconds=auth_age)
                raise HTTPException(401, "هویت بله برای این مینی‌اپ معتبر نیست؛ آن را از دکمهٔ جدید همان بات در بله باز کنید.")
        except InvalidInitData:
            age = _unverified_auth_age(init_data)
            reason = "init_data_expired" if age is not None and age > LAUNCH_TTL_SECONDS else "init_data_invalid_signature"
            _auth_diagnostic(reason=reason, feature=feature, target_bot_id=target_bot_id,
                             source_bot_id=source_bot_id, init_data_present=True,
                             challenge_found=True, token_lookup="success", auth_age_seconds=age)
            raise HTTPException(401, "هویت بله برای این مینی‌اپ معتبر نیست؛ آن را از دکمهٔ جدید همان بات در بله باز کنید.") from None
        except ValueError:
            _auth_diagnostic(reason="source_token_unusable", feature=feature,
                             target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                             init_data_present=True, challenge_found=True,
                             token_lookup="unusable")
            raise HTTPException(401, "هویت بله برای این مینی‌اپ معتبر نیست.") from None
        if not parsed.user:
            _auth_diagnostic(reason="init_data_user_missing", feature=feature,
                             target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                             init_data_present=True, challenge_found=True,
                             token_lookup="success")
            raise HTTPException(401, "شناسهٔ کاربر در دادهٔ ورود بله وجود ندارد.")
        bale_user_id = str(parsed.user.id)
        if bale_user_id != subject:
            _auth_diagnostic(reason="init_data_user_challenge_mismatch", feature=feature,
                             target_bot_id=target_bot_id, source_bot_id=source_bot_id,
                             init_data_present=True, challenge_found=True,
                             token_lookup="success")
            raise HTTPException(403, "این پیوند برای کاربر دیگری ساخته شده است.")

    actor = access.Actor(bale_id=bale_user_id)
    with session_scope() as db:
        live_tenant = db.get(Tenant, tenant.id)
        if not live_tenant:
            raise HTTPException(404, "بات پیدا نشد.")
        try:
            _require_feature(db, live_tenant, actor, feature)
            if source_bot_id != tenant.bot_id:
                from .platform_admin import is_platform_admin
                if not is_platform_admin(db, actor):
                    raise access.AccessDenied("دسترسی مدیریت مرکزی لازم است")
            consumed = access.consume(db, live_tenant, "miniapp_launch", subject, token)
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        if consumed.get("feature") != feature or consumed.get("bot_id") != live_tenant.bot_id:
            raise HTTPException(403, "پیوند مینی‌اپ معتبر نیست.")
        access.audit(db, live_tenant, actor, "miniapp.session_established", feature)
    identity = MiniAppIdentity(live_tenant.bot_id, bale_user_id, feature, int(time.time()) + SESSION_TTL_SECONDS, source_bot_id)
    return identity, "verified_bale_init_data" if verified_init_data else "one_time_private_launch_fallback"


def session_from_request(request: Request, feature: str, permission: str | None = None) -> tuple[MiniAppIdentity, access.Actor, Tenant]:
    cookie = CENTRAL_SESSION_COOKIE if feature == "central" else SESSION_COOKIE
    identity = read_session(request.cookies.get(cookie))
    if not identity or identity.feature != feature:
        raise HTTPException(401, "نشست مینی‌اپ معتبر نیست؛ آن را از گفت‌وگوی خصوصی بات دوباره باز کنید.")
    actor = access.Actor(bale_id=identity.bale_user_id)
    with session_scope() as db:
        tenant = db.query(Tenant).filter(Tenant.bot_id == identity.bot_id).first()
        if not tenant:
            raise HTTPException(404, "بات پیدا نشد.")
        try:
            if feature == "central":
                _require_feature(db, tenant, actor, feature)
            else:
                access.require(db, tenant, actor, permission or FEATURE_PERMISSIONS[feature])
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        # Return a detached tenant object.  This application uses scalar fields
        # only in the route helpers below, so no lazy relationship is required.
        db.expunge(tenant)
    return identity, actor, tenant


def _sign(value: str) -> str:
    return hmac.new(APP_SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _utcnow():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)
