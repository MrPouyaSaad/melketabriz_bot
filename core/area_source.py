"""Load and resolve top-level property areas from the active source of one bot.

The source endpoint returns records similar to:

    {
        "_id": "...",
        "name": "...",
        "lines": [...]
    }

Only top-level areas are exposed as searchable source areas. The nested
``lines`` collection is not flattened because support for passing line IDs
to the property-search endpoint has not been verified.

This module provides:

- source loading with memory and persisted snapshot caching
- safe stale-snapshot fallback
- Persian area-name normalization
- exact, ambiguity-safe name-to-ID resolution
- source-area ID validation

Area matching is exact after normalization. It never uses substring or fuzzy
matching, so names such as «ولیعصر»، «ولیعصر جنوبی» and «ولیعصر ۲» remain
separate.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from .property_sources import read_source_config, source_config_path
from .settings import BASE_DIR, LOCAL_MINIAPP_MOCKS


_AREAS_CACHE_TTL_SECONDS = 6 * 60 * 60
_AREAS_PAGE_SIZE = 50
_AREAS_MAX_PAGES = 20
_AREAS_TIMEOUT = (5, 12)

_AREAS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.melketabriz.com/",
}

_NO_PROXY = {
    "http": None,
    "https": None,
}

_LOCAL_MOCK_AREAS = [
    {
        "id": "local-centre",
        "name": "مرکز شهر",
    },
    {
        "id": "local-valiasr",
        "name": "ولیعصر",
    },
    {
        "id": "local-roshdieh",
        "name": "رشدیه",
    },
]

_CACHE_LOCK = threading.RLock()

_CACHE: dict[
    tuple[str, str, str, str],
    tuple[float, list[dict[str, str]], str],
] = {}


_PERSIAN_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


class AreaSourceError(RuntimeError):
    """A safe, user-facing error while loading or resolving source areas."""

    def __init__(
        self,
        reason: str = "unavailable",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        allowed_reasons = {
            "timeout",
            "unavailable",
            "invalid",
            "unknown_area",
            "ambiguous_area",
            "stale",
        }

        self.reason = (
            reason
            if reason in allowed_reasons
            else "unavailable"
        )

        self.details = details or {}

        super().__init__(self.reason)

    @property
    def public_message(self) -> str:
        if self.reason == "timeout":
            return (
                "منبع مناطق پاسخ نداد؛ چند لحظه بعد دوباره تلاش کنید."
            )

        if self.reason == "invalid":
            return (
                "پاسخ منبع مناطق قابل تشخیص نیست؛ "
                "فهرست مناطق فعلاً در دسترس نیست."
            )

        if self.reason == "unknown_area":
            return (
                "نام این محله در فهرست مناطق قابل جست‌وجو پیدا نشد."
            )

        if self.reason == "ambiguous_area":
            return (
                "نام این محله چند تطبیق دارد؛ "
                "لطفاً نام دقیق‌تر محله را انتخاب کنید."
            )

        if self.reason == "stale":
            return (
                "فهرست مناطق از آخرین نسخهٔ معتبر خوانده شده و "
                "ممکن است به‌روز نباشد."
            )

        return (
            "فهرست مناطق منبع فعلاً در دسترس نیست؛ "
            "چند لحظه بعد دوباره تلاش کنید."
        )


def datetime_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if stamp.tzinfo:
            return stamp

        return stamp.replace(tzinfo=timezone.utc)

    except (TypeError, ValueError):
        return None


def normalize_area_name(value: object) -> str:
    """Return a comparison-safe Persian area name.

    Normalization rules:

    - Arabic ي/ك are converted to Persian ی/ک.
    - Persian and Arabic digits are converted to ASCII digits.
    - zero-width and directional formatting characters are removed.
    - half-spaces and repeated whitespace become one normal space.
    - common punctuation around names is removed.
    - known spelling variants are normalized.
    - distinct source areas are not merged.

    Examples:

        ولی عصر        -> ولیعصر
        ولی‌عصر        -> ولیعصر
        ولیعصر ۲       -> ولیعصر 2
        ایل گلی        -> ائل گلی
        ائل‌گلی        -> ائل گلی
        رجایی‌شهر      -> رجایی شهر
        ۳۵ متری سینا   -> 35 متری سینا
    """
    text = unicodedata.normalize(
        "NFKC",
        str(value or ""),
    )

    text = text.translate(_PERSIAN_DIGITS)

    replacements = {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ۀ": "ه",
        "ة": "ه",
        "\u200c": " ",
        "\u200d": " ",
        "\u200e": " ",
        "\u200f": " ",
        "\u202a": " ",
        "\u202b": " ",
        "\u202c": " ",
        "\u2066": " ",
        "\u2067": " ",
        "\u2068": " ",
        "\u2069": " ",
    }

    for source, target in replacements.items():
        text = text.replace(source, target)

    text = text.strip().lower()

    text = re.sub(
        r"[!؟?.,،؛;:()\[\]{}\"'«»]+",
        " ",
        text,
    )

    text = re.sub(
        r"[_/\\|]+",
        " ",
        text,
    )

    text = re.sub(
        r"\s*[-–—]\s*",
        " ",
        text,
    )

    text = re.sub(
        r"\s+",
        " ",
        text,
    ).strip()

    phrase_replacements = (
        ("ولی عصر", "ولیعصر"),
        ("ولی امر", "ولی‌امر"),
        ("ایل گلی", "ائل گلی"),
        ("ائلگلی", "ائل گلی"),
        ("رجایی شهر", "رجایی‌شهر"),
        ("باغ میشه", "باغمیشه"),
        ("میر داماد", "میرداماد"),
        ("مرز داران", "مرزداران"),
        ("زعفرانیه تبریز", "زعفرانیه"),
    )

    for source, target in phrase_replacements:
        text = text.replace(source, target)

    # Run whitespace normalization once more because phrase replacements
    # may contain a half-space.
    text = text.replace("\u200c", " ")
    text = re.sub(r"\s+", " ", text).strip()

    return text


def _areas_endpoint(api_base_url: str) -> str:
    """Use the endpoint from the legacy implementation, not a guessed URL."""
    base = str(api_base_url or "").strip().rstrip("/")

    if not base:
        raise AreaSourceError("unavailable")

    marker = "/properties/"

    if marker in base:
        base = base.split(marker, 1)[0]

    return base + "/areas/list/with-search"


def _cache_key(
    bot_id: str,
    source: dict[str, Any],
) -> tuple[str, str, str, str]:
    return (
        str(bot_id),
        str(source.get("source_id") or ""),
        str(source.get("source_version") or ""),
        str(source.get("api_base_url") or ""),
    )


def _snapshot_path(
    bot_id: str,
    source: dict[str, Any],
) -> Path:
    safe_bot = "".join(
        char
        for char in str(bot_id)
        if char.isalnum() or char in "_-"
    ) or "unbound"

    source_key = hashlib.sha256(
        (
            f"{source.get('source_id', '')}:"
            f"{source.get('source_version', '')}"
        ).encode("utf-8")
    ).hexdigest()[:16]

    return (
        BASE_DIR
        / "runtime_data"
        / safe_bot
        / "areas"
        / f"snapshot-{source_key}.json"
    )


def _read_snapshot(
    bot_id: str,
    source: dict[str, Any],
) -> tuple[list[dict[str, str]], str] | None:
    path = _snapshot_path(bot_id, source)

    try:
        value = json.loads(
            path.read_text(encoding="utf-8")
        )

        areas = (
            value.get("areas")
            if isinstance(value, dict)
            else None
        )

        if isinstance(areas, list) and areas:
            normalized = _normalize_regions(areas)
            stamp = str(value.get("saved_at") or "")

            if normalized:
                return normalized, stamp

    except (OSError, ValueError, TypeError):
        return None

    return None


def _write_snapshot(
    bot_id: str,
    source: dict[str, Any],
    areas: list[dict[str, str]],
    saved_at: str,
) -> None:
    path = _snapshot_path(bot_id, source)
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary = path.with_suffix(
        f".{os.getpid()}.part"
    )

    try:
        temporary.write_text(
            json.dumps(
                {
                    "source_id": str(
                        source.get("source_id") or ""
                    ),
                    "source_version": str(
                        source.get("source_version") or ""
                    ),
                    "saved_at": saved_at,
                    "areas": areas,
                },
                ensure_ascii=False,
            ),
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

    This is a bootstrap fallback, not a reconstructed ``areas.json`` file.
    It is normalized and persisted under the per-bot/source snapshot path
    after the first source outage.
    """
    try:
        result = subprocess.run(
            [
                "git",
                "show",
                "ca4ff76:areas.json",
            ],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=4,
            check=False,
        )

        if result.returncode != 0:
            return []

        payload = json.loads(result.stdout)

        rows = (
            payload.get("data", {}).get("list", [])
            if isinstance(payload, dict)
            else []
        )

        return rows if isinstance(rows, list) else []

    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
    ):
        return []


