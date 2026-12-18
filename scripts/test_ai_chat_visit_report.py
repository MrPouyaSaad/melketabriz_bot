import asyncio
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch, AsyncMock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from core import reporter
from core.models import (AIChatReporterAdmin, Owner, ReporterBot,
                         ReporterDeliveryLog, Tenant)


class VisitWorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_delivery_never_claims_or_sends(self):
        from ai_chat.core import ai_chat_visit_worker as worker
        with patch.dict(os.environ, {"ADVISOR24_AI_CHAT_REPORTER_ENABLED": "0"}), patch.object(worker, 'notify_ai_chat_visit_ready', new_callable=AsyncMock) as send:
            from unittest.mock import Mock
            crm = Mock()
            self.assertEqual(await worker.process_visits(crm, source_bot_id='fixture'), 0)
            crm.claim_visit_report.assert_not_called()
            send.assert_not_awaited()
        with patch.dict(os.environ, {"ADVISOR24_AI_CHAT_REPORTER_ENABLED": "0"}), patch.object(reporter, 'session_scope') as sessions, patch.object(reporter, 'default_client_factory') as client:
            self.assertFalse(await reporter.deliver_ai_chat_visit_report(visit_id='pending-fixture', text='private'))
            self.assertFalse(await reporter.deliver_ai_chat_visit_to_advisor(visit_id='fixture', advisor_id=1, database_path='absent', text='private'))
            sessions.assert_not_called()
            client.assert_not_called()
    async def test_worker_recovers_and_waits_for_shutdown(self):
        from ai_chat.core import ai_chat_visit_worker as worker
        stop = asyncio.Event()
        calls = []
        async def process(*args, **kwargs):
            calls.append(kwargs['source_bot_id'])
            if len(calls) == 1:
                raise RuntimeError('fixture-private-detail')
            stop.set()
        with patch.object(worker, 'process_visits', side_effect=process), self.assertLogs(worker.__name__, level='ERROR') as logs:
            await asyncio.wait_for(worker.supervise(object(), source_bot_id='fixture-source', stopping=stop, poll_seconds=0.001), timeout=1)
        self.assertEqual(calls, ['fixture-source', 'fixture-source'])
        self.assertNotIn('fixture-private-detail', '\n'.join(logs.output))

    async def test_already_stopped_worker_does_not_claim_or_send(self):
        from ai_chat.core import ai_chat_visit_worker as worker
        stop = asyncio.Event(); stop.set()
        with patch.object(worker, 'process_visits', new_callable=AsyncMock) as process:
            await worker.supervise(object(), source_bot_id='fixture-source', stopping=stop)
        process.assert_not_awaited()


class _Transport:
    def __init__(self):
        self.sent = []

    async def send_message(self, destination, text, reply_markup=None):
        self.sent.append((destination, text))
        return True

    async def aclose(self):
        return None


class AiChatVisitReportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ADVISOR24_AI_CHAT_REPORTER_ENABLED": "1"}))
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = create_engine("sqlite:///" + (Path(temp) / "isolated.sqlite").as_posix())
        self.addCleanup(self.engine.dispose)
        for model in (Owner, Tenant, ReporterBot, AIChatReporterAdmin,
                      ReporterDeliveryLog):
            model.__table__.create(self.engine)

        @contextmanager
        def sessions():
            with Session(self.engine) as db, db.begin():
                yield db

        self.sessions = sessions
        self.enterContext(patch.object(reporter, "session_scope", sessions))

        self.owner_id = None
        with self.sessions() as db:
            owner = Owner(username="synthetic-owner", password_hash="unused", role="owner", is_active=True)
            db.add(owner)
            db.flush()
            self.owner_id = owner.id

    def _reporter(self, *, singleton_key="ai_chat", status="active", connection_status="verified",
                  token_ciphertext="synthetic-ciphertext", bale_bot_id="ai-chat-reporter-bale-id"):
        with self.sessions() as db:
            rep = ReporterBot(singleton_key=singleton_key, status=status,
                              connection_status=connection_status,
                              token_ciphertext=token_ciphertext, bale_bot_id=bale_bot_id,
                              username="ai_chat_reporter", display_name="AI Chat Reporter")
            db.add(rep)
            db.flush()
            return rep.id

    def _admin(self, reporter_id, *, bale_chat_id="synthetic-admin-chat", status="verified"):
        with self.sessions() as db:
            admin = AIChatReporterAdmin(reporter_id=reporter_id, owner_id=self.owner_id,
                                        organization_id="melketabriz", bale_user_id="synthetic-admin-user",
                                        bale_chat_id=bale_chat_id, status=status)
            db.add(admin)
            db.flush()
            return admin.id

    def _run(self, coro):
        return asyncio.run(coro)

    def test_returns_false_when_no_ai_chat_reporter(self):
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=_Transport()):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="hello"))
        self.assertFalse(result)

    def test_returns_false_when_reporter_not_active(self):
        self._reporter(status="inactive")
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=_Transport()):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="hello"))
        self.assertFalse(result)

    def test_returns_false_when_reporter_no_token(self):
        self._reporter(token_ciphertext=None)
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=_Transport()):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="hello"))
        self.assertFalse(result)

    def test_returns_false_when_no_verified_admin(self):
        self._reporter()
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=_Transport()):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="hello"))
        self.assertFalse(result)

    def test_returns_true_when_reporter_and_verified_admin(self):
        reporter_id = self._reporter()
        self._admin(reporter_id)
        transport = _Transport()
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=transport):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="سلام 🌷"))
        self.assertTrue(result)
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(transport.sent[0][0], "synthetic-admin-chat")
        self.assertIn("سلام 🌷", transport.sent[0][1])
        with self.sessions() as db:
            log = db.scalar(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.event_type == "ai_chat.visit.ready"))
            self.assertIsNotNone(log)
            self.assertEqual(log.status, "delivered")

    def test_idempotent_when_already_delivered(self):
        reporter_id = self._reporter()
        admin_id = self._admin(reporter_id)
        with self.sessions() as db:
            db.add(ReporterDeliveryLog(reporter_id=reporter_id, tenant_id=None,
                                       bale_owner_id="synthetic-admin-user",
                                       event_type="ai_chat.visit.ready",
                                       status="delivered", payload_text="old",
                                       attempts=1,
                                       idempotency_key=f"ai-chat-visit:v1:admin:{admin_id}"))
            db.flush()
        transport = _Transport()
        with patch("core.reporter.decrypt_ai_chat_reporter_token", return_value="token"), \
             patch("core.reporter.default_client_factory", return_value=transport):
            result = self._run(reporter.deliver_ai_chat_visit_report(visit_id="v1", text="hello"))
        self.assertTrue(result)
        self.assertEqual(len(transport.sent), 0)


if __name__ == "__main__":
    unittest.main()
