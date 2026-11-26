# bot/handler.py
"""
مسیریابی پیام‌ها به جریان‌های مناسب + ثبت کاربران + messages.jsonl.
"""

import json
import os
import time
import asyncio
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
from .flows import share as flow_share
from .constants import GREETING_WORDS
from .formatting import esc
from .money import to_fa
from .leads import save_lead, notify_admins, send_to_user
from .analytics import record_button_click
from .owner_features import (
    set_current_user, resolve_verified_owner, verified_owner, owner_profile, runtime_data_dir,
    save_owner_profile, owner_stats, owner_activity,
)
from .user_registry import upsert_user, record_interaction
from .share_links import load_link, link_error_text, record_link_event, runtime_bot_id, get_prepared_link_results
from .areas import area_ids_for_groups
from .smart_tools import available_customer_tools, smart_tools_visible
from core.app_logging import record_log, redact_log_value
from core.feature_flags import action_feature, enabled_for_bot
from core.latency_diagnostics import stage as latency_stage
from core.share import is_referral_code, record_referral_start


BASE_DIR = Path(__file__).parent.parent
DATA_DIR = runtime_data_dir(BASE_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)
USERS_FILE = DATA_DIR / "users.jsonl"
MESSAGES_FILE = DATA_DIR / "messages.jsonl"


