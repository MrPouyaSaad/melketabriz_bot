# مستند فنی خزنده عمومی دیوار --- Advisor24

نسخه 1.0 \| دامنه: فقط کشف و استخراج آگهی‌های عمومی فروش آپارتمان تبریز،
اسکرول، ادامه نتایج، صفحه جزئیات، نرمال‌سازی، ذخیره و پایش.

## 1. هدف و محدودیت پوشش

ساخت ماژول مستقل `divar_collector` برای دریافت صفحات عمومی و مجاز
جست‌وجوی دیوار، کشف کارت‌ها، دریافت جزئیات قابل مشاهده، و ذخیره رکورد
استاندارد.

نمونه جست‌وجوی ورودی:
`https://divar.ir/s/tabriz/buy-apartment?bbox=45.735954%2C37.838207%2C46.729416%2C38.393257&map_bbox=45.735956%2C37.838208%2C46.729417%2C38.393258&map_free_roaming=true&map_place_hash=5%7C%7Capartment-sell%7C%7C&q=ولیعصر`

نمونه selectorهای دیده‌شده در HTML ارسالی: - کارت/لینک:
`a.kt-post-card__action` - عنوان: `.kt-post-card__title` - قیمت کارت:
`.kt-post-card__description` - تصویر: `.kt-post-card-thumbnail img` -
شناسه نمونه: `gakvkyPJ`

**هیچ خزنده‌ای نمی‌تواند بدون قرارداد دسترسی و شواهد، دریافت «تمام آگهی‌های
دیوار» را تضمین کند.** رتبه‌بندی، نتایج محدود، تبلیغات، حذف آگهی، محدودیت
نمایش، زمان و منطقه ممکن است باعث ناقص‌بودن نتایج شوند. وضعیت اجرا باید
دقیق باشد: «پیمایش کامل نتایج قابل‌دسترسی این جست‌وجو» یا «پیمایش
ناقص/نامشخص»، نه «تمام آگهی‌های بازار».

## 2. دسترسی و توقف امن

-   فقط صفحات عمومی و بدون ورود به حساب، در محدوده‌ای که شرایط استفاده و
    سیاست دسترسی اجازه می‌دهد، خوانده شوند.
-   قبل از فعال‌سازی، Terms و `robots.txt` و محدودیت‌های جاری بررسی و ثبت
    شوند. عمومی بودن URL به‌تنهایی مجوز استخراج انبوه یا ذخیره بلندمدت
    نیست.
-   CAPTCHA، challenge، احراز هویت، paywall یا محدودیت دسترسی دور زده
    نشود.
-   از session/کوکی حساب شخصی، endpoint نیازمند احراز هویت و داده تماس
    اشخاص استفاده نشود.
-   در `401`، `403`، `429`، challenge یا access denied، منبع فوراً متوقف
    شود؛ تغییر IP، چرخش هویت، جعل fingerprint یا retry برای عبور از
    محدودیت ممنوع است.
-   نرخ درخواست محافظه‌کارانه و قابل تنظیم باشد. backoff فقط برای خطاهای
    گذرا و مجاز است.
-   شماره تلفن، چت و اطلاعات شخصی غیرضروری استخراج نشود.
-   لینک منبع، زمان مشاهده، نسخه parser و علت هر تصمیم ذخیره شود.
-   اگر سیاست پلتفرم استخراج یا ذخیره‌سازی را مجاز نمی‌داند، Collector
    غیرفعال بماند.

## 3. معماری

اجزا: 1. `SearchJobService`: ساخت/زمان‌بندی Job. 2. `SearchURLBuilder`:
ساخت URL از شهر، دسته، عبارت و bbox تأییدشده. 3. `PublicPageFetcher`:
دریافت HTML عمومی با HTTP. 4. `BrowserRenderer`: فقط اگر محتوای عمومی به
JS نیاز داشت و دسترسی مجاز بود. 5. `ResultPageParser`: استخراج کارت‌ها.
6. `PaginationController`: تشخیص و مدیریت روش ادامه نتایج واقعی. 7.
`PostDetailFetcher`: دریافت صفحه جزئیات عمومی. 8. `PostDetailParser`:
استخراج مشخصات. 9. `Normalizer`: ارقام، واحدها و فیلدها. 10.
`Deduplicator`: جلوگیری از تکرار. 11. `PersistenceRepository`: ذخیره.
12. `RunMonitor`: آمار، خطا، توقف و وضعیت.

