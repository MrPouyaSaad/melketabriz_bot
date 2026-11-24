# Actual multi-tenant architecture
Prepared 2026-11-23; production infrastructure and customer database were not inspected.

[web_server.py](../../web_server.py) starts one Uvicorn FastAPI process.
[apps/web/main.py](../../apps/web/main.py) mounts /static and /health.
[worker.py](../../worker.py) owns [RuntimeSupervisor](../../core/runtime.py), launches
python -m bot.main per centrally managed tenant and owns publishing, link-cache
refresh and reporter retries. Do not add a publishing scheduler service.
A separate historical reporter_worker.py polls the central reporter identity;
it is optional and needs its own token inventory/cutover. Analytics/link-refresh
services already exist; do not enable them blindly or overlap supervisor tasks.

[models](../../core/models.py) store tenants.bot_id, owner_id, environment,
execution_mode, encrypted token and desired runtime state in config_json.
bale_bot_identities maps a verified Bale identity to a tenant. External tenants
remain external until the operator explicitly transfers them. Tenant
environment values are production/test; deployment staging allows test tenants.
Subscriptions and per-tenant feature overrides remain authoritative.

Web, worker, Mini App sessions/challenges and registry must share one PostgreSQL
database per environment. Staging uses a different database, keys and bot tokens.
PostgreSQL advisory locks coordinate clients using the SAME database; they
cannot protect SQLite Windows vs PostgreSQL Ubuntu or two separate environment
databases. Stop-and-verify cutover and disjoint credentials remain mandatory.

Mini App paths are /miniapp/links and /miniapp/publishing, with their
/static/js/miniapp.js and /static/css/miniapp.css assets. The application owns
CSP and cookies. Nginx preserves those headers. /health only reports web/configured
DB; it does not prove PostgreSQL, workers, or real Bale operation.
The platform selector also has /miniapp/central. Its central session cookie is
separate from a selected tenant's feature cookie; the central launch validates
the source bot token and live registry before issuing target-bound challenges.

Read source on Windows (no application startup):
~~~powershell
Set-Location C:\Users\pouya\Desktop\melketabriz_bot\melketabriz_bot
Get-Content .\worker.py
Get-Content .\core\runtime_guards.py
.\.venv\Scripts\python.exe -B .\scripts\deployment_preflight.py --self-test
~~~
Ubuntu source inspection:
~~~bash
cd /opt/advisor24/staging/current
sed -n '1,160p' worker.py
sed -n '1,200p' core/runtime_guards.py
/opt/advisor24/staging/.venv/bin/python -B scripts/deployment_preflight.py --self-test
~~~
