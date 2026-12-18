# Advisor24 / ملک تبریز

Advisor24 is a multi-service platform: public AI Chat, AI Chat CRM panels
(superadmin, manager, advisor), Bale/Telegram bots, reporter services, platform
admin web, publishing/catalog tools and background workers.

## Run locally on Windows (one command)

```powershell
.\run-local.ps1
```

This creates/uses `.venv`, installs missing dependencies, prepares an isolated
local SQLite environment under `runtime_data\local_dev\`, starts every local
service, runs health checks and smoke tests, and prints all panel URLs and local
test accounts. Press `Ctrl+C` to stop all processes the script started.

Local URLs:

| Service | URL |
|---|---|
| Main web / admin | http://127.0.0.1:8080 |
| AI Chat | http://127.0.0.1:8081/ai-chat (also http://127.0.0.1:8080/ai-chat) |
| CRM Superadmin | http://localhost:8087 |
| CRM Manager | http://localhost:8085 |
| CRM Advisor | http://localhost:8086 |
| Reporter | LOCAL MOCK (process only) |

Local mode uses only fake test data and blocks real Bale/Telegram messages.
Details: [docs/LOCAL_DEVELOPMENT.md](docs/LOCAL_DEVELOPMENT.md).

## Repository layout

| Path | Purpose |
|---|---|
| `ai_chat/` | Complete AI Chat folder: `web/` app and static files, `core/` logic and migrations, `panels/` advisor/manager/superadmin panels |
| `apps/web/` | Main platform FastAPI app, routes, templates and static assets |
| `assets/images/` | Single central location for all repository images |
| `bot/`, `core/` | Bot handlers and shared domain logic |
| `scripts/` | Operational tools, migrations helpers, tests and local dev scripts |
| `deploy/` | systemd units, PostgreSQL migrations, nginx examples and release tooling |
| `docs/` | Guides, deployment/performance docs, historical reports and design references |
| `artifacts/` | Test fixtures and historical evidence (not needed to run services) |
| `runtime_data/` | Git-ignored local runtime data (databases, logs); never committed |

See [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the full
structure and rules.

## Documentation

- [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) - repository structure, image assets, imports, conventions
- [docs/LOCAL_DEVELOPMENT.md](docs/LOCAL_DEVELOPMENT.md) - local setup, ports, accounts, logs, tests
- [docs/SERVICE_MAP.md](docs/SERVICE_MAP.md) - production and local services, entry points, dependencies
- [docs/LOCAL_TROUBLESHOOTING.md](docs/LOCAL_TROUBLESHOOTING.md) - common local errors and fixes
- [docs/DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md) - database/migrations, tests, Git workflow

## Repository state

- Unified development branch: `dev/full-project-clean-unified`
- Production baseline commit: `e7ed22933e72484bcb314a8286993bfe024d7b5f`
  (release `advisor24-20261218-000346`; its extra uncommitted changes are
  captured in commit `ab7a0e1` on the reference branch)
- Backups of all refs, worktree patches and archived artifacts:
  `../recovery-backups/20261218-consolidation/`
- Pre-structure-cleanup backup:
  `../recovery-backups/20261218-structure-cleanup/`

## Database

- Production: PostgreSQL via `DATABASE_URL`; additive SQL migrations in
  `deploy/migrations/` applied by `deploy/migrate.py`.
- AI Chat data: SQLite-compatible store at `AI_CHAT_DB_PATH`.
- Local: SQLite files under `runtime_data/local_dev/` only.

## Production deployment (reference)

Production runs under `/opt/advisor24` with systemd units from `deploy/`
(`advisor24-web`, `advisor24-worker`, `advisor24-reporter`, AI Chat CRM panels,
visit worker). Build a clean release ZIP with:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
```

See `docs/deployment/` and `deploy/` for deploy and rollback steps.

## Legacy

`run.py` starts the legacy admin panel and legacy Bale polling loop
(`admin_server.py`, `main_bale_v5.py`). Do not run it in production. The new
platform entry point is `web_server.py` plus `worker.py`; see
[docs/SERVICE_MAP.md](docs/SERVICE_MAP.md).
