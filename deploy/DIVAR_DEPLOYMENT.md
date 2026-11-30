# Divar Collector — Production Deployment & Controlled Activation (Phase E)

This runbook deploys the Divar collector admin panel (Phases A–D) to the
Advisor24 production host. Production is **Linux + PostgreSQL + systemd + Nginx**
and is identified by `release-manifest.json`; the deployment is performed on that
host by an operator. The development workstation (Windows + SQLite) is used only
to prepare and verify artifacts.

> Hard safety rules (enforced by code, not just process):
> * The collector is disabled by default (`DIVAR_COLLECTOR_ENABLED` defaults to
>   `0`) and live fetching is separately gated (`DIVAR_COLLECTOR_LIVE_FETCH`
>   defaults to `0`). No live Divar request can start from a default install.
> * The panel feature flag defaults to **off**; job creation is rejected until an
>   admin explicitly enables it in `/admin/divar/settings`.
> * Source-access restrictions (401/403/429/CAPTCHA) stop a job with no retry or
>   circumvention. There is no UI control to bypass them.
> * Migrations are additive and append-only; destructive SQL is rejected by the
>   runner. Rollback never deletes production data.

---

## Step 1 — Pre-deployment audit (done on the workstation, repeated on host)

- Changed files are committed on branch `v2` (release `db6e287`).
- Admin surface: **9 pages** = 7 sidebar items (dashboard, searches, jobs, posts,
  observations, errors, settings) **+ 2 detail pages** (job detail, post detail).
  The "7 vs 9" discrepancy is the 7 nav entries vs 9 page templates; both are
  present and routed.
- All four smoke suites pass (A 13, B 25, C 17, D 16 = 71).
- Migration `20261129_0002_divar_collector_admin.sql` passes the additive
  validator; sha256 `73a1af3345b9b626894a8ff6fde5dc7407f6a43445bceed5f7100037c0d82e3d`.
- Worker defaults to disabled; no automatic live crawling (see policy.py).

On the host, re-run the read-only checks (never prints secrets):

```bash
cd /opt/advisor24/current
python deploy/migrate.py --plan --env-file /opt/advisor24/.env   # shows pending/changed, no writes
python scripts/deployment_preflight.py --env-file /opt/advisor24/.env --machine-only
```

## Step 2 — Backup (PostgreSQL, on host) — REQUIRED before any change

`deploy/deploy.sh` records the previous release and takes a `pg_dump`. To take a
standalone verified backup:

```bash
set -Eeuo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); BK=/var/backups/advisor24/$TS; mkdir -p "$BK"
set -a; source /opt/advisor24/.env; set +a
PG_URL=${DATABASE_URL/postgresql+psycopg:/postgresql:}
pg_dump --format=custom --file="$BK/postgresql.dump" "$PG_URL"
# integrity check (non-zero exit aborts):
pg_restore --list "$BK/postgresql.dump" >/dev/null
echo "backup=$BK verified=ok"
```

Record `git rev-parse HEAD` (release) and the migration ledger
(`SELECT version FROM advisor24_schema_migrations ORDER BY version;`) into `$BK`.
**Do not proceed if `pg_restore --list` fails.**

## Step 3 — Migration (additive Phase D only)

```bash
cd /opt/advisor24/current
python deploy/migrate.py --plan  --env-file /opt/advisor24/.env   # expect pending: ...0002_divar_collector_admin.sql
python deploy/migrate.py --apply --env-file /opt/advisor24/.env --approval "<ticket-ref>"
```

Verify: `divar_searches` and `divar_settings` exist,
`divar_crawl_jobs.search_id` exists and is nullable, and pre-existing rows are
unchanged (the migration only adds). Re-running `--apply` is a no-op (ledger +
`IF NOT EXISTS`).

## Step 4 — Deploy admin panel

```bash
sudo bash deploy/deploy.sh        # switches the `current` symlink, restarts web, health-checks
```

