# bot.py
import json
import time
import io
import os
import shutil
import datetime
import threading
import requests
import telebot
from telebot import types

from config_tel import BOT_TOKEN
from database import (init_db, save_user_filters, get_user_filters,
                      get_setting, set_setting, is_property_sent, mark_property_sent)
from api_client import (iter_properties_pages, count_properties,
                        build_image_url, format_property_message)

bot = telebot.TeleBot(BOT_TOKEN)

user_filters_cache = {}
active_sessions = {}
# ذخیره فایل‌های در حال ثبت (فروش)
file_submissions = {}  # chat_id -> dict

IMAGES_DIR = "downloaded_images"
os.makedirs(IMAGES_DIR, exist_ok=True)

BATCH_SIZE = 10


# ==================== LOG ====================

def log(tag, msg):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}")


def log_bot(msg): log("BOT", msg)
def log_error(msg): log("ERROR", msg)
def log_cleanup(msg): log("CLEANUP", msg)


# ==================== PROGRESS BAR ====================

def make_progress_bar(current, total, length=12):
    if total <= 0:
        return "▱" * length
    filled = min(int(length * current / total), length)
    bar = "█" * filled + "░" * (length - filled)
    percent = int(100 * current / total) if total else 0
    return f"<code>{bar}</code>  <b>{percent}%</b>"


# ==================== CANCEL-AWARE SLEEP ====================

def cancel_aware_sleep(session, total_seconds, step=0.1):
    elapsed = 0.0
    while elapsed < total_seconds:
        if session and session.get("cancel"):
            return True
        time.sleep(step)
        elapsed += step
    if session and session.get("cancel"):
        return True
    return False


# ==================== KEYBOARDS ====================

def welcome_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🏷 فروش (ثبت فایل)", callback_data="welcome=فروش"),
        types.InlineKeyboardButton("🛒 خرید", callback_data="welcome=خرید"),
    )
    markup.add(
        types.InlineKeyboardButton("🔑 رهن و اجاره", callback_data="welcome=رهن و اجاره"),
    )
    markup.add(
        types.InlineKeyboardButton("📢 ارسال به کانال", callback_data="welcome_channel"),
    )
    markup.add(
        types.InlineKeyboardButton("⚙️ تنظیمات", callback_data="menu_settings"),
    )
    return markup


def main_reply_keyboard():
    markup = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
    markup.add(
        types.KeyboardButton("🏠 شروع مجدد"),
        types.KeyboardButton("📢 ارسال به کانال"),
    )
    markup.add(
        types.KeyboardButton("⚙️ تنظیمات"),
        types.KeyboardButton("ℹ️ راهنما"),
    )
    return markup


def send_cancel_keyboard():
    markup = types.ReplyKeyboardMarkup(row_width=1, resize_keyboard=True)
    markup.add(types.KeyboardButton("🛑 توقف"))
    return markup


def continue_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("✅ بله، ادامه بده", callback_data="continue_yes"),
        types.InlineKeyboardButton("❌ نه، کافیه", callback_data="continue_no"),
    )
    return markup


# ==================== INLINE MENUS (SEARCH WIZARD) ====================

def wizard_step2_ptype():
    markup = types.InlineKeyboardMarkup(row_width=2)
    for label, val in [("🏢 آپارتمان", "آپارتمان"), ("🏡 ویلا", "ویلا"),
                       ("🏠 خانه", "خانه"), ("🌍 زمین", "زمین"), ("🏪 مغازه", "مغازه")]:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"wiz_ptype={val}"))
    markup.add(
        types.InlineKeyboardButton("⏭ مهم نیست", callback_data="wiz_skip_ptype"),
        types.InlineKeyboardButton("⬅️ بازگشت", callback_data="wiz_back_welcome"),
    )
    return markup


def wizard_step3_space():
    markup = types.InlineKeyboardMarkup(row_width=2)
    for label, val in [("📏 زیر ۵۰ متر", "0,50"), ("📏 ۵۰ تا ۱۰۰", "50,100"),
                       ("📏 ۱۰۰ تا ۱۵۰", "100,150"), ("📏 ۱۵۰ تا ۲۰۰", "150,200"),
                       ("📏 بالای ۲۰۰", "200,10000")]:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"wiz_space={val}"))
    markup.add(
        types.InlineKeyboardButton("⏭ مهم نیست", callback_data="wiz_skip_space"),
        types.InlineKeyboardButton("⬅️ بازگشت", callback_data="wiz_back_step2"),
    )
    return markup


def wizard_step4_price():
    markup = types.InlineKeyboardMarkup(row_width=2)
    for label, val in [("💵 زیر ۵ میلیارد", "0,5000000000"),
                       ("💵 ۵ تا ۱۰ میلیارد", "5000000000,10000000000"),
                       ("💵 ۱۰ تا ۲۰ میلیارد", "10000000000,20000000000"),
                       ("💵 بالای ۲۰ میلیارد", "20000000000,100000000000")]:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"wiz_price={val}"))
    markup.add(
        types.InlineKeyboardButton("⏭ مهم نیست", callback_data="wiz_skip_price"),
        types.InlineKeyboardButton("⬅️ بازگشت", callback_data="wiz_back_step3"),
    )
    return markup


