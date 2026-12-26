"""Regression: opening an old empty conversation must behave like a fresh chat.

Before the fix, GET /ai-chat/history/{id} only returned rendered messages and
left the backend session bound to the previous conversation (and its flow
state/lease), so selecting «خرید» produced HTTP 409. Activation rebinds the
session, reconciles central_chat_state, and resets empty conversations to the
same route state a new chat starts from.
"""
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ai_chat.core.ai_chat_flow import MAIN_MENU_BUTTONS, ROUTES, new_state
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore
from ai_chat.web import ai_chat_routes
from ai_chat.web.ai_chat_app import app


class HistoryActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ai-chat-activate-")
        self.path = Path(self.temp.name) / "chat.sqlite3"
        self.store = ChatStore(self.path)
        migrate(self.path, target=len(MIGRATIONS))
        self.env = patch.dict(os.environ, {
            "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
            "AI_CHAT_SCRIPTED_FLOW_ENABLED": "1",
        })
        self.env.start()
        self.store_patch = patch.object(ai_chat_routes, "store", return_value=self.store)
        self.store_patch.start()
        self.key_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode())
        self.index_patch = patch.object(ai_chat_routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32))
        self.key_patch.start()
        self.index_patch.start()
        self.llm_patch = patch("apps.web.central_conversation.central_answer",
                               side_effect=AssertionError("LLM path called"))
        self.llm_patch.start()

    def tearDown(self):
        self.llm_patch.stop()
        self.index_patch.stop()
        self.key_patch.stop()
        self.store_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def _post_ok(self, client, payload):
        response = client.post("/ai-chat/messages", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.text

    def test_old_empty_conversation_and_buy_behave_like_fresh_chat(self):
        with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
            client.get("/ai-chat/session")
            self.assertEqual(client.post("/ai-chat/contact", json={
                "name": "کاربر تست", "mobile": "09123456789"
            }).status_code, 200)
            token = client.cookies.get("advisor24_org_chat_session")
            old_id = self.store.central_conversation_id(token)
            self.assertTrue(old_id)

            # «گفت‌وگوی جدید» detaches the current conversation and creates a
            # fresh session/conversation, leaving an old empty row in history.
            self.assertEqual(client.delete("/ai-chat/session").status_code, 200)
            self.assertEqual(client.get("/ai-chat/session").status_code, 200)
            new_token = client.cookies.get("advisor24_org_chat_session")
            self.assertNotEqual(token, new_token)
            current_id = self.store.central_conversation_id(new_token)
            self.assertNotEqual(old_id, current_id)

            history = client.get("/ai-chat/history").json()["chats"]
            old_entry = next((c for c in history if c["id"] == old_id), None)
            self.assertIsNotNone(old_entry)
            self.assertTrue(old_entry["message_count"] <= 1)
            self.assertFalse(any(
                m.get("role") == "user"
                for m in self.store.open_chat_history(new_token, old_id)["messages"]
            ))

            # Put the current session into an action-only step with a live
            # lease: without activation, buying would hit HTTP 409.
            stale = new_state(current_id, self.store.central_customer_id(new_token))
            stale["current_step"] = "area"
            stale["selected_path"] = "buy"
            self.store.save_central_state(new_token, current_id, stale)
            with self.store.connect() as db:
                db.execute("UPDATE sessions SET active=?,lease=? WHERE id=?",
                           ("in-flight", 1e12, ChatStore.digest(new_token)))

            activate = client.post(f"/ai-chat/history/{old_id}/activate", json={})
            self.assertEqual(activate.status_code, 200, activate.text)
            self.assertTrue(activate.json()["activated"])
            self.assertEqual(activate.json()["conversation_id"], old_id)

            session = client.get("/ai-chat/session").json()
            self.assertEqual(session["conversation"]["conversation_id"], old_id)
            self.assertEqual(session["conversation"]["current_step"], "route")
            self.assertFalse(session["contact_required"])
            self.assertFalse(session.get("active"))
            welcome = [m for m in session["messages"] if m.get("id") == "flow-welcome"]
            self.assertEqual(len(welcome), 1)
            self.assertEqual(set(welcome[0]["buttons"]), set(MAIN_MENU_BUTTONS))

            stream = self._post_ok(client, {"message": ROUTES["buy"], "message_id": "a" * 24})
            self.assertIn("event: done", stream)
            state = self.store.read_central_state(new_token)
            self.assertEqual(state["conversation_id"], old_id)
            self.assertEqual(state["selected_path"], "buy")
            self.assertNotEqual(state["current_step"], "route")
            self.assertEqual(self.store.central_conversation_id(new_token), old_id)

    def test_non_empty_conversation_keeps_its_step_and_binding(self):
        with TestClient(app, headers={"X-AI-Chat": "1"}) as client:
            client.get("/ai-chat/session")
            self.assertEqual(client.post("/ai-chat/contact", json={
                "name": "کاربر تست", "mobile": "09123456789"
            }).status_code, 200)
            token = client.cookies.get("advisor24_org_chat_session")
            first_id = self.store.central_conversation_id(token)
            self._post_ok(client, {"message": ROUTES["buy"], "message_id": "b" * 24})
            first_state = self.store.read_central_state(token)
            self.assertNotEqual(first_state["current_step"], "route")

            # Start a new chat, then reopen the earlier non-empty conversation.
            self.assertEqual(client.delete("/ai-chat/session").status_code, 200)
            self.assertEqual(client.get("/ai-chat/session").status_code, 200)
            new_token = client.cookies.get("advisor24_org_chat_session")
            self.assertNotEqual(new_token, token)
            activate = client.post(f"/ai-chat/history/{first_id}/activate", json={})
            self.assertEqual(activate.status_code, 200, activate.text)
            self.assertTrue(len(activate.json()["messages"]) > 1)

            session = client.get("/ai-chat/session").json()
            self.assertEqual(session["conversation"]["conversation_id"], first_id)
            self.assertEqual(session["conversation"]["current_step"], first_state["current_step"])
            self.assertEqual(self.store.central_conversation_id(new_token), first_id)
            # Valid action for the preserved step must not return 409.
            valid_label = next(iter([
                "سرمایه‌گذاری", "آپارتمان", "۱۵ میلیارد تومان"
            ]))
            response = client.post("/ai-chat/messages", json={"message": valid_label, "message_id": "c" * 24})
            self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main()
