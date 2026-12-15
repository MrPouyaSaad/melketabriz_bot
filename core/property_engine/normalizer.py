"""Provider payload -> NormalizedProperty (Phase 4.3, 9, 10).

Pure and transport-free: accepts list rows and /properties/info/by-code
payloads. Structured fields (inputs/details) are authoritative for values;
customerDescriptionList is preserved as description text and is never
converted into verified amenities or used to overwrite structured values.
Known contradictions are recorded as DataQualityIssue, never auto-fixed.
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

from .models import (
    DataQualityIssue, DynamicAttribute, NormalizedProperty, Pricing,
    PropertyMediaItem, PublicationStatus, TradeType,
)
from .registry import resolve_category_id

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
CDN_BASE = "https://cdn.obizim.ir"

_INPUT_LABELS = {
    "space": "متراژ", "floor": "طبقه", "room_whole": "تعداد اتاق",
    "floor_whole": "کل طبقات", "unit": "تعداد واحد در طبقه", "year": "سال ساخت",
    "direction": "موقعیت", "side": "موقعیت", "construct_type": "نوع سازه", "sanad": "نوع سند",
    "land_area": "متراژ زمین", "commercial_area": "متراژ تجاری",
    "x_unit": "عرض قطعه", "floor_area": "متراژ کف",
    "balcony_area": "متراژ بالکن", "basement_area": "متراژ زیرزمین",
    "shop_height": "ارتفاع مغازه", "height": "ارتفاع",
    "front_length": "طول دهنه", "passage_area": "متراژ گذر",
    "passage": "متراژ گذر", "build_percent": "درصد ساخت",
    "exchangeable": "قابلیت معاوضه", "elevator": "آسانسور",
    "parking": "پارکینگ", "warehouse": "انباری",
}

# Central Persian labels for provider amenity/feature tokens. English tokens
# are translated only through this explicit map; unknown tokens are kept
# verbatim and logged for review (never guessed).
_FA_LABELS = {
    "elevator": "آسانسور", "parking": "پارکینگ",
    "extraparking": "پارکینگ اضافی", "warehouse": "انباری",
    "masterroom": "مستردار", "balconi": "حیاط دار",
    "installation": "نصبیات", "dublex": "دوبلکس",
    "reconstruct": "بازسازی شده", "security": "نگهبانی",
    "lobby": "لابی", "hall": "تالار و پذیرایی",
    "gym": "سالن ورزشی", "kindergarten": "مهد کودک",
    "cctv": "دوربین مداربسته", "view": "چشم انداز(ویو)",
    "pool": "استخر", "sauna": "سونا", "jacuzzi": "جکوزی",
        "swimming_pool": "استخر", "fitness": "سالن ورزشی",
    "balcony": "حیاط دار", "terrace": "حیاط دار", "storage": "انباری",
    "garden": "حیاط دار", "yard": "حیاط دار",
    "master_bedroom": "مستردار",
    "fireplace": "شومینه", "central_heating": "گرمایش مرکزی",
    "floor_heating": "گرمایش از کف", "air_condition": "تهویه مطبوع",
    "air_conditioning": "تهویه مطبوع", "split": "اسپلیت", "cooler": "کولر",
    "dishwasher": "ماشین ظرفشویی", "washing_machine": "ماشین لباسشویی",
    "internet": "اینترنت", "guard": "نگهبانی",
    "reception": "لابی", "visitor_parking": "پارکینگ مهمان",
    "covered_parking": "پارکینگ مسقف", "open_parking": "پارکینگ روباز",
    "roof_garden": "روف گاردن", "furnished": "مبله",
    "kitchen": "آشپزخانه", "island": "جزیره آشپزخانه", "closet": "کمد دیواری",
        "walk_in_closet": "کلوزت",
    "guest_room": "اتاق مهمان", "maid_room": "اتاق سرایداری",
    "fire_alarm": "اعلام حریق", "generator": "ژنراتور برق",
    "backup_power": "برق اضطراری", "solar": "پنل خورشیدی",
    "smart_home": "خانه هوشمند", "video_doorphone": "درب‌صحبت تصویری",
    "central_vacuum": "جاروی مرکزی", "laundry": "لاندری",
    "pantry": "پنتری", "barbecue": "باربیکیو", "fire_pit": "آتشدان",
    "green_space": "فضای سبز", "playground": "زمین بازی کودکان",
    "pet_friendly": "مناسب نگهداری حیوان خانگی",
    "wheelchair_accessible": "دسترس‌پذیر برای ویلچر",
}
_unknown_amenity_tokens: set[str] = set()


def fa_label(token):
    """Persian label for a known provider token, else None (never guessed)."""
    if token is None:
        return None
    return _FA_LABELS.get(str(token).strip().casefold())


def _amenity_label(token):
    mapped = fa_label(token)
    if mapped:
        return mapped
    text = str(token or "").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9 _\-]*", text) and text.casefold() not in _unknown_amenity_tokens:
        _unknown_amenity_tokens.add(text.casefold())
        logger.warning("unknown amenity token kept verbatim: %r", text)
    return text or None


def _split_feature_tokens(text):
    """Split a combined provider feature string into individual tokens.

    Handles separators used by the provider (``:`` chains such as
    ``elevator: parking: warehouse:``, commas, Persian comma/semicolon, ``|``).
    """
    parts = re.split(r"[:،؛,;|]", str(text or ""))
    return [part.strip() for part in parts if part and part.strip()]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        for key in ("name", "title", "label", "value", "text", "code"):
            if value.get(key) not in (None, ""):
                return str(value[key])
        return None
    if isinstance(value, list):
        parts = [_text(i) for i in value]
        joined = "، ".join(p for p in parts if p)
        return joined or None
    text = str(value).strip()
    return text or None


def _num(value: Any) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    if isinstance(value, dict):
        for key in ("value", "amount", "totalPrice", "price"):
            if key in value:
                return _num(value[key])
        return None
    if isinstance(value, list):
        return None
    text = str(value).translate(_DIGITS).replace("٬", "").replace(",", "").replace("،", "")
    text = re.sub(r"[^0-9.\-]", "", text)
    if not text or text.count(".") > 1:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().casefold()
    if text in {"true", "1", "yes", "بله", "دارد", "منتشر شده"}:
        return True
    if text in {"false", "0", "no", "خیر", "ندارد"}:
        return False
    return None


def _absolute(url: str | None) -> str | None:
    if not url:
        return None
    url = str(url).strip()
    if not url:
        return None
    if url.startswith(("data:", "blob:")):
        return url
    if url.startswith(("http://", "https://")):
        return _encode_url_path(url)
    if url.startswith("//"):
        return _encode_url_path("https:" + url)
    return _encode_url_path(f"{CDN_BASE}/" + url.lstrip("/"))


def _encode_url_path(url: str) -> str:
    """Percent-encode spaces/non-ASCII in the path; already-encoded stays."""
    from urllib.parse import quote, urlsplit, urlunsplit

    try:
        parts = urlsplit(url)
    except ValueError:
        return url.replace(" ", "%20")
    path = quote(parts.path, safe="/%._-~:()@!$&'()*+,;=")
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


_NON_PROPERTY_MARKERS = ("logo", "icon", "avatar", "favicon", "profile",
                         "realtor", "consultant", "advisor", "agent", "broker")


def normalize_media(items: Any) -> list[PropertyMediaItem]:
    if not isinstance(items, list):
        return []
    media: list[PropertyMediaItem] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            raw_image = item.get("image") or item.get("imageUrl") or item.get("url") or item.get("src")
            raw_thumb = item.get("thumbnail") or item.get("thumb") or item.get("thumbnailUrl")
            meta = " ".join(str(item.get(k) or "") for k in ("type", "category", "role", "alt", "title", "name"))
            item_id = item.get("id") or item.get("imageId")
        else:
            raw_image, raw_thumb, meta, item_id = item, None, "", None
        probe = f"{raw_image or ''} {meta}".lower()
        if raw_image and any(m in probe for m in _NON_PROPERTY_MARKERS):
            continue
        image = _absolute(raw_image) if raw_image else None
        if not image or image in seen:
            continue
        seen.add(image)
        media.append(PropertyMediaItem(
            image=image,
            thumbnail=_absolute(raw_thumb) if raw_thumb else None,
            image_id=str(item_id) if item_id is not None else None,
        ))
    return media


def _description_text(raw: dict) -> str | None:
    value = raw.get("customerDescriptionList")
    if isinstance(value, list):
        parts = [str(p).strip() for p in value if str(p or "").strip()]
        return "\n".join(parts) or None
    if isinstance(value, str) and value.strip():
        return value.strip()
    for key in ("description", "advantages"):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _amenities_from_options(raw: dict, inputs: dict) -> tuple[list[str], list[Any]]:
    options = raw.get("options")
    amenities: list[str] = []

    def _add(token) -> None:
        label = _amenity_label(token)
        if label and label not in amenities:
            amenities.append(label)

    if isinstance(options, list):
        for opt in options:
            if isinstance(opt, dict):
                label = _text(opt.get("name") or opt.get("title") or opt.get("label"))
                # Only options explicitly present/true become amenities;
                # a false/absent option is never invented as available.
                has_flag = any(k in opt for k in ("value", "isAvailable", "available"))
                present = opt.get("value", opt.get("isAvailable", opt.get("available")))
                if label and (not has_flag or present not in (False, 0, "0", "false", "False", "ندارد")):
                    for token in _split_feature_tokens(label):
                        _add(token)
            elif isinstance(opt, str) and opt.strip():
                for token in _split_feature_tokens(opt):
                    _add(token)
    elif isinstance(options, str) and options.strip():
        for token in _split_feature_tokens(options):
            _add(token)
    elif isinstance(options, dict):
        for key, val in options.items():
            if val not in (False, 0, "0", "false", "False", "ندارد", None):
                for token in _split_feature_tokens(key):
                    _add(token)
    for key, fa in _FA_LABELS.items():
        if inputs.get(key) is True and fa not in amenities:
            amenities.append(fa)
    return list(dict.fromkeys(amenities)), (options if isinstance(options, list) else [])


def detect_contradictions(prop: NormalizedProperty) -> list[DataQualityIssue]:
    """Conservative structured-vs-description checks (Phase 10)."""
    issues: list[DataQualityIssue] = []
    desc = prop.description or ""
    if not desc:
        return issues
    text = desc.translate(_DIGITS)

    # 1) units-per-floor: structured 2 vs description "تک واحدی"
    units = prop.attribute_value("unit")
    units_n = _num(units)
    if units_n is not None and units_n > 1 and re.search(r"تک\s*واحدی", text):
        issues.append(DataQualityIssue(
            "unit", "contradiction",
            f"structured unitsPerFloor={units_n} but description says تک‌واحدی"))

    # 2) build year: structured year vs explicit year near ساخت in description
    year_n = _num(prop.attribute_value("year"))
    if year_n is not None:
        match = re.search(r"(?:سال ساخت|ساخته شده|سنه ساخت)[^\d]{0,24}?(\d{4})", text)
        if match:
            desc_year = int(match.group(1))
            if 1300 <= desc_year <= 1499 and desc_year != int(year_n):
                issues.append(DataQualityIssue(
                    "year", "contradiction",
                    f"structured year={int(year_n)} but description states {desc_year}"))

    # 3) shop floor area: structured floor_area/space vs "متراژ کف: N" in text
    floor_area = _num(prop.attribute_value("floor_area"))
    match = re.search(r"متراژ کف[:\s]*(\d+(?:\.\d+)?)", text)
    if match and floor_area is not None:
        desc_val = float(match.group(1))
        if desc_val != float(floor_area):
            issues.append(DataQualityIssue(
                "floor_area", "contradiction",
                f"structured floor_area={floor_area:g} but description states {desc_val:g}"))

    # 4) balcony area mentioned in description vs structured
    balcony = _num(prop.attribute_value("balcony_area"))
    match = re.search(r"بالکن[:\s]*(\d+(?:\.\d+)?)", text)
    if match and balcony is not None:
        desc_val = float(match.group(1))
        if desc_val != float(balcony):
            issues.append(DataQualityIssue(
                "balcony_area", "contradiction",
                f"structured balcony_area={balcony:g} but description states {desc_val:g}"))
    return issues


def _trade_type(raw: dict, inputs: dict, rental_flag: bool | None) -> tuple[TradeType, str | None]:
    label = _text(raw.get("tradeType") or raw.get("tradeTypeName") or inputs.get("tradeType"))
    folded = (label or "").replace("‌", " ").strip()
    if folded in {"فروش", "خرید"}:
        return TradeType.SALE, label
    if folded in {"رهن و اجاره", "رهن", "اجاره", "رهن کامل"}:
        if "کامل" in folded or _num(raw.get("deposite_price")) is not None and _num(raw.get("rent_price")) in (None, 0):
            return TradeType.RENT_AND_MORTGAGE, label
        return TradeType.RENT, label
    if rental_flag is True:
        return TradeType.RENT, label
    if rental_flag is False:
        return TradeType.SALE, label
    # deposit/rent fields present without explicit label -> rent family, no guessing beyond that.
    if raw.get("rent_price") is not None or raw.get("deposite_price") is not None:
        return TradeType.RENT, label
    if raw.get("totalPrice") is not None:
        return TradeType.SALE, label
    return TradeType.OTHER, label


def _publication(raw: dict) -> tuple[PublicationStatus, bool]:
    current = raw.get("currentStatus")
    if isinstance(current, dict):
        status_name = _text(current.get("name") or current.get("title") or current.get("code"))
    else:
        status_name = _text(current) or _text(raw.get("publicationStatus")) or _text(raw.get("status")) or _text(raw.get("lastStatus"))
    is_pub = _bool(raw.get("isPublished"))
    expired = _bool(raw.get("isExpired") or raw.get("expired"))
    name = " ".join((status_name or "").strip().lower().split())
    published_names = {"published", "active", "approved", "live", "منتشر شده", "منتشرشده"}
    if expired is True:
        return PublicationStatus.EXPIRED, False
    if is_pub is False:
        return PublicationStatus.UNPUBLISHED, False
    if name in published_names or is_pub is True:
        return PublicationStatus.PUBLISHED, True
    if name:
        return PublicationStatus.UNPUBLISHED, False
    return PublicationStatus.UNKNOWN, False


def normalize_property(raw: Any, *, source_kind: str = "list",
                       source_id: str | None = None,
                       source_version: str | None = None) -> NormalizedProperty:
    """Normalize one provider row/payload. Never invents missing values."""
    if not isinstance(raw, dict):
        return NormalizedProperty(source_kind=source_kind, source_id=source_id,
                                  source_version=source_version,
                                  quality_issues=[DataQualityIssue(None, "invalid", "row is not an object")])
    issues: list[DataQualityIssue] = []
    inputs = raw.get("inputs") if isinstance(raw.get("inputs"), dict) else {}
    if raw.get("inputs") is not None and not isinstance(raw.get("inputs"), dict):
        issues.append(DataQualityIssue("inputs", "schema_drift", "inputs is not an object"))

    rental_flag = _bool(raw.get("isRental"))
    trade_type, trade_label = _trade_type(raw, inputs, rental_flag)
    building_type = _text(raw.get("buildingType") or raw.get("buildingTypeName"))
    property_type = _text(raw.get("propertyType") or raw.get("propertyTypeName")
                          or inputs.get("propertyTypeName"))
    category_id = resolve_category_id(property_type, _text(raw.get("title")))

    total_price = _num(raw.get("totalPrice"))
    hide_price = _bool(raw.get("hidePrice")) is True
    deposit = _num(raw.get("deposite_price") or raw.get("deposit") or raw.get("deposit_price"))
    rent_monthly = _num(raw.get("rent_price") or raw.get("rent") or raw.get("monthlyRent"))
    stated_ppm = _num(raw.get("pricePerMeter"))
    space = _num(raw.get("space") if raw.get("space") is not None else inputs.get("space"))
    price_per_meter = stated_ppm
    if price_per_meter is None and trade_type is TradeType.SALE and total_price and space:
        price_per_meter = round(total_price / space) if space else None
    if hide_price:
        total_price = None
        price_per_meter = None

    pricing = Pricing(
        total_price=total_price, price_per_meter=price_per_meter,
        deposit=deposit, rent_monthly=rent_monthly, hide_price=hide_price,
        source_total_price=raw.get("totalPrice"),
    )

    # Dynamic attributes: details[] is the display source of truth.
    dynamics: list[DynamicAttribute] = []
    details = raw.get("details")
    if isinstance(details, list):
        for entry in details:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not name:
                continue
            dynamics.append(DynamicAttribute(
                name=str(name),
                label=str(entry.get("label") or fa_label(name) or name),
                value=entry.get("value"),
                unit=_text(entry.get("unit")),
                is_special=entry.get("isSpecial") is True,
            ))
    detail_names = {a.name for a in dynamics}

    # inputs-only fields are preserved, not dropped (Phase 9.5).
    extra: dict[str, Any] = {}
    for key, value in inputs.items():
        if key in detail_names or value in (None, ""):
            continue
        if key in {"propertyTypeName"}:
            continue
        extra[key] = value

    # space may live only in details (x/space variants); fall back without inventing.
    if space is None:
        for candidate in ("space", "area", "floor_area"):
            attr = next((a for a in dynamics if a.name == candidate), None)
            if attr is not None:
                space = _num(attr.value)
                break

    amenities, options_raw = _amenities_from_options(raw, inputs)
    publication, is_published = _publication(raw)

    prop = NormalizedProperty(
        code=str(raw.get("code")).strip() if raw.get("code") not in (None, "") else None,
        internal_id=str(raw["_id"]) if raw.get("_id") not in (None, "") else None,
        title=_text(raw.get("title")),
        trade_type=trade_type, trade_type_label=trade_label,
        building_type=building_type, property_type=property_type,
        category_id=category_id,
        city=_text(raw.get("city")), area_name=_text(raw.get("area")),
        line_name=_text(raw.get("line")), state_name=_text(raw.get("state")),
        pricing=pricing, space=space,
        publication=publication, is_published=is_published,
        media=normalize_media(raw.get("images")),
        dynamic_attributes=dynamics, extra_inputs=extra,
        amenities=amenities, options_raw=options_raw,
        description=_description_text(raw),
        updated_at=_text(raw.get("updatedAt")),
        source_kind=source_kind, source_id=source_id, source_version=source_version,
        raw=dict(raw),
    )
    if not prop.code:
        issues.append(DataQualityIssue("code", "missing", "provider row has no code"))
    if prop.category_id is None and property_type:
        issues.append(DataQualityIssue("propertyType", "schema_drift",
                                       f"unknown propertyType label: {property_type}"))
    prop.quality_issues = issues + detect_contradictions(prop)
    return prop


def dynamic_display(prop: NormalizedProperty) -> list[dict[str, Any]]:
    """Ordered display list: details first, then preserved inputs (Phase 9.5)."""
    out = [a.to_dict() for a in prop.dynamic_attributes]
    known = {a.name for a in prop.dynamic_attributes}
    for key, value in prop.extra_inputs.items():
        if key in known:
            continue
        out.append({"name": key, "label": _INPUT_LABELS.get(key) or fa_label(key) or key, "value": value})
    return out
