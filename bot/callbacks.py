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
    AREAS_GROUPS, build_groups_menu_text, area_ids_for_groups,
)
from .keyboards import (
    kb, groups_selection_kb, areas_of_groups_kb, main_reply,
    visit_multi_kb,
)
from .analytics import record_button_click
from .owner_features import set_current_user, resolve_verified_owner
from .user_registry import upsert_user, record_interaction
from .analytics import runtime_bot_id
from .send import send_text, typing, get_client
from .api_client import fetch_property_by_code
from .images import get_executor
from . import config_loader as CFG
from .constants import DIV
from core.feature_flags import callback_feature, enabled_for_bot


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
    state.area_all_selected = False
    if gid in state.area_groups_selected:
        state.area_groups_selected.remove(gid)
        await answer(call, f"گزینه {to_fa(gid)} حذف شد")
    else:
        state.area_groups_selected.append(gid)
        await answer(call, f"✅ گزینه {to_fa(gid)}")

    # Inline buttons are only group toggles.  Actions stay in the bottom
    # reply keyboard so the selector remains one-stage on mobile.
    kb_rows = groups_selection_kb(state)
    new_text = build_groups_menu_text(state)
    await edit_message(call, new_text, kb(kb_rows))


async def cb_grp_done(call):
    """Legacy inline action: route old two-stage messages to the new page."""
    await _redirect_legacy_area_callback(call)


async def cb_grp_clear(call):
    """Legacy clear action: show the new group-only page."""
    uid = call.from_user.id
    state = get_state(uid)
    state.area_groups_selected = []
    state.area_ids = []
    state.area_all_selected = False
    await _redirect_legacy_area_callback(call, notice="پاک شد")


async def cb_grp_skip(call):
    """Legacy no-filter action: route to the explicit all-areas choice."""
    await _redirect_legacy_area_callback(call)


async def cb_grp_back(call):
    """Legacy inline back action: route to the new group-only page."""
    await _redirect_legacy_area_callback(call)


async def _redirect_legacy_area_callback(call, notice=""):
    """Bring any old area message to the current one-stage selector."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    state.area_step = "choose_groups"
    await answer(call, notice or "این انتخاب قدیمی است؛ گروه‌های مناطق را انتخاب کن.")
    await set_markup(call, None)
    from .flows.search import send_groups_menu
    await send_groups_menu(chat_id, state)


# ============ area — مناطق (Inline) — legacy ============

async def cb_area_pick(call):
    """Legacy neighbourhood callback: redirect to group selection."""
    uid = call.from_user.id
    state = get_state(uid)
    aid = call.data[len("arpick_"):]
    if aid not in ALL_AREAS:
        await answer(call, TEXTS["cb_not_found"])
        return
    group_id = next((gid for gid, items in AREAS_GROUPS.items()
                     if any(item_id == aid for _name, item_id in items)), None)
    if group_id is not None and group_id not in state.area_groups_selected:
        state.area_groups_selected.append(group_id)
    state.area_ids = area_ids_for_groups(state.area_groups_selected)
    await _redirect_legacy_area_callback(call)


# ============ ar_* (legacy — برای سازگاری) ============

async def cb_ar_done(call):
    await _redirect_legacy_area_callback(call)


async def cb_ar_clear(call):
    uid = call.from_user.id
    state = get_state(uid)
    state.area_ids = []
    state.area_groups_selected = []
    state.area_all_selected = False
    await _redirect_legacy_area_callback(call, notice="پاک شد")


async def cb_ar_back_groups(call):
    await _redirect_legacy_area_callback(call)


async def cb_ar_back(call):
    await _redirect_legacy_area_callback(call)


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
    state.clear_send()
    state.reset_forms()
    await answer(call, "🏠")
    try:
        await set_markup(call, None)
    except Exception:
        pass
    await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())


async def cb_share_assistant(call):
    await answer(call, "📋")
    from .flows.share import send_copy_link
    await send_copy_link(call.message.chat.id, bale_user_id=call.from_user.id)


async def cb_search_back(call):
    """Back control for free-form search inputs after the reply keyboard is hidden."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    await answer(call, "⬅️")
    await set_markup(call, None)
    from .flows.search import ask_price, ask_space, ask_space_max, ask_ptype
    if state.step == "space_min":
        state.space_min = None
        await ask_ptype(chat_id, state)
    elif state.step == "space_max":
        state.space_max = None
        await ask_space(chat_id, state)
    elif state.step == "price_min":
        state.price_min = None
        if state.ptype == "آپارتمان":
            await ask_space_max(chat_id, state)
        else:
            await ask_ptype(chat_id, state)
    elif state.step == "price_max":
        state.price_max = None
        await ask_price(chat_id, state)


