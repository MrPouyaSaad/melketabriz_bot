"""Standard, extensible property model for the Unified Property Engine.

Two layers, per Advisor24 spec Phase 4/5:
- Common attributes shared by every listing.
- Dynamic attributes (details list) carried as data, never as fixed columns,
  so a new category or attribute never requires a schema/engine rewrite.

trade / building_type / property_type are three independent dimensions and
are never merged into one another.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TradeType(str, Enum):
    SALE = "sale"
    RENT = "rent"
    MORTGAGE = "mortgage"
    RENT_AND_MORTGAGE = "rent_and_mortgage"
    OTHER = "other"


class PublicationStatus(str, Enum):
    PUBLISHED = "published"
    UNPUBLISHED = "unpublished"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Pricing:
    total_price: int | float | None = None
    price_per_meter: int | float | None = None
    deposit: int | float | None = None          # ودیعه (rent/mortgage only)
    rent_monthly: int | float | None = None      # اجاره ماهانه (rent only)
    hide_price: bool = False
    # Raw provider price fields kept for audit; never display-guessed.
    source_total_price: Any = None


@dataclass(frozen=True)
class PropertyMediaItem:
    image: str | None = None        # absolute or CDN-relative main image
    thumbnail: str | None = None    # absolute or CDN-relative thumbnail
    image_id: str | None = None

    @property
    def effective_thumbnail(self) -> str | None:
        return self.thumbnail or self.image

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"image": self.image}
        if self.thumbnail:
            out["thumbnail"] = self.thumbnail
        if self.image_id:
            out["id"] = self.image_id
        return out


@dataclass(frozen=True)
class DynamicAttribute:
    name: str                       # technical identity, e.g. "x_unit"
    label: str                      # Persian display label from provider
    value: Any
    unit: str | None = None
    is_special: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "label": self.label, "value": self.value}
        if self.unit:
            out["unit"] = self.unit
        if self.is_special:
            out["isSpecial"] = True
        return out


@dataclass(frozen=True)
class DataQualityIssue:
    field: str | None
    kind: str                       # missing | invalid | contradiction | schema_drift
    detail: str


@dataclass
class NormalizedProperty:
    code: str | None = None
    internal_id: str | None = None            # provider _id (internal, DTO-stripped)
    title: str | None = None
    trade_type: TradeType = TradeType.OTHER
    trade_type_label: str | None = None       # provider label, verbatim
    building_type: str | None = None          # کاربری, independent dimension
    property_type: str | None = None          # نوع ملک, independent dimension
    category_id: str | None = None            # registry id resolved from property_type
    city: str | None = None
    area_name: str | None = None
    line_name: str | None = None              # محدوده / line
    state_name: str | None = None
    pricing: Pricing = field(default_factory=Pricing)
    space: int | float | None = None          # main area (متراژ اصلی)
    publication: PublicationStatus = PublicationStatus.UNKNOWN
    is_published: bool = False
    media: list[PropertyMediaItem] = field(default_factory=list)
    dynamic_attributes: list[DynamicAttribute] = field(default_factory=list)
    # inputs-only fields not present in details[], kept (never dropped).
    extra_inputs: dict[str, Any] = field(default_factory=dict)
    amenities: list[str] = field(default_factory=list)     # from options[]
    options_raw: list[Any] = field(default_factory=list)
    description: str | None = None            # customerDescriptionList verbatim-ish
    updated_at: str | None = None
    source_kind: str = "list"                 # list | info | share | unknown
    source_id: str | None = None
    source_version: str | None = None
    fetched_at: str | None = None
    schema_version: int = 1
    quality_issues: list[DataQualityIssue] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)  # internal only

    def attribute(self, name: str) -> DynamicAttribute | None:
        for attr in self.dynamic_attributes:
            if attr.name == name:
                return attr
        return None

    def attribute_value(self, name: str, default: Any = None) -> Any:
        attr = self.attribute(name)
        if attr is not None:
            return attr.value
        return self.extra_inputs.get(name, default)

    @property
    def has_price(self) -> bool:
        return self.pricing.total_price is not None and not self.pricing.hide_price


@dataclass(frozen=True)
class AccessContext:
    """Authorization scope supplied by the consumer adapter (Phase 16)."""
    consumer: str = "internal"                # bale_bot | mcp | ai_chat | internal
    bot_id: str | None = None                 # tenant scope for bale_bot
    allow_unpublished: bool = False
    include_internal_ids: bool = False
    correlation_id: str | None = None


@dataclass(frozen=True)
class ProviderErrorInfo:
    kind: str          # invalid_request | unauthorized | not_found | rate_limited |
                       # source_unavailable | timeout | network | invalid_json |
                       # schema_drift | unpublished
    retryable: bool = False
    http_status: int | None = None
    message: str = ""


class PropertyEngineError(Exception):
    def __init__(self, info: ProviderErrorInfo):
        super().__init__(info.message or info.kind)
        self.info = info