Collector از موتور تخمین قیمت و بات بله مستقل باشد. خروجی آن قرارداد
داده استاندارد است.

``` text
Search Job -> Build URL -> Fetch public results
 -> HTTP parser OR permitted browser renderer
 -> Parse cards -> Persist discovered IDs
 -> Pagination controller -> Detail fetch
 -> Parse + Normalize + Validate -> Deduplicate
 -> Database -> Run summary
```

## 4. ورودی Job و URL

فیلدهای ورودی: - `city_slug=tabriz` - `category_slug=buy-apartment` -
`query_text` مثل ولیعصر - `bbox` و `map_bbox` فقط اگر از جست‌وجوی عادی و
URL معتبر آمده باشند - `max_pages`, `max_posts`, `max_runtime_seconds` -
`detail_fetch_enabled` - `source_policy_version`

نمونه: `https://divar.ir/s/tabriz/buy-apartment?q=ولیعصر`

قواعد: - query با URL encoder استاندارد encode شود. - URL خام و
canonical جدا ذخیره شوند. - پارامترهای موجود حذف نشوند مگر با آزمون ثابت
شود بی‌اثرند. - شناسه محله یا پارامتر داخلی حدس زده نشود. - `q=ولیعصر`
جست‌وجوی متنی است، نه فیلتر قطعی محله؛ ممکن است نام در عنوان یا توضیحات
آمده باشد.

## 5. HTTP در برابر مرورگر

### HTTP اولویت دارد

درخواست کم‌حجم به URL عمومی؛ بررسی status، Content-Type، حجم، HTML،
کارت‌ها و نشانه challenge. اگر HTML کارت‌ها را دارد، parser مستقیم استفاده
شود.

### مرورگر فقط در صورت نیاز

اگر محتوای عمومی فقط پس از JS رندر می‌شود، Playwright/Chromium برای رفتار
عادی صفحه: - بازکردن URL عمومی - انتظار محدود برای render - خواندن DOM
قابل مشاهده - اسکرول عادی برای lazy-load/load-more، فقط در صورت مجاز
بودن - استخراج لینک‌های عمومی

مرورگر نباید CAPTCHA را حل کند، challenge را دور بزند، fingerprint جعل
کند، session خصوصی استفاده کند یا محدودیت را با کلیک/اسکرول پرتکرار دور
بزند.

### تشخیص محدودیت

در challenge/403/429/access denied: - Job=`BLOCKED_BY_SOURCE` - ثبت
status، URL، زمان و پیام پاک‌سازی‌شده - عدم retry خودکار - اطلاع مدیر -
عدم استفاده از مسیر جایگزین برای دورزدن

## 6. استخراج کارت

selectorهای نمونه، نه قرارداد دائمی: - `a.kt-post-card__action` -
`.kt-post-card__title` - `.kt-post-card__description` -
`.kt-post-card-thumbnail img` - `.kt-post-card-thumbnail__badge`

برای هر کارت: 1. href را بخوان. 2. URL نسبی را به `https://divar.ir`
تبدیل کن. 3. شناسه انتهایی مسیر را استخراج کن. 4. عنوان خام را ذخیره کن.
5. قیمت متنی را بدون تبدیل قطعی ذخیره کن. 6. تصویر و badgeهای قابل
مشاهده را جداگانه ذخیره کن. 7. کارت فاقد شناسه/لینک معتبر را با علت skip
ثبت کن.

نمونه خروجی:

``` json
{
  "source": "divar",
  "post_id": "gakvkyPJ",
  "url": "https://divar.ir/v/example/gakvkyPJ",
  "title_raw": "فروش آپارتمان در فرشته شمالی ولیعصر رشدیه نصر",
  "price_text_raw": "۲۶,۵۰۰,۰۰۰,۰۰۰ تومان",
  "thumbnail_url": "https://...",
  "badges": ["پله"],
  "discovered_at": "ISO-8601"
}
```

