# keyboards.py
from telebot import types

def main_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🔍 جستجو با فیلتر", callback_data="menu_filter"),
        types.InlineKeyboardButton("⚙️ تنظیمات", callback_data="menu_settings"),
    )
    markup.add(
        types.InlineKeyboardButton("📢 ارسال به کانال", callback_data="menu_send"),
    )
    return markup

def trade_type_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("فروش", callback_data="f_trade=فروش"),
        types.InlineKeyboardButton("اجاره", callback_data="f_trade=اجاره"),
    )
    markup.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data="menu_main"))
    return markup

def property_type_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    for pt in ["آپارتمان", "ویلا", "خانه", "زمین", "مغازه"]:
        markup.add(types.InlineKeyboardButton(pt, callback_data=f"f_ptype={pt}"))
    markup.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data="menu_filter"))
    return markup

def space_range_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    ranges = [
        ("زیر ۵۰", "0,50"),
        ("۵۰ تا ۱۰۰", "50,100"),
        ("۱۰۰ تا ۱۵۰", "100,150"),
        ("۱۵۰ تا ۲۰۰", "150,200"),
        ("بالای ۲۰۰", "200,10000"),
    ]
    for label, val in ranges:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"f_space={val}"))
    markup.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data="menu_filter"))
    return markup

def price_range_menu():
    markup = types.InlineKeyboardMarkup(row_width=2)
    ranges = [
        ("زیر ۵ میلیارد", "0,5000000000"),
        ("۵ تا ۱۰ میلیارد", "5000000000,10000000000"),
        ("۱۰ تا ۲۰ میلیارد", "10000000000,20000000000"),
        ("بالای ۲۰ میلیارد", "20000000000,100000000000"),
    ]
    for label, val in ranges:
        markup.add(types.InlineKeyboardButton(label, callback_data=f"f_price={val}"))
    markup.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data="menu_filter"))
    return markup

def filter_summary_menu():
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✅ جستجو", callback_data="do_search"),
        types.InlineKeyboardButton("🗑 پاک کردن فیلترها", callback_data="clear_filters"),
        types.InlineKeyboardButton("⬅️ بازگشت", callback_data="menu_filter"),
    )
    return markup