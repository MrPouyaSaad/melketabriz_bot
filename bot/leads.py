# bot/leads.py
"""
ذخیره leads + ارسال به ادمین.
"""

import json
import os
import time

from .send import send_text

try:
    from config import ADMIN_CHAT_IDS
except Exception:
    ADMIN_CHAT_IDS = []

LEADS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "leads.jsonl")


def _log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [LEAD] {msg}")


def save_lead(lead: dict):
    try:
        with open(LEADS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(lead, ensure_ascii=False) + "\n")
    except Exception as e:
        _log(f"save failed: {e}")


async def notify_admins(text: str) -> int:
    ok = 0
    for admin_id in ADMIN_CHAT_IDS or []:
        if await send_text(admin_id, text) is not None:
            ok += 1
    if not ADMIN_CHAT_IDS:
        _log("ADMIN_CHAT_IDS is not configured")
    elif ok == 0:
        _log("failed to deliver to any admin")
    return ok