اگر parse count ناگهان صفر یا غیرعادی کم شد، `PARSER_SCHEMA_CHANGED`؛
صفر کارت را خودکار پایان نتایج فرض نکن.

## 7. اسکرول و Lazy Loading

اسکرول به‌تنهایی pagination نیست. ممکن است فقط تصویرها lazy-load شوند یا
کارت جدید اضافه شود.

فقط اگر مشاهده DOM نشان دهد اسکرول عادی نتایج بیشتری بارگذاری می‌کند: 1.
تعداد کارت و شناسه آخر را ثبت کن. 2. به انتهای بخش نتایج اسکرول کن. 3.
مدت محدود برای تغییر DOM صبر کن. 4. کارت‌ها را دوباره parse کن. 5. فقط
کارت‌های جدید را ذخیره کن. 6. اگر دکمه عمومی «نمایش بیشتر» دیده شد، فقط
در صورت مجاز بودن یک بار طبق رفتار عادی فعال کن. 7. اگر تعداد و شناسه
آخر ثابت ماند، `NO_NEW_ITEMS` ثبت کن. 8. پس از چند نوبت محدود، بدون
نشانه صریح پایان، وضعیت `POSSIBLE_END_UNCONFIRMED` باشد. 9. اسکرول
نامحدود یا پرتکرار برای عبور از محدودیت ممنوع است.

شبه‌کد:

``` python
async def collect_visible_results(page, max_cycles):
    seen_ids = set()
    no_change = 0
    for cycle in range(max_cycles):
        cards = await parse_visible_cards(page)
        new = [c for c in cards if c.post_id not in seen_ids]
        for c in new:
            seen_ids.add(c.post_id)
        await persist(new)

        before = (len(cards), cards[-1].post_id if cards else None)
        await scroll_to_results_end(page)
        await wait_for_dom_change_with_timeout(page)
        after_cards = await parse_visible_cards(page)
        after = (len(after_cards), after_cards[-1].post_id if after_cards else None)

        if explicit_end_of_results(page):
            return "END_CONFIRMED"
        if source_block_or_challenge(page):
            return "BLOCKED_BY_SOURCE"
        no_change = no_change + 1 if before == after else 0
        if no_change >= 2:
            return "POSSIBLE_END_UNCONFIRMED"
    return "SAFETY_LIMIT_REACHED"
```

## 8. Pagination

روش pagination را نباید حدس زد. ممکن است: - URL بعدی قابل مشاهده - دکمه
load-more - infinite scroll - cursor در continuation metadata عمومی و
مجاز - یا اصلاً pagination قابل مشاهده‌ای وجود نداشته باشد.

ترتیب تشخیص: 1. لینک/دکمه بعدی قابل مشاهده. 2. تعامل عادی و بررسی تغییر
DOM. 3. بررسی metadata عمومی‌ای که صفحه به‌طور عادی مصرف می‌کند، فقط اگر
دسترسی و استفاده مجاز باشد. 4. اگر قرارداد ادامه وجود ندارد، حدس‌زدن
cursor یا `page=2` ممنوع.

### Cursor در صورت وجود قرارداد مجاز

فیلدهای کنترل: - `current_cursor` - `next_cursor` -
`cursor_fingerprint` - `page_sequence` - `last_seen_post_id` -
`seen_cursor_set` - `page_result_count` - `has_more` فقط اگر صریحاً ارائه
شود.

قواعد: - cursor بعدی فقط از پاسخ همان صفحه گرفته شود. - cursor حدس زده
یا دستکاری نشود. - cursor مصرف‌شده ثبت شود. - cursor تکراری =\>
`PAGINATION_CURSOR_REPEATED` و توقف. - پاسخ بدون رکورد جدید ثبت شود. -
cursor نامعتبر/منقضی =\> `CURSOR_INVALID`. - نبود cursor و نبود
`has_more` یعنی ادامه حدسی ممنوع.

