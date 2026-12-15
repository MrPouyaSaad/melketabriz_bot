"""Run the real AI Chat CRM manager + advisor panels on localhost.

Usage (from the repo root, in VS Code PowerShell):
    .\\scripts\\run-ai-chat-crm-local.ps1

- Manager panel:  http://localhost:8085
- Advisor panel:  http://localhost:8086
- SuperAdmin panel: http://localhost:8087
Both use the real FastAPI apps (create_app) with auth ON. A local fake OIDC
provider (the one from scripts/test_ai_chat_crm_auth.py, real RS256 + PKCE)
issues test accounts because there is no local Keycloak; login is still a
normal authorization-code flow. No production config is touched.
Press Ctrl+C to stop all three servers.
"""
from __future__ import annotations

import socket
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The project test import prints one Starlette deprecation warning. Hide it.
import warnings
warnings.filterwarnings("ignore", message=".*httpx.*deprecated.*")

import uvicorn
from sqlalchemy import create_engine

from core.ai_chat_crm_auth import AuthRepository
from apps.web.ai_chat_crm_auth_app import create_app
from scripts.test_ai_chat_crm_auth import (
    ADVISOR_SECRET,
    MANAGER_SECRET,
    SUPERADMIN_SECRET,
    TEST_FERNET_KEY,
    FakeOIDCServer,
)

MANAGER_PORT = 8085
ADVISOR_PORT = 8086
SUPERADMIN_PORT = 8087


def port_free(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def main() -> int:
    busy = [p for p in (MANAGER_PORT, ADVISOR_PORT, SUPERADMIN_PORT) if not port_free(p)]
    if busy:
        print("The panels are already running (port in use: " + ", ".join(str(p) for p in busy) + ").")
        print("Do not run the command again. Open in your browser:")
        print(f"  Manager: http://localhost:{MANAGER_PORT}/panel")
        print(f"  Advisor: http://localhost:{ADVISOR_PORT}/panel")
        print(f"  SuperAdmin: http://localhost:{SUPERADMIN_PORT}/panel")
        print("To restart: stop the old window with Ctrl+C, then run the command once.")
        return 2
    idp = FakeOIDCServer()
    # Pick the test account by client, so the shared fake provider returns
    # manager-1 for the manager client and advisor-1 for the advisor client.
    try:
        from scripts import test_ai_chat_crm_auth as _t
        _orig_do_get = _t.FakeOIDCHandler.do_GET
    except Exception:
        _orig_do_get = None

    def _patched_do_get(self):
        from urllib.parse import parse_qs as _pq, urlsplit as _us
        _q = _pq(_us(self.path).query)
        _cid = (_q.get("client_id") or [""])[0]
        if _cid.endswith("-manager"):
            self.state.next_account = "manager-1"
        elif _cid.endswith("-advisor"):
            self.state.next_account = "advisor-1"
        elif _cid.endswith("-superadmin"):
            self.state.next_account = "super-1"
        return _orig_do_get(self)

    if _orig_do_get is not None:
        _t.FakeOIDCHandler.do_GET = _patched_do_get
    tmp = Path(tempfile.mkdtemp(prefix="aiccrm_local_"))
    engine = create_engine("sqlite:///" + (tmp / "crm.sqlite3").as_posix())
    repo = AuthRepository(engine)

    mgr_redirect = f"http://localhost:{MANAGER_PORT}/auth/callback"
    adv_redirect = f"http://localhost:{ADVISOR_PORT}/auth/callback"
    sup_redirect = f"http://localhost:{SUPERADMIN_PORT}/auth/callback"
    env = {
        "BOT_ENVIRONMENT": "test",
        # Optional real AI Chat store (read-only in the panels). If the
        # file exists it is used; otherwise panels show honest empty
        # states (source='unavailable') and never fake data.
        "AI_CHAT_DB_PATH": str(
            __import__("os").environ.get("AI_CHAT_DB_PATH")
            or Path(__file__).resolve().parent.parent / "runtime_data" / "ai_chat.sqlite3"
        ),
        "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": TEST_FERNET_KEY,
        "AI_CHAT_CRM_MANAGER_OIDC_ISSUER": idp.issuer,
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-manager",
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_SECRET": MANAGER_SECRET,
        "AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI": mgr_redirect,
        "AI_CHAT_CRM_MANAGER_ALLOWED_ORIGINS": f"http://localhost:{MANAGER_PORT}",
        "AI_CHAT_CRM_ADVISOR_OIDC_ISSUER": idp.issuer,
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-advisor",
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_SECRET": ADVISOR_SECRET,
        "AI_CHAT_CRM_ADVISOR_OIDC_REDIRECT_URI": adv_redirect,
        "AI_CHAT_CRM_ADVISOR_ALLOWED_ORIGINS": f"http://localhost:{ADVISOR_PORT}",
        "AI_CHAT_CRM_SUPERADMIN_OIDC_ISSUER": idp.issuer,
        "AI_CHAT_CRM_SUPERADMIN_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-superadmin",
        "AI_CHAT_CRM_SUPERADMIN_OIDC_CLIENT_SECRET": SUPERADMIN_SECRET,
        "AI_CHAT_CRM_SUPERADMIN_OIDC_REDIRECT_URI": sup_redirect,
        "AI_CHAT_CRM_SUPERADMIN_ALLOWED_ORIGINS": f"http://localhost:{SUPERADMIN_PORT}",
    }
    idp.state.clients["advisor24-ai-chat-crm-manager"]["redirect_uri"] = mgr_redirect
    idp.state.clients["advisor24-ai-chat-crm-advisor"]["redirect_uri"] = adv_redirect
    idp.state.clients["advisor24-ai-chat-crm-superadmin"]["redirect_uri"] = sup_redirect

    manager_app = create_app("manager", repository=repo, env=env)
    advisor_app = create_app("advisor", repository=repo, env=env)
    superadmin_app = create_app("superadmin", repository=repo, env=env)

    def serve(app, port: int) -> threading.Thread:
        t = threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning"), daemon=True)
        t.start()
        return t

    t_mgr = serve(manager_app, MANAGER_PORT)
    t_adv = serve(advisor_app, ADVISOR_PORT)
    t_sup = serve(superadmin_app, SUPERADMIN_PORT)

    print("AI Chat CRM (local, auth ON)")
    print(f"  Manager: http://localhost:{MANAGER_PORT}   (test user: manager1, no password)")
    print(f"  Advisor: http://localhost:{ADVISOR_PORT}   (test user: advisor1, no password)")
    print(f"  SuperAdmin: http://localhost:{SUPERADMIN_PORT}   (test user: super1, no password, MFA simulated)")
    print("Press Ctrl+C to stop.")
    try:
        t_mgr.join()
        t_adv.join()
        t_sup.join()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        idp.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
