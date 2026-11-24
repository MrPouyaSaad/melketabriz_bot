"""Type-safe normalization of property values at presentation boundaries."""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any


_LABEL_KEYS = (
    "name", "title", "label", "displayName", "display_name", "faName",
    "persianName", "text", "caption", "address", "description", "value",
)
_NUMBER_KEYS = (
    "totalPrice", "total_price", "price", "pricePerMeter", "price_per_meter",
    "amount", "space", "area", "rooms", "floor", "year", "age", "value",
)
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
_UUID_ANY = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b", re.I)
_TECHNICAL_ID = re.compile(r"^(?:id[_:-]|[0-9a-f]{24}$)", re.I)
_HEX_ID_ANY = re.compile(r"\b[0-9a-f]{24}\b", re.I)
_RAW_OBJECT = re.compile(r"(?:^|[\s{\[,])['\"]?(?:_?id|name|title|label)['\"]?\s*:")
_RAW_FRAGMENT = re.compile(r"\bid[_:-][\w-]{3,}", re.I)


def display_value(value: Any, *, max_length: int = 1500, allow_boolean: bool = False) -> str | None:
    """Return readable text only; never stringify arbitrary containers/objects."""
    if value is None:
        return None
    if isinstance(value, bool):
        return ("دارد" if value else "ندارد") if allow_boolean else None
    if isinstance(value, dict):
        for key in _LABEL_KEYS:
            if key in value:
                result = display_value(value[key], max_length=max_length, allow_boolean=allow_boolean)
                if result:
                    return result
        return None
    if isinstance(value, (list, tuple, set)):
        parts = [display_value(item, max_length=max_length, allow_boolean=allow_boolean) for item in value]
        joined = "، ".join(part for part in parts if part)
        return joined[:max_length] or None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    if not isinstance(value, str):
        return None

    text = " ".join(value.split()).strip()
    if not text or text.casefold() in {"null", "none", "undefined", "ثبت نشده", "نامشخص"}:
        return None
    if (_UUID.fullmatch(text) or _UUID_ANY.search(text) or _HEX_ID_ANY.search(text)
            or _TECHNICAL_ID.match(text)
            or _RAW_OBJECT.search(text) or _RAW_FRAGMENT.search(text)):
        return None
    if text.startswith(("{", "[")) and any(mark in text for mark in ("'", '"', ":")):
        return None
    # Preserve Persian ZWNJ/ZWJ but strip control characters and bidi overrides.
    text = "".join(char for char in text if unicodedata.category(char) not in {"Cc", "Cs", "Co", "Cn"}
                   and (unicodedata.category(char) != "Cf" or char in {"\u200c", "\u200d"}))
    return text[:max_length].strip() or None


def numeric_value(value: Any) -> int | float | None:
    """Extract a numeric value from known amount/value fields, never object IDs."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, dict):
        for key in _NUMBER_KEYS:
            if key in value:
                result = numeric_value(value[key])
                if result is not None:
                    return result
        return None
    if isinstance(value, (list, tuple, set)):
        return None
    if isinstance(value, (int, float)):
        return value if isinstance(value, int) or math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    if (_UUID.fullmatch(value.strip()) or _UUID_ANY.search(value) or _HEX_ID_ANY.search(value)
            or _TECHNICAL_ID.match(value.strip())
            or _RAW_OBJECT.search(value) or _RAW_FRAGMENT.search(value)):
        return None
    normalized = value.translate(_DIGITS).replace("٬", "").replace(",", "").replace("٫", ".").strip()
    normalized = re.sub(r"[^0-9.\-]", "", normalized)
    if not normalized or normalized.count(".") > 1 or normalized.count("-") > 1:
        return None
    try:
        number = float(normalized)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def quantity_value(value: Any, *, max_length: int = 120) -> str | None:
    """Format a numeric quantity for display, otherwise use safe known text."""
    number = numeric_value(value)
    if number is not None:
        from .catalog_render import catalog_number
        return catalog_number(number)
    text = display_value(value, max_length=max_length, allow_boolean=True)
    if text:
        match = re.match(r"^\s*([۰-۹٠-٩0-9][۰-۹٠-٩0-9٬,٫.\s]*)(.*)$", text)
        if match and (leading := numeric_value(match.group(1))) is not None:
            from .catalog_render import catalog_number
            suffix = match.group(2).strip()
            return " ".join(part for part in (catalog_number(leading), suffix) if part)
    return text