برخی منابع غیررسمی وب به endpointهایی مانند `POST /v8/postlist/w/search`
و cursor اشاره می‌کنند؛ این‌ها API رسمی یا تضمین‌شده نیستند. صرف مشاهده در
Network مجوز استفاده نیست. hard-code کردن این مسیرها در محصول ممنوع است
مگر پس از بررسی مجازبودن، پایداری و قرارداد واقعی. هیچ کنترل ضدربات یا
rate limit دور زده نشود.

### وضعیت پایان

-   `END_CONFIRMED`
-   `NO_NEXT_PAGE`
-   `POSSIBLE_END_UNCONFIRMED`
-   `SAFETY_LIMIT_REACHED`
-   `BLOCKED_BY_SOURCE`
-   `PARSER_SCHEMA_CHANGED`
-   `CURSOR_INVALID`
-   `NETWORK_ERROR`
-   `CANCELLED`

فقط دو وضعیت اول پایان قطعی‌اند. سایر موارد نباید «همه نتایج دریافت شدند»
نمایش داده شوند.

## 9. دریافت جزئیات آگهی

صفحه جزئیات عمومی فقط در صورت مجاز بودن و با concurrency محدود خوانده
شود.

مسیر مشاهده‌شده در نمونه: `/v/<slug>/<post_id>`

selectorهای نمونه ارسالی: - عنوان: `.kt-page-title__title` - مشخصات:
`.kt-group-row` - قیمت/ردیف‌ها: `.kt-unexpandable-row` - توضیحات:
`.kt-description-row__text`

فیلدهای هدف: - post ID و URL - عنوان - قیمت کل خام - قیمت هر متر خام -
متراژ - سال ساخت/عمر بنا - تعداد اتاق - طبقه و کل طبقات - پارکینگ،
آسانسور، انباری، تراس - نوع سند اگر عمومی و نمایش‌داده‌شده باشد -
توضیحات - موقعیت/نشانه مکانی عمومی - تاریخ انتشار/به‌روزرسانی در صورت
نمایش - زمان دریافت جزئیات

Parser باید label و value را جدا کند و به ترتیب ثابت DOM وابسته نباشد.
اگر جزئیات باز نشد، کارت حفظ و `detail_status=UNAVAILABLE` ثبت شود.
مقدار ناموجود null است، نه صفر.

## 10. نرمال‌سازی

-   ارقام فارسی و عربی به لاتین تبدیل شوند.
-   جداکننده‌ها و فاصله‌های غیرمعمول نرمال شوند.
-   مقدار خام هرگز حذف نشود.
-   تومان و ریال بدون قاعده روشن مخلوط نشوند.
-   قیمت کل، قیمت هر متر، ودیعه و پیش‌پرداخت فیلدهای جدا باشند.
-   تبدیل میلیون/میلیارد با حدس خودکار ممنوع؛ موارد مشکوک قرنطینه شوند.
-   متراژ فقط از label مربوط به متراژ استخراج شود.
-   ویژگی ناموجود null باشد.
-   وضعیت امکانات سه‌حالته: `YES`, `NO`, `UNKNOWN`.
-   نام منطقه با نوع اشاره ذخیره شود: `located_in`, `near`,
    `title_mention`, `description_mention`, `ambiguous`.
-   «نزدیک ولیعصر» با «واقع در ولیعصر» یکی نیست.
-   چند منطقه در عنوان به معنی تعلق قطعی به همه نیست.

## 11. مدل دیتابیس پیشنهادی

### `divar_crawl_jobs`

`id, query_fingerprint, search_url, city_slug, category_slug, query_text, bbox_json, status, started_at, finished_at, pages_seen, cards_seen, new_posts, details_fetched, errors_count, stop_reason, policy_version, parser_version`

### `divar_crawl_pages`

`id, job_id, page_sequence, page_url, cursor_fingerprint, response_status, content_type, cards_count, new_cards_count, page_hash, fetched_at, parse_status, error_code`

بدنه HTML فقط اگر مجاز، ضروری و دارای retention policy باشد ذخیره شود؛
پیش‌فرض metadata و hash.

### `divar_posts`

`id, source_post_id UNIQUE, canonical_url, title_raw, title_normalized, price_text_raw, price_amount_normalized, price_unit, area_sqm, build_year, rooms, floor, total_floors, parking_status, elevator_status, storage_status, balcony_status, description_text, location_text_raw, location_candidate, location_confidence, published_at_source, updated_at_source, first_seen_at, last_seen_at, detail_status, validation_status, parser_version, raw_fields_json`

