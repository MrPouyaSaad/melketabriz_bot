# bot/leads.py
"""
ذخیره leads + ارسال به ادمین + ارسال به کاربر.
⚠️ admin_chat_ids فقط از config.json خوانده می‌شود (چندتایی).
"""

import json
import os
import time

from .send import send_text
from . import config_loader as CFG


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


LEADS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "leads.jsonl",
)


def get_admin_chat_ids() -> list:
    """خواندن admin_chat_ids از config.json — بدون fallback hardcode."""
    return CFG.get_admin_chat_ids()


def save_lead(lead: dict):
    try:
        with open(LEADS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(lead, ensure_ascii=False) + "\n")
        lead_type = lead.get("type", "?")
        name = lead.get("name", "?")
        phone = lead.get("phone", "?")
        extra = ""
        if lead_type == "visit_multi":
            extra = f" | files={lead.get('count', 0)}"
        elif lead_type == "sale":
            extra = f" | ref={lead.get('ref', '?')}"
        elif lead_type == "free_consult":
            extra = f" | source={lead.get('source', '?')}"
        _log("LEAD", f"saved type={lead_type} name={name} phone={phone}{extra}")
    except Exception as e:
        _log("LEAD", f"save failed: {e}")


async def notify_admins(text: str, reply_markup=None) -> int:
    """ارسال به همه ادمین‌ها + لاگ."""
    admin_ids = get_admin_chat_ids()
    if not admin_ids:
        _log("LEAD", "no admin_chat_ids configured in config.json")
        return 0

    _log("LEAD", f"sending to {len(admin_ids)} admin(s): {admin_ids}")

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