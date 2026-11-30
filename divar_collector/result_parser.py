"""Parse public Divar result-list cards. Selectors come only from selectors.py.

Each card yields the post id (from a valid href), raw title/price/area/rooms,
thumbnail, badges and the absolute detail URL. Missing fields stay None; nothing
is guessed. Cards without a valid id/link are skipped with a reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
import hashlib
import json
import re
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
    description_lines: list = field(default_factory=list)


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
    # Public URL-safe ids include '_' and '-'. Bound to the repository's
    # 64-character field and reject Unicode, escapes and other punctuation.
    if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", tail):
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


@dataclass
class CardCache:
    entries: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    changed_ids: set = field(default_factory=set)

    def snapshot(self, persisted_ids):
        return {key: value for key, value in self.entries.items() if key in persisted_ids
                and isinstance(value, dict) and isinstance(value.get('card'), dict)
                and value['card'].get('title_raw') and value['card'].get('price_text_raw')}


def _semantic_values(anchor, base):
    """Project consumed public values; presentation attributes never enter hash.

    Reading the small projection is necessary to detect real changes. Reuse it
    for full parsing on a miss, rather than querying the fields a second time.
    """
    descriptions = [_text(node) for node in selectors.query(anchor, RESULT_SELECTORS['description'])]
    thumbnail = _first(anchor, RESULT_SELECTORS['thumbnail'])
    return dict(title_raw=_text(_first(anchor, RESULT_SELECTORS['title'])),
        price_text_raw=descriptions[0] if descriptions else None,
        description_lines=descriptions,
        thumbnail_url=_absolute(thumbnail.get('src'), base) if thumbnail is not None else None,
        badges=[value for node in selectors.query(anchor, RESULT_SELECTORS['badge']) if (value := _text(node))])


def parse_cards(document, *, base="https://divar.ir", cache=None):
    """Return (cards, skipped). ``document`` is HTML text or an lxml tree."""
    if isinstance(document, (bytes, bytearray)):
        document = document.decode("utf-8", errors="replace")
    tree = document if hasattr(document, "xpath") else lxml_html.fromstring(document or "<html></html>")

    cards, skipped = [], []
    if cache is not None:
        cache.stats = dict(observed=0, full_parsed=0, reused=0)
        cache.changed_ids = set()
    anchors = selectors.query(tree, RESULT_SELECTORS["card"])
    for anchor in anchors:
        if cache is not None:
            cache.stats['observed'] += 1
        href = anchor.get("href")
        post_id = _post_id_from_href(href)
        url = _absolute(href, base)
        if not post_id or not url:
            skipped.append({"href": href, "skip_reason": "missing_id_or_link"})
            continue
        values = _semantic_values(anchor, base)
        signature = 'semantic-v1:' + hashlib.sha256(json.dumps(values, ensure_ascii=False,
            sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest() if cache is not None else None
        previous = cache.entries.get(post_id) if cache is not None else None
        if not isinstance(previous, dict):
            previous = None
        old_card = None
        if isinstance(previous, dict):
            try:
                old_card = Card(**previous['card'])
                if old_card.post_id != post_id or old_card.url != url:
                    old_card = None
            except (KeyError, TypeError):
                pass  # Old/malformed checkpoints safely fall back to full parsing.
        if old_card is not None and old_card.title_raw and old_card.price_text_raw and previous.get('signature') == signature:
            cards.append(old_card)
            cache.stats['reused'] += 1
            continue
        description = values['price_text_raw']
        cards.append(Card(
            post_id=post_id, url=url, **values,
            area_text_raw=normalizer.to_ascii_digits(description) if description else None,
        ))
        if cache is not None:
            cache.stats['full_parsed'] += 1
            if old_card != cards[-1] or previous.get('signature') != signature:
                cache.changed_ids.add(post_id)
            if cards[-1].title_raw and cards[-1].price_text_raw:
                cache.entries[post_id] = dict(signature=signature, card=asdict(cards[-1]))
            else:
                cache.entries.pop(post_id, None)
    return cards, skipped


def _first(node, selector):
    found = selectors.query(node, selector)
    return found[0] if found else None


def schema_anomaly(cards, minimum=selectors.MIN_EXPECTED_CARDS, *, document=None):
    """Zero cards require explicit empty-result markup, not an unknown page."""
    if cards:
        return len(cards) < minimum
    if document is None:
        return True
    if isinstance(document, (bytes, bytearray)):
        document = document.decode("utf-8", errors="replace")
    tree = document if hasattr(document, "xpath") else lxml_html.fromstring(document or "<html></html>")
    # Present but unparseable cards must not be hidden by an empty-state node.
    if selectors.query(tree, RESULT_SELECTORS["card"]) or selectors.query(tree, RESULT_SELECTORS["card_container"]):
        return True
    return not bool(selectors.query(tree, RESULT_SELECTORS["empty"]))


__all__ = ["Card", "parse_cards", "schema_anomaly", "PARSER_VERSION"]
