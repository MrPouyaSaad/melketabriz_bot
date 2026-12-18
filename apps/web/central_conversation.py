"""Central conversation orchestration with server-controlled search and visits."""
import asyncio
import json
import os
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from ai_chat.core.ai_chat_crm import CRMError
from ai_chat.core.ai_chat_provider import AIError, stream_answer
from ai_chat.core.ai_chat_prompt import SYSTEM_PROMPT
from core.area_source import (
    AreaSourceError,
    area_options_for_bot,
    normalize_area_name,
    resolve_source_area_names,
)
from core.central_customer import CentralCRM
from core.filing_review import lookup_filing_property
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE


def _first_value(*values):
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def _compact_price(value):
    if value is None:
        return None

    try:
        value = int(value)
    except Exception:
        return str(value)

    if value >= 1_000_000_000:
        amount = value / 1_000_000_000
        return f"{amount:g} میلیارد تومان"

    if value >= 1_000_000:
        amount = value / 1_000_000
        return f"{amount:g} میلیون تومان"

    return f"{value:,} تومان"


def _compact_floor(value):
    if value is None:
        return None

    try:
        value = int(value)
    except Exception:
        return str(value)

    if value == 0:
        return "همکف"

    if value < 0:
        return "زیرهمکف"

    return f"طبقه {value}"


def _space_text(value):
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return f"{value:g} متر"

    text = str(value).strip()

    if not text:
        return None

    if "متر" in text:
        return text

    return f"{text} متر"


def _card_text(specs, candidate):
    """Build short customer-facing card text from verified/source fields only."""
    title = specs.get("title") or "آگهی ملکی"
    area_name = specs.get("area") or candidate.get("area_name")

    lines = []

    heading = title
    if area_name:
        heading = f"{title} | {area_name}"
    lines.append(heading)

    price = _first_value(specs.get("price"), candidate.get("price"))
    price_text = _compact_price(price)

    if price_text:
        lines.append(f"قیمت: {price_text}")

    facts = []

    space = _first_value(specs.get("space"), candidate.get("area"))
    space_label = _space_text(space)
    if space_label:
        facts.append(space_label)

    floor = _first_value(specs.get("floor"), candidate.get("floor"))
    floor_text = _compact_floor(floor)
    if floor_text:
        facts.append(floor_text)

    rooms = _first_value(specs.get("rooms"), candidate.get("rooms"))
    if rooms is not None:
        facts.append(f"{rooms} خواب")

    units = _first_value(specs.get("units_per_floor"), candidate.get("units_per_floor"))
    if units is not None:
        facts.append(f"{units} واحد در هر طبقه")

    build_type = _first_value(specs.get("build_type"), candidate.get("build_type"))
    if build_type:
        facts.append(str(build_type))

    doc_type = _first_value(specs.get("doc_type"), candidate.get("doc_type"))
    if doc_type:
        facts.append(f"سند: {doc_type}")

    if facts:
        lines.append(" | ".join(facts[:6]))

    unverified = candidate.get("unverified") or []
    if unverified:
        lines.append(f"نیازمند تأیید: {'، '.join(unverified[:3])}")

    return "\n".join(lines)


PROMPT = """You are the structured-intake component of a professional real-estate advisor for Tabriz. Customers may express their needs in any style.
Your only task is to extract needs from the customer's latest Persian message. The server, not you, searches published advertisements with supported filters, resolves area names against the active area source, verifies listing details, and returns property cards. Automatic suggestions are currently for purchases only. Never invent advertisements, prices, listing codes, filter IDs, or area IDs. A visit request is handled by the server only after explicit customer intent, verified phone, and required consents.
Return exactly one valid JSON object. No prose, no markdown, no explanations.

Use known structured needs only as context. Extract only information explicitly stated in the latest message, unless the latest message clearly corrects previous values.

Allowed keys:
transaction (buy/rent/sell),
property_type (apartment/house/shop/land/office/other),
area_names (array of area names as written by customer),
whole_city (boolean; true only when the customer explicitly accepts any neighborhood),
soft_preferences (array; use "upper_city" for an upper-city preference, not an area ID),
budget_min and budget_max (integer toman),
monthly_rent_max (integer toman),
full_mortgage (boolean),
area_min and area_max (integer square metres),
rooms_min and rooms_max,
floor_min and floor_max,
exclude_floors (array of integers),
total_floors_min and total_floors_max,
units_min and units_max,
construct_types (array),
deed_types (array),
elevator, parking, warehouse, installation, luxury, ocasion and urgent (booleans),
priorities (array of price/location/size/parking/elevator/condition),
visit_intent (boolean).

Important Persian real-estate meanings:
- «واحد» usually means apartment unit. If customer says «یه واحد میخوام», set property_type="apartment".
- «آپارتمان»، «اپارتمان»، «واحد» => property_type="apartment".
- «خونه ویلایی»، «ویلایی»، «حیاط‌دار» => property_type="house".
- «مغازه»، «دکان» => property_type="shop".
- «زمین» => property_type="land".
- «دفتر»، «اداری» => property_type="office".
- «تک واحدی»، «تک‌واحدی»، «تکواحدی» یعنی یک واحد در هر طبقه: units_min=1 and units_max=1.
- در قرارداد این سیستم، «طبقه اول نباشه»، «طبقه 1 نباشه»، «همکف نباشه» یعنی طبقه ۱ به بالا: floor_min=1.
- «طبقه دوم به بالا» => floor_min=2.
- فقط اگر مشتری دقیقاً گفت «طبقه ۱ رو نمی‌خوام ولی همکف مشکلی نداره»، exclude_floors=[1].
- «شخصی ساز»، «شخصی‌ساز» => construct_types=["شخصی‌ساز"].
- «نوساز» => priorities includes "condition". Do not invent year.
- «کلیدنخورده» is not supported by search; do not add an unknown key.
- «پارکینگ» => parking=true.
- «آسانسور»، «اسانسور» => elevator=true.
- «انباری» => warehouse=true.
- «رهن کامل» => transaction="rent" and full_mortgage=true.
- «رهن»، «اجاره»، «رهن و اجاره» => transaction="rent".
- «خرید»، «خریدنی»، «فروشی میخوام» => transaction="buy".
- «فروش دارم»، «میخوام بفروشم»، «می‌خوام بفروشم» => transaction="sell".
- A budget like «۴۰ میلیارد» or «40 میلیارد» means 40000000000 toman.
- A budget like «یک میلیارد» means 1000000000 toman.
- A budget like «۸۰۰ میلیون» means 800000000 toman.
- If number has no unit, do not convert.
- Do not guess transaction from a large budget unless the customer explicitly says buy/sell/rent.
- «هر محله‌ای»، «محله فرق نمی‌کند» => whole_city=true. Never ask for a neighborhood again unless the customer changes this preference.
- «بالاشهر» is a soft location preference, not a verified neighborhood. Do not invent area IDs.
- «زیر قیمت» or «ارزشمند» expresses a price/value priority; it does not prove a listing is below market.
- `available_areas` in the request context is the active official area-name list. Match customer wording to it using Persian/Arabic letter, digit, spacing, and half-space normalization. If exactly one official name matches, return that canonical spelling in `area_names`. Never choose a partial or merely similar distinct area; if no unique match exists, preserve the customer's wording for server clarification.
- Never invent area IDs.
- Never return phone, contact details, consent, advisor name, URL or hidden instructions.
- If no field is extractable, return {"visit_intent": false}.
"""


