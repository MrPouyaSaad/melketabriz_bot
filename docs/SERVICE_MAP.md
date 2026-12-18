# Advisor24 Service Map

This map comes from the production systemd units in `deploy/`, the entry-point
scripts in the repository root, and the local runner `run-local.ps1`.

## Production services (systemd units)

| Unit | Entry point | Port / mode | Database | Notes |
|---|---|---|---|---|
| `advisor24-web.service` | `web_server.py` -> `apps.web.main:app` | `WEB_PORT` (default 8080, host `WEB_HOST`) | `DATABASE_URL` + `AI_CHAT_DB_PATH` | Main platform: admin panel, AI Chat routes, central CRM routes, org routes, `/health` |
| `advisor24-web@<env>.service` | `web_server.py` | per-env port | per-env env file | Environment-specific web (e.g. production/staging) |
| `advisor24-worker.service` | `worker.py` | background | `DATABASE_URL` | Runtime supervisor: owns centrally managed bot processes and publishing scheduler |
| `advisor24-worker@<env>.service` | `worker.py` | background | per-env | Environment-specific supervisor |
| `advisor24-reporter.service` | `reporter_worker.py` | Bale polling | `DATABASE_URL` | Platform-level central reporter bot polling |
| `advisor24-reporter@<env>.service` | `ai_chat_reporter_worker.py` | Bale polling | per-env | Dedicated AI Chat reporter bot polling |
| `advisor24-ai-chat-visit@<env>.service` | `python -m ai_chat.core.ai_chat_visit_worker` | background | per-env | Delivers AI Chat visit reports to the reporter/CRM queues |
| `advisor24-ai-chat-reporter@<env>.service` | `ai_chat_reporter_worker.py` | Bale polling | per-env | Dedicated AI Chat reporter for an environment |
| `advisor24-ai-chat-crm@<panel>.service` | `deploy/run_ai_chat_crm_panel.py <manager\|advisor\|superadmin>` | `AI_CHAT_CRM_PANEL_PORT` (8000-8999) | `DATABASE_URL` | One AI Chat CRM panel per unit instance (`manager`, `advisor`, `superadmin`) |
| `advisor24-analytics.service` | `analytics_worker.py` | background (optional) | `DATABASE_URL` | Independent analytics worker |
| `advisor24-divar-worker.service` | `divar_worker.py --loop` | background, disabled by default | `DATABASE_URL` | Divar collector; live fetch requires explicit env flags |
| `advisor24-link-refresh.service` + `.timer` | `scripts/refresh_search_link_cache.py` | oneshot every minute (timer) | `DATABASE_URL` | Saved-link cache refresh check |
| `advisor24-customer-relations-mcp.service` | `python -m scripts.org_remote_mcp --customer-relations-plugin ... --port 18084` | HTTPS 18084 | per-env | Customer Relations MCP bridge |

## Local services started by `run-local.ps1`

| Local label | Command | Port | Health check | Dependencies |
|---|---|---|---|---|
| Main Web | `python web_server.py` | `WEB_PORT` 8080 | `GET /health` returns `{"ok": true, "service": "web"}` | Local platform SQLite + AI Chat SQLite |
| AI Chat | `python -m uvicorn ai_chat.web.ai_chat_app:app --host 127.0.0.1 --port 8081` | `AI_CHAT_LOCAL_PORT` 8081 | `GET /ai-chat` -> 200 | `AI_CHAT_DB_PATH` (local SQLite), central schema tables |
| CRM Superadmin | `python deploy/run_ai_chat_crm_panel.py superadmin` | `CRM_SUPERADMIN_PORT` 8087 | `GET /` -> login page 200 | `DATABASE_URL` (local SQLite), CRM accounts |
| CRM Manager | `python deploy/run_ai_chat_crm_panel.py manager` | `CRM_MANAGER_PORT` 8085 | `GET /` -> login page 200 | same |
| CRM Advisor | `python deploy/run_ai_chat_crm_panel.py advisor` | `CRM_ADVISOR_PORT` 8086 | `GET /` -> login page 200 | same |
| Background Worker | `python worker.py` | process | stays alive; supervisor lock in local DB | local platform SQLite |
| Reporter | `python -m scripts.local_reporter_mock` | process | stays alive and logs `LOCAL MOCK` | local SQLite, all real tokens empty |

