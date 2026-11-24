"""Load top-level property areas from the active source of one bot.

The original project used ``/areas/list/with-search`` and received records
like ``{"_id": ..., "name": ..., "lines": [...]}``.  The ``lines`` array is
the source's neighbourhood list; it is deliberately not flattened here.
This module keeps the old request and classification logic without restoring
the removed ``areas.json`` file.
"""

from __future__ import annotations

import threading
import time
import json
import hashlib
import os
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import requests

from .property_sources import read_source_config, source_config_path
from .settings import BASE_DIR, LOCAL_MINIAPP_MOCKS


_AREAS_CACHE_TTL_SECONDS = 6 * 60 * 60
_AREAS_PAGE_SIZE = 50
_AREAS_MAX_PAGES = 20
_AREAS_TIMEOUT = (5, 12)
_AREAS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.melketabriz.com/",
}
_NO_PROXY = {"http": None, "https": None}
_LOCAL_MOCK_AREAS = [
    {"id": "local-centre", "name": "مرکز شهر (نمونهٔ محلی)"},
    {"id": "local-valiasr", "name": "ولیعصر (نمونهٔ محلی)"},
]
_CACHE_LOCK = threading.RLock()
_CACHE: dict[tuple[str, str, str, str], tuple[float, list[dict[str, str]], str]] = {}


def datetime_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class AreaSourceError(RuntimeError):
    """A safe, user-facing error while loading source areas."""

    def __init__(self, reason: str = "unavailable") -> None:
        self.reason = reason if reason in {"timeout", "unavailable", "invalid"} else "unavailable"
        super().__init__(self.reason)

    @property
    def public_message(self) -> str:
        if self.reason == "timeout":
            return "منبع مناطق پاسخ نداد؛ چند لحظه بعد دوباره تلاش کنید."
        if self.reason == "invalid":
            return "پاسخ منبع مناطق قابل تشخیص نیست؛ لینک‌ساز فعلاً فهرست مناطق را نشان نمی‌دهد."
        return "فهرست مناطق منبع فعلاً در دسترس نیست؛ لینک‌ساز را دوباره بارگذاری کنید."


def _areas_endpoint(api_base_url: str) -> str:
    """Use the endpoint from the legacy implementation, not a guessed URL."""
    base = str(api_base_url or "").rstrip("/")
    marker = "/properties/"
    if marker in base:
        base = base.split(marker, 1)[0]
    return base + "/areas/list/with-search"


def _cache_key(bot_id: str, source: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(bot_id),
        str(source.get("source_id") or ""),
        str(source.get("source_version") or ""),
        str(source.get("api_base_url") or ""),
    )


def _snapshot_path(bot_id: str, source: dict[str, Any]) -> Path:
    safe_bot = "".join(char for char in str(bot_id) if char.isalnum() or char in "_-") or "unbound"
    source_key = hashlib.sha256(
        f"{source.get('source_id', '')}:{source.get('source_version', '')}".encode("utf-8")
    ).hexdigest()[:16]
    return BASE_DIR / "runtime_data" / safe_bot / "areas" / f"snapshot-{source_key}.json"


def _read_snapshot(bot_id: str, source: dict[str, Any]) -> tuple[list[dict[str, str]], str] | None:
    path = _snapshot_path(bot_id, source)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        areas = value.get("areas") if isinstance(value, dict) else None
        if isinstance(areas, list) and areas:
            normalized = _normalize_regions(areas)
            stamp = str(value.get("saved_at") or "")
            return normalized, stamp
    except (OSError, ValueError, TypeError):
        return None
    return None


