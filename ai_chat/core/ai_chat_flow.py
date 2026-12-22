"""Deterministic central-chat workflow. No model, network, or CRM side effects."""
from __future__ import annotations

import copy
import re
import secrets
import time

ROUTES = {
    "buy": "می‌خوام خرید انجام بدم",
    "sell": "می‌خوام فروش انجام بدم",
    "buy_sell": "خرید و فروش همزمان",
    "rent": "می‌خوام اجاره کنم",
    "rent_out": "می‌خوام اجاره بدم",
}
CODE_LOOKUP_LABEL = "جست‌وجو با کد آگهی"
# Home screen shows only these four options. Rent/lease stay in ROUTES so the
# backend infrastructure remains available, but they are not offered on the home screen.
MAIN_MENU_BUTTONS = [ROUTES["buy"], ROUTES["sell"], ROUTES["buy_sell"], CODE_LOOKUP_LABEL]
# Full set of route labels still accepted by the backend (keeps rent infra usable).
ALL_ROUTE_LABELS = list(ROUTES.values()) + [CODE_LOOKUP_LABEL]
WELCOME = "من دستیار هوشمند مهندس احمدی در ملک تبریز هستم."
INTRO = "برای اینکه بهتر بتونم کنارت باشم و راهنماییت کنم، چند تا سؤال کوتاه ازت می‌پرسم."
ROUTE_QUESTION = "خب، بریم ببینیم دنبال چه کاری هستی؟ 🌱"
WELCOME_ALL = (
    "به ملک تبریز خوش اومدی 👋\n"
    "خونه مناسب، از همین‌جا شروع می‌شه ✨\n\n"
    "من دستیار هوشمند مهندس احمدی در ملک تبریز هستم.\n"
    "برای اینکه بهتر بتونم کنارت باشم و راهنماییت کنم، چند تا سؤال کوتاه ازت می‌پرسم.\n\n"
    "خب، بریم ببینیم دنبال چه کاری هستی؟ 🌱"
)
INVALID = "ببخشید، می‌شه این مورد رو یه کم واضح‌تر بگی تا درست متوجه بشم؟ 🌷"
PROPERTY_TYPES = {
    "آپارتمان": "apartment", "خانه ویلایی": "house", "زمین و کلنگی": "land",
    "مغازه / تجاری": "shop", "سایر موارد": "other",
}
# Older buyer prompts labelled the same category «تجاری و اداری»; keep it
# accepted for in-flight chats, but persist the provider-supported «shop»
# value so automatic search works.
PROPERTY_TYPE_ALIASES = {
    "تجاری و اداری": "shop",
    "مغازه": "shop",
    "تجاری": "shop",
}
# Seller-facing file categories (section 1 of the comprehensive seller
# management spec). Values stay inside the canonical PROPERTY_TYPES set so
# every downstream consumer (cards, campaigns, reports) keeps one vocabulary.
SELL_PROPERTY_TYPES = {
    "آپارتمان مسکونی": "apartment",
    "حیاط ویلایی": "house",
    "زمین / ملک کلنگی": "land",
    "ساختمان یکجا": "building",
    "ویلا / زمین ویلایی": "villa_garden",
    "باغ / زمین کشاورزی": "garden_farm",
    "مغازه / تجاری": "shop",
    "دفتر کار": "office",
    "کارخانه": "industrial",
    "سوله / صنعتی": "concrete_industrial",
    "پیش فروش": "presale",
    "سایر املاک": "other",
}
# The twelve seller form categories as (persisted type -> Persian label). Kept
# next to the option map so panels and the reporter bot render the same words.
SALE_PROPERTY_LABELS_FA = {code: label for label, code in SELL_PROPERTY_TYPES.items()}
# Accepted seller answers: the twelve seller labels plus the older seller
# vocabulary (for in-flight chats) and the buyer vocabulary, each mapped to
# its persisted type code.
SELL_TYPE_OPTIONS = {label: code for label, code in SELL_PROPERTY_TYPES.items()}
SELL_TYPE_OPTIONS.update({
    "خانه و حیاط": "house", "ملک کلنگی": "old_property", "ویلا و باغ‌ویلا": "villa_garden",
    "مغازه و تجاری": "shop", "اداری و خدماتی": "office", "باغ و زمین کشاورزی": "garden_farm",
    "صنعتی و سوله": "industrial", "پیش‌فروش و نیمه‌کاره": "presale",
})
SELL_TYPE_OPTIONS.update(PROPERTY_TYPES)
SELL_TYPE_OPTIONS.update(PROPERTY_TYPE_ALIASES)
# code -> Persian label (used when building the persisted sale request).
SELL_PROPERTY_LABELS = dict(SALE_PROPERTY_LABELS_FA)
PURCHASE = ["motivation", "property_type", "budget", "area", "timing", "results"]
REGION_CATEGORIES = {
    "مناطق ممتاز": ["الهی‌پرست", "ولیعصر", "ائل‌گلی", "فردوس", "۳۵ متری سینا", "رشدیه"],
    "مناطق اعیان‌نشین": ["پرواز", "آبرسان", "رجایی‌شهر", "زعفرانیه", "گلشهر", "سهند (ائل‌گلی)"],
    "مناطق مرغوب": ["یاغچیان", "ولیعصر جنوبی", "توانیر", "باغچه‌بان", "خاوران", "ویلاشهر", "کوی زیتون", "سپهر صادرات", "فرشته جنوبی", "استانداری", "منظریه", "فرشته شمالی", "قطران", "صائب", "شریعتی", "لاله‌زار", "کوی فیروز", "کوچه صدر", "پاستور قدیم"],
    "مناطق متوسط": ["مرزداران", "نصر", "باغمیشه", "الهیه", "ولی امر", "ولیعصر ۲", "گلکار", "کوی زمرد", "رضا نژاد شمالی", "منصور", "تپلی باغ", "رضا نژاد جنوبی", "کوی پزشکان آبرسان", "جدیری", "حاج جبار نائب", "پاستور جدید", "طالقانی", "حافظ", "ششگلان", "مارالان", "دامپزشکی", "مقصودیه", "خطیب", "نصف‌راه", "ورزش", "رسالت", "راه‌آهن"],
    "مناطق اقتصادی": ["منجم قره‌آقاج", "حجتی", "فلسطین", "عباسی", "کوچه باغ شهرک رازی و باکری", "عارف", "کوی لاله شهرک فجر و نور", "لاله", "چهارراه لاله", "جلالیه", "فجر", "شمس تبریزی (دوه‌چی)", "شهرک طالقانی (سفیر امید)", "نظام پزشکی", "شهرک امام (خانه‌سازی)"],
}
# Seller area is a free typed address (no region category buttons).
REGION_AREA_STEPS = {"area", "owner_area"}
REGION_ANYWHERE_TEXT = "فرقی نمی‌کنه، خودت پیشنهاد بده"
# Display labels are never split in the UI; at confirmation each label maps to
# canonical source area names that resolve against the active area directory.
REGION_DISPLAY_ALIASES = {
    "رضا نژاد شمالی": ["رضانژاد شمالی"],
    "رضا نژاد جنوبی": ["رضانژاد جنوبی"],
    "حاج جبار نائب": ["حاج جبار نایب"],
    "منجم قره‌آقاج": ["منجم", "قره آقاج"],
    "کوچه باغ شهرک رازی و باکری": ["کوچه باغ", "شهرک رازی و باکری"],
    "کوی لاله شهرک فجر و نور": ["کوی لاله", "شهرک فجر و نور"],
}
_REGION_DISPLAY_TO_CANONICAL = {}
for _display, _canonical in REGION_DISPLAY_ALIASES.items():
    _REGION_DISPLAY_TO_CANONICAL[_display] = _canonical
