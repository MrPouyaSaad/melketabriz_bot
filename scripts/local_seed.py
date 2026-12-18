"""Seed the isolated Advisor24 local development databases.

Safety rules:
- Refuses to run unless DATABASE_URL and AI_CHAT_DB_PATH are SQLite files.
- Uses only fake, documented local test accounts.
- Idempotent: running it again changes nothing.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _require_sqlite() -> None:
    url = os.getenv("DATABASE_URL", "")
    chat = os.getenv("AI_CHAT_DB_PATH", "")
    if not url.startswith("sqlite:///"):
        raise SystemExit("Refusing to seed: DATABASE_URL must be a local SQLite URL.")
    if not chat:
        raise SystemExit("Refusing to seed: AI_CHAT_DB_PATH must point to a local SQLite file.")


def main() -> int:
    _require_sqlite()
    from core import db
    from core.models import Owner
    from core.security import hash_password
    from ai_chat.core.ai_chat_store import ChatStore
    from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
    from ai_chat.core.ai_chat_crm_auth import AuthRepository
    from ai_chat.core.ai_chat_crm_accounts import AccountRepository, ensure_superadmin

    db.init_db()

    # 1) Platform owner account (superadmin for the legacy/admin panel).
    owner_user = os.getenv("LOCAL_OWNER_USERNAME", "localadmin")
    owner_pass = os.getenv("LOCAL_OWNER_PASSWORD", "LocalOwnerPass123!")
    with db.session_scope() as session:
        existing = session.query(Owner).filter_by(username=owner_user).first()
        if existing is None:
            session.add(Owner(username=owner_user, display_name="Local Dev Admin",
                              password_hash=hash_password(owner_pass), role="superadmin"))

    # 2) AI Chat schema (enables central chat tables such as chat_central_visits).
    chat_path = Path(os.environ["AI_CHAT_DB_PATH"])
    ChatStore(chat_path)
    migrate(chat_path, target=len(MIGRATIONS))

    # 3) AI Chat CRM panel accounts (internal username/password login).
    engine = db.engine
    AuthRepository(engine)
    accounts = AccountRepository(engine)
    now = int(time.time())
    ensure_superadmin(engine, username=os.getenv("LOCAL_SUPER_USERNAME", "superadmin"),
                      password=os.getenv("LOCAL_SUPER_PASSWORD", "SuperAdminLocal1x"), now=now)
    manager_user = os.getenv("LOCAL_MANAGER_USERNAME", "manager1")
    manager = accounts.get_by_username(manager_user)
    if manager is None:
        manager, _ = accounts.create_with_password(
            username=manager_user,
            password=os.getenv("LOCAL_MANAGER_PASSWORD", "ManagerLocal1x"),
            role="AI_CHAT_CRM_MANAGER", now=now, must_change_password=False)
    advisor_user = os.getenv("LOCAL_ADVISOR_USERNAME", "advisor1")
    if accounts.get_by_username(advisor_user) is None:
        accounts.create_with_password(
            username=advisor_user,
            password=os.getenv("LOCAL_ADVISOR_PASSWORD", "AdvisorLocal1x"),
            role="AI_CHAT_CRM_ADVISOR", now=now, must_change_password=False,
            manager_subject=str(manager["subject"]))

    print("Local seed ready (local SQLite only).")
    print(f"  Platform admin: {owner_user}")
    print(f"  CRM superadmin: {os.getenv('LOCAL_SUPER_USERNAME', 'superadmin')}")
    print(f"  CRM manager:    {manager_user}")
    print(f"  CRM advisor:    {advisor_user}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
