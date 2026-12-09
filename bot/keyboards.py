# bot/keyboards.py
"""
همه‌ی کیبوردها (Reply و Inline).
"""

from baleRobot import (
    InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove, KeyboardButton,
    InlineKeyboardButton, WebAppInfo,
)
try:
    from baleRobot import CopyTextButton
except ImportError:  # Older baleRobot versions simply omit this button.
    CopyTextButton = None

from .texts import TEXTS, txt
from .money import to_fa
from .areas import AREA_GROUP_LABELS, AREAS_GROUPS

from . import config_loader as CFG
from .analytics import runtime_bot_id
from core.feature_flags import action_feature, callback_feature, enabled_for_bot
from core.latency_diagnostics import stage as latency_stage
from core.share import share_enabled_for_bot


# ============ helpers ============

def rk(rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(t) for t in row] for row in rows],
        resize_keyboard=True,
    )


def remove_reply_keyboard():
    """Hide the phone keyboard before a free-form numeric answer."""
    return ReplyKeyboardRemove()


def manual_search_kb(*, allow_any: bool = False):
    """Inline controls that remain available after the reply keyboard is hidden."""
    rows = []
    if allow_any:
        rows.append([(TEXTS["btn_any"], "search_any")])
    rows.append([(TEXTS["btn_back"], "search_back"), (TEXTS["btn_menu"], "back_menu")])
    return kb(rows)


def kb(rows):
    if not rows:
        return None
    # Bale Mini App buttons cannot be represented by the historical
    # ``(label, callback_data)`` shorthand.  Build the full objects when a
    # management screen supplies a web_app button.
    if any(isinstance(btn, dict) for row in rows for btn in row):
        keyboard = []
        for row in rows:
            kb_row = []
            for btn in row:
                if not isinstance(btn, dict):
                    if isinstance(btn, (list, tuple)) and len(btn) >= 2:
                        kb_row.append(InlineKeyboardButton(text=str(btn[0]), callback_data=str(btn[1])))
                    continue
                text = str(btn.get("text", "Открыть"))
                web_app = btn.get("web_app")
                if web_app:
                    kb_row.append(InlineKeyboardButton(text=text,
                                                       web_app=WebAppInfo(url=str(web_app.get("url", "")))))
                elif btn.get("copy_text") is not None and CopyTextButton is not None:
                    kb_row.append(InlineKeyboardButton(
                        text=text,
                        copy_text=CopyTextButton(text=str(btn["copy_text"])),
                    ))
                elif btn.get("callback_data") is not None:
                    kb_row.append(InlineKeyboardButton(text=text,
                                                       callback_data=str(btn["callback_data"])))
                elif btn.get("url"):
                    kb_row.append(InlineKeyboardButton(text=text, url=str(btn["url"])))
            if kb_row:
                keyboard.append(kb_row)
        return InlineKeyboardMarkup(inline_keyboard=keyboard)
    try:
        return InlineKeyboardMarkup.quick(rows)
    except Exception as e:
        print(f"[KB] quick failed: {e}")
        try:
            from baleRobot import InlineKeyboardButton as _InlineKeyboardButton
            keyboard = []
            for row in rows:
                kb_row = []
                for btn in row:
                    if isinstance(btn, (list, tuple)) and len(btn) >= 2:
                        kb_row.append(_InlineKeyboardButton(
                            text=str(btn[0]), callback_data=str(btn[1])))
                if kb_row:
                    keyboard.append(kb_row)
            return InlineKeyboardMarkup(inline_keyboard=keyboard)
        except Exception as e2:
            print(f"[KB] manual build failed: {e2}")
            return None


# ============ main menu ============

def main_reply():
    with latency_stage("update.response_menu_construction"):
        return _main_reply()


