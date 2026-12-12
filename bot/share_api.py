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
from core.app_logging import record_log, redact_log_value

from .constants import SHARE_API
from core.latency_diagnostics import enabled, observe

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}

_CACHE_FILE = Path(__file__).parent.parent / "share_cache.json"
_cache: dict[str, str] = {}
# Formatting is part of the cached Share payload contract.  New writes use a
# new namespace after a public footer change; the previous namespace remains
# readable so valid cached responses are not discarded.
_SHARE_CACHE_FORMAT_VERSION = "3"


def _log(msg: str):
    ts = time.strftime("%H:%M:%S")
    safe_message = redact_log_value(msg, 500)
    print(f"[{ts}] [SHARE] {safe_message}")
    record_log(level="ERROR" if any(word in str(msg).lower() for word in ("failed", "error", "timeout")) else "INFO", category="source.share", bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=safe_message)


def _load_cache():
    global _cache
    target = Path(os.getenv("BOT_SHARE_CACHE_FILE", str(_CACHE_FILE)))
    if target.exists():
        try:
            with open(target, "r", encoding="utf-8") as f:
                _cache = json.load(f)
        except Exception as e:
            _log(f"cache load failed: {e}")
            _cache = {}


def _save_cache():
    try:
        target = Path(os.getenv("BOT_SHARE_CACHE_FILE", str(_CACHE_FILE)))
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False)
    except Exception as e:
        _log(f"cache save failed: {e}")


_load_cache()


def _runtime_source(source: dict | None = None) -> dict:
    if isinstance(source, dict):
        return source
    try:
        from core.property_sources import read_source_config
        return read_source_config(os.getenv("BOT_SOURCE_CONFIG_FILE", ""))
    except Exception:
        return {"source_id": "default", "source_version": "1", "share_api": SHARE_API}


def fetch_share_template_result(
    code: str,
    use_cache: bool = True,
    source: dict | None = None,
    *,
    cache_result: bool = True,
) -> dict:
    """Fetch the source Share template and distinguish missing data from errors."""
    code_str = str(code).strip()
    source_value = _runtime_source(source)
    # Version newly written Share API cache entries after a formatting change.
    source_key = f"v{_SHARE_CACHE_FORMAT_VERSION}:{source_value.get('source_id', 'default')}:{source_value.get('source_version', '1')}:{code_str}"
    # Keep reading the previous cache namespace as well.  It stores the raw
    # Share response (not a property snapshot), and the presentation boundary
    # normalizes its legacy footer before it reaches Bale.
    legacy_source_key = f"v2:{source_value.get('source_id', 'default')}:{source_value.get('source_version', '1')}:{code_str}"
    if use_cache:
        for cache_key in (source_key, legacy_source_key):
            cached = _cache.get(cache_key)
            if isinstance(cached, str) and cached:
                return {"status": "available", "template": cached, "code": code_str}
    share_api = str(source_value.get("share_api") or SHARE_API).rstrip("/")
    url = f"{share_api}/{code_str}"
    diagnostics = enabled()
    started = time.perf_counter() if diagnostics else 0.0
    try:
        # Share text is supplementary to the property result.  Keep it
        # bounded so a slow source cannot delay the first property send for
        # the full legacy timeout. One retry covers transient network/5xx
        # failures only; deterministic 4xx responses return immediately.
        for attempt in range(2):
            started = time.perf_counter() if diagnostics else 0.0
            try:
                r = requests.get(url, timeout=(3, 8), headers=HEADERS, proxies=NO_PROXY)
            except (requests.RequestException, ValueError, TypeError) as exc:
                if diagnostics:
                    observe("property_share.http", (time.perf_counter() - started) * 1000,
                            status=type(exc).__name__)
                if attempt == 0:
                    continue
                _log(f"code {code_str}: request failed ({type(exc).__name__})")
                return {"status": "fetch_error", "template": None, "code": code_str}
            if diagnostics:
                observe("property_share.http", (time.perf_counter() - started) * 1000,
                        status=str(r.status_code), status_code=r.status_code)
            if r.status_code == 404:
                return {"status": "no_description", "template": None, "code": code_str}
            if r.status_code != 200:
                _log(f"code {code_str}: HTTP {r.status_code}: {r.text[:200]}")
                if r.status_code >= 500 and attempt == 0:
                    continue
                return {"status": "fetch_error", "template": None, "code": code_str}
            try:
                data = r.json()
            except ValueError:
                if attempt == 0:
                    continue
                _log(f"code {code_str}: invalid JSON response")
                return {"status": "fetch_error", "template": None, "code": code_str}
            if not isinstance(data, dict) or data.get("status") != "success":
                _log(f"code {code_str}: status not success")
                return {"status": "fetch_error", "template": None, "code": code_str}
            payload = data.get("data")
            if not isinstance(payload, dict):
                return {"status": "no_description", "template": None, "code": code_str}
            returned_code = payload.get("code") or payload.get("propertyCode") or payload.get("advertisementCode")
            if returned_code is not None and str(returned_code).strip() != code_str:
                _log(f"code {code_str}: Share returned a different property code")
                return {"status": "fetch_error", "template": None, "code": code_str}
            template = payload.get("template")
            if not isinstance(template, str) or not template:
                return {"status": "no_description", "template": None, "code": code_str}
            if cache_result:
                _cache[source_key] = template
                _save_cache()
            return {"status": "available", "template": template, "code": code_str}
    except (requests.RequestException, ValueError, TypeError) as e:
        _log(f"code {code_str}: request failed ({type(e).__name__})")
        return {"status": "fetch_error", "template": None, "code": code_str}


def fetch_share_template(code: str, use_cache=True, source: dict | None = None) -> Optional[str]:
    """Fetch the formatted property text from the share API."""
    result = fetch_share_template_result(code, use_cache, source)
    return result["template"] if result["status"] == "available" else None


def get_template(code: str) -> Optional[str]:
    """Fetch the formatted property text (with cache)."""
    return fetch_share_template(code)


def cache_size() -> int:
    return len(_cache)
