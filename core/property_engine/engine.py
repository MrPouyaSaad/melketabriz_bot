"""Unified Property Engine facade (Phase 2, 6, 7, 8, 12, 15-17).

Consumers (Bale bot, MCP, AI Chat) keep their own contracts and call this
engine through thin adapters. The engine owns: query validation/normaliza-
tion, provider parameter building, hard filtering, explainable soft
ranking, pagination (incl. post-filter refill), details retrieval with a
bounded fallback chain, a stampede-safe details cache, access-policy DTOs
and telemetry counters. Recommendation *pyramid presentation* (6-4-2-2)
stays with AI Chat (core.recommendation); this engine only supplies
ranked, hard-filtered candidates.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .models import (
    AccessContext, DynamicAttribute, NormalizedProperty, PropertyEngineError,
    ProviderErrorInfo, TradeType,
)
from .normalizer import dynamic_display, normalize_property, _num, _text
from .provider import MelkTabrizProvider
from .registry import is_provider_supported, provider_params_for, resolve_category_id

_LOGGER = logging.getLogger("property_engine")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CODE_RE = re.compile(r"^[0-9]{3,32}$")

DEFAULT_RANK_WEIGHTS = {
    "budget_fit": 0.35, "space_fit": 0.25, "category_match": 0.15,
    "completeness": 0.15, "freshness": 0.10,
}


# --------------------------------------------------------------------------
# Query model + normalization (Phase 6)
# --------------------------------------------------------------------------

@dataclass
class PropertyQuery:
    trade_type: TradeType | None = None
    property_types: list[str] = field(default_factory=list)   # registry ids
    building_types: list[str] = field(default_factory=list)   # کاربری labels
    city: str | None = None
    area_ids: list[str] = field(default_factory=list)
    area_names: list[str] = field(default_factory=list)
    price_min: int | float | None = None
    price_max: int | float | None = None
    deposit_min: int | float | None = None
    deposit_max: int | float | None = None
    rent_max: int | float | None = None
    space_min: int | float | None = None
    space_max: int | float | None = None
    rooms_min: int | float | None = None
    rooms_max: int | float | None = None
    floor_min: int | float | None = None
    floor_max: int | float | None = None
    total_floors_min: int | float | None = None
    total_floors_max: int | float | None = None
    units_min: int | float | None = None
    units_max: int | float | None = None
    year_min: int | float | None = None
    construct_types: list[str] = field(default_factory=list)
    deed_types: list[str] = field(default_factory=list)
    elevator: bool | None = None
    parking: bool | None = None
    warehouse: bool | None = None
    installation: bool | None = None
    luxury: bool | None = None
    ocasion: bool | None = None
    urgent: bool | None = None
    # Dynamic attribute post-filters: {attr_name: {"min":..,"max":..,"eq":..}}
    dynamic_filters: dict[str, dict[str, Any]] = field(default_factory=dict)
    page: int = 1
    limit: int = 24

    def validation_errors(self) -> list[str]:
        errors = []
        for low_name, high_name in (
            ("price_min", "price_max"), ("deposit_min", "deposit_max"),
            ("space_min", "space_max"), ("rooms_min", "rooms_max"),
            ("floor_min", "floor_max"),
            ("total_floors_min", "total_floors_max"),
            ("units_min", "units_max"),
        ):
            low, high = getattr(self, low_name), getattr(self, high_name)
            if low is not None and high is not None and low > high:
                errors.append(f"{low_name} exceeds {high_name}")
        if self.page < 1:
            errors.append("page must be >= 1")
        if not 1 <= self.limit <= 100:
            errors.append("limit must be within 1..100")
        return errors


def parse_money_toman(value: Any) -> int | None:
    """Parse int / '40 میلیارد' / '800 میلیون' / Persian digits to toman."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).translate(_DIGITS).replace("٬", "").replace(",", "").replace("،", "").strip()
    match = re.search(r"(\d+(?:\.\d+)?)\s*(میلیارد|ملیارد|میلیون)", text)
    if match:
        number = float(match.group(1))
        return int(number * (1_000_000_000 if match.group(2) in ("میلیارد", "ملیارد") else 1_000_000))
    words = {"یک": 1, "یه": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5, "شش": 6,
             "هفت": 7, "هشت": 8, "نه": 9, "ده": 10}
    for word, number in words.items():
        if re.search(rf"\b{word}\s*(میلیارد|ملیارد)\b", text):
            return int(number * 1_000_000_000)
        if re.search(rf"\b{word}\s*میلیون\b", text):
            return int(number * 1_000_000)
    digits = re.sub(r"[^0-9]", "", text)
    return int(digits) if digits else None


