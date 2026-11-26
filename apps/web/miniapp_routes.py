"""Bale embedded management Mini App presentation layer.

These routes deliberately call the existing selection, link-cache, RBAC,
destination and publishing services.  They do not send messages or create a
second scheduler.
"""
from __future__ import annotations

import json
import hashlib
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from core import destinations, management, management_access as access, publishing
from core.app_logging import record_log
from core.area_source import area_options_for_bot
from core.db import session_scope
from core.miniapp import (
    CSRF_COOKIE,
    CENTRAL_SESSION_COOKIE,
    SESSION_COOKIE,
    csrf_token,
    csrf_valid,
    diagnostic_nonce_for_launch,
    issue_session,
    redeem_launch,
    session_from_request,
)
from core.models import BaleBotIdentity, BotSearchLink, PublishingDestination, PublishingJob, RegionGroup, Tenant

_CLIENT_ERROR_RATE: dict[str, list[float]] = {}
_CLIENT_ERROR_RATE_LOCK = threading.Lock()


def _allow_client_error(key: str) -> bool:
    now = time.monotonic()
    with _CLIENT_ERROR_RATE_LOCK:
        recent = [stamp for stamp in _CLIENT_ERROR_RATE.get(key, []) if now - stamp < 60]
        if len(recent) >= 5:
            _CLIENT_ERROR_RATE[key] = recent
            return False
        recent.append(now)
        _CLIENT_ERROR_RATE[key] = recent
        if len(_CLIENT_ERROR_RATE) > 4096:
            oldest = sorted(_CLIENT_ERROR_RATE, key=lambda item: _CLIENT_ERROR_RATE[item][-1])[:1024]
            for item in oldest:
                _CLIENT_ERROR_RATE.pop(item, None)
        return True


