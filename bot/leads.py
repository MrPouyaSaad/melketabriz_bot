# bot/leads.py
"""
ذخیره leads + ارسال به ادمین + ارسال به کاربر.
⚠️ admin_chat_ids فقط از config.json خوانده می‌شود (چندتایی).
"""

import json
import os
import time
import hashlib

from .send import send_text
from . import config_loader as CFG


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


LEADS_FILE = os.path.join(
    os.getenv("BOT_DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "leads.jsonl",
)


def get_admin_chat_ids() -> list:
    """خواندن admin_chat_ids از config.json — بدون fallback hardcode."""
    return CFG.get_admin_chat_ids()


def save_lead(lead: dict) -> bool:
    saved = False
    try:
        with open(LEADS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(lead, ensure_ascii=False) + "\n")
        saved = True
        lead_type = lead.get("type", "?")
        extra = ""
        if lead_type == "visit_multi":
            extra = f" | files={lead.get('count', 0)}"
        elif lead_type == "sale":
            extra = f" | ref={lead.get('ref', '?')}"
        elif lead_type == "free_consult":
            extra = f" | source={lead.get('source', '?')}"
        _log("LEAD", f"saved type={lead_type}{extra}")
    except Exception as e:
        _log("LEAD", f"save failed: {e}")
    # Customer phone numbers are collected in the existing Bale flows. Keep
    # them in the bot-scoped user table as well, without replacing a valid
    # value with an empty payload.
    try:
        user_id = lead.get("user_id")
        if user_id:
            from .user_registry import upsert_user
            upsert_user(
                bot_id=os.getenv("BOT_RUNTIME_ID", "tenant_001"),
                bale_user_id=user_id,
                chat_id=lead.get("chat_id"),
                phone=lead.get("phone"),
                phone_source=lead.get("phone_source") or f"user_submitted_{lead.get('type', 'lead')}",
            )
    except Exception as e:
        _log("LEAD", f"user sync failed: {type(e).__name__}")
    return saved


async def notify_admins(text: str, reply_markup=None, *, event_type: str = "owner.notification",
                        idempotency_key: str | None = None) -> int:
    try:
        from core.reporter import deliver_runtime_report, reporter_is_active
        if reporter_is_active():
            key = idempotency_key or "report:{}:{}:{}".format(
                os.getenv("BOT_RUNTIME_ID", ""), event_type,
                hashlib.sha256(text.encode("utf-8")).hexdigest()[:24],
            )
            try:
                import asyncio
                return 1 if await asyncio.wait_for(
                    deliver_runtime_report(event_type=event_type, text=text, idempotency_key=key),
                    timeout=5.0,
                ) else 0
            except Exception as exc:
                _log("LEAD", f"central reporter unavailable: {type(exc).__name__}")
                return 0
    except Exception as exc:
        _log("LEAD", f"central reporter check failed: {type(exc).__name__}")
    # Central reporter is the only owner-notification route.  Do not fall
    # back to advisor-bot admin chats when it is unavailable.
    return 0
    """ارسال به همه ادمین‌ها + لاگ."""
    admin_ids = get_admin_chat_ids()
    if not admin_ids:
        _log("LEAD", "no admin_chat_ids configured in config.json")
        return 0

    _log("LEAD", f"sending to {len(admin_ids)} legacy admin(s)")

    ok = 0
    failed = 0
    for admin_id in admin_ids:
        t0 = time.time()
        if reply_markup is not None:
            result = await send_text(admin_id, text, reply_markup=reply_markup)
        else:
            result = await send_text(admin_id, text)
        elapsed = time.time() - t0
        if result is not None:
            ok += 1
            _log("LEAD", f"✅ delivered to {admin_id} ({elapsed:.2f}s)")
        else:
            failed += 1
            _log("LEAD", f"❌ failed to deliver to {admin_id} ({elapsed:.2f}s)")

    _log("LEAD", f"result: {ok} ok, {failed} failed")
    return ok


async def send_to_user(user_chat_id: int, text: str, reply_markup=None) -> bool:
    """ارسال پیام مستقیم به کاربر (از طرف ادمین)."""
    if not user_chat_id:
        _log("LEAD", "send_to_user: no chat_id")
        return False
    try:
        if reply_markup is not None:
            result = await send_text(user_chat_id, text, reply_markup=reply_markup)
        else:
            result = await send_text(user_chat_id, text)
        if result is not None:
            _log("LEAD", f"✅ message sent to user {user_chat_id}")
            return True
        _log("LEAD", f"❌ failed to send to user {user_chat_id}")
        return False
    except Exception as e:
        _log("LEAD", f"send_to_user error: {e}")
        return False