_REGION_CANONICAL_TO_DISPLAY = {}
for _display, _canonicals in REGION_DISPLAY_ALIASES.items():
    for _canonical in _canonicals:
        _REGION_CANONICAL_TO_DISPLAY[_canonical] = _display
_REGION_CANONICAL_TO_DISPLAY["کوچه‌باغ"] = "کوچه باغ شهرک رازی و باکری"
REGION_DISPLAY_NAMES = [name for names in REGION_CATEGORIES.values() for name in names]

def canonical_region_names(names):
    out = []
    for name in names or []:
        for canonical in REGION_DISPLAY_ALIASES.get(name, [name]):
            if canonical not in out:
                out.append(canonical)
    return out

def region_display_names(names):
    out = []
    for name in names or []:
        display = name if name in REGION_DISPLAY_NAMES else _REGION_CANONICAL_TO_DISPLAY.get(name, name)
        if display not in out:
            out.append(display)
    return out

def apply_region_draft(state, regions, anywhere=False, seq=None):
    """Validate and store a silent (non-message) region draft on flow state."""
    if (state or {}).get("current_step") not in REGION_AREA_STEPS:
        raise ValueError("not_in_region_step")
    if seq is not None:
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            raise ValueError("invalid_seq") from None
        if seq < 0:
            raise ValueError("invalid_seq")
        if seq <= int(state.get("region_draft_seq") or 0):
            return copy.deepcopy(state)
    selected = []
    for name in regions or []:
        if not isinstance(name, str) or name not in REGION_DISPLAY_NAMES:
            raise ValueError("invalid_region")
        if name not in selected:
            selected.append(name)
    next_state = copy.deepcopy(state)
    next_state["area_selection"] = [] if anywhere else selected
    next_state["area_anywhere"] = bool(anywhere)
    if seq is not None:
        next_state["region_draft_seq"] = seq
    next_state["last_activity"] = time.time()
    next_state["revision"] = int(next_state.get("revision") or 0) + 1
    return next_state

def region_selector_payload(state):
    state = state or {}
    step = state.get("current_step")
    return {
        "categories": [{"name": name, "regions": list(regions)} for name, regions in REGION_CATEGORIES.items()],
        "aliases": REGION_DISPLAY_ALIASES,
        "selected": region_display_names(state.get("area_selection") or []) if step in REGION_AREA_STEPS else [],
        "anywhere": bool(state.get("area_anywhere")) if step in REGION_AREA_STEPS else False,
        "draft_seq": int(state.get("region_draft_seq") or 0),
        "step": step,
    }
REGION_NO_LIMIT = "بدون محدودیت منطقه"
REGION_CONFIRM = "تأیید مناطق"
REGION_BACK = "بازگشت به دسته‌بندی مناطق"
BUDGET_RANGE_CONFIRM = "تأیید متراژ و بودجه"
BUDGET_PRICE_CEILING_BILLION = 300
BUDGET_AREA_CEILING = 600
# Sequential property delivery is active: results are served one card at a
# time (the 6→4→2 pyramid in core.recommendation is bypassed in the route,
# not removed). This label is the in-card «next property» action.
NEXT_PROPERTY_LABEL = "مشاهده فایل بعدی ←"
SEQUENTIAL_EXHAUSTED_TEXT = ("فعلاً فایل دیگری مطابق شرایط شما پیدا نکردم. "
                           "می‌تونید بودجه یا متراژتون رو تغییر بدید تا گزینه‌های بیشتری بررسی کنیم.")
BUDGET_RANGE_DEFAULTS = {"price_min_billion": 10, "price_max_billion": 50, "area_min": 90, "area_max": 160}

def _budget_int(value, ceiling):
    return type(value) is int and 0 <= value <= ceiling

def apply_budget_draft(state, price_min_billion, price_max_billion, area_min, area_max, seq=None):
    """Validate and store a silent (non-message) budget/area range draft."""
    if (state or {}).get("current_step") != "budget":
        raise ValueError("not_in_budget_step")
    if seq is not None:
        if type(seq) is not int or seq < 0:
            raise ValueError("invalid_seq")
        if seq <= int(state.get("budget_draft_seq") or 0):
            return copy.deepcopy(state)
    if not (_budget_int(price_min_billion, BUDGET_PRICE_CEILING_BILLION)
            and _budget_int(price_max_billion, BUDGET_PRICE_CEILING_BILLION)
            and _budget_int(area_min, BUDGET_AREA_CEILING)
            and _budget_int(area_max, BUDGET_AREA_CEILING)
            and price_min_billion <= price_max_billion
            and area_min <= area_max):
        raise ValueError("invalid_budget_range")
    next_state = copy.deepcopy(state)
    next_state["budget_range"] = {
        "price_min_billion": price_min_billion,
        "price_max_billion": price_max_billion,
        "area_min": area_min,
        "area_max": area_max,
    }
    if seq is not None:
        next_state["budget_draft_seq"] = seq
    next_state["last_activity"] = time.time()
    next_state["revision"] = int(next_state.get("revision") or 0) + 1
    return next_state

