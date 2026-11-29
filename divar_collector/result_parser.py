"""Parse public Divar result-list cards. Selectors come only from selectors.py.

Each card yields the post id (from a valid href), raw title/price/area/rooms,
thumbnail, badges and the absolute detail URL. Missing fields stay None; nothing
is guessed. Cards without a valid id/link are skipped with a reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from lxml import html as lxml_html

from . import normalizer, selectors
from .selectors import PARSER_VERSION, RESULT_SELECTORS


@dataclass
class Card:
    post_id: str | None
    url: str | None
    title_raw: str | None = None
    price_text_raw: str | None = None
    area_text_raw: str | None = None
    rooms_text_raw: str | None = None
    thumbnail_url: str | None = None
    badges: list = field(default_factory=list)
    published_text_raw: str | None = None
    skip_reason: str | None = None


def _text(node):
    if node is None:
        return None
    value = " ".join(node.text_content().split())
    return value or None


def _post_id_from_href(href):
    if not href:
        return None
    path = urlsplit(href).path
    tail = path.rstrip("/").rsplit("/", 1)[-1]
    # Public detail paths end with the opaque post id (e.g. gakvkyPJ).
    if tail and tail.isascii() and tail.isalnum() and len(tail) >= 6:
        return tail
    return None


def _absolute(href, base="https://divar.ir"):
    if not href:
        return None
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return base + href
    return None


def parse_cards(document, *, base="https://divar.ir"):
    """Return (cards, skipped). ``document`` is HTML text or an lxml tree."""
    if isinstance(document, (bytes, bytearray)):
        document = document.decode("utf-8", errors="replace")
    tree = document if hasattr(document, "xpath") else lxml_html.fromstring(document or "<html></html>")

    cards, skipped = [], []
    anchors = selectors.query(tree, RESULT_SELECTORS["card"])
    for anchor in anchors:
        href = anchor.get("href")
        post_id = _post_id_from_href(href)
        url = _absolute(href, base)
        if not post_id or not url:
            skipped.append({"href": href, "skip_reason": "missing_id_or_link"})
            continue
        title = _text(_first(anchor, RESULT_SELECTORS["title"]))
        description = _text(_first(anchor, RESULT_SELECTORS["description"]))
        thumb_node = _first(anchor, RESULT_SELECTORS["thumbnail"])
        thumbnail = thumb_node.get("src") if thumb_node is not None else None
        badges = [_text(node) for node in selectors.query(anchor, RESULT_SELECTORS["badge"])]
        badges = [b for b in badges if b]
        cards.append(Card(
            post_id=post_id, url=url, title_raw=title,
            price_text_raw=description,
            area_text_raw=normalizer.to_ascii_digits(description) if description else None,
            thumbnail_url=_absolute(thumbnail, base) if thumbnail else None,
            badges=badges,
        ))
    return cards, skipped


def _first(node, selector):
    found = selectors.query(node, selector)
    return found[0] if found else None


def schema_anomaly(cards, minimum=selectors.MIN_EXPECTED_CARDS):
    """True when the parse count is positive but implausibly low."""
    return 0 < len(cards) < minimum


__all__ = ["Card", "parse_cards", "schema_anomaly", "PARSER_VERSION"]