"""Focused scroll-wait regressions: mocked browser, clock and network only."""
import json
import sys
import unittest
from unittest.mock import Mock, patch

import smoke_divar_incremental as prior
from divar_collector import browser_renderer, fetcher
from divar_collector.models import DivarCrawlJob, DivarPost, DivarPostObservation
from sqlalchemy import select

URL = prior.prior.prior.URL
markup = prior.prior.markup


class RendererWaitTests(prior.IncrementalTests):
    def setUp(self):
        super().setUp()
        network = patch('socket.socket.connect', side_effect=AssertionError('Offline tests only'))
        network.start()
        self.addCleanup(network.stop)
        self.pages = [markup(1, 3), markup(1, 3)]
        self.top = 44530
        self.advances = 0

        def scroll(code, advance):
            before = dict(can_scroll=True, scroll_top=self.top, scroll_height=45366, client_height=836)
            if advance:
                self.advances += 1
                self.top = min(44530, self.top + 836)
                self._advance()
            return before

        self.collection.last.evaluate.side_effect = scroll

    def events(self):
        return {c.args[0]: c.args[1] for c in self.context.on.call_args_list}

    def request(self, url='https://actionlog.divar.ir/log', method='POST'):
        return Mock(url=url, method=method, resource_type='fetch')

    def test_legacy_pending_telemetry_reproduces_timeout(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            # Reproduce the previous classification of telemetry as results.
            renderer.pending_results.add(self.request())
            with self.assertRaises(fetcher.FetchError) as caught:
                renderer.fetch_page(URL)
        self.assertEqual(caught.exception.code, 'browser_timeout')
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(self.clock, 12)
        self.assertEqual(caught.exception.diagnostics['stop_reason'], 'continuation_pending_timeout')

    def test_observed_telemetry_does_not_block_no_new_ids_stop(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            for url in ('https://actionlog.divar.ir/log',
                        'https://api.divar.ir/v8/actionlog/send',
                        'https://api.divar.ir/v1/client-exporter/send-report'):
                self.events()['request'](self.request(url))
            self.assertFalse(renderer.pending_results)
            result = renderer.fetch_page(URL)
        evidence = result.continuation_evidence
        self.assertIsNone(result.continuation)
        self.assertEqual(evidence['stop_reason'], 'no_new_ids')
        self.assertEqual(evidence['pending_background_count'], 3)
        self.assertEqual(evidence['new_ids'], [])
        self.assertEqual(evidence['last_post_ids'], ['fixture01', 'fixture02', 'fixture03'])
        self.assertTrue(evidence['at_scroll_boundary'])
        self.assertEqual(self.advances, 1)
        self.assertEqual(self.clock, 4)

    def test_real_pending_response_waits_without_extra_scroll_and_same_count_new_ids(self):
        # This URL was observed in the saved Network report, never requested here.
        pending = self.request('https://api.divar.ir/v8/postlist/w/search')
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            self.events()['request'](pending)
            self.top = 43472

            def tick(ms):
                self.clock += ms / 1000
                if self.clock >= 6 and pending in renderer.pending_results:
                    self.assertEqual(self.advances, 1)
                    self.events()['requestfinished'](pending)
                    self.pages[1] = markup(2, 4)

            self.page.wait_for_timeout.side_effect = tick
            result = renderer.fetch_page(URL)
            self.assertEqual(renderer.wait_diagnostics['new_ids'], ['fixture04'])
        self.assertEqual(result.dom_card_count, 3)
        self.assertIn('fixture04', result.body)
        self.assertEqual(self.advances, 1)
        self.assertGreaterEqual(self.clock, 6)
        self.assertLess(self.clock, 12)

    def test_unknown_pending_request_keeps_real_timeout_and_sanitized_diagnostics(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            pending = self.request('https://api.divar.ir/unclassified?token=DO_NOT_STORE')
            self.events()['request'](pending)
            self.assertIn(pending, renderer.pending_results)
            with self.assertRaises(fetcher.FetchError) as caught:
                renderer.fetch_page(URL)
        evidence = caught.exception.diagnostics
        self.assertEqual(caught.exception.code, 'browser_timeout')
        self.assertEqual(self.clock, 12)
        self.assertEqual(evidence['pending_result_requests'], [
            dict(method='POST', host='api.divar.ir', path='/unclassified')])
        self.assertNotIn('DO_NOT_STORE', json.dumps(evidence))

    def test_response_finished_before_dom_commit_does_not_drop_new_cards(self):
        pending = self.request('https://api.divar.ir/v8/postlist/w/search')
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            self.events()['request'](pending)

            def tick(ms):
                self.clock += ms / 1000
                if self.clock >= 6 and pending in renderer.pending_results:
                    self.events()['requestfinished'](pending)
                if self.clock >= 6.5:
                    self.pages[1] = markup(2, 4)

            self.page.wait_for_timeout.side_effect = tick
            result = renderer.fetch_page(URL)
        self.assertIn('fixture04', result.body)
        self.assertIsNotNone(result.continuation)
        self.assertLess(self.clock, 12)

    def test_cosmetic_dom_and_slug_changes_do_not_reset_id_wait(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)

            def tick(ms):
                self.clock += ms / 1000
                self.pages[1] = markup(1, 3).replace('/example/', f'/slug-{self.clock}/').replace(
                    '<a ', f'<a data-index="{self.clock}" style="top:{self.clock}px" ')

            self.page.wait_for_timeout.side_effect = tick
            result = renderer.fetch_page(URL)
        self.assertEqual(result.continuation_evidence['stop_reason'], 'no_new_ids')
        self.assertEqual(self.clock, 4)
        self.assertEqual(self.advances, 1)

    def test_real_scroll_space_is_bounded_and_geometry_recorded(self):
        self.top = 43472
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            result = renderer.fetch_page(URL)
        evidence = result.continuation_evidence
        self.assertEqual([v['scroll_top'] for v in evidence['scroll_history']], [43472, 44308, 44530])
        self.assertEqual(evidence['extra_scrolls'], 1)
        self.assertEqual(self.advances, 2)
        self.assertTrue(evidence['at_scroll_boundary'])
        self.assertIsNone(result.continuation)
        self.assertLess(self.clock, 12)

    def test_failed_transport_still_stops_without_retry(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            pending = self.request('https://api.divar.ir/v8/postlist/w/search')
            pending.failure = 'net::ERR_TIMED_OUT'
            self.events()['requestfailed'](pending)
            with self.assertRaises(fetcher.FetchError) as caught:
                renderer.fetch_page(URL)
        self.assertEqual(caught.exception.code, 'browser_timeout')
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(self.advances, 0)

    def test_access_restrictions_still_block_even_background_requests(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            for status in (401, 403, 429):
                with self.subTest(status=status):
                    response = Mock(url='https://actionlog.divar.ir/log', status=status)
                    response.request.resource_type = 'fetch'
                    self.events()['response'](response)
                    result = renderer.fetch_page(URL)
                    self.assertTrue(result.blocked)
                    self.assertEqual(result.status_code, status)
        self.assertEqual(self.advances, 0)

    def test_challenge_after_scroll_still_blocks(self):
        with browser_renderer.BrowserRenderer(max_pages=4) as renderer:
            renderer.fetch_page(URL)
            self.pages[1] = '<html><h1>CAPTCHA</h1></html>'
            result = renderer.fetch_page(URL)
        self.assertTrue(result.blocked)

    def test_no_new_stop_preserves_sqlite_observations_and_checkpoint(self):
        store = self._store()
        job = self._enqueue(store, max_posts=5)
        self.on_advance = lambda: self.events()['request'](self.request())
        self._run(store, posts=5, pages=3)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual(row.stop_reason, 'POSSIBLE_END_UNCONFIRMED')
            self.assertEqual(row.status, 'incomplete')
            posts = db.scalars(select(DivarPost)).all()
            self.assertEqual(len(posts), 3)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 6)
            state = json.loads(row.checkpoint_json)
            self.assertEqual(set(state['pagination']['seen_post_ids']), {p.source_post_id for p in posts})
            self.assertEqual(set(state['card_cache']), {p.source_post_id for p in posts})
            self.assertEqual(len(state['browser']['history']), 2)
            self.assertTrue(all(set(item) == {'url', 'fingerprint'} for item in state['browser']['history']))


if __name__ == '__main__':
    names = sys.argv[1:] or [name for name in RendererWaitTests.__dict__ if name.startswith('test_')]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(RendererWaitTests(name) for name in names))
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.prior.prior.TEMP.cleanup()
    sys.exit(not result.wasSuccessful())
