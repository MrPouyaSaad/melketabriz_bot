"""PaginationController: detect and advance real, permitted result continuation.

Continuation method is never guessed. Supported, in priority order: an explicit
next-page link, a public load-more control, or a DOM scroll that demonstrably
adds new cards. Duplicate pages are detected by content hash; repeated cursor or
unchanged DOM stops pagination safely. No page=2 / cursor guessing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import selectors
from .store import digest

# Terminal statuses (mirror policy.STOP_REASONS naming for pagination).
END_CONFIRMED = "END_CONFIRMED"
NO_NEXT_PAGE = "NO_NEXT_PAGE"
POSSIBLE_END_UNCONFIRMED = "POSSIBLE_END_UNCONFIRMED"
SAFETY_LIMIT_REACHED = "SAFETY_LIMIT_REACHED"
BLOCKED_BY_SOURCE = "BLOCKED_BY_SOURCE"
PARSER_SCHEMA_CHANGED = "PARSER_SCHEMA_CHANGED"
CURSOR_INVALID = "CURSOR_INVALID"
# Non-terminal continuation actions.
NEXT_URL = "NEXT_URL"
LOAD_MORE = "LOAD_MORE"


@dataclass
class PageState:
    page_sequence: int = 0
    seen_page_hashes: set = field(default_factory=set)
    seen_post_ids: set = field(default_factory=set)
    seen_cursors: set = field(default_factory=set)
    last_post_id: str | None = None
    no_change_cycles: int = 0


def page_hash(cards):
    """Stable hash of a page's post ids, for duplicate-page detection."""
    return digest([c.post_id for c in cards])


def new_cards(cards, state):
    fresh = []
    for card in cards:
        if card.post_id not in state.seen_post_ids:
            state.seen_post_ids.add(card.post_id)
            fresh.append(card)
    return fresh


def _tree(document):
    if hasattr(document, "xpath"):
        return document
    from lxml import html as lxml_html
    text = document.decode("utf-8", "replace") if isinstance(document, (bytes, bytearray)) else (document or "")
    return lxml_html.fromstring(text or "<html></html>")


def next_page_link(document):
    """Return an explicit public next-page href, or None. Never constructs one."""
    tree = _tree(document)
    for selector in ("a[rel='next']", "a.next", "a[aria-label='next']"):
        nodes = selectors.query(tree, selector)
        if nodes and nodes[0].get("href"):
            return nodes[0].get("href")
    return None


def load_more_control(document):
    tree = _tree(document)
    for selector in ("button.load-more", "a.load-more", "[data-testid='load-more']"):
        nodes = selectors.query(tree, selector)
        if nodes:
            return selector
    return None


def advance(state, cards, *, next_href=None, has_load_more=False,
            explicit_end=False, blocked=False, max_cycles=50, fresh_cards=None):
    """Decide the next pagination action. Returns a status string.

    Pure decision logic (no network); the caller performs the actual fetch/scroll
    and feeds the next page's cards back in. Guarantees termination.
    """
    if blocked:
        return BLOCKED_BY_SOURCE
    if state.page_sequence >= max_cycles:
        return SAFETY_LIMIT_REACHED

    current_hash = page_hash(cards)
    duplicate = current_hash in state.seen_page_hashes
    state.seen_page_hashes.add(current_hash)
    state.page_sequence += 1

    # The worker already deduplicates before persistence. Reusing that result
    # avoids consuming the same page twice and falsely confirming its end.
    fresh = new_cards(cards, state) if fresh_cards is None else fresh_cards
    if cards:
        state.last_post_id = cards[-1].post_id

    if duplicate and not fresh:
        return NO_NEXT_PAGE
    if explicit_end:
        return END_CONFIRMED

    # An explicit, observed continuation source is required; otherwise stop.
    if next_href:
        cursor_fp = digest(next_href)
        if cursor_fp in state.seen_cursors:
            return CURSOR_INVALID
        state.seen_cursors.add(cursor_fp)
        state.no_change_cycles = 0
        return "NEXT_URL"
    if has_load_more:
        state.no_change_cycles = 0
        return "LOAD_MORE"

    # No explicit continuation: an unchanged DOM is only a possible end.
    if not fresh:
        state.no_change_cycles += 1
    else:
        state.no_change_cycles = 0
    if state.no_change_cycles >= 2:
        return POSSIBLE_END_UNCONFIRMED
    return NO_NEXT_PAGE if not fresh else POSSIBLE_END_UNCONFIRMED


__all__ = [
    "PageState", "page_hash", "new_cards", "next_page_link", "load_more_control",
    "advance", "END_CONFIRMED", "NO_NEXT_PAGE", "POSSIBLE_END_UNCONFIRMED",
    "SAFETY_LIMIT_REACHED", "BLOCKED_BY_SOURCE", "PARSER_SCHEMA_CHANGED",
    "CURSOR_INVALID", "NEXT_URL", "LOAD_MORE",
]
