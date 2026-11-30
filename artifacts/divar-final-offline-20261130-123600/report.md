# Final Divar Collector — اصلاح هدفمند آفلاین

## نتیجه Benchmark ثابت

Fixture واقعی ۹ کارتی در ۲۰ پنجره، با تغییر style و data-index، در SQLite مستقل مقایسه شد. همان کد پیش از اصلاح با snapshot بایت‌کد همان Python 3.13 اجرا شد؛ کد جدید نیز با همان ورودی و شرایط اجرا شد. هیچ درخواست زنده ارسال نشد.

| معیار | قبل | بعد |
|---|---:|---:|
| مشاهده کارت | 180 | 180 |
| Parse کامل | 180 | 9 |
| Normalize | 9 | 9 |
| Repository کامل | 9 | 9 |
| Repository سبک / دسته‌ای | 171 | 19 |
| کل فراخوانی Repository | 180 | 28 |
| SQL driver execute/executemany | 936 | 176 |
| زمان Benchmark مسیر SQLite | 18.005883 ثانیه | 2.690533 ثانیه |
| رکورد یکتا / Observation | 9 / 180 | 9 / 180 |

در مقایسه جداگانه Parser و Normalize، با همان Fixture و ۱۰۰ تغییر ظاهری، Parse از 900 به 9، Normalize برابر 9 و زمان از 2.264549 به 1.277995 ثانیه رسید. این اعداد مربوط به Benchmark آفلاین‌اند و جایگزین اعداد اجرای زنده قبلی ۱۲۷/۱۰۳ نیستند؛ اجرای زنده برای تأیید حذف آن ۲۴ مورد تکرار نشد.

## فایل‌های تغییرکرده

- [result_parser.py](../../divar_collector/result_parser.py): Semantic Fingerprint نسخه‌دار از عنوان، تمام خطوط توضیحات/قیمت، تصویر و Badge؛ کلاس‌های ظاهری، style، موقعیت و data-* وارد Hash نمی‌شوند. Projection معنایی برای تشخیص تغییر خوانده می‌شود و روی miss برای ساخت Card استفاده می‌شود. کارت ناقص، فاقد عنوان یا توضیح/قیمت، Cache نمی‌شود و با کامل‌شدن دوباره پردازش می‌شود.
- [normalizer.py](../../divar_collector/normalizer.py): خطوط توضیح واقعی کارت در JSON موجود نگهداری می‌شوند؛ تغییر توضیحات غیر از خط اول نیز گم نمی‌شود. Migration اضافه نشده است.
- [repository.py](../../divar_collector/repository.py): ثبت دسته‌ای Observationهای بدون تغییر با یک Fence و تراکنش برای پنجره؛ first_seen حفظ و last_seen به‌روز می‌شود. API تک‌کارت نیز حفظ شده است.
- [worker.py](../../divar_collector/worker.py): Batch مسیر سبک، Cache قطعی تنها بعد از ذخیره موفق، حذف Cache ناقص/نامعتبر قدیمی، بازسازی شناسه‌ها از Repository پس از Commit بدون Checkpoint، ادامه امن صفحه replayشده و مصرف‌نشدن لینک بعدی پیش از پایان صفحه نیمه‌کاره.
- [تست‌های جدید](../../scripts/smoke_divar_semantic_checkpoint.py): ۱۵ مورد هدفمند موفق.
- [تست تحت‌تأثیر](../../scripts/smoke_divar_incremental.py): انتظار کارت ناقص با سیاست جدید عدم Cache هماهنگ شد و فقط همان تست اجرا شد.

منطق Renderer و اسکرول تغییر نکرد. سازگاری HTTP و Browser در تست‌های مربوط تأیید شد؛ هیچ Endpoint یا Cursor واقعی ساخته یا حدس زده نشد. URL ادامهٔ HTTP فقط مقدار مصنوعی داخل Fixture آفلاین بود.

## Checkpoint و Resume

سه شناسه اضافهٔ اجرای قبلی صرفاً در DOM کشف شده بودند، نه در Cache/Checkpoint قطعی. آزمون مستقل توقف وسط پنج کارت با سقف سه، برابری شناسه‌های Checkpoint با سه رکورد SQLite را تأیید کرد. کارت‌های باقی‌مانده pending می‌مانند و Resume آن‌ها را ذخیره می‌کند.

تست‌های Timeout و Resume، قطع بین Commit و Checkpoint، توقف روی سقف، بازپخش صفحهٔ دارای شناسه‌های شناخته‌شده، Cache ناقص/اضافی قدیمی و Resume لینک HTTP موفق شدند. درج تکراری رخ نداد و Observationها حفظ شدند. Repository و Checkpoint همچنان تراکنش‌های جداگانه با Fence دارند؛ شکاف بین آن‌ها با تطبیق پایدار در شروع مجدد پوشش داده می‌شود.

## تست‌ها و آمادگی

۱۵ تست جدید و یک تست قبلی تحت‌تأثیر، همگی موفق؛ مجموعه‌های قبلی از ابتدا اجرا نشدند. CAPTCHA پیش از Parser Block شد. همه اجراهای تست و Benchmark اتصال socket را مسدود کرده بودند. تشخیص و رفع خطای cleanup اتصال SQLite در خود ابزار Benchmark نیز ثبت شد؛ هیچ تست حیاتی شکست نخورد.

**برای تست زنده کنترل‌شده ۲۵۰ آگهی با جزئیات خاموش آماده است؛ فقط آمادگی آفلاین تأیید شده و تست زنده انجام نشده است.** Production، SSH، Deploy و Migration تغییری نکردند.

[JSON نتیجه](./report.json) — [Benchmark قبل](./before.json) — [Benchmark بعد](./after.json) — [ابزار Benchmark](./benchmark.py)
