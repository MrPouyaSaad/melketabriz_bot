"""Fetch a public Divar detail page. Reuses the safe PublicPageFetcher.

Detail fetching is opt-in (detail_fetch_enabled) and subject to the same host
validation, rate limit, size bound and BLOCKED_BY_SOURCE stop. No contact or
identity data is requested.
"""
from __future__ import annotations

from . import fetcher


def fetch_detail(url, *, session=None, timeout=fetcher.DEFAULT_TIMEOUT,
                 max_bytes=fetcher.MAX_RESPONSE_BYTES, throttle=None):
    """Return a FetchResult for a public detail page (may be blocked)."""
    return fetcher.fetch_public_page(url, session=session, timeout=timeout,
                                     max_bytes=max_bytes, throttle=throttle)


def detail_url(post_url):
    """Detail pages use the same public /v/<slug>/<post_id> path as the card."""
    return post_url