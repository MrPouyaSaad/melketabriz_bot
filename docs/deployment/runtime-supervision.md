# Runtime supervision contract

The web application queues runtime commands. One `worker.py` process owns bot
subprocesses and the publishing, reporter retry, and link refresh tasks. Do not
install an independent publishing scheduler. Each `bot.main` process owns its
token lock from before client creation through client shutdown. Startup validates
the prepared database. With `ADVISOR24_AUTO_SCHEMA=0`, startup does not normalize
tenant rows. Local `test` bootstrap with automatic schema enabled also runs the
existing tenant normalization after initialization.

## Configuration

| Variable | Contract |
| --- | --- |
| `BOT_ENVIRONMENT` | Required: `production`, `staging`, or `test`. Staging/test accept tenant rows marked `test` or `staging`; production accepts only `production`. |
| `BOT_RUNTIME_ALLOWED_IDS` | Comma-separated exact registry bot IDs. Required for staging/test; empty in production means all production bots are eligible. No bot is implicitly approved. |
| `BOT_RUNTIME_DISABLED_IDS` | Comma-separated exact bot IDs denied even if allowed. |
| `ADVISOR24_PUBLISHING_DRY_RUN` | Must explicitly be true (`1`, `true`, `yes`, `on`) in staging/test. False or missing aborts startup. |
| `ADVISOR24_AUTO_SCHEMA` | Must be `0` in production/staging. `init_db()` then performs the read-only schema validation supplied by `core/db.py`. Local `test` bootstrap can retain automatic schema creation. |
| `BOT_RUNTIME_ID` | Required for manual `bot.main` startup; exact tenant registry bot ID. Supervisor supplies it. |
| `BOT_TENANT_ENVIRONMENT` | Optional consistency assertion, never an authority. Supervisor supplies the row's environment; if set manually it must exactly match the registry row. Startup always checks the actual database environment. |
| `BOT_RUNTIME_TOKEN` | Secret injected into poller environment; never put it on a command line or in a lock file. Supervisor decrypts the registered token and supplies it. |
| `BOT_RUNTIME_LOCK_DIR` | SQLite OS-lock directory; defaults to the OS temporary directory's `advisor24-runtime-locks`. All local service accounts/releases that can poll the same token must share this directory. |

There is no runtime-root environment setting. The stable release `runtime_data`
directory/symlink is used; staging/test use its `staging`/`test` subdirectory.
Supervisor passes tenant-specific config, events, source config and cache paths
to children. Both manual and supervised pollers resolve `BOT_RUNTIME_ID` in the
database and compare the supplied/resolved token with the decrypted registered
token using `hmac.compare_digest` before acquiring a poller lock or creating a
Bale client. Missing rows, environment mismatch, absent/undecryptable credentials
and mismatched tokens fail closed without printing credentials. The existing
`run.py` -> `main_bale_v5.py` -> `bot.main` path inherits these checks; an
explicitly selected, registered test bot remains supported with its matching
`BOT_RUNTIME_TOKEN` (or legacy `BALE_TOKEN` fallback). No bot is auto-selected.
Manual pollers must explicitly supply their isolated paths
(`BOT_DATA_DIR`, `BOT_CONFIG_PATH`, `BOT_RUNTIME_EVENT_FILE`, `BOT_LOCK_FILE`,
`BOT_SOURCE_CONFIG_FILE`, `BOT_SHARE_CACHE_FILE`, `BOT_CACHE_CONTROL_FILE`,
`BOT_RESTART_FLAG`, `IMAGES_DIR`, and receipt storage) as appropriate. Never use
the production working directory/config for a manual staging experiment.

Production publishing, reporter retries and link refresh receive an explicit
set of eligible production bot IDs, including an empty set when none are
eligible. The corresponding services filter claims/recovery/attempts before
mutation. A mixed production/test registry does not disable production
publishing. Staging/test skips these three background tasks entirely, including
link preparation; it also suppresses activation notices. This is stricter than
dry-run publishing. It does not suppress ordinary interactive replies from an
approved test bot. Runtime commands for ineligible bots remain unclaimed.

## Locks and limitations

PostgreSQL uses a dedicated, non-pooled session with a session advisory lock.
Poller keys derive from SHA-256 of the exact token and do not include tenant ID,
release path, or environment. Supervisor has one fixed lock per database.
Connections remain open for the lifetime of ownership. Loss detected by the
ownership monitor or poll loop aborts the runtime; connections are never
silently replaced. Use direct PostgreSQL or session pooling, not transaction
pooling. Provide database connection/TCP timeouts appropriate to deployment.

**All hosts sharing a token must use the same PostgreSQL lock database.**
Separate staging/production databases cannot detect token reuse between them.
Before starting either environment, the operator must attest that token sets
are disjoint. This implementation does not add a separate global lock database.
SQLite provides local OS locks only, never cross-host protection. Its poller
lock keys collide across local SQLite database files when the lock directory is
shared. Keep that directory stable and never unlink live lock files.

The locks coordinate upgraded processes only. Stop legacy pollers before
cutover. Persisted PIDs are diagnostic information, not proof of ownership, and
are never adopted or killed. PostgreSQL failover/network partitions cannot
fence an already in-flight Bale HTTP request; detection also depends on TCP
timeouts and event loop progress. No live PostgreSQL or Bale verification was
performed for this change.

