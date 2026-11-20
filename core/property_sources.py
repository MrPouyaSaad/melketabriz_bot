"""Per-bot property-source configuration and safe runtime snapshots.

The bot process reads the snapshot file on demand.  This lets an administrator
change a source without putting a secret, a bot token, or a mutable global
configuration value into a cache key.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .settings import BASE_DIR


DEFAULT_API_BASE_URL = "https://arus-api.melketabriz.ir/api/apu"
DEFAULT_SITE_BASE = "https://www.melketabriz.com"
DEFAULT_SHARE_API = f"{DEFAULT_API_BASE_URL}/properties/share/by-code"


def _positive_int(value: Any, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


def _http_url(value: Any, fallback: str) -> str:
    candidate = str(value or fallback).strip().rstrip("/")
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return fallback.rstrip("/")
    return candidate


def default_source_config() -> dict[str, Any]:
    return {
        "source_id": os.getenv("PROPERTY_SOURCE_ID", "melketabriz").strip() or "melketabriz",
        "source_version": os.getenv("PROPERTY_SOURCE_VERSION", "1").strip() or "1",
        "api_base_url": _http_url(os.getenv("API_BASE_URL"), DEFAULT_API_BASE_URL),
        "site_base": _http_url(os.getenv("SITE_BASE"), DEFAULT_SITE_BASE),
        "share_api": _http_url(os.getenv("SHARE_API"), DEFAULT_SHARE_API),
        "search_ttl_seconds": _positive_int(os.getenv("PROPERTY_SEARCH_CACHE_TTL_SECONDS", os.getenv("PROPERTY_DB_CACHE_TTL_SECONDS", "60")), 60, 1),
        "link_search_ttl_seconds": _positive_int(os.getenv("SEARCH_LINK_CACHE_TTL_SECONDS", "120"), 120, 1),
        "code_ttl_seconds": _positive_int(os.getenv("PROPERTY_CODE_CACHE_TTL_SECONDS", "60"), 60, 1),
        "image_ttl_seconds": _positive_int(os.getenv("PROPERTY_IMAGE_CACHE_TTL_SECONDS", "300"), 300, 1),
        "empty_ttl_seconds": _positive_int(os.getenv("PROPERTY_EMPTY_CACHE_TTL_SECONDS", "10"), 10, 1),
        "memory_max_entries": _positive_int(os.getenv("PROPERTY_MEMORY_CACHE_MAX_ENTRIES", "128"), 128, 8),
        "image_max_bytes": _positive_int(os.getenv("PROPERTY_IMAGE_CACHE_MAX_BYTES", "268435456"), 268435456, 1024),
        "image_max_entries": _positive_int(os.getenv("PROPERTY_IMAGE_CACHE_MAX_ENTRIES", "512"), 512, 16),
        "db_max_rows": _positive_int(os.getenv("PROPERTY_DB_CACHE_MAX_ROWS", "2000"), 2000, 32),
    }


def normalize_source_config(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    value = default_source_config()
    if isinstance(raw, dict):
        value.update({key: item for key, item in raw.items() if item is not None})
    value["source_id"] = str(value.get("source_id") or "melketabriz").strip()[:120]
    value["source_version"] = str(value.get("source_version") or "1").strip()[:120]
    value["api_base_url"] = _http_url(value.get("api_base_url"), DEFAULT_API_BASE_URL)
    value["site_base"] = _http_url(value.get("site_base"), DEFAULT_SITE_BASE)
    value["share_api"] = _http_url(value.get("share_api"), f"{value['api_base_url']}/properties/share/by-code")
    for key, fallback in (
        ("search_ttl_seconds", 60),
        ("link_search_ttl_seconds", 120),
        ("code_ttl_seconds", 60),
        ("image_ttl_seconds", 300),
        ("empty_ttl_seconds", 10),
        ("memory_max_entries", 128),
        ("image_max_bytes", 268435456),
        ("image_max_entries", 512),
        ("db_max_rows", 2000),
    ):
        value[key] = _positive_int(value.get(key), fallback, 1 if key != "memory_max_entries" else 8)
    return value


def source_config_path(bot_id: str, base_dir: Path | None = None) -> Path:
    safe = "".join(char for char in str(bot_id) if char.isalnum() or char in "_-" ) or "unbound"
    return (base_dir or BASE_DIR) / "runtime_data" / safe / "source_config.json"


def read_source_config(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else None
    if target and target.exists():
        try:
            value = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return normalize_source_config(value)
        except (OSError, json.JSONDecodeError):
            pass
    return normalize_source_config()


def write_source_config(path: str | Path, value: dict[str, Any]) -> dict[str, Any]:
    """Atomically publish a source snapshot without exposing credentials."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = normalize_source_config(value)
    fd, temporary = tempfile.mkstemp(prefix="source-", suffix=".json", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(normalized, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        try:
            if os.path.exists(temporary):
                os.unlink(temporary)
        except OSError:
            pass
    return normalized

