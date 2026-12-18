"""Synthetic-only staging schema smoke test; all databases live in a temp dir."""
from pathlib import Path
import tempfile

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate as migrate_ai_chat
from ai_chat.core.ai_chat_store import ChatStore, central_available
from core.models import Owner
from core.org_core import ORG_ID, Organization, migrate_org_core
from deploy.migrate import migration_files, validate_file


ROOT = Path(__file__).resolve().parents[1]
ORG_MIGRATION = ROOT / "deploy" / "migrations" / "20261204_0001_org_core.sql"


def main() -> int:
    migration_name, _ = validate_file(ORG_MIGRATION)
    if migration_name not in {path.name for path in migration_files(ROOT / "deploy")}:
        raise AssertionError("organization migration is not registered")

    with tempfile.TemporaryDirectory(prefix="advisor24-staging-smoke-") as directory:
        root = Path(directory)
        org_engine = create_engine("sqlite:///" + (root / "org.sqlite3").as_posix())
        try:
            Owner.__table__.create(org_engine)
            migrate_org_core(org_engine)
            migrate_org_core(org_engine)
            with Session(org_engine) as db:
                identity = db.scalar(select(Organization).where(Organization.id == ORG_ID))
                if identity is None or identity.owner_id is not None:
                    raise AssertionError("synthetic organization must remain unbound")
        finally:
            org_engine.dispose()

        chat_path = root / "ai_chat.sqlite3"
        chat_store = ChatStore(chat_path)
        migrate_ai_chat(chat_path, target=len(MIGRATIONS))
        with chat_store.connect() as db:
            if not central_available(db):
                raise AssertionError("central AI Chat schema was not installed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise AssertionError("central AI Chat schema has a foreign-key violation")
            version = db.execute("SELECT max(version) FROM chat_schema_versions").fetchone()[0]
            if version != len(MIGRATIONS):
                raise AssertionError("central AI Chat schema version is incomplete")

    print("STAGING_SMOKE: PASS (PostgreSQL DDL validated; synthetic SQLite migrations applied)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
