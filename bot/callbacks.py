# bot/callbacks.py
"""
همه‌ی callback handlerها.
"""

import asyncio
import time

from .formatting import esc
from .texts import TEXTS, txt
from .money import to_fa
from .state import get_state, remember_property
from .areas import (
    ALL_AREAS, area_name, build_areas_menu_text,
    AREAS_GROUPS, build_groups_menu_text,
)
from .keyboards import (
    kb, groups_selection_kb, areas_of_groups_kb, main_reply,
    visit_multi_kb,
)
from .send import send_text, typing, get_client
from .api_client import fetch_property_by_code
from .images import get_executor
from . import config_loader as CFG
from .constants import DIV


# ============ لاگ محلی ============

def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


# ============ helpers ============

async def set_markup(call, markup):
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_reply_markup(
                call.message.chat.id, call.message.message_id,
                reply_markup=markup)
    except Exception:
        pass


async def answer(call, text: str = ""):
    try:
        cl = get_client()
        if cl:
            await cl.answer_callback_query(call.id, text=text)
    except Exception:
        pass


async def edit_message(call, text, markup):
    """ویرایش متن + کیبورد با هم."""
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=text,
                reply_markup=markup,
            )
    except Exception as e:
        _log("CB", f"edit_message failed: {e}")


# ============ restart ============

async def cb_restart_bot(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.reset_forms()
    await answer(call, "🔄")
    from .flows.start import handle_start

    class FakeMsg:
        pass
    fake = FakeMsg()
    fake.chat_id = chat_id
    fake.from_user = call.from_user
    await handle_start(fake)


# ============ area — گروه‌ها (Inline) ============

async def cb_area_noop(call):
    await answer(call, "—")


async def cb_area_pick_group(call):
    """
    انتخاب/حذف گزینه (Inline).
    بعد از هر کلیک، کیبورد را بازسازی می‌کند.
    """
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    gid = int(call.data[len("arpickg_"):])
    if gid in state.area_groups_selected:
        state.area_groups_selected.remove(gid)
        await answer(call, f"گزینه {to_fa(gid)} حذف شد")
    else:
        state.area_groups_selected.append(gid)
        await answer(call, f"✅ گزینه {to_fa(gid)}")

    # بازسازی کیبورد با دکمه‌های عملیات
    kb_rows = groups_selection_kb(state)
    action_rows = [
        [("✅ تایید گزینه‌ها", "grp_done")],
        [("🔄 پاک کردن", "grp_clear"), ("➡️ بدون فیلتر", "grp_skip")],
        [("⬅️ برگشت", "grp_back"), ("🏠 منو", "back_menu")],
    ]
    all_rows = kb_rows + action_rows
    new_text = build_groups_menu_text(state)
    await edit_message(call, new_text, kb(all_rows))


async def cb_grp_done(call):
    """
    ✅ تایید گزینه‌ها → همه‌ی مناطق داخل گزینه‌های انتخاب‌شده
    به‌طور خودکار به state.area_ids اضافه می‌شوند → مستقیم به summary.
    """
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)

    if not state.area_groups_selected:
        await answer(call, "⚠️ هیچ گزینه‌ای انتخاب نکردی")
        return

    # جمع‌آوری همه‌ی مناطق از گزینه‌های انتخاب‌شده
    state.area_ids = []
    for gid in state.area_groups_selected:
        items = AREAS_GROUPS.get(gid, [])
        for name, aid in items:
            if aid and aid not in state.area_ids:
                state.area_ids.append(aid)

    _log("CB", f"grp_done: {len(state.area_groups_selected)} groups → "
               f"{len(state.area_ids)} areas selected")

    await answer(call, f"✅ {to_fa(len(state.area_ids))} منطقه انتخاب شد")

    # حذف کیبورد
    await set_markup(call, None)

    # مستقیم به summary
    from .flows.search import ask_summary
    await ask_summary(chat_id, state)


async def cb_grp_clear(call):
    """🔄 پاک کردن گزینه‌ها."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.area_groups_selected = []
    state.area_ids = []
    await answer(call, "پاک شد")

    kb_rows = groups_selection_kb(state)
    action_rows = [
        [("✅ تایید گزینه‌ها", "grp_done")],
        [("🔄 پاک کردن", "grp_clear"), ("➡️ بدون فیلتر", "grp_skip")],
        [("⬅️ برگشت", "grp_back"), ("🏠 منو", "back_menu")],
    ]
    all_rows = kb_rows + action_rows
    new_text = build_groups_menu_text(state)
    await edit_message(call, new_text, kb(all_rows))


async def cb_grp_skip(call):
    """➡️ بدون فیلتر → area_ids خالی → مستقیم به summary."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.area_ids = []
    state.area_groups_selected = []
    await answer(call, "بدون فیلتر")
    await set_markup(call, None)
    from .flows.search import ask_summary
    await ask_summary(chat_id, state)


