# Advisor24 / ملک تبریز

این مخزن فعلاً دو لایه دارد: مسیر legacy ربات ملک تبریز و برش جدید پلتفرم چندباتی. مسیر legacy عمداً حفظ شده و `run.py` همچنان پنل قبلی و polling ربات فعلی را اجرا می‌کند.

## اجرای محلی

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe web_server.py
```

## Web and independent bot worker

Open two PowerShell terminals in the repository root:

```powershell
.\.venv\Scripts\python.exe web_server.py
.\.venv\Scripts\python.exe worker.py
```

Then open `http://127.0.0.1:8080/admin/bots`, sign in as a superadmin, register and verify the test bot token, and use the test-bot Start, Stop, or Restart buttons. The web process only queues a database command; `worker.py` owns bot processes. Test-bot data is isolated under `runtime_data\test_bot` and uses explicit mock property records when `BOT_MOCK_DATA=1`.

For a live manual check, click Start for the test bot, wait for the runtime status to become Active, then send `/start` from a customer Bale account. Send `/start` from the numeric owner/admin account configured in that bot's isolated `config.json` to check the owner menu. Send a normal search request and use code `TEST-1001` to exercise the mock search path. Stop and Restart from the panel; only one polling process is allowed for the verified Bale bot id.

وب‌سرویس جدید روی `http://127.0.0.1:8080` اجرا می‌شود. اجرای legacy:

```powershell
.\.venv\Scripts\python.exe run.py
```

این دستور polling واقعی بله را فعال می‌کند. برای تست فقط پنل legacy از `admin_server.py` استفاده شود.

## پایگاه داده و migration

در محیط عملیاتی `DATABASE_URL` باید PostgreSQL باشد. اگر متغیر تنظیم نشده باشد، محیط محلی از `platform.local.db` استفاده می‌کند تا توسعه بدون PostgreSQL هم ممکن باشد؛ این fallback برای production نیست.

پیش‌نمایش انتقال دادهٔ legacy:

```powershell
.\.venv\Scripts\python.exe scripts\migrate_legacy.py --preview
```

اجرای انتقال `tenant_001`:

```powershell
.\.venv\Scripts\python.exe scripts\migrate_legacy.py --apply
```

انتقال با کلیدهای یکتا انجام می‌شود و اجرای دوباره رکوردهای کاربر، رویداد و سرنخ را تکرار نمی‌کند. فایل‌های `users.jsonl`، `messages.jsonl` و `leads.jsonl` فقط منبع خواندن هستند و حذف یا بازنویسی نمی‌شوند.

ساخت نخستین حساب سوپرادمین:

```powershell
.\.venv\Scripts\python.exe scripts\create_admin.py admin@example.com "یک-رمز-طولانی-حداقل-۱۲-کاراکتری" --superadmin
```

توکن بات در دیتابیس به‌صورت رمزگذاری‌شده نگهداری می‌شود و API آن را برنمی‌گرداند. در production حتماً `APP_SECRET_KEY` و `TOKEN_ENCRYPTION_KEY` را با مقدار تصادفی امن تنظیم کنید و HTTPS را فعال کنید.

## وضعیت این برش

مدل‌های tenant، owner، user، event، lead، plan، order و subscription، ورود/خروج با نشست HttpOnly امضاشده، نقش‌های owner/superadmin، routeهای `/login`، `/panel`، `/admin`، `/health` و API پایهٔ tenant آماده شده‌اند. تست‌های import، compile، migration idempotency، احراز هویت و اجرای localhost انجام شده‌اند.

موارد باقی‌مانده برای production شامل اتصال واقعی PostgreSQL و Alembic migration، بازیابی رمز یک‌بارمصرف، CSRF، صف‌های worker، بات فروش، داشبوردهای کامل، جداسازی اجرای هر bot و استقرار HTTPS/reverse proxy است. این بخش‌ها عمداً بدون اطلاعات محیط عملیاتی، DNS یا ارسال واقعی بله فعال نشده‌اند.

## Ubuntu production deployment

The production layout is `/opt/advisor24` with `/opt/advisor24/.venv`,
`/opt/advisor24/.env`, PostgreSQL, `advisor24-web.service`,
`advisor24-worker.service`, and `advisor24-reporter.service`. The web process listens on the port configured by
`WEB_PORT` (the production default is `8080`). The worker is the only process
allowed to start centrally managed bots. Do not run `run.py` in production: it
starts the legacy panel and legacy bot loop.

