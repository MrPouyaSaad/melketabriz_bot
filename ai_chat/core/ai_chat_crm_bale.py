"""Send the advisor invite through the existing Bale bot (Phase 05)."""
from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Mapping

PANEL_URL = "https://orbit-c9.advisor24.ir"


def invite_message(username: str, activation_link: str) -> str:
    return (
        "همکار گرامی، حساب کاربری شما در سامانه هوشمند ملک تبریز ایجاد شد.\n\n"
        f"نام کاربری: {username}\n\n"
        f"آدرس پنل:\n{PANEL_URL}\n\n"
        f"لینک فعال‌سازی و تعیین رمز عبور:\n{activation_link}\n\n"
        "پس از ورود، برنامه را روی گوشی خود نصب کنید."
    )


async def send_invite_via_bale(bale_user_id: str, username: str, activation_link: str,
                               *, env: Mapping[str, str] | None = None,
                               sender: Callable[[str, str], Awaitable[Any]] | None = None) -> bool:
    """Return True only when Bale accepts the private message. Never raise."""
    e = os.environ if env is None else env
    try:
        if sender is None:
            # Dedicated AI Chat reporter token only. The general Advisor24
            # reporter (BALE_TOKEN) is never a fallback here; if the
            # dedicated token is missing we fail closed (return False).
            token = ""
            try:
                from ai_chat.core.ai_chat_crm_bale_link import resolve_reporter_token as _rrt
                from core.db import session_scope as _sc2
                with _sc2() as _sdb2:
                    token = (_rrt(e, _sdb2) or "").strip()
            except Exception:
                token = str(e.get("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN") or "").strip()
            if not token or not bale_user_id:
                return False
            from core.bale import default_client_factory
            client = default_client_factory(token)
            try:
                await client.send_message(bale_user_id, invite_message(username, activation_link))
            finally:
                await client.aclose()
            return True
        await sender(bale_user_id, invite_message(username, activation_link))
        return True
    except Exception:
        return False
