"""Dedicated SQLite store: no dependency on platform tables or migrations."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

TTL = 86400
CENTRAL_WORKSPACE = "org:melketabriz"


def central_available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visits'").fetchone() is not None


class ChatConflict(Exception):
    pass


class ChatLimit(Exception):
    pass


class ChatStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, expires REAL NOT NULL, messages TEXT NOT NULL,
                    active TEXT, lease REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS quotas (
                    id TEXT PRIMARY KEY, start REAL NOT NULL, count INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS chat_property_cards (
                    workspace TEXT NOT NULL, conversation_id TEXT NOT NULL, property_code TEXT NOT NULL,
                    card_json TEXT NOT NULL, sent_at REAL NOT NULL,
                    PRIMARY KEY(workspace, conversation_id, property_code));
                CREATE TABLE IF NOT EXISTS chat_property_likes (
                    workspace TEXT NOT NULL, conversation_id TEXT NOT NULL, property_code TEXT NOT NULL,
                    liked_at REAL NOT NULL,
                    PRIMARY KEY(workspace, conversation_id, property_code));
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()

    def quota(self, key, maximum, period):
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM quotas WHERE start < ?", (now - 86400,))
            row = db.execute("SELECT start,count FROM quotas WHERE id=?", (key,)).fetchone()
            start, count = row if row and now - row[0] < period else (now, 0)
            if count >= maximum:
                raise ChatLimit()
            db.execute("INSERT OR REPLACE INTO quotas VALUES (?,?,?)", (key, start, count + 1))

    def create(self, workspace=None, visitor_token=None):
        from core.ai_chat_crm import available, session_reference

        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if workspace:
                if not self._workspace_open(db, workspace):
                    raise ChatConflict()
                # Keep unclaimed legacy records out of automatic cleanup.
                db.execute("""
                    DELETE FROM sessions WHERE expires<? AND id IN
                    (SELECT session_id FROM chat_conversations WHERE workspace=?)
                """, (time.time(), workspace))
                count = db.execute("SELECT count(session_id) FROM chat_conversations WHERE workspace=?",
                                   (workspace,)).fetchone()[0]
            else:
                if available(db):
                    raise ChatConflict()
                db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
                count = db.execute("SELECT count(*) FROM sessions").fetchone()[0]
            if count >= 10000:
                raise ChatLimit()
            db.execute("INSERT INTO sessions(id,expires,messages) VALUES (?,?,?)",
                       (self.digest(token), time.time() + TTL, "[]"))
            if workspace:
                visitor = self.digest(workspace + ":" + visitor_token)
                session_reference(db, self.digest(token), visitor, workspace)
        return token

    def read(self, token, workspace=None):
        with self.connect() as db:
            if not self._can_use(db, token, workspace):
                return None
            row = db.execute("SELECT messages,active,lease FROM sessions WHERE id=? AND expires>?",
                             (self.digest(token), time.time())).fetchone()
        if row is None:
            return None
        messages = json.loads(row[0])
        with self.connect() as db:
            liked_rows = db.execute(
                "SELECT property_code FROM chat_property_likes WHERE workspace=? AND conversation_id=(SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?)",
                (workspace, self.digest(token), workspace),
            ).fetchall() if workspace else []
        liked = {item[0] for item in liked_rows}
        if liked:
            for message in messages:
                cards = message.get("cards")
                if isinstance(cards, list):
                    for card in cards:
                        if str(card.get("code", "")) in liked:
                            card["liked"] = True
        active = bool(row[1] and row[2] > time.time())
        if not active:
            for message in messages:
                if message.get("status") == "generating":
                    message["status"] = "interrupted"
        return {"messages": messages, "active": active}

    def contact_status(self, token, workspace):
        with self.connect() as db:
            row = db.execute("SELECT customer_id FROM chat_conversations WHERE session_id=? AND workspace=?",
                             (self.digest(token), workspace)).fetchone()
            if not row:
                raise ChatConflict()
            complete = bool(row[0] and db.execute(
                "SELECT 1 FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                (workspace, row[0])).fetchone())
            return {"contact_required": not complete}

    def register_contact(self, token, workspace, name, mobile, *, encryption_key, index_key):
        from core.ai_chat_crm import ChatCRM
        return ChatCRM(self).register_chat_contact(workspace, token, name, mobile,
                                                   encryption_key=encryption_key, index_key=index_key)

    def begin(self, token, text, retry, workspace=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_use(db, token, workspace):
                raise ChatConflict()
            if workspace == CENTRAL_WORKSPACE:
                conversation = db.execute("SELECT customer_id FROM chat_conversations WHERE session_id=? AND workspace=?",
                                          (self.digest(token), workspace)).fetchone()
                if not conversation or not conversation[0] or not db.execute(
                    "SELECT 1 FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                    (workspace, conversation[0])).fetchone():
                    raise ChatConflict("contact_required")
            row = db.execute("SELECT messages,active,lease FROM sessions WHERE id=? AND expires>?",
                             (self.digest(token), time.time())).fetchone()
            if not row or row[1] and row[2] > time.time():
                raise ChatConflict()
            messages = json.loads(row[0])
            if retry:
                index = next((i for i, m in enumerate(messages) if m["id"] == retry and m["role"] == "assistant"), -1)
                if index < 1:
                    raise ChatConflict()
                messages = messages[:index]
            else:
                messages.append({"id": secrets.token_hex(12), "role": "user", "content": text})
            answer = {"id": secrets.token_hex(12), "role": "assistant", "content": "", "status": "generating"}
            messages.append(answer)
            messages = messages[-40:]
            db.execute("UPDATE sessions SET messages=?,active=?,lease=? WHERE id=?",
                       (json.dumps(messages), answer["id"], time.time() + 100, self.digest(token)))
        history, size = [], 0
        for message in reversed(messages[:-1]):
            size += len(message["content"])
            if size > 24000:
                break
            if message["content"]:
                history.insert(0, {"role": message["role"], "content": message["content"]})
        while history and history[0]["role"] != "user":
            history.pop(0)
        return messages, history, answer

    def save(self, token, messages, answer, final=False):
        with self.connect() as db:
            db.execute("UPDATE sessions SET messages=?,active=?,lease=? WHERE id=? AND active=?",
                       (json.dumps(messages), None if final else answer["id"], 0 if final else time.time() + 100,
                        self.digest(token), answer["id"]))

    def delete(self, token, workspace=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_use(db, token, workspace):
                raise ChatConflict()
            db.execute("DELETE FROM sessions WHERE id=?", (self.digest(token),))

    def ownership_enabled(self):
        from core.ai_chat_crm import available

        with self.connect() as db:
            return available(db)

    def _can_use(self, db, token, workspace):
        from core.ai_chat_crm import available

        if not workspace:
            return not available(db)
        if workspace == CENTRAL_WORKSPACE:
            return central_available(db) and db.execute(
                "SELECT 1 FROM chat_conversations WHERE session_id=? AND workspace=?",
                (self.digest(token), workspace)).fetchone() is not None
        return db.execute("""
            SELECT 1 FROM chat_conversations c JOIN chat_services s ON s.id=c.workspace
            WHERE c.session_id=? AND s.id=? AND s.enabled=1 AND s.link_enabled=1
        """, (self.digest(token), workspace)).fetchone() is not None

    def _conversation_id(self, db, token, workspace):
        row = db.execute("SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?",
                         (self.digest(token), workspace)).fetchone()
        if not row:
            raise ChatConflict()
        return row[0]

    def record_property_cards(self, token, workspace, cards):
        now = time.time()
        with self.connect() as db:
            conversation_id = self._conversation_id(db, token, workspace)
            for card in cards[:3]:
                code = str(card.get("code", ""))
                if code:
                    db.execute("INSERT OR IGNORE INTO chat_property_cards VALUES (?,?,?,?,?)",
                               (workspace, conversation_id, code,
                                json.dumps(card, ensure_ascii=False), now))
            return conversation_id

    def like_property(self, token, workspace, code):
        code = str(code).strip()
        if not code or len(code) > 32:
            raise ChatConflict()
        with self.connect() as db:
            conversation_id = self._conversation_id(db, token, workspace)
            exists = db.execute("SELECT 1 FROM chat_property_cards WHERE workspace=? AND conversation_id=? AND property_code=?",
                               (workspace, conversation_id, code)).fetchone()
            if not exists:
                raise ChatConflict()
            db.execute("INSERT OR IGNORE INTO chat_property_likes VALUES (?,?,?,?)",
                       (workspace, conversation_id, code, time.time()))
            return {"conversation_id": conversation_id, "property_code": code, "liked": True}

    @staticmethod
    def _workspace_open(db, workspace):
        if workspace == CENTRAL_WORKSPACE:
            return central_available(db)
        return db.execute("SELECT 1 FROM chat_services WHERE id=? AND enabled=1 AND link_enabled=1",
                          (workspace,)).fetchone() is not None
