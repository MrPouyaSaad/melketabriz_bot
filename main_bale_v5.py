# main_bale_v5.py
"""
بات بله — نسخه ۵ «مشاور هوشمند ملک تبریز»

تغییرات:
  • حذف نام «آرش» → «مشاور هوشمند ملک تبریز»
  • افزودن «🔢 جستجو با کد» (کاربر کد آگهی را وارد می‌کند)
  • افزودن «📸 ساخت استوری» (اتصال به story_maker.py)
  • رفع باگ «در حافظه نیست» در استوری‌ساز
  • ارسال کامل آگهی در جریان استوری

در config.py:
    ADMIN_CHAT_IDS = [123456789]
"""

import asyncio
import json
import os
import re
import signal
import shutil
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests
from baleRobot import (
    AsyncBaleClient, Update, InputMediaPhoto,
    InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton,
)

from config import BALE_TOKEN, API_BASE_URL, IMAGE_PROXY, CDN_BASE, IMAGES_DIR

try:
    from config import ADMIN_CHAT_IDS
except Exception:
    ADMIN_CHAT_IDS = []

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None

from story_maker import create_story_for_property

# ==================== CONFIG ====================

BATCH_SIZE = 10
FETCH_LIMIT = 24
MAX_PAGES = 20
SEND_DELAY = 0.8
MAX_PHOTOS = 4
PICKS = 3
LEADS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "leads.jsonl")

client = AsyncBaleClient(BALE_TOKEN)
_executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="bale-io")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.melketabriz.com/",
}
NO_PROXY = {"http": None, "https": None}

os.makedirs(IMAGES_DIR, exist_ok=True)

# ==================== THEME / TEXT CONSTANTS ====================

ADVISOR = "مشاور هوشمند ملک تبریز"
BRAND = "🏛 *ملک تبریز*"
DIV = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"

BTN_BACK = "⬅️ برگشت"
BTN_ANY = "🤷 مهم نیست"
BTN_CUSTOM = "✍️ بازه دلخواه"
BTN_MENU = "🏠 منوی اصلی"
BTN_CANCEL_SALE = "⬅️ لغو ثبت"

M_CS = f"💬 مشاوره با {ADVISOR}"
M_SEARCH = "🔍 جستجوی دقیق"
M_SEARCH_CODE = "🔢 جستجو با کد"
M_STORY = "📸 ساخت استوری"
M_BUDGET = "💰 با بودجه‌ام چی بخرم؟"
M_SALE = "🏷 ثبت فایل (فروش)"
M_FAV = "⭐ علاقه‌مندی‌ها"
M_SUPPORT = "📞 صحبت با مشاور"

CS_NEXT = f"🔄 {PICKS} پیشنهاد بعدی"
CS_EDIT = "✏️ تغییر معیارها"
CS_FROM_PROBE = "💬 مشاوره با همین بودجه"
SKIP_AREA = "⏭ فرقی نداره"

B = 10 ** 9
M = 10 ** 6

_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹" "٠١٢٣٤٥٦٧٨٩" "٫٬،",
    "0123456789" "0123456789" ".,,",
)
_TO_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def to_fa(x) -> str:
    return str(x).translate(_TO_FA)


def esc(s) -> str:
    return re.sub(r"[*_`\[\]]", "", str(s or "")).strip()


def progress(n: int, total: int) -> str:
    n = max(0, min(n, total))
    return f"{'▰' * n}{'▱' * (total - n)}  مرحله {to_fa(n)} از {to_fa(total)}"


def _greeting() -> str:
    try:
        h = datetime.now(ZoneInfo("Asia/Tehran")).hour if ZoneInfo else datetime.now().hour
    except Exception:
        h = datetime.now().hour
    if 5 <= h < 12:
        return "صبح بخیر ☀️"
    if 12 <= h < 16:
        return "ظهر بخیر 🌤"
    if 16 <= h < 20:
        return "عصر بخیر 🌇"
    return "شب بخیر 🌙"


def log(tag, msg):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


# ==================== MONEY ====================

def money_words(amount, suffix=True) -> str:
    if amount is None:
        return "نامشخص"
    try:
        n = int(amount)
    except (ValueError, TypeError):
        return str(amount)
    if n <= 0:
        return "توافقی"
    b, r = divmod(n, B)
    m, r = divmod(r, M)
    k, r = divmod(r, 1000)
    parts = []
    if b:
        parts.append(f"{to_fa(b)} میلیارد")
    if m:
        parts.append(f"{to_fa(m)} میلیون")
    if k:
        parts.append(f"{to_fa(k)} هزار")
    if r:
        parts.append(to_fa(r))
    out = " و ".join(parts)
    return f"{out} تومان" if suffix else out


_UNITS = {
    "میلیارد": B, "ملیارد": B, "بیلیون": B,
    "میلیون": M, "ملیون": M,
    "هزار": 1000,
}
_LOWER = {B: M, M: 1000, 1000: 1}
_MONEY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(میلیارد|ملیارد|بیلیون|میلیون|ملیون|هزار)?")


def parse_money(text, rental=False) -> Optional[int]:
    if not text:
        return None
    t = str(text).translate(_DIGITS)
    t = re.sub(r"(\d)\s*و\s*نیم", r"\1.5", t)
    t = t.replace("نیم", "0.5 ")
    t = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)
    total, last, found = 0.0, None, False
    for m in _MONEY_RE.finditer(t):
        num = float(m.group(1))
        unit = _UNITS.get(m.group(2)) if m.group(2) else None
        found = True
        if unit is None:
            if last is not None:
                unit = last if num < 1 else _LOWER.get(last, 1)
            else:
                limit = 5 if rental else 100
                if num < limit:
                    unit = B
                elif num < 100_000:
                    unit = M
                else:
                    unit = 1
        total += num * unit
        last = unit
    n = int(round(total))
    if not found or n <= 0 or n > 10 ** 13:
        return None
    return n


def _parse_int(text) -> Optional[int]:
    if text is None:
        return None
    t = str(text).translate(_DIGITS)
    digits = "".join(c for c in t if c.isdigit())
    return int(digits) if digits else None


