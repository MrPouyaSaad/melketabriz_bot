# شواهد انتشار به Production — Advisor24 AI Chat

تاریخ انتشار: ۳ دی ۱۴۰۵ / ۲۰۲۶-۱۲-۲۴ — ساعت ۱۴:۲۵ به وقت تهران (`10:52:25–10:54:15 UTC`)
مجوز اپراتور: دستور صریح کاربر «دیپلوی کن» (۲۰۲۶-۱۲-۲۴ ۱۴:۱۵ به وقت تهران).

## ۱. نسخه‌ها و نقاط بازیابی (Rollback)

| مورد | مقدار |
|---|---|
| نسخهٔ جدید release | `advisor24-ai-chat-audit-20261224-r1` (مسیر `/opt/advisor24/production/releases/advisor24-ai-chat-audit-20261224-r1`) |
| نسخهٔ قبلی release | `/opt/advisor24/production/releases/advisor24-20261224-124048-3940e9c30118` |
| اسکوپ انتشار | `FEATURE_RELEASE`، ماژول `ai_chat` — **فقط واحد `advisor24-web@production.service` متوقف/شروع شد** (پنل‌های CRM، worker و reporter متوقف نشدند) |
| SHA-256 آرشیو | `8273ae98d83f5a747494bc934f0acd00b613d896172a5e62f0020eded231cbdf` |
| بکاپ خودکار دیتابیس | `/var/backups/advisor24/20261224-105351` |
| نسخهٔ قبلی کنترلر (`release.py`) | `/opt/advisor24/production/controller-versions/controller-1o44lk9p` (با `controller-rollback` قابل بازگشت است) |
| بکاپ nginx قبل از تغییر | `/root/advisor24.nginx.bak.20261224105113` |

## ۲. ترتیب اجرا (طبق طراحی، T-A2 و T-A1 جداگانه)

1. **T-A2 — nginx maintenance fallback (جداگانه):** افزودن `error_page 502 503 504 = @maintenance;` و `location @maintenance` در بلاک SSL `advisor24.ir` → `nginx -t` موفق → `systemctl reload nginx` (بدون قطعی). پس از reload سایت `/ai-chat` و `/health` پاسخ ۲۰۰ دادند.
2. **ارتقای کنترلر انتشار:** اجرای `release.py controller-upgrade` با قفل و تبادل اتمیک دایرکتوری (پاسخ JSON `status: ACTIVE`).
3. **T-A1 — انتشار feature ماژول `ai_chat` با ترتیب جدید:**
   - اول پشتیبان‌گیری (`pg_dump` + `sqlite3.backup`) با سرویس وب زنده انجام شد.
   - سپس ایجاد `.venv` و اجرای preflight در شرایط وب روشن.
   - در انتها توقف وب → `atomic_switch` → start (فقط ۱ ثانیه).

## ۳. نتایج سنجه‌های اصلی (شواهد زندهٔ production)

### M1 — فاصلهٔ توقف تا شروع سرویس وب (هدف ≤۱۰ ثانیه؛ قبل از اصلاح ≈۶۱ ثانیه)
از ژورنال systemd:
```
10:54:03 Stopping advisor24-web@production.service
10:54:04 Stopped advisor24-web@production.service
10:54:04 Started advisor24-web@production.service
```
⇒ **فاصله stop→start ≈ ۱ ثانیه (PASS).**

### M2 — آمادگی کامل اپ پس از شروع (هدف ≤۵ ثانیه)
```
10:54:04 Started advisor24-web@production.service
10:54:08 Started server process [2906770]
10:54:09 Application startup complete / Uvicorn running on http://127.0.0.1:8080
```
⇒ **حدود ۵ ثانیه از start تا `Application startup complete` (PASS).**

### M3 — پاسخ به‌روزرسانی به‌جای ۵۰۲ خام (هدف: صفر ۵۰۲ در پنجرهٔ انتشار)
- در کل پنجرهٔ انتشار (`10:52:25` تا `10:54:15 UTC`) **هیچ پاسخ ۵۰۲ ثبت نشد** و **هیچ درخواست کاربری `/ai-chat*` خطا نگرفت**.
- تنها ۳ درخواستی که به پنجرهٔ چندثانیه‌ای ری‌استارت رسیدند، `GET /health` متعلق به ابزار سلامت انتشار بودند (`10:54:04`, `10:54:06`, `10:54:09`) که به‌جای ۵۰۲، **پاسخ `503` با بدنهٔ ۲۲۵ بایتی JSON maintenance** (همان قالب جدید با `error.code=service_updating` و `request_id`) دریافت کردند — یعنی مکانیزم `@maintenance` به‌صورت واقعی در محیط تولید فعال است.

