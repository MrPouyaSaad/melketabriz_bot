"""Phase A tests for the Divar collector foundation. No network access.

Covers: disposable DB creation, job creation, atomic claim, double-claim
prevention, checkpoint/resume, cancel, crash recovery, deduplication,
per-host rate limiting, safe stop on access restriction, and additive-migration
compatibility with both SQLite and PostgreSQL.
"""
from __future__ import annotations

from datetime import timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-divar-phase-a-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'main.db').as_posix()}",
                  APP_SECRET_KEY="divar-phase-a-test-only")

from sqlalchemy import inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from divar_collector import policy, selectors
from divar_collector.models import (
    Base, DivarCrawlJob, DivarCrawlError, DivarPost, DivarQueueTask, DivarWorker,
    now,
)
from divar_collector import queue
from divar_collector.store import Store, Limits, digest

SEARCH_URL = "https://divar.ir/s/tabriz/buy-apartment?q=ولیعصر"


def make_store():
    store = Store(f"sqlite:///{(Path(TEMP.name) / (uuid4().hex + '.db')).as_posix()}",
                  Limits(request_interval=0.001, deadline_seconds=1, lease_seconds=5))
    store.migrate()
    return store


def enqueue(store, key=None, url=SEARCH_URL):
    return queue.enqueue(store, submission_key=key or uuid4().hex, search_url=url,
                         query_fingerprint=digest(url), policy_version=policy.POLICY_VERSION,
                         parser_version=selectors.PARSER_VERSION, query_text="ولیعصر")


