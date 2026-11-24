# کاتالوگ PDF — فاز ۴

## استفاده

- پنل Owner و Superadmin: «کاتالوگ‌ساز آگهی‌ها» در `/panel/catalogs`.
- سوپرادمین باید `property_pdf` را برای بات در مدیریت امکانات فعال کند. پیش‌فرض خاموش است.
- انتخاب با کد (با حفظ ترتیب)، فیلترهای اعتبارسنجی‌شدهٔ لینک‌ساز یا لینک فعال همان بات انجام می‌شود. هر درخواست یک صفحهٔ محدود می‌خواند؛ «افزودن صفحهٔ بعد» انتخاب‌های قبلی را روی سرور نگه می‌دارد.
- پس از مشاهدهٔ کدهای ناموجود، تأیید حذف آن‌ها از **خروجی** لازم است. انتخاب اصلی، لینک‌ها و کش‌های موجود تغییر نمی‌کنند.
- مرتب‌سازی و حذف، فقط انتخاب همین کاتالوگ را تغییر می‌دهد. تولید دوباره یک فایل مستقل می‌سازد؛ پیش‌نمایش و دانلود دقیقاً یک PDF هستند.
- چیدمان فعلی: A4 افقی/عمودی با ستون و سطر مستقل، تعداد کارت محاسبه‌شده و اعتبارسنجی خوانایی؛ تنظیمات قدیمی ۲/۴/۶ کارت به‌صورت سازگار خوانده می‌شوند. کارت‌ها URL آگهی یا لینک کلیک‌پذیر ندارند؛ کد آگهی و شناسهٔ بلهٔ مشاور باقی می‌مانند.
- تنظیمات، لوگو، واترمارک و هویت چاپی برای هر Tenant مستقل‌اند. لوگو فقط با آپلود رستر، بدون URL دلخواه، پذیرفته می‌شود.
- بات: ابزارهای هوشمند ← کاتالوگ PDF ← کدها ← تأیید آگهی‌های موجود ← دریافت فایل. Worker جدیدی ایجاد نمی‌شود.

## معماری و حفاظت

[سرویس](../core/property_catalog.py) از [موتور مشترک انتخاب](../core/property_selection.py)، اعتبارسنجی فیلتر لینک‌ساز و کلاینت فعلی بله استفاده می‌کند. خروجی جدولی PDF قدیمی و ساخت استوری تغییر نکرده‌اند.

فقط دو جدول افزوده می‌شوند: `catalog_settings` و `property_catalogs`. هیچ ستون، رکورد Owner، اشتراک، نگاشت گزارشگر یا کش قبلی ویرایش یا حذف نمی‌شود. draft شامل snapshot انتخاب تأییدشده است؛ درخواست مرورگر اجازهٔ ارسال قیمت یا اطلاعات جعلی ملک به renderer ندارد.

انتخاب و رندر در subprocessهای کوتاه‌عمر با timeout واقعی انجام می‌شوند؛ این‌ها Polling Worker نیستند. محدودیت موازی: یک عملیات برای هر Tenant با lease دیتابیسی، دو subprocess هم‌زمان در هر فرایند برنامه. انقضای lease بازیابی پس از crash را ممکن می‌کند. هیچ تراکنش دیتابیس طی درخواست خارجی یا رندر باز نمی‌ماند.

فایل‌ها در `CATALOG_STORAGE_ROOT` (پیش‌فرض `private_catalogs`، **خارج از Static/Nginx alias**) نگه‌داری می‌شوند. دانلود احراز هویت، مالکیت بات و feature flag را مجدداً بررسی می‌کند. UUID جایگزین مجوز دسترسی نیست. خاموش‌کردن قابلیت فایل‌ها و تنظیمات را حذف نمی‌کند؛ سیاست انقضای عادی ۲۴ ساعت مستقل است.

تصویر با کلید و TTL کش فعلی بازاستفاده می‌شود؛ دانلود جدید تنها از HTTPS دامنهٔ منبع/CDN مجاز است، redirect و IP خصوصی رد می‌شوند، فایل تا ۵ MiB و ۱۶ میلیون پیکسل محدود و با Pillow بازپردازش می‌شود. متادیتا حذف می‌شود. مهلت کلی تصاویر ۱۵ ثانیه است و شکست تصویر مانع متن PDF نمی‌شود. سیاست خروجی شبکهٔ سرور را نیز به originهای لازم محدود کنید. فونت محلی Vazirmatn دارای مجوز OFL و حروف فارسی است؛ shaping با arabic-reshaper و python-bidi انجام می‌شود.

## پارامترهای عملیاتی