def wizard_summary(chat_id, target):
    filters = get_filters(chat_id)
    text = (
        "📋 <b>خلاصه انتخاب‌های شما:</b>\n\n"
        + summarize_filters(filters)
        + "\n\n<b>آماده شروع هستید؟</b>"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    if target == "channel":
        markup.add(types.InlineKeyboardButton("🚀 بله، شروع ارسال به کانال",
                                              callback_data="start_channel"))
    else:
        markup.add(types.InlineKeyboardButton("🚀 بله، شروع جستجو",
                                              callback_data="start_private"))
    markup.add(types.InlineKeyboardButton("🔄 از اول انتخاب کنم", callback_data="wiz_restart"))
    markup.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="menu_main"))
    return text, markup


# ==================== FILE SUBMISSION (FOR SALE) ====================

def sale_step1_ptype():
    """مرحله ۱ ثبت فایل: نوع ملک"""
    markup = types.InlineKeyboardMarkup(row_width=2)
    for label, val in [("🏢 آپارتمان", "آپارتمان"), ("🏡 ویلا", "ویلا"),
                       ("🏠 خانه", "خانه"), ("🌍 زمین", "زمین"), ("🏪 مغازه", "مغازه")]:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"sale_ptype={val}"))
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step2_region():
    """مرحله ۲: منطقه (متن آزاد)"""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step3_area():
    """مرحله ۳: متراژ (متن آزاد)"""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step4_rooms():
    """مرحله ۴: تعداد اتاق"""
    markup = types.InlineKeyboardMarkup(row_width=3)
    for i in range(0, 6):
        markup.add(types.InlineKeyboardButton(f"{i} اتاق", callback_data=f"sale_rooms={i}"))
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step5_floor():
    """مرحله ۵: طبقه"""
    markup = types.InlineKeyboardMarkup(row_width=3)
    for i in range(0, 11):
        markup.add(types.InlineKeyboardButton(f"طبقه {i}", callback_data=f"sale_floor={i}"))
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step6_year():
    """مرحله ۶: سال ساخت (متن آزاد)"""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step7_parking():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("✅ دارد", callback_data="sale_parking=دارد"),
        types.InlineKeyboardButton("❌ ندارد", callback_data="sale_parking=ندارد"),
    )
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step8_elevator():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("✅ دارد", callback_data="sale_elevator=دارد"),
        types.InlineKeyboardButton("❌ ندارد", callback_data="sale_elevator=ندارد"),
    )
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step9_price():
    """مرحله ۹: قیمت (متن آزاد)"""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_step10_phone():
    """مرحله ۱۰: شماره تماس"""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"))
    return markup


def sale_summary(chat_id):
    data = file_submissions.get(chat_id, {})
    text = (
        "📋 <b>خلاصه فایل شما:</b>\n\n"
        f"🏢 نوع ملک: <b>{data.get('ptype', '؟')}</b>\n"
        f"📍 منطقه: <b>{data.get('region', '؟')}</b>\n"
        f"📏 متراژ: <b>{data.get('area', '؟')} متر</b>\n"
        f"🛏 اتاق: <b>{data.get('rooms', '؟')}</b>\n"
        f"🏗 طبقه: <b>{data.get('floor', '؟')}</b>\n"
        f"📅 سال ساخت: <b>{data.get('year', '؟')}</b>\n"
        f"🚗 پارکینگ: <b>{data.get('parking', '؟')}</b>\n"
        f"🛗 آسانسور: <b>{data.get('elevator', '؟')}</b>\n"
        f"💰 قیمت: <b>{data.get('price', '؟')} تومان</b>\n"
        f"📞 تماس: <b>{data.get('phone', '؟')}</b>\n\n"
        f"<b>تایید می‌کنید؟</b>"
    )
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("✅ بله، ثبت کن", callback_data="sale_confirm"),
        types.InlineKeyboardButton("❌ لغو", callback_data="sale_cancel"),
    )
    return text, markup


# ==================== FILTER HELPERS ====================

def get_filters(chat_id) -> dict:
    if chat_id in user_filters_cache:
        return user_filters_cache[chat_id]
    raw = get_user_filters(chat_id)
    if raw:
        try:
            user_filters_cache[chat_id] = json.loads(raw)
        except json.JSONDecodeError:
            user_filters_cache[chat_id] = {}
    else:
        user_filters_cache[chat_id] = {}
    return user_filters_cache[chat_id]


def save_filters(chat_id, filters: dict):
    user_filters_cache[chat_id] = filters
    save_user_filters(chat_id, json.dumps(filters, ensure_ascii=False))


def summarize_filters(filters: dict) -> str:
    if not filters:
        return "👌 <i>هیچ محدودیتی انتخاب نکردی — همه آگهی‌ها نمایش داده می‌شوند.</i>"
    lines = []
    if "tradeTypeName" in filters:
        lines.append(f"• 🏷 نوع: <b>{filters['tradeTypeName']}</b>")
    if "propertyTypeName" in filters:
        lines.append(f"• 🏢 ملک: <b>{filters['propertyTypeName']}</b>")
    if "inputs[space][gte]" in filters or "inputs[space][lte]" in filters:
        gte = filters.get("inputs[space][gte]", "؟")
        lte = filters.get("inputs[space][lte]", "؟")
        lines.append(f"• 📏 متراژ: <b>{gte} تا {lte}</b> متر")
    if "inputs[totalPrice][gte]" in filters or "inputs[totalPrice][lte]" in filters:
        gte = filters.get("inputs[totalPrice][gte]", 0)
        lte = filters.get("inputs[totalPrice][lte]", 0)
        lines.append(f"• 💵 قیمت: <b>{int(gte):,} تا {int(lte):,}</b>")
    return "\n".join(lines) if lines else "👌 <i>همه آگهی‌ها</i>"


