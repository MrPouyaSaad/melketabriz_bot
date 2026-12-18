# موتور یکپارچهٔ تحویل ملک V2 — گزارش پیاده‌سازی محلی

## ۱. معماری پیش از تغییر

ممیزی روی کد فعال انجام شد؛ تعاریف قدیمیِ shadow شده در آداپتر نیز بررسی شدند، ولی با مسیر فعال اشتباه گرفته نشدند. جستجوی سراسری متدهای `send_photo`، `send_media_group`، `send_message`، `send_document`، `InputMediaPhoto`، formatterها، gallery و سقف عکس انجام شد.

[فرستندهٔ مشترک](../../bot/send.py) از قبل وجود داشت، ولی تمرکز کامل نبود: کد، جستجو و پیش‌نمایش استوری از آن استفاده می‌کردند؛ مقایسه مستقیماً عکس می‌فرستاد. سقف دانلود مشترک ۴ بود. یک مسیرِ عکسِ ازپیش‌گرم‌شده می‌توانست ارسال را به همان یک عکس محدود کند. گالری فقط وقتی عکس خلاصه خالی بود بارگیری می‌شد. بعد از شکست آلبوم، تلاش عکس تکی صورت می‌گرفت؛ timeout نیز با رد قطعی تفاوت نداشت. zip عکس‌های موفق با ابتدای گالری می‌توانست file_id را به مرجع اشتباه نسبت دهد. دانلودهای cached و تازه، ترتیب اصلی را حفظ نمی‌کردند. SDK به‌طور پیش‌فرض خطاهای شبکه/سرور را retry می‌کرد.

## ۲ و ۳. موجودی مسیرها و سقف پیشین

