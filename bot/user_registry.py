"""Persist Bale user identity and user-submitted contact data safely."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from core.db import ensure_db_ready, session_scope
from core.models import BotUser, CentralUser, Event
from core.user_directory import insert_once
from sqlalchemy.exc import IntegrityError


def has_bot_user(*, bot_id: str, bale_user_id: object) -> bool:
    user_id = str(bale_user_id or "").strip()
    if not bot_id or not user_id:
        return False
    ensure_db_ready()
    with session_scope() as db:
        return bool(db.scalar(select(BotUser).where(
            BotUser.bot_id == bot_id, BotUser.bale_user_id == user_id,
        )))


def _collected_phone(value, source):
    # Never accept arbitrary/unverified data as a replacement contact.
    import re
    phone = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    phone = phone.replace(" ", "").replace("-", "")
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    elif phone.startswith("0098"):
        phone = "0" + phone[4:]
    elif phone.startswith("98"):
        phone = "0" + phone[2:]
    return phone if re.fullmatch(r"09[0-9]{9}", phone) and str(source or "").startswith(("user_submitted", "legacy")) else None


def upsert_user(*, bot_id: str, bale_user_id: object, chat_id: object | None = None,
                username: str = "", first_name: str = "", last_name: str = "",
                phone: str | None = None, phone_source: str | None = None) -> bool:
    """Upsert a bot-scoped user and report whether the membership was new."""
    user_id = str(bale_user_id or "").strip()
    if not user_id or not bot_id:
        return False
    now = datetime.now(timezone.utc)
    ensure_db_ready()
    with session_scope() as db:
        insert_once(db, CentralUser, {"bale_user_id": user_id, "first_seen_at": now, "last_seen_at": now}, ["bale_user_id"])
        central = db.scalar(select(CentralUser).where(CentralUser.bale_user_id == user_id).with_for_update())
        created = insert_once(db, BotUser, {"bot_id": bot_id, "bale_user_id": user_id, "first_seen_at": now, "last_seen_at": now}, ["bot_id", "bale_user_id"])
        row = db.scalar(select(BotUser).where(BotUser.bot_id == bot_id, BotUser.bale_user_id == user_id).with_for_update())
        collected = _collected_phone(phone, phone_source)
        if not central.phone and row.phone:
            central.phone, central.phone_source = row.phone, row.phone_source
        central.chat_id = str(chat_id).strip() if chat_id is not None and str(chat_id).strip() else central.chat_id
        display = " ".join(x for x in (first_name, last_name) if x).strip()
        central.display_name = central.display_name or display
        central.username = username or central.username or ""
        if collected and not central.phone:
            central.phone = collected
            central.phone_source = phone_source or "user_submitted"
        central.last_seen_at = now
        row.chat_id = str(chat_id).strip() if chat_id is not None and str(chat_id).strip() else row.chat_id
        row.username = username or row.username or ""
        row.first_name = first_name or row.first_name or ""
        row.last_name = last_name or row.last_name or ""
        if collected and not row.phone:
            row.phone = collected
            row.phone_source = phone_source or row.phone_source or "user_submitted"
        row.last_seen_at = now
    return created == 1


def record_interaction(*, bot_id: str, bale_user_id: object, chat_id: object | None,
                       update_key: object | None, event_type: str = "message.received") -> bool:
    """Record one bot-scoped interaction idempotently."""
    user_id = str(bale_user_id or "").strip()
    key = str(update_key or "").strip()
    if not bot_id or not user_id or not key:
        return False
    ensure_db_ready()
    try:
        with session_scope() as db:
            dedupe = f"runtime:{bot_id}:{key}"
            if db.scalar(select(Event).where(Event.dedupe_key == dedupe)):
                return False
            # Store only identity metadata, never message bodies/phones/tokens.
            import json
            db.add(Event(bot_id=bot_id, bale_user_id=user_id, event_type=event_type,
                         dedupe_key=dedupe, payload_json=json.dumps({"chat_id": str(chat_id) if chat_id is not None else None})))
        return True
    except IntegrityError:
        return False