# ==================== IMAGE / SEND ====================

IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "image/webp,image/apng,image/*,*/*;q=0.8",
    "Referer": "https://www.melketabriz.com/",
}

NO_PROXY = {"http": None, "https": None}


def download_and_save_image(img_path, save_dir, filename, session=None, max_retries=2):
    img_url = build_image_url(img_path, width=750, quality=70)
    filepath = os.path.join(save_dir, filename)
    for attempt in range(1, max_retries + 1):
        if session and session.get("cancel"):
            return None
        try:
            resp = requests.get(img_url, timeout=(10, 30),
                                headers=IMAGE_HEADERS, proxies=NO_PROXY)
            if resp.status_code == 200 and len(resp.content) > 500:
                with open(filepath, "wb") as f:
                    f.write(resp.content)
                return filepath
        except Exception as e:
            log_error(f"download attempt {attempt} failed: {e}")
        if attempt < max_retries:
            if cancel_aware_sleep(session, 2):
                return None
    return None


def cleanup_property_images(code):
    folder = os.path.join(IMAGES_DIR, str(code))
    if os.path.isdir(folder):
        try:
            shutil.rmtree(folder)
        except Exception as e:
            log_error(f"cleanup failed: {e}")


def cleanup_all_old_images():
    if os.path.isdir(IMAGES_DIR):
        try:
            shutil.rmtree(IMAGES_DIR)
            os.makedirs(IMAGES_DIR, exist_ok=True)
            log_cleanup("cleared old images")
        except Exception as e:
            log_error(f"startup cleanup failed: {e}")


def send_property_with_photos(chat_id, prop, max_photos=5, session=None):
    if session and session.get("cancel"):
        return False

    text = format_property_message(prop)
    images = prop.get("images", [])[:max_photos]
    code = prop.get("code", "unknown")

    if not images:
        try:
            bot.send_message(chat_id, text, parse_mode="HTML",
                             disable_web_page_preview=False)
        except Exception as e:
            log_error(f"send_message failed: {e}")
        return True

    save_dir = os.path.join(IMAGES_DIR, str(code))
    os.makedirs(save_dir, exist_ok=True)

    saved_paths = []
    for idx, img in enumerate(images, start=1):
        if session and session.get("cancel"):
            cleanup_property_images(code)
            return False
        path = download_and_save_image(img["image"], save_dir, f"{code}_{idx}.jpg",
                                       session=session)
        if path:
            saved_paths.append(path)

    if session and session.get("cancel"):
        cleanup_property_images(code)
        return False

    if not saved_paths:
        try:
            bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception as e:
            log_error(f"fallback failed: {e}")
        cleanup_property_images(code)
        return True

    if len(saved_paths) == 1:
        try:
            with open(saved_paths[0], "rb") as f:
                bot.send_photo(chat_id, f, caption=text, parse_mode="HTML")
        except Exception as e:
            log_error(f"single photo failed: {e}")
        finally:
            cleanup_property_images(code)
        return True

    media = []
    opened_files = []
    try:
        for idx, path in enumerate(saved_paths):
            f = open(path, "rb")
            opened_files.append(f)
            if idx == 0:
                media.append(types.InputMediaPhoto(media=f, caption=text,
                                                   parse_mode="HTML"))
            else:
                media.append(types.InputMediaPhoto(media=f))
        bot.send_media_group(chat_id, media)
    except Exception as e:
        log_error(f"media_group failed: {e}")
        for idx, path in enumerate(saved_paths):
            try:
                with open(path, "rb") as f:
                    if idx == 0:
                        bot.send_photo(chat_id, f, caption=text, parse_mode="HTML")
                    else:
                        bot.send_photo(chat_id, f)
                time.sleep(0.5)
            except Exception as e2:
                log_error(f"fallback photo failed: {e2}")
    finally:
        for f in opened_files:
            try:
                f.close()
            except Exception:
                pass
        cleanup_property_images(code)
    return True


# ==================== SESSION ENGINE ====================

def _get_or_create_generator(session, filters):
    if session.get("generator") is None:
        session["generator"] = iter_properties_pages(
            filters, limit=24, max_pages=20,
            cancel_check=lambda: session.get("cancel", False)
        )
    return session["generator"]


def _fill_buffer(session, filters, needed):
    buf = session["buffer"]
    if len(buf) >= needed:
        return

    gen = _get_or_create_generator(session, filters)
    while len(buf) < needed:
        if session.get("cancel"):
            return
        try:
            page_num, props, is_last = next(gen)
            session["page"] = page_num
            if session["target"] == "channel":
                for p in props:
                    if not is_property_sent(p.get("code")):
                        buf.append(p)
                    else:
                        session["skipped"] += 1
            else:
                buf.extend(props)
            if is_last:
                session["done"] = True
                break
        except StopIteration:
            session["done"] = True
            break
        except Exception as e:
            log_error(f"fill_buffer error: {e}")
            session["done"] = True
            break


