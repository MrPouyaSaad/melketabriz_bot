"""Smoke checks for the isolated Advisor24 local development environment.

Runs against local SQLite databases and live localhost services only.
Exits non-zero when any check fails.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def http_get(url: str, timeout: float = 5.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""


def main() -> int:
    db_url = os.getenv("DATABASE_URL", "")
    chat_db = os.getenv("AI_CHAT_DB_PATH", "")
    local_dir = (ROOT / "runtime_data" / "local_dev").resolve()

    check("Local database URL is SQLite", db_url.startswith("sqlite:///"), "")
    db_path = Path(db_url.replace("sqlite:///", "", 1)) if db_url.startswith("sqlite:///") else Path("")
    try:
        local = str(db_path.resolve()).lower().startswith(str(local_dir).lower())
    except Exception:
        local = False
    check("Platform database is inside runtime_data/local_dev", local)
    try:
        chat_local = str(Path(chat_db).resolve()).lower().startswith(str(local_dir).lower()) if chat_db else False
    except Exception:
        chat_local = False
    check("AI Chat database is inside runtime_data/local_dev", chat_local)

    for token_key in ("BALE_TOKEN", "TELEGRAM_BOT_TOKEN", "AI_CHAT_CRM_BALE_BOT_TOKEN",
                      "AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN"):
        check(f"External token disabled: {token_key}", not os.getenv(token_key, "").strip())

    # Core imports
    try:
        import apps.web.main  # noqa: F401
        import ai_chat.web.ai_chat_app  # noqa: F401
        import ai_chat.web.ai_chat_crm_auth_app  # noqa: F401
        import core.central_customer  # noqa: F401
        import core.org_reporting  # noqa: F401
        import core.reporter  # noqa: F401
        import ai_chat.core.ai_chat_visit_worker  # noqa: F401
        import bot.reporter_handler  # noqa: F401
        check("Core module imports", True)
    except Exception as exc:
        check("Core module imports", False, f"{type(exc).__name__}: {exc}")

    # Platform DB tables
    try:
        from core.db import engine
        from sqlalchemy import text
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            owners = conn.execute(text("SELECT COUNT(*) FROM owners WHERE username='localadmin'")).scalar()
        check("Platform database connection and local admin seed", bool(owners))
    except Exception as exc:
        check("Platform database connection and local admin seed", False, f"{type(exc).__name__}: {exc}")

    # AI Chat database and schema
    try:
        from ai_chat.core.ai_chat_store import ChatStore
        store = ChatStore(os.environ["AI_CHAT_DB_PATH"])
        with store.connect() as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        required = {"chat_central_visits", "chat_central_suggestions", "chat_central_cases"}
        check("AI Chat schema and central tables", required.issubset(tables))
    except Exception as exc:
        check("AI Chat schema and central tables", False, f"{type(exc).__name__}: {exc}")

    # CRM accounts and login (internal auth)
    try:
        from core.db import engine
        from ai_chat.core.ai_chat_crm_auth import AuthRepository
        from ai_chat.core.ai_chat_crm_accounts import AccountRepository, InternalAuthService
        repo = AuthRepository(engine)
        repo.ensure_schema()
        accounts = AccountRepository(engine, repo)
        for username, password in ((os.getenv("LOCAL_SUPER_USERNAME", "superadmin"), os.getenv("LOCAL_SUPER_PASSWORD", "SuperAdminLocal1x")),
                                   (os.getenv("LOCAL_MANAGER_USERNAME", "manager1"), os.getenv("LOCAL_MANAGER_PASSWORD", "ManagerLocal1x")),
                                   (os.getenv("LOCAL_ADVISOR_USERNAME", "advisor1"), os.getenv("LOCAL_ADVISOR_PASSWORD", "AdvisorLocal1x"))):
            row = accounts.get_by_username_auth(username)
            ok = row is not None and accounts.verify_password(password, row["password_hash"]) if hasattr(accounts, "verify_password") else row is not None
            check(f"Local CRM account: {username}", bool(ok))
    except Exception as exc:
        check("Local CRM accounts", False, f"{type(exc).__name__}: {exc}")

    web = f"http://127.0.0.1:{os.getenv('WEB_PORT', '8080')}"
    ai = f"http://127.0.0.1:{os.getenv('AI_CHAT_LOCAL_PORT', '8081')}"
    manager = f"http://127.0.0.1:{os.getenv('CRM_MANAGER_PORT', '8085')}"
    advisor = f"http://127.0.0.1:{os.getenv('CRM_ADVISOR_PORT', '8086')}"
    superadmin = f"http://127.0.0.1:{os.getenv('CRM_SUPERADMIN_PORT', '8087')}"

    for label, url in (("Main Web /health", web + "/health"),
                       ("Main Web /ai-chat", web + "/ai-chat"),
                       ("Main Web /login", web + "/login"),
                       ("AI Chat app /ai-chat", ai + "/ai-chat"),
                       ("CRM Manager panel", manager + "/"),
                       ("CRM Advisor panel", advisor + "/"),
                       ("CRM Superadmin panel", superadmin + "/")):
        code, _ = http_get(url)
        check(label, code == 200, f"HTTP {code}")

    try:
        code, body = http_get(web + "/health")
        ok = code == 200 and json.loads(body.decode()).get("ok") is True
        check("Health JSON payload", ok)
    except Exception as exc:
        check("Health JSON payload", False, f"{type(exc).__name__}: {exc}")

    try:
        from scripts.test_visit_confirm_fix import VisitConfirmFixTests
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(VisitConfirmFixTests)
        result = unittest.TextTestRunner(verbosity=0, stream=open(os.devnull, "w")).run(suite)
        check("Visit confirmation regression tests", result.wasSuccessful(),
              f"run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)}")
    except Exception as exc:
        check("Visit confirmation regression tests", False, f"{type(exc).__name__}: {exc}")

    if failures:
        print("Smoke failures: " + ", ".join(failures))
        return 1
    print("All local smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
