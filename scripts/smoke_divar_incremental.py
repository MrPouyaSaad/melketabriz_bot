"""NEW incremental tests only; all network is mocked, no baseline suites run."""
from pathlib import Path
import json
import sys
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import smoke_divar_browser_pagination as prior
from divar_collector import result_parser as parser, normalizer, repository, queue, browser_renderer
from divar_collector.models import DivarPost, DivarPostObservation, DivarCrawlJob, DivarQueueTask
from divar_collector.worker import Worker, RunLimits
from sqlalchemy import select


class IncrementalTests(prior.BrowserPaginationTests):
    def setUp(self):
        super().setUp()
        self.collection.evaluate_all.side_effect = lambda *args: dict(cards=[
            {'href': c.url, 'title': c.title_raw} for c in self._cards()], body=self.pages[self.phase])

    def test_atomic_snapshot_does_not_return_stale_initial_html(self):
        self.page.content.side_effect = lambda: '<html><div role="progressbar"></div></html>'
        with browser_renderer.BrowserRenderer(max_pages=1) as renderer:
            result = renderer.fetch_page(prior.prior.URL)
        self.assertEqual(len(parser.parse_cards(result.body)[0]), result.dom_card_count)
        self.assertGreater(result.dom_card_count, 0)

    def test_atomic_snapshot_challenge_still_blocks(self):
        self.collection.evaluate_all.side_effect = lambda *args: dict(
            cards=[dict(href='/v/test/fixture01', title='Listing')], body='<html><h1>CAPTCHA</h1></html>')
        with browser_renderer.BrowserRenderer(max_pages=1) as renderer:
            result = renderer.fetch_page(prior.prior.URL)
        self.assertTrue(result.blocked)

    def test_cached_cards_do_not_refetch_successful_details(self):
        from divar_collector import detail_fetcher, fetcher
        self.pages = [prior.markup(1, 2), prior.markup(2, 3)]
        store = self._store()
        queue.enqueue(store, submission_key=uuid4().hex, search_url=prior.prior.URL,
            query_fingerprint='new-incremental-details', policy_version='test', parser_version='test',
            max_pages=2, max_posts=3, max_runtime_seconds=200, detail_fetch_enabled=True)
        result = fetcher.FetchResult('', 200, 'text/html',
            '<h1 class="kt-page-title__title">Detail</h1><p class="kt-description-row__text">Description</p>', 1, False, '')
        with patch.object(detail_fetcher, 'fetch_detail', return_value=result) as detail:
            self._run(store, posts=3, pages=2)
        self.assertEqual(detail.call_count, 3)
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 7)

    def test_partial_checkpoint_does_not_cache_uncommitted_change(self):
        # Budget stops at a new ID before the changed old card in this window.
        self.pages = [prior.markup(1, 2), prior.markup(3, 4) + prior.markup(1, 1).replace('1 toman', '900 toman')]
        store = self._store()
        job = self._enqueue(store, max_posts=3)
        self._run(store, posts=3, pages=2)
        with store.session() as db:
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(state['card_cache']['fixture01']['card']['price_text_raw'], '1 toman')
            self.assertNotIn('fixture04', state['card_cache'])

    def test_real_fixture_repeated_only_parses_once(self):
        fixture = Path(__file__).resolve().parents[1] / 'artifacts/divar-browser-discovery-20261129-192531/final-sanitized.html'
        body = fixture.read_text(encoding='utf-8')
        expected, _ = parser.parse_cards(body)
        self.assertGreaterEqual(len(expected), 5)
        cache = parser.CardCache()
        first, _ = parser.parse_cards(body, cache=cache)
        self.assertEqual(first, expected)
        self.assertEqual(cache.stats['full_parsed'], len(expected))
        for _ in range(3):
            actual, _ = parser.parse_cards(body, cache=cache)
            self.assertEqual(actual, expected)
            self.assertEqual(cache.stats['full_parsed'], 0)
            self.assertEqual(cache.stats['reused'], len(expected))

    def test_changed_price_and_recycled_node_are_processed(self):
        cache = parser.CardCache()
        cards, _ = parser.parse_cards(prior.markup(1, 2), cache=cache)
        changed = prior.markup(2, 3).replace('2 toman', '900 toman')
        cards, _ = parser.parse_cards(changed, cache=cache)
        self.assertEqual(cache.stats['full_parsed'], 2)
        self.assertEqual({c.post_id for c in cards}, {'fixture02', 'fixture03'})
        self.assertEqual(cards[0].price_text_raw, '900 toman')

    def test_incomplete_card_is_not_cached_and_change_recovers(self):
        cache = parser.CardCache()
        body = prior.markup(1, 1).replace('Listing 1', '')
        counts = []
        for _ in range(3):
            parser.parse_cards(body, cache=cache)
            counts.append(cache.stats['full_parsed'])
        self.assertEqual(counts, [1, 1, 1])
        self.assertEqual(cache.snapshot({'fixture01'}), {})
        cards, _ = parser.parse_cards(prior.markup(1, 1), cache=cache)
        self.assertEqual(cards[0].title_raw, 'Listing 1')
        self.assertIn('fixture01', cache.changed_ids)

    def test_invalid_cache_falls_back_to_full_parse(self):
        for entry in ('corrupt', {'signature': 'bad', 'card': {}}):
            cache = parser.CardCache(entries={'fixture01': entry})
            cards, _ = parser.parse_cards(prior.markup(1, 1), cache=cache)
            self.assertEqual(cards[0].post_id, 'fixture01')
            self.assertEqual(cache.stats['full_parsed'], 1)

    def test_overlap_worker_normalizes_once_observations_preserved(self):
        self.pages = [prior.markup(1, 3), prior.markup(3, 5)]
        store = self._store()
        job = self._enqueue(store, max_posts=5)
        with patch.object(normalizer, 'card_fields', wraps=normalizer.card_fields) as normalize, \
             patch.object(repository, 'save_discovered_post', wraps=repository.save_discovered_post) as save:
            self._run(store, posts=5, pages=2)
        self.assertEqual(normalize.call_count, 5)
        self.assertEqual(save.call_count, 5)
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 5)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 6)
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(set(state['card_cache']), set(state['pagination']['seen_post_ids']))
            self.assertEqual(len(state['card_cache']), 5)

    def test_changed_same_ids_are_not_skipped_as_repeated_page(self):
        self.pages = [prior.markup(1, 2), prior.markup(1, 2).replace('2 toman', '900 toman')]
        store = self._store()
        self._enqueue(store, max_posts=5)
        self._run(store, posts=5, pages=2)
        with store.session() as db:
            post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == 'fixture02'))
            self.assertEqual(post.price_text_raw, '900 toman')
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 4)

    def test_no_new_ids_stop_is_bounded_and_unconfirmed(self):
        self.pages = [prior.markup(1, 3), prior.markup(1, 3)]
        with browser_renderer.BrowserRenderer(max_pages=3) as renderer:
            renderer.fetch_page(prior.prior.URL)
            start = self.clock
            result = renderer.fetch_page(prior.prior.URL)
        self.assertEqual(result.continuation_evidence['stop_reason'], 'no_new_ids')
        self.assertLess(self.clock - start, 6)
        self.assertIsNone(result.continuation)

    def test_checkpoint_cache_round_trip_skips_complete_cards(self):
        cache = parser.CardCache()
        parser.parse_cards(prior.markup(1, 3), cache=cache)
        saved = json.loads(json.dumps(cache.snapshot({'fixture01', 'fixture02'})))
        resumed = parser.CardCache(entries=saved)
        parser.parse_cards(prior.markup(1, 3), cache=resumed)
        self.assertEqual(resumed.stats, dict(observed=3, full_parsed=1, reused=2))

    def test_partial_job_resume_keeps_cache_and_unpersisted_cards(self):
        from divar_collector.models import now
        self.pages = [prior.markup(1, 5)]
        store = self._store()
        job = self._enqueue(store, max_posts=3)
        self._run(store, posts=3, pages=1)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            state = json.loads(row.checkpoint_json)
            self.assertEqual(set(state['card_cache']), {'fixture01', 'fixture02', 'fixture03'})
            self.assertTrue(state['pending_page'])
            row.status, row.max_posts = 'queued', 5
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = 'pending', now()
        with patch.object(normalizer, 'card_fields', wraps=normalizer.card_fields) as normalize:
            self._run(store, posts=5, pages=1)
        self.assertEqual(normalize.call_count, 2)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual(row.new_posts, 5)
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 5)

    def test_scroll_can_reach_boundary_without_skipping_new_ids(self):
        self.pages = [prior.markup(1, 3), prior.markup(1, 3), prior.markup(3, 5)]
        def scroll(code, advance):
            if advance:
                self._advance()
            return dict(can_scroll=True, scroll_top=self.phase * 900, scroll_height=4800, client_height=900)
        self.collection.last.evaluate.side_effect = scroll
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(prior.prior.URL)
            result = renderer.fetch_page(prior.prior.URL)
        cards, _ = parser.parse_cards(result.body)
        self.assertEqual({c.post_id for c in cards}, {'fixture03', 'fixture04', 'fixture05'})
        self.assertEqual(self.phase, 2)


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(
        IncrementalTests(name) for name in (sys.argv[1:] or [n for n in IncrementalTests.__dict__ if n.startswith('test_')])) )
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.prior.TEMP.cleanup()
    sys.exit(not result.wasSuccessful())