| مسیر / محرک | فرستندهٔ قبلی | عکس قبلی / شکل | قالب مشترک / اقدامات | وضعیت V2 و ایمنی مهاجرت |
|---|---|---|---|---|
| کد مستقیم، ورود به حالت code و ارسال کد جدید در حالت found | code.handle → send_property | حداکثر ۴؛ album، single، text؛ warm ممکن بود ۱ | Share/local؛ visit/adv و موارد موجود در code_result_kb | موتور مشترک؛ payloadها حفظ؛ یک پیام همراه |
| جستجوی بودجه، wizard و نتایج معمولی | search.do_search → run_send_session → _send_batch | همان ۴ | Share/local؛ کنترل ادامه/لغو و انتخاب بازدید در سطح session | موتور مشترک؛ ترتیب buffer، شمارنده و کنترل session حفظ |
| لینک ذخیره‌شدهٔ فیلتر، /start و ادامهٔ صفحات | handler._handle_saved_search_link → search | همان ۴، گاهی prepared primary تنها | Share/local؛ deep-link و continuation | همان موتور؛ بدون تغییر معنای لینک/صفحه/کش |
| لینک‌ساز چندکدی و مجموعهٔ cached، ترتیب کدهای انتخاب‌شده | share_links/search_link_cache → search._send_batch | همان ۴، warm اولیه ۱ | همان قالب؛ اقدامات session | هر ملک یک album مستقل؛ cache warmer صرفاً آماده‌سازی است، نه فرستنده |
| چند کد در متنِ lookup مستقیم | پیش‌تر regex فقط نخستین کد را انتخاب می‌کرد | یک ملک، حداکثر ۴ | همان code | اکنون تا ۱۰ کد یکتا، به ترتیب، با بازاستفاده از workflow تک‌کد؛ بیش از ۱۰ رد می‌شود |
| پیش‌نمایش آگهی در ابزار استوری | story.handle → send_property | همان ۴ | Share/local؛ story_CODE و visit_CODE | موتور مشترک و همان دکمه‌ها |
| کارت اول و دوم مقایسه | comparison._send_card → send_photo مستقیم | حداکثر ۱ برای هر کارت؛ caption بیش از ۱۰۲۴ → متن | قالب تخصصی property_card؛ اولویت/کنترل‌های مقایسه جدا | همان دو کارت؛ caption سفارشی + موتور مشترک، max_photos=1، بدون resolve گالری |
| خروجی نهایی استوری ساخته‌شده | story_maker.create_story_for_property → send_photo | یک پوستر ۱۰۸۰×۱۹۲۰، نه گالری اصل | قالب و دکمهٔ اینستاگرام اختصاصی | استثنا، دست‌نخورده؛ تبدیل به آلبوم، معنای خروجی را عوض می‌کند |
| کاتالوگ PDF | catalog._render_and_send → send_document | سند، نه آلبوم | renderer و کنترل‌های کاتالوگ | دست‌نخورده؛ Catalog V5 تغییر نکرد |
| خلاصهٔ DOCX جستجو | search._send_summary_docx → send_document | سند؛ helper موجود، ارسال خودکار خلاصه غیرفعال است | سند اختصاصی | استثنای سند، دست‌نخورده |
| انتشار زمان‌بندی‌شدهٔ گروه/کانال | core.publishing.process_due_jobs → send_message | صفر عکس؛ قطعات متن تا ۳۹۰۰ کاراکتر | format_property_local؛ بدون callback مشتری | استثنای ledger، عمداً متن‌محور باقی ماند |
| علاقه‌مندی موجود | callbacks.cb_like/dislike/adv | ارسال دوبارهٔ آگهی ندارد؛ فقط state و markup و متن راهنما | payload و shown/liked | فرستندهٔ مستقل پیدا نشد؛ تغییری لازم نبود؛ قابلیت حرفه‌ای favorites هنوز available نیست |
| پیشنهادهای ملک | همان نتایج جستجو و buffer؛ موتور توصیه‌گر مستقل فعال پیدا نشد | مشترک ۴ | همان search | از موتور مشترک استفاده می‌کند؛ قابلیت جدید توصیه‌گر ساخته نشد |
| استفادهٔ مالک از کد/جستجو/استوری | همان handler/flows | همان سقف مسیر مربوطه | همان مالکیت و context بات | مسیر ارسال مستقل مالک پیدا نشد |
| پاسخ آزاد مالک به lead، Reporter، اعلان سفارش/تیکت/فعال‌سازی، broadcast ادمین قدیمی | send_text یا send_message/HTTP sendMessage | متن اعلان/پاسخ، نه آگهی ساختاریافته | مخاطب و قواعد اختصاصی | خارج از دامنه؛ هیچ CRM/Reporter بازنویسی نشد |

[انتخاب ملک](../../core/property_selection.py) دادهٔ انتخاب‌شده تولید می‌کند؛ هیچ متد ارسال شبکه در آن نیست. صفحهٔ رادار و زیرساخت intelligence نیز فرستندهٔ آگهی مشتری نیستند و تغییر نکردند.

## ۴. موتور مشترک جدید

قرارداد سازگار با فراخوانی‌های قدیمی:

```python
result = await send_property(
    prop, chat_id, header=None,
    caption=None, reply_markup=None, actions_text=None,
    resolve_gallery=True, max_photos=MAX_PROPERTY_PHOTOS,
)
```

مسئولیت‌ها جدا هستند:

1. آداپتر موجود: source snapshot، Share و گالری دقیق کد، کش موجود.
2. images: انتخاب/association/حذف تکرار، دانلود مجاز، raster preflight، بهینه‌سازی شرطی.
3. formatting: همان قالب‌های موجود؛ اطلاعات واقعی، پول و اعداد فارسی، هویت صاحب همین بات و لینک مجاز حفظ می‌شوند.
4. deliver_property_media: تنها پیاده‌سازی album/photo/text برای آگهی‌های واجد شرایط.
5. caller: انتخاب، tenant، chat مقصد، caption تخصصی و callbackهای خودش را مشخص می‌کند.
6. DeliveryResult: status، code، mode، photo_count، تمام message_ids موجود، error، retry_after و warnings.

