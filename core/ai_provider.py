"""Independent AI provider for the content creator.

Only the Chabok free model is used. The API key is read from the environment
(``FREE_AI_API_KEY``) and is never stored, logged, or echoed. Swapping providers
in the future only requires replacing this module; the content flow is agnostic.
"""
from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.request

BASE_URL = "https://ai.chabokan.net/v1"
CHAT_URL = BASE_URL + "/chat/completions"
MODEL = "chabok/free"
API_KEY_ENV = "FREE_AI_API_KEY"
DEFAULT_TIMEOUT = 30


class AIError(Exception):
    def __init__(self, code: str, http_status: int | None = None):
        super().__init__(code)
        self.code = code
        self.http_status = http_status


def _api_key() -> str:
    return (os.getenv(API_KEY_ENV, "") or "").strip()


def _map_http_status(status: int) -> str:
    if status == 401:
        return "unauthorized"
    if status == 402:
        return "payment_required"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "server_error"
    return "http_error"


def _request(payload: dict, timeout: float) -> str:
    key = _api_key()
    if not key:
        raise AIError("missing_key")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        CHAT_URL,
        data=data,
        method="POST",
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise AIError(_map_http_status(exc.code), exc.code) from None
    except urllib.error.URLError as exc:
        reason = str(exc).lower()
        raise AIError("timeout" if "timed out" in reason or "timeout" in reason else "network_error") from None
    except (TimeoutError, socket.timeout):
        raise AIError("timeout") from None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        raise AIError("invalid_response") from None
    try:
        choice = parsed["choices"][0]
        content = choice.get("message", {}).get("content")
        if content is None:
            content = choice.get("text")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise AIError("invalid_response") from None
    if isinstance(content, list):
        # Some OpenAI-compatible gateways return content parts instead of a
        # single string.  Only text parts are accepted.
        content = "".join(
            str(part.get("text", "")) for part in content
            if isinstance(part, dict) and part.get("text") is not None
        )
    if not isinstance(content, str) or not content.strip():
        raise AIError("invalid_response")
    return content


def _log(status: str, code: str | None, http_status: int | None, latency_ms: int) -> None:
    try:
        from core.app_logging import record_log

        record_log(
            level="INFO" if status == "success" else "WARNING",
            category="content.ai",
            component="bot.content",
            error_type=code,
            message="ai request",
            technical_detail=f"status={status} http={http_status} latency_ms={latency_ms}",
            queued=True,
        )
    except Exception:
        return


def chat_completion(messages: list[dict], *, timeout: float = DEFAULT_TIMEOUT, model: str = MODEL) -> str:
    started = time.monotonic()
    payload = {"model": model, "messages": messages, "temperature": 0.7}
    try:
        text = _request(payload, timeout)
    except AIError as exc:
        _log("error", exc.code, exc.http_status, int((time.monotonic() - started) * 1000))
        raise
    _log("success", None, None, int((time.monotonic() - started) * 1000))
    return text
