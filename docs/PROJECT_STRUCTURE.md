# Advisor24 Project Structure

This document describes the cleaned repository layout. The production behavior,
API contracts, database schema, migrations, environment variables and service
entry points did not change during the structure cleanup.

## Top-level layout

```text
.
├── ai_chat/                      Complete AI Chat subsystem and CRM panels
│   ├── web/                      Public AI Chat app, routes, management, templates, static files
│   ├── core/                     AI Chat store, flow, provider, CRM, auth, reporter, migrations
│   └── panels/                   Advisor, manager and superadmin panel front ends
├── apps/
│   └── web/                      Main platform FastAPI app, routes, templates, static assets
├── assets/
│   └── images/                   Single central location for all repository images
│       ├── web/                  Main web and public AI Chat images
│       │   ├── media/            logo.jpg, media/ahmadi/ahmadi.webp
│       │   └── pwa/              PWA icons (apple-touch-icon, icon-192, icon-512)
│       ├── panels/               AI Chat CRM panel images
│       │   ├── advisor/          logo.png and icons/
│       │   ├── manager/          logo.png and icons/
│       │   └── superadmin/       logo.png and icons/
│       └── reference/            Design references and historical UI screenshots
├── bot/                          Bale/Telegram bot handlers, flows, keyboards
├── core/                         Shared domain logic, DB models, reporter, runtime
├── deploy/                       systemd units, PostgreSQL migrations, nginx, release/deploy scripts
├── divar_collector/              Divar collector module
├── docs/                         Documentation
│   ├── DEVELOPMENT_GUIDE.md      Development workflow, DB, tests, Git
│   ├── LOCAL_DEVELOPMENT.md      Local Windows runner and accounts
│   ├── LOCAL_TROUBLESHOOTING.md  Local error fixes
│   ├── SERVICE_MAP.md            Services, entry points and dependencies
│   ├── PROJECT_STRUCTURE.md      This file
│   ├── design/                   Design reference HTML/prototypes
│   ├── deployment/               Deployment, migration, rollback, security docs
│   ├── performance/              Performance and background-job analysis
│   ├── archive/                  Superseded long-form documents
│   └── reports/                  Historical feature and audit reports
├── fonts/                        Source font files
├── intelligence/                 Optional intelligence worker code
├── melketabriz-telegram-publisher/  Telegram publisher service
├── property-publish-provider/    Property publishing provider service
├── property_mcp_impl/            Property MCP implementation
├── requirements*.txt             Runtime and test dependency lists
├── scripts/                      Operational tools, migration helpers, tests, local dev scripts
├── artifacts/                    Test fixtures and historical generated evidence (not needed to run)
├── runtime_data/                 Git-ignored local runtime data (databases, logs)
├── run-local.ps1                 One-command local Windows development runner
├── web_server.py                 Main platform web entry point
├── worker.py                     Background runtime supervisor
├── reporter_worker.py            Platform reporter worker
├── ai_chat_reporter_worker.py    AI Chat reporter worker
├── analytics_worker.py           Optional analytics worker
├── divar_worker.py               Optional Divar collector worker loop
├── story_maker.py                Story image generator used by bots/tests
└── admin_server.py, admin_panel.html, main_bale_v5.py, run.py, run_bot.bat
                                  Documented legacy admin/bot entry (not for production)
```

## Root entry points

Keep these files at the repository root. Deployment units, local scripts and
documentation reference them by these paths:

- `web_server.py` - starts `apps.web.main:app`.
- `worker.py` - runtime supervisor.
- `reporter_worker.py`, `ai_chat_reporter_worker.py` - reporter pollers.
- `analytics_worker.py`, `divar_worker.py` - optional workers.
- `story_maker.py`, `config.py` - imported by bot code and tests.
- `run.py`, `admin_server.py`, `admin_panel.html`, `main_bale_v5.py`,
  `run_bot.bat` - legacy entry points, kept for compatibility.

Do not add new one-off debugging scripts (`chk*.py`, `fix*.py`, `*.sh` probes)
to the root. Put operational scripts in `scripts/` and tests in `scripts/`
using the existing `test_*.py` / `smoke_*.py` naming.

## Image assets

All tracked repository images live under `assets/images/`:

