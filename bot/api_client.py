"""

کلاینت API ملک تبریز — لیست آگهی‌ها، شمارش، دریافت با کد، enrich با share/by-code.

"""



import copy
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from typing import Optional



import requests



from .constants import SITE_BASE, SHARE_API
from core.cache import record_cache_metric
from core.property_sources import read_source_config
from core.app_logging import record_log, redact_log_value
from core.latency_diagnostics import enabled, observe
from core.settings import LOCAL_MINIAPP_MOCKS



try:

    from config import API_BASE_URL

except Exception:

    API_BASE_URL = "https://arus-api.melketabriz.ir/api/apu"



HEADERS = {

    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "

                  "AppleWebKit/537.36 (KHTML, like Gecko) "

                  "Chrome/120.0.0.0 Safari/537.36",

    "Accept": "application/json, text/plain, */*",

    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",

    "Referer": "https://www.melketabriz.com/",

}

NO_PROXY = {"http": None, "https": None}

_PROPERTY_CACHE: dict[str, tuple[float, list]] = {}
_PROPERTY_CACHE_PAGINATION: dict[str, dict] = {}
_PROPERTY_CACHE_LOCK = threading.RLock()
_PROPERTY_CACHE_TTL_SECONDS = max(5, int(os.getenv("PROPERTY_CACHE_TTL_SECONDS", "30")))
_PROPERTY_DB_CACHE_TTL_SECONDS = max(30, int(os.getenv("PROPERTY_DB_CACHE_TTL_SECONDS", "60")))
_PROPERTY_API_TIMEOUT = (3, 8)
_PROPERTY_API_ATTEMPTS = 2
_IMAGE_URL_CACHE: dict[str, list] = {}
_IMAGE_URL_CACHE_LOADED = False
_IMAGE_URL_CACHE_LOCK = threading.RLock()
_CACHE_CONTROL_LOCK = threading.RLock()
_CACHE_CONTROL_GENERATION = ""
_PROPERTY_INFLIGHT: dict[str, threading.Event] = {}
_SOURCE_INFLIGHT: dict[str, threading.Event] = {}
_SOURCE_INFLIGHT_RESULTS: dict[str, dict] = {}


_NON_PROPERTY_IMAGE_MARKERS = {
    "logo", "icon", "avatar", "favicon", "profile", "realtor",
    "consultant", "advisor", "agent", "broker", "user", "owner",
    "brand", "مشاور", "پروفایل", "کاربر",
}


def _is_property_image(source: object, metadata: object = "") -> bool:
    """Reject profile/branding images before they reach the Bale sender."""
    value = f"{source or ''} {metadata or ''}".strip().lower()
    return not any(marker in value for marker in _NON_PROPERTY_IMAGE_MARKERS)


def _normalize_property_images(items: object) -> list:
    """Normalize gallery entries while preserving only property photos.

    Preserves the provider ``thumbnail`` alongside ``image`` (Unified Engine
    Phase 11): cards use thumbnails, dialogs use the main image. Legacy
    consumers reading only ``image`` are unaffected.
    """
    if not isinstance(items, list):
        return []
    normalized = []
    for item in items:
        if isinstance(item, dict):
            source = item.get("image") or item.get("imageUrl") or item.get("url") or item.get("src")
            metadata = " ".join(str(item.get(key) or "") for key in ("type", "category", "role", "alt", "title", "name"))
        else:
            source = item
            metadata = ""
        if source and _is_property_image(source, metadata):
            normalized_item = {"image": str(source)}
            if isinstance(item, dict):
                thumb = item.get("thumbnail") or item.get("thumb")
                if isinstance(thumb, str) and thumb and _is_property_image(thumb, metadata):
                    normalized_item["thumbnail"] = thumb
                for key in ("version", "updatedAt", "etag", "hash", "id", "imageId", "file_id",
                            "propertyCode", "advertisementCode", "code"):
                    if item.get(key) is not None:
                        normalized_item[key] = str(item[key])
                for key in ("isPrimary", "isMain"):
                    if item.get(key) is not None:
                        normalized_item[key] = item[key] is True
            normalized.append(normalized_item)
    return normalized


def _image_url_cache_path() -> Path:
    configured = os.getenv("BOT_SHARE_CACHE_FILE", "")
    if configured:
        return Path(configured).with_name("property_image_cache.json")
    return Path(__file__).resolve().parent.parent / "property_image_cache.json"


def _load_image_url_cache() -> None:
    global _IMAGE_URL_CACHE_LOADED, _IMAGE_URL_CACHE
    if _IMAGE_URL_CACHE_LOADED:
        return
    with _IMAGE_URL_CACHE_LOCK:
        if _IMAGE_URL_CACHE_LOADED:
            return
        path = _image_url_cache_path()
        try:
            if path.exists():
                value = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    # Older cache files used the bare property code as the
                    # key and could contain consultant/profile images.  They
                    # are not compatible with the versioned per-bot cache and
                    # must not be served or carried forward.
                    cleaned = {
                        key: item
                        for key, item in value.items()
                        if isinstance(key, str)
                        and key.count(":") >= 2
                        and isinstance(item, dict)
                    }
                    _IMAGE_URL_CACHE = cleaned
                    if cleaned != value:
                        path.write_text(
                            json.dumps(cleaned, ensure_ascii=False),
                            encoding="utf-8",
                        )
        except (OSError, json.JSONDecodeError):
            _IMAGE_URL_CACHE = {}
        _IMAGE_URL_CACHE_LOADED = True


def _cached_images(code: str) -> list:
    _load_image_url_cache()
    with _IMAGE_URL_CACHE_LOCK:
        return _normalize_property_images(_IMAGE_URL_CACHE.get(str(code).strip(), []))


