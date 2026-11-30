"""Focused regression checks for the V5 Bale management navigation."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from datetime import timedelta

from scripts.smoke_management import Tests as BaseTests, M, S, session_scope
from bot.owner_features import set_current_user
from sqlalchemy import select


class ManagementV5Tests(unittest.TestCase):
    # Reuse only the fixture lifecycle/helpers; do not inherit the legacy
    # test methods whose assertions intentionally describe the V4 keyboard.
    setUpClass = BaseTests.setUpClass
    setUp = BaseTests.setUp
    tearDown = BaseTests.tearDown
    bale_message = BaseTests.bale_message
    tenant = BaseTests.tenant
    invite = BaseTests.invite
    verified = BaseTests.verified

    @classmethod
    def tearDownClass(cls):
        from core.app_logging import flush_database_logs
        from core.db import engine
        flush_database_logs(3)
        engine.dispose()
    resolve = BaseTests.resolve
    @staticmethod
    def labels(mock_send):
        markup = mock_send.call_args.kwargs["reply_markup"]
        return [button.text for row in markup.inline_keyboard for button in row]

    def test_owner_main_menu_has_one_management_entry(self):
        from bot.keyboards import main_reply
        set_current_user("101")
        labels = [button.text for row in main_reply().keyboard for button in row]
        self.assertIn("🛠 مدیریت و ابزارها", labels)
        self.assertNotIn("📊 آمار بات", labels)
        self.assertNotIn("⚙️ تنظیمات من", labels)

    def test_delegated_visibility_comes_from_effective_permissions(self):
        from bot.flows import management as flow

        actor, _ = self.invite(("analytics.view", "links.create"), "303")
        with patch.object(flow, "send_text", new_callable=AsyncMock) as send, \
             patch.object(flow, "get_client", return_value=None):
            asyncio.run(flow.show(303, actor))
            labels = self.labels(send)
        self.assertIn("📊 آمار بات", labels)
        self.assertIn("🔗 لینک‌ساز", labels)
        self.assertNotIn("👥 ادمین‌ها", labels)
        self.assertNotIn("📅 ارسال زمان‌دار", labels)

    def test_denied_management_entry_is_reported_without_user_identity(self):
        from bot import handler
        from bot.flows import management as flow
        from core.app_logging import flush_database_logs
        from core.models import AppLog
        from core import management_access

        with patch.object(flow, "send_text", new_callable=AsyncMock) as send, \
             patch.object(flow, "get_client", return_value=None):
            asyncio.run(flow._management_error(999, management_access.AccessDenied("synthetic denial")))
        self.assertTrue(send.call_args.args[1])
        self.assertTrue(flush_database_logs())
        with session_scope() as db:
            row = db.scalar(select(AppLog).where(AppLog.category == "management.access_denied")
                            .order_by(AppLog.id.desc()))
        self.assertIsNotNone(row)
        self.assertEqual(row.component, "bot.management")
        self.assertNotIn("999", f"{row.message} {row.technical_detail or ''}")

    def test_operational_log_redaction_and_context_fields(self):
        from core.app_logging import log_context, record_log, flush_database_logs
        from core.models import AppLog

        with log_context(correlation_id="request-ops-test", service="worker"):
            record_log(level="ERROR", category="synthetic.failure", message="failure",
                       technical_detail="token=123456:syntheticsecret initData=private 09123456789;user_id=101;name=Private Person;username=@private;text=customer message;Authorization: Bearer synthetic-auth",
                       component="test.worker", queued=True)
        self.assertTrue(flush_database_logs())
        with session_scope() as db:
            row = db.scalar(select(AppLog).where(AppLog.category == "synthetic.failure"))
        self.assertEqual(row.service, "worker")
        self.assertEqual(row.correlation_id, "request-ops-test")
        self.assertIn("[REDACTED]", row.technical_detail)
        self.assertNotIn("syntheticsecret", row.technical_detail)
        self.assertNotIn("synthetic-auth", row.technical_detail)
        self.assertNotIn("09123456789", row.technical_detail)
        self.assertNotIn("Private Person", row.technical_detail)
        self.assertNotIn("customer message", row.technical_detail)

    def test_database_logging_failure_does_not_escape_runtime(self):
        from core import app_logging

        with patch.object(app_logging, "session_scope", side_effect=RuntimeError("database unavailable")):
            app_logging.record_log(level="ERROR", category="synthetic.db_failure", message="safe")

    def test_service_tagged_events_share_app_log(self):
        from core.app_logging import record_log, flush_database_logs
        from core.models import AppLog

        record_log(level="ERROR", category="synthetic.service", service="reporter",
                   component="test.reporter", message="synthetic service event", queued=True)
        self.assertTrue(flush_database_logs())
        with session_scope() as db:
            row = db.scalar(select(AppLog).where(AppLog.category == "synthetic.service"))
        self.assertIsNotNone(row)
        self.assertEqual((row.service, row.component), ("reporter", "test.reporter"))

    def test_queue_is_bounded_and_drops_without_blocking(self):
        from queue import Queue
        from core import app_logging

        original = app_logging._QUEUE
        bounded = Queue(maxsize=1)
        before = app_logging.dropped_log_count()
        try:
            with patch.object(app_logging, "_QUEUE", bounded), patch.object(app_logging, "_ensure_worker"):
                app_logging.record_log(level="ERROR", category="synthetic.queue", queued=True)
                app_logging.record_log(level="ERROR", category="synthetic.queue", queued=True)
                self.assertEqual(bounded.qsize(), 1)
                self.assertEqual(app_logging.dropped_log_count(), before + 1)
        finally:
            app_logging._QUEUE = original

    def test_database_retention_prunes_old_rows_in_bounded_batch(self):
        from core import app_logging
        from core.models import AppLog, utcnow

        with session_scope() as db:
            old = AppLog(level="ERROR", category="synthetic.old", message="old", created_at=utcnow() - timedelta(days=40))
            db.add(old)
            db.flush()
            old_id = old.id
        with patch.dict("os.environ", {"LOG_RETENTION_DAYS": "30"}):
            event = app_logging._event(level="INFO", category="synthetic.batch", bot_id=None,
                                       message="bounded", technical_detail="", correlation_id=None,
                                       service="worker", component="test", error_type=None,
                                       http_status=None, duration_ms=None)
            app_logging._persist_batch([event.copy() for _ in range(100)])
        with session_scope() as db:
            self.assertIsNone(db.get(AppLog, old_id))
            self.assertEqual(db.query(AppLog).filter(AppLog.category == "synthetic.batch").count(), 100)

    def test_miniapp_client_error_requires_session_and_rate_limit_is_bounded(self):
        from fastapi.testclient import TestClient
        from apps.web import main as web
        from apps.web.miniapp_routes import _allow_client_error

        with TestClient(web.app, raise_server_exceptions=False) as client:
            denied = client.post("/api/miniapp/client-error", json={"feature": "links", "error_type": "Error"})
            self.assertEqual(denied.status_code, 403)
        key = "synthetic-rate-limit-test"
        self.assertTrue(all(_allow_client_error(key) for _ in range(5)))
        self.assertFalse(_allow_client_error(key))

    def test_unhandled_web_exception_is_correlated_and_superadmin_only(self):
        from fastapi.testclient import TestClient
        from apps.web import main as web
        from core.app_logging import flush_database_logs
        from core.models import AppLog, Owner
        from core.security import hash_password, issue_session
        from core.settings import SESSION_COOKIE, SESSION_TTL_SECONDS

        async def synthetic_failure():
            raise RuntimeError("synthetic private details")

        if not any(getattr(route, "path", "") == "/__test/ops-failure" for route in web.app.routes):
            web.app.add_api_route("/__test/ops-failure", synthetic_failure, methods=["GET"])
        with TestClient(web.app, raise_server_exceptions=False) as client:
            response = client.get("/__test/ops-failure", headers={"X-Request-ID": "safe-test-request"})
            self.assertEqual(response.status_code, 500)
            self.assertEqual(client.get("/api/admin/ops/overview").status_code, 401)
            with session_scope() as db:
                owner_token = issue_session(self.owner, "owner", SESSION_TTL_SECONDS, db=db)
            client.cookies.set(SESSION_COOKIE, owner_token)
            self.assertEqual(client.get("/api/admin/ops/overview").status_code, 403)
            with session_scope() as db:
                account = Owner(username="ops_test_admin", password_hash=hash_password("synthetic"), role="superadmin")
                db.add(account)
                db.flush()
                admin_token = issue_session(account.id, "superadmin", SESSION_TTL_SECONDS, db=db)
            client.cookies.set(SESSION_COOKIE, admin_token)
            page = client.get("/admin/health")
            self.assertEqual(page.status_code, 200)
            self.assertIn("ops-dashboard", page.text)
            overview = client.get("/api/admin/ops/overview")
            if overview.status_code != 200:
                flush_database_logs()
                with session_scope() as db:
                    recent = db.scalar(select(AppLog).where(AppLog.category == "http.exception")
                                       .order_by(AppLog.id.desc()))
                self.fail(f"overview HTTP {overview.status_code}; {recent.technical_detail if recent else 'no log'}")
            from core.app_logging import record_log
            for index in range(12):
                record_log(level="ERROR", category="synthetic.filter", service="web", component="test",
                           message=f"synthetic event {index}", queued=True)
            self.assertTrue(flush_database_logs())
            events = client.get("/api/admin/ops/events?level=ERROR&service=web&category=synthetic.filter&page=2&page_size=10")
            self.assertEqual(events.status_code, 200)
            self.assertEqual(events.json()["total"], 12)
            self.assertEqual(len(events.json()["events"]), 2)
        self.assertTrue(flush_database_logs())
        with session_scope() as db:
            event = db.scalar(select(AppLog).where(AppLog.category == "http.exception",
                                                   AppLog.correlation_id == "safe-test-request"))
        self.assertIsNotNone(event)
        self.assertEqual(event.http_status, 500)
        self.assertEqual(event.error_type, "RuntimeError")
        self.assertNotIn("synthetic private details", event.technical_detail or "")
        with session_scope() as db:
            forbidden = db.scalar(select(AppLog).where(AppLog.category == "http.security", AppLog.http_status == 403)
                                  .order_by(AppLog.id.desc()))
        self.assertIsNotNone(forbidden)

    def test_publishing_jobs_snapshot_is_real_and_entity_first(self):
        key = self.verified()
        selection = {"properties": [{"code": "1", "title": "ملک"}], "missing_codes": [], "invalid_codes": []}
        with session_scope() as db:
            job = M.save_job(db, self.tenant(db), self.actor,
                             {"destination_ids": [key], "schedule_type": "daily", "local_time": "09:00"},
                             selection)
        state = S.snapshot("managed_a", self.actor, "publishing_jobs")
        self.assertTrue(any(row["id"] == job["id"] for row in state["jobs"]))

    def test_publishing_list_has_entities_before_actions(self):
        key = self.verified()
        selection = {"properties": [{"code": "1", "title": "ملک"}], "missing_codes": [], "invalid_codes": []}
        with session_scope() as db:
            M.save_job(db, self.tenant(db), self.actor,
                       {"destination_ids": [key], "schedule_type": "daily", "local_time": "09:00"}, selection)
        from bot.flows import management as flow
        with patch.object(flow, "send_text", new_callable=AsyncMock) as send, \
             patch.object(flow, "get_client", return_value=None):
            asyncio.run(flow.show(101, self.actor, "publishing_jobs"))
            labels = self.labels(send)
        self.assertTrue(any(label.startswith("برنامه 1") for label in labels))
        self.assertNotIn("⏸ توقف", labels)
        self.assertNotIn("🗑 لغو برنامه", labels)


del BaseTests


if __name__ == "__main__":
    unittest.main(verbosity=2)
