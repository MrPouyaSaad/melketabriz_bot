"""Phase C tests: worker/service/monitor. Fully offline (injected fetch).

Covers the full job path with HTML fixtures, multi-page, detail tasks, dedup,
price change, manual stop, resume from checkpoint, crash recovery, no concurrent
run, CAPTCHA/403/429 safe stop, DB/parse errors, SIGTERM safe stop, heartbeat,
and import-does-not-run. Phase A and B suites must still pass separately.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from uuid import uuid4

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-divar-phase-c-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'main.db').as_posix()}",
                  APP_SECRET_KEY="divar-phase-c-test-only",
                  DIVAR_COLLECTOR_ENABLED="1")

from sqlalchemy import func, select

from divar_collector import fetcher, policy, queue, service
from divar_collector.models import (DivarCrawlError, DivarCrawlJob, DivarPost,
                                    DivarPostObservation, DivarWorker, now)
from divar_collector.store import Store, Limits
from divar_collector.worker import Worker, RunLimits

PAGE1 = """
<html><body>
<a class="kt-post-card__action" href="/v/example/gakvkyPJ">
  <div class="kt-post-card__title">آپارتمان ولیعصر</div>
  <div class="kt-post-card__description">۲۶,۵۰۰,۰۰۰,۰۰۰ تومان</div>
</a>
<a rel="next" href="/s/tabriz/buy-apartment?page=2">بعدی</a>
</body></html>
"""
PAGE2 = """
<html><body>
<a class="kt-post-card__action" href="/v/example/abc12345">
  <div class="kt-post-card__title">آپارتمان رشدیه</div>
  <div class="kt-post-card__description">۱۲,۰۰۰,۰۰۰,۰۰۰ تومان</div>
</a>
</body></html>
"""
DETAIL = """
<html><body>
<h1 class="kt-page-title__title">فروش آپارتمان ۱۵۵ متری</h1>
<dl>
  <div class="kt-group-row"><dt>متراژ</dt><dd>۱۵۵</dd></div>
  <div class="kt-group-row"><dt>سال ساخت</dt><dd>۱۴۰۰</dd></div>
  <div class="kt-group-row"><dt>قیمت کل</dt><dd>۲۶,۵۰۰,۰۰۰,۰۰۰ تومان</dd></div>
  <div class="kt-group-row"><dt>پارکینگ</dt><dd>دارد</dd></div>