def _cache_images(code: str, images: list) -> None:
    _load_image_url_cache()
    code_str = str(code).strip()
    with _IMAGE_URL_CACHE_LOCK:
        _IMAGE_URL_CACHE[code_str] = _normalize_property_images(images)
        try:
            path = _image_url_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(_IMAGE_URL_CACHE, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass





def log(tag, msg):

    ts = time.strftime("%H:%M:%S")

    msg = redact_log_value(msg, 500)
    print(f"[{ts}] [{tag}] {msg}")
    message = str(msg).lower()
    if any(marker in message for marker in ("failed", "error", "exception", "skipped")):
        record_log(level="WARNING" if "skipped" in message else "ERROR",
                   category=f"source.{str(tag).lower()}", component="bot.source",
                   bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=msg, queued=True)


def _source_snapshot() -> dict:
    """Read one immutable source snapshot for the duration of a request."""
    source = read_source_config(os.getenv("BOT_SOURCE_CONFIG_FILE", ""))
    if LOCAL_MINIAPP_MOCKS:
        source.update({
            "source_id": "local-fixture",
            "source_version": "v1",
            "api_base_url": "http://127.0.0.1:9/local-fixture",
            "site_base": "http://127.0.0.1:8000/local-fixture",
            "share_api": "http://127.0.0.1:9/local-fixture/share",
        })
    control_path = os.getenv("BOT_CACHE_CONTROL_FILE", "").strip()
    generation = "0"
    if control_path:
        try:
            control = json.loads(Path(control_path).read_text(encoding="utf-8"))
            if isinstance(control, dict):
                generation = str(control.get("generation") or "0")
        except (OSError, json.JSONDecodeError):
            pass
    source["cache_generation"] = generation
    source["environment"] = os.getenv("BOT_ENVIRONMENT", "production")
    return source


def _source_identity(source: dict | None = None) -> tuple[str, str]:
    value = source or _source_snapshot()
    return str(value.get("source_id") or "default"), str(value.get("source_version") or "1")


def _cache_context(operation: str, value: object, source: dict | None = None) -> dict:
    current = source or _source_snapshot()
    source_id, source_version = _source_identity(current)
    return {
        "bot_id": str(current.get("__cache_bot_id") or _runtime_bot_id() or "unbound"),
        "environment": str(current.get("__cache_environment") or os.getenv("BOT_ENVIRONMENT", "production")),
        "source_id": source_id,
        "source_version": source_version,
        "cache_generation": str(current.get("cache_generation") or "0"),
        "operation": operation,
        "input": value,
    }


def _record_metric(source: dict, operation: str, *, hit: int = 0, miss: int = 0, source_call: int = 0, error: str | None = None) -> None:
    record_cache_metric(
        str(source.get("__cache_bot_id") or _runtime_bot_id()),
        source_id=str(source.get("source_id") or ""),
        source_version=str(source.get("source_version") or ""),
        operation=operation,
        hit=hit,
        miss=miss,
        source_call=source_call,
        error=error,
    )





def _api_get(endpoint: str, params: dict, timeout=(10, 45), attempts: int = 3, retry_delay: float = 2.0, base_url: str | None = None) -> dict:

    url = (base_url or API_BASE_URL).rstrip("/") + "/" + endpoint.lstrip("/")

    diagnostics = enabled()
    for attempt in range(1, max(1, attempts) + 1):
        started = time.perf_counter() if diagnostics else 0.0
        r = None

        try:

            r = requests.get(url, params=params, headers=HEADERS,

                             timeout=timeout, proxies=NO_PROXY)

            if diagnostics:
                observe("property_source.http", (time.perf_counter() - started) * 1000,
                        status=str(r.status_code), retry=attempt, status_code=r.status_code)
            r.raise_for_status()

            return r.json()

        except Exception as e:
            if diagnostics and r is None:
                observe("property_source.http", (time.perf_counter() - started) * 1000,
                        status=type(e).__name__, retry=attempt)

            log("API", f"attempt {attempt} failed ({type(e).__name__})")

            if attempt < attempts:

                time.sleep(retry_delay * attempt)

    return {"status": False}


def _property_api_get(params: dict, source: dict | None = None) -> dict:
    """Bounded source request for interactive bot searches.

    Property search is user-facing and already has in-process/stale caches, so
    a failed source should not hold the polling loop for minutes.
    """
    current = source or _source_snapshot()
    request_key = hashlib.sha256(json.dumps(_cache_context("source_request", params, current), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    with _CACHE_CONTROL_LOCK:
        event = _SOURCE_INFLIGHT.get(request_key)
        leader = event is None
        if leader:
            event = threading.Event()
            _SOURCE_INFLIGHT[request_key] = event
    if not leader:
        event.wait(timeout=15)
        with _CACHE_CONTROL_LOCK:
            return copy.deepcopy(_SOURCE_INFLIGHT_RESULTS.get(request_key, {"status": False}))
    try:
        result = _api_get(
            "/properties/list",
            params,
            timeout=_PROPERTY_API_TIMEOUT,
            attempts=_PROPERTY_API_ATTEMPTS,
            retry_delay=0.5,
            base_url=str(current.get("api_base_url") or API_BASE_URL),
        )
        with _CACHE_CONTROL_LOCK:
            _SOURCE_INFLIGHT_RESULTS[request_key] = copy.deepcopy(result)
            if len(_SOURCE_INFLIGHT_RESULTS) > 128:
                _SOURCE_INFLIGHT_RESULTS.pop(next(iter(_SOURCE_INFLIGHT_RESULTS)))
        return result
    finally:
        with _CACHE_CONTROL_LOCK:
            event.set()
            _SOURCE_INFLIGHT.pop(request_key, None)





def _normalize_prop_list(data: dict) -> list:

    if not data:

        return []

    d = data.get("data", {})

    if isinstance(d, list):

        return d

    if isinstance(d, dict):

        return d.get("list", []) or []

    return []


def _property_pagination(data: dict, *, page: int, limit: int, row_count: int) -> dict:
    """Expose source pagination metadata without coupling callers to its shape.

    The property API has used both top-level and nested response envelopes over
    time.  Prefer an explicit ``has_more``/next-page/total-pages signal when
    present.  The row-count fallback is retained only for legacy responses that
    contain no pagination metadata at all; it is never used when the source
    supplies an authoritative value.
    """
    if not isinstance(data, dict):
        return {"has_more": row_count >= limit, "source": "row_count_fallback"}

    containers: list[dict] = [data]
    nested = data.get("data")
    if isinstance(nested, dict):
        containers.append(nested)
    for container in list(containers):
        for key in ("pagination", "meta", "pageInfo", "page_info"):
            value = container.get(key)
            if isinstance(value, dict):
                containers.append(value)

    def first(keys: tuple[str, ...]):
        for container in containers:
            for key in keys:
                if key in container:
                    return container[key]
        return None

    def as_bool(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes"}:
                return True
            if normalized in {"false", "0", "no"}:
                return False
        return None

    total_pages = first(("total_pages", "totalPages", "pages"))
    total = first(("total", "total_count", "totalCount", "count"))
    parsed_total_pages = None
    parsed_total = None
    try:
        parsed_total_pages = max(0, int(total_pages)) if total_pages is not None else None
    except (TypeError, ValueError):
        pass
    try:
        parsed_total = max(0, int(total)) if total is not None else None
    except (TypeError, ValueError):
        pass

    explicit = first(("has_more", "hasMore", "has_next", "hasNext", "more"))
    explicit_bool = as_bool(explicit)
    if explicit_bool is not None:
        result = {"has_more": explicit_bool, "source": "metadata"}
    else:
        next_page = first(("next_page", "nextPage"))
        if next_page is not None:
            try:
                result = {"has_more": int(next_page) > int(page), "source": "metadata"}
            except (TypeError, ValueError):
                result = {"has_more": bool(next_page), "source": "metadata"}
        else:
            next_value = first(("next",))
            if next_value is not None:
                result = {"has_more": bool(next_value), "source": "metadata"}
            elif parsed_total_pages is not None:
                result = {"has_more": int(page) < parsed_total_pages, "source": "metadata"}
            elif parsed_total is not None:
                result = {"has_more": int(page) * int(limit) < parsed_total, "source": "metadata"}
            else:
                result = {"has_more": row_count >= limit, "source": "row_count_fallback"}

    if parsed_total_pages is not None:
        result["total_pages"] = parsed_total_pages
    if parsed_total is not None:
        result["total_count"] = parsed_total
    return result


_PUBLISHED_STATUS_NAMES = {
    "published",
    "active",
    "approved",
    "live",
    "منتشر شده",
}


def _property_status_name(raw: dict) -> str:
    """Read the publication status from the source response."""
    current = raw.get("currentStatus")
    if isinstance(current, dict):
        value = current.get("name") or current.get("title") or current.get("code")
    else:
        value = current
    value = value or raw.get("publicationStatus") or raw.get("status") or raw.get("state")
    return " ".join(str(value or "").strip().lower().split())


def _is_published_property(raw: dict) -> bool:
    """Accept only currently published and non-expired source records."""
    def _truthy(value: object) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        value = str(value).strip().lower()
        if value in {"true", "1", "yes"}:
            return True
        if value in {"false", "0", "no"}:
            return False
        return None

    published_flag = _truthy(raw.get("isPublished"))
    if published_flag is False:
        return False
    expired_flag = _truthy(raw.get("isExpired") or raw.get("expired"))
    if expired_flag is True:
        return False

    for key in ("expiresAt", "expirationDate", "expiredAt", "validUntil"):
        value = raw.get(key)
        if not value:
            continue
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            if stamp <= datetime.now(timezone.utc):
                return False
        except (TypeError, ValueError):
            pass

    status_ok = _property_status_name(raw) in _PUBLISHED_STATUS_NAMES
    return status_ok or published_flag is True


def _mock_data_enabled() -> bool:
    """Keep advisor test behavior identical to production source data."""
    configured = os.getenv("BOT_MOCK_DATA", "").lower() in {"1", "true", "yes"}
    return configured and (os.getenv("BOT_PROFILE", "").lower() != "advisor" or LOCAL_MINIAPP_MOCKS)


def _property_cache_key(filters: dict, page: int, limit: int, source: dict | None = None, operation: str = "search") -> str:
    payload = _cache_context(
        operation,
        {"filters": filters or {}, "page": int(page), "limit": int(limit), "order": "source_default"},
        source,
    )
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _property_cache_get(key: str, allow_expired: bool = False, ttl_seconds: int | None = None) -> list | None:
    now = time.monotonic()
    with _PROPERTY_CACHE_LOCK:
        item = _PROPERTY_CACHE.get(key)
        if not item:
            return None
        stored_at, rows = item
        ttl = ttl_seconds if ttl_seconds is not None else _PROPERTY_CACHE_TTL_SECONDS
        if not allow_expired and now - stored_at > ttl:
            return None
        return copy.deepcopy(rows)


def _property_cache_set(key: str, rows: list, pagination: dict | None = None) -> None:
    with _PROPERTY_CACHE_LOCK:
        _PROPERTY_CACHE[key] = (time.monotonic(), copy.deepcopy(rows))
        if isinstance(pagination, dict):
            _PROPERTY_CACHE_PAGINATION[key] = copy.deepcopy(pagination)
        else:
            _PROPERTY_CACHE_PAGINATION.pop(key, None)
        # Keep the process cache bounded when many filter combinations are used.
        max_entries = int((_source_snapshot().get("memory_max_entries") or 128))
        if len(_PROPERTY_CACHE) > max(8, max_entries):
            oldest = min(_PROPERTY_CACHE, key=lambda cache_key: _PROPERTY_CACHE[cache_key][0])
            _PROPERTY_CACHE.pop(oldest, None)
            _PROPERTY_CACHE_PAGINATION.pop(oldest, None)


def _runtime_bot_id() -> str:
    return os.getenv("BOT_RUNTIME_ID", "").strip()


def _property_db_cache_key(filters: dict, page: int, limit: int, source: dict | None = None, operation: str = "search") -> str:
    return _property_cache_key(filters, page, limit, source=source, operation=operation)


def _db_cache_get(filters: dict, page: int, limit: int, source: dict | None = None, operation: str = "search") -> dict | None:
    """Read a fresh cache entry; expired rows are deliberately not served."""
    bot_id = str((source or {}).get("__cache_bot_id") or _runtime_bot_id())
    if not bot_id:
        return None
    try:
        from sqlalchemy import delete, select
        from core.db import session_scope
        from core.models import PropertyCache

        cache_key = _property_db_cache_key(filters, page, limit, source=source, operation=operation)
        with session_scope() as db:
            row = db.scalar(
                select(PropertyCache).where(
                    PropertyCache.bot_id == bot_id,
                    PropertyCache.cache_key == cache_key,
                )
            )
            if row is None:
                return None
            expires_at = row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                return None
            payload = json.loads(row.payload_json or "{}")
            if not isinstance(payload, dict) or payload.get("status") is not True:
                return None
            published = [item for item in payload.get("list", []) if _is_published_property(item)]
            return {"status": True, "list": published,
                    "pagination": payload.get("pagination") if isinstance(payload.get("pagination"), dict) else None}
    except Exception as exc:
        log("CACHE", f"database read skipped ({type(exc).__name__})")
        return None


def _db_cache_set(filters: dict, page: int, limit: int, payload: dict, source: dict | None = None, operation: str = "search") -> None:
    """Persist only successful source responses for the current bot."""
    bot_id = str((source or {}).get("__cache_bot_id") or _runtime_bot_id())
    if not bot_id or payload.get("status") is not True:
        return
    try:
        from sqlalchemy import delete, select
        from core.db import session_scope
        from core.models import PropertyCache

        current = source or _source_snapshot()
        cache_key = _property_db_cache_key(filters, page, limit, source=current, operation=operation)
        now = datetime.now(timezone.utc)
        ttl_key = f"{operation}_ttl_seconds"
        ttl = int(current.get(ttl_key) or _PROPERTY_DB_CACHE_TTL_SECONDS)
        if not payload.get("list"):
            ttl = int(current.get("empty_ttl_seconds") or 10)
        expires_at = now + timedelta(seconds=max(1, ttl))
        query_json = json.dumps(
            _cache_context(operation, {"filters": filters or {}, "page": page, "limit": limit, "order": "source_default"}, current),
            ensure_ascii=False,
            sort_keys=True,
        )
        safe_rows = []
        for item in payload.get("list", []):
            if not _is_published_property(item):
                continue
            safe_item = dict(item)
            safe_item.pop("__source_config", None)
            safe_rows.append(safe_item)
        value = {"status": True, "list": safe_rows,
                 "pagination": payload.get("pagination") if isinstance(payload.get("pagination"), dict) else None}
        with session_scope() as db:
            row = db.scalar(
                select(PropertyCache).where(
                    PropertyCache.bot_id == bot_id,
                    PropertyCache.cache_key == cache_key,
                )
            )
            if row is None:
                db.add(PropertyCache(
                    bot_id=bot_id,
                    cache_key=cache_key,
                    query_json=query_json,
                    payload_json=json.dumps(value, ensure_ascii=False),
                    checked_at=now,
                    expires_at=expires_at,
                ))
            else:
                row.query_json = query_json
                row.payload_json = json.dumps(value, ensure_ascii=False)
                row.checked_at = now
                row.expires_at = expires_at
            max_rows = int(current.get("db_max_rows") or 2000)
            stale_ids = db.scalars(
                select(PropertyCache.id)
                .where(PropertyCache.bot_id == bot_id)
                .order_by(PropertyCache.checked_at.desc())
                .offset(max_rows)
            ).all()
            if stale_ids:
                db.execute(delete(PropertyCache).where(PropertyCache.id.in_(stale_ids)))
    except Exception as exc:
        # Cache failure must never stop a live search.
        log("CACHE", f"database write skipped ({type(exc).__name__})")





def _legacy_fetch_properties(filters: dict, page=1, limit=24) -> dict:
    if _mock_data_enabled():
        sample = [
            {"code": "TEST-1001", "title": "آپارتمان آزمایشی مرکز شهر", "space": 100, "totalPrice": 3500000000, "isRental": False, "images": [], "city": {"name": "تبریز"}, "area": {"name": "مرکز شهر"}, "propertyType": "آپارتمان", "inputs": {"rooms": "۲"}},
            {"code": "TEST-1002", "title": "خانهٔ آزمایشی ولیعصر", "space": 140, "totalPrice": 5200000000, "isRental": False, "images": [], "city": {"name": "تبریز"}, "area": {"name": "ولیعصر"}, "propertyType": "خانه", "inputs": {"rooms": "۳"}},
        ]
        # Keep the producer shape identical to the live list endpoint.
        # Consumers parse raw API rows exactly once.
        return {"status": True, "list": sample if page == 1 else []}

    params = {"page": page, "limit": limit}

    params.update(filters)

    cache_key = _property_cache_key(filters, page, limit)
    cached = _property_cache_get(cache_key)
    if cached is not None:
        with _PROPERTY_CACHE_LOCK:
            pagination = copy.deepcopy(_PROPERTY_CACHE_PAGINATION.get(cache_key))
        if not isinstance(pagination, dict):
            pagination = _property_pagination({}, page=page, limit=limit, row_count=len(cached))
        return {"status": True, "list": cached, "pagination": pagination}
    database_cached = _db_cache_get(filters, page, limit)
    if database_cached is not None:
        _property_cache_set(cache_key, database_cached.get("list", []), database_cached.get("pagination"))
        return database_cached

    data = _property_api_get(params)

    if not data.get("status"):
        return {"status": False, "list": [], "source_unavailable": True}

    published = [raw for raw in _normalize_prop_list(data) if _is_published_property(raw)]
    pagination = _property_pagination(data, page=page, limit=limit, row_count=len(published))
    _property_cache_set(cache_key, published, pagination)
    result = {"status": True, "list": published, "pagination": pagination}
    _db_cache_set(filters, page, limit, result)
    return result





def count_properties(filters: dict) -> int:

    total = 0

    for page in range(1, 31):

        r = fetch_properties(filters, page=page, limit=24)

        if not r.get("status"):

            break

        props = r.get("list", [])

        if not props:

            break

        total += len(props)

        if len(props) < 24:

            break

    return total





def _fa_to_en_digits(s: str) -> str:

    return str(s).translate(str.maketrans(

        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٬,،",

        "01234567890123456789,,,",

    ))





# ============================================================

#  Image search by code

# ============================================================



def fetch_images_by_code(code: str, allow_api: bool = True) -> list:

    code_str = str(code).strip()

    # Reuse a previously verified gallery before opening the public page.
    # This avoids one HTML request per repeated card send.
    cached_images = _cached_images(code_str)
    if cached_images:
        log("IMG", f"code {code_str}: using cached published gallery ({len(cached_images)} images)")
        return cached_images

    # The public page is faster and is the authoritative published gallery
    # when the list endpoint ignores the code query.
    public_images = fetch_images_from_html(code_str)
    if public_images:
        _cache_images(code_str, public_images)
        log("IMG", f"code {code_str}: loaded ({len(public_images)} images) from public property page")
        return public_images

    if not allow_api:
        return []

    for limit in (100, 50, 24):

        data = _property_api_get({"code": code_str, "limit": limit})
        if not data.get("status"):
            break

        if data.get("status"):

            lst = _normalize_prop_list(data)

            for raw in lst:

                if str(raw.get("code", "")).strip() == code_str:

                    if not _is_published_property(raw):
                        continue

                    imgs = raw.get("images") or []

                    if imgs:

                        _cache_images(code_str, imgs)

                        log("IMG", f"code {code_str}: found ({len(imgs)} images)")

                        return imgs



    log("IMG", f"code {code_str}: public page had no images, scanning pages...")

    for page in range(1, 11):

        data = _property_api_get({"page": page, "limit": 24})

        if not data.get("status"):

            break

        lst = _normalize_prop_list(data)

        if not lst:

            break

        for raw in lst:

            if str(raw.get("code", "")).strip() == code_str:

                if not _is_published_property(raw):
                    continue

                imgs = raw.get("images") or []

                if imgs:

                    _cache_images(code_str, imgs)

                    return imgs

        time.sleep(0.3)

    return []





def fetch_images_from_html(code: str) -> list:
    """استخراج آدرس عکس‌ها از صفحه عمومی آگهی."""
    import re as _re
    from urllib.parse import urljoin

    code_str = str(code).strip()
    url = f"{SITE_BASE}/p/{code_str}"

    try:
        response = requests.get(
            url, timeout=(4, 10), headers=HEADERS, proxies=NO_PROXY
        )
        if response.status_code != 200:
            return []
        html = response.text
    except Exception as exc:
        log("IMG", f"html fetch failed for {code_str}: {exc}")
        return []

    published_match = _re.search(r'\\?"isPublished\\?"\s*:\s*(true|false)', html, _re.IGNORECASE)
    if not published_match or published_match.group(1).lower() != "true":
        log("IMG", f"code {code_str}: public page is not explicitly published")
        return []

    # Only gallery-like paths are accepted. Generic <img>/src scraping also
    # captures consultant avatars, logos and page chrome.
    patterns = [
        r"https?://[^\"'\s]+?/uploads/properties/[^\"'\s]+?\.(?:jpg|jpeg|png|webp)",
        r"https?://[^\"'\s]+?/properties/[^\"'\s]+?\.(?:jpg|jpeg|png|webp)",
        r"(?:/|https?://)[^\"'\s]*?(?:uploads/)?properties/[^\"'\s]+?\.(?:jpg|jpeg|png|webp)",
    ]

    images = []
    seen = set()
    for pattern in patterns:
        for match in _re.finditer(pattern, html, _re.IGNORECASE):
            image_url = match.group(1) if match.lastindex else match.group(0)
            image_url = image_url.strip().strip('"').strip("'")
            if not image_url:
                continue
            if image_url.startswith("//"):
                image_url = "https:" + image_url
            elif not image_url.startswith(("http://", "https://")):
                image_url = urljoin(SITE_BASE, image_url)
            if not _is_property_image(image_url):
                continue
            if image_url not in seen:
                seen.add(image_url)
                images.append({"image": image_url})

    return _normalize_property_images(images[:10])



# ============================================================

#  Fetch from share API (fallback)

# ============================================================



def fetch_property_from_share(code: str) -> Optional[dict]:

    import re as _re
    from .share_api import fetch_share_template

    code_str = str(code).strip()

    try:
        # This helper has a disk cache, so a temporary source outage does not
        # turn a previously known published code into "not found".
        template = fetch_share_template(code_str)

        if not template:

            return None

    except Exception:

        return None

    prop = {

        "code": code_str, "title": "", "city": "", "area": "", "space": None,

        "is_rental": False, "images": [], "realtor": "",

        "link": f"/p/{code_str}", "full_link": f"{SITE_BASE}/p/{code_str}",

        "price": None, "deposit": None, "rent": None, "template_only": True,
        # A successful share response is the public/published representation
        # used when the list endpoint cannot find the code.
        "publication_status": "published",
        "is_published": True,
        "publication_source": "share_api",

    }

    m = _re.search(r"💥\s\*([^\n]+)", template)

    if m:

        prop["title"] = m.group(1).strip()

    m = _re.search(r"در\s+([^\n🌸]+)", template)

    if m:

        prop["area"] = m.group(1).strip()

    m = _re.search(r"متراژ:\s\*([\d۰-۹]+)", template)

    if m:

        prop["space"] = _fa_to_en_digits(m.group(1))

    if "ودیعه" in template or "اجاره" in template:

        prop["is_rental"] = True

        m = _re.search(r"ودیعه:\s\*([\d۰-۹٬,]+)", template)

        if m:

            try:

                prop["deposit"] = int(_fa_to_en_digits(m.group(1)).replace(",", ""))

            except ValueError:

                prop["deposit"] = 0

    else:

        m = _re.search(r"قیمت:\s\*([\d۰-۹٬,]+)", template)

        if m:

            try:

                prop["price"] = int(_fa_to_en_digits(m.group(1)).replace(",", ""))

            except ValueError:

                prop["price"] = 0

    try:

        images = fetch_images_by_code(code_str, allow_api=False)

        if images:

            prop["images"] = images

            prop["template_only"] = False

            return prop

    except Exception:

        pass

    return prop





def fetch_property_by_code(code: str) -> Optional[dict]:
    if _mock_data_enabled():
        wanted = str(code).strip().lower()
        for item in fetch_properties({}, page=1).get("list", []):
            if str(item.get("code", "")).lower() == wanted:
                return parse_property(item)
        return None

    code_str = str(code).strip()
    database_cached = _db_cache_get({"code": code_str}, 1, 100)
    if database_cached is not None:
        for raw in database_cached.get("list", []):
            if str(raw.get("code", "")).strip() == code_str and _is_published_property(raw):
                if raw.get("__normalized_cache"):
                    return raw
                return parse_property(raw)
        return None

    # Verify the current source status first. The share endpoint remains the
    # fallback for older published records that are absent from the list API.
    data = _property_api_get({"code": code_str, "limit": 100})

    if data.get("status"):

        lst = _normalize_prop_list(data)
        matching = [raw for raw in lst if str(raw.get("code", "")).strip() == code_str]
        if matching:
            target = [raw for raw in matching if _is_published_property(raw)]
            _db_cache_set({"code": code_str}, 1, 100, {"status": True, "list": target})
            if target:
                return parse_property(target[0])
            return None

        # An empty filtered response is not treated as unpublished because the
        # source list endpoint has historically ignored the code filter.

    share = fetch_property_from_share(code_str)
    if share:
        share["__normalized_cache"] = True
        _db_cache_set({"code": code_str}, 1, 100, {"status": True, "list": [share]})
        return share

    return None





# ============================================================

#  Parse

# ============================================================



def parse_property(raw: dict) -> dict:

    if not raw:

        return {}

    rental = raw.get("isRental", False)



    def _label(value, default=""):
        if isinstance(value, dict):
            for key in ("name", "title", "label", "value", "text", "code"):
                if value.get(key) not in (None, ""):
                    return str(value[key])
            return default
        if isinstance(value, list):
            values = [_label(item) for item in value]
            return "، ".join(item for item in values if item)
        return str(value) if value not in (None, "") else default

    # The live list endpoint returns nested objects for property and trade
    # type.  Keep their labels instead of silently dropping them.
    ptype = _label(raw.get("propertyType"))
    if not ptype and isinstance(raw.get("inputs"), dict):
        ptype = _label(raw["inputs"].get("propertyTypeName"))



    # inputs

    inputs = raw.get("inputs") or {}



    def _get(key, default=""):

        if key in inputs:

            v = inputs[key]

            if isinstance(v, list):

                return "، ".join(str(x) for x in v)

            return str(v) if v is not None else default

        if key in raw:

            v = raw[key]

            if isinstance(v, list):

                return "، ".join(str(x) for x in v)

            return str(v) if v is not None else default

        return default



    p = {

        "code": raw.get("code"),

        "title": raw.get("title", ""),

        "city": _label(raw.get("city")),

        "area": _label(raw.get("area")),

        "space": raw.get("space"),

        "is_rental": rental,

        "images": _normalize_property_images(raw.get("images", [])),

        "publication_status": _property_status_name(raw),

        "is_published": _is_published_property(raw),

        "realtor": raw.get("relatedRealtor", ""),

        "link": raw.get("link", ""),

        "full_link": f"{SITE_BASE}/p/{raw.get('code', '')}",

        "ptype": ptype,

        "trade_type": _label(raw.get("tradeType")),

        "price_per_meter": raw.get("pricePerMeter"),

        "raw": raw,

        "floor": _get("floor"),

        "rooms": _get("rooms"),

        "total_floors": _get("totalFloors"),

        "units_per_floor": _get("unitsPerFloor"),

        "year": _get("year"),

        "direction": _get("direction"),

        "build_type": _get("buildType"),

        "doc_type": _get("docType"),

        "land_area": _get("landArea"),

        "plot_width": _get("plotWidth"),

        "passage": _get("passage"),

        "basement_area": _get("basementArea"),

        "height": _get("height"),

        "front_length": _get("frontLength"),

        "amenities": _get("amenities"),

    }

    if rental:

        p["deposit"] = raw.get("deposite_price", 0)

        p["rent"] = raw.get("rent_price", 0)

        p["price"] = None

    else:

        p["price"] = raw.get("totalPrice", 0)

        p["deposit"] = None

        p["rent"] = None

    return p





# ============================================================

#  ✅ Enrich — از share/by-code template

# ============================================================



def _extract_from_template(template: str) -> dict:

    """استخراج جزئیات از template متنی share/by-code."""

    import re as _re



    result = {}



    def _search(pattern, default=""):

        m = _re.search(pattern, template)

        return m.group(1).strip() if m else default



    # متراژ

    space = _search(r"متراژ:\s\*([\d۰-۹]+)")

    if space:

        result["space"] = _fa_to_en_digits(space)



    # متراژ کف

    v = _search(r"متراژ کف:\s\*([\d۰-۹]+)")

    if v:

        result["floor_area"] = _fa_to_en_digits(v)



    # متراژ بالکن

    v = _search(r"متراژ بالکن:\s\*([\d۰-۹]+)")

    if v:

        result["balcony_area"] = _fa_to_en_digits(v)



    # متراژ زیرزمین

    v = _search(r"متراژ زیر ?زمین:\s\*([\d۰-۹]+)")

    if v:

        result["basement_area"] = _fa_to_en_digits(v)



    # ارتفاع مغازه

    v = _search(r"ارتفاع مغازه:\s\*([\d۰-۹]+)")

    if v:

        result["height"] = _fa_to_en_digits(v)



    # طول دهنه

    v = _search(r"طول دهنه:\s\*([\d۰-۹]+)")

    if v:

        result["front_length"] = _fa_to_en_digits(v)



    # متراژ گذر

    v = _search(r"متراژ گذر:\s\*([\d۰-۹]+)")

    if v:

        result["passage"] = _fa_to_en_digits(v)



    # سال ساخت

    v = _search(r"سال ساخت:\s\*([\d۰-۹]+)")

    if v:

        result["year"] = _fa_to_en_digits(v)



    # نوع سند

    v = _search(r"نوع سند:\s\*([^\n|🔸]+)")

    if v:

        result["doc_type"] = v.strip()



    # طبقه

    v = _search(r"طبقه:\s\*([^\n|🔸]+)")

    if v:

        result["floor"] = v.strip()



    # تعداد اتاق

    v = _search(r"تعداد اتاق:\s\*([^\n|🔸]+)")

    if v:

        result["rooms"] = v.strip()



    # کل طبقات

    v = _search(r"کل طبقات:\s\*([^\n|🔸]+)")

    if v:

        result["total_floors"] = v.strip()



    # واحد در طبقه

    v = _search(r"تعداد واحد در طبقه:\s\*([^\n|🔸]+)")

    if v:

        result["units_per_floor"] = v.strip()



    # موقعیت

    v = _search(r"موقعیت:\s\*([^\n|🔸]+)")

    if v:

        result["direction"] = v.strip()



    # نوع ساخت

    v = _search(r"نوع ساخت:\s\*([^\n|🔸]+)")

    if v:

        result["build_type"] = v.strip()



    # متراژ زمین

    v = _search(r"متراژ زمین:\s\*([\d۰-۹]+)")

    if v:

        result["land_area"] = _fa_to_en_digits(v)



    # عرض قطعه

    v = _search(r"عرض قطعه:\s\*([\d۰-۹]+)")

    if v:

        result["plot_width"] = _fa_to_en_digits(v)



    # امکانات (هر چیزی که «دارد»)

    amenities = _re.findall(r"🔸\s\*([^:\n]+):\s\*دارد", template)

    if amenities:

        result["amenities"] = "، ".join(a.strip() for a in amenities)



    return result


def fetch_analytics_observation(code: str, source: dict) -> dict:
    """Read-only bounded analytics lane for the SAME approved listing endpoint.

    No bot cache, metric, image/HTML, Share, retry loop or source mutation.
    Only independent analytics children call this; interactive paths are unchanged.
    """
    from datetime import datetime, timezone
    from intelligence.source import SourceError
    maximum = 524288
    try:
        with requests.get(str(source["api_base_url"]).rstrip("/") + "/properties/list",
                          params={"code":str(code),"page":1,"limit":100}, headers=HEADERS,
                          proxies=NO_PROXY, timeout=(2,5), stream=True, allow_redirects=False) as response:
            if response.status_code == 429:
                try: after = float(response.headers.get("Retry-After",60))
                except (TypeError,ValueError): after = 60
                raise SourceError("rate_limited",retry_after=after)
            if response.status_code != 200:
                raise SourceError("source_http",retryable=response.status_code>=500)
            chunks, count = [], 0
            for chunk in response.iter_content(chunk_size=16384):
                count += len(chunk)
                if count > maximum: raise SourceError("payload_limit",retryable=False)
                chunks.append(chunk)
            try: payload = json.loads(b"".join(chunks))
            except (ValueError,UnicodeDecodeError): raise SourceError("invalid_response") from None
            if not isinstance(payload,dict) or not payload.get("status"):
                raise SourceError("source_unavailable")
            container=payload.get("data")
            if not isinstance(container,(dict,list)) or isinstance(container,dict) and "list" not in container:
                raise SourceError("partial_response")
            rows = _normalize_prop_list(payload)
            if not isinstance(rows,list): raise SourceError("invalid_response")
            target = next((row for row in rows if isinstance(row,dict) and str(row.get("code","")).strip()==str(code)),None)
            return {"status":"observed" if target is not None else "not_observed", "raw":target,
                    "observed_at":datetime.now(timezone.utc).isoformat()}
    except requests.Timeout:
        raise SourceError("api_timeout") from None
    except requests.RequestException:
        raise SourceError("api_transport") from None





def enrich_property(prop: dict) -> dict:

    """افزودن جزئیات کامل به prop با share/by-code."""

    code = prop.get("code")

    if not code:

        return prop



    # اگر قبلاً enrich شده، دوباره نکن

    if prop.get("_enriched"):

        return prop



    try:

        from .share_api import fetch_share_template

        template = fetch_share_template(str(code))

    except Exception as e:

        log("ENRICH", f"share fetch failed for {code}: {e}")

        return prop



    if not template:

        log("ENRICH", f"no template for {code}")

        return prop



    # استخراج

    try:

        details = _extract_from_template(template)

        for k, v in details.items():

            if v:

                prop[k] = v

        prop["_enriched"] = True

        log("ENRICH", f"code {code}: {len(details)} fields extracted")

    except Exception as e:

        log("ENRICH", f"extract failed for {code}: {e}")



    return prop





# ============================================================

#  Fallback (اگر جایی صدا زده شد)

# ============================================================



def fetch_property_detail(property_id: str) -> dict:

    """(deprecated) — از share/by-code استفاده کن."""

    return {}


# ---------------------------------------------------------------------------
# Versioned per-bot source/cache facade.
# Kept at the end so legacy callers keep their public function names while
# using the same source snapshot for search, code lookup and gallery loading.
# ---------------------------------------------------------------------------

def _stamp_source_rows_v2(rows: list, source: dict) -> list:
    source_id, source_version = _source_identity(source)
    stamped = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = copy.deepcopy(row)
        item["__source_id"] = source_id
        item["__source_version"] = source_version
        item["__source_config"] = {
            "source_id": source_id,
            "source_version": source_version,
            "api_base_url": source.get("api_base_url"),
            "site_base": source.get("site_base"),
            "share_api": source.get("share_api"),
            "image_ttl_seconds": source.get("image_ttl_seconds"),
            "cache_generation": source.get("cache_generation", "0"),
        }
        stamped.append(item)
    return stamped


def fetch_properties(filters: dict, page=1, limit=24, source: dict | None = None) -> dict:
    current = source or _source_snapshot()
    normalized_filters = dict(filters or {})
    cache_key = _property_cache_key(normalized_filters, page, limit, source=current, operation="search")
    ttl = int(current.get("search_ttl_seconds") or _PROPERTY_DB_CACHE_TTL_SECONDS)
    cached = _property_cache_get(cache_key, ttl_seconds=ttl)
    if cached is not None:
        _record_metric(current, "search", hit=1)
        with _PROPERTY_CACHE_LOCK:
            pagination = copy.deepcopy(_PROPERTY_CACHE_PAGINATION.get(cache_key))
        if not isinstance(pagination, dict):
            pagination = _property_pagination({}, page=page, limit=limit, row_count=len(cached))
        return {"status": True, "list": cached, "cache": "memory", "pagination": pagination}
    database_cached = _db_cache_get(normalized_filters, page, limit, source=current, operation="search")
    if database_cached is not None:
        rows = _stamp_source_rows_v2(database_cached.get("list", []), current)
        _property_cache_set(cache_key, rows, database_cached.get("pagination"))
        _record_metric(current, "search", hit=1)
        pagination = database_cached.get("pagination") or _property_pagination(
            {}, page=page, limit=limit, row_count=len(rows))
        return {"status": True, "list": rows, "cache": "database", "pagination": pagination}
    _record_metric(current, "search", miss=1, source_call=1)

    if _mock_data_enabled():
        sample = [
            {"code": "TEST-1001", "title": "آپارتمان آزمایشی مرکز شهر", "space": 100, "totalPrice": 3500000000, "isRental": False, "images": [], "city": {"name": "تبریز"}, "area": {"name": "مرکز شهر"}, "propertyType": "آپارتمان", "inputs": {"rooms": "۲"}, "isPublished": True},
            {"code": "TEST-1002", "title": "خانه آزمایشی ولیعصر", "space": 140, "totalPrice": 5200000000, "isRental": False, "images": [], "city": {"name": "تبریز"}, "area": {"name": "ولیعصر"}, "propertyType": "خانه", "inputs": {"rooms": "۳"}, "isPublished": True},
        ]
        rows = _stamp_source_rows_v2(sample if page == 1 else [], current)
        result = {"status": True, "list": rows,
                  "pagination": _property_pagination({}, page=page,
                                                       limit=limit, row_count=len(rows))}
    else:
        params = {"page": page, "limit": limit}
        params.update(normalized_filters)
        data = _property_api_get(params, source=current)
        if not data.get("status"):
            _record_metric(current, "search", error="source_unavailable")
            return {"status": False, "list": [], "source_unavailable": True}
        published = [raw for raw in _normalize_prop_list(data) if _is_published_property(raw)]
        rows = _stamp_source_rows_v2(published, current)
        result = {"status": True, "list": rows,
                  "pagination": _property_pagination(data, page=page,
                                                       limit=limit, row_count=len(rows))}
    _property_cache_set(cache_key, result["list"], result["pagination"])
    _db_cache_set(normalized_filters, page, limit, result, source=current, operation="search")
    return result


def _versioned_image_cache_key(code: str, source: dict) -> str:
    source_id, source_version = _source_identity(source)
    generation = str(source.get("cache_generation") or "0")
    context = _cache_context("image", code, source)
    # Earlier HTML cache entries were global-regex galleries without a
    # provable listing association. Keep the files, but never reuse those rows.
    return f"gallery-v3:{context['bot_id']}:{context['environment']}:{source_id}:{source_version}:{generation}:{str(code).strip()}"


def _cached_images_v2(code: str, source: dict) -> list:
    _load_image_url_cache()
    key = _versioned_image_cache_key(code, source)
    with _IMAGE_URL_CACHE_LOCK:
        value = _IMAGE_URL_CACHE.get(key)
        if not isinstance(value, dict):
            return []
        try:
            expires_at = datetime.fromisoformat(str(value.get("expires_at")).replace("Z", "+00:00"))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                return []
        except (TypeError, ValueError):
            return []
        return _normalize_property_images(value.get("images", []))


def _cache_images_v2(code: str, images: list, source: dict, property_expires_at: str | None = None) -> None:
    _load_image_url_cache()
    key = _versioned_image_cache_key(code, source)
    ttl = int(source.get("image_ttl_seconds") or 300)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(1, ttl))
    if property_expires_at:
        try:
            property_end = datetime.fromisoformat(str(property_expires_at).replace("Z", "+00:00"))
            if property_end.tzinfo is None:
                property_end = property_end.replace(tzinfo=timezone.utc)
            expires_at = min(expires_at, property_end)
        except (TypeError, ValueError):
            pass
    with _IMAGE_URL_CACHE_LOCK:
        _IMAGE_URL_CACHE[key] = {"images": _normalize_property_images(images), "expires_at": expires_at.isoformat()}
        max_entries = int(source.get("image_max_entries") or 512)
        if len(_IMAGE_URL_CACHE) > max_entries:
            removable = sorted(
                _IMAGE_URL_CACHE.items(),
                key=lambda item: str(item[1].get("expires_at", "")) if isinstance(item[1], dict) else "",
            )
            for old_key, _old_value in removable[: max(1, len(_IMAGE_URL_CACHE) - max_entries)]:
                _IMAGE_URL_CACHE.pop(old_key, None)
        try:
            path = _image_url_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(_IMAGE_URL_CACHE, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def _code_bound_page_images(html: str, code: str) -> list:
    """Read the existing page's structured listing, never global image tags.

    Related listings may also be present in the page. A global URL regex
    cannot prove image ownership, even when an isPublished marker exists.
    """
    from html import unescape
    import re
    decoder = json.JSONDecoder()
    text = unescape(html[:2_000_000]).replace('\\"', '"')
    starts = (match.start() for match in re.finditer(r"\{", text))
    for offset, start in enumerate(starts):
        if offset >= 2000:
            break
        try:
            raw, _ = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if (isinstance(raw, dict) and str(raw.get("code", "")) == str(code)
                and _is_published_property(raw)):
            return _normalize_property_images(raw.get("images", []))
    return []


def fetch_images_from_html(code: str, source: dict | None = None) -> list:
    import re as _re
    from urllib.parse import urljoin

    current = source or _source_snapshot()
    code_str = str(code).strip()
    url = f"{str(current.get('site_base') or SITE_BASE).rstrip('/')}/p/{code_str}"
    try:
        response = requests.get(url, timeout=(4, 10), headers=HEADERS, proxies=NO_PROXY)
        if response.status_code != 200:
            return []
        html = response.text
    except Exception as exc:
        log("IMG", f"html fetch failed ({type(exc).__name__})")
        return []
    published_match = _re.search(r'\\?"isPublished\\?"\s*:\s*(true|false)', html, _re.IGNORECASE)
    if not published_match or published_match.group(1).lower() != "true":
        return []
    return _code_bound_page_images(html, code_str)


def fetch_images_by_code(
    code: str,
    allow_api: bool = True,
    source: dict | None = None,
    return_status: bool = False,
    force_refresh: bool = False,
) -> list | tuple[list, str]:
    """Return only the published property's gallery.

    ``return_status=True`` lets callers distinguish a real empty gallery from
    a temporary source failure, so a failed download is never cached as an
    ad that permanently has no photos.
    """
    def done(images: list, status: str):
        return (images, status) if return_status else images

    current = source or _source_snapshot()
    code_str = str(code).strip()
    cached = None if force_refresh else _cached_images_v2(code_str, current)
    if cached:
        _record_metric(current, "image", hit=1)
        return done(cached, "ok")
    _record_metric(current, "image", miss=1)
    # Prefer the authorized, exact-code API. The summary carried by a search
    # result is not proof that its gallery is complete. Never scan other codes.
    data = _property_api_get({"code": code_str, "limit": 100}, source=current) if allow_api else {}
    if data.get("status"):
        for raw in _normalize_prop_list(data):
            if str(raw.get("code", "")).strip() != code_str or not _is_published_property(raw):
                continue
            images = _normalize_property_images(raw.get("images", []))
            if images:
                expiry = next((raw.get(key) for key in ("expiresAt", "expirationDate", "expiredAt", "validUntil") if raw.get(key)), None)
                _cache_images_v2(code_str, images, current, expiry)
                return done(images, "ok")
    # Re-normalize connector output defensively; a future connector may
    # return raw gallery entries instead of the current HTML adapter's
    # already-normalized shape.
    public_images = _normalize_property_images(
        fetch_images_from_html(code_str, source=current)
    )
    if public_images:
        _cache_images_v2(code_str, public_images, current)
        return done(public_images, "ok")
    if not allow_api:
        return done([], "empty")
    # A code lookup is already an exact query.  Repeating the same request
    # with smaller limits only multiplied latency when the source returned a
    # published summary without its gallery.
    if not data.get("status"):
        _record_metric(current, "image", error="source_unavailable")
        return done([], "error")
    return done([], "empty")


def fetch_property_from_share(code: str, source: dict | None = None) -> Optional[dict]:
    current = source or _source_snapshot()
    code_str = str(code).strip()
    try:
        from .share_api import fetch_share_template
        template = fetch_share_template(code_str, source=current)
    except Exception:
        template = None
    if not template:
        return None
    # The share endpoint is a published representation.  Text enrichment is
    # intentionally kept compatible with the old parser; gallery loading uses
    # the same source snapshot as the code lookup.
    prop = {"code": code_str, "title": "", "city": "", "area": "", "space": None,
            "is_rental": False, "images": [], "realtor": "", "link": f"/p/{code_str}",
            "full_link": f"{str(current.get('site_base') or SITE_BASE).rstrip('/')}/p/{code_str}",
            "price": None, "deposit": None, "rent": None, "template_only": True,
            "publication_status": "published", "is_published": True,
            "publication_source": "share_api", "__source_id": current.get("source_id"),
            "__source_version": current.get("source_version"), "__source_config": current}
    images = fetch_images_by_code(code_str, allow_api=False, source=current)
    if images:
        prop["images"] = images
        prop["template_only"] = False
    return prop


def _try_info_property(code_str: str, current: dict) -> Optional[dict]:
    """Unified Engine public-info details (Phase 3/15), legacy-shaped.

    Returns None on any miss/error so the established list/Share path below
    remains the fallback; a found result is converted to the exact legacy
    ``parse_property`` shape plus additive unified fields.
    """
    try:
        from core.property_engine import (
            AccessContext, get_default_engine, to_legacy_dict,
        )
        engine = get_default_engine()
        if not engine.enabled:
            return None
        result = engine.get_details(
            code_str, AccessContext(consumer="bale_bot",
                                    bot_id=str(current.get("__cache_bot_id") or _runtime_bot_id() or "unbound")),
            source=current)
        if result.status != "found" or result.property is None:
            return None
        # Only structured provider payloads replace the legacy path here;
        # a Share-template-only result keeps the established template parser.
        if result.property.source_kind not in {"info", "list"}:
            return None
        legacy = to_legacy_dict(result.property)
        legacy["raw"] = result.property.raw
        legacy["link"] = f"/p/{code_str}"
        legacy["full_link"] = f"{str(current.get('site_base') or SITE_BASE).rstrip('/')}/p/{code_str}"
        legacy["__source_id"] = current.get("source_id")
        legacy["__source_version"] = current.get("source_version")
        legacy["__source_config"] = {
            "source_id": current.get("source_id"),
            "source_version": current.get("source_version"),
            "api_base_url": current.get("api_base_url"),
            "site_base": current.get("site_base"),
            "share_api": current.get("share_api"),
            "image_ttl_seconds": current.get("image_ttl_seconds"),
            "cache_generation": current.get("cache_generation", "0"),
        }
        return legacy
    except Exception:
        return None


def fetch_property_by_code(code: str, source: dict | None = None, *, force_refresh: bool = False) -> Optional[dict]:
    current = source or _source_snapshot()
    code_str = str(code).strip()
    cache_key = _property_cache_key({"code": code_str}, 1, 100, source=current, operation="code")
    memory_cached = None if force_refresh else _property_cache_get(cache_key, ttl_seconds=int(current.get("code_ttl_seconds") or 60))
    if memory_cached is not None:
        _record_metric(current, "code", hit=1)
        for raw in memory_cached:
            if str(raw.get("code", "")).strip() == code_str and _is_published_property(raw):
                return parse_property(raw)
        return None
    if _mock_data_enabled():
        for item in fetch_properties({}, page=1, source=current).get("list", []):
            if str(item.get("code", "")).lower() == code_str.lower():
                return parse_property(item)
        return None
    cached = None if force_refresh else _db_cache_get({"code": code_str}, 1, 100, source=current, operation="code")
    if cached is not None:
        _record_metric(current, "code", hit=1)
        for raw in cached.get("list", []):
            if str(raw.get("code", "")).strip() == code_str and _is_published_property(raw):
                _property_cache_set(cache_key, cached.get("list", []))
                return parse_property(raw)
        _property_cache_set(cache_key, [])
        return None
    info_prop = None if force_refresh else _try_info_property(code_str, current)
    if info_prop is not None:
        return info_prop
    _record_metric(current, "code", miss=1, source_call=1)
    data = _property_api_get({"code": code_str, "limit": 100}, source=current)
    if data.get("status"):
        matching = [raw for raw in _normalize_prop_list(data) if str(raw.get("code", "")).strip() == code_str]
        if matching:
            target = [raw for raw in matching if _is_published_property(raw)]
            if target and not _normalize_property_images(target[0].get("images", [])):
                gallery, gallery_status = fetch_images_by_code(
                    code_str,
                    allow_api=True,
                    source=current,
                    return_status=True,
                )
                if gallery:
                    target[0] = copy.deepcopy(target[0])
                    target[0]["images"] = gallery
                elif gallery_status == "error":
                    _record_metric(current, "code", error="gallery_unavailable")
                    return {"source_unavailable": True, "code": code_str}
            result = {"status": True, "list": _stamp_source_rows_v2(target, current)}
            _property_cache_set(cache_key, result["list"])
            _db_cache_set({"code": code_str}, 1, 100, result, source=current, operation="code")
            return parse_property(target[0]) if target else None
    else:
        _record_metric(current, "code", error="source_unavailable")
        # Keep transport/source failure distinguishable from a valid empty
        # lookup.  Flows can show a retry message instead of a false
        # "property not found" response.
        return {"source_unavailable": True, "code": code_str}
    if force_refresh:
        return None
    share = fetch_property_from_share(code_str, source=current)
    if share:
        _property_cache_set(cache_key, [share])
        _db_cache_set({"code": code_str}, 1, 100, {"status": True, "list": [share]}, source=current, operation="code")
        return share
    return None


_legacy_parse_property = parse_property


def parse_property(raw: dict) -> dict:
    from core.property_timestamps import source_timestamps

    result = _legacy_parse_property(raw)
    result.update(source_timestamps(raw if isinstance(raw, dict) else {}))
    if isinstance(raw, dict):
        source = _source_snapshot()
        result["__source_id"] = raw.get("__source_id") or source.get("source_id")
        result["__source_version"] = raw.get("__source_version") or source.get("source_version")
        result["__source_config"] = raw.get("__source_config") or {
            "source_id": result["__source_id"],
            "source_version": result["__source_version"],
            "api_base_url": source.get("api_base_url"),
            "site_base": source.get("site_base"),
            "share_api": source.get("share_api"),
            "image_ttl_seconds": source.get("image_ttl_seconds"),
            "cache_generation": source.get("cache_generation", "0"),
        }
        code = str(result.get("code") or raw.get("code") or "").strip()
        if code:
            result["full_link"] = f"{str(source.get('site_base') or SITE_BASE).rstrip('/')}/p/{code}"
        # Unified Property Engine (additive only): dynamic attributes,
        # independent building/trade dimensions and description. Legacy keys
        # above are unchanged; failures here never break the Bale/MCP shape.
        try:
            from core.property_engine import (
                get_default_engine, normalize_property, to_legacy_dict,
            )
            if get_default_engine().enabled:
                unified = to_legacy_dict(normalize_property(raw, source_kind="list"))
                for key in ("building_type", "category_id", "trade_type_code",
                            "details", "description", "hide_price"):
                    if key not in result and unified.get(key) not in (None, "", []):
                        result[key] = unified[key]
                if not result.get("amenities") and unified.get("amenities"):
                    result["amenities"] = unified["amenities"]
                # Legacy scalar keys use camelCase input names the provider
                # does not send (direction/totalFloors/...); fill only empty
                # legacy values from the normalized attributes (side,
                # floor_whole, unit, construct_type, sanad, ...).
                for key in ("floor", "rooms", "total_floors", "units_per_floor",
                            "year", "direction", "build_type", "doc_type"):
                    if not result.get(key) and unified.get(key) not in (None, ""):
                        result[key] = unified[key]
        except Exception:
            pass
    return result