### `divar_post_observations`

`id, source_post_id, observed_at, price_raw, price_normalized, title_hash, detail_hash, availability_status, crawl_job_id`

ذخیره تاریخچه فقط در محدوده مجاز و مطابق retention policy.

### `divar_crawl_errors`

`id, job_id, post_id nullable, stage, error_code, http_status, message_sanitized, occurred_at`

## 12. Deduplication

1.  کلید اصلی `source_post_id`.
2.  اگر شناسه در URL نیست، URL canonical پس از حذف tracking.
3.  عنوان/قیمت/متراژ فقط برای duplicate احتمالی‌اند، نه کلید قطعی.
4.  دو آگهی مشابه را خودکار ادغام نکن.
5.  یک آگهی که از چند query کشف شده یک رکورد اصلی و چند observation کشف
    داشته باشد.
6.  `first_seen_at` ثابت و `last_seen_at` به‌روزرسانی شود.

## 13. سرعت، صف و منابع

صف‌های جدا: - `search_pages` - `post_details` - `normalization` -
`retryable_errors`

تنظیمات: - max concurrent jobs - max pages/job - max posts/job - max
runtime - allowed request rate - max concurrency - connect/read
timeout - max response bytes

مقادیر اولیه محافظه‌کارانه و فقط در محدوده مجاز. افزایش نرخ برای عبور از
محدودیت ممنوع.

بهینه‌سازی: - HTTP parser اگر HTML کافی است. - Browser فقط در موارد
ضروری. - جزئیات فقط برای آگهی جدید یا جزئیات منقضی. - hash برای تشخیص
تغییر. - عدم دریافت تصویر در فاز اول مگر نیاز مشخص. - batch DB writes. -
index روی `source_post_id`, `first_seen_at`, `last_seen_at`,
`validation_status`. - یک خطای آگهی نباید کل Job را شکست دهد. - پاسخ
تخمین کاربر نباید منتظر crawl زنده بماند.

## 14. Retry و خطا

  خطا                   رفتار
  --------------------- --------------------------------------------------
  Timeout               retry محدود برای خطای گذرا
  5xx                   retry محدود در صورت نبود منع
  429                   توقف منبع و احترام به محدودیت؛ بدون retry تهاجمی
  401/403               توقف فوری و بررسی دستی
  CAPTCHA/challenge     توقف فوری؛ بدون دورزدن
  HTML خالی غیرمنتظره   parser/schema error
  selector پیدا نشد     ثبت خطا و توقف گسترش Job
  جزئیات حذف‌شده         حفظ کارت و `UNAVAILABLE`
  cursor تکراری         توقف pagination
  cursor نامعتبر        توقف و گزارش
  DB unavailable        توقف دریافت و حفظ Job state
  worker restart        resume از checkpoint معتبر

Retry باید idempotent باشد.

## 15. Checkpoint و Resume

پس از هر صفحه: - page sequence - شناسه‌های کشف‌شده - cursor فقط اگر مجاز و
موجود - تعداد کارت و page hash - وضعیت Job

پس از restart: 1. Job interrupted پیدا شود. 2. آخرین checkpoint خوانده
شود. 3. اعتبار cursor/URL ادامه بررسی شود. 4. cursor نامعتبر =\> ادامه
حدسی ممنوع؛ Job جدید فقط با تصمیم مدیر و dedup. 5. رکورد قبلی دوباره
ساخته نشود.

## 16. پنل و مانیتورینگ

نمایش: - نام جست‌وجو، منطقه و URL - زمان شروع/پایان - وضعیت - صفحات،
کارت‌ها، آگهی جدید - جزئیات موفق/ناموفق - duplicate و خطا - علت توقف -
نسخه parser - آخرین اجرای موفق

عملیات: - شروع، توقف، لغو - اجرای مجدد - مشاهده خطا - مشاهده نمونه
رکورد - غیرفعال‌سازی منبع

هیچ عملیات مدیریتی محدودیت دسترسی منبع را نادیده نگیرد.

