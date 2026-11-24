# story_maker.py
"""
استوری‌ساز ملک تبریز — نسخه ۳
================================
تولید استوری اینستاگرام (۱۰۸۰×۱۹۲۰) از آگهی‌های ملک تبریز، با موتور طراحی
چندقالبی، پردازش ملایم عکس، و کنترل خودکار چیدمان.

نصب پیش‌نیاز:
    pip install Pillow requests
اختیاری (فقط اگر Pillow شما libraqm ندارد؛ در غیر این صورت لازم نیست):
    pip install arabic-reshaper python-bidi

رابط‌های عمومی (سازگار با نسخه‌ی قبل):
    make_story(prop, image_urls) -> Optional[str]
    create_story_for_property(client, chat_id, state, prop, send_text, typing)
    cleanup_old_stories(max_age_hours=24)

قالب‌ها:
    "editorial"  — Luxury Editorial   (ملک‌های گران‌قیمت / ویلا / برج)
    "modern"     — Modern Real Estate (پیش‌فرض؛ ساختار اطلاعاتی قوی، رهن و اجاره)
    "minimal"    — Minimal Premium    (عکس‌محور، حداقل متن)
انتخاب خودکار با select_template(); با prop["story_template"] یا آرگومان
template= هم می‌شود قالب را مشخص کرد.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import logging
import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, List, Optional, Tuple



class _LazyModule:
    """Import a rendering dependency only when its first attribute is used."""

    def __init__(self, name: str):
        self.name = name
        self.module = None

    def __getattr__(self, attr):
        if self.module is None:
            self.module = importlib.import_module(self.name)
        return getattr(self.module, attr)


requests = _LazyModule("requests")
Image = _LazyModule("PIL.Image")
ImageDraw = _LazyModule("PIL.ImageDraw")
ImageEnhance = _LazyModule("PIL.ImageEnhance")
ImageFilter = _LazyModule("PIL.ImageFilter")
ImageFont = _LazyModule("PIL.ImageFont")
ImageOps = _LazyModule("PIL.ImageOps")
ImageStat = _LazyModule("PIL.ImageStat")
features = _LazyModule("PIL.features")

log = logging.getLogger("story_maker")

# ==================== CONFIG ====================

STORY_W, STORY_H = 1080, 1920
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Releases are immutable in production.  Bot runtimes already receive a
# private writable BOT_DATA_DIR; use it for Story Maker artifacts when set and
# retain the historical repository-relative paths for standalone local use.
_STORY_STORAGE_ROOT = os.getenv("ADVISOR24_STORY_STORAGE_DIR", "").strip() or os.getenv("BOT_DATA_DIR", "").strip()
if _STORY_STORAGE_ROOT:
    _STORY_STORAGE_ROOT = os.path.abspath(_STORY_STORAGE_ROOT)
    FONT_DIR = os.path.join(_STORY_STORAGE_ROOT, "story_fonts")
    OUTPUT_DIR = os.path.join(_STORY_STORAGE_ROOT, "stories")
else:
    FONT_DIR = os.path.join(BASE_DIR, "fonts")
    OUTPUT_DIR = os.path.join(BASE_DIR, "stories")

BRAND_NAME = "ملک تبریز"
CTA_TEXT = "برای اطلاعات بیشتر دایرکت بدید"

# --- تم رنگی ---
NAVY = (12, 30, 58)          # #0C1E3A
NAVY_D = (6, 15, 30)         # #060F1E
NAVY_L = (21, 44, 80)        # سطح کارت روی پس‌زمینه
GOLD = (212, 168, 74)        # #D4A84A
GOLD_L = (240, 205, 120)     # #F0CD78
WHITE = (245, 245, 248)      # #F5F5F8
MUTED = (185, 192, 205)      # #B9C0CD

# حاشیه‌های ایمن اینستاگرام: نوار بالا و باکس پاسخ پایین
SAFE_TOP = 250
SAFE_BOTTOM = 1670
MARGIN_X = 80                # حاشیه‌ی افقی محتوا
CANVAS_GUARD = 24            # هیچ متنی نباید نزدیک‌تر از این به لبه باشد

# پس از هر شکست چیدمان، یک سطح فشرده‌تر امتحان می‌شود
TIGHT_FONT_SCALE = (1.0, 0.95, 0.90, 0.82)
TIGHT_PHOTO_SHRINK = (0, 90, 180, 270)

FONT_URLS = {
    "Vazirmatn-Bold.ttf": [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Bold.ttf",
    ],
    "Vazirmatn-Medium.ttf": [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Medium.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Medium.ttf",
    ],
    "Vazirmatn-Regular.ttf": [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Regular.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Regular.ttf",
    ],
}
_WEIGHT_FILE = {
    "bold": "Vazirmatn-Bold.ttf",
    "medium": "Vazirmatn-Medium.ttf",
    "regular": "Vazirmatn-Regular.ttf",
}
# فونت‌های جایگزین سیستمی (فقط اگر Vazirmatn در دسترس نبود)
_SYSTEM_FALLBACKS = {
    "bold": ["DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "medium": ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
               "C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/arial.ttf"],
    "regular": ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/arial.ttf"],
}

_FONTS_READY = False
_FONTS_LAST_TRY = 0.0
_FONT_LOCK = threading.Lock()
_RENDER_SEM = threading.Semaphore(2)   # سقف همزمانی رندر (مصرف RAM)

# ---------- موتور شکل‌دهی متن فارسی ----------
_RAQM = None
_reshaper = None
_get_display = None
_TEXT_ENGINE_LOCK = threading.Lock()


def _ensure_text_engine():
    global _RAQM, _reshaper, _get_display
    if _RAQM is not None:
        return
    with _TEXT_ENGINE_LOCK:
        if _RAQM is not None:
            return
        raqm = bool(features.check("raqm"))
        try:  # فقط وقتی libraqm نیست لازم می‌شود
            import arabic_reshaper as reshaper  # type: ignore
            from bidi.algorithm import get_display  # type: ignore
        except Exception:  # pragma: no cover
            reshaper = None
            get_display = None
        _reshaper, _get_display = reshaper, get_display
        _RAQM = raqm
        if not raqm and reshaper is None:
            log.warning("[STORY] نه libraqm هست و نه arabic-reshaper/python-bidi؛ "
                        "حروف فارسی ممکن است جدا از هم رندر شوند.")


class LayoutError(Exception):
    """چیدمان در سطح فعلی جا نمی‌شود؛ باید فشرده‌تر امتحان شود."""


# ==================== TEXT UTILS ====================

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_EN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D"
    "\u200E\u200F\u202A-\u202E\u2066-\u2069]")


def _fa(x) -> str:
    return str(x).translate(_FA_DIGITS)


def _clean(text) -> str:
    """نرمال‌سازی متن آگهی: حذف ایموجی/کنترل‌کاراکترها، ی و ک فارسی، فاصله‌ها."""
    if text is None:
        return ""
    s = str(text)
    s = _EMOJI_RE.sub("", s)
    s = s.replace("ي", "ی").replace("ك", "ک").replace("\u0640", "")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" \u00a0-–—|·•")
    return s.strip()


def _shape(text: str) -> str:
    """وقتی libraqm نیست، متن را دستی reshape و bidi می‌کند."""
    _ensure_text_engine()
    if _RAQM:
        return text
    if _reshaper is not None and _get_display is not None:
        try:
            return _get_display(_reshaper.reshape(text))
        except Exception:
            return text
    return text


def _tk() -> dict:
    """پارامترهای رندر راست‌به‌چپ برای Pillow (فقط با libraqm معتبرند)."""
    _ensure_text_engine()
    return {"direction": "rtl", "language": "fa"} if _RAQM else {}


# ==================== FONTS ====================

def _valid_font_bytes(data: bytes) -> bool:
    if len(data) < 10000:
        return False
    try:
        ImageFont.truetype(io.BytesIO(data), 20)
        return True
    except Exception:
        return False


def _ensure_fonts():
    """دانلود Vazirmatn (در صورت نبودن). اگر شکست بخورد، هر ۱۰ دقیقه دوباره تلاش می‌شود."""
    global _FONTS_READY, _FONTS_LAST_TRY
    if _FONTS_READY:
        return
    with _FONT_LOCK:
        if _FONTS_READY:
            return
        if time.time() - _FONTS_LAST_TRY < 600 and _FONTS_LAST_TRY:
            return
        os.makedirs(FONT_DIR, exist_ok=True)
        _FONTS_LAST_TRY = time.time()
        ok = True
        for name, urls in FONT_URLS.items():
            path = os.path.join(FONT_DIR, name)
            if os.path.exists(path) and os.path.getsize(path) > 10000:
                continue
            got = False
            for url in urls:
                try:
                    r = requests.get(url, timeout=25)
                    if r.status_code == 200 and _valid_font_bytes(r.content):
                        tmp = path + f".{uuid.uuid4().hex[:6]}.tmp"
                        with open(tmp, "wb") as f:
                            f.write(r.content)
                        os.replace(tmp, path)
                        log.info("[STORY] font ready: %s", name)
                        got = True
                        break
                except Exception as e:
                    log.warning("[STORY] font download failed %s (%s): %s", name, url, e)
            ok = ok and got
        _FONTS_READY = ok


@lru_cache(maxsize=128)
def _font(size: int, weight: str = "bold") -> ImageFont.FreeTypeFont:
    weight = weight if weight in _WEIGHT_FILE else "bold"
    path = os.path.join(FONT_DIR, _WEIGHT_FILE[weight])
    if os.path.exists(path):
        try:
            return ImageFont.truetype(path, size)
        except Exception as e:
            log.warning("[STORY] bad font file %s: %s", path, e)
    for cand in _SYSTEM_FALLBACKS[weight]:
        try:
            return ImageFont.truetype(cand, size)
        except Exception:
            continue
    log.error("[STORY] هیچ فونت فارسی‌ای پیدا نشد؛ از فونت پیش‌فرض Pillow استفاده می‌شود.")
    return ImageFont.load_default()


# ==================== PROPERTY DATA ====================

@dataclass
class Money:
    text: str          # متن نمایشی بدون واحد
    unit: str = ""     # «تومان» برای مقدار عددی؛ خالی برای متن آزاد


@dataclass
class Info:
    title: str = ""
    city: str = ""
    area: str = ""
    is_rental: bool = False
    price: Optional[Money] = None
    deposit: Optional[Money] = None
    rent: Optional[Money] = None
    space: str = ""
    code: str = ""

    @property
    def transaction(self) -> str:
        return "رهن و اجاره" if self.is_rental else "فروش"

    @property
    def location(self) -> str:
        parts = [p for p in (self.city, self.area) if p]
        return "، ".join(parts)

    @property
    def headline(self) -> str:
        return self.title or self.location

    @property
    def has_money(self) -> bool:
        return bool(self.deposit or self.rent) if self.is_rental else bool(self.price)


def _parse_number(v) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).translate(_EN_DIGITS)
    s = s.replace(",", "").replace("٬", "").replace("،", "").replace("٫", ".").strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    return None


def _money_words(n: int) -> str:
    B, M, K = 10 ** 9, 10 ** 6, 1000
    b, r = divmod(n, B)
    m, r = divmod(r, M)
    k, r = divmod(r, K)
    parts = []
    if b:
        parts.append(f"{_fa(b)} میلیارد")
    if m:
        parts.append(f"{_fa(m)} میلیون")
    if k:
        parts.append(f"{_fa(k)} هزار")
    if r and not (b or m or k):
        parts.append(_fa(r))
    return " و ".join(parts)


def _make_money(v) -> Optional[Money]:
    """عدد → «۲ میلیارد و ۵۰۰ میلیون». صفر/خالی → None. متن آزاد دست‌نخورده می‌ماند."""
    if v is None:
        return None
    n = _parse_number(v)
    if n is not None:
        n = int(round(n))
        if n <= 0:
            return None
        return Money(_money_words(n), "تومان")
    s = _clean(v)
    if not s or re.fullmatch(r"[-–—_.0\s]+", s):
        return None
    if len(s) > 80:
        s = s[:79].rstrip() + "…"
    return Money(_fa(s))


def _make_space(v) -> str:
    n = _parse_number(v)
    if n is not None:
        if n <= 0:
            return ""
        txt = _fa(int(n)) if float(n).is_integer() else _fa(f"{n:g}").replace(".", "٫")
        return f"{txt} متر"
    s = _clean(v)
    return _fa(s) if s and re.search(r"\d|[۰-۹]", s) else ""


def extract_info(prop: dict) -> Info:
    prop = prop or {}
    code = _clean(prop.get("code"))
    if code in ("0", "None", "-"):
        code = ""
    return Info(
        title=_clean(prop.get("title")),
        city=_clean(prop.get("city")),
        area=_clean(prop.get("area")),
        is_rental=bool(prop.get("is_rental")),
        price=_make_money(prop.get("price")),
        deposit=_make_money(prop.get("deposit")),
        rent=_make_money(prop.get("rent")),
        space=_make_space(prop.get("space")),
        code=_fa(code),
    )


_LUXURY_WORDS = ("لوکس", "ویلا", "پنت", "برج", "تریپلکس", "دوبلکس", "باغ", "سوئیت")


def _price_value(prop: dict) -> float:
    return _parse_number((prop or {}).get("price")) or 0.0


def select_template(prop: dict, info: Optional[Info] = None) -> str:
    """انتخاب قالب: لوکس → editorial؛ اطلاعات کم → minimal؛ بقیه → modern."""
    forced = str((prop or {}).get("story_template") or "").strip().lower()
    if forced in TEMPLATES:
        return forced
    info = info or extract_info(prop)
    if not info.is_rental:
        if _price_value(prop) >= 10 * 10 ** 9 or any(w in info.title for w in _LUXURY_WORDS):
            return "editorial"
    facts = sum(bool(x) for x in (info.has_money, info.space, info.code, info.location))
    if facts <= 1:
        return "minimal"
    return "modern"


# ==================== IMAGE PIPELINE ====================

MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024
MAX_PIXELS = 60_000_000
MIN_GOOD_SIDE = 700


def _download_image_highres(url: str, timeout=30) -> Optional[bytes]:
    """دانلود عکس با بالاترین کیفیتی که URL می‌دهد (۲ تلاش)."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.melketabriz.com/",
    }
    for attempt in (1, 2):
        try:
            r = requests.get(url, headers=headers, timeout=timeout,
                             proxies={"http": None, "https": None})
            if r.status_code == 200 and len(r.content) > 1000:
                if len(r.content) > MAX_DOWNLOAD_BYTES:
                    log.warning("[STORY] image too large, skipped")
                    return None
                return r.content
            log.warning("[STORY] image HTTP %s (try %d)", r.status_code, attempt)
        except Exception as e:
            log.warning("[STORY] image download failed (try %d): %s", attempt, e)
    return None