وضعیت‌ها `sent / partial / rejected / uncertain / unavailable / busy` هستند. `ok` فقط برای `sent` درست است. نتیجهٔ ناقص آلبوم uncertain است؛ شناسه‌های دریافت‌شده از بین نمی‌روند. search نتیجهٔ ناموفق را موفق نمی‌شمارد و آلبوم نامعلوم را دوباره نمی‌فرستد. لغو session منتشر می‌شود و ترافیک fallback تولید نمی‌کند.

## ۵. فایل‌های این تغییر

- [bot/constants.py](../../bot/constants.py): تنها سقف رسانه `MAX_PROPERTY_PHOTOS = 10`، نام قدیمی alias همان مقدار است.
- [bot/send.py](../../bot/send.py): موتور مشترک، admission، transport، caption و نتیجه.
- [bot/images.py](../../bot/images.py): آماده‌سازی ایمن، کش، dedup، raster و محدودیت منابع.
- [bot/api_client.py](../../bot/api_client.py): حفظ metadata تصاویر، API-first gallery، fallback متصل به کد، نسل امن کش گالری. تابع analytics قبلی دست‌نخورده است.
- [bot/main.py](../../bot/main.py): ساخت کلاینت با auto_retry=False و max_retries=0؛ polling تازه‌ای ایجاد نشده است.
- [bot/flows/code.py](../../bot/flows/code.py): چندکد و واگذاری دکمه‌ها به موتور.
- [bot/flows/story.py](../../bot/flows/story.py): واگذاری دکمه‌های پیش‌نمایش به موتور؛ تولید استوری تغییر نکرد.
- [bot/flows/search.py](../../bot/flows/search.py): prefetch فقط مرجع گالری؛ آماده‌سازی از موتور، شمارش نتیجهٔ واقعی.
- [bot/flows/comparison.py](../../bot/flows/comparison.py): حذف send_photo مستقلِ کارت و استفاده از caption اختصاصی در موتور.
- [scripts/smoke_property_delivery.py](../../scripts/smoke_property_delivery.py): تست‌های جدید و سنجش پاسخ‌گویی.
- [scripts/smoke_code_link_performance.py](../../scripts/smoke_code_link_performance.py): mock گالری جدید و منع شبکهٔ requests؛ assertionها تضعیف نشدند.
- همین گزارش.

تغییرات ازقبل‌موجودِ worktree حفظ شدند. migration، dependency جدید، UI تنظیمات تازه، تغییر Golden Radar، intelligence، CRM یا ledger انتشار در این کار وجود ندارد. تست‌ها فایل‌های bytecode محلی را هم بازتولید می‌کنند؛ این‌ها deliverable کد نیستند.

## ۶. کشف و حذف تکرار تصویر

منبع نخست همان `/properties/list` موجود با query دقیق code است؛ ردیف‌های کد دیگر و آگهی منتشرنشده پذیرفته نمی‌شوند. endpoint مستندِ جداگانهٔ detail/gallery در کد یافت نشد و endpoint حدسی ایجاد نشد. حتی اگر summary یک عکس داشته باشد، sender گالری موجودِ آداپتر را درخواست می‌کند؛ کش معتبر مانع دریافت تکراری می‌شود.

fallback صفحهٔ عمومی قبلی حفظ شده، اما scraper جدیدی اضافه نشده است: فقط شیء JSON همان code با وضعیت انتشار صریح و آرایهٔ images قابل‌قبول است. URLهای عمومی صفحه، عکس‌های related listings، avatar و branding کافی نیستند. اگر مالکیت عکس قابل اثبات نباشد، fallback متنی ترجیح داده می‌شود. cache key گالری `gallery-v3` شده تا نتایج regex قدیمی استفاده نشوند؛ دادهٔ کش قدیمی به‌صورت تخریبی پاک نشده است.

