"""Dedicated Content Creator transport. Public AI Chat configuration is untouched."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
import uuid
from collections.abc import Callable

import httpx

from core.ai_provider import AIError
from core.content_tokens import message_counts, count_tokens
from core.content_accounting import record as record_accounting
from core.content_costs import estimate_usd

MODEL = "mistralai/mistral-nemo"
API_KEY_ENV = "CONTENT_CREATION_API_KEY"
CHAT_URL = "https://ai.chabokan.net/v1/chat/completions"
DEFAULT_TIMEOUT = 60.0
MAX_OUTPUT_TOKENS = 450
CONNECT_TIMEOUT = 20.0
MAX_RESPONSE_BYTES = 131072
PROVIDER = "chabokan"


def failure_code(status: int, payload: object) -> str:
    error = payload.get("error", {}) if isinstance(payload, dict) else {}
    if status == 200 and isinstance(error, dict) and isinstance(error.get("code"), int):
        status = error["code"]
    message = str(error).lower()
    if status in {408, 504}:
        return 'timeout'
    if status in {401, 403}:
        return "unauthorized"
    if status == 402 or any(term in message for term in (
            "insufficient balance", "insufficient credits", "insufficient funds")):
        return "payment_required"
    if status == 429:
        return "rate_limited"
    if status == 404 or any(term in message for term in (
            "no endpoints found", "model not found", "model unavailable", "no available provider")):
        return "model_unavailable"
    if status in {400, 422}:
        return "invalid_request"
    return "server_error" if status >= 500 else "http_error"


def sanitized_error(payload: object, key: str, messages: list[dict]) -> str:
    """Keep provider diagnostics but remove secrets and any echoed user input."""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return "provider_error_body_unavailable"
    # Do not log metadata.raw, headers, request payloads or arbitrary nested data.
    diagnostic = str(error.get("message", "provider_error"))
    diagnostic = diagnostic.replace(key, "[credential]")
    for message in messages:
        content = message.get("content")
        if isinstance(content, str) and content:
            diagnostic = diagnostic.replace(content, "[input]")
            for word in re.findall(r"[\w@.+-]{4,}", content):
                diagnostic = diagnostic.replace(word, "[input]")
    diagnostic = re.sub(r"(?i)(bearer\s+\S+|sk-[\w-]+)", "[credential]", diagnostic)
    # Quoted fragments may be partial echoes of sensitive user input.
    diagnostic = re.sub(r'''["'`].*?["'`]''', "[quoted]", diagnostic)
    diagnostic = re.sub(r"[\u0600-\u06ff]+", "[text]", diagnostic)
    return diagnostic.replace("\n", " ").replace("\r", " ")[:400]


def extract_text(payload: object) -> str:
    try:
        content = payload["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(part["text"] for part in content
                              if isinstance(part, dict) and isinstance(part.get("text"), str))
        if not isinstance(content, str) or not content.strip():
            raise ValueError()
        return content.strip()
    except (KeyError, IndexError, TypeError, ValueError):
        raise AIError("invalid_response") from None


def extract_usage(payload: object) -> dict:
    """Expose only numeric billing metadata, never arbitrary provider fields."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return {}
    result = {}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens", "cost", "cost_usd"):
        value = usage.get(field)
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            result[field] = value
    if isinstance(usage.get("currency"), str) and usage["currency"] in {"USD", "IRR", "IRT", "EUR"}:
        result["currency"] = usage["currency"]
    details = usage.get('prompt_tokens_details')
    if isinstance(details, dict) and type(details.get('cached_tokens')) is int and details['cached_tokens'] >= 0:
        result['cached_input_tokens'] = details['cached_tokens']
    return result