</dl>
</body></html>
"""


class Resp:
    def __init__(self, status=200, body="", final_url="https://divar.ir/s/tabriz/buy-apartment"):
        self.status_code = status
        self._body = body.encode("utf-8")
        self.headers = {"Content-Type": "text/html"}
        self.url = final_url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, chunk_size):
        yield self._body


def make_store():
    store = Store(f"sqlite:///{(Path(TEMP.name) / (uuid4().hex + '.db')).as_posix()}",
                  Limits(request_interval=0.001, deadline_seconds=1, lease_seconds=60,
                         max_pages_per_job=10))
    store.migrate()
    return store


def make_fetch(pages, details=None, block=None):
    """Return a fetch(url, throttle) that serves fixtures by page number."""
    calls = {"n": 0, "urls": []}

    def _fetch(url, throttle):
        calls["urls"].append(url)
        if block is not None:
            return block
        if "/v/" in url:  # detail
            body = (details or {}).get(url, DETAIL)
            return fetcher.FetchResult(url=url, status_code=200, content_type="text/html",
                                       body=body, elapsed_ms=1, redirected=False, final_url=url)
        page = pages[calls["n"]] if calls["n"] < len(pages) else pages[-1]
        calls["n"] += 1
        return fetcher.FetchResult(url=url, status_code=200, content_type="text/html",
                                   body=page, elapsed_ms=1, redirected=False, final_url=url)
    return _fetch, calls


class WorkerLifecycle(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.addCleanup(self.store.close)

    def _job(self, **kw):
        return service.create_job(self.store, submission_key=kw.pop("submission_key", uuid4().hex),
                                  query_text="ولیعصر", **kw)

    def test_01_full_run_with_fixture(self):
        job = self._job(max_pages=5)
        fetch, calls = make_fetch([PAGE1, PAGE2])
        worker = Worker(self.store, fetch=fetch)
        self.assertTrue(worker.once())
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.status, "incomplete")
            self.assertEqual(row.stop_reason, "POSSIBLE_END_UNCONFIRMED")
            self.assertEqual(db.scalar(select(func.count()).select_from(DivarPost)), 2)

    def test_02_multi_page_and_detail_tasks(self):
        job = self._job(max_pages=5, detail_fetch_enabled=True)
        fetch, calls = make_fetch([PAGE1, PAGE2])
        Worker(self.store, fetch=fetch, detail_fetch=fetch).once()
        with self.store.session() as db:
            self.assertGreaterEqual(db.get(DivarCrawlJob, job["id"]).pages_seen, 2)
            # detail fetched for the new posts
            self.assertGreaterEqual(db.get(DivarCrawlJob, job["id"]).details_fetched, 1)

    def test_03_new_post_saved_and_no_duplicate(self):
        job = self._job(max_pages=5)
        fetch, _ = make_fetch([PAGE1, PAGE2])
        Worker(self.store, fetch=fetch).once()
        # Re-run a fresh job over the same fixture: dedup by source_post_id.
        job2 = self._job(max_pages=5)
        fetch2, _ = make_fetch([PAGE1, PAGE2])
        Worker(self.store, fetch=fetch2).once()
        with self.store.session() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(DivarPost)), 2)

    def test_04_price_change_recorded(self):
        job = self._job(max_pages=5)
        fetch, _ = make_fetch([PAGE1])
        Worker(self.store, fetch=fetch).once()
        changed = PAGE1.replace("۲۶,۵۰۰,۰۰۰,۰۰۰", "۲۷,۰۰۰,۰۰۰,۰۰۰")
        job2 = self._job(max_pages=5)
        fetch2, _ = make_fetch([changed])
        Worker(self.store, fetch=fetch2).once()
        with self.store.session() as db:
            post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == "gakvkyPJ"))
            self.assertEqual(post.price_text_raw, "۲۷,۰۰۰,۰۰۰,۰۰۰ تومان")
            self.assertGreaterEqual(db.scalar(select(func.count()).select_from(DivarPostObservation)), 2)

    def test_05_manual_stop_then_resume_from_checkpoint(self):
        job = self._job(max_pages=5)
        service.pause_job(self.store, job["id"])
        with self.store.session() as db:
            self.assertEqual(service.persisted_to_state(db.get(DivarCrawlJob, job["id"]).status), service.PAUSED)
        # Paused job is not claimed.
        fetch, _ = make_fetch([PAGE1])
        self.assertFalse(Worker(self.store, fetch=fetch).once())
        # Resume and complete.
        service.resume_job(self.store, job["id"])
        fetch2, _ = make_fetch([PAGE1])
        Worker(self.store, fetch=fetch2).once()
        with self.store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "succeeded")

    def test_06_recovery_after_crash(self):
        job = self._job()
        claimed = queue.claim(self.store, "crashed")
        with self.store.session() as db:
            from datetime import timedelta
            db.get(queue.DivarQueueTask, claimed["id"]).lease_until = now() - timedelta(seconds=1)
        self.assertEqual(queue.recover(self.store), 1)
        # Make the recovered task due, then a fresh worker runs it to completion.
        with self.store.session() as db:
            from datetime import timedelta
            task = db.scalar(select(queue.DivarQueueTask).where(queue.DivarQueueTask.job_id == job["id"]))
            task.available_at = now() - timedelta(seconds=1)
        fetch, _ = make_fetch([PAGE1])
        Worker(self.store, fetch=fetch).once()
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            # The recovered job reaches a terminal state (completed or incomplete),
            # never stuck in queued/running.
            self.assertIn(row.status, {"succeeded", "incomplete"})

    def test_07_no_concurrent_run(self):
        job = self._job()
        first = queue.claim(self.store, "a")
        self.assertIsNotNone(first)
        # Second claim cannot take the same job's single task/slot.
        self.assertIsNone(queue.claim(self.store, "b"))

    def test_08_captcha_safe_stop(self):
        job = self._job()
        block = fetcher.FetchResult(url="x", status_code=200, content_type="text/html",
                                    body="<title>attention required</title>", elapsed_ms=1,
                                    redirected=False, final_url="x")
        fetch, _ = make_fetch([PAGE1], block=block)
        Worker(self.store, fetch=fetch).once()
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.status, "failed")
            self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")

    def test_09_403_and_429_safe_stop(self):
        for status in (403, 429):
            job = self._job()
            block = fetcher.FetchResult(url="x", status_code=status, content_type="text/html",
                                        body="denied", elapsed_ms=1, redirected=False, final_url="x")
            fetch, _ = make_fetch([PAGE1], block=block)
            Worker(self.store, fetch=fetch).once()
            with self.store.session() as db:
                self.assertEqual(db.get(DivarCrawlJob, job["id"]).stop_reason, "BLOCKED_BY_SOURCE")

    def test_10_database_error_isolated(self):
        from divar_collector import repository
        job = self._job()
        fetch, _ = make_fetch([PAGE1])
        worker = Worker(self.store, fetch=fetch)
        # A single post-save DB error must be recorded without crashing the run.
        original = repository.save_discovered_post
        calls = {"n": 0}
        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                from sqlalchemy.exc import OperationalError
                raise OperationalError("fixture", {}, Exception())
            return original(*args, **kwargs)
        repository.save_discovered_post = flaky
        try:
            worker.once()  # must not raise
        finally:
            repository.save_discovered_post = original
        with self.store.session() as db:
            # The job is never lost; a DB error is recorded.
            self.assertNotEqual(db.get(DivarCrawlJob, job["id"]).status, "succeeded")
            self.assertGreaterEqual(db.scalar(select(func.count()).select_from(DivarCrawlError)), 1)

    def test_11_parser_error_schema_change(self):
        job = self._job()
        # Unknown markup without explicit empty-result evidence must fail.
        fetch, _ = make_fetch(["<html><body>بدون کارت</body></html>"])
        Worker(self.store, fetch=fetch).once()
        with self.store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.status, "failed")
            self.assertEqual(row.stop_reason, "PARSER_SCHEMA_CHANGED")

    def test_12_sigterm_safe_stop(self):
        job = self._job(max_pages=5)
        fetch, _ = make_fetch([PAGE1, PAGE2])
        worker = Worker(self.store, fetch=fetch)
        worker.stop.set()  # simulate SIGTERM before run
        # once() still processes one claim but loop run() exits immediately.
        worker.run()
        with self.store.session() as db:
            worker_row = db.scalar(select(DivarWorker).where(DivarWorker.id == worker.id))
            self.assertEqual(worker_row.state, "stopped")

    def test_13_heartbeat_written(self):
        job = self._job()
        fetch, _ = make_fetch([PAGE1])
        worker = Worker(self.store, fetch=fetch, identifier="hb-worker")
        worker.once()
        with self.store.session() as db:
            row = db.get(DivarWorker, "hb-worker")
            self.assertIsNotNone(row)
            self.assertEqual(row.state, "idle")

    def test_14_policy_disabled_blocks_without_fetch(self):
        os.environ["DIVAR_COLLECTOR_ENABLED"] = "0"
        try:
            job = self._job()
            fetch, calls = make_fetch([PAGE1])
            Worker(self.store, fetch=fetch).once()
            self.assertEqual(calls["urls"], [])  # no fetch attempted
            with self.store.session() as db:
                self.assertEqual(db.get(DivarCrawlJob, job["id"]).stop_reason, "BLOCKED_BY_SOURCE")
        finally:
            os.environ["DIVAR_COLLECTOR_ENABLED"] = "1"

    def test_15_state_machine_transitions(self):
        job = self._job()
        self.assertTrue(service.can_transition(service.PENDING, service.RUNNING))
        self.assertFalse(service.can_transition(service.COMPLETED, service.RUNNING))
        service.pause_job(self.store, job["id"])
        with self.assertRaises(service.ServiceError):
            service.resume_job(self.store, "nonexistent-job")

    def test_16_import_does_not_run(self):
        # Importing divar_worker must not start a loop or claim anything.
        import importlib
        before = queue.health(self.store)["outstanding"]
        importlib.import_module("divar_worker")
        self.assertEqual(queue.health(self.store)["outstanding"], before)

    def test_17_status_cli_shape(self):
        import divar_worker
        # --status returns 0 and prints JSON (no network, no loop).
        os.environ["DIVAR_COLLECTOR_DATABASE_URL"] = str(self.store.engine.url)
        try:
            self.assertEqual(divar_worker.main(["--status"]), 0)
        finally:
            os.environ.pop("DIVAR_COLLECTOR_DATABASE_URL", None)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    if "core.db" in sys.modules:
        sys.modules["core.db"].engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
