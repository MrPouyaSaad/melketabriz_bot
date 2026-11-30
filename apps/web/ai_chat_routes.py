"""Public, anonymous chat routes, independent of bot/auth/property services."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from functools import lru_cache
from pathlib import Path

import anyio
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from core.ai_provider import AIError
from core.ai_chat_provider import stream_answer
from core.ai_chat_store import ChatConflict, ChatLimit, ChatStore, TTL

router = APIRouter()
ROOT = Path(__file__).resolve().parent
COOKIE = "advisor24_ai_session"
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
logger = logging.getLogger("advisor24.ai_chat")


@lru_cache(maxsize=1)
def store():
    return ChatStore(os.getenv("AI_CHAT_DB_PATH", str(ROOT.parents[1] / "runtime_data" / "ai_chat.sqlite3")))


async def db_call(method, *args):
    return await run_in_threadpool(lambda: getattr(store(), method)(*args))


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


async def session(request):
    token = request.cookies.get(COOKIE, "")
    if len(token) != 43 or not await db_call("read", token):
        raise HTTPException(401, "نشست منقضی شده؛ صفحه را تازه کنید.")
    return token


@router.get("/ai-chat", include_in_schema=False)
async def page():
    return FileResponse(ROOT / "templates" / "ai_chat.html", headers={**HEADERS,
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})


@router.get("/ai-chat/session")
async def get_session(request: Request):
    check_origin(request)
    await limit(request, "read", 180, 60)
    token = request.cookies.get(COOKIE, "")
    state = await db_call("read", token) if len(token) == 43 else None
    created = state is None
    if created:
        await limit(request, "session", 20, 3600)
        try:
            token = await db_call("create")
        except ChatLimit:
            raise HTTPException(503, "ظرفیت موقتاً تکمیل است.") from None
        state = {"messages": [], "active": False}
    response = JSONResponse(state, headers=HEADERS)
    if created:
        response.set_cookie(COOKIE, token, max_age=TTL, httponly=True, secure=request.url.scheme == "https",
                            samesite="strict", path="/ai-chat")
    return response


@router.delete("/ai-chat/session")
async def new_session(request: Request):
    check_origin(request)
    await limit(request, "reset", 20, 3600)
    token = await session(request)
    await db_call("delete", token)
    response = JSONResponse({"ok": True}, headers=HEADERS)
    response.delete_cookie(COOKIE, path="/ai-chat")
    return response


def event(kind, value):
    return "event: " + kind + "\ndata: " + json.dumps(value, ensure_ascii=False) + "\n\n"


@router.post("/ai-chat/messages")
async def message(request: Request):
    check_origin(request)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "قالب درخواست معتبر نیست.")
    token = await session(request)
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
        messages, history, answer = await db_call("begin", token, text, retry)
    except ChatLimit:
        raise HTTPException(429, "سقف استفاده امروز تکمیل شده است.") from None
    except ChatConflict:
        raise HTTPException(409, "یک پاسخ در حال تولید است یا گفت‌وگو تغییر کرده؛ صفحه را تازه کنید.") from None

    async def generate():
        started, saved = time.monotonic(), 0.0
        status = "interrupted"
        try:
            yield event("start", {"messages": messages})
            async with asyncio.timeout(90):
                async for part in stream_answer(history):
                    if part.get("mode"):
                        yield event("mode", {"mode": part["mode"]})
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
            logger.info("ai_chat status=%s duration_ms=%d characters=%d", status,
                        int((time.monotonic() - started) * 1000), len(answer["content"]))
        yield event("done", {"status": status})

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={**HEADERS, "X-Accel-Buffering": "no"})
