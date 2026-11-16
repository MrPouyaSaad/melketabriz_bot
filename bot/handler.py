# bot/handler.py
"""
مسیریابی پیام‌ها به جریان‌های مناسب + ثبت کاربران + messages.jsonl.
"""

import json
import os
import time
from pathlib import Path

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
from .leads import save_lead, notify_admins, send_to_user


BASE_DIR = Path(__file__).parent.parent
USERS_FILE = BASE_DIR / "users.jsonl"
MESSAGES_FILE = BASE_DIR / "messages.jsonl"


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


def _save_user(user_id: int, chat_id: int, username: str,
               first_name: str, last_name: str):
    """ثبت یا به‌روزرسانی کاربر در users.jsonl (حداکثر هر ۱ ساعت)."""
    try:
        if USERS_FILE.exists():
            try:
                last_user_rec = None
                with open(USERS_FILE, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                            if rec.get("user_id") == user_id:
                                last_user_rec = rec
                        except Exception:
                            pass
                if last_user_rec:
                    try:
                        last_ts = time.mktime(time.strptime(
                            last_user_rec.get("ts", ""), "%Y-%m-%d %H:%M:%S"))
                        if time.time() - last_ts < 3600:
                            return
                    except Exception:
                        pass
            except Exception:
                pass

        record = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "user_id": user_id,
            "chat_id": chat_id,
            "username": username or "",
            "first_name": first_name or "",
            "last_name": last_name or "",
        }
        with open(USERS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        _log("USER", f"new: id={user_id} chat={chat_id} "
                     f"name={first_name} {last_name} username=@{username or '?'}")
    except Exception as e:
        _log("USER", f"save failed: {e}")


def _save_message(chat_id: int):
    """ثبت هر پیام در messages.jsonl (برای آمار دقیق تعاملات)."""
    try:
        with open(MESSAGES_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "chat_id": chat_id,
            }, ensure_ascii=False) + "\n")
    except Exception as e:
        _log("MSG", f"save failed: {e}")


def _t(key: str, default: str = "") -> str:
    return TEXTS.get(key, default)


