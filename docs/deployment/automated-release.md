# استقرار خودکار و کنترل‌شده Advisor24

این مسیر جایگزین `deploy/deploy.sh` و `deploy/rollback.sh` نیست؛ آن دو عمداً
legacy و مسدود باقی می‌مانند. مسیر جدید از [publish.ps1](../../scripts/publish.ps1)،
[release.py](../../deploy/release.py) و [migrate.py](../../deploy/migrate.py)
استفاده می‌کند.

## یک‌بار آماده‌سازی سرور

راه‌اندازی اولیهٔ DNS، TLS، PostgreSQL، SSH، ثبت Super Admin و ساخت فایل واقعی
`/etc/advisor24/production.env` بخشی از release معمول نیست. پس از انجام آن مراحل
با approval جداگانه:

```bash
sudo install -d -m 750 -o advisor24 -g advisor24 /opt/advisor24/production/{releases,shared,tools}
sudo install -m 640 -o root -g advisor24 deploy/release.conf.example /etc/advisor24/release.conf
sudo install -m 750 -o root -g advisor24 deploy/release.py /opt/advisor24/production/tools/release.py
sudo /usr/bin/python3 /opt/advisor24/production/tools/release.py init-storage --config /etc/advisor24/release.conf
sudo systemctl daemon-reload
```

فایل `production.env` واقعی باید در `/etc/advisor24/production.env` بماند و
کلید Fernet و `DATABASE_URL` آن نباید از release یا ZIP کپی شود. برای backup
PostgreSQL، `PGSERVICE=advisor24-production` و credential خصوصی libpq باید از
قبل توسط DBA تنظیم شده باشد؛ رمز عبور در command line یا `publish.ps1` قرار نمی‌گیرد.

storage پایدار شامل این مسیرهاست:

`/opt/advisor24/runtime_data` برای وضعیت و lock هر bot و رسیدهای موجود، و زیرمجموعه‌های
`/opt/advisor24/production/shared` برای `private_catalogs`،
`private_media`، `private_backups`، `stories`، `downloaded_images`، `cache`، `locks` و `logs`.

release جدید فقط به این مسیرهای موجود symlink می‌شود؛ آن‌ها را با پوشهٔ خالی
جایگزین نمی‌کند. دادهٔ قبلی `runtime_data` و symlinkهای موجود باید قبل از
اولین استقرار inventory و backup شوند.

## انتشار معمول از Windows

ابتدا فایل تنظیمات غیرمحرمانه را کپی و بررسی کنید:

```powershell
Copy-Item .\scripts\publish.config.psd1.example .\scripts\publish.config.psd1
notepad .\scripts\publish.config.psd1
```

بررسی کامل بدون upload، SSH، migration یا restart:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -CheckOnly
```

انتشار بعدی:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish.ps1
```

اسکریپت تست‌های configured، preflight، ZIP استاندارد، manifest، checksum
SHA-256، upload با `scp` و deploy را اجرا می‌کند. خطا exit code واقعی مرحله را
حفظ می‌کند. هیچ token، password، private key یا env واقعی در کد نیست.
فایل محلی `scripts/publish.config.psd1` نیز وارد ZIP نمی‌شود؛ فقط مختصات غیرمحرمانه
را نگه دارید و کلید SSH را در agent/credential store سیستم قرار دهید.

برای اصلاح محدود صفحه‌بندی لینک‌های جست‌وجو، بستهٔ allowlist شدهٔ
`search_pagination` فقط فایل‌های دریافت ملک، کش لینک و refresh را منتشر می‌کند:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish.ps1 `
  -Scope FEATURE_RELEASE -FeatureModule search_pagination
```

این مسیر worker و refresh timer را فقط هنگام انتشار متوقف می‌کند و وضعیت timer
قبلی را بازمی‌گرداند. گیت‌های پیش‌انتشار/پس‌انتشار رسمی همچنان لازم‌اند؛ بسته
محدود فاقد migration و وابستگی افزوده است.

Human Evidence در Feature Release بر اساس اثر اعلام‌شدهٔ همان ماژول انتخاب
می‌شود؛ این انتخاب فقط attestationهای نامرتبط را حذف می‌کند و بررسی‌های خودکار
را تغییر نمی‌دهد. `search_pagination` فقط `runtime_topology` را اعلام می‌کند،
پس تأییدهای worker/scheduler و نبود poller همتا لازم‌اند؛ migration/schema،
credential یا CSP جدیدی در allowlist آن نیست. `FULL_RELEASE` همچنان هر پنج
Human Attestation را مطالبه می‌کند و ماژول ناشناخته fail-closed است.

## سیاست migration

به‌صورت پیش‌فرض migration خودکار خاموش است. ابتدا plan فقط‌خواندنی باید بررسی
شود. فایل‌های migration باید در `deploy/migrations/`، نام نسخه‌دار و دارای
marker زیر باشند:

```sql
-- advisor24: additive
```

`DROP`، `TRUNCATE`، `DELETE`، تغییرنام و SQL ناشناخته مسدود می‌شوند. فقط فرم‌های بررسی‌شدهٔ `CREATE TABLE IF NOT EXISTS`، `CREATE INDEX IF NOT EXISTS` و `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` مجازند. ledger
`advisor24_schema_migrations` فقط با `--apply --approval` ساخته/به‌روزرسانی
می‌شود و lock سراسری PostgreSQL دارد.

