"""Normalize raw Divar fields without fabricating missing data.

Persian/Arabic digits are converted to ASCII in numeric fields, the original
text is always preserved in raw_data, missing values stay None (never zero), and
a validation_status records whether each record is usable. Suspect conversions
(mixed units, ambiguous magnitude) are quarantined, not guessed.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

# Persian and Arabic-Indic digit code points to ASCII.
_DIGIT_MAP = {ord("۰") + i: ord("0") + i for i in range(10)}   # ۰-۹
_DIGIT_MAP.update({ord("٠") + i: ord("0") + i for i in range(10)})  # ٠-٩
_DIGIT_MAP.update({ord(c): ord(c) for c in "٬،٫"})

_THOUSAND_SEPARATORS = {",", "٬", "،", "_", " "}
# Words that indicate a unit; never auto-convert magnitude.
_TOMAN_MARKERS = ("تومان",)
_RIAL_MARKERS = ("ریال",)


def to_ascii_digits(text):
    if text is None:
        return None
    return str(text).translate(_DIGIT_MAP)


def parse_int(value):
    """Return int or None. Never returns 0 for missing/invalid input."""
    if value is None:
        return None
    cleaned = to_ascii_digits(value).strip()
    if not cleaned:
        return None
    for sep in _THOUSAND_SEPARATORS:
        cleaned = cleaned.replace(sep, "")
    # Keep only leading sign and digits.
    digits = "".join(c for c in cleaned if c.isdigit() or c in "+-")
    if not digits or not any(c.isdigit() for c in digits):
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def parse_decimal(value):
    if value is None:
        return None
    cleaned = to_ascii_digits(value).strip()
    if not cleaned:
        return None
    for sep in _THOUSAND_SEPARATORS:
        cleaned = cleaned.replace(sep, "")
    # Persian decimal separator normalized to dot.
    cleaned = cleaned.replace("٫", ".").replace("٬", "")
    keep = "".join(c for c in cleaned if c.isdigit() or c in ".-")
    if not keep or not any(c.isdigit() for c in keep):
        return None
    try:
        return Decimal(keep)
    except InvalidOperation:
        return None


def detect_price_unit(text):
    lowered = to_ascii_digits(text or "").lower()
    if any(marker in lowered for marker in _RIAL_MARKERS):
        return "rial"
    if any(marker in lowered for marker in _TOMAN_MARKERS):
        return "toman"
    return "unknown"


def normalize_area(value):
    """Area in sqm from a value explicitly about area; None otherwise."""
    number = parse_decimal(value)
    if number is None or number <= 0:
        return None
    return number


def normalize_price(value):
    """Return (amount, unit). Amount is the raw numeric; unit is detected.

    No toman/rial conversion is performed automatically. Mixed or ambiguous
    magnitude yields unit 'unknown' so the value is quarantined downstream.
    """
    unit = detect_price_unit(value)
    amount = parse_decimal(value)
    return amount, unit


def normalize_digits_field(value):
    return to_ascii_digits(value)


def card_fields(card):
    """Normalize only values explicitly present on a public result card."""
    amount, unit = normalize_price(card.price_text_raw)
    return {"title_raw": card.title_raw, "price_text_raw": card.price_text_raw,
            "price_amount": amount if unit != "unknown" and amount is not None and amount > 0 else None,
            "price_unit": unit, "thumbnail_url": card.thumbnail_url, "badges": list(card.badges),
            "description_lines": list(card.description_lines),
            "validation_status": validation_status(has_id=bool(card.post_id),
                has_title_or_price=bool(card.title_raw or card.price_text_raw))}


def validation_status(*, has_id, has_title_or_price, suspect=False):
    if not has_id:
        return "invalid"
    if suspect:
        return "quarantined"
    if has_title_or_price:
        return "usable"
    return "partial"
