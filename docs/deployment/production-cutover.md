# Controlled production cutover
No deploy, DNS change, real Bale send, production migration or enrollment was
performed. Production topology, bot inventory and data preservation are
UNVERIFIED until the operator completes the following review.

1. Record all current hosts, central/external tenants, Bale identities, desired
states, subscriptions, publishing schedules/ledger and optional reporter token.
Preserve production secrets and API source settings. Merge
[production template](../../deploy/production.env.example) into the inventoried
configuration; do not replace it wholesale. Preserve authorized dry-run policy.
2. Approve a maintenance window and a rollback owner. Back up and rehearse using
[database-migration](database-migration.md). Deploy no code until schema matches.
3. Prepare /opt/advisor24/production/{releases,shared,.venv} and
/etc/advisor24/production.env analogously to [staging](staging-setup.md), with
production data/keys and port 8080. Preserve runtime_data/config.json per bot,
private media, catalogs, receipts and legacy persistent files. A new release must
link stable storage; never copy development SQLite over production.
4. Stop old workers/pollers on EVERY host, including Windows and optional reporter.
Disable their actual restart tasks/services. Do not kill all Python indiscriminately.
The following inventory excludes command lines (which may contain secrets).

Windows:
~~~powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\.exe$' } | Select-Object ProcessId,ParentProcessId,ExecutablePath
Get-ScheduledTask | Where-Object { $_.TaskName -match 'advisor|melketabriz' } | Select-Object TaskName,State
Stop-Process -Id $ReviewedWorkerPid
Wait-Process -Id $ReviewedWorkerPid -ErrorAction SilentlyContinue
~~~
After graceful stop, verify every reviewed child PID is gone and disable the
specific reviewed scheduled task. Set $ReviewedWorkerPid from private inventory.
Never start Ubuntu before Windows pollers and children are confirmed stopped.

Ubuntu inventory and old-service stop (use only services actually inventoried):
~~~bash
ps -eo pid,ppid,comm
sudo systemctl list-units 'advisor24*'
sudo systemctl stop advisor24-worker.service advisor24-reporter.service
sudo systemctl disable advisor24-worker.service advisor24-reporter.service
sudo systemctl stop advisor24-link-refresh.timer
~~~
PostgreSQL locks cannot coordinate old SQLite hosts or different PG databases.
Prepare a fresh versioned, operator-reviewed [evidence file](../../deploy/cutover-evidence.example.json).
The release controller may refresh only its read-only automated section; it
must not create or extend the human attestations.
5. Install the instance templates; ensure legacy and new units never overlap.
After backup/migration/enrollment approval, switch to the reviewed release:
~~~bash
sudo ln -s /opt/advisor24/production/releases/REVIEWED_RELEASE /opt/advisor24/production/current.next
sudo mv -Tf /opt/advisor24/production/current.next /opt/advisor24/production/current
sudo systemctl daemon-reload
sudo systemctl start advisor24-web@production
~~~
Install [production Nginx](../../deploy/nginx/advisor24.conf.example) only after
advisor24.ir/www DNS and operator-provided certificate cover their names.
~~~bash
getent ahosts advisor24.ir
getent ahosts www.advisor24.ir
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl start advisor24-worker@production
~~~
Do not enable any reporter/analytics/refresh process without separate ownership
review. Run preflight as the service account using both env files and release
roots (see [preflight-report](preflight-report.md)); authenticated Bale testing
and approval are needed before setting evidence fields true.
6. Confirm each approved bot runs once, expected jobs retain their states, existing
tenants/subscriptions/identities match the backup, owner and delegated access stay
scoped, and Super Admin access is audited. Observe connection failures/restart
loops and scheduled deliveries. Only then enable reboot persistence:
~~~bash
sudo systemctl enable advisor24-web@production advisor24-worker@production
~~~
If checks fail, stop workers and use [rollback](rollback.md). Legacy
[deploy.sh](../../deploy/deploy.sh) and [rollback.sh](../../deploy/rollback.sh)
are deliberately blocked because they bypass this reviewed workflow.
