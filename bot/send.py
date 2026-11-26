"""One property-delivery boundary. Callers own context/actions, not transport.

No implicit retry after uncertain delivery, no album-to-single-photo replay.
Scheduled text-ledger publishing deliberately remains outside this boundary.
"""
from __future__ import annotations

import asyncio
import os
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from baleRobot import APIError, InputFile, InputMediaPhoto, TooManyRequests

from .constants import MAX_PROPERTY_PHOTOS
from .formatting import format_property_local, format_share_template, normalize_property_message
from . import images as image_tools
from .share_api import fetch_share_template

_client = None
_limits = weakref.WeakKeyDictionary()
ALBUM_CAPTION_LIMIT = max(1, min(4096, int(os.getenv("PROPERTY_ALBUM_CAPTION_LIMIT", "1024"))))
UPLOAD_TIMEOUT = 45.0
MAX_PENDING_SENDS = 16


@dataclass(frozen=True)
class DeliveryResult:
    status: str  # sent, partial, rejected, uncertain, unavailable, busy
    code: str
    mode: str = "text"
    message_ids: tuple[str, ...] = ()
    photo_count: int = 0
    error: str | None = None
    retry_after: float | None = None
    warnings: tuple[str, ...] = ()
    media_message_ids: tuple[str, ...] = ()
    text_message_ids: tuple[str, ...] = ()
    followup_text: str = ""
    text_complete: bool = True
    content_text: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "sent"


@dataclass
class _LoopBudget:
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    preparation: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    source: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    pending: int = 0


def set_client(client):
    global _client
    _client = client


def get_client():
    return _client


async def send_text(chat_id, text, **kwargs):
    if _client is None:
        return None
    try:
        return await _client.send_message(chat_id, text, **kwargs)
    except asyncio.CancelledError:
        raise
    except APIError as exc:
        # Bale returns the validation reason in ``description``.  The old log
        # only emitted ``BadRequest`` and made payload debugging impossible.
        # Keep this useful without logging chat text, tokens, cookies, or URLs.
        from core.app_logging import record_log, redact_log_value
        description = redact_log_value(getattr(exc, "description", ""), 240).replace("\r", " ").replace("\n", " ")
        markup = kwargs.get("reply_markup")
        shape = type(markup).__name__ if markup is not None else "none"
        if markup is not None and hasattr(markup, "inline_keyboard"):
            kinds = []
            for row in (getattr(markup, "inline_keyboard", None) or []):
                for button in row:
                    kinds.append(
                        "web_app" if getattr(button, "web_app", None) else
                        "callback_data" if getattr(button, "callback_data", None) is not None else
                        "url" if getattr(button, "url", None) else "other"
                    )
            shape += ":" + ",".join(kinds)
        print(f"[SEND] Bale API failed code={getattr(exc, 'error_code', None)} "
              f"description={description or '<empty>'!r} markup={shape}")
        record_log(level="ERROR", category="bale.outbound", component="bot.send",
                   bot_id=os.getenv("BOT_RUNTIME_ID"), message="ارسال پیام به بله ناموفق شد",
                   technical_detail=f"{type(exc).__name__} code={getattr(exc, 'error_code', None)} {description[:240]} markup={shape}",
                   error_type=type(exc).__name__, queued=True)
        return None
    except Exception as exc:
        markup = kwargs.get("reply_markup")
        print(f"[SEND] text failed: {type(exc).__name__} "
              f"markup={type(markup).__name__ if markup is not None else 'none'}")
        from core.app_logging import record_log
        record_log(level="ERROR", category="bale.outbound", component="bot.send",
                   bot_id=os.getenv("BOT_RUNTIME_ID"), message="ارسال پیام به بله ناموفق شد",
                   technical_detail=f"{type(exc).__name__} markup={type(markup).__name__ if markup is not None else 'none'}",
                   error_type=type(exc).__name__, queued=True)
        return None


