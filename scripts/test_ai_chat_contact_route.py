"""Isolated HTTP regression for public AI Chat contact intake."""
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ai_chat.web.ai_chat_app import app
from ai_chat.web import ai_chat_routes as routes
from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import ChatStore


class ContactRouteTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        path = Path(self.temporary.name) / "chat.sqlite3"
        self.store = ChatStore(path)
        migrate(path, target=len(MIGRATIONS))
        self.patches = [
            patch.object(routes, "store", return_value=self.store),
            patch.object(routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", Fernet.generate_key().decode()),
            patch.object(routes, "AI_CHAT_CONTACT_INDEX_KEY", secrets.token_urlsafe(32)),
            # This suite covers contact intake on the legacy central flow;
            # scripted auto-start has its own acceptance tests and must not
            # leak in from the developer's local .env.
            patch.dict("os.environ", {
                "ADVISOR24_CENTRAL_CHAT_ENABLED": "1",
                "AI_CHAT_SCRIPTED_FLOW_ENABLED": "0",
            }),
        ]
        for item in self.patches:
            item.start()
        self.client = TestClient(app, headers={"X-AI-Chat": "1"})

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def test_valid_contact_over_http(self):
        self.assertTrue(self.client.get("/ai-chat/session").json()["contact_required"])
        self.assertEqual(self.client.post("/ai-chat/messages", json={"message": "سلام"}).status_code, 403)
        response = self.client.post("/ai-chat/contact", json={"name": "کاربر آزمایشی", "mobile": "+989123456789"})
        self.assertEqual(response.status_code, 200, response.json())
        self.assertFalse(self.client.get("/ai-chat/session").json()["contact_required"])
        self.assertEqual(self.client.get("/ai-chat/session").json()["messages"], [])
        second = self.client.post("/ai-chat/contact", json={"name": "نام آزمایشی دوم", "mobile": "۰۹۱۲۳۴۵۶۷۸۹"})
        self.assertEqual(second.status_code, 200, second.json())
        token = self.client.cookies.get("advisor24_org_chat_session")
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET messages=? WHERE id=?",
                       ('[{"id":"synthetic","role":"user","content":"پیام نشست قبلی"}]', self.store.digest(token)))
        with TestClient(app, headers={"X-AI-Chat": "1"}) as returning:
            self.assertTrue(returning.get("/ai-chat/session").json()["contact_required"])
            again = returning.post("/ai-chat/contact", json={"name": "نام آزمایشی دیگر", "mobile": "09123456789"})
            self.assertEqual(again.status_code, 200, again.json())
            self.assertEqual(returning.get("/ai-chat/session").json()["messages"], [])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chat_customers").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM chat_customer_intake").fetchone()[0], 2)

    def test_bad_contact_is_rejected_without_unlocking_chat(self):
        self.client.get("/ai-chat/session")
        for name, mobile in (("  ", "09123456789"), ("کاربر آزمایشی", "09123")):
            with self.subTest(valid_name=bool(name.strip())):
                response = self.client.post("/ai-chat/contact", json={"name": name, "mobile": mobile})
                self.assertEqual(response.status_code, 422)
        self.assertTrue(self.client.get("/ai-chat/session").json()["contact_required"])

    def test_invalid_key_is_not_reported_as_invalid_customer_input(self):
        self.client.get("/ai-chat/session")
        with patch.object(routes, "AI_CHAT_CONTACT_ENCRYPTION_KEY", "x" * 44):
            response = self.client.post("/ai-chat/contact", json={"name": "کاربر آزمایشی", "mobile": "09123456789"})
        self.assertEqual(response.status_code, 503, response.json())


if __name__ == "__main__":
    unittest.main()