async def handle_message(msg):
    text = (msg.text or "").strip()
    user_id = msg.from_user.id
    chat_id = msg.chat_id
    state = get_state(user_id)
    if not state.name:
        fn = getattr(msg.from_user, "first_name", None)
        if fn:
            state.name = esc(fn)[:30]

    _save_user(
        user_id=user_id,
        chat_id=chat_id,
        username=getattr(msg.from_user, "username", "") or "",
        first_name=getattr(msg.from_user, "first_name", "") or "",
        last_name=getattr(msg.from_user, "last_name", "") or "",
    )
    # ✅ ثبت هر پیام برای آمار دقیق
    _save_message(chat_id)

    # ========== /start و /cancel ==========
    if text == "/start":
        await flow_start.handle_start(msg)
        return
    if text == "/cancel":
        if state.send_active:
            state.send_cancel = True
        state.reset_forms()
        await send_text(chat_id, _t("error_cancelled", "✅ لغو شد."),
                        reply_markup=main_reply())
        return

    # ============================================================
    #  ادمین در حال پاسخ به lead
    # ============================================================
    if state.lead_reply_step == "waiting_text":
        admin_ids = CFG.get_admin_chat_ids()
        if user_id not in admin_ids:
            state.lead_reply_step = "idle"
            state.lead_reply_to = None
            await send_text(chat_id, "⛔ فقط ادمین", reply_markup=main_reply())
            return

        if text == "❌ لغو":
            state.lead_reply_step = "idle"
            state.lead_reply_to = None
            await send_text(chat_id, "لغو شد.", reply_markup=main_reply())
            return

        target = state.lead_reply_to
        if not target:
            state.lead_reply_step = "idle"
            await send_text(chat_id, "❌ چت‌آی‌دی موجود نیست.", reply_markup=main_reply())
            return

        ok = await send_to_user(target, text)
        state.lead_reply_step = "idle"
        state.lead_reply_to = None

        if ok:
            await send_text(
                chat_id,
                f"✅ پیام به کاربر `{target}` ارسال شد.",
                reply_markup=main_reply(),
            )
        else:
            await send_text(
                chat_id,
                f"❌ ارسال به کاربر `{target}` ناموفق بود.",
                reply_markup=main_reply(),
            )
        return

    # ============================================================
    #  ⚠️ مرحله‌ی ptype — قبل از منو
    # ============================================================
    if state.step == "ptype":
        _log("HANDLER", f"ptype step: text={text!r}")

        if text == _t("btn_back"):
            state.trade = None
            await flow_search.ask_trade(chat_id, state)
            return
        if text == _t("btn_menu"):
            state.reset_forms()
            from .flows.start import _menu_back
            await _menu_back(chat_id)
            return

        ptype_map = {
            TEXTS.get("search_ptype_apartment", "🏢 آپارتمان"): "آپارتمان",
            TEXTS.get("search_ptype_house_shop", "🏠 خانه، حیاط، ویلایی"): "خانه",
            TEXTS.get("search_ptype_shop", "🏪 مغازه"): "مغازه",
        }

        if text in ptype_map:
            state.ptype = ptype_map[text]
            _log("HANDLER", f"ptype selected: {state.ptype}")
            if state.ptype == "آپارتمان":
                await flow_search.ask_space(chat_id, state)
            else:
                state.space_min = None
                state.space_max = None
                await flow_search.ask_price(chat_id, state)
            return

        # fallback
        try:
            from .keyboards import ptype_reply
            await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=ptype_reply())
        except Exception:
            await send_text(chat_id, "از دکمه‌ها 👇", reply_markup=main_reply())
        return

    # ============================================================
    #  دکمه‌ی «درخواست بازدید» — قبل از منو
    # ============================================================
    visit_titles = set()
    if _t("btn_visit_start"):
        visit_titles.add(_t("btn_visit_start"))
    if _t("menu_visit"):
        visit_titles.add(_t("menu_visit"))

    if text in visit_titles:
        if state.visit_session_props:
            _log("HANDLER", f"visit: from search (props={len(state.visit_session_props)})")
            state.visit_step = "idle"
            state.visit_note = ""
            state.visit_selected_codes = []
            state.visit_selected_props = {}
            state.visit_quick_mode = False
            await flow_visit.start(chat_id, state, from_menu=False)
        else:
            _log("HANDLER", "visit: no props → ask codes")
            state.reset_forms()
            await flow_visit.start(chat_id, state, from_menu=True)
        return

    # ========== منوی اصلی ==========
    if CFG.MAIN_MENU_CFG:
        for btn in CFG.MAIN_MENU_CFG:
            if text == btn.get("title"):
                action = btn.get("action", "")
                if action == "menu_visit":
                    state.reset_forms()
                    await flow_visit.start(chat_id, state, from_menu=True)
                    return
                if action == "menu_search":
                    state.reset_forms()
                    await flow_search.ask_trade(chat_id, state)
                    return
                if action == "menu_search_code":
                    state.reset_forms()
                    state.code_step = "waiting"
                    await send_text(chat_id, txt("code_prompt"),
                                    reply_markup=rk([[_t("btn_menu", "🏠 منوی اصلی")]]))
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
                                    reply_markup=rk([[_t("btn_menu", "🏠 منوی اصلی")]]))
                    return
                if action == "menu_start":
                    state.reset_forms()
                    await flow_start.handle_start(msg)
                    return

    # ========== دکمه‌های میان‌بر ==========
    if text == _t("menu_search"):
        state.reset_forms()
        await flow_search.ask_trade(chat_id, state)
        return
    if text == _t("btn_new_search"):
        state.reset_forms()
        await flow_search.ask_trade(chat_id, state)
        return
    if text == _t("menu_search_code"):
        state.reset_forms()
        state.code_step = "waiting"
        await send_text(chat_id, txt("code_prompt"),
                        reply_markup=rk([[_t("btn_menu", "🏠 منوی اصلی")]]))
        return
    if text == _t("menu_sale"):
        state.reset_forms()
        await flow_sale.ask(chat_id, state, "ptype")
        return
    if text == _t("menu_support"):
        state.reset_forms()
        await flow_handoff.start(chat_id, state)
        return
    if text == _t("menu_story"):
        state.reset_forms()
        state.story_step = "waiting"
        await send_text(chat_id, txt("story_prompt"),
                        reply_markup=rk([[_t("btn_menu", "🏠 منوی اصلی")]]))
        return
    if text == _t("btn_menu"):
        state.clear_send()
        state.reset_forms()
        await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
        return
    if text == _t("btn_cancel_send"):
        if state.send_active:
            state.send_cancel = True
            await send_text(chat_id, _t("error_send_stopping", "🛑 در حال توقف..."),
                            reply_markup=main_reply())
        else:
            await send_text(chat_id, _t("error_no_send", "ارسالی در جریان نیست."),
                            reply_markup=main_reply())
        return
    if text == _t("btn_cancel_sale"):
        state.reset_forms()
        await send_text(chat_id, txt("sale_cancelled"),
                        reply_markup=main_reply())
        return

    # ========== جریان‌های فعال ==========
    if state.visit_step != "idle":
        await flow_visit.handle(chat_id, state, text)
        return
    if state.code_step != "idle":
        await flow_code.handle(chat_id, state, text)
        return
    if state.story_step != "idle":
        await flow_story.handle(chat_id, state, text)
        return
    if state.handoff_step != "idle":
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

    # ========== آزاد ==========
    if any(w in text.lower() for w in GREETING_WORDS) and len(text) < 25:
        await send_text(chat_id, _t("greeting_any", "سلام! 👋"),
                        reply_markup=main_reply())
        return
    await send_text(chat_id, _t("error_generic", "دقیق متوجه نشدم 🤔"),
                    reply_markup=main_reply())


async def handle_update(update):
    from .callbacks import handle_callback
    if update.message:
        await handle_message(update.message)
    else:
        if update.callback_query:
            await handle_callback(update.callback_query)