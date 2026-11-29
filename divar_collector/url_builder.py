"""Build valid, reproducible public Divar search URLs.

Only documented, public search parameters are emitted. No private endpoints,
no guessed neighborhood ids, no cursor guessing. The query text is encoded with
the standard URL encoder. Raw and canonical URLs are kept separate by callers.
"""
from __future__ import annotations

from urllib.parse import quote, urlencode, urlsplit, urlunsplit

# Public search path only. Never construct /v8/postlist or any private API.
DEFAULT_BASE = "https://divar.ir/s/{city}/{category}"

# Categories and deal types are explicit allow-lists, not free-form guesses.
KNOWN_CATEGORIES = frozenset({"buy-apartment", "sell-apartment", "rent-apartment"})
KNOWN_DEALS = frozenset({"buy", "sell", "rent"})


class URLBuildError(ValueError):
    pass


def _slug(value, field):
    text = str(value or "").strip()
    if not text:
        raise URLBuildError(f"{field} لازم است")
    if not all(c.isascii() and (c.isalnum() or c in "-_") for c in text):
        raise URLBuildError(f"{field} باید اسلاگ معتبر باشد")
    return text


def build_search_url(*, city="tabriz", category="buy-apartment", query_text="",
                     deal=None, min_area=None, max_area=None, min_price=None,
                     max_price=None, rooms=None, build_year=None, bbox=None,
                     map_bbox=None, base=DEFAULT_BASE):
    """Return a public search URL. Only known parameters are added.

    ``query_text`` is a free-text ``q`` search, not a hard neighborhood filter.
    ``bbox``/``map_bbox`` are passed through only when supplied from a real,
    valid public search URL. Unknown/blank fields are omitted (not guessed).
    """
    city = _slug(city, "city")
    if category not in KNOWN_CATEGORIES:
        raise URLBuildError("دسته‌بندی ملک نامعتبر است")
    if deal is not None and deal not in KNOWN_DEALS:
        raise URLBuildError("نوع معامله نامعتبر است")

    path = base.format(city=city, category=category)
    params: list[tuple[str, str]] = []
    if query_text and str(query_text).strip():
        params.append(("q", str(query_text).strip()))
    if deal is not None:
        params.append(("deal", deal))
    # Numeric filters are emitted only when explicitly provided and valid.
    for name, value in (("min_area", min_area), ("max_area", max_area),
                        ("min_price", min_price), ("max_price", max_price),
                        ("rooms", rooms), ("year", build_year)):
        if value is None:
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise URLBuildError(f"مقدار {name} باید عدد باشد") from None
        if number < 0:
            raise URLBuildError(f"مقدار {name} نامعتبر است")
        params.append((name, str(number)))
    for name, value in (("bbox", bbox), ("map_bbox", map_bbox)):
        if value and str(value).strip():
            # bbox is a comma-separated coordinate list; keep it verbatim but
            # only when the caller supplied it from a valid public URL.
            params.append((name, str(value).strip()))

    query = urlencode(params, quote_via=quote, safe=",")
    return urlunsplit(urlsplit(path)._replace(query=query))


def url_fingerprint(url):
    """Stable identity for a search URL, ignoring nothing (exact)."""
    from .store import digest
    return digest(url)