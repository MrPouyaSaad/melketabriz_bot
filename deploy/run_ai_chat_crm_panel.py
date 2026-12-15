"""Production entrypoint for one AI Chat CRM panel."""
from __future__ import annotations
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("manager", "advisor", "superadmin"):
        print("usage: run_ai_chat_crm_panel.py <manager|advisor|superadmin>", file=sys.stderr)
        return 2
    panel = sys.argv[1]
    try:
        port = int(os.environ.get("AI_CHAT_CRM_PANEL_PORT", ""))
    except (TypeError, ValueError):
        print("AI_CHAT_CRM_PANEL_PORT is missing or invalid", file=sys.stderr)
        return 2
    if not (8000 <= port <= 8999):
        print("AI_CHAT_CRM_PANEL_PORT outside the CRM range 8000-8999", file=sys.stderr)
        return 2
    from core.ai_chat_crm_auth import AuthConfigError, build_panel_config
    try:
        build_panel_config(panel, os.environ)
    except AuthConfigError as exc:
        print(f"fail closed: incomplete OIDC config for {panel}: {exc}", file=sys.stderr)
        return 2
    import uvicorn
    from apps.web.ai_chat_crm_auth_app import create_app
    uvicorn.run(create_app(panel), host="127.0.0.1", port=port, log_level="warning")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
