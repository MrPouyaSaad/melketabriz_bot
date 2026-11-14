# bot/keyboards.py
"""
همه‌ی کیبوردها (Reply و Inline).
"""

from baleRobot import (
    InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton,
)

from .texts import TEXTS, txt
from .money import to_fa
from .areas import AREAS_GROUPS

from . import config_loader as CFG


# ============ helpers ============

def rk(rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(t) for t in row] for row in rows],
        resize_keyboard=True,
    )


def kb(rows):
    return InlineKeyboardMarkup.quick(rows)


# ============ main menu ============

def main_reply():
    if CFG.MAIN_MENU_CFG:
        rows, row = [], []
        for btn in CFG.MAIN_MENU_CFG:
            row.append(btn.get("title", "?"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return rk(rows)
    return rk([
        [TEXTS["menu_visit"], TEXTS["menu_search"]],
        [TEXTS["menu_search_code"], TEXTS["menu_sale"]],
        [TEXTS["menu_support"]],
    ])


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
        return rk(rows)
    return rk([
        [TEXTS["search_trade_buy"], TEXTS["search_trade_rent"]],
        [TEXTS["search_trade_back"]],
    ])


def ptype_reply():
    return rk([
        [TEXTS["search_ptype_apartment"], TEXTS["search_ptype_house"]],
        [TEXTS["search_ptype_any"]],
        [TEXTS["btn_menu"]],
    ])


# ============ area ============

def groups_selection_kb(state):
    rows, row = [], []
    for gid in sorted(AREAS_GROUPS.keys()):
        mark = "✅" if gid in state.area_groups_selected else "▫️"
        row.append((f"{mark} گروه {to_fa(gid)}", f"arpickg_{gid}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def groups_reply_keyboard():
    return rk([
        [TEXTS["btn_groups_done"]],
        [TEXTS["btn_groups_clear"], TEXTS["btn_area_skip"]],
        [TEXTS["btn_menu"]],
    ])


def areas_of_groups_kb(state):
    selected = set(state.area_ids)
    rows = []
    for gid in state.area_groups_selected:
        items = AREAS_GROUPS.get(gid, [])
        rows.append([(f"— گروه {to_fa(gid)} —", "arno")])
        row = []
        for name, aid in items:
            mark = "✅" if aid in selected else "▫️"
            row.append((f"{mark} {name}", f"arpick_{aid}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
    return rows


def areas_reply_keyboard():
    return rk([
        [TEXTS["btn_area_done"]],
        [TEXTS["btn_area_clear"], TEXTS["btn_back_groups"]],
        [TEXTS["btn_menu"]],
    ])


def summary_reply():
    return rk([
        [TEXTS["btn_start_search"]],
        [TEXTS["btn_restart_search"], TEXTS["btn_back"]],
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
    """منوی انتخاب روش درخواست بازدید."""
    return rk([
        [TEXTS.get("visit_from_seen", "📋 از آگهی‌های دیده‌شده")],
        [TEXTS.get("visit_direct_code", "🔢 مستقیم با کد")],
        [TEXTS["btn_menu"]],
    ])


def visit_multi_kb(state):
    """
    کیبورد چندانتخابی آگهی‌ها — لیست ردیف‌ها برمی‌گرداند
    (نه kb)، چون فراخوان kb(rows) می‌زند.
    """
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


# ============ pick / actions on a property ============

def pick_kb(code: str):
    if CFG.PICK_KB_CFG:
        rows = []
        for b in CFG.PICK_KB_CFG:
            action = (b.get("action", "") or "").replace("CODE", code)
            rows.append([(b.get("title", "?"), action)])
        return kb(rows)
    return kb([
        [("📅 درخواست بازدید", f"visit_{code}")],
        [("❤️ خوشم اومد", f"like_{code}"), ("👎 نه", f"dis_{code}")],
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 تماس مشاور", f"adv_{code}")],
    ])


def liked_kb(code: str):
    return kb([
        [("📅 درخواست بازدید", f"visit_{code}")],
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 تماس مشاور", f"adv_{code}")],
    ])


def dislike_reason_kb(code: str):
    return kb([
        [("💸 گرونه", f"dr1_{code}"), ("📐 کوچیکه", f"dr2_{code}")],
        [("📍 محله‌ش نه", f"dr3_{code}"), ("🖼 اطلاعاتش کم", f"dr4_{code}")],
    ])


def code_result_kb(code: str):
    """نتیجه جستجو با کد — بدون دکمه استوری."""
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

def ho_time_reply():
    times = TEXTS.get("ho_times", ["📞 هر وقت زودتر"])
    rows, row = [], []
    for t in times:
        row.append(t)
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([TEXTS["btn_menu"]])
    return rk(rows)


def ho_phone_confirm_reply():
    return rk([
        [TEXTS["ho_phone_yes"]],
        [TEXTS["ho_phone_no"]],
        [TEXTS["btn_menu"]],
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