async def cb_search_any(call):
    """Accept an open bound from the inline helper controls."""
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    await answer(call, "✅ مهم نیست")
    await set_markup(call, None)
    from .flows.search import ask_area, ask_price_max, ask_price
    if state.step == "space_max":
        state.space_max = None
        await ask_price(chat_id, state)
    elif state.step == "price_min":
        state.price_min = None
        await ask_price_max(chat_id, state)
    elif state.step == "price_max":
        state.price_max = None
        await ask_area(chat_id, state)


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


async def cb_comparison(call):
    from .flows import comparison
    state = get_state(call.from_user.id)
    action = (call.data or "")[len("comparison_"):]
    await answer(call)
    if action.startswith("priority_"):
        await comparison.choose_priority(call.message.chat.id, state, action[len("priority_"):])
    elif action in {"back", "cancel", "restart"}:
        await comparison.control(call.message.chat.id, state, action)


async def cb_catalog(call):
    from .flows import catalog
    await answer(call)
    await catalog.handle_callback(call.message.chat.id, get_state(call.from_user.id),
                                  (call.data or "")[len("catalog_"):])


# ============ continue ============

async def handle_continue_yes(call):
    user_id = call.from_user.id
    await answer(call, TEXTS["cb_continue"])
    from .flows.search import load_next_link_page, run_send_session
    state = get_state(user_id)
    if state.share_link:
        mode = (state.share_link.get("filters") or {}).get("mode", "filters")
        if mode == "codes":
            if state.send_buffer:
                await set_markup(call, None)
                asyncio.create_task(run_send_session(user_id, call.message.chat.id))
            return
        loaded = await load_next_link_page(user_id, call.message.chat.id, state)
        if loaded or state.send_buffer:
            await set_markup(call, None)
            asyncio.create_task(run_send_session(user_id, call.message.chat.id))
        elif not state.send_link_has_more:
            await set_markup(call, None)
        return
    await set_markup(call, None)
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
    (lambda d: d == "share_assistant", cb_share_assistant),
    (lambda d: d == "search_back", cb_search_back),
    (lambda d: d == "search_any", cb_search_any),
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
    (lambda d: d.startswith("comparison_"), cb_comparison),
    (lambda d: d.startswith("catalog_"), cb_catalog),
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
    feature = callback_feature(data)
    if feature in {"property_pdf", "property_comparison"}:
        from .smart_tools import smart_tools_visible
        if not smart_tools_visible():
            state = get_state(call.from_user.id)
            if feature == "property_pdf":
                from .flows.catalog import clear
                clear(state)
            else:
                state.comparison_step = "idle"
                state.comparison_first = state.comparison_second = None
            await answer(call, "ابزارهای هوشمند موقتاً در دسترس نیستند.")
            return
    if feature and not enabled_for_bot(runtime_bot_id(), feature):
        if feature == "property_pdf":
            from .flows.catalog import clear
            clear(get_state(call.from_user.id))
        if feature == "property_comparison":
            state = get_state(call.from_user.id)
            state.comparison_step = "idle"
            state.comparison_first = state.comparison_second = None
        await answer(call, "این امکان برای این بات غیرفعال است.")
        return
    set_current_user(call.from_user.id)
    resolve_verified_owner(call.from_user.id, getattr(call.message, "chat_id", None))
    try:
        upsert_user(bot_id=runtime_bot_id(), bale_user_id=call.from_user.id,
                    chat_id=getattr(call.message, "chat_id", None),
                    first_name=getattr(call.from_user, "first_name", "") or "",
                    last_name=getattr(call.from_user, "last_name", "") or "",
                    username=getattr(call.from_user, "username", "") or "")
        record_interaction(bot_id=runtime_bot_id(), bale_user_id=call.from_user.id,
                           chat_id=getattr(call.message, "chat_id", None),
                           update_key="callback:" + str(call.id), event_type="callback.received")
    except Exception as exc:
        _log("CB", f"user sync failed: {type(exc).__name__}")
    callback_state = get_state(call.from_user.id)
    callback_state.user_id = str(call.from_user.id)
    callback_state.current_update_key = str(getattr(call, "id", "") or "")
    for pred, handler in CALLBACK_HANDLERS:
        if pred(data):
            try:
                await handler(call)
                user = getattr(call, "from_user", None)
                message = getattr(call, "message", None)
                user_id = getattr(user, "id", None)
                chat_id = getattr(message, "chat_id", None)
                message_id = getattr(message, "message_id", None)
                fixed_id = "callback." + data.split("_", 1)[0]
                record_button_click(user_id=user_id, chat_id=chat_id, update_key=getattr(call, "id", None), message_id=message_id, button_id=fixed_id, button_label=data, menu_step="callback")
            except Exception as e:
                print(f"[CB] error {data}: {e}")
                try:
                    await answer(call, TEXTS["cb_error"])
                except Exception:
                    pass
            return
    await answer(call, TEXTS["cb_unknown"])
