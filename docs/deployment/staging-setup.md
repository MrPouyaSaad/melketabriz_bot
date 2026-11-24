# Staging preparation
These are future operator commands, not an executed deployment. DNS, TLS,
PostgreSQL and Ubuntu package compatibility remain unverified.

Use [staging template](../../deploy/staging.env.example), a separate test-only
PostgreSQL database/role, new session/Fernet keys, approved test bot credentials,
and BOT_RUNTIME_ALLOWED_IDS containing ONLY those tenant bot IDs.
ADVISOR24_PUBLISHING_DRY_RUN=1 and ADVISOR24_AUTO_SCHEMA=0 are mandatory.
Copying the production DB into staging brings live tokens and is prohibited.
Do not change production property API settings; review each test tenant source.

Windows preparation checks:
~~~powershell
Set-Location C:\Users\pouya\Desktop\melketabriz_bot\melketabriz_bot
Copy-Item deploy\staging.env.example $env:TEMP\advisor24-staging.env
notepad $env:TEMP\advisor24-staging.env
.\.venv\Scripts\python.exe -B scripts\deployment_preflight.py --self-test
Resolve-DnsName miniapp-test.advisor24.ir
~~~
This only reads DNS; a missing record is a blocker, not permission to create it.

Ubuntu package/layout example (only after operator approval):
~~~bash
sudo apt-get update
sudo apt-get install python3-venv python3-dev build-essential libffi-dev libpango-1.0-0 libpangoft2-1.0-0 nginx postgresql postgresql-client
sudo useradd --system --home-dir /opt/advisor24 --shell /usr/sbin/nologin advisor24
sudo install -d -m 0750 -o root -g advisor24 /etc/advisor24
sudo install -d -m 0750 -o advisor24 -g advisor24 /opt/advisor24/staging/releases /opt/advisor24/staging/shared
sudo -u advisor24 mkdir -p /opt/advisor24/staging/shared/{runtime_data,receipts,private_catalogs,private_media}
sudo -u postgres createuser --pwprompt advisor24_staging
sudo -u postgres createdb --owner=advisor24_staging advisor24_staging
sudo install -m 0640 -o root -g advisor24 deploy/staging.env.example /etc/advisor24/staging.env
sudoedit /etc/advisor24/staging.env
sudo -u advisor24 ln -s /opt/advisor24/staging/releases/REVIEWED_RELEASE /opt/advisor24/staging/current
sudo -u advisor24 ln -s /opt/advisor24/staging/shared/runtime_data /opt/advisor24/staging/current/runtime_data
sudo -u advisor24 ln -s /opt/advisor24/staging/shared/private_media /opt/advisor24/staging/current/apps/web/private_media
sudo -u advisor24 python3 -m venv /opt/advisor24/staging/.venv
sudo -u advisor24 /opt/advisor24/staging/.venv/bin/python -m pip install -r /opt/advisor24/staging/current/requirements.txt
~~~
The current symlink must point to a reviewed uploaded release (no .env, customer
data, venv, caches or tokens in release archives). Within that release, link
runtime_data to shared/runtime_data and apps/web/private_media to
shared/private_media; keep receipts/catalogs at absolute configured paths.
Do not overwrite existing directories with links; inventory and reconcile first.
Preserve legacy per-bot receipt locations if any existing paths reference them.
The createuser/createdb commands provision ONLY the separately approved empty
staging database; they must never target or recreate a production database.
Upload REVIEWED_RELEASE first and confirm link targets are absent before ln -s.

For a fresh isolated DB, follow [database-migration](database-migration.md).
Enroll only an explicitly approved identity using [super-admin](super-admin.md).
Validate DNS before obtaining any certificate:
~~~bash
getent ahosts miniapp-test.advisor24.ir
sudo test -s /etc/ssl/advisor24-staging/fullchain.pem
sudo test -s /etc/ssl/advisor24-staging/privkey.pem
~~~
Certificate issuance is intentionally not automated. After approval, install
[staging Nginx](../../deploy/nginx/advisor24-staging.conf.example) and
[systemd templates](../../deploy/advisor24-web@.service):
~~~bash
sudo install -m 0644 deploy/advisor24-web@.service deploy/advisor24-worker@.service /etc/systemd/system/
sudo install -m 0644 deploy/nginx/advisor24-staging.conf.example /etc/nginx/sites-available/advisor24-staging
sudo ln -s /etc/nginx/sites-available/advisor24-staging /etc/nginx/sites-enabled/advisor24-staging
sudo nginx -t
sudo systemctl daemon-reload
~~~
Only after DB review, test-only allowlist, disjoint token audit and cutover
ownership approval:
~~~bash
sudo systemctl start advisor24-web@staging
sudo systemctl reload nginx
sudo systemctl start advisor24-worker@staging
~~~
See [operations](operations-runbook.md) for stop/restart. No independent publishing
scheduler, legacy worker service, refresh timer or reporter is enabled here.