async def send_photo(chat_id, photo: InputFile, *, caption: str | None = None, **kwargs):
    """Send one uploaded photo without retrying uncertain provider failures.

    This is intentionally a small transport boundary for share cards.  The
    caller supplies an in-memory ``InputFile`` and a caption; no local path,
    URL, token, or user payload is logged here.
    """
    if _client is None:
        return None
    try:
        call_kwargs = dict(kwargs)
        if caption is not None:
            call_kwargs["caption"] = caption
        return await _request(lambda: _client.send_photo(chat_id, photo, **call_kwargs))
    except asyncio.CancelledError:
        raise
    except APIError as exc:
        from core.app_logging import record_log, redact_log_value
        description = redact_log_value(getattr(exc, "description", ""), 240).replace("\r", " ").replace("\n", " ")
        record_log(
            level="ERROR", category="bale.outbound", component="bot.send",
            bot_id=os.getenv("BOT_RUNTIME_ID"), message="ارسال تصویر به بله ناموفق شد",
            technical_detail=f"{type(exc).__name__} code={getattr(exc, 'error_code', None)} {description}",
            error_type=type(exc).__name__, queued=True,
        )
        return None
    except Exception as exc:
        from core.app_logging import record_log
        record_log(
            level="ERROR", category="bale.outbound", component="bot.send",
            bot_id=os.getenv("BOT_RUNTIME_ID"), message="ارسال تصویر به بله ناموفق شد",
            technical_detail=type(exc).__name__, error_type=type(exc).__name__, queued=True,
        )
        return None


async def typing(chat_id, delay=1.0):
    if _client is not None:
        try:
            await _client.send_chat_action(chat_id, "typing")
        except Exception:
            pass
    await asyncio.sleep(delay)


def _length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _chunks(text: str, limit: int = 4096) -> list[str]:
    # Preserve every character, including astral characters and critical fields.
    result, current, size = [], [], 0
    for char in text:
        width = 2 if ord(char) > 65535 else 1
        if size + width > limit:
            result.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += width
    if current:
        result.append("".join(current))
    return result


def _message_ids(messages: Any) -> tuple[str, ...]:
    values = messages if isinstance(messages, (list, tuple)) else [messages]
    result = []
    for value in values:
        mid = (value.get("message_id") or value.get("id")) if isinstance(value, dict) else (
            getattr(value, "message_id", None) or getattr(value, "id", None))
        if mid is not None:
            result.append(str(mid))
    return tuple(result)


async def _request(call):
    # SDK must have auto_retry=False (bot/main.py). Only an explicit 429
    # rejection is safe to replay here. Never replay network/5xx uncertainty.
    for attempt in range(2):
        try:
            return await asyncio.wait_for(call(), timeout=UPLOAD_TIMEOUT)
        except TooManyRequests as exc:
            delay = float(exc.retry_after or 1)
            if attempt or not 0 <= delay <= 2:
                raise
            await asyncio.sleep(delay)
        except Exception:
            raise


async def _background(pool, slots, function, *args, timeout=None):
    # Bound actual thread work, including work whose customer stopped waiting.
    # A timeout/cancellation never frees an executor slot prematurely.
    async def run():
        await slots.acquire()
        try:
            future = asyncio.get_running_loop().run_in_executor(pool, function, *args)
        except Exception:
            slots.release()
            raise
        def finished(done):
            slots.release()
            if not done.cancelled():
                done.exception()  # Retrieve late errors after the caller left.
        future.add_done_callback(finished)
        return await asyncio.shield(future)
    return await asyncio.wait_for(run(), timeout=timeout)


