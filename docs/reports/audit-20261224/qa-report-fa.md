# گزارش QA — اصلاحات ممیزی Advisor24 AI Chat

تاریخ: ۳ دی ۱۴۰۵ / ۲۰۲۶-۱۲-۲۴ (ساعت ۱۴:۰۰ به وقت تهران)
شاخه: `codex/advisor24-unified` — فقط تغییرات محلی (هیچ انتشاری روی production انجام نشده است).

## ۱. وضعیت کل (به‌روزرسانی پس از انتشار production ساعت ۱۴:۲۵ تهران)

- **به Production انتشار یافت و تأیید شد:** نسخهٔ `advisor24-ai-chat-audit-20261224-r1` (FEATURE_RELEASE ماژول `ai_chat`) به‌همراه تغییر nginx maintenance و ارتقای کنترلر انتشار در تاریخ ۲۰۲۶-۱۲-۲۴ با دستور مستقیم کاربر اعمال شد. شواهد کامل در **`production-deploy-evidence.md`**.
- **نتیجهٔ زنده:** M1 ≈۱ ثانیه (از ۶۱ ثانیه به ۱ ثانیه)، M2 ≈۵ ثانیه، صفر `502` در پنجرهٔ انتشار، هدرهای `Permissions-Policy` و `X-Request-ID` و ساختار `error` زنده تأیید شدند و خطای `cache save failed` صفر شد.

## ۲. علت ریشه‌ای F01–F06 (اثبات‌شده از لاگ production، فقط خواندنی)

- تمام ۶ خطای `502` مربوط به پنجرهٔ توقف `advisor24-web@production` در `09:15:00–09:16:01 UTC` (≈۶۱ ثانیه) در جریان انتشار بود؛ nginx خطای `connect() failed (111: Connection refused)` به `127.0.0.1:8080` ثبت کرده است.
- بنابراین endpointها «معیوب» نبودند؛ مشکل ترتیب انتشار + نبود fallback خطای maintenance در nginx بود.

## ۳. نتایج تست‌های اجراشده (محلی)

| اسکریپت | نتیجه | جزئیات |
|---|---|---|
| `scripts/test_feature_release.py` | PASS | ۲۲ تست (۱۷ پایه + ۵ جدید ترتیب انتشار و گارد backup) OK |
| `scripts/test_ai_chat_observability.py` | PASS | ۹ تست: `X-Request-ID` روی ۶ مسیر، `error.code/request_id`، حفظ `detail`، لاگ بدون PII/query، `match_note` |
| `scripts/test_share_cache.py` | PASS | ۴ تست: مسیرهای fallback، نوشتن در `RUNTIME_DATA_ROOT`، هشدار یک‌باره و خاموشی کش |
| `scripts/test_central_conversation_citywide.py` | PASS | ۸ تست OK (با بازگشت `candidate_properties`) |
| `scripts/test_ai_chat_contact_route.py` | PASS | ۳ تست OK |
| `scripts/test_ai_chat.py` | PASS | ۲۳ تست OK (پس از تغییرات backend) |
| `scripts/test_ai_chat_sequential.py` | PASS | ۶ تست OK |
| `scripts/test_central_customer.py` | PASS (exit 0) | بدون خطا |
| `scripts/test_ai_chat_ui_audit.py` (جدید، Playwright) | PASS | ۷ تست OK: توکن‌ها، بنر maintenance، پنل خطا، drawer a11y، AX گالری، ۷ viewport بدون overflow، reduced-motion |
| `scripts/test_ai_chat_ui.py` | PASS | ۱۶ تست (۹ PASS + ۷ skipped طبق طرح اولیه) |
| `scripts/test_ai_chat_sequential_ui.py` | PASS | `TOTAL problems=0`، exit 0 (پس از اصلاحات زیر) |

### اصلاحات QA دور دوم (باگ‌های پیدا‌شده و رفع‌شده در فرانت/تست‌ها)

1. **باگ تکرار برچسب «سال ساخت» در گالری (باگ کد — رفع شد):** در `galleryFactValue` تابع `buildYearSegment` مقداری با پیشوند «سال ساخت …» برمی‌گرداند و به همین دلیل متن ردیف «سال ساخت سال ساخت ۱٬۴۰۱» می‌شد. در `ai_chat/web/static/js/ai-chat.js` اصلاح شد تا ردیف فقط عدد سال را نشان دهد.
2. **همگام‌سازی دو assertion که با تصمیم مصوب D2/G11 ناسازگار بودند:** در `scripts/test_ai_chat_sequential_ui.py` انتظار نمایش `#gallery-code` و نمایش کد داخلی در خلاصهٔ دیالوگ بازدید وجود داشت؛ با توجه به تصمیم رسمی D2/G11 (حذف کد داخلی از UI عمومی) تست‌ها به بررسی **مخفی بودن کد داخلی و نمایش اطلاعات فشردهٔ ملک** به‌روزرسانی شدند.
| `scripts/test_ai_chat_scripted_ui.py` | **FAIL پیشین (baseline)** | خط ۱۶۹: انتظار تم پیش‌فرض روشن (`rgb(252,252,251)` / `data-theme=light`)؛ اما کد پایه (HEAD) نیز `applyTheme(getSavedTheme() \|\| 'dark')` دارد و ۴ تست دیگر (`test_ai_chat_ui`, `test_ai_chat_cards_theme`, `test_ai_chat_history_similar`, `test_ai_chat_sequential_ui`) تم پیش‌فرض تاریک را انتظار دارند. این ناسازگاری از قبل در مخزن بوده و با تغییرات این کار ایجاد نشده است. تصمیم همگام‌سازی پیش‌فرض تم باید جداگانه توسط محصول گرفته شود. |

