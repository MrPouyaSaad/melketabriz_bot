# bot/callbacks.py
"""
همه‌ی callback handlerها.
"""

import asyncio

from .formatting import esc
from .texts import TEXTS, txt
from .money import to_fa
from .state import get_state, remember_property
from .areas import ALL_AREAS, area_name, build_areas_menu_text, AREAS_GROUPS
from .keyboards import kb, groups_selection_kb, areas_of_groups_kb, main_reply
from .send import send_text, typing, get_client
from .api_client import fetch_property_by_code
from .images import _log, get_executor
from . import config_loader as CFG


async def cb_restart_bot(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.reset_forms()
    await answer(call, "🔄")
    from .flows.start import handle_start
    # ساخت یک شبه‌message برای handle_start
    class FakeMsg:
        pass
    fake = FakeMsg()
    fake.chat_id = chat_id
    fake.from_user = call.from_user
    await handle_start(fake)


async def set_markup(call, markup):
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_reply_markup(
                call.message.chat.id, call.message.message_id, reply_markup=markup)
    except Exception:
        pass


async def answer(call, text: str = ""):
    try:
        cl = get_client()
        if cl:
            await cl.answer_callback_query(call.id, text=text)
    except Exception:
        pass


# ============ area ============

async def cb_area_noop(call):
    await answer(call, "—")


async def cb_area_pick_group(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    gid = int(call.data[len("arpickg_"):])
    if gid in state.area_groups_selected:
        state.area_groups_selected.remove(gid)
        await answer(call, f"گروه {to_fa(gid)} حذف شد")
    else:
        state.area_groups_selected.append(gid)
        await answer(call, TEXTS["cb_added"])
    kb_rows = groups_selection_kb(state)
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_reply_markup(
                chat_id, call.message.message_id,
                reply_markup=kb(kb_rows) if kb_rows else None)
    except Exception:
        pass


async def cb_area_pick(call):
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
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_text(
                chat_id, call.message.message_id,
                build_areas_menu_text(state),
                reply_markup=kb(kb_rows) if kb_rows else None)
    except Exception:
        pass


# ============ visit single (از دکمه‌ی آگهی) ============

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
    from .flows.visit import _ask_name
    await _ask_name(chat_id, state)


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


# ============ visit multi (چندانتخابی) ============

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
        await answer(call, f"✅ اضافه شد ({to_fa(len(state.visit_selected_codes))})")

    _log("CB", f"vm toggle: code={code} selected={len(state.visit_selected_codes)}")

    # ✅ بازسازی کل کیبورد
    try:
        from .keyboards import visit_multi_kb
        cl = get_client()
        if cl:
            await cl.edit_message_reply_markup(
                chat_id, call.message.message_id,
                reply_markup=kb(visit_multi_kb(state)))
    except Exception as e:
        _log("CB", f"edit_markup failed: {e}")

        

async def cb_visit_multi_show(call):
    """نمایش لیست انتخاب‌شده‌ها."""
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
    """پاک کردن همه انتخاب‌ها."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_selected_codes = []
    await answer(call, "پاک شد")
    from .keyboards import visit_multi_kb
    try:
        cl = get_client()
        if cl:
            await cl.edit_message_reply_markup(
                chat_id, call.message.message_id,
                reply_markup=kb(visit_multi_kb(state)))
    except Exception:
        pass


async def cb_visit_multi_done(call):
    """تایید انتخاب‌ها → نام."""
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
    from .flows.visit import _ask_name
    await _ask_name(chat_id, state)


async def cb_visit_multi_skip(call):
    """رد کردن کامل."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_step = "idle"
    state.visit_selected_codes = []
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
        f"خوشحالم که پسندیدی{display_name(state)} 😊\nبرای بازدید، «{TEXTS['btn_visit_start']}» رو بزن."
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


# ============ advisor / remove ============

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
    await ho_start(chat_id, state, code)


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
        state.visit_step = "name"
        try:
            await set_markup(call, None)
        except Exception:
            pass
        from .flows.visit import _ask_name
        await _ask_name(chat_id, state)
    else:
        await send_text(chat_id, "فایلی انتخاب نشده.")


async def cb_visit_direct_again(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.visit_selected_codes = []
    state.visit_selected_props = {}
    state.visit_step = "direct_codes"
    await answer(call, "🔁")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    from .flows.visit import _ask_direct_codes
    await _ask_direct_codes(chat_id, state)


# ============ handler map ============
# ⚠️ ترتیب مهم است:
#   1. continue_* (ساده)
#   2. vm_* (visit multi) — قبل از visit_
#   3. visit_* (visit single)
#   4. بقیه

CALLBACK_HANDLERS = [
        (lambda d: d == "restart_bot", cb_restart_bot),
    (lambda d: d == "continue_yes", handle_continue_yes),
    (lambda d: d == "continue_no", handle_continue_no),
    (lambda d: d == "arno", cb_area_noop),
    (lambda d: d.startswith("arpickg_"), cb_area_pick_group),
    (lambda d: d.startswith("arpick_"), cb_area_pick),
    
    # ✅ visit multi — قبل از visit_
    (lambda d: d == "vm_done", cb_visit_multi_done),
    (lambda d: d == "vm_clear", cb_visit_multi_clear),
    (lambda d: d == "vm_show", cb_visit_multi_show),
    (lambda d: d == "vm_skip", cb_visit_multi_skip),
    (lambda d: d.startswith("vm_"), cb_visit_multi_toggle),
    
    (lambda d: d == "v_direct_ok", cb_visit_direct_ok),
    (lambda d: d == "v_direct_again", cb_visit_direct_again),
    # visit single
    (lambda d: d.startswith("vprop_"), cb_visit_prop),
    (lambda d: d == "vskip", cb_visit_skip),
    (lambda d: d.startswith("visit_"), cb_visit_from_prop),
    (lambda d: d.startswith("story_"), cb_story),
    (lambda d: d.startswith("like_"), cb_like),
    (lambda d: d.startswith("dis_"), cb_dislike),
    (lambda d: len(d) > 4 and d.startswith("dr") and d[2] in "1234" and d[3] == "_",
     cb_dislike_reason),
    (lambda d: d.startswith("adv_"), cb_advisor),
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

