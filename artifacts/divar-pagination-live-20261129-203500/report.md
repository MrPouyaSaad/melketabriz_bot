# تست محدود Pagination دیوار در ویندوز

Job: `f9c14170650b41faa483328b5b7a7fff` — وضعیت: `incomplete / SAFETY_LIMIT_REACHED`

این جدول پنجره‌های متوالی DOM را نشان می‌دهد؛ برای اسکرول مجازی، شمارهٔ صفحه به معنی Navigation یا صفحهٔ تازهٔ سرور نیست.

| معیار | صفحه/پنجره ۱ | صفحه/پنجره ۲ | صفحه/پنجره ۳ |
|---|---:|---:|---:|
| کارت DOM | 9 | 14 | 15 |
| کارت Parse شده | 9 | 14 | 15 |
| شناسه یکتا در پنجره | 9 | 14 | 15 |
| شناسه جدید مشاهده‌شده | 9 | 5 | 4 |
| شناسه تکراری نسبت به SQLite | 0 | 9 | 11 |
| رکورد جدید ذخیره‌شده | 9 | 5 | 1 |
| رکورد موجود به‌روزشده | 0 | 9 | 11 |
| مجموع رکوردهای SQLite | 9 | 14 | 15 |
| زمان دریافت (ثانیه) | 34.582 | 1.628 | 1.809 |
| زمان دریافت تا Checkpoint (ثانیه) | 35.287 | 2.167 | 2.588 |

رکورد نهایی: **15**؛ شناسه یکتای ذخیره‌شده: **15**؛ Observation: **35**.
شناسه‌های متمایز مشاهده‌شده در مجموع: 18. موارد ذخیره‌نشده به‌دلیل سقف در JSON مشخص‌اند و در seen_post_ids ثبت نشده‌اند.
تعداد Job: 1؛ Browser: 1؛ Navigation: 1؛ تلاش ادامه: 2.
مدت کل: 41.464 ثانیه.

## شواهد روش ادامه

روش مشاهده‌شده: bounded virtualized scrolling.
تعداد Responseهای XHR/fetch دارای شناسه‌های آگهی استخراج‌شده: 0.
شناسه‌های پنجره‌های بعدی که در HTML اولیه نیز وجود دارند: 9 از 9.
اگر آگهی‌های بعدی در bootstrap اولیه حاضر بوده‌اند و پاسخ تازه‌ای از نتایج مشاهده نشده، دریافت صفحهٔ دوم سرور در این تست اثبات نشده است.

## Checkpoint و محتوای هر پنجره

### پنجره 1

URL: https://divar.ir/s/tabriz/buy-apartment
HTTP سند: 200؛ خطا: ندارد.
HTML SHA-256: `b521afba12f0e6a87b29676f6db8e5f5b1627d6bbe090efb62b59ce27bff2ce2`
data-indexهای قابل مشاهده: `['0', '1', '2', '3', '4', '5', '6', '7', '8']`
Checkpoint: `{"browser": {"history": [{"fingerprint": "d5e1537ff9155e3d21a9f5e33db28e2e3d11847072461a0faa6eff1e9666621c", "url": "https://divar.ir/s/tabriz/buy-apartment"}], "pending_page": false}, "cards_seen": 9, "details_ok": 0, "new_posts": 9, "next_url": "https://divar.ir/s/tabriz/buy-apartment", "pages_seen": 1, "pagination": {"last_post_id": "waMw1aBG", "no_change_cycles": 0, "page_sequence": 1, "seen_cursors": [], "seen_page_hashes": ["4e5f74d54d5efa630ab9d56072b1708646b49cbc83d6842bc08f6b367f155e9f"], "seen_post_ids": ["ga_Xy2SS", "gaoqCUOE", "gawrHg2W", "waBIY1wR", "waLc89uo", "waM0VKHx", "waMw1aBG", "waMw1ySw", "waMwV--J"]}, "pending_page": false}`

### پنجره 2

URL: https://divar.ir/s/tabriz/buy-apartment
HTTP سند: 200؛ خطا: ندارد.
HTML SHA-256: `5b1ea0905aa6d606f9835e8e29b7acf454728e387f83d19b41a3dcf51469b680`
data-indexهای قابل مشاهده: `['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13']`
Checkpoint: `{"browser": {"history": [{"fingerprint": "d5e1537ff9155e3d21a9f5e33db28e2e3d11847072461a0faa6eff1e9666621c", "url": "https://divar.ir/s/tabriz/buy-apartment"}, {"fingerprint": "cc132d903b95b38f6356c1744667fee504a4daf9f8a966275c09645c0d6b1b67", "url": "https://divar.ir/s/tabriz/buy-apartment"}], "pending_page": false}, "cards_seen": 23, "details_ok": 0, "new_posts": 14, "next_url": "https://divar.ir/s/tabriz/buy-apartment", "pages_seen": 2, "pagination": {"last_post_id": "waMo1OLd", "no_change_cycles": 0, "page_sequence": 2, "seen_cursors": [], "seen_page_hashes": ["4e5f74d54d5efa630ab9d56072b1708646b49cbc83d6842bc08f6b367f155e9f", "da3fedfebda50d31ed709f7d43b48e4f9ddcbe27a20aaccb9ee840a814973ec4"], "seen_post_ids": ["ga_Xy2SS", "gadzJlxj", "gaoqCUOE", "gawrHg2W", "waBIY1wR", "waLc89uo", "waM0VKHx", "waMkFkIs", "waMo1OLd", "waMo1j8h", "waMoVjhz", "waMw1aBG", "waMw1ySw", "waMwV--J"]}, "pending_page": false}`

