"""Public, anonymous chat routes, independent of bot/auth/property services."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from cryptography.fernet import Fernet
from core.settings import AI_CHAT_CONTACT_ENCRYPTION_KEY, AI_CHAT_CONTACT_INDEX_KEY

from ai_chat.core.ai_chat_provider import AIError, stream_answer
from ai_chat.core.ai_chat_store import (
    CENTRAL_WORKSPACE,
    ChatConflict,
    ChatLimit,
    ChatStore,
    TTL,
    central_available,
)
from ai_chat.core.ai_chat_flow import (NEXT_PROPERTY_LABEL, SEQUENTIAL_EXHAUSTED_TEXT,
                               apply_budget_draft, apply_region_draft, budget_range_payload,
                               input_mode_for_step, new_state, region_selector_payload,
                               take_result_batch, text_allowed_for_action, transition)
from core.recommendation import PYRAMID_STAGES, build_taste_profile, cycle_fingerprint

from ai_chat.web import pwa

router = APIRouter()
pwa.mount(router, "chat")


@router.get("/ai-chat/manifest.webmanifest", include_in_schema=False)
def chat_manifest(lang: str = "fa"):
    fa = lang == "fa"
    name = "احمدی ملک تبریز" if fa else "Ahmadi Melketabriz"
    return JSONResponse({
        "id": "/ai-chat", "name": name, "short_name": name,
        "dir": "rtl" if fa else "ltr", "lang": "fa" if fa else "en",
        "scope": "/ai-chat", "start_url": "/ai-chat", "display": "standalone",
        "background_color": "#131314", "theme_color": "#131314",
        "icons": [{"src": f"/ai-chat/icon-{size}.png", "sizes": f"{size}x{size}",
                   "type": "image/png", "purpose": "any"} for size in (192, 512)],
    }, media_type="application/manifest+json", headers=pwa.NO_CACHE)


@router.get("/ai-chat/icon-{size}.png", include_in_schema=False)
def chat_icon(size: int):
    if size not in (180, 192, 512):
        raise HTTPException(404)
    return FileResponse(ROOT / "static" / f"icon-{size}.png", media_type="image/png")

# Capability marker for clients/tests; the current delivery path is sequential-only.
SEQUENTIAL_DELIVERY_ENABLED = True
_budget_draft_locks = {}


def _budget_draft_lock(token):
    key = ChatStore.digest(token)
    lock = _budget_draft_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _budget_draft_locks[key] = lock
    return lock
ROOT = Path(__file__).resolve().parent
COOKIE = "advisor24_ai_session"
VISITOR_COOKIE = "advisor24_ai_visitor"
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
logger = logging.getLogger("advisor24.ai_chat")
MOBILE_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
MOBILE_IN_TEXT = re.compile(r"(?<![0-9])(?:\+98|0098|98|0)[ \t-]*9(?:[ \t-]*[0-9]){9}(?![0-9])")
NAME_RE = re.compile(r"[^\x00-\x1f<>]{2,120}")

# Only these fields of a generated property card are sent to the browser and
# persisted. The internal verification bookkeeping never leaves the server.
CARD_PUBLIC_FIELDS = (
    "code",
    "title",
    "area_name",
    "price",
    "price_text",
    "space",
    "space_text",
    "floor",
    "floor_text",
    "rooms",
    "units_per_floor",
    "direction",
    "total_floors",
    "build_type",
    "doc_type",
    "year",
    "price_per_meter",
    "description",
    "advantages",
    "unverified",
    "images",
    # Unified-engine display DTO (details dialog + card thumbnails). These
    # were previously stripped here, which silently dropped every dynamic
    # spec below the scalar legacy fields.
    "thumbnails",
    "details",
    "building_type",
    "category_id",
    "trade_type_code",
    "amenity_items",
    "descriptions",
    "display_text",
    "sent",
    "liked",
)


def provider_history(history):
    """Keep recognizable mobile numbers out of the upstream prompt, not out of local history."""
    cleaned = []
    for message in history:
        content = message["content"]
        parts, start = [], 0
        for match in MOBILE_IN_TEXT.finditer(content.translate(MOBILE_DIGITS)):
            parts.extend((content[start:match.start()], "[شماره تماس حذف شد]"))
            start = match.end()
        parts.append(content[start:])
        cleaned.append({**message, "content": "".join(parts)})
    return cleaned


def public_cards(cards):
    """Return at most six cards (the largest pyramid stage) with public fields."""
    result = []
    for card in (cards or [])[:6]:
        if not isinstance(card, dict):
            continue
        clean = {key: card[key] for key in CARD_PUBLIC_FIELDS if key in card}
        # Last-line sanitization of the dynamic display DTO: the DTO builder
        # already filters these, but the browser gate must never forward
        # null/duplicate/sensitive entries or oversized payloads.
        if isinstance(clean.get("details"), list):
            try:
                from core.filing_review import clean_display_items
                clean["details"] = clean_display_items(clean["details"])[:60]
            except Exception:
                clean["details"] = [item for item in clean["details"]
                                     if isinstance(item, dict)][:60]
            if not clean["details"]:
                clean.pop("details", None)
        if isinstance(clean.get("amenity_items"), list):
            clean["amenity_items"] = [str(item) for item in clean["amenity_items"]
                                       if str(item).strip()][:24]
        if isinstance(clean.get("descriptions"), list):
            clean["descriptions"] = [str(item) for item in clean["descriptions"]
                                      if str(item).strip()][:20]
        if clean.get("code"):
            result.append(clean)
    return result


@lru_cache(maxsize=1)
def store():
    return ChatStore(os.getenv("AI_CHAT_DB_PATH", str(ROOT.parents[1] / "runtime_data" / "ai_chat.sqlite3")))


async def db_call(method, *args, **kwargs):
    return await run_in_threadpool(lambda: getattr(store(), method)(*args, **kwargs))


async def limit(request, operation, maximum, period):
    # Client address comes from ASGI's trusted proxy handling, never arbitrary headers.
    address = request.client.host if request.client else "unknown"
    try:
        await db_call("quota", operation + ":" + ChatStore.digest(address), maximum, period)
    except ChatLimit:
        raise HTTPException(429, "درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کنید.",
                            headers={"Retry-After": "60", "X-Error-Code": "rate_limited"}) from None


def check_origin(request):
    origin = request.headers.get("origin")
    if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "مبدأ درخواست مجاز نیست.")
    if request.headers.get("x-ai-chat") != "1":
        raise HTTPException(403, "درخواست معتبر نیست.")


async def service_context(request):
    # The root public URL is the central AI Chat. Tenant-specific spaces still
    # use /ai-chat/s/<public_key> and keep their existing ownership checks.
    path = request.url.path
    # Smart-link short URL /ai-chat/s/<story_link_id> is served by the
    # central chat too. Owned public links use a 32-char lowercase hex key
    # on the same prefix and must keep their ownership checks.
    story_short = re.fullmatch(r"/ai-chat/s/([A-Za-z0-9_-]{10,64})/?", path)
    if story_short and re.fullmatch(r"[a-f0-9]{32}", story_short.group(1)):
        story_short = None
    is_public_root = path == "/ai-chat" or story_short is not None or (
        path.startswith("/ai-chat/")
        and not path.startswith("/ai-chat/s/")
        and not path.startswith("/ai-chat/organization")
    )
    if (
        is_public_root
        or path == "/ai-chat/organization"
        or path.startswith("/ai-chat/organization/")
    ):
        def enabled():
            if os.getenv("ADVISOR24_CENTRAL_CHAT_ENABLED") != "1":
                return False
            with store().connect() as db:
                return central_available(db)

        if not await run_in_threadpool(enabled):
            raise HTTPException(404, "AI Chat unavailable")

        session_path = "/ai-chat" if is_public_root else "/ai-chat/organization"
        return CENTRAL_WORKSPACE, session_path, "advisor24_org_chat_session"

    key = request.path_params.get("public_key")
    resolve_owner = getattr(request.app.state, "ai_chat_public_owner", None)
    if not key:
        if resolve_owner is not None or await db_call("ownership_enabled"):
            raise HTTPException(404, "AI Chat link required")
        return None, "/ai-chat", COOKIE
    if not re.fullmatch(r"[a-f0-9]{32}", key) or resolve_owner is None:
        raise HTTPException(404, "AI Chat unavailable")

    def lookup():
        from ai_chat.core.ai_chat_crm import ChatCRM, CRMError

        try:
            service = ChatCRM(store()).public_service(key)
        except CRMError:
            return None
        return service if service and resolve_owner(service) else None

    service = await run_in_threadpool(lookup)
    if not service:
        raise HTTPException(404, "AI Chat unavailable")
    return service["id"], "/ai-chat/s/" + key, "advisor24_ai_scoped_session"


async def session(request, workspace, cookie):
    token = request.cookies.get(cookie, "")
    if len(token) != 43 or not await db_call("read", token, workspace):
        raise HTTPException(401, "نشست منقضی شده؛ صفحه را تازه کنید.",
                            headers={"X-Error-Code": "session_expired"})
    return token


@router.get("/ai-chat/organization", include_in_schema=False)
@router.get("/ai-chat/s/{public_key}", include_in_schema=False)
@router.get("/ai-chat", include_in_schema=False)
async def page(request: Request):
    story_key = re.fullmatch(r"/ai-chat/s/([A-Za-z0-9_-]{10,64})/?", request.url.path)
    if story_key and not re.fullmatch(r"[a-f0-9]{32}", story_key.group(1)):
        return await story_link_page(request, story_key.group(1))
    await service_context(request)
    response = pwa.shell(
        "chat",
        headers={
            **HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; worker-src 'self'; manifest-src 'self'; script-src 'self' 'sha256-JbHrOcHr9PdhRcqha9v4t0XICcr5NXCFuk81URXREv0='; style-src 'self' 'unsafe-inline'; font-src 'self'; media-src 'self'; "
                "connect-src 'self'; img-src 'self' data: https://cdn.obizim.ir; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
        },
    )
    campaign_id = _campaign_short_id(request.query_params.get("c", "")) or _campaign_short_id(
        request.query_params.get("campaign", ""))
    if campaign_id:
        response.set_cookie(CAMPAIGN_COOKIE, campaign_id, max_age=30 * TTL, httponly=True,
                            secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    elif request.cookies.get(CAMPAIGN_COOKIE):
        # Avoid stale campaign attribution when entering chat without a campaign link.
        response.delete_cookie(CAMPAIGN_COOKIE, path="/ai-chat")
    return response


CAMPAIGN_COOKIE = "advisor24_campaign"


def _campaign_short_id(value: str) -> str:
    value = str(value or "").strip()
    return value if re.fullmatch(r"[A-Za-z0-9_-]{6,40}", value) else ""


@router.get("/ai-chat/c/{short_id}", include_in_schema=False)
async def campaign_public_page(request: Request, short_id: str):
    await service_context(request)
    await limit(request, "campaign-page", 240, 60)
    clean_id = _campaign_short_id(short_id)
    if not clean_id:
        raise HTTPException(404, "کمپین پیدا نشد.")
    response = RedirectResponse("/ai-chat?campaign=" + clean_id, status_code=302, headers={"Cache-Control": "no-store"})
    response.set_cookie(CAMPAIGN_COOKIE, clean_id, max_age=30 * TTL, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    return response


@router.get("/ai-chat/campaigns")
async def campaign_list_public(request: Request):
    await service_context(request)
    await limit(request, "campaign-list", 120, 60)
    try:
        from ai_chat.core.ai_chat_crm_campaigns import CampaignService
        from core.db import engine as panel_engine
        service = CampaignService(panel_engine, env=os.environ)
        items = await run_in_threadpool(service.public_list)
        categories = await run_in_threadpool(service.public_menu, items)
    except Exception:
        logger.exception("campaign list failed")
        raise HTTPException(503, "دریافت کمپین‌ها ممکن نشد.") from None
    return JSONResponse({"ok": True, "items": items, "categories": categories}, headers=HEADERS)


@router.get("/ai-chat/c/{short_id}/data")
async def campaign_public_data(request: Request, short_id: str):
    await service_context(request)
    check_origin(request)
    await limit(request, "campaign-data", 180, 60)
    clean_id = _campaign_short_id(short_id)
    if not clean_id:
        raise HTTPException(404, "کمپین پیدا نشد.")
    visitor = request.cookies.get(VISITOR_COOKIE, "")
    if len(visitor) != 43:
        visitor = secrets.token_urlsafe(32)
    from ai_chat.core.ai_chat_crm_campaigns import CampaignService
    try:
        from core.db import engine as panel_engine
        service = CampaignService(panel_engine, env=os.environ)
        payload = await run_in_threadpool(service.public_data, clean_id)
        if payload.get("ok"):
            await run_in_threadpool(service.record_event, clean_id, "entry", visitor_token=visitor)
    except Exception:
        logger.exception("campaign public data failed")
        payload = {"ok": False, "state": "unavailable"}
    token = request.cookies.get("advisor24_org_chat_session", "")
    if payload.get("ok") and payload.get("rows") and len(token) == 43:
        if await db_call("read", token, CENTRAL_WORKSPACE):
            rows = payload["rows"]
            # The store accepts up to 24 cards per batch.
            for offset in range(0, len(rows), 24):
                await db_call("record_property_cards", token, CENTRAL_WORKSPACE, rows[offset:offset + 24])
            liked = set(await db_call("liked_property_codes", token, CENTRAL_WORKSPACE))
            for card in rows:
                card["liked"] = card["code"] in liked
    response = JSONResponse(payload, headers=HEADERS)
    response.set_cookie(VISITOR_COOKIE, visitor, max_age=30 * TTL, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    response.set_cookie(CAMPAIGN_COOKIE, clean_id, max_age=30 * TTL, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    return response


@router.post("/ai-chat/c/{short_id}/event")
async def campaign_event(request: Request, short_id: str):
    await service_context(request)
    check_origin(request)
    await limit(request, "campaign-event", 240, 60)
    clean_id = _campaign_short_id(short_id)
    if not clean_id:
        raise HTTPException(404, "کمپین پیدا نشد.")
    try:
        data = await request.json()
    except Exception:
        data = {}
    event_type = str((data or {}).get("event_type") or "").strip()
    visitor = request.cookies.get(VISITOR_COOKIE, "")
    if len(visitor) != 43:
        visitor = secrets.token_urlsafe(32)
    token = request.cookies.get(COOKIE, "") or request.cookies.get("advisor24_org_chat_session", "")
    try:
        from ai_chat.core.ai_chat_crm_campaigns import CampaignService
        from core.db import engine as panel_engine
        service = CampaignService(panel_engine, env=os.environ)
        await run_in_threadpool(service.record_event, clean_id, event_type,
                                visitor_token=visitor,
                                session_token=token if len(token) == 43 else "")
    except Exception:
        logger.warning("campaign event failed", exc_info=True)
    return JSONResponse({"ok": True}, headers=HEADERS)


@router.get("/ai-chat/c/{short_id}/start", include_in_schema=False)
async def campaign_public_start(request: Request, short_id: str):
    await service_context(request)
    clean_id = _campaign_short_id(short_id)
    if not clean_id:
        raise HTTPException(404, "کمپین پیدا نشد.")
    session_cookie = "advisor24_org_chat_session"
    token = request.cookies.get(session_cookie, "") or request.cookies.get(COOKIE, "")
    visitor = request.cookies.get(VISITOR_COOKIE, "")
    if len(visitor) != 43:
        visitor = secrets.token_urlsafe(32)
    try:
        from ai_chat.core.ai_chat_crm_campaigns import CampaignService
        from core.db import engine as panel_engine
        service = CampaignService(panel_engine, env=os.environ)
        await run_in_threadpool(service.record_event, clean_id, "chat_entry",
                                visitor_token=visitor, session_token=token if len(token) == 43 else "")
    except Exception:
        logger.exception("campaign attribution failed")
    response = RedirectResponse("/ai-chat?campaign=" + clean_id, status_code=302)
    response.set_cookie(CAMPAIGN_COOKIE, clean_id, max_age=30 * TTL, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    return response


@router.get("/ai-chat/organization/session")
@router.get("/ai-chat/s/{public_key}/session")
@router.get("/ai-chat/session")
async def get_session(request: Request):
    check_origin(request)
    workspace, path, cookie = await service_context(request)
    await limit(request, "read", 180, 60)
    token = request.cookies.get(cookie, "")
    state = await db_call("read", token, workspace) if len(token) == 43 else None
    created = state is None
    visitor = request.cookies.get(VISITOR_COOKIE, "")
    new_visitor = len(visitor) != 43
    if new_visitor:
        visitor = secrets.token_urlsafe(32)
    if created:
        await limit(request, "session", 20, 3600)
        try:
            token = await db_call("create", workspace, visitor)
        except ChatLimit:
            raise HTTPException(503, "ظرفیت موقتاً تکمیل است.") from None
        except ChatConflict:
            raise HTTPException(404, "AI Chat unavailable") from None
        state = {"messages": [], "active": False}
    # Campaign attribution is best effort and must never break public chat.
    campaign_id = _campaign_short_id(request.cookies.get(CAMPAIGN_COOKIE, "")) or _campaign_short_id(
        request.query_params.get("campaign", "")) or _campaign_short_id(request.query_params.get("c", ""))
    if campaign_id and len(token) == 43:
        try:
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService
            from core.db import engine as panel_engine
            await run_in_threadpool(
                CampaignService(panel_engine, env=os.environ).record_event,
                campaign_id, "chat_entry", visitor_token=visitor,
                session_token=token if not created else "",
            )
        except Exception:
            logger.warning("campaign chat attribution failed", exc_info=True)
    flow_enabled = bool(workspace == CENTRAL_WORKSPACE and os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
                        and await db_call("central_flow_ready"))
    if flow_enabled and state is not None:
        intro_pending = await db_call("advance_scripted_intro", token)
        state = await db_call("read", token, workspace)
        conversation = await db_call("read_central_state", token)
        state = {**state, "conversation": conversation, "region_selector": region_selector_payload(conversation),
                 "budget_range": budget_range_payload(conversation),
                 "input_mode": input_mode_for_step((conversation or {}).get("current_step")),
                 "intro_pending": intro_pending,
                 "active": bool(state.get("active") or intro_pending)}
    if workspace == CENTRAL_WORKSPACE and state is not None:
        state = {**state, "contact_required": (await db_call("contact_status", token, workspace))["contact_required"]}
        state["flow_enabled"] = flow_enabled
        if await db_call("central_visit_schema_ready"):
            from core.central_customer import CentralCRM, NOTICE_TEXT
            crm = CentralCRM(store())
            state["visit_selections"] = await run_in_threadpool(crm.visit_selections, token)
            try:
                state["visit_consents"] = (await run_in_threadpool(crm.customer_case, token)).get("consents", {})
            except Exception:
                state["visit_consents"] = {}
            state["visit_consent_text"] = NOTICE_TEXT
    response = JSONResponse(state, headers=HEADERS)
    if campaign_id and (request.query_params.get("c") or request.query_params.get("campaign")):
        response.set_cookie(CAMPAIGN_COOKIE, campaign_id, max_age=30 * TTL, httponly=True,
                            secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    if workspace and new_visitor:
        response.set_cookie(
            VISITOR_COOKIE,
            visitor,
            max_age=30 * TTL,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path=path,
        )
    if created:
        response.set_cookie(
            cookie,
            token,
            max_age=TTL,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path=path,
        )
    return response

async def _history_token(request):
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    return await session(request, workspace, cookie), workspace


@router.get("/ai-chat/organization/history")
@router.get("/ai-chat/history")
async def chat_history_list(request: Request):
    check_origin(request)
    token, _ws = await _history_token(request)
    await limit(request, "history-read", 120, 60)
    return JSONResponse({"chats": await db_call("list_chat_history", token)}, headers=HEADERS)


@router.patch("/ai-chat/organization/history/{conversation_id}")
@router.patch("/ai-chat/history/{conversation_id}")
async def chat_history_rename(request: Request, conversation_id: str):
    check_origin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", conversation_id or ""):
        raise HTTPException(404, "AI Chat unavailable")
    token, _ws = await _history_token(request)
    await limit(request, "history-write", 60, 60)
    try:
        data = await request.json()
        title = str(data.get("title") or "")
    except (ValueError, TypeError):
        raise HTTPException(422, "عنوان معتبر نیست.") from None
    try:
        result = await db_call("rename_chat_history", token, conversation_id, title)
    except ChatConflict:
        raise HTTPException(404, "این گفت‌وگو یافت نشد.") from None
    return JSONResponse(result, headers=HEADERS)


@router.delete("/ai-chat/organization/history/{conversation_id}")
@router.delete("/ai-chat/history/{conversation_id}")
async def chat_history_delete(request: Request, conversation_id: str):
    check_origin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", conversation_id or ""):
        raise HTTPException(404, "AI Chat unavailable")
    token, _ws = await _history_token(request)
    await limit(request, "history-write", 60, 60)
    try:
        result = await db_call("delete_chat_history", token, conversation_id)
    except ChatConflict:
        raise HTTPException(404, "این گفت‌وگو یافت نشد.") from None
    return JSONResponse(result, headers=HEADERS)


@router.get("/ai-chat/organization/history/{conversation_id}")
@router.get("/ai-chat/history/{conversation_id}")
async def chat_history_open(request: Request, conversation_id: str):
    check_origin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", conversation_id or ""):
        raise HTTPException(404, "AI Chat unavailable")
    token, _ws = await _history_token(request)
    await limit(request, "history-read", 120, 60)
    try:
        result = await db_call("open_chat_history", token, conversation_id)
    except ChatConflict:
        raise HTTPException(404, "این گفت‌وگو در دسترس نیست.") from None
    return JSONResponse(result, headers=HEADERS)


@router.post("/ai-chat/organization/history/{conversation_id}/activate")
@router.post("/ai-chat/history/{conversation_id}/activate")
async def chat_history_activate(request: Request, conversation_id: str):
    """Bind this session to a history conversation before continuing the chat."""
    check_origin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", conversation_id or ""):
        raise HTTPException(404, "AI Chat unavailable")
    token, _ws = await _history_token(request)
    await limit(request, "history-write", 60, 60)
    try:
        result = await db_call("activate_chat_history", token, conversation_id)
        flow_enabled = bool(
            os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
            and await db_call("central_flow_ready")
        )
        if flow_enabled:
            await db_call("advance_scripted_intro", token)
    except ChatConflict:
        raise HTTPException(404, "این گفت‌وگو در دسترس نیست.") from None
    return JSONResponse({**result, "activated": True}, headers=HEADERS)


@router.get("/ai-chat/organization/activity")
@router.get("/ai-chat/activity")
async def chat_activity(request: Request):
    """Restore the full customer history for the registered visitor (all devices)."""
    check_origin(request)
    token, _ws = await _history_token(request)
    await limit(request, "activity-read", 120, 60)
    contact = await db_call("contact_status", token, CENTRAL_WORKSPACE)
    if contact.get("contact_required"):
        return JSONResponse({"registered": False, "conversations": [], "viewed": [],
                             "liked": [], "visits": [], "needs": [], "activities": []},
                            headers=HEADERS)
    from core.central_customer import CentralCRM, CRMError
    crm = CentralCRM(store())
    try:
        data = await run_in_threadpool(crm.customer_activity, token)
    except CRMError:
        data = {"customer_id": None, "conversations": [], "viewed": [], "liked": [],
                "visits": [], "needs": [], "activities": []}
    cards = {}
    try:
        codes = [str(x.get("code")) for x in (data.get("viewed") or []) + (data.get("liked") or [])]
        codes = list(dict.fromkeys([c for c in codes if c]))[:80]
        if codes:
            cards = await db_call("property_cards_by_codes", token, CENTRAL_WORKSPACE, codes)
    except Exception:
        cards = {}
    def _brief(code):
        card = cards.get(str(code)) or {}
        return {
            "code": str(code),
            "title": card.get("title") or "",
            "price_text": card.get("price_text") or "",
            "image": (card.get("images") or [None])[0] if isinstance(card.get("images"), list) else card.get("image_url"),
            "area_name": card.get("area_name") or "",
        }
    for entry in data.get("viewed") or []:
        entry.update(_brief(entry.get("code")))
    for entry in data.get("liked") or []:
        entry.update(_brief(entry.get("code")))
    return JSONResponse({"registered": True, "ok": True, **data}, headers=HEADERS)


@router.get("/ai-chat/shared-similar/{property_code}")
async def shared_similar(request: Request, property_code: str):
    """Similar listings for a shared ad: same area/price band, one card at a time.

    Read-only and public like the shared payload itself. Requires a
    registered contact session (the box is asked client-side first) so the
    anonymous crawl surface stays the single shared card.
    """
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    await limit(request, "shared-similar", 60, 60)
    token = await session(request, workspace, cookie)
    contact = await db_call("contact_status", token, workspace)
    if contact["contact_required"]:
        raise HTTPException(409, "contact_required", headers={"X-Error-Code": "contact_required"})
    cached = _property_details_cache.get(property_code)
    if cached and cached[0] > time.time():
        payload = cached[1]
    else:
        payload = await run_in_threadpool(_load_property_details_sync, property_code)
        if payload and payload.get("publication_state") == "published":
            _property_details_cache[property_code] = (time.time() + _PROPERTY_DETAILS_TTL, payload)
    if not payload or payload.get("publication_state") == "unpublished":
        raise HTTPException(404, "این فایل یافت نشد.")
    transaction = payload.get("transaction") or "buy"
    price = payload.get("price")
    needs_similar = {"transaction": transaction}
    if transaction == "buy" and price:
        try:
            needs_similar["budget_min"] = int(price * 0.7)
            needs_similar["budget_max"] = int(price * 1.3) + 1
        except (TypeError, ValueError):
            pass
    area_name = str(payload.get("area_name") or "").strip()
    if area_name and transaction == "buy":
        from core.area_source import resolve_source_area_names
        resolution = await run_in_threadpool(resolve_source_area_names, "tenant_001", [area_name])
        if resolution.get("area_ids") and not resolution.get("unknown") and not resolution.get("ambiguous"):
            needs_similar["area_ids"] = resolution["area_ids"]
        else:
            needs_similar["whole_city"] = True
    elif transaction == "buy":
        needs_similar["whole_city"] = True
    if transaction == "buy" and not needs_similar.get("budget_max"):
        raise HTTPException(409, "برای این فایل، قیمت کافی برای یافتن فایل مشابه ثبت نشده است.")
    space = payload.get("space")
    try:
        space_val = float(space) if space else 0
    except (TypeError, ValueError):
        space_val = 0
    if space_val > 0:
        needs_similar["area_min"] = int(space_val * 0.75)
        needs_similar["area_max"] = int(space_val * 1.25) + 1
    from apps.web.central_customer_routes import candidate_properties
    try:
        candidates = await run_in_threadpool(candidate_properties, needs_similar, page=1, shortlist_size=24)
    except Exception:
        logger.warning("shared similar search failed code=%s", property_code, exc_info=True)
        raise HTTPException(503, "فایل‌های مشابه موقتاً در دسترس نیستند؛ دوباره تلاش کن.") from None
    from apps.web.central_conversation import _build_card_assets
    cards = []
    for candidate in (candidates or [])[:12]:
        code = str(candidate.get("code") or "")
        if not code or code == str(property_code):
            continue
        try:
            card = await _build_card_assets(code, candidate)
        except Exception:
            continue
        if card and card.get("code"):
            cards.append(card)
        if len(cards) >= 6:
            break
    return JSONResponse({"cards": public_cards(cards)}, headers=HEADERS)


@router.post("/ai-chat/organization/contact")
@router.post("/ai-chat/contact")
async def register_contact(request: Request):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    token = await session(request, workspace, cookie)
    try:
        Fernet(AI_CHAT_CONTACT_ENCRYPTION_KEY.encode())
    except (ValueError, TypeError):
        raise HTTPException(503, "ثبت اطلاعات تماس موقتاً در دسترس نیست؛ تنظیمات امن CRM کامل نشده است.") from None
    if len(AI_CHAT_CONTACT_INDEX_KEY.encode()) < 32:
        raise HTTPException(503, "ثبت اطلاعات تماس موقتاً در دسترس نیست؛ تنظیمات امن CRM کامل نشده است.")
    try:
        data = await request.json()
        name = " ".join(str(data.get("name") or "").split())
        mobile = str(data.get("mobile") or "")
        if not NAME_RE.fullmatch(name) or len(mobile) > 32:
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(422, "نام یا شمارهٔ موبایل معتبر نیست.",
                            headers={"X-Error-Code": "invalid_contact"}) from None
    from ai_chat.core.ai_chat_crm import CRMError
    try:
        result = await db_call("register_contact", token, workspace, name, mobile,
                               encryption_key=AI_CHAT_CONTACT_ENCRYPTION_KEY.encode(),
                               index_key=AI_CHAT_CONTACT_INDEX_KEY.encode(), edit=data.get("edit") is True)
    except CRMError as exc:
        if exc.detail["code"] == "verified_mobile":
            raise HTTPException(409, "برای تغییر شماره تأییدشده با پشتیبانی تماس بگیرید.",
                                headers={"X-Error-Code": "verified_mobile"}) from None
        if exc.detail["code"] == "contact_conflict":
            raise HTTPException(409, "امکان ثبت این شماره برای این حساب وجود ندارد.",
                                headers={"X-Error-Code": "contact_conflict"}) from None
        if exc.detail["code"] in {"invalid_contact", "invalid_name"}:
            raise HTTPException(422, "نام یا شمارهٔ موبایل معتبر نیست.",
                                headers={"X-Error-Code": "invalid_contact"}) from None
        raise HTTPException(409, "اطلاعات تماس برای این نشست قابل ثبت نیست.") from None
    if result.get("mobile_changed") and request.cookies.get(STORY_SESSION_COOKIE):
        return await story_session_logout(request)
    return JSONResponse(result, headers=HEADERS)


@router.delete("/ai-chat/organization/session")
@router.delete("/ai-chat/s/{public_key}/session")
@router.delete("/ai-chat/session")
async def new_session(request: Request):
    check_origin(request)
    workspace, path, cookie = await service_context(request)
    await limit(request, "reset", 20, 3600)
    token = await session(request, workspace, cookie)
    try:
        await db_call("delete", token, workspace)
    except ChatConflict:
        raise HTTPException(404, "AI Chat unavailable") from None
    response = JSONResponse({"ok": True}, headers=HEADERS)
    response.delete_cookie(cookie, path=path)
    return response


@router.post("/ai-chat/organization/main-menu")
@router.post("/ai-chat/main-menu")
async def main_menu(request: Request):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    token = await session(request, workspace, cookie)
    flow_enabled = bool(os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
                        and await db_call("central_flow_ready"))
    if not flow_enabled:
        raise HTTPException(404, "AI Chat unavailable")
    await limit(request, "main-menu", 60, 60)
    try:
        message_id = await db_call("reset_to_main_menu", token)
    except ChatConflict:
        raise HTTPException(409, "منوی اصلی در دسترس نیست؛ صفحه را تازه کنید.") from None
    return JSONResponse({"ok": True, "message_id": message_id}, headers=HEADERS)


@router.post("/ai-chat/organization/region-selection")
@router.post("/ai-chat/region-selection")
async def region_selection(request: Request):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    token = await session(request, workspace, cookie)
    flow_enabled = bool(os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
                        and await db_call("central_flow_ready"))
    if not flow_enabled:
        raise HTTPException(404, "AI Chat unavailable")
    await limit(request, "region-selection", 180, 60)
    try:
        data = await request.json()
        regions, anywhere = data.get("regions"), data.get("anywhere")
        seq = data.get("seq")
        if not isinstance(regions, list) or len(regions) > 73 or not isinstance(anywhere, bool):
            raise ValueError
        if seq is not None and (not isinstance(seq, int) or isinstance(seq, bool) or seq < 0):
            raise ValueError
        if any(not isinstance(item, str) or len(item) > 80 for item in regions):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "انتخاب مناطق معتبر نیست.") from None
    async with _budget_draft_lock(token):
        prior = await db_call("read_central_state", token)
        if not prior:
            raise HTTPException(409, "مرحلهٔ انتخاب مناطق فعال نیست؛ صفحه را تازه کنید.")
        try:
            next_state = apply_region_draft(prior, regions, anywhere, seq=seq)
        except ValueError:
            raise HTTPException(422, "انتخاب مناطق معتبر نیست.") from None
        await db_call("save_central_state", token, next_state["conversation_id"], next_state)
    payload = region_selector_payload(next_state)
    return JSONResponse({"selected": payload["selected"], "anywhere": payload["anywhere"],
                         "step": payload["step"]}, headers=HEADERS)


@router.post("/ai-chat/organization/budget-range")
@router.post("/ai-chat/budget-range")
async def budget_range(request: Request):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    token = await session(request, workspace, cookie)
    flow_enabled = bool(os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
                        and await db_call("central_flow_ready"))
    if not flow_enabled:
        raise HTTPException(404, "AI Chat unavailable")
    await limit(request, "budget-range", 180, 60)
    try:
        data = await request.json()
        values = {key: data.get(key) for key in ("price_min_billion", "price_max_billion", "area_min", "area_max")}
        seq = data.get("seq")
        if any(type(value) is not int for value in values.values()):
            raise ValueError
        if seq is not None and (type(seq) is not int or seq < 0):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "محدودهٔ انتخاب‌شده معتبر نیست.") from None
    async with _budget_draft_lock(token):
        prior = await db_call("read_central_state", token)
        if not prior:
            raise HTTPException(409, "مرحلهٔ بودجه فعال نیست؛ صفحه را تازه کنید.")
        try:
            next_state = apply_budget_draft(prior, values["price_min_billion"], values["price_max_billion"],
                                             values["area_min"], values["area_max"], seq=seq)
        except ValueError:
            raise HTTPException(422, "محدودهٔ انتخاب‌شده معتبر نیست.") from None
        await db_call("save_central_state", token, next_state["conversation_id"], next_state)
    payload = budget_range_payload(next_state)
    return JSONResponse({key: payload[key] for key in
                         ("step", "price_min_billion", "price_max_billion", "area_min", "area_max")},
                        headers=HEADERS)


@router.post("/ai-chat/organization/cards/{property_code}/like")
@router.post("/ai-chat/cards/{property_code}/like")
async def like_organization_card(request: Request, property_code: str):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    token = await session(request, workspace, cookie)
    liked = None
    try:
        data = await request.json()
    except Exception:
        data = {}
    if isinstance(data, dict) and "liked" in data:
        if not isinstance(data.get("liked"), bool):
            raise HTTPException(422, "وضعیت پسندیدن معتبر نیست.")
        liked = data["liked"]
    try:
        if liked is None:
            current = await db_call("liked_property_codes", token, workspace)
            liked = str(property_code) not in {str(code) for code in current}
        result = await db_call("set_property_like", token, workspace, property_code, liked)
    except ChatConflict:
        raise HTTPException(409, "فایل در این گفت‌وگو ثبت نشده است") from None
    await _record_taste_event(token, property_code, bool(result.get("liked")))
    campaign_id = _campaign_short_id(request.cookies.get(CAMPAIGN_COOKIE, "")) or _campaign_short_id(
        request.query_params.get("c", "")) or _campaign_short_id(request.query_params.get("campaign", ""))
    if campaign_id and result.get("liked"):
        try:
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService
            from core.db import engine as panel_engine
            await run_in_threadpool(
                CampaignService(panel_engine, env=os.environ).record_event,
                campaign_id, "like", visitor_token=request.cookies.get(VISITOR_COOKIE, ""),
                session_token=token if len(token) == 43 else "",
            )
        except Exception:
            logger.warning("campaign like attribution failed", exc_info=True)
    return JSONResponse(result, headers=HEADERS)


# ---------------------------------------------------------------------------
# Lazy property details (dialog open): Info-by-code fetched on demand only,
# TTL-cached and deduped. List rendering never reaches this path.
# ---------------------------------------------------------------------------
_PROPERTY_DETAILS_TTL = 120.0
_property_details_cache: dict = {}
_property_details_inflight: dict = {}


def _public_property_details(code, specs):
    """Public details-dialog DTO from filing-review specs (or None)."""
    if not isinstance(specs, dict):
        return None
    from core.property_engine.normalizer import _absolute

    def _abs(value):
        if isinstance(value, str) and value.strip().startswith(("data:", "blob:")):
            return value.strip()
        return _absolute(value) if isinstance(value, str) and value.strip() else None

    images, thumbnails = [], []
    for item in specs.get("images") or []:
        raw_image = item.get("image") if isinstance(item, dict) else item
        raw_thumb = item.get("thumbnail") if isinstance(item, dict) else None
        image = _abs(raw_image)
        if not image or image in images:
            continue
        images.append(image)
        thumbnails.append(_abs(raw_thumb) or image)
    try:
        from core.filing_review import clean_display_items
        details = clean_display_items(specs.get("details") or [])[:60]
    except Exception:
        details = []
    try:
        from apps.web.central_conversation import _compact_price, _space_text
        price_text = _compact_price(specs.get("price"))
        space_text = _space_text(specs.get("space"))
    except Exception:
        price_text, space_text = "", ""
    _raw_pub = specs.get("is_published")
    _is_pub = _raw_pub is True or (type(_raw_pub) is int and _raw_pub == 1) \
        or (isinstance(_raw_pub, str) and _raw_pub.strip().lower() in {"true", "1", "yes"})
    _status_name = str(specs.get("publication_status") or "").strip().lower()
    if _is_pub:
        publication_state = "published"
    elif _status_name in {"unpublished", "expired"}:
        publication_state = "unpublished"
    else:
        # Upstream omitted publication fields on this row: unknown, not
        # unpublished. The card was session-sent by a published-only
        # search, so the dialog must not fail on the missing flag.
        publication_state = "unknown"
    return {
        "code": str(code),
        "title": specs.get("title") or "",
        "area_name": specs.get("area") or specs.get("area_name") or "",
        "price": specs.get("price"),
        "price_text": price_text or "",
        "deposit": specs.get("deposit"),
        "rent": specs.get("rent"),
        "space": specs.get("space"),
        "space_text": space_text or "",
        "floor": specs.get("floor"),
        "floor_text": specs.get("floor_text") or "",
        "rooms": specs.get("rooms"),
        "total_floors": specs.get("total_floors"),
        "units_per_floor": specs.get("units_per_floor"),
        "direction": specs.get("direction"),
        "build_type": specs.get("build_type"),
        "doc_type": specs.get("doc_type"),
        "year": specs.get("year"),
        "price_per_meter": specs.get("price_per_meter"),
        "images": images,
        "thumbnails": thumbnails,
        "details": details,
        "amenity_items": [str(i) for i in (specs.get("amenity_items") or []) if str(i).strip()][:24],
        "descriptions": [str(p) for p in (specs.get("descriptions") or []) if str(p).strip()][:20],
        "description": specs.get("description") or "",
        "advantages": specs.get("advantages") or "",
        "category_id": specs.get("category_id"),
        "building_type": specs.get("building_type"),
        "trade_type_code": specs.get("trade_type_code"),
        "is_published": publication_state == "published",
        "publication_state": publication_state,
    }


def _load_property_details_sync(code):
    from core.filing_review import lookup_filing_property

    result = lookup_filing_property(code, include_images=True)
    if not isinstance(result, dict) or result.get("status") != "found":
        return None
    specs = result.get("specifications") or {}
    payload = _public_property_details(code, specs)
    if payload is None:
        return None
    trade = str(specs.get("trade_type_code") or specs.get("trade_type") or "").strip().lower()
    if trade in {"rent", "rent_and_mortgage", "mortgage", "رهن و اجاره", "رهن", "اجاره"} or specs.get("rent") is not None:
        payload["transaction"] = "rent"
    elif trade in {"sale", "buy", "فروش", "خرید"} or specs.get("price") is not None:
        payload["transaction"] = "buy"
    return payload


@router.get("/ai-chat/a/{property_code}", include_in_schema=False)
async def shared_ad_page(request: Request, property_code: str):
    # A shared link opens the normal chat page. The client reads `?ad=`
    # (and this clean path) and shows that one card + details itself.
    await service_context(request)
    return pwa.shell(
        "chat",
        headers={
            **HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; worker-src 'self'; manifest-src 'self'; script-src 'self' 'sha256-JbHrOcHr9PdhRcqha9v4t0XICcr5NXCFuk81URXREv0='; style-src 'self' 'unsafe-inline'; font-src 'self'; media-src 'self'; "
                "connect-src 'self'; img-src 'self' data: https://cdn.obizim.ir; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
        },
    )


@router.get("/ai-chat/shared/{property_code}")
async def shared_property(request: Request, property_code: str):
    """Public, read-only one-card payload for a shared listing link.

    Anyone who opens the link gets the same public card a search would
    show. No session, conversation or ownership is required, and the
    payload carries only the public DTO. Explicitly unpublished or
    expired listings are never served; an unknown publication state is
    served only for this request and is not cached.
    """
    check_origin(request)
    await limit(request, "shared-read", 60, 60)
    workspace, _, _cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    cached = _property_details_cache.get(property_code)
    if cached and cached[0] > time.time():
        return JSONResponse(cached[1], headers=HEADERS)
    task = _property_details_inflight.get(property_code)
    if task is None:
        task = asyncio.ensure_future(run_in_threadpool(_load_property_details_sync, property_code))
        _property_details_inflight[property_code] = task
        task.add_done_callback(
            lambda _task, c=property_code: _property_details_inflight.pop(c, None))
    try:
        payload = await task
    except Exception:
        logger.warning("shared property load failed code=%s", property_code)
        raise HTTPException(503, "جزئیات ملک موقتاً در دسترس نیست؛ دوباره تلاش کن.") from None
    if not payload:
        raise HTTPException(404, "این فایل یافت نشد.")
    if payload.get("publication_state") == "unpublished":
        raise HTTPException(404, "این فایل دیگر منتشر نیست.")
    if payload.get("publication_state") == "published":
        _property_details_cache[property_code] = (time.time() + _PROPERTY_DETAILS_TTL, payload)
    return JSONResponse(payload, headers=HEADERS)


@router.post("/ai-chat/cards/{property_code}/adoption")
async def adopt_shared_property(request: Request, property_code: str):
    """Make a shared-link card usable in the current conversation."""
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    await limit(request, "shared-adopt", 30, 60)
    token = await session(request, workspace, cookie)
    contact = await db_call("contact_status", token, workspace)
    if contact["contact_required"]:
        raise HTTPException(409, "contact_required", headers={"X-Error-Code": "contact_required"})
    cached = _property_details_cache.get(property_code)
    if cached and cached[0] > time.time():
        payload = cached[1]
    else:
        task = _property_details_inflight.get(property_code)
        if task is None:
            task = asyncio.ensure_future(run_in_threadpool(_load_property_details_sync, property_code))
            _property_details_inflight[property_code] = task
            task.add_done_callback(lambda _task, c=property_code: _property_details_inflight.pop(c, None))
        try:
            payload = await task
        except Exception:
            logger.warning("shared adoption load failed code=%s", property_code)
            raise HTTPException(503, "جزئیات ملک موقتاً در دسترس نیست؛ دوباره تلاش کن.") from None
    if not payload:
        raise HTTPException(404, "این فایل یافت نشد.")
    if payload.get("publication_state") == "unpublished":
        raise HTTPException(404, "این فایل دیگر منتشر نیست.")
    if payload.get("publication_state") == "published":
        _property_details_cache[property_code] = (time.time() + _PROPERTY_DETAILS_TTL, payload)
    card = public_cards([payload])[0]
    transaction = payload.get("transaction")
    if transaction not in {"buy", "rent"}:
        raise HTTPException(409, "نوع معاملهٔ این آگهی مشخص نیست.")
    await db_call("record_property_cards", token, workspace, [card])
    try:
        from ai_chat.core.ai_chat_crm import CRMError
        from core.central_customer import CentralCRM
        crm = CentralCRM(store())
        await run_in_threadpool(lambda: crm.adopt_shared_property(token, property_code, transaction))
    except Exception:
        logger.warning("shared visit adoption failed code=%s", property_code, exc_info=True)
    return JSONResponse({"adopted": True, "code": str(property_code)}, headers=HEADERS)


@router.get("/ai-chat/organization/cards/{property_code}/details")
@router.get("/ai-chat/cards/{property_code}/details")
async def property_card_details(request: Request, property_code: str):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    token = await session(request, workspace, cookie)
    # Only properties actually sent to this conversation may be inspected.
    known = await db_call("property_cards_by_codes", token, workspace, [property_code])
    if str(property_code) not in {str(c) for c in (known or {})}:
        raise HTTPException(404, "این فایل در این گفت‌وگو نیست.")
    cached = _property_details_cache.get(property_code)
    if cached and cached[0] > time.time():
        return JSONResponse(cached[1], headers=HEADERS)
    task = _property_details_inflight.get(property_code)
    if task is None:
        task = asyncio.ensure_future(run_in_threadpool(_load_property_details_sync, property_code))
        _property_details_inflight[property_code] = task
        task.add_done_callback(
            lambda _task, c=property_code: _property_details_inflight.pop(c, None))
    try:
        payload = await task
    except Exception:
        logger.warning("property details load failed code=%s", property_code)
        raise HTTPException(503, "جزئیات ملک موقتاً در دسترس نیست؛ دوباره تلاش کن.") from None
    if not payload:
        raise HTTPException(404, "این فایل یافت نشد.")
    publication_state = payload.get("publication_state")
    if publication_state == "unpublished":
        # Explicitly unpublished/expired listings are never served from
        # (or stored in) the shared cache.
        raise HTTPException(404, "این فایل دیگر منتشر نیست.")
    if publication_state == "published":
        _property_details_cache[property_code] = (time.time() + _PROPERTY_DETAILS_TTL, payload)
    # Unknown publication state: serve without caching so the next open
    # re-checks upstream instead of pinning an unverified payload.
    return JSONResponse(payload, headers=HEADERS)


# ---------------------------------------------------------------------------
# Image proxy: every property photo reaches the browser from our own domain.
# The provider CDN needs a VPN for some visitors; our server can reach it and
# caches the bytes, so the gallery opens fast on repeat views.
# ---------------------------------------------------------------------------
_MEDIA_TTL = 7 * 24 * 3600.0
_MEDIA_CACHE_LIMIT = 96 * 1024 * 1024
_MEDIA_DISK_DIR = None
_MEDIA_DISK_LOCK = None
_MEDIA_DEADLINE = 20.0
_MEDIA_MAX_CONCURRENT = 10
# Card thumbnails ask for a fixed width so the proxy can send a few KB instead
# of the full-size photo. Only these buckets are cached.
_MEDIA_WIDTHS = {320, 800, 1200}
_MEDIA_HEADERS = {
    "Cache-Control": "public, max-age=604800, immutable",
    "X-Content-Type-Options": "nosniff",
}
_media_cache: "OrderedDict[str, tuple[float, str, bytes]]" = OrderedDict()
_media_cache_bytes = 0
_media_inflight: dict = {}
_media_slots = None


def _media_type_of(content: bytes) -> str:
    if content[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return ""


def _requested_width(value) -> int:
    try:
        width = int(str(value or "").strip())
    except (TypeError, ValueError):
        return 0
    return width if width in _MEDIA_WIDTHS else 0


def _shrink_media(content: bytes, width: int) -> bytes:
    """Decode once at a reduced size; small bytes reach the browser faster."""
    import io as _io
    import warnings as _warnings
    from PIL import Image, ImageOps
    from bot.images import MAX_DOWNLOAD_BYTES, MAX_IMAGE_PIXELS

    if len(content) > MAX_DOWNLOAD_BYTES:
        raise ValueError("media byte budget")
    with _warnings.catch_warnings():
        _warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(_io.BytesIO(content)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP", "GIF"} or image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError("media format/pixel budget")
            # Animated GIFs and PNGs with transparency would lose frames /
            # alpha in the JPEG re-encode below; pass a still GIF through
            # untouched and let prepare_image_bytes handle the rest.
            if image.format == "GIF" and not getattr(image, "is_animated", False):
                return content
            # JPEG sources decode at 1/2, 1/4 or 1/8 scale instead of full size.
            image.draft("RGB", (width * 2, width * 2))
            image = ImageOps.exif_transpose(image)
            image.load()
            if image.mode in {"RGBA", "LA", "P"}:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")
            image.thumbnail((width, width * 2), Image.Resampling.LANCZOS)
            output = _io.BytesIO()
            # WebP is ~30% smaller than JPEG at the same visual quality:
            # on a VPN/high-latency link that is directly faster to first
            # paint. Only fall back to JPEG if the encoder is unavailable.
            try:
                image.save(output, "WEBP", quality=72, method=1)
            except Exception:
                output = _io.BytesIO()
                image.save(output, "JPEG", quality=80, optimize=True, progressive=True)
            return output.getvalue()


def _fetch_media_sync(url, width=0):
    # Reuses the bot's hardened downloader: public address only, byte budget,
    # redirect revalidation and a decoded-size limit. One retry covers a
    # transient CDN/network hiccup; without it a single slow hop turned a
    # valid photo into a permanent-looking error until the user retried.
    from bot.images import fetch_image_bytes, prepare_image_bytes

    deadline = time.monotonic() + _MEDIA_DEADLINE
    raw = None
    for _attempt in range(2):
        try:
            raw = fetch_image_bytes(url, deadline)
            break
        except Exception:
            if time.monotonic() >= deadline - 1:
                raise
    if raw is None:
        raise TimeoutError("media deadline")
    if width == "story":
        # The standard gallery path caps the long edge at 1920 and re-encodes
        # large photos. Keep the original raster for the high-resolution export.
        import io
        from PIL import Image
        from bot.images import MAX_DOWNLOAD_BYTES, MAX_IMAGE_PIXELS
        if len(raw) > MAX_DOWNLOAD_BYTES:
            raise ValueError("media byte budget")
        with Image.open(io.BytesIO(raw)) as photo:
            if (photo.format not in {"JPEG", "PNG", "WEBP"} or photo.width * photo.height > MAX_IMAGE_PIXELS
                    or getattr(photo, "is_animated", False)):
                raise ValueError("unsupported story image")
            photo.verify()
        return raw
    if not width:
        return prepare_image_bytes(raw)
    return _shrink_media(raw, width)


def _media_disk_dir():
    global _MEDIA_DISK_DIR, _MEDIA_DISK_LOCK
    if _MEDIA_DISK_DIR is not None:
        return _MEDIA_DISK_DIR
    import threading as _threading
    _MEDIA_DISK_LOCK = _threading.Lock()
    base = os.getenv("ADVISOR24_RUNTIME_IMAGE_DIR", "") or os.getenv("IMAGES_DIR", "")
    if not base:
        base = "/tmp/advisor24-media-proxy"
    try:
        os.makedirs(base, exist_ok=True)
        probe = os.path.join(base, ".probe")
        with open(probe, "w") as fh:
            fh.write("ok")
        os.unlink(probe)
    except OSError:
        _MEDIA_DISK_DIR = ""
        return ""
    _MEDIA_DISK_DIR = base
    return base


def _disk_media_read(key):
    base = _media_disk_dir()
    if not base:
        return None
    meta_path = os.path.join(base, key + ".meta")
    data_path = os.path.join(base, key + ".bin")
    try:
        with open(meta_path, encoding="utf-8") as fh:
            parts = fh.read().split("|", 1)
        expires = float(parts[0])
        if expires <= time.time():
            return None
        with open(data_path, "rb") as fh:
            data = fh.read()
        return (parts[1].strip(), data)
    except (OSError, ValueError, IndexError):
        return None


def _disk_media_write(key, media_type, content):
    base = _media_disk_dir()
    if not base:
        return
    try:
        with _MEDIA_DISK_LOCK:
            meta_path = os.path.join(base, key + ".meta")
            data_path = os.path.join(base, key + ".bin")
            tmp = data_path + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(content)
            os.replace(tmp, data_path)
            with open(meta_path, "w", encoding="utf-8") as fh:
                fh.write(f"{time.time() + _MEDIA_TTL}|{media_type}")
    except OSError:
        return


def _cache_media(key, media_type, content):
    global _media_cache_bytes
    if len(content) > _MEDIA_CACHE_LIMIT:
        return
    while _media_cache and _media_cache_bytes + len(content) > _MEDIA_CACHE_LIMIT:
        _, (_, _, old) = _media_cache.popitem(last=False)
        _media_cache_bytes -= len(old)
    _media_cache[key] = (time.time() + _MEDIA_TTL, media_type, content)
    _media_cache_bytes += len(content)


@router.get("/ai-chat/media")
async def ai_chat_media(src: str, w: str = "", retry: str = ""):
    global _media_slots
    url = (src or "").strip()
    parsed = urlsplit(url)
    if (not url or len(url) > 2048 or parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password):
        raise HTTPException(400, "آدرس تصویر معتبر نیست.")
    width = "story" if w == "story" else _requested_width(w)
    # A retry call carries ?retry=<ts>: skip the cached copy and the CDN/
    # browser cache so the photo is fetched fresh from the provider.
    force = bool(retry)
    key = hashlib.sha256(f"{width}\n{url}".encode("utf-8")).hexdigest()
    cached = _media_cache.get(key)
    if cached and cached[0] > time.time() and not force:
        _media_cache.move_to_end(key)
        return Response(cached[2], media_type=cached[1], headers=_MEDIA_HEADERS)
    if cached and (cached[0] <= time.time() or force):
        _media_cache.pop(key, None)
    if not force:
        disk = _disk_media_read(key)
        if disk:
            _media_type, _data = disk
            return Response(_data, media_type=_media_type, headers=_MEDIA_HEADERS)
    if _media_slots is None:
        _media_slots = asyncio.Semaphore(_MEDIA_MAX_CONCURRENT)

    async def _limited(target, target_width):
        async with _media_slots:
            return await run_in_threadpool(_fetch_media_sync, target, target_width)

    task = _media_inflight.get(key)
    if task is None or force:
        task = asyncio.ensure_future(_limited(url, width))
        _media_inflight[key] = task
        task.add_done_callback(lambda _task, c=key: _media_inflight.pop(c, None))
    try:
        content = await task
    except Exception:
        logger.info("ai_chat media unavailable host=%s", parsed.hostname)
        raise HTTPException(502, "تصویر در دسترس نیست.") from None
    media_type = _media_type_of(content)
    if not media_type:
        raise HTTPException(415, "این نوع تصویر پشتیبانی نمی‌شود.")
    _cache_media(key, media_type, content)
    _disk_media_write(key, media_type, content)
    headers = dict(_MEDIA_HEADERS)
    if force:
        headers["Cache-Control"] = "no-store"
    return Response(content, media_type=media_type, headers=headers)


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa_num(value):
    return str(value).translate(_FA_DIGITS)


async def _record_taste_event(token, code, liked):
    try:
        state = await db_call("read_central_state", token)
        if not state:
            return
        profile = state.get("taste_profile") or {}
        events = list(profile.get("events") or [])
        events.append({"type": "like" if liked else "unlike", "code": str(code), "at": time.time()})
        codes = await db_call("liked_property_codes", token, CENTRAL_WORKSPACE)
        cards_by_code = await db_call("property_cards_by_codes", token, CENTRAL_WORKSPACE, codes)
        state["taste_profile"] = build_taste_profile(
            list(cards_by_code.values()), codes, state.get("sent_property_ids") or [],
            profile.get("batches") or [], events, time.time())
        await db_call("save_central_state", token, state["conversation_id"], state)
    except Exception:
        logger.warning("taste event persist deferred code=%s", code)


def _refinement_text(count, liked_count):
    if liked_count:
        return ("عالیه! 😍\n\n"
                f"با توجه به خونه‌هایی که پسندیدی، این {_fa_num(count)} گزینه رو برات انتخاب کردم.\n\n"
                "ببین کدوم بیشتر به دلت می‌شینه. ❤️")
    return (f"این {_fa_num(count)} گزینه دیگه رو هم ببین. 😊\n\n"
            "اگه خونه‌ای به دلت نشست، روی ❤️ **«پسندیدم»** بزن تا پیشنهادهای بعدی بیشتر به سلیقه‌ات نزدیک بشن.")


def _fa_digits(value):
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def match_note(answers):
    """One-line note from server-confirmed filters only; never invent a total count (C11)."""
    if not isinstance(answers, dict):
        return ""
    parts = []
    areas = answers.get("area_names") or ([answers["area_name"]] if answers.get("area_name") else [])
    if isinstance(areas, (list, tuple)) and areas:
        names = [str(a).strip() for a in areas if str(a).strip()]
        if names:
            parts.append("منطقهٔ " + "، ".join(names[:3]))
    budget_min, budget_max = answers.get("budget_min"), answers.get("budget_max")
    if budget_min or budget_max:
        def _billion(v):
            try:
                return round(float(v) / 1_000_000_000, 1)
            except (TypeError, ValueError):
                return None
        lo, hi = _billion(budget_min), _billion(budget_max)
        lo_s, hi_s = (_fa_digits(f"{lo:g}") if lo is not None else None,
                      _fa_digits(f"{hi:g}") if hi is not None else None)
        if lo_s is not None and hi_s is not None:
            parts.append(f"بودجهٔ {lo_s} تا {hi_s} میلیارد تومان" if lo != hi
                         else f"بودجهٔ {hi_s} میلیارد تومان")
        elif hi_s is not None:
            parts.append(f"تا {hi_s} میلیارد تومان")
    area_min, area_max = answers.get("area_min"), answers.get("area_max")
    if area_min or area_max:
        if area_min and area_max and area_min != area_max:
            parts.append(f"متراژ {_fa_digits(area_min)} تا {_fa_digits(area_max)} متر")
        elif area_max:
            parts.append(f"تا {_fa_digits(area_max)} متر")
        elif area_min:
            parts.append(f"از {_fa_digits(area_min)} متر")
    if not parts:
        return ""
    return "بر اساس " + " و ".join(parts) + "، این گزینه را برایت آوردم."


def _precision_text(count, liked_count):
    if liked_count:
        return ("فکر کنم داریم به خونه دلخواهت نزدیک‌تر می‌شیم! 🎯\n\n"
                f"این {_fa_num(count)} گزینه از بین فایل‌های باقی‌مونده، تناسب بیشتری با انتخاب‌هات دارن.")
    return (f"این {_fa_num(count)} گزینه از بین فایل‌های باقی‌مونده، نزدیک‌تر به شرایط اولیه‌ات هستن. "
            "ببین کدوم بیشتر به دلت می‌شینه.")


def _final_text(count, liked_count, strong_match):
    if strong_match:
        return "این گزینه به خونه‌هایی که پسندیدی نزدیکه. 🎯🏡"
    if liked_count:
        return "این گزینه رو بر اساس شرایط و پسندیدن‌هات انتخاب کردم. 🏡"
    return "این گزینه رو بر اساس شرایطی که گفتی انتخاب کردم. 🏡"


def event(kind, value):
    return "event: " + kind + "\ndata: " + json.dumps(value, ensure_ascii=False) + "\n\n"


async def empty_stream():
    if False:
        yield {}


@router.post("/ai-chat/organization/messages")
@router.post("/ai-chat/s/{public_key}/messages")
@router.post("/ai-chat/messages")
async def message(request: Request):
    check_origin(request)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "قالب درخواست معتبر نیست.")
    workspace, _, cookie = await service_context(request)
    token = await session(request, workspace, cookie)
    body = bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 20000:
                    raise HTTPException(413, "پیام بیش از حد طولانی است.")
    except TimeoutError:
        raise HTTPException(408, "مهلت ارسال تمام شد.") from None
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or set(data) - {"message", "retry", "message_id", "batch_token"}:
            raise ValueError()
        text, retry, client_message_id = data.get("message", ""), data.get("retry", ""), data.get("message_id", "")
        batch_token = data.get("batch_token", "")
        if not isinstance(text, str) or not isinstance(retry, str) or not isinstance(client_message_id, str) or len(text) > 4000 or len(retry) > 24 or len(client_message_id) > 24:
            raise ValueError()
        if not isinstance(batch_token, str) or len(batch_token) > 64 or (batch_token and not re.fullmatch(r"[A-Za-z0-9-]+", batch_token)):
            raise ValueError()
        text = text.strip()
        if bool(text) == bool(retry):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "پیام باید بین ۱ تا ۴۰۰۰ نویسه باشد.") from None
    scripted_flow = bool(workspace == CENTRAL_WORKSPACE and os.getenv("AI_CHAT_SCRIPTED_FLOW_ENABLED") == "1"
                         and await db_call("central_flow_ready"))
    await limit(request, "send-minute", 20 if scripted_flow else 6, 60)
    if not scripted_flow:
        await limit(request, "send-day", 80, 86400)
    if scripted_flow and retry:
        raise HTTPException(409, "برای جریان مرحله‌ای، پیام قبلی را با دکمه‌های مسیر اصلاح کنید.")
    if scripted_flow and text and not retry:
        # Conversation-state validation: at action-only steps free text is not
        # a meaningful continuation. Reject before begin() so no orphan user
        # message is persisted; button labels stay allowed.
        prior_state = await db_call("read_central_state", token)
        if prior_state is not None and not text_allowed_for_action(text, prior_state):
            raise HTTPException(409, "برای ادامه، یکی از گزینه‌های نمایش‌داده‌شده را انتخاب کن.")
    try:
        if not scripted_flow:
            await db_call("quota", "session:" + ChatStore.digest(token), 40, 86400)
            await db_call("quota", "global-day", 1000, 86400)
        messages, history, answer = await db_call("begin", token, text, retry, workspace, client_message_id or None)
    except ChatLimit:
        raise HTTPException(429, "سقف استفاده امروز تکمیل شده است.",
                            headers={"X-Error-Code": "rate_limited"}) from None
    except ChatConflict as exc:
        if str(exc) == "duplicate_message":
            raise HTTPException(409, "این پیام قبلاً ثبت شده است؛ گفتگو را تازه‌سازی کنید.",
                                headers={"X-Error-Code": "duplicate_message"}) from None
        if str(exc) == "contact_required":
            raise HTTPException(403, "ابتدا نام و شمارهٔ موبایل را ثبت کنید.",
                                headers={"X-Error-Code": "contact_required"}) from None
        raise HTTPException(409, "یک پاسخ در حال تولید است یا گفت‌وگو تغییر کرده؛ صفحه را تازه کنید.",
                            headers={"X-Error-Code": "message_in_flight"}) from None

    answer.setdefault("cards", [])

    async def generate():
        started, saved = time.monotonic(), 0.0
        status = "interrupted"
        try:
            yield event("start", {"messages": messages})
            async with asyncio.timeout(90):
                sanitized = provider_history(history)
                if workspace == CENTRAL_WORKSPACE:
                    if scripted_flow:
                        prior = await db_call("read_central_state", token)
                        conversation_id = await db_call("central_conversation_id", token)
                        customer_id = await db_call("central_customer_id", token)
                        flow_state = prior or new_state(conversation_id or ChatStore.digest(token), customer_id)
                        if customer_id and not flow_state.get("customer_id"):
                            flow_state["customer_id"] = customer_id
                        user_message = next((item for item in reversed(messages) if item.get("role") == "user"), {})
                        next_state, result = transition(flow_state, user_message.get("content", ""), input_id=user_message.get("id"))
                        if not result.get("duplicate"):
                            flow_started = time.monotonic()
                            flow_events = []
                            # Save the deterministic intake snapshot to the existing central CRM case.
                            # This is an upsert keyed by conversation_id; it does not create or assign a lead.
                            from core.central_customer import CentralCRM
                            from ai_chat.core.ai_chat_crm import CRMError
                            answers = next_state.get("collected_answers") or {}
                            transaction = {"buy": "buy", "sell": "sell", "buy_sell": "buy", "rent": "rent", "rent_out": "rent"}.get(next_state.get("selected_path"))
                            from ai_chat.core.ai_chat_flow import crm_flow_answers, sale_request_payload, prompt_for
                            flow_answers = crm_flow_answers(next_state)
                            requirements = {"transaction": transaction}
                            for key in ("property_type", "whole_city", "full_mortgage"):
                                if key in answers:
                                    requirements[key] = answers[key]
                            if next_state.get("selected_path") in {"buy", "buy_sell"}:
                                for key in ("budget_min", "budget_max", "area_min", "area_max"):
                                    if key in answers:
                                        requirements[key] = answers[key]
                            elif next_state.get("selected_path") == "rent" and answers.get("rent_budget_max"):
                                requirements["monthly_rent_max"] = answers["rent_budget_max"]
                            if transaction:
                                try:
                                    await run_in_threadpool(CentralCRM(store()).save_needs, token, requirements,
                                                            {"contact_method": "chat", "priorities": [], "flow_answers": flow_answers})
                                except CRMError as exc:
                                    logger.info("scripted intake CRM upsert deferred code=%s", exc.detail.get("code", "unknown"))
                            if result.get("sale_registered"):
                                crm = CentralCRM(store())
                                try:
                                    for purpose in ("advisor_share", "phone_contact", "viewing"):
                                        await run_in_threadpool(crm.consent, CENTRAL_WORKSPACE, token, purpose,
                                                                "melketabriz-visit-v1", grant=True)
                                    saved = await run_in_threadpool(crm.save_sale_request, token, sale_request_payload(next_state))
                                    if not saved["qualified"]:
                                        raise CRMError("contact_required")
                                except Exception:
                                    logger.exception("Sale submission failed")
                                    next_state = flow_state
                                    text, buttons = prompt_for("sell_price")
                                    result = {"text": "ثبت نهایی انجام نشد. اطلاعات تماس را بررسی و دوباره تلاش کن.\n" + text,
                                              "buttons": buttons + ["بازگشت"]}
                            if result.get("code_lookup"):
                                code = str(result.get("code") or "").strip()
                                from apps.web.property_api_routes import _lookup_property, _normalize_code
                                try:
                                    normalized = _normalize_code(code)
                                except Exception:
                                    normalized = code
                                try:
                                    status, _prop = await run_in_threadpool(_lookup_property, normalized)
                                except Exception:
                                    status = "unavailable"
                                flow_events = []
                                if status == "unavailable":
                                    message_text = "فعلاً نتونستم اطلاعات این ملک رو دریافت کنم."
                                    buttons = ["تلاش مجدد", "بازگشت"]
                                    answer["content"] = message_text
                                    flow_events.append(event("delta", {"text": message_text}))
                                elif status == "not_found":
                                    message_text = "این آگهی در حال حاضر در دسترس نیست."
                                    buttons = ["وارد کردن کد دیگر", "بازگشت"]
                                    answer["content"] = message_text
                                    flow_events.append(event("delta", {"text": message_text}))
                                else:
                                    payload = await run_in_threadpool(_load_property_details_sync, code)
                                    if payload:
                                        card = public_cards([payload])[0]
                                        await db_call("record_property_cards", token, CENTRAL_WORKSPACE, [card])
                                        answer["cards"] = [card]
                                        answer["content"] = ""
                                        buttons = ["جست‌وجوی کد دیگر", "بازگشت به منوی اصلی"]
                                        flow_events.append(event("cards", {"cards": answer["cards"]}))
                                    else:
                                        message_text = "این آگهی در حال حاضر در دسترس نیست."
                                        buttons = ["وارد کردن کد دیگر", "بازگشت"]
                                        answer["content"] = message_text
                                        flow_events.append(event("delta", {"text": message_text}))
                                answer["buttons"] = buttons
                                flow_events.append(event("buttons", {"buttons": buttons}))
                                next_state["last_input_id"] = user_message.get("id")
                                await db_call("save_central_state", token, next_state["conversation_id"], next_state)
                                if result.get("delay_ms"):
                                    remaining = result["delay_ms"] / 1000 - (time.monotonic() - flow_started)
                                    if remaining > 0:
                                        await asyncio.sleep(remaining)
                                for flow_event in flow_events:
                                    yield flow_event
                                parts = empty_stream()
                            elif result.get("search"):
                                from apps.web.central_conversation import scripted_search_page
                                # Legacy buyer chats stored «commercial» for the
                                # shop category; the provider searches «shop».
                                answers_map = next_state.get("collected_answers")
                                if isinstance(answers_map, dict) and answers_map.get("property_type") == "commercial":
                                    answers_map["property_type"] = "shop"
                                answers_now = next_state.get("collected_answers") or {}
                                needs = {key: answers_now.get(key) for key in
                                         ("budget_min", "budget_max", "area_min", "area_max", "property_type", "whole_city")}
                                needs["area_names"] = list(answers_now.get("area_names") or
                                                           ([answers_now["area_name"]] if answers_now.get("area_name") else []))
                                fingerprint = cycle_fingerprint(needs)
                                if next_state.get("rec_cycle_fingerprint") != fingerprint:
                                    next_state["rec_cycle_fingerprint"] = fingerprint
                                    next_state["sent_property_ids"] = []
                                    next_state["rec_batches"] = {}
                                    next_state["results"] = []
                                    next_state["results_cursor"] = 0
                                    next_state["source_page"] = 1
                                    next_state["rec_stage"] = "discovery"
                                    next_state["rec_stage_index"] = 0
                                    next_state["rec_final_reached"] = False
                                # The pyramid stage never advances now: one
                                # card is served at a time.
                                stage_before_seq = next_state.get("rec_stage")
                                shown_before = [str(code) for code in (next_state.get("sent_property_ids") or []) if str(code)]
                                shown_set = set(shown_before)
                                liked_codes = [str(code) for code in
                                               await db_call("liked_property_codes", token, CENTRAL_WORKSPACE)]
                                liked_set = set(liked_codes)
                                cache = next_state.get("results") or []

                                def _unshown(pool):
                                    return [card for card in (pool or [])
                                            if str(card.get("code") or "") and str(card.get("code")) not in shown_set]

                                batches_map = next_state.get("rec_batches") or {}
                                recorded = batches_map.get(batch_token) if batch_token else None
                                stage = next_state.get("rec_stage") or "discovery"
                                if stage not in PYRAMID_STAGES:
                                    stage = "discovery"
                                batch, batch_note, end_content = [], "", None
                                served_buttons = None
                                if recorded and recorded.get("codes"):
                                    by_code = {str(card.get("code")): card for card in cache if card.get("code")}
                                    for old_message in messages:
                                        for old_card in old_message.get("cards") or []:
                                            by_code.setdefault(str(old_card.get("code")), old_card)
                                    batch = [by_code[code] for code in recorded["codes"] if code in by_code]
                                    batch_note = str(recorded.get("note") or "")
                                    # A retry of the same click returns the same
                                    # single card, never a pyramid batch.
                                    batch = batch[:1]
                                    served_buttons = [NEXT_PROPERTY_LABEL,
                                                      "تغییر بودجه و متراژ", "تغییر منطقه"]
                                    if not batch:
                                        recorded = None
                                        served_buttons = None
                                if not recorded:
                                    # Serve exactly the next unshown cached card
                                    # in source order; fetch the next source
                                    # page only when this page is exhausted.
                                    no_result_text = ""
                                    while not _unshown(cache):
                                        page_no = int(next_state.get("source_page") or 1)
                                        next_state["source_page"] = page_no
                                        found, no_result_text = await scripted_search_page(token, store(), next_state)
                                        if not found:
                                            break
                                        cache = found
                                        next_state["results"] = cache
                                        next_state["results_cursor"] = 0
                                        next_state["source_page"] = page_no + 1
                                    unshown = _unshown(cache)
                                    if unshown:
                                        card = unshown[0]
                                        batch = [card]
                                        batch_note = match_note(answers)
                                        await db_call("record_property_cards", token, CENTRAL_WORKSPACE, [card])
                                        batch_codes = [str(card.get("code"))]
                                        served_buttons = [NEXT_PROPERTY_LABEL, "تغییر بودجه و متراژ", "تغییر منطقه"]
                                        if batch_token:
                                            batches_map[batch_token] = {
                                                "codes": batch_codes,
                                                "note": batch_note,
                                                "stage": stage,
                                                "sequential": True,
                                                "buttons": served_buttons}
                                            while len(batches_map) > 10:
                                                batches_map.pop(next(iter(batches_map)))
                                            next_state["rec_batches"] = batches_map
                                        profile_before = next_state.get("taste_profile") or {}
                                        batch_history = list(profile_before.get("batches") or [])
                                        batch_history.append({
                                            "n": len(batch_history) + 1,
                                            "stage": "sequential",
                                            "codes": batch_codes,
                                            "liked_count": len(liked_set),
                                            "at": time.time()})
                                        next_state["sent_property_ids"] = list(dict.fromkeys(
                                            shown_before + batch_codes))
                                        next_state["rec_stage"] = stage_before_seq or "discovery"
                                        next_state["taste_profile"] = build_taste_profile(
                                            [], [], next_state["sent_property_ids"],
                                            batch_history, profile_before.get("events") or [], time.time())
                                    elif shown_before:
                                        end_content = SEQUENTIAL_EXHAUSTED_TEXT
                                    else:
                                        end_content = no_result_text or SEQUENTIAL_EXHAUSTED_TEXT
                                if batch:
                                    public = public_cards(batch)
                                    for card in public:
                                        card["liked"] = str(card.get("code")) in liked_set
                                    answer["cards"] = public
                                    answer["content"] = batch_note
                                    if batch_note:
                                        flow_events.append(event("delta", {"text": batch_note}))
                                    flow_events.append(event("cards", {"cards": answer["cards"]}))
                                    answer["buttons"] = served_buttons or [
                                        NEXT_PROPERTY_LABEL, "تغییر بودجه و متراژ", "تغییر منطقه"]
                                    flow_events.append(event("buttons", {"buttons": answer["buttons"]}))
                                elif end_content is not None:
                                    answer["content"] = end_content
                                    answer["buttons"] = ["تغییر بودجه و متراژ", "تغییر منطقه"]
                                    if next_state.get("selected_path") == "buy_sell" and not answers.get("sell_timing"):
                                        answer["buttons"].append("ادامه ثبت فروش")
                                    flow_events.extend((event("delta", {"text": end_content}),
                                                        event("buttons", {"buttons": answer["buttons"]})))
                                next_state["last_input_id"] = user_message.get("id")
                            await db_call("save_central_state", token, next_state["conversation_id"], next_state)
                            if result.get("delay_ms"):
                                remaining = result["delay_ms"] / 1000 - (time.monotonic() - flow_started)
                                if remaining > 0:
                                    await asyncio.sleep(remaining)
                            for flow_event in flow_events:
                                yield flow_event
                        if result.get("text"):
                            answer["buttons"] = result.get("buttons", [])
                            answer["content"] = result["text"]
                            yield event("delta", {"text": result["text"]})
                            yield event("buttons", {"buttons": answer["buttons"]})
                        elif result.get("buttons"):
                            answer["buttons"] = result.get("buttons", [])
                            yield event("buttons", {"buttons": answer["buttons"]})
                        parts = empty_stream()
                    else:
                        from apps.web.central_conversation import central_answer
                        parts = central_answer(sanitized, token, store())
                else:
                    parts = stream_answer(sanitized)
                async for part in parts:
                    if part.get("mode"):
                        yield event("mode", {"mode": part["mode"]})
                    if part.get("cards"):
                        answer["cards"] = public_cards(part["cards"])
                        yield event("cards", {"cards": answer["cards"]})
                    if part.get("text"):
                        answer["content"] += part["text"]
                        yield event("delta", {"text": part["text"]})
                        if time.monotonic() - saved > 0.25:
                            await db_call("save", token, messages, answer)
                            saved = time.monotonic()
            status = "complete"
        except (AIError, TimeoutError) as exc:
            status = "error"
            code = exc.code if isinstance(exc, AIError) else "timeout"
            logger.warning("ai_chat failure code=%s", code)
            yield event("error", {"message": "دریافت پاسخ کامل نشد. متن دریافت‌شده محفوظ است؛ دوباره تلاش کنید."})
        except asyncio.CancelledError:
            raise
        except Exception:
            status = "error"
            logger.exception("ai_chat internal failure")
            yield event("error", {"message": "خطای موقت در دریافت پاسخ؛ دوباره تلاش کنید."})
        finally:
            answer["status"] = status
            with anyio.CancelScope(shield=True):
                await db_call("save", token, messages, answer, True)
            logger.info(
                "ai_chat status=%s duration_ms=%d characters=%d",
                status,
                int((time.monotonic() - started) * 1000),
                len(answer["content"]),
            )
        yield event("done", {"status": status})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={**HEADERS, "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Story capability access endpoints (shared with CRM superadmin allowlist)
# ---------------------------------------------------------------------------
STORY_SESSION_COOKIE = "advisor24_story_session"
STORY_LINK_COOKIE = "advisor24_story_link"


def _story_engine():
    from core.db import engine as _e
    return _e


@router.get("/api/ai-chat/story/access")
async def story_access(request: Request):
    check_origin(request)
    await limit(request, "story-access", 120, 60)
    from ai_chat.core.ai_chat_story_access import ensure_schema, session_validate, story_design_for_phone
    eng = _story_engine()
    await run_in_threadpool(ensure_schema, eng)
    phone_q = str(request.query_params.get("phone") or "").strip()
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    now = int(time.time())
    if len(token) >= 20:
        sess = await run_in_threadpool(session_validate, eng, token, now)
        if sess is not None:
            return JSONResponse({"status": "authenticated", "scope": "story",
                                 "phone": sess["phone"], "bale_user_id": sess["bale_user_id"],
                                 "story_design": story_design_for_phone(sess["phone"]),
                                 "expires_at": sess["expires_at"]}, headers=HEADERS)
    # optional phone status
    if phone_q:
        from ai_chat.core.ai_chat_story_access import normalize_phone, allowlist_get
        phone = normalize_phone(phone_q)
        if not phone:
            return JSONResponse({"status": "invalid_phone"}, headers=HEADERS)
        row = await run_in_threadpool(allowlist_get, eng, phone)
        if row is None:
            return JSONResponse({"status": "not_allowed", "phone": phone}, headers=HEADERS)
        if not bool(row.get("enabled")):
            return JSONResponse({"status": "disabled", "phone": phone}, headers=HEADERS)
        if str(row.get("connection_status") or "") != "connected" or not row.get("bale_user_id"):
            return JSONResponse({"status": "needs_bale_connect", "phone": phone}, headers=HEADERS)
        return JSONResponse({"status": "allowed", "phone": phone}, headers=HEADERS)
    return JSONResponse({"status": "unauthenticated"}, headers=HEADERS)


async def _story_phone(request):
    from ai_chat.core.ai_chat_story_access import normalize_phone
    from cryptography.fernet import Fernet
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(403, "نشست معتبر لازم است.")
    token = await session(request, workspace, cookie)
    customer_id = await db_call("central_customer_id", token)
    if not customer_id:
        return ""

    def read_mobile():
        with store().connect() as db:
            row = db.execute(
                "SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                (workspace, customer_id),
            ).fetchone()
        if not row or not row[0]:
            return ""
        return normalize_phone(Fernet(AI_CHAT_CONTACT_ENCRYPTION_KEY).decrypt(row[0].encode()).decode())

    return await run_in_threadpool(read_mobile)


async def _require_story_phone(request, phone):
    if not phone or phone != await _story_phone(request):
        raise HTTPException(403, "شماره با حساب فعلی مطابقت ندارد.")


@router.get("/ai-chat/story/access/me")
@router.get("/ai-chat/organization/story/access/me")
@router.get("/api/ai-chat/story/access/me")
async def story_access_me(request: Request):
    check_origin(request)
    await limit(request, "story-access-me", 120, 60)
    phone = await _story_phone(request)
    if not phone:
        return JSONResponse({"status": "unregistered"}, headers=HEADERS)
    from ai_chat.core.ai_chat_story_access import allowlist_get, session_validate, story_design_for_phone
    eng = _story_engine()
    srow = await run_in_threadpool(allowlist_get, eng, phone)
    if srow is None:
        return JSONResponse({"status": "not_allowed", "phone": phone}, headers=HEADERS)
    if not bool(srow.get("enabled")):
        return JSONResponse({"status": "disabled", "phone": phone}, headers=HEADERS)
    if str(srow.get("connection_status") or "") != "connected" or not srow.get("bale_user_id"):
        return JSONResponse({"status": "needs_bale_connect", "phone": phone}, headers=HEADERS)
    # Eligible but ownership/session must be validated separately.
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    now = int(time.time())
    sess = None
    if len(token) >= 20:
        sess = await run_in_threadpool(session_validate, eng, token, now)
    if sess is not None and str(sess.get("phone") or "") == phone:
        remaining = int(sess["expires_at"]) - now
        response = JSONResponse({"status": "allowed", "phone": phone,
                                 "story_design": story_design_for_phone(phone),
                                 "expires_in": remaining}, headers=HEADERS)
        _set_story_cookie(response, request, token, remaining)
        return response
    return JSONResponse({"status": "verification_required", "phone": phone}, headers=HEADERS)


def _set_story_cookie(response, request, token, lifetime):
    response.set_cookie(STORY_SESSION_COOKIE, token, max_age=lifetime, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")


@router.post("/ai-chat/story/otp/request")
@router.post("/ai-chat/organization/story/otp/request")
@router.post("/api/ai-chat/story/otp/request")
async def story_otp_request(request: Request):
    check_origin(request)
    await limit(request, "story-otp-request", 30, 60)
    ip = request.client.host if request.client else "unknown"
    try:
        data = await request.json()
    except Exception:
        data = {}
    phone_raw = str((data or {}).get("phone") or "")
    from ai_chat.core.ai_chat_story_access import normalize_phone, allowlist_get, otp_request_allowed, otp_create
    phone = normalize_phone(phone_raw)
    if not phone:
        raise HTTPException(422, "شمارهٔ موبایل معتبر نیست.")
    await _require_story_phone(request, phone)
    eng = _story_engine()
    from ai_chat.core.ai_chat_story_access import ensure_schema
    await run_in_threadpool(ensure_schema, eng)
    row = await run_in_threadpool(allowlist_get, eng, phone)
    if row is None or not bool(row.get("enabled")):
        raise HTTPException(403, "این شماره مجاز نیست.")
    if str(row.get("connection_status") or "") != "connected" or not row.get("bale_user_id"):
        return JSONResponse({"status": "needs_bale_connect"}, headers=HEADERS)
    bale_user_id = str(row.get("bale_user_id") or "")
    ok, reason = await run_in_threadpool(otp_request_allowed, eng, phone, ip, int(time.time()))
    if not ok and reason == "resend_cooldown":
        return JSONResponse({"status": "pending"}, headers=HEADERS)
    if not ok:
        raise HTTPException(429, "درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کنید.")
    code = await run_in_threadpool(otp_create, eng, phone, bale_user_id, ip, int(time.time()))
    # Send the OTP via Bale with a hard deadline. The OTP is already stored,
    # so a slow Bale call must never block the HTTP response into a 504.
    try:
        from core.bale import default_client_factory

        def _resolve_token():
            token = None
            try:
                from core.db import session_scope as _sc
                from ai_chat.core.ai_chat_crm_bale_link import resolve_reporter_token as _rrt
                with _sc() as _db:
                    token = _rrt(None, _db)
            except Exception:
                token = None
            if not token:
                token = os.getenv("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN")
            return token

        token = await asyncio.wait_for(run_in_threadpool(_resolve_token), timeout=4)
        if not token:
            raise RuntimeError("Missing story reporter")
        if token and bale_user_id:
            client = default_client_factory(token)
            try:
                await asyncio.wait_for(
                    client.send_message(str(row.get("bale_chat_id") or bale_user_id), f"کد تأیید شما برای ساخت استوری: {code}\nاعتبار: ۳ دقیقه"),
                    timeout=8,
                )
            finally:
                try:
                    await asyncio.wait_for(client.aclose(), timeout=3)
                except Exception:
                    pass
    except Exception:
        logger.warning("story otp bale delivery failed", exc_info=False)
        raise HTTPException(503, "ارسال کد به بله ناموفق بود. یک دقیقه دیگر تلاش کنید.") from None
    return JSONResponse({"status": "otp_sent", "phone": phone, "expires_in": 180,
                         "resend_in": 60}, headers=HEADERS)


@router.post("/ai-chat/story/otp/verify")
@router.post("/ai-chat/organization/story/otp/verify")
@router.post("/api/ai-chat/story/otp/verify")
async def story_otp_verify(request: Request):
    check_origin(request)
    await limit(request, "story-otp-verify", 20, 60)
    ip = request.client.host if request.client else "unknown"
    try:
        data = await request.json()
    except Exception:
        data = {}
    phone = str((data or {}).get("phone") or "")
    code = str((data or {}).get("code") or "")
    from ai_chat.core.ai_chat_story_access import SESSION_TTL, normalize_phone, otp_verify
    phone_n = normalize_phone(phone)
    if not phone_n:
        raise HTTPException(422, "شمارهٔ موبایل معتبر نیست.")
    await _require_story_phone(request, phone_n)
    eng = _story_engine()
    from ai_chat.core.ai_chat_story_access import ensure_schema
    await run_in_threadpool(ensure_schema, eng)
    raw = await run_in_threadpool(otp_verify, eng, phone_n, code, ip, int(time.time()))
    if not raw:
        raise HTTPException(401, "کد اشتباه یا منقضی است.")
    response = JSONResponse({"status": "authenticated", "scope": "story",
                             "expires_in": SESSION_TTL}, headers=HEADERS)
    _set_story_cookie(response, request, raw, SESSION_TTL)
    return response


@router.post("/ai-chat/logout")
@router.post("/ai-chat/organization/logout")
async def chat_logout(request: Request):
    check_origin(request)
    workspace, path, cookie = await service_context(request)
    response = JSONResponse({"ok": True}, headers=HEADERS)
    if request.cookies.get(STORY_SESSION_COOKIE):
        response = await story_session_logout(request)
    token = request.cookies.get(cookie, "")
    if len(token) == 43:
        try:
            await db_call("delete", token, workspace)
        except ChatConflict:
            pass
    for name in (cookie, VISITOR_COOKIE, CAMPAIGN_COOKIE, STORY_LINK_COOKIE):
        for scope in ("/ai-chat", "/ai-chat/organization"):
            response.delete_cookie(name, path=scope)
    return response


@router.post("/ai-chat/story/session/logout")
@router.post("/ai-chat/organization/story/session/logout")
@router.post("/api/ai-chat/story/session/logout")
async def story_session_logout(request: Request):
    check_origin(request)
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    eng = _story_engine()
    from ai_chat.core.ai_chat_story_access import ensure_schema, session_logout
    await run_in_threadpool(ensure_schema, eng)
    await run_in_threadpool(session_logout, eng, token)
    response = JSONResponse({"ok": True}, headers=HEADERS)
    response.delete_cookie(STORY_SESSION_COOKIE, path="/ai-chat")
    return response


_story_photo_slot = asyncio.Lock()


def _prepare_story_photo(raw, remove, enhance):
    import io
    import subprocess
    import sys
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as image:
        if image.width * image.height > 16_000_000:
            return None
    worker = Path(__file__).resolve().parents[1] / "core/story_photo/worker.py"
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    deps = Path("/opt/advisor24/production/shared/story-cv-v1")
    if deps.is_dir():
        env["PYTHONPATH"] = str(deps)
    job = subprocess.run(
        [sys.executable, str(worker), str(int(remove)), str(int(enhance))],
        input=raw, capture_output=True, timeout=8, env=env,
    )
    if job.returncode == 2:
        return None
    if job.returncode or not job.stdout[1:].startswith(b"\x89PNG"):
        raise RuntimeError("story worker failed")
    return job.stdout


@router.post("/ai-chat/story/photo")
async def story_photo(request: Request, src: str, remove: bool, enhance: bool):
    check_origin(request)
    await limit(request, "story-photo", 12, 60)
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    eng = _story_engine()
    from ai_chat.core.ai_chat_story_access import ensure_schema, session_validate
    await run_in_threadpool(ensure_schema, eng)
    now = int(time.time())
    sess = await run_in_threadpool(session_validate, eng, token, now)
    if sess is None:
        raise HTTPException(401, "نشست منقضی شده؛ دوباره وارد شوید.")
    await _require_story_phone(request, sess["phone"])
    private = {"Cache-Control": "private, no-store"}
    if not (remove or enhance):
        return Response(status_code=204, headers=private)
    original = await ai_chat_media(src, w="story")
    try:
        await asyncio.wait_for(_story_photo_slot.acquire(), timeout=6)
    except asyncio.TimeoutError:
        return Response(status_code=503, headers={**private, "Retry-After": "2"})
    try:
        try:
            output = await run_in_threadpool(_prepare_story_photo, original.body, remove, enhance)
        except Exception:
            logger.exception("story photo unavailable")
            return Response(status_code=503, headers=private)
    finally:
        _story_photo_slot.release()
    if not output:
        return Response(status_code=204, headers=private)
    private["X-Story-Removed"] = str(output[0])
    return Response(output[1:], media_type="image/png", headers=private)


@router.post("/ai-chat/story/events")
@router.post("/ai-chat/organization/story/events")
@router.post("/api/ai-chat/story/events")
async def story_event(request: Request):
    check_origin(request)
    await limit(request, "story-event", 60, 60)
    ip = request.client.host if request.client else "unknown"
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    eng = _story_engine()
    from ai_chat.core.ai_chat_story_access import ensure_schema, session_validate, record_event
    await run_in_threadpool(ensure_schema, eng)
    now = int(time.time())
    sess = await run_in_threadpool(session_validate, eng, token, now)
    if sess is None:
        raise HTTPException(401, "نشست منقضی شده؛ دوباره وارد شوید.")
    await _require_story_phone(request, sess["phone"])
    try:
        data = await request.json()
    except Exception:
        data = {}
    property_code = str((data or {}).get("property_code") or "")
    action = str((data or {}).get("action") or "story_create")
    result = str((data or {}).get("result") or "success")
    await run_in_threadpool(record_event, eng, sess["phone"], sess["bale_user_id"],
                            property_code, action, result, ip, now)
    return JSONResponse({"ok": True}, headers=HEADERS)


@router.post("/ai-chat/story-links")
@router.post("/ai-chat/organization/story-links")
@router.post("/api/ai-chat/story-links")
async def story_link_create(request: Request):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    await limit(request, "story-link-create", 30, 60)
    try:
        data = await request.json()
    except Exception:
        data = {}
    primary_code = str((data or {}).get("primary_code") or "").strip()
    if not re.fullmatch(r"[0-9]{1,32}", primary_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    link_type = str((data or {}).get("link_type") or "normal").strip()
    if link_type not in {"normal", "similar", "single"}:
        link_type = "normal"
    description = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "",
                         str((data or {}).get("description") or "")).strip()[:600]
    similar_codes = (data or {}).get("similar_codes") or []
    if not isinstance(similar_codes, list):
        similar_codes = []
    similar_codes = [str(x).strip() for x in similar_codes if re.fullmatch(r"[0-9]{1,32}", str(x).strip())]
    # de-dupe preserving order, exclude primary
    deduped = []
    for c in similar_codes:
        if c == primary_code or c in deduped:
            continue
        deduped.append(c)
    similar_codes = deduped
    if len(similar_codes) > 20:
        raise HTTPException(422, "حداکثر ۲۰ فایل مشابه مجاز است.")
    if link_type == "similar" and not similar_codes:
        raise HTTPException(422, "حداقل یک فایل مشابه لازم است.")
    if link_type == "single":
        similar_codes = []
    # auth
    from ai_chat.core.ai_chat_story_access import ensure_schema, normalize_phone, allowlist_get, session_validate
    eng = _story_engine()
    await run_in_threadpool(ensure_schema, eng)
    token = request.cookies.get(STORY_SESSION_COOKIE, "")
    sess = None
    if len(token) >= 20:
        sess = await run_in_threadpool(session_validate, eng, token, int(time.time()))
    if not sess:
        raise HTTPException(403, "دسترسی استوری لازم است.")
    phone = str(sess.get("phone") or "")
    srow = await run_in_threadpool(allowlist_get, eng, phone)
    if srow is None or not bool(srow.get("enabled")):
        raise HTTPException(403, "دسترسی استوری لازم است.")
    if str(srow.get("connection_status") or "") != "connected" or not srow.get("bale_user_id"):
        raise HTTPException(403, "دسترسی استوری لازم است.")
    await _require_story_phone(request, phone)
    creator_id = str(sess.get("bale_user_id") or phone)
    from ai_chat.core.ai_chat_story_links import create_link
    link_id = await run_in_threadpool(create_link, eng, creator_id, primary_code, link_type, similar_codes, description)
    return JSONResponse({"ok": True, "link_id": link_id, "url": "/ai-chat?story=" + link_id}, headers=HEADERS)


@router.get("/ai-chat/s/{link_id}", include_in_schema=False)
async def story_link_page(request: Request, link_id: str):
    await service_context(request)
    await limit(request, "story-page", 240, 60)
    response = pwa.shell(
        "chat",
        headers={
            **HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; worker-src 'self'; manifest-src 'self'; script-src 'self' 'sha256-JbHrOcHr9PdhRcqha9v4t0XICcr5NXCFuk81URXREv0='; style-src 'self' 'unsafe-inline'; font-src 'self'; media-src 'self'; "
                "connect-src 'self'; img-src 'self' data: https://cdn.obizim.ir; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
        },
    )
    response.set_cookie(STORY_LINK_COOKIE, link_id, max_age=30 * TTL, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/ai-chat")
    return response


@router.get("/ai-chat/story-links/{link_id}")
async def story_link_data(request: Request, link_id: str):
    check_origin(request)
    await limit(request, "story-link-data", 120, 60)
    workspace, _, _cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", link_id):
        raise HTTPException(422, "لینک معتبر نیست.")
    from ai_chat.core.ai_chat_story_links import get_link
    link = await run_in_threadpool(get_link, _story_engine(), link_id)
    if not link or link.get("status") != "active":
        raise HTTPException(404, "لینک یافت نشد.")
    # load primary payload
    cached = _property_details_cache.get(link["primary_code"])
    if cached and cached[0] > time.time():
        payload = cached[1]
    else:
        payload = await run_in_threadpool(_load_property_details_sync, link["primary_code"])
        if payload and payload.get("publication_state") == "published":
            _property_details_cache[link["primary_code"]] = (time.time() + _PROPERTY_DETAILS_TTL, payload)
    expired = (not payload) or payload.get("publication_state") == "unpublished"
    similar_codes = link["similar_codes"] if link["link_type"] == "similar" else []
    # Gate similar codes behind contact registration.
    token = request.cookies.get(COOKIE, "") or request.cookies.get("advisor24_org_chat_session", "")
    contact_required = True
    if len(token) == 43:
        try:
            status = await db_call("contact_status", token, workspace)
            contact_required = bool(status.get("contact_required"))
        except Exception:
            contact_required = True
    if contact_required:
        similar_codes = []
    if expired:
        return JSONResponse({
            "ok": True,
            "link_id": link["link_id"],
            "link_type": link["link_type"],
            "primary_code": link["primary_code"],
            "similar_codes": similar_codes,
            "description": link.get("description", ""),
            "card": None,
            "expired": True,
        }, headers=HEADERS)
    return JSONResponse({
        "ok": True,
        "link_id": link["link_id"],
        "link_type": link["link_type"],
        "primary_code": link["primary_code"],
        "similar_codes": similar_codes,
        "description": link.get("description", ""),
        "card": payload,
        "expired": False,
    }, headers=HEADERS)