## 17. تست‌های اجباری

### Parser نتایج

کارت کامل، بدون تصویر، بدون قیمت، قیمت متنی، URL نسبی/مطلق، شناسه
ناموجود، کارت متفاوت، ترتیب DOM متفاوت و selector تغییرکرده.

### Pagination

next URL، load-more، infinite scroll، اسکرول بدون آگهی جدید، پایان صریح،
cursor تکراری/نامعتبر، پاسخ بدون continuation، تغییر schema و منع دسترسی
صفحه بعد.

### جزئیات

فیلد کامل/ناقص، قیمت نامشخص، ارقام فارسی/عربی، توضیحات طولانی، صفحه
حذف‌شده، challenge، ردیف‌های تکراری.

### پایداری

اجرای دوباره، توقف وسط Job، restart worker، DB قطع، timeout، duplicate
بین queryها، checkpoint و جلوگیری از retry بی‌نهایت.

### پذیرش

-   تمام کارت‌های fixture قابل استخراج باشند.
-   هر کارت شناسه و لینک معتبر یا علت skip داشته باشد.
-   فیلد ناموجود صفر نشود.
-   cursor تکراری loop نسازد.
-   challenge/403/429 باعث توقف امن شود.
-   اجرای مجدد duplicate نسازد.
-   گزارش تعداد و علت موارد را نشان دهد.
-   ادعای «تمام آگهی‌ها» بدون شواهد کامل بودن ممنوع باشد.

## 18. نسخه‌بندی

-   parser version مستقل.
-   selectorها متمرکز.
-   fixtureهای HTML مجاز و بدون داده شخصی.
-   افت ناگهانی parse rate =\> safe stop.
-   تغییر selector با regression test.
-   endpoint غیررسمی hard-code نشود.
-   Adapterها feature flag داشته باشند.
-   Collector در صورت تغییر سیاست/دسترسی فوراً قابل غیرفعال‌سازی باشد.

## 19. ممنوعیت‌های پیاده‌سازی

-   دورزدن CAPTCHA/challenge
-   session یا حساب شخصی برای استخراج انبوه
-   جعل fingerprint یا چرخش IP برای عبور از محدودیت
-   درخواست موازی پرتعداد
-   حدس cursor یا pagination
-   فرض `page=2` بدون قرارداد واقعی
-   فرض پایان نتایج از ثابت‌ماندن DOM
-   ذخیره شماره و اطلاعات تماس غیرضروری
-   ادعای پوشش کامل همه آگهی‌ها
-   حذف رکورد مشکوک بدون ثبت دلیل

## 20. اقلام تحویل

1.  `divar_collector`
2.  `SearchURLBuilder`
3.  `PublicPageFetcher`
4.  `BrowserRenderer` در صورت نیاز و مجاز
5.  `ResultPageParser`
6.  `PaginationController`
7.  `PostDetailFetcher`
8.  `PostDetailParser`
9.  `Normalizer`
10. `Deduplicator`
11. migrations و Repository
12. Worker و checkpoint/resume
13. پنل وضعیت و log
14. تست‌های parser/pagination/detail/dedup/stop
15. runbook و راهنمای غیرفعال‌سازی

گزارش توسعه‌دهنده باید مشخص کند: - HTTP یا browser rendering کدام واقعاً
کار کرد؟ - چه فیلدهایی از کارت و جزئیات استخراج شدند؟ - pagination واقعی
و مجاز چه بود؟ - آیا cursor عمومی و قابل استفاده وجود داشت؟ - تعداد
صفحات و آگهی‌های تست‌شده چقدر بود؟ - duplicate، ناقص و غیرقابل دسترس چند
مورد بود؟ - challenge یا محدودیت مشاهده شد؟ - پایان نتایج قطعی بود یا
احتمالی؟ - چه محدودیت پوششی باقی مانده؟

**اصل نهایی:** این ماژول خزنده قابل ممیزی برای صفحات عمومی و مجاز است،
نه ابزار دورزدن محدودیت‌های دیوار. توقف امن، صحت وضعیت، جلوگیری از
duplicate و گزارش شفاف مهم‌تر از تعداد خام آگهی‌هاست.
