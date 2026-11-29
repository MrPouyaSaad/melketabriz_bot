"""Centralized parser configuration for Divar public pages.

All selectors live here and nowhere else. They are sample selectors observed on
public result/detail HTML, not a permanent contract. A sudden drop in parse
count must trigger PARSER_SCHEMA_CHANGED (a safe stop), never an assumption that
zero cards means the end of results.
"""
from __future__ import annotations

# Independent parser version; bump on any selector or extraction change.
PARSER_VERSION = "divar-parser-1"

# Result-list card selectors (public search results page).
RESULT_SELECTORS = {
    "card": "a.kt-post-card__action",
    "title": ".kt-post-card__title",
    "description": ".kt-post-card__description",
    "thumbnail": ".kt-post-card-thumbnail img",
    "badge": ".kt-post-card-thumbnail__badge",
}

# Detail-page selectors (public post detail page).
DETAIL_SELECTORS = {
    "title": ".kt-page-title__title",
    "group_row": ".kt-group-row",
    "unexpandable_row": ".kt-unexpandable-row",
    "description": ".kt-description-row__text",
}

# A parse count below this threshold (but above zero) is treated as an anomaly.
MIN_EXPECTED_CARDS = 1

# No card selector may be redefined outside this module.
__all__ = [
    "PARSER_VERSION",
    "RESULT_SELECTORS",
    "DETAIL_SELECTORS",
    "MIN_EXPECTED_CARDS",
]