def _budget_range_parsed(state):
    draft = (state or {}).get("budget_range") or {}
    price_min = draft.get("price_min_billion")
    price_max = draft.get("price_max_billion")
    area_min = draft.get("area_min")
    area_max = draft.get("area_max")
    if not (_budget_int(price_min, BUDGET_PRICE_CEILING_BILLION)
            and _budget_int(price_max, BUDGET_PRICE_CEILING_BILLION)
            and _budget_int(area_min, BUDGET_AREA_CEILING)
            and _budget_int(area_max, BUDGET_AREA_CEILING)
            and price_min <= price_max and area_min <= area_max):
        return None
    return {"budget_min": price_min * 1_000_000_000, "budget_max": price_max * 1_000_000_000,
            "area_min": area_min, "area_max": area_max}

def budget_range_payload(state):
    state = state or {}
    answers = state.get("collected_answers") or {}
    draft = state.get("budget_range") or {}

    def pick(draft_value, answer_value, default):
        if type(draft_value) is int:
            return draft_value
        if type(answer_value) is int:
            return answer_value
        return default

    def billion(value):
        return int(round(value / 1_000_000_000)) if type(value) is int else None

    price_min = pick(draft.get("price_min_billion"), billion(answers.get("budget_min")), BUDGET_RANGE_DEFAULTS["price_min_billion"])
    price_max = pick(draft.get("price_max_billion"), billion(answers.get("budget_max")), BUDGET_RANGE_DEFAULTS["price_max_billion"])
    area_min = pick(draft.get("area_min"), answers.get("area_min"), BUDGET_RANGE_DEFAULTS["area_min"])
    area_max = pick(draft.get("area_max"), answers.get("area_max"), BUDGET_RANGE_DEFAULTS["area_max"])
    clamp = lambda v, hi: max(0, min(hi, v))
    price_min = clamp(price_min, BUDGET_PRICE_CEILING_BILLION)
    price_max = clamp(price_max, BUDGET_PRICE_CEILING_BILLION)
    area_min = clamp(area_min, BUDGET_AREA_CEILING)
    area_max = clamp(area_max, BUDGET_AREA_CEILING)
    if price_min > price_max:
        price_max = price_min
    if area_min > area_max:
        area_max = area_min
    return {
        "step": state.get("current_step"),
        "price_min_billion": price_min,
        "price_max_billion": price_max,
        "area_min": area_min,
        "area_max": area_max,
        "draft_seq": int(state.get("budget_draft_seq") or 0),
    }
PROMPTS = {
    "motivation": ("چه عالی! 🤍\nحالا بهم بگو با چه هدفی می‌خوای خرید کنی", ["سکونت خودم یا خانواده", "سرمایه‌گذاری", "حفظ ارزش سرمایه", "خرید برای فرزند یا خانواده", "خرید فرصت مناسب", "فعلاً بررسی بازار"]),
    "property_type": ("خیلی هم خوب! 🌷\nحالا بگو چه نوع ملکی مدنظرته؟", list(PROPERTY_TYPES)),
    "budget": ("عالیه! 🤍\nحالا بگو حدوداً چقدر برای خرید در نظر گرفتی؟ مثلاً: ۱۰ میلیارد تومان", ["هنوز مشخص نیست"]),
    "area": ("حالا از کدام دسته مناطق تبریز انتخاب می‌کنی؟ می‌توانی از چند دسته، چند منطقه انتخاب کنی.", list(REGION_CATEGORIES) + [REGION_NO_LIMIT]),
    "timing": ("یه سؤال کوچیک دیگه! 🌷\nبرای خرید چه زمانی رو در نظر گرفتی؟", ["هرچه زودتر", "تا یک ماه آینده", "تا سه ماه آینده", "فعلاً دارم بررسی می‌کنم"]),
    "sell_type": ("چه ملکی رو برای فروش در نظر داری؟", list(SELL_PROPERTY_TYPES)),
    "sell_timing": ("چه زمانی برای فروش در نظر داری؟ با انتخاب زمان، ثبت فایل، اشتراک اطلاعات و شماره با مشاور، تماس تلفنی و هماهنگی بازدید را تأیید می‌کنی.", ["هرچه زودتر", "تا یک ماه آینده", "تا سه ماه آینده", "عجله‌ای ندارم"]),
    "sell_area": ("آدرس ملک رو خودت بنویس؛ مثلاً محله، خیابان یا کوچه.", []),
    "sell_specs": ("مشخصات ملک رو در یک متن بنویس؛ مثلاً متراژ، تعداد خواب، سال ساخت، پارکینگ، انباری و آسانسور.", []),
    "sell_price": ("حدود قیمت مدنظرت چقدر است؟ مبلغ را فقط به میلیارد بنویس؛ مثلاً: ۵ میلیارد", []),
    "rent_budget": ("حداکثر اجاره ماهانه یا مبلغ رهن مدنظرت چقدر است؟", ["رهن کامل", "هنوز مشخص نیست"]),
    "rent_specs": ("متراژ، تعداد اتاق و امکانات ضروری را بگو.", []),
    "rent_timing": ("از چه زمانی برای اجاره نیاز داری؟", ["هرچه زودتر", "تا یک ماه آینده", "تا سه ماه آینده"]),
    "owner_rent": ("چه نوع ملکی را برای اجاره دادن داری؟", list(PROPERTY_TYPES)),
    "owner_area": ("ملک در کدام منطقه یا محله است؟", list(REGION_CATEGORIES) + [REGION_NO_LIMIT]),
    "owner_specs": ("متراژ، مشخصات و امکانات ملک را بگو.", []),
    "owner_price": ("مبلغ رهن و اجاره مدنظر را بگو.", []),
    "owner_timing": ("از چه زمانی امکان اجاره دادن وجود دارد؟", ["هرچه زودتر", "تا یک ماه آینده", "تا سه ماه آینده"]),
}
PATH_STEPS = {
    "buy": PURCHASE,
    "buy_sell": ["sell_type", "sell_timing", "sell_area", "sell_specs", "sell_price"] + PURCHASE,
    "sell": ["sell_type", "sell_timing", "sell_area", "sell_specs", "sell_price", "complete"],
    "rent": ["property_type", "area", "rent_budget", "rent_specs", "rent_timing", "results"],
    "rent_out": ["owner_rent", "owner_area", "owner_specs", "owner_price", "owner_timing", "complete"],
}

