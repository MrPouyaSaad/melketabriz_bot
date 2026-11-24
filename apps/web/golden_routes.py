"""Radar endpoints reuse the panel's authenticated sessions and signed CSRF."""
from __future__ import annotations

import json

from fastapi import Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from core import golden_property as radar
from core.db import session_scope
from core.feature_flags import feature_states
from core.golden_scoring import CHOICES, CLASSES, LABELS, SOURCES, VERIFICATIONS
from core.models import Tenant
from core.security import issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def register_golden_routes(app, web):
    role = web.require_owner_or_superadmin

    async def call(function, *args, **kwargs):
        try:
            return await run_in_threadpool(function, *args, **kwargs)
        except radar.RadarError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except ValidationError as exc:
            messages = [error["msg"].removeprefix("Value error, ") for error in exc.errors()
                        if error["type"] == "value_error"]
            raise HTTPException(422, "؛ ".join(messages[:3]) if messages else
                                "فیلد نامعتبر است؛ تاریخ، منبع، محدوده و نوع داده‌ها را بررسی کنید") from None
        except (ValueError, TypeError):
            raise HTTPException(422, "داده نامعتبر یا شواهد ناکافی است؛ تاریخ، منبع و فیلدهای ارزیابی را بررسی کنید") from None

    async def body(request, bot_id, session):
        with session_scope() as db:
            try:
                radar.tenant_for(db, bot_id, session)
            except radar.RadarError as exc:
                raise HTTPException(exc.status, str(exc)) from None
        size, chunks = 0, []
        async for chunk in request.stream():
            size += len(chunk)
            if size > 100_000:
                raise HTTPException(413, "حجم درخواست بیش از حد مجاز است")
            chunks.append(chunk)
        try:
            data = json.loads(b"".join(chunks))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(422, "JSON نامعتبر است") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "ساختار درخواست نامعتبر است")
        if not web._csrf_ok(str(data.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403, "اعتبار فرم منقضی شده؛ صفحه را تازه کنید")
        return data

    @app.get("/panel/golden-radar")
    async def page(request: Request, bot_id: str = "", session: dict = Depends(role)):
        with session_scope() as db:
            query = select(Tenant).where(Tenant.bot_type == "advisor")
            if session["role"] != "superadmin":
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            else:
                query = query.where(Tenant.environment == web._environment(request))
            bots = [{"bot_id": t.bot_id, "title": t.display_name,
                     "enabled": feature_states(db, t)["golden_property_scoring"]}
                    for t in db.scalars(query.order_by(Tenant.display_name)).all()]
        if bot_id and bot_id not in {b["bot_id"] for b in bots}:
            raise HTTPException(403, "دسترسی به بات مجاز نیست")
        selected = bot_id or next((b["bot_id"] for b in bots if b["enabled"]), "")
        csrf = request.cookies.get(CSRF_COOKIE)
        if not csrf or not verify_csrf(csrf):
            csrf = issue_csrf()
        response = web._user_template(request, session, "رادار فایل‌های طلایی", template="golden_radar.html",
            bots=bots, selected_bot=selected, csrf_token=csrf,
            radar_schema={"choices": CHOICES, "labels": LABELS, "classes": CLASSES, "sources": SOURCES, "verifications": VERIFICATIONS},
            is_superadmin=session["role"] == "superadmin")
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"))
        return response

    @app.get("/api/tenants/{bot_id}/golden-radar")
    async def listing(bot_id: str, page: int = 1, classification: str = "", q: str = "", session: dict = Depends(role)):
        return await call(radar.listing, bot_id, session, page=page, classification=classification, q=q)

    @app.post("/api/tenants/{bot_id}/golden-radar/analyze")
    async def analyze(bot_id: str, request: Request, session: dict = Depends(role)):
        data = await body(request, bot_id, session)
        return await call(radar.analyze, bot_id, session, data.get("codes"))

    @app.get("/api/tenants/{bot_id}/golden-radar/rules")
    async def rules(bot_id: str, session: dict = Depends(role)):
        return await call(radar.get_rules, bot_id, session)

    @app.post("/api/tenants/{bot_id}/golden-radar/rules")
    async def save_rules(bot_id: str, request: Request, session: dict = Depends(role)):
        data = await body(request, bot_id, session)
        return await call(radar.save_rules, bot_id, session, data.get("version"), data.get("rules"), data.get("reason"))

    @app.get("/api/tenants/{bot_id}/golden-radar/{property_id}")
    async def detail(bot_id: str, property_id: str, session: dict = Depends(role)):
        return await call(radar.detail, bot_id, session, property_id)

    @app.post("/api/tenants/{bot_id}/golden-radar/{property_id}")
    async def revise(bot_id: str, property_id: str, request: Request, session: dict = Depends(role)):
        data = await body(request, bot_id, session)
        return await call(radar.revise, bot_id, session, property_id, data.get("version"), action=data.get("action"),
                          assessment=data.get("assessment"), classification=data.get("classification"), reason=data.get("reason", ""))
