# bot/flows/visit.py
"""
جریان درخواست بازدید — چندانتخابی.
"""

import re

from ..constants import PHONE_RE_STR
from ..texts import txt, TEXTS, ADMIN_NAME, ADMIN_PHONE
from ..money import to_fa, money_words
from ..state import get_state, display_name, remember_property
from ..formatting import esc
from ..send import send_text, typing
from ..leads import save_lead, notify_admins
from ..keyboards import (
    kb, rk, visit_props_kb, visit_phone_reply, visit_confirm_reply,
    main_reply, visit_multi_kb,
)
from ..api_client import fetch_property_by_code
from ..images import get_executor
from ..state import UserState

import asyncio

PHONE_RE = re.compile(PHONE_RE_STR)


async def start(chat_id, state: UserState, prop_code: str = None):
    """شروع جریان بازدید — چندانتخابی."""
    state.visit_step = "choose_props"
    state.visit_name = ""
    state.visit_phone = state.phone or ""
    state.visit_note = ""
    state.visit_selected_codes = []
    state.visit_quick_mode = False

    if prop_code:
        prop = state.shown.get(prop_code)
        if not prop:
            try:
                prop = await asyncio.get_event_loop().run_in_executor(
                    get_executor(), fetch_property_by_code, prop_code)
            except Exception:
                prop = None
        if prop:
            remember_property(state, prop)
            state.visit_selected_codes = [str(prop_code)]
            state.visit_quick_mode = True
            state.visit_step = "name"
            await _ask_name(chat_id, state)
            return
        await send_text(chat_id, txt("visit_prop_not_found"))
        state.visit_step = "idle"
        return

    candidates, seen = [], set()
    for code, prop in list(state.shown.items())[-30:]:
        if code in seen:
            continue
        seen.add(code)
        candidates.append(prop)
    if not candidates:
        await send_text(chat_id, txt("visit_no_props"), reply_markup=main_reply())
        state.visit_step = "idle"
        return
    state.visit_candidates = candidates[-20:]

    await _show_multi_menu(chat_id, state)


async def _show_multi_menu(chat_id, state):
    from ..constants import DIV
    count = len(state.visit_selected_codes)
    text = (
        f"📅 *درخواست بازدید*\n"
        f"{DIV}\n"
        f"کدوم آگهی‌ها رو برای بازدید مدنظر داری؟\n"
        f"می‌تونی چند تا انتخاب کنی.\n\n"
        f"_(تا الان {to_fa(count)} آگهی انتخاب شده)_"
    )
    await send_text(chat_id, text, reply_markup=kb(visit_multi_kb(state)))


async def _ask_name(chat_id, state):
    state.visit_step = "name"
    await send_text(chat_id, txt("visit_name"),
                    reply_markup=rk([[TEXTS["btn_menu"]]]))


async def _ask_phone(chat_id, state):
    state.visit_step = "phone_choice"
    if state.visit_phone:
        await send_text(
            chat_id,
            txt("visit_phone_confirm", phone=to_fa(state.visit_phone)),
            reply_markup=visit_phone_reply(),
        )
    else:
        state.visit_step = "phone_input"
        await send_text(chat_id, txt("visit_phone_input"),
                        reply_markup=rk([[TEXTS["btn_menu"]]]))


async def _ask_note(chat_id, state):
    state.visit_step = "note"
    await send_text(
        chat_id,
        txt("visit_note"),
        reply_markup=rk([
            [TEXTS.get("visit_no_note", "⏭ توضیح ندارم")],
            [TEXTS["btn_menu"]],
        ]),
    )


async def _confirm(chat_id, state):
    state.visit_step = "confirm"
    props = [state.shown.get(c) for c in state.visit_selected_codes]
    props = [p for p in props if p]

    from ..constants import DIV
    files_lines = []
    for i, prop in enumerate(props, start=1):
        title = esc(prop.get("title")) or "—"
        c = prop.get("code", "—")
        files_lines.append(f"{to_fa(i)}. {title} | کد `{c}`")
    files_txt = "\n".join(files_lines) if files_lines else "—"

    await send_text(
        chat_id,
        f"✅ *خلاصه درخواست بازدید*\n"
        f"{DIV}\n"
        f"🏠 *فایل‌های انتخابی ({to_fa(len(props))}):*\n{files_txt}\n\n"
        f"👤 نام: *{esc(state.visit_name) or '—'}*\n"
        f"📞 تلفن: `{to_fa(state.visit_phone) or '—'}`\n"
        f"🗒 توضیحات: *{esc(state.visit_note) or 'بدون توضیح'}*\n"
        f"{DIV}\n"
        f"همه‌چی درسته؟ ثبت کنم؟",
        reply_markup=visit_confirm_reply(),
    )


