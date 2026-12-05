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
        data = _property_api_get({"code": code, "limit": 100}, source=source)
    except (ValueError, OSError):
        data = {}
    result = {"code": code, "source": {"bot_id": "tenant_001", "id": source["source_id"],
              "version": source["source_version"]},
              "queried_at": datetime.now(timezone.utc).isoformat(), "specifications": {}}
    if not data.get("status"):
        return {**result, "status": "source_unavailable"}
    raw = next((row for row in _normalize_prop_list(data)
                if isinstance(row, dict) and str(row.get("code", "")).strip() == code), None)
    if raw is None:
        return {**result, "status": "not_found"}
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
    if include_images:
        specs["images"] = _public_images(parsed.get("images"))
    return {**result, "status": "found", "specifications": specs}
