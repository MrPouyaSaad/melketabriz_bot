"""Data-driven Property Category Registry (Phase 4.4).

A category is configuration, not code: adding one means adding one registry
entry. ``provider_supported`` is only True where the live list contract is
evidenced in this repository (bot/flows/search.build_api_params); future
categories are registered but never claimed as provider-supported.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CategoryDef:
    id: str
    label_fa: str
    provider_property_type_names: tuple[str, ...] = ()
    provider_building_type_name: str | None = None
    provider_supported: bool = False
    active: bool = True
    display_attributes: tuple[str, ...] = ("space",)
    filterable_attributes: tuple[str, ...] = ("space",)
    unit: str = "متر"


_NON_RESIDENTIAL = "تجاری-خدماتی"

CATEGORIES: tuple[CategoryDef, ...] = (
    CategoryDef(
        id="apartment", label_fa="آپارتمان",
        provider_property_type_names=("آپارتمان",),
        provider_building_type_name="مسکونی", provider_supported=True,
        display_attributes=("space", "floor", "room_whole", "floor_whole", "unit",
                            "year", "direction", "elevator", "parking", "warehouse"),
        filterable_attributes=("space", "floor", "room_whole", "floor_whole", "unit",
                               "elevator", "parking", "warehouse", "construct_type", "sanad"),
    ),
    CategoryDef(
        id="house_courtyard", label_fa="خانه، حیاط",
        provider_property_type_names=("خانه،حیاط،ویلایی", "خانه", "ویلایی"),
        provider_building_type_name="مسکونی", provider_supported=True,
        display_attributes=("space", "land_area", "commercial_area", "x_unit",
                            "floor_whole", "room_whole", "construct_type", "exchangeable"),
        filterable_attributes=("space", "land_area", "commercial_area", "x_unit"),
    ),
    CategoryDef(
        id="shop", label_fa="مغازه",
        provider_property_type_names=("مغازه",),
        provider_building_type_name=_NON_RESIDENTIAL, provider_supported=True,
        display_attributes=("space", "floor_area", "balcony_area", "basement_area",
                            "shop_height", "front_length", "passage_area"),
        filterable_attributes=("space", "front_length", "shop_height", "passage_area"),
    ),
    CategoryDef(
        id="villa_residential", label_fa="ویلای مسکونی",
        display_attributes=("space", "land_area", "floor_whole", "room_whole"),
        filterable_attributes=("space", "land_area"),
    ),
    CategoryDef(
        id="office", label_fa="دفتر کار",
        provider_property_type_names=("اداری",),
        filterable_attributes=("space",),
    ),
    CategoryDef(
        id="land_residential", label_fa="زمین مسکونی",
        # Provider evidence: owner-verified Info sample 62191
        # (propertyType="زمین یا ملک کلنگی", buildingType="مسکونی") and the
        # legacy generic search branch (bot/flows/search.py) which sent
        # buildingTypeName="مسکونی" + verbatim propertyTypeName for any
        # non-configured ptype. Live List variants are still probed by
        # scripts/smoke_unified_engine_live.py; engine post-filtering drops
        # any non-land rows the provider may return.
        provider_property_type_names=("زمین یا ملک کلنگی",),
        provider_building_type_name="مسکونی", provider_supported=True,
        display_attributes=("space", "direction", "x_unit", "passage_area", "build_percent", "doc_type"),
        filterable_attributes=("space", "x_unit", "build_percent"),
    ),
    CategoryDef(
        id="land_commercial", label_fa="زمین تجاری",
        display_attributes=("space", "x_unit", "passage_area", "build_percent"),
        filterable_attributes=("space", "x_unit"),
    ),
    CategoryDef(
        id="land_industrial", label_fa="زمین صنعتی",
        display_attributes=("space", "x_unit", "passage_area", "build_percent"),
        filterable_attributes=("space", "x_unit"),
    ),
    CategoryDef(
        id="shed_industrial", label_fa="سوله",
        display_attributes=("space", "height", "land_area"),
        filterable_attributes=("space", "height"),
    ),
    CategoryDef(
        id="warehouse", label_fa="انبار",
        display_attributes=("space", "height"),
        filterable_attributes=("space", "height"),
    ),
    CategoryDef(
        id="garden", label_fa="باغ",
        display_attributes=("space", "land_area"),
        filterable_attributes=("space", "land_area"),
    ),
    CategoryDef(
        id="garden_villa", label_fa="باغ‌ویلا",
        display_attributes=("space", "land_area", "floor_whole"),
        filterable_attributes=("space", "land_area"),
    ),
    CategoryDef(
        id="whole_building", label_fa="ساختمان کامل",
        display_attributes=("space", "floor_whole", "unit", "year"),
        filterable_attributes=("space", "floor_whole"),
    ),
    CategoryDef(
        id="administrative", label_fa="املاک اداری",
        filterable_attributes=("space",),
    ),
    CategoryDef(
        id="other", label_fa="سایر", display_attributes=("space",),
        filterable_attributes=("space",),
    ),
)

_BY_ID = {c.id: c for c in CATEGORIES}

# Customer wording -> registry id. Normalization-insensitive matching is done
# by the caller stripping spaces/ZWNJ/punctuation (see normalizer._fold).
_ALIASES: dict[str, str] = {
    "آپارتمان": "apartment", "آپارتمان مسکونی": "apartment", "واحد": "apartment",
    "خانه": "house_courtyard", "خانه حیاط": "house_courtyard",
    "خانه،حیاط": "house_courtyard", "خانه، حیاط": "house_courtyard",
    "ویلایی": "house_courtyard", "خانه ویلایی": "house_courtyard",
    "حیاطدار": "house_courtyard", "حیاط دار": "house_courtyard",
    "مغازه": "shop", "دکان": "shop",
    "ویلا": "villa_residential", "ویلای مسکونی": "villa_residential",
    "دفتر": "office", "دفتر کار": "office", "اداری": "office",
    "زمین": "land_residential", "زمین مسکونی": "land_residential",
    "زمین تجاری": "land_commercial", "زمین صنعتی": "land_industrial",
    "سوله": "shed_industrial", "انبار": "warehouse",
    "باغ": "garden", "باغ ویلا": "garden_villa", "باغ‌ویلا": "garden_villa",
    "ساختمان کامل": "whole_building",
}


def _fold(text: str) -> str:
    out = str(text or "").strip()
    for ch in ("‌", " ", "،", ",", ".", "ي", "ك"):
        out = out.replace(ch, "" if ch not in ("ي", "ك") else ("ی" if ch == "ي" else "ک"))
    return out


def get_category(category_id: str | None):
    return _BY_ID.get(category_id or "")


def is_provider_supported(category_id: str | None) -> bool:
    cat = get_category(category_id)
    return bool(cat and cat.active and cat.provider_supported)


def resolve_category_id(property_type_label: str | None,
                        title_hint: str | None = None) -> str | None:
    """Resolve a provider propertyType label to a registry id (or None)."""
    candidates = [property_type_label, title_hint]
    folded_aliases = {_fold(k): v for k, v in _ALIASES.items()}
    for text in candidates:
        if not text:
            continue
        folded = _fold(str(text))
        if folded in folded_aliases:
            return folded_aliases[folded]
        for cat in CATEGORIES:
            for name in cat.provider_property_type_names:
                if _fold(name) == folded or folded in _fold(name) or _fold(name) in folded:
                    return cat.id
    # Longest-alias containment fallback (e.g. «زمین یا ملک کلنگی» -> land).
    for text in candidates:
        if not text:
            continue
        folded = _fold(str(text))
        best = None
        for alias_folded, category_id in folded_aliases.items():
            if alias_folded and alias_folded in folded:
                if best is None or len(alias_folded) > len(best[0]):
                    best = (alias_folded, category_id)
        if best:
            return best[1]
    return None


def provider_params_for(category_id: str | None) -> dict[str, str]:
    cat = get_category(category_id)
    if not cat or not cat.provider_supported:
        return {}
    params: dict[str, str] = {}
    if cat.provider_building_type_name:
        params["buildingTypeName"] = cat.provider_building_type_name
    if cat.provider_property_type_names:
        params["propertyTypeName"] = cat.provider_property_type_names[0]
    return params


def supported_category_ids() -> tuple[str, ...]:
    return tuple(c.id for c in CATEGORIES if c.active and c.provider_supported)


def all_category_ids() -> tuple[str, ...]:
    return tuple(c.id for c in CATEGORIES if c.active)