## ۴. بررسی‌های زندهٔ دیگر (غیرمخرب)

| بررسی | نتیجه | شاهد |
|---|---|---|
| هدر `Permissions-Policy` زنده | PASS | `permissions-policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), ...` روی `GET https://advisor24.ir/ai-chat` |
| هدر `X-Request-ID` (تولید و تکرار مقدار معتبر) | PASS | مقدار ورودی `verify-live-audit-1` و `verify-live-audit-2` در پاسخ بازگردانده شد |
| شکل خطای `/ai-chat*` (حفظ `detail` + کلید `error`) | PASS | ۴۰۳: `{"detail":"درخواست معتبر نیست.","error":{"code":"http_403","request_id":"verify-live-audit-1"}}` و ۴۰۱: `{"detail":"نشست منقضی شده؛ صفحه را تازه کنید.","error":{"code":"session_expired","request_id":"verify-live-audit-2"}}` |
| فایل‌های استاتیک جدید زنده | PASS | `ai-chat.html` با `class="a24-audit-v1"`، `ai-chat.css` با ۸۳ رخداد `a24-audit-v1`، `ai-chat.js` با `AIChatApiError`/`outage-banner` (همه با `?v=461c9f7e0a8dd558`) |
| سلامت سرویس | PASS | `systemctl is-active advisor24-web@production` = `active` و هیچ خطا/Traceback در ژورنال بعد از شروع دیده نشده است |
| خطاهای `share cache save failed` (N05/M13) | PASS (از زمان انتشار) | `0` رخداد از `10:50 UTC` تا زمان تهیهٔ گزارش (پیش از آن هم ریشهٔ نوشتن در release فقط خواندنی برطرف شد) |
| هم‌ترازی فایل‌های غیرهدف در انتشار | PASS | هش `sha256` همهٔ فایل‌های `required_files` ماژول `ai_chat` (و `apps/web/main.py`) پیش از ساخت بسته با نسخهٔ production مقایسه شد و هیچ فایل بی‌تغییری دچار اختلاف نبود |

## ۵. نکات باقی‌مانده

1. **بسته شدن پنجرهٔ قطعی هنوز صفر مطلق نیست:** حدود ۱ ثانیه ری‌استارت وب وجود دارد، اما بسیار کوتاه است و با `503` + JSON + retry خودکار در فرانت جذب می‌شود.
2. **فرایندهای دیگر (`bot`، reporter و پنل‌های CRM) عمداً ری‌استارت نشدند** تا هیچ اختلالی در آن‌ها رخ ندهد؛ کد جدید `bot/share_api.py` در release قرار گرفته و در اولین ری‌استارت طبیعی آن‌ها فعال خواهد شد (وب هم که مشتری اصلی آن بود، کد جدید را اجرا می‌کند).
3. **معیار ۲۴ ساعت `M13`** نیازمند گذشت زمان برای مشاهدهٔ کامل است.
4. **تغییر `public_id`، نشان «بدون آسانسور» و محتوای `/privacy`** همچنان طبق تصمیمات قبلی خارج از این انتشار هستند.

## ۶. دستور بازیابی در صورت نیاز (تهیه‌شده، اجرا نشده)

- بازگشت کد به نسخهٔ قبل: اجرای `release.py rollback` طبق فرایند مصوب یا `atomic_switch` به `advisor24-20261224-124048-3940e9c30118` به‌همراه بازگشت systemd از `/var/backups/advisor24/20261224-105351`.
- بازگشت کنترلر انتشار:
  `python3 /opt/advisor24/production/tools/release.py controller-rollback --config /etc/advisor24/release.conf --backup /opt/advisor24/production/controller-versions/controller-1o44lk9p`
- بازگشت nginx:
  `cp /root/advisor24.nginx.bak.20261224105113 /etc/nginx/sites-enabled/advisor24 && nginx -t && systemctl reload nginx`
