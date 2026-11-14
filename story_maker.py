# story_maker.py
"""
استوری‌ساز ملک تبریز — نسخه ۲
================================
تولید استوری اینستاگرام باکیفیت (1080×1920) از آگهی‌های ملک تبریز
با طراحی سنگین، حرفه‌ای، و تم اختصاصی.

نصب پیش‌نیاز:
    pip install Pillow requests
"""

import io
import os
import re
import time
import uuid
from pathlib import Path
from typing import Optional

import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

# ==================== CONFIG ====================

STORY_W, STORY_H = 1080, 1920
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(BASE_DIR, "fonts")
OUTPUT_DIR = os.path.join(BASE_DIR, "stories")
os.makedirs(FONT_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# --- تم رنگی (قابل ویرایش) ---
THEME = {
    "primary":      (12, 30, 58),      # سرمه‌ای عمیق
    "primary_dark": (6, 15, 30),       # سرمه‌ای خیلی تیره
    "accent":       (212, 168, 74),    # طلایی گرم
    "accent_light": (240, 205, 120),   # طلایی روشن
    "text":         (245, 245, 248),   # سفید مایل به گرم
    "muted":        (185, 192, 205),   # خاکستری روشن
    "divider":      (212, 168, 74),
}

FONT_URLS = {
    "Vazirmatn-Bold.ttf": "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf",
    "Vazirmatn-Medium.ttf": "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Medium.ttf",
    "Vazirmatn-Regular.ttf": "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Regular.ttf",
}

_FONTS_READY = False


# ==================== UTIL ====================

def _ensure_fonts():
    global _FONTS_READY
    if _FONTS_READY:
        return
    for name, url in FONT_URLS.items():
        path = os.path.join(FONT_DIR, name)
        if os.path.exists(path) and os.path.getsize(path) > 10000:
            continue
        try:
            r = requests.get(url, timeout=25)
            if r.status_code == 200 and len(r.content) > 10000:
                with open(path, "wb") as f:
                    f.write(r.content)
                print(f"[STORY] font: {name}")
        except Exception as e:
            print(f"[STORY] font failed {name}: {e}")
    _FONTS_READY = True


def _font(size: int, weight="bold") -> ImageFont.FreeTypeFont:
    name_map = {
        "bold": "Vazirmatn-Bold.ttf",
        "medium": "Vazirmatn-Medium.ttf",
        "regular": "Vazirmatn-Regular.ttf",
    }
    path = os.path.join(FONT_DIR, name_map.get(weight, "Vazirmatn-Bold.ttf"))
    if os.path.exists(path):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except Exception:
        return ImageFont.load_default()


def _fa(x) -> str:
    return str(x).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _money_words(amount) -> str:
    try:
        n = int(amount)
    except (ValueError, TypeError):
        return str(amount or "-")
    if n <= 0:
        return "توافقی"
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
    return " و ".join(parts) + " تومان"


def _wrap_text(draw, text, font, max_width):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _download_image_highres(url: str, timeout=30) -> Optional[bytes]:
    """دانلود عکس با بالاترین کیفیت ممکن."""
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://www.melketabriz.com/",
        }
        r = requests.get(url, headers=headers, timeout=timeout,
                         proxies={"http": None, "https": None})
        if r.status_code == 200 and len(r.content) > 1000:
            return r.content
    except Exception as e:
        print(f"[STORY] image download failed: {e}")
    return None


# ==================== CORE RENDER ====================

