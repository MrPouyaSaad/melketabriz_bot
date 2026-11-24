# bot/flows/visit.py
"""
جریان درخواست بازدید — تشخیص هوشمند مرحله:

  - از انتهای جستجو → چندانتخابی از آگهی‌های جستجو
  - از منوی اصلی → مستقیم درخواست کد
  - از دکمه‌ی آگهی → مستقیم به نام

  نام و شماره یک‌بار ذخیره می‌شوند و بین جلسات حفظ می‌شوند.
"""

import re
import time
import asyncio
import os

from ..constants import PHONE_RE_STR, DIV
from ..texts import txt, TEXTS
from ..money import to_fa, money_words, price_per_meter
from ..state import get_state, display_name, remember_property
from ..formatting import esc
from ..send import send_text, typing
from ..leads import save_lead, notify_admins
from ..keyboards import (
    kb, rk, visit_phone_reply, visit_confirm_reply,
    main_reply, visit_multi_kb,
    visit_name_confirm_reply, visit_codes_skip_reply,
)
from ..api_client import fetch_property_by_code
from ..images import get_executor
from ..state import UserState
from core.app_logging import record_log, redact_log_value

PHONE_RE = re.compile(PHONE_RE_STR)


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    safe_message = redact_log_value(msg, 500)
    print(f"[{ts}] [{tag}] {safe_message}")
    record_log(level="ERROR" if "error" in str(tag).lower() or "failed" in str(msg).lower() else "INFO", category=f"visit.{tag.lower()}", bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=safe_message)


# ============================================================
#  شروع — تشخیص مرحله
# ============================================================

async def start(chat_id, state: UserState, prop_code: str = None,
                from_menu: bool = False):
    """
    prop_code: از دکمه‌ی «درخواست بازدید» روی آگهی
    from_menu: از منوی اصلی «درخواست بازدید» → مستقیم کد بخواه
    """
    _log("VISIT", f"start: prop_code={prop_code} from_menu={from_menu} "
                  f"session_props={len(state.visit_session_props)} "
                  f"has_name={bool(state.visit_name)} "
                  f"has_phone={bool(state.visit_phone)}")

    if from_menu:
        state.visit_session_props = []
        state.visit_candidates = []
        state.visit_quick_mode = False
        state.visit_prop = {}

    state.visit_selected_codes = []
    state.visit_selected_props = {}
    state.visit_note = ""

    # ---------- حالت ۱: از دکمه‌ی آگهی ----------
    if prop_code:
        prop = state.shown.get(prop_code)
        if not prop:
            try:
                prop = await asyncio.get_event_loop().run_in_executor(
                    get_executor(), fetch_property_by_code, prop_code)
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
            state.visit_step = "idle"
            return
        if prop:
            remember_property(state, prop)
            state.visit_selected_codes = [str(prop_code)]
            state.visit_selected_props = {str(prop_code): prop}
            state.visit_quick_mode = True
            await _step_name(chat_id, state)
            return
        await send_text(chat_id, txt("visit_prop_not_found"))
        state.visit_step = "idle"
        return

    # ---------- حالت ۲: از انتهای جستجو → چندانتخابی ----------
    if state.visit_session_props:
        state.visit_candidates = list(state.visit_session_props)
        state.visit_quick_mode = True
        _log("VISIT", f"from search session: {len(state.visit_candidates)} candidates")
        await _show_multi_menu(chat_id, state)
        return

    # ---------- حالت ۳: از منوی اصلی → مستقیم کد ----------
    state.visit_candidates = []
    await _step_ask_codes(chat_id, state)


# ============================================================
#  چندانتخابی از جستجو
# ============================================================

async def _show_multi_menu(chat_id, state):
    state.visit_step = "choose_from_session"
    count = len(state.visit_selected_codes)
    text = (
        f"📅 *درخواست بازدید*\n"
        f"{DIV}\n"
        f"از بین آگهی‌های جستجوی اخیر، کدوم‌ها رو برای بازدید مدنظر داری؟\n"
        f"می‌تونی چند تا انتخاب کنی.\n\n"
        f"_(تا الان {to_fa(count)} آگهی انتخاب شده)_"
    )
    result = await send_text(chat_id, text, reply_markup=kb(visit_multi_kb(state)))
    if result:
        try:
            state.visit_multi_msg_id = result.message_id
        except Exception:
            pass


# ============================================================
#  درخواست کد
# ============================================================

async def _step_ask_codes(chat_id, state):
    state.visit_step = "ask_codes"
    await send_text(
        chat_id,
        txt("visit_codes_prompt"),
        reply_markup=visit_codes_skip_reply(),
    )


# ============================================================
#  پردازش کدها (هر فرمتی)
# ============================================================

def _parse_codes(text: str) -> list:
    """
    استخراج کدها از متن با هر فرمتی:
      60136 / 60136,60137 / 60136 60137 / 60136;60137
      60136/60137 / 60136-60137 / ۶۰۱۳۶ / 60136،60137
    """
    t = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    codes = re.findall(r"\d{3,}", t)
    seen = set()
    unique = []
    for c in codes:
        if c not in seen:
            seen.add(c)
            unique.append(c)
            if len(unique) >= 10:
                break
    return unique


