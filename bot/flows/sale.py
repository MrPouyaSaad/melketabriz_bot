# bot/flows/sale.py
"""
جریان ثبت فایل فروش.
"""

import re
import time

from ..constants import DIV, PHONE_RE_STR
from ..texts import txt, TEXTS
from ..money import parse_money, parse_int, to_fa, money_words, price_per_meter
from ..state import display_name, remember_property
from ..formatting import esc, build_sale_summary
from ..send import send_text, typing
from ..leads import save_lead, notify_admins
from ..keyboards import (
    rk, sale_ptype_reply, sale_rooms_reply, sale_floor_reply,
    sale_yes_no_reply, sale_cancel_reply, sale_summary_reply, main_reply,
)
from ..state import UserState

PHONE_RE = re.compile(PHONE_RE_STR)


def sale_flow(state: UserState):
    if state.sale_ptype == "زمین":
        return ["ptype", "region", "area", "price", "phone", "summary"]
    return ["ptype", "region", "area", "rooms", "floor", "year",
            "parking", "elevator", "price", "phone", "summary"]


async def ask(chat_id, state, step):
    state.sale_step = step
    flow = sale_flow(state)
    total = len(flow) - 1
    if step == "summary":
        await send_text(chat_id, build_sale_summary(state),
                        reply_markup=sale_summary_reply())
        return
    from ..formatting import progress_text
    head = txt("sale_intro", progress=progress_text(flow.index(step) + 1, total))
    prompts = {
        "ptype": (txt("sale_ptype"), sale_ptype_reply()),
        "region": (txt("sale_region"), sale_cancel_reply()),
        "area": (txt("sale_area"), sale_cancel_reply()),
        "rooms": (txt("sale_rooms"), sale_rooms_reply()),
        "floor": (txt("sale_floor"), sale_floor_reply()),
        "year": (txt("sale_year"), sale_cancel_reply()),
        "parking": (txt("sale_parking"), sale_yes_no_reply()),
        "elevator": (txt("sale_elevator"), sale_yes_no_reply()),
        "price": (txt("sale_price", HELP=TEXTS["error_money"]), sale_cancel_reply()),
        "phone": (txt("sale_phone"), sale_cancel_reply()),
    }
    text, kb = prompts[step]
    await send_text(chat_id, head + text, reply_markup=kb)


async def next_step(chat_id, state):
    flow = sale_flow(state)
    await ask(chat_id, state, flow[flow.index(state.sale_step) + 1])


async def handle(chat_id, state, text):
    step = state.sale_step

    if step == "ptype":
        mapping = {"🏢 آپارتمان": "آپارتمان", "🏡 ویلا": "ویلا",
                   "🏠 خانه": "خانه", "🌍 زمین": "زمین", "🏪 مغازه": "مغازه"}
        if text in mapping:
            state.sale_ptype = mapping[text]
            await next_step(chat_id, state)
            return
        await send_text(chat_id, TEXTS["sale_any_btn"], reply_markup=sale_ptype_reply())
        return

    if step == "region":
        if len(text) < 2:
            await send_text(chat_id, txt("sale_region_short"))
            return
        state.sale_region = text
        await next_step(chat_id, state)
        return

    if step == "area":
        n = parse_int(text)
        if n is None or n < 10:
            await send_text(chat_id, txt("sale_area_invalid"))
            return
        state.sale_area = str(n)
        await next_step(chat_id, state)
        return

    if step == "rooms":
        if text in ["بدون اتاق", "۱ اتاق", "۲ اتاق", "۳ اتاق", "۴ اتاق", "۵+ اتاق"]:
            state.sale_rooms = text
            await next_step(chat_id, state)
            return
        await send_text(chat_id, TEXTS["sale_any_btn"], reply_markup=sale_rooms_reply())
        return

    if step == "floor":
        if text in ["همکف", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸+"]:
            state.sale_floor = text
            await next_step(chat_id, state)
            return
        await send_text(chat_id, TEXTS["sale_any_btn"], reply_markup=sale_floor_reply())
        return

    if step == "year":
        n = parse_int(text)
        if n is None or not (1300 <= n <= 1500):
            await send_text(chat_id, txt("sale_year_invalid"))
            return
        state.sale_year = str(n)
        await next_step(chat_id, state)
        return

    if step in ("parking", "elevator"):
        if text in ["✅ دارد", "❌ ندارد"]:
            value = "دارد" if "✅" in text else "ندارد"
            if step == "parking":
                state.sale_parking = value
            else:
                state.sale_elevator = value
            await next_step(chat_id, state)
            return
        await send_text(chat_id, TEXTS["sale_any_btn"], reply_markup=sale_yes_no_reply())
        return

    if step == "price":
        n = parse_money(text)
        if n is None or n < 1_000_000:
            await send_text(chat_id,
                            txt("sale_price_invalid", HELP=TEXTS["error_money"]),
                            reply_markup=sale_cancel_reply())
            return
        state.sale_price_value = n
        state.sale_price = money_words(n)
        await send_text(chat_id, txt("sale_price_saved", price=state.sale_price))
        await next_step(chat_id, state)
        return

    if step == "phone":
        phone = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await send_text(chat_id, txt("sale_phone_invalid"))
            return
        state.sale_phone = phone
        await next_step(chat_id, state)
        return

    if step == "summary":
        if text == TEXTS["sale_btn_confirm"]:
            ref = f"S{int(time.time()) % 100000}"
            save_lead({
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "type": "sale", "ref": ref,
                "user_id": state.user_id, "chat_id": chat_id,
                "phone_source": "user_submitted_sale",
                "name": state.name, "phone": state.sale_phone,
                "ptype": state.sale_ptype, "region": state.sale_region,
                "area": state.sale_area, "rooms": state.sale_rooms,
                "floor": state.sale_floor, "year": state.sale_year,
                "parking": state.sale_parking, "elevator": state.sale_elevator,
                "price": state.sale_price_value,
            })
            await notify_admins(
                f"🏷 *فایل فروش جدید* `{ref}`\n👤 {esc(state.name) or 'نامشخص'}\n{DIV}\n"
                + build_sale_summary(state).split(DIV, 1)[-1].replace(
                    TEXTS["sale_summary_confirm"], "").strip(),
                event_type="property.sale_lead",
                idempotency_key=f"sale.lead:{state.user_id}:{ref}",
            )
            await send_text(chat_id, txt("sale_success", ref=ref),
                            reply_markup=main_reply())
            state.reset_forms()
            return
        if text == TEXTS["sale_btn_cancel"]:
            state.reset_forms()
            await send_text(chat_id, txt("sale_cancelled"),
                            reply_markup=main_reply())
            return
        await send_text(chat_id, TEXTS["sale_any_btn"],
                        reply_markup=sale_summary_reply())
        return
