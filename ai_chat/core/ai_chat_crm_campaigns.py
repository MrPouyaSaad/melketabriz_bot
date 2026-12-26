"""Campaign management on top of the existing Link Builder cache pipeline.

Campaigns store real Link Builder-compatible filters in the additive
``ai_chat_crm_campaigns`` table.  Refreshing a campaign uses the existing
``core.search_link_cache`` connector and the atomic generation publisher from
``core.search_link_refresh`` so the previous complete cache stays valid until a
new generation is ready.  The public campaign page only reads the snapshot; it
never calls the property source.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError

from ai_chat.core.ai_chat_crm_data import (
    CRMDataError,
    campaign_entries,
    campaign_history,
    campaign_submenus,
    campaigns,
    ensure_campaign_schema,
)

CAMPAIGN_BOT_ID = "tenant_001"
CAMPAIGN_LEASE_SECONDS = max(300, int(os.getenv("CAMPAIGN_CACHE_LEASE_SECONDS", "1800")))
_PUBLIC_SHORT_ID = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
_CODE = re.compile(r"[0-9]{1,32}$")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_FEATURES = ("elevator", "parking", "warehouse", "installation", "luxury", "ocasion", "urgent")
_FEATURE_LABELS = {
    "elevator": "آسانسور", "parking": "پارکینگ", "warehouse": "انباری",
    "installation": "نصبیات", "luxury": "لوکس", "ocasion": "معاوضه", "urgent": "فوری",
}
_CONSTRUCT_LABELS = {"complex": "مجتمع", "personal": "شخصی‌ساز", "tower": "برج"}
_DEED_LABELS = {"sixdong": "شش‌دانگ"}
_TRADE_LABELS = {"خرید": "خرید", "رهن و اجاره": "رهن و اجاره"}
_PTYPE_LABELS = {"آپارتمان": "آپارتمان", "خانه": "خانه ویلایی", "مغازه": "مغازه"}
# Top-level campaign categories shown in the panels and in the user-facing menu.
# The list is fixed; submenus under each category are managed by admins.
CAMPAIGN_CATEGORIES: tuple[dict[str, str], ...] = (
    {"value": "golden", "label": "فایل‌های طلایی"},
    {"value": "apartment", "label": "آپارتمان"},
    {"value": "house", "label": "خانه و حیاط"},
    {"value": "shop", "label": "مغازه"},
    {"value": "villa", "label": "ویلا"},
)
_CATEGORY_LABELS = {item["value"]: item["label"] for item in CAMPAIGN_CATEGORIES}
_CATEGORY_ORDER = tuple(item["value"] for item in CAMPAIGN_CATEGORIES)
_CATEGORY_BY_LABEL = {item["label"]: item["value"] for item in CAMPAIGN_CATEGORIES}
_CATEGORY_PTYPE = {"apartment": "آپارتمان", "house": "خانه", "shop": "مغازه"}
_SUBMENU_MAX_DEPTH = 2
_STATUS_FA = {
    "draft": "پیش‌نویس",
    "active": "فعال",
    "inactive": "غیرفعال",
    "preparing": "در حال دریافت",
    "error": "خطا",
    "deleted": "حذف‌شده",
}
_ACTIVE_STATUSES = {"active", "inactive", "preparing", "error"}
_MAX_CODES = 5000

# Public card allowlist: no admin metadata or source bookkeeping ever leaves.
_PUBLIC_CARD_FIELDS = (
    "code", "title", "area_name", "price", "price_text", "space", "space_text",
    "floor", "floor_text", "rooms", "units_per_floor", "direction", "total_floors",
    "build_type", "doc_type", "year", "price_per_meter", "description",
    "advantages", "details", "amenity_items", "descriptions", "display_text",
)


class CampaignError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)


def _now() -> int:
    return int(time.time())


def _fa(value) -> str:
    return str(value).translate(_FA_DIGITS)


def _fa_int(value) -> str:
    try:
        return _fa(f"{int(value):,}".replace(",", "٬"))
    except (TypeError, ValueError):
        return "—"


def _loads(value, default):
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _text(value, maximum: int = 1000) -> str:
    return str(value or "").strip()[:maximum]


def normalize_category(value: Any, *, allow_empty: bool = False) -> str:
    raw = str(value or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise CampaignError("دسته‌بندی کمپین را انتخاب کنید.")
    if raw in _CATEGORY_LABELS:
        return raw
    if raw in _CATEGORY_BY_LABEL:
        return _CATEGORY_BY_LABEL[raw]
    raise CampaignError("دسته‌بندی کمپین معتبر نیست.")


def infer_category(filters: Mapping[str, Any] | None, explicit: Any = "") -> str:
    """Resolve a campaign category: explicit choice, else ptype, else golden."""
    if str(explicit or "").strip():
        return normalize_category(explicit)
    ptype = str((filters or {}).get("ptype") or "").strip()
    for key, value in _CATEGORY_PTYPE.items():
        if ptype == value:
            return key
    return "golden"


def _category_label(category: str) -> str:
    return _CATEGORY_LABELS.get(category, _CATEGORY_LABELS["golden"])


def _int_or_none(value: Any):
    if value in (None, "", 0, "0"):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise CampaignError("منوی انتخاب‌شده معتبر نیست.") from None
    return parsed if parsed > 0 else None


def _number(value, *, integer: bool = False):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise CampaignError("عدد واردشده معتبر نیست.")
    text = str(value).translate(_DIGITS).replace(",", "").replace("٬", "").replace(" ", "").strip()
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        raise CampaignError("عدد واردشده معتبر نیست.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise CampaignError("عدد واردشده معتبر نیست.")
    if integer:
        if abs(number - round(number)) > 1e-9:
            raise CampaignError("این مقدار باید عدد صحیح باشد.")
        return int(round(number))
    return int(number) if abs(number - round(number)) < 1e-9 else number


def campaign_public_base(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    base = str(env.get("AI_CHAT_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not base:
        base = "https://advisor24.ir/ai-chat"
    return base


def campaign_link(short_id: str, env: Mapping[str, str] | None = None) -> str:
    if not short_id:
        return ""
    return campaign_public_base(env) + "/c/" + short_id


def _actor_fields(actor: Mapping[str, Any] | None) -> tuple[str, str, str]:
    actor = actor or {}
    subject = str(actor.get("subject") or actor.get("username") or "")[:255]
    username = str(actor.get("username") or subject or "")
    name = str(actor.get("name") or username or "مدیر سامانه").strip()[:200]
    return subject, username, name


def _area_directory(engine=None) -> tuple[dict[str, str], dict[str, Any]]:
    """Return id->name map and public source error, reusing area source cache."""
    try:
        from core.area_source import area_options_for_bot
        result = area_options_for_bot(CAMPAIGN_BOT_ID)
        areas = result.get("areas") or []
        return (
            {str(item.get("id")): str(item.get("name")) for item in areas if item.get("id")},
            {"error": result.get("error"), "stale": bool(result.get("stale"))},
        )
    except Exception:
        return {}, {"error": "فهرست مناطق از منبع دریافت نشد.", "stale": True}


def _region_category_options(area_map: Mapping[str, str]) -> list[dict[str, Any]]:
    """AI Chat's existing region categories resolved to source area IDs.

    Uses the exact same REGION_CATEGORIES and display-name aliases as the AI
    Chat region selector, and the exact (normalized, non-fuzzy) source resolver.
    Each display label keeps its own resolved IDs so labels that expand to two
    source neighborhoods (e.g. «منجم قره‌آقاج») toggle all of their IDs together.
    """
    try:
        from ai_chat.core.ai_chat_flow import REGION_CATEGORIES, canonical_region_names
        from core.area_source import resolve_area_names
    except Exception:
        return []
    directory = [{"id": aid, "name": name} for aid, name in (area_map or {}).items()]
    categories: list[dict[str, Any]] = []
    for cat_name, labels in REGION_CATEGORIES.items():
        items: list[dict[str, Any]] = []
        cat_ids: list[str] = []
        for label in labels:
            canonical = canonical_region_names([label])
            ids = resolve_area_names(directory, canonical).get("area_ids", []) if directory else []
            ids = [str(aid) for aid in ids if str(aid)]
            items.append({"label": label, "area_ids": ids})
            for aid in ids:
                if aid not in cat_ids:
                    cat_ids.append(aid)
        categories.append({
            "name": cat_name,
            "region_count": len(items),
            "area_ids": cat_ids,
            "items": items,
        })
    return categories


def filter_options(engine=None) -> dict[str, Any]:
    """Real Link Builder filter choices for the campaign form."""
    area_map, area_state = _area_directory(engine)
    groups: list[dict[str, Any]] = []
    if engine is not None:
        try:
            from core.models import RegionGroup
            with engine.begin() as conn:
                rows = conn.execute(select(RegionGroup).order_by(RegionGroup.name)).scalars().all()
            for row in rows:
                ids = _loads(row.region_ids_json, [])
                ids = [str(item) for item in ids if str(item).strip()] if isinstance(ids, list) else []
                groups.append({"id": row.id, "name": row.name, "region_ids": ids,
                               "region_count": len(ids)})
        except Exception:
            groups = []
    return {
        "ok": True,
        "trades": [{"value": value, "label": label} for value, label in _TRADE_LABELS.items()],
        "property_types": [{"value": value, "label": label} for value, label in _PTYPE_LABELS.items()],
        "deed_types": [{"value": value, "label": label} for value, label in _DEED_LABELS.items()],
        "construct_types": [{"value": value, "label": label} for value, label in _CONSTRUCT_LABELS.items()],
        "features": [{"value": value, "label": label} for value, label in _FEATURE_LABELS.items()],
        "categories": [{"value": item["value"], "label": item["label"]} for item in CAMPAIGN_CATEGORIES],
        "areas": [{"value": aid, "label": name} for aid, name in area_map.items()],
        "region_groups": groups,
        "region_categories": _region_category_options(area_map),
        "area_source_error": area_state.get("error") if not area_map else None,
        "area_source_stale": bool(area_state.get("stale")),
        "unsupported_note": "فیلتر سال ساخت در مسیر جستجوی واقعی منبع پشتیبانی نمی‌شود و در فرم نمایش داده نمی‌شود؛ بقیهٔ گزینه‌ها مطابق لینک‌ساز فعلی است.",
    }


def validate_filters(engine, payload: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """Validate a campaign filter payload using the same rules as Link Builder."""
    data = payload if isinstance(payload, dict) else {}
    mode = str(data.get("mode") or "filters").strip()
    if mode == "codes":
        raw = data.get("codes")
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple, set)):
            raw = []
        codes: list[str] = []
        seen: set[str] = set()
        for value in raw:
            for token in re.split(r"[\s,،;؛]+", str(value or "").translate(_DIGITS)):
                token = token.strip()
                if not token or token in seen:
                    continue
                if not re.fullmatch(r"[0-9]{1,32}", token):
                    raise CampaignError("کد آگهی باید فقط شامل عدد باشد.")
                seen.add(token)
                codes.append(token)
        if not codes:
            raise CampaignError("حداقل یک کد آگهی وارد کنید.")
        if len(codes) > _MAX_CODES:
            raise CampaignError("تعداد کدهای آگهی بیش از حد مجاز است.")
        labels = ["کدهای آگهی: " + _fa_int(len(codes)) + " فایل"]
        return {"mode": "codes", "codes": codes}, labels

    trade = _text(data.get("trade"), 30) or None
    if trade is not None and trade not in _TRADE_LABELS:
        raise CampaignError("نوع معامله انتخاب‌شده پشتیبانی نمی‌شود.")
    ptype = _text(data.get("ptype"), 60) or None
    if ptype in {"", "any"}:
        ptype = None
    if ptype is not None and ptype not in _PTYPE_LABELS:
        raise CampaignError("نوع ملک انتخاب‌شده پشتیبانی نمی‌شود.")

    area_ids = [str(item).strip() for item in (data.get("area_ids") or [])
                if str(item).strip()] if isinstance(data.get("area_ids"), (list, tuple, set)) else []
    area_ids = list(dict.fromkeys(area_ids))
    raw_groups = data.get("area_group_ids") or []
    group_ids = sorted({int(item) for item in raw_groups
                        if str(item).isdigit() and int(item) > 0}) if isinstance(raw_groups, (list, tuple, set)) else []
    grouped_ids: list[str] = []
    if group_ids and engine is not None:
        try:
            from core.models import RegionGroup
            with engine.begin() as conn:
                rows = conn.execute(select(RegionGroup).where(RegionGroup.id.in_(group_ids))).scalars().all()
            by_id = {row.id: row for row in rows}
        except Exception:
            by_id = {}
        group_ids = [gid for gid in group_ids if gid in by_id]
        for gid in group_ids:
            values = _loads(by_id[gid].region_ids_json, [])
            for value in values if isinstance(values, list) else []:
                value = str(value).strip()
                if value and value not in grouped_ids:
                    grouped_ids.append(value)
    if not data.get("area_ids_explicit", True) and grouped_ids:
        area_ids = list(dict.fromkeys(area_ids + grouped_ids))
    if data.get("area_all_selected"):
        area_ids = []
        group_ids = []
    area_map, _ = _area_directory(engine)
    if area_ids:
        try:
            from core.area_source import AreaSourceError, validate_source_area_ids
            area_ids = validate_source_area_ids(CAMPAIGN_BOT_ID, area_ids)
        except CampaignError:
            raise
        except Exception as exc:
            reason = getattr(exc, "reason", "")
            if reason == "invalid":
                raise CampaignError("یکی از مناطق انتخاب‌شده در فهرست فعلی منبع وجود ندارد.") from None
            raise CampaignError("فهرست مناطق منبع موقتاً در دسترس نیست؛ دوباره تلاش کنید.", 503) from None
        if not area_map:
            area_map, _ = _area_directory(engine)

    ranges = {}
    for low_key, high_key, label, integer in (
        ("price_min", "price_max", "قیمت", False),
        ("space_min", "space_max", "متراژ", False),
        ("floor_min", "floor_max", "طبقه", True),
        ("rooms_min", "rooms_max", "تعداد اتاق", True),
        ("total_floors_min", "total_floors_max", "کل طبقات", True),
        ("units_min", "units_max", "تعداد واحد در طبقه", True),
    ):
        low = _number(data.get(low_key), integer=integer)
        high = _number(data.get(high_key), integer=integer)
        if low is not None and low <= 0:
            raise CampaignError(f"حداقل {label} باید بیشتر از صفر باشد.")
        if high is not None and high <= 0:
            raise CampaignError(f"حداکثر {label} باید بیشتر از صفر باشد.")
        if low is not None and high is not None and low > high:
            raise CampaignError(f"بازهٔ {label} نامعتبر است.")
        ranges[low_key] = low
        ranges[high_key] = high

    constructs = data.get("construct_types") or []
    constructs = [str(x).strip() for x in constructs if str(x).strip()] if isinstance(constructs, (list, tuple, set)) else []
    if any(item not in _CONSTRUCT_LABELS for item in constructs):
        raise CampaignError("نوع ساخت انتخاب‌شده پشتیبانی نمی‌شود.")
    deeds = data.get("deed_types") or []
    deeds = [str(x).strip() for x in deeds if str(x).strip()] if isinstance(deeds, (list, tuple, set)) else []
    if any(item not in _DEED_LABELS for item in deeds):
        raise CampaignError("نوع سند انتخاب‌شده پشتیبانی نمی‌شود.")
    features = {}
    for name in _FEATURES:
        value = data.get(name)
        if value is False:
            raise CampaignError("حالت خاموش برای امکانات پشتیبانی نمی‌شود.")
        features[name] = True if value is True or str(value).lower() in {"1", "true", "on"} else None
    filters = {
        "mode": "filters",
        "trade": trade,
        "ptype": ptype,
        "area_ids": area_ids,
        "area_group_ids": group_ids,
        "area_all_selected": bool(data.get("area_all_selected")),
        "price_min": ranges["price_min"], "price_max": ranges["price_max"],
        "space_min": ranges["space_min"], "space_max": ranges["space_max"],
        "floor_min": ranges["floor_min"], "floor_max": ranges["floor_max"],
        "rooms_min": ranges["rooms_min"], "rooms_max": ranges["rooms_max"],
        "total_floors_min": ranges["total_floors_min"], "total_floors_max": ranges["total_floors_max"],
        "units_min": ranges["units_min"], "units_max": ranges["units_max"],
        "construct_types": list(dict.fromkeys(constructs)),
        "deed_types": list(dict.fromkeys(deeds)),
        **features,
    }
    return filters, build_filter_labels(filters, area_map)


def build_filter_labels(filters: dict[str, Any], area_map: dict[str, str] | None = None) -> list[str]:
    filters = filters or {}
    area_map = area_map or {}
    if str(filters.get("mode") or "filters") == "codes":
        codes = filters.get("codes") or []
        return ["کدهای آگهی: " + _fa_int(len(codes)) + " فایل"]
    labels: list[str] = []
    if filters.get("trade"):
        labels.append("نوع معامله: " + _TRADE_LABELS.get(str(filters["trade"]), str(filters["trade"])))
    if filters.get("ptype"):
        labels.append("نوع ملک: " + _PTYPE_LABELS.get(str(filters["ptype"]), str(filters["ptype"])))
    area_ids = [str(x) for x in (filters.get("area_ids") or []) if str(x)]
    if filters.get("area_all_selected"):
        labels.append("مناطق: سراسر تبریز (بدون محدودیت منطقه)")
    elif area_ids:
        names = [area_map.get(aid) for aid in area_ids]
        if all(names):
            labels.append("مناطق: " + "، ".join(names[:12]) + (" و موارد دیگر" if len(names) > 12 else ""))
        else:
            labels.append("مناطق: " + _fa_int(len(area_ids)) + " منطقه انتخاب‌شده")
    def money(value):
        try:
            return _fa_int(int(float(value))) + " تومان"
        except (TypeError, ValueError):
            return "—"
    def measure(value, unit="متر"):
        try:
            n = float(value)
            text = _fa(str(int(n))) if abs(n - round(n)) < 1e-9 else _fa(str(n))
            return text + " " + unit
        except (TypeError, ValueError):
            return "—"
    if filters.get("price_min") is not None or filters.get("price_max") is not None:
        labels.append("بودجه: " + money(filters.get("price_min")) + " تا " + money(filters.get("price_max")))
    if filters.get("space_min") is not None or filters.get("space_max") is not None:
        labels.append("متراژ: " + measure(filters.get("space_min")) + " تا " + measure(filters.get("space_max")))
    if filters.get("rooms_min") is not None or filters.get("rooms_max") is not None:
        lo = _fa_int(filters.get("rooms_min")) if filters.get("rooms_min") is not None else "—"
        hi = _fa_int(filters.get("rooms_max")) if filters.get("rooms_max") is not None else "—"
        labels.append(f"تعداد اتاق: {lo} تا {hi}")
    if filters.get("floor_min") is not None or filters.get("floor_max") is not None:
        lo = _fa_int(filters.get("floor_min")) if filters.get("floor_min") is not None else "—"
        hi = _fa_int(filters.get("floor_max")) if filters.get("floor_max") is not None else "—"
        labels.append(f"طبقه: {lo} تا {hi}")
    if filters.get("total_floors_min") is not None or filters.get("total_floors_max") is not None:
        lo = _fa_int(filters.get("total_floors_min")) if filters.get("total_floors_min") is not None else "—"
        hi = _fa_int(filters.get("total_floors_max")) if filters.get("total_floors_max") is not None else "—"
        labels.append(f"کل طبقات: {lo} تا {hi}")
    if filters.get("units_min") is not None or filters.get("units_max") is not None:
        lo = _fa_int(filters.get("units_min")) if filters.get("units_min") is not None else "—"
        hi = _fa_int(filters.get("units_max")) if filters.get("units_max") is not None else "—"
        labels.append(f"تعداد واحد در طبقه: {lo} تا {hi}")
    if filters.get("construct_types"):
        labels.append("نوع ساخت: " + "، ".join(_CONSTRUCT_LABELS.get(x, x) for x in filters["construct_types"]))
    if filters.get("deed_types"):
        labels.append("نوع سند: " + "، ".join(_DEED_LABELS.get(x, x) for x in filters["deed_types"]))
    features = [label for key, label in _FEATURE_LABELS.items() if filters.get(key) is True]
    if features:
        labels.append("امکانات: " + "، ".join(features))
    return labels


def _compact_toman(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    if number >= 1_000_000_000:
        amount = f"{number / 1_000_000_000:.1f}".rstrip("0").rstrip(".")
        return _fa(amount) + " میلیارد"
    if number >= 1_000_000:
        amount = f"{number / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return _fa(amount) + " میلیون"
    return _fa_int(number)


def _compact_measure(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    text = _fa(str(int(number))) if abs(number - round(number)) < 1e-9 else _fa(str(number))
    return text + " متر"


def _campaign_highlights(filters: dict[str, Any], area_map: dict[str, str] | None = None) -> dict[str, str]:
    """Short human labels for the three campaign card highlights."""
    filters = filters or {}
    area_map = area_map or {}
    if str(filters.get("mode") or "filters") == "codes":
        return {"area_label": "سراسر تبریز", "space_label": "بدون محدودیت", "budget_label": "بدون محدودیت"}
    area_ids = [str(x) for x in (filters.get("area_ids") or []) if str(x)]
    area_label = "سراسر تبریز"
    if area_ids and not filters.get("area_all_selected"):
        names = [area_map.get(aid) for aid in area_ids if area_map.get(aid)]
        if len(names) == 1:
            area_label = names[0]
        elif len(names) == 2:
            area_label = "، ".join(names)
        elif len(names) > 2:
            area_label = names[0] + " و " + _fa_int(len(names) - 1) + " منطقه"
        else:
            area_label = _fa_int(len(area_ids)) + " منطقه"
    low_s, high_s = filters.get("space_min"), filters.get("space_max")
    if low_s is not None and float(low_s or 0) <= 1:
        low_s = None
    if low_s is None and high_s is None:
        space_label = "بدون محدودیت"
    elif low_s is not None and high_s is not None:
        space_label = _compact_measure(low_s) + " تا " + _compact_measure(high_s)
    elif high_s is not None:
        space_label = "تا " + _compact_measure(high_s)
    else:
        space_label = "از " + _compact_measure(low_s)
    low_p, high_p = filters.get("price_min"), filters.get("price_max")
    if low_p is not None and float(low_p or 0) <= 1:
        low_p = None
    if low_p is None and high_p is None:
        budget_label = "بدون محدودیت"
    elif low_p is not None and high_p is not None:
        budget_label = _compact_toman(low_p) + " تا " + _compact_toman(high_p)
    elif high_p is not None:
        budget_label = "تا " + _compact_toman(high_p)
    else:
        budget_label = "از " + _compact_toman(low_p)
    return {"area_label": area_label, "space_label": space_label, "budget_label": budget_label}


def _has_any_filter(filters: dict[str, Any]) -> bool:
    if str(filters.get("mode") or "filters") == "codes":
        return bool(filters.get("codes"))
    for key in ("trade", "ptype", "price_min", "price_max", "space_min", "space_max",
                "floor_min", "floor_max", "rooms_min", "rooms_max",
                "total_floors_min", "total_floors_max", "units_min", "units_max"):
        if filters.get(key) not in (None, ""):
            return True
    for key in ("area_ids", "construct_types", "deed_types"):
        if filters.get(key):
            return True
    return any(filters.get(key) is True for key in _FEATURES)


def _public_media_url(value: Any) -> str:
    """Join stored relative media paths to the public CDN once."""
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith(("data:", "blob:")):
        return url
    try:
        from core.property_engine.normalizer import _absolute
        return str(_absolute(url) or "")
    except Exception:
        if url.startswith(("http://", "https://")):
            return url
        if url.startswith("//"):
            return "https:" + url
        from urllib.parse import quote
        path = quote(url.lstrip("/"), safe="/%._-~:()@!$&'()*+,;=")
        return "https://cdn.obizim.ir/" + path


def _campaign_images(row: dict[str, Any]) -> tuple[list[str], list[str]]:
    images = row.get("images") if isinstance(row.get("images"), list) else []
    thumbs = row.get("thumbnails") if isinstance(row.get("thumbnails"), list) else []
    urls, previews = [], []
    for index, item in enumerate(images or thumbs):
        preview = thumbs[index] if index < len(thumbs) else ""
        if isinstance(item, dict):
            preview = item.get("thumbnail") or preview
            item = item.get("image")
        url = _public_media_url(item or preview)
        preview_url = _public_media_url(preview) or url
        if url and url not in urls:
            urls.append(url)
            previews.append(preview_url)
            if len(urls) == 5:
                break
    return urls, previews


def _price_text(row: dict[str, Any]) -> str:
    value = str(row.get("price_text") or "").strip()
    if value:
        return value
    price = row.get("price")
    if price not in (None, ""):
        try:
            n = int(float(price))
            if n > 0:
                if n >= 1_000_000_000:
                    amount = f"{n / 1_000_000_000:.1f}".rstrip("0").rstrip(".")
                    return _fa(amount) + " میلیارد تومان"
                if n >= 1_000_000:
                    amount = f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".")
                    return _fa(amount) + " میلیون تومان"
                return _fa_int(n) + " تومان"
        except (TypeError, ValueError):
            pass
    return "قیمت ثبت نشده"


def public_property(row: dict[str, Any]) -> dict[str, Any]:
    """Allowlisted public card shape. Never includes internal bookkeeping."""
    row = row if isinstance(row, dict) else {}
    images, thumbnails = _campaign_images(row)
    space = row.get("space")
    space_text = str(row.get("space_text") or "").strip()
    if not space_text and space not in (None, ""):
        try:
            space_text = _fa_int(space).replace("٬", "٬") + " متر"
        except Exception:
            space_text = str(space) + " متر"
    code = str(row.get("code") or "").strip()
    out = {
        "code": code,
        "title": _text(row.get("title") or ("فایل " + code), 200),
        "area": _text(row.get("area_name") or row.get("area") or "", 120),
        "price_text": _price_text(row),
        "space_text": space_text,
        "rooms": row.get("rooms"),
        "floor_text": _text(row.get("floor_text") or "", 60),
        "build_type": _text(row.get("build_type") or "", 60),
        "doc_type": _text(row.get("doc_type") or "", 60),
        "year": row.get("year"),
        "description": _text(row.get("description") or "", 360),
        "image": images[0] if images else None,
        "images": images,
        "thumbnails": thumbnails,
        "amenities": [str(x) for x in (row.get("amenity_items") or []) if str(x).strip()][:10],
    }
    if out["rooms"] in (None, ""):
        out["rooms"] = None
    return out


class CampaignService:
    def __init__(self, engine, env: Mapping[str, str] | None = None):
        self.engine = engine
        self.env = os.environ if env is None else env

    def ensure(self) -> None:
        if self.engine is None:
            raise CampaignError("سرویس کمپین در دسترس نیست.", 503)
        ensure_campaign_schema(self.engine)
        self._backfill_legacy()

    def _backfill_legacy(self) -> None:
        try:
            with self.engine.begin() as conn:
                rows = conn.execute(select(campaigns).where(or_(
                    campaigns.c.short_id.is_(None), campaigns.c.short_id == ""))).mappings().all()
                for row in rows:
                    short_id = secrets.token_urlsafe(7).rstrip("=")
                    code = str(row.get("code") or "").strip()
                    raw_filters = str(row.get("filters_json") or "").strip()
                    if not raw_filters or raw_filters == "{}":
                        legacy_filters = {"mode": "codes", "codes": [code]} if code else {"mode": "filters"}
                    else:
                        legacy_filters = _loads(raw_filters, {"mode": "filters"})
                    values = {
                        "short_id": short_id,
                        "filters_json": _dump(legacy_filters),
                        "filter_labels_json": _dump(build_filter_labels(legacy_filters, {})),
                        "status": "active" if (raw_filters not in ("", "{}") or code) else "draft",
                        "is_active": bool(raw_filters not in ("", "{}") or code),
                        "created_by_name": str(row.get("created_by") or ""),
                        "updated_by": str(row.get("created_by") or ""),
                        "updated_at": int(row.get("created_at") or _now()),
                    }
                    conn.execute(update(campaigns).where(campaigns.c.id == row["id"]).values(**values))
        except Exception:
            pass

    def _submenu_rows(self, *, include_inactive: bool = True) -> list[dict[str, Any]]:
        stmt = select(campaign_submenus).order_by(
            campaign_submenus.c.category, campaign_submenus.c.sort_order, campaign_submenus.c.id)
        if not include_inactive:
            stmt = stmt.where(campaign_submenus.c.is_active.is_(True))
        with self.engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
        counts: dict[int, int] = {}
        try:
            with self.engine.begin() as conn:
                for (sid,) in conn.execute(select(campaigns.c.submenu_id).where(
                        campaigns.c.deleted_at.is_(None), campaigns.c.submenu_id.is_not(None))).all():
                    counts[int(sid)] = counts.get(int(sid), 0) + 1
        except Exception:
            counts = {}
        out: list[dict[str, Any]] = []
        for row in rows:
            category = str(row.get("category") or "")
            if category not in _CATEGORY_LABELS:
                continue
            out.append({
                "id": int(row["id"]),
                "category": category,
                "category_label": _category_label(category),
                "parent_id": int(row["parent_id"]) if row.get("parent_id") else None,
                "title": str(row.get("title") or ""),
                "sort_order": int(row.get("sort_order") or 0),
                "is_active": bool(row.get("is_active")),
                "campaign_count": counts.get(int(row["id"]), 0),
                "created_at": int(row.get("created_at") or 0),
                "updated_at": int(row.get("updated_at") or 0),
            })
        return out

    def _submenu_map(self) -> dict[int, dict[str, Any]]:
        return {row["id"]: row for row in self._submenu_rows(include_inactive=True)}

    def _submenu_by_id(self, submenu_id) -> dict[str, Any]:
        sid = _int_or_none(submenu_id)
        if not sid:
            raise CampaignError("زیرمنو یافت نشد.", 404)
        with self.engine.begin() as conn:
            row = conn.execute(select(campaign_submenus).where(
                campaign_submenus.c.id == sid)).mappings().first()
        if not row:
            raise CampaignError("زیرمنو یافت نشد.", 404)
        return dict(row)

    def _validate_submenu_for_campaign(self, category: str, submenu_id) -> int | None:
        sid = _int_or_none(submenu_id)
        if not sid:
            return None
        row = self._submenu_by_id(sid)
        if str(row.get("category") or "") != category:
            raise CampaignError("منوی انتخاب‌شده متعلق به این دسته‌بندی نیست.")
        with self.engine.begin() as conn:
            child = conn.execute(select(campaign_submenus.c.id).where(
                campaign_submenus.c.parent_id == sid)).first()
        if child:
            raise CampaignError("این منو خودش زیرمنو دارد؛ کمپین را به زیرمنوی نهایی وصل کنید.")
        return sid

    def submenus(self) -> dict[str, Any]:
        self.ensure()
        return {"ok": True, "items": self._submenu_rows(include_inactive=True),
                "categories": [{"value": item["value"], "label": item["label"]} for item in CAMPAIGN_CATEGORIES]}

    def create_submenu(self, actor: Mapping[str, Any], data: dict[str, Any],
                       now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        data = data if isinstance(data, dict) else {}
        category = normalize_category(data.get("category"))
        title = _text(data.get("title"), 200)
        if len(title) < 2:
            raise CampaignError("عنوان منو را وارد کنید (حداقل ۲ نویسه).")
        parent_id = _int_or_none(data.get("parent_id"))
        if parent_id:
            parent = self._submenu_by_id(parent_id)
            if str(parent.get("category") or "") != category:
                raise CampaignError("منوی والد متعلق به این دسته‌بندی نیست.")
            if parent.get("parent_id"):
                raise CampaignError("فقط دو سطح منو پشتیبانی می‌شود؛ منوی سطح دوم نمی‌تواند فرزند داشته باشد.")
        raw_order = data.get("sort_order")
        if raw_order in (None, ""):
            siblings = [r for r in self._submenu_rows()
                        if r["category"] == category and r["parent_id"] == parent_id]
            sort_order = (max(r["sort_order"] for r in siblings) + 1) if siblings else 1
        else:
            try:
                sort_order = int(raw_order)
            except (TypeError, ValueError):
                raise CampaignError("ترتیب نمایش باید عدد باشد.") from None
        is_active = bool(data.get("is_active", True))
        _actor_fields(actor)
        with self.engine.begin() as conn:
            result = conn.execute(campaign_submenus.insert().values(
                category=category, parent_id=parent_id, title=title,
                sort_order=sort_order, is_active=is_active, created_at=now, updated_at=now))
            new_id = int(result.inserted_primary_key[0])
        item = next((r for r in self._submenu_rows(include_inactive=True) if r["id"] == new_id), None)
        return {"ok": True, "item": item}

    def update_submenu(self, actor: Mapping[str, Any], submenu_id, data: dict[str, Any],
                       now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        data = data if isinstance(data, dict) else {}
        row = self._submenu_by_id(submenu_id)
        values: dict[str, Any] = {"updated_at": now}
        if "title" in data:
            title = _text(data.get("title"), 200)
            if len(title) < 2:
                raise CampaignError("عنوان منو را وارد کنید (حداقل ۲ نویسه).")
            values["title"] = title
        if "sort_order" in data:
            try:
                values["sort_order"] = int(data.get("sort_order") or 0)
            except (TypeError, ValueError):
                raise CampaignError("ترتیب نمایش باید عدد باشد.") from None
        if "is_active" in data:
            values["is_active"] = bool(data.get("is_active"))
        _actor_fields(actor)
        with self.engine.begin() as conn:
            conn.execute(update(campaign_submenus).where(
                campaign_submenus.c.id == int(row["id"])).values(**values))
        item = next((r for r in self._submenu_rows(include_inactive=True) if r["id"] == int(row["id"])), None)
        return {"ok": True, "item": item}

    def delete_submenu(self, actor: Mapping[str, Any], submenu_id, now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        row = self._submenu_by_id(submenu_id)
        sid = int(row["id"])
        with self.engine.begin() as conn:
            child = conn.execute(select(campaign_submenus.c.id).where(
                campaign_submenus.c.parent_id == sid)).first()
            if child:
                raise CampaignError("ابتدا زیرمنوهای این منو را حذف کنید.")
            detached = conn.execute(update(campaigns).where(
                campaigns.c.submenu_id == sid).values(submenu_id=None, updated_at=now)).rowcount or 0
            conn.execute(campaign_submenus.delete().where(campaign_submenus.c.id == sid))
        return {"ok": True, "deleted": True, "id": sid, "detached": int(detached)}

    def _row_by_id(self, campaign_id) -> dict[str, Any]:
        try:
            cid = int(campaign_id)
        except (TypeError, ValueError):
            raise CampaignError("کمپین یافت نشد.", 404) from None
        with self.engine.begin() as conn:
            row = conn.execute(select(campaigns).where(campaigns.c.id == cid)).mappings().first()
        if not row:
            raise CampaignError("کمپین یافت نشد.", 404)
        return dict(row)

    def _row_by_short_id(self, short_id: str) -> dict[str, Any] | None:
        short_id = str(short_id or "").strip()
        if not _PUBLIC_SHORT_ID.fullmatch(short_id):
            return None
        with self.engine.begin() as conn:
            row = conn.execute(select(campaigns).where(campaigns.c.short_id == short_id)).mappings().first()
        return dict(row) if row else None

    def _status_key(self, row: Mapping[str, Any]) -> str:
        if row.get("deleted_at"):
            return "deleted"
        status = str(row.get("status") or "draft")
        if status == "draft":
            return "draft"
        cache_status = str(row.get("cache_status") or "pending")
        if cache_status == "preparing":
            return "preparing"
        if cache_status == "error":
            return "error"
        if not row.get("is_active") or status == "inactive":
            return "inactive"
        return "active"

    def _present(self, row: Mapping[str, Any], submenu_map: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
        status_key = self._status_key(row)
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        labels = _loads(row.get("filter_labels_json"), [])
        if not isinstance(labels, list):
            labels = []
        stored_category = str(row.get("category") or "").strip()
        category = stored_category if stored_category in _CATEGORY_LABELS else infer_category(filters)
        submenu_id = _int_or_none(row.get("submenu_id"))
        submenu_title = ""
        submenu_path: list[str] = []
        submenu_active = False
        if submenu_id:
            if submenu_map is None:
                try:
                    submenu_map = self._submenu_map()
                except Exception:
                    submenu_map = {}
            node = (submenu_map or {}).get(submenu_id)
            if node:
                parent = (submenu_map or {}).get(node.get("parent_id")) if node.get("parent_id") else None
                submenu_path = ([str(parent["title"])] if parent else []) + [str(node["title"])]
                submenu_title = str(node["title"])
                submenu_active = bool(node.get("is_active"))
        public_link = campaign_link(str(row.get("short_id") or ""), self.env) if not row.get("deleted_at") else ""
        return {
            "id": int(row["id"]),
            "title": str(row.get("title") or "کمپین بدون نام"),
            "description": str(row.get("description") or ""),
            "category": category,
            "category_label": _category_label(category),
            "submenu_id": submenu_id,
            "submenu_title": submenu_title,
            "submenu_path": submenu_path,
            "submenu_active": submenu_active,
            "filters": filters,
            "filter_labels": labels,
            "builder": str(row.get("created_by_name") or row.get("created_by") or "—"),
            "created_by_name": str(row.get("created_by_name") or row.get("created_by") or "—"),
            "created_at": int(row.get("created_at") or 0),
            "updated_by": str(row.get("updated_by") or ""),
            "updated_at": int(row.get("updated_at") or row.get("created_at") or 0),
            "last_cache_refresh_at": int(row["last_cache_refresh_at"]) if row.get("last_cache_refresh_at") else None,
            "last_cache_attempt_at": int(row["last_cache_attempt_at"]) if row.get("last_cache_attempt_at") else None,
            "cache_attempts": int(row.get("cache_attempts") or 0),
            "cache_status": str(row.get("cache_status") or "pending"),
            "cache_error": str(row.get("cache_error") or ""),
            "cache_count": int(row.get("cache_count") or 0),
            "cache_pages": int(row.get("cache_pages") or 0),
            "file_count": int(row.get("cache_count") or 0),
            "status": status_key,
            "status_fa": _STATUS_FA.get(status_key, "نامشخص"),
            "is_active": bool(row.get("is_active")) and not row.get("deleted_at"),
            "is_draft": status_key == "draft",
            "link": public_link,
            "public_url": public_link,
            "entry_count": int(row.get("entry_count") or 0),
            "chat_entry_count": int(row.get("chat_entry_count") or 0),
            "last_entry_at": int(row["last_entry_at"]) if row.get("last_entry_at") else None,
            "deleted_at": int(row["deleted_at"]) if row.get("deleted_at") else None,
        }

    def list(self, *, include_deleted: bool = False, creator: str = "",
             category: str = "") -> dict[str, Any]:
        self.ensure()
        stmt = select(campaigns).order_by(campaigns.c.created_at.desc(), campaigns.c.id.desc())
        if not include_deleted:
            stmt = stmt.where(campaigns.c.deleted_at.is_(None))
        with self.engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
        if creator:
            rows = [r for r in rows if str(r.get("created_by_name") or r.get("created_by") or "") == creator]
        submenu_map = self._submenu_map()
        items = [self._present(r, submenu_map) for r in rows]
        category_filter = ""
        if str(category or "").strip() and str(category).strip() in _CATEGORY_LABELS:
            category_filter = str(category).strip()
        if category_filter:
            items = [x for x in items if x["category"] == category_filter]
        by_category = {key: sum(1 for x in items if x["category"] == key) for key in _CATEGORY_ORDER}
        summary = {
            "total": len(items),
            "active": sum(1 for x in items if x["status"] == "active"),
            "inactive": sum(1 for x in items if x["status"] in {"inactive", "draft"}),
            "preparing": sum(1 for x in items if x["status"] == "preparing"),
            "error": sum(1 for x in items if x["status"] == "error"),
            "files": sum(x["cache_count"] for x in items),
            "entries": sum(x["entry_count"] for x in items),
            "chat_entries": sum(x["chat_entry_count"] for x in items),
            "by_category": by_category,
            "categories": [{"value": item["value"], "label": item["label"],
                            "count": by_category.get(item["value"], 0)} for item in CAMPAIGN_CATEGORIES],
        }
        creators: dict[str, dict[str, Any]] = {}
        for item in items:
            key = item["builder"]
            bucket = creators.setdefault(key, {"name": key, "campaigns": 0, "files": 0, "entries": 0, "active": 0})
            bucket["campaigns"] += 1
            bucket["files"] += item["cache_count"]
            bucket["entries"] += item["entry_count"]
            bucket["active"] += 1 if item["status"] == "active" else 0
        return {"ok": True, "items": items, "summary": summary,
                "creators": sorted(creators.values(), key=lambda x: (-x["campaigns"], x["name"]))}

    def _history_add(self, conn, campaign_id: int, action: str, actor_name: str,
                     actor_subject: str = "", detail: str = "", now: int | None = None) -> None:
        conn.execute(campaign_history.insert().values(
            campaign_id=int(campaign_id), action=action,
            actor_subject=str(actor_subject or "")[:255], actor_name=str(actor_name or "")[:200],
            detail=str(detail or "")[:1000], created_at=int(now or _now()),
        ))

    def history(self, campaign_id, limit: int = 50) -> list[dict[str, Any]]:
        self.ensure()
        row = self._row_by_id(campaign_id)
        labels = {
            "created": "ایجاد کمپین", "edited": "ویرایش اطلاعات",
            "filters_updated": "تغییر فیلترها", "activated": "فعال‌سازی",
            "deactivated": "غیرفعال‌سازی", "deleted": "حذف کمپین",
            "cache_started": "شروع دریافت فایل‌ها", "cache_refreshed": "به‌روزرسانی فایل‌ها",
            "cache_failed": "خطا در به‌روزرسانی فایل‌ها",
        }
        with self.engine.begin() as conn:
            rows = conn.execute(select(campaign_history).where(
                campaign_history.c.campaign_id == int(row["id"])).order_by(
                campaign_history.c.id.desc()).limit(int(limit))).mappings().all()
        return [{
            "id": int(r["id"]), "action": str(r["action"]),
            "action_fa": labels.get(str(r["action"]), "رویداد کمپین"),
            "actor_name": str(r["actor_name"] or "سامانه"),
            "detail": str(r["detail"] or ""),
            "created_at": int(r["created_at"] or 0),
        } for r in rows]

    def detail(self, campaign_id, *, include_rows: bool = True) -> dict[str, Any]:
        self.ensure()
        row = self._row_by_id(campaign_id)
        item = self._present(row, self._submenu_map())
        if include_rows:
            rows: list[dict[str, Any]] = []
            try:
                filters = _loads(row.get("filters_json"), {"mode": "filters"})
                from core import search_link_cache
                status, cached, _ = search_link_cache.read_snapshot_rows(
                    CAMPAIGN_BOT_ID, str(row.get("short_id") or ""), filters,
                    str(row.get("environment") or "production"))
                rows = [public_property(r) for r in cached[:60]]
            except Exception:
                rows = []
            item["preview_rows"] = rows
        item["history"] = self.history(campaign_id, limit=40)
        return {"ok": True, "item": item}

    def options(self) -> dict[str, Any]:
        self.ensure()
        options = filter_options(self.engine)
        options["submenus"] = self._submenu_rows(include_inactive=True)
        return options

    def preview_count(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ensure()
        filters, labels = validate_filters(self.engine, payload)
        if filters.get("mode") == "codes":
            return {"ok": True, "count": len(filters.get("codes") or []), "exact": True,
                    "note": "تعداد کدهای آگهی انتخاب‌شده", "filter_labels": labels}
        try:
            from bot.api_client import fetch_properties
            from core.search_link_cache import _build_filters, _source, source_page_has_more
            source = _source(CAMPAIGN_BOT_ID)
            result = fetch_properties(_build_filters(filters), page=1, limit=1, source=source)
            if not result or not result.get("status"):
                raise CampaignError("منبع آگهی‌ها موقتاً در دسترس نیست؛ دوباره تلاش کنید.", 503)
            rows = result.get("list") if isinstance(result.get("list"), list) else []
            pagination = result.get("pagination") if isinstance(result.get("pagination"), dict) else {}
            total = None
            for key in ("total", "total_count", "totalCount"):
                if pagination.get(key) is not None:
                    total = pagination.get(key)
                    break
            if total is None and pagination.get("total_pages") is not None:
                total = pagination.get("total_pages")
            if total is not None:
                try:
                    return {"ok": True, "count": int(total), "exact": True,
                            "note": "تعداد فایل‌های منطبق در منبع", "filter_labels": labels}
                except (TypeError, ValueError):
                    pass
            has_more = source_page_has_more(result, page_limit=1, row_count=len(rows))
            return {"ok": True, "count": len(rows), "exact": not has_more,
                    "note": ("حداقل " + _fa_int(len(rows)) + " فایل؛ منبع تعداد دقیق را اعلام نکرد") if has_more
                    else "تعداد فایل‌های منطبق در منبع", "filter_labels": labels}
        except CampaignError:
            raise
        except Exception:
            raise CampaignError("بررسی تعداد فایل‌ها ناموفق بود؛ دوباره تلاش کنید.", 503) from None

    def create(self, actor: Mapping[str, Any], data: dict[str, Any], *, draft: bool = False,
               now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        title = _text(data.get("title"), 200)
        description = _text(data.get("description"), 1500)
        if len(title) < 2:
            raise CampaignError("نام کمپین را وارد کنید (حداقل ۲ نویسه).")
        payload = data.get("filters") if isinstance(data.get("filters"), dict) else data
        filters, labels = validate_filters(self.engine, payload)
        if not draft and not _has_any_filter(filters):
            raise CampaignError("حداقل یک فیلتر انتخاب کنید تا کمپین قابل دریافت باشد.")
        category = infer_category(filters, data.get("category"))
        submenu_id = self._validate_submenu_for_campaign(category, data.get("submenu_id"))
        subject, username, display_name = _actor_fields(actor)
        short_id = ""
        for _ in range(8):
            candidate = secrets.token_urlsafe(7).rstrip("=")
            with self.engine.begin() as conn:
                clash = conn.execute(select(campaigns.c.id).where(campaigns.c.short_id == candidate)).first()
            if not clash:
                short_id = candidate
                break
        if not short_id:
            raise CampaignError("ساخت لینک اختصاصی انجام نشد؛ دوباره تلاش کنید.", 503)
        slug = "cmp-" + secrets.token_hex(6)
        status = "draft" if draft else "active"
        single_code = filters["codes"][0] if filters.get("mode") == "codes" and len(filters["codes"]) == 1 else ""
        try:
            with self.engine.begin() as conn:
                result = conn.execute(campaigns.insert().values(
                    slug=slug, title=title, code=single_code, created_by=username,
                    created_at=now, short_id=short_id, description=description,
                    filters_json=_dump(filters), filter_labels_json=_dump(labels),
                    category=category, submenu_id=submenu_id,
                    environment=str(self.env.get("BOT_ENVIRONMENT") or "production")[:20],
                    status=status, is_active=not draft,
                    created_by_subject=subject, created_by_name=display_name,
                    updated_by=display_name, updated_at=now,
                    cache_status="pending", cache_count=0, cache_pages=0,
                    cache_attempts=0, entry_count=0, chat_entry_count=0,
                ))
                campaign_id = int(result.inserted_primary_key[0])
                self._history_add(conn, campaign_id, "created", display_name, subject,
                                  ("کمپین به‌صورت پیش‌نویس در دسته «" + _category_label(category) + "» ذخیره شد")
                                  if draft else
                                  ("کمپین در دسته «" + _category_label(category) + "» ایجاد شد"), now)
        except IntegrityError:
            raise CampaignError("ثبت کمپین با تداخل انجام نشد؛ دوباره تلاش کنید.", 503) from None
        refresh = None
        if not draft:
            refresh = self.start_refresh(campaign_id, actor=actor, now=now)
        detail = self.detail(campaign_id, include_rows=False)
        detail["refresh"] = refresh
        return detail

    def update(self, actor: Mapping[str, Any], campaign_id, data: dict[str, Any],
               now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        row = self._row_by_id(campaign_id)
        if row.get("deleted_at"):
            raise CampaignError("این کمپین حذف شده است.", 404)
        title = _text(data.get("title"), 200)
        if len(title) < 2:
            raise CampaignError("نام کمپین را وارد کنید (حداقل ۲ نویسه).")
        description = _text(data.get("description"), 1500)
        payload = data.get("filters") if isinstance(data.get("filters"), dict) else None
        old_filters = _loads(row.get("filters_json"), {"mode": "filters"})
        new_filters = old_filters
        labels = _loads(row.get("filter_labels_json"), [])
        filters_changed = False
        if payload is not None:
            new_filters, labels = validate_filters(self.engine, payload)
            filters_changed = _dump(new_filters) != _dump(old_filters)
        is_draft = str(row.get("status") or "draft") == "draft"
        if not is_draft and not _has_any_filter(new_filters):
            raise CampaignError("حداقل یک فیلتر انتخاب کنید تا کمپین قابل دریافت باشد.")
        old_category = (str(row.get("category") or "").strip()
                        if str(row.get("category") or "").strip() in _CATEGORY_LABELS
                        else infer_category(old_filters))
        new_category = old_category
        if "category" in data and str(data.get("category") or "").strip():
            new_category = normalize_category(data.get("category"))
        old_submenu_id = _int_or_none(row.get("submenu_id"))
        if "submenu_id" in data:
            new_submenu_id = self._validate_submenu_for_campaign(new_category, data.get("submenu_id"))
        elif old_submenu_id:
            try:
                new_submenu_id = self._validate_submenu_for_campaign(new_category, old_submenu_id)
            except CampaignError:
                new_submenu_id = None
        else:
            new_submenu_id = None
        placement_changed = (new_category != old_category) or (new_submenu_id != old_submenu_id)
        subject, username, display_name = _actor_fields(actor)
        values: dict[str, Any] = {
            "title": title, "description": description,
            "category": new_category, "submenu_id": new_submenu_id,
            "updated_by": display_name, "updated_at": now,
        }
        if filters_changed:
            values.update({
                "filters_json": _dump(new_filters), "filter_labels_json": _dump(labels),
                "cache_status": "pending", "cache_error": None,
                "code": new_filters["codes"][0] if new_filters.get("mode") == "codes" and len(new_filters.get("codes") or []) == 1 else "",
            })
        with self.engine.begin() as conn:
            conn.execute(update(campaigns).where(and_(
                campaigns.c.id == int(row["id"]), campaigns.c.deleted_at.is_(None))).values(**values))
            action = "filters_updated" if filters_changed else "edited"
            if filters_changed:
                detail_text = "فیلترها تغییر کرد و دریافت فایل‌ها آغاز می‌شود"
            elif placement_changed:
                detail_text = "دسته‌بندی یا منوی کمپین تغییر کرد (دسته «" + _category_label(new_category) + "»)"
            else:
                detail_text = "اطلاعات کمپین ویرایش شد"
            self._history_add(conn, int(row["id"]), action, display_name, subject, detail_text, now)
        refresh = None
        if filters_changed and not is_draft and row.get("is_active"):
            refresh = self.start_refresh(int(row["id"]), actor=actor, now=now)
        detail = self.detail(row["id"], include_rows=False)
        detail["filters_changed"] = filters_changed
        detail["refresh"] = refresh
        return detail

    def toggle(self, actor: Mapping[str, Any], campaign_id, active: bool,
               now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        row = self._row_by_id(campaign_id)
        if row.get("deleted_at"):
            raise CampaignError("این کمپین حذف شده است.", 404)
        subject, username, display_name = _actor_fields(actor)
        row_id = int(row["id"])
        with self.engine.begin() as conn:
            conn.execute(update(campaigns).where(campaigns.c.id == row_id).values(
                is_active=bool(active), status="active" if active else "inactive",
                updated_by=display_name, updated_at=now))
            self._history_add(conn, row_id, "activated" if active else "deactivated",
                              display_name, subject,
                              "لینک اختصاصی فعال شد" if active else "لینک اختصاصی غیرفعال شد", now)
        refresh = None
        if active:
            row = self._row_by_id(row_id)
            cache_status = str(row.get("cache_status") or "pending")
            if cache_status in {"pending", "error"} or not row.get("last_cache_refresh_at") or row.get("cache_count") is None:
                refresh = self.start_refresh(row_id, actor=actor, now=now)
        detail = self.detail(row_id, include_rows=False)
        detail["refresh"] = refresh
        return detail

    def soft_delete(self, actor: Mapping[str, Any], campaign_id, now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        row = self._row_by_id(campaign_id)
        if row.get("deleted_at"):
            return {"ok": True, "deleted": True, "already_deleted": True}
        subject, username, display_name = _actor_fields(actor)
        with self.engine.begin() as conn:
            conn.execute(update(campaigns).where(campaigns.c.id == int(row["id"])).values(
                deleted_at=now, deleted_by=display_name, is_active=False, status="deleted",
                updated_by=display_name, updated_at=now,
                cache_lease_token=None, cache_lease_until=None))
            self._history_add(conn, int(row["id"]), "deleted", display_name, subject,
                              "کمپین به‌صورت نرم حذف شد و لینک عمومی غیرفعال شد", now)
        return {"ok": True, "deleted": True, "id": int(row["id"])}

    # -- cache refresh ---------------------------------------------------
    def _claim_lease(self, campaign_id: int, now: int) -> str | None:
        token = secrets.token_hex(24)
        with self.engine.begin() as conn:
            result = conn.execute(update(campaigns).where(and_(
                campaigns.c.id == int(campaign_id),
                campaigns.c.deleted_at.is_(None),
                or_(campaigns.c.cache_lease_until.is_(None), campaigns.c.cache_lease_until < now),
            )).values(
                cache_lease_token=token, cache_lease_until=now + CAMPAIGN_LEASE_SECONDS,
                cache_status="preparing", cache_error=None,
                last_cache_attempt_at=now, cache_attempts=campaigns.c.cache_attempts + 1,
            ))
        return token if result.rowcount == 1 else None

    def start_refresh(self, campaign_id, *, actor: Mapping[str, Any] | None = None,
                      now: int | None = None) -> dict[str, Any]:
        self.ensure()
        now = int(now or _now())
        row = self._row_by_id(campaign_id)
        if row.get("deleted_at"):
            raise CampaignError("این کمپین حذف شده است.", 404)
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        if not _has_any_filter(filters):
            raise CampaignError("این کمپین هنوز فیلتری ندارد؛ ابتدا فیلترها را ویرایش کنید.")
        token = self._claim_lease(int(row["id"]), now)
        if not token:
            return {"started": False, "already_running": True, "status": "preparing"}
        subject, username, display_name = _actor_fields(actor)
        with self.engine.begin() as conn:
            self._history_add(conn, int(row["id"]), "cache_started", display_name or "سامانه",
                              subject, "دریافت فایل‌های منطبق آغاز شد", now)
        thread = threading.Thread(
            target=_background_refresh,
            args=(self.engine, dict(self.env), int(row["id"]), token,
                  display_name or "سامانه", subject),
            name="campaign-cache-" + str(row["id"]), daemon=True,
        )
        thread.start()
        return {"started": True, "already_running": False, "status": "preparing"}

    def _execute_refresh(self, campaign_id: int, token: str, actor_name: str, actor_subject: str) -> bool:
        from core import search_link_cache as link_cache
        from core import search_link_refresh as link_refresh
        row = self._row_by_id(campaign_id)
        short_id = str(row.get("short_id") or "")
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        environment = str(row.get("environment") or self.env.get("BOT_ENVIRONMENT") or "production")
        staging_id = "_campaign_stage_" + token[:12]
        now = _now()
        try:
            if not short_id or row.get("deleted_at"):
                raise CampaignError("کمپین در دسترس نیست.", 404)
            staged = link_refresh._stage_pages(CAMPAIGN_BOT_ID, filters, environment, staging_id)
            latest = self._row_by_id(campaign_id)
            if (latest.get("deleted_at") or latest.get("short_id") != short_id
                    or _loads(latest.get("filters_json"), {}) != filters
                    or latest.get("cache_lease_token") != token):
                # An edit or delete happened during source I/O; never overwrite it.
                with self.engine.begin() as conn:
                    conn.execute(update(campaigns).where(and_(
                        campaigns.c.id == int(campaign_id),
                        campaigns.c.cache_lease_token == token)).values(
                        cache_lease_token=None, cache_lease_until=None))
                return False
            link_refresh._publish_pages(CAMPAIGN_BOT_ID, short_id, filters, environment, staged)
            total = sum(int(item.get("result_count") or len(item.get("rows") or [])) for item in staged)
            pages = len(staged)
            finished = _now()
            with self.engine.begin() as conn:
                result = conn.execute(update(campaigns).where(and_(
                    campaigns.c.id == int(campaign_id),
                    campaigns.c.cache_lease_token == token,
                    campaigns.c.deleted_at.is_(None),
                )).values(
                    cache_status="ready", cache_error=None, cache_count=int(total),
                    cache_pages=int(pages), last_cache_refresh_at=finished,
                    cache_lease_token=None, cache_lease_until=None,
                ))
                if result.rowcount == 1:
                    self._history_add(conn, int(campaign_id), "cache_refreshed", actor_name or "سامانه",
                                      actor_subject, f"{_fa_int(total)} فایل در {_fa_int(pages)} صفحه ذخیره شد", finished)
            return True
        except Exception as exc:
            try:
                from core.app_logging import record_log
                record_log(level="ERROR", category="ai_chat_crm_campaign.cache",
                           bot_id=CAMPAIGN_BOT_ID, message="campaign cache refresh failed",
                           technical_detail=exc)
            except Exception:
                pass
            finished = _now()
            try:
                with self.engine.begin() as conn:
                    conn.execute(update(campaigns).where(and_(
                        campaigns.c.id == int(campaign_id),
                        campaigns.c.cache_lease_token == token)).values(
                        cache_status="error",
                        cache_error="دریافت فایل‌ها ناموفق بود؛ فایل‌های سالم قبلی حفظ شدند. دوباره تلاش کنید.",
                        cache_lease_token=None, cache_lease_until=None,
                    ))
                    self._history_add(conn, int(campaign_id), "cache_failed", actor_name or "سامانه",
                                      actor_subject, "به‌روزرسانی ناموفق بود؛ کش قبلی حفظ شد", finished)
            except Exception:
                pass
            return False
        finally:
            try:
                staging_dir = link_cache._link_dir(CAMPAIGN_BOT_ID, staging_id)
                if staging_dir.name.startswith("_campaign_stage_") and staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
            except Exception:
                pass

    def refresh_campaign_sync(self, campaign_id, *, actor: Mapping[str, Any] | None = None,
                              now: int | None = None) -> bool:
        """Synchronous refresh used by tests and the nightly scheduler."""
        self.ensure()
        now = int(now or _now())
        row = self._row_by_id(campaign_id)
        if row.get("deleted_at"):
            raise CampaignError("این کمپین حذف شده است.", 404)
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        if not _has_any_filter(filters):
            raise CampaignError("این کمپین هنوز فیلتری ندارد.")
        token = self._claim_lease(int(row["id"]), now)
        if not token:
            return False
        subject, username, display_name = _actor_fields(actor)
        with self.engine.begin() as conn:
            self._history_add(conn, int(row["id"]), "cache_started", display_name or "سامانه",
                              subject, "دریافت فایل‌های منطبق آغاز شد", now)
        return self._execute_refresh(int(row["id"]), token, display_name or "سامانه", subject)

    # -- public read and attribution ------------------------------------
    def public_data(self, short_id: str) -> dict[str, Any]:
        if self.engine is None:
            return {"ok": False, "state": "unavailable"}
        try:
            row = self._row_by_short_id(short_id)
        except Exception:
            return {"ok": False, "state": "unavailable"}
        if not row:
            return {"ok": False, "state": "not_found"}
        current_env = str(self.env.get("BOT_ENVIRONMENT") or "production").strip() or "production"
        if str(row.get("environment") or "production").strip() != current_env:
            return {"ok": False, "state": "not_found"}
        if row.get("deleted_at") or not row.get("is_active") or str(row.get("status") or "").lower() in ("draft", "inactive"):
            return {"ok": False, "state": "disabled"}
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        environment = str(row.get("environment") or "production")
        try:
            from core import search_link_cache
            status, cached, _ = search_link_cache.read_snapshot_rows(
                CAMPAIGN_BOT_ID, short_id, filters, environment)
        except Exception:
            status, cached = "not_prepared", []
        cache_state = "ready" if status in {"ready", "ready_empty"} else (
            "preparing" if str(row.get("cache_status") or "") in {"pending", "preparing"} or status == "preparing"
            else "error" if str(row.get("cache_status") or "") == "error" else "preparing")
        rows = [public_property(item) for item in cached]
        labels = _loads(row.get("filter_labels_json"), [])
        if not isinstance(labels, list):
            labels = []
        category = str(row.get("category") or "").strip()
        if category not in _CATEGORY_LABELS:
            category = infer_category(filters)

        return {
            "ok": True,
            "state": "active",
            "title": str(row.get("title") or "کمپین املاک"),
            "description": str(row.get("description") or ""),
            "category": category,
            "category_label": _category_label(category),
            "filter_labels": [str(x) for x in labels],
            "cache_state": cache_state,
            "count": len(rows),
            "rows": rows,
            "last_refresh_at": int(row["last_cache_refresh_at"]) if row.get("last_cache_refresh_at") else None,
            "chat_url": "/ai-chat/c/" + short_id + "/start",
        }

    def public_list(self) -> list[dict[str, Any]]:
        if self.engine is None:
            return []
        try:
            self.ensure()
        except Exception:
            return []
        current_env = str(self.env.get("BOT_ENVIRONMENT") or "production").strip() or "production"
        try:
            with self.engine.begin() as conn:
                rows = [dict(r) for r in conn.execute(
                    select(campaigns).where(
                        campaigns.c.deleted_at.is_(None),
                        campaigns.c.is_active.is_(True),
                    ).order_by(campaigns.c.id.desc())).mappings().all()]
        except Exception:
            return []
        out = []
        area_map: dict[str, str] = {}
        area_map_loaded = False
        submenu_map = self._submenu_map()
        for row in rows:
            status = str(row.get("status") or "").strip().lower()
            if status in ("draft", "inactive"):
                continue
            row_env = str(row.get("environment") or "production").strip() or "production"
            if row_env != current_env:
                continue
            short_id = str(row.get("short_id") or "").strip()
            if not short_id:
                continue
            filters = _loads(row.get("filters_json"), {"mode": "filters"})
            if not area_map_loaded and isinstance(filters.get("area_ids"), list) and filters.get("area_ids"):
                area_map_loaded = True
                try:
                    area_map, _ = _area_directory(self.engine)
                except Exception:
                    area_map = {}
            count = 0
            snapshot_ok = False
            try:
                from core import search_link_cache
                environment = row_env
                _status, cached, _ = search_link_cache.read_snapshot_rows(
                    CAMPAIGN_BOT_ID, short_id, filters, environment)
                count = len(cached or [])
                snapshot_ok = True
            except Exception as exc:
                # Never hide an active campaign because the snapshot reader is
                # unavailable: fall back to the persisted cache bookkeeping.
                count = 0
                snapshot_ok = False
                try:
                    from core.app_logging import record_log
                    record_log(level="WARNING", category="ai_chat_campaigns",
                               message="public_list snapshot read failed; using cache bookkeeping",
                               technical_detail=f"{short_id}: {type(exc).__name__}")
                except Exception:
                    pass
            if not snapshot_ok and count <= 0:
                cache_ready = str(row.get("cache_status") or "").strip().lower() == "ready"
                try:
                    count = int(row.get("cache_count") or 0)
                except (TypeError, ValueError):
                    count = 0
                if cache_ready and count > 0:
                    pass
                elif not cache_ready:
                    count = max(count, 1)
            if count <= 0:
                continue
            highlights = _campaign_highlights(filters, area_map)
            category = str(row.get("category") or "").strip()
            if category not in _CATEGORY_LABELS:
                category = infer_category(filters)
            submenu_id = _int_or_none(row.get("submenu_id"))
            submenu_title = ""
            submenu_path: list[str] = []
            if submenu_id and submenu_id in submenu_map:
                node = submenu_map[submenu_id]
                parent = submenu_map.get(node.get("parent_id")) if node.get("parent_id") else None
                submenu_path = ([str(parent["title"])] if parent else []) + [str(node["title"])]
                submenu_title = str(node["title"])
            out.append({
                "short_id": short_id,
                "title": str(row.get("title") or "کمپین املاک"),
                "description": str(row.get("description") or ""),
                "category": category,
                "category_label": _category_label(category),
                "submenu_id": submenu_id,
                "submenu_title": submenu_title,
                "submenu_path": submenu_path,
                "count": count,
                "status": status or "active",
                "status_label": ("فعال" if status in ("", "active", "published", "running")
                                 else "در حال برگزاری"),
                "last_refresh_at": int(row["last_cache_refresh_at"]) if row.get("last_cache_refresh_at") else None,
                "area_label": highlights["area_label"],
                "space_label": highlights["space_label"],
                "budget_label": highlights["budget_label"],
                "public_url": campaign_link(short_id, self.env),
            })
        return out

    def public_menu(self, items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Two-level dropdown menu tree for users; empty campaigns/submenus are hidden."""
        if items is None:
            items = self.public_list()
        try:
            self.ensure()
            submenus = self._submenu_rows(include_inactive=True)
        except Exception:
            submenus = []
        by_category: dict[str, list[dict[str, Any]]] = {}
        for item in items or []:
            by_category.setdefault(str(item.get("category") or "golden"), []).append(item)
        menu: list[dict[str, Any]] = []
        for category in _CATEGORY_ORDER:
            cat_items = by_category.get(category) or []
            cat_submenus = [s for s in submenus if s["category"] == category]
            active_ids = {s["id"] for s in cat_submenus if s["is_active"]}
            known_parents = {s["id"] for s in cat_submenus if not s["parent_id"]}
            parents = [s for s in cat_submenus if not s["parent_id"] or s["parent_id"] not in known_parents]
            children_by_parent: dict[int, list[dict[str, Any]]] = {}
            for s in cat_submenus:
                if s["parent_id"]:
                    children_by_parent.setdefault(s["parent_id"], []).append(s)
            direct: list[dict[str, Any]] = []
            attached: dict[int, list[dict[str, Any]]] = {}
            for item in cat_items:
                sid = _int_or_none(item.get("submenu_id"))
                if sid and sid in active_ids:
                    attached.setdefault(sid, []).append(item)
                else:
                    # Campaigns without an active submenu stay visible directly under their category.
                    direct.append(item)
            submenu_nodes: list[dict[str, Any]] = []
            for parent in parents:
                if not parent["is_active"]:
                    continue
                own = attached.get(parent["id"], [])
                child_nodes: list[dict[str, Any]] = []
                for child in children_by_parent.get(parent["id"], []):
                    if not child["is_active"]:
                        continue
                    child_items = attached.get(child["id"], [])
                    if not child_items:
                        continue
                    child_nodes.append({
                        "id": child["id"], "title": child["title"], "count": len(child_items),
                        "campaigns": child_items, "children": [],
                    })
                if not own and not child_nodes:
                    continue
                submenu_nodes.append({
                    "id": parent["id"], "title": parent["title"],
                    "count": len(own) + sum(node["count"] for node in child_nodes),
                    "campaigns": own, "children": child_nodes,
                })
            total_count = len(direct) + sum(node["count"] for node in submenu_nodes)
            if total_count <= 0:
                continue
            menu.append({
                "value": category,
                "label": _category_label(category),
                "count": total_count,
                "campaigns": direct,
                "submenus": submenu_nodes,
            })
        return menu

    def record_event(self, short_id: str, event_type: str, *, visitor_token: str = "",
                     session_token: str = "") -> bool:
        """Record anonymous campaign entry/chat attribution with daily dedupe."""
        if self.engine is None or event_type not in {
            "entry", "unique_visit", "view", "view_listing", "property_view",
            "like", "visit_request", "conversation_start", "chat_entry",
            "demand_create", "conversion", "chat_started",
        }:
            return False
        try:
            self.ensure()
            row = self._row_by_short_id(short_id)
            if not row or row.get("deleted_at") or not row.get("is_active") or row.get("status") == "draft":
                return False
            now = _now()
            digest_source = visitor_token or session_token or str(now)
            visitor_hash = hashlib.sha256(str(digest_source).encode("utf-8")).hexdigest()
            session_hash = hashlib.sha256(str(session_token or "").encode("utf-8")).hexdigest() if session_token else ""
            day = datetime.now(timezone.utc).date().isoformat()
            dedupe = hashlib.sha256(
                f"{event_type}:{row['id']}:{visitor_hash}:{day}".encode("utf-8")).hexdigest()
            with self.engine.begin() as conn:
                exists = conn.execute(select(campaign_entries.c.id).where(
                    campaign_entries.c.dedupe_key == dedupe)).first()
                if exists:
                    return False
                conn.execute(campaign_entries.insert().values(
                    campaign_id=int(row["id"]), event_type=event_type, visitor_hash=visitor_hash,
                    session_hash=session_hash, dedupe_key=dedupe, created_at=now))
                if event_type in {"entry", "chat_entry"}:
                    column = campaigns.c.chat_entry_count if event_type == "chat_entry" else campaigns.c.entry_count
                    conn.execute(update(campaigns).where(campaigns.c.id == int(row["id"])).values(
                        **{column.name: column + 1, "last_entry_at": now}))
            return True
        except Exception:
            return False


