# AI Chat

This folder contains the complete AI Chat subsystem and the three CRM panels.

```text
ai_chat/
├── web/                      FastAPI apps, routes, templates and static files
│   ├── ai_chat_app.py        Standalone public AI Chat app (`/ai-chat`)
│   ├── ai_chat_crm_auth_app.py  Independent manager, advisor and superadmin panel apps
│   ├── ai_chat_routes.py     Public chat, campaign and story routes
│   ├── ai_chat_management.py Platform owner dashboard/management routes
│   ├── templates/            ai_chat.html, ai_chat_dashboard.html,
│   │                         ai_chat_management.html, campaign_public.html
│   └── static/               ai-chat.css/js, campaign-public.css/js, html2canvas, font
├── core/                     AI Chat store, flow, prompt, provider, CRM, auth,
│   │                         campaigns, reporter and visit worker
│   └── ai_chat_migrations/   SQLite migrations applied by ai_chat_schema.py
└── panels/                   CRM panel front ends served at /panel-assets
    ├── advisor/              Advisor panel, activation page, manifest
    ├── manager/              Manager panel, advisors page, manifest
    ├── superadmin/           Superadmin panel, manifest
    ├── campaigns/            Shared campaign management assets
    ├── fonts/                Panel fonts
    ├── login.css
    └── sw.js
```

Run commands from the repository root:

```powershell
# Public AI Chat
.\.venv\Scripts\python.exe -m uvicorn ai_chat.web.ai_chat_app:app --host 127.0.0.1 --port 8081

# One CRM panel
.\.venv\Scripts\python.exe deploy\run_ai_chat_crm_panel.py manager

# Tests
.\.venv\Scripts\python.exe -m scripts.test_ai_chat_crm_auth
.\.venv\Scripts\python.exe -m scripts.test_ai_chat_visit_report
```

Public URLs did not change: `/ai-chat`, `/static/css/ai-chat.css`,
`/static/js/ai-chat.js`, `/panel-assets/<panel>/...`, and `/panel-assets/<panel>/logo.png`.
Panel logos and icons are served from `assets/images/panels/`.
