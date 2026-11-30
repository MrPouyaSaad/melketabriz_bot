# Controlled Live Divar — سقف ۲۵۰ آگهی

نتیجه: **ناقص؛ موفقیت کامل اعلام نمی‌شود**؛ تعداد واقعی رکورد SQLite: **242**.
Job: `68305423df44448586b9e310e8cac294`؛ وضعیت `failed / NETWORK_ERROR`.

| معیار | مقدار واقعی |
|---|---:|
| Browser / Worker / Job / Navigation اولیه | ۱ / ۱ / 1 / 1 |
| Request event / HTTP Response | 353 / 348 |
| وضعیت پاسخ‌ها | {'200': 348} |
| درخواست بدون Header پاسخ تا پایان | 5 |
| پاسخ واقعی ادامه نتایج | 9 |
| پنجره DOM موفق / تلاش Renderer | 53 / 54 |
| اسکرول، شامل گام‌های داخلی Renderer | 54 |
| کارت HTML اولیه / شناسه تعبیه‌شده و ذخیره‌شده | 0 / 26 |
| کارت مشاهده‌شده / شناسه یکتای کشف‌شده | 811 / 242 |
| مشاهده تکراری | 569 |
| Parse کامل / Parse مجدد کامل | 242 / 0 |
| فراخوانی Parser / Normalize | 53 / 242 |
| Insert / Update شامل last_seen | 242 / 569 |
| Repository کامل / Batch Observation | 242 / 52 |
| رکورد یکتا / Observation | 242 / 811 |
| شناسه کشف‌شدهٔ خارج از سقف ذخیره | 0 |
| کل زمان / سرعت | 137.359 ثانیه / 1.762 آگهی در ثانیه |
| خطای Worker / رخداد شکست شبکه | 1 / 0 |

## منابع واقعی پردازش

CPU برحسب سهم ظرفیت 8 پردازنده منطقی، RAM برحسب MiB. RAM میانگین، وزن‌دهی زمانی دارد.

| گروه | CPU میانگین | CPU اوج یک‌ثانیه‌ای | RAM میانگین Working Set | RAM اوج Working Set | Private Bytes اوج |
|---|---:|---:|---:|---:|---:|
| main | 6.43٪ | 11.29٪ | 135.48 | 202.69 | 190.84 |
| browser | 6.83٪ | 74.57٪ | 602.30 | 726.98 | 571.60 |
| driver | 1.16٪ | 9.60٪ | 118.83 | 145.09 | 155.99 |
| combined | 14.43٪ | 78.96٪ | 856.61 | 976.40 | 810.62 |

main پردازش Python Collector، browser پردازش‌های Chromium و driver شامل Playwright و سایر فرزندان همان پردازش است. Working Set مجموع ممکن است حافظهٔ مشترک را چند بار بشمارد؛ Private Bytes حافظهٔ خصوصی commitشده است. نمونه‌برداری یک‌ثانیه‌ای می‌تواند فرایند کوتاه‌تر را نبیند. این اندازه‌گیری، منابع کل سیستم نیست.

## اعتبارسنجی و توقف

- SQLite quick_check: `ok`؛ شناسه معتبر: `True`؛ URL معتبر: `True`؛ تطبیق عنوان و URL همه رکوردها با DOM: `True`.
- رکورد اصلی تکراری: `False`؛ Observationهای ثبت‌شده: 811؛ صحت first_seen/last_seen: `{'reobservations': 569, 'first_seen_preserved': True, 'last_seen_advanced': True, 'new_records': 0}`.
- Checkpoint دارای 242 رکورد و 53 پنجره است؛ شناسه‌ها با SQLite برابرند: `True`. Cache قطعی با دادهٔ Repository منطبق است: `True`؛ pending_page=`False`.
- Resume زنده اجرا نشد؛ فقط وضعیت بازیابی و Checkpoint بررسی شد تا شرط یک Job حفظ شود. وضعیت incomplete در توقف روی سقف، به معنی پایان تمام نتایج منبع نیست.
- خطاهای Worker: `[{'stage': 'fetch', 'code': 'browser_timeout', 'http_status': 200}]`؛ شکست‌های شبکه: `[]`؛ خطای ابزار ثبت پاسخ: `[]`؛ توقف منابع: `None`.
- فراخوانی نهایی Renderer شماره 54 پس از 12.396 ثانیه انتظار DOM، با `browser_timeout` پایان یافت. این انتظار DOM بود، نه Navigation دوم یا Timeout انتقال HTTP مشاهده‌شده. علت سمت منبع از داده‌های موجود مشخص نیست؛ پایان قطعی نتایج یا محدودیت دسترسی ادعا نمی‌شود. پاسخ‌های ثبت‌شده همگی HTTP 200 بودند؛ Retry انجام نشد.
- Worker نهایی `stopped`؛ outstanding=`0`؛ slot آزاد=`True`؛ فلگ‌های پردازش محلی `{'enabled': 0, 'live_fetch': 0, 'browser': 0}`. جزئیات دریافت‌شده: 0.

هیچ تست آفلاین قبلی تکرار نشد؛ کد اصلی تغییر نکرد. SQLite جدید مستقل بود؛ SSH، Deploy، Migration و تغییر Production انجام نشد. Header، Cookie، Token، Payload یا بدنهٔ خام پاسخ‌ها ذخیره نشد؛ مقادیر Query پالایش شدند. هیچ Endpoint یا Cursor ساخته یا بازپخش نشد.

[JSON کامل با شواهد Network، کارت‌ها و منابع](./report.json) — [SQLite مستقل](./collector-test.sqlite3) — [لاگ اجرا](./live-run.log)