def _main_reply():
    # Keep only the six currently enabled customer actions. Historical
    # handlers/config entries must never silently reappear in this keyboard.
    allowed = {"menu_visit", "menu_search", "menu_search_code", "menu_support", "menu_start", "menu_share_assistant"}
    if CFG.MAIN_MENU_CFG:
        rows, row = [], []
        seen = set()
        for btn in CFG.MAIN_MENU_CFG:
            if btn.get("action") not in allowed or btn.get("action") in seen:
                continue
            if btn.get("action") == "menu_share_assistant" and not share_enabled_for_bot(runtime_bot_id()):
                continue
            feature = action_feature(btn.get("action", ""))
            if feature and not enabled_for_bot(runtime_bot_id(), feature):
                continue
            seen.add(btn["action"])
            row.append(
                TEXTS["menu_share_assistant"]
                if btn.get("action") == "menu_share_assistant"
                else btn.get("title", "?")
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
    else:
        rows = [
            [TEXTS["menu_visit"], TEXTS["menu_search"]],
            [TEXTS["menu_search_code"], TEXTS["menu_support"]],
            [TEXTS["btn_restart_bot"]],
        ]
    if share_enabled_for_bot(runtime_bot_id()) and not any(TEXTS["menu_share_assistant"] in current_row for current_row in rows):
        restart_row = next((current_row for current_row in rows
                            if TEXTS["btn_restart_bot"] in current_row and len(current_row) < 2), None)
        if restart_row is not None:
            restart_row.append(TEXTS["menu_share_assistant"])
        else:
            rows.append([TEXTS["menu_share_assistant"]])
    from .smart_tools import available_customer_tools
    if available_customer_tools(runtime_bot_id()):
        rows.append(["🧰 ابزارهای هوشمند"])
    try:
        from .flows.management import can_manage, ENTRY
        from .owner_features import CURRENT_USER_ID
        if can_manage(CURRENT_USER_ID.get()):
            rows.append([ENTRY])
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Management menu authorization check failed")
        pass
    return rk(rows)


def trade_reply():
    if CFG.TRADE_KB_CFG:
        rows, row = [], []
        for btn in CFG.TRADE_KB_CFG:
            row.append(btn.get("title", "?"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        if not any(TEXTS["btn_menu"] in current_row for current_row in rows):
            rows.append([TEXTS["btn_menu"]])
        return rk(rows)
    return rk([
        [TEXTS["search_trade_buy"]],
        [TEXTS["search_trade_back"]],
        [TEXTS["btn_menu"]],
    ])


def ptype_reply():
    return rk([
        [
            TEXTS["search_ptype_apartment"],
            TEXTS.get("search_ptype_house_shop", "🏠 خانه، حیاط، ویلایی"),
            TEXTS.get("search_ptype_shop", "🏪 مغازه"),
        ],
        [
            TEXTS["btn_back"],
            TEXTS["btn_menu"],
        ],
    ])


# ============ area ============

def groups_selection_kb(state):
    """
    کیبورد inline انتخاب گزینه‌ها — تک‌ستونه، متن کامل.
    """
    from .areas import group_short_name
    rows = []
    for gid in sorted(AREAS_GROUPS.keys()):
        mark = "✅" if gid in state.area_groups_selected else "▫️"
        title = f"{mark} {to_fa(gid)}: {group_short_name(gid)}"
        rows.append([(title, f"arpickg_{gid}")])
    return rows


def groups_reply_keyboard():
    """Reply keyboard for the legacy area groups."""
    labels = [AREA_GROUP_LABELS[gid] for gid in sorted(AREA_GROUP_LABELS)]
    rows = [labels[index:index + 2] for index in range(0, len(labels), 2)]
    rows.append([TEXTS.get("btn_area_back_previous", "برگشت به مرحله قبل"), TEXTS["btn_menu"]])
    return rk(rows)


def areas_of_groups_kb(state):
    """کیبورد inline انتخاب مناطق — تک‌ستونه."""
    selected = set(state.area_ids)
    rows = []
    for gid in state.area_groups_selected:
        items = AREAS_GROUPS.get(gid, [])
        rows.append([(f"— گزینه {to_fa(gid)} —", "arno")])
        for name, aid in items:
            mark = "✅" if aid in selected else "▫️"
            rows.append([(f"{mark} {name}", f"arpick_{aid}")])
    return rows


def areas_reply_keyboard():
    # Kept as a compatibility alias: area selection is now group-only.
    return groups_reply_keyboard()


def summary_reply():
    return rk([
        [TEXTS["btn_start_search"]],
        [TEXTS["btn_restart_search"], TEXTS["btn_back"]],
        [TEXTS["btn_menu"]],
    ])


def sending_reply():
    return rk([[TEXTS["btn_cancel_send"]], [TEXTS["btn_menu"]]])


def after_search_reply():
    return rk([
        [TEXTS["btn_visit_start"]],
        [TEXTS["btn_new_search"]],
        [TEXTS["btn_menu"]],
    ])


def continue_kb():
    return kb([
        [(TEXTS["btn_continue_yes"], "continue_yes")],
        [(TEXTS["btn_continue_no"], "continue_no")],
    ])


# ============ visit ============

def visit_phone_reply():
    return rk([
        [TEXTS["visit_phone_confirm_yes"], TEXTS["visit_phone_confirm_no"]],
        [TEXTS["btn_menu"]],
    ])


def visit_confirm_reply():
    return rk([
        [TEXTS["visit_confirm_yes"]],
        [TEXTS["visit_confirm_edit"]],
        [TEXTS["btn_menu"]],
    ])


def visit_name_confirm_reply():
    """تأیید نام ذخیره‌شده."""
    return rk([
        [TEXTS.get("visit_name_confirm_yes", "✅ همین نام")],
        [TEXTS.get("visit_name_confirm_no", "✏️ نام دیگه")],
        [TEXTS["btn_menu"]],
    ])


def visit_codes_skip_reply():
    """کیبورد درخواست کد — فقط منو."""
    return rk([[TEXTS["btn_menu"]]])


def visit_props_kb(state):
    rows, row = [], []
    for prop in state.visit_candidates:
        code = str(prop.get("code", ""))
        title = str(prop.get("title", ""))[:25] or f"کد {code}"
        row.append((f"🔖 {code} — {title}", f"vprop_{code}"))
        if len(row) == 1:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([(TEXTS["visit_skip"], "vskip")])
    return rows


def visit_direct_reply():
    return rk([
        [TEXTS.get("visit_from_seen", "📋 از آگهی‌های دیده‌شده")],
        [TEXTS.get("visit_direct_code", "🔢 مستقیم با کد")],
        [TEXTS["btn_menu"]],
    ])


def visit_multi_kb(state):
    rows = []
    selected = set(state.visit_selected_codes)
    for i, prop in enumerate(state.visit_candidates, start=1):
        code = str(prop.get("code", ""))
        title = str(prop.get("title", ""))[:30] or f"کد {code}"
        mark = "✅" if code in selected else "▫️"
        rows.append([(f"{mark} {i}. {title}", f"vm_{code}")])
    rows.append([
        ("✅ تایید انتخاب", "vm_done"),
        ("📋 انتخاب‌شده‌ها", "vm_show"),
    ])
    rows.append([
        ("🗑 پاک کردن", "vm_clear"),
        ("⏭ فعلاً نه", "vm_skip"),
    ])
    return rows


# ============ pick / actions ============

def _visible_feature_buttons(rows):
    visible = []
    for row in rows:
        buttons = []
        for title, action in row:
            feature = callback_feature(action)
            if not feature or enabled_for_bot(runtime_bot_id(), feature):
                buttons.append((title, action))
        if buttons:
            visible.append(buttons)
    return visible


def pick_kb(code: str):
    if CFG.PICK_KB_CFG:
        rows = []
        for b in CFG.PICK_KB_CFG:
            action = (b.get("action", "") or "").replace("CODE", code)
            rows.append([(b.get("title", "?"), action)])
        return kb(_visible_feature_buttons(rows))
    rows = [
        [("📅 درخواست بازدید", f"visit_{code}")],
        [("❤️ خوشم اومد", f"like_{code}"), ("👎 نه", f"dis_{code}")],
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 تماس مشاور", f"adv_{code}")],
    ]
    return kb(_visible_feature_buttons(rows))


def liked_kb(code: str):
    rows = [
        [("📅 درخواست بازدید", f"visit_{code}")],
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 تماس مشاور", f"adv_{code}")],
    ]
    return kb(_visible_feature_buttons(rows))


def dislike_reason_kb(code: str):
    return kb([
        [("💸 گرونه", f"dr1_{code}"), ("📐 کوچیکه", f"dr2_{code}")],
        [("📍 محله‌ش نه", f"dr3_{code}"), ("🖼 اطلاعاتش کم", f"dr4_{code}")],
    ])


def code_result_kb(code: str):
    return kb([
        [("📅 درخواست بازدید", f"visit_{code}")],
        [("❤️ خوشم اومد", f"like_{code}"), ("👎 نه", f"dis_{code}")],
        [("📞 تماس مشاور", f"adv_{code}")],
    ])


# ============ sale ============

def sale_ptype_reply():
    return rk([
        ["🏢 آپارتمان", "🏡 ویلا"],
        ["🏠 خانه", "🌍 زمین"],
        ["🏪 مغازه"],
        [TEXTS["btn_cancel_sale"]],
    ])


def sale_rooms_reply():
    return rk([
        ["بدون اتاق", "۱ اتاق"],
        ["۲ اتاق", "۳ اتاق"],
        ["۴ اتاق", "۵+ اتاق"],
        [TEXTS["btn_cancel_sale"]],
    ])


def sale_floor_reply():
    return rk([
        ["همکف", "۱", "۲"],
        ["۳", "۴", "۵"],
        ["۶", "۷", "۸+"],
        [TEXTS["btn_cancel_sale"]],
    ])


def sale_yes_no_reply():
    return rk([["✅ دارد", "❌ ندارد"], [TEXTS["btn_cancel_sale"]]])


def sale_cancel_reply():
    return rk([[TEXTS["btn_cancel_sale"]]])


def sale_summary_reply():
    return rk([
        [TEXTS["sale_btn_confirm"]],
        [TEXTS["sale_btn_cancel"]],
    ])


# ============ handoff ============

def handoff_start_reply():
    return rk([
        [TEXTS["handoff_btn_office"]],
        [TEXTS["handoff_btn_free"]],
        [TEXTS["handoff_btn_direct"]],
        [TEXTS["btn_menu"]],
    ])


def handoff_free_phone_confirm_reply():
    return rk([
        [TEXTS["handoff_free_phone_yes"]],
        [TEXTS["handoff_free_phone_no"]],
        [TEXTS["btn_menu"]],
    ])


def handoff_direct_kb(phone: str):
    return kb([
        [("📋 کپی شماره", f"copyphone_{phone}")],
        [("🏠 منوی اصلی", "back_menu")],
    ])


# ============ cs / probe ============

def cs_goal_reply():
    return rk([
        ["🏡 برای سکونت خودم"],
        ["📈 سرمایه‌گذاری"],
        ["🔑 اجاره / رهن"],
        [TEXTS["btn_menu"]],
    ])


def cs_household_reply():
    if CFG.HOUSEHOLD_KB_CFG:
        rows, row = [], []
        for btn in CFG.HOUSEHOLD_KB_CFG:
            row.append(btn.get("title", "?"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return rk(rows)
    return rk([
        ["🙋 تنها یا زوج"],
        ["👥 ۳ تا ۴ نفر"],
        ["👪 ۵ نفر یا بیشتر"],
        ["🤷 فرقی نداره"],
        [TEXTS["btn_menu"]],
    ])


def cs_budget_reply(rental: bool):
    if rental:
        return rk([
            ["۵۰ میلیون", "۱۰۰ میلیون", "۲۰۰ میلیون"],
            ["۳۰۰ میلیون", "۵۰۰ میلیون", "۱ میلیارد"],
            [TEXTS["btn_menu"]],
        ])
    return rk([
        ["۱ میلیارد", "۲ میلیارد", "۳ میلیارد"],
        ["۴ میلیارد", "۶ میلیارد", "۱۰ میلیارد"],
        [TEXTS["btn_menu"]],
    ])


def cs_area_reply():
    return rk([["⏭ فرقی نداره"], [TEXTS["btn_menu"]]])


def cs_priority_reply():
    return rk([
        ["💸 صرفه‌ی اقتصادی"],
        ["📐 متراژ بزرگ‌تر"],
        ["📍 موقعیت و محله"],
        ["🖼 آگهی کامل و عکس‌دار"],
        ["⚖️ همه‌چی متعادل"],
        [TEXTS["btn_menu"]],
    ])


def cs_results_reply():
    return rk([
        [f"🔄 {to_fa(TEXTS.get('picks', 3))} پیشنهاد بعدی"],
        ["✏️ تغییر معیارها"],
        [TEXTS["btn_visit_start"]],
        [TEXTS["btn_menu"]],
    ])


def cs_edit_reply():
    return rk([
        ["💰 تغییر بودجه", "📍 تغییر محله"],
        ["🎯 تغییر اولویت", "🔄 از اول"],
        [TEXTS["btn_back"]],
    ])


def probe_money_reply():
    return rk([
        ["۱ میلیارد", "۲ میلیارد", "۳ میلیارد"],
        ["۴ میلیارد", "۶ میلیارد", "۱۰ میلیارد"],
        [TEXTS["btn_menu"]],
    ])


def probe_done_reply():
    return rk([["💬 مشاوره با همین بودجه"], [TEXTS["btn_menu"]]])