def _load_photo(data: bytes) -> Optional[Image.Image]:
    """اعتبارسنجی، اصلاح EXIF، تبدیل به RGB. در صورت خرابی None."""
    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()                       # بررسی سالم بودن فایل
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_PIXELS:
            log.warning("[STORY] image too many pixels: %s", img.size)
            return None
        if img.width < 200 or img.height < 200:
            log.warning("[STORY] image too small: %s", img.size)
            return None
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            base = Image.new("RGB", img.size, (255, 255, 255))
            base.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
            img = base
        else:
            img = img.convert("RGB")
        return img
    except Exception as e:
        log.warning("[STORY] invalid image: %s", e)
        return None


def _enhance_photo(img: Image.Image) -> Image.Image:
    """
    اصلاح بسیار ملایم نوردهی/کنتراست — فقط وقتی لازم است.
    اشباع‌سازی، HDR و شارپ شدید عمداً وجود ندارد.
    """
    thumb = img.copy()
    thumb.thumbnail((256, 256))
    stat = ImageStat.Stat(thumb.convert("L"))
    mean, std = stat.mean[0], stat.stddev[0]

    brightness = 1.0
    if mean < 95:
        brightness = min(1.12, 1.0 + (100 - mean) / 380.0)
    elif mean > 188:
        brightness = max(0.95, 1.0 - (mean - 185) / 700.0)
    contrast = 1.05 if std < 42 else 1.0

    if brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if contrast != 1.0:
        img = ImageEnhance.Contrast(img).enhance(contrast)
    return img


