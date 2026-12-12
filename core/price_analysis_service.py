"""Owner-facing price-distribution report over the live property source.

The service walks the same Unified Property Engine provider/normalizer path as
the rest of the platform. It never writes to property files, never invents
prices, and never returns owner or customer contact data. One aggregated
dataset drives the chart, the table and the Persian text report.

Caching: a short TTL cache keyed by bot and filters, with one lock per key so
two browser tabs cannot stampede the provider.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import date, datetime, timezone
from typing import Any

from core.price_analysis import (
    PriceBand,
    classify_price,
    is_valid_price,
    load_bands,
)
from core.property_engine.models import PropertyEngineError, TradeType
from core.property_engine.normalizer import normalize_property
from core.property_engine.provider import MelkTabrizProvider
from core.property_engine.registry import provider_params_for, all_category_ids

PAGE_LIMIT = 100
MAX_PAGES = max(1, int(os.getenv("ADVISOR24_PRICE_ANALYSIS_MAX_PAGES", "80") or "80"))
CACHE_TTL_SECONDS = max(30, int(os.getenv("ADVISOR24_PRICE_ANALYSIS_CACHE_TTL", "600") or "600"))
DATE_FIELDS = ("publishedAt", "publishDate", "createdAt", "updatedAt")
_DATE_LABELS = {
    "publishedAt": "تاریخ انتشار",
    "publishDate": "تاریخ انتشار",
    "createdAt": "تاریخ ثبت",
    "updatedAt": "تاریخ آخرین به‌روزرسانی",
}
_RENTAL_FAMILY = {TradeType.RENT, TradeType.MORTGAGE, TradeType.RENT_AND_MORTGAGE}

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


class PriceAnalysisError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fa_digits(text: str) -> str:
    return str(text).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _num_text(value: Any) -> str:
    try:
        return _fa_digits(f"{float(value):,.1f}".rstrip("0").rstrip("."))
    except (TypeError, ValueError):
        return _fa_digits("0")


def _list_of(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        parts = list(value)
    else:
        parts = [value]
    return [str(item).strip() for item in parts if str(item).strip()]


def _money(value: Any) -> int | None:
    if value in (None, "", False):
        return None
    from core.property_engine.engine import parse_money_toman
    parsed = parse_money_toman(value)
    if parsed is None:
        raise PriceAnalysisError("مقدار قیمت معتبر نیست")
    return int(parsed)


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise PriceAnalysisError("تاریخ فیلتر معتبر نیست؛ قالب درست YYYY-MM-DD است") from None


def normalize_filters(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(raw or {})
    trade = str(data.get("trade_type") or "sale").strip()
    if trade not in {"sale", "rent"}:
        raise PriceAnalysisError("نوع معامله باید فروش یا رهن و اجاره باشد")
    known = set(all_category_ids())
    property_types = [item for item in _list_of(data.get("property_types") or data.get("property_type"))]
    unknown = [item for item in property_types if item not in known]
    if unknown:
        raise PriceAnalysisError("نوع ملک انتخاب‌شده شناخته‌شده نیست")
    publication = str(data.get("publication") or "published").strip()
    if publication not in {"published", "all"}:
        raise PriceAnalysisError("وضعیت انتشار انتخاب‌شده معتبر نیست")
    price_min = _money(data.get("price_min"))
    price_max = _money(data.get("price_max"))
    if price_min is not None and price_max is not None and price_min > price_max:
        raise PriceAnalysisError("کمینه بازه قیمت از بیشینه بزرگ‌تر است")
    date_from = _parse_date(data.get("date_from"))
    date_to = _parse_date(data.get("date_to"))
    if date_from and date_to and date_from > date_to:
        raise PriceAnalysisError("تاریخ شروع بعد از تاریخ پایان است")
    return {
        "trade_type": trade,
        "property_types": property_types,
        "area_ids": _list_of(data.get("area_ids") or data.get("area_id")),
        "publication": publication,
        "price_min": price_min,
        "price_max": price_max,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
    }


def provider_for(bot_id: str) -> MelkTabrizProvider:
    """Live provider. The local preview script replaces this function only."""
    return MelkTabrizProvider()


def source_for(bot_id: str) -> dict[str, Any] | None:
    try:
        from core.property_sources import read_source_config, source_config_path
        source = read_source_config(source_config_path(bot_id))
        return source if isinstance(source, dict) and source else None
    except Exception:
        return None


def _query_params(filters: dict[str, Any], category_id: str | None) -> dict[str, Any]:
    rental = filters["trade_type"] == "rent"
    params: dict[str, Any] = {
        "tradeTypeName": "رهن و اجاره" if rental else "فروش",
        "sort": "-deposite_price" if rental else "-totalPrice",
    }
    if category_id:
        params.update(provider_params_for(category_id))
    if filters["area_ids"]:
        params["area"] = ",".join(filters["area_ids"])
    if filters["price_min"] is not None:
        key = "inputs[deposite_price][gte]" if rental else "inputs[totalPrice][gte]"
        params[key] = filters["price_min"]
    if filters["price_max"] is not None:
        key = "inputs[deposite_price][lte]" if rental else "inputs[totalPrice][lte]"
        params[key] = filters["price_max"]
    return params


def _row_date(raw: dict[str, Any]) -> tuple[date | None, str | None]:
    for key in DATE_FIELDS:
        value = raw.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            stamp = float(value)
            if stamp > 10_000_000_000:
                stamp /= 1000.0
            try:
                return datetime.fromtimestamp(stamp, tz=timezone.utc).date(), key
            except (OverflowError, OSError, ValueError):
                continue
        text = str(value).strip()
        try:
            return date.fromisoformat(text[:10]), key
        except ValueError:
            continue
    return None, None


def _price_for(prop, trade: str) -> int | float | None:
    if trade == "rent":
        return prop.pricing.deposit
    return prop.pricing.total_price


def _compute(bot_id: str, filters: dict[str, Any], bands: list[PriceBand],
             band_meta: dict[str, Any], max_pages: int,
             provider: MelkTabrizProvider) -> dict[str, Any]:
    started = time.perf_counter()
    source = source_for(bot_id)
    rental = filters["trade_type"] == "rent"
    categories: list[str | None] = list(filters["property_types"]) or [None]
    if len(categories) > 8:
        raise PriceAnalysisError("حداکثر ۸ نوع ملک را می‌توان هم‌زمان تحلیل کرد")

    seen: set[str] = set()
    rows_received = 0
    duplicates = 0
    scanned = 0
    filtered = 0
    unpriced = 0
    hidden_price = 0
    invalid_price = 0
    missing_date = 0
    counts = {band.key: 0 for band in bands}
    walked_pages = 0
    truncated = False
    total_pages: int | None = None
    total_count: int | None = None
    date_field: str | None = None
    date_from = date.fromisoformat(filters["date_from"]) if filters["date_from"] else None
    date_to = date.fromisoformat(filters["date_to"]) if filters["date_to"] else None
    price_filtered = filters["price_min"] is not None or filters["price_max"] is not None
    calls_before = getattr(provider, "calls", 0)

    for category in categories:
        params = _query_params(filters, category)
        page = 1
        while True:
            if page > max_pages:
                truncated = True
                break
            page_data = provider.search_list_page(
                {**params, "page": page, "limit": PAGE_LIMIT}, source=source)
            walked_pages += 1
            rows = page_data.get("list") or []
            pagination = page_data.get("pagination") or {}
            rows_received += len(rows)
            if pagination.get("total_pages"):
                total_pages = max(int(total_pages or 0), int(pagination["total_pages"]))
            if pagination.get("total_count"):
                total_count = max(int(total_count or 0), int(pagination["total_count"]))

            for raw in rows:
                if not isinstance(raw, dict):
                    continue
                code = str(raw.get("code") or "").strip()
                identity = code or str(raw.get("_id") or "").strip()
                if not identity:
                    continue
                if identity in seen:
                    duplicates += 1
                    continue
                seen.add(identity)
                scanned += 1

                prop = normalize_property(raw, source_kind="list",
                                          source_id=str((source or {}).get("source_id") or "melketabriz"),
                                          source_version=str((source or {}).get("source_version") or "1"))
                if filters["publication"] == "published" and not prop.is_published:
                    filtered += 1
                    continue
                if filters["property_types"]:
                    if prop.category_id not in filters["property_types"]:
                        filtered += 1
                        continue
                if rental:
                    if prop.trade_type is not TradeType.OTHER and prop.trade_type not in _RENTAL_FAMILY:
                        filtered += 1
                        continue
                else:
                    if prop.trade_type not in (TradeType.SALE, TradeType.OTHER):
                        filtered += 1
                        continue

                row_date, field = _row_date(raw)
                if field:
                    date_field = date_field or field
                if date_from or date_to:
                    if row_date is None:
                        missing_date += 1
                        filtered += 1
                        continue
                    if date_from and row_date < date_from:
                        filtered += 1
                        continue
                    if date_to and row_date > date_to:
                        filtered += 1
                        continue

                price = _price_for(prop, filters["trade_type"])
                if price_filtered:
                    if not is_valid_price(price):
                        filtered += 1
                        continue
                    if filters["price_min"] is not None and price < filters["price_min"]:
                        filtered += 1
                        continue
                    if filters["price_max"] is not None and price > filters["price_max"]:
                        filtered += 1
                        continue

                if prop.pricing.hide_price:
                    hidden_price += 1
                    unpriced += 1
                    continue
                if price is None:
                    unpriced += 1
                    continue
                band = classify_price(price, bands)
                if band is None:
                    invalid_price += 1
                    continue
                counts[band.key] += 1

            if not pagination.get("has_more"):
                break
            page += 1

    valid_priced = sum(counts.values())
    band_rows = []
    for band in bands:
        count = counts[band.key]
        band_rows.append({
            **band.to_dict(),
            "count": count,
            "percent": round(count * 100.0 / valid_priced, 1) if valid_priced else 0.0,
        })
    populated = [(index, row) for index, row in enumerate(band_rows) if row["count"] > 0]
    most = max(populated, key=lambda item: (item[1]["count"], -item[0]))[1] if populated else None
    least = min(populated, key=lambda item: (item[1]["count"], item[0]))[1] if populated else None
    top3 = sorted((row["percent"] for row in band_rows), reverse=True)[:3]

    partial = truncated or bool(total_count and scanned < total_count)
    coverage_note = ""
    if truncated:
        coverage_note = (f"پوشش کامل نیست: فقط {_num_text(walked_pages)} صفحه از حداکثر "
                         f"{_num_text(max_pages)} صفحه خوانده شد. اعداد، آمار کل بازار نیست.")
    elif total_count and scanned < total_count:
        coverage_note = (f"پوشش کامل نیست: {_num_text(scanned)} فایل یکتا از "
                         f"{_num_text(total_count)} فایل منبع خوانده شد. اعداد، آمار کل بازار نیست.")
    elif total_pages and walked_pages < total_pages:
        coverage_note = (f"پوشش کامل نیست: {_num_text(walked_pages)} صفحه از "
                         f"{_num_text(total_pages)} صفحه خوانده شد.")

    trade_label = "رهن و اجاره" if rental else "فروش"
    status_label = "منتشرشده" if filters["publication"] == "published" else "همه وضعیت‌ها"
    warnings: list[str] = []
    if unpriced:
        hidden_note = f" ({_num_text(hidden_price)} فایل با قیمت پنهان)" if hidden_price else ""
        warnings.append(f"{_num_text(unpriced)} فایل قیمت معتبر ندارد و در محاسبه سهم بازه‌ها وارد نشده است{hidden_note}.")
    if invalid_price:
        warnings.append(f"{_num_text(invalid_price)} فایل قیمت خارج از محدوده معتبر داشت و کنار گذاشته شد.")
    if duplicates:
        warnings.append(f"{_num_text(duplicates)} ردیف تکراری حذف شد؛ هر فایل یک بار شمرده شده است.")
    if missing_date:
        warnings.append(f"{_num_text(missing_date)} فایل تاریخ معتبر نداشت و با فیلتر تاریخ کنار گذاشته شد.")
    if coverage_note:
        warnings.append(coverage_note)
    if valid_priced == 0:
        warnings.append("هیچ فایلی با قیمت معتبر در این فیلتر یافت نشد؛ سهم بازه‌ها محاسبه نشد.")
    if filters["date_from"] or filters["date_to"]:
        warnings.append(f"فیلتر تاریخ بر پایه «{_DATE_LABELS.get(date_field or '', 'تاریخ موجود در داده')}» اعمال شد.")
    if not date_field:
        warnings.append("منبع برای این فایل‌ها تاریخ انتشار معتبر برنمی‌گرداند؛ فیلتر تاریخ فقط وقتی اعمال می‌شود که داده موجود باشد.")

    paragraphs: list[str] = []
    paragraphs.append(
        f"در این تحلیل {_num_text(scanned)} فایل {trade_label} {status_label} بررسی شد و "
        f"{_num_text(valid_priced)} فایل قیمت معتبر داشت.")
    if most:
        paragraphs.append(
            f"پرتراکم‌ترین بازه «{most['label']} میلیارد تومان» با {_num_text(most['count'])} فایل است؛ "
            f"سهم آن {_num_text(most['percent'])} درصد از فایل‌های دارای قیمت معتبر است.")
        paragraphs.append(
            f"کم‌تراکم‌ترین بازهٔ دارای فایل «{least['label']} میلیارد تومان» با "
            f"{_num_text(least['count'])} فایل و سهم {_num_text(least['percent'])} درصد است.")
        paragraphs.append(
            f"سه بازهٔ نخست در مجموع {_num_text(sum(top3))} درصد از فایل‌های قیمت‌دار را تشکیل می‌دهند.")
    else:
        paragraphs.append("برای این فیلتر بازه‌ای با فایل قیمت‌دار وجود ندارد.")
    if unpriced or invalid_price:
        paragraphs.append(
            f"{_num_text(unpriced)} فایل بدون قیمت معتبر و {_num_text(invalid_price)} فایل با قیمت نامعتبر "
            f"از مخرج درصدها کنار گذاشته شدند.")
    paragraphs.append(
        "این گزارش فقط توزیع قیمت پیشنهادی فایل‌ها را نشان می‌دهد و درباره ارزش معامله، مالیات یا روند بازار نتیجه‌گیری نمی‌کند.")

    duration_ms = int((time.perf_counter() - started) * 1000)
    payload = {
        "ok": True,
        "bot_id": bot_id,
        "generated_at": _iso_now(),
        "computed_at": _iso_now(),
        "duration_ms": duration_ms,
        "from_cache": False,
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "cache_expires_in_seconds": CACHE_TTL_SECONDS,
        "data_mode": "preview" if getattr(provider, "is_fixture", False) else "live",
        "bands": band_rows,
        "summary": {
            "scanned": scanned,
            "rows_received": rows_received,
            "duplicates": duplicates,
            "filtered": filtered,
            "valid_priced": valid_priced,
            "unpriced": unpriced,
            "hidden_price": hidden_price,
            "invalid_price": invalid_price,
            "missing_date": missing_date,
            "most_band": most,
            "least_band": least,
            "concentration_top3_percent": round(sum(top3), 1),
        },
        "report": {"paragraphs": paragraphs, "warnings": warnings},
        "coverage": {
            "pages_walked": walked_pages,
            "total_pages": total_pages,
            "total_count": total_count,
            "max_pages": max_pages,
            "provider_calls": max(0, getattr(provider, "calls", 0) - calls_before),
            "truncated": truncated,
            "partial": partial,
            "note": coverage_note,
        },
        "filters": filters,
        "date_field": date_field,
        "date_field_label": _DATE_LABELS.get(date_field or "", None),
        "bands_config": band_meta,
    }
    return payload


def _copy(payload: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(payload, ensure_ascii=False))


def report(bot_id: str, filters_raw: dict[str, Any] | None = None, *,
           force: bool = False, provider: MelkTabrizProvider | None = None,
           max_pages: int | None = None) -> dict[str, Any]:
    """Return one cached or fresh distribution report. Never raises HTTP types."""
    filters = normalize_filters(filters_raw)
    bands, band_meta = load_bands()
    limit = max(1, min(int(max_pages or MAX_PAGES), 500))
    key_material = json.dumps([bot_id, filters, limit], sort_keys=True, ensure_ascii=False)
    key = hashlib.sha256(key_material.encode("utf-8")).hexdigest()
    provider = provider or provider_for(bot_id)

    def cached_copy(expires: float) -> dict[str, Any]:
        payload = _copy(_CACHE[key][1])
        payload["from_cache"] = True
        payload["checked_at"] = _iso_now()
        payload["cache_expires_in_seconds"] = max(0, int(expires - time.monotonic()))
        return payload

    now = time.monotonic()
    with _GUARD:
        hit = _CACHE.get(key)
        if hit and not force and hit[0] > now:
            return cached_copy(hit[0])
        lock = _LOCKS.setdefault(key, threading.Lock())
    with lock:
        if not force:
            with _GUARD:
                hit = _CACHE.get(key)
                if hit and hit[0] > time.monotonic():
                    return cached_copy(hit[0])
        payload = _compute(bot_id, filters, bands, band_meta, limit, provider)
        with _GUARD:
            _CACHE[key] = (time.monotonic() + CACHE_TTL_SECONDS, payload)
            if len(_CACHE) > 64:
                oldest = min(_CACHE, key=lambda item: _CACHE[item][0])
                _CACHE.pop(oldest, None)
                _LOCKS.pop(oldest, None)
        return _copy(payload)


def clear_cache() -> None:
    with _GUARD:
        _CACHE.clear()
        _LOCKS.clear()


def provider_error_message(exc: PropertyEngineError) -> tuple[int, str]:
    kind = exc.info.kind
    if kind in {"timeout", "network"}:
        return 504, "منبع فایل‌ها پاسخ نداد. اتصال را بررسی کنید و دوباره تلاش کنید."
    if kind == "rate_limited":
        return 503, "منبع فایل‌ها تعداد درخواست را محدود کرد. چند لحظه بعد دوباره تلاش کنید."
    if kind == "unauthorized":
        return 502, "دسترسی به منبع فایل‌ها تأیید نشد. تنظیمات منبع این بات را بررسی کنید."
    if kind == "invalid_request":
        return 422, "منبع فایل‌ها این فیلترها را نپذیرفت. فیلترها را ساده‌تر کنید."
    return 503, "منبع فایل‌ها فعلاً در دسترس نیست. دوباره تلاش کنید."