def _to_float(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def _round_money(n: float) -> int:
    return int(round(n / 10_000_000) * 10_000_000)


def range_text(lo, hi, kind="money") -> str:
    if kind == "space":
        f = lambda v: to_fa(v)
        tail = " متر"
    else:
        f = lambda v: money_words(v, suffix=False)
        tail = " تومان"
    if lo is not None and hi is not None:
        return f"{f(lo)} تا {f(hi)}{tail}"
    if lo is not None:
        return f"از {f(lo)}{tail}"
    if hi is not None:
        return f"تا {f(hi)}{tail}"
    return "همه"


# ==================== PRESETS ====================

SPACE_HOME = [
    ("🔹 زیر ۵۰ متر", (None, 50)),
    ("🔹 ۵۰ تا ۸۰ متر", (50, 80)),
    ("🔹 ۸۰ تا ۱۲۰ متر", (80, 120)),
    ("🔹 ۱۲۰ تا ۲۰۰ متر", (120, 200)),
    ("🔹 بالای ۲۰۰ متر", (200, None)),
]
SPACE_LAND = [
    ("🔹 زیر ۲۰۰ متر", (None, 200)),
    ("🔹 ۲۰۰ تا ۵۰۰ متر", (200, 500)),
    ("🔹 ۵۰۰ تا ۱۰۰۰ متر", (500, 1000)),
    ("🔹 ۱۰۰۰ تا ۵۰۰۰ متر", (1000, 5000)),
    ("🔹 بالای ۵۰۰۰ متر", (5000, None)),
]
LAND_TYPES = {"زمین", "باغ", "کارخانه", "سوله", "کارگاه", "گلخانه", "گاوداری", "مرغداری"}

PRICE_SALE = [
    ("💎 زیر ۱ میلیارد", (None, 1 * B)),
    ("💎 ۱ تا ۲ میلیارد", (1 * B, 2 * B)),
    ("💎 ۲ تا ۳ میلیارد", (2 * B, 3 * B)),
    ("💎 ۳ تا ۵ میلیارد", (3 * B, 5 * B)),
    ("💎 ۵ تا ۱۰ میلیارد", (5 * B, 10 * B)),
    ("💎 بالای ۱۰ میلیارد", (10 * B, None)),
]
PRICE_RENT = [
    ("💎 زیر ۱۰۰ میلیون", (None, 100 * M)),
    ("💎 ۱۰۰ تا ۲۵۰ میلیون", (100 * M, 250 * M)),
    ("💎 ۲۵۰ تا ۵۰۰ میلیون", (250 * M, 500 * M)),
    ("💎 ۵۰۰ میلیون تا ۱ میلیارد", (500 * M, 1 * B)),
    ("💎 بالای ۱ میلیارد", (1 * B, None)),
]


# ==================== STATE ====================


@dataclass
class UserState:
    # جستجوی دقیق
    trade: Optional[str] = None
    category: Optional[str] = None
    ptype: Optional[str] = None
    space_min: Optional[int] = None
    space_max: Optional[int] = None
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    step: str = "idle"
    # فروش
    sale_ptype: Optional[str] = None
    sale_region: Optional[str] = None
    sale_area: Optional[str] = None
    sale_rooms: Optional[str] = None
    sale_floor: Optional[str] = None
    sale_year: Optional[str] = None
    sale_parking: Optional[str] = None
    sale_elevator: Optional[str] = None
    sale_price: Optional[str] = None
    sale_price_value: Optional[int] = None
    sale_phone: Optional[str] = None
    sale_step: str = "idle"
    # مشاوره
    cs_step: str = "idle"
    profile: dict = field(default_factory=dict)
    cs_pool: list = field(default_factory=list)
    cs_seen: set = field(default_factory=set)
    cs_count: int = 0
    # تحویل به مشاور
    ho_step: str = "idle"
    ho_time: str = ""
    focus_code: Optional[str] = None
    # بودجه‌سنج
    probe_step: str = "idle"
    probe_budget: Optional[int] = None
    # جستجو با کد
    code_step: str = "idle"
    code_prop: dict = field(default_factory=dict)
    # استوری
    story_step: str = "idle"
    # حافظه‌ی کاربر
    name: str = ""
    phone: str = ""
    shown: dict = field(default_factory=dict)
    liked: dict = field(default_factory=dict)
    disliked: set = field(default_factory=set)
    prefs: dict = field(default_factory=dict)
    # ارسال
    send_cancel: bool = False
    send_active: bool = False
    send_page: int = 1
    send_buffer: list = None
    send_sent: int = 0
    send_failed: int = 0
    send_total: int = 0
    send_filters: dict = None

    _SEND_FIELDS = (
        "send_cancel", "send_active", "send_page", "send_buffer",
        "send_sent", "send_failed", "send_total", "send_filters",
    )
    _KEEP = _SEND_FIELDS + ("name", "phone", "shown", "liked", "disliked", "prefs")

    def reset_forms(self):
        fresh = UserState()
        for k, v in fresh.__dict__.items():
            if k not in self._KEEP:
                setattr(self, k, v)

    def clear_send(self):
        fresh = UserState()
        for k in self._SEND_FIELDS:
            setattr(self, k, getattr(fresh, k))


user_state: dict[int, UserState] = {}


def get_state(user_id: int) -> UserState:
    return user_state.setdefault(user_id, UserState())


def is_rental(state: UserState) -> bool:
    return state.trade == "رهن و اجاره"


def _nm(state: UserState) -> str:
    return f" {state.name}" if state.name else ""


def _remember(state: UserState, prop: dict):
    code = prop.get("code")
    if not code:
        return
    state.shown[code] = prop
    if len(state.shown) > 150:
        for k in list(state.shown):
            if k not in state.liked:
                state.shown.pop(k, None)
                break


# ==================== API ====================

def _api_get(endpoint: str, params: dict, timeout=(10, 45)) -> dict:
    url = API_BASE_URL.rstrip("/") + "/" + endpoint.lstrip("/")
    for attempt in range(1, 4):
        try:
            r = requests.get(url, params=params, headers=HEADERS,
                             timeout=timeout, proxies=NO_PROXY)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            log("API", f"attempt {attempt}: {e}")
            if attempt < 3:
                time.sleep(2 * attempt)
    return {"status": False}


def fetch_properties(filters: dict, page=1, limit=24) -> dict:
    params = {"page": page, "limit": limit}
    params.update(filters)
    data = _api_get("/properties/list", params)
    if not data.get("status"):
        return {"status": False, "list": []}
    return {"status": True, "list": data.get("data", {}).get("list", [])}


def count_properties(filters: dict) -> int:
    total = 0
    for page in range(1, 31):
        r = fetch_properties(filters, page=page, limit=24)
        if not r.get("status"):
            break
        props = r.get("list", [])
        if not props:
            break
        total += len(props)
        if len(props) < 24:
            break
    return total


def fetch_property_by_code(code: str) -> Optional[dict]:
    """دریافت یک آگهی با کد آن."""
    data = _api_get("/properties/list", {"code": code, "limit": 24})
    if not data.get("status"):
        return None
    lst = data.get("data", {}).get("list", [])
    if not lst:
        return None
    target = str(code).strip()
    for raw in lst:
        if str(raw.get("code", "")).strip() == target:
            return parse_property(raw)
    return None


def build_api_params(state: UserState) -> dict:
    params = {}
    if state.trade:
        mapping = {"فروش": "فروش", "خرید": "فروش", "رهن و اجاره": "رهن و اجاره"}
        params["tradeTypeName"] = mapping.get(state.trade, "فروش")
    if state.category:
        params["buildingTypeName"] = state.category
    if state.ptype:
        params["propertyTypeName"] = state.ptype
    if state.space_min is not None:
        params["inputs[space][gte]"] = state.space_min
    if state.space_max is not None:
        params["inputs[space][lte]"] = state.space_max
    price_key = "inputs[deposite_price]" if is_rental(state) else "inputs[totalPrice]"
    if state.price_min is not None:
        params[f"{price_key}[gte]"] = state.price_min
    if state.price_max is not None:
        params[f"{price_key}[lte]"] = state.price_max
    return params


# ==================== PARSE / FORMAT ====================

def parse_property(raw: dict) -> dict:
    if not raw:
        return {}
    rental = raw.get("isRental", False)
    p = {
        "code": raw.get("code"),
        "title": raw.get("title", ""),
        "city": (raw.get("city") or {}).get("name", ""),
        "area": (raw.get("area") or {}).get("name", ""),
        "space": raw.get("space"),
        "is_rental": rental,
        "images": raw.get("images", []) or [],
        "realtor": raw.get("relatedRealtor", ""),
        "link": raw.get("link", ""),
        "full_link": "https://www.melketabriz.com" + raw.get("link", "")
                     if raw.get("link") else "",
    }
    if rental:
        p["deposit"] = raw.get("deposite_price", 0)
        p["rent"] = raw.get("rent_price", 0)
        p["price"] = None
    else:
        p["price"] = raw.get("totalPrice", 0)
        p["deposit"] = None
        p["rent"] = None
    return p


def _price_per_meter(price, space) -> Optional[int]:
    price, space = _to_float(price), _to_float(space)
    if price and space:
        return int(round(price / space, -4))
    return None


def format_property_bale(prop: dict) -> str:
    title = esc(prop.get("title")) or "ملک"
    city = esc(prop.get("city")) or "تبریز"
    area = esc(prop.get("area"))
    loc = f"{city} › {area}" if area else city

    lines = [f"🏠 *{title}*", DIV, f"📍 {loc}"]
    if prop.get("space"):
        lines.append(f"📐 متراژ: *{to_fa(prop['space'])}* متر")

    if prop.get("is_rental"):
        lines.append(f"🔐 ودیعه: *{money_words(prop.get('deposit'))}*")
        lines.append(f"📆 اجاره ماهانه: *{money_words(prop.get('rent'))}*")
    else:
        lines.append(f"💰 قیمت کل: *{money_words(prop.get('price'))}*")
        ppm = _price_per_meter(prop.get("price"), prop.get("space"))
        if ppm:
            lines.append(f"📊 هر متر: {money_words(ppm)}")

    lines.append(DIV)
    lines.append(f"🔖 کد: `{prop.get('code', '-')}`")
    if prop.get("realtor") and prop["realtor"] != "-":
        lines.append(f"👤 مشاور: {esc(prop['realtor'])}")
    if prop.get("full_link"):
        lines.append(f"🔗 [مشاهده کامل در سایت]({prop['full_link']})")
    return "\n".join(lines)


# ==================== IMAGE ====================

def _build_image_url(path: str) -> str:
    return f"{IMAGE_PROXY}?url={CDN_BASE}/{path}&w=750&q=70"


def _download_image_sync(url: str, filepath: str, max_retries=2) -> Optional[str]:
    for attempt in range(1, max_retries + 1):
        try:
            r = requests.get(url, timeout=(10, 30), headers=HEADERS, proxies=NO_PROXY)
            if r.status_code == 200 and len(r.content) > 500:
                with open(filepath, "wb") as f:
                    f.write(r.content)
                return filepath
        except Exception as e:
            log("IMG", f"attempt {attempt}: {e}")
        if attempt < max_retries:
            time.sleep(1)
    return None


def _download_property_images_sync(prop: dict, max_photos=MAX_PHOTOS):
    code = prop.get("code", "unknown")
    save_dir = os.path.join(IMAGES_DIR, str(code))
    os.makedirs(save_dir, exist_ok=True)
    images = prop.get("images", [])[:max_photos]
    if not images:
        return [], save_dir
    futures = []
    for idx, img in enumerate(images, start=1):
        path_src = img.get("image") if isinstance(img, dict) else str(img)
        url = _build_image_url(path_src)
        path = os.path.join(save_dir, f"{code}_{idx}.jpg")
        futures.append(_executor.submit(_download_image_sync, url, path))
    results = [f.result() for f in futures]
    return [r for r in results if r], save_dir


def _cleanup_dir(save_dir):
    if save_dir and os.path.isdir(save_dir):
        try:
            shutil.rmtree(save_dir)
        except Exception:
            pass


# ==================== SEND ====================

async def _send_text(chat_id, text, **kwargs):
    try:
        return await client.send_message(chat_id, text, **kwargs)
    except Exception as e:
        log("SEND", f"text failed: {e}")
        return None


async def _typing(chat_id, delay=1.0):
    try:
        await client.send_chat_action(chat_id, "typing")
    except Exception:
        pass
    await asyncio.sleep(delay)


async def _send_property(prop, chat_id, header=None):
    loop = asyncio.get_event_loop()
    text = format_property_bale(prop)
    if header:
        text = f"{header}\n{text}"
    images, save_dir = [], ""
    sent_media = False
    try:
        images, save_dir = await loop.run_in_executor(
            _executor, _download_property_images_sync, prop)

        if images:
            if len(images) > 1:
                try:
                    media = [InputMediaPhoto(Path(p), caption=text if i == 0 else None)
                             for i, p in enumerate(images)]
                    await client.send_media_group(chat_id, media)
                    sent_media = True
                except Exception as e:
                    log("SEND", f"album failed {prop.get('code')}: {e}")

            if not sent_media:
                for i, path in enumerate(images):
                    try:
                        with open(path, "rb") as f:
                            if i == 0:
                                await client.send_photo(chat_id, f, caption=text)
                            else:
                                await client.send_photo(chat_id, f)
                        sent_media = True
                        break
                    except Exception as e:
                        log("SEND", f"single photo {i+1} failed: {e}")

        if not sent_media:
            await _send_text(chat_id, text)
    except Exception as e:
        log("SEND", f"property failed {prop.get('code')}: {e}")
        await _send_text(chat_id, text)
    finally:
        _cleanup_dir(save_dir)


# ==================== ADMIN / LEADS ====================

def _save_lead(lead: dict):
    try:
        with open(LEADS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(lead, ensure_ascii=False) + "\n")
    except Exception as e:
        log("LEAD", f"save failed: {e}")


async def _notify_admins(text: str) -> int:
    ok = 0
    for admin_id in ADMIN_CHAT_IDS or []:
        if await _send_text(admin_id, text) is not None:
            ok += 1
    if not ADMIN_CHAT_IDS:
        log("LEAD", "ADMIN_CHAT_IDS تنظیم نشده؛ فقط در leads.jsonl ذخیره شد.")
    return ok


# ==================== KEYBOARDS ====================

def _rk(rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(t) for t in row] for row in rows],
        resize_keyboard=True,
    )


def _chunk(items, n=2):
    return [items[i:i + n] for i in range(0, len(items), n)]


def _kb(rows):
    return InlineKeyboardMarkup.quick(rows)


def main_reply():
    return _rk([
        [M_CS],
        [M_SEARCH, M_SEARCH_CODE],
        [M_BUDGET, M_STORY],
        [M_SALE, M_FAV],
        [M_SUPPORT],
    ])


# ---------- مشاوره ----------

def cs_goal_reply():
    return _rk([["🏡 برای سکونت خودم"], ["📈 سرمایه‌گذاری"], ["🔑 اجاره / رهن"], [BTN_MENU]])


def cs_household_reply():
    return _rk([["🙋 تنها یا زوج"], ["👥 ۳ تا ۴ نفر"], ["👪 ۵ نفر یا بیشتر"],
                ["🤷 فرقی نداره"], [BTN_MENU]])


def cs_ptype_reply(goal):
    if goal == "invest":
        return _rk([["🏢 آپارتمان", "🏪 مغازه"], ["🌍 زمین"], [BTN_MENU]])
    return _rk([["🏢 آپارتمان"], ["🏠 خانه ویلایی / حیاط‌دار"], ["🤷 فرقی نداره"], [BTN_MENU]])


def cs_budget_reply(rental: bool):
    if rental:
        quick = [["۵۰ میلیون", "۱۰۰ میلیون", "۲۰۰ میلیون"],
                 ["۳۰۰ میلیون", "۵۰۰ میلیون", "۱ میلیارد"]]
    else:
        quick = [["۱ میلیارد", "۲ میلیارد", "۳ میلیارد"],
                 ["۴ میلیارد", "۶ میلیارد", "۱۰ میلیارد"]]
    return _rk(quick + [[BTN_MENU]])


def cs_area_reply():
    return _rk([[SKIP_AREA], [BTN_MENU]])


def cs_priority_reply():
    return _rk([["💸 صرفه‌ی اقتصادی"], ["📐 متراژ بزرگ‌تر"], ["📍 موقعیت و محله"],
                ["🖼 آگهی کامل و عکس‌دار"], ["⚖️ همه‌چی متعادل"], [BTN_MENU]])


def cs_results_reply():
    return _rk([[CS_NEXT], [CS_EDIT, M_FAV], [M_SUPPORT], [BTN_MENU]])


def cs_edit_reply():
    return _rk([["💰 تغییر بودجه", "📍 تغییر محله"], ["🎯 تغییر اولویت", "🔄 از اول"], [BTN_BACK]])


def probe_money_reply():
    return _rk([["۱ میلیارد", "۲ میلیارد", "۳ میلیارد"],
                ["۴ میلیارد", "۶ میلیارد", "۱۰ میلیارد"], [BTN_MENU]])


def probe_done_reply():
    return _rk([[CS_FROM_PROBE], [BTN_MENU]])


def ho_time_reply():
    return _rk([["📞 هر وقت زودتر"], ["🌅 صبح (۹ تا ۱۲)", "🌤 بعدازظهر (۱۲ تا ۱۷)"],
                ["🌙 عصر (۱۷ تا ۲۰)"], [BTN_MENU]])


def ho_phone_confirm_reply():
    return _rk([["✅ بله، همین شماره"], ["✏️ شماره‌ی دیگه"], [BTN_MENU]])


def pick_kb(code: str):
    return _kb([
        [("❤️ خوشم اومد", f"like_{code}"), ("👎 نه", f"dis_{code}")],
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 هماهنگی / اطلاعات بیشتر", f"adv_{code}")],
    ])


def liked_kb(code: str):
    return _kb([
        [("📸 ساخت استوری", f"story_{code}")],
        [("📞 هماهنگی بازدید / تماس", f"adv_{code}")],
    ])


def dislike_reason_kb(code: str):
    return _kb([
        [("💸 گرونه", f"dr1_{code}"), ("📐 کوچیکه", f"dr2_{code}")],
        [("📍 محله‌ش نه", f"dr3_{code}"), ("🖼 اطلاعاتش کم", f"dr4_{code}")],
    ])


def code_result_kb(code: str):
    return _kb([
        [("📸 ساخت استوری اینستاگرام", f"story_{code}")],
        [("❤️ خوشم اومد", f"like_{code}"), ("👎 نه", f"dis_{code}")],
        [("📞 هماهنگی / اطلاعات بیشتر", f"adv_{code}")],
    ])


# ---------- جستجوی دقیق ----------

def trade_reply():
    return _rk([["🏷 فروش", "🛒 خرید"], ["🔑 رهن/اجاره"], ["⬅️ برگشت به منو"]])


def category_reply():
    return _rk([
        ["🏢 مسکونی", "🏡 ویلا/باغ"],
        ["🏪 تجاری", "🏭 صنعتی"],
        ["🌾 کشاورزی", "🐄 دامداری"],
        [BTN_BACK],
    ])


_PTYPE_MAP = {
    "مسکونی": ["آپارتمان", "خانه", "ساختمان", "زمین"],
    "باغ و ویلا": ["ویلا", "باغ", "زمین"],
    "تجاری و خدماتی": ["مغازه", "دفتر", "ساختمان"],
    "صنعتی": ["کارخانه", "سوله", "کارگاه", "زمین"],
    "مزروعی و کشاورزی": ["گلخانه", "زمین"],
    "دامداری و شیلات": ["زمین", "گاوداری", "مرغداری"],
}


def ptype_reply(category):
    subtypes = _PTYPE_MAP.get(category, ["آپارتمان"])
    return _rk(_chunk(subtypes, 2) + [[BTN_BACK]])


