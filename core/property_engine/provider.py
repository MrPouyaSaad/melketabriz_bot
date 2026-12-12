"""MelkTabriz provider adapter (Phase 3).

Search/List reuses the bot client's existing bounded, cached connector
(``bot.api_client._property_api_get``) so timeouts/dedupe/stampede behaviour
is unchanged. Details use the verified public endpoint
``GET /properties/info/by-code/{code}`` on the same API base; the ARM
``/api/apm/...`` consultant path is never used. Retry is limited to
transient failures (timeout/network/429/5xx); 4xx validation/auth errors
are never retried blindly.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from .models import ProviderErrorInfo, PropertyEngineError

_DEFAULT_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}
_NO_PROXY = {"http": None, "https": None}
_RETRYABLE_KINDS = {"timeout", "network", "rate_limited", "source_unavailable"}


def classify_http_status(status: int) -> ProviderErrorInfo:
    if status == 400:
        return ProviderErrorInfo("invalid_request", False, status, "provider rejected the request (400)")
    if status in (401, 403):
        return ProviderErrorInfo("unauthorized", False, status, "provider authentication/authorization failed")
    if status == 404:
        return ProviderErrorInfo("not_found", False, status, "property not found at provider")
    if status == 429:
        return ProviderErrorInfo("rate_limited", True, status, "provider rate limited the request")
    if status >= 500:
        return ProviderErrorInfo("source_unavailable", True, status, "provider returned a server error")
    return ProviderErrorInfo("source_unavailable", status >= 500, status, f"unexpected provider status {status}")


class MelkTabrizProvider:
    """Thin, testable adapter over the live MelkTabriz public API."""

    def __init__(self, *, http_get: Callable | None = None,
                 list_fetcher: Callable | None = None,
                 share_fetcher: Callable | None = None,
                 max_attempts: int = 2, retry_delay: float = 0.4,
                 timeout: tuple[float, float] = (3, 10)):
        self._http_get = http_get
        self._list_fetcher = list_fetcher
        self._share_fetcher = share_fetcher
        self.max_attempts = max(1, max_attempts)
        self.retry_delay = retry_delay
        self.timeout = timeout
        self.calls = 0

    # -- transport ------------------------------------------------------
    def _default_http_get(self, url: str, *, headers: dict, timeout, proxies):
        import requests
        return requests.get(url, headers=headers, timeout=timeout, proxies=proxies)

    def _get_json(self, url: str) -> Any:
        last_error: ProviderErrorInfo | None = None
        for attempt in range(1, self.max_attempts + 1):
            started = time.perf_counter()
            try:
                self.calls += 1
                getter = self._http_get or self._default_http_get
                response = getter(url, headers=_DEFAULT_HEADERS,
                                  timeout=self.timeout, proxies=_NO_PROXY)
            except Exception as exc:  # timeout / network are transient
                name = type(exc).__name__.lower()
                kind = "timeout" if "timeout" in name else "network"
                last_error = ProviderErrorInfo(kind, True, None, f"{type(exc).__name__}")
                if attempt < self.max_attempts:
                    time.sleep(self.retry_delay * attempt)
                    continue
                raise PropertyEngineError(last_error) from exc
            status = getattr(response, "status_code", None)
            if status == 200:
                try:
                    return response.json()
                except Exception as exc:
                    last_error = ProviderErrorInfo("invalid_json", True, status, "provider returned invalid JSON")
                    if attempt < self.max_attempts:
                        time.sleep(self.retry_delay * attempt)
                        continue
                    raise PropertyEngineError(last_error) from exc
            last_error = classify_http_status(int(status or 0))
            if last_error.retryable and attempt < self.max_attempts:
                time.sleep(self.retry_delay * attempt)
                continue
            raise PropertyEngineError(last_error)
        raise PropertyEngineError(last_error or ProviderErrorInfo("source_unavailable", True))

    # -- endpoints ------------------------------------------------------
    def info_url(self, source: dict | None, code: str) -> str:
        base = str((source or {}).get("api_base_url")
                   or "https://arus-api.melketabriz.ir/api/apu").rstrip("/")
        return f"{base}/properties/info/by-code/{str(code).strip()}"

    def get_info_by_code(self, code: str, source: dict | None = None) -> dict:
        """Return the raw ``data`` object of info/by-code, or raise engine error."""
        payload = self._get_json(self.info_url(source, code))
        if not isinstance(payload, dict):
            raise PropertyEngineError(ProviderErrorInfo("schema_drift", False, 200, "info payload is not an object"))
        data = payload.get("data")
        if payload.get("status") in (False, "error") and data is None:
            raise PropertyEngineError(ProviderErrorInfo("not_found", False, 404, "info endpoint reported no data"))
        if not isinstance(data, dict):
            raise PropertyEngineError(ProviderErrorInfo("schema_drift", False, 200, "info payload has no data object"))
        returned = str(data.get("code") or "").strip()
        if returned and returned != str(code).strip():
            raise PropertyEngineError(ProviderErrorInfo("schema_drift", False, 200, "info endpoint returned a different code"))
        return data

    def search_list_page(self, params: dict, *, source: dict | None = None) -> dict:
        """One bounded list page via the existing bot connector (cached there)."""
        if self._list_fetcher is not None:
            return self._list_fetcher(params, source=source)
        from bot.api_client import _normalize_prop_list, _property_api_get, _property_pagination
        data = _property_api_get(params, source=source)
        if not isinstance(data, dict) or not data.get("status"):
            raise PropertyEngineError(ProviderErrorInfo("source_unavailable", True, None, "list source unavailable"))
        page = int(params.get("page") or 1)
        limit = int(params.get("limit") or 24)
        rows = _normalize_prop_list(data)
        return {
            "status": True, "list": rows,
            "pagination": _property_pagination(data, page=page, limit=limit, row_count=len(rows)),
        }

    def fetch_share_template(self, code: str, source: dict | None = None) -> str | None:
        """Supplementary Share text supplier (fallback only, never primary details)."""
        if self._share_fetcher is not None:
            return self._share_fetcher(code, source)
        try:
            from bot.share_api import fetch_share_template_result
            result = fetch_share_template_result(str(code), use_cache=True, source=source)
        except Exception:
            return None
        if isinstance(result, dict) and result.get("status") == "available" \
                and str(result.get("code") or "").strip() == str(code).strip() \
                and isinstance(result.get("template"), str):
            return result["template"]
        return None
