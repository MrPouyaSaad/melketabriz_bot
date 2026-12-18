"""Isolated AI Chat Reporter tests. No network transport or production database."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

from ai_chat.core.ai_chat_reporting import process_due_reports
from core.models import Tenant
from scripts.test_ai_chat_crm import OwnershipTests


class ReportingTests(OwnershipTests):
    def test_two_advisors_owner_only_and_cross_access(self):
        _, a_identity, a_lead = self.lead(self.alpha, "alpha-request-0001")
        _, b_identity, b_lead = self.lead(self.beta, "beta-request-00001")
        calls = []

        async def send(**kwargs):
            calls.append(kwargs)
            return True

        count = asyncio.run(process_due_reports(
            self.crm, platform_session_scope=self.session_scope, delivery=send))
        self.assertEqual(count, 2)
        self.assertEqual({call["tenant_id"] for call in calls}, {11, 22})
        for call in calls:
            self.assertEqual(call["event_type"], "ai_chat.lead")
            self.assertNotIn("شماره: 123", call["text"])
        self.assertEqual(asyncio.run(process_due_reports(
            self.crm, platform_session_scope=self.session_scope, delivery=send)), 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.client.get(
            f"/panel/ai-chat/alpha/reports/{b_lead}", headers=self.headers(1)).status_code, 404)
        self.assertEqual(self.client.get(
            f"/panel/ai-chat/beta/reports/{a_lead}", headers=self.headers(1)).status_code, 404)
        self.assertEqual(self.crm.report_delivery(self.alpha["id"], a_lead)["status"], "sent")
        self.assertEqual(self.crm.report_delivery(self.beta["id"], b_lead)["status"], "sent")

    def test_idempotent_intake_and_retry_after_outage(self):
        token, _, lead = self.lead(self.alpha, "alpha-request-0002")
        self.assertEqual(self.crm.create_or_update_lead(
            self.alpha["id"], token, "alpha-request-0002", {"transaction": "buy"}), lead)
        self.assertEqual(self.crm.create_or_update_lead(
            self.alpha["id"], token, "alpha-request-0003", {"transaction": "rent"}), lead)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chat_report_outbox").fetchone()[0], 1)
        calls = []

        async def send(**kwargs):
            calls.append(kwargs)
            return len(calls) == 2

        self.assertEqual(asyncio.run(process_due_reports(
            self.crm, platform_session_scope=self.session_scope, delivery=send)), 1)
        self.assertEqual(self.crm.report_delivery(self.alpha["id"], lead)["status"], "failed")
        with self.store.connect() as db:
            db.execute("UPDATE chat_report_outbox SET next_attempt_at=0 WHERE lead_id=?", (lead,))
        self.assertEqual(asyncio.run(process_due_reports(
            self.crm, platform_session_scope=self.session_scope, delivery=send)), 1)
        self.assertEqual(calls[0]["idempotency_key"], calls[1]["idempotency_key"])
        self.assertEqual(self.crm.report_delivery(self.alpha["id"], lead)["attempts"], 2)

    def test_stale_processing_lease_reclaimed_without_new_report(self):
        _, _, lead = self.lead(self.alpha, "alpha-request-0005")
        first = self.crm.claim_report()
        self.assertEqual(first["lead_id"], lead)
        with self.store.connect() as db:
            db.execute("UPDATE chat_report_outbox SET updated_at=0 WHERE id=?", (first["id"],))
        second = self.crm.claim_report()
        self.assertEqual(second["id"], first["id"])
        self.assertNotEqual(second["lease_id"], first["lease_id"])
        self.assertEqual(second["attempts"], 2)

    def test_phone_requires_current_consent_and_is_never_in_report_text(self):
        from ai_chat.core.ai_chat_reporting import format_lead_report
        workspace = self.alpha["id"]
        token = self.store.create(workspace, "phone-visitor")
        key = Fernet.generate_key()
        self.crm.link_verified_identity(workspace, token, "mobile", "09123456789",
                                        encryption_key=key, index_key=b"a" * 32)
        self.crm.consent(workspace, token, "advisor_share", "v1", grant=True)
        lead = self.crm.create_or_update_lead(workspace, token, "phone-request-001", {"transaction": "rent"})
        self.assertIsNone(self.crm.report_payload(workspace, lead, encryption_key=key)["phone"])
        self.crm.consent(workspace, token, "phone_contact", "v1", grant=True)
        payload = self.crm.report_payload(workspace, lead, encryption_key=key)
        self.assertEqual(payload["phone"], "09123456789")
        self.assertNotIn("09123456789", format_lead_report(payload))
        self.crm.consent(workspace, token, "phone_contact", "v1", grant=False)
        self.assertIsNone(self.crm.report_payload(workspace, lead, encryption_key=key)["phone"])

    def test_ownership_drift_and_consent_withdrawal_block_send(self):
        token, _, lead = self.lead(self.alpha, "alpha-request-0004")
        delivery = AsyncMock(return_value=True)
        with self.session_scope() as db:
            db.get(Tenant, 11).owner_id = 2
        asyncio.run(process_due_reports(self.crm, platform_session_scope=self.session_scope, delivery=delivery))
        delivery.assert_not_awaited()
        self.assertEqual(self.crm.report_delivery(self.alpha["id"], lead)["last_error"],
                         "ownership_changed")
        with self.session_scope() as db:
            db.get(Tenant, 11).owner_id = 1
        self.crm.consent(self.alpha["id"], token, "advisor_share", "v1", grant=False)
        with self.store.connect() as db:
            db.execute("UPDATE chat_report_outbox SET next_attempt_at=0 WHERE lead_id=?", (lead,))
        asyncio.run(process_due_reports(self.crm, platform_session_scope=self.session_scope, delivery=delivery))
        delivery.assert_not_awaited()
        self.assertEqual(self.crm.report_delivery(self.alpha["id"], lead)["last_error"],
                         "consent_required")

    def test_reporter_event_never_fans_out(self):
        import core.reporter as reporter
        owner = AsyncMock(return_value=True)
        with patch.object(reporter, "_deliver_owner_report", owner), patch.object(
                reporter, "_deliver_recipient", AsyncMock(side_effect=AssertionError("fanout"))):
            self.assertTrue(asyncio.run(reporter.deliver_report(
                tenant_id=11, event_type="ai_chat.lead", text="fixture",
                idempotency_key="fixture", expected_owner_id=1)))
        self.assertEqual(owner.await_args.kwargs["expected_owner_id"], 1)


if __name__ == "__main__":
    unittest.main()