def _prepare_background(img_bytes: bytes) -> Image.Image:
    """
    عکس خام → کانواس استوری با:
    - کیفیت بالا (Lanczos)
    - blur کنترل‌شده‌ی پس‌زمینه
    - گرادیان تیره‌ی حرفه‌ای
    - قاب طلایی نازک دور عکس اصلی
    """
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")

    # بزرگ‌تر کردن اول (برای کیفیت بهتر)
    if max(img.size) < 1600:
        scale = 1600 / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)),
                         Image.LANCZOS)

    # افزایش جزئی کنتراست و اشباع
    img = ImageEnhance.Contrast(img).enhance(1.05)
    img = ImageEnhance.Color(img).enhance(1.08)

    # Crop به نسبت 9:16
    target_ratio = STORY_W / STORY_H
    w, h = img.size
    cur_ratio = w / h
    if cur_ratio > target_ratio:
        new_w = int(h * target_ratio)
        img = img.crop(((w - new_w) // 2, 0, (w + new_w) // 2, h))
    else:
        new_h = int(w / target_ratio)
        img = img.crop((0, (h - new_h) // 2, w, (h + new_h) // 2))

    img = img.resize((STORY_W, STORY_H), Image.LANCZOS)

    # پس‌زمینه‌ی blur شده
    blurred = img.filter(ImageFilter.GaussianBlur(radius=22))
    canvas = blurred.copy()

    # عکس اصلی در مرکز
    main_h = int(STORY_H * 0.60)
    main_w = int(STORY_W * 0.92)
    main_img = img.resize((main_w, main_h), Image.LANCZOS)

    # ماسک گوشه‌ی گرد
    radius = 32
    mask = Image.new("L", (main_w, main_h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, main_w, main_h), radius=radius, fill=255)

    # قاب طلایی دوتایی
    frame_pad = 6
    frame_thick = 3
    frame = Image.new("RGBA",
                      (main_w + (frame_pad + frame_thick) * 2,
                       main_h + (frame_pad + frame_thick) * 2),
                      (0, 0, 0, 0))
    fd = ImageDraw.Draw(frame)
    outer_r = radius + frame_pad + frame_thick
    fd.rounded_rectangle(
        (0, 0, frame.width, frame.height),
        radius=outer_r,
        fill=THEME["primary_dark"] + (255,)
    )
    inner_r = radius + frame_pad
    fd.rounded_rectangle(
        (frame_thick, frame_thick,
         frame.width - frame_thick, frame.height - frame_thick),
        radius=inner_r,
        fill=THEME["accent"] + (255,)
    )

    # جای‌گذاری
    ox = (STORY_W - frame.width) // 2
    oy = int(STORY_H * 0.13)
    canvas.paste(frame, (ox, oy), frame)

    rounded_main = Image.new("RGB", (main_w, main_h), (0, 0, 0))
    rounded_main.paste(main_img, (0, 0), mask)
    canvas.paste(rounded_main, (ox + frame_pad + frame_thick,
                                oy + frame_pad + frame_thick))

    # گرادیان تیره از پایین
    gradient = Image.new("L", (1, STORY_H), 0)
    for y in range(STORY_H):
        ratio = max(0, (y - STORY_H * 0.42) / (STORY_H * 0.58))
        gradient.putpixel((0, y), int(255 * ratio ** 1.3))
    gradient = gradient.resize((STORY_W, STORY_H))
    black = Image.new("RGB", (STORY_W, STORY_H), (5, 10, 22))
    canvas = Image.composite(black, canvas, gradient)

    return canvas


def _draw_brand(draw):
    """لوگوی متنی برند بالا راست."""
    font = _font(42, "bold")
    text = "ملک تبریز"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 28, 16
    x = STORY_W - tw - pad_x * 2 - 40
    y = 60
    box = (x, y, x + tw + pad_x * 2, y + th + pad_y * 2)
    draw.rounded_rectangle(box, radius=18,
                           fill=THEME["primary_dark"] + (230,),
                           outline=THEME["accent"], width=2)
    draw.text((x + pad_x, y + pad_y - bbox[1] // 2 + 4),
              text, font=font, fill=THEME["accent"])


def _draw_badge(draw, text):
    """برچسب نوع معامله بالا چپ."""
    font = _font(32, "bold")
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 24, 12
    x, y = 40, 60
    box = (x, y, x + tw + pad_x * 2, y + th + pad_y * 2)
    draw.rounded_rectangle(box, radius=14, fill=THEME["accent"] + (255,))
    draw.text((x + pad_x, y + pad_y - bbox[1] // 2 + 2),
              text, font=font, fill=THEME["primary_dark"])


def _draw_info_card(draw, prop: dict):
    """کارت اطلاعات در پایین استوری — سنگین، تمیز، حرفه‌ای."""
    pad_x = 70
    w = STORY_W - pad_x * 2
    x = pad_x
    y = int(STORY_H * 0.665)

    # ---- عنوان ----
    font_title = _font(56, "bold")
    title = str(prop.get("title") or "آگهی ملک")
    title_lines = _wrap_text(draw, title, font_title, w)[:2]
    for line in title_lines:
        draw.text((x, y), line, font=font_title, fill=THEME["text"])
        y += 72

    # ---- موقعیت ----
    font_meta = _font(36, "medium")
    area = (prop.get("area") or "").strip()
    city = (prop.get("city") or "تبریز").strip()
    loc = f"{city}  ›  {area}" if area else city
    draw.text((x, y), f"📍  {loc}", font=font_meta, fill=THEME["muted"])
    y += 60

    # ---- خط جداکننده‌ی طلایی ----
    draw.line([(x, y), (x + w, y)], fill=THEME["accent"], width=2)
    y += 30

    # ---- قیمت (بلوک اصلی) ----
    font_label = _font(26, "regular")
    font_price = _font(62, "bold")

    is_rental = bool(prop.get("is_rental"))
    if is_rental:
        # ودیعه
        draw.text((x, y), "ودیعه", font=font_label, fill=THEME["muted"])
        y += 36
        dep = _money_words(prop.get("deposit"))
        draw.text((x, y), dep, font=font_price, fill=THEME["accent"])
        y += 80

        # اجاره
        draw.text((x, y), "اجاره ماهانه", font=font_label, fill=THEME["muted"])
        y += 36
        rent = _money_words(prop.get("rent"))
        font_rent = _font(46, "bold")
        draw.text((x, y), rent, font=font_rent, fill=THEME["text"])
        y += 62
    else:
        draw.text((x, y), "قیمت کل", font=font_label, fill=THEME["muted"])
        y += 36
        price = _money_words(prop.get("price"))
        draw.text((x, y), price, font=font_price, fill=THEME["accent"])
        y += 82

    # ---- متراژ و کد ----
    font_small = _font(30, "medium")
    space = prop.get("space")
    code = prop.get("code")
    meta_parts = []
    if space:
        meta_parts.append(f"📐  {_fa(space)} متر")
    if code:
        meta_parts.append(f"🔖  کد {_fa(code)}")
    if meta_parts:
        draw.text((x, y), "        ".join(meta_parts),
                  font=font_small, fill=THEME["muted"])
        y += 56

    # ---- خط جداکننده ----
    draw.line([(x, y), (x + w, y)], fill=THEME["divider"], width=1)
    y += 24

    # ---- CTA ----
    font_cta = _font(32, "bold")
    cta = "برای اطلاعات بیشتر دایرکت بدید  📩"
    draw.text((x, y), cta, font=font_cta, fill=THEME["accent_light"])


def make_story(prop: dict, image_urls: list) -> Optional[str]:
    """
    استوری می‌سازد و مسیر فایل PNG را برمی‌گرداند.
    اگر عکسی نبود، None.
    """
    _ensure_fonts()

    bg_bytes = None
    for url in image_urls:
        data = _download_image_highres(url)
        if data:
            bg_bytes = data
            break
    if bg_bytes is None:
        return None

    canvas = _prepare_background(bg_bytes)
    draw = ImageDraw.Draw(canvas, "RGBA")

    # برند + برچسب
    _draw_brand(draw)
    if prop.get("is_rental"):
        _draw_badge(draw, "رهن و اجاره")
    else:
        _draw_badge(draw, "فروش")

    # کارت اطلاعات
    _draw_info_card(draw, prop)

    # خروجی PNG برای کیفیت حداکثری
    out_name = f"story_{prop.get('code', 'x')}_{uuid.uuid4().hex[:6]}.png"
    out_path = os.path.join(OUTPUT_DIR, out_name)
    canvas.save(out_path, "PNG", optimize=True)
    return out_path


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
        print(f"[STORY] config import failed: {e}")
        await send_text(chat_id, "⚠️ تنظیمات عکس در دسترس نیست.")
        return

    # استفاده از عرض بالا برای کیفیت بهتر
    urls = []
    for img in (prop.get("images") or [])[:3]:
        path = img.get("image") if isinstance(img, dict) else str(img)
        if path:
            urls.append(f"{IMAGE_PROXY}?url={CDN_BASE}/{path}&w=1600&q=95")

    if not urls:
        await send_text(chat_id, "⚠️ این آگهی عکسی نداره که استوری ازش بسازم.")
        return

    await send_text(chat_id, "🎨 دارم استوری خوشگلت رو با کیفیت بالا می‌سازم...")

    try:
        import asyncio
        loop = asyncio.get_event_loop()
        path = await loop.run_in_executor(None, make_story, prop, urls)
    except Exception as e:
        print(f"[STORY] build failed: {e}")
        path = None

    if not path or not os.path.exists(path):
        await send_text(chat_id, "😕 ساخت استوری ناموفق بود. دوباره تلاش کن.")
        return

    # پیام راهنما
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

    # دکمه‌ی باز کردن اینستاگرام (لینک مستقیم)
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
                await client.send_photo(chat_id, f, caption=helper_caption)
    except Exception as e:
        print(f"[STORY] send failed: {e}")
        await send_text(chat_id, "⚠️ ارسال استوری ناموفق بود.")
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


def cleanup_old_stories(max_age_hours=24):
    """پاکسازی فایل‌های قدیمی پوشه‌ی stories."""
    now = time.time()
    cutoff = now - (max_age_hours * 3600)
    try:
        for name in os.listdir(OUTPUT_DIR):
            p = os.path.join(OUTPUT_DIR, name)
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
    except Exception as e:
        print(f"[STORY] cleanup failed: {e}")