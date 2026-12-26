"""Dedicated SQLite store: no dependency on platform tables or migrations."""
from __future__ import annotations

import hashlib
import json
import re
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
                                CREATE TABLE IF NOT EXISTS chat_messages (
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
                );
                CREATE INDEX IF NOT EXISTS chat_messages_conversation_seq ON chat_messages(conversation_id, seq);
                CREATE TABLE IF NOT EXISTS chat_message_recovery (
                    id TEXT PRIMARY KEY,
                    source_session_id TEXT,
                    message_id TEXT NOT NULL,
                    conversation_id TEXT,
                    workspace TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    status TEXT,
                    seq INTEGER NOT NULL DEFAULT 0,
                    message_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    recovered_at REAL NOT NULL,
                    reason TEXT NOT NULL DEFAULT 'no_valid_conversation',
                    UNIQUE(source_session_id, message_id)
                );
                CREATE INDEX IF NOT EXISTS chat_message_recovery_session ON chat_message_recovery(source_session_id);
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
        from ai_chat.core.ai_chat_crm import available, session_reference

        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if workspace:
                if not self._workspace_open(db, workspace):
                    raise ChatConflict()
                # Migrate messages of expired sessions before cleanup.
                expired = [r[0] for r in db.execute("""
                    SELECT id FROM sessions WHERE expires<? AND id IN
                    (SELECT session_id FROM chat_conversations WHERE workspace=?)
                """, (time.time(), workspace)).fetchall()]
                for sid in expired:
                    self._migrate_session_messages(db, sid)
                    self._recover_orphan_session_messages(db, sid)
                # Also recover orphan sessions (no conversation) that are expired.
                orphan_expired = [r[0] for r in db.execute(
                    "SELECT id FROM sessions WHERE expires<?", (time.time(),)).fetchall()]
                for sid in orphan_expired:
                    self._recover_orphan_session_messages(db, sid)
                db.execute("""
                    DELETE FROM sessions WHERE expires<? AND id IN
                    (SELECT session_id FROM chat_conversations WHERE workspace=?)
                """, (time.time(), workspace))
                # delete orphan expired sessions too, but only after recovery
                db.execute("DELETE FROM sessions WHERE expires<? AND id NOT IN (SELECT session_id FROM chat_conversations WHERE session_id IS NOT NULL)", (time.time(),))
                count = db.execute("SELECT count(session_id) FROM chat_conversations WHERE workspace=?",
                                   (workspace,)).fetchone()[0]
            else:
                if available(db):
                    raise ChatConflict()
                expired = [r[0] for r in db.execute("SELECT id FROM sessions WHERE expires < ?", (time.time(),)).fetchall()]
                for sid in expired:
                    self._migrate_session_messages(db, sid)
                    self._recover_orphan_session_messages(db, sid)
                # recover any orphan expired sessions (no conversation) too
                for sid, in db.execute("SELECT id FROM sessions WHERE expires < ?", (time.time(),)).fetchall():
                    self._recover_orphan_session_messages(db, sid)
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
        # Prefer persistent chat_messages when available.
        conv_row = None
        try:
            with self.connect() as db2:
                if self._messages_table_exists(db2):
                    conv_row = db2.execute("SELECT id,workspace FROM chat_conversations WHERE session_id=?", (self.digest(token),)).fetchone()
                    if conv_row:
                        loaded = self._load_messages(db2, conv_row[0])
                        if loaded is not None and len(loaded) > 0:
                            messages = loaded
                        elif loaded is not None and len(loaded) == 0 and len(messages) > 0:
                            self._persist_messages(db2, conv_row[0], conv_row[1], messages)
        except Exception:
            pass
        with self.connect() as db:
            if workspace:
                _cid, scope_ids = self._scoped_conversation_ids(db, token, workspace)
                if scope_ids:
                    placeholders = ",".join("?" * len(scope_ids))
                    liked_rows = db.execute(
                        f"SELECT DISTINCT property_code FROM chat_property_likes "
                        f"WHERE workspace=? AND conversation_id IN ({placeholders})",
                        (workspace, *scope_ids),
                    ).fetchall()
                else:
                    liked_rows = []
            else:
                liked_rows = []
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
        result = {"messages": messages, "active": active}
        if workspace == CENTRAL_WORKSPACE:
            result["conversation"] = self.read_central_state(token)
        return result

    def read_central_state(self, token):
        """Load central scripted-flow state; callers must already own the session."""
        session_id = self.digest(token)
        with self.connect() as db:
            if not self._central_flow_schema(db):
                return None
            row = db.execute("SELECT state_json FROM central_chat_state WHERE session_id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def advance_scripted_intro(self, token):
        """Atomically create/deliver scheduled welcome messages exactly once."""
        session_id = self.digest(token)
        from ai_chat.core.ai_chat_flow import intro_queue, new_state
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._central_flow_schema(db):
                return False
            row = db.execute(
                "SELECT s.messages,c.id,c.customer_id,s.active,s.lease FROM sessions s JOIN chat_conversations c ON c.session_id=s.id "
                "WHERE s.id=? AND s.expires>? AND c.workspace=?",
                (session_id, now, CENTRAL_WORKSPACE),
            ).fetchone()
            if not row:
                raise ChatConflict()
            # Session polling must not clear the lease of an in-flight reply.
            # Otherwise save(final=True) cannot replace its generating placeholder.
            if row[3] and row[3] != "scripted-intro" and row[4] > now:
                return False
            messages = json.loads(row[0])
            conversation_id, customer_id = row[1], row[2]
            state_row = db.execute("SELECT state_json FROM central_chat_state WHERE session_id=?", (session_id,)).fetchone()
            state = json.loads(state_row[0]) if state_row else None
            if state is None:
                state = new_state(conversation_id, customer_id)
                if not messages:
                    state["intro_queue"] = intro_queue(now)
            elif customer_id and not state.get("customer_id"):
                state["customer_id"] = customer_id
            queue = list(state.get("intro_queue") or [])
            delivered = {item.get("id") for item in messages}
            while queue and float(queue[0].get("due_at", now + 99)) <= now:
                item = queue.pop(0)
                message = item.get("message") or {}
                if message.get("id") not in delivered:
                    messages.append(message)
                    delivered.add(message.get("id"))
            state["intro_queue"] = queue
            state["intro_started"] = bool(state.get("intro_started") or messages)
            state["last_activity"] = now
            db.execute(
                "INSERT INTO central_chat_state VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET conversation_id=excluded.conversation_id, "
                "state_json=excluded.state_json, updated_at=excluded.updated_at",
                (session_id, conversation_id, json.dumps(state, ensure_ascii=False, separators=(",", ":")), now),
            )
            next_due = float(queue[0]["due_at"]) if queue else 0
            db.execute("UPDATE sessions SET messages=?,active=?,lease=? WHERE id=?",
                       (json.dumps(messages, ensure_ascii=False), "scripted-intro" if queue else None, next_due, session_id))
            try:
                crow = db.execute("SELECT id,workspace FROM chat_conversations WHERE session_id=?", (session_id,)).fetchone()
                if crow:
                    self._persist_messages(db, crow[0], crow[1], messages)
            except Exception:
                pass
            return bool(queue)

    def reset_to_main_menu(self, token):
        """Return central flow to the route step without deleting history.

        Keeps every existing message. Resets flow state to a fresh route
        state (keeping conversation/customer ids and contact), then appends
        ONE menu-only assistant message (buttons, no welcome text/photo).
        Returns the appended message id.
        """
        session_id = self.digest(token)
        from ai_chat.core.ai_chat_flow import MAIN_MENU_BUTTONS, new_state as _new_state
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._central_flow_schema(db):
                raise ChatConflict()
            row = db.execute(
                "SELECT s.messages,c.id,c.customer_id FROM sessions s JOIN chat_conversations c ON c.session_id=s.id "
                "WHERE s.id=? AND s.expires>? AND c.workspace=?",
                (session_id, now, CENTRAL_WORKSPACE),
            ).fetchone()
            if not row:
                raise ChatConflict()
            messages = json.loads(row[0])
            conversation_id, customer_id = row[1], row[2]
            state_row = db.execute("SELECT state_json FROM central_chat_state WHERE session_id=?", (session_id,)).fetchone()
            old_state = json.loads(state_row[0]) if state_row else {}
            fresh = _new_state(conversation_id, customer_id or (old_state or {}).get("customer_id"))
            # keep identity-ish fields so contact/flow stay consistent
            for key in ("customer_id",):
                if (old_state or {}).get(key) and not fresh.get(key):
                    fresh[key] = old_state[key]
            fresh["last_activity"] = now
            fresh["intro_started"] = True
            menu_message = {
                "id": f"main-menu-{int(now * 1000)}",
                "role": "assistant",
                "content": "",
                "status": "complete",
                "buttons": list(MAIN_MENU_BUTTONS),
            }
            messages.append(menu_message)
            db.execute(
                "INSERT INTO central_chat_state VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET conversation_id=excluded.conversation_id, "
                "state_json=excluded.state_json, updated_at=excluded.updated_at",
                (session_id, conversation_id, json.dumps(fresh, ensure_ascii=False, separators=(",", ":")), now),
            )
            db.execute("UPDATE sessions SET messages=?,active=NULL,lease=0 WHERE id=?",
                       (json.dumps(messages, ensure_ascii=False), session_id))
            try:
                crow = db.execute("SELECT id,workspace FROM chat_conversations WHERE session_id=?", (session_id,)).fetchone()
                if crow:
                    self._persist_messages(db, crow[0], crow[1], messages)
            except Exception:
                pass
            return menu_message["id"]

    def save_central_state(self, token, conversation_id, state):
        """Atomically persist the central flow checkpoint and idempotency data."""
        session_id = self.digest(token)
        payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._central_flow_schema(db):
                raise ChatConflict("central_flow_migration_required")
            if not db.execute(
                "SELECT 1 FROM sessions s JOIN chat_conversations c ON c.session_id=s.id "
                "WHERE s.id=? AND s.expires>? AND c.workspace=? AND c.id=?",
                (session_id, time.time(), CENTRAL_WORKSPACE, conversation_id),
            ).fetchone():
                raise ChatConflict()
            db.execute(
                "INSERT INTO central_chat_state VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET conversation_id=excluded.conversation_id, "
                "state_json=excluded.state_json, updated_at=excluded.updated_at",
                (session_id, conversation_id, payload, time.time()),
            )

    def append_central_message(self, token, message):
        """Append an idempotent scripted/system message to a central session."""
        session_id = self.digest(token)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_use(db, token, CENTRAL_WORKSPACE):
                raise ChatConflict()
            row = db.execute("SELECT messages FROM sessions WHERE id=? AND expires>?",
                             (session_id, time.time())).fetchone()
            if not row:
                raise ChatConflict()
            messages = json.loads(row[0])
            if not any(item.get("id") == message.get("id") for item in messages):
                messages = (messages + [message])[-40:]
                db.execute("UPDATE sessions SET messages=? WHERE id=?",
                           (json.dumps(messages, ensure_ascii=False), session_id))
                try:
                    crow = db.execute("SELECT id,workspace FROM chat_conversations WHERE session_id=?", (session_id,)).fetchone()
                    if crow:
                        self._persist_messages(db, crow[0], crow[1], messages)
                except Exception:
                    pass
            return messages

    def delete_central_state(self, token):
        with self.connect() as db:
            if self._central_flow_schema(db):
                db.execute("DELETE FROM central_chat_state WHERE session_id=?", (self.digest(token),))

    @staticmethod
    def _central_flow_schema(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='central_chat_state'").fetchone() is not None

    def central_flow_ready(self):
        with self.connect() as db:
            return self._central_flow_schema(db)

    def central_visit_schema_ready(self):
        with self.connect() as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            return {"chat_central_visit_groups", "chat_central_visit_items", "chat_central_visit_selections"} <= tables

    def central_conversation_id(self, token):
        with self.connect() as db:
            row = db.execute("SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?",
                             (self.digest(token), CENTRAL_WORKSPACE)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _history_schema(db):
        cols = {row[1] for row in db.execute("PRAGMA table_info(chat_conversations)")}
        return "title" in cols

    def _visitor_id_for_token(self, db, token):
        row = db.execute("SELECT visitor_id FROM chat_conversations WHERE session_id=? AND workspace=?",
                         (self.digest(token), CENTRAL_WORKSPACE)).fetchone()
        return row[0] if row else None

    def _verified_customer_id_for_token(self, db, token):
        """Stable customer for cross-conversation access.

        Includes asserted identities (name + mobile entered by the visitor, no
        OTP). Product policy accepts exact asserted contact as the identity for
        history recovery; verified_at > 0 marks the stronger Bale-verified
        upgrade of the same row.
        """
        row = db.execute(
            "SELECT customer_id FROM chat_conversations WHERE session_id=? AND workspace=?",
            (self.digest(token), CENTRAL_WORKSPACE),
        ).fetchone()
        if not row or not row[0]:
            return None
        customer_id = row[0]
        registered = db.execute(
            "SELECT 1 FROM chat_identities WHERE workspace=? AND customer_id=? "
            "AND identity_kind='mobile' AND contact_ciphertext IS NOT NULL",
            (CENTRAL_WORKSPACE, customer_id),
        ).fetchone()
        return customer_id if registered else None

    @staticmethod
    def _history_title(messages, stored=""):
        if stored and str(stored).strip():
            return str(stored).strip()[:80]
        for msg in messages or []:
            if msg.get("role") == "user" and str(msg.get("content") or "").strip():
                return str(msg["content"]).strip().replace("\n", " ")[:80]
        for msg in messages or []:
            if msg.get("role") == "assistant" and str(msg.get("content") or "").strip():
                return str(msg["content"]).strip().replace("\n", " ")[:80]
        return "گفت‌وگوی جدید"

    @staticmethod
    def _messages_table_exists(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'").fetchone() is not None

    def _load_messages(self, db, conversation_id):
        if not conversation_id or not self._messages_table_exists(db):
            return None
        rows = db.execute("SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at", (conversation_id,)).fetchall()
        out = []
        for (raw,) in rows:
            try:
                out.append(json.loads(raw))
            except (TypeError, ValueError):
                continue
        return out

    def _persist_messages(self, db, conversation_id, workspace, messages):
        if not conversation_id or not self._messages_table_exists(db):
            return
        # replace snapshot
        db.execute("DELETE FROM chat_messages WHERE conversation_id=?", (conversation_id,))
        now = time.time()
        for index, message in enumerate(messages or []):
            if not isinstance(message, dict):
                continue
            mid = str(message.get("id") or f"msg-{conversation_id}-{index}")
            db.execute(
                "INSERT OR REPLACE INTO chat_messages(id,conversation_id,workspace,role,content,status,seq,message_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (mid, conversation_id, workspace, str(message.get("role") or "assistant"),
                 str(message.get("content") or ""), message.get("status"), index,
                 json.dumps(message, ensure_ascii=False), now, now),
            )

    def _migrate_session_messages(self, db, session_id):
        """Copy a session's messages into its attached conversation (idempotent)."""
        if not self._messages_table_exists(db):
            return
        row = db.execute("SELECT c.id,c.workspace FROM chat_conversations c WHERE c.session_id=?", (session_id,)).fetchone()
        if not row:
            return
        conversation_id, workspace = row[0], row[1]
        srow = db.execute("SELECT messages FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not srow or not srow[0]:
            return
        try:
            messages = json.loads(srow[0])
        except (TypeError, ValueError):
            messages = []
        if not isinstance(messages, list) or not messages:
            return
        # only migrate if no messages yet
        existing = db.execute("SELECT count(*) FROM chat_messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
        if existing:
            return
        self._persist_messages(db, conversation_id, workspace, messages)

    def _recover_orphan_session_messages(self, db, session_id):
        """Preserve messages of a session with no valid conversation link.

        Idempotent. Never assigns an owner or exposes via public history.
        """
        if not self._recovery_table_exists(db):
            return
        has_conv = db.execute(
            "SELECT 1 FROM chat_conversations WHERE session_id=?", (session_id,)
        ).fetchone()
        if has_conv:
            return
        srow = db.execute("SELECT messages FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not srow or not srow[0]:
            return
        try:
            messages = json.loads(srow[0])
        except (TypeError, ValueError):
            messages = []
        if not isinstance(messages, list) or not messages:
            return
        now = time.time()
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

    @staticmethod
    def _recovery_table_exists(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_message_recovery'").fetchone() is not None

    def recovered_message_count(self):
        with self.connect() as db:
            if not self._recovery_table_exists(db):
                return 0
            return db.execute("SELECT count(*) FROM chat_message_recovery").fetchone()[0]

    def list_recovered_messages(self, limit=100):
        with self.connect() as db:
            if not self._recovery_table_exists(db):
                return []
            rows = db.execute(
                "SELECT id,source_session_id,message_id,role,content,status,seq,message_json,created_at,recovered_at,reason "
                "FROM chat_message_recovery ORDER BY recovered_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            try:
                mj = json.loads(r[7])
            except (TypeError, ValueError):
                mj = None
            out.append({
                "id": r[0], "source_session_id": r[1], "message_id": r[2],
                "role": r[3], "content": r[4], "status": r[5], "seq": r[6],
                "message": mj, "created_at": r[8], "recovered_at": r[9], "reason": r[10],
            })
        return out

    def list_chat_history(self, token):
        """This visitor's conversations (newest first) for the history drawer.

        Only rows owned by the visitor behind the current token are listed;
        the visitor figure never comes from the client. Sessions that are
        still attached keep their messages; detached ones (after «گفت‌وگوی
        جدید») report an empty message list but stay listed/deletable.
        """
        with self.connect() as db:
            if not self._history_schema(db):
                return []
            visitor_id = self._visitor_id_for_token(db, token)
            if not visitor_id:
                return []
            current_sid = self.digest(token)
            verified_customer = self._verified_customer_id_for_token(db, token)
            # Deleted conversations retain a CRM row. Filter before LIMIT
            # while preserving detached history with a title or saved messages.
            owned = "c.visitor_id=?"
            params = [CENTRAL_WORKSPACE, visitor_id]
            if verified_customer:
                owned = "(c.visitor_id=? OR c.customer_id=?)"
                params.append(verified_customer)
            saved = "c.session_id IS NOT NULL OR c.title<>''"
            if self._messages_table_exists(db):
                saved += " OR EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id=c.id)"
            rows = db.execute(
                "SELECT c.id, c.session_id, c.created_at, c.title, s.messages "
                "FROM chat_conversations c LEFT JOIN sessions s ON s.id=c.session_id "
                f"WHERE c.workspace=? AND {owned} AND ({saved}) "
                "ORDER BY c.created_at DESC LIMIT 50",
                params,
            ).fetchall()
            result = []
            for cid, sid, created, title, raw in rows:
                msgs = []
                loaded = self._load_messages(db, cid) if self._messages_table_exists(db) else None
                if loaded is not None:
                    msgs = loaded
                elif raw:
                    try:
                        msgs = json.loads(raw)
                    except (TypeError, ValueError):
                        msgs = []
                # backfill if needed
                if (not loaded) and raw and self._messages_table_exists(db):
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, list) and parsed:
                            self._persist_messages(db, cid, None, parsed)
                    except (TypeError, ValueError):
                        pass
                result.append({
                    "id": cid,
                    "title": self._history_title(msgs, title),
                    "created_at": created,
                    "current": bool(sid and sid == current_sid),
                    "message_count": len(msgs),
                    "last_message": (msgs[-1].get("content") if msgs and isinstance(msgs[-1], dict) else None),
                })
            return result

    def _history_owned(self, db, token, conversation_id):
        visitor_id = self._visitor_id_for_token(db, token)
        if not visitor_id:
            return None
        verified_customer = self._verified_customer_id_for_token(db, token)
        if verified_customer:
            return db.execute(
                "SELECT session_id FROM chat_conversations WHERE id=? AND workspace=? "
                "AND (visitor_id=? OR customer_id=?)",
                (conversation_id, CENTRAL_WORKSPACE, visitor_id, verified_customer),
            ).fetchone()
        return db.execute("SELECT session_id FROM chat_conversations WHERE id=? AND visitor_id=? AND workspace=?",
                          (conversation_id, visitor_id, CENTRAL_WORKSPACE)).fetchone()

    def rename_chat_history(self, token, conversation_id, title):
        title = " ".join(str(title or "").split())[:80]
        if not title:
            raise ChatConflict()
        with self.connect() as db:
            if not self._history_schema(db) or self._history_owned(db, token, conversation_id) is None:
                raise ChatConflict()
            db.execute("UPDATE chat_conversations SET title=? WHERE id=?", (title, conversation_id))
        return {"id": conversation_id, "title": title}

    def delete_chat_history(self, token, conversation_id):
        with self.connect() as db:
            if not self._history_schema(db):
                raise ChatConflict()
            row = self._history_owned(db, token, conversation_id)
            if row is None:
                raise ChatConflict()
            sid = row[0]
            if sid:
                db.execute("DELETE FROM sessions WHERE id=?", (sid,))
                if self._central_flow_schema(db):
                    db.execute("DELETE FROM central_chat_state WHERE session_id=?", (sid,))
            if self._messages_table_exists(db):
                db.execute("DELETE FROM chat_messages WHERE conversation_id=?", (conversation_id,))
            db.execute("UPDATE chat_conversations SET session_id=NULL WHERE id=?", (conversation_id,))
            db.execute("UPDATE chat_conversations SET title='' WHERE id=?", (conversation_id,))
        return {"id": conversation_id, "deleted": True}

    def open_chat_history(self, token, conversation_id):
        """Read a past conversation's messages from persistent storage.

        Does not require an active session for that conversation.
        """
        with self.connect() as db:
            if not self._history_schema(db):
                raise ChatConflict()
            row = self._history_owned(db, token, conversation_id)
            if row is None:
                raise ChatConflict()
            sid = row[0]
            msgs = []
            if self._messages_table_exists(db):
                loaded = self._load_messages(db, conversation_id)
                if loaded is not None:
                    msgs = loaded
            # fallback to session messages if persistent empty
            if not msgs and sid:
                srow = db.execute("SELECT messages FROM sessions WHERE id=?", (sid,)).fetchone()
                if srow and srow[0]:
                    try:
                        msgs = json.loads(srow[0])
                    except (TypeError, ValueError):
                        msgs = []
                if msgs and self._messages_table_exists(db):
                    conv_row = db.execute("SELECT workspace FROM chat_conversations WHERE id=?", (conversation_id,)).fetchone()
                    ws = conv_row[0] if conv_row else None
                    self._persist_messages(db, conversation_id, ws, msgs)
            # migrate session messages if present
            if sid:
                self._migrate_session_messages(db, sid)
            if self._messages_table_exists(db):
                loaded = self._load_messages(db, conversation_id)
                if loaded is not None:
                    msgs = loaded
        return {"messages": msgs, "conversation_id": conversation_id}

    def activate_chat_history(self, token, conversation_id):
        """Atomically make a past conversation the active one for this session.

        Opening a conversation from history used to be a read-only client-side
        swap of rendered messages: the backend session stayed bound to the
        previous conversation (and its central flow state/lease), so the first
        action after opening an old empty conversation hit a 409 (stale step
        validation, in-flight lease, or conversation-id mismatch).

        This method rebinds the current session to the requested conversation,
        clears any stale lease, reconciles central_chat_state with the active
        conversation id, and resets an empty conversation to the exact fresh
        route state a new chat gets. The current conversation's messages are
        preserved in chat_messages so it remains visible in history.
        """
        from ai_chat.core.ai_chat_flow import intro_queue, new_state, transition

        now = time.time()
        sid = self.digest(token)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._history_schema(db) or not self._central_flow_schema(db):
                raise ChatConflict()
            if not self._can_use(db, token, CENTRAL_WORKSPACE):
                raise ChatConflict()
            if self._history_owned(db, token, conversation_id) is None:
                raise ChatConflict()
            cur = db.execute(
                "SELECT s.messages,c.id,c.customer_id FROM sessions s "
                "JOIN chat_conversations c ON c.session_id=s.id "
                "WHERE s.id=? AND s.expires>? AND c.workspace=?",
                (sid, now, CENTRAL_WORKSPACE),
            ).fetchone()
            target = db.execute(
                "SELECT customer_id FROM chat_conversations WHERE id=? AND workspace=?",
                (conversation_id, CENTRAL_WORKSPACE),
            ).fetchone()
            if not cur or not target:
                raise ChatConflict()
            cur_messages, cur_cid, cur_customer = cur
            target_customer = target[0]
            try:
                cur_msgs = json.loads(cur_messages)
            except (TypeError, ValueError):
                cur_msgs = []
            if not isinstance(cur_msgs, list):
                cur_msgs = []
            # Keep the outgoing conversation's messages so it stays in history.
            if cur_cid != conversation_id and cur_msgs and self._messages_table_exists(db):
                existing = db.execute(
                    "SELECT count(*) FROM chat_messages WHERE conversation_id=?", (cur_cid,)
                ).fetchone()[0]
                if not existing:
                    self._persist_messages(db, cur_cid, CENTRAL_WORKSPACE, cur_msgs)
                title_row = db.execute(
                    "SELECT title FROM chat_conversations WHERE id=?", (cur_cid,)
                ).fetchone()
                title = self._history_title(cur_msgs, title_row[0] if title_row else "")
                db.execute(
                    "UPDATE chat_conversations SET session_id=NULL, title=? WHERE id=?",
                    (title, cur_cid),
                )

            target_state = None
            owner_sid = db.execute(
                "SELECT session_id FROM chat_conversations WHERE id=?", (conversation_id,)
            ).fetchone()[0]
            if owner_sid == sid:
                state_row = db.execute(
                    "SELECT state_json FROM central_chat_state WHERE session_id=?",
                    (sid,),
                ).fetchone()
                if state_row:
                    try:
                        target_state = json.loads(state_row[0])
                    except (TypeError, ValueError):
                        target_state = None
            elif owner_sid:
                # The conversation belonged to another session (e.g. another tab).
                # Migrate its messages, carry over its flow state, and retire
                # that stale session so nothing else can write to this thread.
                state_row = db.execute(
                    "SELECT state_json FROM central_chat_state WHERE session_id=? AND conversation_id=?",
                    (owner_sid, conversation_id),
                ).fetchone()
                if state_row:
                    try:
                        target_state = json.loads(state_row[0])
                    except (TypeError, ValueError):
                        target_state = None
                self._migrate_session_messages(db, owner_sid)
                db.execute("DELETE FROM central_chat_state WHERE session_id=?", (owner_sid,))
                db.execute("DELETE FROM sessions WHERE id=?", (owner_sid,))

            msgs = self._load_messages(db, conversation_id) or []
            for message in msgs:
                if isinstance(message, dict) and message.get("status") == "generating":
                    message["status"] = "interrupted"
            has_user = any(
                isinstance(m, dict) and m.get("role") == "user"
                and str(m.get("content") or "").strip()
                for m in msgs
            )
            customer_id = target_customer or cur_customer
            if not has_user:
                # An empty old conversation must behave exactly like a healthy
                # new chat: fresh route state + a single scheduled welcome.
                msgs = []
                state = new_state(conversation_id, customer_id)
                state["intro_queue"] = intro_queue(now)
                state["intro_started"] = False
                active, lease = "scripted-intro", now
                if not target_customer and cur_customer:
                    db.execute(
                        "UPDATE chat_conversations SET customer_id=? WHERE id=?",
                        (cur_customer, conversation_id),
                    )
            else:
                if not (isinstance(target_state, dict)
                        and target_state.get("conversation_id") == conversation_id):
                    # A detached conversation lost its session-keyed checkpoint.
                    # Replay its persisted user turns through the pure state
                    # machine so the restored step matches the visible thread.
                    replayed = new_state(conversation_id, customer_id)
                    replayed["intro_started"] = True
                    for index, message in enumerate(msgs):
                        if not isinstance(message, dict) or message.get("role") != "user":
                            continue
                        text = str(message.get("content") or "").strip()
                        if not text:
                            continue
                        replayed, _result = transition(
                            replayed, text,
                            input_id=str(message.get("id") or f"replay-{index}"),
                        )
                    seen_codes = []
                    for message in msgs:
                        for card in (message.get("cards") or []) if isinstance(message, dict) else []:
                            code = str(card.get("code") or "") if isinstance(card, dict) else ""
                            if code and code not in seen_codes:
                                seen_codes.append(code)
                    replayed["sent_property_ids"] = seen_codes
                    target_state = replayed
                state = target_state
                state["conversation_id"] = conversation_id
                if customer_id and not state.get("customer_id"):
                    state["customer_id"] = customer_id
                state["intro_queue"] = []
                state["last_activity"] = now
                active, lease = None, 0
            db.execute(
                "UPDATE chat_conversations SET session_id=? WHERE id=?",
                (sid, conversation_id),
            )
            db.execute(
                "UPDATE sessions SET messages=?,active=?,lease=?,expires=? WHERE id=?",
                (json.dumps(msgs, ensure_ascii=False), active, lease, now + TTL, sid),
            )
            db.execute(
                "INSERT INTO central_chat_state VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET conversation_id=excluded.conversation_id, "
                "state_json=excluded.state_json, updated_at=excluded.updated_at",
                (sid, conversation_id, json.dumps(state, ensure_ascii=False, separators=(",", ":")), now),
            )
            self._persist_messages(db, conversation_id, CENTRAL_WORKSPACE, msgs)
        return {"messages": msgs, "conversation_id": conversation_id}

    def central_customer_id(self, token):
        with self.connect() as db:
            row = db.execute("SELECT customer_id FROM chat_conversations WHERE session_id=? AND workspace=?",
                             (self.digest(token), CENTRAL_WORKSPACE)).fetchone()
        return row[0] if row else None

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

    def register_contact(self, token, workspace, name, mobile, *, encryption_key, index_key, edit=False):
        from ai_chat.core.ai_chat_crm import ChatCRM
        return ChatCRM(self).register_chat_contact(workspace, token, name, mobile,
                                                   encryption_key=encryption_key, index_key=index_key, edit=edit)

    def begin(self, token, text, retry, workspace=None, client_message_id=None):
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
            try:
                cid = self._conversation_id(db, token, workspace)
                loaded = self._load_messages(db, cid)
                if loaded is not None and len(loaded) > len(messages):
                    messages = loaded
            except Exception:
                pass
            if not retry and client_message_id:
                if not isinstance(client_message_id, str) or not re.fullmatch(r"[a-f0-9]{24}", client_message_id):
                    raise ChatConflict("invalid_message_id")
                if any(item.get("id") == client_message_id for item in messages):
                    raise ChatConflict("duplicate_message")
            if retry:
                index = next((i for i, m in enumerate(messages) if m["id"] == retry and m["role"] == "assistant"), -1)
                if index < 1:
                    raise ChatConflict()
                messages = messages[:index]
            else:
                messages.append({"id": client_message_id or secrets.token_hex(12), "role": "user", "content": text})
            answer = {"id": secrets.token_hex(12), "role": "assistant", "content": "", "status": "generating"}
            messages.append(answer)
            messages = messages[-40:]
            db.execute("UPDATE sessions SET messages=?,active=?,lease=? WHERE id=?",
                       (json.dumps(messages), answer["id"], time.time() + 100, self.digest(token)))
            try:
                cid = self._conversation_id(db, token, workspace)
            except Exception:
                cid = None
            if cid:
                self._persist_messages(db, cid, workspace, messages)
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
            # persist to chat_messages
            try:
                # find workspace from conversations
                row = db.execute("SELECT id,workspace FROM chat_conversations WHERE session_id=?", (self.digest(token),)).fetchone()
                if row:
                    self._persist_messages(db, row[0], row[1], messages)
            except Exception:
                pass

    def delete(self, token, workspace=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_use(db, token, workspace):
                raise ChatConflict()
            sid = self.digest(token)
            if self._history_schema(db):
                _row = db.execute("SELECT s.messages,c.title FROM sessions s JOIN chat_conversations c ON c.session_id=s.id WHERE s.id=?", (sid,)).fetchone()
            else:
                _row = db.execute("SELECT s.messages,NULL FROM sessions s JOIN chat_conversations c ON c.session_id=s.id WHERE s.id=?", (sid,)).fetchone()
            self._migrate_session_messages(db, sid)
            self._recover_orphan_session_messages(db, sid)
            db.execute("DELETE FROM sessions WHERE id=?", (sid,))
            if self._central_flow_schema(db):
                db.execute("DELETE FROM central_chat_state WHERE session_id=?", (sid,))
            # A new chat must not come back with the old conversation:
            # chat_conversations.session_id is ON DELETE SET NULL, so the
            # old row survived and session_reference() returned it again
            # when GET /session created the replacement session. That is
            # why starting a new chat appeared to do nothing. Detach the
            # conversation in the same transaction so the next session
            # starts clean; customer/contact rows stay for later reuse.
            if self._history_schema(db):
                if _row:
                    try:
                        _msgs = json.loads(_row[0])
                    except (TypeError, ValueError):
                        _msgs = []
                    db.execute("UPDATE chat_conversations SET session_id=NULL, title=? WHERE session_id=?",
                               (self._history_title(_msgs, _row[1]), sid))
                else:
                    db.execute("UPDATE chat_conversations SET session_id=NULL WHERE session_id=?", (sid,))
            else:
                db.execute("UPDATE chat_conversations SET session_id=NULL WHERE session_id=?", (sid,))

    def ownership_enabled(self):
        from ai_chat.core.ai_chat_crm import available

        with self.connect() as db:
            return available(db)

    def _can_use(self, db, token, workspace):
        from ai_chat.core.ai_chat_crm import available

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
            for card in cards[:24]:
                code = str(card.get("code", ""))
                if code:
                    db.execute("INSERT OR IGNORE INTO chat_property_cards VALUES (?,?,?,?,?)",
                               (workspace, conversation_id, code,
                                json.dumps(card, ensure_ascii=False), now))
            return conversation_id

    def like_property(self, token, workspace, code):
        return self.set_property_like(token, workspace, code, True)

    def _scoped_conversation_ids(self, db, token, workspace):
        """Current conversation plus all conversations of the same visitor/customer."""
        row = db.execute(
            "SELECT id, visitor_id, customer_id FROM chat_conversations "
            "WHERE session_id=? AND workspace=?",
            (self.digest(token), workspace),
        ).fetchone()
        if not row:
            return None, []
        current_id, visitor_id, customer_id = row[0], row[1], row[2]
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_conversations'"
        ).fetchone():
            return current_id, [current_id]
        ids = [current_id]
        if visitor_id:
            for r in db.execute(
                "SELECT id FROM chat_conversations WHERE workspace=? AND visitor_id=?",
                (workspace, visitor_id),
            ):
                if r[0] not in ids:
                    ids.append(r[0])
        if customer_id and db.execute(
            "SELECT 1 FROM chat_identities WHERE workspace=? AND customer_id=? "
            "AND identity_kind='mobile' AND contact_ciphertext IS NOT NULL",
            (workspace, customer_id),
        ).fetchone():
            for r in db.execute(
                "SELECT id FROM chat_conversations WHERE workspace=? AND customer_id=?",
                (workspace, customer_id),
            ):
                if r[0] not in ids:
                    ids.append(r[0])
        return current_id, ids

    def set_property_like(self, token, workspace, code, liked):
        code = str(code).strip()
        if not code or len(code) > 32:
            raise ChatConflict()
        with self.connect() as db:
            conversation_id, scope_ids = self._scoped_conversation_ids(db, token, workspace)
            if not conversation_id:
                raise ChatConflict()
            placeholders = ",".join("?" * len(scope_ids))
            exists = db.execute(
                f"SELECT 1 FROM chat_property_cards WHERE workspace=? AND conversation_id IN ({placeholders}) "
                f"AND property_code=?",
                (workspace, *scope_ids, code),
            ).fetchone()
            if not exists:
                raise ChatConflict()
            if liked:
                db.execute("INSERT OR IGNORE INTO chat_property_likes VALUES (?,?,?,?)",
                           (workspace, conversation_id, code, time.time()))
            else:
                db.execute(
                    f"DELETE FROM chat_property_likes WHERE workspace=? AND conversation_id IN ({placeholders}) "
                    f"AND property_code=?",
                    (workspace, *scope_ids, code),
                )
            count = db.execute(
                f"SELECT COUNT(DISTINCT property_code) FROM chat_property_likes "
                f"WHERE workspace=? AND conversation_id IN ({placeholders})",
                (workspace, *scope_ids),
            ).fetchone()[0]
            return {"conversation_id": conversation_id, "property_code": code,
                    "liked": bool(liked), "liked_count": int(count)}

    def liked_property_codes(self, token, workspace):
        with self.connect() as db:
            _current, scope_ids = self._scoped_conversation_ids(db, token, workspace)
            if not scope_ids:
                return []
            placeholders = ",".join("?" * len(scope_ids))
            rows = db.execute(
                f"SELECT property_code, MIN(liked_at) FROM chat_property_likes "
                f"WHERE workspace=? AND conversation_id IN ({placeholders}) "
                f"GROUP BY property_code ORDER BY MIN(liked_at)",
                (workspace, *scope_ids),
            ).fetchall()
        return [row[0] for row in rows]

    def property_cards_by_codes(self, token, workspace, codes):
        wanted = [str(code) for code in (codes or []) if str(code)]
        if not wanted:
            return {}
        placeholders = ",".join("?" * len(wanted))
        with self.connect() as db:
            # A property keeps its details for the same visitor across
            # conversations: "Your activity" (local history) reopens ads
            # from an earlier chat, so the current-conversation check alone
            # rejected them and the dialog fell back to title/price only.
            # Cards are visible to every conversation of the same visitor
            # in this workspace; other visitors never see them.
            current_id, scope_ids = self._scoped_conversation_ids(db, token, workspace)
            if scope_ids:
                placeholders_ids = ",".join("?" * len(scope_ids))
                rows = db.execute(
                    f"SELECT property_code, card_json FROM chat_property_cards "
                    f"WHERE workspace=? AND conversation_id IN ({placeholders_ids}) "
                    f"AND property_code IN ({placeholders})",
                    (workspace, *scope_ids, *wanted),
                ).fetchall()
            else:
                rows = db.execute(
                    f"SELECT property_code, card_json FROM chat_property_cards WHERE workspace=? AND conversation_id="
                    f"(SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?) AND property_code IN ({placeholders})",
                    (workspace, self.digest(token), workspace, *wanted)).fetchall()
        found = {}
        for code, card_json in rows:
            try:
                found[str(code)] = json.loads(card_json)
            except (TypeError, ValueError):
                continue
        return found

    @staticmethod
    def _workspace_open(db, workspace):
        if workspace == CENTRAL_WORKSPACE:
            return central_available(db)
        return db.execute("SELECT 1 FROM chat_services WHERE id=? AND enabled=1 AND link_enabled=1",
                          (workspace,)).fetchone() is not None