def _send_batch(session, chat_id, target_chat_id, filters, max_photos):
    _fill_buffer(session, filters, BATCH_SIZE)
    if session.get("cancel"):
        return 0, 0, True

    batch = session["buffer"][:BATCH_SIZE]
    session["buffer"] = session["buffer"][BATCH_SIZE:]

    sent = 0
    failed = 0
    loading_id = session.get("loading_msg_id")

    for idx, prop in enumerate(batch, start=1):
        if session.get("cancel"):
            session["buffer"] = batch[idx-1:] + session["buffer"]
            return sent, failed, True

        ok = send_property_with_photos(target_chat_id, prop, max_photos=max_photos,
                                       session=session)
        if not ok and session.get("cancel"):
            session["buffer"] = batch[idx-1:] + session["buffer"]
            return sent, failed, True

        try:
            if session["target"] == "channel":
                mark_property_sent(prop.get("code"),
                                   datetime.datetime.now().isoformat())
            sent += 1
            session["sent"] += 1
        except Exception as e:
            failed += 1
            session["failed"] += 1
            log_error(f"send failed: {e}")

        current = session["sent"] + session["failed"]
        total = session.get("total_found", 0)
        remaining = max(0, total - current) if total > 0 else 0
        bar = make_progress_bar(current, total if total > 0 else current + 1)
        if loading_id:
            try:
                bot.edit_message_text(
                    f"📤 <b>در حال ارسال...</b>\n\n{bar}\n"
                    f"<b>{current}</b> از <b>{total if total > 0 else '؟'}</b> "
                    f"— <b>{remaining}</b> باقی‌مانده\n\n"
                    f"✅ موفق: <b>{session['sent']}</b>   ❌ ناموفق: <b>{session['failed']}</b>",
                    chat_id, loading_id, parse_mode="HTML")
            except Exception:
                pass

        if cancel_aware_sleep(session, 1.0):
            session["buffer"] = batch[idx:] + session["buffer"]
            return sent, failed, True

    return sent, failed, False


def run_session(chat_id):
    session = active_sessions.get(chat_id)
    if not session:
        return

    filters = session["filters"]
    max_photos = session["max_photos"]
    target_chat_id = chat_id if session["target"] == "private" else session["channel"]

    try:
        while not session.get("cancel"):
            sent, failed, cancelled = _send_batch(
                session, chat_id, target_chat_id, filters, max_photos)

            if cancelled or session.get("cancel"):
                break

            if len(session["buffer"]) == 0 and not session["done"]:
                _fill_buffer(session, filters, 1)

            remaining = len(session["buffer"]) if session["buffer"] else 0
            if remaining == 0 and session["done"]:
                break

            total = session.get("total_found", 0)
            current = session["sent"] + session["failed"]
            remaining_total = max(0, total - current) if total > 0 else remaining

            try:
                bot.send_message(
                    chat_id,
                    f"📦 <b>{BATCH_SIZE} آگهی ارسال شد!</b>\n\n"
                    f"✅ موفق تا الان: <b>{session['sent']}</b>\n"
                    f"❌ ناموفق: <b>{session['failed']}</b>\n\n"
                    f"📊 <b>{current}</b> از <b>{total if total > 0 else '؟'}</b>\n"
                    f"🔻 <b>{remaining_total}</b> آگهی دیگر مانده\n\n"
                    f"ادامه بدهم؟",
                    parse_mode="HTML",
                    reply_markup=continue_keyboard())
                session["awaiting_continue"] = True
                return
            except Exception as e:
                log_error(f"continue question failed: {e}")
                break

        _finalize_session(chat_id, cancelled=session.get("cancel", False))

    except Exception as e:
        log_error(f"run_session crashed: {e}")
        _finalize_session(chat_id, cancelled=True, error=str(e))


def _finalize_session(chat_id, cancelled=False, error=None):
    session = active_sessions.get(chat_id)
    if not session:
        return

    total = session.get("total_found", 0)
    current = session["sent"] + session["failed"]
    remaining = max(0, total - current) if total > 0 else 0

    note = ""
    if cancelled:
        note = "\n\n🛑 <b>توسط شما متوقف شد</b>"
    if error:
        note = f"\n\n❌ <b>خطا:</b> {error}"

    try:
        bot.send_message(
            chat_id,
            f"✅ <b>پایان ارسال!</b>{note}\n\n"
            f"📊 مجموع آگهی‌ها: <b>{total if total > 0 else '؟'}</b>\n"
            f"✅ ارسال‌شده: <b>{session['sent']}</b>\n"
            f"❌ ناموفق: <b>{session['failed']}</b>\n"
            f"🔻 باقی‌مانده: <b>{remaining}</b>\n\n"
            f"🏠 برای شروع مجدد، «شروع مجدد» را بزنید.",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard())
    except Exception:
        pass

    active_sessions.pop(chat_id, None)


