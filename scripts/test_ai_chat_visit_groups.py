"""Isolated customer visit selection, request grouping, and idempotency tests."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

from ai_chat.core.ai_chat_schema import MIGRATIONS, migrate
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, ChatStore
from core.central_customer import CentralCRM, NOTICE


class VisitGroupTests(unittest.TestCase):
    def test_visit_group_migration_is_additive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.sqlite3"
            store = ChatStore(path)
            migrate(path, target=MIGRATIONS.index('013_central_visit_selection_groups.sql'))
            with store.connect() as db:
                db.execute("INSERT INTO sessions(id,expires,messages) VALUES ('preserved',9999999999,'[]')")
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'").fetchone())
            migrate(path, target=len(MIGRATIONS))
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT messages FROM sessions WHERE id='preserved'").fetchone()[0], "[]")
                self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_items'").fetchone())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "chat.sqlite3"
        self.store = ChatStore(self.path)
        migrate(self.path, target=len(MIGRATIONS))
        self.crm = CentralCRM(self.store)
        self.token = self.store.create(CENTRAL_WORKSPACE, "visit-group-fixture")
        self.crm.register_chat_contact(
            CENTRAL_WORKSPACE, self.token, "Local Test Customer", "09123456789",
            encryption_key=Fernet.generate_key(), index_key=b"test-index-key-" * 4,
        )
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            self.crm.consent(CENTRAL_WORKSPACE, self.token, purpose, NOTICE, grant=True)
        self.crm.save_needs(self.token, {"transaction":"buy", "budget_min":0, "budget_max":15_000_000_000},
                            {"contact_method":"chat", "priorities":[], "flow_answers":{"selected_path":"buy","timing":"تا یک ماه آینده"}})
        case = self.crm.customer_case(self.token)
        self.conversation_id = case["conversation_id"]
        self.codes = ["913001", "913002", "913003"]
        cards = [{"code":code,"title":f"Verified listing {index}","area_name":"Valiasr",
                  "space":90+index,"price":2_000_000_000+index,"price_text":"2 billion",
                  "images":[f"https://example.test/{code}.jpg"]} for index,code in enumerate(self.codes)]
        self.store.record_property_cards(self.token, CENTRAL_WORKSPACE, cards)
        self.crm.suggest_for_customer(self.token, case["needs_updated_at"], self.codes)

    def tearDown(self):
        self.temp.cleanup()

    def test_select_remove_refresh_confirm_single_group_and_retry(self):
        for code in self.codes:
            selected = self.crm.toggle_visit_selection(self.token, code, True)
            self.assertIn(code, [item["code"] for item in selected])
        selected = self.crm.visit_selections(self.token)
        self.assertEqual(len(selected), 3)
        self.assertEqual(selected[0]["summary"]["images"], [f"https://example.test/{selected[0]['code']}.jpg"])

        selected = self.crm.toggle_visit_selection(self.token, self.codes[1], False)
        self.assertEqual([item["code"] for item in selected], [self.codes[0], self.codes[2]])
        # A reopened Store reads the same server-side list.
        reopened = CentralCRM(ChatStore(self.path))
        self.assertEqual([item["code"] for item in reopened.visit_selections(self.token)], [self.codes[0], self.codes[2]])

        first = self.crm.confirm_visit_selections(self.token)
        self.assertEqual(first["status"], "pending_assignment")
        self.assertEqual(first["items"], 2)
        from ai_chat.core.ai_chat_crm_data import CRMData
        visit = CRMData(None, chat_path=str(self.path)).visits()["items"][0]
        self.assertEqual(visit["purchase_timing"], "تا یک ماه آینده")
        second = self.crm.confirm_visit_selections(self.token)
        self.assertEqual(second["id"], first["id"])
        self.assertTrue(second["duplicate"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_groups").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_items WHERE visit_id=?", (first["id"],)).fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM chat_central_visit_outbox WHERE visit_id=?", (first["id"],)).fetchone()[0], 1)
            row = db.execute("SELECT property_code,status FROM chat_central_visits WHERE id=?", (first["id"],)).fetchone()
            self.assertEqual(row[1], "pending_assignment")

    def test_unqualified_and_empty_request_are_rejected(self):
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            self.crm.consent(CENTRAL_WORKSPACE, self.token, purpose, NOTICE, grant=False)
        with self.assertRaises(Exception):
            self.crm.confirm_visit_selections(self.token)

    def test_unshown_property_cannot_be_selected(self):
        with self.assertRaises(Exception):
            self.crm.toggle_visit_selection(self.token, "999999", True)


if __name__ == "__main__":
    unittest.main()
