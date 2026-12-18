"""Role panel data regression tests. No configured database or external transport."""
import unittest

from sqlalchemy import create_engine

from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
from ai_chat.core.ai_chat_crm_data import CRMData, shares, subject_hash


class PanelDataTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        self.work = AdvisorWorkRepository(self.engine)

    def test_parallel_first_panel_reads(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            engine = create_engine("sqlite:///" + str(Path(folder) / "panel.sqlite3"))
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    results = list(pool.map(lambda _: CRMData(engine).list_shares("test"), range(8)))
                self.assertTrue(all(result["items"] == [] for result in results))
            finally:
                engine.dispose()

    def test_dashboard_and_manager_followup_boundaries(self):
        for i in range(10):
            self.work.create_note("mine", {"body": str(i), "next_followup_at": 100 + i}, 80 + i)
        self.work.create_note("mine", {"body": "unscheduled"}, 95)
        self.work.create_note("other", {"body": "private", "next_followup_at": 95}, 90)
        summary = self.work.dashboard("mine", 102)
        self.assertEqual((summary["my_notes"], summary["due_followups"]), (11, 3))
        self.assertEqual([n["next_followup_at"] for n in summary["upcoming"]], list(range(103, 108)))
        self.assertEqual(len(summary["recent_notes"]), 5)
        self.assertEqual(summary["recent_notes"][0]["body"], "unscheduled")
        scope = {"mine": "advisor1"}
        self.assertEqual(self.work.manager_followups(scope, due_at=102), 3)
        rows = self.work.manager_followups(scope)
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(x["advisor"] == "advisor1" and "body" not in x for x in rows))
        self.assertEqual(self.work.manager_followups({}), [])

    def test_manager_shares_omit_private_notes_and_other_teams(self):
        data = CRMData(self.engine, {})
        data.ensure_schema()
        with self.engine.begin() as conn:
            for subject, code in [("mine", "123"), ("other", "456")]:
                conn.execute(shares.insert().values(advisor_subject_hash=subject_hash(subject),
                             customer_id="customer", property_code=code, created_at=100, note="private"))
        self.assertEqual(data.list_shares(managed_subjects=[])["items"], [])
        rows = data.list_shares(managed_subjects=["mine"])["items"]
        self.assertEqual(rows, [{"customer_id": "customer", "property_code": "123", "created_at": 100}])
        self.assertEqual(data.list_shares(advisor_subject="other")["items"][0]["property_code"], "456")


if __name__ == "__main__":
    unittest.main()
