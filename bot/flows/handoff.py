# bot/flows/handoff.py
"""
تحویل به مشاور (تلفنی).
"""

import re
import time

from ..constants import DIV, PHONE_RE_STR
from ..texts import txt, TEXTS
from ..money import to_fa
from ..state import display_name, remember_property
from ..formatting import esc
from ..send import send_text, typing
from ..leads import save_lead, notify_admins
from ..keyboards import (
    rk, ho_time_reply, ho_phone_confirm_reply, main_reply,
)
from ..texts import ADMIN_NAME, ADMIN_PHONE
from ..state import UserState

PHONE_RE = re.compile(PHONE_RE_STR)


async def start(chat_id, state: UserState, code: str = None):
    state.focus_code = code
    state.ho_step = "time"
    prop = state.shown.get(code) if code else None
    if prop:
        head = txt("ho_time_ask_for_prop", title=esc(prop.get("title")))
    else:
        head = txt("ho_time_ask")
    await send_text(chat_id, head, reply_markup=ho_time_reply())


async def handle(chat_id, state, text):
    step = state.ho_step

    if step == "time":
        times = TEXTS.get("ho_times", [])
        if text in times:
            state.ho_time = text
            if state.phone:
                state.ho_step = "phone_confirm"
                await send_text(
                    chat_id,
                    txt("ho_phone_confirm", phone=to_fa(state.phone)),
                    reply_markup=ho_phone_confirm_reply(),
                )
            else:
                state.ho_step = "phone"
                await send_text(chat_id, txt("ho_phone_input"),
                                reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=ho_time_reply())
        return

    if step == "phone_confirm":
        if text == TEXTS["ho_phone_yes"]:
            await _submit(chat_id, state)
            return
        if text == TEXTS["ho_phone_no"]:
            state.ho_step = "phone"
            await send_text(chat_id, txt("ho_phone_input"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        await send_text(chat_id, "از دکمه‌ها 👇",
                        reply_markup=ho_phone_confirm_reply())
        return

    if step == "phone":
        phone = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await send_text(chat_id, txt("visit_phone_invalid"))
            return
        state.phone = phone
        await _submit(chat_id, state)
        return


async def _submit(chat_id, state: UserState):
    prop = state.shown.get(state.focus_code) if state.focus_code else None
    save_lead({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "type": "consult",
        "name": state.name, "phone": state.phone, "time": state.ho_time,
        "focus": ({"code": prop.get("code"), "title": prop.get("title")} if prop else None),
    })
    lines = [
        "🔔 *درخواست مشاوره‌ی تلفنی*", DIV,
        f"👤 نام: {esc(state.name) or 'نامشخص'}",
        f"📞 تلفن: `{state.phone}`",
        f"🕒 زمان: {state.ho_time}",
        f"📅 ادمین مسئول: {ADMIN_NAME} ({to_fa(ADMIN_PHONE)})",
    ]
    if prop:
        lines.append(f"📌 آگهی: {esc(prop.get('title'))} | کد `{prop.get('code')}`")
    await notify_admins("\n".join(lines))
    await send_text(
        chat_id,
        txt("ho_success", name=display_name(state), time=state.ho_time),
        reply_markup=main_reply(),
    )
    state.ho_step = "idle"
    state.focus_code = None