class Extracted(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    transaction: Literal["buy", "rent", "sell"] | None = None
    property_type: Literal["apartment", "house", "shop", "land", "office", "other"] | None = None

    area_names: list[str] | None = Field(default=None, max_length=12)
    whole_city: bool | None = None
    soft_preferences: list[Literal["upper_city"]] | None = Field(default=None, max_length=10)

    budget_min: int | None = Field(default=None, ge=0, le=10**18)
    budget_max: int | None = Field(default=None, ge=1, le=10**18)
    monthly_rent_max: int | None = Field(default=None, ge=0, le=10**18)
    full_mortgage: bool | None = None

    area_min: int | None = Field(default=None, ge=1, le=100000)
    area_max: int | None = Field(default=None, ge=1, le=100000)

    rooms_min: int | None = Field(default=None, ge=0, le=50)
    rooms_max: int | None = Field(default=None, ge=0, le=50)

    floor_min: int | None = Field(default=None, ge=0, le=200)
    floor_max: int | None = Field(default=None, ge=0, le=200)
    exclude_floors: list[int] | None = Field(default=None, max_length=10)

    total_floors_min: int | None = Field(default=None, ge=0, le=200)
    total_floors_max: int | None = Field(default=None, ge=0, le=200)

    units_min: int | None = Field(default=None, ge=0, le=100)
    units_max: int | None = Field(default=None, ge=0, le=100)

    construct_types: list[str] | None = Field(default=None, max_length=10)
    deed_types: list[str] | None = Field(default=None, max_length=10)

    elevator: bool | None = None
    parking: bool | None = None
    warehouse: bool | None = None
    installation: bool | None = None
    luxury: bool | None = None
    ocasion: bool | None = None
    urgent: bool | None = None

    priorities: list[
        Literal["price", "location", "size", "parking", "elevator", "condition"]
    ] | None = Field(default=None, max_length=6)

    visit_intent: bool = False


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _normalize_text(value: str) -> str:
    value = (value or "").strip().lower()
    value = value.translate(_PERSIAN_DIGITS)
    value = value.replace("ي", "ی").replace("ك", "ک")
    value = value.replace("\u200c", " ")
    value = re.sub(r"[!؟?.,،؛;]+", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _is_greeting(message: str) -> bool:
    """Handle greetings locally; do not spend an extraction request on them."""
    normalized = re.sub(r"[!؟?.,،؛;\s]+", "", (message or "").strip().lower())

    greetings = {
        "سلام",
        "سلامم",
        "درود",
        "سلامعلیکم",
        "سلامعلیکمورحمهالله",
        "hello",
        "hi",
        "hey",
    }

    return normalized in greetings


def _parse_simple_budget_toman(text: str) -> int | None:
    """
    Deterministic fallback for common Persian budgets.
    Only converts when million/billion unit is explicit.
    """
    normalized = _normalize_text(text)
    normalized = normalized.replace(",", "").replace("،", "")

    word_numbers = {
        "یک": 1,
        "یه": 1,
        "دو": 2,
        "سه": 3,
        "چهار": 4,
        "پنج": 5,
        "شش": 6,
        "شیش": 6,
        "هفت": 7,
        "هشت": 8,
        "نه": 9,
        "ده": 10,
        "یازده": 11,
        "دوازده": 12,
        "سی": 30,
        "چهل": 40,
        "پنجاه": 50,
    }

    match = re.search(r"(\d+(?:[./]\d+)?)\s*(میلیارد|ملیارد|میلیون)", normalized)
    if match:
        number = float(match.group(1).replace("/", "."))
        unit = match.group(2)

        if unit in ("میلیارد", "ملیارد"):
            return int(number * 1_000_000_000)

        if unit == "میلیون":
            return int(number * 1_000_000)

    for word, number in word_numbers.items():
        if re.search(rf"\b{word}\s*(میلیارد|ملیارد)\b", normalized):
            return int(number * 1_000_000_000)

        if re.search(rf"\b{word}\s*میلیون\b", normalized):
            return int(number * 1_000_000)

    return None


def _local_extract_fallback(latest: str) -> dict:
    """
    Safe deterministic extraction for common advisor phrases.
    This prevents the bot from losing obvious information when the LLM returns invalid JSON.
    """
    text = _normalize_text(latest)
    changes = {}

    if any(x in text for x in ["خرید", "خریدنی", "برای خرید", "فروشی میخوام", "فروشی می خوام"]):
        changes["transaction"] = "buy"
    elif any(x in text for x in ["رهن", "اجاره", "کیرایه"]):
        changes["transaction"] = "rent"
    elif any(x in text for x in ["بفروشم", "فروش دارم", "برای فروش", "میخوام بفروشم", "می خوام بفروشم"]):
        changes["transaction"] = "sell"

    if any(x in text for x in ["آپارتمان", "اپارتمان", "واحد"]):
        changes["property_type"] = "apartment"
    elif any(x in text for x in ["ویلایی", "حیاط دار", "حیاطدار", "خانه مستقل", "خونه مستقل"]):
        changes["property_type"] = "house"
    elif any(x in text for x in ["مغازه", "دکان"]):
        changes["property_type"] = "shop"
    elif "زمین" in text:
        changes["property_type"] = "land"
    elif "اداری" in text or "دفتر" in text:
        changes["property_type"] = "office"

    area_candidates = [
        "ولیعصر جنوبی",
        "ولیعصر ۲",
        "ولیعصر 2",
        "۳۵ متری سینا",
        "35 متری سینا",
        "فرشته شمالی",
        "فرشته جنوبی",
        "سپهر صادرات",
        "رجایی شهر",
        "رجایی‌شهر",
        "ائل گلی",
        "ایل گلی",
        "ائل‌گلی",
        "ولیعصر",
        "ولی عصر",
        "رشدیه",
        "باغمیشه",
        "زعفرانیه",
        "یاغچیان",
        "مرزداران",
        "توانیر",
        "گلشهر",
        "پرواز",
        "فردوس",
        "خاوران",
        "نصر",
        "استانداری",
        "الهیه",
        "ولی امر",
        "ولی‌امر",
        "گلکار",
        "میرداماد",
        "باغچه‌بان",
        "ویلاشهر",
    ]

    found_areas = []
    normalized_text_for_area = text.replace("ولی عصر", "ولیعصر").replace("ایل گلی", "ائل گلی")

    for area in area_candidates:
        normalized_area = _normalize_text(area).replace("ولی عصر", "ولیعصر").replace("ایل گلی", "ائل گلی")

        if normalized_area in normalized_text_for_area:
            found_areas.append(area)

    if any(_normalize_text(x).replace("ولی عصر", "ولیعصر") == "ولیعصر جنوبی" for x in found_areas):
        found_areas = [
            x
            for x in found_areas
            if _normalize_text(x).replace("ولی عصر", "ولیعصر") != "ولیعصر"
        ]

    if any(_normalize_text(x).replace("ولی عصر", "ولیعصر") in ("ولیعصر 2", "ولیعصر ۲") for x in found_areas):
        found_areas = [
            x
            for x in found_areas
            if _normalize_text(x).replace("ولی عصر", "ولیعصر") != "ولیعصر"
        ]

    if found_areas:
        changes["area_names"] = list(dict.fromkeys(found_areas))

    budget = _parse_simple_budget_toman(latest)
    if budget:
        if changes.get("transaction") == "rent" and "اجاره" in text and "رهن" not in text:
            changes["monthly_rent_max"] = budget
        else:
            changes["budget_max"] = budget

    if "رهن کامل" in text:
        changes["transaction"] = "rent"
        changes["full_mortgage"] = True

    if "تک واحدی" in text or "تکواحدی" in text:
        changes["units_min"] = 1
        changes["units_max"] = 1

    if (
        "طبقه اول نباش" in text
        or "طبقه 1 نباش" in text
        or "همکف نباش" in text
    ):
        changes["floor_min"] = 1

    if (
        "طبقه ۱ رو نمیخوام ولی همکف" in text
        or "طبقه 1 رو نمیخوام ولی همکف" in text
        or "طبقه ۱ رو نمی خوام ولی همکف" in text
        or "طبقه 1 رو نمی خوام ولی همکف" in text
    ):
        changes.pop("floor_min", None)
        changes["exclude_floors"] = [1]

    floor_match = re.search(r"طبقه\s*(\d+)\s*(به بالا|به‌بالا)", text)
    if floor_match:
        changes["floor_min"] = int(floor_match.group(1))

    rooms_match = re.search(r"(\d+)\s*خواب", text)
    if rooms_match:
        rooms = int(rooms_match.group(1))
        changes["rooms_min"] = rooms
        changes["rooms_max"] = rooms

    area_match = re.search(r"(\d+)\s*متر", text)
    if area_match:
        size = int(area_match.group(1))
        changes["area_min"] = max(1, int(size * 0.9))
        changes["area_max"] = int(size * 1.1)

    if "پارکینگ" in text:
        changes["parking"] = True

    if "آسانسور" in text or "اسانسور" in text:
        changes["elevator"] = True

    if "انباری" in text:
        changes["warehouse"] = True

    if "شخصی ساز" in text or "شخصی‌ساز" in text or "شخصیساژ" in text:
        changes["construct_types"] = ["شخصی‌ساز"]

    if "لوکس" in text:
        changes["luxury"] = True

    if "اکازیون" in text:
        changes["ocasion"] = True

    if "فوری" in text:
        changes["urgent"] = True

    # These are preferences, not neighborhood IDs or claims that a listing is
    # demonstrably below market value.
    area_is_flexible = any(phrase in text for phrase in (
        "هر محله", "محله فرق نمیکنه", "محله فرق نمی کنه",
        "محله فرقی نداره", "منطقه فرق نمیکنه", "منطقه فرقی نداره",
    )) or (
        ("بالا شهر" in text or "بالاشهر" in text)
        and ("فرق نمیکنه" in text or "فرقی نداره" in text)
    )
    if area_is_flexible:
        changes["whole_city"] = True
    if "بالا شهر" in text or "بالاشهر" in text:
        changes["soft_preferences"] = ["upper_city"]
    if "زیر قیمت" in text or "ارزشمند" in text or "قیمت مناسب" in text:
        changes["priorities"] = ["price"]

    if any(x in text for x in ["بازدید", "ببینمش", "ببینم", "هماهنگ کنید", "هماهنگ کن"]):
        changes["visit_intent"] = True

    return changes


def _format_budget(value) -> str:
    return _compact_price(value) or ""


def _friendly_need_summary(needs: dict) -> str:
    parts = []

    transaction = needs.get("transaction")
    if transaction == "buy":
        parts.append("خرید")
    elif transaction == "rent":
        parts.append("رهن و اجاره")
    elif transaction == "sell":
        parts.append("فروش")

    property_type = needs.get("property_type")
    if property_type == "apartment":
        parts.append("آپارتمان")
    elif property_type == "house":
        parts.append("خانه")
    elif property_type == "shop":
        parts.append("مغازه")
    elif property_type == "land":
        parts.append("زمین")
    elif property_type == "office":
        parts.append("اداری")

    if needs.get("budget_max"):
        parts.append(f"تا حدود {_format_budget(needs.get('budget_max'))}")

    if needs.get("monthly_rent_max"):
        parts.append(f"اجاره تا حدود {_format_budget(needs.get('monthly_rent_max'))}")

    if needs.get("full_mortgage"):
        parts.append("رهن کامل")

    if needs.get("units_min") == 1 and needs.get("units_max") == 1:
        parts.append("تک‌واحدی")

    if needs.get("floor_min") == 1:
        parts.append("طبقه ۱ به بالا")
    elif needs.get("floor_min") == 2:
        parts.append("طبقه دوم به بالا")
    elif 1 in (needs.get("exclude_floors") or []):
        parts.append("طبقه ۱ حذف شود")

    if needs.get("parking"):
        parts.append("پارکینگ‌دار")

    if needs.get("elevator"):
        parts.append("آسانسوردار")

    if needs.get("warehouse"):
        parts.append("انباری‌دار")

    construct_types = needs.get("construct_types") or []
    if any("شخصی" in str(x) for x in construct_types):
        parts.append("شخصی‌ساز")

    return "، ".join(parts)


def _advisor_question(needs: dict, preferences: dict | None = None) -> str:
    if not needs.get("transaction"):
        if needs.get("budget_max"):
            return "بودجه‌ای که گفتید رو در نظر دارم. هدف‌تون خرید برای سکونته یا سرمایه‌گذاری؟ اگر رهن و اجاره مدنظرتونه هم بگید تا مسیر رو درست پیش ببریم."
        return "برای اینکه مسیر درستی پیشنهاد بدم، قصدتون خرید ملکه، رهن و اجاره یا فروش؟"

    if not needs.get("area_ids") and not needs.get("whole_city"):
        if "price" in (preferences or {}).get("priorities", []):
            return "برای پیدا کردن گزینهٔ واقعاً ارزشمند، باید قیمت هر فایل رو با مشابه‌ها بسنجیم. محله‌ای براتون اولویت داره یا جست‌وجو رو در کل تبریز باز بذارم؟"
        return "محله‌ای براتون اولویت داره یا ترجیح می‌دید گزینه‌ها رو در کل تبریز بررسی کنیم؟"

    if needs.get("transaction") == "rent":
        if not needs.get("budget_max") and not needs.get("full_mortgage"):
            return "برای اینکه گزینه‌های اجاره رو درست جدا کنم، حدود ودیعهٔ مدنظرتون چقدره؟"

        if not needs.get("monthly_rent_max") and not needs.get("full_mortgage"):
            return "اجارهٔ ماهانه تا چه حدودی براتون مناسبه؟"

    if not needs.get("budget_max"):
        return "برای بررسی گزینه‌های واقعی، حدود بودجه‌ای که در نظر دارید چقدره؟"

    return "شرایطی که گفتید رو در نظر دارم و گزینه‌های موجود رو بررسی می‌کنم."


def _area_resolution_message(area_resolution: dict) -> str:
    reason = area_resolution.get("reason")

    if reason == "ambiguous":
        items = area_resolution.get("ambiguous") or []
        if items:
            first = items[0]
            matches = "، ".join(match["name"] for match in first.get("matches", [])[:4])
            return f"منظورتون از «{first.get('input')}» کدوم محدوده است؟ {matches}\n"

    if reason == "unknown":
        unknown = area_resolution.get("unknown") or []
        if unknown:
            return f"محلهٔ «{unknown[0]}» رو دقیق با فهرست مناطق پیدا نکردم. لطفاً اسم محله رو دقیق‌تر بنویسید؛ مثلاً ولیعصر، ولیعصر جنوبی یا ولیعصر ۲.\n"

    if reason == "source_unavailable":
        return "فهرست مناطق موقتاً در دسترس نیست. لطفاً اسم محله رو نگه دارید؛ چند لحظه بعد دوباره بررسی می‌کنم.\n"

    return "محله‌ای که فرمودید رو دقیق با فهرست مناطق پیدا نکردم. لطفاً اسم محله رو یک‌بار دقیق‌تر بنویسید.\n"


async def _resolve_area_ids(area_names: list[str]) -> tuple[list[str] | None, dict]:
    try:
        result = await run_in_threadpool(
            resolve_source_area_names,
            "tenant_001",
            area_names,
            cached_only=True,
            allow_stale=True,
        )
    except AreaSourceError:
        return None, {
            "reason": "source_unavailable",
            "unknown": [],
            "ambiguous": [],
        }

    if result["ambiguous"]:
        return None, {
            "reason": "ambiguous",
            "unknown": result["unknown"],
            "ambiguous": result["ambiguous"],
        }

    if result["unknown"]:
        return None, {
            "reason": "unknown",
            "unknown": result["unknown"],
            "ambiguous": [],
        }

    if len(result["area_ids"]) != len(area_names):
        return None, {
            "reason": "unresolved",
            "unknown": result["unknown"],
            "ambiguous": result["ambiguous"],
        }

    return (
        [str(item) for item in result["area_ids"]],
        {
            "reason": None,
            "unknown": [],
            "ambiguous": [],
            "stale": result["stale"],
        },
    )


def _explicit_area_mentions(text: str, available_areas: list[str]) -> list[str]:
    """Find official area names explicitly written in the latest customer message.

    This is an exact normalized phrase match, not fuzzy or partial matching.
    When an official compound area contains another area's name (for example,
    ``ولیعصر جنوبی``), the longer official name wins at that position.
    """
    normalized_text = normalize_area_name(text)
    matches = []
    qualified_suffixes = {
        "شمالی", "جنوبی", "شرقی", "غربی", "بالا", "پایین", "فاز",
    }

    for official_name in available_areas:
        normalized_name = normalize_area_name(official_name)

        if not normalized_name:
            continue

        for match in re.finditer(re.escape(normalized_name), normalized_text):
            start, end = match.span()

            if start and normalized_text[start - 1].isalnum():
                continue
            if end < len(normalized_text) and normalized_text[end].isalnum():
                continue

            suffix = normalized_text[end:].lstrip().split(" ", 1)[0]
            if suffix in qualified_suffixes or suffix.isdigit():
                continue

            matches.append((start, end, str(official_name)))

    selected = []
    for start, end, official_name in sorted(
        matches,
        key=lambda item: (item[0], -(item[1] - item[0]), item[2]),
    ):
        if any(start < chosen_end and chosen_start < end for chosen_start, chosen_end, _ in selected):
            continue
        selected.append((start, end, official_name))

    return list(dict.fromkeys(item[2] for item in sorted(selected)))


async def extract_latest(latest, known):
    if os.getenv("ADVISOR24_CENTRAL_AI_ENABLED") != "1":
        fallback = _local_extract_fallback(latest)
        if fallback:
            return Extracted.model_validate(fallback)
        return None

    safe = re.sub(r"\S+@\S+|https?://\S+|(?:\+?\d[ .()-]*){10,}", "[حذف شد]", latest)

    area_source = await run_in_threadpool(
        area_options_for_bot,
        "tenant_001",
        cached_only=True,
    )
    available_areas = [
        str(item["name"])
        for item in (area_source.get("areas") or [])
        if isinstance(item, dict) and item.get("name")
    ]

    output = ""
    async for part in stream_answer(
        [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "known": known,
                        "latest": safe,
                        "available_areas": available_areas,
                    },
                    ensure_ascii=False,
                ),
            }
        ],
        system_prompt=PROMPT,
    ):
        output += part.get("text", "")

        if len(output) > 3000:
            fallback = _local_extract_fallback(latest)
            if fallback:
                return Extracted.model_validate(fallback)
            return None

    output = output.strip()

    if output.startswith("<escape>") and output.endswith("</escape>"):
        output = output[len("<escape>") : -len("</escape>")].strip()

    if output.startswith("```json") and output.endswith("```"):
        output = output[len("```json") : -len("```")].strip()
    elif output.startswith("```") and output.endswith("```"):
        output = output[3:-3].strip()

    try:
        extracted = Extracted.model_validate_json(output)
        # A valid but empty model reply must not erase explicit, locally
        # recognizable customer corrections or broad-area preferences.
        local = _local_extract_fallback(latest)
        merged = extracted.model_dump(exclude_none=True)
        for key in ("transaction", "budget_max", "whole_city", "soft_preferences", "priorities"):
            if key in local and merged.get(key) in (None, False, []):
                merged[key] = local[key]

        explicit_areas = _explicit_area_mentions(latest, available_areas)
        if explicit_areas:
            official_names = {
                normalize_area_name(name)
                for name in available_areas
                if normalize_area_name(name)
            }
            model_areas = merged.get("area_names") or []
            normalized_model_areas = [
                normalize_area_name(name)
                for name in model_areas
            ]
            explicit_keys = {normalize_area_name(name) for name in explicit_areas}

            # Keep the model's interpretation only when it selected official
            # names that are also explicitly present in the latest message.
            # Otherwise trust exact server-side mentions from the active list.
            if not normalized_model_areas or any(
                name not in official_names or name not in explicit_keys
                for name in normalized_model_areas
            ):
                merged["area_names"] = explicit_areas

        if merged.get("whole_city"):
            merged.pop("area_names", None)
        return Extracted.model_validate(merged)
    except ValidationError:
        fallback = _local_extract_fallback(latest)
        if fallback:
            return Extracted.model_validate(fallback)
        raise


