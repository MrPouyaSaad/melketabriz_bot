# bot/flows/handoff.py
"""
جریان «صحبت با مشاور» — ۳ گزینه:
  ۱. 📍 لوکیشن دفتر (آدرس + تلفن + نقشه تعاملی)
  ۲. 🎁 جلسه رایگان مشاوره (نام + شماره → ثبت lead)
  ۳. 📞 تماس مستقیم (نمایش شماره ادمین)
"""

import re
import time

from ..constants import DIV, PHONE_RE_STR
from ..texts import txt, TEXTS
from ..money import to_fa
from ..state import display_name
from ..formatting import esc
from ..send import send_text, get_client
from ..leads import save_lead, notify_admins
from ..keyboards import (
    rk, handoff_start_reply, handoff_free_phone_confirm_reply,
    handoff_direct_kb, main_reply,
)
from ..state import UserState
from .. import config_loader as CFG
from .. import texts as _texts_module

PHONE_RE = re.compile(PHONE_RE_STR)


# ============================================================
#  شروع جریان
# ============================================================

async def start(chat_id, state: UserState, code: str = None):
    """
    شروع handoff.
    اگر code داده شود (از دکمه‌ی آگهی)، focus_code ذخیره می‌شود
    ولی مستقیماً به «تماس مستقیم» می‌رود (چون مشاور همان ادمین است).
    """
    state.handoff_step = "menu"
    state.handoff_action = ""
    state.focus_code = code

    # اگر از دکمه‌ی «تماس مشاور» روی آگهی آمده → مستقیم «تماس مستقیم»
    if code:
        await _show_direct(chat_id, state)
        return

    await send_text(
        chat_id,
        txt("handoff_intro"),
        reply_markup=handoff_start_reply(),
    )


# ============================================================
#  پردازش پیام (Reply Keyboard)
# ============================================================

