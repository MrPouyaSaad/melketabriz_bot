"""ثبت رویدادهای مستند انتخاب دکمه برای همان بات runtime."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import select

from core.db import ensure_db_ready, session_scope
from core.models import ButtonClick


def runtime_bot_id() -> str:
    return os.getenv("BOT_RUNTIME_ID", "tenant_001")


def record_button_click(*, user_id: object, chat_id: object, update_key: object,
                        message_id: object = None, button_id: str,
                        button_label: str = "", menu_step: str = "",
                        trade_type: str | None = None) -> bool:
    """ثبت idempotent؛ update_key برای جلوگیری از شمارش دوبارهٔ همان update است."""
    if user_id is None or not str(update_key).strip():
        return False
    try:
        ensure_db_ready()
        with session_scope() as db:
            exists = db.scalar(select(ButtonClick).where(
                ButtonClick.bot_id == runtime_bot_id(),
                ButtonClick.update_key == str(update_key),
            ))
            if exists:
                return False
            db.add(ButtonClick(
                bot_id=runtime_bot_id(),
                bale_user_id=str(user_id),
                chat_id=str(chat_id) if chat_id is not None else None,
                update_key=str(update_key),
                message_id=str(message_id) if message_id is not None else None,
                button_id=button_id,
                button_label=button_label[:200],
                menu_step=menu_step[:100],
                trade_type=trade_type[:80] if trade_type else None,
                occurred_at=datetime.now(timezone.utc),
            ))
        return True
    except Exception:
        return False
