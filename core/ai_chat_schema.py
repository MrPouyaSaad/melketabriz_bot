"""Explicit additive migration for the dedicated AI Chat SQLite database."""
import argparse
import os
from pathlib import Path
import sqlite3


MIGRATIONS = ("001_crm.sql", "002_service_ownership.sql", "003_report_outbox.sql",
              "004_central_visit.sql", "005_central_visit_outbox.sql", "006_visit_worker_errors.sql",
              "007_dot_staging_visits.sql", "008_reporter_access.sql",
              "009_reporter_delivery_status.sql", "010_visit_report_routes.sql",
              "011_central_chat_contact.sql", "012_central_chat_state.sql",
              "013_central_visit_selection_groups.sql", "014_chat_history_title.sql")


def migrate(path, *, target=3):
    if not Path(path).is_file():
        raise ValueError("expected an existing AI Chat database")
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if not {"sessions", "quotas"} <= {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}:
            raise ValueError("not an AI Chat database")
        db.execute("CREATE TABLE IF NOT EXISTS chat_schema_versions (version INTEGER PRIMARY KEY)")
        versions = [row[0] for row in db.execute("SELECT version FROM chat_schema_versions ORDER BY version")]
        if not 1 <= target <= len(MIGRATIONS) or versions != list(range(1, len(versions) + 1)) or len(versions) > target:
            raise ValueError("unsupported AI Chat schema")
        for version, filename in enumerate(MIGRATIONS[len(versions):target], start=len(versions) + 1):
            if version == 2:
                print("Preserved and withheld legacy records (no ownership inferred):", legacy_inventory(db))
            sql = (Path(__file__).parent / "ai_chat_migrations" / filename).read_text(encoding="utf-8-sig")
            statement = ""
            for line in sql.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            if statement.strip() or db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("invalid AI Chat migration")
            db.execute("INSERT INTO chat_schema_versions VALUES (?)", (version,))
        db.commit()
    finally:
        db.close()


def legacy_inventory(db):
    """Report counts only, before any ownership migration. Legacy rows remain in place."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts = {}
    for table in ("sessions", "chat_customers", "chat_conversations", "chat_leads", "chat_activities",
                  "chat_requirements", "chat_consents", "chat_usage"):
        if table not in tables:
            continue
        where = ""
        if "chat_services" in tables:
            where = (" WHERE NOT EXISTS (SELECT 1 FROM chat_conversations c JOIN chat_services s"
                     " ON c.workspace=s.id WHERE c.session_id=sessions.id)" if table == "sessions"
                     else f" WHERE NOT EXISTS (SELECT 1 FROM chat_services s WHERE s.id={table}.workspace)")
        counts[table] = db.execute(f"SELECT count(*) FROM {table}" + where).fetchone()[0]
    if "chat_leads" in tables:
        counts["assigned_leads"] = db.execute(
            "SELECT count(*) FROM chat_leads WHERE advisor_id IS NOT NULL"
        ).fetchone()[0]
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", help="existing AI Chat SQLite database")
    parser.add_argument("--inspect", action="store_true", help="count ambiguous rows on a quiesced copy without writing")
    parser.add_argument("--central", action="store_true", help="explicitly install the organization visit schema")
    parser.add_argument("--dot-staging", action="store_true", help="install the synthetic Staging visit extension")
    args = parser.parse_args()
    if args.dot_staging:
        configured = os.getenv("AI_CHAT_DB_PATH")
        if (args.inspect or os.getenv("BOT_ENVIRONMENT") != "staging" or not configured
                or Path(configured).resolve() != Path(args.database).resolve()):
            parser.error("--dot-staging requires the explicitly configured Staging AI Chat database")
    if args.inspect:
        path = Path(args.database).resolve()
        if path.with_name(path.name + "-wal").exists() or path.with_name(path.name + "-journal").exists():
            parser.error("inspect a quiesced SQLite backup with no WAL or rollback journal")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            print(legacy_inventory(connection))
        finally:
            connection.close()
    else:
        migrate(args.database, target=len(MIGRATIONS) if (args.dot_staging or args.central) else 3)
