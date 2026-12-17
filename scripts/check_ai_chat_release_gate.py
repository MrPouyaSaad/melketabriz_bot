"""Pre-deployment gate checker for the AI Chat SQLite database (read-only).

Exit code 0 when all gates pass, non-zero otherwise.
"""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

EXPECTED_MIN_VERSION = 16


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", default=os.getenv("AI_CHAT_DB_PATH") or "runtime_data/ai_chat.sqlite3")
    args = parser.parse_args()
    path = Path(args.database)
    failures = []

    if not path.is_file():
        print("FAIL: database file missing:", path)
        sys.exit(1)

    # WAL sidecar awareness
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    print("db_path:", path.resolve())
    print("wal_exists:", wal.exists(), "shm_exists:", shm.exists())

    db = sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        required = {"sessions", "chat_conversations", "chat_messages", "chat_message_recovery", "chat_schema_versions"}
        missing = required - tables
        if missing:
            failures.append("missing tables: " + ", ".join(sorted(missing)))

        version = None
        if "chat_schema_versions" in tables:
            rows = db.execute("SELECT version FROM chat_schema_versions ORDER BY version").fetchall()
            version = [r[0] for r in rows]
            if version != list(range(1, len(version) + 1)):
                failures.append("schema versions not contiguous: " + str(version))
            if not version or version[-1] < EXPECTED_MIN_VERSION:
                failures.append("schema version {} < {} (run migration)".format(version[-1] if version else None, EXPECTED_MIN_VERSION))
        else:
            failures.append("chat_schema_versions missing")

        # integrity
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        print("integrity_check:", integrity)
        if integrity != "ok":
            failures.append("integrity_check: " + str(integrity))

        fk = db.execute("PRAGMA foreign_key_check").fetchall()
        print("foreign_key_check rows:", len(fk))
        if fk:
            failures.append("foreign_key_check has {} rows".format(len(fk)))

        # counts
        sessions = db.execute("SELECT count(*) FROM sessions").fetchone()[0]
        convs = db.execute("SELECT count(*) FROM chat_conversations").fetchone()[0]
        msgs = db.execute("SELECT count(*) FROM chat_messages").fetchone()[0]
        recovery = db.execute("SELECT count(*) FROM chat_message_recovery").fetchone()[0]
        print("sessions:", sessions, "conversations:", convs, "chat_messages:", msgs, "recovery:", recovery)

        # orphan sessions (no conversation): ensure their messages are in recovery table
        unrecovered = 0
        for (sid, raw) in db.execute("SELECT id, messages FROM sessions WHERE id NOT IN (SELECT session_id FROM chat_conversations WHERE session_id IS NOT NULL)").fetchall():
            try:
                m = json.loads(raw) if raw else []
            except Exception:
                m = []
            if not isinstance(m, list):
                continue
            for mm in m:
                if not isinstance(mm, dict):
                    continue
                mid = str(mm.get("id") or "")
                exists = db.execute(
                    "SELECT 1 FROM chat_message_recovery WHERE source_session_id=? AND message_id=?",
                    (sid, mid),
                ).fetchone()
                if not exists:
                    unrecovered += 1
        if unrecovered:
            print("WARNING: {} orphan-session messages not yet in recovery table".format(unrecovered))
            failures.append("{} orphan messages not recovered".format(unrecovered))
        else:
            print("orphan sessions: all messages recovered (source rows may remain until cleanup)")

        # auditable total
        print("auditable_messages:", msgs + recovery)

    finally:
        db.close()

    if failures:
        print("\nGATE FAILED:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("\nGATE PASSED")


if __name__ == "__main__":
    main()
