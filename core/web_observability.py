"""Shared HTTP observability for the production app and the isolated AI Chat app.

Both ``apps.web.main:app`` (production) and ``ai_chat.web.ai_chat_app:app`` (the
lightweight test harness) install this module so request-ID correlation, AI-chat
structured error logging and the error envelope behave identically in both.

Design goals:
- Preserve every existing ``detail`` message and response header contract.
- Add only an ``error`` object on ``/ai-chat*`` error responses.
- Never log PII or query strings (launch URLs carry one-time credentials).
"""
from __future__ import annotations

import re
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.app_logging import log_context, new_correlation_id, record_log, safe_traceback_summary

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")

# The six user-facing AI-chat endpoints called by ai-chat.js.  Only these get
# the ``http.ai_chat`` structured log line (in addition to the global logging).
AI_CHAT_OBSERVED_ROUTES = (
    "/ai-chat/messages",
    "/ai-chat/contact",
    "/ai-chat/campaigns",
    "/ai-chat/activity",
    "/ai-chat/history",
    "/ai-chat/story/access/me",
)

# Camera/microphone/geolocation are never used by the production AI chat app.
# getUserMedia exists only in the staging tour-demo script, served separately.
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
    "magnetometer=(), gyroscope=(), accelerometer=(), display-capture=(), "
    "interest-cohort=()"
)

_INTERNAL_ERROR_HEADER = "X-Error-Code"


def resolve_request_id(request: Request) -> str:
    """Reuse a valid inbound X-Request-ID, otherwise generate one."""
    supplied = request.headers.get("x-request-id", "")
    return supplied if REQUEST_ID_RE.fullmatch(supplied) else new_correlation_id()


def observed_ai_chat_route(request: Request) -> str | None:
    """Return the canonical observed route path when the request targets one of the six."""
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    if path in AI_CHAT_OBSERVED_ROUTES:
        return path
    # Path-parameter routes (e.g. /ai-chat/history/{id}) still belong to the
    # observed history family for correlation purposes.
    for observed in AI_CHAT_OBSERVED_ROUTES:
        if path == observed or path.startswith(observed + "/"):
            return observed
    return None


def infer_upstream(status: int, error_type: str | None = None) -> str:
    """Coarse upstream state derived from the response; no PII, no query string."""
    et = (error_type or "").lower()
    if "timeout" in et or "timeouterror" in et or status == 408 or status == 504:
        return "timeout"
    if status in {502, 503, 504}:
        return "unavailable"
    return "ok"


def error_code_for(status: int, internal_code: str | None = None) -> str:
    """Prefer the raise-site slug, otherwise fall back to http_<status>."""
    code = (internal_code or "").strip()
    if code and REQUEST_ID_RE.fullmatch(code):
        return code
    return f"http_{status}"


def log_ai_chat_request(
    request: Request,
    request_id: str,
    status: int,
    duration_ms: float,
    error_type: str | None = None,
) -> None:
    """Emit one structured, PII-free line for the six observed AI-chat routes."""
    route = observed_ai_chat_route(request)
    if route is None:
        return
    if not (status >= 400 or duration_ms > 2000):
        return
    upstream = infer_upstream(status, error_type)
    level = "ERROR" if status >= 500 or error_type else "WARNING"
    record_log(
        level=level,
        category="http.ai_chat",
        component="fastapi",
        message=f"ai_chat request · {request.method} {route} · status={status} · upstream={upstream} · ms={int(duration_ms)}",
        correlation_id=request_id,
        http_status=status,
        duration_ms=round(duration_ms, 1),
        error_type=error_type,
        queued=True,
    )


def error_response(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Build a /ai-chat* error response that keeps ``detail`` and adds ``error``."""
    request_id = getattr(request.state, "request_id", "") or resolve_request_id(request)
    detail = exc.detail
    headers = dict(getattr(exc, "headers", None) or {})
    internal_code = headers.pop(_INTERNAL_ERROR_HEADER, None)
    code = error_code_for(exc.status_code, internal_code)
    body = {
        "detail": detail,
        "error": {"code": code, "request_id": request_id},
    }
    headers["X-Request-ID"] = request_id
    return JSONResponse(body, status_code=exc.status_code, headers=headers)


def install_observability(app: FastAPI, *, with_permissions_policy: bool = True) -> None:
    """Attach request-ID, structured AI-chat logging and the error envelope to *app*.

    This is used by the isolated ``ai_chat_app`` harness.  The production
    ``apps.web.main`` app keeps its own middleware registration order and calls
    the same helpers directly so its behavior does not change.
    """
    @app.middleware("http")
    async def operational_observability(request: Request, call_next):
        correlation_id = resolve_request_id(request)
        request.state.request_id = correlation_id
        started = time.perf_counter()
        with log_context(correlation_id=correlation_id, service="web"):
            try:
                response = await call_next(request)
            except Exception as exc:
                route = request.scope.get("route")
                route_path = getattr(route, "path", "[unmatched]")
                record_log(
                    level="ERROR",
                    category="http.exception",
                    component="fastapi",
                    error_type=type(exc).__name__,
                    message=f"درخواست وب با استثنای مدیریت‌نشده پایان یافت · {request.method} {route_path}",
                    technical_detail=safe_traceback_summary((type(exc), exc, exc.__traceback__)),
                    http_status=500,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    correlation_id=correlation_id,
                    queued=True,
                )
                raise
            duration_ms = (time.perf_counter() - started) * 1000
            status = response.status_code
            response.headers["X-Request-ID"] = correlation_id
            if with_permissions_policy:
                response.headers["Permissions-Policy"] = PERMISSIONS_POLICY
            if status >= 500 or status in {403, 429}:
                route = request.scope.get("route")
                route_path = getattr(route, "path", "[unmatched]")
                category = "http.exception" if status >= 500 else "http.security"
                message = "خطای داخلی در پاسخ سرویس" if status >= 500 else "درخواست به‌دلیل کنترل دسترسی یا نرخ محدودیت رد شد"
                record_log(
                    level="ERROR" if status >= 500 else "WARNING",
                    category=category,
                    component="fastapi",
                    http_status=status,
                    message=f"{message} · {request.method} {route_path}",
                    duration_ms=duration_ms,
                    correlation_id=correlation_id,
                    queued=True,
                )
            log_ai_chat_request(request, correlation_id, status, duration_ms)
            return response

    @app.exception_handler(StarletteHTTPException)
    async def ai_chat_http_exception(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith("/ai-chat"):
            return error_response(request, exc)
        from fastapi.exception_handlers import http_exception_handler
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def ai_chat_validation_exception(request: Request, exc: RequestValidationError):
        response = await _default_validation_handler(request, exc)
        if request.url.path.startswith("/ai-chat"):
            request_id = getattr(request.state, "request_id", "") or resolve_request_id(request)
            response.headers["X-Request-ID"] = request_id
            try:
                payload = JSONResponse(
                    {"detail": "درخواست معتبر نیست.", "error": {"code": "http_422", "request_id": request_id}},
                    status_code=422,
                )
                return payload
            except Exception:
                pass
        return response


async def _default_validation_handler(request: Request, exc: RequestValidationError):
    from fastapi.exception_handlers import request_validation_exception_handler
    return await request_validation_exception_handler(request, exc)