def preset_reply(presets):
    labels = [p[0] for p in presets]
    return _rk(_chunk(labels, 2) + [[BTN_CUSTOM, BTN_ANY], [BTN_BACK]])


def custom_space_reply():
    return _rk([["۵۰", "۸۰", "۱۰۰"], ["۱۲۰", "۱۵۰", "۲۰۰"], [BTN_ANY], [BTN_BACK]])


def custom_money_reply(rental: bool):
    if rental:
        quick = [["۵۰ میلیون", "۱۰۰ میلیون", "۲۰۰ میلیون"],
                 ["۳۰۰ میلیون", "۵۰۰ میلیون", "۱ میلیارد"]]
    else:
        quick = [["۵۰۰ میلیون", "۱ میلیارد", "۲ میلیارد"],
                 ["۳ میلیارد", "۵ میلیارد", "۱۰ میلیارد"]]
    return _rk(quick + [[BTN_ANY], [BTN_BACK]])


def summary_reply():
    return _rk([["🚀 شروع جستجو"], ["🔄 از اول", BTN_BACK]])


def sending_reply():
    return _rk([["🛑 لغو ارسال"], [BTN_MENU]])


def after_search_reply():
    return _rk([["🔍 جستجوی جدید"], [BTN_MENU]])


def continue_kb():
    return _kb([[("👍 ادامه بده", "continue_yes")], [("✋ کافیه", "continue_no")]])


def sale_cancel_reply():
    return _rk([[BTN_CANCEL_SALE]])


def sale_ptype_reply():
    return _rk([["🏢 آپارتمان", "🏡 ویلا"], ["🏠 خانه", "🌍 زمین"], ["🏪 مغازه"], [BTN_CANCEL_SALE]])


def sale_rooms_reply():
    return _rk([["بدون اتاق", "۱ اتاق"], ["۲ اتاق", "۳ اتاق"], ["۴ اتاق", "۵+ اتاق"], [BTN_CANCEL_SALE]])


def sale_floor_reply():
    return _rk([["همکف", "۱", "۲"], ["۳", "۴", "۵"], ["۶", "۷", "۸+"], [BTN_CANCEL_SALE]])


def sale_yes_no_reply():
    return _rk([["✅ دارد", "❌ ندارد"], [BTN_CANCEL_SALE]])


def sale_price_reply():
    return _rk([
        ["۵۰۰ میلیون", "۱ میلیارد", "۲ میلیارد"],
        ["۳ میلیارد", "۵ میلیارد", "۸ میلیارد"],
        ["۱۰ میلیارد", "۱۵ میلیارد", "۲۰ میلیارد"],
        [BTN_CANCEL_SALE],
    ])


def sale_summary_reply():
    return _rk([["✅ تایید و ثبت"], ["❌ لغو ثبت"]])


# ==================== TEXTS ====================

MONEY_HELP = (
    "💡 *صفرها رو ننویس!* هر جور راحتی بنویس:\n"
    "• `2 میلیارد`\n"
    "• `2.5 میلیارد` یا `2 و نیم میلیارد`\n"
    "• `3 میلیارد و 200 میلیون`\n"
    "• `800 میلیون`"
)


def build_search_summary(state: UserState) -> str:
    price_label = "ودیعه" if is_rental(state) else "قیمت"
    return "\n".join([
        f"🏷 نوع معامله: *{state.trade or 'همه'}*",
        f"🏢 کاربری: *{state.category or 'همه'}*",
        f"🏠 نوع ملک: *{state.ptype or 'همه'}*",
        f"📐 متراژ: *{range_text(state.space_min, state.space_max, 'space')}*",
        f"💰 {price_label}: *{range_text(state.price_min, state.price_max)}*",
    ])


def summary_text(state: UserState) -> str:
    return (
        f"🧾 *خلاصه جستجوی شما*\n{DIV}\n"
        f"{build_search_summary(state)}\n{DIV}\n"
        "اگه همه‌چی درسته، شروع کنم؟"
    )


def build_sale_summary(state: UserState) -> str:
    land = state.sale_ptype == "زمین"
    lines = [
        f"📋 *خلاصه فایل شما*\n{DIV}",
        f"🏢 نوع ملک: *{state.sale_ptype or '؟'}*",
        f"📍 منطقه: *{esc(state.sale_region) or '؟'}*",
        f"📐 متراژ: *{to_fa(state.sale_area or '؟')}* متر",
    ]
    if not land:
        lines += [
            f"🛏 اتاق: *{state.sale_rooms or '؟'}*",
            f"🏗 طبقه: *{state.sale_floor or '؟'}*",
            f"📅 سال ساخت: *{to_fa(state.sale_year or '؟')}*",
            f"🚗 پارکینگ: *{state.sale_parking or '؟'}*",
            f"🛗 آسانسور: *{state.sale_elevator or '؟'}*",
        ]
    lines.append(f"💰 قیمت: *{state.sale_price or '؟'}*")
    ppm = _price_per_meter(state.sale_price_value, state.sale_area)
    if ppm:
        lines.append(f"📊 هر متر: {money_words(ppm)}")
    lines.append(f"📞 تماس: *{to_fa(state.sale_phone or '؟')}*")
    lines.append(f"{DIV}\nتایید می‌کنی؟")
    return "\n".join(lines)


# ==================== SEND SESSION ====================

async def _fetch_into_buffer(state: UserState, needed: int):
    if state.send_buffer is None:
        state.send_buffer = []
    while len(state.send_buffer) < needed:
        raw = await asyncio.get_event_loop().run_in_executor(
            _executor,
            lambda: fetch_properties(state.send_filters, state.send_page, FETCH_LIMIT))
        if not raw.get("status"):
            break
        props = [parse_property(p) for p in raw.get("list", [])]
        if not props:
            break
        state.send_buffer.extend(props)
        state.send_page += 1
        if state.send_page > MAX_PAGES:
            break


async def _send_batch(state: UserState, chat_id: int):
    await _fetch_into_buffer(state, BATCH_SIZE)
    if state.send_cancel:
        return 0, 0, True
    batch = state.send_buffer[:BATCH_SIZE]
    state.send_buffer = state.send_buffer[BATCH_SIZE:]
    sent = failed = 0
    for idx, prop in enumerate(batch):
        if state.send_cancel:
            state.send_buffer = batch[idx:] + state.send_buffer
            return sent, failed, True
        try:
            _remember(state, prop)
            await _send_property(prop, chat_id)
            sent += 1
            state.send_sent += 1
        except Exception as e:
            failed += 1
            state.send_failed += 1
            log("SEND", f"batch item failed: {e}")
        await asyncio.sleep(SEND_DELAY)
    return sent, failed, False


async def _run_send_session(user_id: int, chat_id: int):
    state = get_state(user_id)
    state.send_active = True
    try:
        while not state.send_cancel:
            sent, failed, cancelled = await _send_batch(state, chat_id)
            if cancelled or state.send_cancel:
                break
            current = state.send_sent + state.send_failed
            remaining = max(0, state.send_total - current) if state.send_total > 0 else 0
            if remaining == 0 and not state.send_buffer:
                break
            if not state.send_buffer and remaining > 0:
                await _fetch_into_buffer(state, BATCH_SIZE)
            if not state.send_buffer and remaining == 0:
                break
            try:
                await client.send_message(
                    chat_id,
                    f"📦 *{to_fa(sent)} آگهی دیگه ارسال شد*\n{DIV}\n"
                    f"✅ ارسال‌شده تا الان: *{to_fa(state.send_sent)}*\n"
                    f"⚠️ ناموفق: *{to_fa(state.send_failed)}*\n"
                    f"📂 باقی‌مانده: *{to_fa(remaining)}*\n{DIV}\n"
                    "ادامه بدم؟",
                    reply_markup=continue_kb(),
                )
            except Exception as e:
                log("SEND", f"continue failed: {e}")
            return
        await _finalize_send(user_id, chat_id)
    except Exception as e:
        log("SEND", f"session crashed: {e}")
        await _finalize_send(user_id, chat_id, error=str(e))


async def _finalize_send(user_id, chat_id, error=None):
    state = get_state(user_id)
    note = ""
    if state.send_cancel:
        note = "\n🛑 ارسال به درخواست شما متوقف شد."
    if error:
        note = f"\n❌ خطا: {error}"
    try:
        await client.send_message(
            chat_id,
            f"🏁 *پایان ارسال*{note}\n{DIV}\n"
            f"✅ ارسال شد: *{to_fa(state.send_sent)}*\n"
            f"⚠️ ناموفق: *{to_fa(state.send_failed)}*\n{DIV}\n"
            "اگه مایلی، با «💬 مشاوره» کمکت می‌کنم بهترین رو انتخاب کنی 😊",
            reply_markup=after_search_reply(),
        )
    except Exception as e:
        log("SEND", f"finalize failed: {e}")
    state.clear_send()


# =====================================================================
#                       مشاوره‌ی هوشمند
# =====================================================================

HOUSEHOLD = {
    "🙋 تنها یا زوج": ("small", (45, 90)),
    "👥 ۳ تا ۴ نفر": ("mid", (80, 140)),
    "👪 ۵ نفر یا بیشتر": ("big", (120, 260)),
    "🤷 فرقی نداره": ("any", None),
}
HOUSEHOLD_LABEL = {"small": "۱ تا ۲ نفر", "mid": "۳ تا ۴ نفر", "big": "۵ نفر یا بیشتر", "any": "مهم نیست"}
PRIORITY = {
    "💸 صرفه‌ی اقتصادی": "value",
    "📐 متراژ بزرگ‌تر": "space",
    "📍 موقعیت و محله": "location",
    "🖼 آگهی کامل و عکس‌دار": "photos",
    "⚖️ همه‌چی متعادل": "balanced",
}
PRIORITY_LABEL = {
    "value": "صرفه‌ی اقتصادی", "space": "متراژ بزرگ‌تر", "location": "موقعیت و محله",
    "photos": "آگهی کامل و عکس‌دار", "balanced": "متعادل",
}
GOAL_LABEL = {"live": "سکونت خودت", "invest": "سرمایه‌گذاری", "rent": "اجاره / رهن"}

_PT_WORDS = [
    ("آپارتمان", "آپارتمان"), ("ویلایی", "خانه"), ("خانه", "خانه"), ("خونه", "خانه"),
    ("ویلا", "ویلا"), ("زمین", "زمین"), ("مغازه", "مغازه"),
]
_AREA_STOP = {"حدود", "حدودا", "همین", "این", "یه", "یک", "بودجه", "تبریز", "حد", "همون", "جایی"}
_MONEY_PHRASE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:و\s*نیم\s*)?(?:میلیارد|ملیارد|میلیون|ملیون)"
    r"(?:\s*و\s*\d+(?:\.\d+)?\s*(?:میلیون|ملیون|هزار)?)?"
)


def smart_parse(text: str):
    t = (text or "").translate(_DIGITS)
    pre, signals = {}, 0

    if re.search(r"رهن|اجاره", t):
        pre["goal"] = "rent"
        signals += 1
    elif "سرمایه" in t:
        pre["goal"] = "invest"
        signals += 1
    elif re.search(r"بخرم|خرید|فروشی", t):
        signals += 1

    for word, val in _PT_WORDS:
        if word in t:
            pre["ptype_pref"] = val
            signals += 1
            break

    m = re.search(r"(\d{2,4})\s*(?:متر|متری)", t)
    if m:
        n = int(m.group(1))
        pre["space_target"] = (int(n * 0.85), int(n * 1.15))
        signals += 1

    rental = pre.get("goal") == "rent"
    mm = _MONEY_PHRASE.search(t)
    if mm:
        val = parse_money(mm.group(0), rental)
        if val:
            pre["budget_max"] = val
            signals += 1

    am = re.search(r"(?:نزدیک|محله(?:‌ی)?|منطقه(?:‌ی)?|توی|تو|در)\s+([آ-ی]{3,})", t)
    if am and am.group(1) not in _AREA_STOP:
        pre["area_text"] = am.group(1)
        signals += 1

    return pre, signals


def _cs_missing(p: dict) -> Optional[str]:
    if not p.get("goal"):
        return "goal"
    if p["goal"] in ("live", "rent") and p.get("household") is None and p.get("space_target") is None:
        return "household"
    if not p.get("ptype_pref"):
        return "ptype"
    if not p.get("budget_max"):
        return "budget"
    if p.get("area_text") is None:
        return "area"
    if not p.get("priority"):
        return "priority"
    return None


