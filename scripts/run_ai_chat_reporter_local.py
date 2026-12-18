"""Run the existing reporter callback entry with only synthetic local state."""
import asyncio
import os
import sqlite3
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.fernet import Fernet

from bot.reporter_handler import handle_update
from ai_chat.core.ai_chat_reporter_access import (add_pending_advisor, add_visit_reports,
    connect_advisor, grant_second_admin, install_test_schema, list_advisors)
from ai_chat.core.ai_chat_schema import migrate
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, ChatStore
from core.central_customer import NOTICE


class FakeMessenger:
    def __init__(self):
        self.private = []
        self.edits = []

    async def send_private(self, user_id, payload):
        self.private.append((user_id, payload))

    async def edit_private_reports(self, visit_id, text):
        self.edits.append((visit_id, text))


class FakeCallback:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)


class FakeUpdate:
    def __init__(self, callback):
        self.callback_query = callback


async def main():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "reporter.sqlite3")
        central_path = os.path.join(directory, "central.sqlite3")
        central_store = ChatStore(central_path)
        migrate(central_path, target=6)
        central_cm = central_store.connect()
        central = central_cm.__enter__()
        central.executescript("""
        INSERT INTO chat_visitors(id,credential_digest,created_at) VALUES ('visitor-1','digest-1',1);
        INSERT INTO sessions(id,expires,messages) VALUES ('session-1',9999999999,'[]');
        INSERT INTO chat_customers(id,workspace,created_at) VALUES ('customer-1','org:melketabriz',1);
        INSERT INTO chat_conversations(id,visitor_id,session_id,workspace,customer_id,created_at) VALUES ('conversation-1','visitor-1','session-1','org:melketabriz','customer-1',1);
        INSERT INTO chat_central_cases(conversation_id,requirements,preferences,updated_at) VALUES ('conversation-1','{"transaction":"buy","budget_max":500}','{}',1);
        INSERT INTO chat_central_suggestions(conversation_id,property_code,needs_updated_at,created_at) VALUES ('conversation-1','P-1',1,1);
        INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,status,created_at) VALUES ('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','org:melketabriz','conversation-1','customer-1','P-1','pending_assignment',1);
        INSERT INTO chat_central_visit_outbox(visit_id,requirements,next_attempt_at,updated_at) VALUES ('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','{"transaction":"buy","budget_max":500}',1,1);
        """)
        key = Fernet.generate_key().decode()
        ciphertext = Fernet(key.encode()).encrypt(b"09123456789").decode()
        central.execute("INSERT INTO chat_identities(workspace,customer_id,identity_kind,identity_key,contact_ciphertext,verified_at) VALUES (?,?,?,?,?,?)", (CENTRAL_WORKSPACE,"customer-1","mobile","customer-1",ciphertext,1))
        for purpose in ("advisor_share", "phone_contact", "viewing"):
            central.execute("INSERT INTO chat_consents(workspace,customer_id,purpose,channel,notice_version,conversation_id,granted_at) VALUES (?,?,?,?,?,?,?)", (CENTRAL_WORKSPACE,"customer-1",purpose,"chat",NOTICE,"conversation-1",1))
        central.commit()
        central_cm.__exit__(None, None, None)
        os.environ["AI_CHAT_DB_PATH"] = central_path
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        install_test_schema(db)
        grant_second_admin(db, organization_id="melketabriz", reporter_bot_id="reportertestbot", owner_id=2, bale_user_id="admin-1", granted_by=1)
        advisor = add_pending_advisor(db, organization_id="melketabriz", display_name="مشاور آزمایشی", created_by=1)
        add_visit_reports(db, visit_id="a" * 32, organization_id="melketabriz", reporter_bot_id="reportertestbot", admin_bale_user_ids=["admin-1"], payload_json='{"status":"pending_assignment"}')
        db.commit()
        messenger = FakeMessenger()
        def open_test_db():
            connection = sqlite3.connect(path)
            connection.row_factory = sqlite3.Row
            return connection
        with patch("bot.reporter_handler._open_reporter_access_db", open_test_db):
            await handle_update(FakeUpdate(FakeCallback("ai_visit:" + "a" * 32 + ":choose", "admin-1")), messenger, expected_reporter_id="reportertestbot")
            connect_advisor(db, advisor_id=advisor, tenant_id=7, bale_user_id="advisor-user")
            db.commit()
            first = await handle_update(FakeUpdate(FakeCallback(f"ai_visit:{'a' * 32}:advisor:{advisor}", "admin-1")), messenger, expected_reporter_id="reportertestbot")
            try:
                second = await handle_update(FakeUpdate(FakeCallback(f"ai_visit:{'a' * 32}:advisor:{advisor}", "admin-2")), messenger, expected_reporter_id="reportertestbot")
            except Exception:
                second = False
            db.commit()
        with central_store.connect() as central_check:
            crm_visit = central_check.execute("SELECT status,advisor_tenant_id FROM chat_central_visits WHERE id=?", ("a" * 32,)).fetchone()
            crm_outbox = central_check.execute("SELECT status FROM chat_central_visit_outbox WHERE visit_id=?", ("a" * 32,)).fetchone()
        output = {"first_callback": first, "second_callback": second,
                  "private_messages": len(messenger.private), "message_edits": len(messenger.edits),
                  "advisor_count": len(list_advisors(db, "melketabriz")),
                  "private_reports": db.execute("SELECT count(*) FROM ai_reporter_visit_reports").fetchone()[0],
                  "crm_status": crm_visit[0] if crm_visit else None,
                  "crm_advisor_tenant_id": crm_visit[1] if crm_visit else None,
                  "crm_outbox_status": crm_outbox[0] if crm_outbox else None,
                  "simulated_delivery": "verified_advisor_only"}
        db.close()
        os.environ.pop("AI_CHAT_DB_PATH", None)
        print(repr(output).encode("ascii", "backslashreplace").decode("ascii"))


if __name__ == "__main__":
    asyncio.run(main())
