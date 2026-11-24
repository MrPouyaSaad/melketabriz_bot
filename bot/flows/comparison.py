"""Two-property customer comparison, backed by the shared selection service."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from core.property_selection import SelectedProperty, select_codes

from ..analytics import runtime_bot_id
from ..formatting import esc
from ..keyboards import kb, main_reply, rk
from ..money import money_words, to_fa
from ..send import send_text, send_property


PRIORITIES = (
    ("price", "قیمت مناسب‌تر"),
    ("area", "متراژ بیشتر"),
    ("newer", "نوساز بودن"),
    ("amenities", "امکانات بهتر"),
    ("location", "موقعیت مکانی"),
    ("general", "مقایسه عمومی"),
)
PRIORITY_LABELS = dict(PRIORITIES)
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CODE = re.compile(r"[0-9]{3,32}\Z")
_BACK = "⬅️ بازگشت"
_CANCEL = "❌ لغو مقایسه"
_AGAIN = "🔄 شروع دوباره"


def _safe(value: Any, limit: int = 110) -> str:
    value = " ".join(esc(value).split())
    return value[:limit] + ("…" if len(value) > limit else "") if value else "ثبت نشده"


def _number(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", ""))
        return number if 0 < number < float("inf") else None
    except (TypeError, ValueError):
        return None


def _money(value: Any) -> str:
    return money_words(value) if value is not None else "ثبت نشده"


def _field(value: Any) -> str:
    return to_fa(_safe(value, 65)) if value not in (None, "") else "ثبت نشده"


def _yes_no(value: Any) -> str:
    if value in (True, 1, "true", "True", "1", "بله", "دارد"):
        return "دارد"
    if value in (False, 0, "false", "False", "0", "خیر", "ندارد"):
        return "ندارد"
    return _field(value)


def _amenities(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        parts = value
    elif isinstance(value, str):
        parts = re.split(r"[,،؛;]", value)
    else:
        parts = ()
    return {" ".join(str(item).split())[:60] for item in parts if str(item).strip()}


def property_card(prop: SelectedProperty, label: str) -> str:
    lines = [f"{label} | {_safe(prop.title, 90)}", f"کد: {to_fa(prop.code)}",
             f"موقعیت: {_safe(prop.area_name or prop.city, 65)}",
             f"قیمت کل: {_money(prop.price)}"]
    if prop.deposit is not None or prop.rent is not None:
        lines.extend((f"رهن: {_money(prop.deposit)}", f"اجاره: {_money(prop.rent)}"))
    lines.extend((f"قیمت هر متر: {_money(prop.price_per_square_meter)}",
                  f"متراژ: {_field(prop.area)} متر | اتاق: {_field(prop.rooms)}",
                  f"سن بنا: {_field(prop.building_age)} | سال ساخت: {_field(prop.construction_year)}",
                  f"طبقه: {_field(prop.floor)} | پارکینگ: {_yes_no(prop.parking)} | آسانسور: {_yes_no(prop.elevator)}"))
    for title, value in (("کل طبقات", prop.total_floors), ("واحد در طبقه", prop.units_per_floor),
                         ("جهت", prop.direction), ("نوع ساخت", prop.build_type),
                         ("نوع سند", prop.doc_type)):
        if value not in (None, ""):
            lines.append(f"{title}: {_field(value)}")
    amenities = "، ".join(sorted(_amenities(prop.amenities)))
    if amenities:
        lines.append(f"امکانات: {_safe(amenities, 170)}")
    if prop.description:
        lines.append(f"توضیحات: {_safe(prop.description, 160)}")
    if prop.advertisement_url:
        lines.append(f"لینک: {prop.advertisement_url}")
    return "\n".join(lines)


def comparison_text(first: SelectedProperty, second: SelectedProperty) -> str:
    rows = ["⚖️ مقایسه دو ملک", f"گزینه ۱: {to_fa(first.code)} | گزینه ۲: {to_fa(second.code)}"]
    for title, a, b in (
        ("محله", first.area_name or first.city, second.area_name or second.city),
        ("قیمت کل", _money(first.price), _money(second.price)),
        ("رهن", _money(first.deposit), _money(second.deposit)),
        ("اجاره", _money(first.rent), _money(second.rent)),
        ("قیمت هر متر", _money(first.price_per_square_meter), _money(second.price_per_square_meter)),
        ("متراژ", _field(first.area), _field(second.area)),
        ("اتاق", _field(first.rooms), _field(second.rooms)),
        ("سن بنا", _field(first.building_age), _field(second.building_age)),
        ("سال ساخت", _field(first.construction_year), _field(second.construction_year)),
        ("طبقه", _field(first.floor), _field(second.floor)),
        ("کل طبقات", _field(first.total_floors), _field(second.total_floors)),
        ("واحد در طبقه", _field(first.units_per_floor), _field(second.units_per_floor)),
        ("جهت", _field(first.direction), _field(second.direction)),
        ("نوع ساخت", _field(first.build_type), _field(second.build_type)),
        ("نوع سند", _field(first.doc_type), _field(second.doc_type)),
        ("پارکینگ", _yes_no(first.parking), _yes_no(second.parking)),
        ("آسانسور", _yes_no(first.elevator), _yes_no(second.elevator)),
    ):
        if a == b == "ثبت نشده":
            continue
        rows.append(f"{title}: ۱) {_safe(a, 45)} | ۲) {_safe(b, 45)}")
    only_a = sorted(_amenities(first.amenities) - _amenities(second.amenities))
    only_b = sorted(_amenities(second.amenities) - _amenities(first.amenities))
    rows.append("امکانات فقط در ۱: " + (_safe("، ".join(only_a), 100) if only_a else "مورد ثبت‌شده‌ای نیست"))
    rows.append("امکانات فقط در ۲: " + (_safe("، ".join(only_b), 100) if only_b else "مورد ثبت‌شده‌ای نیست"))
    return "\n".join(rows)


def analysis_text(first: SelectedProperty, second: SelectedProperty, priority: str) -> str:
    strengths = [[], []]
    differences = []

    def compare_number(a: Any, b: Any, label: str, *, lower: bool = False, money: bool = False):
        av, bv = _number(a), _number(b)
        if av is None or bv is None or av == bv:
            return None
        winner = 0 if (av < bv if lower else av > bv) else 1
        strengths[winner].append(label)
        format_value = _money if money else lambda value: to_fa(int(value) if value.is_integer() else value)
        differences.append(f"{label}: گزینه ۱ {format_value(av)}، گزینه ۲ {format_value(bv)}")
        return winner

    cheaper = compare_number(first.price, second.price, "قیمت کل کمتر", lower=True, money=True)
    larger = compare_number(first.area, second.area, "متراژ بیشتر")
    newer = compare_number(first.construction_year, second.construction_year, "سال ساخت جدیدتر")
    if newer is None:
        newer = compare_number(first.building_age, second.building_age, "سن بنای کمتر", lower=True)
    per_meter = compare_number(first.price_per_square_meter, second.price_per_square_meter,
                               "قیمت هر متر کمتر", lower=True, money=True)
    extras = [_amenities(first.amenities) - _amenities(second.amenities),
              _amenities(second.amenities) - _amenities(first.amenities)]
    for index, value in enumerate(extras):
        if value:
            strengths[index].append("امکانات اختصاصی ثبت‌شده: " + _safe("، ".join(sorted(value)), 85))
    for name in ("parking", "elevator"):
        a, b = _yes_no(getattr(first, name)), _yes_no(getattr(second, name))
        if {a, b} == {"دارد", "ندارد"}:
            strengths[0 if a == "دارد" else 1].append("پارکینگ" if name == "parking" else "آسانسور")
    if (first.area_name or first.city) != (second.area_name or second.city):
        differences.append("موقعیت دو آگهی متفاوت است؛ مناسب‌تر بودن محله به ترجیح شما بستگی دارد.")
    if cheaper is not None and larger is not None and cheaper != larger:
        differences.append("بین هزینهٔ کمتر و فضای بزرگ‌تر باید اولویت‌گذاری شود.")
    if cheaper is not None and newer is not None and cheaper != newer:
        differences.append("گزینهٔ ارزان‌تر، الزاماً نوسازتر نیست.")
    if per_meter is not None:
        differences.append("قیمت هر متر فقط نسبت قیمت ثبت‌شده به متراژ است، نه ارزش‌گذاری بازار.")
    if first.deposit is not None or second.deposit is not None or first.rent is not None or second.rent is not None:
        differences.append("در آگهی‌های اجاره، رهن و اجاره را جداگانه با بودجهٔ خود بسنجید.")

    preference = {"price": cheaper, "area": larger, "newer": newer,
                  "amenities": 0 if len(extras[0]) > len(extras[1]) else
                  1 if len(extras[1]) > len(extras[0]) else None,
                  "location": None, "general": None}.get(priority)
    if preference is not None:
        reason = "امکانات بیشتری در آگهی ثبت کرده است" if priority == "amenities" else \
                 f"در معیار «{PRIORITY_LABELS[priority]}» برتری ثبت‌شده دارد"
        recommendation = f"با اولویت «{PRIORITY_LABELS[priority]}»، گزینهٔ {to_fa(preference + 1)} {reason}؛ سایر تفاوت‌ها را هم در تصمیم نهایی لحاظ کنید."
    elif priority == "location":
        recommendation = "برای اولویت موقعیت، محله‌های ثبت‌شده را با نیاز و مسیرهای روزانهٔ خود بسنجید؛ داده‌ای برای رتبه‌بندی محله‌ها نداریم."
    else:
        recommendation = "بدون دانستن اولویت شما، برتری قطعی قابل اعلام نیست؛ تفاوت‌های بالا را با بودجه و نیازتان بسنجید."
    lines = ["🧭 جمع‌بندی کارشناسی",
             "نقاط قوت گزینه ۱: " + ("؛ ".join(strengths[0][:4]) if strengths[0] else "مزیت قطعی در داده‌های قابل‌مقایسه ثبت نشده"),
             "نقاط قوت گزینه ۲: " + ("؛ ".join(strengths[1][:4]) if strengths[1] else "مزیت قطعی در داده‌های قابل‌مقایسه ثبت نشده"),
             "", "تفاوت‌های مهم: " + ("؛ ".join(differences[:4]) if differences else "دادهٔ کافی برای نتیجه‌گیری بیشتر موجود نیست"),
             "", recommendation]
    return "\n".join(lines)[:1700]


async def _send_card(chat_id: int, prop: SelectedProperty, label: str) -> None:
    caption = property_card(prop, label)
    from core import search_link_cache
    source = await asyncio.to_thread(search_link_cache._source, runtime_bot_id())
    image_prop = {"code": prop.code, "images": [{"image": prop.primary_image}] if prop.primary_image else [],
                  "__source_config": source}
    # Two specialized comparison cards stay two cards, not ordinary galleries.
    await send_property(image_prop, chat_id, caption=caption, resolve_gallery=False, max_photos=1)


def _controls(*, again: bool = False):
    return rk([[ _AGAIN, _BACK], [_CANCEL]] if again else [[_BACK, _CANCEL]])


async def start(chat_id: int, state) -> None:
    state.reset_forms()
    state.comparison_step = "first"
    await send_text(chat_id, "⚖️ دو کد آگهی را یکی‌یکی بفرست. مشخصات واقعی آن‌ها را بررسی می‌کنم و سپس با اولویت دلخواهت مقایسه می‌کنم.\n\nکد ملک اول را بفرست:",
                    reply_markup=_controls())


async def _lookup(chat_id: int, text: str) -> SelectedProperty | None:
    code = text.translate(_DIGITS).strip()
    if not _CODE.fullmatch(code):
        await send_text(chat_id, "کد آگهی باید فقط ۳ تا ۳۲ رقم باشد. دوباره بفرست.")
        return None
    try:
        result = await asyncio.to_thread(select_codes, runtime_bot_id(), [code])
    except Exception:
        await send_text(chat_id, "دریافت آگهی فعلاً ممکن نیست؛ دوباره تلاش کن.")
        return None
    if result.errors or not result.complete:
        await send_text(chat_id, "منبع آگهی فعلاً در دسترس نیست؛ انتخاب قبلی حفظ شد. دوباره تلاش کن.")
        return None
    if not result.properties:
        await send_text(chat_id, "آگهی با این کد پیدا نشد. کد دیگری بفرست.")
        return None
    return result.properties[0]


async def handle_text(chat_id: int, state, text: str) -> None:
    if text == _CANCEL:
        state.reset_forms()
        await send_text(chat_id, "مقایسه لغو شد.", reply_markup=main_reply())
        return
    if text == _BACK:
        await control(chat_id, state, "back")
        return
    if text == _AGAIN:
        await start(chat_id, state)
        return
    if state.comparison_step in {"first", "second"}:
        code = text.translate(_DIGITS).strip()
        if state.comparison_step == "second" and state.comparison_first and code == state.comparison_first.code:
            await send_text(chat_id, "دو ملک باید کدهای متفاوت داشته باشند. کد ملک دوم را بفرست.")
            return
        prop = await _lookup(chat_id, text)
        if prop is None:
            return
        if state.comparison_step == "second" and state.comparison_first and prop.code == state.comparison_first.code:
            await send_text(chat_id, "دو ملک باید کدهای متفاوت داشته باشند. کد ملک دوم را بفرست.")
            return
        if state.comparison_step == "first":
            state.comparison_first = prop
            state.comparison_step = "second"
            await _send_card(chat_id, prop, "ملک اول")
            await send_text(chat_id, "کد ملک دوم را بفرست:", reply_markup=_controls())
        else:
            state.comparison_second = prop
            state.comparison_step = "priority"
            await _send_card(chat_id, prop, "ملک دوم")
            await send_text(chat_id, "برای جمع‌بندی، کدام اولویت برایت مهم‌تر است؟",
                            reply_markup=kb([[(label, f"comparison_priority_{key}")]
                                             for key, label in PRIORITIES] +
                                            [[(_BACK, "comparison_back"), (_CANCEL, "comparison_cancel")]]))
        return
    if state.comparison_step == "priority":
        priority = next((key for key, label in PRIORITIES if label == text), None)
        if priority:
            await choose_priority(chat_id, state, priority)
        else:
            await send_text(chat_id, "یکی از اولویت‌ها را انتخاب کن یا «مقایسه عمومی» را بزن.")
        return
    await send_text(chat_id, "برای مقایسهٔ جدید «شروع دوباره» را بزن.", reply_markup=_controls(again=True))


async def choose_priority(chat_id: int, state, priority: str) -> None:
    if state.comparison_step != "priority" or priority not in PRIORITY_LABELS or not state.comparison_first or not state.comparison_second:
        await send_text(chat_id, "این انتخاب دیگر معتبر نیست؛ مقایسهٔ جدیدی شروع کن.", reply_markup=_controls(again=True))
        return
    first, second = state.comparison_first, state.comparison_second
    state.comparison_step = "done"
    await send_text(chat_id, comparison_text(first, second))
    await send_text(chat_id, analysis_text(first, second, priority), reply_markup=_controls(again=True))


async def control(chat_id: int, state, action: str) -> None:
    if action == "cancel":
        await handle_text(chat_id, state, _CANCEL)
    elif action == "restart":
        await start(chat_id, state)
    elif action == "back":
        if state.comparison_step == "priority":
            state.comparison_second = None
            state.comparison_step = "second"
            await send_text(chat_id, "کد ملک دوم را بفرست:", reply_markup=_controls())
        elif state.comparison_step == "second":
            state.comparison_first = None
            state.comparison_step = "first"
            await send_text(chat_id, "کد ملک اول را بفرست:", reply_markup=_controls())
        else:
            state.comparison_step = "idle"
            state.comparison_first = None
            state.comparison_second = None
            from ..smart_tools import available_customer_tools
            tools = available_customer_tools(runtime_bot_id())
            await send_text(chat_id, "🧰 ابزارهای هوشمند", reply_markup=rk(
                [[tool.title] for tool in tools] + [["بازگشت به منوی اصلی"]]))