def _background_refresh(engine, env: dict[str, str], campaign_id: int, token: str,
                        actor_name: str, actor_subject: str) -> None:
    try:
        service = CampaignService(engine, env=env)
        service._execute_refresh(campaign_id, token, actor_name, actor_subject)
    except Exception:
        try:
            with engine.begin() as conn:
                conn.execute(update(campaigns).where(and_(
                    campaigns.c.id == int(campaign_id),
                    campaigns.c.cache_lease_token == token)).values(
                    cache_status="error", cache_error="دریافت فایل‌ها ناموفق بود؛ دوباره تلاش کنید.",
                    cache_lease_token=None, cache_lease_until=None))
        except Exception:
            pass


def refresh_due_campaigns(heartbeat: Callable[[], bool] | None = None) -> tuple[int, int, list[str]]:
    """Scheduled hook used by ``core.search_link_refresh.run_refresh``."""
    from core.db import engine as default_engine
    service = CampaignService(default_engine, env=os.environ)
    service.ensure()
    refreshed = failed = 0
    errors: list[str] = []
    with default_engine.begin() as conn:
        rows = [dict(r) for r in conn.execute(select(campaigns).where(and_(
            campaigns.c.deleted_at.is_(None),
            campaigns.c.is_active.is_(True),
            campaigns.c.status != "draft",
            campaigns.c.short_id.is_not(None),
        )).order_by(campaigns.c.id)).mappings().all()]
    # Refresh campaigns strictly one at a time (never in parallel) so the
    # source API is not hammered and each campaign keeps its own lease.
    for row in rows:
        if heartbeat is not None and not heartbeat():
            errors.append("lease lost during campaign refresh")
            failed += len(rows) - refreshed - failed
            break
        filters = _loads(row.get("filters_json"), {"mode": "filters"})
        if not _has_any_filter(filters):
            continue
        try:
            ok = service.refresh_campaign_sync(int(row["id"]),
                                               actor={"name": "به‌روزرسانی خودکار", "subject": "system:scheduled"})
            if ok:
                refreshed += 1
            else:
                # Busy lease means another refresh owns the campaign; not a failure.
                latest = service._row_by_id(row["id"])
                if str(latest.get("cache_status") or "") != "preparing":
                    failed += 1
        except Exception as exc:
            failed += 1
            errors.append(str(exc)[:200])
    return refreshed, failed, errors


def record_public_entry(short_id: str, visitor_token: str) -> bool:
    try:
        from core.db import engine as default_engine
        return CampaignService(default_engine, env=os.environ).record_event(
            short_id, "entry", visitor_token=visitor_token)
    except Exception:
        return False


def record_chat_attribution(short_id: str, session_token: str) -> bool:
    try:
        from core.db import engine as default_engine
        return CampaignService(default_engine, env=os.environ).record_event(
            short_id, "chat_entry", session_token=session_token)
    except Exception:
        return False