def register_miniapp_routes(app, web):
    templates = web.TEMPLATES

    @app.get("/miniapp/{feature}", response_class=HTMLResponse, include_in_schema=False)
    async def miniapp_page(request: Request, feature: str):
        if feature not in {"publishing", "links", "central"}:
            raise HTTPException(404, "مینی‌اپ پیدا نشد.")
        response = templates.TemplateResponse(
            request=request,
            name="platform_miniapp.html" if feature == "central" else "miniapp.html",
            context={
                "feature": feature,
                "launch": request.query_params.get("launch", ""),
                "diagnostic_transport_nonce": diagnostic_nonce_for_launch(
                    request.query_params.get("launch", ""), feature
                ),
                "local_browser_mode": bool(getattr(web, "LOCAL_MINIAPP_MOCKS", False)),
            },
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' https://tapi.bale.ai; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-src https://*.bale.ai; frame-ancestors https://*.bale.ai;"
        return response

    @app.post("/api/miniapp/session")
    async def miniapp_session(request: Request):
        data = await _json(request)
        feature = str(data.get("feature") or "")
        launch = str(data.get("launch") or "")
        if feature not in {"publishing", "links", "central"} or not launch:
            # Keep the production diagnosis useful without recording a launch
            # token, initData, cookie, or authenticated URL.
            record_log(
                level="WARNING",
                category="miniapp.auth",
                message=json.dumps({
                    "reason": "launch_parameter_missing",
                    "feature": feature or "unknown",
                    "launch_present": bool(launch),
                    "init_data_present": bool(data.get("init_data")),
                }, separators=(",", ":"), sort_keys=True),
            )
            raise HTTPException(422, "اطلاعات ورود مینی‌اپ کامل نیست.")
        diagnostic_fingerprint = data.get("diagnostic_transport_fingerprint")
        if not isinstance(diagnostic_fingerprint, str):
            diagnostic_fingerprint = None
        else:
            diagnostic_fingerprint = diagnostic_fingerprint[:128]
        diagnostic_error_code = data.get("diagnostic_error_code")
        if not isinstance(diagnostic_error_code, str):
            diagnostic_error_code = None
        else:
            diagnostic_error_code = diagnostic_error_code[:64]
        identity, method = redeem_launch(
            token=launch,
            init_data=str(data.get("init_data") or "") or None,
            feature=feature,
            diagnostic_fingerprint=diagnostic_fingerprint,
            diagnostic_error_code=diagnostic_error_code,
        )
        response = JSONResponse({"ok": True, "feature": feature, "auth_method": method, "expires_in": identity.expires_at - int(datetime.now(timezone.utc).timestamp())})
        secure = web.MINIAPP_BASE_URL.startswith("https://")
        # Bale Web embeds cross-site. Lax cookies are withheld in its iframe;
        # CSRF remains enforced for every mutation with SameSite=None.
        session_cookie = CENTRAL_SESSION_COOKIE if feature == "central" else SESSION_COOKIE
        response.set_cookie(session_cookie, issue_session(identity), max_age=900, httponly=True, secure=secure, samesite="none" if secure else "lax", path="/")
        response.set_cookie(CSRF_COOKIE, csrf_token(), max_age=900, httponly=False, secure=secure, samesite="none" if secure else "lax", path="/")
        return response

    @app.post("/api/miniapp/client-error")
    async def miniapp_client_error(request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 4096:
                raise HTTPException(413, "گزارش خطا بیش از اندازه است.")
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            raise HTTPException(422, "گزارش خطا معتبر نیست.") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "گزارش خطا معتبر نیست.")
        feature = str(data.get("feature") or "")
        if feature not in {"publishing", "links", "central"}:
            raise HTTPException(422, "قابلیت Mini App معتبر نیست.")
        csrf_value = data.get("csrf_token")
        if not csrf_valid(request, csrf_value if isinstance(csrf_value, str) else None):
            raise HTTPException(403, "اعتبار درخواست معتبر نیست.")
        _, actor, tenant = session_from_request(request, feature)
        rate_key = hashlib.sha256(f"{tenant.bot_id}:{actor.bale_id}".encode("utf-8")).hexdigest()
        if not _allow_client_error(rate_key):
            raise HTTPException(429, "گزارش خطا موقتاً محدود شده است.")
        error_type = str(data.get("error_type") or "ClientError")
        error_type = re.sub(r"[^A-Za-z0-9_.-]", "", error_type)[:80] or "ClientError"
        stage = str(data.get("stage") or "runtime")
        stage = re.sub(r"[^A-Za-z0-9_.-]", "", stage)[:48] or "runtime"
        record_log(level="ERROR", category="miniapp.frontend.failed", component="miniapp.frontend",
                   bot_id=tenant.bot_id, error_type=error_type,
                   message="خطای رابط Mini App گزارش شد", technical_detail=f"stage={stage}",
                   correlation_id=str(data.get("correlation_id") or "")[:64] or None,
                   http_status=200, queued=True)
        return {"ok": True}

    @app.get("/api/miniapp/{feature}/bootstrap")
    async def miniapp_bootstrap(request: Request, feature: str):
        identity, actor, tenant = session_from_request(request, feature)
        with session_scope() as db:
            live = db.scalar(select(Tenant).where(Tenant.id == tenant.id))
            if not live:
                raise HTTPException(404, "بات پیدا نشد.")
            permissions = sorted(access.permissions(db, live, actor))
            base = {"feature": feature, "bot_id": live.bot_id, "display_name": live.display_name, "permissions": permissions, "user_id": identity.bale_user_id}
            from core.platform_admin import is_platform_admin
            base["platform_admin"] = is_platform_admin(db, actor)
            if feature == "publishing":
                rows = db.scalars(select(PublishingDestination).where(PublishingDestination.tenant_id == live.id).order_by(PublishingDestination.id.desc())).all()
                destinations_view = [destinations.view(db, row) for row in rows]
                destinations_view = [row for row in destinations_view if row.get("eligible")]
                jobs = [publishing.job_view(db, row) for row in db.scalars(select(PublishingJob).where(PublishingJob.tenant_id == live.id).order_by(PublishingJob.next_run_at, PublishingJob.id.desc()).limit(50)).all()]
                base.update({"enabled": not bool(publishing.access_reason(db, live)), "access_reason": publishing.access_reason(db, live) or "", "destinations": destinations_view, "jobs": jobs})
        if feature == "publishing":
            area_data = await run_in_threadpool(area_options_for_bot, tenant.bot_id)
            base["filter_options"] = web._search_link_options(area_data)
        else:
            base["options"], base["links"] = await _link_inventory(web, tenant.bot_id)
        record_log(level="INFO", category="miniapp.frontend.ready", component="miniapp.frontend",
                   bot_id=tenant.bot_id, message="Mini App shell data verified and loaded",
                   technical_detail=f"feature={feature[:32]}", queued=True)
        return base

    @app.post("/api/miniapp/publishing/select")
    async def miniapp_select(request: Request):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "publishing", "publishing.create")
        try:
            selection = await run_in_threadpool(publishing.select_for_publishing, tenant.bot_id, data.get("selection") or {})
            intro, conclusion = publishing.validate_copy(data.get("intro_text", ""), data.get("conclusion_text", ""))
            with session_scope() as db:
                live = db.get(Tenant, tenant.id)
                access.require(db, live, actor, "publishing.create")
                confirmation = access.challenge(db, live, "publishing_selection", actor.key, {"selection": selection, "intro_text": intro, "conclusion_text": conclusion})
            return {"selection": selection, "sequence": publishing.preview_sequence(selection, intro, conclusion), "confirmation": confirmation}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/miniapp/publishing/jobs")
    async def miniapp_create_job(request: Request):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "publishing", "publishing.create")
        try:
            with session_scope() as db:
                live = db.get(Tenant, tenant.id)
                access.require(db, live, actor, "publishing.create")
                confirmed = access.consume(db, live, "publishing_selection", actor.key, str(data.get("selection_confirmation") or ""))
                intro, conclusion = publishing.validate_copy(data.get("intro_text", ""), data.get("conclusion_text", ""))
                if (intro, conclusion) != (confirmed.get("intro_text", ""), confirmed.get("conclusion_text", "")):
                    raise HTTPException(409, "انتخاب یا متن برنامه تغییر کرده است؛ دوباره پیش‌نمایش بگیرید.")
                job = management.save_job(db, live, actor, data, confirmed["selection"])
                return {"ok": True, "job": job}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/miniapp/publishing/jobs/{job_id}/action")
    async def miniapp_job_action(request: Request, job_id: int):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "publishing")
        action = str(data.get("action") or "")
        if action not in {"pause", "resume", "cancel", "retry_failed"}:
            raise HTTPException(422, "عملیات معتبر نیست.")
        try:
            with session_scope() as db:
                live = db.get(Tenant, tenant.id)
                result = management.job_action(db, live, actor, job_id, action, int(data.get("version")))
                return {"ok": True, "job": result}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/miniapp/links")
    async def miniapp_create_link(request: Request):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "links", "links.create")
        try:
            payload = web.SearchLinkRequest.model_validate({**data, "csrf_token": "miniapp"})
            with session_scope() as db:
                live = db.get(Tenant, tenant.id)
                access.require(db, live, actor, "links.create")
                identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == live.id))
                if payload.mode == "codes":
                    result = management.create_code_link(db, live, actor, payload.codes, payload.title, payload.expires_at, reuse=False, cache_marker=web.mark_link_preparing)
                    row = db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id == live.bot_id, BotSearchLink.short_id == result["short_id"]))
                else:
                    filters = web._search_link_filters(payload, live.bot_id, db)
                    username = (identity.username if identity else "").strip().lstrip("@")
                    if not web._bale_search_link(username, "check"):
                        raise HTTPException(422, "نام کاربری بات در بله برای ساخت لینک ثبت نشده است.")
                    expires_at = payload.expires_at
                    if expires_at and expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=timezone.utc)
                    row = management.create_filter_link(
                        db, live, actor, filters, payload.title, expires_at,
                        cache_marker=web.mark_link_preparing,
                    )
                return {"ok": True, "link": web._search_link_view(db, row, identity.username if identity else "")}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except HTTPException:
            raise
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @app.put("/api/miniapp/links/{short_id}")
    async def miniapp_update_link(request: Request, short_id: str):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "links", "links.manage")
        try:
            payload = web.SearchLinkRequest.model_validate({**data, "csrf_token": "miniapp"})
            if payload.mode != "codes":
                raise HTTPException(422, "ویرایش مجموعهٔ کد فقط در حالت کد آگهی پشتیبانی می‌شود.")
            with session_scope() as db:
                live = db.get(Tenant, tenant.id)
                access.require(db, live, actor, "links.manage")
                filters = web._search_link_filters(payload, live.bot_id, db)
                expires_at = payload.expires_at
                if expires_at and expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                row = management.update_link(
                    db, live, actor, short_id, filters, payload.title, expires_at,
                    payload.version, cache_marker=web.mark_link_preparing,
                )
                identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == live.id))
                return {"ok": True, "link": web._search_link_view(db, row, identity.username if identity else "")}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except TypeError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/miniapp/links/{short_id}/disable")
    async def miniapp_disable_link(request: Request, short_id: str):
        data = await _json(request)
        if not csrf_valid(request, data.get("csrf_token")):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
        _, actor, tenant = session_from_request(request, "links", "links.manage")
        with session_scope() as db:
            live = db.get(Tenant, tenant.id)
            try:
                management.disable_link(db, live, actor, short_id)
            except access.AccessDenied as exc:
                raise HTTPException(403, str(exc)) from None
        return {"ok": True, "active": False}


