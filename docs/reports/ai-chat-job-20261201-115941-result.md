# Deployment job result: advisor24-20261201-115941-a2f49bf5e909

Status: **FAILED**, not activating. The existing job was followed using the requested publish command; no new job was created and no existing job was stopped or deleted.

- Candidate release: `advisor24-20261201-115941`.
- Job began: `2026-12-01T08:30:49.590001+00:00`.
- Job finished: `2026-12-01T08:33:36.107078+00:00` (12:03:36 Tehran).
- systemd: `failed/failed`, `MainPID=0`, `ExecMainStatus=2`, `Result=exit-code`.
- Controller registry: `state=failed`, `exit_code=2`, `health_verified=false`.
- Backup: `/var/backups/advisor24/20261201-083157`.
- Backup previous_release and current symlink both identify `/opt/advisor24/production/releases/advisor24-20261129-144236-divarctx`.

## Failure evidence

The candidate's deploy directory contains only `release.py`. The installed controller unconditionally calls `install_units`, which requires the systemd templates. The first required template is absent. Logs show backup completing and rollback starting without any `install-*` step or candidate service start. This establishes the missing-template failure path from the installed source and filesystem evidence. The final recorded error masks the original exception text and reports the subsequent rollback failure instead:

`deploy failed at ReleaseError; automatic rollback blocked/failed: health-refresh-timer failed with exit code 3; backup=/var/backups/advisor24/20261201-083157`

The feature scope is passed as function arguments, but service selection helpers read `RELEASE_SCOPE` and `FEATURE_MODULE` from the configuration. The observed job stopped web, worker, reporter and the refresh timer, despite being a feature release. This was performed by the pre-existing job, not by this follow-up.

During rollback, controller `start_and_verify(FULL_RELEASE)` checks that the refresh timer is active before reaching its later command to start that timer. Because stop_units previously stopped it, the health check returns systemctl exit code 3. The observed timer is enabled but `inactive/dead`. This explains why rollback completion was not verified even though the previous release and web service are restored.

## Actual post-job checks

- HTTPS `https://advisor24.ir/health`: **200**, body `{"ok":true,"service":"web","database":"configured"}`.
- HTTPS `https://advisor24.ir/ai-chat`: **404**.
- Web: `active/running`, MainPID 421373, zero reported restarts.
- Worker and reporter: `active/running`, zero reported restarts (read-only status check).
- Refresh timer: `inactive/dead`, enabled; no start/restart was issued in this follow-up.

The previous application release is active, but a completely healthy rollback cannot be claimed while the timer is inactive and the controller reports health_verified=false. Public AI Chat and Chabokan streaming cannot be tested through a route returning 404. No deployment success or working chat URL is claimed.

Only read-only SSH/status/log/HTTP commands were used on production during this follow-up. No controller fixes, service changes, retries, or new releases were executed. This local report records the result.
