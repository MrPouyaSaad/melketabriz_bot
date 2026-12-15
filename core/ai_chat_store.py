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
        from core.ai_chat_flow import intro_queue, new_state
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._central_flow_schema(db):
                return False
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
            return bool(queue)

    def reset_to_main_menu(self, token):
        """Return central flow to the route step without deleting history.

        Keeps every existing message. Resets flow state to a fresh route
        state (keeping conversation/customer ids and contact), then appends
        ONE menu-only assistant message (buttons, no welcome text/photo).
        Returns the appended message id.
        """
        session_id = self.digest(token)
        from core.ai_chat_flow import ROUTES, new_state as _new_state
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
                "buttons": list(ROUTES.values()),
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

    def register_contact(self, token, workspace, name, mobile, *, encryption_key, index_key):
        from core.ai_chat_crm import ChatCRM
        return ChatCRM(self).register_chat_contact(workspace, token, name, mobile,
                                                   encryption_key=encryption_key, index_key=index_key)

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
            sid = self.digest(token)
            if self._central_flow_schema(db):
                db.execute("DELETE FROM central_chat_state WHERE session_id=?", (sid,))
            # A new chat must not come back with the old conversation:
            # chat_conversations.session_id is ON DELETE SET NULL, so the
            # old row survived and session_reference() returned it again
            # when GET /session created the replacement session. That is
            # why starting a new chat appeared to do nothing. Detach the
            # conversation in the same transaction so the next session
            # starts clean; customer/contact rows stay for later reuse.
            db.execute("UPDATE chat_conversations SET session_id=NULL WHERE session_id=?", (sid,))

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
            for card in cards[:24]:
                code = str(card.get("code", ""))
                if code:
                    db.execute("INSERT OR IGNORE INTO chat_property_cards VALUES (?,?,?,?,?)",
                               (workspace, conversation_id, code,
                                json.dumps(card, ensure_ascii=False), now))
            return conversation_id

    def like_property(self, token, workspace, code):
        return self.set_property_like(token, workspace, code, True)

    def set_property_like(self, token, workspace, code, liked):
        code = str(code).strip()
        if not code or len(code) > 32:
            raise ChatConflict()
        with self.connect() as db:
            conversation_id = self._conversation_id(db, token, workspace)
            exists = db.execute("SELECT 1 FROM chat_property_cards WHERE workspace=? AND conversation_id=? AND property_code=?",
                               (workspace, conversation_id, code)).fetchone()
            if not exists:
                raise ChatConflict()
            if liked:
                db.execute("INSERT OR IGNORE INTO chat_property_likes VALUES (?,?,?,?)",
                           (workspace, conversation_id, code, time.time()))
            else:
                db.execute("DELETE FROM chat_property_likes WHERE workspace=? AND conversation_id=? AND property_code=?",
                           (workspace, conversation_id, code))
            count = db.execute("SELECT COUNT(*) FROM chat_property_likes WHERE workspace=? AND conversation_id=?",
                               (workspace, conversation_id)).fetchone()[0]
            return {"conversation_id": conversation_id, "property_code": code,
                    "liked": bool(liked), "liked_count": int(count)}

    def liked_property_codes(self, token, workspace):
        with self.connect() as db:
            rows = db.execute(
                "SELECT property_code FROM chat_property_likes WHERE workspace=? AND conversation_id="
                "(SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?) ORDER BY liked_at",
                (workspace, self.digest(token), workspace)).fetchall()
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
            visitor_id = None
            current_id = None
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_conversations'"
            ).fetchone():
                row = db.execute(
                    "SELECT id, visitor_id FROM chat_conversations "
                    "WHERE session_id=? AND workspace=?",
                    (self.digest(token), workspace),
                ).fetchone()
                if row:
                    current_id, visitor_id = row[0], row[1]
            if visitor_id:
                rows = db.execute(
                    f"SELECT property_code, card_json FROM chat_property_cards "
                    f"WHERE workspace=? AND (conversation_id="
                    f"(SELECT id FROM chat_conversations WHERE session_id=? AND workspace=?) "
                    f"OR conversation_id IN "
                    f"(SELECT id FROM chat_conversations WHERE visitor_id=? AND workspace=?)) "
                    f"AND property_code IN ({placeholders})",
                    (workspace, self.digest(token), workspace, visitor_id, workspace, *wanted),
                ).fetchall()
            elif current_id:
                rows = db.execute(
                    f"SELECT property_code, card_json FROM chat_property_cards "
                    f"WHERE workspace=? AND conversation_id=? "
                    f"AND property_code IN ({placeholders})",
                    (workspace, current_id, *wanted),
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