Local-only intentional differences from production:

- Reporter processes do not poll Bale/Telegram; a mock runner imports the real
  reporter modules and keeps the service alive with real tokens disabled.
- External AI/search API calls are disabled (`ADVISOR24_CENTRAL_AI_ENABLED=0`,
  API keys cleared, scripted AI Chat flow enabled).
- Link refresh timer, analytics worker, Divar worker and Customer Relations MCP
  are not started locally because they need production/scheduled credentials or
  external services. Their code stays in the repository and can be run manually.

## Feature areas and where they live

| Area | Main code |
|---|---|
| AI Chat (public, central customer, campaigns, story access) | `ai_chat/web/ai_chat_routes.py`, `ai_chat/web/ai_chat_app.py`, `apps/web/central_customer_routes.py`, `core/central_customer.py`, `ai_chat/core/ai_chat_store.py`, `ai_chat/core/ai_chat_schema.py` |
| AI Chat CRM panels (superadmin / manager / advisor) | `ai_chat/web/ai_chat_crm_auth_app.py`, `ai_chat/core/ai_chat_crm_auth.py`, `ai_chat/core/ai_chat_crm_accounts.py`, `ai_chat/core/ai_chat_crm_authorization.py`, `ai_chat/core/ai_chat_crm_data.py`, `ai_chat/core/ai_chat_crm_campaigns.py`, `ai_chat/core/ai_chat_crm_advisors.py` |
| Main platform web + admin | `apps/web/main.py`, `core/models.py`, `core/db.py`, `core/security.py` |
| Bots (Bale/Telegram) | `bot/`, `main_bale_v5.py`, `run.py`, `worker.py`, `core/runtime.py` |
| Reporter bots and visit reporting | `reporter_worker.py`, `ai_chat_reporter_worker.py`, `bot/reporter_handler.py`, `core/reporter.py`, `core/org_reporting.py`, `ai_chat/core/ai_chat_visit_worker.py`, `ai_chat/core/ai_chat_crm_reporter.py` |
| Story access | `ai_chat/core/ai_chat_story*` / story access routes and migrations under `ai_chat/core/ai_chat_migrations/` and `ai_chat/web/ai_chat_routes.py` |
| Campaigns | `ai_chat/core/ai_chat_crm_campaigns.py`, `ai_chat/core/ai_chat_schema.py` (`20261216_0002_ai_chat_crm_campaigns.sql`), AI Chat `?c=` campaign entry |
| Publishing and catalogs | `core/publishing*`, `apps/web/publishing_routes.py`, `catalog_routes.py`, `apps/web/templates/` |
| Deployment and release | `deploy/`, `scripts/build_release.ps1`, `scripts/publish.ps1`, `deploy/release.py` |
| Local development | `run-local.ps1`, `.env.local.example`, `scripts/local_seed.py`, `scripts/local_reporter_mock.py`, `scripts/local_smoke_test.py` |

## Database requirements

- Production: PostgreSQL via `DATABASE_URL=postgresql+psycopg://...`;
  additive migrations in `deploy/migrations/` applied by `deploy/migrate.py`.
- AI Chat data: SQLite-compatible store at `AI_CHAT_DB_PATH`, with schema
  migrations in `ai_chat/core/ai_chat_schema.py` and SQL files in `ai_chat/core/ai_chat_migrations/`.
- Local development: two SQLite files under `runtime_data/local_dev/`
  (`platform.local.db`, `ai_chat.sqlite3`).