def _profile_lines(p: dict) -> list:
    lines = []
    if p.get("goal"):
        lines.append(f"🎯 هدف: *{GOAL_LABEL[p['goal']]}*")
    if p.get("household") and p["household"] != "any":
        lines.append(f"👥 خانواده: *{HOUSEHOLD_LABEL[p['household']]}*")
    if p.get("space_target") and p.get("ptype_pref") not in ("زمین", "مغازه"):
        lo, hi = p["space_target"]
        lines.append(f"📐 متراژ مناسب: *{to_fa(lo)} تا {to_fa(hi)} متر*")
    if p.get("ptype_pref"):
        label = "فرقی نداره" if p["ptype_pref"] == "any" else p["ptype_pref"]
        lines.append(f"🏠 نوع ملک: *{label}*")
    if p.get("budget_max"):
        what = "سقف ودیعه" if p.get("goal") == "rent" else "سقف بودجه"
        lines.append(f"💰 {what}: *{money_words(p['budget_max'])}*")
    if p.get("area_text"):
        lines.append(f"📍 محله: *{esc(p['area_text'])}*")
    if p.get("priority"):
        lines.append(f"⭐ اولویت: *{PRIORITY_LABEL[p['priority']]}*")
    return lines


async def _cs_start(chat_id, state: UserState, prefill: Optional[dict] = None, intro=True):
    state.reset_forms()
    state.profile = dict(prefill or {})
    state.cs_pool, state.cs_seen, state.cs_count = [], set(), 0
    if intro:
        await _typing(chat_id, 0.6)
        await _send_text(
            chat_id,
            f"عالیه{_nm(state)}! 😊\n"
            "چند تا سؤال کوتاه ازت می‌پرسم تا مثل یه مشاور واقعی راهنماییت کنم.\n"
            "حدود یک دقیقه وقت می‌گیره.",
        )
    await _cs_advance(chat_id, state)


async def _cs_advance(chat_id, state: UserState):
    step = _cs_missing(state.profile)
    if step is None:
        await _cs_run(chat_id, state)
        return
    state.cs_step = step
    await _cs_ask(chat_id, state, step)


async def _cs_ask(chat_id, state: UserState, step: str):
    p = state.profile
    await _typing(chat_id, 0.5)
    if step == "goal":
        await _send_text(
            chat_id,
            f"{DIV}\nاول بگو دنبال چی هستی؟ 🙂\n"
            "(می‌تونی همین‌جا آزاد هم بنویسی، مثلاً: `آپارتمان ۱۲۰ متری تا ۴ میلیارد`)",
            reply_markup=cs_goal_reply())
    elif step == "household":
        await _send_text(
            chat_id,
            "🏡 چند نفرید تو خونه؟\nاین کمک می‌کنه متراژ مناسب رو درست حدس بزنم.",
            reply_markup=cs_household_reply())
    elif step == "ptype":
        q = ("برای سرمایه‌گذاری، کدوم نوع دارایی رو در نظر داری؟ 📈"
             if p.get("goal") == "invest"
             else "آپارتمان بیشتر می‌پسندی یا خونه‌ی ویلایی / حیاط‌دار؟ 🏠")
        await _send_text(chat_id, q, reply_markup=cs_ptype_reply(p.get("goal")))
    elif step == "budget":
        rental = p.get("goal") == "rent"
        q = ("سقف *ودیعه*‌ای که برات قابل‌قبوله چقدره؟ 💰" if rental
             else "بودجه‌ی تقریبی‌ت چقدره؟ 💰\nلازم نیست دقیق باشه، سقفش رو بگو.")
        await _send_text(chat_id, f"{q}\n\n{MONEY_HELP}", reply_markup=cs_budget_reply(rental))
    elif step == "area":
        await _send_text(
            chat_id,
            "محله یا منطقه‌ی خاصی تو ذهنته؟ 📍\n"
            "اگه نه، بنویس محل کارت یا خونه‌ی فامیل کجاست؛ یا رد شو.",
            reply_markup=cs_area_reply())
    elif step == "priority":
        await _send_text(
            chat_id,
            "آخرین سؤال! ✨\nاگه مجبور باشی انتخاب کنی، کدوم برات مهم‌تره؟",
            reply_markup=cs_priority_reply())


def _cs_filters(p: dict, strict_space: bool, budget_mult: float) -> dict:
    rental = p.get("goal") == "rent"
    f = {"tradeTypeName": "رهن و اجاره" if rental else "فروش"}
    pt = p.get("ptype_pref")
    if pt == "مغازه":
        f["buildingTypeName"] = "تجاری و خدماتی"
        f["propertyTypeName"] = "مغازه"
    elif pt == "زمین":
        f["propertyTypeName"] = "زمین"
    elif pt == "ویلا":
        f["buildingTypeName"] = "باغ و ویلا"
        f["propertyTypeName"] = "ویلا"
    elif pt in ("آپارتمان", "خانه"):
        f["buildingTypeName"] = "مسکونی"
        f["propertyTypeName"] = pt
    else:
        f["buildingTypeName"] = "مسکونی"
    key = "inputs[deposite_price]" if rental else "inputs[totalPrice]"
    f[f"{key}[lte]"] = int(p["budget_max"] * budget_mult)
    st = p.get("space_target")
    if strict_space and st:
        f["inputs[space][gte]"] = st[0]
        f["inputs[space][lte]"] = st[1]
    return f


def _cs_fetch_sync(p: dict):
    has_space = bool(p.get("space_target")) and p.get("ptype_pref") not in ("زمین", "مغازه")
    attempts = ([(True, 1.0), (False, 1.0), (False, 1.15)] if has_space
                else [(False, 1.0), (False, 1.15)])
    best, best_note = [], ""
    for strict, mult in attempts:
        f = _cs_filters(p, strict and has_space, mult)
        items = []
        for page in range(1, 4):
            r = fetch_properties(f, page=page, limit=FETCH_LIMIT)
            if not r.get("status"):
                break
            lst = r.get("list", [])
            if not lst:
                break
            items += [parse_property(x) for x in lst]
            if len(lst) < FETCH_LIMIT:
                break
        seen, uniq = set(), []
        for x in items:
            c = x.get("code")
            if c and c not in seen:
                seen.add(c)
                uniq.append(x)
        note = ""
        if has_space and not strict:
            note += "ℹ️ با متراژ دقیق، فایل کم بود؛ بازه‌ی متراژ رو بازتر کردم.\n"
        if mult > 1:
            note += "ℹ️ تا ۱۵٪ بالاتر از بودجه هم نگاه کردم؛ اون‌ها رو با ⚠️ مشخص می‌کنم.\n"
        if len(uniq) >= 6:
            return uniq, note
        if len(uniq) > len(best):
            best, best_note = uniq, note
    return best, best_note


def _main_price(x: dict, rental: bool) -> Optional[float]:
    return _to_float(x.get("deposit") if rental else x.get("price"))


def _metric(x: dict, rental: bool) -> Optional[float]:
    sp, pr = _to_float(x.get("space")), _main_price(x, rental)
    return pr / sp if sp and pr else None


def _area_tokens(text) -> list:
    if not text:
        return []
    return [t for t in re.split(r"[\s،,]+", str(text)) if len(t) >= 3]


def _rank(state: UserState) -> list:
    p = state.profile or {}
    prefs = state.prefs
    rental = p.get("goal") == "rent"
    budget = p.get("budget_max") or 0
    pool = state.cs_pool
    metrics = [m for m in (_metric(x, rental) for x in pool) if m]
    med = statistics.median(metrics) if metrics else None
    spaces = [s for s in (_to_float(x.get("space")) for x in pool) if s]
    max_space = max(spaces) if spaces else 1
    target = p.get("space_target") if p.get("ptype_pref") not in ("زمین", "مغازه") else None
    tokens = _area_tokens(p.get("area_text"))
    prio = p.get("priority") or "balanced"
    liked_areas = prefs.get("liked_areas", {})
    bad_areas = prefs.get("bad_areas", {})
    liked_spaces = prefs.get("liked_spaces", [])
    ls_mean = statistics.mean(liked_spaces) if liked_spaces else None
    lab = "ودیعه‌ی هر متر" if rental else "قیمت هر متر"

    out = []
    for x in pool:
        code = x.get("code")
        if code in state.cs_seen or code in state.disliked:
            continue
        s, reasons = 0.0, []
        m = _metric(x, rental)
        sp = _to_float(x.get("space"))
        price = _main_price(x, rental)
        area = x.get("area") or ""

        if m and med:
            d = (med - m) / med
            w = (2.0 if prio == "value" else 1.0) + prefs.get("value_boost", 0)
            s += w * max(-0.5, min(0.5, d)) * 2
            if d >= 0.08:
                reasons.append((1, f"💸 {lab} حدود {to_fa(int(d * 100))}٪ پایین‌تر از "
                                   "میانه‌ی فایل‌هایی که بررسی کردم"))

        if target and sp:
            mid = (target[0] + target[1]) / 2
            fit = max(0.0, 0.6 - abs(sp - mid) / mid)
            s += fit * (2.0 if prio == "space" else 1.0) * 1.5
            if target[0] <= sp <= target[1]:
                reasons.append((2, f"📐 متراژش ({to_fa(int(sp))} متر) با تعداد افراد خانواده‌ت جوره"))
        if prio == "space" and sp:
            s += sp / max_space
            if sp >= 0.9 * max_space:
                reasons.append((2, "📐 از بزرگ‌ترین‌های همین جستجوئه"))

        if tokens and any(t in area for t in tokens):
            s += 2.5 if prio == "location" else 1.5
            reasons.append((0, f"📍 تو منطقه‌ایه که گفتی ({esc(area)})"))

        la = liked_areas.get(area, 0)
        if la:
            s += 0.8 * min(la, 2)
            reasons.append((3, "❤️ تو همون محله‌ایه که قبلاً پسندیدی"))
        if ls_mean and sp and abs(sp - ls_mean) / ls_mean < 0.15:
            s += 0.4
        ba = bad_areas.get(area, 0)
        if ba:
            s -= 1.5 * min(ba, 2)

        n_img = len(x.get("images") or [])
        wi = 2.0 if (prio == "photos" or prefs.get("photo_boost")) else 1.0
        s += 0.5 * min(n_img, 4) / 4 * wi
        if n_img >= 3:
            reasons.append((4, "🖼 عکس و اطلاعات کافی داره"))

        if budget and price:
            ratio = price / budget
            if ratio > 1.0:
                s -= 1.0
                diff = _round_money(price - budget)
                if diff > 0:
                    reasons.append((0, f"⚠️ حدود {money_words(diff)} بالاتر از سقف بودجه‌ته"))
            else:
                if ratio <= 0.85:
                    diff = _round_money(budget - price)
                    if diff > 0:
                        reasons.append((1, f"💰 حدود {money_words(diff)} زیر سقف بودجه‌ته"))
                if ratio >= 0.75:
                    s += 0.3

        mp = prefs.get("max_price")
        if mp and price and price > mp:
            s -= 1.5
        mn = prefs.get("min_space")
        if mn and sp and sp < mn:
            s -= 1.0

        reasons.sort(key=lambda r: r[0])
        out.append((s, x, [r[1] for r in reasons[:3]]))

    out.sort(key=lambda t: t[0], reverse=True)
    return out


def _pick_next(state: UserState, n=PICKS) -> list:
    ranked = _rank(state)
    picks, left, area_n = [], [], {}
    for _, x, r in ranked:
        a = x.get("area") or ""
        if area_n.get(a, 0) < 2 and len(picks) < n:
            picks.append((x, r))
            area_n[a] = area_n.get(a, 0) + 1
        else:
            left.append((x, r))
    for item in left:
        if len(picks) >= n:
            break
        picks.append(item)
    return picks


async def _cs_run(chat_id, state: UserState):
    p = state.profile
    state.cs_step = "results"
    await _typing(chat_id, 0.6)
    await _send_text(
        chat_id,
        f"🧾 *پس تا اینجا این‌طور فهمیدم:*\n{DIV}\n" + "\n".join(_profile_lines(p)) +
        f"\n{DIV}\nبذار ببینم چی دارم برات... 🔎\n"
        "(اگه جایی رو اشتباه فهمیدم، بعداً با «✏️ تغییر معیارها» درستش کن)",
        reply_markup=cs_results_reply(),
    )
    await _typing(chat_id, 1.0)
    try:
        pool, note = await asyncio.get_event_loop().run_in_executor(
            _executor, _cs_fetch_sync, p)
    except Exception as e:
        log("CS", f"fetch failed: {e}")
        pool, note = [], ""

    state.cs_pool = pool
    state.cs_seen = set()
    state.cs_count = 0
    if not pool:
        await _send_text(
            chat_id,
            "😕 با این معیارها چیزی پیدا نکردم.\n"
            "معمولاً با کمی بازتر کردن بودجه یا محله جواب می‌گیریم.\n"
            "از «✏️ تغییر معیارها» استفاده کن، من کمکت می‌کنم.",
            reply_markup=cs_results_reply(),
        )
        return
    intro = f"{to_fa(len(pool))} فایل بررسی کردم و {to_fa(PICKS)} تا رو انتخاب کردم که به‌نظرم از همه به تو نزدیک‌ترن 👇"
    await _send_text(chat_id, (note + "\n" if note else "") + intro)
    await _cs_show_picks(chat_id, state)