def _page_rows(
    source: dict[str, Any],
    page: int,
) -> list[dict[str, Any]]:
    try:
        response = requests.get(
            _areas_endpoint(
                str(source.get("api_base_url") or "")
            ),
            params={
                "page": page,
                "limit": _AREAS_PAGE_SIZE,
            },
            headers=_AREAS_HEADERS,
            timeout=_AREAS_TIMEOUT,
            proxies=_NO_PROXY,
        )

        response.raise_for_status()
        payload = response.json()

    except requests.Timeout as exc:
        raise AreaSourceError("timeout") from exc

    except (
        requests.RequestException,
        ValueError,
    ) as exc:
        raise AreaSourceError("unavailable") from exc

    if (
        not isinstance(payload, dict)
        or payload.get("status") is not True
    ):
        raise AreaSourceError("invalid")

    data = payload.get("data")

    rows = (
        data.get("list")
        if isinstance(data, dict)
        else None
    )

    if not isinstance(rows, list):
        raise AreaSourceError("invalid")

    return [
        row
        for row in rows
        if isinstance(row, dict)
    ]


def _normalize_regions(
    rows: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Keep only real top-level source areas.

    Nested ``lines`` are not flattened because it is not yet confirmed that
    their IDs are accepted by the property-search API.
    """
    result: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for row in rows:
        area_id = str(
            row.get("_id")
            or row.get("id")
            or ""
        ).strip()

        name = str(
            row.get("name")
            or ""
        ).strip()

        if not area_id or not name:
            continue

        if area_id in seen_ids:
            continue

        seen_ids.add(area_id)

        result.append({
            "id": area_id,
            "name": name,
        })

    result.sort(
        key=lambda item: normalize_area_name(
            item["name"]
        )
    )

    return result


def _trim_memory_cache() -> None:
    if len(_CACHE) <= 32:
        return

    oldest = min(
        _CACHE,
        key=lambda item: _CACHE[item][0],
    )

    _CACHE.pop(oldest, None)


def load_source_regions(
    bot_id: str,
    *,
    force_refresh: bool = False,
    cached_only: bool = False,
) -> dict[str, Any]:
    """Return source regions for ``bot_id`` using its active source.

    A persisted snapshot may be returned when the upstream source is
    temporarily unavailable. Such a response has ``stale=True`` but still
    contains IDs from a previously valid source response.

    ``cached_only`` never calls the upstream area service. It returns the
    in-memory or persisted snapshot, even when stale, so chat can use one
    consistent local area directory for extraction and resolution.
    """
    if cached_only and force_refresh:
        raise ValueError("cached_only cannot be combined with force_refresh")

    if LOCAL_MINIAPP_MOCKS:
        return {
            "areas": [
                dict(item)
                for item in _LOCAL_MOCK_AREAS
            ],
            "source_id": "local-fixture",
            "source_version": "v1",
            "cached": True,
            "stale": False,
            "last_valid_at": datetime_now_iso(),
            "error": None,
        }

    source = read_source_config(
        source_config_path(bot_id)
    )

    key = _cache_key(bot_id, source)
    now = time.monotonic()

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _CACHE.get(key)

            if cached:
                cached_stamp = _parse_iso(cached[2])
                cached_fresh = bool(
                    cached_stamp
                    and (datetime.now(timezone.utc) - cached_stamp).total_seconds()
                    < _AREAS_CACHE_TTL_SECONDS
                )

                if cached_only or cached_fresh:
                    return {
                        "areas": [dict(item) for item in cached[1]],
                        "source_id": str(source.get("source_id") or ""),
                        "source_version": str(source.get("source_version") or ""),
                        "cached": True,
                        "stale": not cached_fresh,
                        "last_valid_at": cached[2],
                        "error": None,
                    }

        persisted = _read_snapshot(bot_id, source)

        if persisted:
            areas, saved_at = persisted
            saved_stamp = _parse_iso(saved_at)
            fresh_enough = bool(
                saved_stamp
                and (datetime.now(timezone.utc) - saved_stamp).total_seconds()
                < _AREAS_CACHE_TTL_SECONDS
            )

            if cached_only or fresh_enough:
                with _CACHE_LOCK:
                    _CACHE[key] = (now, areas, saved_at)
                    _trim_memory_cache()

                return {
                    "areas": [dict(item) for item in areas],
                    "source_id": str(source.get("source_id") or ""),
                    "source_version": str(source.get("source_version") or ""),
                    "cached": True,
                    "stale": not fresh_enough,
                    "last_valid_at": saved_at,
                    "error": None,
                }

        if cached_only:
            raise AreaSourceError(
                "unavailable",
                details={"cache_only": True},
            )

    try:
        all_rows: list[dict[str, Any]] = []

        for page in range(
            1,
            _AREAS_MAX_PAGES + 1,
        ):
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

        _write_snapshot(
            bot_id,
            source,
            regions,
            saved_at,
        )

        with _CACHE_LOCK:
            _CACHE[key] = (
                now,
                regions,
                saved_at,
            )

            _trim_memory_cache()

        return {
            "areas": [
                dict(item)
                for item in regions
            ],
            "source_id": str(
                source.get("source_id") or ""
            ),
            "source_version": str(
                source.get("source_version") or ""
            ),
            "cached": False,
            "stale": False,
            "last_valid_at": saved_at,
            "error": None,
        }

    except AreaSourceError as exc:
        persisted = _read_snapshot(
            bot_id,
            source,
        )

        if persisted is None:
            seed = _normalize_regions(
                _history_seed()
            )

            if seed:
                persisted = (
                    seed,
                    datetime_now_iso(),
                )

                _write_snapshot(
                    bot_id,
                    source,
                    seed,
                    persisted[1],
                )

        if persisted:
            areas, saved_at = persisted

            with _CACHE_LOCK:
                _CACHE[key] = (
                    now,
                    areas,
                    saved_at,
                )

                _trim_memory_cache()

            return {
                "areas": [
                    dict(item)
                    for item in areas
                ],
                "source_id": str(
                    source.get("source_id") or ""
                ),
                "source_version": str(
                    source.get("source_version") or ""
                ),
                "cached": True,
                "stale": True,
                "last_valid_at": saved_at,
                "error": exc.public_message,
            }

        raise


def area_options_for_bot(
    bot_id: str,
    *,
    force_refresh: bool = False,
    cached_only: bool = False,
) -> dict[str, Any]:
    """Safe API shape for UI and chat.

    Source URLs, credentials and internal configuration are never returned.
    A stale result may still contain a valid last-known area directory.
    """
    try:
        result = load_source_regions(
            bot_id,
            force_refresh=force_refresh,
            cached_only=cached_only,
        )

        return {
            **result,
            "areas": [
                {
                    "id": str(item["id"]),
                    "name": str(item["name"]),
                }
                for item in result.get("areas", [])
                if item.get("id") is not None
                and item.get("name")
            ],
            "error": result.get("error"),
        }

    except AreaSourceError as exc:
        try:
            source = read_source_config(
                source_config_path(bot_id)
            )
        except Exception:
            source = {}

        return {
            "areas": [],
            "source_id": str(
                source.get("source_id") or ""
            ),
            "source_version": str(
                source.get("source_version") or ""
            ),
            "cached": False,
            "stale": False,
            "last_valid_at": None,
            "error": exc.public_message,
        }


def build_area_name_index(
    areas: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    """Build a normalized name index without hiding collisions.

    The value is a list because two source records may normalize to the same
    name. Such a collision must be treated as ambiguous rather than choosing
    an arbitrary area ID.
    """
    index: dict[
        str,
        list[dict[str, str]],
    ] = {}

    for item in areas or []:
        area_id = str(
            item.get("id")
            or item.get("_id")
            or ""
        ).strip()

        name = str(
            item.get("name")
            or ""
        ).strip()

        normalized_name = normalize_area_name(name)

        if (
            not area_id
            or not name
            or not normalized_name
        ):
            continue

        index.setdefault(
            normalized_name,
            [],
        ).append({
            "id": area_id,
            "name": name,
        })

    return index


def resolve_area_names(
    areas: list[dict[str, Any]],
    area_names: list[str],
) -> dict[str, Any]:
    """Resolve customer area names against an already loaded directory.

    Resolution is exact after Persian normalization. Partial and fuzzy
    matching are deliberately prohibited.

    Returned shape:

        {
            "resolved": [
                {
                    "input": "ولی عصر",
                    "id": "...",
                    "name": "ولیعصر"
                }
            ],
            "area_ids": ["..."],
            "unknown": ["..."],
            "ambiguous": [
                {
                    "input": "...",
                    "matches": [...]
                }
            ]
        }
    """
    index = build_area_name_index(areas)

    resolved: list[dict[str, str]] = []
    unknown: list[str] = []
    ambiguous: list[dict[str, Any]] = []
    area_ids: list[str] = []

    seen_inputs: set[str] = set()
    seen_ids: set[str] = set()

    for raw_name in area_names or []:
        input_name = str(raw_name or "").strip()

        if not input_name:
            continue

        normalized_input = normalize_area_name(
            input_name
        )

        if (
            not normalized_input
            or normalized_input in seen_inputs
        ):
            continue

        seen_inputs.add(normalized_input)

        matches = index.get(
            normalized_input,
            [],
        )

        if not matches:
            unknown.append(input_name)
            continue

        unique_matches: list[dict[str, str]] = []
        match_ids: set[str] = set()

        for match in matches:
            if match["id"] in match_ids:
                continue

            match_ids.add(match["id"])
            unique_matches.append(match)

        if len(unique_matches) > 1:
            ambiguous.append({
                "input": input_name,
                "matches": unique_matches,
            })
            continue

        match = unique_matches[0]

        resolved.append({
            "input": input_name,
            "id": match["id"],
            "name": match["name"],
        })

        if match["id"] not in seen_ids:
            seen_ids.add(match["id"])
            area_ids.append(match["id"])

    return {
        "resolved": resolved,
        "area_ids": area_ids,
        "unknown": unknown,
        "ambiguous": ambiguous,
    }


def resolve_source_area_names(
    bot_id: str,
    area_names: list[str],
    *,
    force_refresh: bool = False,
    cached_only: bool = False,
    allow_stale: bool = True,
) -> dict[str, Any]:
    """Resolve customer-written area names against the active source.

    A stale directory can be accepted because it was previously validated
    against the same configured source. The caller may set
    ``allow_stale=False`` for operations that require a live directory.

    This function does not guess. Unknown and ambiguous names are returned
    separately so the chat can ask one short clarification question.
    """
    result = area_options_for_bot(
        bot_id,
        force_refresh=force_refresh,
        cached_only=cached_only,
    )

    areas = result.get("areas", [])

    if not areas:
        raise AreaSourceError(
            "unavailable",
            details={
                "source_error": result.get("error"),
            },
        )

    if result.get("stale") and not allow_stale:
        raise AreaSourceError(
            "stale",
            details={
                "last_valid_at": result.get(
                    "last_valid_at"
                ),
            },
        )

    resolution = resolve_area_names(
        areas,
        area_names,
    )

    return {
        **resolution,
        "source_id": result.get("source_id"),
        "source_version": result.get(
            "source_version"
        ),
        "cached": bool(
            result.get("cached")
        ),
        "stale": bool(
            result.get("stale")
        ),
        "last_valid_at": result.get(
            "last_valid_at"
        ),
        "source_error": result.get("error"),
    }


def source_area_name_map(
    bot_id: str,
    *,
    allow_stale: bool = True,
) -> dict[str, str]:
    """Return ``area_id -> canonical source name``."""
    result = area_options_for_bot(bot_id)

    if not result.get("areas"):
        raise AreaSourceError("unavailable")

    if result.get("stale") and not allow_stale:
        raise AreaSourceError("stale")

    return {
        str(item["id"]): str(item["name"])
        for item in result["areas"]
    }


def validate_source_area_ids(
    bot_id: str,
    area_ids: list[str],
    *,
    allow_stale: bool = True,
) -> list[str]:
    """Validate and de-duplicate IDs against the active source response."""
    normalized = list(
        dict.fromkeys(
            str(item).strip()
            for item in area_ids or []
            if str(item).strip()
        )
    )

    if not normalized:
        return []

    result = area_options_for_bot(bot_id)

    areas = result.get("areas", [])

    if not areas:
        raise AreaSourceError("unavailable")

    if result.get("stale") and not allow_stale:
        raise AreaSourceError("stale")

    valid = {
        str(item["id"])
        for item in areas
    }

    invalid = [
        item
        for item in normalized
        if item not in valid
    ]

    if invalid:
        raise AreaSourceError(
            "invalid",
            details={
                "invalid_area_ids": invalid,
            },
        )

    return normalized
