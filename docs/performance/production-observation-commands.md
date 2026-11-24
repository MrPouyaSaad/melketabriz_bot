# Advisor24 production observation commands

These are **future operator commands**, not a record of production measurements. Run them only on an inventoried Advisor24 Ubuntu host, with the operator's normal read access. They do not change services, files, database rows, DNS, or bot state, and they do not send Bale messages. Use a short, agreed observation window and keep results in a private operations record. Record the UTC time, host, current release, and whether the observation was before or after a reviewed change.

The current instance layout is `/opt/advisor24/production/current`, with `advisor24-web@production` and `advisor24-worker@production`. The legacy `/opt/advisor24/current` layout and uninstanced units are not the deployment target. Confirm actual service ownership and any optional reporter, analytics, or refresh process through the inventory before interpreting results. See [production cutover](../deployment/production-cutover.md) and [operations](../deployment/operations-runbook.md).

## Release and service state

```bash
date -u '+%Y-%m-%dT%H:%M:%SZ'
readlink -f /opt/advisor24/production/current
systemctl is-active advisor24-web@production advisor24-worker@production
systemctl show advisor24-web@production advisor24-worker@production \
  -p Id -p ActiveState -p SubState -p MainPID -p NRestarts -p ActiveEnterTimestamp \
  -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent --no-pager
systemctl list-units --all 'advisor24*' --no-pager --plain
ps -eo pid,ppid,comm,%cpu,%mem --sort=-%cpu | head -n 25
```

`systemctl show` deliberately names properties that do not reveal environment files or command lines. CPU and memory accounting may be unavailable or cumulative; compare them over a stated interval and do not treat one sample as request latency. The process listing contains names and resource use only. Review unexpected legacy/duplicate units with the cutover owner; do not stop anything as part of observation.

## Host pressure and local web probe

```bash
uptime
free -h
df -h /opt/advisor24/production /var/log
vmstat 1 5
curl --silent --show-error --output /dev/null \
  --connect-timeout 2 --max-time 5 \
  --write-out 'health_http=%{http_code} total_seconds=%{time_total}\n' \
  http://127.0.0.1:8080/health
```

Run the curl probe only against this fixed, unauthenticated local path. It discards the response body and prints just status and elapsed time. A successful `/health` response proves that the web route responded; its implementation does **not** query the database, verify worker ownership, or prove Bale delivery. The five `vmstat` samples are a small passive sample, not a load test. Do not substitute a Mini App launch URL, panel link, tokenized route, customer URL, or a request with cookies.

## Optional PostgreSQL aggregate counters

Only if the DBA already provisioned a protected libpq service entry and read access for this operator, take two samples separated by the agreed interval. `PGSERVICE=advisor24-production` is an operator-provisioned name, not a credential. The query returns aggregate counts only; it reads no SQL text, user rows, message bodies, or token columns.

```bash
PGSERVICE=advisor24-production psql -X -A -t -v ON_ERROR_STOP=1 \
  -c 'SELECT numbackends, xact_commit, xact_rollback, blks_read, blks_hit, deadlocks FROM pg_stat_database WHERE datname = current_database()'
```

Compute counter differences over the recorded interval. Cumulative counters can reset on database restart; do not infer latency or per-bot behavior from them. If the service entry or permission is absent, mark this check unavailable rather than falling back to a database URL on the command line. Do not source or print `/etc/advisor24/production.env`.

## Recording and escalation

Record only timestamps, release path, unit states/restart counts, host resource totals, fixed-path health status/time, and approved aggregate DB counters. Compare the same checks before and after a change at similar load; note sample duration and any missing counters. A restart increase, inactive unit, growing pressure, health failure, or unexpected duplicate owner triggers the deployment hold/rollback decision in [safe deployment plan](safe-deployment-plan.md). For diagnosis requiring journals, traces, database rows, or authenticated pages, use a separate private review with data handling approval; these commands intentionally do not display secrets or messages.
