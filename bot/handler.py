# bot/handler.py
"""
مسیریابی پیام‌ها به جریان‌های مناسب.
"""

import time

from .texts import TEXTS, txt
from .state import get_state, display_name
from .keyboards import main_reply, rk
from .send import send_text
from . import config_loader as CFG
from .flows import start as flow_start
from .flows import search as flow_search
from .flows import visit as flow_visit
from .flows import sale as flow_sale
from .flows import code as flow_code
from .flows import story as flow_story
from .flows import handoff as flow_handoff
from .constants import GREETING_WORDS
from .formatting import esc


async def handle_message(msg):
    text = (msg.text or "").strip()
    user_id = msg.from_user.id
    chat_id = msg.chat_id

    print(f"[{time.strftime('%H:%M:%S')}] [CHAT_ID] User: {msg.from_user.first_name} | Chat ID: {chat_id} | Text: {text[:20]}")

    state = get_state(user_id)
    if not state.name:
        fn = getattr(msg.from_user, "first_name", None)
        if fn:
            state.name = esc(fn)[:30]

    # ===== دستورات =====
    if text == "/start":
        await flow_start.handle_start(msg)
        return
    if text == "/cancel":
        if state.send_active:
            state.send_cancel = True
        state.reset_forms()
        await send_text(chat_id, TEXTS["error_cancelled"], reply_markup=main_reply())
        return

    # ===== منوی config =====
    if CFG.MAIN_MENU_CFG:
        for btn in CFG.MAIN_MENU_CFG:
            if text == btn.get("title"):
                action = btn.get("action", "")
                if action == "menu_visit":
                    state.reset_forms()
                    await flow_visit.start(chat_id, state)
                    return
                if action == "menu_search":
                    state.reset_forms()
                    await flow_search.ask_trade(chat_id, state)
                    return
                if action == "menu_search_code":
                    state.reset_forms()
                    state.code_step = "waiting"
                    await send_text(chat_id, txt("code_prompt"),
                                    reply_markup=rk([[TEXTS["btn_menu"]]]))
                    return
                if action == "menu_sale":
                    state.reset_forms()
                    await flow_sale.ask(chat_id, state, "ptype")
                    return
                if action == "menu_support":
                    state.reset_forms()
                    await flow_handoff.start(chat_id, state)
                    return
                if action == "menu_story":
                    state.reset_forms()
                    state.story_step = "waiting"
                    await send_text(chat_id, txt("story_prompt"),
                                    reply_markup=rk([[TEXTS["btn_menu"]]]))
                    return
                if action == "menu_start":
                    state.reset_forms()
                    await flow_start.handle_start(msg)
                    return

    # ===== fallback دکمه‌های پیش‌فرض =====
    if text == TEXTS["btn_visit_start"]:
        state.reset_forms()
        await flow_visit.start(chat_id, state)
        return
    if text == TEXTS["menu_search"]:
        state.reset_forms()
        await flow_search.ask_trade(chat_id, state)
        return
    if text == TEXTS["btn_new_search"]:
        state.reset_forms()
        await flow_search.ask_trade(chat_id, state)
        return
    if text == TEXTS["menu_search_code"]:
        state.reset_forms()
        state.code_step = "waiting"
        await send_text(chat_id, txt("code_prompt"),
                        reply_markup=rk([[TEXTS["btn_menu"]]]))
        return
    if text == TEXTS["menu_sale"]:
        state.reset_forms()
        await flow_sale.ask(chat_id, state, "ptype")
        return
    if text == TEXTS["menu_support"]:
        state.reset_forms()
        await flow_handoff.start(chat_id, state)
        return
    if text == TEXTS["menu_story"]:
        state.reset_forms()
        state.story_step = "waiting"
        await send_text(chat_id, txt("story_prompt"),
                        reply_markup=rk([[TEXTS["btn_menu"]]]))
        return
    if text == TEXTS["btn_menu"]:
        state.clear_send()
        state.reset_forms()
        await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
        return
    if text == TEXTS["btn_cancel_send"]:
        if state.send_active:
            state.send_cancel = True
            await send_text(chat_id, TEXTS["error_send_stopping"],
                            reply_markup=main_reply())
        else:
            await send_text(chat_id, TEXTS["error_no_send"],
                            reply_markup=main_reply())
        return
    if text == TEXTS["btn_cancel_sale"]:
        state.reset_forms()
        await send_text(chat_id, txt("sale_cancelled"), reply_markup=main_reply())
        return

    # ===== جریان‌های فعال =====
    if state.visit_step != "idle":
        await flow_visit.handle(chat_id, state, text)
        return
    if state.code_step != "idle":
        await flow_code.handle(chat_id, state, text)
        return
    if state.story_step != "idle":
        await flow_story.handle(chat_id, state, text)
        return
    if state.ho_step != "idle":
        await flow_handoff.handle(chat_id, state, text)
        return
    if state.sale_step != "idle":
        await flow_sale.handle(chat_id, state, text)
        return
    if state.step == "area_pick":
        await flow_search.handle_area_pick(chat_id, state, text)
        return
    if state.step != "idle":
        await flow_search.handle_wizard(chat_id, user_id, state, text)
        return

    # ===== سلام =====
    if any(w in text.lower() for w in GREETING_WORDS) and len(text) < 25:
        await send_text(chat_id, TEXTS["greeting_any"],
                        reply_markup=main_reply())
        return
    await send_text(chat_id, TEXTS["error_generic"], reply_markup=main_reply())


async def handle_update(update):
    from .callbacks import handle_callback
    if update.message:
        await handle_message(update.message)
    else:
        if update.callback_query:
            await handle_callback(update.callback_query)