| متغیر | پیش‌فرض / سقف |
| --- | --- |
| `CATALOG_MAX_PROPERTIES` | ۵۰۰، سقف سخت ۱۰۰۰ در هر سند |
| `CATALOG_CUSTOMER_MAX_PROPERTIES` | ۱۲، سقف سخت ۲۰ |
| `CATALOG_MAX_PAGES` | ۲۰۰، سقف سخت ۳۰۰ |
| `CATALOG_MAX_MB` | ۴۰، سقف سخت ۱۰۰ |
| `CATALOG_TIMEOUT_SECONDS` | ۱۲۰، سقف سخت ۱۸۰ برای هر انتخاب یا رندر |
| `CATALOG_STORAGE_ROOT` | مسیر خصوصی مشترک وب و Worker روی همان سرور |
| `CATALOG_IMAGE_HOSTS` | فهرست اختیاری CDNهای مورد اعتماد اپراتور، جداشده با ویرگول |

حداکثر ۱۰۰ رکورد کاتالوگ فعال برای هر Tenant؛ سقف ساعتی draft/خروجی برای هر مشتری ۵ و هر Owner برابر ۳۰ است. فاصلهٔ تولید دو PDF یک Tenant حداقل ۱۰ ثانیه است. سقف مشتری Bale مستقل و کوچک باقی می‌ماند. در Linux رندر علاوه بر timeout به ۷۶۸ MiB فضای آدرس و ۹۰ ثانیه CPU محدود است. تعداد Workerهای وب را متناسب با بودجهٔ حافظه انتخاب کنید. جزئیات نسخهٔ دوم در [راهنمای V2](./property-catalog-v2.md) و اصلاح شبکهٔ فعلی در [راهنمای V3](./property-catalog-v3.md) است.

## انتشار (صرفاً راهنما؛ در این فاز اجرا نشده)

۱. از PostgreSQL و داده‌های عملیاتی بکاپ بگیرید؛ release فعلی و venv قبلی را برای rollback حفظ کنید.

۲. در venv انتشار جدید، وابستگی‌ها و فونت‌های مخزن را همراه فایل مجوز نگه دارید:

```sh
python -m pip install -r requirements.txt
python scripts/migrate_property_catalogs.py
```

Migration فقط دو جدول جدید را با `checkfirst=True` ایجاد می‌کند و تکرارپذیر است. اجرای production نیازمند مجوز جداگانه است؛ آزمون این فاز فقط روی SQLite موقت و کامپایل DDL PostgreSQL انجام می‌شود.

۳. مسیر خصوصی را برای کاربر مشترک سرویس Web/Worker با مجوز محدود بسازید. آن را به Nginx یا Static وصل نکنید. کد جدید باید از مسیر اجرای `python -m core.catalog_render` قابل import باشد.

۴. پس از انتشار کنترل‌شده، سرویس‌های موجود را طبق روش فعلی پروژه reload کنید؛ Worker دوم یا دستور Polling موازی اجرا نکنید. feature تا زمان تست عملیاتی یک بات آزمایشی خاموش بماند.

۵. پاک‌سازی اختیاری روزانه با همان محیط سرویس؛ پیش‌نمایش پیش‌فرض است:

```sh
python scripts/cleanup_property_catalogs.py
python scripts/cleanup_property_catalogs.py --execute
```

این دستور فقط رکوردهای کاتالوگ منقضی و PDF یتیم همین قابلیت را حذف می‌کند، نه کش یا داده‌های مشتری. بدون آن، کاتالوگ‌های منقضی هر Tenant در درخواست بعدی همان Tenant پاک می‌شوند.

Rollback: feature را خاموش کنید و release/venv قبلی را بازگردانید؛ دو جدول و فایل‌های جدید را حفظ کنید. برای rollback عادی نیازی به DROP یا بازگردانی دیتابیس نیست. خاموش‌کردن feature به‌تنهایی قابلیت‌های قدیمی را تغییر نمی‌دهد.

## آزمون

```sh
python -m pip install -r requirements-catalog-tests.txt
python scripts/smoke_property_catalog.py
python scripts/smoke_property_comparison.py
```

تست‌های کاتالوگ SQLite موقت، Bale و API ساختگی، PDF واقعی، بررسی صفحات با pypdf و raster با PDFium دارند؛ هیچ پیام واقعی نمی‌فرستند. PostgreSQL زنده، تحویل واقعی فایل در بله و تصاویر CDN واقعی نیازمند تست staging هستند.

## نتیجهٔ ثبت‌شدهٔ این پیاده‌سازی

| مجموعه | قبل | بعد |
| --- | --- | --- |
| کد/لینک و ارسال واقعی formatter | ۱۳ پاس | ۱۳ پاس |
| Refresh شبانه و snapshot/lease | ۹ پاس | ۹ پاس |
| نقش‌ها، منو و جداسازی بات‌ها | ۱۸ پاس | ۱۸ پاس |
| درخواست بازدید | ۳ پاس | ۳ پاس |
| گزارشگر و رگرسیون لینک | ۸ پاس | ۸ پاس |
| مدیریت امکانات و استوری | ۶ پاس | ۶ پاس |
| موتور انتخاب ملک | ۱۰ پاس | ۱۰ پاس |
| مدیریت مالک و گزارشگر | ۱۴ پاس | ۱۴ پاس |
| مقایسهٔ دو ملک | ۱۰ پاس | ۱۰ پاس |
| دریافت‌کنندگان چندگانهٔ گزارشگر | PASS | PASS |
| فیلتر لینک، صفحه‌بندی، متن ملک، گفت‌وگوی بات | هر چهار اسکریپت PASS | هر چهار اسکریپت PASS |
| کاتالوگ جدید | — | ۲۱ پاس |

