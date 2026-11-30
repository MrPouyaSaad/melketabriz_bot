"""Focused offline capacity checks; never runs the baseline suites or network."""
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from datetime import datetime, timezone, timedelta
from dataclasses import replace

import smoke_divar_browser_pagination as prior
from divar_collector import fetcher, queue, detail_fetcher
from divar_collector.worker import Worker, RunLimits
from divar_collector.models import DivarPost, DivarCrawlJob, DivarCrawlError
from sqlalchemy import select


class CapacityTests(prior.BrowserPaginationTests):
    def test_empty_http_200_is_not_successful_detail(self):
        store = self._store()
        job = self._detail_job(store)
        detail = Mock(return_value=fetcher.FetchResult('', 200, 'text/html', '<html></html>', 1, False, ''))
        Worker(store, detail_fetch=detail, limits=RunLimits(max_pages=2, max_posts=3)).once()
        detail.assert_called_once()
        with store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job['id']).status, 'failed')
            self.assertEqual(db.scalar(select(DivarPost)).detail_status, 'pending')
            self.assertEqual(db.scalar(select(DivarCrawlError)).error_code, 'detail_content_missing')

    def test_restricted_detail_stops_without_second_request(self):
        store = self._store()
        job = self._detail_job(store)
        detail = Mock(return_value=fetcher.FetchResult('', 403, 'text/html', '<html>Forbidden</html>', 1, False, ''))
        Worker(store, detail_fetch=detail, limits=RunLimits(max_pages=2, max_posts=3)).once()
        detail.assert_called_once()
        with store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job['id']).stop_reason, 'BLOCKED_BY_SOURCE')
            self.assertEqual(db.scalar(select(DivarPost)).detail_status, 'pending')

    def test_previously_saved_details_are_not_fetched_again(self):
        self.pages = [prior.markup(1, 2), prior.markup(2, 3)]
        store = self._store()
        self._detail_job(store)
        detail = Mock(return_value=fetcher.FetchResult('', 200, 'text/html',
            '<h1 class="kt-page-title__title">Title</h1><p class="kt-description-row__text">Description</p>', 1, False, ''))
        Worker(store, detail_fetch=detail, limits=RunLimits(max_pages=2, max_posts=3)).once()
        self.assertEqual(detail.call_count, 3)
        detail.reset_mock()
        self.phase = 0
        self._detail_job(store)
        Worker(store, detail_fetch=detail, limits=RunLimits(max_pages=2, max_posts=3)).once()
        detail.assert_not_called()

    def test_waiting_request_reserves_its_own_rate_slot(self):
        store = self._store()
        store.limits = replace(store.limits, request_interval=2)
        self._detail_job(store)
        claim = queue.claim(store, 'offline-rate')
        current = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with patch.object(queue, 'now', return_value=current):
            self.assertEqual(queue.rate_wait(store, claim), 0)
            first_wait = queue.rate_wait(store, claim)
        with patch.object(queue, 'now', return_value=current + timedelta(seconds=first_wait)):
            self.assertGreater(queue.rate_wait(store, claim), 0)

    def _detail_job(self, store):
        return queue.enqueue(store, submission_key=uuid4().hex, search_url=prior.prior.URL,
            query_fingerprint='capacity-offline', policy_version='test', parser_version='test',
            max_pages=2, max_posts=3, max_runtime_seconds=200, detail_fetch_enabled=True)

    def test_overlapping_cards_fetch_details_once(self):
        self.pages = [prior.markup(1, 2), prior.markup(2, 3)]
        store = self._store()
        self._detail_job(store)
        detail = Mock(return_value=fetcher.FetchResult('', 200, 'text/html',
            '<html><h1 class="kt-page-title__title">Real detail fixture</h1>'
            '<p class="kt-description-row__text">Public description</p></html>', 1, False, ''))
        Worker(store, detail_fetch=detail, limits=RunLimits(max_pages=2, max_posts=3)).once()
        self.assertEqual(detail.call_count, 3)
        self.assertEqual(len({c.args[0] for c in detail.call_args_list}), 3)
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 3)


if __name__ == '__main__':
    suite = unittest.TestSuite(CapacityTests(name) for name in CapacityTests.__dict__ if name.startswith('test_'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.prior.TEMP.cleanup()
    sys.exit(not result.wasSuccessful())