async def _json(request: Request) -> dict:
    try:
        value = await request.json()
    except (TypeError, ValueError):
        raise HTTPException(422, "بدنهٔ درخواست معتبر نیست.") from None
    if not isinstance(value, dict):
        raise HTTPException(422, "بدنهٔ درخواست معتبر نیست.")
    return value


async def _link_inventory(web, bot_id: str):
    area_data = await run_in_threadpool(area_options_for_bot, bot_id)
    with session_scope() as db:
        groups = db.scalars(select(RegionGroup).order_by(RegionGroup.name)).all()
        rows = db.scalars(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id).order_by(BotSearchLink.created_at.desc()).limit(50)).all()
        identity = db.scalar(select(BaleBotIdentity).join(Tenant, Tenant.id == BaleBotIdentity.tenant_id).where(Tenant.bot_id == bot_id))
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        username = identity.username if identity else ""
        options = web._search_link_options(area_data, groups)
        enabled, max_codes = management.code_link_policy(tenant) if tenant else (False, 5000)
        options.update({"code_links_enabled": enabled, "code_links_max_codes": max_codes})
        return options, [web._search_link_view(db, row, username) for row in rows]


def _short_id(db, bot_id: str) -> str:
    return management._new_short_id(db, bot_id)
    raise HTTPException(503, "ساخت شناسهٔ کوتاه انجام نشد؛ دوباره تلاش کنید.")
