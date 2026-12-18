# Advisor24 Development Guide

## Repository structure

| Path | Purpose |
|---|---|
| `ai_chat/` | Complete AI Chat subsystem: `web/` apps, routes, templates and static files; `core/` logic and migrations; `panels/` advisor, manager and superadmin panels |
| `apps/web/` | Main platform FastAPI web application (`main.py`), routes, templates and static assets |
| `assets/images/` | Central location for all repository images (`web/`, `panels/`, `reference/`) |
| `core/` | Domain logic: DB models and engine (`db.py`, `models.py`), security, AI Chat store/schema/CRM/campaigns/story access, reporter, org, publishing, runtime supervisor, settings |
| `bot/` | Bale/Telegram bot handlers, flows, keyboards, reporter handler |
| `scripts/` | Operational tools, migrations helpers, smoke/regression tests, local dev scripts (`local_seed.py`, `local_reporter_mock.py`, `local_smoke_test.py`), release builders |
| `deploy/` | systemd units, PostgreSQL migrations (`deploy/migrations/`), nginx examples, env templates, panel runner, deploy/rollback scripts |
| `intelligence/`, `divar_collector/`, `property_mcp_impl/`, `property-publish-provider/`, `melketabriz-telegram-publisher/` | Supporting services/workers |
| `docs/` | Guides in the root; historical reports in `docs/reports/`; deployment in `docs/deployment/`; performance in `docs/performance/`; design in `docs/design/` |
| `artifacts/` | Test fixtures and historical generated evidence; not needed to run services |
| `runtime_data/` | Git-ignored runtime files; local dev DBs and logs live in `runtime_data/local_dev/` |
| Root `*.py` | Production entry points (`web_server.py`, `worker.py`, `run.py`, `reporter_worker.py`, `ai_chat_reporter_worker.py`, `divar_worker.py`, `analytics_worker.py`) plus legacy/platform tools |

The old one-off root helper scripts (`chk*.py`, `fix*.py`, `mcp*.sh`, probe
shell scripts, prototype HTML files and publisher ZIP archives) have been
removed. Add new operational tools under `scripts/` and tests under
`scripts/` (`test_*.py` or `smoke_*.py`).

See [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) for the detailed layout, image
asset rules and import conventions. See [SERVICE_MAP.md](SERVICE_MAP.md) for
service entry points.

## Environment

- Local instructions: `docs/LOCAL_DEVELOPMENT.md`
- Local config template: `.env.local.example` (copied to `.env.local` on first run)
- Production template: `.env.example` / `deploy/production.env.example`
- Never commit `.env`, `.env.local`, tokens, keys or databases. `.gitignore`
  blocks them.

## Database and migrations

- Platform models: `core/models.py`, `core/golden_models.py`.
  `core.db.init_db()` creates/validates the schema when `ADVISOR24_AUTO_SCHEMA=1`
  (local default); production deploy uses explicit validation.
- AI Chat store: SQLite-compatible at `AI_CHAT_DB_PATH`; migrations are defined
  in `ai_chat/core/ai_chat_schema.py` with SQL files in `ai_chat/core/ai_chat_migrations/`.
  Apply with `scripts/local_seed.py` (local) or the existing deploy flow.
- Production PostgreSQL migrations: `deploy/migrations/*.sql`, applied only by
  `deploy/migrate.py` on the server with explicit approval.
- Local-only SQLite schema sync: `scripts/migrate_local_sqlite.py`.
- Local DB path: `runtime_data/local_dev/` (git-ignored, separate from production).

## Images and static files

- Put every repository image under `assets/images/`.
- Public web image URLs stay `/static/media/...`, `/static/pwa/...` and
  `/panel-assets/<panel>/...`; the web apps map those URLs to `assets/images/`.
- CSS, JS, fonts, manifests and HTML stay in `apps/web/static/`,
  `ai_chat/web/static/`, `ai_chat/web/templates/` and `ai_chat/panels/`.
- If a scoped feature release needs an image, add its new path to
  `deploy/release.py` and `scripts/build_release.ps1`.

## Adding a feature

1. Work on branch `dev/full-project-clean-unified` (or a short-lived branch from it).
2. Keep API contracts compatible; add routes in the existing FastAPI apps.
3. Put new images in `assets/images/` and update serving/release lists as needed.
4. Add schema changes as new additive migrations; never edit applied ones.
5. Add a focused test under `scripts/test_<area>.py` or `scripts/smoke_<area>.py`.
   Tests must use temporary SQLite paths or the local dev DB; never production.
6. Run `.\run-local.ps1` and make sure all local smoke checks pass.
7. Update relevant docs in `docs/` (reports in `docs/reports/`).
8. Commit with a clear message. Do not commit generated ZIPs, logs, databases,
   screenshots cache files or `.env*` secrets.

## Running tests

```powershell
# Full local environment + smoke tests
.\run-local.ps1

# Focused test (run as module from repository root)
.\.venv\Scripts\python.exe -m scripts.test_visit_confirm_fix
```

Smoke tests included in `run-local.ps1`:

- imports of web/chat/CRM/reporter modules
- local DB isolation and token checks
- platform DB + AI Chat central schema
- local CRM accounts and password verification
- HTTP health for main web, AI Chat, and all three CRM panels
- visit-confirmation regression tests

## Git workflow and reference branch

- Unified reference branch: `dev/full-project-clean-unified`.
- Structure cleanup branch: `chore/repository-structure-cleanup`.
- Production baseline: commit `e7ed22933e72484bcb314a8286993bfe024d7b5f`
  (release `advisor24-20261218-000346`). Release evidence showed the release
  also included uncommitted changes; these are captured in commit
  `ab7a0e1` on the reference branch.
- Old feature/staging/recovery branches are kept intact as backup references.
  None were deleted.
- Backup bundle, patches and lists: `../recovery-backups/20261218-consolidation/`
  and `../recovery-backups/20261218-structure-cleanup/` (outside the working tree).
- Do not use destructive Git commands (`reset --hard`, `clean -fdx`,
  `push --force`, branch deletion) on shared branches without explicit approval.

## Local environment scripts

| Script | Role |
|---|---|
| `run-local.ps1` | One-command local start, health checks, smoke tests, cleanup on Ctrl+C |
| `scripts/local_seed.py` | Idempotent local SQLite schema migration + fake local accounts |
| `scripts/local_reporter_mock.py` | Reporter `LOCAL MOCK` service; proves reporter imports, refuses real tokens |
| `scripts/local_smoke_test.py` | Local smoke checks against running services and local DBs |
| `.env.local.example` | Documented local-only configuration template |

## Release

Release building and deployment stay unchanged: `scripts/build_release.ps1`,
`deploy/deploy.sh`, `deploy/rollback-release.sh`, `deploy/rollback.sh`. No
deploy was performed in this cleanup work.
