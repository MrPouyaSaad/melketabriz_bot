"""Read-only adapter for the existing published property source."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic
from typing import Literal
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from property_mcp_impl.descriptions import fetch_descriptions

BASE = "https://arus-api.melketabriz.ir/api/apu"
_SNAPSHOTS = {}
_SNAPSHOT_LOCK = Lock()
_SNAPSHOT_TTL_SECONDS = 300
_MAX_SNAPSHOTS = 8


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    area_ids: list[str] = Field(default_factory=list, max_length=40)
    trade: str | None = Field(default=None, max_length=60)
    ptype: str | None = Field(default=None, max_length=60)
    price_min: int | None = Field(default=None, ge=0)
    price_max: int | None = Field(default=None, ge=0)
    rooms_min: int | None = Field(default=None, ge=0)
    space_min: int | None = Field(default=None, ge=0)
    space_max: int | None = Field(default=None, ge=0)
    elevator: bool | None = None
    parking: bool | None = None
    warehouse: bool | None = None
    sort: Literal["updated_at_desc"] | None = None


def get_source(path, params=None):
    url = BASE + path + ("?" + urlencode(params) if params else "")
    with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=12) as response:
        payload = json.load(response)
    if payload.get("status") not in (True, "success") or not isinstance(payload.get("data"), dict):
        raise ValueError("Advisor24 source unavailable")
    return payload["data"]


def area_options(page=1):
    data = get_source("/areas/list/with-search", {"page": page, "limit": 50})
    def area(row):
        return {"id": row.get("_id") or row.get("id"), "name": row.get("name")}
    return {"items": [{**area(row), "subareas": [area(child) for child in (row.get("lines") or [])
                                                 if isinstance(child, dict)]} for row in data["list"]],
            "next_page": page + 1 if page < data["totalPages"] else None,
            "unsupported": ["independent_city_options", "building_age", "monthly_rent"]}


def search(query, page=1, limit=20, snapshot=None):
    from bot.api_client import _is_published_property, parse_property
    from core.search_link_cache import _build_filters
    import re

    filters = query.model_dump(exclude_none=True)
    if any(not re.fullmatch(r"[a-f0-9]{24}", item) for item in query.area_ids):
        raise ValueError("Use an area ID returned by Advisor24")
    if query.trade not in (None, "خرید", "فروش", "رهن و اجاره"):
        raise ValueError("Unsupported transaction type")
    if any(getattr(query, name) is False for name in ("elevator", "parking", "warehouse")):
        raise ValueError("The source only supports filtering for a feature being present")
    for low, high in ((query.price_min, query.price_max), (query.space_min, query.space_max)):
        if low is not None and high is not None and low > high:
            raise ValueError("Minimum exceeds maximum")

    if query.sort == "updated_at_desc":
        return _updated_search(filters, page, limit, snapshot)

    # Unified Engine path (Phase 14): same published-only contract, routed
    # through the shared core (bounded connector, hard published filter).
    # Any engine failure falls back to the established direct source path.
    try:
        from core.property_engine import (
            AccessContext, PropertyQuery, TradeType, get_default_engine,
            provider_params_for as _engine_provider_params, to_legacy_dict,
        )
        engine = get_default_engine()
        if engine.enabled:
            trade_type = None
            if query.trade in ("خرید", "فروش"):
                trade_type = TradeType.SALE
            elif query.trade == "رهن و اجاره":
                trade_type = TradeType.RENT_AND_MORTGAGE
            ptype_ids = []
            ptype_unresolved = False
            if query.ptype:
                from core.property_engine import resolve_category_id
                resolved_ptype = resolve_category_id(query.ptype)
                if resolved_ptype:
                    ptype_ids = [resolved_ptype]
                else:
                    ptype_unresolved = True
            if ptype_unresolved:
                raise RuntimeError("unresolved ptype")  # legacy path below
            engine_query = PropertyQuery(
                trade_type=trade_type,
                property_types=ptype_ids,
                area_ids=list(query.area_ids or []),
                price_min=query.price_min, price_max=query.price_max,
                space_min=query.space_min, space_max=query.space_max,
                rooms_min=query.rooms_min,
                elevator=query.elevator, parking=query.parking,
                warehouse=query.warehouse,
                page=page, limit=limit,
            )
            page_result = engine.search(
                engine_query, AccessContext(consumer="mcp"))
            rows = [to_legacy_dict(prop) for prop in page_result.items]
            # Legacy MCP ptype had no registry equivalent for free-text values:
            # re-apply its provider param through the shared mapper shape by
            # keeping rows as-is (provider already filtered server-side).
            descriptions = fetch_descriptions([str(row.get("code") or "") for row in rows])
            fields = ("code", "title", "area", "city", "ptype", "trade_type", "space", "price",
                      "price_per_meter", "deposit", "rent", "publication_status", "description",
                      "description_status", "description_status_label", "published_at", "updated_at")
            items = []
            for row in rows:
                description = descriptions.get(str(row.get("code") or ""), {
                    "description": None,
                    "description_status": "fetch_error",
                    "description_status_label": "خطا در دریافت",
                })
                items.append({**{key: row.get(key) for key in fields if key not in description}, **description})
            next_page = page + 1 if page_result.has_more else None
            return {"scope": "published_only", "items": items,
                    "next_page": next_page,
                    "next_request": {"query": filters, "page": next_page, "limit": limit} if next_page else None,
                    "applied_filters": filters}
    except ValueError:
        raise
    except Exception:
        pass  # fall through to the established direct path

    params = _build_filters(filters)
    data = get_source("/properties/list", {**params, "page": page, "limit": limit})
    rows = [parse_property(row) for row in data["list"] if _is_published_property(row)]
    descriptions = fetch_descriptions([str(row.get("code") or "") for row in rows])
    fields = ("code", "title", "area", "city", "ptype", "trade_type", "space", "price",
              "price_per_meter", "deposit", "rent", "publication_status", "description",
              "description_status", "description_status_label", "published_at", "updated_at")
    next_page = page + 1 if page < data["totalPages"] else None
    items = []
    for row in rows:
        description = descriptions.get(str(row.get("code") or ""), {
            "description": None,
            "description_status": "fetch_error",
            "description_status_label": "خطا در دریافت",
        })
        items.append({**{key: row.get(key) for key in fields if key not in description}, **description})
    return {"scope": "published_only", "items": items,
            "next_page": next_page,
            "next_request": {"query": filters, "page": next_page, "limit": limit} if next_page else None,
            "applied_filters": filters}


def _scan_updated(filters):
    """Verify a bounded source traversal, then order before MCP pagination.

    The provider accepts a sort parameter, but its updatedAt ordering is not
    trusted without coverage: it may ignore the field or omit a stable tie order.
    """
    from bot.api_client import _is_published_property
    from core.property_timestamps import aware_datetime
    from core.search_link_cache import _build_filters

    params = {**_build_filters(filters), "sort": "-updatedAt", "limit": 50}
    deadline = monotonic() + 45
    seen = set()
    ranked = []
    expected = None
    try:
        first = get_source("/properties/list", {**params, "page": 1})
        page_count = first["totalPages"]
        if type(page_count) is not int or not 0 <= page_count <= 100:
            return None

        def fetch(number):
            return get_source("/properties/list", {**params, "page": number})

        def source_pages():
            yield first
            with ThreadPoolExecutor(max_workers=8) as executor:
                for start in range(2, page_count + 1, 8):
                    if monotonic() >= deadline:
                        raise TimeoutError("catalog scan deadline reached")
                    yield from executor.map(fetch, range(start, min(start + 8, page_count + 1)))

        for source_page, data in enumerate(source_pages(), 1):
            if monotonic() >= deadline:
                return None
            rows = data["list"]
            totals = [data[key] for key in ("total", "totalCount", "total_count", "count") if key in data]
            total = totals[0] if totals else None
            pages = data["totalPages"]
            if (type(total) is not int or total < 0 or any(value != total for value in totals)
                    or type(pages) is not int or not isinstance(rows, list)
                    or data.get("page", source_page) != source_page or data.get("limit", 50) != 50
                    or pages not in ({0, 1} if not total else {(total + 49) // 50})
                    or len(rows) != max(0, min(50, total - 50 * (source_page - 1)))
                    or (expected is not None and expected != (total, pages))):
                return None
            expected = (total, pages)
            for raw in rows:
                source_id = raw.get("_id") or raw.get("code")
                if not source_id or str(source_id) in seen:
                    return None
                seen.add(str(source_id))
                if _is_published_property(raw):
                    timestamp = aware_datetime(raw.get("updatedAt"))
                    code = str(raw.get("code") or "")
                    if timestamp and not code:
                        return None
                    if timestamp:
                        ranked.append((timestamp, code, str(source_id), raw))
            if source_page >= pages:
                break
        else:
            return None
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None

    # Stable ties even if the upstream returned a different ordering.
    ranked.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    return ranked


def _updated_search(filters, page, limit, snapshot):
    from bot.api_client import parse_property

    base = {"scope": "published_only", "applied_filters": filters, "page": page}
    incomplete = {**base, "status": "incomplete", "items": [], "next_page": None, "next_request": None}
    if snapshot is None:
        if page != 1:
            return incomplete
        ranked = _scan_updated(filters)
        if ranked is None:
            return incomplete
        snapshot = uuid4().hex
        with _SNAPSHOT_LOCK:
            while len(_SNAPSHOTS) >= _MAX_SNAPSHOTS:
                del _SNAPSHOTS[next(iter(_SNAPSHOTS))]
            _SNAPSHOTS[snapshot] = (monotonic() + _SNAPSHOT_TTL_SECONDS, filters, limit, ranked)
    else:
        with _SNAPSHOT_LOCK:
            entry = _SNAPSHOTS.get(snapshot)
            if entry and entry[0] <= monotonic():
                del _SNAPSHOTS[snapshot]
                entry = None
        if entry is None or entry[1] != filters or entry[2] != limit:
            return incomplete
        ranked = entry[3]
    start = (page - 1) * limit
    fields = ("code", "title", "area", "city", "ptype", "trade_type", "space", "price",
              "price_per_meter", "deposit", "rent", "publication_status", "published_at", "updated_at")
    items = [{key: prop.get(key) for key in fields}
             for _, _, _, raw in ranked[start:start + limit] for prop in [parse_property(raw)]]
    descriptions = fetch_descriptions([str(item["code"]) for item in items])
    for item in items:
        item.update(descriptions.get(str(item["code"]), {
            "description": None, "description_status": "fetch_error",
            "description_status_label": "خطا در دریافت",
        }))
    next_page = page + 1 if start + limit < len(ranked) else None
    return {**base, "status": "complete", "snapshot": snapshot, "items": items, "next_page": next_page,
            "next_request": {"query": filters, "page": next_page, "limit": limit,
                             "snapshot": snapshot} if next_page else None}


def share_details(code):
    import re
    from bot.api_client import _extract_from_template
    if not re.fullmatch(r"[0-9]{3,32}", code):
        raise ValueError("Invalid property code")

    # Unified Engine primary path: public info/by-code structured details
    # (Phase 3/9). The Share template remains the fallback representation.
    try:
        from core.property_engine import (
            AccessContext, get_default_engine, to_legacy_dict,
        )
        engine = get_default_engine()
        if engine.enabled:
            details = engine.get_details(
                str(code), AccessContext(consumer="mcp", include_internal_ids=True))
            if details.status == "found" and details.property is not None \
                    and details.property.source_kind == "info":
                legacy = to_legacy_dict(details.property)
                fields = ("space", "rooms", "floor", "year", "build_type", "doc_type", "amenities",
                          "price", "deposit", "rent", "front_length", "land_area",
                          "plot_width", "passage", "basement_area", "height")
                out = {key: legacy.get(key) for key in fields}
                out["details"] = legacy.get("details") or []
                out["building_type"] = legacy.get("building_type")
                out["category_id"] = legacy.get("category_id")
                out["trade_type_code"] = legacy.get("trade_type_code")
                out["description"] = legacy.get("description")
                return {"code": code, "source": "Unified Property Engine (info/by-code)",
                        "details": out}
    except Exception:
        pass

    data = get_source(f"/properties/share/by-code/{code}")
    template = data.get("template")
    if not isinstance(template, str) or not template:
        raise ValueError("Advisor24 Share returned no public template")
    extracted = _extract_from_template(template)
    fields = ("space", "rooms", "floor", "year", "build_type", "doc_type", "amenities",
              "price", "deposit", "rent")
    return {"code": code, "source": "Share API", "details": {key: extracted.get(key) for key in fields}}
