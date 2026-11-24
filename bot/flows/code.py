# bot/flows/code.py
"""
جستجو با کد آگهی — بدون دکمه استوری.
"""

import asyncio
import re
import time

from ..texts import txt, TEXTS
from ..money import to_fa
from ..state import remember_property
from ..send import send_text, typing, send_property
from ..keyboards import rk, code_result_kb
from ..api_client import fetch_property_by_code
from ..images import get_executor
from ..state import UserState
from ..leads import notify_admins


async def handle(chat_id, state, text: str):
    step = state.code_step

    if step == "waiting":
        raw = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        codes = list(dict.fromkeys(re.findall(r"(?<!\d)\d{3,32}(?!\d)", raw)))
        if len(codes) > 10:
            await send_text(chat_id, "در هر نوبت حداکثر ۱۰ کد آگهی بفرست.")
            return
        if len(codes) > 1:
            # Keep every property's context/buttons and album independent.
            # Reuse the single-code workflow; no second sending implementation.
            for selected_code in codes:
                state.code_step = "waiting"
                await handle(chat_id, state, selected_code)
            return
        m = re.search(r"(\d{3,})", raw)
        if not m:
            await send_text(chat_id, txt("code_invalid"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        code = m.group(1)
        await send_text(chat_id, txt("code_searching", code=code))
        await typing(chat_id, 0.6)
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                get_executor(), fetch_property_by_code, code)
        except Exception as e:
            print(f"[CODE] fetch failed: {e}")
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
        state.code_step = "found"
        remember_property(state, prop)
        await notify_admins(
            "🔢 استعلام کد آگهی\n"
            f"کد: {prop.get('code') or code}\n"
            f"عنوان: {prop.get('title') or 'ثبت نشده'}\n"
            f"نام مشتری: {state.name or 'ثبت نشده'}\n"
            f"شماره مشتری: {state.phone or 'ثبت نشده'}\n"
            f"زمان: {time.strftime('%Y-%m-%d %H:%M')}",
            event_type="property.code_lookup",
            idempotency_key=f"code.lookup:{state.user_id}:{state.current_update_key}:{prop.get('code') or code}",
        )
        code_str = str(prop.get("code", "")).strip()
        await send_property(prop, chat_id, header="🔢 *آگهی موردنظر شما*",
                            actions_text=txt("code_found_ask"), reply_markup=code_result_kb(code_str))
        return

    if step == "found":
        raw = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        m = re.search(r"(\d{3,})", raw)
        if m:
            state.code_step = "waiting"
            await handle(chat_id, state, text)
            return
        code_str = str(state.code_prop.get("code", "")).strip()
        await send_text(chat_id, txt("code_found_hint"),
                        reply_markup=code_result_kb(code_str))
