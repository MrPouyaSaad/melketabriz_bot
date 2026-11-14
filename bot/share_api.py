# bot/share_api.py
"""
دریافت متن آماده‌ی آگهی از API رسمی share/by-code + کش.
"""

import json
import os
import time
from pathlib import Path
from typing import Optional

import requests

from .constants import SHARE_API

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
}
NO_PROXY = {"http": None, "https": None}

_CACHE_FILE = Path(__file__).parent.parent / "share_cache.json"
_cache: dict[str, str] = {}


def _log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [SHARE] {msg}")


def _load_cache():
    global _cache
    if _CACHE_FILE.exists():
        try:
            with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                _cache = json.load(f)
        except Exception as e:
            _log(f"cache load failed: {e}")
            _cache = {}


def _save_cache():
    try:
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False)
    except Exception as e:
        _log(f"cache save failed: {e}")


_load_cache()


def fetch_share_template(code: str, use_cache=True) -> Optional[str]:
    """Fetch the formatted property text from the share API."""
    code_str = str(code).strip()
    if use_cache and code_str in _cache:
        return _cache[code_str]
    url = f"{SHARE_API}/{code_str}"
    try:
        r = requests.get(url, timeout=20, headers=HEADERS, proxies=NO_PROXY)
        if r.status_code != 200:
            _log(f"code {code_str}: HTTP {r.status_code}")
            return None
        data = r.json()
        if data.get("status") != "success":
            _log(f"code {code_str}: status not success")
            return None
        template = (data.get("data") or {}).get("template")
        if template:
            _cache[code_str] = template
            _save_cache()
        return template
    except Exception as e:
        _log(f"code {code_str}: request failed: {e}")
        return None


def get_template(code: str) -> Optional[str]:
    """Fetch the formatted property text (with cache)."""
    return fetch_share_template(code)


def cache_size() -> int:
    return len(_cache)