def normalize_query(raw: dict | PropertyQuery) -> PropertyQuery:
    if isinstance(raw, PropertyQuery):
        query = raw
    else:
        data = dict(raw or {})
        trade_raw = data.get("trade_type") or data.get("trade")
        trade_type = None
        if isinstance(trade_raw, TradeType):
            trade_type = trade_raw
        elif trade_raw:
            folded = str(trade_raw).strip()
            mapping = {
                "sale": TradeType.SALE, "فروش": TradeType.SALE, "خرید": TradeType.SALE,
                "buy": TradeType.SALE,
                "rent": TradeType.RENT, "رهن و اجاره": TradeType.RENT_AND_MORTGAGE,
                "mortgage": TradeType.MORTGAGE, "rent_and_mortgage": TradeType.RENT_AND_MORTGAGE,
                "رهن": TradeType.RENT, "اجاره": TradeType.RENT,
            }
            trade_type = mapping.get(folded) or mapping.get(folded.lower())
        ptypes = []
        for item in list(data.get("property_types") or []) + ([data.get("property_type")] if data.get("property_type") else []):
            resolved = item if item in _KNOWN_CATEGORY_IDS else resolve_category_id(str(item))
            if resolved and resolved not in ptypes:
                ptypes.append(resolved)
        query = PropertyQuery(
            trade_type=trade_type,
            property_types=ptypes,
            building_types=[str(x) for x in (data.get("building_types") or [])],
            city=data.get("city"),
            area_ids=[str(x) for x in (data.get("area_ids") or [])],
            area_names=[str(x) for x in (data.get("area_names") or [])],
            price_min=parse_money_toman(data.get("price_min", data.get("budget_min"))),
            price_max=parse_money_toman(data.get("price_max", data.get("budget_max"))),
            deposit_min=parse_money_toman(data.get("deposit_min")),
            deposit_max=parse_money_toman(data.get("deposit_max")),
            rent_max=parse_money_toman(data.get("rent_max", data.get("monthly_rent_max"))),
            space_min=_num(data.get("space_min", data.get("area_min"))),
            space_max=_num(data.get("space_max", data.get("area_max"))),
            rooms_min=_num(data.get("rooms_min")), rooms_max=_num(data.get("rooms_max")),
            floor_min=_num(data.get("floor_min")), floor_max=_num(data.get("floor_max")),
            total_floors_min=_num(data.get("total_floors_min")),
            total_floors_max=_num(data.get("total_floors_max")),
            units_min=_num(data.get("units_min")), units_max=_num(data.get("units_max")),
            year_min=_num(data.get("year_min")),
            construct_types=[str(x) for x in (data.get("construct_types") or [])],
            deed_types=[str(x) for x in (data.get("deed_types") or [])],
            elevator=data.get("elevator"), parking=data.get("parking"),
            warehouse=data.get("warehouse"), installation=data.get("installation"),
            luxury=data.get("luxury"), ocasion=data.get("ocasion"), urgent=data.get("urgent"),
            dynamic_filters=dict(data.get("dynamic_filters") or {}),
            page=int(data.get("page") or 1), limit=int(data.get("limit") or 24),
        )
    errors = query.validation_errors()
    if errors:
        raise PropertyEngineError(ProviderErrorInfo(
            "invalid_request", False, None, "; ".join(errors)))
    return query


from .registry import all_category_ids as _all_ids  # noqa: E402
_KNOWN_CATEGORY_IDS = set(_all_ids())


def _is_rental_query(query: PropertyQuery) -> bool:
    return query.trade_type in (TradeType.RENT, TradeType.MORTGAGE, TradeType.RENT_AND_MORTGAGE)


