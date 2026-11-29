"""Parse a public Divar detail page. Selectors come only from selectors.py.

Extracts labelled group rows into a field map without depending on DOM order.
Never extracts phone numbers, chat, or personal identity. Missing fields stay
None. The raw description text is preserved; no values are fabricated.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from lxml import html as lxml_html

from . import normalizer, selectors
from .selectors import DETAIL_SELECTORS, PARSER_VERSION

# Map of normalized row labels to canonical fields. Matching is by substring so
# minor label variations do not break extraction, and DOM order is irrelevant.
_LABEL_FIELDS = {
    "متراژ": "area",
    "متر": "area",
    "سال ساخت": "build_year",
    "ساخت": "build_year",
    "اتاق": "rooms",
    "خواب": "rooms",
    "طبقه": "floor",
    "کل طبقات": "total_floors",
    "قیمت": "price",
    "مترمربع": "price_per_sqm",
    "قیمت هر متر": "price_per_sqm",
    "نوع معامله": "deal",
    "شهر": "city",
    "محله": "neighborhood",
    "توضیحات": "description",
}


@dataclass
class Detail:
    post_id: str | None = None
    title_raw: str | None = None
    rows: dict = field(default_factory=dict)
    raw_rows: list = field(default_factory=list)
    description_raw: str | None = None
    amenities: dict = field(default_factory=dict)


def _text(node):
    if node is None:
        return None
    value = " ".join(node.text_content().split())
    return value or None


def _first(tree, selector):
    found = selectors.query(tree, selector)
    return found[0] if found else None


def _classify_label(label):
    if not label:
        return None, None
    normalized = normalizer.to_ascii_digits(label)
    # "کل طبقات" must be checked before "طبقه".
    for needle in ("کل طبقات", "قیمت هر متر", "مترمربع", "نوع معامله", "سال ساخت", "متراژ", "متر", "اتاق", "خواب", "طبقه", "قیمت", "شهر", "محله", "توضیحات"):
        if needle in normalized:
            return _LABEL_FIELDS.get(needle), needle
    return None, None


def parse_detail(document, *, post_id=None):
    if isinstance(document, (bytes, bytearray)):
        document = document.decode("utf-8", errors="replace")
    tree = document if hasattr(document, "xpath") else lxml_html.fromstring(document or "<html></html>")

    detail = Detail(post_id=post_id)
    detail.title_raw = _text(_first(tree, DETAIL_SELECTORS["title"]))

    for row in selectors.query(tree, DETAIL_SELECTORS["group_row"]):
        label_node = selectors.query(row, "dt") or selectors.query(row, "label") or selectors.query(row, "strong")
        value_node = selectors.query(row, "dd") or selectors.query(row, "span") or selectors.query(row, "p")
        label = _text(label_node[0]) if label_node else _text(row)
        value = _text(value_node[0]) if value_node else None
        if label is not None:
            detail.raw_rows.append((label, value))
        field_name, matched = _classify_label(label)
        if field_name and value is not None and field_name not in detail.rows:
            detail.rows[field_name] = {"label": matched, "value_raw": value}

    for row in selectors.query(tree, DETAIL_SELECTORS["unexpandable_row"]):
        label = _text(row)
        if label is not None:
            detail.raw_rows.append((label, label))
        field_name, matched = _classify_label(label)
        if field_name and field_name not in detail.rows:
            detail.rows[field_name] = {"label": matched, "value_raw": label}

    detail.description_raw = _text(_first(tree, DETAIL_SELECTORS["description"]))
    if "description" not in detail.rows and detail.description_raw:
        detail.rows["description"] = {"label": "توضیحات", "value_raw": detail.description_raw}

    detail.amenities = _extract_amenities(detail.raw_rows)
    return detail


_AMENITY_KEYS = {
    "parking": ("پارکینگ", "پارک"),
    "elevator": ("آسانسور",),
    "storage": ("انباری", "انبار"),
    "balcony": ("بالکن", "تراس"),
}


def _extract_amenities(raw_rows):
    """Three-state amenities from explicit rows only; UNKNOWN when absent."""
    result = {key: "UNKNOWN" for key in _AMENITY_KEYS}
    for label, value in raw_rows:
        label = label or ""
        value = (value or "").strip()
        for key, needles in _AMENITY_KEYS.items():
            if result[key] != "UNKNOWN":
                continue
            if any(n in label for n in needles):
                if value in {"دارد", "بله", "✓", "موجود"}:
                    result[key] = "YES"
                elif value in {"ندارد", "خیر", "موجود نیست"}:
                    result[key] = "NO"
    return result


def detail_to_fields(detail):
    """Convert a Detail into normalized canonical fields (None when missing)."""
    rows = detail.rows
    return {
        "title_raw": detail.title_raw,
        "area_sqm": normalizer.normalize_area(_value(rows, "area")),
        "build_year": normalizer.parse_int(_value(rows, "build_year")),
        "rooms": normalizer.parse_int(_value(rows, "rooms")),
        "floor": normalizer.parse_int(_value(rows, "floor")),
        "total_floors": normalizer.parse_int(_value(rows, "total_floors")),
        "price_amount": normalizer.parse_decimal(_value(rows, "price")),
        "price_unit": normalizer.detect_price_unit(_value(rows, "price")),
        "price_per_sqm": normalizer.parse_decimal(_value(rows, "price_per_sqm")),
        "deal": _value(rows, "deal"),
        "city": _value(rows, "city"),
        "neighborhood": _value(rows, "neighborhood"),
        "description_raw": detail.description_raw,
        "amenities": detail.amenities,
    }


def _value(rows, key):
    payload = rows.get(key)
    return payload.get("value_raw") if payload else None


__all__ = ["Detail", "parse_detail", "detail_to_fields", "PARSER_VERSION"]