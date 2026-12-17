"""Recover AI Chat messages from a backup SQLite database.

Default mode is dry-run (no writes). Pass --apply to write to the target DB.
Deduplicates by message id (chat_messages) and by (source_session_id, message_id)
(chat_message_recovery). Never creates or assigns owners.
"""
import argparse
import json
import os
import sqlite3
import time
from pathlib import Path


def connect(path, write=False):
    if write:
        return sqlite3.connect(path)
    return sqlite3.connect("file:" + path + "?mode=ro", uri=True)


def backup_sessions(backup_db):
    rows = backup_db.execute("SELECT id, expires, messages FROM sessions").fetchall()
    out = []
    for sid, expires, raw in rows:
        try:
            msgs = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            msgs = []
        if not isinstance(msgs, list):
            msgs = []
        out.append((sid, expires, msgs))
    return out


def backup_conversations(backup_db):
    tables = {r[0] for r in backup_db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "chat_conversations" not in tables:
        return {}
    rows = backup_db.execute(
        "SELECT id, session_id, workspace, visitor_id, created_at FROM chat_conversations"
    ).fetchall()
    by_session = {}
    for cid, sid, ws, vid, created in rows:
        if sid:
            by_session.setdefault(sid, []).append((cid, ws, vid, created))
    return by_session


def current_conversation_exists(db, conversation_id):
    if not conversation_id:
        return False
    try:
        return db.execute(
            "SELECT 1 FROM chat_conversations WHERE id=?", (conversation_id,)
        ).fetchone() is not None
    except sqlite3.Error:
        return False


def run(backup_path, target_path, apply):
    backup_db = connect(backup_path, write=False)
    target_db = connect(target_path, write=apply)
    target_db.execute("PRAGMA foreign_keys=ON")

    conv_by_session = backup_conversations(backup_db)
    sessions = backup_sessions(backup_db)

    stats = {
        "backup_sessions": len(sessions),
        "backup_messages": sum(len(m) for _, _, m in sessions),
        "to_chat_messages": 0,
        "to_recovery": 0,
        "skipped_duplicate": 0,
        "no_conversation": 0,
    }
    plan = []

    for sid, expires, messages in sessions:
        if not messages:
            continue
        convs = conv_by_session.get(sid, [])
        # pick a conversation if any
        conv_id = convs[0][0] if convs else None
        conv_ws = convs[0][1] if convs else None
        conv_created = convs[0][3] if convs else None
        valid_conv = current_conversation_exists(target_db, conv_id)

        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            mid = str(message.get("id") or "").strip()
            if not mid:
                mid = "migrated-{}-{}".format(conv_id or sid, index)

            if valid_conv:
                # dedup by id
                exists = target_db.execute(
                    "SELECT 1 FROM chat_messages WHERE conversation_id=? AND id=?",
                    (conv_id, mid),
                ).fetchone()
                if exists:
                    stats["skipped_duplicate"] += 1
                    continue
                seq_exists = target_db.execute(
                    "SELECT 1 FROM chat_messages WHERE conversation_id=? AND seq=?",
                    (conv_id, index),
                ).fetchone()
                seq = index
                if seq_exists:
                    seq = target_db.execute(
                        "SELECT COALESCE(MAX(seq),-1)+1 FROM chat_messages WHERE conversation_id=?",
                        (conv_id,),
                    ).fetchone()[0]
                stats["to_chat_messages"] += 1
                plan.append(("chat", conv_id, conv_ws, mid, message, seq, conv_created))
            else:
                stats["no_conversation"] += 1
                # dedup by source_session_id+message_id in recovery
                exists = target_db.execute(
                    "SELECT 1 FROM chat_message_recovery WHERE source_session_id=? AND message_id=?",
                    (sid, mid),
                ).fetchone()
                if exists:
                    stats["skipped_duplicate"] += 1
                    continue
                stats["to_recovery"] += 1
                plan.append(("recovery", sid, mid, message, index))

    print("DRY RUN" if not apply else "APPLY")
    print("backup:", backup_path)
    print("target:", target_path)
    print(json.dumps(stats, indent=2, ensure_ascii=False))

    if not apply:
        backup_db.close()
        target_db.close()
        print("\nNo changes written. Re-run with --apply to write.")
        return

    now = time.time()
    target_db.execute("BEGIN IMMEDIATE")
    try:
        for item in plan:
            if item[0] == "chat":
                _, conv_id, conv_ws, mid, message, seq, conv_created = item
                base = conv_created or now
                target_db.execute(
                    "INSERT OR IGNORE INTO chat_messages"
                    "(id,conversation_id,workspace,role,content,status,seq,message_json,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        conv_id,
                        conv_ws,
                        str(message.get("role") or "assistant"),
                        str(message.get("content") or ""),
                        message.get("status"),
                        seq,
                        json.dumps(message, ensure_ascii=False),
                        base + (seq * 0.001),
                        now,
                    ),
                )
            else:
                _, sid, mid, message, index = item
                row_id = "recovery-{}-{}".format(sid, mid)
                if target_db.execute(
                    "SELECT 1 FROM chat_message_recovery WHERE id=?", (row_id,)
                ).fetchone():
                    row_id = "recovery-{}-{}-{}".format(sid, mid, index)
                target_db.execute(
                    "INSERT OR IGNORE INTO chat_message_recovery"
                    "(id,source_session_id,message_id,conversation_id,workspace,role,content,status,seq,message_json,created_at,recovered_at,reason) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        row_id,
                        sid,
                        mid,
                        None,
                        None,
                        str(message.get("role") or "assistant"),
                        str(message.get("content") or ""),
                        message.get("status"),
                        index,
                        json.dumps(message, ensure_ascii=False),
                        now,
                        now,
                        "recovered_from_backup",
                    ),
                )
        target_db.commit()
    except Exception:
        target_db.rollback()
        raise
    finally:
        backup_db.close()
        target_db.close()
    print("\nApply complete.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, help="path to backup sqlite db")
    parser.add_argument("--db", default=os.getenv("AI_CHAT_DB_PATH") or "runtime_data/ai_chat.sqlite3",
                        help="target db path")
    parser.add_argument("--apply", action="store_true", help="write changes (default dry-run)")
    args = parser.parse_args()
    run(args.backup, args.db, args.apply)


if __name__ == "__main__":
    main()