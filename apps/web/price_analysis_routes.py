"""Owner-facing price-distribution analysis page and report API.

Management only: the page and every endpoint require an owner or superadmin
session, and the selected bot must be an advisor tenant in that owner's scope.
The report is read-only; it never changes a property file.
"""
from __future__ import annotations

import json

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from core import price_analysis_service as service
from core.area_source import area_options_for_bot
from core.db import session_scope
from core.models import Tenant
from core.price_analysis import load_bands
from core.property_engine.models import PropertyEngineError
from core.property_engine.registry import get_category, supported_category_ids
from core.security import issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE

_FILTER_KEYS = ("trade_type", "property_type", "area_ids", "publication",
                "price_min", "price_max", "date_from", "date_to")


def _filters_from_query(request: Request) -> dict:
    return {key: request.query_params.get(key, "") for key in _FILTER_KEYS}


def _filters_from_body(data: dict) -> dict:
    source = data.get("filters") if isinstance(data.get("filters"), dict) else data
    return {key: source.get(key, "") for key in _FILTER_KEYS if source.get(key) not in (None, "")}


def _run(bot_id: str, filters: dict, force: bool = False) -> dict:
    try:
        return service.report(bot_id, filters, force=force)
    except PropertyEngineError as exc:
        status, message = service.provider_error_message(exc)
        raise HTTPException(status, message) from None
    except service.PriceAnalysisError as exc:
        raise HTTPException(exc.status, str(exc)) from None


def register_price_analysis_routes(app, web):
    role = web.require_owner_or_superadmin

    def ensure_bot(bot_id: str, session: dict) -> None:
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
            if tenant is None or tenant.bot_type != "advisor":
                raise HTTPException(404, "بات مشاور پیدا نشد")
            if session["role"] != "superadmin" and int(tenant.owner_id or 0) != int(session["owner_id"]):
                raise HTTPException(403, "دسترسی به این بات مجاز نیست")

    async def read_body(request: Request) -> dict:
        size = 0
        chunks: list[bytes] = []
        async for chunk in request.stream():
            size += len(chunk)
            if size > 50_000:
                raise HTTPException(413, "حجم درخواست بیش از حد مجاز است")
            chunks.append(chunk)
        try:
            data = json.loads(b"".join(chunks) or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(422, "بدنه درخواست معتبر نیست") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "بدنه درخواست معتبر نیست")
        if not web._csrf_ok(str(data.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403, "اعتبار فرم منقضی شده؛ صفحه را تازه کنید")
        return data

    @app.get("/panel/price-analysis")
    async def price_analysis_page(request: Request, bot_id: str = "",
                                  session: dict = Depends(role)):
        with session_scope() as db:
            query = select(Tenant).where(Tenant.bot_type == "advisor")
            if session["role"] != "superadmin":
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            else:
                query = query.where(Tenant.environment == web._environment(request))
            bots = [{"bot_id": tenant.bot_id, "title": tenant.display_name}
                    for tenant in db.scalars(query.order_by(Tenant.display_name)).all()]
        if bot_id and bot_id not in {bot["bot_id"] for bot in bots}:
            raise HTTPException(403, "دسترسی به این بات مجاز نیست")
        selected = bot_id or (bots[0]["bot_id"] if bots else "")
        bands, band_meta = load_bands()
        categories = [
            {"id": cid, "label": (get_category(cid).label_fa if get_category(cid) else cid)}
            for cid in supported_category_ids()
        ]
        csrf = request.cookies.get(CSRF_COOKIE)
        if not csrf or not verify_csrf(csrf):
            csrf = issue_csrf()
        response = web._user_template(
            request, session, "تحلیل قیمت فایل‌ها", template="price_analysis.html",
            bots=bots, selected_bot=selected, csrf_token=csrf,
            bands=[band.to_dict() for band in bands], band_meta=band_meta,
            categories=categories)
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax",
                            secure=APP_BASE_URL.startswith("https://"))
        return response

    @app.get("/api/tenants/{bot_id}/price-analysis/options")
    async def price_analysis_options(bot_id: str, session: dict = Depends(role)):
        ensure_bot(bot_id, session)
        areas = await run_in_threadpool(area_options_for_bot, bot_id)
        bands, band_meta = load_bands()
        return {
            "areas": [{"id": item["id"], "name": item["name"]} for item in areas.get("areas", [])],
            "area_error": areas.get("error"),
            "area_stale": bool(areas.get("stale")),
            "area_last_valid_at": areas.get("last_valid_at"),
            "bands": [band.to_dict() for band in bands],
            "bands_config": band_meta,
        }

    @app.get("/api/tenants/{bot_id}/price-analysis")
    async def price_analysis_report(bot_id: str, request: Request,
                                    session: dict = Depends(role)):
        ensure_bot(bot_id, session)
        force = request.query_params.get("force") in {"1", "true", "yes"}
        return await run_in_threadpool(_run, bot_id, _filters_from_query(request), force)

    @app.post("/api/tenants/{bot_id}/price-analysis/refresh")
    async def price_analysis_refresh(bot_id: str, request: Request,
                                     session: dict = Depends(role)):
        ensure_bot(bot_id, session)
        data = await read_body(request)
        return await run_in_threadpool(_run, bot_id, _filters_from_body(data), True)