Build a clean release ZIP on Windows. The script excludes `.env`, keys,
databases, runtime data, receipts, operational JSON/JSONL, virtualenvs,
caches, and logs while retaining `.env.example`, source code, requirements,
systemd units, and deploy scripts:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
```

Upload and deploy on Ubuntu:

```powershell
scp -P 2238 .\advisor24-release-YYYYMMDD-HHMMSS.zip root@SERVER:/root/
ssh -p 2238 root@SERVER
```

```bash
ARCHIVE=/root/advisor24-release-YYYYMMDD-HHMMSS.zip
TMP_DEPLOY=$(mktemp -d)
unzip -q "$ARCHIVE" -d "$TMP_DEPLOY"
chmod +x "$TMP_DEPLOY/deploy/deploy.sh" "$TMP_DEPLOY/deploy/rollback.sh"
APP_DIR=/opt/advisor24 "$TMP_DEPLOY/deploy/deploy.sh" "$ARCHIVE"
rm -rf "$TMP_DEPLOY"
curl -fsS http://127.0.0.1:8080/health
systemctl status advisor24-web advisor24-worker advisor24-reporter --no-pager
```

For a later update, the same command can be run from the installed release:

```bash
APP_DIR=/opt/advisor24 /opt/advisor24/current/deploy/deploy.sh /root/advisor24-release-YYYYMMDD-HHMMSS.zip
```

The deploy script validates the extracted package, backs up PostgreSQL,
`.env`, runtime data and the previous release, installs dependencies, checks
Python compilation and database connectivity, switches `/opt/advisor24/current`
atomically, then starts web, the platform worker, and the dedicated reporter polling
service. It never prints secret values. The reporter service waits until a
verified central reporter is configured; platform worker restart recovery starts
only central tenants whose persisted `desired_status` is `running`, while
stopped and external tenants remain stopped.

Rollback the code release without overwriting current operational data:

```bash
/opt/advisor24/current/deploy/rollback.sh /var/backups/advisor24/TIMESTAMP
```

The PostgreSQL dump is intentionally not restored automatically. Use the
explicit destructive option only during an approved database rollback:

```bash
/opt/advisor24/current/deploy/rollback.sh /var/backups/advisor24/TIMESTAMP --restore-db
```

Change a verified bot between external and central without starting polling:

```bash
/opt/advisor24/.venv/bin/python /opt/advisor24/current/scripts/set_execution_mode.py tenant_001 central --previous-stopped
```

The old runtime must be stopped first. The command requires an encrypted token
and verified Bale identity, changes only the persisted mode, and prints
`polling_started=False`. Start the bot separately from the private panel after
the old process is confirmed stopped.

## Route access policy

- Public routes: `/`, `/health`, the configured admin login path, and the public CSS/JS assets under `/static/css/` and `/static/js/`.
- Superadmin session required: `/dashboard`, `/panel`, `/admin/*`, `/api/admin/*`, `/api/tenants/*`, `/private/receipts/*`, and `/private/media/*`.
- There is no public administrator registration route. The manager signs in through `ADMIN_LOGIN_PATH` using an existing superadmin account.
- Administrative screenshots and other retained media are stored in `apps/web/private_media`, outside the public static directory. Receipt files remain under the private runtime receipt storage and are served only through the authenticated receipt route.
- A reverse proxy may publish the public site on `advisor24.ir` and the manager UI on a separate hostname, but server-side superadmin checks remain mandatory on every management route.
- No one-time advisor invitation route is currently present or activated. The future advisor area must use a separate invitation flow and ownership checks before `/panel` is opened to non-superadmins.

## Production domain and secure manager access

The application intentionally listens on `127.0.0.1:8080`. A public domain must
point to the server and an Nginx (or equivalent) reverse proxy must forward
HTTPS traffic to that local port. The example configuration is in
`deploy/nginx/advisor24.conf.example`; it does not install Nginx or issue a
certificate automatically.

On the server, set these values in `/opt/advisor24/.env` before restarting the
web service:

```dotenv
APP_BASE_URL=https://advisor24.ir
WEB_HOST=127.0.0.1
WEB_PORT=8080
ADMIN_LOGIN_PATH=/manage-replace-with-a-long-random-path
```

The login path is configurable to prevent casual discovery, but it is not an
authorization mechanism. HTTPS, the existing HttpOnly session, CSRF protection
and the server-side `superadmin` check remain mandatory. Do not put the login
path or credentials in the public landing page.

Example server setup:

```bash
sudo cp /opt/advisor24/current/deploy/nginx/advisor24.conf.example /etc/nginx/sites-available/advisor24
sudo ln -sfn /etc/nginx/sites-available/advisor24 /etc/nginx/sites-enabled/advisor24
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d advisor24.ir -d www.advisor24.ir
sudo systemctl restart advisor24-web
```

Then open `https://advisor24.ir/<the-value-of-ADMIN_LOGIN_PATH>`.
