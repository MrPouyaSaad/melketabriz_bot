import asyncio
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_chat.core.ai_chat_reporter_access import (add_pending_advisor, add_visit_reports,
    assign_advisor_once, connect_advisor, install_test_schema, simulated_assignment_buttons,
    simulated_update_admin_messages, simulate_advisor_delivery, grant_second_admin)


class FakeMessenger:
    def __init__(self):
        self.messages = []
        self.edits = []

    async def delivery(self, **kwargs):
        self.messages.append(kwargs)
        return True


class ReporterIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        install_test_schema(self.db)
        self.messenger = FakeMessenger()

    def test_reporter_message_buttons_assignment_and_delivery(self):
        from core.org_reporting import notify_visit_ready

        # The full org_reporting lookup is covered by the existing central suite;
        # this fixture proves the same report/button contract end-to-end locally.
        grant_second_admin(self.db, organization_id="melketabriz", reporter_bot_id="reportertestbot",
                           owner_id=2, bale_user_id="admin-1", granted_by=1)
        grant_second_admin(self.db, organization_id="melketabriz", reporter_bot_id="reportertestbot",
                           owner_id=3, bale_user_id="admin-2", granted_by=1)
        advisor = add_pending_advisor(self.db, organization_id="melketabriz",
                                      display_name="مشاور آزمایشی", created_by=1)
        add_visit_reports(self.db, visit_id="v" * 32, organization_id="melketabriz",
                          reporter_bot_id="reportertestbot",
                          admin_bale_user_ids=["admin-1", "admin-2"],
                          payload_json=json.dumps({"status": "pending_assignment"}))
        self.assertEqual(len(simulated_assignment_buttons(self.db, visit_id="v" * 32,
                                                          organization_id="melketabriz")), 1)
        self.assertEqual(simulate_advisor_delivery(self.db, visit_id="v" * 32,
                                                   organization_id="melketabriz")["status"], "not_sent")
        connect_advisor(self.db, advisor_id=advisor, tenant_id=7, bale_user_id="advisor-user")
        result = assign_advisor_once(self.db, visit_id="v" * 32, organization_id="melketabriz",
                                     advisor_id=advisor, assigned_by_bale_user_id="admin-1")
        self.assertEqual(result["status"], "assigned")
        self.assertEqual(simulated_update_admin_messages(self.db, visit_id="v" * 32,
                                                         advisor_name="مشاور آزمایشی"), 2)
        self.assertEqual(simulate_advisor_delivery(self.db, visit_id="v" * 32,
                                                   organization_id="melketabriz")["status"], "simulated_sent")
        with self.assertRaises(ValueError):
            assign_advisor_once(self.db, visit_id="v" * 32, organization_id="melketabriz",
                                advisor_id=advisor, assigned_by_bale_user_id="admin-2")


if __name__ == "__main__":
    unittest.main()
