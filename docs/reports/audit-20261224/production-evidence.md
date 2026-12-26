# Production evidence for the 2026-12-24 audit (read-only investigation)

Window: 2026-12-24 09:12–09:17 UTC = 12:42–12:47 Tehran (the audit run).
Host: production (2.188.205.187), `advisor24-web@production.service` (uvicorn `apps.web.main:app`, single process, 127.0.0.1:8080).

## 1. Root cause of F01–F06 (502 responses)

nginx `/var/log/nginx/error.log` — every failed audit request is `connect() failed (111: Connection refused)` to `http://127.0.0.1:8080`:

```
09:15:04 [error] connect() failed (111: Connection refused) ... "POST /ai-chat/messages HTTP/1.1"
09:15:12 [error] connect() failed (111: Connection refused) ... "POST /ai-chat/messages HTTP/1.1"
09:15:18 [error] connect() failed (111: Connection refused) ... "GET /ai-chat/story/access/me HTTP/1.1"
09:15:31 [error] connect() failed (111: Connection refused) ... "POST /ai-chat/contact HTTP/1.1"
09:15:44 [error] connect() failed (111: Connection refused) ... "GET /ai-chat/campaigns HTTP/1.1"
09:15:49 [error] connect() failed (111: Connection refused) ... "GET /ai-chat/activity HTTP/1.1"
09:15:58 [error] connect() failed (111: Connection refused) ... "GET /health HTTP/1.1" (deploy health check)
09:16:00 [error] connect() failed (111: Connection refused) ... "GET /ai-chat/history HTTP/1.1"
09:16:01 [error] connect() failed (111: Connection refused) ... "GET /health HTTP/1.1"
```

systemd journal `advisor24-web@production`:

```
09:15:00 Stopping advisor24-web@production.service
09:15:01 Application shutdown complete / Finished server process [2578614]
09:15:01 Deactivated successfully / Stopped
09:15:56 Started advisor24-web@production.service
09:16:00 Started server process [2876921]
09:16:01 Application startup complete / Uvicorn running on http://127.0.0.1:8080
```

=> the upstream process was **not running for 61 seconds** (09:15:00–09:16:01 UTC = 12:45:00–12:46:01 Tehran). No endpoint-specific error occurred; the requests never reached Python.

Release job timeline (`/var/log/advisor24/release.log`, job `advisor24-20261224-124048-3940e9c30118-235d2fb72ff3`, started 09:11:58, `DEPLOY OK` 09:16:08):

```
09:13:34-09:14:15 stop ai-chat-crm manager/advisor/superadmin, reporter, visit (slow: each worker stop waits 30-45s)
09:15:00 stop advisor24-web@production.service
09:15:01 stop advisor24-reporter@production.service
09:15:32 postgres-backup
09:15:47 install units + daemon-reload
09:15:50 systemd-properties checks
09:15:56 start-web (+ start-reporter)
09:16:03 health checks pass
```

Code path: `deploy/release.py::_deploy_locked` (line ~1746) does:
`stop_units(config)` → `backup(config, previous, plan)` → `install_units(config, release)` → `atomic_switch(config, release)` → `start_and_verify(...)`.
For FEATURE_RELEASE (`ai_chat_crm`) there are no pending migrations and no full storage backup, yet the web service is stopped before the PostgreSQL backup and before unit installation, producing a ~56 s stop→start gap (plus ~5 s app boot).

Conclusion: F01–F06 are a **deployment-downtime incident** (release executed 12:40–12:46 Tehran, overlapping the audit), not defects of `/messages`, `/contact`, `/campaigns`, `/activity`, `/history`, `/story/access/me`. The audit's own caveat ("علت دقیق upstream بدون لاگ سرور اثبات نشده") is now resolved with server logs.

## 2. Secondary production defect found while reading logs

`advisor24-web@production` journal is flooded every second with:

```
[09:14:16] [SHARE] cache save failed: [Errno 13] Permission denied:
'/opt/advisor24/production/releases/advisor24-20261223-175557-a22d10664308/share_cache.json'
```

Cause: `bot/share_api.py` line 28 `_CACHE_FILE = Path(__file__).parent.parent / "share_cache.json"` resolves inside the release directory (read-only). `_load_cache()` / `_save_cache()` read `BOT_SHARE_CACHE_FILE` env, but production env does not set it (`core/runtime.py` sets it only for bot runtime data_dir). Every share-cache save fails and logs an ERROR to journal + DB log.

## 3. Related deploy observations

- `stop_units` stops workers sequentially; `ai-chat-reporter@production` and `ai-chat-visit@production` each take 30–45 s to stop (their stop happens before web stop, so it lengthens the deploy but not the outage).
- nginx config for `advisor24.ir` (`/etc/nginx/...`) has `location / { proxy_pass http://advisor24_web; proxy_read_timeout 90s; }` with a single upstream; when the upstream refuses connections nginx returns bare 502 HTML to API callers.
- `deploy/nginx/advisor24.conf.example` mirrors this.
- `release.py` is the deploy tool; release scope used for the audit-day deploy was `FEATURE_RELEASE --feature-module ai_chat_crm`.