def start_new_session(chat_id, target, channel=None):
    if chat_id in active_sessions:
        bot.send_message(chat_id, "⏳ لطفاً صبر کنید... اول ارسال فعلی را متوقف کنید (🛑 توقف).",
                         reply_markup=send_cancel_keyboard())
        return False

    filters = get_filters(chat_id)
    max_photos = int(get_setting("max_photos", "5"))

    counting_msg = bot.send_message(chat_id, "🔢 <b>در حال شمارش آگهی‌ها...</b>\n\nکمی صبر کنید...",
                                    parse_mode="HTML",
                                    reply_markup=send_cancel_keyboard())
    total_found = count_properties(filters)

    if total_found > 0:
        try:
            bot.edit_message_text(
                f"📊 <b>{total_found} آگهی پیدا شد!</b>\n\n"
                f"⏳ در حال شروع ارسال...",
                chat_id, counting_msg.message_id, parse_mode="HTML")
        except Exception:
            pass
    else:
        try:
            bot.edit_message_text(
                "⚠️ <b>تعداد کل مشخص نشد</b>\n\n"
                "ارسال شروع می‌شود ولی ممکن است تعداد باقی‌مانده دقیق نباشد.",
                chat_id, counting_msg.message_id, parse_mode="HTML")
        except Exception:
            pass

    time.sleep(1)

    loading = bot.send_message(
        chat_id,
        f"⏳ <b>شروع شد...</b>\n\n"
        f"📦 {BATCH_SIZE} آگهی در هر دسته",
        parse_mode="HTML",
        reply_markup=send_cancel_keyboard())

    active_sessions[chat_id] = {
        "cancel": False,
        "target": target,
        "channel": channel,
        "buffer": [],
        "page": 0,
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "filters": filters,
        "max_photos": max_photos,
        "generator": None,
        "done": False,
        "loading_msg_id": loading.message_id,
        "awaiting_continue": False,
        "total_found": total_found,
    }

    def worker():
        run_session(chat_id)

    threading.Thread(target=worker, daemon=True).start()
    return True


# ==================== HANDLERS ====================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    if message.chat.id in active_sessions:
        bot.send_message(message.chat.id,
                         "⏳ یک ارسال در جریان است. اول «🛑 توقف» را بزنید.",
                         reply_markup=send_cancel_keyboard())
        return

    text = (
        "👋 <b>سلام! خوش آمدید</b>\n\n"
        "🏠 من بات املاک <b>ملک تبریز</b> هستم.\n\n"
        "🤝 <b>چطور می‌توانم کمکتان کنم؟</b>\n\n"
        "🏷 <b>فروش</b> — ثبت فایل ملک شما (دقیق و کامل)\n"
        "🛒 <b>خرید</b> — جستجوی ملک برای خرید\n"
        "🔑 <b>رهن و اجاره</b> — جستجوی ملک برای رهن یا اجاره"
    )
    bot.send_message(message.chat.id, text, parse_mode="HTML",
                     reply_markup=welcome_keyboard())


@bot.message_handler(func=lambda m: m.text == "🏠 شروع مجدد")
def btn_restart(message):
    cmd_start(message)


@bot.message_handler(func=lambda m: m.text == "🛑 توقف")
def btn_cancel_send(message):
    chat_id = message.chat.id
    if chat_id in active_sessions:
        active_sessions[chat_id]["cancel"] = True
        bot.send_message(chat_id, "🛑 <b>در حال توقف...</b>",
                         parse_mode="HTML",
                         reply_markup=main_reply_keyboard())
    elif chat_id in file_submissions:
        file_submissions.pop(chat_id, None)
        bot.send_message(chat_id, "❌ ثبت فایل لغو شد.",
                         reply_markup=main_reply_keyboard())
    else:
        bot.send_message(chat_id, "ℹ️ عملیاتی در جریان نیست.",
                         reply_markup=main_reply_keyboard())


@bot.message_handler(func=lambda m: m.text == "📢 ارسال به کانال")
def btn_send_channel(message):
    chat_id = message.chat.id
    if chat_id in active_sessions or chat_id in file_submissions:
        bot.send_message(chat_id, "⏳ اول عملیات فعلی را متوقف کنید (🛑 توقف).",
                         reply_markup=send_cancel_keyboard())
        return

    channel = get_setting("channel_id")
    if not channel:
        bot.send_message(chat_id,
                         "❌ <b>کانال تنظیم نشده!</b>\n\n"
                         "ابتدا با دستور زیر تنظیم کنید:\n"
                         "<code>/setchannel -100...</code>",
                         parse_mode="HTML",
                         reply_markup=main_reply_keyboard())
        return

    save_filters(chat_id, {})
    set_setting("pending_target", "channel")
    bot.send_message(
        chat_id,
        "📢 <b>ارسال به کانال</b>\n\n"
        "نوع معامله را انتخاب کنید:",
        parse_mode="HTML",
        reply_markup=welcome_keyboard())


@bot.message_handler(func=lambda m: m.text == "⚙️ تنظیمات")
def btn_settings(message):
    channel = get_setting("channel_id", "تنظیم نشده")
    max_photos = get_setting("max_photos", "5")
    text = (
        f"<b>⚙️ تنظیمات</b>\n\n"
        f"📢 کانال مقصد: <code>{channel}</code>\n"
        f"🖼 عکس هر ملک: <b>{max_photos}</b>\n\n"
        f"<b>دستورات:</b>\n"
        f"<code>/setchannel -100...</code>\n"
        f"<code>/setphotos 5</code>"
    )
    bot.send_message(message.chat.id, text, parse_mode="HTML",
                     reply_markup=main_reply_keyboard())


