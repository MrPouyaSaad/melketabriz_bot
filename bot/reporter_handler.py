"""Small intake adapter for the already-registered central reporter bot.

This module deliberately has no tenant menu and never uses an advisor token.
The caller must pass updates received by the reporter-bot client itself.
"""

from core.reporter import capture_reporter_start


async def handle_update(update, client, *, expected_reporter_id: str | None = None) -> bool:
    """Capture an owner's private reporter chat after a trusted ``/start``."""
    message = getattr(update, "message", None) or update
    if str(getattr(message, "text", "") or "").strip().split(None, 1)[0] != "/start":
        return False
    sender = getattr(message, "from_user", None)
    user_id = getattr(sender, "id", None)
    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", getattr(message, "chat_id", None))
    chat_type = str(getattr(chat, "type", "private") or "private").lower()
    captured = capture_reporter_start(
        bale_user_id=user_id,
        bale_chat_id=chat_id,
        chat_type=chat_type,
        expected_reporter_id=expected_reporter_id,
    )
    if captured and client is not None:
        try:
            await client.send_message(
                chat_id,
                "✅ اتصال گزارش‌های مشاور۲۴ به این گفت‌وگوی خصوصی تأیید شد.",
            )
        except Exception:
            # The mapping is already durable; a failed acknowledgement must
            # not undo it or affect advisor-bot customer replies.
            pass
    return captured