بررسی‌های تکمیلی پس از تغییر: `smoke_sales_flow`، `smoke_activation_flow` و `smoke_reporter_recipient_api` موفق شدند. کامپایل Python و `git diff --check` موفق بودند. تست مرورگر با دیتابیس موقت و پاسخ API ساختگی، تولید و پیش‌نمایش واقعی PDF را اجرا کرد؛ خطای JavaScript در مسیر ثبت‌شده نبود و اندازه‌های ۳۹۰، ۷۶۸ و ۱۴۴۰ بدون سرریز افقی بررسی شدند. PDF به PNG تبدیل و بصری بازبینی شد.

**محدودیت مهم تأیید انتشار:** بررسی تکمیلی [smoke_security_release](../scripts/smoke_security_release.py) خارج از خط مبنای اولیه، ۱ قبولی و ۵ شکست داشت:

- فعال‌سازی با هویت گزارشگر: پاسخ ۲۰۰ به‌جای ۴۰۹.
- فعال‌سازی با هویت ثبت‌شدهٔ قبلی: پاسخ ۲۰۰ به‌جای ۴۰۹.
- فعال‌سازی بدون سفارش پرداخت‌شده/اشتراک فعال: پاسخ ۲۰۰ به‌جای ۴۰۹.
- ساخت Tenant بدون CSRF: پاسخ ۴۲۲ به‌جای ۴۰۳.
- بازیابی runtime: بات‌های دارای اشتراک expired/suspended نیز به launcher ساختگی رسیدند.

این خطاها مخفی یا با تغییر انتظار تست سبز نشده‌اند. AST توابع `activate_bot`، `create_tenant`، مدل `TenantRequest` و کل ماژول [runtime](../core/runtime.py) با `HEAD` مقایسه شد و یکسان بود؛ این مسیرها در فاز ۴ تغییر نکردند. به‌دلیل محدودیت صریح عدم تغییر فروش/اشتراک و قابلیت‌های دیگر، اصلاح آن‌ها در این فاز انجام نشد. در نتیجه، وجود رگرسیون جدید در ۹۱ تست خط مبنا مشاهده نشد، اما **ادعای سبزبودن تمام تست‌های مخزن یا آمادگی بی‌قید انتشار نداریم**. این پنج کنترل نیازمند اصلاح مستقل پیش از تأیید عمومی انتشار هستند.

یک انتظار تست مقایسه عمداً به‌روز شد: پرچم آزمایشی قابلیت «هنوز پیاده‌سازی‌نشده» از PDF به favorites تغییر کرد، چون PDF اکنون پیاده‌سازی شده است؛ هیچ assertion مقایسه یا کنترل دسترسی حذف نشد.

## فایل‌های فاز ۴

- Backend: [catalog_config](../core/catalog_config.py)، [catalog_media](../core/catalog_media.py)، [catalog_render](../core/catalog_render.py)، [catalog_select](../core/catalog_select.py)، [property_catalog](../core/property_catalog.py)، [models](../core/models.py)، [feature_flags](../core/feature_flags.py).
- وب: [catalog_routes](../apps/web/catalog_routes.py)، [main](../apps/web/main.py)، [base](../apps/web/templates/base.html)، [property_catalog template](../apps/web/templates/property_catalog.html)، [CSS](../apps/web/static/css/property-catalog.css)، [JavaScript](../apps/web/static/js/property-catalog.js).
- بات: [catalog flow](../bot/flows/catalog.py)، [smart_tools](../bot/smart_tools.py)، [handler](../bot/handler.py)، [callbacks](../bot/callbacks.py)، [state](../bot/state.py).
- عملیات و آزمون: [migration](../scripts/migrate_property_catalogs.py)، [cleanup](../scripts/cleanup_property_catalogs.py)، [catalog tests](../scripts/smoke_property_catalog.py)، [comparison regression](../scripts/smoke_property_comparison.py)، [runtime requirements](../requirements.txt)، [test requirements](../requirements-catalog-tests.txt)، [.gitignore](../.gitignore) برای خروجی خصوصی، همین مستند.

تغییرات نامرتبطِ ازپیش‌موجود در working tree حفظ شده‌اند؛ موتور فاز ۲، قالب کش، استوری، منوهای قبلی و قرارداد API ملک در این فاز بازنویسی نشدند.