async def chat_completion(messages: list[dict], *, timeout: float = DEFAULT_TIMEOUT,
                          validate: Callable[[str], None] | None = None,
                          metadata: dict | None = None,
                          max_output_tokens: int = MAX_OUTPUT_TOKENS) -> str:
    key = os.getenv(API_KEY_ENV, "").strip()
    started = time.monotonic()
    code, status = "success", None
    correlation_id = uuid.uuid4().hex
    if metadata is not None:
        metadata.update(provider=PROVIDER, model=MODEL, correlation_id=correlation_id)
    diagnostic = "none"
    accounting = metadata if metadata is not None else {}
    accounting.update(provider=PROVIDER, model=MODEL, correlation_id=correlation_id)
    try:
        accounting.update(message_counts(messages, repair=accounting.get('is_repair', False)))
        if not key:
            diagnostic = "content_credential_unavailable"
            raise AIError("missing_key")
        # True async cancellation closes the connection; a retry cannot leave a
        # background synchronous request running. Bound both sockets and total time.
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)),
                                         follow_redirects=False) as client:
                async with client.stream("POST", CHAT_URL,
                        headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                 "X-Request-ID": correlation_id},
                        json={"model": MODEL, "messages": messages, "stream": False,
                              "temperature": 0.2, "max_tokens": max_output_tokens}) as response:
                    status = response.status_code
                    accounting['http_status'] = status
                    if metadata is not None:
                        metadata["http_status"] = status
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise AIError("invalid_response")
                    try:
                        payload = json.loads(body)
                    except (ValueError, UnicodeError):
                        payload = None
                    if status != 200 or (isinstance(payload, dict) and payload.get("error")):
                        diagnostic = sanitized_error(payload, key, messages)
                        raise AIError(failure_code(status, payload), status)
                    if isinstance(payload, dict):
                        accounting["usage"] = extract_usage(payload)
                        # Model identifiers are restricted to prevent copying
                        # arbitrary response text into reports or diagnostics.
                        actual_model = payload.get("model") if isinstance(payload, dict) else None
                        if isinstance(actual_model, str) and re.fullmatch(r"[a-zA-Z0-9/_.:-]{1,100}", actual_model):
                            accounting["response_model"] = actual_model
                    text = extract_text(payload)
                    accounting['local_output_tokens'] = count_tokens(text)
                    if payload["choices"][0].get("finish_reason") == "length":
                        raise AIError("invalid_response", status)
                    if validate is not None:
                        validate(text)
                    return text
    except (TimeoutError, httpx.TimeoutException):
        code = "timeout"
        raise AIError(code) from None
    except httpx.HTTPError:
        code = "network_error"
        raise AIError(code) from None
    except (ValueError, UnicodeError):
        code = "invalid_response"
        raise AIError(code) from None
    except AIError as exc:
        code = exc.code
        if exc.http_status is None:
            exc.http_status = status
        raise
    except Exception:
        code = "unexpected"
        raise AIError(code, status) from None
    finally:
        if code != "success" and diagnostic == "none":
            diagnostic = code
        logging.getLogger(__name__).log(logging.INFO if code == "success" else logging.WARNING,
            "content_provider provider=%s model=%s status=%s category=%s correlation_id=%s duration_ms=%d error=%s",
            PROVIDER, MODEL, status, code, correlation_id,
            int((time.monotonic() - started) * 1000), diagnostic)
        accounting['duration_ms'] = int((time.monotonic()-started)*1000)
        usage = accounting.get('usage', {})
        token_record = {
            'model': MODEL, 'correlation_id': correlation_id, 'category': code,
            'system_prompt_tokens': accounting.get('system_prompt_tokens'),
            'property_input_tokens': accounting.get('property_input_tokens'),
            'repair_input_tokens': accounting.get('repair_input_tokens'),
            'history_tokens': accounting.get('history_tokens'),
            'output_tokens': usage.get('completion_tokens'), 'total_tokens': usage.get('total_tokens'),
            'reported_input_tokens': usage.get('prompt_tokens'),
            'reported_api_cost': usage.get('cost'), 'currency': usage.get('currency'),
            'local_output_tokens': accounting.get('local_output_tokens'),
            'cached_input_tokens': usage.get('cached_input_tokens'),
            'duration_ms': accounting['duration_ms']}
        if token_record['currency'] is None:
            token_record.pop('currency')
        token_record.update(estimate_usd(usage))
        record_accounting(token_record)
        logging.getLogger(__name__).info('content_token_accounting %s', json.dumps(token_record, separators=(',', ':')))
