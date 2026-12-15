# AI Chat CRM — Phase 02: معماری، Branch و زیرساخت سه زیردامنه

تاریخ اجرا: 2026-12-15
Branch: `feature/ai-chat-crm`
Base commit: `7145822a1ed886056dd894cf53834341b8fec8c5` (نوک شاخهٔ فعال Production با نام `feature/ai-chat-ahmadi-v2`؛ شامل آخرین بستهٔ انتشار Production)

این سند فقط معماری، تصمیم‌ها و نتیجهٔ واقعی مرحلهٔ دوم را ثبت می‌کند. هیچ Secret، رمز، توکن یا کلید خصوصی در آن نیست.

## ۱. معماری فعلی زیرساخت (بررسی‌شده روی سرور)

- **سرور ایران:** `2.188.205.187`؛ Ubuntu 24.04 LTS؛ Nginx نسخهٔ `1.24.0 (Ubuntu)`؛ برنامهٔ اصلی روی `127.0.0.1:8080`؛ مسیر استقرار `/opt/advisor24/production` و `/opt/advisor24/runtime_data`.
- **Virtual Hostهای موجود:** `advisor24` (دامنه‌های `advisor24.ir`، `www.advisor24.ir` و `admin.advisor24.ir`)، `advisor24-dot-staging`، `melki-panel` و `default`. این فایل‌ها دست‌نخورده باقی ماندند.
- **گواهی‌های موجود قبل از این مرحله:** `advisor24.ir`، `auth.advisor24.ir`، `dot-staging.advisor24.ir` (همه از Let's Encrypt). `certbot.timer` فعال و خودکار است. روش صدور گواهی‌های قبلی: nginx برای `advisor24.ir` و `auth.advisor24.ir` و webroot برای `dot-staging.advisor24.ir`.
- **Keycloak:** روی همین سرور به‌صورت کانتینر Docker با نام `advisor24-keycloak` (تصویر `quay.io/keycloak/keycloak:26.3`) اجرا می‌شود و فقط روی `127.0.0.1:8180` شنود می‌کند. احراز هویت پنل‌های فعلی Advisor24 همچنان برنامه‌ای است و در این مرحله تغییر نکرد.
- **سرور خارج:** `91.107.245.198`؛ محل Publisher/MCP و مقصد SSH فعلی از سرور ایران. هیچ تغییر یا مسیر ارتباطی جدیدی ایجاد نشد.
- **DNS:** هر سه زیردامنه با رکورد A به `2.188.205.187` اشاره می‌کنند (تأییدشده با `8.8.8.8` و `1.1.1.1`). رکورد AAAA برای `orbit-c9` وجود ندارد. Nameserverها `t1.ns.chabokan.net` و `t2.ns.chabokan.net` هستند.
- **پورت‌ها و Firewall:** Nginx روی 80 و 443؛ سرویس‌های برنامه فقط روی loopback؛ UFW غیرفعال است و تغییری در آن انجام نشد.
- **Secrets:** فایل محیط Production در `/etc/advisor24/production.env` با مجوز محدود است و در Git نیست. در این مرحله خوانده، کپی یا ثبت نشد.

## ۲. معماری هدف AI Chat CRM

پنج بخش:

1. **Public AI Chat** — محیط عمومی مشتریان روی `advisor24.ir/ai-chat`؛ بدون تغییر در این مرحله.
2. **AI Chat CRM Core** — هستهٔ مستقل مدیریت مشتریان، مکالمات، تقاضاها، بازدیدها، مشاوران، ارجاع، پیگیری، اشتراک‌گذاری، کمپین، گزارش، کیفیت AI، دسترسی و Audit. مستقل از پنل/CRM فعلی Advisor24.
3. **Manager Application** — `https://axis-m4.advisor24.ir`
4. **Advisor Application** — `https://orbit-c9.advisor24.ir` (Mobile First و PWA در مراحل بعد)
5. **Super Admin Application** — `https://nexus-k7.advisor24.ir` (توسعه در مرحلهٔ آخر؛ فعلاً Fail Closed)

اصول الزامی مراحل بعد: Modular Architecture، جداسازی مسئولیت‌ها، Frontendهای مستقل، UI مشترک، CRM Core مرکزی، Authorization در Backend، RBAC، کنترل دسترسی در سطح منبع، نشست مستقل هر پنل، API Versioning، Audit Logging، Secure by Default، Mobile First، PWA و RTL فارسی.

## ۳. نقش سرورها و مسیر درخواست

- رکوردهای DNS سه زیردامنه به سرور ایران (`2.188.205.187`) می‌رسند؛ لایهٔ ورودی TLS و Reverse Proxy همین سرور و Nginx موجود است.
- مسیر هدف: `Client → DNS → Nginx سرور ایران (TLS، vhost مستقل) → upstream مستقل همان پنل روی loopback`.
- در این مرحله upstream جدیدی تعریف نشد. هر سه vhost فقط پاسخ کنترل‌شدهٔ `503` می‌دهند و هیچ `proxy_pass` به سرویس‌های فعلی ندارند.
- سرور خارج و مسیر SSH فعلی آن برای Publisher دست‌نخورده باقی مانده است.

## ۴. زیردامنه‌ها و Virtual Hostهای نصب‌شده

| زیردامنه | کاربرد | فایل vhost (سرور و Repository) | گواهی |
|---|---|---|---|
| `axis-m4.advisor24.ir` | پنل مدیر | `deploy/nginx/advisor24-ai-chat-crm-axis-m4.conf.example` | Let's Encrypt؛ معتبر تا 2027-03-15 |
| `orbit-c9.advisor24.ir` | پنل مشاوران | `deploy/nginx/advisor24-ai-chat-crm-orbit-c9.conf.example` | Let's Encrypt؛ معتبر تا 2027-03-15 |
| `nexus-k7.advisor24.ir` | پنل سوپرادمین | `deploy/nginx/advisor24-ai-chat-crm-nexus-k7.conf.example` | Let's Encrypt؛ معتبر تا 2027-03-15 |

روی سرور، فایل‌ها در `/etc/nginx/sites-available/advisor24-ai-chat-crm-<name>` هستند و symlink آن‌ها در `/etc/nginx/sites-enabled/` قرار دارد. هر سه با `server_name` دقیق کار می‌کنند، `default_server` را تغییر نمی‌دهند، HTTP را با `308` به HTTPS هدایت می‌کنند، مسیر ACME را روی `/var/www/letsencrypt` باز می‌گذارند، `server_tokens off`، `autoindex off`، هدرهای امنیتی و `X-Robots-Tag: noindex, nofollow, noarchive` دارند و در HTTPS برای همهٔ مسیرها پاسخ کنترل‌شدهٔ `503` با متن `Service unavailable` می‌دهند.

تمدید خودکار هر سه گواهی با `certbot renew --cert-name <host> --dry-run` آزمایش شد و موفق بود. `certbot.timer` فعال و enabled است؛ renewal configها از `authenticator = webroot` با مسیر `/var/www/letsencrypt` استفاده می‌کنند.

## ۵. محدودهٔ امنیتی هر پنل (الزامات مراحل بعد)

- هر پنل ورودی، نشست، کوکی و احراز هویت مستقل دارد؛ کوکی احراز هویت روی کل `advisor24.ir` مشترک نمی‌شود.
- هیچ صفحهٔ ثبت‌نام عمومی، API مدیریتی برای کاربر ناشناس، نمایش اطلاعات مشتری، Directory Listing، نسخهٔ سرور یا Stack Trace وجود ندارد.
- هر سه زیردامنه از Sitemap عمومی و لینک‌های AI Chat/سایت حذف می‌مانند و ایندکس نمی‌شوند. نام زیردامنه مکانیزم امنیتی نیست.
- احراز هویت و مجوز در Backend اعمال می‌شود؛ کنترل در سطح منبع، محدودیت تلاش ناموفق، ثبت رویداد امنیتی، لغو نشست، OAuth Client مستقل در صورت سازگاری، اعتبارسنجی Audience و نقش، و محدودیت بیشتر برای سوپرادمین در مراحل ۳ به بعد.
- PWA هر پنل Manifest، Application ID و Service Worker مستقل خواهد داشت و اطلاعات محرمانه Cache نمی‌شود. در این مرحله هیچ Service Worker یا UI ساخته نشد.

## ۶. نتیجهٔ واقعی تست‌های پذیرش مرحلهٔ دوم

| تست | نتیجه | شاهد |
|---|---|---|
| ایجاد Branch مستقل | PASS | `feature/ai-chat-crm` از `7145822` ایجاد شد؛ شاخهٔ تکراری وجود نداشت |
| DNS پنل مدیر | PASS | `axis-m4.advisor24.ir` → `2.188.205.187` |
| DNS پنل مشاوران | PASS | `orbit-c9.advisor24.ir` → `2.188.205.187` |
| DNS پنل سوپرادمین | PASS | `nexus-k7.advisor24.ir` → `2.188.205.187` |
| مقصد صحیح DNS | PASS | همان IP سرور ایران که `advisor24.ir` روی آن است |
| Virtual Host مستقل | PASS | سه فایل مستقل نصب و فعال شد؛ `server_name` دقیق؛ vhostهای قبلی دست‌نخورده |
| اعتبار تنظیمات Reverse Proxy | PASS | `nginx -t` قبل و بعد از reload موفق بود |
| SSL معتبر هر سه زیردامنه | PASS | گواهی Let's Encrypt با SAN دقیق هر زیردامنه؛ اعتبارسنجی بدون `-k` موفق |
| تمدید خودکار SSL | PASS | `certbot renew --dry-run` هر سه موفق؛ `certbot.timer` فعال و enabled |
| انتقال HTTP به HTTPS | PASS | HTTP هر سه زیردامنه `308` به `https://<host>/` می‌دهد |
| مسدود بودن دسترسی عمومی | PASS | HTTPS برای `/`، `/health`، `/login`، `/api`، `/admin` و `/static/` پاسخ `503` می‌دهد |
| عدم افشای اطلاعات داخلی | PASS | هدر `Server: nginx` بدون نسخه؛ متن پاسخ فقط `Service unavailable`؛ بدون Stack Trace |
| عدم نمایش پنل‌های فعلی روی زیردامنه‌ها | PASS | هیچ مسیر یا پنل فعلی روی سه زیردامنه نمایش داده نمی‌شود |
| عدم اختلال AI Chat فعلی | PASS | `https://advisor24.ir/ai-chat` کد 200 |
| عدم اختلال پنل فعلی Advisor24 | PASS | `https://advisor24.ir/` کد 200 و `/health` کد 200 با `ok=true` |
| عدم اختلال سرویس‌های فعال مرتبط | PASS | `nginx`، `advisor24-web@production`، `advisor24-worker@production`، `advisor24-reporter@production`، `advisor24-property-mcp.service` و `advisor24-property-test.service` فعال ماندند |
| وجود روش Rollback | PASS | پشتیبان Nginx و رویهٔ بازگشت در بخش ۹ ثبت شد |

نکته: درخواست با Host ناشناس روی پورت 80 همچنان به vhost پیش‌فرض موجود (صفحهٔ پیش‌فرض Nginx) می‌رسد و روی پورت 443 به پاسخ `400 Invalid host header` برنامهٔ فعلی می‌رسد؛ این رفتار قبلی به دلیل حفظ معماری موجود تغییر نکرد و سه vhost جدید هیچ درخواست Host ناشناس را به سرویس داخلی هدایت نمی‌کنند.

## ۷. تصمیمات فنی

- Branch از نوک `feature/ai-chat-ahmadi-v2` (`7145822`) ایجاد شد، چون آخرین بستهٔ Production (`advisor24-20261215-121853-eb328076f180`) از این خط است؛ `main` قدیمی‌تر است و کد فعلی AI Chat را ندارد.
- تغییرات این مرحله فقط مستندات، قالب‌های vhost، گواهی‌ها و vhostهای سه زیردامنه است. هیچ کد برنامه، دیتابیس، Schema، UI، بات، MCP، Keycloak، DNS یا سرویس فعالی تغییر نکرد.
- گواهی‌ها با روش webroot روی `/var/www/letsencrypt` صادر شدند تا تمدید خودکار به تغییر خودکار فایل Nginx وابسته نباشد.
- هیچ پورتی برای upstream پنل‌ها در این مرحله تخصیص داده نشد؛ این تصمیم به مرحلهٔ پیاده‌سازی هر پنل موکول شد.
- انجام کار روی سرور با `C:\Windows\System32\OpenSSH\ssh.exe` و کلیدهای بارگذاری‌شده در ssh-agent ویندوز ممکن شد.

## ۸. محدودیت‌ها

- Keycloak فعلی برای نقش‌های سازمانی است و برای احراز هویت مستقل سه پنل جدید استفاده نشده است. تصمیم دربارهٔ OAuth Client مستقل یا احراز هویت برنامه‌ای به مرحلهٔ ۳ موکول شد.
- حساب اولیهٔ مدیر و فرآیند دعوت مشاوران در مرحلهٔ ۳/۵ باید با روش امن پیش‌بینی شود؛ رمز دائمی نباید از پیام‌رسان ارسال شود.
- `server_tokens` فقط در سه vhost جدید خاموش است؛ تنظیمات سراسری Nginx و vhostهای موجود تغییر نکردند. صفحهٔ پیش‌فرض HTTP برای Host ناشناس همچنان نسخهٔ Nginx را نشان می‌دهد.
- شاخهٔ `feature/ai-chat-crm` هنوز push نشده و هیچ Merge به `main` انجام نشد.

## ۹. روش Rollback

- **تغییرات Git:** `git switch feature/ai-chat-ahmadi-v2` و در صورت نیاز حذف شاخهٔ محلی `feature/ai-chat-crm`.
- **پشتیبان سرور:** پیش از تغییر، پشتیبان در `/var/backups/advisor24/ai-chat-crm-phase2-20261215-093256` ساخته شد (`nginx-backup.tar.gz` و `letsencrypt-renewal`). مسیر پشتیبان در `/root/.ai-chat-crm-phase2-backup` ثبت شده است.
- **بازگشت vhostها:** حذف symlink و فایل‌های سه vhost جدید از `/etc/nginx/sites-enabled` و `/etc/nginx/sites-available` (یا بازگردانی آرشیو پشتیبان)، سپس `nginx -t` و `systemctl reload nginx`. این کار روی `advisor24.ir`، `dot-staging.advisor24.ir`، `admin.advisor24.ir` و `melki-panel` اثری ندارد.
- **گواهی‌ها:** در صورت نیاز می‌توان گواهی‌های `axis-m4.advisor24.ir`، `orbit-c9.advisor24.ir` و `nexus-k7.advisor24.ir` را با `certbot delete --cert-name <host>` حذف کرد؛ این کار گواهی‌های قبلی را تغییر نمی‌دهد.
- **دیتابیس:** هیچ تغییری در Schema یا داده‌ها انجام نشد؛ Rollback دیتابیسی لازم نیست.

## ۱۰. مراحل بعدی (فقط برنامه‌ریزی؛ اجرا نشده)

- مرحله ۳: احراز هویت و امنیت مستقل، OAuth/نشست مستقل، RBAC و Audit.
- مرحله ۴: لوگو، PWA و صفحات ورود طبق SuperDesign (Industrial Dark، فارسی RTL، فونت یکان بخ).
- مرحله ۵: مدیریت حساب مشاوران و دعوت‌نامهٔ بله با لینک یک‌بارمصرف.
- مرحله ۶ تا ۱۰: تکمیل پنل مدیر، پنل مشاوران، CRM Core و اتصال به AI Chat، بات گزارشگر و نوتیفیکیشن، و در پایان پنل سوپرادمین.
