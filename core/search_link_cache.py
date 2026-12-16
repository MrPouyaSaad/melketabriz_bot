"""Persistent preparation cache for advisor search deep-links.

The web process only publishes a ``preparing`` marker.  The worker (or the
bot itself on a cold deep-link) runs the same source connector used by the
normal advisor search and atomically replaces one link/page snapshot.  Cache
keys contain only opaque identifiers and hashes; source URLs and bot tokens
never become path or log material.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from .db import session_scope
from .app_logging import record_log
from .models import BotSearchLink, Tenant
from .property_sources import read_source_config, source_config_path
from .settings import BASE_DIR, LOCAL_MINIAPP_MOCKS


_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}
_SOURCE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_SOURCE_SEMAPHORES: dict[tuple[str, str], threading.Semaphore] = {}
_LOCKS_GUARD = threading.RLock()
_DEFAULT_TTL_SECONDS = 120
_MAX_RECENT_SECONDS = 24 * 60 * 60
_REFRESH_LEAD_SECONDS = max(1, int(os.getenv("SEARCH_LINK_REFRESH_LEAD_SECONDS", "30")))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _safe(value: object, fallback: str = "default") -> str:
    text = "".join(ch for ch in str(value or "") if ch.isalnum() or ch in "_-.")
    return text[:120] or fallback


def _link_dir(bot_id: str, short_id: str) -> Path:
    return BASE_DIR / "runtime_data" / _safe(bot_id, "unbound") / "search_links" / _safe(short_id, "link")


def _snapshot_filename(page: int = 1) -> str:
    page_number = max(1, int(page or 1))
    return "snapshot.json" if page_number == 1 else f"snapshot-page-{page_number}.json"


def _legacy_meta_path(bot_id: str, short_id: str, page: int = 1) -> Path:
    return _link_dir(bot_id, short_id) / _snapshot_filename(page)


def _manifest_path(bot_id: str, short_id: str) -> Path:
    return _link_dir(bot_id, short_id) / "current.json"


def _meta_path(bot_id: str, short_id: str, page: int = 1) -> Path:
    """Resolve the atomically selected generation, falling back to legacy files."""
    manifest = _read_json(_manifest_path(bot_id, short_id))
    generation = _safe((manifest or {}).get("generation"), "")
    if generation and generation == str((manifest or {}).get("generation") or ""):
        return _link_dir(bot_id, short_id) / "generations" / generation / _snapshot_filename(page)
    return _legacy_meta_path(bot_id, short_id, page)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="link-", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if os.path.exists(temporary):
                os.unlink(temporary)
        except OSError:
            pass


def _source(bot_id: str) -> dict[str, Any]:
    source = read_source_config(source_config_path(bot_id))
    if LOCAL_MINIAPP_MOCKS:
        source.update({
            "source_id": "local-fixture",
            "source_version": "v1",
            "api_base_url": "http://127.0.0.1:9/local-fixture",
            "site_base": "http://127.0.0.1:8000/local-fixture",
            "share_api": "http://127.0.0.1:9/local-fixture/share",
        })
    return source


def filter_version(filters: dict[str, Any]) -> str:
    mode = str(filters.get("mode") or "filters")
    if mode == "codes":
        normalized = {"mode": "codes", "codes": _normalized_codes(filters.get("codes"))}
        return hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    normalized = {key: filters.get(key) for key in (
        "trade", "ptype", "area_ids", "area_group_ids", "area_all_selected",
        "price_min", "price_max", "space_min", "space_max",
        "floor_min", "floor_max", "rooms_min", "rooms_max",
        "total_floors_min", "total_floors_max", "units_min", "units_max",
        "construct_types", "deed_types", "elevator", "parking", "warehouse",
        "installation", "luxury", "ocasion", "urgent",
    )}
    normalized["mode"] = "filters"
    if isinstance(normalized.get("area_ids"), list):
        normalized["area_ids"] = sorted({str(item) for item in normalized["area_ids"] if str(item).strip()})
    if isinstance(normalized.get("area_group_ids"), list):
        normalized["area_group_ids"] = sorted({int(item) for item in normalized["area_group_ids"] if str(item).isdigit()})
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def cache_key(bot_id: str, environment: str, source: dict[str, Any], filters: dict[str, Any], page: int, limit: int) -> str:
    material = {
        "bot_id": str(bot_id),
        "environment": str(environment or "production"),
        "source_id": str(source.get("source_id") or "default"),
        "source_version": str(source.get("source_version") or "1"),
        "filter_version": filter_version(filters),
        "page": int(page),
        "limit": int(limit),
        "order": "source_default",
    }
    return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _ttl(source: dict[str, Any]) -> int:
    try:
        return max(1, int(source.get("link_search_ttl_seconds") or _DEFAULT_TTL_SECONDS))
    except (TypeError, ValueError):
        return _DEFAULT_TTL_SECONDS


def _lock(bot_id: str, short_id: str, version: str, page: int = 1,
          *, all_pages: bool = False) -> threading.Lock:
    page_key = "all" if all_pages else str(max(1, int(page or 1)))
    key = (str(bot_id), str(short_id), f"{version}:{page_key}")
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _source_lock(source: dict[str, Any]) -> threading.Lock:
    key = (str(source.get("source_id") or "default"), str(source.get("source_version") or "1"))
    with _LOCKS_GUARD:
        return _SOURCE_LOCKS.setdefault(key, threading.Lock())


def _source_semaphore(source: dict[str, Any]) -> threading.Semaphore:
    """Bound code lookup concurrency per source without serializing other links."""
    key = (str(source.get("source_id") or "default"), str(source.get("source_version") or "1"))
    try:
        configured = int(source.get("link_code_concurrency") or os.getenv("SEARCH_LINK_CODE_CONCURRENCY", "4"))
    except (TypeError, ValueError):
        configured = 4
    configured = max(1, min(configured, 16))
    with _LOCKS_GUARD:
        return _SOURCE_SEMAPHORES.setdefault(key, threading.Semaphore(configured))


def _image_cache_dir(bot_id: str) -> Path:
    return BASE_DIR / "runtime_data" / _safe(bot_id, "unbound") / "downloaded_images"


def _normalized_codes(values: object) -> list[str]:
    """Normalize Persian/Arabic digits and preserve first-seen order."""
    text_digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    raw_values = values if isinstance(values, (list, tuple, set)) else ([values] if values not in (None, "") else [])
    result: list[str] = []
    seen: set[str] = set()
    for value in raw_values:
        for token in re.split(r"[\s,،;؛]+", str(value or "").translate(text_digits)):
            token = token.strip()
            if token and token not in seen:
                seen.add(token)
                result.append(token)
    return result


def _state_payload(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str,
    page: int = 1,
    limit: int = 24,
) -> dict[str, Any]:
    source = _source(bot_id)
    version = filter_version(filters)
    page_number = max(1, int(page or 1))
    page_limit = max(1, int(limit or 24))
    return {
        "status": "preparing",
        "bot_id": str(bot_id),
        "environment": str(environment or "production"),
        "short_id": str(short_id),
        "filter_version": version,
        "page": page_number,
        "limit": page_limit,
        "cache_key": cache_key(bot_id, environment, source, filters, page_number, page_limit),
        "source_id": str(source.get("source_id") or "default"),
        "source_version": str(source.get("source_version") or "1"),
        "ttl_seconds": _ttl(source),
        "filters": copy.deepcopy(filters),
        "prepared_at": None,
        "expires_at": None,
        "last_successful_update": None,
        "last_used_at": None,
        "result_count": None,
        "error": None,
        "rows": [],
        "mode": str(filters.get("mode") or "filters"),
        "requested_count": len(_normalized_codes(filters.get("codes"))) if str(filters.get("mode") or "filters") == "codes" else None,
        "processed_count": 0 if str(filters.get("mode") or "filters") == "codes" else None,
        "missing_codes": [],
        "temporary_failed_codes": [],
        "has_more": False,
        "pagination_complete": str(filters.get("mode") or "filters") == "codes",
        "total_count": None,
        "total_pages": None,
    }


def mark_link_preparing(bot_id: str, short_id: str, filters: dict[str, Any], environment: str = "production") -> dict[str, Any]:
    """Publish a new filter version without exposing an old result to it."""
    payload = _state_payload(bot_id, short_id, filters, environment, 1, 24)
    _write_json(_legacy_meta_path(bot_id, short_id, 1), payload)
    # A saved-link edit starts a new version. Stop selecting the prior complete
    # generation only after the new durable preparation marker exists.
    try:
        _manifest_path(bot_id, short_id).unlink(missing_ok=True)
    except OSError:
        pass
    return public_status(payload)


def _parse_time(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def public_status(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    status = str(payload.get("status") or "not_prepared")
    result_count = payload.get("result_count")
    if payload.get("pagination_complete") and payload.get("total_count") is not None:
        result_count = payload.get("total_count")
    labels = {
        "preparing": "در حال آماده‌سازی",
        "ready": "آماده",
        "ready_empty": "آماده؛ نتیجه‌ای پیدا نشد",
        "error": "خطا در آماده‌سازی",
        "stale": "نیازمند به‌روزرسانی",
        "not_prepared": "در انتظار آماده‌سازی",
    }
    return {
        "status": status,
        "status_label": labels.get(status, "ÙˆØ¶Ø¹ÛŒØª Ù†Ø§Ù…Ø´Ø®Øµ"),
        "filter_version": payload.get("filter_version"),
        "page": payload.get("page", 1),
        "limit": payload.get("limit", 24),
        "source_id": payload.get("source_id", ""),
        "source_version": payload.get("source_version", ""),
        "ttl_seconds": payload.get("ttl_seconds", _DEFAULT_TTL_SECONDS),
        "result_count": result_count,
        "prepared_at": payload.get("prepared_at"),
        "expires_at": payload.get("expires_at"),
        "last_successful_update": payload.get("last_successful_update"),
        "last_used_at": payload.get("last_used_at"),
        "error": payload.get("error"),
        "mode": payload.get("mode") or "filters",
        "requested_count": payload.get("requested_count"),
        "processed_count": payload.get("processed_count"),
        "missing_codes": payload.get("missing_codes") or [],
        "temporary_failed_codes": payload.get("temporary_failed_codes") or [],
        "has_more": bool(payload.get("has_more")) if "has_more" in payload else (
            int(payload.get("result_count") or 0) >= int(payload.get("limit") or 0) > 0
        ),
        "pagination_complete": bool(payload.get("pagination_complete")),
        "total_count": payload.get("total_count"),
        "total_pages": payload.get("total_pages"),
        "source_pagination": payload.get("source_pagination"),
    }


def source_page_has_more(value: dict[str, Any] | None, *, page_limit: int,
                         row_count: int | None = None) -> bool:
    """Read the shared source adapter's pagination decision.

    ``value`` may be a source result (with ``pagination``) or a prepared cache
    metadata object (with top-level ``has_more``).  Older cache/source payloads
    lack metadata, so the bounded row-count rule remains a compatibility
    fallback only.
    """
    value = value if isinstance(value, dict) else {}
    if isinstance(value.get("has_more"), bool):
        return value["has_more"]
    pagination = value.get("pagination")
    if isinstance(pagination, dict) and isinstance(pagination.get("has_more"), bool):
        return pagination["has_more"]
    return int(row_count if row_count is not None else 0) >= int(page_limit)
    return {
        "status": status,
        "status_label": labels.get(status, "وضعیت نامشخص"),
        "filter_version": payload.get("filter_version"),
        "page": payload.get("page", 1),
        "limit": payload.get("limit", 24),
        "source_id": payload.get("source_id", ""),
        "source_version": payload.get("source_version", ""),
        "ttl_seconds": payload.get("ttl_seconds", _DEFAULT_TTL_SECONDS),
        "result_count": payload.get("result_count"),
        "prepared_at": payload.get("prepared_at"),
        "expires_at": payload.get("expires_at"),
        "last_successful_update": payload.get("last_successful_update"),
        "last_used_at": payload.get("last_used_at"),
        "error": payload.get("error"),
        "mode": payload.get("mode") or "filters",
        "requested_count": payload.get("requested_count"),
        "processed_count": payload.get("processed_count"),
        "missing_codes": payload.get("missing_codes") or [],
        "temporary_failed_codes": payload.get("temporary_failed_codes") or [],
        "has_more": bool(payload.get("has_more")),
    }


def _matches_active_snapshot(
    payload: dict[str, Any] | None,
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str,
    page: int,
    limit: int,
    *,
    require_complete: bool = True,
) -> bool:
    if not payload:
        return False
    source = _source(bot_id)
    page_number = max(1, int(page or 1))
    page_limit = max(1, int(limit or 24))
    matches = (
        payload.get("filter_version") == filter_version(filters)
        and payload.get("environment") == environment
        and int(payload.get("page") or 1) == page_number
        and int(payload.get("limit") or 24) == page_limit
        and payload.get("source_id") == str(source.get("source_id") or "default")
        and payload.get("source_version") == str(source.get("source_version") or "1")
        and payload.get("cache_key") == cache_key(bot_id, environment, source, filters, page_number, page_limit)
    )
    if not matches or not require_complete or str(filters.get("mode") or "filters") == "codes":
        return matches
    if not payload.get("pagination_complete"):
        return False
    first_page = payload if page_number == 1 else _read_json(_meta_path(bot_id, short_id, 1))
    return bool(
        first_page
        and first_page.get("pagination_complete")
        and _matches_active_snapshot(
            first_page, bot_id, short_id, filters, environment, 1, page_limit,
            require_complete=False,
        )
        and int(first_page.get("total_pages") or 0) >= page_number
    )


def link_status(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
    page: int = 1,
    limit: int = 24,
) -> dict[str, Any]:
    payload = _read_json(_meta_path(bot_id, short_id, page))
    if not _matches_active_snapshot(payload, bot_id, short_id, filters, environment, page, limit):
        return public_status({**_state_payload(bot_id, short_id, filters, environment, page, limit), "status": "not_prepared"})
    expires = _parse_time(payload.get("expires_at"))
    if payload.get("status") in {"ready", "ready_empty"} and expires and expires <= _now():
        return public_status({**payload, "status": "stale"})
    return public_status(payload)


def prepared_results(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
    page: int = 1,
    limit: int = 24,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Return only a fresh, matching snapshot; never return stale inventory."""
    payload = _read_json(_meta_path(bot_id, short_id, page))
    if not _matches_active_snapshot(payload, bot_id, short_id, filters, environment, page, limit):
        return "not_prepared", [], link_status(bot_id, short_id, filters, environment, page, limit)
    status = str(payload.get("status") or "")
    expires = _parse_time(payload.get("expires_at"))
    if status in {"ready", "ready_empty"} and expires and expires > _now():
        payload["last_used_at"] = _now().isoformat()
        _write_json(_meta_path(bot_id, short_id, page), payload)
        return status, [copy.deepcopy(item) for item in payload.get("rows", []) if isinstance(item, dict)], public_status(payload)
    if status in {"ready", "ready_empty"}:
        return "stale", [], public_status({**payload, "status": "stale"})
    return status or "not_prepared", [], public_status(payload)