| Image group | Physical path | Public URL (unchanged) |
|---|---|---|
| Main web logo/media | `assets/images/web/media/` | `/static/media/...` |
| Main web PWA icons | `assets/images/web/pwa/` | `/static/pwa/...` |
| CRM panel logos/icons | `assets/images/panels/<panel>/` | `/panel-assets/<panel>/logo.png`, `/panel-assets/<panel>/icons/...` |
| Reference screenshots/mockups | `assets/images/reference/` | Documentation links only |
| Design reference mockups | `assets/images/reference/design/` | Documentation links only |

The URL paths did not change. `apps/web/main.py` and `ai_chat/web/ai_chat_app.py`
mount `/static/media` and `/static/pwa` from `assets/images/web/`, and
`ai_chat/web/ai_chat_crm_auth_app.py` serves `/panel-assets/<panel>/logo.png` and
`/panel-assets/<panel>/icons/` from `assets/images/panels/`. All other
non-image files (CSS, JS, fonts, manifests, HTML) stay in `apps/web/static/`,
`ai_chat/web/static/`, `ai_chat/web/templates/` and `ai_chat/panels/`.

Do not move runtime uploads, user media, `downloaded_images/`, `runtime_data/`,
`apps/web/private_media/`, or `.ui-work/` into `assets/images/`.

When you add an image:

1. Put it under the correct `assets/images/` group.
2. Reference it with the existing public URL if it is served by a web app.
3. Update release allowlists in `deploy/release.py` and
   `scripts/build_release.ps1` when a scoped feature release needs the image.
4. Update documentation links with a path relative to the document.

## AI Chat folder

All AI Chat code lives in `ai_chat/` (see `ai_chat/README.md`):

- `ai_chat/web/` - `ai_chat_app.py` (public chat), `ai_chat_crm_auth_app.py`
  (three CRM panels), `ai_chat_routes.py`, `ai_chat_management.py`,
  `templates/` and `static/`.
- `ai_chat/core/` - `ai_chat_*.py` domain modules and `ai_chat_migrations/`.
- `ai_chat/panels/` - advisor, manager and superadmin panel HTML/CSS/JS,
  campaigns assets, fonts, `login.css` and `sw.js`.

Public URLs are unchanged. The main platform app serves the moved AI Chat
static files at `/static/css/ai-chat.css`, `/static/js/ai-chat.js`,
`/static/css/campaign-public.css`, `/static/js/campaign-public.js` and
`/static/js/html2canvas.min.js`. Its Jinja loader also searches
`ai_chat/web/templates/` for AI Chat management pages.

## Imports and packages

- Python code uses repository-root imports (`from core...`, `from apps.web...`,
  `from ai_chat.core...`, `from ai_chat.web...`, `from bot...`) and packages
  keep their `__init__.py` files.
- Run scripts and tests from the repository root, as modules when they import
  project packages, for example:

  ```powershell
  .\.venv\Scripts\python.exe -m scripts.test_visit_confirm_fix
  ```

- Entry points are unchanged: `web_server.py`, `worker.py`, the reporter workers
  and `deploy/run_ai_chat_crm_panel.py`.
- Do not add dependencies on absolute personal paths (`C:\Users\...`,
  `D:\...`). Use repository-relative paths and environment variables.

## Documentation

- Current guides stay in `docs/` root: `PROJECT_STRUCTURE.md`,
  `LOCAL_DEVELOPMENT.md`, `DEVELOPMENT_GUIDE.md`, `LOCAL_TROUBLESHOOTING.md`,
  `SERVICE_MAP.md`.
- Historical feature/audit reports and agent handoffs are in `docs/reports/`.
- Deployment and operations docs are in `docs/deployment/`.
- Performance and background-job docs are in `docs/performance/`.
- Superseded long documents are in `docs/archive/`.
- Design references are in `docs/design/` and their images in
  `assets/images/reference/`.

## Local development commands

```powershell
# Start everything local (isolated SQLite, mock reporter, health checks, smoke tests)
.\run-local.ps1

# Start without smoke tests
.\run-local.ps1 -SkipSmoke

# Focused tests (run as module from repository root)
.\.venv\Scripts\python.exe -m scripts.test_visit_confirm_fix
.\.venv\Scripts\python.exe -m scripts.test_ai_chat_crm_auth
.\.venv\Scripts\python.exe -m scripts.test_ai_chat_visit_report

# Full local smoke test against running local services
.\.venv\Scripts\python.exe -m scripts.local_smoke_test
```

See `docs/LOCAL_DEVELOPMENT.md` for ports, accounts, logs and environment
variables.
