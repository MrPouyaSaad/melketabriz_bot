"""Management of an advisor's own AI Chat service. No delegation or lead assignment."""
import os
import csv
import io
import json
from typing import Annotated
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from fastapi import Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ai_chat.web import ai_chat_routes
from ai_chat.core.ai_chat_crm import ChatCRM, CRMError
from ai_chat.core.ai_chat_integrations import dedicated_assistants, owns_service
from core.models import Tenant
from ai_chat.core.ai_chat_dashboard import (archive_coverage_start, archive_messages, daily_review,
                                    ensure_review_tables, owner_cases, owner_dashboard)


def register_ai_chat_management(app, platform):
    def crm():
        return ChatCRM(ai_chat_routes.store())

    def verify_public_owner(service):
        with platform.session_scope() as db:
            identity = db.execute(dedicated_assistants().where(Tenant.id == service["assistant_id"])).one_or_none()
            return identity is not None and owns_service(*identity, service)

    app.state.ai_chat_public_owner = verify_public_owner

    @app.get("/panel/ai-chat-dashboard")
    def ai_chat_dashboard(request: Request, session: dict = Depends(platform.current_session)):
        if session.get("role") not in {"owner", "superadmin"}:
            raise HTTPException(403, "owner access required")
        with ai_chat_routes.store().connect() as db:
            ensure_review_tables(db)
            stats = owner_dashboard(db, workspace=ai_chat_routes.CENTRAL_WORKSPACE)
            cases = owner_cases(db, workspace=ai_chat_routes.CENTRAL_WORKSPACE)
            coverage_start = archive_coverage_start(db, ai_chat_routes.CENTRAL_WORKSPACE)
        return platform._user_template(request, session, "داشبورد AI Chat",
                                       template="ai_chat_dashboard.html",
                                       stats=stats, cases=cases, archive_coverage_start=coverage_start)

    @app.get("/panel/ai-chat-dashboard/export")
    def ai_chat_archive_export(request: Request, format: str = Query("jsonl"),
                               conversation_id: str | None = None,
                               session: dict = Depends(platform.current_session)):
        if session.get("role") not in {"owner", "superadmin"} or format not in {"csv", "jsonl"}:
            raise HTTPException(403 if format in {"csv", "jsonl"} else 422, "export not permitted")
        workspace = ai_chat_routes.CENTRAL_WORKSPACE
        actor = f"account:{session['owner_id']}"
        with ai_chat_routes.store().connect() as db:
            ensure_review_tables(db)
            rows = archive_messages(db, workspace=workspace, conversation_id=conversation_id, reveal=False)
            db.execute("INSERT INTO ai_chat_access_audit(workspace,actor,action,conversation_id,created_at) VALUES (?,?,?,?,strftime('%s','now'))",
                       (workspace, actor, "archive_export", conversation_id))
        if format == "jsonl":
            body = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
            return Response(body, media_type="application/x-ndjson", headers={"Content-Disposition": "attachment; filename=ai-chat-archive.jsonl"})
        output = io.StringIO(newline="")
        fields = list(rows[0].keys()) if rows else ["conversation_id", "sequence", "recorded_at", "role", "content", "model_version", "active_prompt_version"]
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        return Response("\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=ai-chat-archive.csv"})

    @app.post("/panel/ai-chat-dashboard/daily-review")
    def ai_chat_daily_review(review_date: Annotated[str, Form()], session: dict = Depends(platform.current_session)):
        if session.get("role") not in {"owner", "superadmin"}:
            raise HTTPException(403, "owner access required")
        with ai_chat_routes.store().connect() as db:
            report = daily_review(db, workspace=ai_chat_routes.CENTRAL_WORKSPACE,
                                  review_date=review_date, actor=f"account:{session['owner_id']}")
        return JSONResponse(report, headers={"Cache-Control": "private, no-store"})

    @app.get("/panel/ai-chat-dashboard/manager")
    def ai_chat_manager_dashboard(request: Request, session: dict = Depends(platform.current_session)):
        # This is deliberately read-only. The account role is checked on the
        # server; owner cookies cannot grant this view to another organization.
        if session.get("role") not in {"customer_relations_manager", "CUSTOMER_RELATIONS_MANAGER"}:
            raise HTTPException(403, "customer-relations manager access required")
        with ai_chat_routes.store().connect() as db:
            stats = owner_dashboard(db, workspace=ai_chat_routes.CENTRAL_WORKSPACE)
            cases = owner_cases(db, workspace=ai_chat_routes.CENTRAL_WORKSPACE)
        return platform._user_template(request, session, "بازبینی محدود AI Chat",
                                       template="ai_chat_dashboard.html",
                                       stats=stats, cases=cases)

    def assistant_access(bot_id, session):
        with platform.session_scope() as db:
            identity = db.execute(dedicated_assistants().where(Tenant.bot_id == bot_id)).one_or_none()
            if not identity or (session["role"] != "superadmin" and identity[0].owner_id != int(session["owner_id"])):
                raise HTTPException(404, "assistant not found")
            return identity

    def execute(operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except CRMError as exc:
            status = {"lead_not_found": 404, "service_not_found": 404, "migration_required": 503,
                      "contact_unavailable": 404}.get(exc.detail["code"], 409)
            raise HTTPException(status, exc.detail) from None

    def service_access(service, assistant, bale_bot_id):
        row = execute(service.service_for_assistant, assistant.id)
        if row and not owns_service(assistant, bale_bot_id, row):
            raise HTTPException(409, "assistant ownership changed; review required")
        return row

    @app.get("/panel/ai-chat")
    def ai_chat_workspaces(request: Request, session: dict = Depends(platform.current_session)):
        superadmin = session["role"] == "superadmin"
        with platform.session_scope() as db:
            query = dedicated_assistants()
            if not superadmin:
                query = query.where(Tenant.owner_id == int(session["owner_id"]))
            workspaces = [(row.bot_id, row.display_name) for row in db.scalars(query.order_by(Tenant.display_name))]
        return platform._user_template(request, session, "مدیریت گفت‌وگوی هوشمند",
                                       template="ai_chat_management.html", workspaces=workspaces, bot_id=None,
                                       services=execute(crm().service_catalog)
                                       if superadmin and ai_chat_routes.store().ownership_enabled() else [])

    @app.get("/panel/ai-chat/{bot_id}")
    def ai_chat_management(request: Request, bot_id: str, page: Annotated[int, Query(ge=1, le=100000)] = 1,
                           session: dict = Depends(platform.current_session)):
        assistant, bale_bot_id = assistant_access(bot_id, session)
        service = crm()
        row = service_access(service, assistant, bale_bot_id)
        data = execute(service.snapshot, row["id"], page=page) if row else {}
        cookie = request.cookies.get(platform.CSRF_COOKIE)
        valid = bool(cookie and platform.verify_csrf(cookie))
        csrf = cookie if valid else platform.issue_csrf()
        response = platform._user_template(
            request, session, "مدیریت گفت‌وگوی هوشمند", template="ai_chat_management.html",
            bot_id=bot_id, service=row, csrf_token=csrf, page=page, **data,
            usage=execute(service.usage_summary, row["id"]) if row else [],
            stats=execute(service.service_stats, row["id"]) if row else None,
        )
        if not valid:
            response.set_cookie(platform.CSRF_COOKIE, csrf, samesite="lax",
                                secure=request.url.scheme == "https", max_age=platform.SESSION_TTL_SECONDS)
        return response

    @app.get("/panel/ai-chat/{bot_id}/reports/{lead_id}")
    def ai_chat_report(bot_id: str, lead_id: str, session: dict = Depends(platform.current_session)):
        assistant, bale_bot_id = assistant_access(bot_id, session)
        service = crm()
        row = service_access(service, assistant, bale_bot_id)
        if not row:
            raise HTTPException(404, "service not found")
        return JSONResponse(execute(service.report_reference, row["id"], lead_id),
                            headers={"Cache-Control": "private, no-store"})

    @app.post("/panel/ai-chat/{bot_id}")
    def ai_chat_management_action(
        request: Request, bot_id: str, action: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()], stage: Annotated[str, Form()] = "",
        label: Annotated[str, Form()] = "", position: Annotated[int, Form()] = 0,
        terminal: Annotated[bool, Form()] = False, enabled: Annotated[bool, Form()] = False,
        link_enabled: Annotated[bool, Form()] = False, lead_id: Annotated[str, Form()] = "",
        reason: Annotated[str, Form()] = "", session: dict = Depends(platform.current_session),
    ):
        if not platform._csrf_ok(csrf_token, request.cookies.get(platform.CSRF_COOKIE)):
            raise HTTPException(403, "invalid CSRF token")
        assistant, bale_bot_id = assistant_access(bot_id, session)
        service = crm()
        row = service_access(service, assistant, bale_bot_id)
        actor = f"account:{session['owner_id']}"
        if action == "service":
            execute(service.configure_service, assistant.id, assistant.bot_id, bale_bot_id, assistant.owner_id, actor,
                    enabled=enabled, link_enabled=link_enabled)
        elif not row:
            raise HTTPException(404, "service not found")
        elif action == "stage":
            execute(service.configure_stage, row["id"], actor, stage, label, position, terminal)
        elif action == "move":
            execute(service.move_lead, row["id"], actor, lead_id, stage, reason)
        elif action == "activity":
            execute(service.record_activity, row["id"], actor, lead_id, reason)
        elif action == "contact":
            key = os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "")
            if not key:
                raise HTTPException(503, "contact access unavailable")
            try:
                phone = execute(service.reveal_phone, row["id"], actor, lead_id, encryption_key=key)
            except (ValueError, InvalidToken):
                raise HTTPException(503, "contact access unavailable") from None
            return JSONResponse({"phone": phone}, headers={"Cache-Control": "private, no-store",
                                                           "Referrer-Policy": "no-referrer"})
        else:
            raise HTTPException(403, "action not permitted")
        return RedirectResponse("/panel/ai-chat/" + quote(bot_id, safe=""), status_code=303)
