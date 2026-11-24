# آمادگی انتشار اصلاح چرخهٔ احراز هویت Mini App بله

## نتیجهٔ گیت نهایی — ۲۰۲۶-۱۱-۲۴

این بخش مرجع نهایی است؛ نام و checksum بستهٔ قدیمی‌تر در ادامهٔ سند تاریخی و منسوخ است. بستهٔ نهایی محلی `../advisor24-miniapp-auth-gate-final-20261124.zip` با نسخهٔ `advisor24-miniapp-auth-gate-final-20261124` ساخته شد؛ SHA-256: `4CD07C72A768B3DE537A7DE21175AE46260548CBC710D15C8DDC6B332DD18278`. گزارش readiness عمداً در ZIP اجرایی قرار نمی‌گیرد تا checksum فایل self-referential نشود. بسته ۳۸۵ ورودی دارد؛ همهٔ فایل‌های ضروری backend، frontend، requirements، diagnostic و regression test حاضرند؛ `.env`، پایگاه‌داده، runtime data، log و cache در آن نیستند. `.env.example` فقط template نمونه است.

گیت deployment: **NO-GO تا تکمیل diagnostic read-only روی host و تصویب اپراتور؛ سپس فقط GO برای rollout کنترل‌شده**. خطای موقت DB/decrypt با backoff محدود تا سقف ۵ دقیقه retry می‌شود؛ mismatch صریح credential یا پایان پنجرهٔ عدم‌دسترسی باعث خروج graceful همان poller می‌شود تا supervisor طبق backoff موجود با registry فعلی بازیابی کند. تست‌های این سند با fixture و clientهای mock اجرا شده‌اند؛ هیچ poller واقعی، انتشار واقعی، درخواست شبکه‌ای getMe یا WebView واقعی اجرا نشده است. smoke تست profile مالک در fixture، policy-check را فقط برای تابع env-builder mock می‌کند و فرایند child اجرا نمی‌کند.

نتایج تکمیلی این گیت: ۳۳ آزمون supervision و diagnostic، ۱۹ آزمون پنل/مدیریت، ۱۴ آزمون لینک پنل، ۸ آزمون reporter link، Mini App auth/multitenant/central/publishing routes/UI، Link pagination، Property-message regression و Publishing smoke با clientهای fake همگی PASS شدند. چهار آزمون Management V5 نیز PASS شدند؛ فقط پاک‌سازی فایل SQLite موقت در خروج Python روی Windows هشدار `WinError 32` داد، نه شکست assertion. dry-run در process انتشار تست خاموش بود تا مسیر ledger قابل آزمون باشد، اما تمام کلاینت‌ها fake بودند و هیچ ارسال واقعی ممکن نبود.

ناظر credential، خطاهای موقتی خواندن registry را از mismatch قطعی جدا می‌کند؛ آزمون، retry موقت و توقف به‌موقع روی mismatch را پوشش می‌دهد. قفل عمر poller token-fingerprint محور باقی است؛ child قبلی هنگام mismatch از مسیر graceful خارج و قفلش آزاد می‌شود، سپس supervisor همان bot را با token فعلی و backoff موجود بازمی‌گرداند. سایر botها تحت تأثیر نیستند.

اجرای diagnostic پیش از rollout فقط با دسترسی read-only مجاز:

```bash
sudo -u advisor24 /opt/advisor24/production/current/.venv/bin/python /opt/advisor24/production/current/scripts/diagnose_miniapp_bot_identity.py --env-file /etc/advisor24/production.env --source-bot-id '<SOURCE_BOT_ID>'
```