def new_state(conversation_id, customer_id=None):
    return {"conversation_id": conversation_id, "customer_id": customer_id, "selected_path": None,
            "current_step": "route", "collected_answers": {}, "conversation_status": "active",
            "last_activity": time.time(), "search_filters": {}, "results_cursor": 0,
            "sent_property_ids": [], "last_input_id": None, "results": [], "revision": 0,
            "taste_profile": None, "rec_batches": {}, "rec_cycle_fingerprint": None,
            "rec_stage": "discovery", "rec_stage_index": 0, "rec_final_reached": False}

def _digits(s):
    return str(s).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))

def parse_money(text):
    """Parse explicit amounts only; bare values or unknown units are rejected."""
    s = _digits(text).replace(",", "").replace("٬", "").strip().lower()
    if s == "هنوز مشخص نیست": return {"unknown": True}
    unit = 1_000_000_000 if "میلیارد" in s else (1_000_000 if "میلیون" in s else None)
    if unit is None: return None
    # Amounts tied to «متر» are a space, not money («۱۲ میلیارد تومان، ۱۲۰
    # تا ۱۵۰ متر»): keep only the part before the first meter amount when
    # a money unit is present.
    meter_at = s.find("متر")
    if meter_at > 0:
        cut = s.rfind("،", 0, meter_at)
        s = s[:cut] if cut >= 0 else s[:meter_at]
    # Common unambiguous Persian number words.
    words = {"یک": 1, "یه": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5, "شش": 6,
             "هفت": 7, "هشت": 8, "نه": 9, "ده": 10, "پانزده": 15, "بیست": 20}
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    if not nums:
        nums = [str(v) for k, v in words.items() if re.search(rf"(?<!\S){k}(?!\S)", s)]
    if not nums: return None
    amounts = [int(float(n) * unit) for n in nums]
    return {"budget_min": min(amounts), "budget_max": max(amounts)} if len(amounts) > 1 else {"budget_min": amounts[0], "budget_max": amounts[0]}

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789.")


def parse_sell_price_billion(text):
    """Parse a seller asking price given in *billion tomans* only.

    Accepted: «۵», «5», «۴.۵», «4/5», «۵ میلیارد», «۴.۵ میلیارد تومان»,
    «۵ میلیارد و ۵۰۰ میلیون» (the million part is rounded into the amount).
    Rejected: million-only amounts («۵۰۰ میلیون») and any other text.
    """
    s = str(text or "").translate(_PERSIAN_DIGITS).replace(",", "").replace("٬", "").strip().lower()
    if not s or "میلیون" in s and "میلیارد" not in s:
        return None
    s = s.replace("نیم", " 0.5 ")
    match = re.search(r"\d+(?:[./]\d+)?", s)
    if not match:
        return None
    try:
        billions = float(match.group(0).replace("/", "."))
    except ValueError:
        return None
    if billions <= 0 or billions > 100000:
        return None
    amount = int(round(billions * 1_000_000_000))
    extra_million = re.search(r"(\d+)\s*میلیون", s)
    if extra_million:
        amount += int(extra_million.group(1)) * 1_000_000
    return {"budget_min": amount, "budget_max": amount}