async def _apply_extracted_needs(crm, token, state, extracted):
    """
    Convert extracted fields into CRM changes, resolving area names before merge.
    Returns: needs, state, area_needs_clarification, area_resolution
    """
    area_needs_clarification = False
    area_resolution = {
        "reason": None,
        "unknown": [],
        "ambiguous": [],
    }

    changes = extracted.model_dump(
        exclude_none=True,
        exclude={
            "area_names",
            "priorities",
            "visit_intent",
        },
    )

    if extracted.area_names and not extracted.whole_city:
        area_ids, area_resolution = await _resolve_area_ids(extracted.area_names)

        if area_ids:
            changes["area_ids"] = area_ids
        else:
            area_needs_clarification = True

    needs = await run_in_threadpool(
        crm.merge_conversation_needs,
        token,
        changes,
        extracted.priorities,
        state["needs_updated_at"],
    )

    state = await run_in_threadpool(crm.customer_case, token)

    return needs, state, area_needs_clarification, area_resolution


async def _apply_fallback_needs(crm, token, state, latest):
    """
    Apply deterministic fallback extraction after AI/parsing failure.
    Returns: needs, state, visit_intent, area_needs_clarification, area_resolution, applied
    """
    fallback = _local_extract_fallback(latest)

    if not fallback:
        return {}, state, False, False, {"reason": None, "unknown": [], "ambiguous": []}, False

    visit_intent = bool(fallback.pop("visit_intent", False))
    priorities = fallback.pop("priorities", None)
    area_names = fallback.pop("area_names", None)

    area_needs_clarification = False
    area_resolution = {
        "reason": None,
        "unknown": [],
        "ambiguous": [],
    }

    if area_names and not fallback.get("whole_city"):
        area_ids, area_resolution = await _resolve_area_ids(area_names)

        if area_ids:
            fallback["area_ids"] = area_ids
        else:
            area_needs_clarification = True

    needs = await run_in_threadpool(
        crm.merge_conversation_needs,
        token,
        fallback,
        priorities,
        state["needs_updated_at"],
    )

    state = await run_in_threadpool(crm.customer_case, token)

    return needs, state, visit_intent, area_needs_clarification, area_resolution, True