async def _cs_show_picks(chat_id, state: UserState):
    picks = _pick_next(state)
    if not picks:
        await _send_text(
            chat_id,
            "فایل‌هایی که پیدا کرده بودم تموم شد 🙂\n"
            "بیا معیارها رو کمی تغییر بدیم تا گزینه‌های بیشتری ببینیم.",
            reply_markup=cs_results_reply(),
        )
        return
    for x, reasons in picks:
        state.cs_count += 1
        state.cs_seen.add(x["code"])
        _remember(state, x)
        await _typing(chat_id, 0.8)
        await _send_property(x, chat_id, header=f"⭐ *پیشنهاد {to_fa(state.cs_count)}*")
        if not reasons:
            reasons = ["⚖️ از نظر مجموع قیمت، متراژ و اطلاعات، انتخاب متعادلیه"]
        await _send_text(
            chat_id,
            "💡 *چرا این یکی؟*\n" + "\n".join(f"• {r}" for r in reasons),
            reply_markup=pick_kb(x["code"]),
        )
    tail = ("با دکمه‌های ❤️ و 👎 بهم بگو چی می‌پسندی؛ پیشنهادهای بعدی رو با سلیقه‌ی تو می‌چینم."
            if state.cs_count <= PICKS else
            "هرکدوم رو پسندیدی بگو؛ مشاور واقعی ما می‌تونه براش وقت بازدید هماهنگ کنه 📞")
    await _typing(chat_id, 0.6)
    await _send_text(chat_id, tail, reply_markup=cs_results_reply())


async def _handle_cs(chat_id, state: UserState, text: str):
    step = state.cs_step
    p = state.profile

    if step == "goal":
        m = {"🏡 برای سکونت خودم": "live", "📈 سرمایه‌گذاری": "invest", "🔑 اجاره / رهن": "rent"}
        if text in m:
            p["goal"] = m[text]
            await _cs_advance(chat_id, state)
            return
        pre, signals = smart_parse(text)
        if signals:
            p.update(pre)
            await _send_text(chat_id, "فهمیدم 👌")
            await _cs_advance(chat_id, state)
            return
        await _send_text(chat_id, "یکی از گزینه‌ها رو بزن، یا آزاد بنویس چی می‌خوای 🙂",
                         reply_markup=cs_goal_reply())
        return

    if step == "household":
        if text in HOUSEHOLD:
            key, target = HOUSEHOLD[text]
            p["household"] = key
            if target:
                p["space_target"] = target
            await _cs_advance(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً یکی از گزینه‌ها رو بزن 👇", reply_markup=cs_household_reply())
        return

    if step == "ptype":
        m = {"🏢 آپارتمان": "آپارتمان", "🏠 خانه ویلایی / حیاط‌دار": "خانه",
             "🤷 فرقی نداره": "any", "🏪 مغازه": "مغازه", "🌍 زمین": "زمین"}
        if text in m:
            p["ptype_pref"] = m[text]
            await _cs_advance(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً یکی از گزینه‌ها رو بزن 👇",
                         reply_markup=cs_ptype_reply(p.get("goal")))
        return

    if step == "budget":
        rental = p.get("goal") == "rent"
        n = parse_money(text, rental)
        if n is None or n < 1_000_000:
            await _send_text(chat_id, f"متوجه مبلغ نشدم 🤔\n\n{MONEY_HELP}",
                             reply_markup=cs_budget_reply(rental))
            return
        p["budget_max"] = n
        await _send_text(chat_id, f"باشه، تا سقف *{money_words(n)}* 👌")
        await _cs_advance(chat_id, state)
        return

    if step == "area":
        if text == SKIP_AREA:
            p["area_text"] = ""
        elif len(text) >= 2:
            p["area_text"] = esc(text)[:40]
        else:
            await _send_text(chat_id, "اسم محله رو کامل بنویس یا «فرقی نداره» رو بزن.",
                             reply_markup=cs_area_reply())
            return
        await _cs_advance(chat_id, state)
        return

    if step == "priority":
        if text in PRIORITY:
            p["priority"] = PRIORITY[text]
            await _cs_advance(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً یکی از گزینه‌ها رو بزن 👇", reply_markup=cs_priority_reply())
        return

    if step == "results":
        if text == CS_NEXT:
            await _cs_show_picks(chat_id, state)
            return
        if text == CS_EDIT:
            state.cs_step = "edit"
            await _send_text(chat_id, "کدوم رو عوض کنیم؟ 🔧\n\n" + "\n".join(_profile_lines(p)),
                             reply_markup=cs_edit_reply())
            return
        await _send_text(chat_id, "از دکمه‌های پایین استفاده کن 👇", reply_markup=cs_results_reply())
        return

    if step == "edit":
        if text == BTN_BACK:
            state.cs_step = "results"
            await _send_text(chat_id, "باشه 👍", reply_markup=cs_results_reply())
            return
        if text == "💰 تغییر بودجه":
            p["budget_max"] = None
        elif text == "📍 تغییر محله":
            p["area_text"] = None
        elif text == "🎯 تغییر اولویت":
            p["priority"] = None
        elif text == "🔄 از اول":
            await _cs_start(chat_id, state, intro=False)
            return
        else:
            await _send_text(chat_id, "لطفاً یکی از گزینه‌ها رو بزن 👇", reply_markup=cs_edit_reply())
            return
        await _cs_advance(chat_id, state)
        return


# =====================================================================
#                     جستجو با کد
# =====================================================================

async def _handle_search_code(chat_id, state: UserState, text: str):
    step = state.code_step

    if step == "waiting":
        raw = text.translate(_DIGITS).strip()
        m = re.search(r"(\d{3,})", raw)
        if not m:
            await _send_text(chat_id, "⚠️ کد آگهی فقط شامل عدد است. دوباره بفرست:",
                             reply_markup=_rk([[BTN_MENU]]))
            return
        code = m.group(1)
        await _send_text(chat_id, f"🔎 دارم آگهی با کد `{code}` رو پیدا می‌کنم...")
        await _typing(chat_id, 0.6)
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                _executor, fetch_property_by_code, code)
        except Exception as e:
            log("CODE", f"fetch failed: {e}")
            prop = None
        if not prop:
            await _send_text(
                chat_id,
                "😕 آگهی با این کد پیدا نشد.\n"
                "کد رو چک کن یا از «🔍 جستجوی دقیق» استفاده کن.",
                reply_markup=_rk([[M_SEARCH_CODE, M_SEARCH], [BTN_MENU]]))
            return
        state.code_prop = prop
        state.code_step = "found"
        _remember(state, prop)
        await _send_property(prop, chat_id, header="🔢 *آگهی موردنظر شما*")
        code_str = str(prop.get("code", "")).strip()
        await _send_text(
            chat_id,
            "💡 این آگهی رو پسندیدی؟ می‌تونی استوری هم بسازی.",
            reply_markup=code_result_kb(code_str))
        return

    if step == "found":
        # کد جدید بفرست
        raw = text.translate(_DIGITS).strip()
        m = re.search(r"(\d{3,})", raw)
        if m:
            state.code_step = "waiting"
            await _handle_search_code(chat_id, state, text)
            return
        code_str = str(state.code_prop.get("code", "")).strip()
        await _send_text(
            chat_id,
            "کد جدید بفرست یا از دکمه‌های زیر استفاده کن:",
            reply_markup=code_result_kb(code_str))
        return


# =====================================================================
#                     استوری‌ساز
# =====================================================================

async def _handle_story(chat_id, state: UserState, text: str):
    step = state.story_step

    if step == "waiting":
        raw = text.translate(_DIGITS).strip()
        code = None
        m = re.search(r"(\d{3,})", raw)
        if m:
            code = m.group(1)
        elif "melketabriz.com" in raw:
            m2 = re.search(r"/(\d{3,})", raw)
            if m2:
                code = m2.group(1)

        if not code:
            await _send_text(
                chat_id,
                "⚠️ کد یا لینک آگهی رو درست بفرست.\n"
                "مثلاً: `12345` یا لینک کامل آگهی",
                reply_markup=_rk([[BTN_MENU]]))
            return

        await _send_text(chat_id, f"🔎 دارم آگهی با کد `{code}` رو پیدا می‌کنم...")
        await _typing(chat_id, 0.5)
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                _executor, fetch_property_by_code, code)
        except Exception as e:
            log("STORY", f"fetch failed: {e}")
            prop = None

        if not prop:
            await _send_text(
                chat_id,
                "😕 آگهی پیدا نشد.\nکد رو چک کن یا از «🔍 جستجوی دقیق» استفاده کن.",
                reply_markup=_rk([[M_STORY], [BTN_MENU]]))
            return

        # ✅ ذخیره در همه‌ی منابع
        state.code_prop = prop
        state.story_step = "found"
        _remember(state, prop)

        # ارسال کامل آگهی مثل جستجو
        await _send_property(prop, chat_id, header="🔢 *آگهی موردنظر شما*")

        code_str = str(prop.get("code", "")).strip()
        await _send_text(
            chat_id,
            "💡 حالا می‌تونی استوری اینستاگرام از این آگهی بسازی، "
            "یا برای هماهنگی با مشاور اقدام کنی 👇",
            reply_markup=_kb([
                [("📸 ساخت استوری اینستاگرام", f"story_{code_str}")],
                [("❤️ خوشم اومد", f"like_{code_str}"),
                 ("👎 نه", f"dis_{code_str}")],
                [("📞 هماهنگی / اطلاعات بیشتر", f"adv_{code_str}")],
            ]))
        return

    if step == "found":
        # کد جدید
        raw = text.translate(_DIGITS).strip()
        m = re.search(r"(\d{3,})", raw)
        if m:
            state.story_step = "waiting"
            await _handle_story(chat_id, state, text)
            return
        await _send_text(
            chat_id,
            "کد آگهی دیگه‌ای بفرست یا از دکمه‌های زیر استفاده کن:",
            reply_markup=_rk([[M_STORY], [M_SEARCH_CODE], [BTN_MENU]]))
        return


# =====================================================================
#                     تحویل به مشاور
# =====================================================================

PHONE_RE = re.compile(r"0?9\d{9}")
HO_TIMES = ["📞 هر وقت زودتر", "🌅 صبح (۹ تا ۱۲)", "🌤 بعدازظهر (۱۲ تا ۱۷)", "🌙 عصر (۱۷ تا ۲۰)"]


async def _show_favorites(chat_id, state: UserState):
    if not state.liked:
        await _send_text(
            chat_id,
            f"هنوز چیزی ❤️ نکردی{_nm(state)} 🙂\nبا «{M_CS}» شروع کنیم؟",
            reply_markup=main_reply())
        return
    await _send_text(chat_id, f"⭐ *علاقه‌مندی‌های تو* ({to_fa(len(state.liked))} فایل)",
                     reply_markup=main_reply())
    for code, prop in list(state.liked.items())[-10:]:
        state.shown[code] = prop
        await _send_text(
            chat_id, format_property_bale(prop),
            reply_markup=_kb([
                [("📸 ساخت استوری", f"story_{code}")],
                [("📞 هماهنگی بازدید / تماس", f"adv_{code}")],
                [("🗑 حذف از لیست", f"rm_{code}")],
            ]))
        await asyncio.sleep(0.3)


async def _ho_start(chat_id, state: UserState, code: Optional[str] = None):
    state.focus_code = code
    state.ho_step = "time"
    prop = state.shown.get(code) if code else None
    if prop:
        head = (f"عالیه! برای «{esc(prop.get('title'))}» مشاور ما رو هماهنگ می‌کنم 🤝\n"
                "کِی براتون راحت‌تره تماس بگیرن؟")
    else:
        head = (f"خوشحال می‌شم یکی از مشاورهای واقعی ما باهات صحبت کنه{_nm(state)} 🤝\n"
                "کِی براتون راحت‌تره تماس بگیرن؟")
    await _send_text(chat_id, head, reply_markup=ho_time_reply())


async def _handle_handoff(chat_id, state: UserState, text: str):
    step = state.ho_step

    if step == "time":
        if text in HO_TIMES:
            state.ho_time = text
            if state.phone:
                state.ho_step = "phone_confirm"
                await _send_text(
                    chat_id, f"از همین شماره تماس بگیرن؟\n📞 `{to_fa(state.phone)}`",
                    reply_markup=ho_phone_confirm_reply())
            else:
                state.ho_step = "phone"
                await _send_text(chat_id, "📞 شماره‌ی تماست رو بفرست:\nمثلاً `09141234567`",
                                 reply_markup=_rk([[BTN_MENU]]))
            return
        await _send_text(chat_id, "لطفاً یکی از زمان‌ها رو بزن 👇", reply_markup=ho_time_reply())
        return

    if step == "phone_confirm":
        if text == "✅ بله، همین شماره":
            await _ho_submit(chat_id, state)
            return
        if text == "✏️ شماره‌ی دیگه":
            state.ho_step = "phone"
            await _send_text(chat_id, "📞 شماره‌ی جدید رو بفرست:", reply_markup=_rk([[BTN_MENU]]))
            return
        await _send_text(chat_id, "لطفاً یکی از گزینه‌ها رو بزن 👇", reply_markup=ho_phone_confirm_reply())
        return

    if step == "phone":
        phone = text.translate(_DIGITS).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await _send_text(chat_id, "⚠️ شماره رو درست بفرست، مثلاً `09141234567`")
            return
        state.phone = phone
        await _ho_submit(chat_id, state)
        return


