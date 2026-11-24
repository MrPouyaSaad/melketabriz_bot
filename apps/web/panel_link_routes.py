"""Owner-scoped UI adapters over the existing link/cache implementation."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from pydantic import ValidationError
from core.db import session_scope
from core.models import Tenant
from core.security import issue_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def register_panel_link_routes(app, web):
    role = web.require_owner_or_superadmin

    async def body(request, typed=False):
        try:
            value = await request.json()
            if not isinstance(value, dict):
                raise ValueError()
            return web.SearchLinkRequest.model_validate(value) if typed else value
        except (ValueError, ValidationError):
            raise HTTPException(422, "داده‌های فرم معتبر نیست؛ عنوان، کدها و فیلترها را بررسی کنید") from None

    def authorize(bot_id, actor):
        with session_scope() as db:
            tenant = web._tenant_for(db, bot_id, actor)
            if tenant.bot_type != "advisor":
                raise HTTPException(422, "لینک‌ساز فقط برای بات مشاور است")

    @app.get("/panel/link-builder")
    async def page(request: Request, bot_id: str = "", session=Depends(role)):
        with session_scope() as db:
            query = select(Tenant).where(Tenant.bot_type == "advisor")
            if session["role"] != "superadmin":
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            bots = db.scalars(query.order_by(Tenant.display_name, Tenant.bot_id)).all()
            if bot_id:
                authorize(bot_id, session)
            selected = bot_id or (bots[0].bot_id if bots else "")
            options = [{"bot_id": row.bot_id, "display_name": row.display_name} for row in bots]
        csrf = request.cookies.get(CSRF_COOKIE) or issue_csrf()
        response = web._user_template(request, session, "لینک‌ساز بله", template="link_builder.html",
                                      bots=options, selected_bot=selected, csrf_token=csrf)
        response.set_cookie(CSRF_COOKIE, csrf, secure=APP_BASE_URL.startswith("https://"), samesite="lax")
        return response

    @app.get("/api/panel/bots/{bot_id}/search-links")
    async def listing(bot_id: str, mode: str = "codes", session=Depends(role)):
        authorize(bot_id, session)
        return await web.admin_search_links(bot_id, session, mode)

    @app.post("/api/panel/bots/{bot_id}/search-links")
    async def create(bot_id: str, request: Request, session=Depends(role)):
        authorize(bot_id, session)
        payload = await body(request, True)
        return await web.create_admin_search_link(bot_id, payload, request.cookies.get(CSRF_COOKIE), session)

    @app.put("/api/panel/bots/{bot_id}/search-links/{short_id}")
    async def edit(bot_id: str, short_id: str, request: Request, session=Depends(role)):
        authorize(bot_id, session)
        payload = await body(request, True)
        return await web.update_admin_search_link(bot_id, short_id, payload, request.cookies.get(CSRF_COOKIE), session)

    @app.post("/api/panel/bots/{bot_id}/search-links/{short_id}/deactivate")
    async def deactivate(bot_id: str, short_id: str, request: Request, session=Depends(role)):
        authorize(bot_id, session)
        return await web.deactivate_admin_search_link(bot_id, short_id, await body(request), request.cookies.get(CSRF_COOKIE), session)

    @app.post("/api/panel/bots/{bot_id}/search-links/{short_id}/retry")
    async def retry(bot_id: str, short_id: str, request: Request, session=Depends(role)):
        authorize(bot_id, session)
        return await web.retry_admin_search_link(bot_id, short_id, await body(request), request.cookies.get(CSRF_COOKIE), session)
