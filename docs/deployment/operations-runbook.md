# Operations
Future Ubuntu instance commands:
~~~bash
sudo systemctl status advisor24-web@staging advisor24-worker@staging
sudo systemctl stop advisor24-worker@staging
sudo systemctl stop advisor24-web@staging
sudo systemctl start advisor24-web@staging
sudo systemctl start advisor24-worker@staging
sudo systemctl restart advisor24-web@staging
sudo systemctl restart advisor24-worker@staging
sudo journalctl -u advisor24-web@staging -u advisor24-worker@staging --since '-15 minutes' --no-pager
sudo systemctl show advisor24-worker@staging -p MainPID -p NRestarts
ps -eo pid,ppid,comm
~~~
Replace staging with production only after the production runbook approvals.
KillMode=control-group cleans child processes. Avoid manual bot.main starts
alongside the supervisor. Do not enable a second publishing scheduler or overlap
legacy services and @instance units. Repeated ownership-lock failures need
inventory reconciliation, not deleting locks or disabling guard checks.

Read-only HTTP checks on Windows:
~~~powershell
curl.exe --fail --silent --show-error https://miniapp-test.advisor24.ir/health
curl.exe --head https://miniapp-test.advisor24.ir/miniapp/links
curl.exe --head https://miniapp-test.advisor24.ir/static/js/miniapp.js
~~~
The app may return 405 to HEAD; preflight uses GET and validates the real body.
Ubuntu:
~~~bash
curl --fail --silent --show-error https://advisor24.ir/health
curl --fail --silent --show-error -D - -o /dev/null https://advisor24.ir/miniapp/links
curl --fail --silent --show-error -D - -o /dev/null https://advisor24.ir/static/js/miniapp.js
~~~
/health is not a worker/DB probe. Use preflight read-only DB validation and
authenticated management bot status/job views. Investigate per-bot last-successful
poll time, connection errors, publishing ledger/uncertain deliveries and job
state through existing management services. Never retry an uncertain send blindly.

Journald separates instance logs. App logging sanitizes credentials; still review
privately before sharing. Nginx examples disable access logs because launch query
parameters are credentials; Uvicorn access logging is disabled in web_server.py.
Do not enable request-body/cookie/initData logging. Do not paste raw DB exceptions.

Runtime allowlists/disabled IDs use BOT_RUNTIME_ALLOWED_IDS and
BOT_RUNTIME_DISABLED_IDS in each protected environment. Tenant desired state,
subscription and feature eligibility still apply. Review/restart worker after
config changes; do not blanket-enable customer publishing. The optional central
reporter has its own update polling and requires separate verified token ownership.

Backups: follow [database-migration](database-migration.md), restrict permissions,
test restores and set retention outside the app. Restart loops: stop worker,
check DB/lock connectivity and ownership, fix the cause, then restart once.