ترتیب منبع حفظ می‌شود و primary صریح اول قرار می‌گیرد. stable image ID / media ID و URL canonical قبل از cap حذف تکرار می‌شوند. پس از دانلود، SHA-256 محتوای آماده‌شده، عکس کاملاً یکسان را حذف می‌کند؛ perceptual similarity استفاده نشده است. metadata کدِ متفاوت رد می‌شود. تا ۱۰۰ candidate بررسی می‌شود، اما فقط حداکثر ۱۰ عکس معتبر وارد تحویل می‌شود؛ خراب بودن عکس اول، عکس معتبر یازدهم را پنهان نمی‌کند.

کلید کش گالری و بایت، bot و environment و source/version/generation را جدا می‌کند؛ کلید بایت code و URL را هم دارد و root خصوصی همان بات حفظ می‌شود. prepared path ذخیره‌شدهٔ قدیمی به‌عنوان مجوز ارسال فایل محلی اعتماد نمی‌شود؛ عکس‌ها از کش معتبر دوباره resolve می‌شوند. کش file_id قبلی به علت mapping ناامن عکس‌های شکست‌خورده کنار گذاشته شده است؛ فایل قبلی حذف نمی‌شود. بایت‌های آماده‌شده همچنان cache می‌شوند، اما upload مجدد ممکن است؛ هیچ بهبود پهنای‌باندِ file_id ادعا نمی‌شود.

## ۷. بهینه‌سازی و حدود منابع

- JPEG/PNG سازگار، با orientation عادی و ضلع بلند حداکثر ۱۹۲۰، بدون recompress نگه داشته می‌شود.
- در صورت نیاز: EXIF transpose، حفظ نسبت، thumbnail بدون upscale، JPEG quality=85؛ WEBP تبدیل می‌شود. ICC در خروجی تبدیل‌شده تا حد عملی حفظ می‌شود. watermark حذف/ویرایش، crop، sharpening یا تصویرسازی وجود ندارد.
- عکس نامعتبر، resize ناموفق، فرمت غیرمجاز، بیش از ۱۶ میلیون پیکسل یا سقف بایت رد می‌شود؛ سایر عکس‌های همان ملک باقی می‌مانند.
- سقف عملیاتی هر دانلود ۸ MiB پیش‌فرض، قابل تنظیم با `PROPERTY_MEDIA_MAX_BYTES` (۱ KiB تا ۱۶ MiB)؛ جمع بایت‌های آماده‌شدهٔ هر ملک ۲۴ MiB. این اعداد محدودیت ادعایی بله نیستند.
- دو ارسال هم‌زمان در هر runtime/event loop؛ حداکثر ۱۶ درخواست پذیرفته‌شدهٔ هم‌زمان شامل منتظرها. دو کار آماده‌سازی و دو decoder فعال؛ cache warmerها هم از بودجهٔ decoder مشترک استفاده می‌کنند.
- دو source job متعلق به موتور؛ slot تا پایان واقعی thread نگه داشته می‌شود، حتی اگر مشتری timeout/cancel شود. صف thread با لغوهای متوالی رشد نامحدود نمی‌کند.
- Share حداکثر انتظار ۱۵ ثانیه، gallery ۱۸، preparation ۲۵. budget درونی دانلود ۲۰ ثانیه است؛ DNS انتظار ۲، connect حداکثر ۲ و read حداکثر ۴ ثانیه، دو redirect مجاز. cancellation کار thread را جادویی متوقف نمی‌کند؛ کار پس‌زمینه با بودجهٔ خودش تمام می‌شود و چیزی ارسال نمی‌کند.
- HTTPS فقط، میزبان‌های موجود سایت/CDN/API و موارد operator-approved در `PROPERTY_MEDIA_HOSTS`. credential URL، port غیرمجاز، private/link-local/loopback و scheme ناامن رد می‌شوند. DNS اعتبارسنجی و IP اتصال واقعی pin می‌شود؛ SNI و certificate hostname همان hostname اصلی باقی می‌مانند. redirectها دوباره کنترل می‌شوند؛ proxy تودرتو فقط CDN شناخته‌شده را می‌پذیرد.
- stream محدود، کنترل Content-Length و شمارش واقعی بایت، validation پیکسل پیش از decode، temp atomic و cleanup؛ فایل اصل به ذخیره‌سازی عمومی اضافه نمی‌شود. کش خصوصی همان سیاست موجود سقف حجم و TTL را دارد.

