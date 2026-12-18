# Advisor24 Local Development (Windows)

This guide explains how to run the whole Advisor24 stack on a Windows machine
with one command, fully isolated from production.

See [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) for the repository layout and
[SERVICE_MAP.md](SERVICE_MAP.md) for service entry points.

## One-command start

Open PowerShell in the repository root and run:

```powershell
.\run-local.ps1
```

On the first run the script:

1. Finds Python 3.11+ (or creates `.venv` with the system Python).
2. Installs missing dependencies from `requirements.txt` and `requirements-ai-chat.txt`.
3. Copies `.env.local.example` to `.env.local` and fills in fresh local-only secrets.
4. Creates local SQLite databases under `runtime_data\local_dev\`.
5. Runs the local platform schema + AI Chat schema migration + local test seed.
6. Starts every local service as a separate process with its own log file.
7. Waits for HTTP health checks on all services.
8. Runs local smoke tests (imports, DB, schema, accounts, HTTP health, visit-confirm regression).
9. Prints the URL of every panel and the local test accounts.

Stop everything with `Ctrl+C` in the same window. The script stops only the
processes it started itself.

Options:

```powershell
.\run-local.ps1 -SkipSmoke   # start services without smoke tests
```

## Local services and URLs

| Service | URL | Entry point |
|---|---|---|
| Main Web / Admin panel | http://127.0.0.1:8080 | `web_server.py` |
| AI Chat (also served by Main Web) | http://127.0.0.1:8081/ai-chat | `ai_chat.web.ai_chat_app:app` |
| AI Chat CRM Superadmin | http://localhost:8087 | `deploy/run_ai_chat_crm_panel.py superadmin` |
| AI Chat CRM Manager | http://localhost:8085 | `deploy/run_ai_chat_crm_panel.py manager` |
| AI Chat CRM Advisor | http://localhost:8086 | `deploy/run_ai_chat_crm_panel.py advisor` |
| Background Worker | process only | `worker.py` |
| Reporter (local mock) | process only | `scripts/local_reporter_mock.py` |

Ports come from real project configuration:

- `8080` is the `WEB_PORT` default in `core/settings.py`.
- `8085 / 8086 / 8087` are the Manager / Advisor / Superadmin ports used by
  `scripts/run_ai_chat_crm_local.py`.
- `8081` is the local-only isolated AI Chat port, set in `.env.local`.

You can change any port in `.env.local` (`WEB_PORT`, `AI_CHAT_LOCAL_PORT`,
`CRM_MANAGER_PORT`, `CRM_ADVISOR_PORT`, `CRM_SUPERADMIN_PORT`).

## Local test accounts (fake data only)

Defined in `.env.local` (copied from `.env.local.example`):

| Panel | Username | Password |
|---|---|---|
| Platform admin (`/login`) | `localadmin` | `LocalOwnerPass123!` |
| CRM Superadmin | `superadmin` | `SuperAdminLocal1x` |
| CRM Manager | `manager1` | `ManagerLocal1x` |
| CRM Advisor | `advisor1` | `AdvisorLocal1x` |

These accounts exist only in the local SQLite database.

## Isolation from production

`run-local.ps1` enforces isolation for every service it starts:

- `DATABASE_URL` is overwritten with `sqlite:///.../runtime_data/local_dev/platform.local.db`.
- `AI_CHAT_DB_PATH` is overwritten with `.../runtime_data/local_dev/ai_chat.sqlite3`.
- `BOT_ENVIRONMENT=test` and `ADVISOR24_LOCAL_MINIAPP_MOCKS=1`.
- `ADVISOR24_PUBLISHING_DRY_RUN=1` and `ADVISOR24_CENTRAL_AI_ENABLED=0`.
- All real messaging tokens (`BALE_TOKEN`, `TELEGRAM_BOT_TOKEN`,
  `AI_CHAT_CRM_BALE_BOT_TOKEN`, `AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN`) and
  AI/search API keys are cleared in the child process environment.
- `.env` in the repository is never used by the local runner (the runner sets
  explicit process environment variables; `python-dotenv` does not override them).
- The reporter worker is replaced by the local mock and does not poll Bale/Telegram.

The seed scripts refuse to run if the database URL is not a local SQLite URL.
The local SQLite files live in `runtime_data/`, which is git-ignored.

## Environment variables

`.env.local.example` documents every local setting:

- Runtime mode, database directory, web host/port, local ports.
- Local secrets (generated on first run by `run-local.ps1`).
- Disabled external tokens.
- AI Chat feature flags (scripted flow on, model calls off).
- Local CRM panel origins.
- Local seed account credentials.

Do not put real production secrets in `.env.local`.

## Images and static assets

Images are in `assets/images/`. The web apps still serve the same URLs:

- `/static/media/...` and `/static/pwa/...` from `assets/images/web/`
- `/panel-assets/<panel>/logo.png` and `/panel-assets/<panel>/icons/...` from
  `assets/images/panels/`

CSS, JS, fonts, manifests and HTML remain in `apps/web/static/`,
`ai_chat/web/static/`, `ai_chat/web/templates/` and `ai_chat/panels/`.

## Logs

Each service writes to its own log files:

```text
runtime_data\local_dev\logs\
  web.out.log / web.err.log
  ai_chat.out.log / ai_chat.err.log
  crm_manager.out.log / crm_manager.err.log
  crm_advisor.out.log / crm_advisor.err.log
  crm_superadmin.out.log / crm_superadmin.err.log
  worker.out.log / worker.err.log
  reporter_mock.out.log / reporter_mock.err.log
```

Watch logs live in another PowerShell window:

```powershell
Get-Content .\runtime_data\local_dev\logs\web.err.log -Wait -Tail 50
```

## Database and migrations

- Platform schema: created/updated by `core.db.init_db()` (`core/models.py`)
  when `ADVISOR24_AUTO_SCHEMA=1`.
- AI Chat schema: `ai_chat/core/ai_chat_schema.py` migrations (applied by
  `scripts/local_seed.py` on every start, idempotent).
- Local SQLite upgrade helper: `scripts/migrate_local_sqlite.py`.
- Production PostgreSQL migrations live in `deploy/migrations/` and are applied
  by `deploy/migrate.py` only on the server. They are not run locally.

To reset the local environment, stop the script and delete:

```powershell
Remove-Item -Recurse -Force .\runtime_data\local_dev
```

Then run `.\run-local.ps1` again. `.env.local` can stay.

## Running tests

```powershell
# Full local smoke suite (needs the local services running)
.\run-local.ps1
```

The runner executes `python -m scripts.local_smoke_test`, which covers:

- SQLite isolation checks and disabled external tokens
- Core module imports
- Platform DB connection + local admin seed
- AI Chat central schema tables
- Local CRM accounts and password verification
- HTTP 200 on Main Web, AI Chat, and all three CRM panels
- Visit-confirmation regression tests (`scripts/test_visit_confirm_fix.py`)

Focused tests can also be run directly with the local environment variables
(see `run-local.ps1`), for example:

```powershell
$env:BOT_ENVIRONMENT='test'
.\.venv\Scripts\python.exe -m scripts.test_visit_confirm_fix
```

Always keep tests pointed at a local SQLite path or a temporary directory.

## Manual stop

- Press `Ctrl+C` in the `run-local.ps1` window. The script stops every process
  it started.
- If the window was closed forcefully, find and stop leftover local processes:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'melketabriz_bot-integrated' -and $_.Name -match 'python' } |
  Select-Object ProcessId, CommandLine
```

Stop only the PIDs that belong to the local run.