async def handle(chat_id, state, text):
    step = state.handoff_step

    # منوی اصلی
    if text == TEXTS["btn_menu"]:
        state.reset_forms()
        await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
        return

    # ========== منوی انتخاب (menu) ==========
    if step == "menu":
        if text == TEXTS["handoff_btn_office"]:
            await _show_office(chat_id, state)
            return
        if text == TEXTS["handoff_btn_free"]:
            await _start_free(chat_id, state)
            return
        if text == TEXTS["handoff_btn_direct"]:
            await _show_direct(chat_id, state)
            return
        await send_text(chat_id, "از دکمه‌ها 👇",
                        reply_markup=handoff_start_reply())
        return

    # ========== جلسه رایگان — نام ==========
    if step == "free_name":
        name = esc(text).strip()
        if len(name) < 2:
            await send_text(chat_id, txt("handoff_free_name_short"))
            return
        state.handoff_free_name = name
        # اگر شماره از قبل داریم → تأیید
        if state.phone:
            state.handoff_step = "free_phone_confirm"
            await send_text(
                chat_id,
                txt("handoff_free_phone_confirm", phone=to_fa(state.phone)),
                reply_markup=handoff_free_phone_confirm_reply(),
            )
        else:
            state.handoff_step = "free_phone"
            await send_text(chat_id, txt("handoff_free_phone_input"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
        return

    # ========== جلسه رایگان — تأیید شماره ==========
    if step == "free_phone_confirm":
        if text == TEXTS["handoff_free_phone_yes"]:
            state.handoff_free_phone = state.phone
            await _submit_free(chat_id, state)
            return
        if text == TEXTS["handoff_free_phone_no"]:
            state.handoff_step = "free_phone"
            await send_text(chat_id, txt("handoff_free_phone_input"),
                            reply_markup=rk([[TEXTS["btn_menu"]]]))
            return
        await send_text(chat_id, "از دکمه‌ها 👇",
                        reply_markup=handoff_free_phone_confirm_reply())
        return

    # ========== جلسه رایگان — شماره جدید ==========
    if step == "free_phone":
        phone = text.translate(
            str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
        ).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await send_text(chat_id, txt("handoff_free_phone_invalid"))
            return
        state.handoff_free_phone = phone
        state.phone = phone
        await _submit_free(chat_id, state)
        return

    # ========== حالت ناشناخته ==========
    await send_text(chat_id, txt("handoff_intro"),
                    reply_markup=handoff_start_reply())


# ============================================================
#  گزینه‌ی ۱: لوکیشن دفتر
# ============================================================

async def _show_office(chat_id, state: UserState):
    state.handoff_step = "menu"  # از منو برگشت‌پذیر
    state.handoff_action = "office"

    if not CFG.OFFICE_ADDRESS:
        # اگر office در config نبود
        await send_text(chat_id, "⚠️ آدرس دفتر هنوز تنظیم نشده.",
                        reply_markup=main_reply())
        return

    # 1. متن آدرس + تلفن + ساعات
    text = txt(
        "handoff_office_text",
        address=CFG.OFFICE_ADDRESS,
        office_phone=to_fa(CFG.OFFICE_PHONE) if CFG.OFFICE_PHONE else "—",
        hours=CFG.OFFICE_HOURS or "—",
    )
    await send_text(chat_id, text, reply_markup=main_reply())

    # 2. لوکیشن زنده (نقشه تعاملی)
    if CFG.OFFICE_LAT and CFG.OFFICE_LNG:
        client = get_client()
        if client:
            try:
                await client.send_location(
                    chat_id,
                    latitude=CFG.OFFICE_LAT,
                    longitude=CFG.OFFICE_LNG,
                )
            except Exception as e:
                print(f"[HANDOFF] send_location failed: {e}")
                # fallback: لینک نقشه
                map_url = (
                    f"https://neshan.org/maps/places/"
                    f"{CFG.OFFICE_LAT}/{CFG.OFFICE_LNG}"
                )
                await send_text(chat_id, f"🗺 [مشاهده روی نقشه]({map_url})")


# ============================================================
#  گزینه‌ی ۲: جلسه رایگان مشاوره
# ============================================================

async def _start_free(chat_id, state: UserState):
    state.handoff_step = "free_name"
    state.handoff_action = "free"
    await send_text(chat_id, txt("handoff_free_name"))


async def _submit_free(chat_id, state: UserState):
    # ثبت در leads
    persisted = save_lead({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "type": "free_consult",
        "user_id": state.user_id,
        "chat_id": chat_id,
        "phone_source": "user_submitted_consultation",
        "name": state.handoff_free_name,
        "phone": state.handoff_free_phone,
        "source": "handoff_menu",
        "focus_code": state.focus_code,
    })

    # پیام به ادمین
    lines = [
        "📞 *درخواست مشاوره جدید*",
        DIV,
        f"👤 نام: {esc(state.handoff_free_name)}",
        f"📞 تلفن: `{state.handoff_free_phone}`",
    ]
    if state.focus_code:
        lines.append(f"📌 کد آگهی موردنظر: `{state.focus_code}`")
    lines.append(f"📅 {time.strftime('%Y-%m-%d %H:%M')}")
    if persisted:
        await notify_admins(
            "\n".join(lines),
            event_type="consultation.request",
            idempotency_key=f"consultation:{state.user_id}:{getattr(state, 'current_update_key', '')}:{state.focus_code or ''}",
        )
    else:
        await send_text(chat_id, txt("handoff_free_save_failed"), reply_markup=main_reply())
        state.handoff_step = "idle"
        state.handoff_action = ""
        state.handoff_free_name = ""
        state.handoff_free_phone = ""
        state.focus_code = None
        return

    # پیام موفقیت
    await send_text(
        chat_id,
        txt("handoff_free_success",
            name=display_name(state)),
        reply_markup=main_reply(),
    )

    # ریست
    state.handoff_step = "idle"
    state.handoff_action = ""
    state.handoff_free_name = ""
    state.handoff_free_phone = ""
    state.focus_code = None


# ============================================================
#  گزینه‌ی ۳: تماس مستقیم
# ============================================================

async def _show_direct(chat_id, state: UserState):
    state.handoff_step = "menu"  # برگشت‌پذیر به منوی handoff
    state.handoff_action = "direct"

    admin_name = _texts_module.ADMIN_NAME or "مشاور"
    admin_phone = _texts_module.ADMIN_PHONE or "—"

    text = txt(
        "handoff_direct_text",
        admin_name=admin_name,
        admin_phone=to_fa(admin_phone),
        hours=CFG.OFFICE_HOURS or "—",
    )
    await send_text(
        chat_id,
        text,
        reply_markup=handoff_direct_kb(admin_phone),
    )
