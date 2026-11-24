"""Owner-facing scheduled public publishing routes."""
from __future__ import annotations

import json
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool

from core import publishing, management
from core import destinations, management_access as access
from core.area_source import area_options_for_bot
from core.db import session_scope
from core.models import PublishingDelivery, PublishingDestination, PublishingJob, Tenant, utcnow
from core.security import decrypt_token, issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def register_publishing_routes(app, web):
    role = web.require_owner_or_superadmin

    def authorize(bot_id: str, session: dict, *, require_enabled: bool = True,
                  permission: str = "publishing.view"):
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
            if tenant is None:
                raise HTTPException(404, "bot not found")
            try:
                access.require(db, tenant, access.panel_actor(session), permission)
            except access.AccessDenied as exc:
                raise HTTPException(403, str(exc)) from None
            reason = publishing.access_reason(db, tenant)
            if require_enabled and reason:
                raise HTTPException(403, reason)
            return tenant.id, tenant.bot_id

    async def body(request: Request) -> dict:
        if int(request.headers.get("content-length") or 0) > 150_000:
            raise HTTPException(413, "درخواست بزرگ‌تر از حد مجاز است")
        try:
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 150_000:
                    raise HTTPException(413, "درخواست بزرگ‌تر از حد مجاز است")
            value = json.loads(raw)
        except (TypeError, ValueError):
            raise HTTPException(422, "بدنهٔ درخواست معتبر نیست") from None
        if not isinstance(value, dict):
            raise HTTPException(422, "بدنهٔ درخواست معتبر نیست")
        if not web._csrf_ok(str(value.get("csrf_token") or ""), request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403, "اعتبار فرم منقضی شده است؛ صفحه را تازه کنید")
        return value

    def jobs_for(db, tenant_id: int, status: str | None = None):
        query = select(PublishingJob).where(PublishingJob.tenant_id == tenant_id).order_by(PublishingJob.next_run_at, PublishingJob.id.desc())
        if status in publishing.JOB_STATUSES:
            query = query.where(PublishingJob.status == status)
        return [publishing.job_view(db, row) for row in db.scalars(query).all()]

    @app.get("/panel/publishing")
    async def publishing_page(request: Request, session: dict = Depends(role)):
        is_superadmin = session["role"] == "superadmin"
        actor = access.panel_actor(session)
        with session_scope() as db:
            query = select(Tenant).where(Tenant.bot_type == "advisor").order_by(Tenant.display_name)
            tenants = db.scalars(query).all()
            bots = []
            for tenant in tenants:
                if not access.permissions(db, tenant, actor) & {"publishing.view", "publishing.create", "destinations.view", "destinations.create"}:
                    continue
                view = web._bot_view(tenant)
                view["publishing_enabled"] = bool(web.feature_states(db, tenant).get("scheduled_channel_publishing"))
                view["access_reason"] = publishing.access_reason(db, tenant)
                view["permissions"] = sorted(access.permissions(db, tenant, actor))
                bots.append(view)
        csrf = request.cookies.get(CSRF_COOKIE)
        if not csrf or not verify_csrf(csrf):
            csrf = issue_csrf()
        response = web._user_template(request, session, "انتشار زمان‌بندی‌شده", template="publishing.html",
                                      bots=bots, selected_bot=(bots[0]["bot_id"] if bots else ""),
                                      is_superadmin=is_superadmin, csrf_token=csrf,
                                      capabilities={bot["bot_id"]: {"permissions": bot["permissions"],
                                          "enabled": not bot["access_reason"], "access_reason": bot["access_reason"]} for bot in bots})
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"))
        return response

    @app.get("/api/publishing/{bot_id}/destinations")
    async def list_destinations(bot_id: str, session: dict = Depends(role)):
        tenant_id, _ = authorize(bot_id, session, require_enabled=False, permission="destinations.view")
        with session_scope() as db:
            tenant = db.get(Tenant, tenant_id)
            reason = publishing.access_reason(db, tenant)
            rows = db.scalars(select(PublishingDestination).where(PublishingDestination.tenant_id == tenant_id).order_by(PublishingDestination.id.desc())).all()
            return {"enabled": not reason, "access_reason": reason or "", "destinations": [destinations.view(db, row) for row in rows]}

    @app.post("/api/publishing/{bot_id}/destinations")
    async def verify_and_save_destination(bot_id: str, request: Request, session: dict = Depends(role)):
        authorize(bot_id, session, require_enabled=False, permission="destinations.create")
        data = await body(request)
        try:
            return await destinations.resolve(bot_id, access.panel_actor(session), data.get("identifier", ""))
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/publishing/{bot_id}/select")
    async def select_properties(bot_id: str, request: Request, session: dict = Depends(role)):
        tenant_id, _ = authorize(bot_id, session, permission="publishing.create")
        data = await body(request)
        try:
            selection = await run_in_threadpool(publishing.select_for_publishing, bot_id, data.get("selection") or {})
            intro, conclusion = publishing.validate_copy(data.get("intro_text", ""), data.get("conclusion_text", ""))
            with session_scope() as db:
                tenant = db.get(Tenant, tenant_id)
                access.require(db, tenant, access.panel_actor(session), "publishing.create")
                confirmation = access.challenge(db, tenant, "publishing_selection", access.panel_actor(session).key,
                                                {"selection": selection, "intro_text": intro, "conclusion_text": conclusion})
            return {"selection": selection, "sequence": publishing.preview_sequence(selection, intro, conclusion),
                    "confirmation": confirmation}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/publishing/{bot_id}/filter-options")
    async def publishing_filter_options(bot_id: str, session: dict = Depends(role)):
        authorize(bot_id, session, require_enabled=False, permission="publishing.create")
        areas = await run_in_threadpool(area_options_for_bot, bot_id)
        return web._search_link_options(areas)

    @app.get("/api/publishing/{bot_id}/jobs")
    async def list_jobs(bot_id: str, session: dict = Depends(role)):
        tenant_id, _ = authorize(bot_id, session, require_enabled=False)
        with session_scope() as db:
            return {"jobs": jobs_for(db, tenant_id)}

    def _validate_destinations(db, tenant_id: int, ids: list[int], tenant: Tenant):
        if not 1 <= len(ids) <= publishing.MAX_DESTINATIONS:
            raise publishing.PublishingError("حداقل یک و حداکثر ۲۰ مقصد انتخاب کنید")
        rows = db.scalars(select(PublishingDestination).where(PublishingDestination.tenant_id == tenant_id, PublishingDestination.id.in_(ids))).all()
        if len(rows) != len(set(ids)):
            raise publishing.PublishingError("یکی از مقصدهای انتخاب‌شده متعلق به این بات نیست")
        for row in rows:
            reason = publishing.destination_access_reason(db, row, tenant)
            if reason:
                raise publishing.PublishingError(reason)

    @app.post("/api/publishing/{bot_id}/jobs")
    async def create_job(bot_id: str, request: Request, session: dict = Depends(role)):
        tenant_id, _ = authorize(bot_id, session, permission="publishing.create")
        data = await body(request)
        try:
            with session_scope() as db:
                tenant = db.get(Tenant, tenant_id)
                access.require(db, tenant, access.panel_actor(session), "publishing.create")
                confirmed = access.consume(db, tenant, "publishing_selection", access.panel_actor(session).key,
                                           str(data.get("selection_confirmation") or ""))
                intro, conclusion = publishing.validate_copy(data.get("intro_text", ""), data.get("conclusion_text", ""))
                if (intro, conclusion) != (confirmed["intro_text"], confirmed["conclusion_text"]):
                    raise HTTPException(409, "متن برنامه پس از پیش‌نمایش تغییر کرده است؛ دوباره پیش‌نمایش بگیرید")
                selection = confirmed["selection"]
                job = management.save_job(db, tenant, access.panel_actor(session), data, selection)
                return {"ok": True, "job": job}
        except access.AccessDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/publishing/jobs/{job_id}")
    async def get_job(job_id: int, session: dict = Depends(role)):
        with session_scope() as db:
            job = db.get(PublishingJob, job_id)
            if not job:
                raise HTTPException(404, "job پیدا نشد")
            tenant = db.get(Tenant, job.tenant_id)
            try:
                access.require(db, tenant, access.panel_actor(session), "publishing.view")
            except access.AccessDenied as exc:
                raise HTTPException(403, str(exc)) from None
            return publishing.job_sequence(job_id)

    @app.post("/api/publishing/jobs/{job_id}/action")
    async def job_action(job_id: int, request: Request, session: dict = Depends(role)):
        data = await body(request)
        action = str(data.get("action") or "")
        if action not in {"pause", "resume", "cancel", "edit", "retry_failed"}:
            raise HTTPException(422, "عملیات معتبر نیست")
        selection = None
        if action == "edit":
            with session_scope() as lookup_db:
                lookup_job = lookup_db.get(PublishingJob, job_id)
                if not lookup_job:
                    raise HTTPException(404, "job پیدا نشد")
                lookup_tenant = lookup_db.get(Tenant, lookup_job.tenant_id)
                try:
                    access.require(lookup_db, lookup_tenant, access.panel_actor(session), "publishing.edit")
                except access.AccessDenied as exc:
                    raise HTTPException(403, str(exc)) from None
                requested_bot = str(data.get("bot_id") or lookup_tenant.bot_id)
                if requested_bot != lookup_tenant.bot_id:
                    raise HTTPException(403, "بات job تغییر نمی‌کند")
            try:
                selection = await run_in_threadpool(publishing.select_for_publishing,
                    lookup_tenant.bot_id, data.get("selection") or {})
            except (ValueError, TypeError) as exc:
                raise HTTPException(422, str(exc)) from None
        with session_scope() as db:
            job = db.get(PublishingJob, job_id)
            if not job:
                raise HTTPException(404, "job پیدا نشد")
            tenant = db.get(Tenant, job.tenant_id)
            try:
                access.require(db, tenant, access.panel_actor(session),
                               "publishing.cancel" if action == "cancel" else "publishing.edit")
            except access.AccessDenied as exc:
                raise HTTPException(403, str(exc)) from None
            if action in {"resume", "edit"}:
                reason = publishing.access_reason(db, tenant, job=job)
                if reason:
                    raise HTTPException(403, reason)
            try:
                expected = int(data.get("version"))
            except (TypeError, ValueError):
                raise HTTPException(409, "نسخه job مشخص نیست؛ صفحه را تازه کنید") from None
            if expected != job.version:
                raise HTTPException(409, "این job در پنجرهٔ دیگری تغییر کرده است؛ صفحه را تازه کنید")
            if action == "pause":
                if job.status not in {"scheduled", "running"}:
                    raise HTTPException(409, "این job قابل توقف نیست")
                job.status, job.version = "paused", job.version + 1
            elif action == "cancel":
                if job.status in {"completed", "cancelled"}:
                    raise HTTPException(409, "این job قبلاً نهایی شده است")
                job.status, job.version = "cancelled", job.version + 1
                db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id == job.id, PublishingDelivery.status.in_(["pending", "failed", "partial"])).values(status="cancelled", updated_at=utcnow()))
            elif action == "resume":
                if job.status not in {"draft", "paused", "partial_failure"}:
                    raise HTTPException(409, "این job قابل ادامه نیست")
                resume_at = job.scheduled_at_utc or utcnow() + timedelta(seconds=1)
                if job.schedule_type != "one_time":
                    resume_at = publishing._next_recurring_at(job.schedule_type, job.local_time,
                        [int(item) for item in publishing._load_json(job.weekdays_json, [])], after=utcnow())
                if resume_at <= utcnow():
                    resume_at = utcnow() + timedelta(seconds=1)
                job.status, job.next_run_at = "scheduled", resume_at
                job.last_error, job.version = None, job.version + 1
                db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id == job.id, PublishingDelivery.status == "failed").values(status="pending", next_attempt_at=utcnow(), updated_at=utcnow()))
            elif action == "retry_failed":
                if job.status not in {"partial_failure", "paused"}:
                    raise HTTPException(409, "ÙÙ‚Ø· Ø¨Ø±Ù†Ø§Ù…Ù‡Ù” Ø¯Ø§Ø±Ø§ÛŒ Ø®Ø·Ø§Ù‡Ø§ÛŒ Ù‚Ø§Ø¨Ù„ Ø§Ø¹Ø§Ø¯Ù‡ Ø§Ø¬Ø±Ø§ Ù…Ø¬Ø§Ø² Ø§Ø³Øª")
                if db.scalar(select(PublishingDelivery.id).where(PublishingDelivery.job_id == job.id, PublishingDelivery.uncertain.is_(True)).limit(1)):
                    raise HTTPException(409, "برنامه نتیجهٔ تحویل نامشخص دارد؛ از گزارش استفاده کنید و ارسال خودکار را تکرار نکنید")
                failed = db.scalars(select(PublishingDelivery).where(
                    PublishingDelivery.job_id == job.id,
                    PublishingDelivery.uncertain.is_(False),
                    PublishingDelivery.error_type.in_(["provider_rejected", "provider_rejected_or_local_error", "companion_text_rejected"]),
                    ((PublishingDelivery.status == "failed") | ((PublishingDelivery.status == "partial") &
                     (PublishingDelivery.media_delivery_status == "sent") & (PublishingDelivery.text_delivery_status == "pending"))))).all()
                if not failed:
                    raise HTTPException(409, "Ø®Ø·Ø§ÛŒ Ù‚Ø§Ø·Ø¹ Ùˆ Ø§ÛŒÙ…Ù†ÛŒ Ø¨Ø±Ø§ÛŒ ØªÚ©Ø±Ø§Ø± Ù†ÛŒØ³Øª؛ Ù†ØªÛŒØ¬Ù‡ Ù†Ø§Ù…Ø´Ø®Øµ Ø±Ø§ ØªÚ©Ø±Ø§Ø± Ù†Ú©Ù†ÛŒØ¯")
                for item in failed:
                    item.status, item.attempts, item.next_attempt_at = ("partial" if item.media_delivery_status == "sent" else "pending"), 0, utcnow()
                    item.error = item.error_type = None
                job.status, job.next_run_at, job.last_error = "scheduled", utcnow(), None
            else:
                if job.status in {"running", "completed", "cancelled"}:
                    raise HTTPException(409, "این job در وضعیت فعلی قابل ویرایش نیست")
                if str(data.get("bot_id") or tenant.bot_id) != tenant.bot_id:
                    raise HTTPException(403, "بات job تغییر نمی‌کند")
                if db.scalar(select(PublishingDelivery.id).where(PublishingDelivery.job_id == job.id, PublishingDelivery.media_delivery_status == "sent").limit(1)):
                    raise HTTPException(409, "Campaign editing is disabled after an album was delivered; create a new campaign to avoid duplicates.")
                ids = [int(value) for value in data.get("destination_ids") or []]
                _validate_destinations(db, tenant.id, ids, tenant)
                next_run = publishing.calculate_next_run(data)
                if next_run <= utcnow():
                    raise publishing.PublishingError("زمان اجرا باید در آینده باشد")
                intro, conclusion = publishing.validate_copy(data.get("intro_text", ""), data.get("conclusion_text", ""))
                db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id == job.id, PublishingDelivery.status.in_(["pending", "failed"])).values(status="cancelled", updated_at=utcnow()))
                job.schedule_type, job.local_time = str(data.get("schedule_type") or "one_time"), str(data.get("local_time") or "00:00")
                interval_value = data.get("interval_seconds")
                job.interval_seconds = publishing._validated_interval(job.interval_seconds if interval_value is None else interval_value)
                job.delivery_format = 2
                job.weekdays_json, job.scheduled_at_utc, job.next_run_at = json.dumps(sorted({int(day) for day in data.get("weekdays") or []})), next_run if job.schedule_type == "one_time" else None, next_run
                job.intro_text, job.conclusion_text, job.selection_json = intro, conclusion, json.dumps(selection, ensure_ascii=False, separators=(",", ":"))
                job.destination_ids_json, job.status, job.run_count = json.dumps(ids), "scheduled", 0
                job.last_run_status, job.last_error, job.version = None, None, job.version + 1
                publishing._add_run_deliveries(db, job, run_key=f"run-{__import__('uuid').uuid4().hex}")
            return {"ok": True, "job": publishing.job_view(db, job)}