@bot.message_handler(func=lambda m: m.text == "ℹ️ راهنما")
def btn_help(message):
    bot.send_message(message.chat.id,
                     "ℹ️ <b>راهنما</b>\n\n"
                     "🏷 <b>فروش:</b> ثبت دقیق فایل ملک (نوع، منطقه، متراژ، اتاق، طبقه، سال ساخت، پارکینگ، آسانسور، قیمت، تماس)\n\n"
                     "🛒 <b>خرید / رهن و اجاره:</b> جستجوی ملک با فیلتر (نوع، متراژ، قیمت)\n\n"
                     "🛑 در هر لحظه با «توقف» می‌توانید متوقف کنید.",
                     parse_mode="HTML",
                     reply_markup=main_reply_keyboard())


# ==================== COMMANDS ====================

@bot.message_handler(commands=["setchannel"])
def cmd_setchannel(message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "استفاده: /setchannel <chat_id>")
        return
    set_setting("channel_id", parts[1].strip())
    bot.reply_to(message, f"✅ کانال: <code>{parts[1].strip()}</code>",
                 parse_mode="HTML", reply_markup=main_reply_keyboard())


@bot.message_handler(commands=["setphotos"])
def cmd_setphotos(message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "استفاده: /setphotos 5")
        return
    n = int(parts[1])
    if n < 1 or n > 10:
        bot.reply_to(message, "عدد ۱ تا ۱۰")
        return
    set_setting("max_photos", str(n))
    bot.reply_to(message, f"✅ عکس: <b>{n}</b>",
                 parse_mode="HTML", reply_markup=main_reply_keyboard())


# ==================== TEXT HANDLER (for sale steps) ====================

@bot.message_handler(func=lambda m: m.chat.id in file_submissions and file_submissions[m.chat.id].get("step") in ("region", "area", "year", "price", "phone"))
def handle_sale_text_input(message):
    chat_id = message.chat.id
    sub = file_submissions.get(chat_id)
    if not sub:
        return

    step = sub.get("step")
    text = message.text.strip()

    if step == "region":
        sub["region"] = text
        sub["step"] = "area"
        bot.send_message(chat_id, "📏 <b>متراژ واحد چقدر است؟</b>\n\nمثال: ۱۲۰",
                         parse_mode="HTML", reply_markup=sale_step3_area())
    elif step == "area":
        sub["area"] = text
        sub["step"] = "rooms"
        bot.send_message(chat_id, "🛏 <b>چند اتاق دارد؟</b>",
                         parse_mode="HTML", reply_markup=sale_step4_rooms())
    elif step == "year":
        sub["year"] = text
        sub["step"] = "parking"
        bot.send_message(chat_id, "🚗 <b>پارکینگ دارد؟</b>",
                         parse_mode="HTML", reply_markup=sale_step7_parking())
    elif step == "price":
        sub["price"] = text
        sub["step"] = "phone"
        bot.send_message(chat_id, "📞 <b>شماره تماس خود را وارد کنید:</b>\n\nمثال: 09141234567",
                         parse_mode="HTML", reply_markup=sale_step10_phone())
    elif step == "phone":
        sub["phone"] = text
        text_summary, markup = sale_summary(chat_id)
        bot.send_message(chat_id, text_summary, parse_mode="HTML", reply_markup=markup)


# ==================== CALLBACK ====================

