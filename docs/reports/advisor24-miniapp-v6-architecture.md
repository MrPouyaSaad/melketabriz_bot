# معماری Advisor24 Mini App V6

## دامنه

V6 فقط دو ماژول مدیریت بات را در قالب Mini App موبایل‌محور اضافه می‌کند:

- ارسال زمان‌دار: انتخاب با کد آگهی، فیلتر یا لینک ذخیره‌شده؛ بازبینی؛ انتخاب مقصد تأییدشده؛ زمان‌بندی یک‌باره/روزانه/هفتگی؛ مشاهده و کنترل برنامه‌ها.
- لینک‌ساز: ساخت لینک از کدها یا همان فیلترهای جست‌وجوی Advisor24؛ مشاهده لینک‌های من؛ غیرفعال‌سازی لینک.

منطق انتخاب، کش لینک، احراز مقصد، scheduler و کنترل دسترسی دوباره‌سازی نشده‌اند و از سرویس‌های موجود استفاده می‌کنند.

## اجزای پیاده‌سازی

```text
دکمه /manage در گفت‌وگوی خصوصی
        |
        | ManagementChallenge(purpose=miniapp_launch, one-time, 120s)
        v
Bale web_app button -> /miniapp/{publishing|links}
        |
        | Bale.WebApp.initData -> POST /api/miniapp/session
        | HMAC-SHA-256 با توکن همان Tenant + تطبیق bale_user_id
        v
نشست امضاشده HttpOnly (۱۵ دقیقه) + CSRF cookie
        |
        | RBAC زنده در هر درخواست
        v
routeهای Mini App -> core.publishing / core.management / core.search_link_cache
```

فایل‌های اصلی:

- `core/miniapp.py`: challenge، اعتبارسنجی initData، نشست امضاشده، CSRF و بازبینی RBAC.
- `apps/web/miniapp_routes.py`: صفحه و APIهای دو ماژول.
- `apps/web/templates/miniapp.html`: shell مستقل صفحه.
- `apps/web/static/js/miniapp.js`: state machine و فرم‌های موبایل.
- `apps/web/static/css/miniapp.css`: RTL، breakpointها، safe-area و theme.
- `bot/flows/management.py` و `bot/keyboards.py`: دکمهٔ `web_app` و صدور launch challenge.

## URL محیط محلی

`APP_BASE_URL` آدرس پنل را نگه می‌دارد و `MINIAPP_BASE_URL`، در صورت تنظیم، فقط مبنای لینک Mini App است. مقدار پیش‌فرض دومی همان `APP_BASE_URL` است؛ بنابراین محیط محلی بدون override به loopback می‌رود و برای Bale باید هنگام تست با یک URL عمومی HTTPS جایگزین شود. host این override نیز به allow-list محلی TrustedHost اضافه می‌شود.

## APIهای داخلی

| مسیر | کاربرد | مجوز |
|---|---|---|
| `GET /miniapp/publishing` | shell ارسال زمان‌دار | پیش از نشست بدون دادهٔ tenant |
| `GET /miniapp/links` | shell لینک‌ساز | پیش از نشست بدون دادهٔ tenant |
| `POST /api/miniapp/session` | تبدیل challenge به نشست | challenge یک‌بارمصرف + initData یا fallback خصوصی |
| `GET /api/miniapp/{feature}/bootstrap` | دادهٔ اولیه و inventory | `publishing.view` یا `links.view` |
| `POST /api/miniapp/publishing/select` | selection و preview | `publishing.create` + CSRF |
| `POST /api/miniapp/publishing/jobs` | ثبت job موجود | `publishing.create` + confirmation یک‌بارمصرف |
| `POST /api/miniapp/publishing/jobs/{id}/action` | توقف/ادامه/لغو | RBAC موجود + CSRF |
| `POST /api/miniapp/links` | ساخت code/filter link | `links.create` + CSRF |
| `POST /api/miniapp/links/{short_id}/disable` | غیرفعال‌سازی | `links.manage` + CSRF |

## امنیت

1. توکن بات، `APP_SECRET_KEY` و credential پنل هرگز به browser یا URL ارسال نمی‌شوند. URL فقط challenge تصادفی کوتاه‌عمر دارد.
2. در حالت اصلی، `Bale.WebApp.initData` خام به سرور می‌رسد؛ `initDataUnsafe` مصرف نمی‌شود. SDK موجود `baleRobot.validate_init_data` با الگوریتم HMAC-SHA-256 و `auth_date` حداکثر ۱۲۰ ثانیه آن را بررسی می‌کند.
3. شناسهٔ کاربر امضاشده با شناسهٔ challenge مقایسه می‌شود و سپس `access.require` اجرا می‌شود.
4. نشست browser امضاشده، HttpOnly و ۱۵ دقیقه‌ای است؛ در هر درخواست tenant و مجوز دوباره از DB خوانده می‌شود تا لغو کاربر/بات اثر کند.
5. عملیات تغییر‌دهنده double-submit CSRF دارند. confirmation انتخاب انتشار نیز one-time است و با actor و tenant محدود می‌شود.
6. صفحهٔ Mini App `Cache-Control: no-store` و CSP با `frame-ancestors https://*.bale.ai` دارد؛ برای سازگاری iframe، `X-Frame-Options: DENY` روی همین مسیر حذف می‌شود.
7. اگر client قدیمی `initData` ندهد، فقط challenge یک‌بارمصرفی که از دکمهٔ مدیریت در گفت‌وگوی خصوصی صادر شده، به‌عنوان fallback پذیرفته می‌شود و نتیجه audit/RBAC همان مسیر را دارد.

## داده و اجرای واقعی

هیچ جدول scheduler یا ارسال‌کنندهٔ جدیدی ایجاد نشده است. ثبت job به `management.save_job` و اجرای بعدی به scheduler موجود واگذار می‌شود. ساخت filter link همان مسیر cache و آماده‌سازی موجود را علامت‌گذاری می‌کند و ارسال پیام در این تغییر انجام نمی‌شود.

## محدودیت‌های آگاهانه

- نمایش و تست کامل داخل client واقعی Bale به credential و صفحهٔ shared نیاز دارد؛ تست محلی با TestClient انجام شده است.
- fallback خصوصی برای clientهایی است که initData ندارند و باید فقط از دکمهٔ صادرشده توسط flow مدیریت استفاده شود.
- rate limit اختصاصی Mini App در این patch اضافه نشده؛ challenge یک‌بارمصرف، TTL کوتاه، CSRF و RBAC زنده کنترل‌های فعلی هستند.
