# bot/flows/visit.py
"""
جریان درخواست بازدید:
  - از انتهای جستجو → چندانتخابی از آگهی‌های همان جستجو
  - از دکمه‌ی آگهی → مستقیم به نام
  - از منوی «درخواست بازدید» (بدون جستجو) → انتخاب روش (دیده‌شده یا کد)
  - با کد → چندانتخابی (چند کد)
"""

import re
import time

from ..constants import PHONE_RE_STR, DIV
from ..texts import txt, TEXTS, ADMIN_NAME, ADMIN_PHONE
from ..money import to_fa, money_words, price_per_meter
from ..state import get_state, display_name, remember_property
from ..formatting import esc
from ..send import send_text, typing
from ..leads import save_lead, notify_admins
from ..keyboards import (
    kb, rk, visit_phone_reply, visit_confirm_reply,
    main_reply, visit_multi_kb, visit_direct_reply,
)
from ..api_client import fetch_property_by_code
from ..images import get_executor
from ..state import UserState

import asyncio

PHONE_RE = re.compile(PHONE_RE_STR)


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


# ============================================================
#  شروع
# ============================================================

async def start(chat_id, state: UserState, prop_code: str = None):
    """شروع درخواست بازدید."""
    state.visit_step = "choose_props"
    state.visit_name = ""
    state.visit_phone = state.phone or ""
    state.visit_note = ""
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    state.visit_quick_mode = False

    # حالت ۱: از دکمه‌ی آگهی → مستقیم به نام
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
            state.visit_selected_props = {str(prop_code): prop}
            state.visit_quick_mode = True
            state.visit_step = "name"
            await _ask_name(chat_id, state)
            return
        await send_text(chat_id, txt("visit_prop_not_found"))
        state.visit_step = "idle"
        return

    # حالت ۲: از انتهای جستجو (visit_session_props پر است)
    if state.visit_session_props:
        state.visit_candidates = list(state.visit_session_props)
        state.visit_quick_mode = True
        _log("VISIT", f"from search session: {len(state.visit_candidates)} candidates")
        await _show_multi_menu(chat_id, state)
        return

    # حالت ۳: از منو (بدون جستجو)
    seen = []
    seen_codes = set()
    for code, prop in list(state.shown.items())[-30:]:
        if code in seen_codes:
            continue
        seen_codes.add(code)
        seen.append(prop)
    state.visit_candidates = seen[-20:]

    if seen:
        await _show_method_menu(chat_id, state)
    else:
        state.visit_step = "direct_codes"
        await _ask_direct_codes(chat_id, state)


async def _show_method_menu(chat_id, state):
    """منوی انتخاب روش: دیده‌شده‌ها یا مستقیم با کد."""
    text = (
        f"📅 *درخواست بازدید*\n"
        f"{DIV}\n"
        f"کدوم روش؟ 👇"
    )
    await send_text(chat_id, text, reply_markup=visit_direct_reply())


async def _ask_direct_codes(chat_id, state):
    text = (
        f"📅 *درخواست بازدید با کد*\n"
        f"{DIV}\n"
        f"کد آگهی‌هایی که مدنظر داری رو بفرست.\n"
        f"می‌تونی چند تا کد رو با کاما یا فاصله یا خط جدید جدا کنی.\n\n"
        f"مثال:\n"
        f"`60136`\n"
        f"`60136, 60137, 60138`\n\n"
        f"حداکثر ۱۰ کد."
    )
    await send_text(chat_id, text, reply_markup=rk([[TEXTS["btn_menu"]]]))


async def _show_multi_menu(chat_id, state):
    """نمایش لیست چندانتخابی."""
    state.visit_step = "choose_props_multi"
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


# ============================================================
#  حل propها
# ============================================================

def _resolve_props(state: UserState) -> list:
    props = []
    for c in state.visit_selected_codes:
        p = state.visit_selected_props.get(c)
        if not p:
            p = state.shown.get(c)
        if not p:
            for cand in state.visit_candidates:
                if str(cand.get("code", "")) == c:
                    p = cand
                    break
        if p:
            props.append(p)
    return props


# ============================================================
#  تایید و ارسال
# ============================================================