@bot.callback_query_handler(func=lambda call: True)
def handle_callback(call):
    chat_id = call.message.chat.id
    data = call.data

    if data == "menu_main":
        bot.edit_message_text("🏠 <b>منوی اصلی</b>", chat_id,
                              call.message.message_id, parse_mode="HTML")
        bot.send_message(chat_id, "👇", reply_markup=main_reply_keyboard())
        return

    if data == "menu_settings":
        channel = get_setting("channel_id", "تنظیم نشده")
        max_photos = get_setting("max_photos", "5")
        bot.edit_message_text(
            f"<b>⚙️ تنظیمات</b>\n\n📢 کانال: <code>{channel}</code>\n🖼 عکس: <b>{max_photos}</b>",
            chat_id, call.message.message_id, parse_mode="HTML")
        return

    # ✅ انتخاب از صفحه خوش‌آمد
    if data.startswith("welcome="):
        trade = data.split("=", 1)[1]
        if trade == "فروش":
            # ثبت فایل
            file_submissions[chat_id] = {"step": "ptype"}
            bot.edit_message_text(
                "🏷 <b>ثبت فایل فروش</b>\n\n"
                "🔹 <b>مرحله ۱: نوع ملک</b>\n\n"
                "چه نوع ملکی برای فروش دارید؟",
                chat_id, call.message.message_id,
                reply_markup=sale_step1_ptype(), parse_mode="HTML")
        else:
            # جستجو (خرید یا رهن و اجاره)
            filters = get_filters(chat_id)
            filters["tradeTypeName"] = trade
            save_filters(chat_id, filters)
            bot.edit_message_text(
                f"✅ <b>{trade}</b> انتخاب شد.\n\n"
                "🔹 <b>مرحله ۲: نوع ملک</b>\n\n"
                "چه نوع ملکی مد نظرتان است؟",
                chat_id, call.message.message_id,
                reply_markup=wizard_step2_ptype(), parse_mode="HTML")
        return

    if data == "welcome_channel":
        set_setting("pending_target", "channel")
        save_filters(chat_id, {})
        channel = get_setting("channel_id")
        if not channel:
            bot.answer_callback_query(call.id, "❌ ابتدا کانال تنظیم کنید", show_alert=True)
            return
        bot.edit_message_text(
            "📢 <b>ارسال به کانال</b>\n\nنوع معامله؟",
            chat_id, call.message.message_id,
            reply_markup=welcome_keyboard(), parse_mode="HTML")
        return

    # ===== SALE (ثبت فایل) CALLBACKS =====
    if data.startswith("sale_ptype="):
        ptype = data.split("=", 1)[1]
        sub = file_submissions.get(chat_id)
        if sub:
            sub["ptype"] = ptype
            sub["step"] = "region"
            bot.edit_message_text(
                f"✅ <b>{ptype}</b> انتخاب شد.\n\n"
                "📍 <b>مرحله ۲: منطقه</b>\n\n"
                "منطقه یا محله را بنویسید:\nمثال: باغمیشه",
                chat_id, call.message.message_id,
                reply_markup=sale_step2_region(), parse_mode="HTML")
        return

    if data.startswith("sale_rooms="):
        rooms = data.split("=", 1)[1]
        sub = file_submissions.get(chat_id)
        if sub:
            sub["rooms"] = rooms
            sub["step"] = "floor"
            bot.edit_message_text(
                f"✅ {rooms} اتاق.\n\n"
                "🏗 <b>مرحله ۵: طبقه</b>\n\n"
                "در چه طبقه‌ای است؟",
                chat_id, call.message.message_id,
                reply_markup=sale_step5_floor(), parse_mode="HTML")
        return

    if data.startswith("sale_floor="):
        floor = data.split("=", 1)[1]
        sub = file_submissions.get(chat_id)
        if sub:
            sub["floor"] = floor
            sub["step"] = "year"
            bot.edit_message_text(
                f"✅ طبقه {floor}.\n\n"
                "📅 <b>مرحله ۶: سال ساخت</b>\n\n"
                "سال ساخت را بنویسید:\nمثال: ۱۴۰۰",
                chat_id, call.message.message_id,
                reply_markup=sale_step6_year(), parse_mode="HTML")
        return

    if data.startswith("sale_parking="):
        parking = data.split("=", 1)[1]
        sub = file_submissions.get(chat_id)
        if sub:
            sub["parking"] = parking
            sub["step"] = "elevator"
            bot.edit_message_text(
                f"✅ پارکینگ: {parking}.\n\n"
                "🛗 <b>مرحله ۸: آسانسور</b>\n\n"
                "آسانسور دارد؟",
                chat_id, call.message.message_id,
                reply_markup=sale_step8_elevator(), parse_mode="HTML")
        return

    if data.startswith("sale_elevator="):
        elevator = data.split("=", 1)[1]
        sub = file_submissions.get(chat_id)
        if sub:
            sub["elevator"] = elevator
            sub["step"] = "price"
            bot.edit_message_text(
                f"✅ آسانسور: {elevator}.\n\n"
                "💰 <b>مرحله ۹: قیمت</b>\n\n"
                "قیمت کل را به تومان بنویسید:\nمثال: 9500000000",
                chat_id, call.message.message_id,
                reply_markup=sale_step9_price(), parse_mode="HTML")
        return

    if data == "sale_confirm":
        sub = file_submissions.pop(chat_id, None)
        if not sub:
            bot.answer_callback_query(call.id, "❌ اطلاعات یافت نشد", show_alert=True)
            return
        # ذخیره در دیتابیس (اختیاری) یا ارسال به ادمین
        admin_id = get_setting("admin_id")
        if admin_id:
            try:
                bot.send_message(int(admin_id),
                                 f"📥 <b>فایل جدید فروش</b>\n\n"
                                 f"🏢 {sub.get('ptype')}\n"
                                 f"📍 {sub.get('region')}\n"
                                 f"📏 {sub.get('area')} متر\n"
                                 f"🛏 {sub.get('rooms')} اتاق\n"
                                 f"🏗 طبقه {sub.get('floor')}\n"
                                 f"📅 {sub.get('year')}\n"
                                 f"🚗 پارکینگ: {sub.get('parking')}\n"
                                 f"🛗 آسانسور: {sub.get('elevator')}\n"
                                 f"💰 {sub.get('price')} تومان\n"
                                 f"📞 {sub.get('phone')}",
                                 parse_mode="HTML")
            except Exception as e:
                log_error(f"send to admin failed: {e}")

        bot.edit_message_text(
            "✅ <b>فایل شما با موفقیت ثبت شد!</b>\n\n"
            "کارشناسان ما در اسرع وقت با شما تماس خواهند گرفت.\n\n"
            "🏠 برای شروع مجدد، «شروع مجدد» را بزنید.",
            chat_id, call.message.message_id)
        bot.send_message(chat_id, "👇", reply_markup=main_reply_keyboard())
        return

    if data == "sale_cancel":
        file_submissions.pop(chat_id, None)
        bot.edit_message_text("❌ ثبت فایل لغو شد.", chat_id, call.message.message_id)
        bot.send_message(chat_id, "🏠", reply_markup=main_reply_keyboard())
        return

    # ===== SEARCH WIZARD CALLBACKS =====
    if data == "continue_yes":
        session = active_sessions.get(chat_id)
        if not session:
            bot.answer_callback_query(call.id, "❌ سشنی وجود ندارد", show_alert=True)
            return
        session["awaiting_continue"] = False
        bot.answer_callback_query(call.id, "✅ ادامه...")
        try:
            bot.edit_message_reply_markup(chat_id, call.message.message_id,
                                          reply_markup=None)
        except Exception:
            pass
        threading.Thread(target=run_session, args=(chat_id,), daemon=True).start()
        return

    if data == "continue_no":
        session = active_sessions.get(chat_id)
        if session:
            session["cancel"] = True
        bot.answer_callback_query(call.id, "✅ متوقف شد")
        try:
            bot.edit_message_reply_markup(chat_id, call.message.message_id,
                                          reply_markup=None)
        except Exception:
            pass
        _finalize_session(chat_id, cancelled=True)
        return

    if data == "start_private":
        bot.answer_callback_query(call.id, "🚀 شروع...")
        start_new_session(chat_id, target="private")
        return

    if data == "start_channel":
        channel = get_setting("channel_id")
        if not channel:
            bot.answer_callback_query(call.id, "❌ کانال تنظیم نشده!", show_alert=True)
            return
        bot.answer_callback_query(call.id, "🚀 شروع...")
        start_new_session(chat_id, target="channel", channel=channel)
        return

    if data.startswith("wiz_ptype="):
        filters = get_filters(chat_id)
        filters["propertyTypeName"] = data.split("=", 1)[1]
        save_filters(chat_id, filters)
        bot.edit_message_text(
            "🔹 <b>مرحله ۳: محدوده متراژ</b>\n\nچه متراژی؟",
            chat_id, call.message.message_id,
            reply_markup=wizard_step3_space(), parse_mode="HTML")
        return

    if data == "wiz_skip_ptype":
        bot.edit_message_text(
            "🔹 <b>مرحله ۳: محدوده متراژ</b>\n\nچه متراژی؟",
            chat_id, call.message.message_id,
            reply_markup=wizard_step3_space(), parse_mode="HTML")
        return

    if data.startswith("wiz_space="):
        filters = get_filters(chat_id)
        gte, lte = data.split("=", 1)[1].split(",")
        filters["inputs[space][gte]"] = int(gte)
        filters["inputs[space][lte]"] = int(lte)
        save_filters(chat_id, filters)
        bot.edit_message_text(
            "🔹 <b>مرحله ۴: محدوده قیمت</b>\n\nچه قیمتی؟",
            chat_id, call.message.message_id,
            reply_markup=wizard_step4_price(), parse_mode="HTML")
        return

    if data == "wiz_skip_space":
        bot.edit_message_text(
            "🔹 <b>مرحله ۴: محدوده قیمت</b>\n\nچه قیمتی؟",
            chat_id, call.message.message_id,
            reply_markup=wizard_step4_price(), parse_mode="HTML")
        return

    if data.startswith("wiz_price="):
        filters = get_filters(chat_id)
        gte, lte = data.split("=", 1)[1].split(",")
        filters["inputs[totalPrice][gte]"] = int(gte)
        filters["inputs[totalPrice][lte]"] = int(lte)
        save_filters(chat_id, filters)
        target = get_setting("pending_target", "private")
        text, markup = wizard_summary(chat_id, target)
        bot.edit_message_text(text, chat_id, call.message.message_id,
                              reply_markup=markup, parse_mode="HTML")
        return

    if data == "wiz_skip_price":
        target = get_setting("pending_target", "private")
        text, markup = wizard_summary(chat_id, target)
        bot.edit_message_text(text, chat_id, call.message.message_id,
                              reply_markup=markup, parse_mode="HTML")
        return

    if data == "wiz_back_welcome":
        save_filters(chat_id, {})
        bot.edit_message_text(
            "🏠 <b>از اول شروع کنیم</b>\n\nنوع معامله؟",
            chat_id, call.message.message_id,
            reply_markup=welcome_keyboard(), parse_mode="HTML")
        return

    if data == "wiz_back_step2":
        bot.edit_message_text(
            "🔹 <b>مرحله ۲: نوع ملک</b>",
            chat_id, call.message.message_id,
            reply_markup=wizard_step2_ptype(), parse_mode="HTML")
        return

    if data == "wiz_back_step3":
        bot.edit_message_text(
            "🔹 <b>مرحله ۳: متراژ</b>",
            chat_id, call.message.message_id,
            reply_markup=wizard_step3_space(), parse_mode="HTML")
        return

    if data == "wiz_restart":
        save_filters(chat_id, {})
        bot.edit_message_text(
            "🔄 <b>از اول</b>\n\nنوع معامله؟",
            chat_id, call.message.message_id,
            reply_markup=welcome_keyboard(), parse_mode="HTML")
        return


# ==================== STARTUP ====================

if __name__ == "__main__":
    log_bot("=" * 50)
    log_bot("Starting melketabriz bot (v9: sale file submission + search)")
    log_bot("=" * 50)
    init_db()
    cleanup_all_old_images()
    log_bot("Bot is running.")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)