بودجهٔ بایت و پیکسل، مصرف ورودی/بافر/decoder را محدود می‌کند؛ ۲۴ MiB معادل RSS نیست و سقف RSS کل process ادعا نشده است. cache warmerهای قدیمی همچنان API خود را دارند، ولی sender هرگز به analytics worker وابسته نیست.

## ۸. رفتار SDK بله: چه چیزی واقعاً تأیید شد؟

SDK نصب‌شده `baleRobot 0.1.1` بررسی شد: `send_media_group` آرایهٔ InputMedia دریافت می‌کند، فایل‌های داخلی با attach:// multipart ارسال می‌شوند و خروجی list[Message] است. `InputMediaPhoto` caption دارد. `send_photo` در docstring SDK سقف caption برابر ۴۰۹۶ را اعلام می‌کند. پارامتر صریح reply_markup در امضای album نیست؛ اتکا به **kwargs برای keyboard آلبوم قابل‌اثبات نیست و استفاده نشده است.

تست با خود AsyncBaleClient و httpx.MockTransport اثبات کرد: ۱۰ فایل در **یک** درخواست multipart به sendMediaGroup، ده شناسهٔ پیام و عدم retry پس از ReadTimeout. این تست، سازگاری client-side را می‌سنجد، نه پذیرش واقعی سرور بله.

حداکثر اندازهٔ فایل و limit caption آلبوم از SDK قابل تأیید نبود. `PROPERTY_ALBUM_CAPTION_LIMIT` پیش‌فرض احتیاطی ۱۰۲۴، قابل تنظیم ۱ تا ۴۰۹۶ است؛ عددِ رسمی بله معرفی نشده است. سقف ۱۰ عکس سیاست خواسته‌شدهٔ محصول است. نیاز به تست زندهٔ مجاز آینده برای پذیرش server-side باقی است.

## ۹. متن، دکمه و retry

صفر عکس → متن موجود؛ یک عکس → یک sendPhoto؛ دو تا ده → یک sendMediaGroup. هیچ fallback به رگبار عکس تکی وجود ندارد و یک ملک به دو آلبوم شکسته نمی‌شود.

شرح روی اولین عکس، روی بقیه بدون caption. اگر caption جا نشود، شرح کامل به پیام همراه می‌رود. دکمه‌های album روی همان پیام همراه هستند؛ در code/story متن سرریز و اقدامات با هم ترکیب می‌شوند. single photo با keyboard بدون متن اضافی می‌تواند همان keyboard را داشته باشد. متن غیرعادیِ بیش از ۴۰۹۶ واحد UTF-16، بدون حذف کاراکتر به چند پیام تقسیم می‌شود؛ این تنها استثنای ضروریِ «یک پیام همراه» است. قالب مقایسه عمداً بازفرمت نمی‌شود.

429 صریح با retry_after حداکثر ۲ ثانیه فقط یک retry دارد؛ 429 طولانی به caller برمی‌گردد. خطای قطعی 4xx rejected، خطای شبکه/timeout/5xx uncertain است. retry خودکار SDK در runtime بات خاموش شده است. خطا، پاسخ ناقص یا نامعلوم هرگز به ارسال عکس تکی/متن تکراری تبدیل نمی‌شود. لغو به caller منتشر می‌شود. تضمین exactly-once یا idempotency سمت provider وجود ندارد. polling همان حلقهٔ قبلی با کنترل خطای خودش است؛ Worker یا polling دوم راه‌اندازی نشده است.

## ۱۰. مرز دقیق انتشار زمان‌بندی‌شده