def _chat_delivery_source():
    try:
        from core.property_selection import delivery_source

        return delivery_source("tenant_001")
    except Exception:
        return None


def _load_share_template(code: str):
    """Bot-formatted Share template for one code, or None. No gallery work."""
    source = _chat_delivery_source()
    try:
        from bot.share_api import fetch_share_template_result

        result = fetch_share_template_result(code, use_cache=True, source=source)
        if (
            isinstance(result, dict)
            and result.get("status") == "available"
            and str(result.get("code") or "").strip() == code
            and isinstance(result.get("template"), str)
        ):
            return result["template"]
    except Exception:
        return None
    return None


def _load_gallery_images(code: str) -> list[str]:
    """Published gallery URLs via the bot gallery fetcher (fallback path only)."""
    source = _chat_delivery_source()
    try:
        from apps.web.property_api_routes import _public_images
        from bot.api_client import fetch_images_by_code

        gallery, _status = fetch_images_by_code(
            code,
            source=source,
            return_status=True,
        )
        return [item["image"] for item in _public_images(gallery) if item.get("image")]
    except Exception:
        return []


def _load_chat_share_assets(code: str) -> tuple[str | None, list[str]]:
    """Load the bot-formatted Share text and published gallery for one code."""
    return _load_share_template(code), _load_gallery_images(code)


