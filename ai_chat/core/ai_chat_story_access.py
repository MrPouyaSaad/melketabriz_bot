"""Story capability access infrastructure (shared by AI Chat and CRM).

Provides:
- allowlist management for phone numbers (superadmin)
- Bale identity connection for an allowlisted phone
- one-time 4-digit OTP with expiry/rate limits
- server-side story sessions (scope=story)
- usage event recording

All tables are additive and created with checkfirst=True.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import Any

from sqlalchemy import (
    Column, Integer, MetaData, String, Table, Boolean, and_, select, update, delete, func, text,
)

_metadata = MetaData()

story_allowlist = Table(
    "ai_chat_story_access", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("phone", String(20), nullable=False, unique=True, index=True),
    Column("bale_user_id", String(64), nullable=False, default=""),
    Column("bale_chat_id", String(64), nullable=False, default=""),
    Column("connection_status", String(16), nullable=False, default="pending"),
    Column("enabled", Boolean, nullable=False, default=True),
    Column("created_by", String(255), nullable=False, default=""),
    Column("full_name", String(255), nullable=False, default=""),
    Column("notes", String(1000), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
    Column("updated_at", Integer, nullable=False),
    Column("last_used_at", Integer),
)

story_bale_links = Table(
    "ai_chat_story_bale_links", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("phone", String(20), nullable=False, index=True),
    Column("token_hash", String(64), nullable=False, unique=True, index=True),
    Column("status", String(16), nullable=False, default="pending"),
    Column("bale_user_id", String(64), nullable=False, default=""),
    Column("bale_chat_id", String(64), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
    Column("expires_at", Integer, nullable=False, index=True),
)

story_otp = Table(
    "ai_chat_story_otp", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("phone", String(20), nullable=False, index=True),
    Column("code_hash", String(128), nullable=False),
    Column("salt", String(64), nullable=False),
    Column("expires_at", Integer, nullable=False, index=True),
    Column("attempts", Integer, nullable=False, default=0),
    Column("max_attempts", Integer, nullable=False, default=5),
    Column("used", Integer, nullable=False, default=0),
    Column("created_at", Integer, nullable=False),
    Column("ip", String(64), nullable=False, default=""),
    Column("bale_user_id", String(64), nullable=False, default=""),
)

story_sessions = Table(
    "ai_chat_story_sessions", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("token_hash", String(64), nullable=False, unique=True, index=True),
    Column("phone", String(20), nullable=False, index=True),
    Column("bale_user_id", String(64), nullable=False, default=""),
    Column("scope", String(16), nullable=False, default="story"),
    Column("created_at", Integer, nullable=False),
    Column("expires_at", Integer, nullable=False, index=True),
    Column("last_used_at", Integer),
    Column("revoked", Integer, nullable=False, default=0),
)

story_events = Table(
    "ai_chat_story_events", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("phone", String(20), nullable=False, default=""),
    Column("bale_user_id", String(64), nullable=False, default=""),
    Column("property_code", String(64), nullable=False, default=""),
    Column("action", String(32), nullable=False),
    Column("result", String(32), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("ip", String(64), nullable=False, default=""),
)

TABLES = (story_allowlist, story_bale_links, story_otp, story_sessions, story_events)


_SCHEMA_READY: set = set()
_SCHEMA_LOCK = __import__("threading").Lock()


def ensure_schema(engine) -> None:
    """Create story tables once per engine per process.

    Previously this ran CREATE/ALTER TABLE on every story request. On
    PostgreSQL those statements take table locks and can wait behind a long
    transaction, which surfaced as 504 responses from the admin panel.
    The cache key includes the engine URL so a reused Python id for a
    different database can never skip a required schema check.
    """
    if engine is None:
        return
    key = (id(engine), str(getattr(engine, "url", "")))
    if key in _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY:
            return
        _metadata.create_all(engine, tables=list(TABLES), checkfirst=True)
        for col_sql in ("full_name VARCHAR(255)", "notes VARCHAR(1000)"):
            col_name = col_sql.split()[0]
            try:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE ai_chat_story_access ADD COLUMN IF NOT EXISTS " + col_name + " " + col_sql.split(" ", 1)[1]))
            except Exception:
                try:
                    with engine.begin() as conn:
                        conn.execute(text("ALTER TABLE ai_chat_story_access ADD COLUMN " + col_name + " " + col_sql.split(" ", 1)[1]))
                except Exception:
                    pass
        _SCHEMA_READY.add(key)


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# طرح استوری اختصاصی بر اساس شمارهٔ مجاز (تشخیص خودکار؛ بقیهٔ شماره‌ها «default»).
# Cléها باید شمارهٔ نرمال‌شده (09xxxxxxxxx) باشند. مقدار، کلید طرح در فرانت‌اند است.
DEFAULT_STORY_DESIGN = "default"
SPECIAL_STORY_DESIGN_PHONES = {
    "09364386426": "fati",
}


def story_design_for_phone(value: Any) -> str:
    """Return the story template key for a phone number (normalized)."""
    phone = normalize_phone(value)
    return SPECIAL_STORY_DESIGN_PHONES.get(phone, DEFAULT_STORY_DESIGN) if phone else DEFAULT_STORY_DESIGN


def normalize_phone(value: Any) -> str:
    raw = str(value or "").strip().translate(_PERSIAN_DIGITS)
    raw = re.sub(r"[\s\-()]+", "", raw)
    if raw.startswith("+98"):
        raw = "0" + raw[3:]
    elif raw.startswith("0098"):
        raw = "0" + raw[4:]
    elif raw.startswith("98") and len(raw) == 12:
        raw = "0" + raw[2:]
    if re.fullmatch(r"09[0-9]{9}", raw):
        return raw
    return ""


def _hash_code(code: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 120000).hex()


def _hash_token(raw: str) -> str:
    return hashlib.sha256(str(raw or "").encode("utf-8")).hexdigest()


# ---------------- allowlist ----------------
def allowlist_list(engine, q: str = "") -> list[dict]:
    ensure_schema(engine)
    q = str(q or "").strip()
    q_norm = normalize_phone(q) if q else ""
    now = int(time.time())
    with engine.begin() as conn:
        rows = [dict(r) for r in conn.execute(select(story_allowlist).order_by(story_allowlist.c.id.desc())).mappings().all()]
        sessions = [dict(r) for r in conn.execute(select(story_sessions)).mappings().all()]
        events = [dict(r) for r in conn.execute(select(story_events)).mappings().all()]
    by_session: dict[str, list[dict]] = {}
    for s in sessions:
        by_session.setdefault(str(s.get("phone") or ""), []).append(s)
    by_event: dict[str, list[dict]] = {}
    for e in events:
        by_event.setdefault(str(e.get("phone") or ""), []).append(e)
    out = []
    for r in rows:
        phone = str(r.get("phone") or "")
        haystack = phone + " " + str(r.get("full_name") or "") + " " + str(r.get("bale_user_id") or "") + " " + str(r.get("notes") or "")
        if q and q not in haystack and not (q_norm and q_norm in phone):
            continue
        active_sessions = 0
        for s in by_session.get(phone, []):
            if not int(s.get("revoked") or 0) and int(s.get("expires_at") or 0) > now:
                active_sessions += 1
        usage = sum(1 for e in by_event.get(phone, []) if str(e.get("result") or "") == "success")
        last_activity = r.get("last_used_at")
        ev_times = [int(e.get("created_at") or 0) for e in by_event.get(phone, [])]
        if ev_times:
            last_activity = max([int(last_activity or 0)] + ev_times)
        item = dict(r)
        item["active_sessions"] = active_sessions
        item["usage_count"] = usage
        item["last_activity"] = last_activity
        out.append(item)
    return out


def allowlist_get(engine, phone: str) -> dict | None:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    if not phone:
        return None
    with engine.begin() as conn:
        row = conn.execute(select(story_allowlist).where(story_allowlist.c.phone == phone)).mappings().first()
    return dict(row) if row else None


def allowlist_add(engine, phone: str, created_by: str, now: int, full_name: str = "", notes: str = "", enabled: bool = True) -> dict:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    if not phone:
        raise ValueError("invalid_phone")
    with engine.begin() as conn:
        exists = conn.execute(select(story_allowlist.c.id).where(story_allowlist.c.phone == phone)).first()
        if exists:
            raise ValueError("duplicate_phone")
        conn.execute(story_allowlist.insert().values(
            phone=phone, created_by=str(created_by or ""), created_at=int(now),
            updated_at=int(now), enabled=bool(enabled), connection_status="pending",
            full_name=str(full_name or "")[:255], notes=str(notes or "")[:1000]))
    return allowlist_get(engine, phone)


def allowlist_update(engine, phone: str, *, enabled: bool | None = None,
                     new_phone: str | None = None, full_name: str | None = None,
                     notes: str | None = None, now: int) -> dict:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    if not phone:
        raise ValueError("invalid_phone")
    values: dict[str, Any] = {"updated_at": int(now)}
    if enabled is not None:
        values["enabled"] = bool(enabled)
    if new_phone:
        np = normalize_phone(new_phone)
        if not np:
            raise ValueError("invalid_phone")
        values["phone"] = np
    if full_name is not None:
        values["full_name"] = str(full_name or "")[:255]
    if notes is not None:
        values["notes"] = str(notes or "")[:1000]
    with engine.begin() as conn:
        row = conn.execute(select(story_allowlist.c.id).where(story_allowlist.c.phone == phone)).first()
        if not row:
            raise ValueError("not_found")
        if "phone" in values and values["phone"] != phone:
            dup = conn.execute(select(story_allowlist.c.id).where(story_allowlist.c.phone == values["phone"])).first()
            if dup:
                raise ValueError("duplicate_phone")
        conn.execute(update(story_allowlist).where(story_allowlist.c.phone == phone).values(**values))
    target = values.get("phone", phone)
    if enabled is False:
        revoke_sessions_for_phone(engine, phone, now)
        revoke_sessions_for_phone(engine, target, now)
    return allowlist_get(engine, target)


def allowlist_delete(engine, phone: str) -> bool:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    if not phone:
        return False
    with engine.begin() as conn:
        r = conn.execute(delete(story_allowlist).where(story_allowlist.c.phone == phone))
        conn.execute(delete(story_bale_links).where(story_bale_links.c.phone == phone))
        conn.execute(delete(story_otp).where(story_otp.c.phone == phone))
    revoke_sessions_for_phone(engine, phone, int(time.time()))
    return int(r.rowcount or 0) > 0


def allowlist_set_bale(engine, phone: str, bale_user_id: str, bale_chat_id: str, now: int) -> None:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    with engine.begin() as conn:
        conn.execute(update(story_allowlist).where(story_allowlist.c.phone == phone).values(
            bale_user_id=str(bale_user_id or "")[:64],
            bale_chat_id=str(bale_chat_id or "")[:64],
            connection_status="connected", updated_at=int(now)))


# ---------------- bale link ----------------
def create_bale_link(engine, phone: str, now: int, ttl: int = 24 * 60 * 60,
                     bot_username: str = "") -> tuple[str, str]:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    raw = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        conn.execute(update(story_bale_links).where(
            story_bale_links.c.phone == phone,
            story_bale_links.c.status == "pending").values(status="revoked"))
        conn.execute(story_bale_links.insert().values(
            phone=phone, token_hash=_hash_token(raw), status="pending",
            created_at=int(now), expires_at=int(now) + int(ttl)))
    url = f"https://ble.ir/{(bot_username or '').strip()}?start=story_{raw}"
    return raw, url


def confirm_bale_link(engine, raw_token: str, bale_user_id: str, bale_chat_id: str, now: int) -> str:
    ensure_schema(engine)
    raw = str(raw_token or "").strip()
    if not raw:
        raise ValueError("invalid_link")
    digest = _hash_token(raw)
    with engine.begin() as conn:
        row = conn.execute(select(story_bale_links).where(
            story_bale_links.c.token_hash == digest)).mappings().first()
        if row is None:
            raise ValueError("invalid_link")
        if row["status"] == "confirmed":
            if str(row["bale_user_id"]) == str(bale_user_id):
                return str(row["phone"])
            raise ValueError("link_already_used")
        if row["status"] != "pending":
            raise ValueError("invalid_link")
        if int(row["expires_at"]) <= int(now):
            conn.execute(update(story_bale_links).where(
                story_bale_links.c.id == row["id"]).values(status="expired"))
            raise ValueError("link_expired")
        # one bale account -> at most one phone
        other = conn.execute(select(story_allowlist.c.phone).where(
            story_allowlist.c.bale_user_id == str(bale_user_id),
            story_allowlist.c.connection_status == "connected")).first()
        if other is not None and str(other[0]) != str(row["phone"]):
            raise ValueError("bale_already_linked")
        claimed = conn.execute(update(story_bale_links).where(
            and_(story_bale_links.c.id == row["id"],
                 story_bale_links.c.status == "pending",
                 story_bale_links.c.expires_at > int(now))).values(
            status="confirmed", bale_user_id=str(bale_user_id)[:64],
            bale_chat_id=str(bale_chat_id)[:64]).execution_options(synchronize_session=False))
        if int(claimed.rowcount or 0) != 1:
            raise ValueError("invalid_link")
        # Update the allowlist row in the SAME transaction. Calling
        # allowlist_set_bale() here would open a second transaction on the
        # same engine, which deadlocks on SQLite and can wait on locks in
        # PostgreSQL.
        conn.execute(update(story_allowlist).where(
            story_allowlist.c.phone == str(row["phone"])).values(
            bale_user_id=str(bale_user_id or "")[:64],
            bale_chat_id=str(bale_chat_id or "")[:64],
            connection_status="connected",
            updated_at=int(now)))
    return str(row["phone"])


# ---------------- otp ----------------
OTP_TTL = 3 * 60
RESEND_COOLDOWN = 60
MAX_PER_PHONE_15M = 5
MAX_PER_IP_15M = 10


def otp_request_allowed(engine, phone: str, ip: str, now: int) -> tuple[bool, str]:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    cutoff = int(now) - 15 * 60
    with engine.begin() as conn:
        phone_count = conn.execute(select(func.count()).select_from(story_otp).where(
            story_otp.c.phone == phone, story_otp.c.created_at >= cutoff)).scalar() or 0
        ip_count = conn.execute(select(func.count()).select_from(story_otp).where(
            story_otp.c.ip == ip, story_otp.c.created_at >= cutoff)).scalar() or 0
        last = conn.execute(select(story_otp.c.created_at).where(
            story_otp.c.phone == phone).order_by(story_otp.c.id.desc()).limit(1)).scalar()
    if phone_count >= MAX_PER_PHONE_15M:
        return False, "rate_limit_phone"
    if ip_count >= MAX_PER_IP_15M:
        return False, "rate_limit_ip"
    if last and int(now) - int(last) < RESEND_COOLDOWN:
        return False, "resend_cooldown"
    return True, ""


def otp_create(engine, phone: str, bale_user_id: str, ip: str, now: int) -> str:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    code = f"{secrets.randbelow(10000):04d}"
    salt = secrets.token_hex(16)
    with engine.begin() as conn:
        conn.execute(story_otp.insert().values(
            phone=phone, code_hash=_hash_code(code, salt), salt=salt,
            expires_at=int(now) + OTP_TTL, attempts=0, max_attempts=5,
            used=0, created_at=int(now), ip=str(ip or ""), bale_user_id=str(bale_user_id or "")))
    return code


def otp_verify(engine, phone: str, code: str, ip: str, now: int) -> str | None:
    """Return raw session token on success, None on failure."""
    ensure_schema(engine)
    phone = normalize_phone(phone)
    code = str(code or "").strip()
    if not re.fullmatch(r"[0-9]{4}", code):
        return None
    with engine.begin() as conn:
        row = conn.execute(select(story_otp).where(
            story_otp.c.phone == phone).order_by(story_otp.c.id.desc()).limit(1)).mappings().first()
        if row is None:
            return None
        if int(row["used"]) == 1:
            return None
        if int(row["expires_at"]) <= int(now):
            return None
        if int(row["attempts"]) >= int(row["max_attempts"]):
            return None
        # disabled allowlist entries must not create a session
        al = conn.execute(select(story_allowlist).where(
            story_allowlist.c.phone == phone)).mappings().first()
        if (al is None or not al["enabled"] or al["connection_status"] != "connected"
                or not al["bale_user_id"] or al["bale_user_id"] != row["bale_user_id"]):
            return None
        if not hmac.compare_digest(row["code_hash"], _hash_code(code, row["salt"])):
            conn.execute(update(story_otp).where(story_otp.c.id == row["id"]).values(
                attempts=int(row["attempts"]) + 1))
            return None
        claimed = conn.execute(update(story_otp).where(
            story_otp.c.id == row["id"], story_otp.c.used == 0).values(used=1))
        if claimed.rowcount != 1:
            return None
    # create session
    raw = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        conn.execute(story_sessions.insert().values(
            token_hash=_hash_token(raw), phone=phone,
            bale_user_id=str(row["bale_user_id"] or ""), scope="story",
            created_at=int(now), expires_at=int(now) + SESSION_TTL,
            last_used_at=int(now), revoked=0))
    # update last_used
    with engine.begin() as conn:
        conn.execute(update(story_allowlist).where(story_allowlist.c.phone == phone).values(
            last_used_at=int(now), updated_at=int(now)))
    return raw


# ---------------- sessions ----------------
SESSION_TTL = 30 * 24 * 60 * 60


def session_validate(engine, raw_token: str, now: int) -> dict | None:
    ensure_schema(engine)
    raw = str(raw_token or "").strip()
    if not raw:
        return None
    digest = _hash_token(raw)
    with engine.begin() as conn:
        row = conn.execute(select(story_sessions).where(
            story_sessions.c.token_hash == digest)).mappings().first()
        if row is None:
            return None
        if int(row["revoked"]) == 1:
            return None
        if int(row["expires_at"]) <= int(now):
            return None
        # check allowlist still enabled
        al = conn.execute(select(story_allowlist).where(
            story_allowlist.c.phone == row["phone"])).mappings().first()
        if (al is None or not al["enabled"] or al["connection_status"] != "connected"
                or not al["bale_user_id"] or al["bale_user_id"] != row["bale_user_id"]):
            conn.execute(update(story_sessions).where(
                story_sessions.c.token_hash == digest).values(revoked=1))
            return None
        conn.execute(update(story_sessions).where(
            story_sessions.c.token_hash == digest).values(last_used_at=int(now)))
    return {
        "phone": row["phone"],
        "bale_user_id": row["bale_user_id"] or "",
        "scope": row["scope"],
        "expires_at": int(row["expires_at"]),
    }


def session_logout(engine, raw_token: str) -> None:
    ensure_schema(engine)
    raw = str(raw_token or "").strip()
    if not raw:
        return
    with engine.begin() as conn:
        conn.execute(update(story_sessions).where(
            story_sessions.c.token_hash == _hash_token(raw)).values(revoked=1))


def revoke_sessions_for_phone(engine, phone: str, now: int) -> None:
    ensure_schema(engine)
    phone = normalize_phone(phone)
    with engine.begin() as conn:
        conn.execute(update(story_sessions).where(
            story_sessions.c.phone == phone).values(revoked=1))


# ---------------- events ----------------
def record_event(engine, phone: str, bale_user_id: str, property_code: str,
                 action: str, result: str, ip: str, now: int) -> None:
    ensure_schema(engine)
    with engine.begin() as conn:
        conn.execute(story_events.insert().values(
            phone=normalize_phone(phone) or str(phone or ""),
            bale_user_id=str(bale_user_id or "")[:64],
            property_code=str(property_code or "")[:64],
            action=str(action or "")[:32],
            result=str(result or "")[:32],
            created_at=int(now), ip=str(ip or "")[:64]))