async def _ho_submit(chat_id, state: UserState):
    prop = state.shown.get(state.focus_code) if state.focus_code else None
    p = state.profile or {}
    lead = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": state.name, "phone": state.phone, "time": state.ho_time,
        "profile": {k: v for k, v in p.items()},
        "focus": ({"code": prop.get("code"), "title": prop.get("title"),
                   "link": prop.get("full_link")} if prop else None),
        "liked": [{"code": c, "title": v.get("title"), "link": v.get("full_link")}
                  for c, v in state.liked.items()],
        "disliked_count": len(state.disliked),
        "prefs": {k: v for k, v in state.prefs.items()},
    }
    _save_lead(lead)

    lines = [
        "🔔 *درخواست مشاوره‌ی جدید*", DIV,
        f"👤 نام: {esc(state.name) or 'نامشخص'}",
        f"📞 تلفن: `{state.phone}`",
        f"🕒 زمان مناسب: {state.ho_time}",
    ]
    if prop:
        lines.append(f"📌 آگهی مدنظر: {esc(prop.get('title'))} | کد `{prop.get('code')}`")
        if prop.get("full_link"):
            lines.append(f"🔗 [لینک آگهی]({prop['full_link']})")
    plines = _profile_lines(p)
    if plines:
        lines += [DIV, "🧾 *نیاز مشتری:*"] + plines
    if state.liked:
        lines += [DIV, "❤️ *پسندیده‌ها:*"]
        for c, v in list(state.liked.items())[-6:]:
            lines.append(f"• {esc(v.get('title'))} | کد `{c}`")
    if state.disliked:
        lines.append(f"👎 ردشده‌ها: {to_fa(len(state.disliked))} مورد")
    ok = await _notify_admins("\n".join(lines))

    msg = (f"✅ *درخواستت ثبت شد{_nm(state)}!*\n{DIV}\n"
           f"🕒 زمان ترجیحی: {state.ho_time}\n")
    if ok:
        msg += "📄 خلاصه‌ی گفتگومون رو هم برای مشاور فرستادم؛ لازم نیست از اول توضیح بدی 🤝\n"
    msg += "مشاور ما به‌زودی باهات تماس می‌گیره. 🙏"
    await _send_text(chat_id, msg, reply_markup=main_reply())
    state.ho_step = "idle"
    state.focus_code = None


# =====================================================================
#                       بودجه‌سنج
# =====================================================================

def _probe_sync(budget: int) -> list:
    f = {
        "tradeTypeName": "فروش", "buildingTypeName": "مسکونی",
        "inputs[totalPrice][gte]": int(budget * 0.7),
        "inputs[totalPrice][lte]": int(budget),
    }
    items = []
    for page in range(1, 4):
        r = fetch_properties(f, page=page, limit=FETCH_LIMIT)
        if not r.get("status"):
            break
        lst = r.get("list", [])
        if not lst:
            break
        items += [parse_property(x) for x in lst]
        if len(lst) < FETCH_LIMIT:
            break
    return items


def _probe_text(items: list, budget: int) -> str:
    groups = {}
    for it in items:
        groups.setdefault(it.get("area") or "نامشخص", []).append(it)
    rows = []
    for area, lst in groups.items():
        sps = [s for s in (_to_float(x.get("space")) for x in lst) if s]
        pp = [m for m in (_metric(x, False) for x in lst) if m]
        rows.append((len(lst), area,
                     statistics.median(sps) if sps else None,
                     statistics.median(pp) if pp else None))
    rows.sort(key=lambda r: r[0], reverse=True)
    lines = [f"💰 با *{money_words(budget)}* تو این محله‌ها بیشترین انتخاب رو داری:\n{DIV}"]
    for cnt, area, sp, ppm in rows[:6]:
        extra = []
        if sp:
            extra.append(f"معمولاً حدود {to_fa(int(sp))} متر")
        if ppm:
            extra.append(f"هر متر حدود {money_words(int(round(ppm, -5)))}")
        lines.append(f"📍 *{esc(area)}* — {to_fa(cnt)} فایل" +
                     (f"\n   ↳ {' | '.join(extra)}" if extra else ""))
    lines.append(f"{DIV}\nℹ️ این آمار از روی فایل‌های فعال همین الان سایته (نه کل بازار) "
                 "و بازه‌ی قیمتی ۷۰٪ تا ۱۰۰٪ بودجه‌ت رو دیده.")
    return "\n".join(lines)


async def _handle_probe(chat_id, state: UserState, text: str):
    if state.probe_step == "budget":
        n = parse_money(text)
        if n is None or n < 100_000_000:
            await _send_text(chat_id, f"متوجه مبلغ نشدم 🤔\n\n{MONEY_HELP}",
                             reply_markup=probe_money_reply())
            return
        await _send_text(chat_id, f"باشه، بذار ببینم با *{money_words(n)}* چی گیرت میاد... 🔎")
        await _typing(chat_id, 0.8)
        try:
            items = await asyncio.get_event_loop().run_in_executor(_executor, _probe_sync, n)
        except Exception as e:
            log("PROBE", f"failed: {e}")
            items = []
        if not items:
            await _send_text(chat_id, "😕 تو این بازه فایلی پیدا نکردم. یه مبلغ دیگه امتحان کن.",
                             reply_markup=probe_money_reply())
            return
        state.probe_budget = n
        state.probe_step = "done"
        await _send_text(chat_id, _probe_text(items, n), reply_markup=probe_done_reply())
        await _send_text(chat_id, "اگه خواستی، با همین بودجه دقیق‌تر راهنماییت کنم 😊")


# =====================================================================
#                           HANDLERS
# =====================================================================

WIZARD_TOTAL = 5


def _space_presets(state):
    return SPACE_LAND if state.ptype in LAND_TYPES else SPACE_HOME


def _price_presets(state):
    return PRICE_RENT if is_rental(state) else PRICE_SALE


async def _ask_trade(chat_id, state):
    state.step = "trade"
    await _send_text(
        chat_id,
        f"{BRAND}\n{progress(1, WIZARD_TOTAL)}\n{DIV}\n🏷 *نوع معامله* رو انتخاب کن:",
        reply_markup=trade_reply())


async def _ask_category(chat_id, state):
    state.step = "category"
    await _send_text(
        chat_id, f"{progress(2, WIZARD_TOTAL)}\n{DIV}\n✅ {state.trade}\n\n🏢 *کاربری ملک* چیه؟",
        reply_markup=category_reply())


async def _ask_ptype(chat_id, state):
    state.step = "ptype"
    await _send_text(
        chat_id, f"{progress(3, WIZARD_TOTAL)}\n{DIV}\n✅ {state.category}\n\n🏠 *نوع ملک* رو انتخاب کن:",
        reply_markup=ptype_reply(state.category or "مسکونی"))


async def _ask_space(chat_id, state):
    state.step = "space"
    await _send_text(
        chat_id,
        f"{progress(4, WIZARD_TOTAL)}\n{DIV}\n📐 *متراژ* مدنظرت کدومه؟\n"
        "یکی از بازه‌ها رو بزن یا «بازه دلخواه» رو انتخاب کن 👇",
        reply_markup=preset_reply(_space_presets(state)))


async def _ask_price(chat_id, state):
    state.step = "price"
    label = "ودیعه" if is_rental(state) else "قیمت"
    await _send_text(
        chat_id,
        f"{progress(5, WIZARD_TOTAL)}\n{DIV}\n💰 *بازه {label}* چقدره؟\n"
        "یکی از بازه‌ها رو بزن یا «بازه دلخواه» رو انتخاب کن 👇",
        reply_markup=preset_reply(_price_presets(state)))


async def _ask_summary(chat_id, state):
    state.step = "summary"
    await _send_text(chat_id, summary_text(state), reply_markup=summary_reply())


async def handle_start(message, greeting_only=False):
    user_id = message.from_user.id
    state = get_state(user_id)
    state.reset_forms()
    fn = getattr(message.from_user, "first_name", None)
    if fn and not state.name:
        state.name = esc(fn)[:30]
    await _send_text(
        message.chat_id,
        f"{BRAND}\n{DIV}\n"
        f"{_greeting()}{_nm(state)} 👋\n"
        f"من *{ADVISOR}* هستم.\n\n"
        "فیلتر خشک نمی‌زنم؛ اول می‌شنوم دنبال چی هستی، بعد بین فایل‌ها "
        f"فقط {to_fa(PICKS)} تا بهترین رو با دلیلش بهت نشون می‌دم. 🎯\n\n"
        "🔢 اگه کد آگهی داری، با «جستجو با کد» سریع پیداش کن.\n"
        "📸 و با «ساخت استوری» می‌تونی از هر آگهی یه استوری خوشگل برای اینستاگرام بسازی.\n\n"
        f"👈 «{M_CS}» رو بزن، یا همین‌جا آزاد بنویس، مثلاً:\n"
        "`آپارتمان ۱۲۰ متری تا ۴ میلیارد نزدیک باغمیشه`\n"
        f"{DIV}",
        reply_markup=main_reply(),
    )


GREETING_WORDS = ("سلام", "درود", "hi", "hello", "hey", "وقت بخیر", "صبح بخیر", "شب بخیر")


async def handle_message(msg):
    text = (msg.text or "").strip()
    user_id = msg.from_user.id
    chat_id = msg.chat_id
    state = get_state(user_id)

    if not state.name:
        fn = getattr(msg.from_user, "first_name", None)
        if fn:
            state.name = esc(fn)[:30]

    if text == "/start":
        await handle_start(msg)
        return
    if text == "/cancel":
        if state.send_active:
            state.send_cancel = True
        state.reset_forms()
        await _send_text(chat_id, "✅ لغو شد.", reply_markup=main_reply())
        return

    # منوی اصلی
    if text == M_CS:
        await _cs_start(chat_id, state)
        return
    if text in (M_SEARCH, "🔍 جستجوی جدید"):
        state.reset_forms()
        await _ask_trade(chat_id, state)
        return
    if text == M_SEARCH_CODE:
        state.reset_forms()
        state.code_step = "waiting"
        await _send_text(
            chat_id,
            f"🔢 *جستجو با کد آگهی*\n{DIV}\n"
            "کد آگهی رو که از سایت یا مشاور گرفتید، برام بفرست:\n"
            "مثلاً: `12345`",
            reply_markup=_rk([[BTN_MENU]]))
        return
    if text == M_STORY:
        state.reset_forms()
        state.story_step = "waiting"
        await _send_text(
            chat_id,
            f"📸 *استوری‌ساز ملک تبریز*\n{DIV}\n"
            "کد آگهی یا لینک آگهی رو بفرست تا برات یه استوری خوشگل و آماده‌ی انتشار بسازم.\n"
            "مثلاً: `12345` یا لینک کامل آگهی",
            reply_markup=_rk([[BTN_MENU]]))
        return
    if text == M_BUDGET:
        state.reset_forms()
        state.probe_step = "budget"
        await _send_text(
            chat_id,
            f"بودجه‌ت چقدره{_nm(state)}؟ 💰\n"
            "بهت می‌گم با اون پول تو کدوم محله‌ها چه چیزی گیرت میاد.\n\n" + MONEY_HELP,
            reply_markup=probe_money_reply())
        return
    if text == M_SALE:
        state.reset_forms()
        await _sale_ask(chat_id, state, "ptype")
        return
    if text == M_FAV:
        await _show_favorites(chat_id, state)
        return
    if text == M_SUPPORT:
        state.reset_forms()
        await _ho_start(chat_id, state, None)
        return
    if text == BTN_MENU:
        state.clear_send()
        state.reset_forms()
        await _send_text(chat_id, f"{BRAND}\n{DIV}\nچه کمکی از دستم برمیاد{_nm(state)}؟ 😊",
                         reply_markup=main_reply())
        return
    if text == "🛑 لغو ارسال":
        if state.send_active:
            state.send_cancel = True
            await _send_text(chat_id, "🛑 در حال توقف ارسال...", reply_markup=main_reply())
        else:
            await _send_text(chat_id, "ارسالی در جریان نیست.", reply_markup=main_reply())
        return
    if text == BTN_CANCEL_SALE:
        state.reset_forms()
        await _send_text(chat_id, "✅ ثبت فایل لغو شد.", reply_markup=main_reply())
        return

    # جریان‌های فعال
    if state.code_step != "idle":
        await _handle_search_code(chat_id, state, text)
        return
    if state.story_step != "idle":
        await _handle_story(chat_id, state, text)
        return
    if state.ho_step != "idle":
        await _handle_handoff(chat_id, state, text)
        return
    if state.probe_step == "budget":
        await _handle_probe(chat_id, state, text)
        return
    if state.probe_step == "done":
        if text == CS_FROM_PROBE:
            await _cs_start(chat_id, state, prefill={"budget_max": state.probe_budget})
            return
        state.probe_step = "idle"
    if state.sale_step != "idle":
        await _handle_sale(chat_id, state, text)
        return
    if state.cs_step != "idle":
        await _handle_cs(chat_id, state, text)
        return
    if state.step != "idle":
        await _handle_wizard(chat_id, user_id, state, text)
        return

    # تایپ آزاد
    if any(w in text.lower() for w in GREETING_WORDS) and len(text) < 25:
        await handle_start(msg)
        return
    pre, signals = smart_parse(text)
    if signals:
        await _send_text(chat_id, f"متوجه شدم{_nm(state)} 👌 بذار چند تا چیز رو هم بپرسم تا دقیق‌تر بشه.")
        await _cs_start(chat_id, state, prefill=pre, intro=False)
        return
    await _send_text(
        chat_id,
        "دقیق متوجه نشدم 🤔\nمی‌تونی آزاد بنویسی چی می‌خوای "
        "(مثلاً `آپارتمان ۱۰۰ متری تا ۳ میلیارد`) یا از منو یکی رو انتخاب کنی 👇",
        reply_markup=main_reply())