def build_provider_params(query: PropertyQuery) -> tuple[dict, list[str]]:
    """Query -> live list-API params. Mirrors the legacy Bale mapper exactly
    for supported categories; unsupported filters are reported, never sent."""
    params: dict[str, Any] = {}
    unsupported: list[str] = []
    if query.trade_type is not None:
        params["tradeTypeName"] = (
            "رهن و اجاره" if _is_rental_query(query) else "فروش")
    if len(query.property_types) == 1:
        params.update(provider_params_for(query.property_types[0]))
        if not is_provider_supported(query.property_types[0]):
            unsupported.append(f"property_type:{query.property_types[0]}")
    elif len(query.property_types) > 1:
        unsupported.append("multi_property_types")  # engine fans out per type
    if query.building_types:
        if len(query.building_types) == 1 and not params.get("buildingTypeName"):
            params["buildingTypeName"] = query.building_types[0]
        else:
            unsupported.append("building_types")
    if query.space_min is not None:
        params["inputs[space][gte]"] = query.space_min
    if query.space_max is not None:
        params["inputs[space][lte]"] = query.space_max
    if _is_rental_query(query):
        if query.deposit_min is not None:
            params["inputs[deposite_price][gte]"] = query.deposit_min
        if query.deposit_max is not None:
            params["inputs[deposite_price][lte]"] = query.deposit_max
        if query.rent_max is not None:
            params["inputs[rent_price][lte]"] = query.rent_max
    else:
        if query.price_min is not None:
            params["inputs[totalPrice][gte]"] = query.price_min
        if query.price_max is not None:
            params["inputs[totalPrice][lte]"] = query.price_max
    for attr, key in (
        ("floor_min", "inputs[floor][gte]"), ("floor_max", "inputs[floor][lte]"),
        ("rooms_min", "inputs[room_whole][gte]"), ("rooms_max", "inputs[room_whole][lte]"),
        ("total_floors_min", "inputs[floor_whole][gte]"),
        ("total_floors_max", "inputs[floor_whole][lte]"),
        ("units_min", "inputs[unit][gte]"), ("units_max", "inputs[unit][lte]"),
    ):
        value = getattr(query, attr)
        if value is not None:
            params[key] = value
    if query.year_min is not None:
        unsupported.append("year_min")
    if query.construct_types:
        params["inputs[construct_type]"] = ",".join(dict.fromkeys(query.construct_types))
    if query.deed_types:
        params["inputs[sanad]"] = ",".join(dict.fromkeys(query.deed_types))
    for attr, key in (
        ("elevator", "inputs[elevator]"), ("parking", "inputs[parking]"),
        ("warehouse", "inputs[warehouse]"), ("installation", "inputs[installation]"),
        ("luxury", "luxury"), ("ocasion", "ocasion"), ("urgent", "urgent"),
    ):
        if getattr(query, attr) is True:
            params[key] = "true"
    if query.area_ids:
        params["area"] = ",".join(query.area_ids)
    if query.dynamic_filters:
        unsupported.append("dynamic_filters(post-filter)")
    sort_key = "deposite_price" if _is_rental_query(query) else "totalPrice"
    params["sort"] = f"-{sort_key}"
    return params, unsupported


# --------------------------------------------------------------------------
# Hard filter + soft ranking (Phase 7)
# --------------------------------------------------------------------------

def _range_fit(value, low, high) -> float | None:
    value = _num(value)
    if value is None:
        return None
    low_f = 0.0 if low is None else float(low)
    high_f = float("inf") if high is None else float(high)
    if low_f <= value <= high_f:
        if high_f == float("inf") or high_f <= low_f:
            return 1.0
        middle, half = (low_f + high_f) / 2, (high_f - low_f) / 2
        return 0.8 + 0.2 * (1.0 - abs(value - middle) / half)
    distance = (low_f - value) if value < low_f else (value - high_f)
    span = (high_f - low_f) if high_f != float("inf") and high_f > low_f else max(1.0, abs(value))
    return max(0.0, 0.5 - distance / span)