def _fetch_best_photo(image_urls: list) -> Optional[Image.Image]:
    """اولین عکس سالم و با کیفیت کافی؛ اگر هیچ‌کدام کافی نبود، بزرگ‌ترین عکس سالم."""
    best = None
    for url in image_urls or []:
        data = _download_image_highres(url)
        if not data:
            continue
        img = _load_photo(data)
        if img is None:
            continue
        if min(img.size) >= MIN_GOOD_SIDE:
            return _enhance_photo(img)
        if best is None or img.width * img.height > best.width * best.height:
            best = img
    return _enhance_photo(best) if best is not None else None


# ==================== COMPOSITING HELPERS ====================

def _lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def bg_color(y: int) -> Tuple[int, int, int]:
    """رنگ گرادیان پس‌زمینه‌ی ساده در ارتفاع y (برای هماهنگی دقیق fade ها)."""
    return _lerp(NAVY, NAVY_D, max(0.0, min(1.0, y / STORY_H)))


def _vgrad_mask(w: int, h: int, a0: float, a1: float, power: float = 1.0) -> Image.Image:
    col = Image.new("L", (1, h))
    d = max(1, h - 1)
    col.putdata([int(round(255 * (a0 + (a1 - a0) * ((i / d) ** power)))) for i in range(h)])
    return col.resize((w, h), Image.NEAREST)


def _gradient_bg() -> Image.Image:
    col = Image.new("RGB", (1, STORY_H))
    col.putdata([bg_color(y) for y in range(STORY_H)])
    return col.resize((STORY_W, STORY_H), Image.NEAREST)


def _cover(img: Image.Image, size: Tuple[int, int]) -> Image.Image:
    w, h = size
    s = max(w / img.width, h / img.height)
    nw, nh = max(w, math.ceil(img.width * s)), max(h, math.ceil(img.height * s))
    r = img.resize((nw, nh), Image.LANCZOS)
    l, t = (nw - w) // 2, (nh - h) // 2
    return r.crop((l, t, l + w, t + h))


