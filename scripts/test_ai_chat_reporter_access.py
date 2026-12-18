import sqlite3
import tempfile
import unittest

from ai_chat.core.ai_chat_reporter_access import (add_pending_advisor, add_visit_reports,
                                           assign_advisor_once, can_deliver_to_assigned_advisor,
                                           can_receive_report, connect_advisor, grant_second_admin,
                                           install_test_schema, list_advisors, revoke_admin,
                                           simulate_advisor_delivery)


class ReporterAccessTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        install_test_schema(self.db)

    def test_scoped_admin_and_pending_advisor(self):
        grant = grant_second_admin(self.db, organization_id="melketabriz",
                                   reporter_bot_id="reportertestbot", owner_id=2,
                                   bale_user_id="admin-2", granted_by=1)
        self.assertTrue(can_receive_report(self.db, organization_id="melketabriz",
                                           reporter_bot_id="reportertestbot", bale_user_id="admin-2"))
        self.assertFalse(can_receive_report(self.db, organization_id="other",
                                            reporter_bot_id="reportertestbot", bale_user_id="admin-2"))
        advisor = add_pending_advisor(self.db, organization_id="melketabriz",
                                      display_name="مشاور آزمایشی", created_by=2)
        self.assertEqual(list_advisors(self.db, "melketabriz")[0]["connection_status"], "pending_connection")
        with self.assertRaises(ValueError):
            add_pending_advisor(self.db, organization_id="melketabriz",
                                display_name="مشاور آزمایشی", created_by=2)
        revoke_admin(self.db, grant, 1)
        self.assertFalse(can_receive_report(self.db, organization_id="melketabriz",
                                            reporter_bot_id="reportertestbot", bale_user_id="admin-2"))
        self.assertTrue(advisor)

    def test_two_private_reports_and_single_assignment(self):
        grant_second_admin(self.db, organization_id="melketabriz", reporter_bot_id="reportertestbot",
                           owner_id=2, bale_user_id="admin-2", granted_by=1)
        grant_second_admin(self.db, organization_id="melketabriz", reporter_bot_id="reportertestbot",
                           owner_id=3, bale_user_id="admin-3", granted_by=1)
        advisor = add_pending_advisor(self.db, organization_id="melketabriz",
                                      display_name="مشاور دوم", created_by=1)
        self.assertEqual(add_visit_reports(self.db, visit_id="v1", organization_id="melketabriz",
                                           reporter_bot_id="reportertestbot",
                                           admin_bale_user_ids=["admin-2", "admin-3"],
                                           payload_json='{"status":"pending_assignment"}'), 2)
        self.assertEqual(add_visit_reports(self.db, visit_id="v1", organization_id="melketabriz",
                                           reporter_bot_id="reportertestbot",
                                           admin_bale_user_ids=["admin-2", "admin-3"],
                                           payload_json='{}'), 0)
        with self.assertRaises(ValueError):
            assign_advisor_once(self.db, visit_id="v1", organization_id="melketabriz",
                                advisor_id=advisor, assigned_by_bale_user_id="admin-2")
        connect_advisor(self.db, advisor_id=advisor, tenant_id=42, bale_user_id="advisor-user")
        assignment = assign_advisor_once(self.db, visit_id="v1", organization_id="melketabriz",
                                         advisor_id=advisor, assigned_by_bale_user_id="admin-2")
        self.assertEqual(assignment["status"], "assigned")
        self.assertTrue(can_deliver_to_assigned_advisor(self.db, visit_id="v1", organization_id="melketabriz"))
        self.assertEqual(simulate_advisor_delivery(self.db, visit_id="v1", organization_id="melketabriz")["status"], "simulated_sent")
        with self.assertRaises(ValueError):
            assign_advisor_once(self.db, visit_id="v1", organization_id="melketabriz",
                                advisor_id=advisor, assigned_by_bale_user_id="admin-3")
        self.assertFalse(can_deliver_to_assigned_advisor(self.db, visit_id="v1", organization_id="other"))

    def test_missing_dedicated_reporter_or_destination_is_recorded_without_fallback(self):
        # No grant means no private destination.  The attempt is still durable,
        # and the central reporter is not consulted by this isolated store.
        self.assertEqual(add_visit_reports(
            self.db, visit_id="v-missing", organization_id="melketabriz",
            reporter_bot_id="reportertestbot", admin_bale_user_ids=["unknown-admin"],
            payload_json='{"status":"pending_assignment"}'), 0)
        status = self.db.execute(
            "SELECT status,reason,reporter_bot_id FROM ai_reporter_visit_delivery_status "
            "WHERE visit_id=?", ("v-missing",)).fetchone()
        self.assertEqual(tuple(status), (
            "not_sent", "dedicated_reporter_or_verified_private_admin_missing", "reportertestbot"))


if __name__ == "__main__":
    unittest.main()
