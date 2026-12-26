# یادداشت انتشار و تأیید اپراتور — Advisor24 AI Chat

تاریخ: ۳ دی ۱۴۰۵ / ۲۰۲۶-۱۲-۲۴
شاخهٔ کاری: `codex/advisor24-unified`
سند مرجع: `incremental-design-fa.md` §۷، `production-evidence.md`

## ۱. نتیجهٔ بررسی علت ریشه‌ای (پیش از هر تغییر)

همهٔ خطاهای `502` ممیزی (F01–F06) ناشی از **پنجرهٔ توقف انتشار** نبوده‌اند، بلکه ناشی از ترتیب پیشین `deploy/release.py` بودند که سرویس وب را پیش از `pg_dump` و نصب یونیت‌ها متوقف می‌کرد:

- `advisor24-web@production.service` در `09:15:00 UTC` متوقف و در `09:16:01 UTC` آماده شد (≈۶۱ ثانیه).
- nginx در این بازه `connect() failed (111: Connection refused)` به `127.0.0.1:8080` ثبت کرد.
- nginx دقیقاً در خط `error_page 502 503 504 = @maintenance` نداشت، بنابراین HTML خام `502` به فرانت می‌رسید.

## ۲. تغییرات آماده در مخزن (نیازمند تأیید پیش از انتشار)

| ردیف | فایل | تغییر | نیازمند تأیید اپراتور |
|---|---|---|---|
| T-A1 | `deploy/release.py` | در `FEATURE_RELEASE`: پشتیبان‌گیری با وب زنده؛ توقف یونیت‌های غیرحیاتی، سپس نصب، سپس توقف تنها `[WEB_UNIT, REPORTER_UNIT]` پیش از `atomic_switch`؛ شروع وب نخست؛ گارد `services_touched` | **بله** — انتشار آزمایشی + `release.log` |
| T-A2 | `deploy/nginx/advisor24.conf.example` | `error_page 502 503 504 = @maintenance` + `Retry-After: 5` + `X-Request-ID` + JSON `service_updating`؛ `log_format` همبستگی با `$uri` (بدون query) | **بله** — اعمال در `/etc/nginx` و `nginx -t && systemctl reload nginx`، **جدا از T-A1** |
| T-A3 | `core/web_observability.py` (جدید)، `apps/web/main.py`، `ai_chat/web/ai_chat_app.py`، `ai_chat/web/ai_chat_routes.py` | `request.state.request_id`، لاگ ساختاری `http.ai_chat` بدون PII/query، پاسخ خطا `detail` + `error{code,request_id}`، `X-Error-Code` روی ۸ خطا | خیر (کد آماده؛ اعمال با انتشار معمول) |
| T-A4 | `bot/share_api.py` | `_cache_path()` با زنجیرهٔ `BOT_SHARE_CACHE_FILE → BOT_DATA_DIR → RUNTIME_DATA_ROOT → RECEIPT_STORAGE_ROOT → runtime_data/` + هشدار یک‌باره و خاموشی کش در حافظه | اختیاری: تنظیم صریح `BOT_SHARE_CACHE_FILE` |

## ۳. فهرست تأیید کتبی اپراتور (پیش از production)

1. **اعمال nginx (T-A2):** تأیید `error_page`/`location @maintenance` و `log_format` در `/etc/nginx/advisor24.conf`، اجرای `nginx -t` و `systemctl reload nginx`. انتشار این مورد **باید جدا از T-A1** باشد (ریسک R-3).
2. **ترتیب جدید انتشار (T-A1):** تأیید تغییر `_deploy_locked` و اجرای یک پنجرهٔ انتشار آزمایشی FEATURE_RELEASE با ثبت `release.log` و ژورنال systemd برای سنجش M1/M2/M3.
3. **`BOT_SHARE_CACHE_FILE`:** تصمیم به تنظیم صریح در `production.env` (پیشنهاد: `/opt/advisor24/runtime_data/share_cache.json`) یا تکیه بر fallback جدید کد.
4. **متن سیاست حریم خصوصی / مسیر حذف داده (P05، بلاکر B-2):** فراهم‌کردن محتوای واقعی `/privacy` پیش از نمایش لینک حریم خصوصی در رابط کاربری.
5. **فلگ `AI_CHAT_AMENITY_NEGATIVES`:** تنها پس از نمونه‌گیری واقعی `options[]` و اطمینان از سه‌حالته‌بودن منبع.

## ۴. پنجرهٔ آزمایشی پیشنهادی (پس از تأیید)

```bash
# 1) اختصاصی nginx (جداگانه)
nginx -t && systemctl reload nginx
curl -s -o- -w '\nHTTP %{http_code}\n' https://advisor24.ir/ai-chat/campaigns \
  # با upstream خاموش ⇒ 503 + JSON + Retry-After + X-Request-ID

# 2) انتشار feature با ترتیب جدید
# (اجرای deploy/release.py طبق روند مصوب اپراتور)
grep -nE 'stop-|install-|start-|DEPLOY OK' /var/log/advisor24/release.log | tail -30

# 3) سنجش M1/M2/M3
journalctl -u advisor24-web@production --since '10 min ago' | grep -E 'Stopping|Started|Application startup complete'
journalctl -u advisor24-web@production --since '24 hours ago' | grep -c '\[SHARE\] cache save failed'
```

## ۵. بازگشت (Rollback)

(`deploy/release.py` گارد `services_touched`/`units_changed` را حفظ می‌کند؛ در شکست پیش از switch، وب هرگز متوقف نشده و نسخهٔ قبلی زنده می‌ماند؛ پس از switch، `restore_units` + `atomic_switch(previous)` + `restore_runtime` اجرا می‌شود.) اپراتور باید پیش از انتشار، آخرین بکاپ `pg_dump` و اسنپ‌شات یونیت‌ها را در مسیر بکاپ تأیید کند.

## ۶. خارج از محدودهٔ این افزایش (صریح)

`public_id` واقعی آگهی (G11 کامل)، نشان «بدون آسانسور» از منبع تأییدشده، حذف `unsafe-inline` از CSP (S02)، Lighthouse/CWV، تست دستگاه واقعی iOS/Android، بهینه‌سازی عمیق p50/p95، سیاست واترمارک (C06)، و نمایش «N از N» در جست‌وجو.
