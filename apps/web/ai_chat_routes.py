"""Public, anonymous chat routes, independent of bot/auth/property services."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from functools import lru_cache
from pathlib import Path

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from cryptography.fernet import Fernet
from core.settings import AI_CHAT_CONTACT_ENCRYPTION_KEY, AI_CHAT_CONTACT_INDEX_KEY

from core.ai_chat_provider import AIError, stream_answer
from core.ai_chat_store import (
    CENTRAL_WORKSPACE,
    ChatConflict,
    ChatLimit,
    ChatStore,
    TTL,
    central_available,
)

router = APIRouter()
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
    "build_type",
    "doc_type",
    "unverified",
    "images",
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
    """Return at most three cards with only the public, display-safe fields."""
    result = []
    for card in (cards or [])[:3]:
        if not isinstance(card, dict):
            continue
        clean = {key: card[key] for key in CARD_PUBLIC_FIELDS if key in card}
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
        raise HTTPException(429, "درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کنید.", headers={"Retry-After": "60"}) from None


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
    is_public_root = path == "/ai-chat" or (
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
        from core.ai_chat_crm import ChatCRM, CRMError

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
        raise HTTPException(401, "نشست منقضی شده؛ صفحه را تازه کنید.")
    return token


@router.get("/ai-chat/organization", include_in_schema=False)
@router.get("/ai-chat/s/{public_key}", include_in_schema=False)
@router.get("/ai-chat", include_in_schema=False)
async def page(request: Request):
    await service_context(request)
    return FileResponse(
        ROOT / "templates" / "ai_chat.html",
        headers={
            **HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                "connect-src 'self'; img-src 'self' data: https://cdn.obizim.ir; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
        },
    )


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
    if workspace == CENTRAL_WORKSPACE and state is not None:
        state = {**state, "contact_required": (await db_call("contact_status", token, workspace))["contact_required"]}
    response = JSONResponse(state, headers=HEADERS)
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
        raise HTTPException(422, "نام یا شمارهٔ موبایل معتبر نیست.") from None
    from core.ai_chat_crm import CRMError
    try:
        result = await db_call("register_contact", token, workspace, name, mobile,
                               encryption_key=AI_CHAT_CONTACT_ENCRYPTION_KEY.encode(),
                               index_key=AI_CHAT_CONTACT_INDEX_KEY.encode())
    except CRMError as exc:
        if exc.detail["code"] in {"invalid_contact", "invalid_name"}:
            raise HTTPException(422, "نام یا شمارهٔ موبایل معتبر نیست.") from None
        raise HTTPException(409, "اطلاعات تماس برای این نشست قابل ثبت نیست.") from None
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


@router.post("/ai-chat/organization/cards/{property_code}/like")
async def like_organization_card(request: Request, property_code: str):
    check_origin(request)
    workspace, _, cookie = await service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404, "AI Chat unavailable")
    if not re.fullmatch(r"[0-9]{1,32}", property_code):
        raise HTTPException(422, "کد فایل معتبر نیست.")
    token = await session(request, workspace, cookie)
    try:
        result = await db_call("like_property", token, workspace, property_code)
    except ChatConflict:
        raise HTTPException(409, "فایل در این گفت‌وگو ثبت نشده است") from None
    return JSONResponse(result, headers=HEADERS)


def event(kind, value):
    return "event: " + kind + "\ndata: " + json.dumps(value, ensure_ascii=False) + "\n\n"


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
        if not isinstance(data, dict) or set(data) - {"message", "retry"}:
            raise ValueError()
        text, retry = data.get("message", ""), data.get("retry", "")
        if not isinstance(text, str) or not isinstance(retry, str) or len(text) > 4000 or len(retry) > 24:
            raise ValueError()
        text = text.strip()
        if bool(text) == bool(retry):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "پیام باید بین ۱ تا ۴۰۰۰ نویسه باشد.") from None
    await limit(request, "send-minute", 6, 60)
    await limit(request, "send-day", 80, 86400)
    try:
        await db_call("quota", "session:" + ChatStore.digest(token), 40, 86400)
        await db_call("quota", "global-day", 1000, 86400)
        messages, history, answer = await db_call("begin", token, text, retry, workspace)
    except ChatLimit:
        raise HTTPException(429, "سقف استفاده امروز تکمیل شده است.") from None
    except ChatConflict as exc:
        if str(exc) == "contact_required":
            raise HTTPException(403, "ابتدا نام و شمارهٔ موبایل را ثبت کنید.") from None
        raise HTTPException(409, "یک پاسخ در حال تولید است یا گفت‌وگو تغییر کرده؛ صفحه را تازه کنید.") from None

    answer.setdefault("cards", [])

    async def generate():
        started, saved = time.monotonic(), 0.0
        status = "interrupted"
        try:
            yield event("start", {"messages": messages})
            async with asyncio.timeout(90):
                sanitized = provider_history(history)
                if workspace == CENTRAL_WORKSPACE:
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
            logger.error("ai_chat internal failure")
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