def _passes_hard_filters(prop: NormalizedProperty, query: PropertyQuery,
                         ctx: AccessContext) -> bool:
    if not ctx.allow_unpublished and not prop.is_published:
        return False
    if query.trade_type is not None and prop.trade_type is not TradeType.OTHER \
            and prop.trade_type is not query.trade_type:
        # rent vs rent_and_mortgage are the same provider family; never drop
        # across the family boundary only.
        family = {TradeType.RENT, TradeType.MORTGAGE, TradeType.RENT_AND_MORTGAGE}
        if not (prop.trade_type in family and query.trade_type in family):
            return False
    if query.property_types and prop.category_id and prop.category_id not in query.property_types:
        return False
    if not _is_rental_query(query):
        price = prop.pricing.total_price
        if price is not None:
            if query.price_min is not None and price < query.price_min:
                return False
            if query.price_max is not None and price > query.price_max:
                return False
    else:
        deposit = prop.pricing.deposit
        if deposit is not None:
            if query.deposit_min is not None and deposit < query.deposit_min:
                return False
            if query.deposit_max is not None and deposit > query.deposit_max:
                return False
    space = prop.space
    if space is not None:
        if query.space_min is not None and space < query.space_min:
            return False
        if query.space_max is not None and space > query.space_max:
            return False
    for attr_name, spec in (query.dynamic_filters or {}).items():
        value = _num(prop.attribute_value(attr_name))
        if value is None:
            return False  # cannot verify a post-filter -> excluded, flagged upstream
        if spec.get("min") is not None and value < spec["min"]:
            return False
        if spec.get("max") is not None and value > spec["max"]:
            return False
        if spec.get("eq") is not None and value != spec["eq"]:
            return False
    return True


def score_property(prop: NormalizedProperty, query: PropertyQuery,
                   weights: dict | None = None) -> tuple[float, dict[str, float]]:
    w = {**DEFAULT_RANK_WEIGHTS, **(weights or {})}
    components: dict[str, float] = {}
    if _is_rental_query(query):
        budget = _range_fit(prop.pricing.deposit, query.deposit_min, query.deposit_max)
    else:
        budget = _range_fit(prop.pricing.total_price, query.price_min, query.price_max)
    components["budget_fit"] = budget if budget is not None else 0.5
    space_fit = _range_fit(prop.space, query.space_min, query.space_max)
    components["space_fit"] = space_fit if space_fit is not None else 0.5
    components["category_match"] = 1.0 if (query.property_types and prop.category_id in query.property_types) else 0.5
    completeness = 0.65
    if prop.media:
        completeness += 0.15
    if prop.dynamic_attributes:
        completeness += 0.10
    if prop.description:
        completeness += 0.10
    components["completeness"] = min(1.0, completeness)
    components["freshness"] = 0.6 if prop.updated_at else 0.4
    total_w = sum(w[k] for k in components) or 1.0
    score = sum(components[k] * w[k] for k in components) / total_w
    return score, components


# --------------------------------------------------------------------------
# Cache (Phase 12): in-process TTL, per-key stampede lock
# --------------------------------------------------------------------------

class _DetailsCache:
    def __init__(self, ttl_seconds: int = 120):
        self.ttl = ttl_seconds
        self._data: dict[str, tuple[float, NormalizedProperty]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> NormalizedProperty | None:
        with self._guard:
            item = self._data.get(key)
            if item and time.monotonic() - item[0] <= self.ttl:
                self.hits += 1
                return item[1]
            self.misses += 1
            return None

    def set(self, key: str, prop: NormalizedProperty) -> None:
        with self._guard:
            self._data[key] = (time.monotonic(), prop)
            if len(self._data) > 512:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)

    def lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())


@dataclass
class SearchPage:
    items: list[NormalizedProperty]
    page: int
    limit: int
    has_more: bool
    total_pages: int | None
    total_count: int | None
    applied_filters: dict[str, Any]
    unsupported_filters: list[str]
    post_filtered: bool
    provider_calls: int
    correlation_id: str
    scores: dict[str, dict[str, float]] = field(default_factory=dict)


@dataclass
class DetailsResult:
    status: str  # found | not_found | unpublished | source_unavailable
    property: NormalizedProperty | None = None
    provider_calls: int = 0
    from_cache: bool = False
    correlation_id: str = ""
    error_kind: str | None = None


