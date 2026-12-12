"""Evidence-based filing decisions; unknowns never become facts."""
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CRITERIA = {
    "legal": "حقوقی", "seller_commitment": "مدیر فایلینگ",
    "availability": "مدیر فایلینگ", "commission": "مدیر فایلینگ",
    "valuation": "کارشناس قیمت‌گذاری", "purchase_condition": "مدیر فایلینگ",
    "visit": "مسئول بازدید", "demand": "مدیر ارتباط با مشتری",
    "advantages": "مدیر فایلینگ",
}


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    result: Literal["acceptable", "adverse", "unknown"]
    reference: str | None = Field(default=None, min_length=1, max_length=300)


def evaluate(evidence):
    confirmed, pending = {}, {}
    for criterion, reviewer in CRITERIA.items():
        item = evidence.get(criterion)
        if item and item.result != "unknown" and item.reference:
            confirmed[criterion] = item.model_dump()
        else:
            pending[criterion] = reviewer
    adverse = [key for key, item in confirmed.items() if item["result"] == "adverse"]
    if adverse and any(key in {"legal", "availability", "valuation", "purchase_condition"} for key in adverse):
        decision, action = "do_not_recommend", "Exclude from the recommendation shortlist."
        reason = "A documented blocking criterion failed."
    elif pending or adverse:
        decision, action = "needs_review", "Resolve open checks before recommending."
        reason = "At least one criterion is unconfirmed or has a non-blocking adverse finding."
    else:
        decision, action = "ready", "Include in the recommendation shortlist."
        reason = "All criteria have acceptable findings with evidence references."
    return {"decision": decision, "confirmed": confirmed, "unconfirmed": pending,
            "adverse_criteria": adverse, "reason": reason, "recommended_action": action}