[core/publishing.py](../../core/publishing.py) تغییر نکرد. هر PublishingDelivery یک payload_text، یک idempotency_key، lease و یک bale_message_id دارد. تبدیل آن به album ده‌پیامی، بدون child-media ledger و ثبت تمام IDها، ایمن نیست. بنابراین این مسیر عمداً همچنان صفر عکس/متنی است، نه «ارسال آلبوم یکپارچه».

formatter مشترک از قبل برقرار است. برای مهاجرت آینده باید granularity ثبت پیام‌های آلبوم، نتیجهٔ partial/uncertain، snapshot رسانه و retry/reconciliation ledger طراحی شود؛ سپس می‌تواند از deliver_property_media مشترک استفاده کند. این کار بدون آن تغییر مدل پنهان انجام نشده است. مقصد تأییدشده، feature gate، مالکیت، retries، زمان‌بندی، lease و رفتار ledger فعلی حفظ و تست شدند.

## ۱۱. سنجش کارایی و روش

محیط Windows، interpreter پروژه Python 3.13.5. benchmark جدید: ۸ درخواست هم‌زمان، هرکدام ۱۰ InputFile، آماده‌سازی mock شامل sleep ۸۰ms در executor و ساخت rasterهای واقعی کوچک، transport غیرشبکه‌ای با delay ۲ms، heartbeat با sleep ۵ms برای ۱۰۰ نوبت؛ asyncio debug تست و tracemalloc روشن.

آخرین اجرای کامل ۴۵ تست: ۵٫۴۰۳ ثانیه؛ benchmark: ۱۷۹۰٫۲۱ms، بیشترین فاصلهٔ heartbeat برابر ۵۲٫۹۵ms، peak تخصیص Python برابر ۳۷۲۰۸۵ بایت؛ بیشترین ارسال موازی مشاهده‌شده ۲. در اجراهای قبلی همین سناریو، heartbeat حدود ۳۵ تا ۱۱۸ms بود (بار هم‌زمان suiteهای دیگر اثر داشت). این اندازه‌گیری RSS، دانلود/آپلود واقعی یا benchmark قبل/بعد Production نیست. تست جدا، resize واقعی ۳۰۰۰×۱۵۰۰ به ۱۹۲۰×۹۶۰ و EXIF را هم اجرا کرد.

استقلال intelligence: تست موجودِ worker مشغول، enqueue برابر ۲۴۳٫۳۹ms و lookup بات با API mock برابر ۷٫۲۹ms؛ سه تست استقلال/آداپتر/worker مشغول موفق بودند. هیچ وابستگی تازه به آن worker اضافه نشده است.

## ۱۲. نتیجهٔ تست‌ها

هر suite دارای DB سراسری در process مستقل اجرا شد؛ DBها موقت‌اند.

| مجموعه | پیش از تغییر | بازآزمایی |
|---|---|---|
| موتور جدید | وجود نداشت | ۴۵/۴۵ موفق؛ counts ۰،۱،۲،۵،۸،۹،۱۰،۱۱،۲۰ به‌صورت subtest |
| property selection | ۱۰/۱۰ | ۱۰/۱۰ |
| property comparison | ۱۰/۱۰ | ۱۰/۱۰ |
| feature flags | ۱۰/۱۰ | ۱۰/۱۰ |
| property message regressions | PASS | PASS |
| advisor bot regressions | — | PASS؛ DB موقت wrapper، Reporter در نبود fixture مرکزی خطای OperationalError را catch کرد |
| code-link performance/cache | — | ۱۳/۱۳ پس از اصلاح fixture |
| filter link pagination | — | PASS؛ ۲۴/۲۵/۴۸/۴۹/۱۵۰، ترتیب/فیلتر/dedup/retry |
| publishing | PASS | PASS؛ ledger، restart، idempotency، مقصد/مالکیت/flag |
| Reporter recipient API | — | PASS؛ مجوز، verification، privacy/masking و disable |
| analytics independence | — | ۳/۳؛ تست‌های ۲۲،۲۳،۳۰ موجود |
| Catalog V5 و suite کاتالوگ | ۳۵/۳۶ | همان ۳۵/۳۶؛ خطای موجودِ V3 |