async def deliver_property_media(client, chat_id, code: str, text: str,
                                 uploads: list[InputFile], *, reply_markup=None,
                                 actions_text: str | None = None) -> DeliveryResult:
    """Shared Bale transport, independent of selection/gallery/business flows.

    Prepared uploads only; exactly one album for 2..MAX_PROPERTY_PHOTOS.
    Inline controls go on one follow-up, never on sendMediaGroup.
    """
    uploads = uploads[:MAX_PROPERTY_PHOTOS]
    count = len(uploads)
    mode = "album" if count > 1 else "photo" if count else "text"
    ids, media_ids, text_ids, warnings = [], [], [], []
    accepted = False
    followup = ""
    pending_followup = ""
    completed_followup_chunks = 0
    try:
        caption_limit = ALBUM_CAPTION_LIMIT if count > 1 else 4096
        spill = bool(count and _length(text) > caption_limit)
        caption = None if spill else text
        if count > 1:
            media = [InputMediaPhoto(upload, caption=caption if index == 0 else None)
                     for index, upload in enumerate(uploads)]
            response = await _request(lambda: client.send_media_group(chat_id, media))
            accepted = True
            media_ids.extend(_message_ids(response))
            ids.extend(media_ids)
            # Do not replay even a partial/malformed provider response.
            if not isinstance(response, (tuple, list)) or len(response) != count:
                return DeliveryResult("uncertain", code, mode, tuple(ids), count, "incomplete_album_response",
                                      media_message_ids=tuple(media_ids), content_text=text,
                                      text_complete=False)
        elif count:
            kwargs = {"caption": caption}
            if reply_markup is not None and not spill and actions_text is None:
                kwargs["reply_markup"] = reply_markup
            response = await _request(lambda: client.send_photo(chat_id, uploads[0], **kwargs))
            accepted = True
            media_ids.extend(_message_ids(response))
            ids.extend(media_ids)
        # Combine overflow text and controls. No duplicated full caption.
        followup = text if not count or spill else ""
        if reply_markup is not None and (count != 1 or spill or actions_text is not None):
            followup += ("\n\n" if followup else "") + (actions_text or "اقدام برای این ملک")
        elif actions_text:
            followup += ("\n\n" if followup else "") + actions_text
        chunks = _chunks(followup)
        pending_followup = followup
        for index, chunk in enumerate(chunks):
            kwargs = {"reply_markup": reply_markup} if reply_markup is not None and index == len(chunks) - 1 else {}
            response = await _request(lambda chunk=chunk, kwargs=kwargs: client.send_message(chat_id, chunk, **kwargs))
            accepted = True
            received = _message_ids(response)
            text_ids.extend(received)
            ids.extend(received)
            completed_followup_chunks = index + 1
            pending_followup = "\n".join(chunks[completed_followup_chunks:])
        if not ids:
            warnings.append("provider_message_ids_unavailable")
        return DeliveryResult("sent", code, mode, tuple(ids), count, warnings=tuple(warnings),
                              media_message_ids=tuple(media_ids), text_message_ids=tuple(text_ids),
                              followup_text=followup, text_complete=True, content_text=text)
    except asyncio.CancelledError:
        # Cancellation may occur after provider acceptance. Propagate so caller
        # stops its session; never initiate fallback traffic while disconnecting.
        raise
    except TooManyRequests as exc:
        return DeliveryResult("partial" if accepted else "rejected", code, mode, tuple(ids), count,
                              "rate_limited", float(exc.retry_after or 1),
                              media_message_ids=tuple(media_ids), text_message_ids=tuple(text_ids),
                              followup_text=pending_followup,
                              text_complete=completed_followup_chunks >= len(_chunks(followup)),
                              content_text=text)
    except APIError as exc:
        state = "uncertain" if (exc.error_code or 0) >= 500 else "partial" if accepted else "rejected"
        return DeliveryResult(state, code, mode, tuple(ids), count, f"bale_api_{exc.error_code}",
                              media_message_ids=tuple(media_ids), text_message_ids=tuple(text_ids),
                              followup_text=pending_followup,
                              text_complete=completed_followup_chunks >= len(_chunks(followup)),
                              content_text=text)
    except Exception as exc:
        return DeliveryResult("uncertain", code, mode, tuple(ids), count, type(exc).__name__,
                              media_message_ids=tuple(media_ids), text_message_ids=tuple(text_ids),
                              followup_text=pending_followup,
                              text_complete=completed_followup_chunks >= len(_chunks(followup)),
                              content_text=text)


