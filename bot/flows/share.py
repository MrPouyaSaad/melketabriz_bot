"""Send the tenant-owned assistant image, or the share text when absent."""
from __future__ import annotations

import asyncio

from baleRobot import InputFile

from core.app_logging import record_log
from core.share import record_share_event, share_logo_bytes_for_bot, share_payload_for_bot

from ..analytics import runtime_bot_id
from ..keyboards import kb, main_reply
from ..send import send_photo, send_text


def _payload(bot_id: str | None = None, bale_user_id: str | int | None = None):
    current = bot_id or runtime_bot_id()
    try:
        return share_payload_for_bot(current, bale_user_id=bale_user_id)
    except Exception as exc:
        record_log(
            level="ERROR", category="bot.share.lookup", bot_id=str(current)[:80],
            message="ساخت لینک اشتراک‌گذاری ناموفق شد", technical_detail=type(exc).__name__,
            queued=True,
        )
        return None


def _share_keyboard(payload: dict):
    """Build only useful controls; no logo-download button is exposed."""
    return kb([[
        {
            "text": "📤 اشتراک‌گذاری در سایر برنامه‌ها",
            "url": str(payload.get("share_url") or ""),
        },
        {
            "text": "📋 کپی متن و لینک",
            "copy_text": str(payload.get("message") or ""),
        },
    ]])


def _record_event(payload: dict, event_type: str, bale_user_id: str | int | None) -> bool:
    # record_share_event stores only a keyed digest of visitor_hint.
    return record_share_event(
        bot_id=str(payload["bot_id"]),
        event_type=event_type,
        referral_code=str(payload.get("referral_code") or ""),
        source="bale",
        visitor_hint=str(bale_user_id or ""),
    )


async def _record_event_async(payload: dict, event_type: str, bale_user_id: str | int | None) -> bool:
    try:
        return await asyncio.to_thread(_record_event, payload, event_type, bale_user_id)
    except Exception as exc:
        # Telemetry must never block or break the user-facing bot flow.
        record_log(
            level="ERROR", category="bot.share.telemetry", bot_id=str(payload.get("bot_id") or "")[:80],
            message="ثبت آمار اشتراک‌گذاری ناموفق شد", technical_detail=type(exc).__name__,
            queued=True,
        )
        return False


async def send_share(chat_id, bot_id: str | None = None, bale_user_id: str | int | None = None):
    """Send the stored tenant image+caption, or text only when no image exists."""
    payload = _payload(bot_id, bale_user_id)
    if not payload:
        await send_text(
            chat_id,
            "لینک اشتراک‌گذاری این دستیار هنوز آماده نیست؛ لطفاً بعداً دوباره تلاش کنید.",
            reply_markup=main_reply(),
        )
        return False

    await _record_event_async(payload, "share_request", bale_user_id)
    logo = await asyncio.to_thread(share_logo_bytes_for_bot, str(payload["bot_id"]))
    markup = _share_keyboard(payload)
    if logo:
        sent = await send_photo(
            chat_id,
            InputFile(logo, filename="assistant-logo.png", content_type="image/png"),
            caption=str(payload["message"]),
            reply_markup=markup,
        )
        event_type = "share_photo_sent"
    else:
        sent = await send_text(chat_id, str(payload["message"]), reply_markup=markup)
        event_type = "share_text_sent"

    if sent is None:
        record_log(
            level="ERROR", category="bot.share.outbound", bot_id=str(payload["bot_id"]),
            message="ارسال محتوای اشتراک‌گذاری ناموفق یا نامشخص بود", queued=True,
        )
        return False

    await _record_event_async(payload, event_type, bale_user_id)
    record_log(
        level="INFO", category="bot.share.sent", bot_id=str(payload["bot_id"]),
        message="محتوای اشتراک‌گذاری با موفقیت ارسال شد", queued=True,
    )
    return True


async def send_copy_link(chat_id, bot_id: str | None = None, bale_user_id: str | int | None = None):
    return await send_share(chat_id, bot_id, bale_user_id)
