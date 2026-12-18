"""Advisor accounts for the manager panel (Phase 05).

One row per advisor. The Keycloak user is the real login (role
AI_CHAT_CRM_ADVISOR); this table only keeps profile data, the Bale user id,
invite state and delivery status. No password is stored or sent.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from sqlalchemy import Column, Integer, MetaData, String, Table, and_, inspect, insert, select, update

from ai_chat.core.ai_chat_crm_auth import AuthRepository, _hash
from ai_chat.core.ai_chat_crm_authorization import validate_advisor_invitation

_metadata = MetaData()
advisors_table = Table(
    "ai_chat_crm_advisors", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("first_name", String(120), nullable=False, default=""),
    Column("last_name", String(120), nullable=False, default=""),
    Column("mobile", String(32), nullable=False, default=""),
    Column("bale_user_id", String(32), nullable=False, default=""),
    Column("username", String(64), nullable=False, unique=True),
    Column("keycloak_subject", String(255), nullable=False, default=""),
    Column("status", String(32), nullable=False, default="pending_activation"),
    Column("invite_token_hash", String(64), nullable=False, default=""),
    Column("invite_expires_at", Integer, nullable=False, default=0),
    Column("invite_delivery_status", String(32), nullable=False, default="not_sent"),
    Column("invite_sent_at", Integer),
    Column("created_by_subject", String(255), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
    Column("updated_at", Integer, nullable=False),
)
ADVISOR_TABLES = (advisors_table,)
INVITE_TTL_SECONDS = 24 * 60 * 60
_MOBILE = re.compile(r"^09\d{9}$")
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
PUBLIC_FIELDS = ("id", "first_name", "last_name", "mobile", "bale_user_id", "username",
                 "keycloak_subject", "status", "invite_expires_at", "invite_delivery_status",
                 "invite_sent_at", "created_at", "created_by_subject", "updated_at")


def ensure_schema(engine) -> None:
    if not inspect(engine).has_table(advisors_table.name):
        _metadata.create_all(engine, tables=list(ADVISOR_TABLES), checkfirst=True)


def _now(clock) -> int:
    return int(clock())


def generate_username(first_name: str, last_name: str, exists) -> str:
    slug = re.sub(r"[^a-z0-9]+", ".", f"{first_name} {last_name}".lower().strip()).strip(".")
    if not slug or not slug[0].isalpha() and not slug[0].isdigit():
        slug = "advisor"
    slug = slug[:40].strip(".") or "advisor"
    if len(slug) < 3:
        slug = (slug + ".advisor")[:40]
    candidate, n = slug, 1
    while exists(candidate):
        n += 1
        candidate = f"{slug}{n}"[:64]
    return candidate


class AdvisorRepository:
    def __init__(self, engine, auth_repository: AuthRepository | None = None):
        self.engine = engine
        self.auth_repository = auth_repository or AuthRepository(engine)

    def _row(self, row) -> dict | None:
        return {k: row[k] for k in PUBLIC_FIELDS} if row else None

    def create(self, values: dict) -> dict:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(insert(advisors_table).values(**values))
            row = conn.execute(select(advisors_table).where(
                advisors_table.c.username == values["username"])).mappings().first()
        return self._row(row)  # type: ignore[return-value]

    def get(self, advisor_id: int) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(advisors_table).where(
                advisors_table.c.id == advisor_id)).mappings().first()
        return self._row(row)

    def get_by_token_hash(self, token_hash: str) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(advisors_table).where(
                advisors_table.c.invite_token_hash == token_hash)).mappings().first()
        return self._row(row)

    def get_by_username(self, username: str) -> dict | None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            row = conn.execute(select(advisors_table).where(
                advisors_table.c.username == username)).mappings().first()
        return self._row(row)

    def username_exists(self, username: str) -> bool:
        return self.get_by_username(username) is not None

    def list(self, query: str = "") -> list[dict]:
        ensure_schema(self.engine)
        q = (query or "").strip()
        with self.engine.begin() as conn:
            stmt = select(advisors_table).order_by(advisors_table.c.id.desc())
            rows = conn.execute(stmt).mappings().all()
        out = [self._row(r) for r in rows]
        if q:
            ql = q.lower()
            out = [r for r in out if r and ql in " ".join(
                str(r.get(k, "")) for k in ("first_name", "last_name", "mobile", "username", "bale_user_id")).lower()]
        return [r for r in out if r]

    def update(self, advisor_id: int, values: dict, now: int) -> dict | None:
        ensure_schema(self.engine)
        values = {k: v for k, v in values.items() if k in
                  ("first_name", "last_name", "mobile", "username", "status", "keycloak_subject")}
        if not values:
            return self.get(advisor_id)
        with self.engine.begin() as conn:
            conn.execute(update(advisors_table).where(advisors_table.c.id == advisor_id)
                         .values(**values, updated_at=now))
        return self.get(advisor_id)

    def set_invite(self, advisor_id: int, token_hash: str, expires_at: int, now: int) -> None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(advisors_table).where(advisors_table.c.id == advisor_id).values(
                invite_token_hash=token_hash, invite_expires_at=expires_at,
                invite_delivery_status="pending", updated_at=now))

    def set_delivery(self, advisor_id: int, status: str, now: int) -> None:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            conn.execute(update(advisors_table).where(advisors_table.c.id == advisor_id).values(
                invite_delivery_status=status,
                invite_sent_at=now if status == "sent" else advisors_table.c.invite_sent_at,
                updated_at=now))

    def consume_invite(self, advisor_id: int, token_hash: str, now: int) -> bool:
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            result = conn.execute(update(advisors_table).where(and_(
                advisors_table.c.id == advisor_id,
                advisors_table.c.invite_token_hash == token_hash,
                advisors_table.c.invite_expires_at > now,
                advisors_table.c.status == "pending_activation",
            )).values(invite_token_hash="", status="active", updated_at=now))
            return int(result.rowcount or 0) == 1

    def revoke_sessions(self, subject: str, reason: str, now: int) -> int:
        if not subject:
            return 0
        return self.auth_repository.revoke_subject_sessions(subject, reason, now)


def validate_advisor_input(first_name: str, last_name: str, mobile: str, bale_user_id: str = "", username: str = "") -> dict:
    # Bale id is never entered manually any more: it is captured from the
    # real /start message via the one-time invite link. Legacy callers may
    # still pass a value; it is validated but normally left empty here.
    first, last = (first_name or "").strip(), (last_name or "").strip()
    mob = re.sub(r"[\s-]", "", mobile or "")
    bale = (bale_user_id or "").strip()
    if not first or len(first) > 120 or not last or len(last) > 120:
        raise ValueError("نام و نام خانوادگی لازم است")
    if not _MOBILE.fullmatch(mob):
        raise ValueError("شمارهٔ موبایل معتبر نیست")
    if bale and not re.fullmatch(r"[0-9]{4,32}", bale):
        raise ValueError("شناسهٔ تأییدشدهٔ کاربر در بله معتبر نیست")
    user = (username or "").strip().lower()
    if user and not _USERNAME.fullmatch(user):
        raise ValueError("نام کاربری معتبر نیست")
    return {"first_name": first, "last_name": last, "mobile": mob, "bale_user_id": bale, "username": user}


def make_invite(now: int) -> tuple[str, str, int]:
    raw = secrets.token_urlsafe(48)
    return raw, hashlib.sha256(raw.encode()).hexdigest(), now + INVITE_TTL_SECONDS


def invite_link(raw_token: str) -> str:
    return f"https://orbit-c9.advisor24.ir/activate?token={raw_token}"


def check_invite_contract(username: str, bale_user_id: str, token_hash: str, expires_at: int, now: int) -> None:
    validate_advisor_invitation(
        advisor_username=username, role="AI_CHAT_CRM_ADVISOR", bale_user_id=bale_user_id,
        one_time_token_hash=token_hash,
        expires_at=datetime.fromtimestamp(expires_at, tz=timezone.utc),
        now=datetime.fromtimestamp(now, tz=timezone.utc))