async def _handle_codes(chat_id, state, text):
    codes = _parse_codes(text)
    _log("VISIT", f"parsed codes: {codes}")

    if not codes:
        await send_text(
            chat_id,
            "⚠️ کد آگهی پیدا نشد. لطفاً عدد بفرست.\n"
            "مثلاً `60136` یا `60136, 60137`",
            reply_markup=visit_codes_skip_reply(),
        )
        return

    await send_text(chat_id, f"🔎 دارم {to_fa(len(codes))} کد رو پیدا می‌کنم...")
    await typing(chat_id, 0.5)

    found, not_found = [], []
    source_unavailable = False
    for code in codes:
        prop = state.shown.get(code)
        if not prop:
            try:
                prop = await asyncio.get_event_loop().run_in_executor(
                    get_executor(), fetch_property_by_code, code)
            except Exception as e:
                _log("VISIT", f"code {code}: fetch failed: {e}")
                prop = None
        if prop and prop.get("source_unavailable"):
            source_unavailable = True
            continue
        if prop:
            remember_property(state, prop)
            state.visit_selected_props[code] = prop
            state.visit_selected_codes.append(code)
            found.append(code)
        else:
            not_found.append(code)

    _log("VISIT", f"result: found={found} not_found={not_found}")

    if not found:
        if source_unavailable:
            await send_text(
                chat_id,
                TEXTS.get(
                    "search_source_unavailable",
                    "⚠️ منبع آگهی‌ها موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کن.",
                ),
                reply_markup=visit_codes_skip_reply(),
            )
            return
        await send_text(
            chat_id,
            "😕 هیچ‌کدام از کدها پیدا نشد.\nلطفاً دوباره بفرست.",
            reply_markup=visit_codes_skip_reply(),
        )
        return

    msg_parts = [f"✅ *{to_fa(len(found))} فایل پیدا شد:*", ""]
    for i, c in enumerate(found, start=1):
        prop = state.visit_selected_props[c]
        title = esc(prop.get("title")) or "—"
        msg_parts.append(f"{to_fa(i)}. {title} | کد `{c}`")
    if not_found:
        msg_parts.append(f"\n⚠️ این کدها پیدا نشد: {', '.join(not_found)}")
    if source_unavailable:
        msg_parts.append(
            "\n⚠️ برای بعضی کدها منبع موقتاً پاسخ نداد؛ بعداً دوباره تلاش کن."
        )
    msg_parts.append(f"\n{DIV}\nادامه می‌دیم؟")

    await send_text(
        chat_id,
        "\n".join(msg_parts),
        reply_markup=kb([
            [("✅ بله، ادامه", "v_direct_ok")],
            [("🔁 کدهای دیگه", "v_direct_again")],
        ]),
    )
    state.visit_step = "direct_confirm"


# ============================================================
#  نام — با تشخیص ذخیره‌شده یا جدید
# ============================================================

async def _step_name(chat_id, state):
    if state.visit_name:
        state.visit_step = "name_confirm"
        await send_text(
            chat_id,
            txt("visit_name_confirm", name=esc(state.visit_name)),
            reply_markup=visit_name_confirm_reply(),
        )
    else:
        state.visit_step = "name_input"
        await send_text(
            chat_id,
            txt("visit_name"),
            reply_markup=rk([[TEXTS["btn_menu"]]]),
        )


# ============================================================
#  شماره — با تشخیص ذخیره‌شده یا جدید
# ============================================================

async def _step_phone(chat_id, state):
    if state.visit_phone:
        state.visit_step = "phone_choice"
        await send_text(
            chat_id,
            txt("visit_phone_confirm", phone=to_fa(state.visit_phone)),
            reply_markup=visit_phone_reply(),
        )
    else:
        state.visit_step = "phone_input"
        await send_text(
            chat_id,
            txt("visit_phone_input"),
            reply_markup=rk([[TEXTS["btn_menu"]]]),
        )


# ============================================================
#  توضیحات
# ============================================================

async def _step_note(chat_id, state):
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
#  تأیید نهایی
# ============================================================

async def _step_confirm(chat_id, state):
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


# ============================================================
#  ثبت
# ============================================================

