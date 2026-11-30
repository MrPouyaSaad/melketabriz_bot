"""Centralized parser configuration for Divar public pages.

All selectors live here and nowhere else. They are sample selectors observed on
public result/detail HTML, not a permanent contract. A sudden drop in parse
count must trigger PARSER_SCHEMA_CHANGED (a safe stop), never an assumption that
zero cards means the end of results.

A tiny CSS-subset evaluator (``query``) is provided so the collector does not
depend on the optional ``cssselect`` package. It supports the selector forms
used below: tag, .class, tag.class, descendant (space), and [attr='value'].
"""
from __future__ import annotations

import re

# Independent parser version; bump on any selector or extraction change.
PARSER_VERSION = "divar-parser-3"

# Result-list card selectors (public search results page).
RESULT_SELECTORS = {
    "card": "a.kt-post-card__action",
    "card_container": ".kt-post-card",
    "empty": ".kt-post-card__empty",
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

_ATTR_RE = re.compile(r"\[([\w-]+)(?:=['\"]([^'\"]*)['\"])?\]")


def _class_predicate(class_name):
    return f"[contains(concat(' ', normalize-space(@class), ' '), ' {class_name} ')]"


def _compound_to_xpath(part):
    """Translate one compound selector (no spaces) to an XPath predicate step."""
    attr_predicates = "".join(
        f"[@{name}='{value}']" if value is not None else f"[@{name}]"
        for name, value in _ATTR_RE.findall(part)
    )
    remainder = _ATTR_RE.sub("", part)
    tag = "*"
    classes = []
    if remainder:
        if remainder.startswith("."):
            classes = [c for c in remainder.split(".") if c]
        else:
            tag = remainder.split(".")[0] or "*"
            classes = [c for c in remainder.split(".")[1:] if c]
    step = tag
    for class_name in classes:
        step += _class_predicate(class_name)
    step += attr_predicates
    return step


def _selector_to_xpath(selector):
    parts = selector.split()
    steps = [_compound_to_xpath(part) for part in parts]
    # Descendant combinator between each compound.
    return ".//" + "/descendant::".join(steps)


def query(node, selector):
    """Evaluate a supported CSS-subset selector against an lxml node."""
    return node.xpath(_selector_to_xpath(selector))


# No card selector may be redefined outside this module.
__all__ = [
    "PARSER_VERSION",
    "RESULT_SELECTORS",
    "DETAIL_SELECTORS",
    "MIN_EXPECTED_CARDS",
    "query",
]
