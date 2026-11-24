# bot/flows/story.py
"""
جریان ساخت استوری.
"""

import asyncio
import re

from ..texts import txt, TEXTS
from ..state import remember_property, get_state
from ..send import send_text, typing, send_property
from ..keyboards import rk, kb
from ..api_client import fetch_property_by_code
from ..images import get_executor
from ..state import UserState

async def handle(chat_id, state: UserState, text: str):
    step = state.story_step

    if step == "waiting":
        raw = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        code = None
        m = re.search(r"(\d{3,})", raw)
        if m:
            code = m.group(1)
        elif "melketabriz.com" in raw:
            m2 = re.search(r"/(\d{3,})", raw)
            if m2:
                code = m2.group(1)
        if not code:
            await send_text(chat_id, txt("story_invalid"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        await send_text(chat_id, txt("code_searching", code=code))
        await typing(chat_id, 0.5)
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                get_executor(), fetch_property_by_code, code)
        except Exception:
            prop = None
        if prop and prop.get("source_unavailable"):
            await send_text(
                chat_id,
                TEXTS.get(
                    "search_source_unavailable",
                    "⚠️ منبع آگهی‌ها موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کن.",
                ),
                reply_markup=rk([[TEXTS["btn_menu"]]]),
            )
            return
        if not prop:
            await send_text(chat_id, txt("error_code_not_found"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        state.code_prop = prop
        state.story_step = "found"
        remember_property(state, prop)
        code_str = str(prop.get("code", "")).strip()
        await send_property(prop, chat_id, header="🔢 *آگهی موردنظر شما*",
                        actions_text=txt("story_found_ask"), reply_markup=kb([
                            [("📸 ساخت استوری", f"story_{code_str}")],
                            [("📅 درخواست بازدید", f"visit_{code_str}")],
                        ]))
        return

    if step == "found":
        raw = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        m = re.search(r"(\d{3,})", raw)
        if m:
            state.story_step = "waiting"
            await handle(chat_id, state, text)
            return
        await send_text(chat_id, txt("story_new_code"),
                        reply_markup=rk([[TEXTS["btn_menu"]]]))


async def handle_callback_story(call, code: str):
    # Story Maker is an optional, resource-heavy path. Keep its Pillow/font
    # stack out of normal bot startup; feature visibility/authorization is
    # enforced by the caller before this callback is reachable.
    from story_maker import create_story_for_property

    """وقتی کاربر دکمه‌ی ساخت استوری رو می‌زند."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    prop = None
    if code and code in state.shown:
        prop = state.shown[code]
    if prop is None and state.code_prop:
        if str(state.code_prop.get("code", "")).strip() == code:
            prop = state.code_prop
    if prop is None and code and code in state.liked:
        prop = state.liked[code]
    if prop is None and code:
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                get_executor(), fetch_property_by_code, code)
        except Exception:
            prop = None
        if prop and prop.get("source_unavailable"):
            await send_text(
                chat_id,
                TEXTS.get(
                    "search_source_unavailable",
                    "⚠️ منبع آگهی‌ها موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کن.",
                ),
                reply_markup=rk([[TEXTS["btn_menu"]]]),
            )
            state.story_step = "waiting"
            return
        if prop:
            remember_property(state, prop)
    if not prop:
        await send_text(chat_id, txt("visit_prop_not_found"),
                        reply_markup=rk([[TEXTS["btn_menu"]]]))
        state.story_step = "waiting"
        return
    await create_story_for_property(
        __import__("bot.send", fromlist=["get_client"]).get_client(),
        chat_id, state, prop, send_text, typing,
    )