خطای کاتالوگ: `test_v3_persian_grouping_preserves_identifiers_and_density_changes_content` انتظار برچسب «امکانات:» دارد؛ خروجی renderer آن را ندارد. پیش از این refactor نیز همان failure وجود داشت و renderer/test برای مخفی‌کردن آن تغییر نکرد.

اجرای اولیهٔ هم‌زمان سه module در یک unittest process پنج failure کاذبِ مقایسه ایجاد کرد، چون moduleها env و DB global یکدیگر را عوض می‌کنند؛ بازاجرای مستقل هر سه موفق بود. بعضی اجراهای `-m unittest` نیز پس از OK، warning پاک‌سازی Windows برای SQLite باز داشتند؛ خطای assertion نبود و فایل پروژه‌ای پاک نشد.

در اجرای اولیهٔ code-link test، mock قدیمیِ downloader فقط keyword می‌پذیرفت و گالری mock نشده بود؛ مسیر جدید تلاش درخواست بدون mock به منبع تنظیم‌شده کرد و timeout ثبت شد. این را نمی‌توان «تمام اجراها بدون تلاش شبکه» نامید. فراخوانی downloader به keyword سازگار برگشت، گالری fixture اضافه شد و guard منع requests افزوده شد؛ اجرای بعدی ۱۳/۱۳ در ۷٫۵۴۵ ثانیه و تکرار بعدی ۶٫۰۳۴ ثانیه موفق بود. هیچ پیام واقعی بله، polling زنده، login یا DB Production استفاده نشد. این محدودیت تست قدیمی صریحاً گزارش می‌شود، نه پنهان.

تست‌های جدید نیز guard منع requests دارند. runtime API در سناریوی تست با خود SDK فقط از MockTransport عبور می‌کند. AST یازده فایل Python موفق بود؛ diagnostics فایل‌های ویرایش‌شده خطایی نشان نداد؛ git diff --check خطای whitespace نداشت (warningهای LF/CRLF موجودند).

## ۱۳. محدودیت‌های نیازمند اعتبارسنجی زندهٔ مجاز

پذیرش واقعی آلبوم ۱۰عکسی توسط بله، caption آلبوم و محدودیت واقعی حجم/aspect، file_id و رفتار keyboard در کلاینت‌های بله، نرخ واقعی و کیفیت/زمان شبکه هنوز live-validation ندارند. گالری فقط به اندازهٔ دادهٔ موجود در API یا JSON متصل به همان کد قابل کشف است؛ endpoint نامعلوم اختراع نشده و وجود ده عکس برای هر آگهی ادعا نمی‌شود. host اضافه باید توسط operator در allowlist قرار گیرد، نه مشتری. بعضی تصاویرِ قبلاً استخراج‌شده با regex اکنون عمداً کنار گذاشته می‌شوند، چون تعلق آن‌ها اثبات نمی‌شود.

## ۱۴. وضعیت تمرکز و توقف

تمام ارسال‌های فعالِ واجد شرایطِ **آگهی معمولی مشتری** از send_property و transport مشترک عبور می‌کنند. کارت‌های تخصصی مقایسه نیز همین transport را با یک عکس استفاده می‌کنند. PDF، DOCX، استوری رندرشده و انتشار زمان‌بندی‌شده استثناهای واقعی و صریح‌اند؛ ادعای تمرکز تمام رسانه‌های پروژه یا آلبومی‌شدن publisher مطرح نیست.

هیچ deploy، worker زنده، پیام بلهٔ واقعی، migration عملیاتی، تغییر secret یا تغییر Golden Radar/intelligence انجام نشد. کار در همین فاز محلی متوقف می‌شود.
