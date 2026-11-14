# bot/config_loader.py
"""
بارگذاری config.json + به‌روزرسانی TEXTS و ثوابت.
"""

import json
import time
from pathlib import Path

from . import texts as texts_module
from . import constants as const
from .texts import DEFAULT_TEXTS, txt


def _log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [CFG] {msg}")


_CONFIG_JSON = Path(__file__).parent.parent / "config.json"

_admin_cfg: dict = {}
MAIN_MENU_CFG: list = []
PICK_KB_CFG: list = []
TRADE_KB_CFG: list = []
HOUSEHOLD_KB_CFG: list = []


def load_config():
    """Load config.json and update TEXTS/constants."""
    global _admin_cfg, MAIN_MENU_CFG, PICK_KB_CFG, TRADE_KB_CFG, HOUSEHOLD_KB_CFG

    if not _CONFIG_JSON.exists():
        texts_module.TEXTS = dict(DEFAULT_TEXTS)
        _log("config.json not found, using defaults")
        return

    try:
        with open(_CONFIG_JSON, "r", encoding="utf-8") as f:
            _admin_cfg = json.load(f)
    except Exception as e:
        _log(f"load failed: {e}")
        texts_module.TEXTS = dict(DEFAULT_TEXTS)
        return

    admin_texts = _admin_cfg.get("texts", {}) or {}
    texts_module.TEXTS = {**DEFAULT_TEXTS, **admin_texts}

    texts_module.ADMIN_NAME = _admin_cfg.get("admin_name", texts_module.ADMIN_NAME)
    texts_module.ADMIN_PHONE = _admin_cfg.get("admin_phone", texts_module.ADMIN_PHONE)

    const.BATCH_SIZE = int(_admin_cfg.get("batch_size", const.BATCH_SIZE))
    const.PICKS = int(_admin_cfg.get("picks", const.PICKS))
    const.SEND_DELAY = float(_admin_cfg.get("send_delay", const.SEND_DELAY))

    MAIN_MENU_CFG = _admin_cfg.get("main_menu", []) or []
    PICK_KB_CFG = _admin_cfg.get("pick_kb", []) or []
    TRADE_KB_CFG = _admin_cfg.get("trade_kb", []) or []
    HOUSEHOLD_KB_CFG = _admin_cfg.get("household_kb", []) or []

    _log(f"loaded from admin panel ({len(texts_module.TEXTS)} texts, admin={texts_module.ADMIN_NAME})")


def get_config() -> dict:
    return _admin_cfg


__all__ = ["load_config", "get_config", "MAIN_MENU_CFG", "PICK_KB_CFG",
           "TRADE_KB_CFG", "HOUSEHOLD_KB_CFG", "txt"]