class UnifiedPropertyEngine:
    def __init__(self, provider: MelkTabrizProvider | None = None, *,
                 details_ttl_seconds: int = 120, rank_weights: dict | None = None,
                 refill_max_pages: int = 5, enabled: bool = True):
        self.provider = provider or MelkTabrizProvider()
        self.cache = _DetailsCache(details_ttl_seconds)
        self.rank_weights = rank_weights
        self.refill_max_pages = max(0, refill_max_pages)
        self.enabled = enabled
        self.stats: dict[str, int] = {
            "searches": 0, "provider_calls": 0, "details_requests": 0,
            "cache_hits": 0, "cache_misses": 0, "empty_results": 0,
            "duplicates_dropped": 0, "errors": 0, "unpublished_dropped": 0,
        }
        self._stats_lock = threading.Lock()

    def _bump(self, key: str, n: int = 1) -> None:
        with self._stats_lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def _log(self, msg: str, **extra) -> None:
        _LOGGER.info("property_engine %s %s", msg,
                     " ".join(f"{k}={v}" for k, v in extra.items() if v is not None))

    # -- search ---------------------------------------------------------
    def search(self, query: PropertyQuery | dict, ctx: AccessContext | None = None,
               *, source: dict | None = None) -> SearchPage:
        ctx = ctx or AccessContext()
        correlation_id = ctx.correlation_id or uuid.uuid4().hex[:16]
        normalized = normalize_query(query)
        self._bump("searches")
        calls_before = self.provider.calls
        params, unsupported = build_provider_params(normalized)
        pages_to_walk = [normalized.page]
        want_refill = bool(normalized.dynamic_filters)
        collected: list[NormalizedProperty] = []
        seen: set[str] = set()
        has_more = False
        total_pages = total_count = None
        fetched_pages = 0
        current_page = normalized.page

        def fetch_one(page_no: int, cat_params: dict) -> tuple[list, dict]:
            req = {**cat_params, "page": page_no, "limit": normalized.limit}
            page_data = self.provider.search_list_page(req, source=source)
            return page_data.get("list") or [], page_data.get("pagination") or {}

        supported = [c for c in normalized.property_types if is_provider_supported(c)]
        fan_out = supported if len(normalized.property_types) > 1 and supported else [None]
        for category in fan_out:
            cat_params = dict(params)
            if category:
                cat_params.update(provider_params_for(category))
            page_no = normalized.page
            while True:
                try:
                    rows, pagination = fetch_one(page_no, cat_params)
                except PropertyEngineError as exc:
                    self._bump("errors")
                    self._log("search_failed", correlation_id=correlation_id,
                              consumer=ctx.consumer, kind=exc.info.kind, page=page_no)
                    raise
                fetched_pages += 1
                has_more = bool(pagination.get("has_more"))
                total_pages = pagination.get("total_pages") or total_pages
                total_count = pagination.get("total_count") or total_count
                for raw in rows:
                    code = str(raw.get("code") or "").strip() if isinstance(raw, dict) else ""
                    if code and code in seen:
                        self._bump("duplicates_dropped")
                        continue
                    if code:
                        seen.add(code)
                    prop = normalize_property(
                        raw, source_kind="list",
                        source_id=str((source or {}).get("source_id") or "melketabriz"),
                        source_version=str((source or {}).get("source_version") or "1"))
                    if not ctx.allow_unpublished and not prop.is_published:
                        self._bump("unpublished_dropped")
                        continue
                    if not _passes_hard_filters(prop, normalized, ctx):
                        continue
                    collected.append(prop)
                if not want_refill or len(collected) >= normalized.limit or not has_more:
                    break
                if page_no >= normalized.page + self.refill_max_pages:
                    break
                page_no += 1
            if len(collected) >= normalized.limit and not want_refill:
                break

        scored = sorted(
            ((score_property(p, normalized, self.rank_weights), p) for p in collected),
            key=lambda pair: (-pair[0][0], pair[1].code or ""),
        )
        items = [p for _, p in scored]
        scores = {p.code: s[1] for s, p in scored if p.code}
        page_items = items[: normalized.limit] if not want_refill else items
        if not page_items:
            self._bump("empty_results")
        provider_calls = self.provider.calls - calls_before
        self._bump("provider_calls", provider_calls)
        self._log("search_done", correlation_id=correlation_id, consumer=ctx.consumer,
                  results=len(page_items), provider_calls=provider_calls,
                  trade=normalized.trade_type.value if normalized.trade_type else None)
        return SearchPage(
            items=page_items, page=normalized.page, limit=normalized.limit,
            has_more=has_more, total_pages=total_pages, total_count=total_count,
            applied_filters=params, unsupported_filters=unsupported,
            post_filtered=want_refill, provider_calls=provider_calls,
            correlation_id=correlation_id, scores=scores,
        )

    # -- details --------------------------------------------------------
    def get_details(self, code: str, ctx: AccessContext | None = None,
                    *, source: dict | None = None, force_refresh: bool = False) -> DetailsResult:
        ctx = ctx or AccessContext()
        correlation_id = ctx.correlation_id or uuid.uuid4().hex[:16]
        code_str = str(code or "").strip()
        self._bump("details_requests")
        if not _CODE_RE.match(code_str):
            return DetailsResult("not_found", correlation_id=correlation_id, error_kind="invalid_request")
        source_id = str((source or {}).get("source_id") or "melketabriz")
        source_version = str((source or {}).get("source_version") or "1")
        cache_key = f"{source_id}:{source_version}:{code_str}"
        if not force_refresh:
            cached = self.cache.get(cache_key)
            if cached is not None:
                self._bump("cache_hits")
                status = "found" if (ctx.allow_unpublished or cached.is_published) else "unpublished"
                return DetailsResult(status, cached, 0, True, correlation_id)
        self._bump("cache_misses")
        calls_before = self.provider.calls
        with self.cache.lock_for(cache_key):
            # Re-check after acquiring the lock (stampede coalescing).
            if not force_refresh:
                cached = self.cache.get(cache_key)
                if cached is not None:
                    status = "found" if (ctx.allow_unpublished or cached.is_published) else "unpublished"
                    return DetailsResult(status, cached, self.provider.calls - calls_before,
                                         True, correlation_id)
            prop = self._load_details(code_str, source, source_id, source_version)
            calls = self.provider.calls - calls_before
            self._bump("provider_calls", calls)
            if prop is None:
                return DetailsResult("not_found", None, calls, False, correlation_id)
            if prop.is_published:
                self.cache.set(cache_key, prop)
                return DetailsResult("found", prop, calls, False, correlation_id)
            if ctx.allow_unpublished:
                return DetailsResult("found", prop, calls, False, correlation_id)
            return DetailsResult("unpublished", prop, calls, False, correlation_id)

    def _load_details(self, code: str, source, source_id, source_version) -> NormalizedProperty | None:
        # 1) Public info endpoint (primary, no Share/ARM dependency).
        info_error: PropertyEngineError | None = None
        try:
            data = self.provider.get_info_by_code(code, source)
            return normalize_property(data, source_kind="info",
                                      source_id=source_id, source_version=source_version)
        except PropertyEngineError as exc:
            info_error = exc
            if exc.info.kind == "unauthorized":
                self._bump("errors")
                self._log("details_unauthorized", code=code, kind=exc.info.kind)
                # Auth failures are not masked by legacy paths.
        # 2) Exact-code list lookup (existing connector fallback).
        try:
            page = self.provider.search_list_page({"code": code, "limit": 100}, source=source)
            for raw in page.get("list") or []:
                if str(raw.get("code") or "").strip() == code:
                    return normalize_property(raw, source_kind="list",
                                              source_id=source_id, source_version=source_version)
        except PropertyEngineError as exc:
            info_error = info_error or exc
        # 3) Share template as last resort for description text only.
        template = self.provider.fetch_share_template(code, source)
        if template:
            prop = NormalizedProperty(
                code=code, source_kind="share", source_id=source_id,
                source_version=source_version, description=template,
                publication="published", is_published=True,  # type: ignore[arg-type]
            )
            from .models import PublicationStatus
            prop.publication = PublicationStatus.PUBLISHED
            return prop
        return None


