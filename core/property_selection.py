"""Read-only, tenant-scoped property selection for future professional features.

This service neither persists selections nor publishes link-cache snapshots.
It consumes the existing saved-link cache when fresh, then the existing
property adapter (including its TTL/cache, timeout and retry policy).
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select

from .db import session_scope
from .models import BotSearchLink, Tenant
from . import search_link_cache as link_cache
from .property_values import display_value, numeric_value
from .settings import LOCAL_MINIAPP_MOCKS


MAX_CODES = 5000
MAX_PAGE_SIZE = 100
MAX_FILTER_PAGES = 30
_VALID_CODE = re.compile(r"[0-9]{1,32}\Z")
_LOCAL_MOCK_CODE = re.compile(r"TEST-[0-9]{1,32}\Z")
_FILTER_KEYS = {
    "trade", "ptype", "area_ids", "area_group_ids", "area_all_selected",
    "price_min", "price_max", "space_min", "space_max", "floor_min", "floor_max",
    "rooms_min", "rooms_max", "total_floors_min", "total_floors_max",
    "units_min", "units_max", "construct_types", "deed_types", "elevator",
    "parking", "warehouse", "installation", "luxury", "ocasion", "urgent",
}


@dataclass(frozen=True)
class SelectionIssue:
    code: str | None
    reason: str


@dataclass(frozen=True)
class SelectedProperty:
    code: str
    title: str
    city: str
    area_name: str
    price: Any
    price_per_square_meter: int | float | None
    area: Any
    rooms: Any
    building_age: Any
    construction_year: Any
    floor: Any
    amenities: Any
    description: str | None
    primary_image: str | None
    advertisement_url: str
    deposit: Any = None
    rent: Any = None
    parking: Any = None
    elevator: Any = None
    total_floors: Any = None
    units_per_floor: Any = None
    direction: Any = None
    build_type: Any = None
    doc_type: Any = None
    images: tuple = ()
    thumbnails: tuple = ()


@dataclass(frozen=True)
class SelectionResult:
    bot_id: str
    mode: str
    page: int
    page_size: int
    requested_codes: tuple[str, ...]
    properties: tuple[SelectedProperty, ...]
    missing_codes: tuple[str, ...]
    invalid_codes: tuple[str, ...]
    errors: tuple[SelectionIssue, ...]
    has_more: bool
    complete: bool
    freshness: str
    source: dict[str, Any]


def _context(bot_id: str) -> tuple[str, dict[str, Any]]:
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None or tenant.bot_type != "advisor":
            raise ValueError("advisor tenant not found")
        environment = tenant.environment
    return environment, link_cache._source(bot_id)


def delivery_source(bot_id: str) -> dict[str, Any]:
    """Current authorized API/cache context for the existing property sender."""
    environment, source = _context(bot_id)
    return {**source, "__cache_bot_id": bot_id, "__cache_environment": environment}


def _page(page: int, page_size: int, *, filters: bool = False) -> tuple[int, int]:
    if not isinstance(page, int) or page < 1 or (filters and page > MAX_FILTER_PAGES):
        raise ValueError("page is out of range")
    if not isinstance(page_size, int) or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError("page_size is out of range")
    return page, page_size


def _source_info(source: dict[str, Any], *, path: str, prepared_at: str | None = None) -> dict[str, Any]:
    return {"source_id": str(source.get("source_id") or "default"),
            "source_version": str(source.get("source_version") or "1"),
            "path": path, "prepared_at": prepared_at}


def _number(value: Any) -> int | float | None:
    number = numeric_value(value)
    return number if number is not None and number > 0 else None


def _has_data(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().casefold() not in {"", "ثبت نشده", "نامشخص", "null", "none"}
    if isinstance(value, dict):
        return display_value(value) is not None
    if isinstance(value, (list, tuple)):
        return any(_has_data(item) for item in value)
    return True


def _first_data(*values: Any) -> Any:
    return next((value for value in values if _has_data(value)), None)


def _valid_area(value: Any) -> bool:
    number = _number(value)
    # Treat a one-square-metre summary as suspicious: exact-code detail may
    # correct it; if not, omit it rather than printing a likely fallback.
    return number is not None and number != 1


def _valid_price(value: Any) -> bool:
    number = _number(value)
    return number is not None or bool(display_value(value))


def _supplement_share_details(template: str, details: dict[str, Any]) -> dict[str, Any]:
    """Read known labels from Share's formatted text without guessing values."""
    for key, value in tuple(details.items()):
        if isinstance(value, str):
            details[key] = re.sub(r"[*_]+", "", value).strip()
    labels = {
        "متراژ": "space", "مساحت": "space", "طبقه": "floor",
        "تعداد اتاق": "rooms", "تعداد اتاق خواب": "rooms", "اتاق خواب": "rooms",
        "سال ساخت": "year", "سن بنا": "age", "نوع سند": "doc_type",
        "پارکینگ": "parking", "آسانسور": "elevator", "امکانات": "amenities",
        "محله": "area_name", "منطقه": "area_name", "ناحیه": "area_name",
        "توضیحات": "description", "شرح آگهی": "description",
    }
    labels = {re.sub(r"[*_\s]", "", label): key for label, key in labels.items()}
    for line in template.splitlines():
        line = re.sub(r"^\s*(?:🔸|[-•])\s*", "", line)
        for part in line.split("|"):
            label, separator, value = part.partition(":")
            key = labels.get(re.sub(r"[*_\s]", "", label)) if separator else None
            value = re.sub(r"[*_]+", "", value).strip()
            if not key or not value:
                continue
            if key in {"parking", "elevator"}:
                folded = value.casefold()
                if folded in {"دارد", "بله", "yes", "true"}:
                    details[key] = True
                elif folded in {"ندارد", "خیر", "no", "false"}:
                    details[key] = False
            elif (key not in details or not _has_data(details.get(key))
                  or key == "space" and not _valid_area(details.get(key))):
                details[key] = value
    return details


