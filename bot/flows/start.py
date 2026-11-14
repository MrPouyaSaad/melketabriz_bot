# bot/flows/start.py
"""
جریان /start و خوش‌آمد.
"""

from datetime import datetime

from ..send import send_text
from ..texts import txt, TEXTS
from ..state import get_state, display_name
from ..keyboards import main_reply
from ..formatting import esc

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None


def greeting_text() -> str:
    try:
        h = datetime.now(ZoneInfo("Asia/Tehran")).hour if ZoneInfo else datetime.now().hour
    except Exception:
        h = datetime.now().hour
    if 5 <= h < 12:
        return TEXTS["greet_morning"]
    if 12 <= h < 16:
        return TEXTS["greet_noon"]
    if 16 <= h < 20:
        return TEXTS["greet_evening"]
    return TEXTS["greet_night"]


async def handle_start(message, greeting_only=False):
    user_id = message.from_user.id
    state = get_state(user_id)
    state.reset_forms()
    fn = getattr(message.from_user, "first_name", None)
    if fn and not state.name:
        state.name = esc(fn)[:30]

    await send_text(
        message.chat_id,
        txt("welcome", name=display_name(state)),
        reply_markup=main_reply(),
    )


async def _menu_back(chat_id):
    """برگشت به منوی اصلی — توسط flowهای دیگر صدا زده می‌شود."""
    from ..state import get_state as _get_state
    state = _get_state(chat_id)
    state.reset_forms()
    await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())