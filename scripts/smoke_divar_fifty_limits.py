"""Offline tests for the fifty-post job's deadline, UI and card-storage bounds."""
from decimal import Decimal
import json
import sys
import unittest
from unittest.mock import Mock

import smoke_divar_browser_pagination as prior
from divar_collector import browser_renderer, fetcher, normalizer, queue, repository
from divar_collector.models import DivarCrawlJob, DivarPost
from divar_collector.selectors import PARSER_VERSION
from divar_collector.worker import Worker, RunLimits
from sqlalchemy import select
from uuid import uuid4


class FiftyLimits(prior.BrowserPaginationTests):
    def _fifty_job(self, store):
        return queue.enqueue(store, submission_key=uuid4().hex, search_url=prior.prior.URL,
            query_fingerprint='offline-fifty', policy_version='test', parser_version=PARSER_VERSION,
            max_pages=13, max_posts=50, max_runtime_seconds=120)

    def test_shared_deadline_bounds_navigation_and_dom_wait(self):
        self.collection.count.side_effect = lambda: 0
        self.page.content.side_effect = lambda: prior.prior.INITIAL
        with self.assertRaises(fetcher.FetchError) as caught:
            with browser_renderer.BrowserRenderer(deadline=1.0) as renderer:
                renderer.fetch_page(prior.prior.URL)
        self.assertEqual(caught.exception.code, 'browser_timeout')
        self.assertLessEqual(self.page.goto.call_args.kwargs['timeout'], 1000)
        self.assertLessEqual(self.clock, 1.001)
        self.browser.close.assert_called_once()

    def test_expired_deadline_never_launches(self):
        with self.assertRaises(fetcher.FetchError):
            with browser_renderer.BrowserRenderer(deadline=0) as renderer:
                renderer.fetch_page(prior.prior.URL)
        self.runtime.chromium.launch.assert_not_called()

    def test_one_navigation_limit_rejects_observed_next_link(self):
        self.pages[0] = prior.markup(1, 9, '<a rel="next" href="?observed=fixture">next</a>')
        with browser_renderer.BrowserRenderer(max_pages=13, max_navigations=1) as renderer:
            renderer.fetch_page(prior.prior.URL)
            with self.assertRaises(fetcher.FetchError) as caught:
                renderer.fetch_page(prior.prior.URL + '?observed=fixture')
        self.assertEqual(caught.exception.code, 'browser_navigation_limit')
        self.page.goto.assert_called_once()

    def test_fifty_posts_no_fifty_first_insert_one_browser(self):
        self.pages = [prior.markup(i * 5 + 1, i * 5 + 9) for i in range(13)]
        store = self._store()
        job = self._fifty_job(store)
        Worker(store, limits=RunLimits(max_pages=13, max_posts=50, max_runtime_seconds=120,
                                      max_browser_navigations=1)).once()
        self.assertEqual(self.phase, 9)
        self.page.goto.assert_called_once()
        self.runtime.chromium.launch.assert_called_once()
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 50)
            self.assertEqual(db.get(DivarCrawlJob, job['id']).new_posts, 50)
            self.assertEqual(db.scalar(select(DivarPost)).detail_status, 'pending')

    def test_twelve_scrolls_stop_even_below_fifty(self):
        self.pages = [prior.markup(i + 1, i + 9) for i in range(13)]
        store = self._store()
        job = self._fifty_job(store)
        Worker(store, limits=RunLimits(max_pages=13, max_posts=50, max_runtime_seconds=120,
                                      max_browser_navigations=1)).once()
        self.assertEqual(self.phase, 12)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual((row.pages_seen, row.new_posts, row.stop_reason), (13, 21, 'SAFETY_LIMIT_REACHED'))

    def test_normalized_card_does_not_claim_detail_fetch(self):
        card = prior.result_parser.Card(post_id='fixture1', url='https://divar.ir/v/test/fixture1',
            title_raw='  Test title  ', price_text_raw='۳,۵۰۰,۰۰۰,۰۰۰ تومان',
            thumbnail_url='https://s100.divarcdn.com/test.jpg', badges=['public'])
        fields = normalizer.card_fields(card)
        self.assertEqual(fields['price_amount'], Decimal('3500000000'))
        store = self._store()
        self._fifty_job(store)
        claim = queue.claim(store, 'card-test')
        repository.save_discovered_post(store, claim, source_post_id=card.post_id, canonical_url=card.url,
            parser_version=PARSER_VERSION, title_raw=card.title_raw, price_text_raw=card.price_text_raw,
            fields=fields, card_only=True)
        with store.session() as db:
            post = db.scalar(select(DivarPost))
            self.assertEqual(post.title_normalized, 'Test title')
            self.assertEqual(post.price_amount_normalized, Decimal('3500000000'))
            self.assertEqual(post.detail_status, 'pending')
            self.assertEqual(json.loads(post.raw_fields_json)['card']['thumbnail_url'], card.thumbnail_url)

    def test_negotiable_price_is_not_fabricated(self):
        card = prior.result_parser.Card(post_id='fixture1', url='https://divar.ir/v/test/fixture1',
                                      title_raw='Listing', price_text_raw='توافقی')
        self.assertIsNone(normalizer.card_fields(card)['price_amount'])

    def test_source_xhr_timeout_stops_before_another_scroll(self):
        with browser_renderer.BrowserRenderer(max_pages=13) as renderer:
            renderer.fetch_page(prior.prior.URL)
            handler = next(call.args[1] for call in self.context.on.call_args_list if call.args[0] == 'requestfailed')
            handler(Mock(url='https://api.divar.ir/observed-fixture', resource_type='xhr',
                         failure='net::ERR_TIMED_OUT'))
            with self.assertRaises(fetcher.FetchError) as caught:
                renderer.fetch_page(prior.prior.URL)
        self.assertEqual(caught.exception.code, 'browser_timeout')
        self.assertEqual(self.phase, 0)

    def test_known_restriction_does_not_perform_another_scroll(self):
        with browser_renderer.BrowserRenderer(max_pages=13) as renderer:
            renderer.fetch_page(prior.prior.URL)
            response = Mock(status=403, url='https://api.divar.ir/observed-fixture')
            response.request.resource_type = 'xhr'
            self.context.on.call_args.args[1](response)
            result = renderer.fetch_page(prior.prior.URL)
        self.assertTrue(result.blocked)
        self.assertEqual(result.status_code, 403)
        self.assertEqual(self.phase, 0)

    def test_card_reobservation_preserves_existing_detail_evidence(self):
        store = self._store()
        self._fifty_job(store)
        claim = queue.claim(store, 'detail-evidence')
        repository.save_discovered_post(store, claim, source_post_id='fixture1',
            canonical_url='https://divar.ir/v/test/fixture1', parser_version=PARSER_VERSION,
            fields={'description_raw': 'Existing public detail', 'floor': 2})
        card = prior.result_parser.Card(post_id='fixture1', url='https://divar.ir/v/test/fixture1', title_raw='Card')
        repository.save_discovered_post(store, claim, source_post_id=card.post_id, canonical_url=card.url,
            parser_version=PARSER_VERSION, fields=normalizer.card_fields(card), card_only=True)
        with store.session() as db:
            post = db.scalar(select(DivarPost))
            self.assertEqual(post.detail_status, 'available')
            self.assertEqual(json.loads(post.raw_fields_json)['description_raw'], 'Existing public detail')
            self.assertIn('card', json.loads(post.raw_fields_json))


if __name__ == '__main__':
    names = [name for name in FiftyLimits.__dict__ if name.startswith('test_')]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(FiftyLimits(n) for n in names))
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.prior.TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