async def cb_grp_back(call):
    """⬅️ برگشت به مرحله‌ی قیمت."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.price_min = None
    state.price_max = None
    await answer(call, "⬅️")
    await set_markup(call, None)
    from .flows.search import ask_price
    await ask_price(chat_id, state)


# ============ area — مناطق (Inline) — legacy ============

async def cb_area_pick(call):
    """انتخاب/حذف منطقه (legacy)."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    aid = call.data[len("arpick_"):]
    if aid not in ALL_AREAS:
        await answer(call, TEXTS["cb_not_found"])
        return
    if aid in state.area_ids:
        state.area_ids.remove(aid)
        await answer(call, "حذف شد")
    else:
        state.area_ids.append(aid)
        await answer(call, f"✅ {area_name(aid)}")
    kb_rows = areas_of_groups_kb(state)
    action_rows = [
        [("✅ تایید مناطق", "ar_done")],
        [("🔄 پاک کردن", "ar_clear"), ("⬅️ تغییر گزینه‌ها", "ar_back_groups")],
        [("⬅️ برگشت", "ar_back"), ("🏠 منو", "back_menu")],
    ]
    all_rows = kb_rows + action_rows
    new_text = build_areas_menu_text(state)
    await edit_message(call, new_text, kb(all_rows))


# ============ ar_* (legacy — برای سازگاری) ============

