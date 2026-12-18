"""Automatic Bale linking for AI Chat CRM accounts (manager/advisor).

One one-time invite link per CRM account, delivered through the dedicated
AI Chat reporter bot (``ReporterBot`` singleton ``ai_chat`` in the main
platform DB). The user opens the link, presses Start, and the Bale user/chat
ids are taken from the real update. A Bale id can belong to at most one
account: re-linking requires revoking the previous link first.

Token resolution order for the dedicated reporter:
1. ``AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN`` env (explicit deployment config)
2. The encrypted token stored on the ``ai_chat`` ReporterBot row (decrypted
   with ``decrypt_ai_chat_reporter_token``)
3. Nothing -> callers fail closed with a safe message. The central
   (general) reporter token is NEVER used here.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import Column, Integer, MetaData, String, Table, and_, select, update

_metadata = MetaData()
links_table = Table(
    "ai_chat_crm_bale_links", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("account_panel", String(16), nullable=False, index=True),   # manager|advisor
    Column("account_subject", String(255), nullable=False, index=True),
    Column("account_username", String(128), nullable=False, default=""),
    Column("token_hash", String(64), nullable=False, unique=True, index=True),
    Column("link_text", String(512), nullable=False, default=""),
    Column("status", String(24), nullable=False, default="pending", index=True),
    Column("bale_user_id", String(64), nullable=False, default=""),
    Column("bale_chat_id", String(64), nullable=False, default=""),
    Column("created_by_subject", String(255), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
    Column("confirmed_at", Integer),
    Column("expires_at", Integer, nullable=False, index=True),
)
TABLES = (links_table,)

TTL_SECONDS = 24 * 60 * 60
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,80}$")


def ensure_schema(engine) -> None:
    if engine is not None:
        _metadata.create_all(engine, tables=list(TABLES), checkfirst=True)


def _hash(raw: str) -> str:
    return hashlib.sha256(str(raw or "").encode("utf-8")).hexdigest()


def resolve_reporter_token(env=None, db=None) -> str | None:
    """Dedicated AI Chat reporter token only; never the central bot token."""
    import os
    e = os.environ if env is None else env
    token = str(e.get("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN") or "").strip()
    if token:
        return token
    if db is None:
        return None
    try:
        from core.models import ReporterBot
        from core.security import decrypt_ai_chat_reporter_token
        row = db.scalar(select(ReporterBot).where(
            ReporterBot.singleton_key == "ai_chat"))
        if row is not None and row.token_ciphertext and row.bale_bot_id:
            plain = decrypt_ai_chat_reporter_token(row.token_ciphertext)
            return plain or None
    except Exception:
        return None
    return None


def reporter_bot_username(db=None) -> str:
    if db is None:
        return ""
    try:
        from core.models import ReporterBot
        row = db.scalar(select(ReporterBot).where(
            ReporterBot.singleton_key == "ai_chat"))
        return str(row.username or "").strip() if row is not None else ""
    except Exception:
        return ""


def create_link(engine, *, panel: str, subject: str, username: str,
                created_by: str, now: int, ttl: int = TTL_SECONDS,
                bot_username: str = "") -> tuple[str, str]:
    """Create a fresh one-time link; any live pending link is revoked."""
    ensure_schema(engine)
    raw = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        conn.execute(update(links_table).where(and_(
            links_table.c.account_panel == panel,
            links_table.c.account_subject == subject,
            links_table.c.status == "pending")).values(status="revoked"))
        conn.execute(links_table.insert().values(
            account_panel=panel, account_subject=subject,
            account_username=str(username or "")[:128],
            token_hash=_hash(raw), status="pending",
            link_text="", created_by_subject=str(created_by or ""),
            created_at=int(now), expires_at=int(now) + int(ttl)))
    url = f"https://ble.ir/{(bot_username or '').strip()}?start=aicrm_{raw}"
    with engine.begin() as conn:
        conn.execute(update(links_table).where(
            links_table.c.token_hash == _hash(raw)).values(link_text=url[:512]))
    return raw, url


def public_link(engine, *, panel: str, subject: str, now: int) -> dict:
    """Current link state for an account (no raw token ever returned)."""
    ensure_schema(engine)
    with engine.begin() as conn:
        row = conn.execute(select(links_table).where(
            links_table.c.account_panel == panel,
            links_table.c.account_subject == subject).order_by(
            links_table.c.id.desc()).limit(1)).mappings().first()
    if row is None:
        return {"status": "pending", "bale_user_id": "", "bale_chat_id": "",
                "expires_at": 0, "confirmed_at": None}
    status = str(row["status"])
    if status == "pending" and int(row["expires_at"]) <= int(now):
        status = "expired"
    return {"status": status, "bale_user_id": row["bale_user_id"] or "",
            "bale_chat_id": row["bale_chat_id"] or "",
            "expires_at": int(row["expires_at"] or 0),
            "confirmed_at": row["confirmed_at"]}


def confirmed_bale_id(engine, *, panel: str, subject: str) -> str:
    """Bale user id of a confirmed link, else '' (notifications stay off)."""
    ensure_schema(engine)
    with engine.begin() as conn:
        row = conn.execute(select(links_table).where(and_(
            links_table.c.account_panel == panel,
            links_table.c.account_subject == subject,
            links_table.c.status == "confirmed"))).mappings().first()
    return str(row["bale_user_id"]) if row and row["bale_user_id"] else ""


def confirm_link(engine, *, raw_token: str, bale_user_id: str,
                 bale_chat_id: str, now: int) -> dict:
    """Consume a one-time link with the real Bale ids from the update.

    Idempotent for the same account+Bale pair; raises ValueError with a
    safe codeotherwise (invalid/expired/revoked/bale_already_linked).
    """
    ensure_schema(engine)
    raw = str(raw_token or "").strip()
    if not _TOKEN_RE.fullmatch(raw):
        raise ValueError("invalid_link")
    digest = _hash(raw)
    with engine.begin() as conn:
        row = conn.execute(select(links_table).where(
            links_table.c.token_hash == digest)).mappings().first()
        if row is None:
            raise ValueError("invalid_link")
        if row["status"] == "confirmed":
            if (str(row["bale_user_id"]) == str(bale_user_id)
                    and str(row["bale_chat_id"]) == str(bale_chat_id)):
                return dict(row)
            raise ValueError("link_already_used")
        if row["status"] != "pending":
            raise ValueError("invalid_link")
        if int(row["expires_at"]) <= int(now):
            conn.execute(update(links_table).where(
                links_table.c.id == row["id"]).values(status="expired"))
            raise ValueError("link_expired")
        # One Bale account -> at most one CRM account (any panel).
        other = conn.execute(select(links_table.c.id).where(and_(
            links_table.c.bale_user_id == str(bale_user_id),
            links_table.c.status == "confirmed",
            links_table.c.id != row["id"]))).first()
        if other is not None:
            raise ValueError("bale_already_linked")
        claimed = conn.execute(update(links_table).where(and_(
            links_table.c.id == row["id"],
            links_table.c.status == "pending",
            links_table.c.expires_at > int(now))).values(
            status="confirmed", bale_user_id=str(bale_user_id)[:64],
            bale_chat_id=str(bale_chat_id)[:64],
            confirmed_at=int(now)).execution_options(synchronize_session=False))
        if int(claimed.rowcount or 0) != 1:
            raise ValueError("invalid_link")
        out = dict(row)
        out.update(status="confirmed", bale_user_id=str(bale_user_id),
                   bale_chat_id=str(bale_chat_id), confirmed_at=int(now))
        return out


def revoke_link(engine, *, panel: str, subject: str, now: int) -> bool:
    ensure_schema(engine)
    with engine.begin() as conn:
        r = conn.execute(update(links_table).where(and_(
            links_table.c.account_panel == panel,
            links_table.c.account_subject == subject,
            links_table.c.status.in_(("pending", "confirmed")))).values(
            status="revoked").execution_options(synchronize_session=False))
    return int(r.rowcount or 0) > 0


def _now_dt(ts: int) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def confirmation_message(*, username: str, panel: str,
                         password_link: str, panel_url: str) -> str:
    title = "پنل مدیر" if panel == "manager" else "پنل مشاور"
    return (
        "✅ حساب بلهٔ شما به سامانه متصل شد.\n\n"
        f"نام کاربری: {username}\n"
        f"لینک تعیین رمز عبور:\n{password_link}\n\n"
        f"آدرس {title}:\n{panel_url}\n\n"
        "پس از ورود، برنامه را روی گوشی خود نصب کنید."
    )



def last_link_text(engine, *, panel: str, subject: str) -> str:
    """Raw invite URL of the newest pending link (creator response only)."""
    ensure_schema(engine)
    with engine.begin() as conn:
        row = conn.execute(select(links_table.c.link_text).where(and_(
            links_table.c.account_panel == panel,
            links_table.c.account_subject == subject,
            links_table.c.status == "pending")).order_by(
            links_table.c.id.desc()).limit(1)).mappings().first()
    return str(row["link_text"]) if row and row["link_text"] else ""
