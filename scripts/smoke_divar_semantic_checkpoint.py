"""Targeted final semantic/checkpoint tests. Fail fast; all networking mocked."""
import json
import sys
import unittest
from unittest.mock import patch, Mock
from sqlalchemy import select
import smoke_divar_incremental as prior
from divar_collector import result_parser as parser, normalizer, repository, queue, fetcher, browser_renderer
from divar_collector.models import DivarPost, DivarPostObservation, DivarCrawlJob, DivarQueueTask, now
from divar_collector.worker import Worker, RunLimits


class SemanticCheckpoint(prior.IncrementalTests):
    def test_identical_cards_only_batch_observation(self):
        self.pages = [prior.prior.markup(1, 3), prior.prior.markup(1, 3)]
        store = self._store()
        self._enqueue(store, max_posts=5)
        with patch.object(normalizer, 'card_fields', wraps=normalizer.card_fields) as normalize, \
             patch.object(repository, 'record_card_observations', wraps=repository.record_card_observations) as observe:
            self._run(store, posts=5, pages=2)
        self.assertEqual(normalize.call_count, 3)
        self.assertEqual(observe.call_count, 1)
        self.assertEqual(len(observe.call_args.kwargs['observations']), 3)
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 3)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 6)

    def test_price_change_updates_existing_row(self):
        self.pages = [prior.prior.markup(1, 2), prior.prior.markup(1, 2).replace('2 toman', '900 toman')]
        store = self._store()
        self._enqueue(store, max_posts=5)
        self._run(store, posts=5, pages=2)
        with store.session() as db:
            self.assertEqual(db.scalar(select(DivarPost).where(DivarPost.source_post_id == 'fixture02')).price_text_raw, '900 toman')
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 2)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 4)

    def test_title_and_additional_description_change(self):
        cache = parser.CardCache()
        document = prior.prior.markup(1, 1)
        parser.parse_cards(document, cache=cache)
        cards, _ = parser.parse_cards(document.replace('Listing 1', 'Updated title'), cache=cache)
        self.assertEqual(cards[0].title_raw, 'Updated title')
        self.assertEqual(cache.changed_ids, {'fixture01'})
        extra = document.replace('</a>', '<div class="kt-post-card__description">Area 90</div></a>')
        cards, _ = parser.parse_cards(extra, cache=cache)
        self.assertEqual(cards[0].description_lines[-1], 'Area 90')
        self.assertIn('fixture01', cache.changed_ids)
        self.assertEqual(normalizer.card_fields(cards[0])['description_lines'][-1], 'Area 90')

    def test_cosmetic_changes_do_not_full_parse(self):
        body = prior.prior.markup(1, 3)
        cache = parser.CardCache()
        expected, _ = parser.parse_cards(body, cache=cache)
        cosmetic = body.replace('class="kt-post-card__action"',
            'style="transform:translateY(900px)" data-index="900" data-ephemeral="yes" class="added kt-post-card__action"')
        cosmetic = cosmetic.replace('Listing 1', '<span style="color:red">Listing 1</span>')
        actual, _ = parser.parse_cards(cosmetic, cache=cache)
        self.assertEqual(actual, expected)
        self.assertEqual(cache.stats['full_parsed'], 0)
        self.assertFalse(cache.changed_ids)

    def test_incomplete_card_is_never_final_cached(self):
        body = prior.prior.markup(1, 1).replace('Listing 1', '')
        cache = parser.CardCache()
        for _ in range(3):
            parser.parse_cards(body, cache=cache)
            self.assertEqual(cache.snapshot({'fixture01'}), {})
            self.assertNotIn('fixture01', cache.entries)
        self.pages = [body]
        store = self._store()
        job = self._enqueue(store, max_posts=1)
        self._run(store, posts=1, pages=1)
        with store.session() as db:
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(state['card_cache'], {})
            self.assertEqual(state['pagination']['seen_post_ids'], ['fixture01'])
        cards, _ = parser.parse_cards(prior.prior.markup(1, 1), cache=cache)
        self.assertEqual(cards[0].title_raw, 'Listing 1')
        self.assertIn('fixture01', cache.snapshot({'fixture01'}))

    def test_mid_page_checkpoint_excludes_unsaved_ids(self):
        self.pages = [prior.prior.markup(1, 5)]
        store = self._store()
        job = self._enqueue(store, max_posts=3)
        self._run(store, posts=3, pages=1)
        with store.session() as db:
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            ids = set(db.scalars(select(DivarPost.source_post_id)))
            self.assertEqual(ids, {'fixture01', 'fixture02', 'fixture03'})
            self.assertEqual(set(state['card_cache']), ids)
            self.assertEqual(set(state['pagination']['seen_post_ids']), ids)
            self.assertTrue(state['pending_page'])

    def test_resume_partial_page_preserves_all_records(self):
        prior.IncrementalTests.test_partial_job_resume_keeps_cache_and_unpersisted_cards(self)

    def test_partial_cache_keeps_uncommitted_change_pending(self):
        prior.IncrementalTests.test_partial_checkpoint_does_not_cache_uncommitted_change(self)

    def test_timeout_and_resume_use_durable_repository(self):
        store = self._store()
        job = self._enqueue(store, max_posts=5)
        first = browser_renderer.RenderedResult(prior.prior.prior.URL, 200, 'text/html',
            prior.prior.markup(1, 3), 1, False, prior.prior.prior.URL, continuation='SCROLL')
        Worker(store, fetch=Mock(side_effect=[first, fetcher.FetchError('browser_timeout', retryable=False)]),
            limits=RunLimits(max_pages=3, max_posts=5)).once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual(row.status, 'failed')
            self.assertEqual(json.loads(row.checkpoint_json)['new_posts'], 3)
            row.status = 'queued'
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = 'pending', now()
        second = fetcher.FetchResult(prior.prior.prior.URL, 200, 'text/html', prior.prior.markup(3, 5), 1, False, prior.prior.prior.URL)
        Worker(store, fetch=Mock(return_value=second), limits=RunLimits(max_pages=3, max_posts=5)).once()
        with store.session() as db:
            ids = set(db.scalars(select(DivarPost.source_post_id)))
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(len(ids), 5)
            self.assertEqual(set(state['pagination']['seen_post_ids']), ids)
            self.assertEqual(set(state['card_cache']), ids)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 6)

    def test_captcha_still_blocks_before_parser(self):
        store = self._store()
        job = self._enqueue(store, max_posts=5)
        response = fetcher.FetchResult(prior.prior.prior.URL, 200, 'text/html', '<h1>CAPTCHA</h1>', 1, False, prior.prior.prior.URL)
        with patch.object(parser, 'parse_cards', side_effect=AssertionError('Must not parse blocked source')):
            Worker(store, fetch=Mock(return_value=response)).once()
        with store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job['id']).stop_reason, 'BLOCKED_BY_SOURCE')
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 0)

    def test_crash_after_commit_recovers_ids_before_budget_stop(self):
        store = self._store()
        job = self._enqueue(store, max_posts=3)
        claim = queue.claim(store, 'offline-crash')
        cards, _ = parser.parse_cards(prior.prior.markup(1, 3))
        for card in cards:
            repository.save_discovered_post(store, claim, source_post_id=card.post_id,
                canonical_url=card.url, parser_version='test', title_raw=card.title_raw,
                price_text_raw=card.price_text_raw, fields=normalizer.card_fields(card), card_only=True)
        queue.fail(store, claim, 'simulated-crash', retryable=True)
        with store.session() as db:
            db.scalar(select(DivarQueueTask)).available_at = now()
        fetch = Mock(side_effect=AssertionError('Already at durable budget; no fetch'))
        Worker(store, fetch=fetch, limits=RunLimits(max_pages=3, max_posts=3)).once()
        fetch.assert_not_called()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            state = json.loads(row.checkpoint_json)
            ids = set(db.scalars(select(DivarPost.source_post_id)))
            self.assertEqual(set(state['pagination']['seen_post_ids']), ids)
            self.assertEqual(state['new_posts'], 3)
            self.assertEqual(len(ids), 3)
            self.assertFalse(set(state['card_cache']) - ids)

    def test_crash_replayed_known_page_still_advances_to_new_ads(self):
        store = self._store()
        job = self._enqueue(store, max_posts=5)
        claim = queue.claim(store, 'offline-crash')
        cards, _ = parser.parse_cards(prior.prior.markup(1, 3))
        for card in cards:
            repository.save_discovered_post(store, claim, source_post_id=card.post_id,
                canonical_url=card.url, parser_version='test', title_raw=card.title_raw,
                price_text_raw=card.price_text_raw, fields=normalizer.card_fields(card), card_only=True)
        queue.fail(store, claim, 'simulated-crash', retryable=True)
        with store.session() as db:
            db.scalar(select(DivarQueueTask)).available_at = now()
        first = browser_renderer.RenderedResult(prior.prior.prior.URL, 200, 'text/html',
            prior.prior.markup(1, 3), 1, False, prior.prior.prior.URL, continuation='SCROLL')
        second = fetcher.FetchResult(prior.prior.prior.URL, 200, 'text/html',
            prior.prior.markup(3, 5), 1, False, prior.prior.prior.URL)
        fetch = Mock(side_effect=[first, second])
        Worker(store, fetch=fetch, limits=RunLimits(max_pages=3, max_posts=5)).once()
        self.assertEqual(fetch.call_count, 2)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual(row.new_posts, 5)
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 5)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 9)

    def test_legacy_incomplete_and_phantom_cache_are_removed_at_budget(self):
        self.pages = [prior.prior.markup(1, 1)]
        store = self._store()
        job = self._enqueue(store, max_posts=1)
        self._run(store, posts=1, pages=1)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            state = json.loads(row.checkpoint_json)
            state['card_cache']['fixture01']['card']['title_raw'] = None
            state['card_cache']['ghost999'] = dict(signature='legacy', card=dict(title_raw='Ghost', price_text_raw='1'))
            row.checkpoint_json = json.dumps(state)
            row.status = 'queued'
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = 'pending', now()
        fetch = Mock(side_effect=AssertionError('Budget already persisted'))
        Worker(store, fetch=fetch, limits=RunLimits(max_pages=3, max_posts=1)).once()
        fetch.assert_not_called()
        with store.session() as db:
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(state['card_cache'], {})
            self.assertEqual(state['pagination']['seen_post_ids'], ['fixture01'])

    def test_real_fixture_titles_urls_persist_exactly(self):
        from pathlib import Path
        body = (Path(__file__).resolve().parents[1] / 'artifacts/divar-browser-discovery-20261129-192531/final-sanitized.html').read_text(encoding='utf-8')
        expected, _ = parser.parse_cards(body)
        store = self._store()
        job = self._enqueue(store, max_posts=len(expected))
        response = fetcher.FetchResult(prior.prior.prior.URL, 200, 'text/html', body, 1, False, prior.prior.prior.URL)
        Worker(store, fetch=Mock(return_value=response), limits=RunLimits(max_pages=1, max_posts=len(expected))).once()
        with store.session() as db:
            rows = {row.source_post_id: row for row in db.scalars(select(DivarPost))}
            self.assertEqual(len(rows), len(expected))
            for card in expected:
                self.assertEqual(rows[card.post_id].title_raw, card.title_raw)
                self.assertEqual(rows[card.post_id].canonical_url, card.url)
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(set(state['card_cache']), set(rows))

    def test_http_partial_resume_does_not_consume_unvisited_next_link(self):
        store = self._store()
        job = self._enqueue(store, max_posts=3)
        url = prior.prior.prior.URL
        next_url = url + '?fixture=next'
        body = prior.prior.markup(1, 5, '<a rel="next" href="?fixture=next">Next fixture</a>')
        first = fetcher.FetchResult(url, 200, 'text/html', body, 1, False, url)
        Worker(store, fetch=Mock(return_value=first), limits=RunLimits(max_pages=3, max_posts=3)).once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            state = json.loads(row.checkpoint_json)
            self.assertTrue(state['pending_page'])
            self.assertEqual(state['pagination']['seen_cursors'], [])
            row.status, row.max_posts = 'queued', 8
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = 'pending', now()
        second = fetcher.FetchResult(next_url, 200, 'text/html', prior.prior.markup(4, 8), 1, False, next_url)
        fetch = Mock(side_effect=[first, second])
        Worker(store, fetch=fetch, limits=RunLimits(max_pages=3, max_posts=8)).once()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args_list[-1].args[0], next_url)
        with store.session() as db:
            ids = set(db.scalars(select(DivarPost.source_post_id)))
            state = json.loads(db.get(DivarCrawlJob, job['id']).checkpoint_json)
            self.assertEqual(len(ids), 8)
            self.assertEqual(set(state['pagination']['seen_post_ids']), ids)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 13)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('NO LIVE REQUESTS')):
        result = unittest.TextTestRunner(verbosity=2, failfast=True).run(unittest.TestSuite(
            SemanticCheckpoint(name) for name in (sys.argv[1:] or [n for n in SemanticCheckpoint.__dict__ if n.startswith('test_')])) )
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.prior.prior.TEMP.cleanup()
    sys.exit(not result.wasSuccessful())