def _blurred_fill(photo: Image.Image, size: Tuple[int, int], dark: float = 0.55,
                  radius: int = 10) -> Image.Image:
    """نسخه‌ی بزرگ‌شده، محو و تیره‌ی همان عکس (برای پر کردن نوارهای کناری)."""
    w, h = size
    small = _cover(photo, (max(8, w // 5), max(8, h // 5)))
    small = small.filter(ImageFilter.GaussianBlur(radius))
    out = small.resize((w, h), Image.BICUBIC)
    out = ImageEnhance.Brightness(out).enhance(dark)
    return Image.blend(out, Image.new("RGB", (w, h), NAVY_D), 0.30)   # هماهنگی با رنگ برند


def make_backdrop(photo: Image.Image, mix: float, dark: float = 0.5) -> Image.Image:
    grad = _gradient_bg()
    if mix <= 0:
        return grad
    return Image.blend(grad, _blurred_fill(photo, (STORY_W, STORY_H), dark, 12), mix)


def place_photo(canvas: Image.Image, photo: Image.Image, box: Tuple[int, int, int, int],
                h_tol: float = 0.12, v_tol: float = 0.06,
                focus: Tuple[float, float] = (0.5, 0.5),
                valign: float = 0.5, feather: int = 0) -> Tuple[int, int, int, int]:
    """
    جای‌گذاری هوشمند عکس در box:
      • اگر برش لازم کم باشد (≤ h_tol از طرفین یا ≤ v_tol از بالا/پایین) → cover
      • وگرنه کل عکس حفظ می‌شود (contain) و نوارها با نسخه‌ی محو عکس پر می‌شوند
        (valign=0 → عکس به بالای box می‌چسبد و نوار محو فقط پایین می‌ماند).
    عکس هیچ‌وقت کشیده نمی‌شود. مستطیل واقعی عکس را برمی‌گرداند.
    """
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    iw, ih = photo.size
    r_img, r_box = iw / ih, bw / bh

    if r_img >= r_box:
        loss, tol = 1 - r_box / r_img, h_tol     # برش از چپ و راست
    else:
        loss, tol = 1 - r_img / r_box, v_tol     # برش از بالا و پایین

    if loss <= tol + 1e-9:
        s = max(bw / iw, bh / ih)
        nw, nh = max(bw, math.ceil(iw * s)), max(bh, math.ceil(ih * s))
        resized = photo.resize((nw, nh), Image.LANCZOS)
        l = int((nw - bw) * focus[0])
        t = int((nh - bh) * focus[1])
        tile = resized.crop((l, t, l + bw, t + bh))
        scale, rect = s, (x0, y0, x1, y1)
    else:
        s = min(bw / iw, bh / ih)
        nw, nh = max(1, round(iw * s)), max(1, round(ih * s))
        if abs((nw / nh) - r_img) / r_img > 0.01:
            raise LayoutError("photo distortion")
        resized = photo.resize((nw, nh), Image.LANCZOS)
        tile = _blurred_fill(photo, (bw, bh))
        ox, oy = (bw - nw) // 2, int((bh - nh) * valign)
        free_below = bh - (oy + nh)
        if feather and free_below > 30:
            # لبه‌ی پایین عکس نرم در نسخه‌ی محوِ خودش حل می‌شود (بدون خط جداکننده)
            fh = min(feather, nh // 2)
            mask = Image.new("L", (nw, nh), 255)
            ramp = _vgrad_mask(nw, fh, 1.0, 0.0, 1.3)
            mask.paste(ramp, (0, nh - fh))
            tile.paste(resized, (ox, oy), mask)
        else:
            tile.paste(resized, (ox, oy))
        scale, rect = s, (x0 + ox, y0 + oy, x0 + ox + nw, y0 + oy + nh)

    if scale < 1.0:   # شارپ خیلی ملایم بعد از کوچک‌کردن
        tile = tile.filter(ImageFilter.UnsharpMask(radius=1.0, percent=35, threshold=2))
    canvas.paste(tile.convert(canvas.mode), (x0, y0))
    return rect


# ==================== RENDER CONTEXT ====================

Item = Tuple  # ("t", text, font, fill) | ("d", size, fill) | ("g", width)


class Ctx:
    """بوم + ابزارهای متن + ثبت جعبه‌ی متن‌ها برای اعتبارسنجی خودکار."""

    def __init__(self, tight: int):
        self.tight = tight
        self.k = TIGHT_FONT_SCALE[tight]
        self.photo_shrink = TIGHT_PHOTO_SHRINK[tight]
        self.img = Image.new("RGBA", (STORY_W, STORY_H), NAVY + (255,))
        self.draw = ImageDraw.Draw(self.img, "RGBA")
        self.boxes: List[Tuple[str, Tuple[int, int, int, int]]] = []
        self.photo_rect: Optional[Tuple[int, int, int, int]] = None
        self.extra = 0            # پیکسل اضافه برای ارتفاع عکس (پر کردن فضای خالی)
        self.shift = 0            # جابه‌جایی پایین‌رونده‌ی بلوک متن (تعادل عمودی)
        self.end_y = 0            # پایین آخرین محتوای قالب
        self.limit = 0            # حد مجاز محتوا

    # ---- اندازه‌ها ----
    def fs(self, size: float) -> int:
        return max(14, int(round(size * self.k)))

    def gap(self, v: float) -> int:
        return int(round(v * (0.55 + 0.45 * self.k)))

    def font(self, size: float, weight: str = "bold"):
        return _font(max(10, int(round(size))), weight)

    # ---- متن ----
    def tw(self, text: str, font) -> float:
        return self.draw.textlength(_shape(text), font=font, **_tk())

    def wrap(self, text: str, font, max_w: float) -> List[str]:
        words, lines, cur = text.split(), [], ""
        for w in words:
            test = f"{cur} {w}".strip()
            if self.tw(test, font) <= max_w:
                cur = test
                continue
            if cur:
                lines.append(cur)
            cur = w
            while self.tw(cur, font) > max_w and len(cur) > 1:   # کلمه‌ی بسیار بلند
                cut = len(cur) - 1
                while cut > 1 and self.tw(cur[:cut], font) > max_w:
                    cut -= 1
                lines.append(cur[:cut])
                cur = cur[cut:]
        if cur:
            lines.append(cur)
        return lines

    def wrap_balanced(self, text: str, font, max_w: float) -> List[str]:
        """همان تعداد خط wrap معمولی، ولی با طول‌های متعادل (بدون کلمه‌ی یتیم)."""
        lines = self.wrap(text, font, max_w)
        n = len(lines)
        if n < 2:
            return lines
        lo, hi = max_w * 0.45, max_w
        best = lines
        for _ in range(12):
            mid = (lo + hi) / 2
            cand = self.wrap(text, font, mid)
            if len(cand) == n and all(self.tw(l, font) <= mid for l in cand):
                best, hi = cand, mid
            else:
                lo = mid
        return best

    def reg(self, name: str, rect):
        x0, y0, x1, y1 = [int(v) for v in rect]
        g = CANVAS_GUARD
        if x0 < g or x1 > STORY_W - g or y0 < g or y1 > STORY_H - g:
            raise LayoutError(f"{name}: خارج از بوم {rect}")
        for other, (a0, b0, a1, b1) in self.boxes:
            # ۴ پیکسل تلورانس عمودی؛ جعبه‌ی متن فونت‌ها کمی از جوهر بزرگ‌تر است
            if x0 < a1 and a0 < x1 and (y0 + 4) < b1 and b0 < (y1 - 4):
                raise LayoutError(f"{name} با {other} هم‌پوشانی دارد")
        self.boxes.append((name, (x0, y0, x1, y1)))

    def text(self, name: str, text: str, font, fill, x: float, y: float,
             anchor: str = "rs") -> Tuple[int, int, int, int]:
        s = _shape(text)
        bbox = self.draw.textbbox((x, y), s, font=font, anchor=anchor, **_tk())
        self.reg(name, bbox)
        self.draw.text((x, y), s, font=font, fill=fill, anchor=anchor, **_tk())
        return bbox

    def fit_lines(self, text: str, weight: str, max_w: float, max_lines: int,
                  size: float, min_size: float, extra_lines: int = 0,
                  reserve: float = 0, balance: bool = False) -> Tuple[ImageFont.FreeTypeFont, List[str], int]:
        """بزرگ‌ترین فونتی که متن را در max_lines خط جا می‌دهد؛ در نهایت خطوط اضافه می‌دهد."""
        size, min_size = self.fs(size), self.fs(min_size)
        avail = max_w - reserve
        s = size
        while s >= min_size:
            f = self.font(s, weight)
            lines = self.wrap(text, f, avail)
            if len(lines) <= max_lines and all(self.tw(l, f) <= avail for l in lines):
                if balance:
                    lines = self.wrap_balanced(text, f, avail)
                return f, lines, int(s)
            s -= 2
        f = self.font(min_size, weight)
        lines = self.wrap(text, f, avail)
        cap = max_lines + extra_lines
        if balance and len(lines) <= cap:
            lines = self.wrap_balanced(text, f, avail)
        if len(lines) > cap:                       # آخرین راه: «…» (فقط برای عنوان)
            log.warning("[STORY] متن بسیار طولانی کوتاه شد: %s", text[:40])
            lines = lines[:cap]
            last = lines[-1]
            while last and self.tw(last + "…", f) > avail:
                last = last[:-1].rstrip()
            lines[-1] = last + "…"
        return f, lines, int(min_size)

    def block(self, name: str, lines: List[str], font, fill, x_right: float,
              top: float, size: int, leading: float = 1.42) -> float:
        """خطوط راست‌چین؛ پایین بلوک (y) را برمی‌گرداند."""
        base = top + size * 0.82
        for i, line in enumerate(lines):
            self.text(f"{name}{i}", line, font, fill, x_right, base + i * size * leading)
        return base + (len(lines) - 1) * size * leading + size * 0.32

    def amount(self, name: str, m: Money, x_right: float, top: float, max_w: float,
               size: float, min_size: float, color, unit_color=MUTED,
               weight: str = "bold") -> float:
        """مبلغ بزرگ + واحد کوچک «تومان» سمت چپ آخرین خط؛ پایین بلوک را برمی‌گرداند."""
        gap = self.gap(14)
        unit_font = self.font(self.fs(size) * 0.46, "medium") if m.unit else None
        reserve = (self.tw(m.unit, unit_font) + gap) if m.unit else 0
        f, lines, s = self.fit_lines(m.text, weight, max_w, 1, size, min_size,
                                     extra_lines=3, reserve=reserve)
        base = top + s * 0.82
        for i, line in enumerate(lines):
            self.text(f"{name}{i}", line, f, color, x_right, base + i * s * 1.3)
        last_base = base + (len(lines) - 1) * s * 1.3
        if m.unit:
            w_last = self.tw(lines[-1], f)
            self.text(f"{name}_unit", m.unit, unit_font, unit_color,
                      x_right - w_last - gap, last_base)
        return last_base + s * 0.32

    def row(self, name: str, items: List[Item], x_right: float, baseline: float,
            gap: float, max_w: float) -> float:
        """ردیف افقی راست‌به‌چپ از متن/لوزی؛ در صورت نیاز لایه‌ی خطا می‌دهد."""
        widths = []
        for it in items:
            if it[0] == "t":
                widths.append(self.tw(it[1], it[2]))
            elif it[0] == "d":
                widths.append(it[1])
            else:
                widths.append(it[1])
        total = sum(widths) + gap * (len(items) - 1)
        if total > max_w:
            raise LayoutError(f"{name}: ردیف جا نمی‌شود ({int(total)}>{int(max_w)})")
        x = x_right
        for i, it in enumerate(items):
            w = widths[i]
            if it[0] == "t":
                self.text(f"{name}{i}", it[1], it[2], it[3], x, baseline)
            elif it[0] == "d":
                cx, cy, r = x - w / 2, baseline - it[1] * 1.05, it[1] / 2
                self.draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)],
                                  fill=it[2])
            x -= w + gap
        return total

    # ---- گرافیک ----
    def fade(self, y0: int, y1: int, color, a0: float, a1: float, power: float = 1.0):
        y0, y1 = max(0, y0), min(STORY_H, y1)
        if y1 <= y0:
            return
        layer = Image.new("RGBA", (STORY_W, y1 - y0), tuple(color) + (255,))
        layer.putalpha(_vgrad_mask(STORY_W, y1 - y0, a0, a1, power))
        self.img.alpha_composite(layer, (0, y0))

    def hline(self, x0, x1, y, color, width=1):
        self.draw.line([(x0, y), (x1, y)], fill=color, width=width)

    def check_bottom(self, y: float, limit: float, what: str):
        self.end_y, self.limit = y, limit
        if y > limit:
            raise LayoutError(f"{what}: محتوا {int(y - limit)}px بیشتر از فضای مجاز است")

    def brand_center(self, baseline: float, size: float = 34, color=GOLD):
        f = self.font(self.fs(size), "bold")
        w = self.tw(BRAND_NAME, f)
        cx = STORY_W / 2
        self.text("brand", BRAND_NAME, f, color, cx + w / 2, baseline)
        rule = 96
        yy = baseline - self.fs(size) * 0.34
        gap = 26
        self.hline(cx - w / 2 - gap - rule, cx - w / 2 - gap, yy, color + (150,), 2)
        self.hline(cx + w / 2 + gap, cx + w / 2 + gap + rule, yy, color + (150,), 2)

    def finish(self) -> Image.Image:
        return self.img.convert("RGB")


# ==================== TEMPLATES ====================
# هر قالب یک «استراتژی رندر» مستقل است (چیدمان، نسبت‌ها و ساختار اطلاعات متفاوت).

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _meta_items(ctx: Ctx, info: Info, size: float, color=MUTED, dsize=9,
                weight="medium") -> List[Item]:
    f = ctx.font(ctx.fs(size), weight)
    parts = []
    if info.space:
        parts.append(info.space)
    if info.code:
        parts.append(f"کد {info.code}")
    items: List[Item] = []
    for i, p in enumerate(parts):
        if i:
            items.append(("d", ctx.fs(dsize), GOLD))
        items.append(("t", p, f, color))
    return items


def _money_blocks(info: Info) -> List[Tuple[str, Money, bool]]:
    """[(برچسب، مبلغ، برجسته؟)] بر اساس نوع آگهی؛ فیلدهای خالی حذف می‌شوند."""
    if info.is_rental:
        out = []
        if info.deposit:
            out.append(("ودیعه", info.deposit, True))
        if info.rent:
            out.append(("اجاره ماهانه", info.rent, not info.deposit))
        return out
    return [("قیمت کل", info.price, True)] if info.price else []


# ---------- Template A: Luxury Editorial ----------

def tpl_editorial(ctx: Ctx, info: Info, photo: Image.Image):
    W, H = STORY_W, STORY_H
    xr = W - MARGIN_X
    inner = W - 2 * MARGIN_X

    ph = int(_clamp(W / (photo.width / photo.height), 600, 1150)) - ctx.photo_shrink + ctx.extra
    ctx.img.paste(_gradient_bg().convert("RGBA"), (0, 0))
    ctx.photo_rect = place_photo(ctx.img, photo, (0, 0, W, ph), focus=(0.5, 0.5), valign=0.0, feather=170)

    ctx.fade(0, 300, NAVY_D, 0.55, 0.0, 1.5)                  # اسکریم نوار بالای اینستاگرام
    f0 = min(ph - 340, ctx.photo_rect[3] - 120)                # محو شدن عکس در پنل
    ctx.fade(f0, ph + 1, bg_color(ph), 0.0, 1.0, 1.5)

    y = ph + ctx.gap(30) + ctx.shift
    ctx.hline(xr - 72, xr, y, GOLD, 4)                          # خط طلایی کوتاه
    y += ctx.gap(30)

    # خط چشم: نوع معامله ◆ موقعیت
    eb = [("t", info.transaction, ctx.font(ctx.fs(30), "bold"), GOLD)]
    if info.location and info.title:
        eb += [("d", ctx.fs(9), GOLD),
               ("t", info.location, ctx.font(ctx.fs(30), "medium"), MUTED)]
    ctx.row("eyebrow", eb, xr, y + ctx.fs(30) * 0.82, ctx.gap(22), inner)
    y += ctx.fs(30) + ctx.gap(30)

    # عنوان
    if info.headline:
        f, lines, s = ctx.fit_lines(info.headline, "bold", inner, 2, 64, 40, extra_lines=2, balance=True)
        y = ctx.block("title", lines, f, WHITE, xr, y, s, 1.38)
        y += ctx.gap(26)

    # قیمت
    blocks = _money_blocks(info)
    if blocks:
        ctx.hline(MARGIN_X, xr, y, MUTED + (70,), 1)
        y += ctx.gap(26)
        for label, money, hero in blocks:
            lf = ctx.font(ctx.fs(27), "regular")
            ctx.text(f"lbl_{label}", label, lf, MUTED, xr, y + ctx.fs(27) * 0.82)
            y += ctx.fs(27) + ctx.gap(12)
            if hero:
                y = ctx.amount(f"amt_{label}", money, xr, y, inner, 78, 44, GOLD_L)
            else:
                y = ctx.amount(f"amt_{label}", money, xr, y, inner, 54, 34, WHITE)
            y += ctx.gap(20)

    # متراژ و کد
    meta = _meta_items(ctx, info, 31)
    if meta:
        y += ctx.gap(4)
        ctx.row("meta", meta, xr, y + ctx.fs(31) * 0.82, ctx.gap(22), inner)
        y += ctx.fs(31) + ctx.gap(10)

    ctx.check_bottom(y, 1590, "editorial")
    ctx.brand_center(1655, 34)


# ---------- Template B: Modern Real Estate ----------

def tpl_modern(ctx: Ctx, info: Info, photo: Image.Image):
    W, H = STORY_W, STORY_H
    M = 64
    xr, xl = W - M, M
    inner = W - 2 * M

    ctx.img.paste(make_backdrop(photo, 0.16, 0.45).convert("RGBA"), (0, 0))
    ctx.fade(0, H, NAVY_D, 0.30, 0.30)

    # --- هدر: برند + برچسب نوع معامله ---
    hb = 246
    bf = ctx.font(ctx.fs(42), "bold")
    bw = ctx.tw(BRAND_NAME, bf)
    ctx.text("brand", BRAND_NAME, bf, GOLD, xr - 30, hb)
    ctx.draw.rectangle((xr - 14, hb - ctx.fs(42) * 0.5, xr, hb - ctx.fs(42) * 0.5 + 14), fill=GOLD)

    tf = ctx.font(ctx.fs(28), "bold")
    tag = info.transaction
    tw_ = ctx.tw(tag, tf)
    padx, pady = 26, 12
    tag_box = (xl, hb - ctx.fs(28) - pady - 4, xl + tw_ + padx * 2, hb + pady + 6)
    ctx.draw.rectangle(tag_box, fill=GOLD)
    ctx.text("tag", tag, tf, NAVY_D, xl + padx + tw_, hb - 2)

    ctx.hline(xl, xr, hb + 40, MUTED + (60,), 1)

    # --- عکس ---
    ratio = photo.width / photo.height
    top = hb + 78
    ph = int(_clamp(inner / ratio, 600, 900)) - ctx.photo_shrink + ctx.extra
    off = 16
    ctx.draw.rectangle((xl - off, top + off, xr - off, top + ph + off), outline=GOLD + (200,), width=3)
    ctx.photo_rect = place_photo(ctx.img, photo, (xl, top, xr, top + ph), focus=(0.5, 0.5))

    y = top + ph + ctx.gap(64)

    # --- عنوان و موقعیت ---
    if info.headline:
        f, lines, s = ctx.fit_lines(info.headline, "bold", inner, 2, 54, 36, extra_lines=2, balance=True)
        y = ctx.block("title", lines, f, WHITE, xr, y, s, 1.36)
    if info.location and info.title:
        y += ctx.gap(16)
        lf = ctx.font(ctx.fs(31), "medium")
        ctx.draw.rectangle((xr - 12, y + ctx.fs(31) * 0.82 - 17, xr, y + ctx.fs(31) * 0.82 - 5), fill=GOLD)
        ctx.text("loc", info.location, lf, MUTED, xr - 30, y + ctx.fs(31) * 0.82)
        y += ctx.fs(31) + ctx.gap(22)
    else:
        y += ctx.gap(10)

    # --- ردیف آمار (متراژ / کد) با جداکننده‌ی عمودی ---
    cells = []
    if info.space:
        num, _, unit = info.space.partition(" ")
        cells.append(("متراژ", num, unit))
    if info.code:
        cells.append(("کد آگهی", info.code, ""))
    if cells:
        ctx.hline(xl, xr, y, MUTED + (60,), 1)
        cw = inner / len(cells)
        vf_size = ctx.fs(44)
        vf = ctx.font(vf_size, "bold")
        lf = ctx.font(ctx.fs(24), "regular")
        uf = ctx.font(ctx.fs(26), "medium")
        row_h = ctx.gap(34) + ctx.fs(24) + ctx.gap(16) + int(vf_size * 1.12) + ctx.gap(26)
        for i, (lab, val, unit) in enumerate(cells):
            cr = xr - i * cw - ctx.gap(18)
            ctx.text(f"statlab{i}", lab, lf, MUTED, cr, y + ctx.gap(34) + ctx.fs(24) * 0.82)
            vb = y + ctx.gap(34) + ctx.fs(24) + ctx.gap(16) + vf_size * 0.82
            ctx.text(f"statval{i}", val, vf, WHITE, cr, vb)
            if unit:
                ctx.text(f"statunit{i}", unit, uf, MUTED, cr - ctx.tw(val, vf) - 12, vb)
            if i < len(cells) - 1:
                x = xr - (i + 1) * cw
                ctx.draw.line([(x, y + ctx.gap(22)), (x, y + row_h - ctx.gap(14))],
                              fill=MUTED + (60,), width=1)
        y += row_h
        ctx.hline(xl, xr, y, MUTED + (60,), 1)
        y += ctx.gap(30)
    else:
        y += ctx.gap(6)

    # --- پنل قیمت ---
    blocks = _money_blocks(info)
    if blocks:
        pad = 34
        panel_top = y
        cols = len(blocks)
        col_w = (inner - pad * 2) / cols
        bottoms = []
        # ابتدا محاسبه‌ی ارتفاع با رندر روی ctx نمی‌شود؛ پنل بعد از اندازه‌گیری رسم می‌شود
        heights = []
        for label, money, hero in blocks:
            avail = col_w - (28 if cols > 1 else 0)
            unit_f = ctx.font(ctx.fs(hero_size := (66 if (hero and cols == 1) else 48)) * 0.46, "medium")
            reserve = ctx.tw(money.unit, unit_f) + ctx.gap(14) if money.unit else 0
            f, lines, s = ctx.fit_lines(money.text, "bold", avail, 1,
                                        hero_size, 32 if cols > 1 else 40,
                                        extra_lines=3, reserve=reserve)
            heights.append(ctx.fs(25) + ctx.gap(12) + (len(lines) - 1) * s * 1.3 + s * 1.14)
        panel_h = int(max(heights) + pad * 2 - 6)
        ctx.draw.rectangle((xl, panel_top, xr, panel_top + panel_h), fill=NAVY_L + (235,))
        ctx.draw.rectangle((xr - 7, panel_top, xr, panel_top + panel_h), fill=GOLD)
        for i, (label, money, hero) in enumerate(blocks):
            cr = xr - 7 - pad - i * col_w
            ly = panel_top + pad - 6
            ctx.text(f"plabel{i}", label, ctx.font(ctx.fs(25), "regular"), MUTED, cr,
                     ly + ctx.fs(25) * 0.82)
            avail = col_w - (28 if cols > 1 else 0)
            size = 66 if (hero and cols == 1) else 48
            b = ctx.amount(f"pamt{i}", money, cr, ly + ctx.fs(25) + ctx.gap(12), avail,
                           size, 32 if cols > 1 else 40, GOLD_L if hero else WHITE)
            bottoms.append(b)
            if i < cols - 1:
                x = xr - 7 - pad - (i + 1) * col_w + 14
                ctx.draw.line([(x, panel_top + pad), (x, panel_top + panel_h - pad)],
                              fill=MUTED + (70,), width=1)
        y = panel_top + panel_h + ctx.gap(30)

    ctx.check_bottom(y, 1590, "modern")

    cf = ctx.font(ctx.fs(29), "medium")
    ctx.text("cta", CTA_TEXT, cf, GOLD_L, W / 2 + ctx.tw(CTA_TEXT, cf) / 2, 1650)


# ---------- Template C: Minimal Premium ----------

def tpl_minimal(ctx: Ctx, info: Info, photo: Image.Image):
    W, H = STORY_W, STORY_H
    M = 84
    xr, xl = W - M, M
    inner = W - 2 * M

    ratio = photo.width / photo.height
    if ratio >= 1.15:
        # عکس افقی: «گالری» — عکس کامل و بدون برش، شناور روی پس‌زمینه‌ی برند
        ph = int(_clamp(W / ratio, 520, 900)) - ctx.photo_shrink // 2
        top = 290 + ctx.extra // 2
        ctx.img.paste(make_backdrop(photo, 0.14, 0.45).convert("RGBA"), (0, 0))
        ctx.photo_rect = place_photo(ctx.img, photo, (0, top, W, top + ph),
                                     h_tol=0.12, v_tol=0.06)
        y = top + ph + ctx.gap(70)
    else:
        # عکس عمودی/مربعی: تمام‌قد از بالا، محو شدن نرم در پنل متن
        rh = int(_clamp(W / ratio + 160, 1000, 1300)) - ctx.photo_shrink + ctx.extra
        ctx.img.paste(make_backdrop(photo, 0.0).convert("RGBA"), (0, 0))
        ctx.photo_rect = place_photo(ctx.img, photo, (0, 0, W, rh), h_tol=0.10,
                                     v_tol=0.05, valign=0.0, feather=170)
        ctx.fade(0, 260, NAVY_D, 0.45, 0.0, 1.5)
        f0 = min(rh - 300, ctx.photo_rect[3] - 120)
        ctx.fade(f0, rh + 1, bg_color(rh), 0.0, 1.0, 1.5)
        y = rh + ctx.gap(30) + ctx.shift

    ef = ctx.font(ctx.fs(28), "bold")
    ctx.text("eyebrow", info.transaction, ef, GOLD, xr, y + ctx.fs(28) * 0.82)
    y += ctx.fs(28) + ctx.gap(22)

    if info.headline:
        f, lines, s = ctx.fit_lines(info.headline, "bold", inner, 2, 58, 38, extra_lines=2, balance=True)
        y = ctx.block("title", lines, f, WHITE, xr, y, s, 1.38)
        y += ctx.gap(16)
        ctx.hline(xr - 56, xr, y, GOLD, 3)
        y += ctx.gap(30)

    # دفتر حساب: برچسب راست، مبلغ چپ — با خط ظریف بین ردیف‌ها
    blocks = _money_blocks(info)
    for i, (label, money, hero) in enumerate(blocks):
        lf = ctx.font(ctx.fs(30), "regular")
        lw = ctx.tw(label, lf)
        size, min_size = (56, 34) if hero else (44, 30)
        avail = inner - lw - ctx.gap(40)
        unit_f = ctx.font(ctx.fs(size) * 0.46, "medium")
        reserve = ctx.tw(money.unit, unit_f) + ctx.gap(14) if money.unit else 0
        f, lines, s = ctx.fit_lines(money.text, "bold", avail, 1, size, min_size,
                                    extra_lines=3, reserve=reserve)
        row_h = max(ctx.fs(30), s * 1.3 * len(lines))
        base = y + max(ctx.fs(30), s) * 0.82
        ctx.text(f"label{i}", label, lf, MUTED, xr, base)
        # مبلغ چپ‌چین: لبه‌ی چپ مبلغ روی xl
        if money.unit:
            ctx.text(f"unit{i}", money.unit, unit_f, MUTED, xl + ctx.tw(money.unit, unit_f), base)
            x_amt_right = xl + ctx.tw(money.unit, unit_f) + ctx.gap(14)
        else:
            x_amt_right = xl
        for j, line in enumerate(lines):
            lw_line = ctx.tw(line, f)
            ctx.text(f"amt{i}_{j}", line, f, GOLD_L if hero else WHITE,
                     x_amt_right + lw_line, base + j * s * 1.3)
        y += row_h + ctx.gap(26)
        ctx.hline(xl, xr, y - ctx.gap(10), MUTED + (50,), 1)
        y += ctx.gap(4)

    meta = _meta_items(ctx, info, 30)
    if info.location and info.title:
        mf = ctx.font(ctx.fs(30), "medium")
        meta = [("t", info.location, mf, MUTED)] + ([("d", ctx.fs(9), GOLD)] + meta if meta else [])
    if meta:
        ctx.row("meta", meta, xr, y + ctx.fs(30) * 0.82, ctx.gap(22), inner)
        y += ctx.fs(30) + ctx.gap(8)

    ctx.check_bottom(y, 1600, "minimal")
    ctx.brand_center(1662, 30, GOLD)


TEMPLATES: dict = {
    "editorial": tpl_editorial,
    "modern": tpl_modern,
    "minimal": tpl_minimal,
}


# ==================== CORE RENDER ====================

GROW_CAP = {"editorial": 150, "modern": 200, "minimal": 200}


SHIFT_OK = {"editorial", "minimal"}


def _render_once(name: str, tight: int, info: Info, photo: Image.Image,
                 extra: int = 0, shift: int = 0) -> Ctx:
    ctx = Ctx(tight)
    ctx.extra = extra
    ctx.shift = shift
    TEMPLATES[name](ctx, info, photo)
    return ctx


def render_story(info: Info, photo: Image.Image, template: str) -> Image.Image:
    """
    رندر با تلاش مجدد در سطوح فشرده‌تر؛ در نهایت قالب minimal.
    اگر محتوا کوتاه باشد و پایین بوم خالی بماند، یک پاس دوم ارتفاع ناحیه‌ی عکس را زیاد می‌کند.
    """
    attempts = [(template, t) for t in range(len(TIGHT_FONT_SCALE))]
    if template != "minimal":
        attempts += [("minimal", t) for t in range(len(TIGHT_FONT_SCALE))]
    last_err: Optional[Exception] = None
    for name, tight in attempts:
        try:
            ctx = _render_once(name, tight, info, photo)
            free = ctx.limit - ctx.end_y
            if free > 60:                                   # پاس دوم: پر کردن فضای خالی
                try:
                    grown = _render_once(name, tight, info, photo,
                                         extra=int(min(free - 20, GROW_CAP[name])))
                    ctx = grown
                except LayoutError as e:
                    log.info("[STORY] grow pass skipped: %s", e)
            free2 = ctx.limit - ctx.end_y
            if name in SHIFT_OK and free2 > 90:             # پاس سوم: تعادل عمودی متن
                try:
                    ctx = _render_once(name, tight, info, photo, extra=ctx.extra,
                                       shift=int(min(free2 // 2, 140)))
                except LayoutError as e:
                    log.info("[STORY] shift pass skipped: %s", e)
            img = ctx.finish()
            if img.size != (STORY_W, STORY_H):
                raise LayoutError(f"ابعاد نادرست {img.size}")
            if name != template or tight:
                log.info("[STORY] template=%s tight=%d (requested %s)", name, tight, template)
            return img
        except LayoutError as e:
            last_err = e
            log.info("[STORY] layout retry (%s, tight=%d): %s", name, tight, e)
    raise RuntimeError(f"چیدمان در هیچ حالتی جا نشد: {last_err}")


def _safe_code(code) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(code or ""))[:20] or "x"


def _export(img: Image.Image, code, fmt: str) -> str:
    fmt = (fmt or "png").lower().lstrip(".")
    ext = "jpg" if fmt in ("jpg", "jpeg") else "png"
    name = f"story_{_safe_code(code)}_{uuid.uuid4().hex[:6]}.{ext}"
    out = os.path.join(OUTPUT_DIR, name)
    tmp = out + ".tmp"
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    try:
        with open(tmp, "wb") as f:
            if ext == "jpg":
                img.save(f, "JPEG", quality=95, subsampling=0, optimize=True)
            else:
                img.save(f, "PNG", optimize=True)
        with Image.open(tmp) as chk:         # اعتبارسنجی خروجی
            chk.verify()
        with Image.open(tmp) as chk:
            if chk.size != (STORY_W, STORY_H):
                raise ValueError(f"unexpected size {chk.size}")
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return out


def make_story(prop: dict, image_urls: list, template: Optional[str] = None,
               output_format: str = "png") -> Optional[str]:
    """
    استوری می‌سازد و مسیر فایل PNG را برمی‌گرداند. اگر عکس سالمی نبود، None.

    template / output_format اختیاری‌اند؛ فراخوانی قدیمی make_story(prop, urls) بدون تغییر کار می‌کند.
    """
    _ensure_fonts()
    info = extract_info(prop)

    photo = _fetch_best_photo(list(image_urls or []))
    if photo is None:
        return None

    chosen = template if template in TEMPLATES else select_template(prop, info)
    with _RENDER_SEM:
        try:
            img = render_story(info, photo, chosen)
            return _export(img, (prop or {}).get("code"), output_format)
        except Exception as e:
            log.exception("[STORY] render failed: %s", e)
            return None


# ==================== PUBLIC API (از ربات) ====================

async def create_story_for_property(client, chat_id, state, prop, send_text, typing):
    """
    نقطه‌ی ورود از ربات:
    1) ساخت استوری باکیفیت
    2) ارسال عکس + لینک باز کردن اینستاگرام
    3) کاربر با یک کلیک به اینستاگرام می‌رود و استوری را آپلود می‌کند
    """
    await typing(chat_id, 0.6)

    try:
        from config import IMAGE_PROXY, CDN_BASE
    except Exception as e:
        log.error("[STORY] config import failed: %s", e)
        await send_text(chat_id, "⚠️ تنظیمات عکس در دسترس نیست.")
        return

    urls = []
    for img in (prop.get("images") or [])[:3]:
        path = img.get("image") if isinstance(img, dict) else str(img)
        if path:
            urls.append(f"{IMAGE_PROXY}?url={CDN_BASE}/{path}&w=1600&q=95")

    if not urls:
        await send_text(chat_id, "⚠️ این آگهی عکسی نداره که استوری ازش بسازم.")
        return

    await send_text(chat_id, "🎨 دارم استوری خوشگلت رو با کیفیت بالا می‌سازم...")

    path = None
    try:
        loop = asyncio.get_running_loop()
        # دانلود و پردازش تصویر در thread جدا تا event loop ربات بلاک نشود
        path = await loop.run_in_executor(None, make_story, prop, urls)
    except Exception as e:
        log.exception("[STORY] build failed: %s", e)

    if not path or not os.path.exists(path):
        await send_text(chat_id, "😕 ساخت استوری ناموفق بود. دوباره تلاش کن.")
        return

    helper_caption = (
        f"📸 *استوری آگهی* کد `{prop.get('code', '')}`\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "✅ استوری آماده است (۱۰۸۰×۱۹۲۰، مخصوص اینستاگرام)\n\n"
        "📥 *برای انتشار:*\n"
        "۱️⃣ عکس بالا را ذخیره کن (نگه‌دار → ذخیره)\n"
        "۲️⃣ دکمه‌ی زیر را بزن تا اینستاگرام باز شود\n"
        "۳️⃣ روی + استوری بزن\n"
        "۴️⃣ عکس را از گالری انتخاب کن\n"
        "۵️⃣ منتشر کن 🎉"
    )

    insta_kb = None
    try:
        from baleRobot import InlineKeyboardMarkup
        insta_kb = InlineKeyboardMarkup.quick([
            [("📷 باز کردن اینستاگرام", "https://www.instagram.com/")],
        ])
    except Exception:
        pass

    try:
        with open(path, "rb") as f:
            try:
                await client.send_photo(chat_id, f, caption=helper_caption,
                                        reply_markup=insta_kb)
            except Exception:
                f.seek(0)
                await client.send_photo(chat_id, f, caption=helper_caption)
    except Exception as e:
        log.exception("[STORY] send failed: %s", e)
        await send_text(chat_id, "⚠️ ارسال استوری ناموفق بود.")
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


def cleanup_old_stories(max_age_hours=24):
    """پاکسازی فایل‌های قدیمی (و tmp های جامانده) در پوشه‌ی stories."""
    cutoff = time.time() - (max_age_hours * 3600)
    if not os.path.isdir(OUTPUT_DIR):
        return
    try:
        for name in os.listdir(OUTPUT_DIR):
            p = os.path.join(OUTPUT_DIR, name)
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
    except Exception as e:
        log.warning("[STORY] cleanup failed: %s", e)