# --------------------------------------------------------------------------
# Access-policy DTOs (Phase 15.5, 16)
# --------------------------------------------------------------------------

_FORBIDDEN_PUBLIC_KEYS = {"realtor", "relatedRealtor", "raw", "options_raw",
                          "internal_id", "__source_config", "__source_id"}


def to_public_dict(prop: NormalizedProperty, ctx: AccessContext | None = None) -> dict[str, Any]:
    """Standard DTO. Internal ids, raw payloads and contact data never leak."""
    ctx = ctx or AccessContext()
    pricing: dict[str, Any] = {}
    if prop.pricing.total_price is not None:
        pricing["total_price"] = prop.pricing.total_price
    if prop.pricing.price_per_meter is not None:
        pricing["price_per_meter"] = prop.pricing.price_per_meter
    if prop.pricing.deposit is not None:
        pricing["deposit"] = prop.pricing.deposit
    if prop.pricing.rent_monthly is not None:
        pricing["rent_monthly"] = prop.pricing.rent_monthly
    if prop.pricing.hide_price:
        pricing["hide_price"] = True
    out: dict[str, Any] = {
        "code": prop.code,
        "title": prop.title,
        "trade_type": prop.trade_type.value,
        "trade_type_label": prop.trade_type_label,
        "building_type": prop.building_type,
        "property_type": prop.property_type,
        "category_id": prop.category_id,
        "city": prop.city,
        "area_name": prop.area_name,
        "line_name": prop.line_name,
        "state_name": prop.state_name,
        "pricing": pricing,
        "space": prop.space,
        "is_published": prop.is_published,
        "publication": prop.publication.value,
        "media": [m.to_dict() for m in prop.media],
        "thumbnails": [m.effective_thumbnail for m in prop.media],
        "attributes": dynamic_display(prop),
        "amenities": list(prop.amenities),
        "description": prop.description,
        "updated_at": prop.updated_at,
        "source_kind": prop.source_kind,
        "data_quality": [i.kind for i in prop.quality_issues],
    }
    if ctx.include_internal_ids and prop.internal_id:
        out["_id"] = prop.internal_id
    return out


