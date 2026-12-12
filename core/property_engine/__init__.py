"""Unified Property Engine — single search/details core for Bale, MCP, AI Chat."""
from .models import (
    AccessContext, DataQualityIssue, DynamicAttribute, NormalizedProperty,
    Pricing, PropertyEngineError, PropertyMediaItem, PublicationStatus,
    ProviderErrorInfo, TradeType,
)
from .normalizer import dynamic_display, normalize_media, normalize_property
from .provider import MelkTabrizProvider, classify_http_status
from .engine import (
    DetailsResult, PropertyQuery, SearchPage, UnifiedPropertyEngine,
    build_provider_params, engine_enabled, get_default_engine,
    normalize_query, parse_money_toman, score_property, to_legacy_dict,
    to_public_dict,
)
from .registry import (
    CATEGORIES, all_category_ids, get_category, is_provider_supported,
    provider_params_for, resolve_category_id, supported_category_ids,
)

__all__ = [
    "AccessContext", "CATEGORIES", "DataQualityIssue", "DetailsResult",
    "DynamicAttribute", "MelkTabrizProvider", "NormalizedProperty",
    "Pricing", "PropertyEngineError", "PropertyMediaItem", "PropertyQuery",
    "PublicationStatus", "ProviderErrorInfo", "SearchPage", "TradeType",
    "UnifiedPropertyEngine", "all_category_ids", "build_provider_params",
    "classify_http_status", "dynamic_display", "engine_enabled",
    "get_category", "get_default_engine", "is_provider_supported",
    "normalize_media", "normalize_property", "normalize_query",
    "parse_money_toman", "provider_params_for", "resolve_category_id",
    "score_property", "supported_category_ids", "to_legacy_dict",
    "to_public_dict",
]