فرمان پیش‌فرض شبکه ندارد؛ خروجی JSON را به‌صورت sanitized نگه دارید. `--approved-getme` را فقط پس از approval جداگانه اجرا کنید؛ این گزینه دو درخواست خروجی به Bale می‌زند. هیچ‌وقت token، `initData` خام، شناسهٔ کاربر یا URL challenge را در ticket/log قرار ندهید. پیش از هر انتشار، SHA-256 بالا و وجود assetهای HTML/JS هم‌نسخه را کنترل کنید؛ موفقیت نهایی فقط پس از ورود واقعی از دکمهٔ همان bot در Bale WebView و تأیید session معتبر اعلام می‌شود.

تاریخ بررسی: ۲۰۲۶-۱۱-۲۴. وضعیت: **candidate محلی؛ استقرار و موفقیت WebView واقعی تأیید نشده است**.

## علت ثابت‌شده و عدم‌قطعیت production

- نقص ثابت‌شدهٔ کد: poller توکن Tenant را هنگام شروع در `BOT_RUNTIME_TOKEN` می‌گیرد و فقط همان موقع با رجیستری تطبیق می‌دهد. مسیر تعویض توکن در پنل رکورد Tenant را به‌روز می‌کند، ولی همان درخواست poller زنده را restart نمی‌کند. supervisor هم پردازش زنده را `already_owned` می‌بیند. backend Mini App توکن فعلی Tenant مبدأ را در هر redemption می‌خواند. بنابراین این دو credential می‌توانند متفاوت شوند؛ fixture ایزوله این وضعیت و پاسخ 401 را بازتولید کرد.
- این مسیر **هنوز علت ثابت‌شدهٔ دو رخداد production نیست**. `token_lookup=success` فقط وجود رکورد را نشان می‌دهد؛ سن ۳ و ۱۰ ثانیه انقضای `initData` را بعید می‌کند. برای اثبات علت production به مقایسهٔ آفلاین runtime/registry و در صورت لزوم `getMe` با approval نیاز است.
- SDK رسمی بله مقدار `Bale.WebApp.initData` را فراهم می‌کند. فرانت‌اند پروژه آن را بدون بازسازی به JSON درخواست session می‌گذارد. الگوریتم `baleRobot 0.1.1` با [مستندات Mini App بله](https://docs.bale.ai/miniapp) تطبیق دارد و fixture امضاشده پاس شد.

## مسیر هویت و اصلاح انجام‌شده

ثبت/تعویض توکن در `apps/web/main.py` پس از `getMe` و بررسی تکراری‌نبودن هویت، توکن را با Fernet در `Tenant.token_ciphertext` ذخیره و `BaleBotIdentity` را به‌روز می‌کند. `RuntimeSupervisor` همان توکن را برای `bot.main` می‌فرستد. `bot.main` از آن برای polling استفاده می‌کند. flow مدیریت در چت خصوصی دکمهٔ WebApp می‌سازد و `source_bot_id=BOT_RUNTIME_ID` را همراه feature/target/user در challenge ثبت می‌کند. backend هنگام redemption فقط توکن Tenant همان source را decrypt و برای HMAC مصرف می‌کند. بات گزارشگر، credential و poller جداگانه دارد و سازندهٔ این دکمه نیست. در مسیر مدیریت مرکزی، target می‌تواند با source فرق کند؛ امضای `initData` باید همچنان با بات source سنجیده شود.

اصلاح‌ها:

1. `bot/main.py` fingerprint توکن runtime را در flow مدیریت ثبت و تطبیق دوره‌ای رجیستری را فعال می‌کند. `core/runtime_guards.py` هر ۳۰ ثانیه اختلاف را fail-closed می‌کند؛ poller همان بات خارج می‌شود و supervisor موجود پس از backoff با credential فعلی و lock تک‌poller بازیابی می‌کند. هیچ سرویس systemd به‌صورت خودکار restart نمی‌شود.
2. `bot/flows/management.py` هنگام ساخت دکمه، fingerprint توکن runtime را به `issue_launch` می‌دهد؛ `core/miniapp.py` پیش از ایجاد challenge آن را با توکن فعلی source مقایسه می‌کند. در اختلاف، دکمهٔ تازهٔ نامعتبر ساخته نمی‌شود.
3. challenge جدید، tag یک‌طرفهٔ HMAC از credential مبدأ را نگه می‌دارد؛ بعد از rotation، دکمهٔ قدیمی با reason code `source_credential_changed` رد می‌شود. توکن قدیمی هیچ‌گاه جایگزین HMAC فعلی نیست. challengeهای صادرشده پیش از این release تا انقضای طبیعی ۱۲۰ ثانیه‌ای با مسیر قدیمی بررسی می‌شوند.
4. دو پیام mojibake در `core/miniapp.py` به UTF-8 درست تبدیل و متن خطای امضا بدون افشای جزئیات امنیتی به «از دکمهٔ جدید همان بات در بله باز کنید» تکمیل شد.
5. `requirements.txt` نسخهٔ تأییدشدهٔ `baleRobot==0.1.1` را pin می‌کند.

فایل‌های تغییر‌یافته: `core/miniapp.py`، `core/runtime_guards.py`، `bot/main.py`، `bot/flows/management.py`، `requirements.txt`، `scripts/smoke_miniapp_auth_regressions.py`، `scripts/smoke_miniapp_launch.py`، `scripts/smoke_platform_admin.py`، `scripts/test_worker_supervision.py`، `scripts/diagnose_miniapp_bot_identity.py` و `scripts/test_miniapp_identity_diagnostic.py`. فایل‌های frontend تغییر نکردند.

## امنیت

امضای HMAC فقط با توکن فعلیِ source، تطبیق user/challenge، feature و target، انقضای challenge، مصرف اتمیک یک‌باره، RBAC زنده، جداسازی Tenant، CSRF و cookieهای Secure/HttpOnly بدون تضعیف حفظ شده‌اند. fingerprint و tag توکن خام نیستند و در خروجی diagnostic یا لاگ چاپ نمی‌شوند. هیچ fallback برای توکن‌های دیگر یا قبلی اضافه نشده است.

## تست‌های محلی

آزمون‌ها با SQLite موقت، credential ساختگی و `ADVISOR24_PUBLISHING_DRY_RUN=true` اجرا شدند. محیط فراخوانی `BOT_ENVIRONMENT=test` و محدودیت runtime برابر `test_bot` بود؛ fixture مستقل supervisor برای پوشش policy، محیط `staging` را در پایگاه‌دادهٔ موقت خود شبیه‌سازی کرد. هیچ polling مشتری یا ارسال Bale واقعی انجام نشد.

| آزمون | نتیجه |
| --- | --- |
| Mini App auth: امضا، زمان، replay، binding، rotation، متن فارسی، cookies | PASS |
| Mini App چندمستاجری و مرکزی، CSRF و revocation | PASS |
| Runtime supervision و بازیابی بعد از rotation | ۲۷ تست PASS |
| Diagnostic آفلاین | ۳ تست PASS؛ بدون تماس شبکه |
| Platform Admin | ۱۹ تست PASS |
| Link Builder security | ۱۴ تست PASS |
| Pagination فیلتر و منبع لینک | PASS |
| Publishing routes و Central API | PASS |
| Reporter bot و reporter/link regressions | PASS؛ ۸ تست reporter/link |
| Runtime worker و WebApp button serialization | PASS |
| Management V5 | ۴ تست PASS؛ هشدار cleanup فایل SQLite قفل‌شده در Windows پس از پایان تست |
| Property message regression | BLOCKED با policy محلی: تست `tenant_001` را آماده می‌کند، درحالی‌که فقط `test_bot` مجاز است |
| Publishing smoke قدیمی | BLOCKED با dry-run اجباری: تست انتظار تحویل mock دارد، dry-run عمداً job را paused می‌کند |

`py_compile`، `git diff --check`، diagnostics و بررسی قرارداد static assets نیز موفق بودند. دو تست BLOCKED بدون شل‌کردن policy یا تغییر منطق نامرتبط کنار گذاشته شدند؛ پاس تلقی نمی‌شوند.

## تشخیص production، فقط یک فرمان و خروجی sanitized

پس از تأیید بازهٔ نگهداری و قرار گرفتن این ابزار در release، `SOURCE_BOT_ID` را از فیلد غیرشخصی `source_bot_id` همان خطای `miniapp.auth` بردارید. دستور زیر **هیچ تماس Bale، نوشتن DB، تغییر credential یا restart** ندارد؛ PID را از رجیستری می‌خواند و هویت پردازش را در `/proc` کنترل می‌کند:

```bash
cd /opt/advisor24/production/current && .venv/bin/python -m scripts.diagnose_miniapp_bot_identity --env-file /etc/advisor24/production.env --source-bot-id SOURCE_BOT_ID
```

خروجی JSON فقط `VERIFIED`، `MISMATCH`، `UNKNOWN` و reason codeهای غیرحساس دارد. `runtime_registry_token_match=true` برابری واقعی دو credential را نشان می‌دهد، نه صرفاً موفقیت دو lookup. `stored_bot_identity=PRESENT_UNVERIFIED` و `browser_cached_assets=UNKNOWN` عمداً ادعای `getMe` یا WebView نمی‌کنند. reason codeهای مهم: `runtime_source_id_mismatch`، `runtime_registry_token_mismatch`، `stored_identity_missing`، `stale_runtime_credential`، `incorrect_launch_binding_observed`، `unsupported_sdk_or_frontend_asset`. علت rotation در خروجی آفلاین `UNKNOWN` می‌ماند. فقط با approval جداگانه می‌توان همین فرمان را با `--approved-getme` برای دو درخواست read-only به Bale تکرار کرد. raw token، initData، launch URL و شناسهٔ کاربر را ذخیره یا به اشتراک نگذارید.

## بسته، انتشار و rollback

Candidate محلی `advisor24-miniapp-auth-candidate-700f29ad8fc24e5582e6e4b06f4ddc1c.zip` ساخته شد؛ SHA-256: `20032273ACD9FAAB735FBA831D02DCCADC7757221E3B107DD99AF321B28B1D19`. حضور ۱۱ جزء ضروری شامل backend، دو JS، دو template، requirements و diagnostic در ZIP تأیید شد. این ZIP **deploy نشده**؛ گزارش حاضر بعد از ساخت ZIP نوشته شد و در آن نیست، اما جزء اجرایی release هم نیست. برای انتشار، ZIP نهایی باید دوباره ساخته و checksum آن بازبینی شود. نسخهٔ HTML و JS (`?v=2`) در candidate سازگارند؛ cache واقعی WebView هنوز UNKNOWN است.

انتشار فقط با approval: snapshot release فعلی و backup معتبر را ثبت کنید؛ `publish.ps1 -CheckOnly` و preflight را اجرا کنید؛ candidate نهایی و checksum را بازبینی کنید؛ بدون migration، از مسیر انتشار کنترل‌شده release را جایگزین کنید؛ پس از approval سرویس‌های web/worker را طبق runbook restart کنید؛ سلامت سرویس، مالکیت تک‌poller، diagnostic آفلاین و سپس ورود واقعی از دکمهٔ جدید همان بات در Bale را بررسی کنید. موفقیت نهایی فقط پاسخ session با `auth_method=verified_bale_init_data` و نبودن خطای امضای تازه است.

در شکست، ابتدا علت را با reason codeهای sanitized ثبت کنید. rollback کد با ابزار `deploy/rollback-release.sh` و backup تأییدشده طبق runbook انجام می‌شود؛ چون schema تغییر نکرده، migration/restore DB لازم نیست. credentialها را خودکار برنگردانید و توکن را در فایل env، لاگ یا command line قرار ندهید. دکمه‌های قدیمی پس از rollback نیز ممکن است منقضی باشند؛ از دکمهٔ تازه تست کنید.