برای فعال‌کردن یک migration تأییدشده، ارجاع approval غیرمحرمانه در فایل تنظیمات لازم است؛ `ApplyMigrations=true` در تنظیمات یا switch فرمان، هرکدام به‌تنهایی آن را فعال می‌کنند:

```powershell
$cfg = Import-PowerShellDataFile .\scripts\publish.config.psd1
$cfg.ApplyMigrations = $true
$cfg.MigrationApproval = 'approved-change-ticket'
```

اگر migration در ledger تغییری ایجاد نکرده باشد، شکست پس از توقف writerها به بازگشت خودکار نسخه و unitهای قبلی همراه با health check منجر می‌شود. پس از تغییر ledger، بازگشت خودکار مسدود است؛ restore دیتابیس خودکار انجام نمی‌شود.

## بررسی سلامت

موفقیت فقط active بودن systemd نیست. ابزار سرور این موارد را بررسی می‌کند:

- HTTPS `/health` با status `200` و JSON دارای `ok=true`، بدون redirect؛
- PostgreSQL با transaction فقط‌خواندنی؛
- اجرای serviceهای web/worker/reporter طبق policy و timer؛
- static JS/CSS و HTML Mini App با content type درست؛
- نوشتن و حذف marker با کاربر `advisor24` در تمام storageها؛
- health واقعی بعد از شروع web و سپس worker/reporter/timer؛
- عدم فعال‌بودن unitهای legacy و عدم اجرای دو poller همزمان.

موفقیت HTTP یا mock هرگز معادل موفقیت داخل WebView بله نیست؛ تست واقعی Bale
باید جداگانه و با approval انجام شود و release آن را جعل نمی‌کند.

## Rollback

```bash
sudo /opt/advisor24/production/tools/rollback-release.sh \
  /etc/advisor24/release.conf /var/backups/advisor24/TIMESTAMP
```

rollback فقط release قبلی را پس از توقف و بررسی سرویس‌ها برمی‌گرداند و health کامل
را دوباره اجرا می‌کند. restore دیتابیس خودکار نیست؛ اگر schema بعد از backup
تغییر کرده باشد، rollback کد متوقف می‌شود تا DBA روی PostgreSQL جداگانه restore
و compatibility را بررسی کند.

## تست محلی

```powershell
\.venv\Scripts\python.exe -B scripts\smoke_release_pipeline.py
\.venv\Scripts\python.exe -B deploy\migrate.py --self-test
```

این تست‌ها checksum اشتباه، archive traversal، manifest نامعتبر، migration مخرب
و redaction را در temporary directory بررسی می‌کنند و هیچ SSH، systemd، PostgreSQL
یا import برنامه‌ای ندارند.

## کنترل‌های قبل از اولین انتشار

`CURRENT_LINK` باید خود symlink به نسخهٔ فعلی باشد؛ ابزار هدف لینک را جایگزین نمی‌کند. در `release.conf`، برای اولین انتقال `PREFLIGHT_PROFILE=initial-cutover` و برای انتشارهای بعدی `PREFLIGHT_PROFILE=routine-release` بگذارید. هر دو پروفایل نسخهٔ فعال را با source schema همان نسخه و HTTP واقعی پیش از توقف بررسی می‌کنند؛ بعد از migration و راه‌اندازی، preflight کامل نسخهٔ جدید دوباره اجرا می‌شود. در اولین انتقال، migration معوق خودکار مجاز نیست و به گذار schema جداگانه نیاز دارد.

وجود staging باید با `STAGING_EXISTS=1` یا عدم وجود قطعی آن با `STAGING_EXISTS=0` صریح باشد. در حالت اول `PEER_ENV_FILE` و `PEER_ROOT` باید به staging واقعی اشاره کنند؛ جداسازی دیتابیس، توکن‌ها، کلیدها و storage بررسی می‌شود. فایل evidence باید تازه و بر اساس شواهد اپراتور باشد؛ HTTP جایگزین تست واقعی WebView بله نیست.

پیش از اولین انتشار، وضعیت drop-in فعلی refresh را به‌صورت فقط‌خواندنی بررسی کنید:

```bash
systemctl cat advisor24-link-refresh.service
systemctl show advisor24-link-refresh.service -p DropInPaths -p ExecStart -p FragmentPath
```

اگر `advisor24-link-refresh.service.d/production.conf` هنوز `ExecStart` قبلی را override می‌کند، deploy قبل از توقف سرویس‌ها BLOCK می‌شود. حذف یا اصلاح آن یک تغییر setup جداگانه و نیازمند بازبینی است؛ ابزار release آن را پنهانی حذف نمی‌کند. مسیر رسید موجود در `/opt/advisor24/runtime_data` حفظ می‌شود؛ `RECEIPT_STORAGE_ROOT` در release policy و production env باید با مسیر واقعی فعلی سازگار بماند.

`CheckOnly` علاوه بر smoke tests، parser دو اسکریپت PowerShell و syntax فایل‌های Python مسیر انتشار را بررسی می‌کند. تست flow روی Windows symlink واقعی و release غیرخالی دارد، اما `os.replace` روی Windows اجازهٔ جایگزینی symlink موجود را نمی‌دهد؛ شبیه‌ساز تست فقط همین رفتار OS را جایگزین می‌کند. اتمیک‌بودن rename روی Ubuntu تا اجرای محلی Linux/اولین rollout تأیید نشده است.
