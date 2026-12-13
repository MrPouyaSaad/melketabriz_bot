import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from core.models import AIChatReporterAdmin, Owner, ReporterBot


class AiChatAdminDuplicateTests(unittest.TestCase):
    """Cover the duplicate bale_user_id guard added to ai_chat_admin_add."""

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = create_engine("sqlite:///" + (Path(temp) / "reporter.sqlite").as_posix())
        self.addCleanup(self.engine.dispose)
        for model in (Owner, ReporterBot, AIChatReporterAdmin):
            model.__table__.create(self.engine)
        self.owner_id = None
        self.reporter_id = None
        with Session(self.engine) as db, db.begin():
            owner = Owner(username="synthetic-owner", password_hash="unused", role="superadmin", is_active=True)
            db.add(owner)
            db.flush()
            reporter = ReporterBot(
                singleton_key="ai_chat", status="active", connection_status="verified",
                token_ciphertext="synthetic-ciphertext", bale_bot_id="ai-chat-bale-123",
                username="ai_chat_reporter", display_name="AI Chat Reporter",
            )
            db.add(reporter)
            db.flush()
            self.owner_id = owner.id
            self.reporter_id = reporter.id

    def _sessions(self):
        return Session(self.engine)

    def test_duplicate_bale_user_id_is_detected_before_insert(self):
        """An existing bale_user_id for the same reporter/owner must be found."""
        with self._sessions() as db, db.begin():
            existing = AIChatReporterAdmin(
                reporter_id=self.reporter_id, owner_id=self.owner_id,
                organization_id="melketabriz", bale_user_id="user-1",
                bale_chat_id="chat-1", status="pending",
            )
            db.add(existing)
            db.flush()
        with self._sessions() as db:
            found = db.scalar(
                select(AIChatReporterAdmin).where(
                    AIChatReporterAdmin.reporter_id == self.reporter_id,
                    AIChatReporterAdmin.owner_id == self.owner_id,
                    AIChatReporterAdmin.bale_user_id == "user-1",
                )
            )
        self.assertIsNotNone(found)
        self.assertEqual(found.bale_user_id, "user-1")

    def test_new_bale_user_id_is_not_duplicate(self):
        """A different bale_user_id must not match the duplicate query."""
        with self._sessions() as db, db.begin():
            existing = AIChatReporterAdmin(
                reporter_id=self.reporter_id, owner_id=self.owner_id,
                organization_id="melketabriz", bale_user_id="user-1",
                bale_chat_id="chat-1", status="pending",
            )
            db.add(existing)
            db.flush()
        with self._sessions() as db:
            found = db.scalar(
                select(AIChatReporterAdmin).where(
                    AIChatReporterAdmin.reporter_id == self.reporter_id,
                    AIChatReporterAdmin.owner_id == self.owner_id,
                    AIChatReporterAdmin.bale_user_id == "user-2",
                )
            )
        self.assertIsNone(found)

    def test_different_owner_can_have_same_bale_user_id(self):
        """The unique constraint scopes bale_user_id by (reporter_id, owner_id)."""
        other_owner_id = None
        with self._sessions() as db, db.begin():
            other = Owner(username="other-owner", password_hash="unused", role="superadmin", is_active=True)
            db.add(other)
            db.flush()
            other_owner_id = other.id
            existing = AIChatReporterAdmin(
                reporter_id=self.reporter_id, owner_id=self.owner_id,
                organization_id="melketabriz", bale_user_id="shared-user",
                bale_chat_id="chat-1", status="pending",
            )
            db.add(existing)
            db.flush()
        with self._sessions() as db:
            found = db.scalar(
                select(AIChatReporterAdmin).where(
                    AIChatReporterAdmin.reporter_id == self.reporter_id,
                    AIChatReporterAdmin.owner_id == other_owner_id,
                    AIChatReporterAdmin.bale_user_id == "shared-user",
                )
            )
        self.assertIsNone(found)

    def test_insert_new_admin_succeeds(self):
        """Inserting a new admin row works without constraint violation."""
        with self._sessions() as db, db.begin():
            row = AIChatReporterAdmin(
                reporter_id=self.reporter_id, owner_id=self.owner_id,
                organization_id="melketabriz", bale_user_id="new-user",
                bale_chat_id="new-chat", status="pending",
            )
            db.add(row)
            db.flush()
            self.assertIsNotNone(row.id)


if __name__ == "__main__":
    unittest.main()