class DivarFoundation(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.addCleanup(self.store.close)

    def test_01_disposable_database_and_all_tables(self):
        tables = set(inspect(self.store.engine).get_table_names())
        for name in ("divar_crawl_jobs", "divar_crawl_pages", "divar_posts",
                     "divar_post_observations", "divar_crawl_errors",
                     "divar_queue_tasks", "divar_worker_slots", "divar_source_rates",
                     "divar_workers"):
            self.assertIn(name, tables)

    def test_02_job_creation_and_idempotent_submission(self):
        job = enqueue(self.store, key="stable-key-01")
        again = enqueue(self.store, key="stable-key-01")
        self.assertEqual(job["id"], again["id"])
        self.assertEqual(job["status"], "queued")
        with self.store.session() as db:
            self.assertEqual(db.scalar(select(DivarQueueTask).where(DivarQueueTask.job_id == job["id"])).status, "pending")

    def test_03_atomic_claim_and_no_double_claim(self):
        job = enqueue(self.store)
        first = queue.claim(self.store, "worker-a")
        self.assertIsNotNone(first)
        self.assertEqual(first["job_id"], job["id"])
        # The single slot is held and the only task is running: no second claim.
        self.assertIsNone(queue.claim(self.store, "worker-b"))
        with self.store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "running")

    def test_04_checkpoint_resume_preserves_first_seen(self):
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "w")
        queue.checkpoint(self.store, claimed, pages_seen=2, cards_seen=10,
                         new_posts=3, state={"page_sequence": 2, "last_seen_post_id": "gakvkyPJ"})
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.pages_seen, 2)
            self.assertEqual(row.new_posts, 3)
            self.assertIn("gakvkyPJ", row.checkpoint_json)
        # A stale worker (wrong token) cannot checkpoint.
        stale = dict(claimed, token=uuid4().hex)
        with self.assertRaises(queue.QueueError):
            queue.checkpoint(self.store, stale, pages_seen=99)

    def test_05_cancel_fences_running_worker(self):
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "w")
        queue.cancel(self.store, job["id"])
        with self.store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "cancelled")
            self.assertEqual(db.get(DivarQueueTask, claimed["id"]).status, "cancelled")
        # The cancelled worker can no longer checkpoint or complete.
        with self.assertRaises(queue.QueueError):
            queue.checkpoint(self.store, claimed, pages_seen=1)

    def test_06_recovery_after_worker_crash(self):
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "crashed")
        with self.store.session() as db:
            db.get(DivarQueueTask, claimed["id"]).lease_until = now() - timedelta(seconds=1)
        self.assertEqual(queue.recover(self.store), 1)
        with self.store.session() as db:
            self.assertEqual(db.get(DivarQueueTask, claimed["id"]).status, "retry")
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "queued")
            self.assertEqual(db.scalar(select(DivarCrawlError)).error_code, "worker_crash")
        # A recovered job can be claimed again with a fresh lease token once due.
        with self.store.session() as db:
            db.get(DivarQueueTask, claimed["id"]).available_at = now() - timedelta(seconds=1)
        second = queue.claim(self.store, "replacement")
        self.assertIsNotNone(second)
        self.assertNotEqual(second["token"], claimed["token"])

    def test_07_deduplication_by_source_post_id(self):
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "w")
        first = queue.upsert_post(self.store, claimed, source_post_id="gakvkyPJ",
                                  canonical_url="https://divar.ir/v/x/gakvkyPJ",
                                  parser_version=selectors.PARSER_VERSION,
                                  title_raw="آپارتمان ولیعصر", price_text_raw="۲۶,۵۰۰,۰۰۰,۰۰۰ تومان")
        # Re-sighting the same post must not create a duplicate row.
        second = queue.upsert_post(self.store, claimed, source_post_id="gakvkyPJ",
                                   canonical_url="https://divar.ir/v/x/gakvkyPJ",
                                   parser_version=selectors.PARSER_VERSION,
                                   price_text_raw="۲۷,۰۰۰,۰۰۰,۰۰۰ تومان")
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["post_id"], second["post_id"])
        self.assertEqual(first["first_seen_at"], second["first_seen_at"])
        with self.store.session() as db:
            self.assertEqual(db.scalar(select(DivarPost)).source_post_id, "gakvkyPJ")
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 1)
            # Missing numeric stays NULL, not zero.
            self.assertIsNone(db.scalar(select(DivarPost)).price_amount_normalized)

    def test_08_rate_limit_per_host(self):
        first = enqueue(self.store, url=SEARCH_URL)
        second = enqueue(self.store, key=uuid4().hex, url="https://divar.ir/s/tabriz/buy-apartment?q=اولجائی‌لار")
        a = queue.claim(self.store, "a")
        self.assertEqual(queue.rate_wait(self.store, a), 0)
        queue.fail(self.store, a, "rate_limited", retry_after=60)
        b = queue.claim(self.store, "b")
        self.assertEqual(b["job_id"], second["id"])
        self.assertGreater(queue.rate_wait(self.store, b), 50)

    def test_09_safe_stop_on_access_restriction(self):
        self.assertTrue(policy.inspect_response(403).blocked)
        self.assertTrue(policy.inspect_response(429).blocked)
        self.assertTrue(policy.inspect_response(401).blocked)
        self.assertEqual(policy.inspect_response(403).stop_reason, "BLOCKED_BY_SOURCE")
        self.assertTrue(policy.inspect_response(200, "<title>attention required</title>").blocked)
        self.assertFalse(policy.inspect_response(200, "<a class='kt-post-card__action'>x</a>").blocked)
        # A blocked job stops terminally with no automatic retry.
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "w")
        queue.record_error(self.store, claimed, stage="fetch", error_code="BLOCKED_BY_SOURCE", http_status=403)
        queue.fail(self.store, claimed, "BLOCKED_BY_SOURCE", retryable=False, stop_reason="BLOCKED_BY_SOURCE")
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.status, "failed")
            self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")

    def test_10_policy_defaults_disabled(self):
        snapshot = policy.policy_snapshot()
        self.assertEqual(snapshot["policy_version"], policy.POLICY_VERSION)
        # Live fetch and browser rendering default to disabled.
        for name in ("DIVAR_COLLECTOR_ENABLED", "DIVAR_COLLECTOR_LIVE_FETCH", "DIVAR_COLLECTOR_BROWSER"):
            os.environ.pop(name, None)
        self.assertFalse(policy.enabled())
        self.assertFalse(policy.live_fetch_enabled())
        self.assertFalse(policy.browser_renderer_enabled())

    def test_11_migration_is_additive_and_portable(self):
        migration = (ROOT / "deploy" / "migrations" / "20261129_0001_divar_collector.sql").read_text(encoding="utf-8")
        self.assertIn("-- advisor24: additive", migration.splitlines()[0])
        lowered = migration.lower()
        for forbidden in ("drop table", "truncate", "delete from", "create or replace"):
            self.assertNotIn(forbidden, lowered)
        # Every model table compiles to valid PostgreSQL DDL.
        for table in Base.metadata.sorted_tables:
            ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
            self.assertIn("CREATE TABLE", ddl)

    def test_12_repeatable_migration_preserves_data(self):
        job = enqueue(self.store)
        claimed = queue.claim(self.store, "w")
        queue.upsert_post(self.store, claimed, source_post_id="keepme",
                          canonical_url="https://divar.ir/v/x/keepme",
                          parser_version=selectors.PARSER_VERSION)
        before = set(inspect(self.store.engine).get_table_names())
        self.store.close()
        self.store.migrate()
        self.store.migrate()
        self.assertEqual(before, set(inspect(self.store.engine).get_table_names()))
        with self.store.session() as db:
            self.assertEqual(db.scalar(select(DivarPost)).source_post_id, "keepme")

    def test_13_no_runtime_dependency(self):
        # The collector must not import runtime, bots, CRM or pricing modules.
        for filename in ("models.py", "store.py", "queue.py", "policy.py", "selectors.py"):
            text = (ROOT / "divar_collector" / filename).read_text(encoding="utf-8")
            for forbidden in ("core.runtime", "core.publishing", "bot.", "core.golden", "import intelligence"):
                self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)