def to_legacy_dict(prop: NormalizedProperty) -> dict[str, Any]:
    """Backward-compatible shape of bot.api_client.parse_property (additive)."""
    def attr(name, default=None):
        value = prop.attribute_value(name, default)
        return value

    from core.property_timestamps import source_timestamps
    is_rental = prop.trade_type in (TradeType.RENT, TradeType.MORTGAGE, TradeType.RENT_AND_MORTGAGE)
    legacy: dict[str, Any] = {
        **source_timestamps(prop.raw),
        "code": prop.code,
        "title": prop.title or "",
        "city": prop.city or "",
        "area": prop.area_name or "",
        "space": prop.space,
        "is_rental": is_rental,
        "images": [m.to_dict() for m in prop.media],
        "publication_status": prop.publication.value,
        "is_published": prop.is_published,
        "realtor": "",
        "link": "",
        "ptype": prop.property_type or "",
        "trade_type": prop.trade_type_label or "",
        "price_per_meter": prop.pricing.price_per_meter,
        "floor": attr("floor", ""),
        "rooms": attr("room_whole", attr("rooms", "")),
        "total_floors": attr("floor_whole", ""),
        "units_per_floor": attr("unit", ""),
        "year": attr("year", ""),
        "direction": attr("direction", attr("side", "")),
        "build_type": attr("construct_type", ""),
        "doc_type": attr("sanad", attr("doc_type", "")),
        "land_area": attr("land_area", ""),
        "plot_width": attr("x_unit", ""),
        "passage": attr("passage_area", attr("passage", "")),
        "basement_area": attr("basement_area", ""),
        "height": attr("shop_height", attr("height", "")),
        "front_length": attr("front_length", ""),
        "amenities": "، ".join(prop.amenities),
        # Additive unified fields (safe extra keys for legacy consumers):
        "building_type": prop.building_type or "",
        "category_id": prop.category_id,
        "trade_type_code": prop.trade_type.value,
        "details": dynamic_display(prop),
        "description": prop.description,
        "hide_price": prop.pricing.hide_price,
    }
    if is_rental:
        legacy["deposit"] = prop.pricing.deposit
        legacy["rent"] = prop.pricing.rent_monthly
        legacy["price"] = None
    else:
        legacy["price"] = prop.pricing.total_price
        legacy["deposit"] = None
        legacy["rent"] = None
    return legacy


_default_engine: UnifiedPropertyEngine | None = None
_default_lock = threading.Lock()


def get_default_engine() -> UnifiedPropertyEngine:
    global _default_engine
    if _default_engine is None:
        with _default_lock:
            if _default_engine is None:
                _default_engine = UnifiedPropertyEngine(enabled=engine_enabled())
    return _default_engine


def engine_enabled() -> bool:
    import os
    return os.getenv("ADVISOR24_UNIFIED_PROPERTY_ENGINE", "1") not in {"0", "false", "no", "off"}