Verify: superadmin login; `/admin/divar` and the 7 nav pages + 2 detail pages;
JSON APIs under `/api/admin/divar/*`; CSRF on mutations; audit rows in
`admin_audits`; pagination/filtering on posts/jobs/observations/errors.

## Step 5 — Worker service (installed, NOT enabled)

```bash
sudo cp deploy/advisor24-divar-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
# Intentionally do NOT `systemctl enable --now` yet.
systemctl status advisor24-divar-worker.service   # expect: loaded, inactive (dead)
```

The unit runs `divar_worker.py --loop` with graceful SIGTERM (checkpoint then
exit within `TimeoutStopSec=45`), `Restart=on-failure`, journal logging, and
memory/CPU/task ceilings. Activation is a separate, explicitly approved step.

## Step 6 — Controlled production smoke tests (no live Divar)

With the feature flag **off** (default): dashboard loads; create a search; a job
create attempt is rejected (403) until the flag is enabled; posts/observations/
errors/settings pages load; settings persist; worker makes no outbound request
(it is not running). The D suite (`scripts/smoke_divar_collector_phase_d.py`)
is the offline automation of these checks.

## Step 7 — Rollback (never deletes data)

- **Application:** `sudo bash deploy/rollback-release.sh` (re-points `current` to
  the previous release recorded at deploy time; health-checks web).
- **Migration:** additive and forward-compatible; leave the new tables/column in
  place (harmless to the previous release). A destructive DB rollback is never
  automatic — if ever required, restore the Step 2 dump into an **isolated**
  rehearsal DB first (see `deploy/migrations/README.md`).
- **Worker:** `sudo systemctl disable --now advisor24-divar-worker.service`
  (it was never enabled) and remove the unit file.
- **Configuration:** revert the `.env`/settings change; the feature flag is data
  in `divar_settings` and can be set back to `0` from the panel.

## Step 8 — Activation (separate approval, OUT OF SCOPE for Phase E)

Only after explicit approval: set the feature flag to on in the panel, and set
`DIVAR_COLLECTOR_ENABLED=1` (and only if separately approved,
`DIVAR_COLLECTOR_LIVE_FETCH=1`) in the environment, then
`systemctl enable --now advisor24-divar-worker.service`. **Phase E stops before
this step.**

---

## Limited live acceptance test (operator, on the Iran host only)

Run only after backup verified, migration applied, panel reachable, and the
operator approves live fetch. This is a single, tightly bounded job — **not** a
broad crawl.

1. Define one saved search in `/admin/divar/searches`:
   one city + one area (`query_text`), category `buy-apartment`.
2. Enable the feature flag in `/admin/divar/settings` (temporary).
3. Set the job limits to the minimum: `max_pages=1`, `max_posts=5`,
   `detail_fetch_enabled=off`. In the environment keep
   `DIVAR_COLLECTOR_LIVE_FETCH=1` and `DIVAR_COLLECTOR_BROWSER` unset/`0`
   (no browser automation), and do **not** configure any proxy rotation.
4. Create one job from that search and run the worker for only that job:
   ```bash
   sudo systemctl start advisor24-divar-worker.service
   # watch one cycle; it exits/loops per unit. Stop as soon as the job finishes:
   sudo systemctl stop advisor24-divar-worker.service
   ```
5. **Stop immediately** if any response is 401/403/429 or a CAPTCHA/challenge is
   detected — the collector records `BLOCKED_BY_SOURCE` and does not retry or
   circumvent. Do not change IP, headers, or add proxies to get around it.
6. Record the real outcome from the panel/DB: fetch result, cards seen, post
   source ids, titles, and extracted fields (price/area/rooms). Confirm the
   Parser/Normalizer output on the real cards.
7. After the test: stop the worker (step 4) and turn the feature flag **off**
   again in `/admin/divar/settings`. Leave `DIVAR_COLLECTOR_LIVE_FETCH` unset so
   no further live fetch can occur.

No test data is written to any other module's operational tables; the collector
uses its own isolated schema only.