async def _handle_wizard(chat_id, user_id, state: UserState, text: str):
    step = state.step

    if step == "trade":
        if text == "⬅️ برگشت به منو":
            state.step = "idle"
            await _send_text(chat_id, "🏠 منوی اصلی", reply_markup=main_reply())
            return
        mapping = {"🏷 فروش": "فروش", "🛒 خرید": "خرید", "🔑 رهن/اجاره": "رهن و اجاره"}
        if text in mapping:
            state.trade = mapping[text]
            await _ask_category(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=trade_reply())
        return

    if step == "category":
        if text == BTN_BACK:
            await _ask_trade(chat_id, state)
            return
        mapping = {
            "🏢 مسکونی": "مسکونی", "🏡 ویلا/باغ": "باغ و ویلا",
            "🏪 تجاری": "تجاری و خدماتی", "🏭 صنعتی": "صنعتی",
            "🌾 کشاورزی": "مزروعی و کشاورزی", "🐄 دامداری": "دامداری و شیلات",
        }
        if text in mapping:
            state.category = mapping[text]
            await _ask_ptype(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=category_reply())
        return

    if step == "ptype":
        if text == BTN_BACK:
            await _ask_category(chat_id, state)
            return
        if text in _PTYPE_MAP.get(state.category or "", []):
            state.ptype = text
            await _ask_space(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇",
                         reply_markup=ptype_reply(state.category or "مسکونی"))
        return

    if step == "space":
        if text == BTN_BACK:
            await _ask_ptype(chat_id, state)
            return
        if text == BTN_ANY:
            state.space_min = state.space_max = None
            await _ask_price(chat_id, state)
            return
        presets = dict(_space_presets(state))
        if text in presets:
            state.space_min, state.space_max = presets[text]
            await _ask_price(chat_id, state)
            return
        if text == BTN_CUSTOM:
            state.step = "space_min"
            await _send_text(
                chat_id,
                "📐 *حداقل متراژ* چقدر باشه؟\nعدد بنویس (مثلاً `90`) یا از دکمه‌ها انتخاب کن 👇",
                reply_markup=custom_space_reply())
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇",
                         reply_markup=preset_reply(_space_presets(state)))
        return

    if step == "space_min":
        if text == BTN_BACK:
            await _ask_space(chat_id, state)
            return
        if text == BTN_ANY:
            state.space_min = None
        else:
            n = _parse_int(text)
            if n is None or n <= 0:
                await _send_text(chat_id, "⚠️ فقط عدد بفرست، مثلاً `90`",
                                 reply_markup=custom_space_reply())
                return
            state.space_min = n
        state.step = "space_max"
        got = f"✅ حداقل: *{to_fa(state.space_min)}* متر\n\n" if state.space_min else ""
        await _send_text(chat_id, f"{got}📐 *حداکثر متراژ* چقدر باشه؟",
                         reply_markup=custom_space_reply())
        return

    if step == "space_max":
        if text == BTN_BACK:
            state.step = "space_min"
            await _send_text(chat_id, "📐 حداقل متراژ؟", reply_markup=custom_space_reply())
            return
        if text == BTN_ANY:
            state.space_max = None
        else:
            n = _parse_int(text)
            if n is None or n <= 0:
                await _send_text(chat_id, "⚠️ فقط عدد بفرست، مثلاً `150`",
                                 reply_markup=custom_space_reply())
                return
            if state.space_min and n < state.space_min:
                await _send_text(
                    chat_id, f"⚠️ حداکثر نمی‌تونه از حداقل ({to_fa(state.space_min)}) کمتر باشه.",
                    reply_markup=custom_space_reply())
                return
            state.space_max = n
        await _ask_price(chat_id, state)
        return

    if step == "price":
        if text == BTN_BACK:
            await _ask_space(chat_id, state)
            return
        if text == BTN_ANY:
            state.price_min = state.price_max = None
            await _ask_summary(chat_id, state)
            return
        presets = dict(_price_presets(state))
        if text in presets:
            state.price_min, state.price_max = presets[text]
            await _ask_summary(chat_id, state)
            return
        if text == BTN_CUSTOM:
            state.step = "price_min"
            label = "ودیعه" if is_rental(state) else "قیمت"
            await _send_text(chat_id, f"💰 *حداقل {label}* چقدر باشه؟\n\n{MONEY_HELP}",
                             reply_markup=custom_money_reply(is_rental(state)))
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇",
                         reply_markup=preset_reply(_price_presets(state)))
        return

    if step == "price_min":
        rental = is_rental(state)
        if text == BTN_BACK:
            await _ask_price(chat_id, state)
            return
        if text == BTN_ANY:
            state.price_min = None
            got = ""
        else:
            n = parse_money(text, rental)
            if n is None:
                await _send_text(chat_id, f"⚠️ متوجه نشدم 🤔\n\n{MONEY_HELP}",
                                 reply_markup=custom_money_reply(rental))
                return
            state.price_min = n
            got = f"✅ حداقل: *{money_words(n)}*\n\n"
        state.step = "price_max"
        await _send_text(chat_id, f"{got}💰 *حداکثر* چقدر باشه؟",
                         reply_markup=custom_money_reply(rental))
        return

    if step == "price_max":
        rental = is_rental(state)
        if text == BTN_BACK:
            state.step = "price_min"
            await _send_text(chat_id, "💰 حداقل چقدر باشه؟", reply_markup=custom_money_reply(rental))
            return
        if text == BTN_ANY:
            state.price_max = None
        else:
            n = parse_money(text, rental)
            if n is None:
                await _send_text(chat_id, f"⚠️ متوجه نشدم 🤔\n\n{MONEY_HELP}",
                                 reply_markup=custom_money_reply(rental))
                return
            if state.price_min and n < state.price_min:
                await _send_text(
                    chat_id,
                    f"⚠️ حداکثر ({money_words(n)}) از حداقل ({money_words(state.price_min)}) "
                    "کمتره. دوباره بنویس.",
                    reply_markup=custom_money_reply(rental))
                return
            state.price_max = n
        await _ask_summary(chat_id, state)
        return

    if step == "summary":
        if text == BTN_BACK:
            await _ask_price(chat_id, state)
            return
        if text == "🔄 از اول":
            state.reset_forms()
            await _ask_trade(chat_id, state)
            return
        if text == "🚀 شروع جستجو":
            await _do_search(user_id, chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=summary_reply())
        return


# ==================== SALE FORM ====================

def sale_flow(state: UserState) -> list:
    if state.sale_ptype == "زمین":
        core = ["ptype", "region", "area", "price", "phone"]
    else:
        core = ["ptype", "region", "area", "rooms", "floor", "year",
                "parking", "elevator", "price", "phone"]
    return core + ["summary"]


async def _sale_ask(chat_id, state, step):
    state.sale_step = step
    flow = sale_flow(state)
    total = len(flow) - 1
    if step == "summary":
        await _send_text(chat_id, build_sale_summary(state), reply_markup=sale_summary_reply())
        return
    head = f"🏷 *ثبت فایل فروش*\n{progress(flow.index(step) + 1, total)}\n{DIV}\n"
    prompts = {
        "ptype": ("🏢 *نوع ملک* چیه؟", sale_ptype_reply()),
        "region": ("📍 *منطقه یا محله* رو بنویس\nمثلاً: `باغمیشه`", sale_cancel_reply()),
        "area": ("📐 *متراژ* چقدره؟\nفقط عدد، مثلاً: `120`", sale_cancel_reply()),
        "rooms": ("🛏 *چند اتاق* داره؟", sale_rooms_reply()),
        "floor": ("🏗 در *چه طبقه‌ایه*؟", sale_floor_reply()),
        "year": ("📅 *سال ساخت*؟\nمثلاً: `1400`", sale_cancel_reply()),
        "parking": ("🚗 *پارکینگ* داره؟", sale_yes_no_reply()),
        "elevator": ("🛗 *آسانسور* داره؟", sale_yes_no_reply()),
        "price": (f"💰 *قیمت کل* چقدره؟\nاز دکمه‌ها انتخاب کن یا بنویس 👇\n\n{MONEY_HELP}",
                  sale_price_reply()),
        "phone": ("📞 *شماره تماس*؟\nمثلاً: `09141234567`", sale_cancel_reply()),
    }
    text, kb = prompts[step]
    await _send_text(chat_id, head + text, reply_markup=kb)


async def _sale_next(chat_id, state):
    flow = sale_flow(state)
    await _sale_ask(chat_id, state, flow[flow.index(state.sale_step) + 1])


async def _handle_sale(chat_id, state, text):
    step = state.sale_step

    if step == "ptype":
        mapping = {"🏢 آپارتمان": "آپارتمان", "🏡 ویلا": "ویلا",
                   "🏠 خانه": "خانه", "🌍 زمین": "زمین", "🏪 مغازه": "مغازه"}
        if text in mapping:
            state.sale_ptype = mapping[text]
            await _sale_next(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=sale_ptype_reply())
        return

    if step == "region":
        if len(text) < 2:
            await _send_text(chat_id, "⚠️ اسم منطقه رو کامل بنویس.")
            return
        state.sale_region = text
        await _sale_next(chat_id, state)
        return

    if step == "area":
        n = _parse_int(text)
        if n is None or n < 10:
            await _send_text(chat_id, "⚠️ متراژ رو درست بفرست، مثلاً `120`")
            return
        state.sale_area = str(n)
        await _sale_next(chat_id, state)
        return

    if step == "rooms":
        if text in ["بدون اتاق", "۱ اتاق", "۲ اتاق", "۳ اتاق", "۴ اتاق", "۵+ اتاق"]:
            state.sale_rooms = text
            await _sale_next(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=sale_rooms_reply())
        return

    if step == "floor":
        if text in ["همکف", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸+"]:
            state.sale_floor = text
            await _sale_next(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=sale_floor_reply())
        return

    if step == "year":
        n = _parse_int(text)
        if n is None or not (1300 <= n <= 1500):
            await _send_text(chat_id, "⚠️ سال ساخت رو درست بفرست، مثلاً `1400`")
            return
        state.sale_year = str(n)
        await _sale_next(chat_id, state)
        return

    if step in ("parking", "elevator"):
        if text in ["✅ دارد", "❌ ندارد"]:
            value = "دارد" if "✅" in text else "ندارد"
            if step == "parking":
                state.sale_parking = value
            else:
                state.sale_elevator = value
            await _sale_next(chat_id, state)
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=sale_yes_no_reply())
        return

    if step == "price":
        n = parse_money(text)
        if n is None or n < 1_000_000:
            await _send_text(chat_id, f"⚠️ متوجه قیمت نشدم 🤔\n\n{MONEY_HELP}",
                             reply_markup=sale_price_reply())
            return
        state.sale_price_value = n
        state.sale_price = money_words(n)
        await _send_text(chat_id, f"✅ قیمت ثبت شد: *{state.sale_price}*")
        await _sale_next(chat_id, state)
        return

    if step == "phone":
        phone = text.translate(_DIGITS).replace(" ", "").replace("-", "")
        if not PHONE_RE.fullmatch(phone):
            await _send_text(chat_id, "⚠️ شماره رو درست بفرست، مثلاً `09141234567`")
            return
        state.sale_phone = phone
        await _sale_next(chat_id, state)
        return

    if step == "summary":
        if text == "✅ تایید و ثبت":
            ref = f"S{int(time.time()) % 100000}"
            _save_lead({
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "type": "sale", "ref": ref,
                "name": state.name, "phone": state.sale_phone,
                "ptype": state.sale_ptype, "region": state.sale_region,
                "area": state.sale_area, "rooms": state.sale_rooms,
                "floor": state.sale_floor, "year": state.sale_year,
                "parking": state.sale_parking, "elevator": state.sale_elevator,
                "price": state.sale_price_value,
            })
            await _notify_admins(
                f"🏷 *فایل فروش جدید* `{ref}`\n👤 {esc(state.name) or 'نامشخص'}\n{DIV}\n"
                + build_sale_summary(state).split(DIV, 1)[-1].replace("تایید می‌کنی؟", "").strip())
            await _send_text(
                chat_id,
                f"🎉 *فایل شما ثبت شد!*\n{DIV}\n🔖 کد پیگیری: `{ref}`\n"
                "کارشناسان ما به‌زودی باهات تماس می‌گیرن. 🙏",
                reply_markup=main_reply())
            state.reset_forms()
            return
        if text == "❌ لغو ثبت":
            state.reset_forms()
            await _send_text(chat_id, "✅ ثبت فایل لغو شد.", reply_markup=main_reply())
            return
        await _send_text(chat_id, "لطفاً از دکمه‌ها استفاده کن 👇", reply_markup=sale_summary_reply())
        return