def lookup_filing_property(code, *, include_images=False):
    from apps.web.property_api_routes import _PUBLIC_PROPERTY_FIELDS, _public_images
    from bot.api_client import _normalize_prop_list, _property_api_get, parse_property
    from core.property_selection import delivery_source

    source = {"source_id": None, "source_version": None}
    try:
        source = delivery_source("tenant_001")
    except (ValueError, OSError):
        source = {"source_id": None, "source_version": None}
    result = {"code": code, "source": {"bot_id": "tenant_001", "id": source.get("source_id"),
              "version": source.get("source_version")},
              "queried_at": datetime.now(timezone.utc).isoformat(), "specifications": {}}

    # Unified Engine primary path: public info/by-code details (Phase 3/15).
    # An exact-code list hit from the same engine is equally complete after
    # normalization, so both source kinds feed the same DTO builder; only a
    # genuine miss falls through to the established exact-code list lookup.
    try:
        from core.property_engine import (
            AccessContext, get_default_engine,
        )
        engine = get_default_engine()
        if engine.enabled:
            details = engine.get_details(
                str(code), AccessContext(consumer="ai_chat", bot_id="tenant_001"),
                source=source)
            # "unpublished" from the engine also covers rows whose
            # publication flags are simply absent (UNKNOWN). Those were
            # already loaded above; serve them through the ternary DTO
            # (unknown state, never cached) instead of discarding a good
            # payload and depending on the legacy list lookup succeeding.
            # Explicitly unpublished/expired rows still fall through.
            if details.property is not None \
                    and details.property.source_kind in ("info", "list") \
                    and (details.status == "found"
                         or details.property.publication.value == "unknown"):
                specs = _specs_from_normalized(
                    details.property, include_images=include_images)
                return {**result, "status": "found", "specifications": specs}
    except Exception:
        pass

    try:
        data = _property_api_get({"code": code, "limit": 100}, source=source)
    except (ValueError, OSError):
        data = {}
    if not data.get("status"):
        return {**result, "status": "source_unavailable"}
    raw = next((row for row in _normalize_prop_list(data)
                if isinstance(row, dict) and str(row.get("code", "")).strip() == code), None)
    if raw is None:
        return {**result, "status": "not_found"}
    # Same normalized DTO as the engine path: legacy scalar-only specs used
    # to silently drop details/inputs/options/descriptions from list rows.
    try:
        from core.property_engine.normalizer import normalize_property
        prop = normalize_property(raw, source_kind="list")
        if prop.code == str(code).strip():
            specs = _specs_from_normalized(prop, include_images=include_images)
            return {**result, "status": "found", "specifications": specs}
    except Exception:
        pass
    parsed = parse_property(raw)
    fields = set(_PUBLIC_PROPERTY_FIELDS) - {"images", "link", "full_link", "title", "is_rental"}
    specs = {key: value for key, value in parsed.items() if key in fields
             and isinstance(value, (str, int, float, bool)) and value != ""}
    for key, source_key in {"price": "totalPrice", "deposit": "deposite_price", "rent": "rent_price"}.items():
        if raw.get(source_key) is None:
            specs.pop(key, None)
    # Do not expose raw records or internal notes; only designated listing text.
    for key in ("title", "description", "advantages"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            value = re.sub(r"[+＋]?\d(?:[\s().-]*\d){6,}", "[redacted]", value[:4000])
            specs[key] = re.sub(r"\S+@\S+|https?://\S+", "[redacted]", value)
    # Ternary publication state for the details endpoint: the engine
    # detector distinguishes explicit unpublished/expired from unknown
    # (status fields absent on slim by-code rows). A row the stricter
    # legacy detector rejects only via its expiry-date check (engine
    # still says published) stays explicitly expired.
    try:
        from core.property_engine.normalizer import _publication
        _status, _published = _publication(raw)
        specs["publication_status"] = _status.value
        if not specs.get("is_published") and _published:
            specs["publication_status"] = "expired"
    except Exception:
        pass
    if include_images:
        specs["images"] = _public_images(parsed.get("images"))
    return {**result, "status": "found", "specifications": specs}


_SENSITIVE_DETAIL = re.compile(
    r"phone|mobile|telephone|email|owner_name|seller_name|contact_name|"
    r"کد ملی|تلفن|موبایل|ایمیل|نام مالک|نام فروشنده", re.IGNORECASE)


def _display_value(value):
    """Display-safe scalar for a provider attribute value (None = omit)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "دارد" if value else None
    if isinstance(value, dict):
        for key in ("value", "amount", "name", "title", "label", "text"):
            if value.get(key) not in (None, ""):
                return _display_value(value[key])
        return None
    if isinstance(value, (list, tuple)):
        parts = [part for part in (_display_value(item) for item in value) if part]
        return "، ".join(parts) or None
    text = str(value).strip()
    return text or None


def clean_display_items(items):
    """Filtered, deduped ``{name,label,value,unit}`` display list.

    Drops null/empty/invalid values, duplicates (first wins) and anything
    that looks like private contact data. Known English provider tokens are
    Persianized centrally (``fa_label``); unknown tokens are kept verbatim.
    Free seller text is never rewritten.
    """
    from core.property_engine.normalizer import _amenity_label, _split_feature_tokens, fa_label

    out = []
    seen = set()
    seen_labels = set()
    seen_canonical = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        label = str(item.get("label") or name).strip()
        if not name or not label or name in seen:
            continue
        if _SENSITIVE_DETAIL.search(name) or _SENSITIVE_DETAIL.search(label):
            continue
        # Persianize the label only when it is a known token (or mirrors name).
        if label == name:
            label = fa_label(name) or label
        else:
            label = fa_label(label) or label
        value = _display_value(item.get("value"))
        if value is None:
            continue
        single = fa_label(value)
        if single:
            value = single
        else:
            tokens = _split_feature_tokens(value)
            if len(tokens) > 1 and all(fa_label(token) for token in tokens):
                value = "، ".join(fa_label(token) for token in tokens)
        label_key = label.casefold()
        if label_key in seen_labels and label == name:
            continue
        # One physical field, two provider names/labels (rooms vs room_whole,
        # «تعداد خواب» vs «تعداد اتاق»): keep only the first occurrence.
        canonical = "rooms" if name in {"rooms", "room_whole", "bedroom_count",
                                         "bedrooms", "room_count"} or label in {
            "تعداد اتاق", "تعداد خواب"} else name
        if canonical in seen_canonical and canonical == "rooms":
            continue
        seen_canonical.add(canonical)
        seen.add(name)
        seen_labels.add(label_key)
        entry = {"name": name, "label": label, "value": value}
        unit = item.get("unit")
        if unit not in (None, ""):
            entry["unit"] = str(unit)
        out.append(entry)
    return out


def _clean_amenities(items):
    """Split combined provider strings, Persianize known tokens, dedupe."""
    from core.property_engine.normalizer import _amenity_label, _split_feature_tokens

    out = []
    for item in items or []:
        for token in _split_feature_tokens(str(item)):
            label = _amenity_label(token)
            if label and label not in out:
                out.append(label)
    return out


def _redact_listing_text(value):
    value = re.sub(r"[+＋]?\d(?:[\s().-]*\d){6,}", "[redacted]", str(value)[:4000])
    return re.sub(r"\S+@\S+|https?://\S+", "[redacted]", value)


def _specs_from_normalized(prop, *, include_images=False):
    """Single DTO builder for engine-info, engine-list and legacy-list rows."""
    from apps.web.property_api_routes import _PUBLIC_PROPERTY_FIELDS, _public_images
    from core.property_engine import to_legacy_dict

    legacy = to_legacy_dict(prop)
    fields = set(_PUBLIC_PROPERTY_FIELDS) - {"images", "link", "full_link", "title", "is_rental"}
    specs = {key: value for key, value in legacy.items() if key in fields
             and isinstance(value, (str, int, float, bool)) and value != ""}
    if prop.pricing.total_price is None:
        specs.pop("price", None)
    if prop.pricing.deposit is None:
        specs.pop("deposit", None)
    if prop.pricing.rent_monthly is None:
        specs.pop("rent", None)
    specs["is_published"] = bool(prop.is_published)
    specs["publication_status"] = prop.publication.value
    # Full display attribute list: provider details[] first, then
    # inputs-only fields (merged by the normalizer, deduped/filtered here).
    specs["details"] = clean_display_items(legacy.get("details") or [])
    specs["amenity_items"] = _clean_amenities(prop.amenities)
    paragraphs = []
    for part in str(prop.description or "").split("\n"):
        cleaned = _redact_listing_text(part).strip()
        if cleaned:
            paragraphs.append(cleaned)
    specs["descriptions"] = paragraphs[:20]
    if isinstance(prop.title, str) and prop.title.strip():
        specs["title"] = _redact_listing_text(prop.title)
    if paragraphs:
        specs["description"] = "\n\n".join(paragraphs)
    advantages = legacy.get("amenities")
    if isinstance(advantages, str) and advantages.strip():
        specs["advantages"] = _redact_listing_text(advantages)
    specs["building_type"] = legacy.get("building_type")
    specs["category_id"] = legacy.get("category_id")
    specs["trade_type_code"] = legacy.get("trade_type_code")
    if include_images:
        specs["images"] = _public_images([m.to_dict() for m in prop.media])
    return specs