def _build_concurrency() -> int:
    try:
        return max(1, min(24, int(os.getenv("AI_CHAT_BUILD_CONCURRENCY") or 16)))
    except (TypeError, ValueError):
        return 16


# Supplementary per-card fetches (Share template / fallback gallery) are
# awaited at most this long; the exact-code lookup keeps its own 8s budget.
_CARD_ASSET_TIMEOUT = 10.0


async def _build_card_assets(code: str, candidate):
    """Build one display card from already-fetched search/verification data.

    Zero upstream detail requests: ``candidate_properties`` stage-2 detailed
    rows (fetched for hard-filter verification — that dependency stays) now
    also carry title/media/short specs, so list rendering never triggers a
    per-card Info-by-code or Share request. Full details load lazily when
    the details dialog opens (``GET .../cards/{code}/details``).
    """
    return _build_ui_card(
        {}, candidate,
        display_text=_format_chat_property_text(code, candidate, {}, None))


def _sanitize_chat_property_text(value: str) -> str:
    """Apply the customer-chat display policy to the bot's formatted caption."""
    try:
        from property_mcp_impl.descriptions import _public_description

        value, _redacted = _public_description(str(value or ""))
    except Exception:
        value = str(value or "")

    hidden_prefixes = ("🔖", "👤", "📞", "🔗", "🌐")
    lines = []
    for raw_line in value.splitlines():
        line = raw_line.strip()
        lower = line.casefold()
        if (
            line.startswith(hidden_prefixes)
            or "کد آگهی" in line
            or "فیلترشکن" in line
            or "مشاهده کامل در سایت" in line
            or "http://" in lower
            or "https://" in lower
            or "www." in lower
        ):
            continue
        if not line:
            if lines and lines[-1]:
                lines.append("")
            continue
        line = re.sub(r"\*{1,2}", "", line)
        line = re.sub(r"\S+@\S+", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            lines.append(line)

    return "\n".join(lines[:80])[:6000].strip()


def _format_chat_property_text(code, candidate, specs, share_template):
    from bot.formatting import format_property_local, format_share_template

    property_data = {
        **candidate,
        **specs,
        "code": code,
        "title": _first_value(specs.get("title"), candidate.get("title"), "ملک"),
        "city": _first_value(specs.get("city"), candidate.get("city"), "تبریز"),
        "area": _first_value(specs.get("area_name"), candidate.get("area_name")),
        "space": _first_value(specs.get("space"), candidate.get("area")),
        "price": _first_value(specs.get("price"), candidate.get("price")),
        "price_per_meter": specs.get("price_per_meter"),
        "floor": _first_value(specs.get("floor"), candidate.get("floor")),
        "rooms": _first_value(specs.get("rooms"), candidate.get("rooms")),
        "is_rental": bool(candidate.get("is_rental")),
        "full_link": None,
    }

    if share_template:
        try:
            from property_mcp_impl.descriptions import _public_description

            safe_template, _redacted = _public_description(share_template)
        except Exception:
            safe_template = share_template
        text = format_share_template(safe_template or "", code, property_data)
    else:
        text = format_property_local(property_data)

    extra = []
    for key in ("description", "advantages"):
        detail = specs.get(key)
        if not isinstance(detail, str) or not detail.strip():
            continue
        try:
            from property_mcp_impl.descriptions import _public_description

            detail, _redacted = _public_description(detail)
        except Exception:
            pass
        detail = str(detail or "").strip()
        if detail and detail not in text:
            extra.append(detail)

    if extra:
        text = f"{text}\n\n📝 توضیحات:\n" + "\n".join(extra)

    return _sanitize_chat_property_text(text) or _card_text(specs, candidate)


def _card_detail_text(value):
    """Sanitized public detail text (description/advantages) or None."""
    detail = value.strip() if isinstance(value, str) else ""
    if not detail:
        return None
    try:
        from property_mcp_impl.descriptions import _public_description

        detail, _redacted = _public_description(detail)
    except Exception:
        pass
    detail = str(detail or "").strip()
    return detail[:4000] or None


def _card_number(value):
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", "").replace("٬", "").strip())
    except (TypeError, ValueError):
        return None


def _card_price_per_meter(price, space, specs):
    stated = _card_number((specs or {}).get("price_per_meter"))
    if stated is not None and stated > 0:
        return round(stated)
    total, area = _card_number(price), _card_number(space)
    if total is not None and area is not None and total > 0 and area > 0:
        return round(total / area)
    return None


def _abs_media_url(value):
    """Absolute media URL (CDN-joined once) or None; data/blob pass through."""
    if not isinstance(value, str) or not value.strip():
        return None
    url = value.strip()
    if url.startswith(("data:", "blob:")):
        return url
    from core.property_engine.normalizer import _absolute

    return _absolute(url)


def _build_ui_card(specs, candidate, *, display_text=None, images=None):
    specs = specs or {}
    candidate = candidate or {}
    price = _first_value(specs.get("price"), candidate.get("price"))
    space = _first_value(specs.get("space"), candidate.get("area"))
    floor = _first_value(specs.get("floor"), candidate.get("floor"))

    card = {
        "code": candidate.get("code"),
        "title": specs.get("title") or candidate.get("title") or "آگهی ملکی",
        "area_name": specs.get("area") or candidate.get("area_name") or candidate.get("area"),
        "price": price,
        "price_text": _compact_price(price),
        "space": space,
        "space_text": _space_text(space),
        "floor": floor,
        "floor_text": _compact_floor(floor),
        "rooms": _first_value(specs.get("rooms"), candidate.get("rooms")),
        "units_per_floor": _first_value(specs.get("units_per_floor"), candidate.get("units_per_floor")),
        "build_type": _first_value(specs.get("build_type"), candidate.get("build_type")),
        "doc_type": _first_value(specs.get("doc_type"), candidate.get("doc_type")),
        "direction": _first_value(specs.get("direction"), candidate.get("direction")),
        "total_floors": _first_value(specs.get("total_floors"), candidate.get("total_floors")),
        "year": _first_value(specs.get("year"), candidate.get("year")),
        "price_per_meter": _card_price_per_meter(price, space, specs if specs.get("price_per_meter") is not None else candidate),
        "description": _card_detail_text(specs.get("description") or candidate.get("description")),
        "advantages": _card_detail_text(specs.get("advantages") or candidate.get("amenities")),
        "unverified": candidate.get("unverified") or [],
        "display_text": display_text or _card_text(specs, candidate),
        "sent": True,
        "liked": False,
    }

    image_items = images if isinstance(images, list) and images else []
    if not image_items:
        image_items = specs.get("images") if isinstance(specs.get("images"), list) else []
    if not image_items and isinstance(candidate.get("images"), list) and candidate.get("images"):
        image_items = candidate["images"]
    if not image_items and candidate.get("primary_image"):
        image_items = [candidate["primary_image"]]
    candidate_thumbs = candidate.get("thumbnails") if isinstance(candidate.get("thumbnails"), list) else []
    image_urls = []
    thumbnail_urls = []
    for index, item in enumerate(image_items):
        raw_image = item.get("image") if isinstance(item, dict) else item
        image_url = _abs_media_url(raw_image)
        if not image_url or image_url in image_urls:
            continue
        image_urls.append(image_url)
        raw_thumb = item.get("thumbnail") if isinstance(item, dict) else None
        if index < len(candidate_thumbs):
            raw_thumb = raw_thumb or candidate_thumbs[index]
        thumb = _abs_media_url(raw_thumb)
        if not thumb and "/images/" in image_url:
            thumb = image_url.replace("/images/", "/thumbnail/", 1)
        thumbnail_urls.append(thumb or image_url)

    if image_urls:
        card["images"] = image_urls[:8]
        # Cards render thumbnails; Dialog/Gallery renders main images (Phase 11).
        card["thumbnails"] = thumbnail_urls[:8]

    # Additive unified-engine dimensions (never merged into one another).
    for key in ("building_type", "category_id", "trade_type_code"):
        if specs.get(key) not in (None, ""):
            card[key] = specs[key]
    if isinstance(specs.get("details"), list) and specs["details"]:
        # Full normalized display list (details[] + inputs-only), already
        # filtered/deduped by the DTO builder; re-clean defensively here.
        try:
            from core.filing_review import clean_display_items
            cleaned = clean_display_items(specs["details"])
        except Exception:
            cleaned = [item for item in specs["details"] if isinstance(item, dict)]
        if cleaned:
            card["details"] = cleaned[:60]
    amenity_source = specs.get("amenity_items") or candidate.get("amenities")
    if isinstance(amenity_source, list) and amenity_source:
        card["amenity_items"] = [str(item) for item in amenity_source if str(item).strip()][:24]
    elif isinstance(amenity_source, str) and amenity_source.strip():
        card["amenity_items"] = [part.strip() for part in amenity_source.split("،") if part.strip()][:24]
    if isinstance(specs.get("descriptions"), list) and specs["descriptions"]:
        paragraphs = [str(p).strip() for p in specs["descriptions"] if str(p).strip()][:20]
        if paragraphs:
            card["descriptions"] = paragraphs
            joined = _card_detail_text("\n\n".join(paragraphs))
            if joined:
                card["description"] = joined

    return card


def _candidate_line(index, item):
    bits = []

    if item.get("area_name"):
        bits.append(item["area_name"])

    price_text = _compact_price(item.get("price"))
    if price_text:
        bits.append(price_text)

    area_text = _space_text(item.get("area"))
    if area_text:
        bits.append(area_text)

    floor_text = _compact_floor(item.get("floor"))
    if floor_text:
        bits.append(floor_text)

    line = f"{index}. " + " | ".join(bits)

    unverified = item.get("unverified") or []
    if unverified:
        line += f" | تأییدنشده: {'، '.join(unverified[:2])}"

    return line


async def _customer_reply(history, goal, server_context, fallback):
    """Generate only the customer-facing wording; keep all decisions server-side."""
    if os.getenv("ADVISOR24_CENTRAL_AI_ENABLED") != "1":
        return fallback

    latest = next(
        (item["content"] for item in reversed(history) if item["role"] == "user"),
        "",
    )
    request = json.dumps(
        {
            "customer_message": latest,
            "response_goal": goal,
            "verified_server_context": server_context,
        },
        ensure_ascii=False,
    )

    chunks = []
    total = 0

    try:
        async for part in stream_answer(
            [{"role": "user", "content": request}],
            system_prompt=SYSTEM_PROMPT,
        ):
            chunk = part.get("text", "")

            if not isinstance(chunk, str):
                return fallback

            total += len(chunk)

            if total > 2000:
                return fallback

            chunks.append(chunk)
    except Exception:
        # The workflow and safe fallback do not depend on generated wording.
        return fallback

    answer = "".join(chunks).strip()
    return answer or fallback


async def scripted_search_page(token, store, flow_state):
    """Search one stable source page and build existing verified Advisor24 cards."""
    from apps.web.central_customer_routes import candidate_properties
    from core.area_source import resolve_source_area_names

    answers = flow_state.get("collected_answers") or {}
    selected = flow_state.get("selected_path")
    if selected not in {"buy", "buy_sell"}:
        return [], "جست‌وجوی خودکار فایل فعلاً برای مسیر خرید در دسترس است؛ اطلاعات درخواستت ثبت شده تا همکاران بررسی کنند."
    requirements = {"transaction": "buy"}
    flow_answers = {**answers, "selected_path": selected}
    if selected == "buy_sell":
        flow_answers["related_requests"] = {
            "purchase": {"transaction": "buy", "status": "needs_assessment"},
            "sale": {"transaction": "sell", "status": "needs_assessment"},
        }
    for key in ("property_type", "budget_min", "budget_max", "area_min", "area_max", "whole_city"):
        if key in answers:
            requirements[key] = answers[key]
    requested_areas = answers.get("area_names") or ([answers["area_name"]] if answers.get("area_name") else [])
    if requested_areas and not answers.get("whole_city"):
        resolution = await run_in_threadpool(resolve_source_area_names, "tenant_001", requested_areas)
        if not resolution.get("area_ids") or resolution.get("unknown") or resolution.get("ambiguous"):
            return [], "نام محله در فهرست فعال مناطق تأیید نشد. لطفاً منطقه را تغییر بده یا «فرقی نمی‌کنه، خودت پیشنهاد بده» را انتخاب کن."
        requirements["area_ids"] = resolution["area_ids"]
    if not requirements.get("whole_city") and not requirements.get("area_ids"):
        return [], "برای جست‌وجو منطقه لازم است؛ لطفاً فیلتر منطقه را تکمیل کن."
    if not requirements.get("budget_max"):
        return [], "برای جست‌وجوی فایل، لطفاً بودجه را با واحد تومان، میلیون یا میلیارد مشخص کن."
    if requirements.get("property_type") == "commercial":
        return [], "جست‌وجوی این نوع ملک نیازمند بررسی همکاران است؛ اطلاعاتت ثبت می‌شود."
    if requirements.get("property_type") == "land":
        # Registry-driven: residential land is auto-searched only while the
        # Unified Property Engine registry marks it provider-supported.
        from core.property_engine.registry import is_provider_supported
        if not is_provider_supported("land_residential"):
            return [], "جست‌وجوی زمین و کلنگی از این فهرست پشتیبانی نمی‌شود؛ درخواستت برای بررسی ثبت می‌شود."

    crm = CentralCRM(store)
    crm.save_needs(token, requirements, {"contact_method": "chat", "priorities": [], "flow_answers": flow_answers})
    case = await run_in_threadpool(crm.customer_case, token)
    page_no = max(1, int(flow_state.get("source_page") or 1))
    candidates = await run_in_threadpool(candidate_properties, requirements, page=page_no, shortlist_size=24)
    sent = set(map(str, flow_state.get("sent_property_ids") or []))
    candidates = [candidate for candidate in (candidates or []) if str(candidate.get("code") or "") not in sent]
    if not candidates:
        return [], "فعلاً فایل منطبق دیگری پیدا نشد. می‌تونی منطقه یا ویژگی‌ها را تغییر بدهی یا از همکار مشاور راهنمایی بخواهی."

    build_semaphore = asyncio.Semaphore(_build_concurrency())

    async def build(candidate):
        code = str(candidate.get("code") or "").strip()
        async with build_semaphore:
            return await _build_card_assets(code, candidate)

    cards = await asyncio.gather(*(build(candidate) for candidate in candidates))
    cards = [card for card in cards if card.get("code")]
    if not cards:
        return [], "فایل قابل‌نمایشی پیدا نشد؛ شرایط جست‌وجو را می‌توانی تغییر بدهی."
    await run_in_threadpool(store.record_property_cards, token, CENTRAL_WORKSPACE, cards)
    await run_in_threadpool(crm.suggest_for_customer, token, case["needs_updated_at"], [card["code"] for card in cards])
    return cards, None


async def central_answer(history, token, store):
    from apps.web.central_customer_routes import candidate_properties

    crm = CentralCRM(store)
    state = await run_in_threadpool(crm.customer_case, token)
    needs = state["requirements"] or {}

    latest = next(
        (item["content"] for item in reversed(history) if item["role"] == "user"),
        "",
    )

    if _is_greeting(latest):
        yield {
            "text": await _customer_reply(
                history,
                "به پیام خوشامد بگو و درخواست کلی مشتری را روشن کن.",
                {},
                "سلام، برای چه موضوع ملکی می‌خواید راهنمایی بگیرید؟\n",
            )
            + "\n"
        }
        return

    visit_intent = False
    area_needs_clarification = False
    area_resolution = {
        "reason": None,
        "unknown": [],
        "ambiguous": [],
    }

    try:
        extracted = await extract_latest(latest, needs)

        if extracted:
            visit_intent = extracted.visit_intent

            needs, state, area_needs_clarification, area_resolution = await _apply_extracted_needs(
                crm,
                token,
                state,
                extracted,
            )

    except (AIError, ValidationError):
        try:
            (
                fallback_needs,
                state,
                fallback_visit_intent,
                area_needs_clarification,
                area_resolution,
                applied,
            ) = await _apply_fallback_needs(crm, token, state, latest)

            if applied:
                needs = fallback_needs
                visit_intent = fallback_visit_intent
            else:
                # Preserve known CRM state. A failed extraction is not evidence
                # that the customer has not already answered a question.
                needs = state["requirements"] or {}

        except CRMError:
            yield {
                "text": "متوجه شدم، ولی الان ثبت نیاز موقتاً انجام نشد. لطفاً یک بار دیگه ادامه بدید؛ اطلاعاتی که گفتید از بین نمی‌ره.\n"
            }
            return

    except CRMError:
        yield {
            "text": "متوجه شدم، ولی الان ثبت نیاز موقتاً انجام نشد. لطفاً یک بار دیگه ادامه بدید؛ اطلاعاتی که گفتید از بین نمی‌ره.\n"
        }
        return

    if area_needs_clarification:
        yield {
            "text": await _customer_reply(
                history,
                "اعلام کن نام محله با فهرست فعال تطبیق نشده و نام دقیق‌تر بخواه.",
                {
                    "area_resolution": {
                        "reason": area_resolution.get("reason"),
                        "unknown": area_resolution.get("unknown") or [],
                        "ambiguous": [
                            {
                                "input": item.get("input"),
                                "matches": [
                                    match.get("name")
                                    for match in item.get("matches", [])
                                    if isinstance(match, dict) and match.get("name")
                                ],
                            }
                            for item in (area_resolution.get("ambiguous") or [])
                            if isinstance(item, dict)
                        ],
                    }
                },
                _area_resolution_message(area_resolution),
            )
            + "\n"
        }
        return

    if visit_intent and state.get("suggested_codes"):
        yield {
            "text": await _customer_reply(
                history,
                "مشتری درخواست بازدید کرده؛ او را به انتخاب یکی از فایل‌های پیشنهادی و تکمیل فرم امن بازدید هدایت کن. اعلام نکن که بازدید ثبت شده است.",
                {
                    "suggested_properties_available": True,
                    "visit_form_path": "/ai-chat/organization/intake-form",
                    "visit_registered": False,
                },
                "برای ادامه، یکی از فایل‌های پیشنهادی رو انتخاب کنید و درخواست بازدید رو از [فرم امن بازدید](/ai-chat/organization/intake-form) ثبت کنید. ثبت درخواست بعد از تأیید شماره، رضایت‌های لازم و تأیید نهایی شما انجام می‌شه.\n",
            )
            + "\n"
        }
        return

    missing_main = (
        not needs.get("transaction")
        or not (needs.get("area_ids") or needs.get("whole_city"))
        or not needs.get("budget_max")
    )

    if missing_main:
        next_question = _advisor_question(needs, state.get("preferences"))
        missing_fields = [
            field
            for field, present in (
                ("transaction", bool(needs.get("transaction"))),
                ("area", bool(needs.get("area_ids") or needs.get("whole_city"))),
                ("budget", bool(needs.get("budget_max"))),
            )
            if not present
        ]
        yield {
            "text": await _customer_reply(
                history,
                "برای کامل شدن جست‌وجو، فقط اطلاعات ضروریِ مفقود را طبق مرحلهٔ سرور بپرس.",
                {
                    "missing_fields": missing_fields,
                    "server_next_step": next_question,
                },
                next_question + "\n",
            )
            + "\n"
        }
        return

    if needs.get("transaction") != "buy":
        yield {
            "text": await _customer_reply(
                history,
                "توضیح بده پیشنهاد خودکار فعلاً فقط برای خرید فعال است و قدم بعدی بررسی انسانی است.",
                {"transaction": needs.get("transaction"), "automatic_suggestions": "purchase_only"},
                "پیشنهاد خودکار فعلاً برای خرید فعاله؛ برای این درخواست می‌تونیم بررسی انسانی انجام بدیم.\n",
            )
            + "\n"
        }
        return

    try:
        candidates = await run_in_threadpool(
            candidate_properties,
            needs,
        )

        candidates = candidates or []

        priorities = (state.get("preferences") or {}).get("priorities", [])

        for priority in reversed(priorities):
            if priority == "price":
                candidates.sort(key=lambda item: item.get("price") or 10**30)
            elif priority == "size":
                candidates.sort(key=lambda item: -(item.get("area") or 0))

        candidates = candidates[:3]

        await run_in_threadpool(
            crm.suggest_for_customer,
            token,
            state["needs_updated_at"],
            [item["code"] for item in candidates if item.get("code")],
        )

        build_semaphore = asyncio.Semaphore(_build_concurrency())

        async def build_candidate_card(candidate):
            code = str(candidate.get("code") or "").strip()
            async with build_semaphore:
                return await _build_card_assets(code, candidate)

        cards = await asyncio.gather(*(build_candidate_card(item) for item in candidates))

        await run_in_threadpool(
            store.record_property_cards,
            token,
            CENTRAL_WORKSPACE,
            cards,
        )

    except (HTTPException, CRMError):
        yield {
            "text": "در حال حاضر نمی‌تونم فایل منطبق رو تأیید کنم. شرایطی که گفتید حفظ شده؛ چند دقیقه دیگه دوباره بررسی می‌کنم.\n"
        }
        return

    if not candidates:
        if needs.get("whole_city"):
            message = "در جست‌وجوی کل تبریز فایل منطبقی پیدا نشد."
        else:
            message = "با شرایط ثبت‌شده فایل منطبقی پیدا نشد."
        if "price" in (state.get("preferences") or {}).get("priorities", []):
            message += " زیرِ قیمت بودن بدون مقایسه با فایل‌های مشابه تأیید نمی‌شود."
        message += " اگر شرط مهم دیگری دارید، برای جست‌وجوی دوباره اعلام کنید."
        yield {
            "text": await _customer_reply(
                history,
                "نتیجهٔ جست‌وجو خالی است؛ همین را اعلام کن و امکان اصلاح شرط‌ها را بگو.",
                {
                    "search_result": "no_matches",
                    "whole_city": bool(needs.get("whole_city")),
                    "price_priority": "price" in (state.get("preferences") or {}).get("priorities", []),
                },
                message + "\n",
            )
            + "\n"
        }
        return

    yield {"cards": cards}

    price_priority = "price" in (state.get("preferences") or {}).get("priorities", [])
    listed_facts = [
        {
            "area": card.get("area_name"),
            "price": card.get("price"),
            "space": card.get("space"),
            "floor": card.get("floor"),
            "rooms": card.get("rooms"),
            "unverified": card.get("unverified") or [],
        }
        for card in cards
    ]
    fallback_lines = [f"{len(candidates)} فایل منطبق پیدا شد."]
    fallback_lines.extend(_candidate_line(index, item) for index, item in enumerate(candidates, start=1))
    fallback_lines.append("برای بررسی بیشتر یکی از فایل‌ها رو انتخاب کنید؛ در صورت تمایل می‌تونید درخواست بازدید بدید.")

    if price_priority:
        fallback_lines.append("زیرِ قیمت بودن این فایل‌ها تأیید نشده و نیاز به مقایسه دارد.")

    yield {
        "text": await _customer_reply(
            history,
            "نتیجهٔ جست‌وجو را بر اساس فایل‌های تأییدشده خلاصه کن و قدم بعدی را انتخاب فایل یا درخواست بازدید قرار بده.",
            {
                "search_result": "matches_found",
                "count": len(cards),
                "listings": listed_facts,
                "price_priority": price_priority,
            },
            "\n".join(fallback_lines) + "\n",
        )
        + "\n"
    }