async def _confirm(chat_id, state):
    state.visit_step = "confirm"
    props = _resolve_props(state)
    _log("VISIT", f"confirm: selected={len(state.visit_selected_codes)} "
                  f"resolved={len(props)}")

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
    props = _resolve_props(state)
    _log("VISIT", f"submit: selected={len(state.visit_selected_codes)} "
                  f"resolved={len(props)}")

    if not props:
        await send_text(chat_id, "⚠️ خطا: فایلی پیدا نشد.")
        state.visit_step = "idle"
        return

    save_lead({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "type": "visit_multi",
        "count": len(props),
        "name": state.visit_name,
        "phone": state.visit_phone,
        "note": state.visit_note,
        "files": [
            {"code": p.get("code"), "title": p.get("title"),
             "link": p.get("full_link"), "area": p.get("area"),
             "price": p.get("price"), "deposit": p.get("deposit"),
             "rent": p.get("rent"), "space": p.get("space"),
             "is_rental": p.get("is_rental", False)}
            for p in props
        ],
    })

    lines = [
        f"🔔 *درخواست بازدید جدید*",
        DIV,
        f"👤 نام: *{esc(state.visit_name) or 'نامشخص'}*",
        f"📞 تلفن: `{to_fa(state.visit_phone)}`",
        f"🕒 زمان درخواست: {to_fa(time.strftime('%Y-%m-%d %H:%M'))}",
        f"🏠 تعداد فایل: *{to_fa(len(props))}*",
        DIV,
        "📋 *لیست فایل‌های درخواستی:*",
        "",
    ]
    for i, prop in enumerate(props, start=1):
        title = esc(prop.get("title")) or "—"
        code = prop.get("code", "—")
        area = esc(prop.get("area")) or "—"
        space = to_fa(prop.get("space") or "—")
        lines.append(f"*{to_fa(i)}. {title}*")
        lines.append(f"   🔖 کد: `{code}`")
        lines.append(f"   📍 منطقه: {area}")
        lines.append(f"   📐 متراژ: {space} متر")
        if prop.get("is_rental"):
            lines.append(f"   💰 ودیعه: {money_words(prop.get('deposit'))}")
            lines.append(f"   📆 اجاره: {money_words(prop.get('rent'))}")
        else:
            lines.append(f"   💰 قیمت: {money_words(prop.get('price'))}")
            ppm = price_per_meter(prop.get("price"), prop.get("space"))
            if ppm:
                lines.append(f"   📊 هر متر: {money_words(ppm)}")
        if prop.get("full_link"):
            lines.append(f"   🔗 {prop['full_link']}")
        lines.append("")
    lines.append(DIV)
    lines.append("🗒 *توضیحات کاربر:*")
    lines.append(esc(state.visit_note) or "—")

    admin_msg = "\n".join(lines)
    _log("VISIT", f"admin msg: {len(admin_msg)} chars, {len(props)} files")

    ok = await notify_admins(admin_msg)
    _log("VISIT", f"admins notified: {ok} ok")

    msg = txt("visit_success", name=display_name(state)) if ok else \
          txt("visit_success_no_admin", name=display_name(state))
    await send_text(chat_id, msg, reply_markup=main_reply())

    state.visit_step = "idle"
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    state.visit_quick_mode = False
    # visit_session_props پاک نمی‌شود — برای درخواست بعدی همان جستجو


# ============================================================
#  پردازش کدهای مستقیم
# ============================================================

async def _handle_direct_codes(chat_id, state, text):
    t = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    codes = re.findall(r"\d{3,}", t)
    codes = list(dict.fromkeys(codes))[:10]

    if not codes:
        await send_text(
            chat_id,
            "⚠️ کد آگهی پیدا نشد. لطفاً عدد بفرست. مثلاً `60136` یا `60136, 60137`",
            reply_markup=rk([[TEXTS["btn_menu"]]]),
        )
        return

    _log("VISIT", f"direct codes: {codes}")

    await send_text(chat_id, f"🔎 دارم {to_fa(len(codes))} کد رو پیدا می‌کنم...")
    await typing(chat_id, 0.5)

    found, not_found = [], []
    for code in codes:
        prop = state.shown.get(code)
        if not prop:
            try:
                prop = await asyncio.get_event_loop().run_in_executor(
                    get_executor(), fetch_property_by_code, code)
            except Exception as e:
                _log("VISIT", f"code {code}: fetch failed: {e}")
                prop = None
        if prop:
            remember_property(state, prop)
            state.visit_selected_props[code] = prop
            state.visit_selected_codes.append(code)
            found.append(code)
        else:
            not_found.append(code)

    _log("VISIT", f"direct result: found={found} not_found={not_found}")

    if not found:
        await send_text(
            chat_id,
            "😕 هیچ‌کدام از کدها پیدا نشد.\nلطفاً دوباره بفرست.",
            reply_markup=rk([[TEXTS["btn_menu"]]]),
        )
        return

    msg_parts = [f"✅ {to_fa(len(found))} فایل پیدا شد:"]
    for i, c in enumerate(found, start=1):
        prop = state.visit_selected_props[c]
        title = esc(prop.get("title")) or "—"
        msg_parts.append(f"{to_fa(i)}. {title} | کد `{c}`")
    if not_found:
        msg_parts.append(f"\n⚠️ این کدها پیدا نشد: {', '.join(not_found)}")
    msg_parts.append(f"\n{DIV}\nادامه می‌دیم؟")

    await send_text(
        chat_id,
        "\n".join(msg_parts),
        reply_markup=kb([
            [("✅ ادامه", "v_direct_ok")],
            [("🔁 کدهای دیگه", "v_direct_again")],
        ]),
    )
    state.visit_step = "direct_confirm"


# ============================================================
#  Main handler
# ============================================================

async def handle(chat_id, state, text):
    step = state.visit_step

    if step == "choose_props":
        if text == TEXTS.get("visit_from_seen", "📋 از آگهی‌های دیده‌شده"):
            if not state.visit_candidates:
                await send_text(chat_id, "آگهی دیده‌شده‌ای نداری.")
                return
            await _show_multi_menu(chat_id, state)
            return
        if text == TEXTS.get("visit_direct_code", "🔢 مستقیم با کد"):
            state.visit_step = "direct_codes"
            await _ask_direct_codes(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌های بالا انتخاب کن 👆",
                        reply_markup=visit_direct_reply())
        return

    if step == "choose_props_multi":
        await send_text(
            chat_id,
            "از دکمه‌های روی پیام لیست استفاده کن 👆\n"
            "می‌تونی چند تا انتخاب کنی، بعد «✅ تایید انتخاب»."
        )
        return

    if step == "direct_codes":
        await _handle_direct_codes(chat_id, state, text)
        return

    if step == "direct_confirm":
        if text == "✅ ادامه":
            if state.visit_selected_codes:
                state.visit_step = "name"
                await _ask_name(chat_id, state)
            else:
                await send_text(chat_id, "فایلی انتخاب نشده.")
            return
        if text == "🔁 کدهای دیگه":
            state.visit_selected_codes = []
            state.visit_selected_props = {}
            state.visit_step = "direct_codes"
            await _ask_direct_codes(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها استفاده کن 👆")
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