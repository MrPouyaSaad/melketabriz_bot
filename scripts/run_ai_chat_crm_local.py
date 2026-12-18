"""Run the real AI Chat CRM manager + advisor panels on localhost.

Usage (from the repo root, in VS Code PowerShell):
    .\\scripts\\run-ai-chat-crm-local.ps1

- Manager panel:  http://localhost:8085
- Advisor panel:  http://localhost:8086
- SuperAdmin panel: http://localhost:8087
All three use the real FastAPI apps (create_app) with internal login
(username + password). A throwaway SQLite database is created with seed
accounts; the printed login lines show the local test credentials.
No production config is touched. Press Ctrl+C to stop all servers.
"""
from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn
from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_auth import AuthRepository
from ai_chat.core.ai_chat_crm_accounts import AccountRepository, ensure_superadmin
from ai_chat.web.ai_chat_crm_auth_app import create_app

MANAGER_PORT = 8085
ADVISOR_PORT = 8086
SUPERADMIN_PORT = 8087

SUPER_USERNAME = "superadmin"
SUPER_PASSWORD = "SuperAdminLocal1x"
MANAGER_USERNAME = "manager1"
MANAGER_PASSWORD = "ManagerLocal1x"
ADVISOR_USERNAME = "advisor1"
ADVISOR_PASSWORD = "AdvisorLocal1x"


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
    tmp = Path(tempfile.mkdtemp(prefix="aiccrm_local_"))
    engine = create_engine("sqlite:///" + (tmp / "crm.sqlite3").as_posix())
    repo = AuthRepository(engine)
    accounts = AccountRepository(engine)
    now = int(time.time())
    ensure_superadmin(engine, username=SUPER_USERNAME, password=SUPER_PASSWORD, now=now)
    manager, _ = accounts.create_with_password(
        username=MANAGER_USERNAME, password=MANAGER_PASSWORD,
        role="AI_CHAT_CRM_MANAGER", now=now, must_change_password=False)
    accounts.create_with_password(
        username=ADVISOR_USERNAME, password=ADVISOR_PASSWORD,
        role="AI_CHAT_CRM_ADVISOR", now=now, must_change_password=False,
        manager_subject=str(manager["subject"]))

    env = {
        "BOT_ENVIRONMENT": "test",
        "AI_CHAT_DB_PATH": str(
            __import__("os").environ.get("AI_CHAT_DB_PATH")
            or Path(__file__).resolve().parent.parent / "runtime_data" / "ai_chat.sqlite3"
        ),
        "AI_CHAT_CRM_MANAGER_ALLOWED_ORIGINS": f"http://localhost:{MANAGER_PORT}",
        "AI_CHAT_CRM_ADVISOR_ALLOWED_ORIGINS": f"http://localhost:{ADVISOR_PORT}",
        "AI_CHAT_CRM_SUPERADMIN_ALLOWED_ORIGINS": f"http://localhost:{SUPERADMIN_PORT}",
    }
    manager_app = create_app("manager", repository=repo, accounts=accounts, env=env)
    advisor_app = create_app("advisor", repository=repo, accounts=accounts, env=env)
    superadmin_app = create_app("superadmin", repository=repo, accounts=accounts, env=env)

    def serve(app, port: int) -> threading.Thread:
        t = threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning"), daemon=True)
        t.start()
        return t

    t_mgr = serve(manager_app, MANAGER_PORT)
    t_adv = serve(advisor_app, ADVISOR_PORT)
    t_sup = serve(superadmin_app, SUPERADMIN_PORT)

    print("AI Chat CRM (local, internal auth ON)")
    print(f"  Manager: http://localhost:{MANAGER_PORT}   (user: {MANAGER_USERNAME} / {MANAGER_PASSWORD})")
    print(f"  Advisor: http://localhost:{ADVISOR_PORT}   (user: {ADVISOR_USERNAME} / {ADVISOR_PASSWORD})")
    print(f"  SuperAdmin: http://localhost:{SUPERADMIN_PORT}   (user: {SUPER_USERNAME} / {SUPER_PASSWORD})")
    print("Press Ctrl+C to stop.")
    try:
        t_mgr.join()
        t_adv.join()
        t_sup.join()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
