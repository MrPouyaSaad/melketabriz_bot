# bot/config_loader.py
"""
بارگذاری config.json + به‌روزرسانی TEXTS و ثوابت.
ساختار جدید: admins (لیست) با is_primary → ADMIN_NAME, ADMIN_PHONE از ادمین اصلی.
"""

import json
import os
import time
from pathlib import Path

from . import texts as texts_module
from . import constants as const
from .texts import DEFAULT_TEXTS, txt


# bot/config_loader.py — فقط تابع _log را عوض کن

def _log(msg: str):
    """لاگ امن — روی ویندوز با فارسی کرش نمی‌کند."""
    ts = time.strftime("%H:%M:%S")
    try:
        print(f"[{ts}] [CFG] {msg}")
    except UnicodeEncodeError:
        try:
            safe = str(msg).encode("ascii", "replace").decode("ascii")
            print(f"[{ts}] [CFG] {safe}")
        except Exception:
            pass


_CONFIG_JSON = Path(os.getenv("BOT_CONFIG_PATH", Path(__file__).parent.parent / "config.json"))

_admin_cfg: dict = {}
MAIN_MENU_CFG: list = []
PICK_KB_CFG: list = []
TRADE_KB_CFG: list = []
HOUSEHOLD_KB_CFG: list = []

# ========== ادمین‌ها ==========
# لیست chat_id ادمین‌ها — از admins پر می‌شود
_ADMIN_CHAT_IDS_CACHE: list = []
# ادمین اصلی (اسم و شماره‌اش در آگهی/پیام‌ها استفاده می‌شود)
PRIMARY_ADMIN: dict = {}

# ========== Office (لوکیشن دفتر) ==========
OFFICE_ADDRESS: str = ""
OFFICE_PHONE: str = ""
OFFICE_LAT: float = 0.0
OFFICE_LNG: float = 0.0
OFFICE_HOURS: str = ""


def load_config():
    """Load config.json and update TEXTS/constants/admin/office."""
    global _admin_cfg, MAIN_MENU_CFG, PICK_KB_CFG, TRADE_KB_CFG, HOUSEHOLD_KB_CFG
    global _ADMIN_CHAT_IDS_CACHE, PRIMARY_ADMIN
    global OFFICE_ADDRESS, OFFICE_PHONE, OFFICE_LAT, OFFICE_LNG, OFFICE_HOURS

    if not _CONFIG_JSON.exists():
        texts_module.TEXTS = dict(DEFAULT_TEXTS)
        texts_module.ADMIN_NAME = ""
        texts_module.ADMIN_PHONE = ""
        _ADMIN_CHAT_IDS_CACHE = []
        PRIMARY_ADMIN = {}
        _log("config.json not found, using defaults")
        return

    try:
        with open(_CONFIG_JSON, "r", encoding="utf-8") as f:
            _admin_cfg = json.load(f)
    except Exception as e:
        _log(f"load failed: {e}")
        texts_module.TEXTS = dict(DEFAULT_TEXTS)
        texts_module.ADMIN_NAME = ""
        texts_module.ADMIN_PHONE = ""
        _ADMIN_CHAT_IDS_CACHE = []
        PRIMARY_ADMIN = {}
        return

    # ========== TEXTS ==========
    admin_texts = _admin_cfg.get("texts", {}) or {}
    texts_module.TEXTS = {**DEFAULT_TEXTS, **admin_texts}

    # ========== ADMINS ==========
    admins = _admin_cfg.get("admins", []) or []

    # پیدا کردن ادمین اصلی
    primary = None
    for a in admins:
        if a.get("is_primary"):
            primary = a
            break
    if not primary and admins:
        primary = admins[0]
    PRIMARY_ADMIN = primary or {}

    # اسم و شماره ادمین اصلی → برای آگهی/پیام‌ها
    texts_module.ADMIN_NAME = str(PRIMARY_ADMIN.get("name", "")).strip()
    texts_module.ADMIN_PHONE = str(PRIMARY_ADMIN.get("phone", "")).strip()

    # لیست chat_id همه ادمین‌ها (چندتایی، حذف تکراری)
    chat_ids = []
    seen = set()
    for a in admins:
        raw = a.get("chat_id")
        if raw is None:
            continue
        try:
            cid = int(raw)
        except (ValueError, TypeError):
            continue
        if cid and cid not in seen:
            seen.add(cid)
            chat_ids.append(cid)
    _ADMIN_CHAT_IDS_CACHE = chat_ids

    # ========== ثوابت پویا ==========
    const.BATCH_SIZE = int(_admin_cfg.get("batch_size", const.BATCH_SIZE))
    const.PICKS = int(_admin_cfg.get("picks", const.PICKS))
    const.SEND_DELAY = float(_admin_cfg.get("send_delay", const.SEND_DELAY))

    # ========== کیبوردها ==========
    MAIN_MENU_CFG = _admin_cfg.get("main_menu", []) or []
    PICK_KB_CFG = _admin_cfg.get("pick_kb", []) or []
    TRADE_KB_CFG = _admin_cfg.get("trade_kb", []) or []
    HOUSEHOLD_KB_CFG = _admin_cfg.get("household_kb", []) or []

    # ========== Office ==========
    office = _admin_cfg.get("office", {}) or {}
    OFFICE_ADDRESS = str(office.get("address", "")).strip()
    OFFICE_PHONE = str(office.get("phone", "")).strip()
    try:
        OFFICE_LAT = float(office.get("latitude", 0.0) or 0.0)
    except (ValueError, TypeError):
        OFFICE_LAT = 0.0
    try:
        OFFICE_LNG = float(office.get("longitude", 0.0) or 0.0)
    except (ValueError, TypeError):
        OFFICE_LNG = 0.0
    OFFICE_HOURS = str(office.get("hours", "")).strip()

    # ========== لاگ ==========
    admin_count = len(chat_ids)
    primary_name = texts_module.ADMIN_NAME or "—"
    office_ok = "OK" if OFFICE_ADDRESS else "MISSING"
    _log(
        f"loaded: {len(texts_module.TEXTS)} texts | "
        f"admin={primary_name} ({admin_count} chat_ids) | "
        f"office={office_ok} | "
        f"main_menu={len(MAIN_MENU_CFG)} btns"
    )


def get_config() -> dict:
    return _admin_cfg


def get_admin_chat_ids() -> list:
    """لیست chat_id همه ادمین‌ها (چندتایی)."""
    return list(_ADMIN_CHAT_IDS_CACHE)


def get_primary_admin() -> dict:
    """ادمین اصلی (اسم/شماره‌اش در آگهی/پیام‌ها استفاده می‌شود)."""
    return dict(PRIMARY_ADMIN)


__all__ = [
    "load_config",
    "get_config",
    "get_admin_chat_ids",
    "get_primary_admin",
    "MAIN_MENU_CFG",
    "PICK_KB_CFG",
    "TRADE_KB_CFG",
    "HOUSEHOLD_KB_CFG",
    "PRIMARY_ADMIN",
    "OFFICE_ADDRESS",
    "OFFICE_PHONE",
    "OFFICE_LAT",
    "OFFICE_LNG",
    "OFFICE_HOURS",
    "txt",
]