def parse_area_range(text):
    """Parse an explicit typed space range (``۱۲۰ تا ۱۵۰ متر``) only.

    Returns ``{"area_min": lo, "area_max": hi}`` clamped to the same ceiling
    as the budget-range selector, or ``None`` when the text carries no
    explicit متر/مترمربع amount. A single amount is read as «at least».
    """
    s = _digits(text or "").replace(",", "").replace("٬", "").strip().lower()
    if "متر" not in s:
        return None
    # Drop the money part so «۸ تا ۱۲ میلیارد تومان، ۱۲۰ تا ۱۵۰ متر» does
    # not leak budget amounts into the space range: keep only the text from
    # the last range separator before «متر» onward.
    if ("میلیارد" in s or "میلیون" in s) and "متر" in s:
        meter_at = s.rindex("متر")
        tail = s[:meter_at]
        sep = max(tail.rfind("،"), tail.rfind(","))
        s = s[sep + 1:] if sep >= 0 else s[meter_at - 40:]
    nums = [int(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums:
        return None
    lo, hi = min(nums), max(nums)
    if len(nums) == 1:
        lo = hi
    lo = max(0, min(BUDGET_AREA_CEILING, lo))
    hi = max(lo, min(BUDGET_AREA_CEILING, hi))
    return {"area_min": lo, "area_max": hi}

def greeting_message():
    return {"id": "flow-welcome", "role": "assistant", "content": WELCOME_ALL, "status": "complete",
            "buttons": list(MAIN_MENU_BUTTONS)}

def intro_queue(now=None):
    now = time.time() if now is None else float(now)
    message = {"id": "flow-welcome", "role": "assistant", "content": WELCOME_ALL, "status": "complete",
               "buttons": list(MAIN_MENU_BUTTONS)}
    return [{"due_at": now, "message": message}]

def prompt_for(step):
    if step == "route":
        return ("", list(MAIN_MENU_BUTTONS))
    if step == "code_lookup":
        return ("کد آگهی موردنظرت رو وارد کن.", ["مشاهده آگهی", "بازگشت"])
    # The former "features" step is removed entirely; any legacy state
    # still pointing at it resumes on the timing prompt.
    if step == "features":
        step = "timing"
    if step in {"area", "owner_area"}:
        return ("دستهٔ مناطق ملک را انتخاب کن. می‌توانی از چند دسته چند منطقه برداری و سپس تأیید کنی.",
                list(REGION_CATEGORIES) + [REGION_NO_LIMIT])
    if step == "results":
        return ("خیلی هم عالی! 🤍\nحالا فایل‌های موجود ملک تبریز رو بررسی می‌کنم تا گزینه‌های مناسب رو بهت نشون بدم.", ["جست‌وجوی فایل‌ها"])
    if step == "complete":
        return ("خیلی ممنون از اطلاعاتت. 🤍\nمشخصاتت ثبت شد تا همکاران ملک تبریز برای بررسی و ادامه کار راهنماییت کنن. 🤝", [])
    return PROMPTS[step]

SALE_SUBMITTED_TEXT = (
    "اطلاعات فایل فروشت ثبت شد. ✅\n"
    "درخواست فروش در صف بررسی کارشناس ملک تبریز قرار گرفت. 🤝"
)

def take_result_batch(results, cursor):
    """Return at most three unseen-in-sequence records and the next stable offset."""
    rows = list(results or [])
    start = max(0, int(cursor or 0))
    batch = rows[start:start + 3]
    return batch, start + len(batch), start + len(batch) >= len(rows)

def crm_flow_answers(state):
    answers = dict(state.get("collected_answers") or {})
    path = state.get("selected_path")
    payload = {**answers, "selected_path": path,
               "conversation_status": state.get("conversation_status"),
               "current_step": state.get("current_step")}
    if path == "buy_sell":
        payload["related_requests"] = {
            "purchase": {"transaction": "buy", "status": "needs_assessment",
                          **{key: answers[key] for key in ("motivation", "property_type", "budget_min", "budget_max", "area_min", "area_max", "area_name", "area_names", "timing") if key in answers}},
            "sale": {"transaction": "sell", "status": "needs_assessment",
                     **{key: answers[key] for key in ("sell_property_type", "sell_property_label", "sell_area", "sell_area_names", "sell_price_min", "sell_price_max", "sell_price_unknown", "sell_price_text", "sell_specs", "sell_timing") if key in answers}},
        }
    return payload


def _sale_spec_tokens(text):
    """Light-weight spec hints extracted from the free-text specs answer."""
    hints = []
    low = _digits(text or "").lower()
    if "متر" in low and "متراژ" not in hints:
        hints.append("متراژ")
    if "خواب" in low:
        hints.append("اتاق خواب")
    if "پارکینگ" in low:
        hints.append("پارکینگ")
    if "انباری" in low:
        hints.append("انباری")
    if "آسانسور" in low or "اسانسور" in low:
        hints.append("آسانسور")
    if "حیاط" in low or "باغ" in low:
        hints.append("حیاط")
    if "بازسازی" in low or "نوساز" in low:
        hints.append("وضعیت بازسازی")
    return hints[:8]


def sale_request_payload(state):
    """Return the sale-file payload for a completed sell / buy_sell flow, or None.

    Only answers collected for the sale part are used. For buy_sell the buyer
    timing already lives under ``timing``; the seller timing stays under
    ``sell_timing`` so the two intents never overwrite each other.
    """
    state = state or {}
    path = state.get("selected_path")
    answers = state.get("collected_answers") or {}
    if path not in {"sell", "buy_sell"}:
        return None
    # The dedicated sell path registers the file as soon as its last sale
    # question (price) is answered; buy_sell registers it when the sale part
    # ends (before the purchase questions begin).
    if path == "sell" and state.get("current_step") not in {"sell_price", "complete"}:
        return None
    if not answers.get("sell_timing"):
        return None
    property_type = answers.get("sell_property_type")
    if not property_type:
        return None
    specs = answers.get("sell_specs") or ""
    payload = {
        "sell_property_type": property_type,
        "sell_property_label": answers.get("sell_property_label") or SELL_PROPERTY_LABELS.get(property_type) or property_type,
        "sell_area": answers.get("sell_area"),
        "sell_area_names": list(answers.get("sell_area_names") or []),
        "sell_specs": specs,
        "sell_specs_list": _sale_spec_tokens(specs),
        "sell_timing": answers.get("sell_timing"),
        "source_path": path,
        "flow_conversation_id": state.get("conversation_id"),
    }
    if answers.get("sell_price_unknown"):
        payload["sell_price_unknown"] = True
        payload["sell_price_text"] = answers.get("sell_price_text") or "هنوز مشخص نیست"
    else:
        if answers.get("sell_price_min") is not None:
            payload["sell_price_min"] = answers["sell_price_min"]
        if answers.get("sell_price_max") is not None:
            payload["sell_price_max"] = answers["sell_price_max"]
    if path == "buy_sell":
        for key in ("budget_min", "budget_max"):
            if key in answers:
                payload["sell_budget" + key[len("budget"):]] = answers[key]
    return payload

def _parse_answer(step, answer):
    text = (answer or "").strip()
    if step == "budget":
        # Typed free-text budget and/or space range (see the ✍️ guides in the
        # budget selector). Explicit money wins; an explicit متر range may
        # ride along or stand alone. Draft values are only fallbacks for a
        # missing part, never silently invented.
        parsed = parse_money(text)
        area_parsed = parse_area_range(text)
        if parsed is None and area_parsed is None:
            return None
        if parsed is not None and parsed.get("unknown"):
            return {"unknown": True}
        if parsed is not None:
            result = {"budget_min": parsed["budget_min"], "budget_max": parsed["budget_max"]}
            if result["budget_min"] == result["budget_max"]:
                # A single buyer amount is a ceiling, not an exact match.
                result["budget_min"] = 0
            result.update(area_parsed or {})
            return result
        return area_parsed
    if step in {"rent_budget", "owner_price"}:
        if step == "rent_budget" and text == "رهن کامل": return {"full_mortgage": True}
        parsed = parse_money(text)
        if parsed is None: return None
        prefix = {"budget": "budget", "rent_budget": "rent_budget", "sell_price": "sell_price", "owner_price": "owner_price"}[step]
        # A single buyer amount is a ceiling, not an exact asking-price match.
        if step == "budget" and not parsed.get("unknown") and parsed["budget_min"] == parsed["budget_max"]:
            parsed = {"budget_min": 0, "budget_max": parsed["budget_max"]}
        return ({"unknown": True} if parsed.get("unknown") else
                {f"{prefix}_min": parsed["budget_min"], f"{prefix}_max": parsed["budget_max"]})
    if step == "sell_type":
        if text not in SELL_TYPE_OPTIONS:
            return None
        return {"sell_property_type": SELL_TYPE_OPTIONS[text],
                "sell_property_label": text}
    if step in {"property_type", "owner_rent"}:
        value = PROPERTY_TYPES.get(text) or PROPERTY_TYPE_ALIASES.get(text)
        if not value:
            return None
        field = {"property_type": "property_type", "owner_rent": "owner_property_type"}[step]
        return {field: value}
    if step == "sell_area":
        # Seller types the property address themselves; the regional
        # category buttons are gone from this step.
        text = re.sub(r"\s+", " ", text)
        if len(text) < 2 or len(text) > 200: return None
        return {"sell_area": text, "sell_area_names": [text]}
    if step in {"area", "owner_area"}:
        if text in {"فرقی نمی‌کنه، خودت پیشنهاد بده", "هر منطقه‌ای"}:
            return {"whole_city": True} if step == "area" else {"sell_area" if step == "sell_area" else "owner_area": text}
        if len(text) < 2 or len(text) > 80: return None
        areas = [part.strip() for part in re.split(r"[,،؛]", text) if part.strip()]
        if step == "owner_area": return {"owner_area": text}
        if len(areas) > 1:
            return {"area_names": list(dict.fromkeys(areas[:10]))}
        return {"area_name": text}
    if step == "sell_price":
        # Seller asking price is entered in billion tomans only (e.g. «۵»,
        # «5 میلیارد», «۴.۵ میلیارد تومان»). Million amounts and free text
        # (including the removed «نمی‌دانم»/«کارشناسی» buttons) are rejected.
        parsed = parse_sell_price_billion(text)
        if parsed is None: return None
        return {"sell_price_min": parsed["budget_min"], "sell_price_max": parsed["budget_max"]}
    if step == "sell_specs":
        if len(text) > 500: return None
        if not text or text in {"نمی‌دانم", "نمیدونم", "نمی دونم"} or len(text) < 3: return None
        return {"sell_specs": text}
    if step in {"rent_specs", "owner_specs"}:
        if len(text) > 500: return None
        return {step: text}
    if step == "sell_timing":
        options = PROMPTS[step][1]
        return {"sell_timing": text} if text in options or text == "فوری" else None
    if step in {"timing", "rent_timing", "owner_timing"}:
        options = PROMPTS[step][1]
        return {"timing": text} if text in options or text == "فوری" else None
    if step == "motivation":
        return {"motivation": text} if text in PROMPTS[step][1] else None
    return None

def _region_selector_result(state, *, invalid=False):
    selected = region_display_names(list(dict.fromkeys(state.get("area_selection") or [])))
    category = state.get("area_category")
    lead = "این منطقه در فهرست انتخابی نیست. " if invalid else ""
    if category in REGION_CATEGORIES:
        regions = REGION_CATEGORIES[category]
        buttons = [("✓ " if name in selected else "") + name for name in regions]
        buttons.extend([REGION_BACK, REGION_NO_LIMIT, REGION_CONFIRM])
        detail = ("\nانتخاب‌شده‌ها: " + "، ".join(selected)) if selected else "\nهنوز منطقه‌ای انتخاب نشده است."
        return {"text": f"{lead}{category} · {len(selected)} منطقه انتخاب شده{detail}", "buttons": buttons, "delay_ms": 1000}
    return {"text": f"{lead}دستهٔ مناطق را انتخاب کن. {len(selected)} منطقه انتخاب شده است.",
            "buttons": list(REGION_CATEGORIES) + [REGION_NO_LIMIT], "delay_ms": 1000}

def _advance_after_area(state, answer, input_id):
    state["last_input_id"] = input_id
    state["last_activity"] = time.time()
    state["revision"] += 1
    steps = PATH_STEPS[state["selected_path"]]
    area_step = state["current_step"]
    idx = steps.index(area_step)
    state["current_step"] = steps[min(idx + 1, len(steps) - 1)]
    field = {"area": "area", "sell_area": "sell_area", "owner_area": "owner_area"}[area_step]
    if field == "area":
        for key in ("area_name", "area_names", "whole_city"):
            state["collected_answers"].pop(key, None)
            state["search_filters"].pop(key, None)
    else:
        state["collected_answers"].pop(field, None)
        state["collected_answers"].pop(field + "_names", None)
        state["search_filters"].pop(field, None)
        state["search_filters"].pop(field + "_names", None)
    state["area_category"] = None
    state["area_anywhere"] = False
    if answer == REGION_NO_LIMIT:
        parsed = ({"whole_city": True} if field == "area" else {field: REGION_NO_LIMIT})
        names = []
    else:
        names = canonical_region_names(list(dict.fromkeys(state.get("area_selection") or [])))
        if field == "area":
            parsed = {"area_names": names}
            if len(names) == 1:
                parsed["area_name"] = names[0]
        else:
            parsed = {field: "، ".join(names), field + "_names": names}
    state["collected_answers"].update(parsed)
    state["search_filters"].update(parsed)
    state["area_selection"] = []
    next_step = state["current_step"]
    text, buttons = prompt_for(next_step)
    if next_step == "complete" and state.get("selected_path") == "sell":
        state["conversation_status"] = "completed"
        return state, {"text": SALE_SUBMITTED_TEXT, "buttons": [],
                       "delay_ms": 1000, "done": True, "sale_registered": True}
    return state, {"text": "مناطق انتخاب‌شده ثبت شد: " + ("، ".join(names) if names else "بدون محدودیت منطقه") + "\n\n" + text,
                   "buttons": buttons + (["بازگشت"] if next_step not in {"route", "complete"} else []), "delay_ms": 1000}

def transition(previous, answer, *, input_id=None, action=None):
    """Pure idempotent state transition. Persistence and external effects stay in caller."""
    state = copy.deepcopy(previous)
    # Legacy conversations saved on the removed features step resume at timing.
    if state.get("current_step") == "features":
        state["current_step"] = "timing"
    if answer == "بازگشت":
        action = "back"
    if input_id and input_id == state.get("last_input_id"):
        return state, {"duplicate": True}
    if action == "back":
        steps = PATH_STEPS.get(state.get("selected_path"), [])
        try: idx = steps.index(state["current_step"])
        except (ValueError, KeyError): idx = len(steps)
        state["current_step"] = steps[max(0, idx - 1)] if steps else "route"
        state["revision"] += 1
        msg, buttons = prompt_for(state["current_step"])
        state["last_input_id"] = input_id
        state["last_activity"] = time.time()
        state["revision"] += 1
        return state, {"text": msg, "buttons": buttons + ["بازگشت"], "delay_ms": 1000}
    if action == "edit" and answer in (state.get("collected_answers") or {}):
        key = answer
        step = {"motivation":"motivation", "property_type":"property_type", "budget":"budget", "area":"area", "features":"timing", "timing":"timing"}.get(key, key)
        state["current_step"] = step
        msg, buttons = prompt_for(step)
        return state, {"text": msg, "buttons": buttons + ["بازگشت"], "delay_ms": 1000}
    if state.get("current_step") == "route":
        if answer == CODE_LOOKUP_LABEL:
            state.update(selected_path=None, current_step="code_lookup")
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] = int(state.get("revision") or 0) + 1
            return state, {"text": "کد آگهی موردنظرت رو وارد کن.",
                           "buttons": ["مشاهده آگهی", "بازگشت"], "delay_ms": 1000}
        route = next((k for k, v in ROUTES.items() if answer == v), None)
        if not route: return state, {"text": INVALID, "buttons": list(MAIN_MENU_BUTTONS), "delay_ms": 1000}
        state.update(selected_path=route, current_step=PATH_STEPS[route][0])
    else:
        step = state["current_step"]
        if step in {"area", "owner_area"}:
            state.setdefault("area_selection", [])
            if answer in REGION_CATEGORIES:
                state["area_category"] = answer
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] += 1
                return state, _region_selector_result(state)
            if answer == REGION_BACK:
                state["area_category"] = None
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] += 1
                return state, _region_selector_result(state)
            if answer == REGION_NO_LIMIT or answer == "فرقی نمی‌کنه، خودت پیشنهاد بده":
                state["area_selection"] = []
                return _advance_after_area(state, REGION_NO_LIMIT, input_id)
            if answer == REGION_CONFIRM:
                if not state["area_selection"]:
                    return state, _region_selector_result(state, invalid=True)
                return _advance_after_area(state, REGION_CONFIRM, input_id)
            region = answer[2:] if answer.startswith("✓ ") else answer
            category = state.get("area_category")
            if category not in REGION_CATEGORIES or region not in REGION_CATEGORIES[category]:
                return state, _region_selector_result(state, invalid=True)
            selected = state["area_selection"]
            if region in selected:
                selected.remove(region)
            else:
                selected.append(region)
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, _region_selector_result(state)
        if step == "code_lookup":
            if answer in {"بازگشت به منوی اصلی"}:
                state["current_step"] = "route"
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] = int(state.get("revision") or 0) + 1
                return state, {"text": "", "buttons": list(MAIN_MENU_BUTTONS), "delay_ms": 1000}
            if answer in {"وارد کردن کد دیگر", "جست‌وجوی کد دیگر"}:
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] = int(state.get("revision") or 0) + 1
                return state, {"text": "کد آگهی موردنظرت رو وارد کن.",
                               "buttons": ["مشاهده آگهی", "بازگشت"], "delay_ms": 1000}
            if answer == "تلاش مجدد" and state.get("code_lookup_last"):
                code = state["code_lookup_last"]
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] = int(state.get("revision") or 0) + 1
                return state, {"code_lookup": True, "code": code,
                               "buttons": ["جست‌وجوی کد دیگر", "بازگشت به منوی اصلی"], "delay_ms": 1000}
            normalized = re.sub(r"\D", "", _digits(answer))
            if not re.fullmatch(r"[0-9]{3,32}", normalized):
                state["last_input_id"] = input_id
                state["last_activity"] = time.time()
                state["revision"] = int(state.get("revision") or 0) + 1
                return state, {"text": "لطفاً کد آگهی رو به‌صورت عدد وارد کن.",
                               "buttons": ["مشاهده آگهی", "بازگشت"], "delay_ms": 1000}
            state["code_lookup_last"] = normalized
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] = int(state.get("revision") or 0) + 1
            return state, {"code_lookup": True, "code": normalized,
                           "buttons": ["جست‌وجوی کد دیگر", "بازگشت به منوی اصلی"], "delay_ms": 1000}

        filter_steps = {
            "تغییر فیلترها": "area",
            "تغییر منطقه": "area",
            "تغییر بودجه و متراژ": "rent_budget" if state.get("selected_path") == "rent" else "budget",
            # Legacy label stays accepted for in-flight conversations whose
            # already-rendered buttons carry the old text; it is no longer
            # rendered by any new message.
            "تغییر بودجه": "rent_budget" if state.get("selected_path") == "rent" else "budget",
        }
        if answer in filter_steps:
            state["results"] = []
            state["results_cursor"] = 0
            state["source_page"] = 1
            state["sent_property_ids"] = []
            state["rec_stage"] = "discovery"
            state["rec_stage_index"] = 0
            state["rec_final_reached"] = False
            state["rec_batches"] = {}
            state["current_step"] = filter_steps[answer]
            if answer in {"تغییر بودجه و متراژ", "تغییر بودجه"}:
                # Post-results budget/space edit: confirming jumps straight
                # back to results with a fresh search (other collected
                # answers, incl. region/timing, stay untouched).
                state["budget_edit_direct"] = True
            msg, buttons = prompt_for(state["current_step"])
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"text": msg, "buttons": buttons + ["بازگشت"], "delay_ms": 1000}
        # The «درخواست راهنمایی مشاور» section was removed from the flow; the
        # legacy label is still accepted for in-flight conversations whose
        # already-rendered buttons carry the old text so they can finish.
        if answer == "درخواست راهنمایی مشاور":
            state["current_step"] = "complete"
            state["conversation_status"] = "completed"
            text, buttons = prompt_for("complete")
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"text": text, "buttons": buttons, "delay_ms": 1000, "done": True}
        if step == "results" and answer == "ادامه ثبت فروش" and state.get("selected_path") == "buy_sell":
            state["current_step"] = "sell_type"
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            text, buttons = prompt_for("sell_type")
            return state, {"text": text, "buttons": buttons + ["بازگشت"], "delay_ms": 1000}
        if step == "results" and (answer in {"جست‌وجوی فایل‌ها", "مشاهده ۳ آگهی بعدی", "مشاهده ۳ فایل بعدی"}
                                  or answer == NEXT_PROPERTY_LABEL
                                  or (answer.startswith("مشاهده") and "پیشنهاد" in answer)):
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"search": True, "delay_ms": 1000, "buttons": [NEXT_PROPERTY_LABEL, "تغییر فیلترها"]}
        if step == "results" and answer == "بررسی فایل‌ها برای بازدید":
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"text": "فایل‌هایی که برای بازدید انتخاب کردی در پنل پایین گفتگو مشخصه. اگه هنوز چیزی انتخاب نکردی، روی «می‌خوام بازدید کنم» هر کارت بزن تا به لیست بازدید اضافه بشه.",
                           "buttons": ["تغییر بودجه و متراژ", "تغییر منطقه"], "delay_ms": 700}
        parsed = (_budget_range_parsed(state) if step == "budget" and answer == BUDGET_RANGE_CONFIRM
                  else _parse_answer(step, answer))
        if parsed is None: return state, {"text": INVALID + "\n" + prompt_for(step)[0], "buttons": prompt_for(step)[1] + ["بازگشت"], "delay_ms": 1000}
        if step == "budget":
            state.pop("budget_range", None)
        if step == "area":
            state["collected_answers"].pop("area_name", None)
            state["collected_answers"].pop("area_names", None)
            state["search_filters"].pop("area_name", None)
            state["search_filters"].pop("area_names", None)
        state["collected_answers"].update(parsed)
        state["search_filters"].update(parsed)
        if step == "sell_price" and state.get("selected_path") == "buy_sell":
            state.update(current_step="motivation", last_input_id=input_id, last_activity=time.time(),
                         revision=state["revision"] + 1)
            text, buttons = prompt_for("motivation")
            return state, {"text": "فایل فروش ثبت شد. حالا مشخصات خریدت رو بگو.\n" + text,
                           "buttons": buttons, "sale_registered": True}
        if step == "sell_price" and state.get("selected_path") == "sell":
            state["current_step"] = "complete"
            state["conversation_status"] = "completed"
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"text": SALE_SUBMITTED_TEXT, "buttons": [],
                           "delay_ms": 1000, "done": True, "sale_registered": True}
        if state.pop("budget_edit_direct", None) and step in {"budget", "rent_specs"}:
            state["current_step"] = "results"
            state["last_input_id"] = input_id
            state["last_activity"] = time.time()
            state["revision"] += 1
            return state, {"search": True, "delay_ms": 1000, "buttons": ["مشاهده ۴ پیشنهاد نزدیک‌تر", "تغییر فیلترها"]}
        steps = PATH_STEPS[state["selected_path"]]
        idx = steps.index(step)
        state["current_step"] = steps[min(idx + 1, len(steps)-1)]
        if state["current_step"] in {"area", "owner_area"}:
            state["area_selection"] = list(state.get("collected_answers", {}).get("area_names") or [])
            state["area_anywhere"] = bool(state.get("collected_answers", {}).get("whole_city"))
            state["area_category"] = None
    state["last_input_id"] = input_id
    state["last_activity"] = time.time()
    state["revision"] += 1
    step = state["current_step"]
    if step == "complete":
        state["conversation_status"] = "completed"
    if step == "complete" and state.get("selected_path") == "buy_sell" and state.get("collected_answers", {}).get("sell_property_type"):
        return state, {"text": SALE_SUBMITTED_TEXT, "buttons": [],
                       "delay_ms": 1000, "done": True, "sale_registered": True}
    text, buttons = prompt_for(step)
    return state, {"text": text, "buttons": buttons + (["بازگشت"] if step not in {"route", "complete"} else []), "delay_ms": 1000,
                   "done": step == "complete"}


