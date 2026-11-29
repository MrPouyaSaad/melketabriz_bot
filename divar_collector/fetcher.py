"""Fetch public, authorized Divar pages over HTTP. Never bypasses limits.

Enforces a fixed timeout, bounded response size, destination-host validation,
redirect control, a standard User-Agent, response timing/status capture and the
Phase A per-host rate limit. On 401/403/429/CAPTCHA/challenge it stops and
returns a blocked result; it never retries to evade a restriction.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

from . import policy

# Only the public Divar host is ever contacted.
ALLOWED_HOSTS = frozenset({"divar.ir", "www.divar.ir"})
USER_AGENT = "Advisor24DivarCollector/0.1 (+public read-only; respects access limits)"
DEFAULT_TIMEOUT = 15
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class FetchError(Exception):
    """Transport failure; safe to retry only for transient cases."""

    def __init__(self, code, *, retryable=True, retry_after=0, http_status=None):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.http_status = http_status


@dataclass
class FetchResult:
    url: str
    status_code: int | None
    content_type: str
    body: str
    elapsed_ms: int
    redirected: bool
    final_url: str
    headers: dict = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return policy.inspect_response(self.status_code, self.body[:2048]).blocked

    @property
    def block_code(self) -> str:
        return policy.inspect_response(self.status_code, self.body[:2048]).error_code


def validate_destination(url):
    host = (urlsplit(url).hostname or "").casefold()
    if host not in ALLOWED_HOSTS:
        raise FetchError("host_not_allowed", retryable=False)
    return host


def _read_bounded(response, limit=MAX_RESPONSE_BYTES):
    chunks, size = [], 0
    for chunk in response.iter_content(chunk_size=65536):
        if not chunk:
            continue
        size += len(chunk)
        if size > limit:
            raise FetchError("payload_limit", retryable=False, http_status=response.status_code)
        chunks.append(chunk)
    return b"".join(chunks)


def fetch_public_page(url, *, session=None, timeout=DEFAULT_TIMEOUT,
                      max_bytes=MAX_RESPONSE_BYTES, throttle=None):
    """Fetch one public page. ``throttle`` returns seconds to wait (rate limit).

    Returns a FetchResult on any HTTP response (including a blocked one, so the
    caller can record BLOCKED_BY_SOURCE). Raises FetchError for transport issues.
    """
    validate_destination(url)
    if throttle is not None:
        wait = throttle()
        if wait and wait > 0:
            time.sleep(min(wait, 5))
    client = session or requests
    started = time.perf_counter()
    try:
        response = client.get(
            url, timeout=timeout, allow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            stream=True,
        )
    except requests.Timeout:
        raise FetchError("timeout", retryable=True) from None
    except requests.ConnectionError:
        raise FetchError("connection_error", retryable=True) from None
    except requests.RequestException:
        raise FetchError("request_error", retryable=True) from None

    with response:
        status = response.status_code
        content_type = response.headers.get("Content-Type", "")
        final_url = response.url
        if (urlsplit(final_url).hostname or "").casefold() not in ALLOWED_HOSTS:
            raise FetchError("host_not_allowed", retryable=False, http_status=status)
        body_bytes = _read_bounded(response, max_bytes)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    body = body_bytes.decode("utf-8", errors="replace")

    decision = policy.inspect_response(status, body[:2048])
    if decision.blocked:
        return FetchResult(url=url, status_code=status, content_type=content_type,
                           body=body, elapsed_ms=elapsed_ms,
                           redirected=final_url != url, final_url=final_url,
                           headers={"x-divar-blocked": decision.error_code})
    if status >= 500:
        raise FetchError("server_error", retryable=True, http_status=status)
    if status >= 400:
        raise FetchError("client_error", retryable=False, http_status=status)
    return FetchResult(url=url, status_code=status, content_type=content_type,
                       body=body, elapsed_ms=elapsed_ms,
                       redirected=final_url != url, final_url=final_url,
                       headers=dict(response.headers))


def is_html(content_type, body):
    lowered = (content_type or "").lower()
    if "html" in lowered:
        return True
    return "<html" in (body[:512].lower())