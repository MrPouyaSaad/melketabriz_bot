# بات گزارشگر مرکزی

بات گزارشگر یک singleton پلتفرمی است و در جدول `reporter_bots` نگه‌داری می‌شود؛ برای آن `Tenant`، منوی جستجوی ملک یا مالک مشتری ساخته نمی‌شود.

## پنل

مسیر مدیریت سوپرادمین: `/admin/reporter`

ثبت توکن فقط پس از `getMe` انجام می‌شود. مقدار خام در پاسخ، قالب HTML، لاگ و جدول تحویل ذخیره یا نمایش داده نمی‌شود و مقدار ذخیره‌شده با `TOKEN_ENCRYPTION_KEY` رمزگذاری است. در هر لحظه فقط یک رکورد singleton فعال می‌تواند وجود داشته باشد.

## تحویل اعلان

کد سرویس در [core/reporter.py](../../core/reporter.py) است. `deliver_report(tenant_id=..., event_type=..., text=..., idempotency_key=...)` مالک تأییدشدهٔ همان tenant را از `BaleOwnerIdentity` پیدا می‌کند و پیام را با توکن گزارشگر ارسال می‌کند؛ توکن tenant مشتری هرگز در این مسیر خوانده نمی‌شود. مقصد خصوصی گزارشگر (`reporter_chat_id`) جدا از `bale_user_id` هویتی ذخیره می‌شود و فقط پس از `/start` خصوصی از حساب Bale تأییدشده فعال می‌شود.

نتیجهٔ هر ارسال در `reporter_delivery_logs` ثبت می‌شود و وضعیت آخرین ارسال، خطا و زمان آن در پنل قابل مشاهده است. `worker.py` فقط runtime tenantهای مرکزی و retry گزارش‌ها را اجرا می‌کند؛ دریافت `/start` و `/stop` با `reporter_worker.py` و سرویس systemd مستقل `advisor24-reporter.service` انجام می‌شود.

در مرز تحویل فقط رویدادهای `visit.request` و `consultation.request` پذیرفته
می‌شوند؛ جستجو، پیام مشتری و رویدادهای دیگر به مالک ارسال نمی‌شوند. پیام آزمایشی
پنل یک عملیات جداگانهٔ سوپرادمین است. کلید idempotency با tenant منبع scope می‌شود
تا یک کلید یکسان در دو بات مستقل، گزارش یکی را از دیگری حذف نکند.

اعلان فعال‌شدن بات مشاور نیز در `bot_activation_notices` نگه‌داری می‌شود. اعلان
یک‌باره claim می‌شود؛ restart و چند worker هم‌زمان پیام تکراری تولید نمی‌کنند.
اگر نتیجهٔ ارسال نامعلوم باشد، ارسال خودکار دوباره انجام نمی‌شود.

## اتصال مقصد خصوصی مالک

برای ثبت مقصد خصوصی، دریافت‌کنندهٔ update خود بات گزارشگر باید `/start` را به
`bot.reporter_handler.handle_update` بدهد. این adapter فقط `from_user.id` را با
`BaleOwnerIdentity` تأییدشده تطبیق می‌دهد، فقط چت خصوصی را می‌پذیرد و `bale_chat_id`
را جدا از `bale_user_id` ذخیره می‌کند. چت بات مشاور یا شناسهٔ حدس‌زده‌شده پذیرفته
نمی‌شود. مالک باید ابتدا در پنل Advisor24 به یک حساب مالک فعال و بات مشاور فعال
متصل و هویت Bale او به‌صورت تأییدشده ثبت شده باشد. سپس مالک در چت خصوصی گزارشگر
`/start` بفرستد؛ برای توقف اعلان‌ها `/stop` و برای اتصال دوباره `/start` بفرستد.
اسکریپت انتشار لینوکس سرویس مستقل را نصب، فعال و راه‌اندازی می‌کند. سرویس در نبود
پیکربندی گزارشگر منتظر می‌ماند و پس از restart مقصد اشتراک را از پایگاه‌داده
بازیابی می‌کند. اجرای محلی intake با
`.\.venv\Scripts\python.exe reporter_worker.py` (ویندوز) یا
`./.venv/bin/python reporter_worker.py` (لینوکس) انجام می‌شود.

## تست

```powershell
.\.venv\Scripts\python.exe scripts\smoke_reporter_bot.py
.\.venv\Scripts\python.exe scripts\smoke_reporter_owner_recognition.py
.\.venv\Scripts\python.exe scripts\smoke_reporter_events.py
.\.venv\Scripts\python.exe scripts\smoke_activation_notice.py
```

این تست‌ها یک دیتابیس SQLite موقت و کلید رمزگذاری آزمایشی می‌سازند و Bale را mock می‌کنند؛ به دیتابیس پنل یا توکن واقعی دست نمی‌زنند. از اجرای نسخه‌های قدیمی این اسکریپت‌ها علیه دیتابیس عملیاتی خودداری کنید؛ نسخهٔ قدیمی `smoke_reporter_bot.py` رکورد `central` موجود را بازنویسی و در پایان حذف می‌کرد.