def prepared_all_results(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
    limit: int = 24,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Read one complete filter-link result from its existing page snapshots."""
    if str(filters.get("mode") or "filters") == "codes":
        return prepared_results(bot_id, short_id, filters, environment, page=1, limit=limit)

    page_limit = max(1, int(limit or 24))
    with _lock(bot_id, short_id, filter_version(filters), all_pages=True):
        first_status, _, first_meta = prepared_results(
            bot_id, short_id, filters, environment, page=1, limit=page_limit,
        )
        if first_status not in {"ready", "ready_empty"}:
            return first_status, [], first_meta
        if not first_meta.get("pagination_complete"):
            return "not_prepared", [], first_meta
        try:
            total_pages = int(first_meta.get("total_pages") or 0)
        except (TypeError, ValueError):
            total_pages = 0
        if total_pages < 1:
            return "not_prepared", [], first_meta

        total_count = first_meta.get("total_count")
        rows: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for page_number in range(1, total_pages + 1):
            page_status, page_rows, page_meta = prepared_results(
                bot_id, short_id, filters, environment,
                page=page_number, limit=page_limit,
            )
            if page_status not in {"ready", "ready_empty"}:
                return page_status, [], page_meta
            try:
                page_total = int(page_meta.get("total_pages") or 0)
            except (TypeError, ValueError):
                page_total = 0
            if not page_meta.get("pagination_complete") or page_total != total_pages:
                return "not_prepared", [], page_meta
            page_count = page_meta.get("total_count")
            if total_count is not None and page_count is not None and int(page_count) != int(total_count):
                return "error", [], {**page_meta, "error": "page totals do not match"}

            for row in page_rows:
                identity = str(row.get("code") or row.get("id") or "").strip()
                if not identity:
                    return "error", [], {**page_meta, "error": f"page {page_number} has a result without a stable ID"}
                if identity in seen_ids:
                    continue
                seen_ids.add(identity)
                rows.append(row)

        result_meta = {
            **first_meta,
            "page": 1,
            "result_count": len(rows),
            "total_count": len(rows),
            "total_pages": total_pages,
            "has_more": False,
            "pagination_complete": True,
        }
        return ("ready" if rows else "ready_empty"), rows, result_meta


def _build_filters(filters: dict[str, Any]) -> dict[str, Any]:
    """Use the same parameter names as ``bot.flows.search.build_api_params``."""
    state = SimpleNamespace(
        trade=filters.get("trade"), ptype=filters.get("ptype"),
        space_min=filters.get("space_min"), space_max=filters.get("space_max"),
        price_min=filters.get("price_min"), price_max=filters.get("price_max"),
        floor_min=filters.get("floor_min"), floor_max=filters.get("floor_max"),
        rooms_min=filters.get("rooms_min"), rooms_max=filters.get("rooms_max"),
        total_floors_min=filters.get("total_floors_min"), total_floors_max=filters.get("total_floors_max"),
        units_min=filters.get("units_min"), units_max=filters.get("units_max"),
        construct_types=filters.get("construct_types") or [],
        deed_types=filters.get("deed_types") or [],
        elevator=filters.get("elevator"), parking=filters.get("parking"),
        warehouse=filters.get("warehouse"), installation=filters.get("installation"),
        luxury=filters.get("luxury"), ocasion=filters.get("ocasion"), urgent=filters.get("urgent"),
        area_ids=[] if filters.get("area_all_selected") else list(filters.get("area_ids") or []),
    )
    from bot.flows.search import build_api_params
    return build_api_params(state)


def _code_collection_rows(
    bot_id: str,
    codes: list[str],
    source: dict[str, Any],
    environment: str = "production",
    checkpoint_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Checkpoint lookups independently; only warm the first deliverable photo.

    The collection marker is the durable job. These scoped checkpoints let a
    restarted worker, retry or another code-link reuse completed lookups. They
    do not participate in ordinary searches or filter-link preparation.
    """
    from bot.api_client import fetch_property_by_code

    try:
        batch_size = int(source.get("link_code_batch_size") or os.getenv("SEARCH_LINK_CODE_BATCH_SIZE", "8"))
    except (TypeError, ValueError):
        batch_size = 8
    try:
        concurrency = int(source.get("link_code_concurrency") or os.getenv("SEARCH_LINK_CODE_CONCURRENCY", "4"))
    except (TypeError, ValueError):
        concurrency = 4
    batch_size = max(1, min(batch_size, 50))
    concurrency = max(1, min(concurrency, 16))
    source_gate = _source_semaphore(source)
    ordered: list[dict[str, Any] | None] = [None] * len(codes)
    missing: list[str] = []
    temporary_failed: list[str] = []
    # A supervisor handles many tenants in one process. Never borrow its
    # process-wide bot identity for the connector's memory/database cache.
    scoped_source = {**source, "__cache_bot_id": str(bot_id), "__cache_environment": environment}
    checkpoint = _read_json(checkpoint_path) if checkpoint_path else None
    items = (checkpoint or {}).get("items", {})
    if not isinstance(items, dict):
        items = {}
    changed = set()

    def lookup(index: int, code: str) -> tuple[int, str, dict[str, Any] | None]:
        try:
            cached = items.get(code)
            if isinstance(cached, dict) and (_parse_time(cached.get("expires_at")) or _now()) > _now():
                return index, code, copy.deepcopy(cached.get("row"))
            with source_gate:
                value = fetch_property_by_code(code, source=scoped_source)
            if isinstance(value, dict) and value.get("source_unavailable"):
                return index, code, {"__temporary_failure": True}
            if isinstance(value, dict) and str(value.get("code") or "") != code:
                return index, code, {"__temporary_failure": True}
            value = copy.deepcopy(value) if isinstance(value, dict) else None
            if value:
                value.pop("raw", None)
                value.pop("__source_config", None)
            ttl = _ttl(source) if value else min(_ttl(source), int(source.get("empty_ttl_seconds") or 10))
            expiry = _now() + timedelta(seconds=ttl)
            if value:
                for field in ("expires_at", "expiresAt", "expirationDate", "expiredAt", "validUntil"):
                    expires = _parse_time(value.get(field))
                    if expires:
                        expiry = min(expiry, expires)
                value["__code_valid_until"] = expiry.isoformat()
            items[code] = {"expires_at": expiry.isoformat(), "row": value}
            changed.add(code)
            return index, code, value
        except Exception:
            return index, code, {"__temporary_failure": True}

    with ThreadPoolExecutor(max_workers=min(concurrency, len(codes))) as executor:
        for start in range(0, len(codes), batch_size):
            batch = list(enumerate(codes[start:start + batch_size], start))
            futures = [executor.submit(lookup, index, code) for index, code in batch]
            for future in as_completed(futures):
                index, code, value = future.result()
                if value is None:
                    missing.append(code)
                elif value.get("__temporary_failure"):
                    temporary_failed.append(code)
                else:
                    ordered[index] = value
            if checkpoint_path and changed:
                try:
                    # One atomic checkpoint per bounded batch, not one fsync
                    # per advertisement (particularly costly on Windows).
                    _write_json(checkpoint_path, {"items": items})
                    changed.clear()
                except OSError:
                    pass

    candidates = [value for value in ordered if isinstance(value, dict)]
    if candidates:
        for prop in candidates:
            prop["__source_operation"] = "search"
            prop["__source_id"] = str(source.get("source_id") or "default")
            prop["__source_version"] = str(source.get("source_version") or "1")
            prop["__source_config"] = source
            prop["__image_cache_dir"] = str(_image_cache_dir(bot_id))

        def warm_first_image(prop: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            if not prop.get("images"):
                return prop, []
            try:
                from bot.images import download_property_images_sync
                paths, _ = download_property_images_sync(prop, max_photos=1)
                return prop, [str(paths[0])] if paths else []
            except Exception:
                return prop, []

        # Do not wait for photos of cards the customer may never request.
        # The existing sender downloads subsequent galleries on demand.
        first = next((prop for prop in candidates if prop.get("images")), None)
        if first:
            _, paths = warm_first_image(first)
            if paths:
                first["__prepared_image_paths"] = paths
            # A failed download does NOT remove an otherwise valid property;
            # its real gallery remains present and delivery retries the image.

    rows = [prop for prop in ordered if isinstance(prop, dict)]
    for prop in rows:
        prop.pop("raw", None)
        prop.pop("__source_config", None)
    return rows, missing, temporary_failed


def prepare_link_cache(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
    page: int = 1,
    limit: int = 24,
    source_override: dict[str, Any] | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch one source page and atomically publish its normalized snapshot."""
    source = copy.deepcopy(source_override) if source_override is not None else _source(bot_id)
    version = filter_version(filters)
    page_number = max(1, int(page or 1))
    page_limit = max(1, int(limit or 24))
    lock = _lock(bot_id, short_id, version, page_number)
    with lock:
        path = _meta_path(bot_id, short_id, page_number)
        existing = _read_json(path)
        if (
            existing
            and existing.get("filter_version") == version
            and existing.get("environment") == environment
            and existing.get("source_id") == str(source.get("source_id") or "default")
            and existing.get("source_version") == str(source.get("source_version") or "1")
            and existing.get("cache_key") == cache_key(bot_id, environment, source, filters, page_number, page_limit)
            and int(existing.get("page") or 1) == page_number
            and int(existing.get("limit") or 24) == page_limit
            and existing.get("status") in {"ready", "ready_empty"}
            and not force_refresh
            and (_parse_time(existing.get("expires_at")) or datetime.min.replace(tzinfo=timezone.utc)) > _now()
        ):
            return public_status(existing)
        current = existing or _state_payload(bot_id, short_id, filters, environment, page_number, page_limit)
        current.update(_state_payload(bot_id, short_id, filters, environment, page_number, page_limit))
        _write_json(path, current)
        try:
            if str(filters.get("mode") or "filters") == "codes":
                codes = _normalized_codes(filters.get("codes"))
                if not codes:
                    raise RuntimeError("حداقل یک کد آگهی برای ساخت مجموعه لازم است")
                checkpoint_key = cache_key(bot_id, environment, source, filters, 1, 1)
                generation = str(source.get("cache_generation") or "0")
                checkpoint_key = hashlib.sha256(f"code-items-v1:{generation}:{checkpoint_key}".encode()).hexdigest()
                checkpoint_path = _link_dir(bot_id, "_code_collections") / f"{checkpoint_key}.json"
                with _lock(bot_id, "_code_collections", checkpoint_key):
                    rows, missing_codes, temporary_failed_codes = _code_collection_rows(
                        bot_id, codes, source, environment, checkpoint_path)
                active_source = _source(bot_id)
                if (
                    str(active_source.get("source_id") or "default") != str(source.get("source_id") or "default")
                    or str(active_source.get("source_version") or "1") != str(source.get("source_version") or "1")
                ):
                    raise RuntimeError("source configuration changed during preparation")
                now = _now()
                deadlines = [_parse_time(row.get("__code_valid_until")) for row in rows]
                expires_at = min([now + timedelta(seconds=_ttl(source))] + [x for x in deadlines if x])
                if missing_codes:
                    expires_at = min(expires_at, now + timedelta(seconds=int(source.get("empty_ttl_seconds") or 10)))
                if temporary_failed_codes and not rows:
                    status = "error"
                    error = "دریافت بخشی از کدها موقتاً ناموفق بود؛ دوباره تلاش کنید"
                else:
                    status = "ready" if rows else "ready_empty"
                    error = "" if not temporary_failed_codes else "بعضی کدها موقتاً دریافت نشدند؛ تلاش مجدد ممکن است"
                published = {
                    **_state_payload(bot_id, short_id, filters, environment, page_number, page_limit),
                    "status": status,
                    "prepared_at": now.isoformat(),
                    "expires_at": expires_at.isoformat(),
                    "last_successful_update": now.isoformat(),
                    "result_count": len(rows),
                    "total_count": len(rows),
                    "total_pages": 1,
                    "pagination_complete": True,
                    "requested_count": len(codes),
                    "processed_count": len(codes),
                    "missing_codes": [code for code in codes if code in set(missing_codes)],
                    "temporary_failed_codes": [code for code in codes if code in set(temporary_failed_codes)],
                    "error": error or None,
                    "rows": rows,
                }
                latest = _read_json(path)
                if latest and latest.get("cache_key") != current.get("cache_key"):
                    # An edit may publish a new version while source I/O is
                    # in flight. Never replace its durable preparation marker.
                    return public_status(latest)
                _write_json(path, published)
                return public_status(published)

            from bot.api_client import fetch_images_by_code, fetch_properties, parse_property

            with _source_lock(source):
                result = fetch_properties(_build_filters(filters), page=page_number, limit=page_limit, source=source)
            if not result.get("status"):
                raise RuntimeError("منبع آگهی‌ها موقتاً در دسترس نیست")
            active_source = _source(bot_id)
            if (
                str(active_source.get("source_id") or "default") != str(source.get("source_id") or "default")
                or str(active_source.get("source_version") or "1") != str(source.get("source_version") or "1")
            ):
                raise RuntimeError("source configuration changed during preparation")
            source_rows = result.get("list", [])
            if not isinstance(source_rows, list):
                raise RuntimeError("invalid source page")
            # The source is asked for one bounded page.  Some upstream
            # versions ignore ``limit``; never let that turn one cache page
            # into an unbounded snapshot or change its ordering contract.
            source_has_more = source_page_has_more(
                result, page_limit=page_limit, row_count=len(source_rows))
            rows: list[dict[str, Any]] = []
            for raw in source_rows[:page_limit]:
                prop = parse_property(raw)
                code = str(prop.get("code") or "").strip()
                if not code:
                    continue
                prop["__source_operation"] = "search"
                prop["__source_id"] = str(source.get("source_id") or "default")
                prop["__source_version"] = str(source.get("source_version") or "1")
                prop["__source_config"] = source
                prop["__image_cache_dir"] = str(_image_cache_dir(bot_id))
                gallery_status = "empty"
                if not prop.get("images"):
                    with _source_lock(source):
                        gallery, gallery_status = fetch_images_by_code(code, allow_api=True, source=source, return_status=True)
                    if gallery:
                        prop["images"] = gallery
                prop["gallery_status"] = gallery_status
                # ``raw`` and ``__source_config`` can contain source details;
                # the prepared snapshot needs neither for local formatting.
                prop.pop("raw", None)
                prop.pop("__source_config", None)
                rows.append(prop)
            # Warm the first available gallery so /start can send its first
            # card without waiting for an image download.
            for prop in rows:
                if not prop.get("images"):
                    continue
                try:
                    from bot.images import download_property_images_sync
                    paths, _ = download_property_images_sync(prop, max_photos=1)
                    if paths:
                        prop["__prepared_image_paths"] = [str(path) for path in paths]
                except Exception:
                    # A transient image failure is retried by delivery; it is
                    # not a valid reason to cache an empty result.
                    pass
                break
            now = _now()
            status = "ready" if rows else "ready_empty"
            published = {
                **_state_payload(bot_id, short_id, filters, environment, page_number, page_limit),
                "status": status,
                "prepared_at": now.isoformat(),
                "expires_at": (now + timedelta(seconds=_ttl(source))).isoformat(),
                "last_successful_update": now.isoformat(),
                "result_count": len(rows),
                "has_more": source_has_more,
                "pagination_complete": str(filters.get("mode") or "filters") == "codes",
                "source_pagination": result.get("pagination") if isinstance(result.get("pagination"), dict) else None,
                "error": None,
                "rows": rows,
            }
            _write_json(path, published)
            return public_status(published)
        except Exception as exc:
            record_log(level="ERROR", category="search_link_cache.prepare", bot_id=bot_id, message="link cache preparation failed", technical_detail=exc)
            failed = {
                **_state_payload(bot_id, short_id, filters, environment, page_number, page_limit),
                "status": "error",
                "error": str(exc)[:240],
                "result_count": None,
                "has_more": False,
                "rows": [],
            }
            latest = _read_json(path)
            if str(filters.get("mode") or "filters") == "codes" and latest and latest.get("cache_key") != current.get("cache_key"):
                return public_status(latest)
            _write_json(path, failed)
            return public_status(failed)


def prepare_all_link_pages(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
    limit: int = 24,
    source_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepare every result page before marking the link cache complete."""
    if str(filters.get("mode") or "filters") == "codes":
        return prepare_link_cache(bot_id, short_id, filters, environment, limit=limit,
                                  source_override=source_override)

    source = copy.deepcopy(source_override) if source_override is not None else _source(bot_id)
    version = filter_version(filters)
    page_limit = max(1, int(limit or 24))
    with _lock(bot_id, short_id, version, all_pages=True):
        first_path = _meta_path(bot_id, short_id, 1)
        marker = _state_payload(bot_id, short_id, filters, environment, 1, page_limit)
        marker.update({"status": "preparing", "pagination_complete": False})
        _write_json(first_path, marker)

        seen_ids: set[str] = set()
        seen_pages: set[tuple[str, ...]] = set()
        page_results: list[tuple[int, dict[str, Any]]] = []
        total_count = 0
        page_number = 1
        try:
            while True:
                prepared = prepare_link_cache(
                    bot_id, short_id, filters, environment,
                    page=page_number, limit=page_limit,
                    source_override=source, force_refresh=True,
                )
                if prepared.get("status") not in {"ready", "ready_empty"}:
                    raise RuntimeError(prepared.get("error") or f"page {page_number} failed")

                payload = _read_json(_meta_path(bot_id, short_id, page_number))
                if not _matches_active_snapshot(
                    payload, bot_id, short_id, filters, environment,
                    page_number, page_limit, require_complete=False,
                ):
                    raise RuntimeError(f"page {page_number} cache does not match the requested search")
                rows = [item for item in payload.get("rows", []) if isinstance(item, dict)]
                identifiers = []
                unique_rows = []
                for row in rows:
                    identity = str(row.get("code") or row.get("id") or "").strip()
                    if identity:
                        if identity in seen_ids:
                            continue
                        seen_ids.add(identity)
                        identifiers.append(identity)
                    unique_rows.append(row)
                fingerprint = tuple(identifiers)
                has_more = bool(payload.get("has_more"))
                source_pagination = payload.get("source_pagination")
                if isinstance(source_pagination, dict):
                    source_total_pages = source_pagination.get("total_pages")
                    if source_total_pages is not None:
                        try:
                            if has_more and page_number >= int(source_total_pages):
                                raise RuntimeError("pagination metadata contradicts has_more")
                        except (TypeError, ValueError):
                            pass
                if has_more and fingerprint and fingerprint in seen_pages:
                    raise RuntimeError(f"page {page_number} repeated an earlier result page")
                if fingerprint:
                    seen_pages.add(fingerprint)
                if has_more and not unique_rows:
                    raise RuntimeError(f"page {page_number} made no result progress")

                payload["rows"] = unique_rows
                payload["result_count"] = len(unique_rows)
                payload["pagination_complete"] = False
                _write_json(_meta_path(bot_id, short_id, page_number), payload)
                total_count += len(unique_rows)
                page_results.append((page_number, payload))
                if not has_more:
                    break
                page_number += 1

            total_pages = len(page_results)
            for current_page, payload in page_results:
                payload["total_count"] = total_count
                payload["total_pages"] = total_pages
                payload["pagination_complete"] = current_page != 1
                _write_json(_meta_path(bot_id, short_id, current_page), payload)
            first_payload = page_results[0][1]
            first_payload["pagination_complete"] = True
            _write_json(first_path, first_payload)
            return public_status(first_payload)
        except Exception as exc:
            failed = _state_payload(bot_id, short_id, filters, environment, 1, page_limit)
            failed.update({
                "status": "error",
                "error": str(exc)[:240],
                "result_count": None,
                "has_more": False,
                "pagination_complete": False,
            })
            _write_json(first_path, failed)
            record_log(level="ERROR", category="search_link_cache.pagination",
                       bot_id=bot_id, message="link pagination preparation failed",
                       technical_detail=exc)
            return public_status(failed)


def read_snapshot_rows(
    bot_id: str,
    short_id: str,
    filters: dict[str, Any],
    environment: str = "production",
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Read the active campaign snapshot without refreshing or checking TTL.

    Campaign links must stay fast and keep serving the last complete generation
    until the nightly or manual refresh atomically publishes a new one.
    """
    version = filter_version(filters)
    manifest = _read_json(_manifest_path(bot_id, short_id))
    generation = str((manifest or {}).get("generation") or "")
    if generation:
        path = _link_dir(bot_id, short_id) / "generations" / _safe(generation, "") / _snapshot_filename(1)
    else:
        path = _legacy_meta_path(bot_id, short_id, 1)
    first = _read_json(path)
    if not first or first.get("filter_version") != version:
        return "not_prepared", [], {}
    if str(first.get("environment") or environment) != str(environment):
        return "not_prepared", [], {}
    if first.get("status") not in {"ready", "ready_empty"}:
        return str(first.get("status") or "not_prepared"), [], public_status(first)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        total_pages = max(1, int(first.get("total_pages") or 1))
    except (TypeError, ValueError):
        total_pages = 1
    for page_number in range(1, total_pages + 1):
        payload = first if page_number == 1 else _read_json(_meta_path(bot_id, short_id, page_number))
        if not payload or payload.get("filter_version") != version:
            return "not_prepared", [], {}
        if payload.get("status") not in {"ready", "ready_empty"}:
            return str(payload.get("status") or "not_prepared"), [], public_status(payload)
        for row in payload.get("rows", []):
            if not isinstance(row, dict):
                continue
            identity = str(row.get("code") or row.get("id") or "").strip()
            if identity and identity in seen:
                continue
            if identity:
                seen.add(identity)
            rows.append(copy.deepcopy(row))
    meta = public_status(first)
    meta["result_count"] = len(rows)
    meta["total_count"] = len(rows)
    return ("ready" if rows else "ready_empty"), rows, meta


def refresh_pending_search_links(max_links: int = 2, *, bot_ids: set[str] | None = None) -> int:
    """Worker tick: publish new or recently-used expired link pages."""
    candidates: list[tuple[str, str, dict[str, Any], str]] = []
    with session_scope() as db:
        query = select(BotSearchLink, Tenant)
        query = (query
            .join(Tenant, Tenant.bot_id == BotSearchLink.bot_id)
            .where(BotSearchLink.is_active.is_(True), Tenant.bot_type == "advisor")
        )
        if bot_ids is not None:
            query = query.where(Tenant.bot_id.in_(bot_ids))
        rows = db.execute(query.order_by(BotSearchLink.updated_at.asc())).all()
        for row, tenant in rows:
            filters = json.loads(row.filters_json or "{}")
            status = link_status(tenant.bot_id, row.short_id, filters, tenant.environment)
            current = _read_json(_meta_path(tenant.bot_id, row.short_id)) or {}
            last_used = _parse_time(current.get("last_used_at"))
            expires = _parse_time(current.get("expires_at"))
            recently_used = last_used and (_now() - last_used).total_seconds() <= _MAX_RECENT_SECONDS
            source_mismatch = bool(current) and (
                current.get("source_id") != status.get("source_id")
                or current.get("source_version") != status.get("source_version")
            )
            nearing_expiry = (
                status["status"] in {"ready", "ready_empty"}
                and expires is not None
                and expires >= _now()
                and (expires - _now()).total_seconds() <= _REFRESH_LEAD_SECONDS
            )
            should_refresh = status["status"] in {"preparing", "not_prepared"} or source_mismatch or nearing_expiry or (
                recently_used and status["status"] == "stale"
            )
            if filters.get("mode") == "codes" and status["status"] == "not_prepared":
                # The saved DB row itself is durable, even if a crash happened
                # before its filesystem marker was published.
                should_refresh = True
            if should_refresh:
                candidates.append((tenant.bot_id, row.short_id, filters, tenant.environment))
            if len(candidates) >= max(1, max_links):
                break
    for bot_id, short_id, filters, environment in candidates:
        if str(filters.get("mode") or "filters") == "codes":
            prepare_link_cache(bot_id, short_id, filters, environment)
        else:
            prepare_all_link_pages(bot_id, short_id, filters, environment)
    return len(candidates)

