"""Central Bale Mini App adapters over the existing tenant management service."""
from __future__ import annotations

import json

from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from core import app_logging, management_access as access, management_service as service, miniapp, platform_admin
from core.db import session_scope


def _response(value):
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


def _authorize(db, actor, bot_id=None):
    # Recheck the live registry for every read, mutation and launch; a previously
    # issued central session must not retain authority after registry revocation.
    if not platform_admin.is_platform_admin(db, actor):
        raise HTTPException(403, "دسترسی مدیریت مرکزی ندارید یا دسترسی لغو شده است.")
    if bot_id is not None:
        target = service.tenant_for(db, bot_id)
        if target.bot_type != "advisor":
            raise access.AccessDenied("بات مشاور ثبت‌شده پیدا نشد.")
        return target
    return None


async def _body(request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 256_000:
            raise HTTPException(413, "درخواست بیش از حد بزرگ است.")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(422, "بدنهٔ درخواست معتبر نیست.") from None
    if not isinstance(data, dict):
        raise HTTPException(422, "بدنهٔ درخواست معتبر نیست.")
    if not miniapp.csrf_valid(request, data.get("csrf_token")):
        raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید.")
    return data


def register_platform_miniapp_routes(app, web):
    """Register APIs; the shared /miniapp/{feature} route renders the page."""

    @app.get("/api/miniapp/central/bots")
    async def bots(request: Request, q: str = Query("", max_length=100),
                   page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=25)):
        _, actor, _ = miniapp.session_from_request(request, "central")
        try:
            with session_scope() as db:
                _authorize(db, actor)
                result = platform_admin.list_tenants(db, actor, search=q, page=page, page_size=page_size)
            return _response(result)
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None

    @app.get("/api/miniapp/central/tenant/{bot_id}")
    async def snapshot(request: Request, bot_id: str):
        _, actor, _ = miniapp.session_from_request(request, "central")
        try:
            with session_scope() as db:
                target = _authorize(db, actor, bot_id)
                selected = {"bot_id": target.bot_id, "display_name": target.display_name,
                            "tenant_id": target.id, "status": target.status}
                access.audit(db, target, actor, "miniapp.central_tenant_viewed", target.bot_id)
            result = service.snapshot(bot_id, actor)
            result["tenant"] = selected
            return _response(result)
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None

    @app.post("/api/miniapp/central/tenant/{bot_id}/action")
    async def action(request: Request, bot_id: str):
        data = await _body(request)
        _, actor, _ = miniapp.session_from_request(request, "central")
        try:
            with session_scope() as db:
                _authorize(db, actor, bot_id)
            # Actor and target come exclusively from verified session / route.
            result = await service.execute(bot_id, actor, str(data.get("operation", "")), data)
            return _response(result)
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError, KeyError):
            raise HTTPException(422, "اطلاعات یا نسخهٔ عملیات معتبر نیست؛ دوباره دریافت کنید.") from None
        except IntegrityError:
            raise HTTPException(409, "این اتصال قبلاً ثبت شده است؛ دوباره دریافت کنید.") from None

    @app.get("/api/miniapp/central/tenant/{bot_id}/logs")
    async def logs(request: Request, bot_id: str, q: str = Query("", max_length=100),
                   page: int = Query(1, ge=1, le=10000), page_size: int = Query(20, ge=1, le=50)):
        _, actor, _ = miniapp.session_from_request(request, "central")
        try:
            with session_scope() as db:
                target = _authorize(db, actor, bot_id)
                rows, total = app_logging.list_logs(db, bot_id=target.bot_id, query=q,
                                                   page=page, page_size=page_size)
                access.audit(db, target, actor, "miniapp.central_logs_viewed", str(page))
                result = {"items": [app_logging.log_view(row) for row in rows],
                          "bot_id": target.bot_id, "page": page, "page_size": page_size,
                          "pages": max(1, (total + page_size - 1) // page_size), "total": total}
            return _response(result)
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None

    @app.post("/api/miniapp/central/tenant/{bot_id}/launch")
    async def launch(request: Request, bot_id: str):
        data = await _body(request)
        identity, actor, _ = miniapp.session_from_request(request, "central")
        feature = str(data.get("feature", ""))
        if feature not in {"links", "publishing"}:
            raise HTTPException(422, "بخش درخواستی معتبر نیست.")
        try:
            with session_scope() as db:
                target = _authorize(db, actor, bot_id)
                url = miniapp.issue_launch(db, target, actor, feature, source_bot_id=identity.source_bot_id or identity.bot_id)
            return _response({"url": url, "feature": feature, "bot_id": bot_id})
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError):
            raise HTTPException(422, "این مینی‌اپ برای بات انتخاب‌شده قابل راه‌اندازی نیست.") from None