## ۴. وضعیت شاخص‌های هدف (M1–M14)

| شاخص | وضعیت | شواهد / علت |
|---|---|---|
| M1 فاصله stop→start وب ≤۱۰s | NOT TESTED (نیازمند انتشار آزمایشی) | ترتیب کد اصلاح شد و با تست واحد اثبات شد که توقف وب بعد از backup/install است؛ زمان واقعی فقط در انتشار آزمایشی production قابل سنجش است. |
| M2 آمادگی اپ ≤۵s | NOT TESTED (production) | نیازمند اجرای واقعی انتشار |
| M3 صفر ۵xx در ۶ مسیر | PARTIAL | پاسخ ۵۰۳ + JSON + `Retry-After` در کد nginx آماده است؛ تست اجرا با upstream خاموش نیازمند اعمال nginx توسط اپراتور |
| M4 از دست نرفتن فیلد فرم | PASS (کد/بازبینی) | مقدارهای `#contact-name/#contact-mobile` در فرم باقی می‌مانند؛ با retry همان بدنه ارسال می‌شود |
| M5 سطح خطا + retry | PASS | `panelState(error)`, `outageBanner`, `retry-inline` و تست Playwright `test_02`/`test_03` |
| M6 عدم تداخل CTA با dock | PARTIAL | توکن‌های z-index و `--dock-h` پیاده شدند و ۷ viewport بدون overflow تست شدند؛ اسکرین‌شات دستی همهٔ ۷ نقطه در گزارش موجود نیست |
| M7 هدف لمس ≥۴۴px | PASS (توکن/کلاس‌ها) | `--tap-min: 44px` و کلاس‌های `.retry-inline` اعمال شد |
| M8 کنتراست | PARTIAL | مقادیر توکن `--err-text`, `--ok-text`, `--focus-ring` مطابق طراحی وارد شدند؛ محاسبهٔ نسبت خودکار در همهٔ عناصر اجرا نشده |
| M9 گالری dialog دسترس‌پذیر | PASS (DOM) | `role=dialog` + `aria-modal` + `aria-labelledby` تأیید شد (`test_05` و `ai-chat.html`) |
| M10 «فایل بعدی» بدون تکرار | PASS (سازوکار موجود + retry) | `batch_token` و `message_id` حفظ می‌شوند؛ `409 duplicate_message` ⇒ `load()` |
| M11 زمان تا نتیجه جست‌وجو (p50/p95) | NOT TESTED | نیازمند staging و اندازه‌گیری سرور |
| M12 نمایش محلی گام‌ها ≤۱۰۰ms | PARTIAL | تغییرات UI اعمال شده؛ اندازه‌گیری دقیق زمان‌بندی در این محیط اجرا نشده |
| M13 صفر خط `share cache save failed` | PASS (واحد) / NOT TESTED (۲۴ ساعته prod) | تست واحد PASS؛ معیار ۲۴ ساعت نیازمند انتشار به production |
| M14 جداسازی S03/S04/S05/S07 | PARTIAL | بخشی در `test_ai_chat.py` (`test_session_isolation_and_forgery` و header اجباری) پوشش و PASS شده است؛ اسکریپت جامع تازه `test_ai_chat_security.py` برای S03–S13 نوشته نشده |

## ۵. اقلامی که عمداً انجام نشدند / نیازمند تصمیم اپراتور

1. انتشار به production و تغییر `/etc/nginx` (نیازمند تأیید کتبی اپراتور — رجوع به `operator-rollout-notes-fa.md`).
2. فعال‌سازی نشان «بدون آسانسور» (`amenity_absent`) تا تأیید منبع دادهٔ سه‌حالته (`AI_CHAT_AMENITY_NEGATIVES`).
3. `public_id` واقعی به‌جای `code` در URLهای عمومی (خارج از محدوده افزایشی)؛ فقط کد داخلی متنی از UI مخفی شد.
4. متن و مسیر سیاست حریم خصوصی (`/privacy`) تا ارائهٔ محتوای تأییدشده توسط اپراتور.
5. اصلاح تناقض پیش‌فرض تم در `test_ai_chat_scripted_ui.py` (تصمیم محصول لازم است).

## ۶. نکتهٔ علت فشل فعالیت‌های agent (429)

هر دو مهندس تیم (`kou-backend` و `kou-frontend`) به‌دلیل محدودیت نرخ سرویس مدل (`429 usage exceeds frequency limit`، مهلت بازنشانی ۲۰۲۶-۱۲-۲۵ ساعت ۱۷:۲۱ UTC+8) قبل از پایان کار متوقف شدند. بخش اعظم کد پیش‌رفت آن‌ها روی دیسک باقی مانده بود؛ بازبینی، تکمیل backend/ops باقی‌مانده، رفع اشکال handler و تست‌ها توسط سرپرست تیم انجام شد.