# ---------------------------------------------------------------------------
# Conversation input state (Phase: Conversation State Management)
#
# At ``free`` steps the scripted parser genuinely accepts typed answers
# (money amounts, free-text specs, timing). At ``action_only`` steps the only
# meaningful continuation is one of the presented buttons, so the client
# locks the text composer and the server rejects free text with a controlled
# 409 instead of burning a turn on the INVALID re-prompt. This extends the
# existing transition machine; it does not replace it.
TEXT_INPUT_STEPS = frozenset({
    "budget", "rent_budget", "sell_price", "owner_price",
    "rent_specs", "sell_specs", "owner_specs", "sell_area",
    "timing", "rent_timing", "sell_timing", "owner_timing",
    "code_lookup",
})
# Steps whose only meaningful continuation is a presented button
# (route/motivation/type choices, the region selector, pyramid paging).
ACTION_ONLY_STEPS = frozenset({
    "route", "motivation", "property_type", "sell_type", "owner_rent",
    "area", "owner_area", "results", "complete",
})
INPUT_MODE_FREE = "free"
INPUT_MODE_ACTION_ONLY = "action_only"


def input_mode_for_step(step):
    # Unknown/None steps stay free so a future step never locks the composer
    # by accident; only steps whose parser cannot use free text lock.
    return INPUT_MODE_ACTION_ONLY if step in ACTION_ONLY_STEPS else INPUT_MODE_FREE