async def _submit(chat_id, state):
    props = [state.shown.get(c) for c in state.visit_selected_codes]
    props = [p for p in props if p]

    save_lead({
        "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "type": "visit_multi",
        "count": len(props),
        "name": state.visit_name,
        "phone": state.visit_phone,
        "note": state.visit_note,
        "files": [
            {"code": p.get("code"), "title": p.get("title"),
             "link": p.get("full_link"), "area": p.get("area"),
             "price": p.get("price"), "deposit": p.get("deposit"),
             "rent": p.get("rent"), "space": p.get("space")}
            for p in props
        ],
    })

    from ..constants import DIV
    lines = [
        f"🔔 *درخواست بازدید جدید*",
        DIV,
        f"👤 نام: *{esc(state.visit_name) or 'نامشخص'}*",
        f"📞 تلفن: `{to_fa(state.visit_phone)}`",
        f"📅 ادمین مسئول: {ADMIN_NAME} ({to_fa(ADMIN_PHONE)})",
        f"🏠 *تعداد فایل: {to_fa(len(props))}*",
        DIV,
    ]
    for i, prop in enumerate(props, start=1):
        lines.append(f"*{to_fa(i)}. {esc(prop.get('title')) or '—'}*")
        lines.append(f"   🔖 کد: `{prop.get('code', '—')}`")
        if prop.get("area"):
            lines.append(f"   📍 منطقه: {esc(prop.get('area'))}")
        if prop.get("space"):
            lines.append(f"   📐 متراژ: {to_fa(prop['space'])} متر")
        if prop.get("is_rental"):
            lines.append(f"   💰 ودیعه: {money_words(prop.get('deposit'))}")
            lines.append(f"   📆 اجاره: {money_words(prop.get('rent'))}")
        else:
            lines.append(f"   💰 قیمت: {money_words(prop.get('price'))}")
        if prop.get("full_link"):
            lines.append(f"   🔗 {prop['full_link']}")
        lines.append("")

    lines.append(f"{DIV}\n🗒 *توضیحات کاربر:*\n{esc(state.visit_note) or '—'}")

    ok = await notify_admins("\n".join(lines))
    msg = txt("visit_success", name=display_name(state)) if ok else \
          txt("visit_success_no_admin", name=display_name(state))
    await send_text(chat_id, msg, reply_markup=main_reply())
    state.visit_step = "idle"
    state.visit_selected_codes = []
    state.visit_quick_mode = False


async def handle(chat_id, state, text):
    step = state.visit_step

    if step == "choose_props":
        await send_text(
            chat_id,
            "از دکمه‌های روی پیام لیست استفاده کن 👆\n"
            "می‌تونی چند تا انتخاب کنی، بعد «✅ تایید انتخاب»."
        )
        return

    if step == "name":
        if len(text) < 2:
            await send_text(chat_id, txt("visit_name_short"))
            return
        state.visit_name = esc(text)[:60]
        if not state.name:
            state.name = state.visit_name.split()[0] if state.visit_name else ""
        await _ask_phone(chat_id, state)
        return

    if step == "phone_choice":
        if text == TEXTS["visit_phone_confirm_yes"]:
            await _ask_note(chat_id, state)
            return
        if text == TEXTS["visit_phone_confirm_no"]:
            state.visit_step = "phone_input"
            await send_text(chat_id, txt("visit_phone_input"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        await send_text(chat_id, TEXTS.get("visit_confirm_hint"),
                        reply_markup=visit_phone_reply())
        return

    if step == "phone_input":
        phone = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await send_text(chat_id, txt("visit_phone_invalid"))
            return
        state.visit_phone = phone
        state.phone = phone
        await _ask_note(chat_id, state)
        return

    if step == "note":
        t = text.strip()
        no_note_btn = TEXTS.get("visit_no_note", "⏭ توضیح ندارم")
        if t in (no_note_btn, "/skip", "ندارم", "ندارد", "بدون توضیح", "هیچ"):
            state.visit_note = ""
        else:
            state.visit_note = esc(t)[:500]
        await _confirm(chat_id, state)
        return

    if step == "confirm":
        if text == TEXTS["visit_confirm_yes"]:
            await _submit(chat_id, state)
            return
        if text == TEXTS["visit_confirm_edit"]:
            await _ask_note(chat_id, state)
            return
        await send_text(chat_id, TEXTS.get("visit_confirm_hint"),
                        reply_markup=visit_confirm_reply())
        return