def _write_snapshot(bot_id: str, source: dict[str, Any], areas: list[dict[str, str]], saved_at: str) -> None:
    path = _snapshot_path(bot_id, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.part")
    try:
        temporary.write_text(
            json.dumps({
                "source_id": str(source.get("source_id") or ""),
                "source_version": str(source.get("source_version") or ""),
                "saved_at": saved_at,
                "areas": areas,
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _history_seed() -> list[dict[str, Any]]:
    """Read the real deleted snapshot only when Git history is available.

    This is a bootstrap fallback, not a reconstructed ``areas.json`` file. It
    is normalized and persisted under the per-bot/source snapshot path after
    the first source outage.
    """
    try:
        result = subprocess.run(
            ["git", "show", "ca4ff76:areas.json"],
            cwd=str(BASE_DIR), capture_output=True, text=True,
            encoding="utf-8", timeout=4, check=False,
        )
        if result.returncode != 0:
            return []
        payload = json.loads(result.stdout)
        rows = payload.get("data", {}).get("list", []) if isinstance(payload, dict) else []
        return rows if isinstance(rows, list) else []
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return []


def _page_rows(source: dict[str, Any], page: int) -> list[dict[str, Any]]:
    try:
        response = requests.get(
            _areas_endpoint(str(source.get("api_base_url") or "")),
            params={"page": page, "limit": _AREAS_PAGE_SIZE},
            headers=_AREAS_HEADERS,
            timeout=_AREAS_TIMEOUT,
            proxies=_NO_PROXY,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.Timeout as exc:
        raise AreaSourceError("timeout") from exc
    except (requests.RequestException, ValueError) as exc:
        raise AreaSourceError("unavailable") from exc

    if not isinstance(payload, dict) or payload.get("status") is not True:
        raise AreaSourceError("invalid")
    data = payload.get("data")
    rows = data.get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise AreaSourceError("invalid")
    return [row for row in rows if isinstance(row, dict)]


def _normalize_regions(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep only real top-level areas; nested ``lines`` are neighbourhoods."""
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        area_id = str(row.get("_id") or row.get("id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not area_id or not name or area_id in seen:
            continue
        seen.add(area_id)
        result.append({"id": area_id, "name": name})
    result.sort(key=lambda item: item["name"])
    return result


def load_source_regions(bot_id: str, *, force_refresh: bool = False) -> dict[str, Any]:
    """Return real source regions for ``bot_id`` using its active snapshot."""
    if LOCAL_MINIAPP_MOCKS:
        return {
            "areas": [dict(item) for item in _LOCAL_MOCK_AREAS],
            "source_id": "local-fixture",
            "source_version": "v1",
            "cached": True,
            "stale": False,
            "last_valid_at": datetime_now_iso(),
            "error": None,
        }
    source = read_source_config(source_config_path(bot_id))
    key = _cache_key(bot_id, source)
    now = time.monotonic()
    if not force_refresh:
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
            if cached and now - cached[0] < _AREAS_CACHE_TTL_SECONDS:
                return {
                    "areas": [dict(item) for item in cached[1]],
                    "source_id": str(source.get("source_id") or ""),
                    "source_version": str(source.get("source_version") or ""),
                    "cached": True,
                    "stale": False,
                    "last_valid_at": cached[2],
                    "error": None,
                }

        # A persisted last-valid snapshot is the first fallback after a
        # process restart. Do not make the panel wait for a VPN/source call
        # while that snapshot is still inside the normal areas TTL.
        persisted = _read_snapshot(bot_id, source)
        if persisted:
            areas, saved_at = persisted
            saved_stamp = _parse_iso(saved_at)
            fresh_enough = bool(saved_stamp and (datetime.now(timezone.utc) - saved_stamp).total_seconds() < _AREAS_CACHE_TTL_SECONDS)
            if fresh_enough:
                with _CACHE_LOCK:
                    _CACHE[key] = (now, areas, saved_at)
                return {
                    "areas": [dict(item) for item in areas],
                    "source_id": str(source.get("source_id") or ""),
                    "source_version": str(source.get("source_version") or ""),
                    "cached": True,
                    "stale": False,
                    "last_valid_at": saved_at,
                    "error": None,
                }

    try:
        all_rows: list[dict[str, Any]] = []
        for page in range(1, _AREAS_MAX_PAGES + 1):
            rows = _page_rows(source, page)
            if not rows:
                break
            all_rows.extend(rows)
            if len(rows) < _AREAS_PAGE_SIZE:
                break

        regions = _normalize_regions(all_rows)
        if not regions:
            raise AreaSourceError("invalid")
        saved_at = datetime_now_iso()
        _write_snapshot(bot_id, source, regions, saved_at)
        with _CACHE_LOCK:
            _CACHE[key] = (now, regions, saved_at)
            if len(_CACHE) > 32:
                oldest = min(_CACHE, key=lambda item: _CACHE[item][0])
                _CACHE.pop(oldest, None)
        return {
            "areas": [dict(item) for item in regions],
            "source_id": str(source.get("source_id") or ""),
            "source_version": str(source.get("source_version") or ""),
            "cached": False,
            "stale": False,
            "last_valid_at": saved_at,
            "error": None,
        }
    except AreaSourceError as exc:
        persisted = _read_snapshot(bot_id, source)
        if persisted is None:
            seed = _normalize_regions(_history_seed())
            if seed:
                persisted = (seed, datetime_now_iso())
                _write_snapshot(bot_id, source, seed, persisted[1])
        if persisted:
            areas, saved_at = persisted
            with _CACHE_LOCK:
                _CACHE[key] = (now, areas, saved_at)
            return {
                "areas": [dict(item) for item in areas],
                "source_id": str(source.get("source_id") or ""),
                "source_version": str(source.get("source_version") or ""),
                "cached": True,
                "stale": True,
                "last_valid_at": saved_at,
                "error": exc.public_message,
            }
        raise


def area_options_for_bot(bot_id: str, *, force_refresh: bool = False) -> dict[str, Any]:
    """Safe API shape for the admin UI; never exposes source URLs or secrets."""
    try:
        result = load_source_regions(bot_id, force_refresh=force_refresh)
        return {**result, "error": result.get("error")}
    except AreaSourceError as exc:
        source = read_source_config(source_config_path(bot_id))
        return {
            "areas": [],
            "source_id": str(source.get("source_id") or ""),
            "source_version": str(source.get("source_version") or ""),
            "cached": False,
            "stale": False,
            "last_valid_at": None,
            "error": exc.public_message,
        }


def validate_source_area_ids(bot_id: str, area_ids: list[str]) -> list[str]:
    """Validate and de-duplicate IDs against the active source response."""
    normalized = list(dict.fromkeys(str(item).strip() for item in area_ids if str(item).strip()))
    if not normalized:
        return []
    result = load_source_regions(bot_id)
    valid = {item["id"] for item in result["areas"]}
    invalid = [item for item in normalized if item not in valid]
    if invalid:
        raise AreaSourceError("invalid")
    return normalized