def _prepare_uploads(prop: dict, max_photos: int) -> list[InputFile]:
    paths, directory = image_tools.download_property_images_sync(prop, max_photos=max_photos)
    try:
        # SDK InputFile eagerly reads files; do that off the event loop too.
        uploads = []
        for path in paths[:max_photos]:
            content = Path(path).read_bytes()
            suffix = "png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "jpg"
            uploads.append(InputFile(content, filename=f"property.{suffix}"))
        return uploads
    finally:
        image_tools.cleanup_dir(directory)


def _fetch_gallery(code: str, source: dict | None, refresh: bool):
    from .api_client import fetch_images_by_code
    if refresh:
        return fetch_images_by_code(code, True, source, True, force_refresh=True)
    return fetch_images_by_code(code, True, source, True)


async def send_property(prop, chat_id, header=None, *, caption=None, reply_markup=None,
                        actions_text=None, resolve_gallery=True, max_photos=MAX_PROPERTY_PHOTOS,
                        client=None, refresh_gallery=False):
    """Compatible facade for all ordinary listing flows; structured outcome.

    ``caption`` + ``resolve_gallery=False`` preserves specialized comparison
    cards. Source identity is frozen locally before background preparation.
    """
    client, code = client or _client, str(prop.get("code") or "?")
    if client is None:
        return DeliveryResult("unavailable", code, error="client_unavailable")
    loop = asyncio.get_running_loop()
    budget = _limits.setdefault(loop, _LoopBudget())
    if budget.pending >= MAX_PENDING_SENDS:
        return DeliveryResult("busy", code, error="delivery_backpressure")
    budget.pending += 1
    try:
        async with budget.semaphore:
            value = dict(prop)
            value["__source_config"] = dict(prop.get("__source_config") or {})
            warnings = []
            text = caption
            if text is None:
                try:
                    template = await _background(image_tools.get_executor(), budget.source,
                        fetch_share_template, code, True, value.get("__source_config"), timeout=15)
                except Exception:
                    template = None
                    warnings.append("share_unavailable")
                text = format_share_template(template, code, value) if template else format_property_local(value)
                text = normalize_property_message(f"{header}\n{text}" if header else text)
            if resolve_gallery and not value.get("template_only"):
                try:
                    response = await _background(image_tools.get_executor(), budget.source,
                        _fetch_gallery, code, value.get("__source_config"), refresh_gallery, timeout=18)
                    gallery, status = response if isinstance(response, tuple) else (response, "ok")
                    if status == "error":
                        warnings.append("gallery_unavailable")
                    if gallery:
                        # Full gallery replaces the summary, never another code.
                        value["images"] = gallery
                except Exception:
                    warnings.append("gallery_unavailable")
            uploads = []
            if not value.get("template_only") and max_photos > 0:
                try:
                    uploads = await _background(image_tools.get_preparation_executor(), budget.preparation,
                        _prepare_uploads, value, min(MAX_PROPERTY_PHOTOS, max_photos), timeout=25)
                except Exception:
                    warnings.append("media_preparation_failed")
            if not uploads and ("gallery_unavailable" in warnings or value.get("gallery_source_unavailable")):
                text += "\n\n⚠️ عکس‌های این آگهی موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کن."
            result = await deliver_property_media(client, chat_id, code, text, uploads,
                                reply_markup=reply_markup, actions_text=actions_text)
            if warnings:
                from dataclasses import replace
                result = replace(result, warnings=result.warnings + tuple(warnings))
            return result
    finally:
        budget.pending -= 1