def _log(tag: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    safe_message = redact_log_value(msg, 500)
    print(f"[{ts}] [{tag}] {safe_message}")
    record_log(level="ERROR" if tag.upper() in {"ERROR", "POLL", "API"} else "INFO", category=f"bot.{tag.lower()}", bot_id=os.getenv("BOT_RUNTIME_ID") or "tenant_001", message=safe_message)


def _save_user(user_id: int, chat_id: int, username: str,
               first_name: str, last_name: str) -> bool:
    """ثبت یا به‌روزرسانی کاربر در users.jsonl (حداکثر هر ۱ ساعت)."""
    # Persist every observation before the legacy file's hourly throttle.
    created = False
    try:
        with latency_stage("update.user_upsert"):
            created = upsert_user(bot_id=os.getenv("BOT_RUNTIME_ID", "tenant_001"), bale_user_id=user_id,
                                  chat_id=chat_id, username=username, first_name=first_name, last_name=last_name)
    except Exception as e:
        _log("USER", f"database sync failed: {type(e).__name__}")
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
                            return created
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
    return created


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


async def _handle_saved_search_link(msg, payload: str, update_key, state) -> bool:
    """Apply a server-side filter preset and enter the existing search sender."""
    status, link = load_link(payload, runtime_bot_id())
    if status != "active" or not link:
        await send_text(msg.chat_id, link_error_text(status), reply_markup=main_reply())
        return True

    state.reset_forms()
    state.share_link = link
    state.current_update_key = str(update_key or getattr(msg, "message_id", "") or "")
    try:
        cache_status, prepared_rows, cache_meta = await asyncio.to_thread(get_prepared_link_results, link, 1)
    except Exception:
        cache_status, prepared_rows, cache_meta = "error", [], {}
    if cache_status not in {"ready", "ready_empty"}:
        await send_text(
            msg.chat_id,
            "⚠️ نتیجهٔ این لینک فعلاً آماده نیست؛ منبع آگهی‌ها موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کن.",
            reply_markup=main_reply(),
        )
        return True
    record_link_event(link, "entry", msg.from_user.id, state.current_update_key)

    filters = link.get("filters") or {}
    state.trade = filters.get("trade") or None
    state.ptype = filters.get("ptype") or None
    state.space_min = filters.get("space_min")
    state.space_max = filters.get("space_max")
    state.price_min = filters.get("price_min")
    state.price_max = filters.get("price_max")
    for field in (
        "floor_min", "floor_max", "rooms_min", "rooms_max",
        "total_floors_min", "total_floors_max", "units_min", "units_max",
    ):
        setattr(state, field, filters.get(field))
    for field in ("construct_types", "deed_types"):
        setattr(state, field, list(filters.get(field) or []))
    for field in ("elevator", "parking", "warehouse", "installation", "luxury", "ocasion", "urgent"):
        value = filters.get(field)
        setattr(state, field, True if value is True else None)
    saved_area_ids = list(dict.fromkeys(str(x).strip() for x in (filters.get("area_ids") or []) if str(x).strip()))
    groups = filters.get("area_group_ids") or []
    state.area_groups_selected = sorted({int(x) for x in groups if str(x).isdigit()})
    state.area_all_selected = bool(filters.get("area_all_selected"))
    if state.area_all_selected:
        state.area_ids = []
    elif saved_area_ids:
        # New link-builder records contain real top-level source area IDs.
        # They must not be expanded through the removed static areas.json data.
        state.area_ids = saved_area_ids
    else:
        # Compatibility for links created by the previous Clean build.
        state.area_ids = area_ids_for_groups(state.area_groups_selected)
    state.step = "summary"
    state.send_link_has_more = (
        (filters.get("mode") or "filters") != "codes"
        and bool(cache_meta.get("has_more"))
    )
    state.send_link_seen_codes = {
        str(item.get("code") or "").strip()
        for item in prepared_rows
        if isinstance(item, dict) and str(item.get("code") or "").strip()
    }
    await flow_search.do_search(msg.from_user.id, msg.chat_id, state, prepared_properties=prepared_rows)
    return True


async def handle_message(msg, update_key=None):
    text = (msg.text or "").strip()
    user_id = msg.from_user.id
    set_current_user(user_id)
    chat_id = msg.chat_id
    with latency_stage("update.owner_resolution"):
        resolve_verified_owner(user_id, chat_id)
    with latency_stage("update.state_loading"):
        state = get_state(user_id)
    state.user_id = str(user_id)
    state.current_update_key = str(update_key or getattr(msg, "message_id", None) or "")
    if not state.name:
        fn = getattr(msg.from_user, "first_name", None)
        if fn:
            state.name = esc(fn)[:30]

    with latency_stage("update.user_registration"):
        is_new_bot_user = _save_user(
            user_id=user_id,
            chat_id=chat_id,
            username=getattr(msg.from_user, "username", "") or "",
            first_name=getattr(msg.from_user, "first_name", "") or "",
            last_name=getattr(msg.from_user, "last_name", "") or "",
        )
    if is_new_bot_user:
        asyncio.create_task(notify_admins(
            f"👤 کاربر جدید در بات\nنام: {state.name or 'ثبت نشده'}\n"
            f"شناسه کاربر بله: {user_id}\nزمان: {time.strftime('%Y-%m-%d %H:%M')}",
            event_type="user.new",
            idempotency_key=f"user.new:{os.getenv('BOT_RUNTIME_ID', 'tenant_001')}:{user_id}",
        ))
    # ✅ ثبت هر پیام برای آمار دقیق
    _save_message(chat_id)
    try:
        with latency_stage("update.database_transaction"):
            record_interaction(
                bot_id=os.getenv("BOT_RUNTIME_ID", "tenant_001"),
                bale_user_id=user_id,
                chat_id=chat_id,
                update_key=state.current_update_key,
            )
    except Exception as e:
        _log("MSG", f"database sync failed: {type(e).__name__}")

    # Customer text is an owner-facing event, but customer replies continue
    # through this advisor bot.  Verified owners do not generate reports for
    # their own settings/menu messages.
    if text and not text.startswith("/") and not verified_owner(user_id):
        asyncio.create_task(notify_admins(
            f"💬 پیام مشتری\nنام: {state.name or 'ثبت نشده'}\n"
            f"شناسه کاربر: {user_id}\nمتن: {text[:500]}\n"
            f"زمان: {time.strftime('%Y-%m-%d %H:%M')}",
            event_type="customer.message",
            idempotency_key=f"customer.message:{os.getenv('BOT_RUNTIME_ID', 'tenant_001')}:{state.current_update_key or user_id}",
        ))

    owner_stats_button = "📊 آمار بات"
    owner_settings_button = "⚙️ تنظیمات من"
    # Global navigation must win over text-entry settings (otherwise /start
    # or the main-menu label can be saved as an advisor name).
    restart_titles = {b.get("title") for b in CFG.MAIN_MENU_CFG if b.get("action") == "menu_start"}
    if text == "/start" or text.startswith("/start ") or text in restart_titles:
        payload = text.split(None, 1)[1].strip() if text.startswith("/start ") else ""
        if payload:
            if is_referral_code(payload):
                record_referral_start(runtime_bot_id(), payload, user_id)
                state.share_link = None
                await flow_start.handle_start(msg)
                return
            await _handle_saved_search_link(msg, payload, update_key, state)
        else:
            state.share_link = None
            await flow_start.handle_start(msg)
        return
    if text in {_t("btn_menu"), "/cancel", "🏠 منوی اصلی", "بازگشت به منوی اصلی"}:
        state.clear_send()
        state.reset_forms()
        await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
        return
    if text in {owner_stats_button, owner_settings_button} and not verified_owner(user_id):
        await send_text(chat_id, _t("error_generic", "دقیق متوجه نشدم 🤔"), reply_markup=main_reply())
        return
    if state.step.startswith("owner_settings") and not verified_owner(user_id):
        state.step = "idle"
    if verified_owner(user_id) and text == owner_stats_button:
        unique, interactions = owner_stats(DATA_DIR)
        unique_text = to_fa(unique) if unique is not None else "ثبت نشده"
        interactions_text = to_fa(interactions) if interactions is not None else "ثبت نشده"
        stats_lines = [
            "📊 *آمار بات شما*",
            "━━━━━━━━━━━━━━",
            f"👥 *تعداد کاربران:* {unique_text}",
            f"💬 *تعداد تعاملات:* {interactions_text}",
        ]
        activity = owner_activity()
        if activity:
            maximum = max(count for _, count in activity)
            stats_lines.extend(("", "📈 *روند تعاملات ثبت‌شده*"))
            for day, count in activity:
                bar_size = max(1, round(8 * count / maximum))
                stats_lines.append(f"▫️ `{to_fa(day)}`  {'▰' * bar_size}  {to_fa(count)}")
        await send_text(chat_id, "\n".join(stats_lines), reply_markup=rk([["🏠 منوی اصلی"]]))
        return
    if verified_owner(user_id) and state.step == "owner_settings":
        if text == "✏️ تغییر نام مشاور":
            state.step = "owner_settings_name"
            await send_text(chat_id, "نام نمایشی مشاور را بفرست:", reply_markup=rk([["⬅️ برگشت"]]))
            return
        if text == "📞 تغییر شماره تماس":
            state.step = "owner_settings_phone"
            await send_text(chat_id, "شماره تماس را با 09 و ۱۱ رقم بفرست:", reply_markup=rk([["⬅️ برگشت"]]))
            return
        if text in {"⬅️ برگشت", "🏠 منوی اصلی"}:
            state.step = "idle"
            await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
            return
    if verified_owner(user_id) and state.step == "owner_settings_name":
        if text == "⬅️ برگشت":
            state.step = "owner_settings"
            profile = owner_profile()
            await send_text(chat_id, f"⚙️ *تنظیمات من*\n\nنام مشاور: {profile.get('advisor_name') or 'ثبت نشده'}\nشماره تماس: {profile.get('advisor_phone') or 'ثبت نشده'}", reply_markup=rk([["✏️ تغییر نام مشاور"], ["📞 تغییر شماره تماس"], ["🏠 منوی اصلی"]]))
            return
        elif 1 <= len(text) <= 200:
            current = owner_profile()
            if save_owner_profile(text, current.get("advisor_phone", "")):
                state.step = "owner_settings"
                await send_text(chat_id, "✅ نام مشاور ذخیره شد.", reply_markup=rk([["✏️ تغییر نام مشاور"], ["📞 تغییر شماره تماس"], ["🏠 منوی اصلی"]]))
                return
            await send_text(chat_id, "❌ ذخیره انجام نشد؛ اطلاعات مالک بات کامل نیست.", reply_markup=rk([["⬅️ برگشت"]]))
            return
        else:
            await send_text(chat_id, "❌ نام باید بین ۱ تا ۲۰۰ نویسه باشد.", reply_markup=rk([["⬅️ برگشت"]]))
            return
    if verified_owner(user_id) and state.step == "owner_settings_phone":
        if text == "⬅️ برگشت":
            state.step = "owner_settings"
            profile = owner_profile()
            await send_text(chat_id, f"⚙️ *تنظیمات من*\n\nنام مشاور: {profile.get('advisor_name') or 'ثبت نشده'}\nشماره تماس: {profile.get('advisor_phone') or 'ثبت نشده'}", reply_markup=rk([["✏️ تغییر نام مشاور"], ["📞 تغییر شماره تماس"], ["🏠 منوی اصلی"]]))
            return
        else:
            current = owner_profile()
            if save_owner_profile(current.get("advisor_name", ""), text):
                state.step = "owner_settings"
                await send_text(chat_id, "✅ شماره تماس ذخیره شد.", reply_markup=rk([["✏️ تغییر نام مشاور"], ["📞 تغییر شماره تماس"], ["🏠 منوی اصلی"]]))
                return
            await send_text(chat_id, "❌ شماره معتبر نیست یا ذخیره انجام نشد.", reply_markup=rk([["⬅️ برگشت"]]))
            return
    if verified_owner(user_id) and text == owner_settings_button:
        profile = owner_profile()
        state.step = "owner_settings"
        await send_text(chat_id, f"⚙️ *تنظیمات من*\n\nنام مشاور: {profile.get('advisor_name') or 'ثبت نشده'}\nشماره تماس: {profile.get('advisor_phone') or 'ثبت نشده'}", reply_markup=rk([["✏️ تغییر نام مشاور"], ["📞 تغییر شماره تماس"], ["🏠 منوی اصلی"]]))
        return

    # Smart tools are an additive submenu; existing configured menu entries
    # and their order stay untouched. Direct text is guarded as well as UI.
    if text == "🧰 ابزارهای هوشمند":
        tools = available_customer_tools(runtime_bot_id())
        if not tools:
            await send_text(chat_id, "ابزار هوشمند فعالی برای این بات موجود نیست.", reply_markup=main_reply())
            return
        state.reset_forms()
        await send_text(chat_id, "🧰 ابزارهای هوشمند", reply_markup=rk(
            [[tool.title] for tool in tools] + [["بازگشت به منوی اصلی"]]))
        return
    if not smart_tools_visible() and (text in {"📄 کاتالوگ PDF", "⚖️ مقایسه دو ملک"}
                                      or state.catalog_step != "idle" or state.comparison_step != "idle"):
        from .flows.catalog import clear as clear_catalog
        clear_catalog(state)
        state.comparison_step = "idle"
        state.comparison_first = state.comparison_second = None
        await send_text(chat_id, "ابزارهای هوشمند موقتاً از منو برداشته شده‌اند.", reply_markup=main_reply())
        return
    if text == "📄 کاتالوگ PDF":
        from .flows import catalog as flow_catalog
        await flow_catalog.start(chat_id, state)
        return
    if state.catalog_step != "idle":
        from .flows import catalog as flow_catalog
        await flow_catalog.handle_text(chat_id, state, text)
        return
    if text == "⚖️ مقایسه دو ملک":
        if not enabled_for_bot(runtime_bot_id(), "property_comparison"):
            await send_text(chat_id, "این امکان برای این بات غیرفعال است.", reply_markup=main_reply())
            return
        from .flows import comparison as flow_comparison
        await flow_comparison.start(chat_id, state)
        return
    if state.comparison_step != "idle":
        if not enabled_for_bot(runtime_bot_id(), "property_comparison"):
            state.comparison_step = "idle"
            state.comparison_first = state.comparison_second = None
            await send_text(chat_id, "این امکان برای این بات غیرفعال است.", reply_markup=main_reply())
            return
        from .flows import comparison as flow_comparison
        await flow_comparison.handle_text(chat_id, state, text)
        return

    # ========== /start و /cancel ==========
    if text == "/start" or text.startswith("/start "):
        payload = text.split(None, 1)[1].strip() if " " in text else ""
        if payload:
            await _handle_saved_search_link(msg, payload, update_key, state)
            return
        state.share_link = None
        await flow_start.handle_start(msg)
        return
    if text == "/cancel":
        if state.send_active:
            state.send_cancel = True
        state.reset_forms()
        await send_text(chat_id, _t("error_cancelled", "✅ لغو شد."),
                        reply_markup=main_reply())
        return

    # The main-menu button must win over every nested conversation state,
    # including an admin lead reply or an active property send.
    if text == _t("btn_menu"):
        state.clear_send()
        state.reset_forms()
        await send_text(chat_id, txt("menu_help"), reply_markup=main_reply())
        return

    # ============================================================
    #  ادمین در حال پاسخ به lead
    # ============================================================
    if state.lead_reply_step == "waiting_text":
        if not verified_owner(user_id):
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
            known_type_ids = {
                TEXTS.get("search_ptype_apartment"): "property_type.apartment",
                TEXTS.get("search_ptype_house_shop"): "property_type.villa",
                TEXTS.get("search_ptype_shop"): "property_type.shop",
            }
            button_id = known_type_ids.get(text, "property_type.other")
            record_button_click(user_id=user_id, chat_id=chat_id, update_key=update_key or getattr(msg, "message_id", None), message_id=getattr(msg, "message_id", None), button_id=button_id, button_label=text, menu_step="search.property_type", trade_type=state.trade)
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
            if btn.get("action") not in {"menu_visit", "menu_search", "menu_search_code", "menu_support", "menu_start", "menu_share_assistant"}:
                continue
            if text == btn.get("title"):
                action = btn.get("action", "")
                feature = action_feature(action)
                if feature and not enabled_for_bot(runtime_bot_id(), feature):
                    await send_text(chat_id, "این امکان برای این بات غیرفعال است.", reply_markup=main_reply())
                    return
                record_button_click(user_id=user_id, chat_id=chat_id, update_key=update_key or getattr(msg, "message_id", None), message_id=getattr(msg, "message_id", None), button_id=f"menu.{action.removeprefix('menu_') or 'unknown'}", button_label=text, menu_step="main_menu", trade_type=state.trade)
                if action == "menu_visit":
                    state.reset_forms()
                    await flow_visit.start(chat_id, state, from_menu=True)
                    return
                if action == "menu_search":
                    state.reset_forms()
                    await flow_search.start_budget_search(chat_id, state)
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
                if action == "menu_share_assistant":
                    state.reset_forms()
                    await flow_share.send_share(chat_id, bale_user_id=user_id)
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

    if text == _t("menu_share_assistant", "📤 اشتراک‌گذاری دستیار"):
        state.reset_forms()
        record_button_click(
            user_id=user_id, chat_id=chat_id,
            update_key=update_key or getattr(msg, "message_id", None),
            message_id=getattr(msg, "message_id", None),
            button_id="menu.share_assistant", button_label=text,
            menu_step="main_menu", trade_type=state.trade,
        )
        await flow_share.send_share(chat_id, bale_user_id=user_id)
        return

    # ========== دکمه‌های میان‌بر ==========
    if text == _t("menu_search"):
        state.reset_forms()
        await flow_search.start_budget_search(chat_id, state)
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
    if text == _t("menu_support"):
        state.reset_forms()
        await flow_handoff.start(chat_id, state)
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
        if not enabled_for_bot(runtime_bot_id(), "story_builder"):
            state.story_step = "idle"
            await send_text(chat_id, "این امکان برای این بات غیرفعال است.", reply_markup=main_reply())
            return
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
    # The central worker sets BOT_PROFILE explicitly.  Legacy launchers such as
    # main_bale_v5.py do not, so select the sales profile from the runtime ID
    # as a safe compatibility fallback; tenant_001 remains advisor by default.
    with latency_stage("update.dispatch_entry"):
        profile = os.getenv("BOT_PROFILE", "").lower()
    if not profile and os.getenv("BOT_RUNTIME_ID", "") in {"sales_bot", "test_sales_bot"}:
        profile = "sales"
    if profile == "sales":
        from .sales_bot import handle_update as handle_sales_update
        await handle_sales_update(update)
        return
    with latency_stage("update.lazy_management_import"):
        from .flows.management import handle as handle_management
    with latency_stage("update.command_routing"):
        management_handled = await handle_management(update)
    if management_handled:
        return
    # Bale exposes channel/group service events as Message updates in this
    # installed SDK. Only private human messages belong to customer flows.
    message = getattr(update, "message", None)
    if message is not None:
        chat = getattr(message, "chat", None)
        sender = getattr(message, "from_user", None)
        if (getattr(chat, "type", None) != "private" or sender is None
                or getattr(sender, "is_bot", False)
                or getattr(message, "sender_chat", None) is not None
                or getattr(message, "new_chat_members", None)
                or getattr(message, "left_chat_member", None)):
            return
    with latency_stage("update.lazy_callback_import"):
        from .callbacks import handle_callback
    with latency_stage("update.command_routing"):
        if update.message:
            await handle_message(update.message, update_key=getattr(update, "update_id", None))
        else:
            if update.callback_query:
                await handle_callback(update.callback_query)
