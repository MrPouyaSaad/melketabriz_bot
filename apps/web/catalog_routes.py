"""Catalog routes registered with the existing authentication/CSRF helpers."""
from __future__ import annotations

import json

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from core import property_catalog as catalog
from core.catalog_config import CatalogOptions
from core.db import session_scope
from core.models import BotSearchLink, PropertyCatalog, Tenant
from core.security import issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def register_catalog_routes(app, web):
    role = web.require_owner_or_superadmin

    def authorize(bot_id, session):
        with session_scope() as db:
            web._tenant_for(db, bot_id, session)
        try:
            return catalog.tenant_for(bot_id)
        except catalog.CatalogError as exc:
            raise HTTPException(403, str(exc)) from None

    async def body(request):
        if int(request.headers.get("content-length") or 0) > 100_000:
            raise HTTPException(413, "درخواست بیش از حد بزرگ است")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 100_000:
                raise HTTPException(413, "درخواست بیش از حد بزرگ است")
            chunks.append(chunk)
        raw = b"".join(chunks)
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            raise HTTPException(422, "داده نامعتبر است") from None
        if not isinstance(value, dict) or not web._csrf_ok(str(value.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403, "اعتبار فرم منقضی شده؛ صفحه را تازه کنید")
        return value

    def failure(exc):
        return JSONResponse({"detail": str(exc) if isinstance(exc, catalog.CatalogError) else
                             "تنظیمات نامعتبر است؛ محدوده فیلدها را بررسی کنید"}, status_code=422)

    @app.get("/panel/catalogs")
    async def catalog_page(request: Request, bot_id: str = "", q: str = "", environment: str = "",
                           page: int = 1, page_size: int = 20, session: dict = Depends(role)):
        page, page_size = max(page, 1), min(max(page_size, 5), 100)
        is_superadmin = session["role"] == "superadmin"
        selected_environment = web._environment(request) if is_superadmin else ""
        with session_scope() as db:
            if is_superadmin:
                # Match the main management page's built-in inventory behavior.
                web._ensure_builtin_bots(db)
                db.flush()
            query, fixture_ids = web._bot_inventory_query(db, "advisor", selected_environment, q)
            if not is_superadmin:
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            tenants = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
            identities = {row.tenant_id: row for row in db.scalars(select(web.BaleBotIdentity).where(
                web.BaleBotIdentity.tenant_id.in_([tenant.id for tenant in tenants]))).all()}
            bots = []
            for tenant in tenants:
                view = web._bot_view(tenant, identities.get(tenant.id))
                view["pdf_enabled"] = web.feature_states(db, tenant).get("property_pdf", False)
                bots.append(view)
        if bot_id and bot_id not in {item["bot_id"] for item in bots}:
            raise HTTPException(403, "دسترسی به بات مجاز نیست")
        selected_view = next((item for item in bots if item["bot_id"] == bot_id), None)
        selected_view = selected_view or next((item for item in bots if item["pdf_enabled"]), None)
        selected = selected_view["bot_id"] if selected_view and selected_view["pdf_enabled"] else ""
        pages = max((total + page_size - 1) // page_size, 1)
        params = {"q": q, "environment": selected_environment}
        csrf = request.cookies.get(CSRF_COOKIE)
        if not csrf or not verify_csrf(csrf):
            csrf = issue_csrf()
        response = web._user_template(request, session, "کاتالوگ‌ساز آگهی‌ها",
                                     template="property_catalog.html", bots=bots, selected_bot=selected, selected=selected,
                                     selected_requested=bot_id, selected_view=selected_view,
                                     filters={**params, "page": page, "page_size": page_size}, total=total,
                                     pagination={"page": page, "pages": pages,
                                                 "prev": web._page_url("/panel/catalogs", page - 1, page_size, **params) if page > 1 else "",
                                                 "next": web._page_url("/panel/catalogs", page + 1, page_size, **params) if page < pages else ""},
                                     is_superadmin=is_superadmin, hidden_fixtures=len(fixture_ids), csrf_token=csrf)
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"))
        return response

    @app.get("/api/tenants/{bot_id}/catalogs/settings")
    async def settings(bot_id: str, session: dict = Depends(role)):
        authorize(bot_id, session)
        return await run_in_threadpool(catalog.get_settings, bot_id)

    @app.post("/api/tenants/{bot_id}/catalogs/settings")
    async def update_settings(bot_id: str, request: Request, session: dict = Depends(role)):
        authorize(bot_id, session)
        data = await body(request)
        try:
            options = CatalogOptions.model_validate(data.get("settings"))
            return await run_in_threadpool(catalog.save_settings, bot_id, options, int(session["owner_id"]))
        except (ValueError, ValidationError) as exc:
            return failure(exc)

    @app.post("/api/tenants/{bot_id}/catalogs/logo")
    async def upload_logo(bot_id: str, request: Request, session: dict = Depends(role)):
        authorize(bot_id, session)
        if not request.headers.get("content-length"):
            raise HTTPException(411, "اندازه فایل باید مشخص باشد")
        if int(request.headers.get("content-length") or 0) > 5_300_000:
            raise HTTPException(413, "حجم لوگو بیش از حد مجاز است")
        async with request.form(max_files=1, max_fields=2, max_part_size=5_242_880) as form:
            if not web._csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
                raise HTTPException(403, "اعتبار فرم نامعتبر است")
            upload = form.get("logo")
            content = await upload.read(5_242_881) if upload and hasattr(upload, "read") else None
            try:
                await run_in_threadpool(catalog.save_logo, bot_id, content, int(session["owner_id"]))
            except (ValueError, OSError) as exc:
                return failure(exc)
        return {"ok": True, "has_logo": bool(content)}

    @app.get("/api/tenants/{bot_id}/catalogs/options")
    async def options(bot_id: str, session: dict = Depends(role)):
        authorize(bot_id, session)
        try:
            areas = await run_in_threadpool(web.area_options_for_bot, bot_id)
        except Exception:
            areas = {"areas": [], "error": "دریافت مناطق فعلاً ممکن نیست"}
        with session_scope() as db:
            links = db.scalars(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id,
                                                           BotSearchLink.is_active.is_(True))).all()
        return {"filters": web._search_link_options(areas),
                "links": [{"id": row.short_id, "title": row.title} for row in links],
                "max_properties": catalog.MAX_PROPERTIES, "max_pages": catalog.MAX_PAGES}

    @app.post("/api/tenants/{bot_id}/catalogs/select")
    async def select_properties(bot_id: str, request: Request, session: dict = Depends(role)):
        authorize(bot_id, session)
        data = await body(request)
        actor = f"owner:{session['owner_id']}"
        try:
            codes = data.get("codes")
            if codes is not None and not isinstance(codes, (str, list)):
                raise catalog.CatalogError("فهرست کدها نامعتبر است")
            filters = None
            if codes is None and not data.get("saved_link"):
                if not isinstance(data.get("filters", {}), dict):
                    raise catalog.CatalogError("فیلترهای انتخاب نامعتبر است")
                # Same validated filter definitions as the existing link builder.
                payload = web.SearchLinkRequest.model_validate({**(data.get("filters") or {}),
                    "mode": "filters", "title": "کاتالوگ", "csrf_token": data["csrf_token"]})
                filters = await run_in_threadpool(web._search_link_filters, payload, bot_id)
            result = await run_in_threadpool(catalog.select_properties, bot_id, actor, codes=codes,
                        filters=filters, page=int(data.get("page", 1)),
                        page_size=int(data.get("page_size", 24)), saved_link=data.get("saved_link"))
            if data.get("previous_draft"):
                previous = catalog.get_catalog(bot_id, str(data["previous_draft"]), actor)
                old = json.loads(previous.selection_json)
                combined = {item["code"]: item for item in old["properties"]}
                combined.update({item["code"]: item for item in result["properties"]})
                if len(combined) > catalog.MAX_PROPERTIES:
                    raise catalog.CatalogError("سقف آگهی‌های کاتالوگ پر شده است")
                result["properties"] = list(combined.values())
                for key in ("requested_codes", "missing_codes", "invalid_codes"):
                    result[key] = list(dict.fromkeys([*old.get(key, []), *result.get(key, [])]))
                result["errors"] = [*old.get("errors", []), *result["errors"]]
            # Server retains the reviewed rows. Clients cannot inject property
            # prices, branding, image URLs or other tenants' saved selections.
            draft = await run_in_threadpool(catalog.create_draft, bot_id, actor, result)
            return {"draft_id": draft, "selection": result}
        except (ValueError, ValidationError) as exc:
            return failure(exc)

    @app.post("/api/tenants/{bot_id}/catalogs/generate")
    async def generate(bot_id: str, request: Request, session: dict = Depends(role)):
        authorize(bot_id, session)
        data = await body(request)
        try:
            options = CatalogOptions.model_validate(data["settings"]) if "settings" in data else None
            row = await run_in_threadpool(catalog.generate, bot_id, str(data.get("draft_id", "")),
                      data.get("codes") or [], f"owner:{session['owner_id']}", options=options,
                      acknowledge_missing=data.get("acknowledge_missing") is True)
            return {"id": row.id, "pages": row.page_count,
                    "preview": f"/api/tenants/{bot_id}/catalogs/{row.id}/pdf",
                    "download": f"/api/tenants/{bot_id}/catalogs/{row.id}/pdf?download=true"}
        except (ValueError, ValidationError) as exc:
            return failure(exc)

    @app.get("/api/tenants/{bot_id}/catalogs/{catalog_id}/pdf")
    async def pdf(bot_id: str, catalog_id: str, download: bool = False, session: dict = Depends(role)):
        authorize(bot_id, session)
        try:
            row = catalog.get_catalog(bot_id, catalog_id)
            path = catalog.file_path(row.id)
            if row.status != "ready" or not path.is_file():
                raise catalog.CatalogError("فایل آماده نیست")
        except catalog.CatalogError as exc:
            raise HTTPException(404, str(exc)) from None
        response = FileResponse(path, media_type="application/pdf", filename="advisor24-catalog.pdf",
                                content_disposition_type="attachment" if download else "inline")
        # Render via authenticated same-origin PDF viewer. Main app's DENY
        # header is intentionally overridden only on this protected endpoint.
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response
