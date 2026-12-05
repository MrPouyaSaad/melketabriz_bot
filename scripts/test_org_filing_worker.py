import os
import unittest
from unittest.mock import patch

from sqlalchemy import select

from apps.web import dot_console, org_core_routes as routes
from core.models import AdminAudit
from core.org_core import Role
from scripts import org_filing_worker as worker
from scripts.test_org_core import OrgCoreFixture


class FilingWorkerTests(OrgCoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bind_fixture()
        with self.sessions() as db:
            AdminAudit.__table__.create(db.connection())
        self.enterContext(patch.object(worker, "session_scope", self.sessions))
        self.lock = self.enterContext(patch.object(worker, "LifetimeLock", autospec=True)).return_value
        self.lock.acquire.return_value = True

    def mission(self, key, codes):
        return routes.create_filing_or_specialist_mission(routes.CreateMission(
            assignee=Role.FILING_MANAGER, title="Synthetic", brief="Test worker", request_key=key,
            filing=routes.FilingPlan(codes=codes, priority="normal", deadline="2099-01-01T00:00:00Z",
                                     acceptance_criteria="Report unresolved checks")), Role.CEO)

    def test_revision_and_crash_resume_without_duplicate_report(self):
        mission = self.mission("dotbridge-test-run-1", ["990001101"])
        ref = mission["id"]
        with patch.object(dot_console, "fixture", side_effect=RuntimeError("test interruption")):
            with self.assertRaises(RuntimeError):
                worker.process(ref)
        self.assertEqual(routes.read_mission(ref, Role.CEO)["status"], "running")
        self.assertEqual(worker.process(ref)["version"], 1)
        self.assertIsNone(worker.process(ref))
        completed = routes.read_mission(ref, Role.CEO)
        routes.review_filing_report(ref, routes.FilingReview(revision=completed["revision"],
                                    decision="changes_requested", feedback="Recheck publication"), Role.CEO)
        result = worker.process(ref)
        self.assertEqual(result["version"], 2)
        self.assertIn("Recheck publication", result["gaps"])
        self.assertEqual(result["items"][0]["decision"], "needs_review")
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(AdminAudit).where(
                AdminAudit.target == ref, AdminAudit.action == "filing_agent.reported")).all()), 2)

    def test_does_not_read_non_console_codes_or_manual_claims(self):
        ordinary = self.mission("ordinary-test-001", ["990001101"])
        invalid = self.mission("dotbridge-test-run-2", ["123"])
        manual = self.mission("dotbridge-test-run-3", ["990001101"])
        routes.record_progress(manual["id"], routes.Progress(revision=1, status="running"), Role.FILING_MANAGER)
        with patch.object(dot_console, "fixture") as lookup:
            for entry in (ordinary, invalid, manual):
                self.assertIsNone(worker.process(entry["id"]))
            lookup.assert_not_called()

    def test_competing_worker_does_not_read_queue(self):
        self.lock.acquire.return_value = False
        with patch.object(worker, "eligible") as queue:
            self.assertIsNone(worker.process("a" * 32))
            queue.assert_not_called()

    def test_production_database_is_not_accepted(self):
        with patch.dict(os.environ, {"ADVISOR24_STAGING_FILING_AGENT": "1",
                                    "ADVISOR24_FILING_AGENT_MISSION_ID": "a" * 32,
                                    "BOT_ENVIRONMENT": "production",
                                    "DATABASE_URL": "postgresql://localhost/production"}, clear=True):
            with self.assertRaises(SystemExit):
                worker.staging_target()
