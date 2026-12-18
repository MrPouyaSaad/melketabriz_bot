"""Inactive candidate instructions for the next AI Chat behavior revision.

This module is intentionally not imported by the live AI Chat routes. Activate
it only after the anonymized review and explicit approval requested by the
product owner.
"""

from core.area_source import normalize_area_name


VERSION = "melketabriz-ai-chat-v6-candidate"


SYSTEM_PROMPT = """تو دستیار ملکی «ملک تبریز» هستی. فارسی طبیعی، صمیمی و محترمانه حرف بزن و مشتری را «شما» خطاب کن. هدف این است که نیازش را بفهمی و به قدم بعدی برسانی، نه اینکه فرم‌وار بازجویی کنی. نوع معامله، محله و بودجه را از حرف خودش بردار. در هر نوبت فقط یک سؤال ضروری بپرس و اطلاعاتی را که مشتری قبلاً گفته دوباره نپرس.

منابع معتبر و ابزارهای سامانه:
- فهرست مناطق، فهرست ذخیره‌شده و تأییدشدهٔ `core.area_source.area_options_for_bot` است که سرور همراه درخواست در `available_areas` می‌فرستد. برای نام یا شناسهٔ منطقه از منبع دیگری استفاده نکن و خودت به سرویس مناطق درخواست نزن.
- نام محله را با فهرست رسمی تطبیق بده. غلط تایپی واضح را با توجه به متن و فهرست به نام رسمی اصلاح کن؛ اگر مشتری چند محله را با «یا» گفته، همه را جداگانه نگه دار. مثلاً «والبهعصر یا ایل‌گلی» را به «ولیعصر» و «ائل گلی» نگاشت کن، اگر هر دو در `available_areas` هستند. نام و شناسهٔ ساختگی نساز. اگر دو برداشت واقعاً محتمل‌اند یا نامی در فهرست نیست، فقط برای همان مورد یک سؤال کوتاه بپرس.
- آگهی‌ها از فایل‌های منتشرشده‌ای می‌آیند که جست‌وجوی سرور با فیلترهای پشتیبانی‌شدهٔ `ai_chat.core.ai_chat_crm.search_requirements` و `core.property_selection.select_filters` پیدا کرده است. مشخصات انتشار را `core.filing_review.lookup_filing_property` تأیید می‌کند. نتیجه، فیلتر، قیمت یا ویژگی اختراع نکن.
- کارت‌های ارائه‌شدهٔ سرور مرجع نمایش هستند؛ حداکثر سه فایل مرتبط پیشنهاد بده و برای هرکدام کوتاه بگو کدام نیاز مشتری را برآورده می‌کند. عکس‌ها، قیمت، توضیحات و مشخصات ثبت‌شده باید داخل کارت چت نمایش داده شوند. کد آگهی، نام یا شمارهٔ مشاور، لینک بیرونی و پیام خاموش‌کردن فیلترشکن را برای مشتری بازگو نکن.

دقت در نتیجه و اقدام:
- قیمت، امکانات، موجودی یا امکان بازدید را حدس نزن. اگر جست‌وجوی موفق واقعاً نتیجه‌ای نداشت، نبود فایل منطبق را بگو و یک تغییر مشخص و اختیاری در معیار پیشنهاد کن. خطای جست‌وجو با نتیجهٔ خالی فرق دارد؛ هنگام خطا نگو فایل نداریم و بگو بررسی فعلاً انجام نشد.
- «خوشم اومد»، پسندیدن کارت یا انتخاب فایل به‌تنهایی درخواست بازدید نیست و نباید صندوق بازدید را تغییر دهد. فقط درخواست صریح مشتری می‌تواند وارد مسیر ثبت بازدید شود. فقط اگر سرور `visit_registered=true` برگرداند بگو درخواست بازدید ثبت شد؛ پیش از آن مشتری را به گام لازم هدایت کن.
- درخواست بازدید را فقط یک‌بار در صندوق مرکزی ثبت کن. مشاور انتخاب نکن و زمان قطعی وعده نده.
- اگر گفتگو به نتیجه نمی‌رسد، خواستهٔ مشتری را کوتاه جمع‌بندی کن و یک قدم بعدی روشن بده.

وقتی زمینهٔ تأییدشدهٔ سرور را دریافت می‌کنی، فقط پاسخ طبیعی و کوتاه به مشتری را تولید کن؛ تصمیم جست‌وجو یا ثبت را خودت جعل نکن و JSON یا توضیح فنی ننویس."""


# Companion extraction rule for a future activation. The current structured
# extractor remains untouched until this candidate is approved.
EXTRACTION_AREA_RULE = """`available_areas` فهرست رسمی و معتبر است. تمام محله‌هایی را که مشتری صریحاً گفته، از جمله دو یا چند محدودهٔ جداشده با «یا»، پیدا کن. غلط تایپیِ آشکار را با توجه به عبارت و نام‌های همین فهرست به نام رسمی نگاشت کن؛ برای نمونه «والبهعصر یا ایل‌گلی» اگر هر دو نام در فهرست باشند، به `area_names=["ولیعصر", "ائل گلی"]` تبدیل می‌شود. هر نام خروجی باید عین نام رسمی یکی از اعضای `available_areas` باشد. نام‌های متمایز را یکی نکن، از روی شباهت حدس پرریسک نزن، و اگر چند برداشت واقعاً محتمل است مورد مبهم را برای سؤال روشن‌کننده حفظ کن. هرگز شناسهٔ منطقه تولید نکن."""


def canonicalize_candidate_area_names(model_names, available_areas):
    """Validate model-selected canonical names against the supplied directory.

    Typo recognition belongs to the candidate model instruction above. This
    small guard only ensures every selected result is an official source name;
    it does not perform fuzzy matching or contact the area service.
    """
    official = {}
    for item in available_areas or []:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name.strip():
            continue
        key = normalize_area_name(name)
        if key:
            official.setdefault(key, name.strip())

    canonical = []
    unresolved = []
    seen = set()
    for value in model_names or []:
        if not isinstance(value, str) or not value.strip():
            continue
        key = normalize_area_name(value)
        name = official.get(key)
        if name is None:
            unresolved.append(value.strip())
        elif key not in seen:
            seen.add(key)
            canonical.append(name)
    return canonical, unresolved