Poller errors use capped retry delay; supervisor process exits use capped
exponential restart backoff. Shutdown cancels background tasks, stops owned
children, waits ten seconds, then kills a child if necessary. On Windows,
`Popen.terminate()` is forceful; POSIX SIGTERM supports graceful poller cleanup.
Prefer systemd cgroup cleanup for orphan handling. A surviving orphan still
holds its token lock, preventing its replacement from polling concurrently.

## Manual staging startup preparation (do not run against live bots)

Both worker and manual poller entry points require explicit deployment settings.
Example PowerShell preparation for the already-approved registry ID `test_bot`:

```powershell
$env:BOT_ENVIRONMENT = 'staging'
$env:BOT_RUNTIME_ALLOWED_IDS = 'test_bot'
$env:BOT_RUNTIME_DISABLED_IDS = ''
$env:ADVISOR24_PUBLISHING_DRY_RUN = 'true'
$env:ADVISOR24_AUTO_SCHEMA = '0'
# Provision isolated DATABASE_URL, encryption keys and runtime_data first.
# Worker command, only after operator cutover approval:
# & .venv/Scripts/python.exe -B worker.py

# Manual bot-only startup additionally requires the matching secret and paths:
$env:BOT_RUNTIME_ID = 'test_bot'
$env:BOT_TENANT_ENVIRONMENT = 'test'
# Inject BOT_RUNTIME_TOKEN securely and set the isolated paths listed above.
# & .venv/Scripts/python.exe -B -m bot.main
```

Do not run the worker and a manual poller for the same token during cutover.
The new lock rejects the duplicate; it does not terminate the existing owner.
Linux service configuration uses the same variables and runs
`.venv/bin/python -B worker.py` from the prepared release directory.

## Read-only preflight evidence

Both web and worker use the same environment-specific database, encryption key,
session secret and prepared schema. For the staging service environment use:

```dotenv
BOT_ENVIRONMENT=staging
BOT_RUNTIME_ALLOWED_IDS=test_bot
BOT_RUNTIME_DISABLED_IDS=
ADVISOR24_PUBLISHING_DRY_RUN=true
ADVISOR24_AUTO_SCHEMA=0
ADVISOR24_LOCAL_MINIAPP_MOCKS=0
```

`test_bot` is an example only: substitute the explicitly operator-approved
registry IDs. Provision `DATABASE_URL`, `TOKEN_ENCRYPTION_KEY`, `APP_SECRET_KEY`,
`APP_BASE_URL`, `MINIAPP_BASE_URL` and storage independently for staging. Do not
set `BOT_RUNTIME_ID`, `BOT_TENANT_ENVIRONMENT` or `BOT_RUNTIME_TOKEN` globally on
the worker service; the supervisor supplies them per child. No extra PostgreSQL
lock configuration or lock schema is required. `BOT_RUNTIME_LOCK_DIR` is only
for SQLite local locks. There is no independent scheduler service or switch.

Preflight can inspect without launching runtimes:

- Required schema tables/columns; tenant IDs, persisted environments, execution
  modes, verified identity mapping and desired states. Compare decrypted token
  fingerprints in memory for duplicates and cross-environment reuse; never
  print tokens or ciphertext. `validate_registered_poller(bot_id, token)` does
  a SELECT-only registry check against the configured process environment.
- Eligible IDs from `RuntimeSupervisor.eligible_bot_ids()` are policy-scoped,
  but constructing a supervisor creates its runtime directory. A strictly
  read-only preflight should instead SELECT tenant rows and call
  `check_bot_policy(row.bot_id, row.environment)` without constructing it.
- `supervisor_lock(engine).key` and `poller_lock(engine, token).key` compute
  deterministic signed 64-bit keys without acquiring locks. For each key,
  compute `unsigned = key & ((1 << 64) - 1)`, `high = unsigned >> 32`, and
  `low = unsigned & 0xffffffff`. Query with bound parameters:

```sql
SELECT pid, granted
FROM pg_locks
WHERE locktype = 'advisory'
  AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
  AND classid = CAST(:high AS oid)
  AND objid = CAST(:low AS oid)
  AND objsubid = 1;
```

Exactly one granted owner is expected for each running supervised resource;
none is expected before an approved startup. A snapshot is evidence of current
ownership, not proof about another database, an old unguarded process or future
ownership. Do not call `acquire()` as part of read-only preflight. SQLite lock
file presence/PID files are not proof of live ownership. Keep operator evidence
for `single_worker_and_scheduler`, `no_peer_pollers` and
`separate_bot_credentials`; the existing deployment preflight also requests
migration rehearsal and Bale CSP evidence. Never fabricate these attestations.

## Offline verification

```powershell
& .venv/Scripts/python.exe -B scripts/test_worker_supervision.py
```

The suite creates a fresh temporary SQLite database, mocks bot/worker lifecycle
and outbound clients, mocks PostgreSQL sessions, and starts only a standalone
lock-holder interpreter to verify OS-lock contention/crash release. It never
starts a real bot or worker. Existing customer databases are not initialized or
migrated. Full PostgreSQL cross-host/session-pooling verification remains an
operator acceptance test before deployment.
