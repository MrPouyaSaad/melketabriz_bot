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
              "013_central_visit_selection_groups.sql",               "014_chat_history_title.sql", "015_chat_messages.sql",
              "016_chat_message_recovery.sql", "017_chat_messages_identity_fix.sql",
              "018_central_sale_requests.sql")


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
            if version == 15:
                _migrate_sessions_messages_to_chat_messages(db)
            if version == 16:
                _migrate_orphan_sessions_to_recovery(db)
            if version == 17:
                _fix_chat_messages_identity(db)
            db.execute("INSERT INTO chat_schema_versions VALUES (?)", (version,))
        db.commit()
    finally:
        db.close()


import json
import time


def _migrate_sessions_messages_to_chat_messages(db):
    """Copy sessions.messages into chat_messages (idempotent, additive)."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "chat_messages" not in tables or "sessions" not in tables or "chat_conversations" not in tables:
        return
    # map session_id -> conversation
    rows = db.execute("SELECT c.id, c.session_id, c.workspace, c.created_at FROM chat_conversations c WHERE c.session_id IS NOT NULL").fetchall()
    for conversation_id, session_id, workspace, created_at in rows:
        srow = db.execute("SELECT messages FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not srow or not srow[0]:
            continue
        try:
            messages = json.loads(srow[0])
        except (TypeError, ValueError):
            messages = []
        if not isinstance(messages, list):
            continue
        base = created_at or time.time()
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            mid = str(message.get("id") or "").strip()
            if not mid:
                mid = f"migrated-{conversation_id}-{index}"
            # skip if already present (scoped to this conversation)
            exists = db.execute("SELECT 1 FROM chat_messages WHERE conversation_id=? AND id=?", (conversation_id, mid)).fetchone()
            if exists:
                continue
            # also avoid duplicate seq
            seq_exists = db.execute("SELECT 1 FROM chat_messages WHERE conversation_id=? AND seq=?", (conversation_id, index)).fetchone()
            seq = index
            if seq_exists:
                # find next free seq
                seq = db.execute("SELECT COALESCE(MAX(seq),-1)+1 FROM chat_messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
            db.execute(
                "INSERT OR IGNORE INTO chat_messages(id,conversation_id,workspace,role,content,status,seq,message_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (mid, conversation_id, workspace, str(message.get("role") or "assistant"),
                 str(message.get("content") or ""), message.get("status"), seq,
                 json.dumps(message, ensure_ascii=False), base + (index * 0.001), time.time()),
            )
    # also migrate detached/expired sessions? sessions rows still present only. Done.


def _migrate_orphan_sessions_to_recovery(db):
    """Preserve messages of sessions without a valid conversation link.

    Idempotent: recovery rows are keyed by (source_session_id, message_id).
    Never assigns an owner or creates a public conversation.
    """
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "chat_message_recovery" not in tables or "sessions" not in tables:
        return
    now = time.time()
    sessions = db.execute("SELECT id, messages FROM sessions").fetchall()
    for session_id, raw in sessions:
        # only orphan sessions: no conversation references this session
        has_conv = db.execute(
            "SELECT 1 FROM chat_conversations WHERE session_id=?", (session_id,)
        ).fetchone()
        if has_conv:
            continue
        try:
            messages = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            messages = []
        if not isinstance(messages, list) or not messages:
            continue
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            mid = str(message.get("id") or "").strip()
            if not mid:
                mid = f"orphan-{session_id}-{index}"
            exists = db.execute(
                "SELECT 1 FROM chat_message_recovery WHERE source_session_id=? AND message_id=?",
                (session_id, mid),
            ).fetchone()
            if exists:
                continue
            row_id = f"recovery-{session_id}-{mid}"
            # avoid PK collision
            if db.execute("SELECT 1 FROM chat_message_recovery WHERE id=?", (row_id,)).fetchone():
                row_id = f"recovery-{session_id}-{mid}-{index}"
            db.execute(
                "INSERT OR IGNORE INTO chat_message_recovery"
                "(id,source_session_id,message_id,conversation_id,workspace,role,content,status,seq,message_json,created_at,recovered_at,reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row_id, session_id, mid, None, None,
                 str(message.get("role") or "assistant"),
                 str(message.get("content") or ""), message.get("status"), index,
                 json.dumps(message, ensure_ascii=False), now, now,
                 "no_valid_conversation"),
            )


def _fix_chat_messages_identity(db):
    """Rebuild chat_messages with a composite PK (conversation_id, id).

    Idempotent: skips if already composite. Preserves all rows.
    """
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "chat_messages" not in tables:
        return
    info = db.execute("PRAGMA table_info(chat_messages)").fetchall()
    pk_cols = [r[1] for r in info if r[5] and r[5] > 0]
    if len(pk_cols) >= 2:
        # already composite
        return
    # build new table
    db.execute("""
        CREATE TABLE chat_messages_new (
            id TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            workspace TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            status TEXT,
            seq INTEGER NOT NULL,
            message_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY(conversation_id, id),
            FOREIGN KEY(conversation_id) REFERENCES chat_conversations(id) ON DELETE CASCADE
        )
    """)
    db.execute("""
        INSERT INTO chat_messages_new(id,conversation_id,workspace,role,content,status,seq,message_json,created_at,updated_at)
        SELECT id,conversation_id,workspace,role,content,status,seq,message_json,created_at,updated_at
        FROM chat_messages
    """)
    db.execute("DROP TABLE chat_messages")
    db.execute("ALTER TABLE chat_messages_new RENAME TO chat_messages")
    db.execute("CREATE INDEX IF NOT EXISTS chat_messages_conversation_seq ON chat_messages(conversation_id, seq)")
    db.execute("CREATE INDEX IF NOT EXISTS chat_messages_conversation_id ON chat_messages(conversation_id, id)")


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