def _resolve_property_details(rows: list[dict[str, Any]], source: dict[str, Any],
                              *, bot_id: str, environment: str, concurrency: int = 4,
                              force_refresh: bool = False) -> list[dict[str, Any]]:
    """Fill incomplete listing summaries from the existing code/Share adapters.

    The exact-code API lookup first reuses its source-versioned cache. Share
    templates are consulted only if the adapter result still lacks detail.
    Existing non-empty listing values always win.
    """
    if LOCAL_MINIAPP_MOCKS:
        return rows

    from copy import deepcopy
    from bot.api_client import fetch_property_by_code
    from bot.share_api import fetch_share_template
    from bot.api_client import _extract_from_template

    scoped = {**source, "__cache_bot_id": bot_id, "__cache_environment": environment}
    gate = link_cache._source_semaphore(source)

    def needs_detail(row: dict[str, Any]) -> bool:
        raw_inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
        normalized_raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        inputs = normalized_raw.get("inputs") if isinstance(normalized_raw.get("inputs"), dict) else raw_inputs
        area = row.get("space", row.get("area", inputs.get("space")))
        price = row.get("price", normalized_raw.get("totalPrice", row.get("totalPrice")))
        location_values = (
            row.get("area_name"), row.get("area"), row.get("city"),
            normalized_raw.get("neighborhood"), normalized_raw.get("district"),
            normalized_raw.get("region"), normalized_raw.get("location"),
            normalized_raw.get("area"), inputs.get("neighborhood"),
            inputs.get("district"), inputs.get("region"), inputs.get("area"),
        )
        return (not _valid_area(area) or any(not _has_data(value) for value in (
            row.get("rooms", inputs.get("rooms")), row.get("floor", inputs.get("floor")),
            row.get("year", inputs.get("year")), row.get("amenities", inputs.get("amenities")),
            inputs.get("parking", row.get("parking")), inputs.get("elevator", row.get("elevator")),
            normalized_raw.get("description", row.get("description", inputs.get("description"))),
            row.get("doc_type", inputs.get("docType")),
        )) or not any(display_value(value, max_length=120) for value in location_values)
            or not _valid_price(price) or any(not _valid_price(value) for value in (
            row.get("deposit", normalized_raw.get("deposite_price")),
            row.get("rent", normalized_raw.get("rent_price")),
        )))

    candidates: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        if code and needs_detail(row):
            candidates.setdefault(code, row)

    def resolve(code: str, base: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        merged = deepcopy(base)
        try:
            with gate:
                detailed = (fetch_property_by_code(code, source=scoped, force_refresh=True) if force_refresh
                            else fetch_property_by_code(code, source=scoped))
            if isinstance(detailed, dict) and str(detailed.get("code") or "") == code:
                detail_raw = detailed.get("raw") if isinstance(detailed.get("raw"), dict) else {}
                if detail_raw:
                    merged_raw = merged.get("raw") if isinstance(merged.get("raw"), dict) else merged
                    merged_inputs = dict(merged_raw.get("inputs") or {})
                    for key, value in (detail_raw.get("inputs") or {}).items():
                        if (not _has_data(merged_inputs.get(key))
                                or key == "space" and not _valid_area(merged_inputs.get(key))):
                            merged_inputs[key] = value
                    merged_raw = {**detail_raw, **merged_raw, "inputs": merged_inputs}
                    merged["raw"] = merged_raw
                    if "is_rental" not in merged:
                        merged = {**detailed, **merged, "raw": merged_raw}
                for key in ("space", "rooms", "floor", "year", "amenities", "doc_type", "area", "area_name",
                            "neighborhood", "district", "region", "location", "city",
                            "title", "price", "deposit", "rent", "images", "total_floors", "units_per_floor",
                            "direction", "build_type", "parking", "elevator"):
                    if (not _has_data(merged.get(key)) or key == "space" and not _valid_area(merged.get(key))
                            or key in {"price", "deposit", "rent"} and not _valid_price(merged.get(key))) \
                            and _has_data(detailed.get(key)):
                        merged[key] = detailed[key]
        except Exception:
            # A detail enrichment outage must not discard a valid list result.
            pass

        if needs_detail(merged):
            try:
                with gate:
                    template = fetch_share_template(code, source=scoped)
                if template:
                    details = _supplement_share_details(template, _extract_from_template(template))
                    # The common parser extracts positive amenities; catalogs
                    # also preserve explicit negative parking/elevator values.
                    for name, key in (("پارکینگ", "parking"), ("آسانسور", "elevator")):
                        match = re.search(rf"(?:🔸\s*)?(?:\*\*)?{name}\s*:\s*(?:\*\*)?\s*(دارد|ندارد|بله|خیر)", template)
                        if match:
                            details[key] = match.group(1)
                    description_match = re.search(
                        r"(?:توضیحات|شرح آگهی)\s*:\s*\*{0,2}\s*(.*?)(?=\n\s*(?:🔸|🌐|⚠️|کد آگهی|$))",
                        template, flags=re.S)
                    if description_match and description_match.group(1).strip():
                        details["description"] = " ".join(description_match.group(1).replace("*", "").replace("_", "").split())
                    area_match = re.search(r"(?:محله|منطقه|ناحیه)\s*:\s*\*{0,2}\s*([^\n|]+)", template)
                    if area_match:
                        details["area_name"] = area_match.group(1).replace("*", "").replace("_", "").strip()
                    raw = merged.get("raw") if isinstance(merged.get("raw"), dict) else merged
                    inputs = dict(raw.get("inputs") or {})
                    aliases = {"space": "space", "floor": "floor", "rooms": "rooms", "year": "year",
                               "doc_type": "docType", "amenities": "amenities", "parking": "parking",
                               "elevator": "elevator", "description": "description", "age": "age"}
                    for key, value in details.items():
                        if key == "area_name" and not _has_data(merged.get("area_name")):
                            merged["area_name"] = value
                            continue
                        if key not in aliases:
                            continue
                        destination = aliases[key]
                        if destination in {"description", "age"}:
                            if not _has_data(inputs.get(destination)) and not _has_data(raw.get(destination)):
                                inputs[destination] = value
                        elif (not _has_data(inputs.get(destination)) and not _has_data(raw.get(destination))
                              or destination == "space" and not _valid_area(inputs.get(destination))):
                            inputs[destination] = value
                    raw = {**raw, "inputs": inputs}
                    if "raw" in merged:
                        merged["raw"] = raw
                    else:
                        merged = raw
            except Exception:
                pass
        return code, merged

    resolved: dict[str, dict[str, Any]] = {}
    if candidates:
        with ThreadPoolExecutor(max_workers=min(max(1, concurrency), len(candidates))) as pool:
            futures = {pool.submit(resolve, code, row): code for code, row in candidates.items()}
            for future in as_completed(futures):
                code, row = future.result()
                resolved[code] = row
    return [resolved.get(str(row.get("code") or ""), row) for row in rows]


def _media_url_tuples(items) -> tuple[tuple, tuple]:
    """Aligned absolute (original, thumbnail) URL tuples for a media list.

    Relative provider paths are joined to the CDN origin exactly once;
    already-absolute URLs pass through (path-encoded). Missing thumbnails
    fall back to the evidenced CDN ``images/``→``thumbnail/`` pattern, then
    to the original itself.
    """
    from core.property_engine.normalizer import _absolute

    def _abs(value):
        if isinstance(value, str) and value.strip().startswith(("data:", "blob:")):
            return value.strip()
        return _absolute(value) if isinstance(value, str) and value.strip() else None

    def _derived(image):
        if image and "/images/" in image:
            return image.replace("/images/", "/thumbnail/", 1)
        return image

    images_out, thumbs_out = [], []
    for item in items or []:
        if isinstance(item, dict):
            image = _abs(item.get("image") or item.get("src") or item.get("url"))
            thumb = _abs(item.get("thumbnail") or item.get("thumb"))
        else:
            image, thumb = _abs(item), None
        if not image or image in images_out:
            continue
        images_out.append(image)
        thumbs_out.append(thumb or _derived(image))
    return tuple(images_out), tuple(thumbs_out)


def _property(raw: dict[str, Any], source: dict[str, Any]) -> SelectedProperty:
    from bot.api_client import parse_property

    # Code lookups and link snapshots are already parsed; search pages are raw.
    prop = raw if "is_rental" in raw and "full_link" in raw else parse_property(raw)
    code = str(raw.get("code") or prop.get("code") or "").strip()
    if not code:
        raise ValueError("source row has no advertisement code")
    original = prop.get("raw") if isinstance(prop.get("raw"), dict) else raw
    inputs = original.get("inputs") if isinstance(original.get("inputs"), dict) else {}
    def first_text(*values, maximum=1500):
        return next((text for value in values
                     if (text := display_value(value, max_length=maximum))), None)

    def first_number_or_text(*values, maximum=120):
        for value in values:
            number = numeric_value(value)
            if number is not None:
                return number
            text = display_value(value, max_length=maximum)
            if text:
                return text
        return None

    def first_preserved_value(*values, maximum=120):
        """Sanitize quantity data without changing the adapter's scalar type."""
        for value in values:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if numeric_value(value) is not None:
                    return value
            text = display_value(value, max_length=maximum)
            if text:
                return text
        return None

    description = first_text(original.get("description"), inputs.get("description"), prop.get("description"))
    images = prop.get("images") if isinstance(prop.get("images"), list) else []
    first = images[0] if images else None
    primary = (first.get("image") if isinstance(first, dict) else first) if first else None
    media_images, media_thumbnails = _media_url_tuples(images)
    space = prop.get("space")
    if not _valid_area(space):
        space = next((inputs.get(key) for key in ("space", "area", "metrage") if _valid_area(inputs.get(key))), None)
    if not _valid_area(space):
        space = None
    price = first_number_or_text(prop.get("price"), original.get("totalPrice"),
                                 original.get("price"), inputs.get("price"))
    per_meter = _number(first_number_or_text(prop.get("price_per_meter"),
                         original.get("pricePerMeter"), inputs.get("pricePerMeter")))
    if per_meter is None and not prop.get("is_rental") and _number(price) and _number(space):
        calculated = _number(price) / _number(space)
        per_meter = int(calculated) if calculated.is_integer() else calculated
    parking = inputs.get("parking", original.get("parking", prop.get("parking")))
    elevator = inputs.get("elevator", original.get("elevator", prop.get("elevator")))
    for key, value in (("parking", parking), ("elevator", elevator)):
        if isinstance(value, (str, dict, list)):
            normalized = (display_value(value) or "").strip().casefold()
            if normalized in {"دارد", "بله", "yes", "true"}: value = True
            elif normalized in {"ندارد", "خیر", "no", "false"}: value = False
            else: value = display_value(value)
            if key == "parking": parking = value
            else: elevator = value

    area_name = first_text(prop.get("area_name"), prop.get("area"),
                           original.get("neighborhood"), original.get("district"),
                           original.get("region"), original.get("location"),
                           original.get("area"), inputs.get("neighborhood"), inputs.get("district"),
                           inputs.get("region"), inputs.get("area"), original.get("city"),
                           prop.get("city"), maximum=120)
    city = first_text(prop.get("city"), original.get("city"), maximum=120)
    amenities = first_text(prop.get("amenities"), inputs.get("amenities"),
                           original.get("amenities"), maximum=280)
    area = next((value for value in (space, inputs.get("space"), inputs.get("area"),
                                     inputs.get("metrage")) if _valid_area(value)), None)
    rooms = first_preserved_value(prop.get("rooms"), inputs.get("rooms"), original.get("rooms"), inputs.get("room_whole"), original.get("room_whole"))
    floor = first_preserved_value(prop.get("floor"), inputs.get("floor"), original.get("floor"))
    if isinstance(floor, str) and floor.strip().casefold() in {"طبقه", "floor", "level"}:
        floor = None
    building_age = first_preserved_value(original.get("buildingAge"), inputs.get("age"),
                                         prop.get("building_age"), original.get("age"))
    construction_year = first_preserved_value(prop.get("year"), inputs.get("year"),
                                              prop.get("construction_year"), original.get("year"))
    doc_type = first_text(prop.get("doc_type"), inputs.get("docType"),
                          original.get("docType"), original.get("documentType"),
                          inputs.get("sanad"), original.get("sanad"), maximum=100)
    title = first_text(prop.get("title"), original.get("title"), maximum=120) or ""
    return SelectedProperty(
        code=code, title=title, city=city or "", area_name=area_name or "", price=price,
        price_per_square_meter=per_meter, area=area,
        rooms=rooms, building_age=building_age, construction_year=construction_year,
        floor=floor, amenities=amenities,
        description=description,
        primary_image=media_images[0] if media_images else display_value(primary, max_length=1000),
        advertisement_url=f"{str(source.get('site_base') or '').rstrip('/')}/p/{code}",
        deposit=prop.get("deposit"), rent=prop.get("rent"),
        parking=parking,
        elevator=elevator,
        total_floors=first_preserved_value(prop.get("total_floors"), inputs.get("totalFloors"), original.get("totalFloors"), inputs.get("floor_whole"), original.get("floor_whole")),
        units_per_floor=first_preserved_value(prop.get("units_per_floor"), inputs.get("unitsPerFloor"), original.get("unitsPerFloor"), inputs.get("unit"), original.get("unit")),
        direction=first_text(prop.get("direction"), inputs.get("direction"), original.get("direction"), inputs.get("side"), original.get("side"), maximum=100),
        build_type=first_text(prop.get("build_type"), inputs.get("buildType"), original.get("buildType"), inputs.get("construct_type"), original.get("construct_type"), maximum=100),
        doc_type=doc_type,
        images=media_images,
        thumbnails=media_thumbnails,
    )


def _cached_link_rows(bot_id: str, short_id: str | None, filters: dict[str, Any],
                      environment: str, page: int, limit: int):
    if not short_id:
        return None
    status, rows, meta = link_cache.prepared_results(bot_id, short_id, filters, environment, page, limit)
    if status not in {"ready", "ready_empty"}:
        return None
    return rows, meta


def select_codes(bot_id: str, codes: Iterable[object], *, page: int = 1,
                 page_size: int = 24, batch_size: int = 8, concurrency: int = 4,
                 link_short_id: str | None = None, include_details: bool = False,
                 force_refresh: bool = False) -> SelectionResult:
    """Select a page of codes while retaining *all* requested code identifiers."""
    page, page_size = _page(page, page_size)
    if not 1 <= batch_size <= 50 or not 1 <= concurrency <= 8:
        raise ValueError("batch_size or concurrency is out of range")
    requested = link_cache._normalized_codes(codes if isinstance(codes, str) else list(codes))
    if len(requested) > MAX_CODES:
        raise ValueError("too many advertisement codes")
    environment, source = _context(bot_id)
    selected = requested[(page - 1) * page_size:page * page_size]
    invalid = [code for code in selected if not _VALID_CODE.fullmatch(code) and not (LOCAL_MINIAPP_MOCKS and _LOCAL_MOCK_CODE.fullmatch(code))]
    errors = [SelectionIssue(code, "invalid_code") for code in invalid]
    valid = [(index, code) for index, code in enumerate(selected) if code not in set(invalid)]
    rows: dict[str, dict[str, Any]] = {}
    missing: set[str] = set()
    failed: set[str] = set()
    cache_meta = None
    if link_short_id:
        # Only a saved link with exactly this persisted selection may use its snapshot.
        _verify_link(bot_id, link_short_id, {"mode": "codes", "codes": requested})
        cached = _cached_link_rows(bot_id, link_short_id, {"mode": "codes", "codes": requested},
                                   environment, 1, 24)
        if cached:
            cached_rows, cache_meta = cached
            rows = {str(row.get("code")): row for row in cached_rows if isinstance(row, dict)}
            missing = set(cache_meta.get("missing_codes") or [])
            failed = set(cache_meta.get("temporary_failed_codes") or [])
    pending = [(index, code) for index, code in valid if code not in rows and code not in missing and code not in failed]
    if pending:
        from bot.api_client import fetch_property_by_code

        scoped = {**source, "__cache_bot_id": bot_id, "__cache_environment": environment}
        gate = link_cache._source_semaphore(source)

        def lookup(code: str):
            try:
                with gate:
                    if force_refresh:
                        return fetch_property_by_code(code, source=scoped, force_refresh=True)
                    return fetch_property_by_code(code, source=scoped)
            except Exception:
                return {"source_unavailable": True}

        with ThreadPoolExecutor(max_workers=min(concurrency, len(pending))) as pool:
            for start in range(0, len(pending), batch_size):
                futures = {pool.submit(lookup, code): code for _, code in pending[start:start + batch_size]}
                for future in as_completed(futures):
                    code = futures[future]
                    value = future.result()
                    if value is None:
                        missing.add(code)
                    elif not isinstance(value, dict) or value.get("source_unavailable") or str(value.get("code") or "") != code:
                        failed.add(code)
                    else:
                        rows[code] = value
    row_list = [rows[code] for _, code in valid if code in rows]
    resolved_rows = (_resolve_property_details(row_list, source, bot_id=bot_id,
                      environment=environment, concurrency=concurrency, force_refresh=force_refresh) if include_details else row_list)
    resolved = {str(row.get("code") or ""): row for row in resolved_rows}
    properties: list[SelectedProperty] = []
    for _, code in valid:
        if code in failed:
            errors.append(SelectionIssue(code, "source_unavailable"))
        elif code in rows:
            try:
                properties.append(_property(resolved.get(code, rows[code]), source))
            except (TypeError, ValueError):
                errors.append(SelectionIssue(code, "invalid_source_row"))
        elif code not in missing:
            errors.append(SelectionIssue(code, "incomplete_selection"))
    return SelectionResult(
        bot_id, "codes", page, page_size, tuple(requested), tuple(properties),
        tuple(code for code in selected if code in missing), tuple(invalid), tuple(errors),
        page * page_size < len(requested), not errors,
        "fresh_link_snapshot" if cache_meta else "adapter_cache_or_source",
        _source_info(source, path="link_snapshot" if cache_meta else "property_adapter",
                     prepared_at=cache_meta.get("prepared_at") if cache_meta else None),
    )


def select_filters(bot_id: str, filters: dict[str, Any], *, page: int = 1,
                   page_size: int = 24, link_short_id: str | None = None,
                   include_details: bool = False) -> SelectionResult:
    """Use the existing advisor filter mapper and source adapter for one page."""
    page, page_size = _page(page, page_size, filters=True)
    if not isinstance(filters, dict) or (set(filters) - _FILTER_KEYS - {"mode"}):
        raise ValueError("unsupported search filter")
    if filters.get("mode", "filters") != "filters":
        raise ValueError("selection mode mismatch")
    if filters.get("area_group_ids") and not (filters.get("area_ids") or filters.get("area_all_selected")):
        raise ValueError("region groups require resolved area_ids")
    environment, source = _context(bot_id)
    definition = {**filters, "mode": "filters"}
    if link_short_id:
        _verify_link(bot_id, link_short_id, definition)
    cached = _cached_link_rows(bot_id, link_short_id, definition, environment, page, page_size)
    if cached:
        rows, meta = cached
        path, freshness = "link_snapshot", "fresh_link_snapshot"
    else:
        from bot.api_client import fetch_properties

        scoped = {**source, "__cache_bot_id": bot_id, "__cache_environment": environment}
        try:
            result = fetch_properties(link_cache._build_filters(definition), page=page,
                                      limit=page_size, source=scoped)
        except Exception:
            result = {"status": False}
        if not isinstance(result, dict) or result.get("status") is not True or not isinstance(result.get("list"), list):
            return SelectionResult(bot_id, "filters", page, page_size, (), (), (), (),
                                   (SelectionIssue(None, "source_unavailable"),), False, False,
                                   "unavailable", _source_info(source, path="property_adapter"))
        rows, meta = result["list"], result
        path, freshness = "property_adapter", "adapter_cache_or_source"
    row_candidates = [raw for raw in rows[:page_size] if isinstance(raw, dict)]
    if include_details:
        row_candidates = _resolve_property_details(row_candidates, source, bot_id=bot_id, environment=environment)
    resolved_iter = iter(row_candidates)
    properties: list[SelectedProperty] = []
    issues: list[SelectionIssue] = []
    if len(rows) > page_size:
        issues.append(SelectionIssue(None, "invalid_page_size"))
    if page == MAX_FILTER_PAGES and len(rows) == page_size:
        issues.append(SelectionIssue(None, "page_limit_reached"))
    for raw in rows[:page_size]:
        try:
            if not isinstance(raw, dict):
                raise ValueError("invalid row")
            raw = next(resolved_iter)
            properties.append(_property(raw, source))
        except (TypeError, ValueError):
            issues.append(SelectionIssue(None, "invalid_source_row"))
    has_more = link_cache.source_page_has_more(
        meta, page_limit=page_size, row_count=len(rows)) and page < MAX_FILTER_PAGES
    return SelectionResult(bot_id, "filters", page, page_size, (), tuple(properties), (), (),
                           tuple(issues), has_more,
                           not issues, freshness,
                           _source_info(source, path=path,
                                        prepared_at=meta.get("prepared_at") if meta else None))


def _verify_link(bot_id: str, short_id: str, expected: dict[str, Any]) -> None:
    with session_scope() as db:
        link = db.scalar(select(BotSearchLink).where(
            BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id))
        if link is None or not link.is_active:
            raise ValueError("saved link is unavailable")
        expiry = link.expires_at
        if expiry and (expiry if expiry.tzinfo else expiry.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc):
            raise ValueError("saved link has expired")
        try:
            saved = json.loads(link.filters_json or "{}")
        except (TypeError, ValueError):
            raise ValueError("saved link configuration is invalid") from None
        if saved != expected:
            raise ValueError("saved link configuration does not match selection")


def select_saved_link(bot_id: str, short_id: str, *, page: int = 1,
                      page_size: int = 24, batch_size: int = 8,
                      concurrency: int = 4, include_details: bool = False) -> SelectionResult:
    """Read an existing active link without changing its URL or configuration."""
    with session_scope() as db:
        link = db.scalar(select(BotSearchLink).where(
            BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id))
        if link is None:
            raise ValueError("saved link is unavailable")
        try:
            definition = json.loads(link.filters_json or "{}")
        except (TypeError, ValueError):
            raise ValueError("saved link configuration is invalid") from None
    _verify_link(bot_id, short_id, definition)
    if not isinstance(definition, dict):
        raise ValueError("saved link configuration is invalid")
    if definition.get("mode") == "codes":
        return select_codes(bot_id, definition.get("codes") or [], page=page, page_size=page_size,
                            batch_size=batch_size, concurrency=concurrency, link_short_id=short_id,
                            include_details=include_details)
    if definition.get("mode", "filters") == "filters":
        return select_filters(bot_id, definition, page=page, page_size=page_size,
                              link_short_id=short_id, include_details=include_details)
    raise ValueError("unsupported saved link mode")

