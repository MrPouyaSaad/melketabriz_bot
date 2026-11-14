# bot/leads.py
"""
ذخیره leads + ارسال به ادمین.
"""

import json
import os
import time

from .send import send_text

try:
    from config import ADMIN_CHAT_IDS as _FALLBACK_ADMIN_IDS
except Exception:
    _FALLBACK_ADMIN_IDS = []


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


LEADS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "leads.jsonl")


def get_admin_chat_ids() -> list:
    """
    خواندن لیست chat_id ادمین‌ها.
    اولویت: config.json (admin_chat_ids) → config.py (ADMIN_CHAT_IDS)
    """
    ids = []
    try:
        from pathlib import Path
        cfg_file = Path(__file__).parent.parent / "config.json"
        if cfg_file.exists():
            with open(cfg_file, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            json_ids = cfg.get("admin_chat_ids", [])
            if isinstance(json_ids, list):
                for i in json_ids:
                    try:
                        ids.append(int(i))
                    except (ValueError, TypeError):
                        continue
            elif isinstance(json_ids, (int, str)) and str(json_ids).strip():
                try:
                    ids.append(int(json_ids))
                except (ValueError, TypeError):
                    pass
    except Exception as e:
        _log("LEAD", f"failed to read admin_chat_ids from config.json: {e}")

    if not ids:
        for i in (_FALLBACK_ADMIN_IDS or []):
            try:
                ids.append(int(i))
            except (ValueError, TypeError):
                continue

    # حذف تکراری
    seen = set()
    unique = []
    for i in ids:
        if i not in seen:
            seen.add(i)
            unique.append(i)
    return unique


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
        _log("LEAD", f"saved type={lead_type} name={name} phone={phone}{extra}")
    except Exception as e:
        _log("LEAD", f"save failed: {e}")


async def notify_admins(text: str) -> int:
    """ارسال به همه ادمین‌ها + لاگ."""
    admin_ids = get_admin_chat_ids()
    if not admin_ids:
        _log("LEAD", "no admin_chat_ids configured")
        return 0

    _log("LEAD", f"sending to {len(admin_ids)} admin(s): {admin_ids}")

    ok = 0
    failed = 0
    for admin_id in admin_ids:
        t0 = time.time()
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