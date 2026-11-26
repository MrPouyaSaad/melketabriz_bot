"""Privacy-safe assistant sharing, referral and public preview services.

This module is intentionally separate from Mini App authentication. Referral
codes are opaque lookup keys; user identities are represented only by a keyed
fingerprint and are never included in public URLs or telemetry rows.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import base64
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import func, select

from .db import ensure_db_ready, session_scope
from .models import BaleBotIdentity, CatalogSettings, ShareEvent, ShareReferral, Tenant, TenantFeature
from .settings import APP_BASE_URL, APP_SECRET_KEY


DEFAULT_SHARE_DESCRIPTION = (
    "یه دستیار هوشمند کاربردی برای پیدا کردن ملک! با این دستیار می‌تونی "
    "ملک‌های موجود رو جست‌وجو کنی، تصاویر و مشخصاتشون رو ببینی و راحت‌تر "
    "برای بازدید یا مشاوره اقدام کنی."
)
DEFAULT_SHARE_TAGLINE = "دستیار هوشمند املاک"
_USERNAME_RE = re.compile(r"[A-Za-z0-9_]{3,64}")
_REFERRAL_RE = re.compile(r"a24r_[A-Za-z0-9_-]{16,40}")
_EVENT_TYPES = frozenset({
    "view", "copy", "share", "open", "bot_start",
    "share_request", "share_photo_sent", "share_text_sent", "share_sheet_request",
})
_EVENT_SOURCES = frozenset({"web", "bale", "browser", "telegram", "whatsapp", "other"})
_MAX_EVENTS_PER_BOT_DAY = 5000

def _config(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _config_enabled(config: dict) -> bool:
    value = config.get("share_enabled", True)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return value is not False


def _enabled(db, tenant: Tenant, config: dict | None = None) -> bool:
    """Read the persisted feature override and fail closed on storage errors."""
    row = db.scalar(select(TenantFeature).where(
        TenantFeature.tenant_id == tenant.id,
        TenantFeature.feature_key == "assistant_sharing",
    ))
    if row is not None:
        return bool(row.enabled)
    return _config_enabled(config if config is not None else _config(tenant))


def _username(value: str | None) -> str:
    candidate = str(value or "").strip().lstrip("@").lower()
    return candidate if _USERNAME_RE.fullmatch(candidate) else ""


def _description(config: dict) -> str:
    value = " ".join(str(config.get("share_description") or "").split())
    return (value or DEFAULT_SHARE_DESCRIPTION)[:500].strip()


def _tagline(config: dict) -> str:
    value = " ".join(str(config.get("share_tagline") or "").split())
    return (value or DEFAULT_SHARE_TAGLINE)[:120].strip()


def _secret_bytes() -> bytes:
    return str(APP_SECRET_KEY or "local-development-secret-change-me").encode("utf-8")


def owner_fingerprint(bot_id: str, bale_user_id: str | int) -> str:
    value = f"{bot_id}:{str(bale_user_id).strip()}".encode("utf-8")
    return hmac.new(_secret_bytes(), value, hashlib.sha256).hexdigest()


def _digest(value: str) -> str:
    return hmac.new(_secret_bytes(), str(value).encode("utf-8"), hashlib.sha256).hexdigest()


def is_referral_code(value: str | None) -> bool:
    return bool(_REFERRAL_RE.fullmatch(str(value or "").strip()))


def _new_referral(db, bot_id: str, bale_user_id: str | int) -> ShareReferral:
    fingerprint = owner_fingerprint(bot_id, bale_user_id)
    row = db.scalar(select(ShareReferral).where(
        ShareReferral.bot_id == bot_id,
        ShareReferral.owner_fingerprint == fingerprint,
    ))
    if row is not None:
        row.last_shared_at = datetime.now(timezone.utc)
        return row
    row = ShareReferral(
        bot_id=bot_id,
        owner_fingerprint=fingerprint,
        referral_code="a24r_" + secrets.token_urlsafe(18).replace("=", ""),
        enabled=True,
        last_shared_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


def _public_url(username: str, referral_code: str = "") -> str:
    base = APP_BASE_URL.rstrip("/")
    path = f"/share/{quote(username, safe='')}"
    return f"{base}{path}?ref={quote(referral_code, safe='')}" if referral_code else f"{base}{path}"


def _referral_stats(db, referral_id: int | None) -> dict[str, int]:
    result = {event: 0 for event in _EVENT_TYPES}
    if referral_id is None:
        return result
    rows = db.execute(select(ShareEvent.event_type, func.count(ShareEvent.id)).where(
        ShareEvent.referral_id == referral_id,
    ).group_by(ShareEvent.event_type)).all()
    for event_type, count in rows:
        result[str(event_type)] = int(count)
    return result


def _payload(db, tenant: Tenant, identity: BaleBotIdentity, *, include_disabled: bool = False,
             bale_user_id: str | int | None = None, referral_code: str | None = None) -> dict[str, object] | None:
    username = _username(identity.username)
    if not username:
        return None
    config = _config(tenant)
    enabled = _enabled(db, tenant, config)
    if not enabled and not include_disabled:
        return None
    referral = None
    if bale_user_id is not None and str(bale_user_id).strip():
        referral = _new_referral(db, str(tenant.bot_id), bale_user_id)
    elif referral_code and is_referral_code(referral_code):
        referral = db.scalar(select(ShareReferral).where(
            ShareReferral.bot_id == tenant.bot_id,
            ShareReferral.referral_code == referral_code,
            ShareReferral.enabled.is_(True),
        ))
    code = referral.referral_code if referral else ""
    name = str(identity.display_name or tenant.display_name or "دستیار مشاور ۲۴").strip()[:200]
    base = APP_BASE_URL.rstrip("/")
    public_path = f"/share/{quote(username, safe='')}"
    official_url = f"https://ble.ir/{username}"
    referral_bot_url = f"{official_url}?start={quote(code, safe='')}" if code else official_url
    share_url = _public_url(username, code)
    logo_encoded = db.scalar(select(CatalogSettings.logo_png).where(CatalogSettings.tenant_id == tenant.id))
    message = (
        f"🏡 {name}\n\n"
        f"🤍 {_description(config)}\n\n"
        "🔎 جست‌وجوی ملک متناسب با بودجه\n"
        "🏠 مشاهدهٔ تصاویر و مشخصات ملک‌ها\n"
        "📍 انتخاب منطقهٔ دلخواه\n"
        "🤝 درخواست بازدید و مشاوره\n\n"
        "✨ راحت‌تر جست‌وجو کن، آگاهانه‌تر انتخاب کن.\n\n"
        "👇 همین حالا دستیار رو امتحان کن:\n\n"
        f"{referral_bot_url}"
    )
    logo_bytes = _decode_logo(logo_encoded)
    image_root = ""
    if logo_bytes:
        version = str(int(tenant.updated_at.timestamp())) if tenant.updated_at else "1"
        image_root = f"{base}{public_path}/image?v={quote(version, safe='')}"
        if code:
            image_root += f"&ref={quote(code, safe='')}"
        image_root += "&variant=logo"
    return {
        "bot_id": str(tenant.bot_id),
        "bot_name": name,
        "username": username,
        "description": _description(config),
        "tagline": _tagline(config),
        "official_url": official_url,
        "referral_bot_url": referral_bot_url,
        "share_url": share_url,
        "message": message,
        # All image URLs intentionally point to the original tenant-owned
        # image. No card, QR code, overlay, crop, or generated fallback is
        # produced by the sharing flow.
        "share_image_url": image_root,
        "share_logo_url": image_root,
        "share_square_url": image_root,
        "share_story_url": image_root,
        "has_custom_logo": bool(logo_bytes),
        "share_enabled": enabled,
        "referral_code": code,
        "referral_active": bool(referral),
        "referral_stats": _referral_stats(db, referral.id if referral else None),
    }


def share_logo_bytes_for_bot(bot_id: str | None) -> bytes | None:
    """Return the approved, original tenant image for direct sharing.

    The value is stored as base64 in the existing catalog settings table.  A
    Missing or malformed images return ``None`` so the caller can send the
    complete text caption without inventing a replacement image.
    """
    current = str(bot_id or "").strip()
    if not current or len(current) > 80:
        return None
    try:
        ensure_db_ready()
        with session_scope() as db:
            encoded = db.scalar(
                select(CatalogSettings.logo_png)
                .join(Tenant, Tenant.id == CatalogSettings.tenant_id)
                .where(Tenant.bot_id == current, Tenant.status != "archived")
            )
        if not encoded:
            return None
        return _decode_logo(encoded)
    except (ValueError, TypeError, OSError):
        return None


def _decode_logo(encoded: str | None) -> bytes | None:
    if not encoded:
        return None
    try:
        value = base64.b64decode(str(encoded), validate=True)
        return value or None
    except (ValueError, TypeError):
        return None


def _tenant_identity(db, *, bot_id: str = "", username: str = ""):
    query = select(Tenant, BaleBotIdentity).join(BaleBotIdentity, BaleBotIdentity.tenant_id == Tenant.id).where(Tenant.status != "archived")
    if bot_id:
        query = query.where(Tenant.bot_id == bot_id)
    else:
        query = query.where(func.lower(BaleBotIdentity.username) == username)
    return db.execute(query).first()


def share_payload_for_bot(bot_id: str | None = None, *, include_disabled: bool = False,
                         bale_user_id: str | int | None = None) -> dict[str, object] | None:
    current = str(bot_id or "").strip()
    if not current or len(current) > 80:
        return None
    ensure_db_ready()
    with session_scope() as db:
        row = _tenant_identity(db, bot_id=current)
        return _payload(db, *row, include_disabled=include_disabled, bale_user_id=bale_user_id) if row else None


def share_payload_for_username(username: str, referral_code: str | None = None) -> dict[str, object] | None:
    candidate = _username(username)
    if not candidate:
        return None
    ensure_db_ready()
    with session_scope() as db:
        row = _tenant_identity(db, username=candidate)
        return _payload(db, *row, referral_code=referral_code) if row else None


def share_enabled_for_bot(bot_id: str | None = None) -> bool:
    """Return the server-side flag; all database failures fail closed."""
    try:
        current = str(bot_id or "").strip()
        if not current or len(current) > 80:
            return False
        ensure_db_ready()
        with session_scope() as db:
            row = _tenant_identity(db, bot_id=current)
            return bool(row and _enabled(db, row[0]))
    except Exception:
        return False


def record_share_event(*, bot_id: str, event_type: str, referral_code: str = "",
                       source: str = "web", visitor_hint: str = "") -> bool:
    """Record one bounded, deduplicated public event without sensitive values."""
    if event_type not in _EVENT_TYPES or source not in _EVENT_SOURCES:
        return False
    ensure_db_ready()
    now = datetime.now(timezone.utc)
    bucket = now.strftime("%Y-%m-%d")
    referral_code = referral_code if is_referral_code(referral_code) else ""
    visitor_key = _digest(f"{bot_id}:{visitor_hint}:{bucket}")
    dedupe = _digest(f"share:{bot_id}:{referral_code}:{event_type}:{source}:{visitor_key}:{bucket}")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id, Tenant.status != "archived"))
        if not tenant or not _enabled(db, tenant):
            return False
        since = now - timedelta(days=1)
        count = db.scalar(select(func.count()).select_from(ShareEvent).where(
            ShareEvent.bot_id == bot_id, ShareEvent.occurred_at >= since,
        )) or 0
        if count >= _MAX_EVENTS_PER_BOT_DAY:
            return False
        referral = None
        if referral_code:
            referral = db.scalar(select(ShareReferral).where(
                ShareReferral.bot_id == bot_id,
                ShareReferral.referral_code == referral_code,
                ShareReferral.enabled.is_(True),
            ))
            if referral is None:
                return False
        if db.scalar(select(ShareEvent.id).where(ShareEvent.dedupe_key == dedupe)):
            return False
        db.add(ShareEvent(bot_id=bot_id, referral_id=referral.id if referral else None,
                          event_type=event_type, source=source, dedupe_key=dedupe,
                          occurred_at=now))
        return True


def record_referral_start(bot_id: str, referral_code: str, bale_user_id: str | int) -> bool:
    """Count a valid Bale deep-link start; this is the verified conversion point."""
    return record_share_event(
        bot_id=bot_id, event_type="bot_start", referral_code=referral_code,
        source="bale", visitor_hint=str(bale_user_id),
    )


def share_stats(db, bot_id: str, *, start: datetime | None = None, end: datetime | None = None) -> dict[str, int]:
    filters = [ShareEvent.bot_id == bot_id]
    if start is not None:
        filters.append(ShareEvent.occurred_at >= start)
    if end is not None:
        filters.append(ShareEvent.occurred_at < end)
    rows = db.execute(select(ShareEvent.event_type, func.count(ShareEvent.id)).where(*filters).group_by(ShareEvent.event_type)).all()
    result = {event: 0 for event in _EVENT_TYPES}
    for event_type, count in rows:
        result[str(event_type)] = int(count)
    result["referrals"] = int(db.scalar(select(func.count()).select_from(ShareReferral).where(ShareReferral.bot_id == bot_id)) or 0)
    return result
