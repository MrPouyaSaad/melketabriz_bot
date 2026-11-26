"""Public assistant share cards, referral telemetry and authorized dashboard."""
from __future__ import annotations

import json
from starlette.concurrency import run_in_threadpool

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from core.db import session_scope
from core.models import Tenant
from core.feature_flags import set_feature
from core.share import (
    record_share_event,
    share_logo_bytes_for_bot,
    share_payload_for_bot,
    share_payload_for_username,
    share_stats,
)
from core.security import issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def _visitor_hint(request: Request) -> str:
    # Only used as input to a keyed digest in core.share; it is never persisted.
    host = request.client.host if request.client else "unknown"
    return f"{host}|{request.headers.get('user-agent', '')[:180]}"


def _event_source(request: Request) -> str:
    value = request.headers.get("x-share-source", "web").strip().lower()
    return value if value in {"web", "bale", "browser", "telegram", "whatsapp", "other"} else "web"


def register_share_routes(app, web):
    role = web.require_owner_or_superadmin

    @app.get("/share/{username}/image", include_in_schema=False)
    async def public_share_image(username: str, variant: str = "logo", ref: str = ""):
        payload = share_payload_for_username(username, ref)
        if not payload:
            raise HTTPException(status_code=404, detail="share image not found")
        logo = share_logo_bytes_for_bot(str(payload["bot_id"]))
        if not logo:
            raise HTTPException(status_code=404, detail="assistant image is not configured")
        # Every variant serves the original approved tenant image. The route
        # never generates a card, QR code, overlay, or replacement image.
        content = logo
        media_type = "image/png"
        return Response(content=content, media_type=media_type,
                        headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"})

    @app.get("/share/{username}", response_class=HTMLResponse, include_in_schema=False)
    async def public_share_page(request: Request, username: str, ref: str = ""):
        payload = share_payload_for_username(username, ref)
        if not payload:
            raise HTTPException(status_code=404, detail="share page not found")
        record_share_event(bot_id=str(payload["bot_id"]), event_type="view",
                           referral_code=str(payload.get("referral_code") or ""),
                           source=_event_source(request), visitor_hint=_visitor_hint(request))
        return web.TEMPLATES.TemplateResponse(
            request=request,
            name="share.html",
            context={"payload": payload},
        )

    @app.post("/api/share/{username}/event", include_in_schema=False)
    async def public_share_event(request: Request, username: str):
        raw = await request.body()
        if len(raw) > 512:
            raise HTTPException(status_code=413, detail="event too large")
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="invalid event")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="invalid event")
        action = str(body.get("event") or "").strip().lower()
        if action not in {"copy", "share", "share_sheet_request", "open"}:
            raise HTTPException(status_code=422, detail="unsupported event")
        payload = share_payload_for_username(username, str(body.get("ref") or ""))
        if not payload:
            raise HTTPException(status_code=404, detail="share page not found")
        source = str(body.get("source") or _event_source(request)).strip().lower()
        if source not in {"web", "bale", "browser", "telegram", "whatsapp", "other"}:
            source = "web"
        record_share_event(bot_id=str(payload["bot_id"]), event_type=action,
                           referral_code=str(payload.get("referral_code") or ""),
                           source=source, visitor_hint=_visitor_hint(request))
        return {"ok": True}

    @app.get("/panel/share", response_class=HTMLResponse)
    async def share_settings_page(request: Request, bot_id: str = "", session: dict = Depends(role)):
        csrf = request.cookies.get(CSRF_COOKIE)
        csrf = csrf if csrf and verify_csrf(csrf) else issue_csrf()
        with session_scope() as db:
            query = select(Tenant).where(Tenant.status != "archived", Tenant.bot_type == "advisor")
            if session.get("role") != "superadmin":
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            tenants = db.scalars(query.order_by(Tenant.display_name)).all()
            bots = [{"bot_id": row.bot_id, "name": row.display_name} for row in tenants]
            selected = bot_id if bot_id in {row["bot_id"] for row in bots} else (bots[0]["bot_id"] if bots else "")
            payload = share_payload_for_bot(selected, include_disabled=True) if selected else None
            stats = share_stats(db, selected) if selected else {key: 0 for key in ("view", "copy", "share", "share_sheet_request", "open", "bot_start", "share_request", "share_photo_sent", "share_text_sent", "referrals")}
        response = web._user_template(
            request, session, "اشتراک‌گذاری دستیار", template="share_settings.html",
            bots=bots, selected_bot_id=selected, payload=payload, stats=stats,
            saved=request.query_params.get("saved") == "1",
            logo_saved=request.query_params.get("logo_saved") == "1", csrf_token=csrf,
        )
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax",
                            secure=APP_BASE_URL.startswith("https://"), max_age=web.SESSION_TTL_SECONDS)
        return response

    @app.get("/api/panel/bots/{bot_id}/share-stats")
    async def share_stats_api(bot_id: str, session: dict = Depends(role)):
        with session_scope() as db:
            web._tenant_for(db, bot_id, session)
            return {"bot_id": bot_id, "stats": share_stats(db, bot_id)}

    @app.post("/api/panel/bots/{bot_id}/share-settings")
    async def save_share_settings(bot_id: str, request: Request, session: dict = Depends(role)):
        form = await request.form()
        if not web._csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(status_code=403, detail="invalid csrf token")
        description = " ".join(str(form.get("share_description", "")).split())[:500].strip()
        tagline = " ".join(str(form.get("share_tagline", "")).split())[:120].strip()
        if not description:
            raise HTTPException(status_code=422, detail="share description is required")
        enabled = str(form.get("share_enabled", "0")).lower() in {"1", "true", "on", "yes"}
        with session_scope() as db:
            tenant = web._tenant_for(db, bot_id, session)
            if tenant.bot_type != "advisor":
                raise HTTPException(status_code=409, detail="sharing is available for advisor bots only")
            config = web._tenant_config(tenant)
            config["share_description"] = description
            config["share_tagline"] = tagline or "دستیار هوشمند املاک"
            config["share_enabled"] = enabled
            web._save_tenant_config(tenant, config)
            set_feature(db, tenant, "assistant_sharing", enabled, int(session["owner_id"]))
            web._audit(db, session, "bot.share.settings.updated", bot_id, f"enabled={enabled}")
        return RedirectResponse(f"/panel/share?bot_id={bot_id}&saved=1", status_code=303)

    @app.post("/api/panel/bots/{bot_id}/share-logo")
    async def save_share_logo(bot_id: str, request: Request, session: dict = Depends(role)):
        """Reuse the existing validated per-tenant logo store for sharing."""
        content_length = request.headers.get("content-length")
        if not content_length:
            raise HTTPException(status_code=411, detail="اندازه فایل باید مشخص باشد")
        try:
            declared_length = int(content_length)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid file size")
        if declared_length > 5_300_000:
            raise HTTPException(status_code=413, detail="حجم لوگو بیش از حد مجاز است")
        with session_scope() as db:
            web._tenant_for(db, bot_id, session)
        async with request.form(max_files=1, max_fields=3, max_part_size=5_242_880) as form:
            if not web._csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
                raise HTTPException(status_code=403, detail="اعتبار فرم نامعتبر است")
            remove = str(form.get("remove_logo", "")).lower() in {"1", "true", "on", "yes"}
            upload = form.get("logo")
            content = None
            if not remove:
                content = await upload.read(5_242_881) if upload and hasattr(upload, "read") else None
                if not content or len(content) > 5_242_880:
                    raise HTTPException(status_code=422, detail="ابتدا یک لوگوی معتبر انتخاب کنید")
            from core import property_catalog
            try:
                await run_in_threadpool(property_catalog.save_logo, bot_id, content, int(session["owner_id"]))
            except (ValueError, OSError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse(f"/panel/share?bot_id={bot_id}&logo_saved=1", status_code=303)
