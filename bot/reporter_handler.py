"""Private-command intake for the platform-level reporter bot."""
from __future__ import annotations

import re

from core.app_logging import record_log
from core.reporter import reporter_owner_command


_COMMAND = re.compile(r"^/(start|stop)(?:@[A-Za-z0-9_]+)?$", re.IGNORECASE)


async def handle_update(update, client, *, expected_reporter_id: str | None = None) -> bool:
    """Handle reporter owner subscription commands from authenticated updates."""
    message = getattr(update, "message", None) or update
    text = str(getattr(message, "text", "") or "").strip()
    command_token = text.split(None, 1)[0] if text else ""
    match = _COMMAND.fullmatch(command_token)
    if not match:
        return False

    sender = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if bool(getattr(sender, "is_bot", False)):
        return True
    raw_chat_type = getattr(chat, "type", "")
    chat_type = str(getattr(raw_chat_type, "value", raw_chat_type) or "").lower()
    if chat_type != "private":
        record_log(
            level="WARNING",
            category="reporter.identity",
            bot_id="__reporter__",
            message="reporter owner command rejected: private chat required",
        )
        return True
    result = reporter_owner_command(
        bale_user_id=getattr(sender, "id", None),
        bale_chat_id=getattr(chat, "id", None),
        command=match.group(1).lower(),
        chat_type=chat_type,
        expected_reporter_id=expected_reporter_id,
    )
    if result["status"] not in {"connected", "stopped"}:
        record_log(
            level="WARNING",
            category="reporter.identity",
            bot_id="__reporter__",
            message=f"reporter {match.group(1).lower()} command rejected: {result['status']}",
        )
    if client is not None and chat is not None and result["message"]:
        try:
            await client.send_message(getattr(chat, "id"), result["message"])
        except Exception as exc:
            record_log(
                level="WARNING",
                category="reporter.acknowledgement",
                bot_id="__reporter__",
                message=f"reporter command acknowledgement failed: {type(exc).__name__}",
            )
    return True