async def cb_ar_done(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    if not state.area_ids:
        await answer(call, "⚠️ هیچ منطقه‌ای انتخاب نکردی")
        return
    await answer(call, "✅")
    await set_markup(call, None)
    from .flows.search import ask_summary
    await ask_summary(chat_id, state)


async def cb_ar_clear(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.area_ids = []
    await answer(call, "پاک شد")
    from .flows.search import send_areas_menu
    await send_areas_menu(chat_id, state)


async def cb_ar_back_groups(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.area_step = "choose_groups"
    await answer(call, "⬅️")
    from .flows.search import send_groups_menu
    await send_groups_menu(chat_id, state)


async def cb_ar_back(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.price_min = None
    state.price_max = None
    await answer(call, "⬅️")
    from .flows.search import ask_price
    await ask_price(chat_id, state)


# ============ visit single ============

async def cb_visit_prop(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("vprop_"):].strip()
    prop = state.shown.get(code)
    if not prop:
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                get_executor(), fetch_property_by_code, code)
        except Exception:
            prop = None
    if not prop:
        await answer(call, TEXTS["cb_not_found"])
        return
    remember_property(state, prop)
    state.visit_prop = prop
    await answer(call, "📅")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    from .flows.visit import _step_name
    await _step_name(chat_id, state)


async def cb_visit_skip(call):
    state = get_state(call.from_user.id)
    state.visit_step = "idle"
    await answer(call, TEXTS["cb_fine"])
    await set_markup(call, None)


async def cb_visit_from_prop(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("visit_"):].strip()
    await answer(call, "📅")
    from .flows.visit import start
    await start(chat_id, state, prop_code=code)


# ============ visit multi ============

async def cb_visit_multi_toggle(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("vm_"):].strip()

    prop = state.shown.get(code)
    if not prop:
        for p in state.visit_candidates:
            if str(p.get("code", "")) == code:
                prop = p
                break

    if code in state.visit_selected_codes:
        state.visit_selected_codes.remove(code)
        state.visit_selected_props.pop(code, None)
        await answer(call, "حذف شد")
    else:
        state.visit_selected_codes.append(code)
        if prop:
            state.visit_selected_props[code] = prop
        await answer(call, f"✅ ({to_fa(len(state.visit_selected_codes))})")

    _log("CB", f"vm toggle: code={code} selected={len(state.visit_selected_codes)}")

    count = len(state.visit_selected_codes)
    new_text = (
        f"📅 *درخواست بازدید*\n"
        f"{DIV}\n"
        f"از بین آگهی‌های جستجوی اخیر، کدوم‌ها رو برای بازدید مدنظر داری؟\n"
        f"می‌تونی چند تا انتخاب کنی.\n\n"
        f"_(تا الان {to_fa(count)} آگهی انتخاب شده)_"
    )
    new_markup = kb(visit_multi_kb(state))
    await edit_message(call, new_text, new_markup)


async def cb_visit_multi_show(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    if not state.visit_selected_codes:
        await answer(call, "هنوز چیزی انتخاب نکردی")
        return
    props = [state.shown.get(c) for c in state.visit_selected_codes]
    props = [p for p in props if p]
    lines = [f"📋 *{to_fa(len(props))} فایل انتخاب‌شده:*"]
    for i, prop in enumerate(props, start=1):
        lines.append(f"{to_fa(i)}. {esc(prop.get('title')) or '—'} | کد `{prop.get('code')}`")
    await answer(call, "📋")
    await send_text(chat_id, "\n".join(lines))


async def cb_visit_multi_clear(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    await answer(call, "پاک شد")

    new_text = (
        f"📅 *درخواست بازدید*\n"
        f"{DIV}\n"
        f"از بین آگهی‌های جستجوی اخیر، کدوم‌ها رو برای بازدید مدنظر داری؟\n"
        f"می‌تونی چند تا انتخاب کنی.\n\n"
        f"_(تا الان ۰ آگهی انتخاب شده)_"
    )
    await edit_message(call, new_text, kb(visit_multi_kb(state)))


async def cb_visit_multi_done(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    if not state.visit_selected_codes:
        await answer(call, "هیچ فایلی انتخاب نکردی")
        return
    await answer(call, f"✅ {to_fa(len(state.visit_selected_codes))} فایل")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    from .flows.visit import _step_name
    await _step_name(chat_id, state)


async def cb_visit_multi_skip(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_step = "idle"
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    await answer(call, "باشه")
    try:
        await set_markup(call, None)
    except Exception:
        pass


# ============ like / dislike ============

async def cb_like(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("like_"):].strip()
    prop = state.shown.get(code)
    if not prop and state.code_prop and str(state.code_prop.get("code", "")).strip() == code:
        prop = state.code_prop
    if not prop:
        await answer(call, TEXTS["cb_not_in_memory"])
        return
    state.liked[code] = prop
    state.disliked.discard(code)
    area = prop.get("area") or ""
    la = state.prefs.setdefault("liked_areas", {})
    if area:
        la[area] = la.get(area, 0) + 1
    sp = __import__("bot.money", fromlist=["to_float"]).to_float(prop.get("space"))
    if sp:
        state.prefs.setdefault("liked_spaces", []).append(sp)
    await answer(call, TEXTS["cb_saved"])
    from .keyboards import liked_kb
    await set_markup(call, liked_kb(code))
    await typing(chat_id, 0.5)
    from .state import display_name
    await send_text(
        chat_id,
        f"خوشحالم که پسندیدی{display_name(state)} 😊\n"
        f"برای بازدید، «{TEXTS['btn_visit_start']}» رو بزن."
    )


async def cb_dislike(call):
    state = get_state(call.from_user.id)
    code = call.data[len("dis_"):].strip()
    if code not in state.shown and not (
        state.code_prop and str(state.code_prop.get("code", "")).strip() == code
    ):
        await answer(call, TEXTS["cb_not_in_memory"])
        return
    await answer(call, "👎")
    from .keyboards import dislike_reason_kb
    await set_markup(call, dislike_reason_kb(code))
    await send_text(call.message.chat.id, "مشکلش چیه؟ 🙏")


async def cb_dislike_reason(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[4:].strip()
    state.disliked.add(code)
    state.liked.pop(code, None)
    await answer(call, TEXTS["cb_continue"])
    await set_markup(call, None)
    await send_text(chat_id, "یادداشت شد. پیشنهادهای بعدی رو با سلیقه‌ی تو می‌چینم.")


# ============ advisor ============

async def cb_advisor(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("adv_"):].strip()
    await answer(call, "📞")

    if code not in state.shown:
        if state.code_prop and str(state.code_prop.get("code", "")).strip() == code:
            remember_property(state, state.code_prop)
        elif code in state.liked:
            remember_property(state, state.liked[code])

    state.reset_forms()
    from .flows.handoff import start as ho_start
    await ho_start(chat_id, state, code=code)


# ============ copy phone ============

async def cb_copy_phone(call):
    phone = call.data[len("copyphone_"):].strip()
    if not phone:
        await answer(call, "شماره‌ای موجود نیست")
        return
    await answer(call, f"📱 {to_fa(phone)}")


async def cb_back_menu(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.reset_forms()
    await answer(call, "🏠")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())


# ============ remove ============

async def cb_remove(call):
    state = get_state(call.from_user.id)
    code = call.data[len("rm_"):]
    state.liked.pop(code, None)
    await answer(call, TEXTS["cb_removed"])
    await set_markup(call, None)


# ============ story ============

async def cb_story(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    code = call.data[len("story_"):].strip()
    await answer(call, "📸")
    from .flows.story import handle_callback_story
    await handle_callback_story(call, code)


# ============ continue ============

async def handle_continue_yes(call):
    user_id = call.from_user.id
    await answer(call, TEXTS["cb_continue"])
    await set_markup(call, None)
    from .flows.search import run_send_session
    asyncio.create_task(run_send_session(user_id, call.message.chat.id))


async def handle_continue_no(call):
    user_id = call.from_user.id
    state = get_state(user_id)
    state.send_cancel = True
    await answer(call, TEXTS["cb_fine"])
    await set_markup(call, None)
    from .flows.search import finalize_send
    await finalize_send(user_id, call.message.chat.id)


async def cb_visit_direct_ok(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    await answer(call, "✅")
    if state.visit_selected_codes:
        try:
            await set_markup(call, None)
        except Exception:
            pass
        from .flows.visit import _step_name
        await _step_name(chat_id, state)
    else:
        await send_text(chat_id, "فایلی انتخاب نشده.")


async def cb_visit_direct_again(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    await answer(call, "🔁")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    from .flows.visit import _step_ask_codes
    await _step_ask_codes(chat_id, state)


# ============ handler map ============

CALLBACK_HANDLERS = [
    (lambda d: d == "restart_bot", cb_restart_bot),
    (lambda d: d == "back_menu", cb_back_menu),
    (lambda d: d == "continue_yes", handle_continue_yes),
    (lambda d: d == "continue_no", handle_continue_no),
    (lambda d: d == "arno", cb_area_noop),
    (lambda d: d.startswith("arpickg_"), cb_area_pick_group),
    (lambda d: d.startswith("arpick_"), cb_area_pick),

    # area actions (Inline)
    (lambda d: d == "grp_done", cb_grp_done),
    (lambda d: d == "grp_clear", cb_grp_clear),
    (lambda d: d == "grp_skip", cb_grp_skip),
    (lambda d: d == "grp_back", cb_grp_back),
    (lambda d: d == "ar_done", cb_ar_done),
    (lambda d: d == "ar_clear", cb_ar_clear),
    (lambda d: d == "ar_back_groups", cb_ar_back_groups),
    (lambda d: d == "ar_back", cb_ar_back),

    # visit multi — قبل از visit_
    (lambda d: d == "vm_done", cb_visit_multi_done),
    (lambda d: d == "vm_clear", cb_visit_multi_clear),
    (lambda d: d == "vm_show", cb_visit_multi_show),
    (lambda d: d == "vm_skip", cb_visit_multi_skip),
    (lambda d: d.startswith("vm_"), cb_visit_multi_toggle),

    (lambda d: d == "v_direct_ok", cb_visit_direct_ok),
    (lambda d: d == "v_direct_again", cb_visit_direct_again),
    (lambda d: d.startswith("vprop_"), cb_visit_prop),
    (lambda d: d == "vskip", cb_visit_skip),
    (lambda d: d.startswith("visit_"), cb_visit_from_prop),
    (lambda d: d.startswith("story_"), cb_story),
    (lambda d: d.startswith("like_"), cb_like),
    (lambda d: d.startswith("dis_"), cb_dislike),
    (lambda d: len(d) > 4 and d.startswith("dr") and d[2] in "1234" and d[3] == "_",
     cb_dislike_reason),
    (lambda d: d.startswith("adv_"), cb_advisor),
    (lambda d: d.startswith("copyphone_"), cb_copy_phone),
    (lambda d: d.startswith("rm_"), cb_remove),
]


async def handle_callback(call):
    data = call.data or ""
    for pred, handler in CALLBACK_HANDLERS:
        if pred(data):
            try:
                await handler(call)
            except Exception as e:
                print(f"[CB] error {data}: {e}")
                try:
                    await answer(call, TEXTS["cb_error"])
                except Exception:
                    pass
            return
    await answer(call, TEXTS["cb_unknown"])