# ==================== SEARCH EXEC ====================

async def _do_search(user_id, chat_id, state):
    if state.send_active:
        await _send_text(chat_id, "⏳ ارسال قبلی هنوز در جریانه...")
        return
    state.clear_send()
    state.send_filters = build_api_params(state)
    state.send_page = 1
    state.send_buffer = []
    await _send_text(chat_id, "🔎 دارم دنبال بهترین فایل‌ها می‌گردم...", reply_markup=sending_reply())
    try:
        total = await asyncio.get_event_loop().run_in_executor(
            _executor, count_properties, state.send_filters)
        state.send_total = total
    except Exception as e:
        log("SEARCH", f"count failed: {e}")
        state.send_total = -1
    if state.send_total > 0:
        await _send_text(
            chat_id,
            f"🎯 *{to_fa(state.send_total)} آگهی* پیدا کردم!\n{DIV}\n"
            f"📤 هر بار {to_fa(BATCH_SIZE)} تا می‌فرستم.\n"
            "هر وقت خواستی «🛑 لغو ارسال» رو بزن.",
            reply_markup=sending_reply())
    else:
        await _send_text(
            chat_id,
            "😕 چیزی با این مشخصات پیدا نشد.\nبازه‌ی قیمت یا متراژ رو بازتر کن و دوباره امتحان کن.",
            reply_markup=after_search_reply())
        return
    asyncio.create_task(_run_send_session(user_id, chat_id))


# ==================== CALLBACKS ====================

async def _set_markup(call, markup):
    try:
        await client.edit_message_reply_markup(
            call.message.chat.id, call.message.message_id, reply_markup=markup)
    except Exception:
        pass


async def cb_like(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("like_"):].strip()
    prop = state.shown.get(code)
    if not prop and state.code_prop and str(state.code_prop.get("code", "")).strip() == code:
        prop = state.code_prop
    if not prop:
        # تلاش آخر: از API بگیر
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                _executor, fetch_property_by_code, code)
        except Exception:
            prop = None
        if prop:
            _remember(state, prop)
    if not prop:
        await client.answer_callback_query(call.id, text="این آگهی دیگه تو حافظه‌م نیست")
        return
    state.liked[code] = prop
    state.disliked.discard(code)
    area = prop.get("area") or ""
    la = state.prefs.setdefault("liked_areas", {})
    if area:
        la[area] = la.get(area, 0) + 1
    sp = _to_float(prop.get("space"))
    if sp:
        state.prefs.setdefault("liked_spaces", []).append(sp)
    await client.answer_callback_query(call.id, text="❤️ ذخیره شد")
    await _set_markup(call, liked_kb(code))
    note = []
    if area:
        note.append(f"محله‌ی {esc(area)}")
    if sp:
        note.append(f"متراژ حدود {to_fa(int(sp))}")
    await _typing(chat_id, 0.5)
    await _send_text(
        chat_id,
        f"خوشحالم که پسندیدی{_nm(state)} 😊\n"
        + (f"یادداشت کردم که {' و '.join(note)} برات جالبه؛ پیشنهادهای بعدی رو با همین سلیقه می‌چینم.\n"
           if note else "")
        + "اگه می‌خوای ببینیش، «📞 هماهنگی» رو بزن تا مشاور واقعی وقت بازدید رو هماهنگ کنه.\n"
        + "می‌تونی با «📸 ساخت استوری» هم براش استوری اینستاگرام بسازی.")


async def cb_dislike(call):
    state = get_state(call.from_user.id)
    code = call.data[len("dis_"):].strip()
    if code not in state.shown and not (
        state.code_prop and str(state.code_prop.get("code", "")).strip() == code
    ):
        await client.answer_callback_query(call.id, text="این آگهی دیگه تو حافظه‌م نیست")
        return
    await client.answer_callback_query(call.id, text="👎")
    await _set_markup(call, dislike_reason_kb(code))
    await _send_text(call.message.chat.id,
                     "مشکلش چیه؟ یکی رو بزن تا دفعه‌ی بعد دقیق‌تر باشم 🙏")


async def cb_dislike_reason(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    kind = call.data[2]
    code = call.data[4:].strip()
    prop = state.shown.get(code)
    if not prop and state.code_prop and str(state.code_prop.get("code", "")).strip() == code:
        prop = state.code_prop
    if not prop:
        await client.answer_callback_query(call.id, text="این آگهی دیگه تو حافظه‌م نیست")
        return
    state.disliked.add(code)
    state.liked.pop(code, None)
    rental = (state.profile or {}).get("goal") == "rent"
    price = _main_price(prop, rental)
    sp = _to_float(prop.get("space"))
    area = prop.get("area") or ""
    prefs = state.prefs
    if kind == "1":
        if price:
            prefs["max_price"] = int(price * 0.95)
        prefs["value_boost"] = prefs.get("value_boost", 0) + 0.5
        reply = "حله، از این به بعد گزینه‌های ارزون‌تر رو بالاتر می‌ذارم 💸"
    elif kind == "2":
        if sp:
            prefs["min_space"] = int(sp + 8)
        reply = "حله، فایل‌های بزرگ‌تر رو ترجیح می‌دم 📐"
    elif kind == "3":
        if area:
            ba = prefs.setdefault("bad_areas", {})
            ba[area] = ba.get(area, 0) + 1
        reply = f"حله، محله‌ی {esc(area) or 'این'} رو کمتر پیشنهاد می‌دم 📍"
    else:
        prefs["photo_boost"] = True
        reply = "حله، فایل‌های کامل‌تر و عکس‌دار رو ترجیح می‌دم 🖼"
    await client.answer_callback_query(call.id, text="👍")
    await _set_markup(call, None)
    await _send_text(chat_id, reply + "\nبرای دیدن پیشنهادهای جدید، «" + CS_NEXT + "» رو بزن.")


async def cb_advisor(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("adv_"):].strip()
    await client.answer_callback_query(call.id, text="📞")
    # اطمینان از اینکه prop در shown هست
    if code not in state.shown:
        if state.code_prop and str(state.code_prop.get("code", "")).strip() == code:
            _remember(state, state.code_prop)
        elif code in state.liked:
            _remember(state, state.liked[code])
    state.reset_forms()
    # بازگرداندن prop به shown چون reset_forms آن را پاک نمی‌کند (در _KEEP هست)
    await _ho_start(chat_id, state, code)


async def cb_remove(call):
    state = get_state(call.from_user.id)
    code = call.data[len("rm_"):]
    state.liked.pop(code, None)
    await client.answer_callback_query(call.id, text="حذف شد 🗑")
    await _set_markup(call, None)


async def cb_story(call):
    uid, chat_id = call.from_user.id, call.message.chat.id
    state = get_state(uid)
    code = call.data[len("story_"):].strip()

    # 🔎 جستجو در همه‌ی منابع ممکن
    prop = None
    if code and code in state.shown:
        prop = state.shown[code]
    if prop is None and state.code_prop:
        if str(state.code_prop.get("code", "")).strip() == code:
            prop = state.code_prop
    if prop is None and code and code in state.liked:
        prop = state.liked[code]

    # اگر هنوز پیدا نشد، یک بار دیگر از API بگیر
    if prop is None and code:
        try:
            prop = await asyncio.get_event_loop().run_in_executor(
                _executor, fetch_property_by_code, code)
        except Exception as e:
            log("STORY", f"re-fetch failed: {e}")
            prop = None
        if prop:
            _remember(state, prop)

    if not prop:
        await client.answer_callback_query(call.id, text="آگهی پیدا نشد")
        await _send_text(
            chat_id,
            "😕 نتونستم آگهی رو پیدا کنم.\n"
            "کد آگهی رو دوباره بفرست:",
            reply_markup=_rk([[M_STORY], [BTN_MENU]]))
        state.story_step = "waiting"
        return

    await client.answer_callback_query(call.id, text="📸")
    await create_story_for_property(client, chat_id, state, prop, _send_text, _typing)


async def handle_continue_yes(call):
    user_id = call.from_user.id
    await client.answer_callback_query(call.id, text="👍")
    await _set_markup(call, None)
    asyncio.create_task(_run_send_session(user_id, call.message.chat.id))


async def handle_continue_no(call):
    user_id = call.from_user.id
    state = get_state(user_id)
    state.send_cancel = True
    await client.answer_callback_query(call.id, text="باشه")
    await _set_markup(call, None)
    await _finalize_send(user_id, call.message.chat.id)


CALLBACK_HANDLERS = [
    (lambda d: d == "continue_yes", handle_continue_yes),
    (lambda d: d == "continue_no", handle_continue_no),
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
                log("CB", f"error {data}: {e}")
                try:
                    await client.answer_callback_query(call.id, text="خطا")
                except Exception:
                    pass
            return
    await client.answer_callback_query(call.id, text="دستور ناشناخته")


async def handle_update(update: Update):
    if update.message:
        await handle_message(update.message)
    elif update.callback_query:
        await handle_callback(update.callback_query)


# ==================== RUN ====================

async def _check_network():
    import socket
    from urllib.parse import urlparse
    try:
        host = urlparse(API_BASE_URL).hostname or "tapi.bale.ai"
        print(f"[NET] resolving {host}...")
        ip = socket.gethostbyname(host)
        print(f"[NET] ✅ {host} → {ip}")
        return True
    except socket.gaierror as e:
        print(f"[NET] ❌ DNS resolve failed: {e}")
        print("[NET] 💡 VPN روشن کن یا DNS را به 8.8.8.8 تغییر بده")
        return False
    except Exception as e:
        print(f"[NET] ❌ network check error: {e}")
        return False


async def _poll_loop():
    offset = 0
    error_count = 0
    last_network_ok = True

    while True:
        try:
            if error_count >= 3 and not last_network_ok:
                ok = await _check_network()
                if not ok:
                    wait = min(60, 10 * error_count)
                    print(f"[POLL] شبکه قطع است. {wait} ثانیه صبر می‌کنم...")
                    await asyncio.sleep(wait)
                    continue

            updates = await client.get_updates(offset=offset, timeout=30)

            if error_count > 0:
                log("POLL", f"✅ بعد از {error_count} خطا، اتصال برقرار شد.")
            error_count = 0
            last_network_ok = True

            for upd in updates:
                offset = upd.update_id + 1
                try:
                    await handle_update(upd)
                except Exception as e:
                    log("POLL", f"handler error: {e}")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            error_count += 1
            err_msg = str(e)
            log("POLL", f"error #{error_count}: {err_msg}")

            if "getaddrinfo" in err_msg or "Name or service not known" in err_msg:
                last_network_ok = False
                wait = min(60, 5 * error_count)
                log("POLL", f"🔌 مشکل DNS/شبکه. {wait} ثانیه صبر...")
                await asyncio.sleep(wait)
            elif "timeout" in err_msg.lower() or "مهلت" in err_msg:
                log("POLL", "⏱ timeout — احتمالاً شبکه کند است یا VPN مشکل دارد.")
                await asyncio.sleep(3)
            elif "401" in err_msg or "Unauthorized" in err_msg:
                log("POLL", "🔑 توکن نامعتبر است! BALE_TOKEN را در config.py چک کن.")
                await asyncio.sleep(30)
            elif "409" in err_msg or "Conflict" in err_msg:
                log("POLL", "⚠️ یک نمونه‌ی دیگر از ربات در حال اجراست (Conflict).")
                await asyncio.sleep(10)
            else:
                await asyncio.sleep(3)


async def main():
    log("BOT", "v5 starting...")

    net_ok = await _check_network()
    if not net_ok:
        log("BOT", "⚠️ اتصال شبکه برقرار نیست، ولی تلاش می‌کنم...")

    try:
        me = await client.get_me()
        log("BOT", f"✅ connected as @{me.username}")
    except Exception as e:
        log("BOT", f"❌ get_me failed: {e}")
        log("BOT", "💡 چک کن: 1) اینترنت 2) VPN 3) BALE_TOKEN درست است؟")

    if not ADMIN_CHAT_IDS:
        log("BOT", "هشدار: ADMIN_CHAT_IDS تنظیم نشده؛ درخواست‌ها فقط در leads.jsonl ذخیره می‌شن.")

    loop = asyncio.get_event_loop()
    stop = asyncio.Event()

    def _stop(*_):
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            pass

    task = asyncio.create_task(_poll_loop())
    await stop.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    _executor.shutdown(wait=False)
    log("BOT", "stopped.")


if __name__ == "__main__":
    asyncio.run(main())