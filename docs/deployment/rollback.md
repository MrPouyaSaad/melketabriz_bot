# Rollback without duplicate pollers
No rollback was executed. [legacy rollback](../../deploy/rollback.sh) is blocked:
its historical DB restore happened after services restarted.

Prefer code rollback while retaining compatible additive tables and audit
history. Do not drop platform registry tables or erase privileged-action history.
Revocation is a separate explicit registry action, not an accidental consequence
of restoring an older DB. Each release must retain a compatible environment and
Python environment/package manifest. Test old code against the new schema first.

Stop all writers FIRST:
~~~bash
sudo systemctl stop advisor24-worker@production advisor24-web@production
sudo systemctl stop advisor24-reporter.service advisor24-analytics.service
ps -eo pid,ppid,comm
~~~
Also stop actual scheduled refresh/maintenance jobs and verify children exited.
Confirm Windows stays stopped:
~~~powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\.exe$' } | Select-Object ProcessId,ParentProcessId,ExecutablePath
~~~
Code-only rollback, after schema compatibility approval:
~~~bash
sudo ln -s /opt/advisor24/production/releases/REVIEWED_PREVIOUS_RELEASE /opt/advisor24/production/current.next
sudo mv -Tf /opt/advisor24/production/current.next /opt/advisor24/production/current
~~~
Restore that release's reviewed dependency environment if incompatible; switching
only the symlink does not roll back a shared venv.

If data restore is approved, restore into a NEW isolated DB before any service
starts. Provision the candidate empty DB/owner through DBA-approved procedures;
PGSERVICE advisor24-recovery must point there, never at the live database:
~~~bash
PGSERVICE=advisor24-recovery pg_restore --no-owner --exit-on-error --single-transaction /var/backups/advisor24/reviewed-cutover/postgresql.dump
PGSERVICE=advisor24-recovery psql -X -v ON_ERROR_STOP=1 -c 'SELECT COUNT(*) FROM tenants; SELECT COUNT(*) FROM publishing_jobs; SELECT COUNT(*) FROM publishing_deliveries;'
sudoedit /etc/advisor24/production.env
~~~
Select the recovered DB explicitly and recover matching encryption/session keys,
receipt/catalog/media files and per-bot runtime state. Never blindly overwrite
shared files created after backup; reconcile under stop. Retain failed DB/dump
for investigation. A restore loses post-backup changes: reconcile delivery
ledger and uncertain in-flight sends before permitting publishing, or messages
could be sent twice. Revoke/reapprove affected sessions and privileges as needed.

Run read-only preflight against the selected DB/peer env; resolve blockers before:
~~~bash
sudo systemctl start advisor24-web@production
curl --fail --silent --show-error https://advisor24.ir/health
sudo systemctl start advisor24-worker@production
sudo systemctl is-active advisor24-web@production advisor24-worker@production
~~~
Keep old hosts stopped. For host rollback, stop/verify Ubuntu completely before
restarting the reviewed Windows worker with its original database/configuration.
Never allow both pollers to run concurrently.