### پنجره 3

URL: https://divar.ir/s/tabriz/buy-apartment
HTTP سند: 200؛ خطا: ندارد.
HTML SHA-256: `4705c1d1309ba6dc7822fd9220f0456e30c814a6869128fd6e7bf170e66a8b04`
data-indexهای قابل مشاهده: `['3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13', '14', '15', '16', '17']`
Checkpoint: `{"browser": {"history": [{"fingerprint": "d5e1537ff9155e3d21a9f5e33db28e2e3d11847072461a0faa6eff1e9666621c", "url": "https://divar.ir/s/tabriz/buy-apartment"}, {"fingerprint": "cc132d903b95b38f6356c1744667fee504a4daf9f8a966275c09645c0d6b1b67", "url": "https://divar.ir/s/tabriz/buy-apartment"}, {"fingerprint": "f96d6b03f5117d652fd129fe8589e540a4032f32c6e12bb3f8bf31069ed1b092", "url": "https://divar.ir/s/tabriz/buy-apartment"}], "pending_page": true}, "cards_seen": 38, "details_ok": 0, "new_posts": 15, "next_url": "https://divar.ir/s/tabriz/buy-apartment", "pages_seen": 3, "pagination": {"last_post_id": "waMklguH", "no_change_cycles": 0, "page_sequence": 3, "seen_cursors": [], "seen_page_hashes": ["4e5f74d54d5efa630ab9d56072b1708646b49cbc83d6842bc08f6b367f155e9f", "923ff27b21ae0b592e9b22065cc800ca90073975581a95d06df692976a8e22af", "da3fedfebda50d31ed709f7d43b48e4f9ddcbe27a20aaccb9ee840a814973ec4"], "seen_post_ids": ["ga_Xy2SS", "gadzJlxj", "gaoqCUOE", "gawrHg2W", "waBIY1wR", "waLc89uo", "waM0VKHx", "waMkFkIs", "waMklxxV", "waMo1OLd", "waMo1j8h", "waMoVjhz", "waMw1aBG", "waMw1ySw", "waMwV--J"]}, "pending_page": true}`

## صحت ذخیره و پاک‌سازی

Deduplication: `{"reobservations": 20, "first_seen_preserved": true, "last_seen_advanced": true, "new_records": 0}`
Worker: `stopped`؛ outstanding_tasks: `0`؛ slot_free: `True`.
فلگ‌های نهایی پردازش محلی: `{'enabled': 0, 'live_fetch': 0, 'browser': 0}`. Production تغییر نکرد.
CPU و RAM: `{"before": {"time": 1795972653.901632, "available_ram_mb": 6384.55, "total_ram_mb": 20257.68, "cpu_percent": 64.83}, "after": {"time": 1795972694.281601, "available_ram_mb": 6673.16, "total_ram_mb": 20257.68, "cpu_percent": 30.66}, "min_available_ram_mb": 6221.33, "peak_cpu_percent": 64.83, "cpu_sampling_note": "First monitored one-second interval; final CPU value is the average over the full monitored run.", "last_one_second_cpu_percent": 58.46}`

۱۳۵ تست آفلاین پاس شد: ۱۲۲ تست قبلی و ۱۳ تست Pagination/Resume جدید. [نتایج تست‌ها](./offline-tests.json)

## اصلاحات ضروری

- [Browser Renderer](../../divar_collector/browser_renderer.py): حفظ یک Browser در کل Job، ادامه از کنترل DOM مشاهده‌شده، اسکرول محدود، بررسی هم‌پوشانی کارت‌ها و بازسازی امن تاریخچهٔ DOM هنگام Resume.
- [Worker](../../divar_collector/worker.py): اتصال ادامه به مسیر اصلی، ثبت Observation برای آگهی‌های تکراری، ثبت seen فقط پس از ذخیره، Checkpoint صفحهٔ نیمه‌کاره و تطبیق شمارنده پس از قطع‌شدن بین commit و checkpoint.
- [Repository](../../divar_collector/repository.py): اعمال سقف مستقلِ تعداد شناسه‌های Job در همان تراکنش دارای lease؛ مشاهدهٔ تکراری در سقف مجاز است.
- [تست‌های Pagination](../../scripts/smoke_divar_browser_pagination.py): ۱۳ تست مرتبط و کاملاً آفلاین. Parser بازنویسی نشده است.

[گزارش JSON](./report.json) — [SQLite مستقل](./collector-test.sqlite3)

این آزمون ادعای استخراج تمام آگهی‌های دیوار ندارد.
