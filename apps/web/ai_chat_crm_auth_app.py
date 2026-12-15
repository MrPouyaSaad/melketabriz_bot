"""Independent ASGI applications for the AI Chat CRM panels (Phase 03).

No frontend is created here. Each enabled panel exposes only the OIDC
authorization-code flow, server-side session API and a protected access-check
route. The super-admin application is fail-closed (503 on every request).
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Mapping

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

from core.ai_chat_crm_auth import (
    EVENT_UNAUTHORIZED_ACCESS,
    OIDC_STATE_TTL_SECONDS,
    PANEL_ADVISOR,
    PANEL_MANAGER,
    PANEL_SUPERADMIN,
    PANELS,
    AuthConfigError,
    AuthError,
    AuthRepository,
    AuthService,
    OIDCClient,
    PanelOIDCConfig,
    SessionContext,
    build_panel_config,
)
from core.ai_chat_crm_authorization import ROLE_PERMISSIONS, can

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        # Nginx appends the real client address at the end.
        return forwarded.split(",")[-1].strip() or None
    return request.client.host if request.client else None


def _allowed_origins(panel: str, env: Mapping[str, str]) -> list[str]:
    try:
        return list(build_panel_config(panel, env).allowed_origins)
    except AuthConfigError:
        return [f"https://{PANELS[panel].host}"]


def _closed_superadmin_app() -> FastAPI:
    app = FastAPI(title="AI Chat CRM super admin (disabled)", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def fail_closed_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    async def fail_closed(path: str = "") -> Response:
        return PlainTextResponse("Service unavailable\n", status_code=503)

    return app


def create_app(
    panel: str,
    *,
    engine=None,
    repository: AuthRepository | None = None,
    oidc_factory: Callable[[PanelOIDCConfig], OIDCClient] | None = None,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    session_ttl: int | None = None,
    idle_ttl: int | None = None,
) -> FastAPI:
    """Create one isolated panel application."""
    definition = PANELS.get(panel)
    if definition is None:
        raise ValueError("unknown panel")
    if panel == PANEL_SUPERADMIN or not definition.enabled or not definition.login_enabled:
        return _closed_superadmin_app()
    environment: Mapping[str, str] = os.environ if env is None else env
    if repository is None:
        if engine is None:
            from core.db import engine as default_engine

            engine = default_engine
        repository = AuthRepository(engine)

    app = FastAPI(
        title=f"AI Chat CRM {panel}",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.crm_repository = repository
    app.state.crm_env = environment
    app.state.crm_clock = clock
    app.state.crm_oidc_factory = oidc_factory
    app.state.crm_oidc = None
    app.state.crm_oidc_key = None
    app.state.crm_session_ttl = session_ttl
    app.state.crm_idle_ttl = idle_ttl

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(panel, environment),
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(AuthError)
    async def auth_error_handler(request: Request, exc: AuthError):
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    def _service(request: Request) -> AuthService:
        try:
            config = build_panel_config(panel, environment)
        except AuthConfigError:
            raise AuthError(503, "Service unavailable") from None
        oidc_key = (config.issuer, config.client_id, config.client_secret, config.redirect_uri)
        if request.app.state.crm_oidc is None or request.app.state.crm_oidc_key != oidc_key:
            factory = request.app.state.crm_oidc_factory
            request.app.state.crm_oidc = factory(config) if factory else OIDCClient(config, env=environment, clock=clock)
            request.app.state.crm_oidc_key = oidc_key
        kwargs: dict[str, Any] = {}
        if request.app.state.crm_session_ttl is not None:
            kwargs["session_ttl"] = request.app.state.crm_session_ttl
        if request.app.state.crm_idle_ttl is not None:
            kwargs["idle_ttl"] = request.app.state.crm_idle_ttl
        return AuthService(
            panel,
            config,
            request.app.state.crm_repository,
            request.app.state.crm_oidc,
            clock=clock,
            env=environment,
            **kwargs,
        )

    def current_session(request: Request) -> SessionContext:
        service = _service(request)
        token = request.cookies.get(definition.session_cookie)
        correlation_id = request.headers.get("x-request-id")
        context = service.authenticate(
            token,
            ip=_client_ip(request),
            correlation_id=correlation_id,
        )
        if context is None:
            service.audit(
                EVENT_UNAUTHORIZED_ACCESS,
                "denied",
                ip=_client_ip(request),
                correlation_id=correlation_id,
                detail={"reason": "missing_or_invalid_session", "path": request.url.path},
            )
            raise AuthError(401, "authentication required")
        request.state.crm_context = context
        return context

    def csrf_session(request: Request, context: SessionContext = Depends(current_session)) -> SessionContext:
        service = _service(request)
        service.verify_csrf(
            context,
            header_token=request.headers.get("x-csrf-token"),
            cookie_token=request.cookies.get(definition.csrf_cookie),
            origin=request.headers.get("origin"),
            sec_fetch_site=request.headers.get("sec-fetch-site"),
        )
        return context

    def permission_dependency(permission: str):
        def dependency(request: Request, context: SessionContext = Depends(current_session)) -> SessionContext:
            if not can(context, permission):
                service = _service(request)
                service.audit(
                    EVENT_UNAUTHORIZED_ACCESS,
                    "denied",
                    subject=context.subject,
                    username=context.username,
                    role=context.role,
                    ip=_client_ip(request),
                    correlation_id=request.headers.get("x-request-id"),
                    detail={"reason": "permission_denied", "permission": permission},
                )
                raise AuthError(403, "insufficient permission")
            return context

        return dependency

    def _set_flow_cookies(response: Response, cookies: Mapping[str, str]) -> None:
        for name, value in cookies.items():
            response.set_cookie(
                name,
                value,
                max_age=OIDC_STATE_TTL_SECONDS,
                path="/auth",
                httponly=True,
                secure=True,
                samesite="lax",
            )

    def _clear_flow_cookies(response: Response, service: AuthService) -> None:
        for name in service.state_cookie_names():
            response.delete_cookie(name, path="/auth")

    @app.get("/auth/login", include_in_schema=False)
    def auth_login(request: Request) -> Response:
        service = _service(request)
        url, cookies = service.login_start(ip=_client_ip(request))
        response = RedirectResponse(url, status_code=302)
        _set_flow_cookies(response, cookies)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/auth/callback", include_in_schema=False)
    def auth_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> Response:
        service = _service(request)
        try:
            result = service.login_callback(
                code=code,
                state=state,
                error=error,
                cookies=request.cookies,
                ip=_client_ip(request),
                correlation_id=request.headers.get("x-request-id"),
                existing_session_token=request.cookies.get(definition.session_cookie),
            )
        except AuthError as exc:
            response: Response = JSONResponse(
                {"detail": exc.detail},
                status_code=exc.status_code,
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            )
            _clear_flow_cookies(response, service)
            return response
        response = RedirectResponse("/api/auth/session", status_code=303)
        ttl = service.session_ttl
        response.set_cookie(
            definition.session_cookie,
            result.session_token,
            max_age=ttl,
            path="/",
            httponly=True,
            secure=True,
            samesite="lax",
        )
        response.set_cookie(
            definition.csrf_cookie,
            result.csrf_token,
            max_age=ttl,
            path="/",
            httponly=False,
            secure=True,
            samesite="lax",
        )
        _clear_flow_cookies(response, service)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/api/auth/session")
    def auth_session(context: SessionContext = Depends(current_session)) -> dict:
        return {
            "authenticated": True,
            "panel": context.panel,
            "role": context.role,
            "subject": context.subject,
            "username": context.username,
            "expires_at": context.expires_at,
            "idle_expires_at": context.idle_expires_at,
            "permissions": sorted(ROLE_PERMISSIONS.get(context.role, frozenset())),
        }

    @app.get("/api/auth/me")
    def auth_me(context: SessionContext = Depends(current_session)) -> dict:
        return {
            "authenticated": True,
            "panel": context.panel,
            "role": context.role,
            "subject": context.subject,
            "username": context.username,
        }

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, context: SessionContext = Depends(csrf_session)) -> Response:
        service = _service(request)
        service.logout(
            context,
            ip=_client_ip(request),
            correlation_id=request.headers.get("x-request-id"),
        )
        response = JSONResponse({"ok": True, "panel": context.panel})
        response.delete_cookie(definition.session_cookie, path="/")
        response.delete_cookie(definition.csrf_cookie, path="/")
        return response

    if panel == PANEL_MANAGER:
        @app.get("/api/manager/access-check")
        def manager_access_check(context: SessionContext = Depends(permission_dependency("panel.manager.access"))) -> dict:
            return {
                "ok": True,
                "panel": PANEL_MANAGER,
                "role": context.role,
                "permissions": sorted(ROLE_PERMISSIONS[context.role]),
            }
    elif panel == PANEL_ADVISOR:
        @app.get("/api/advisor/access-check")
        def advisor_access_check(context: SessionContext = Depends(permission_dependency("panel.advisor.access"))) -> dict:
            return {
                "ok": True,
                "panel": PANEL_ADVISOR,
                "role": context.role,
                "permissions": sorted(ROLE_PERMISSIONS[context.role]),
            }

    return app