def _clean_action_label(text):
    cleaned = str(text or "").strip()
    return cleaned[2:].strip() if cleaned.startswith("✓ ") else cleaned


def allowed_action_labels(state):
    """Button labels that may legitimately be sent at the current step."""
    state = state or {}
    step = state.get("current_step") or "route"
    labels = {"بازگشت"}
    if step == "route":
        labels.update(ALL_ROUTE_LABELS)
    elif step in REGION_AREA_STEPS:
        labels.update(REGION_CATEGORIES)
        for regions in REGION_CATEGORIES.values():
            labels.update(regions)
        labels.update({REGION_BACK, REGION_NO_LIMIT, REGION_CONFIRM, REGION_ANYWHERE_TEXT})
    elif step == "results":
        labels.update({
            "جست‌وجوی فایل‌ها", "مشاهده ۳ آگهی بعدی", "مشاهده ۳ فایل بعدی",
            "مشاهده ۴ پیشنهاد نزدیک‌تر", "مشاهده پیشنهاد نهایی", NEXT_PROPERTY_LABEL,
            "تغییر فیلترها", "تغییر منطقه", "تغییر بودجه و متراژ", "تغییر بودجه",
            "بررسی فایل‌ها برای بازدید", "ادامه ثبت فروش",
            # Legacy label for in-flight results whose buttons already show it.
            "درخواست راهنمایی مشاور",
        })
    else:
        _text, buttons = prompt_for(step)
        labels.update(buttons)
    return labels


def text_allowed_for_action(text, state):
    """True when free text may be submitted at the state's current step."""
    if input_mode_for_step((state or {}).get("current_step")) == INPUT_MODE_FREE:
        return True
    cleaned = _clean_action_label(text)
    if cleaned in allowed_action_labels(state):
        return True
    # Pyramid stage buttons are generated dynamically («مشاهده ۲ پیشنهاد دقیق‌تر»).
    return cleaned.startswith("مشاهده") and ("پیشنهاد" in cleaned or cleaned == NEXT_PROPERTY_LABEL)