async def _submit(chat_id, state):
    props = _resolve_props(state)
    _log("VISIT", f"submit: selected={len(state.visit_selected_codes)} "
                  f"resolved={len(props)}")

    if not props:
        await send_text(chat_id, "⚠️ خطا: فایلی پیدا نشد.")
        state.visit_step = "idle"
        return

    if state.share_link:
        from ..share_links import record_link_event
        record_link_event(
            state.share_link,
            "visit",
            state.user_id,
            state.current_update_key,
        )

    persisted = save_lead({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "type": "visit_multi",
        "user_id": state.user_id,
        "chat_id": chat_id,
        "phone_source": "user_submitted_visit",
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
        f"📅 *درخواست بازدید جدید*",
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

    ok = False
    if persisted:
        ok = await notify_admins(
            admin_msg,
            event_type="visit.request",
            idempotency_key=f"visit:{state.user_id}:{state.current_update_key}:{','.join(sorted(str(p.get('code', '')) for p in props))}",
        )
    else:
        _log("VISIT", "request persistence failed; reporter notification skipped")
    _log("VISIT", f"admins notified: {ok} ok")

    if not persisted:
        msg = txt("visit_save_failed")
    elif ok:
        msg = txt("visit_success", name=display_name(state))
    else:
        msg = txt("visit_success_no_admin", name=display_name(state))
    await send_text(chat_id, msg, reply_markup=main_reply())

    # پاک کردن مقادیر موقت (نام و شماره می‌مانند)
    state.visit_step = "idle"
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    state.visit_note = ""
    state.visit_candidates = []
    state.visit_quick_mode = False


# ============================================================
#  Main handler
# ============================================================

async def handle(chat_id, state, text):
    step = state.visit_step

    # ========== چندانتخابی از جستجو ==========
    if step == "choose_from_session":
        await send_text(
            chat_id,
            "از دکمه‌های روی پیام لیست استفاده کن 👆\n"
            "می‌تونی چند تا انتخاب کنی، بعد «✅ تایید انتخاب»."
        )
        return

    # ========== درخواست کد ==========
    if step == "ask_codes":
        await _handle_codes(chat_id, state, text)
        return

    # ========== تأیید کدهای پیدا شده ==========
    if step == "direct_confirm":
        if text in ("✅ بله، ادامه", "✅ ادامه"):
            if state.visit_selected_codes:
                await _step_name(chat_id, state)
            else:
                await send_text(chat_id, "فایلی انتخاب نشده.")
            return
        if text in ("🔁 کدهای دیگه", "🔁"):
            state.visit_selected_codes = []
            state.visit_selected_props = {}
            await _step_ask_codes(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها استفاده کن 👆")
        return

    # ========== تأیید نام ==========
    if step == "name_confirm":
        if text == TEXTS.get("visit_name_confirm_yes", "✅ همین نام"):
            await _step_phone(chat_id, state)
            return
        if text == TEXTS.get("visit_name_confirm_no", "✏️ نام دیگه"):
            state.visit_name = ""
            state.visit_step = "name_input"
            await send_text(
                chat_id,
                txt("visit_name"),
                reply_markup=rk([[TEXTS["btn_menu"]]]),
            )
            return
        await send_text(
            chat_id,
            "از دکمه‌ها استفاده کن 👇",
            reply_markup=visit_name_confirm_reply(),
        )
        return

    # ========== ورود نام جدید ==========
    if step == "name_input":
        if len(text) < 2:
            await send_text(chat_id, txt("visit_name_short"))
            return
        state.visit_name = esc(text)[:60]
        if not state.name:
            state.name = state.visit_name.split()[0] if state.visit_name else ""
        await _step_phone(chat_id, state)
        return

    # ========== تأیید شماره ==========
    if step == "phone_choice":
        if text == TEXTS["visit_phone_confirm_yes"]:
            await _step_note(chat_id, state)
            return
        if text == TEXTS["visit_phone_confirm_no"]:
            state.visit_phone = ""
            state.visit_step = "phone_input"
            await send_text(
                chat_id,
                txt("visit_phone_input"),
                reply_markup=rk([[TEXTS["btn_menu"]]]),
            )
            return
        await send_text(chat_id, TEXTS.get("visit_confirm_hint"),
                        reply_markup=visit_phone_reply())
        return

    # ========== ورود شماره جدید ==========
    if step == "phone_input":
        phone = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await send_text(chat_id, txt("visit_phone_invalid"))
            return
        state.visit_phone = phone
        state.phone = phone
        await _step_note(chat_id, state)
        return

    # ========== توضیحات ==========
    if step == "note":
        t = text.strip()
        no_note_btn = TEXTS.get("visit_no_note", "⏭ توضیح ندارم")
        if t in (no_note_btn, "/skip", "ندارم", "ندارد", "بدون توضیح", "هیچ"):
            state.visit_note = ""
        else:
            state.visit_note = esc(t)[:500]
        await _step_confirm(chat_id, state)
        return

    # ========== تأیید نهایی ==========
    if step == "confirm":
        if text == TEXTS["visit_confirm_yes"]:
            await _submit(chat_id, state)
            return
        if text == TEXTS["visit_confirm_edit"]:
            await _step_note(chat_id, state)
            return
        await send_text(chat_id, TEXTS.get("visit_confirm_hint"),
                        reply_markup=visit_confirm_reply())
        return

    # ============================================================
#  Aliases برای سازگاری با callbacks.py قدیمی
# ============================================================

async def _ask_name(chat_id, state):
    """alias برای سازگاری با callbacks.py"""
    await _step_name(chat_id, state)


async def _ask_direct_codes(chat_id, state):
    """alias برای سازگاری با callbacks.py"""
    await _step_ask_codes(chat_id, state)


async def _ask_phone(chat_id, state):
    """alias"""
    await _step_phone(chat_id, state)
