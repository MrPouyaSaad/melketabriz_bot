# bot/texts.py
"""
همه‌ی متن‌های پیش‌فرض + تابع txt() برای جایگزینی متغیرها.
⚠️ ADMIN_NAME و ADMIN_PHONE از config.json خوانده می‌شوند (در config_loader).
"""

DEFAULT_TEXTS = {
    # ========== عمومی ==========
    "btn_back": "⬅️ برگشت",
    "btn_any": "🤷 مهم نیست",
    "btn_menu": "🏠 منوی اصلی",
    "btn_cancel_sale": "⬅️ لغو ثبت",
    "btn_area_done": "✅ تایید مناطق",
    "btn_area_clear": "🔄 پاک کردن مناطق",
    "btn_area_skip": "➡️ بدون فیلتر منطقه",
    "btn_area_confirm": "تأیید مناطق",
    "btn_area_all": "همه مناطق",
    "btn_area_clear_selection": "پاک کردن انتخاب‌ها",
    "btn_area_back_previous": "برگشت به مرحله قبل",
    "btn_groups_done": "✅ تایید گروه‌ها",
    "btn_groups_clear": "🔄 پاک کردن گروه‌ها",
    "btn_back_groups": "⬅️ تغییر گروه‌ها",
    "btn_visit_start": "📅 درخواست بازدید",
    "btn_cancel_send": "🛑 لغو ارسال",
    "btn_start_search": "🚀 شروع جستجو",
    "btn_restart_search": "🔄 از اول",
    "btn_continue_yes": "👍 ادامه بده",
    "btn_continue_no": "✋ کافیه",
    "btn_new_search": "🔍 جستجوی جدید",
    "btn_restart_bot": "🔄 شروع دوباره",
    "owner_stats": "📊 آمار بات",
    "owner_settings": "⚙️ تنظیمات من",

    # ========== منوی اصلی ==========
    "menu_visit": "📅 درخواست بازدید",
    "menu_search": "🔍 با بودجه‌ام چی بخرم؟",
    "menu_search_code": "🔢 جستجو با کد",
    "menu_sale": "🏷️ ثبت ملک برای فروش",
    "menu_support": "📞 صحبت با مشاور",
    "menu_share_assistant": "📤 اشتراک‌گذاری دستیار",

    # ========== اشتراک‌گذاری دستیار ==========
    "share_assistant": (
        "🤍 یه دستیار هوشمند کاربردی برای پیدا کردن ملک!\n\n"
        "با این دستیار می‌تونی ملک‌های موجود رو جست‌وجو کنی، تصاویر و مشخصاتشون رو ببینی و راحت‌تر برای بازدید یا مشاوره اقدام کنی.\n\n"
        "👇 برای استفاده از دستیار هوشمند وارد لینک زیر شو:\n\n"
        "{bot_share_url}"
    ),

    # ========== خوش‌آمد ==========
    "greet_morning": "صبح بخیر ☀️",
    "greet_noon": "ظهر بخیر 🌤",
    "greet_evening": "عصر بخیر 🌇",
    "greet_night": "شب بخیر 🌙",
    "welcome": (
        "خوش اومدی{name}! 👋\n"
        "من *دستیار هوشمند {admin_name}* از *ملک تبریز* هستم.\n\n"
        "خوشحالم که منو برای مشاوره انتخاب کردی:\n"
        "می‌تونم *۲۵ سال تجربه‌ی* {admin_name} رو در اختیارت بذارم. 🤝\n\n"
        "گزینه‌ات رو انتخاب کن تا قدم‌به‌قدم همراهت پیش برم:\n"
        "{DIV}\n"
        "📅 درخواست بازدید\n"
        "🔍 با بودجه‌ام چی بخرم؟\n"
        "🔢 جستجو با کد\n"
        "📞 صحبت با مشاور\n"
        "{DIV}"
    ),
    "greeting_any": "سلام! خوش برگشتی 👋\nاز منوی پایین گزینه‌ات رو انتخاب کن.",
    "menu_help": "🏠 *منوی اصلی*\n{DIV}\nچه کمکی از دستم برمیاد؟ 😊",

    # ========== نمایش آگهی ==========
    "prop_title": "🏠 *{title}*",
    "prop_location": "📍 {location}",
    "prop_space": "📐 متراژ: *{space}* متر",
    "prop_rent_deposit": "🔐 {deposit_label}: *{amount}*",
    "prop_rent_monthly": "📆 اجاره ماهانه: *{amount}*",
    "prop_total_price": "💰 قیمت کل: *{amount}*",
    "prop_meter_price": "📊 هر متر: {amount}",
    "prop_code": "🔖 کد آگهی: {code}",
    "prop_realtor": "👤 مشاور: {realtor}",
    "prop_link": "🔗 [مشاهده کامل در سایت]({url})",
    "prop_details_header": "🌟 *مشخصات ملک:*",
    "prop_details_row1": "🔸 متراژ: {space} | طبقه: {floor} | تعداد اتاق: {rooms}",
    "prop_details_row2": "🔸 کل طبقات: {total_floors} | تعداد واحد در طبقه: {units_per_floor} | سال ساخت: {year}",
    "prop_details_row3": "🔸 موقعیت: {direction} | نوع ساخت: {build_type} | نوع سند: {doc_type}",
    "prop_amenities_header": "🏠 *امکانات:*",
    "prop_amenities": "🔸 {list}",
    "prop_warning": "🌐 برای مشاهده تصاویر و جزئیات کامل ملک در سایت ملک تبریز، لطفاً قبل از باز کردن لینک، فیلترشکن خود را خاموش کنید.",

    # ========== جستجو ==========
    "search_intro": "چند تا سوال کوتاه می‌پرسم تا فایل‌های دقیق بهت معرفی کنم:\nحدود یک دقیقه وقتت رو می‌گیره ⏱\n\nاول بگو دنبال چی هستی: 👇",
    "search_trade_buy": "🛒 خرید",
    "search_trade_rent": "🔑 رهن/اجاره",
    "search_trade_back": "⬅️ برگشت به منو",
    "search_ptype_title": "🏠 چه نوع ملکی می‌خوای؟",
    "search_ptype_apartment": "🏢 آپارتمان",
    "search_ptype_house": "🏠 خانه ویلایی",
    "search_ptype_house_shop": "🏠 خانه، حیاط، ویلایی",
    "search_ptype_shop": "🏪 مغازه",
    "search_ptype_any": "🤷 فرقی نداره",
    "search_space_min": "📐 *حداقل متراژ* چقدر باشه؟\nفقط عدد بنویس (مثلاً `80`) 👇",
    "search_space_max": "✅ حداقل ثبت شد.\n\n📐 *حداکثر متراژ* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
    "search_price_min": "💰 *حداقل {label}* چقدر باشه؟\nدستی بنویس (مثلاً `3 میلیارد`). 👇\n\n{HELP}",
    "search_price_max": "✅ حداقل ثبت شد.\n\n💰 *حداکثر {label}* چقدر باشه؟\nعدد بنویس یا «مهم نیست» 👇",
    "search_price_range_confirm": "✅ بازه {label} شما:\n💰 *{range}*\n{DIV}\nحالا بریم انتخاب *مناطق*.",
    "search_areas_groups": "📍 *مناطق زیر در دسترس است*",
    "search_areas_groups_hint": "اول یک یا چند گروه رو انتخاب کن، بعد «✅ تایید گروه‌ها» رو بزن.",
    "search_areas_title": "📍 *مناطق گروه‌های {groups}*",
    "search_areas_hint": "هر تعداد منطقه‌ای که می‌خواهی انتخاب کن، بعد «✅ تایید مناطق» رو بزن.",
    "search_group_label": "📍 *منطقه‌های گروه {gid}* {mark}",
    "search_separator": "━━━━━━━━━━━━",
    "search_groups_count": "_(تا الان {n} گروه انتخاب شده)_",
    "search_areas_selected_title": "📋 *مناطق انتخاب‌شده ({n} تا):*",
    "search_areas_selected_none": "📋 *مناطق انتخاب‌شده:* هنوز هیچ‌کدام",
    "search_areas_per_line": "2",
    "search_summary": "🧾 *خلاصه جستجوی شما*\n{DIV}\n{summary}\n{DIV}\nاگه همه‌چی درسته، شروع کنم؟",
    "search_finalize": "🏁 *پایان ارسال*\n{DIV}\nاز بین این آگهی‌ها، کدوم رو پسندیدی؟\nمی‌تونی روی «📅 درخواست بازدید» بزنی تا برای بازدید هماهنگ کنیم. 👇",
    "search_count_found": "🎯 *{n} آگهی* پیدا کردم!\n{DIV}\n📤 هر بار {batch} تا (از گران به ارزان).\nهر وقت خواستی «{cancel}» رو بزن.",
    "search_not_found": "😕 چیزی با این مشخصات پیدا نشد.\nبازه رو بازتر کن.",
    "search_batch_done": "📦 *{n} آگهی دیگه ارسال شد*\n{DIV}\n✅ ارسال‌شده: *{sent}*\n⚠️ ناموفق: *{failed}*\n📂 باقی‌مانده: *{remaining}*\n{DIV}\nادامه بدم؟",
    "search_final_cancel_note": "\n🛑 ارسال متوقف شد.",
    "search_final_error_note": "\n❌ خطا: {error}",
    "search_loading": "🔎 دارم دنبال بهترین فایل‌ها می‌گردم...",

    # ========== بازدید ==========
    "visit_choose_title": "📅 *درخواست بازدید*\n{DIV}\nکدوم آگهی رو برای بازدید مدنظر داری؟\nروی یکی از دکمه‌های زیر بزن، یا کد آگهی رو بفرست.",
    "visit_no_props": "هنوز آگهی‌ای ندیدی 🤔\nاول از «🔍 با بودجه‌ام چی بخرم؟» چند تا آگهی ببین.",
    "visit_prop_not_found": "😕 آگهی پیدا نشد.",
    "visit_code_not_found": "😕 آگهی با کد `{code}` پیدا نشد.",
    "visit_choose_hint": "یکی از دکمه‌های بالا یا کد آگهی 👆",
    "visit_name": "📝 *نام و نام خانوادگی* خودت رو بنویس تا برای بازدید هماهنگ کنیم:",
    "visit_name_short": "⚠️ نام رو کامل بنویس.",
    "visit_phone_confirm": "📞 از این شماره استفاده کنیم؟\n`{phone}`",
    "visit_phone_confirm_yes": "✅ همین شماره",
    "visit_phone_confirm_no": "✏️ شماره دیگه",
    "visit_phone_input": "📞 *شماره تماس* خودت رو بنویس:\nمثلاً `09141234567`",
    "visit_phone_invalid": "⚠️ شماره رو درست بفرست، مثلاً `09141234567`",
    "visit_note": "🗒 *توضیحات بازدید*\n{DIV}\nاگر توضیح یا زمان خاصی برای بازدید مدنظرت هست، بنویس و بفرست.\nاگر توضیحی نداری، دکمه‌ی زیر را بزن.",
    "visit_no_note": "⏭ توضیح ندارم",
    "visit_confirm_title": "✅ *خلاصه درخواست بازدید*\n{DIV}\n🏠 آگهی: *{title}*\n🔖 کد: `{code}`\n👤 نام: *{name}*\n📞 تلفن: `{phone}`\n🗒 توضیحات: *{note}*\n{DIV}\nهمه‌چی درسته؟ ثبت کنم؟",
    "visit_confirm_yes": "✅ ثبت و ارسال",
    "visit_confirm_edit": "✏️ ویرایش توضیحات",
    "visit_confirm_hint": "از دکمه‌های بالا استفاده کن 👆",
    "visit_success": "✅ *درخواست بازدید شما ثبت شد{name}!*\n{DIV}\n📤 درخواستت به مشاور ارسال شد.\n🙏 ممنون که با ما همراهی.",
    "visit_success_no_admin": "✅ *درخواست بازدید شما ثبت شد{name}!*\n{DIV}\n📤 درخواستت ذخیره شد؛ مشاور به‌زودی با تو تماس می‌گیرد.",
    "visit_save_failed": "⚠️ ذخیرهٔ درخواست بازدید انجام نشد. لطفاً چند لحظه بعد دوباره تلاش کنید.",
    "visit_skip": "⏭ فعلاً نه",
    "visit_from_seen": "📋 از آگهی‌های دیده‌شده",
    "visit_direct_code": "🔢 مستقیم با کد",

    # ========== بازدید — تأیید نام و کد ==========
    "visit_name_confirm_yes": "✅ همین نام",
    "visit_name_confirm_no": "✏️ نام دیگه",
    "visit_name_confirm": "📝 از این نام استفاده کنیم؟\n*{name}*",
    "visit_codes_prompt": (
        "🔢 *کد آگهی‌ها*\n"
        "{DIV}\n"
        "کد آگهی‌هایی که مدنظر داری رو بفرست.\n"
        "می‌تونی چند تا رو با کاما، فاصله یا خط جدید جدا کنی.\n\n"
        "مثال:\n"
        "`60136`\n"
        "`60136, 60137`\n"
        "`60136 60137 60138`\n\n"
        "حداکثر ۱۰ کد."
    ),

    # ========== جستجو با کد ==========
    "code_prompt": "🔢 *جستجو با کد آگهی*\n{DIV}\nکد آگهی رو بفرست:",
    "code_invalid": "⚠️ کد آگهی فقط شامل عدد است. دوباره بفرست:",
    "code_searching": "🔎 دارم کد `{code}` رو پیدا می‌کنم...",
    "code_found_ask": "💡 این آگهی رو پسندیدی؟",
    "code_found_hint": "کد جدید بفرست یا از دکمه‌های زیر استفاده کن:",

    # ========== ثبت فروش (کد نگه‌داشته شده) ==========
    "sale_intro": "🏷 *ثبت فایل فروش*\n{progress}\n{DIV}\n",
    "sale_ptype": "🏢 *نوع ملک* چیه؟",
    "sale_region": "📍 *منطقه یا محله* رو بنویس\nمثلاً: `باغمیشه`",
    "sale_area": "📐 *متراژ* چقدره؟\nفقط عدد، مثلاً: `120`",
    "sale_rooms": "🛏 *چند اتاق* داره؟",
    "sale_floor": "🏗 در *چه طبقه‌ای*ه؟",
    "sale_year": "📅 *سال ساخت*؟\nمثلاً: `1400`",
    "sale_parking": "🚗 *پارکینگ* داره؟",
    "sale_elevator": "🛗 *آسانسور* داره؟",
    "sale_price": "💰 *قیمت کل* چقدره؟\nدستی بنویس، مثلاً `3 میلیارد` 👇\n\n{HELP}",
    "sale_phone": "📞 *شماره تماس*؟\nمثلاً: `09141234567`",
    "sale_region_short": "⚠️ اسم منطقه رو کامل بنویس.",
    "sale_area_invalid": "⚠️ متراژ رو درست بفرست، مثلاً `120`",
    "sale_year_invalid": "⚠️ سال ساخت رو درست بفرست، مثلاً `1400`",
    "sale_price_invalid": "⚠️ متوجه قیمت نشدم 🤔\n\n{HELP}",
    "sale_price_saved": "✅ قیمت ثبت شد: *{price}*",
    "sale_phone_invalid": "⚠️ شماره رو درست بفرست، مثلاً `09141234567`",
    "sale_summary_title": "📋 *خلاصه فایل شما*\n{DIV}",
    "sale_summary_confirm": "\n{DIV}\nتایید می‌کنی؟",
    "sale_btn_confirm": "✅ تایید و ثبت",
    "sale_btn_cancel": "❌ لغو ثبت",
    "sale_btn_cancel_reply": "⬅️ لغو ثبت",
    "sale_success": "🎉 *فایل شما ثبت شد!*\n{DIV}\n🔖 کد پیگیری: `{ref}`\nکارشناسان ما به‌زودی باهات تماس می‌گیرن. 🙏",
    "sale_cancelled": "✅ ثبت فایل لغو شد.",
    "sale_any_btn": "از دکمه‌ها استفاده کن 👇",

    # ========== Handoff ==========
    "handoff_intro": "این بخش برای ارتباط مستقیم با *{admin_name}* طراحی شده.\nیکی از گزینه‌های زیر رو انتخاب کنید 👇",
    "handoff_btn_office": "📍 لوکیشن دفتر",
    "handoff_btn_free": "🎁 جلسه رایگان مشاوره",
    "handoff_btn_direct": "📞 تماس مستقیم",
    "handoff_office_text": "📍 *آدرس دفتر*\n{DIV}\n🏢 {address}\n\n📞 تلفن دفتر: `{office_phone}`\n🕒 ساعات کاری: {hours}\n{DIV}\n💡 موقعیت دقیق دفتر روی نقشه ارسال می‌شود. 👇",
    "handoff_direct_text": "📞 *تماس مستقیم با {admin_name}*\n{DIV}\n👤 {admin_name}\n📱 `{admin_phone}`\n🕒 {hours}\n{DIV}\n💡 برای تماس، روی شماره بزن یا کپی کن.",
    "handoff_free_name": "📝 برای هماهنگی جلسه‌ی رایگان، لطفاً *نام و نام خانوادگی* خودت رو بنویس:",
    "handoff_free_name_short": "⚠️ نام رو کامل بنویس.",
    "handoff_free_phone_confirm": "📞 از این شماره تماس بگیریم؟\n`{phone}`",
    "handoff_free_phone_yes": "✅ همین شماره",
    "handoff_free_phone_no": "✏️ شماره دیگه",
    "handoff_free_phone_input": "📞 *شماره تماس* خودت رو بنویس:\nمثلاً `09141234567`",
    "handoff_free_phone_invalid": "⚠️ شماره رو درست بفرست، مثلاً `09141234567`",
    "handoff_free_success": "✅ *درخواست جلسه‌ی رایگان ثبت شد{name}!*\n{DIV}\n📄 درخواست برای {admin_name} ارسال شد.\n🙏 به‌زودی باهات تماس می‌گیریم.",
    "handoff_free_save_failed": "⚠️ ثبت درخواست مشاوره انجام نشد. لطفاً چند لحظه بعد دوباره تلاش کنید.",

    # ========== استوری ==========
    "story_prompt": "📸 *استوری‌ساز*\n{DIV}\nکد آگهی یا لینک رو بفرست:",
    "story_invalid": "⚠️ کد یا لینک آگهی رو درست بفرست.",
    "story_found_ask": "💡 حالا استوری بساز یا برای بازدید اقدام کن 👇",
    "story_new_code": "کد جدید بفرست:",

    # ========== خطاها ==========
    "error_generic": "دقیق متوجه نشدم 🤔\nمی‌تونی از منو یکی رو انتخاب کنی 👇",
    "error_money": "💡 *صفرها رو ننویس!*\n• `2 میلیارد`\n• `2.5 میلیارد`\n• `3 میلیارد و 200 میلیون`\n• `800 میلیون`",
    "error_code_not_found": "😕 آگهی با این کد پیدا نشد.",
    "error_cancelled": "✅ لغو شد.",
    "error_no_send": "ارسالی در جریان نیست.",
    "error_send_stopping": "🛑 در حال توقف ارسال...",

    # ========== callback answers ==========
    "cb_ok": "✅",
    "cb_saved": "❤️ ذخیره شد",
    "cb_removed": "حذف شد",
    "cb_added": "✅ اضافه شد",
    "cb_not_found": "پیدا نشد",
    "cb_not_in_memory": "آگهی در حافظه نیست",
    "cb_error": "خطا",
    "cb_unknown": "دستور ناشناخته",
    "cb_prev": "⬅️",
    "cb_menu": "🏠",
    "cb_continue": "👍",
    "cb_fine": "باشه",

    # ========== عناوین ==========
    "label_deposit": "ودیعه",
    "label_price": "قیمت",
    "label_meter": "متر",
    "label_not_specified": "نامشخص",
    "label_neg": "توافقی",
    "label_all": "همه",
    "label_all_areas": "همه مناطق",
    "label_rental": "رهن و اجاره",
    "label_sale": "فروش",
    "label_buy": "خرید",
}


# این‌ها در config_loader.py از config.json پر می‌شوند
TEXTS = dict(DEFAULT_TEXTS)

# ⚠️ ADMIN_NAME و ADMIN_PHONE دیگر hardcode نیستند.
# در config_loader مقداردهی می‌شوند (از admins[is_primary]).
ADMIN_NAME = ""
ADMIN_PHONE = ""


def _to_fa_digits(x) -> str:
    return str(x).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def txt(key: str, **kwargs) -> str:
    """
    جایگزینی متغیرها در متن.
    ⚠️ از globals() می‌خوانیم تا بعد از config_loader مقدار به‌روز داشته باشیم
    (چون config_loader مقدار ADMIN_NAME را در همین module عوض می‌کند).
    """
    template = TEXTS.get(key, "")
    if not template:
        return ""
    # ← مهم: از globals() بخوان، نه local variable
    kwargs.setdefault("admin_name", globals().get("ADMIN_NAME", ""))
    kwargs.setdefault(
        "admin_phone",
        _to_fa_digits(globals().get("ADMIN_PHONE", "")),
    )
    try:
        from .constants import DIV
        kwargs.setdefault("DIV", DIV)
    except Exception:
        pass
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template
