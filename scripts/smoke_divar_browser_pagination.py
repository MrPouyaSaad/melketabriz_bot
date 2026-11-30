"""Bounded browser pagination/SQLite regression tests. All browser I/O is mocked."""
import json
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import smoke_divar_browser_renderer as prior
from divar_collector import browser_renderer, fetcher, queue, repository, result_parser
from divar_collector.models import DivarCrawlJob, DivarCrawlPage, DivarPost, DivarPostObservation, DivarQueueTask, now
from divar_collector.selectors import PARSER_VERSION, RESULT_SELECTORS
from divar_collector.worker import Worker, RunLimits, _absolute
from divar_collector.store import Store, Limits
from sqlalchemy import select


def markup(start, end, suffix=""):
    return '<html><body>' + ''.join(
        f'<a class="kt-post-card__action" href="/v/example/fixture{i:02}">'
        f'<h2 class="kt-post-card__title">Listing {i}</h2>'
        f'<div class="kt-post-card__description">{i} toman</div></a>'
        for i in range(start, end + 1)) + suffix + '</body></html>'


class BrowserPaginationTests(prior.BrowserRendererTests):
    def _store(self):
        # Multi-page/resume fixtures perform many transactions. The five-second
        # lease in the single-card helper can expire under parallel test load.
        store = Store('sqlite:///' + (prior.TEMP.name.replace('\\', '/') + '/' + uuid4().hex + '.db'),
                      Limits(request_interval=0.001, deadline_seconds=200, lease_seconds=240))
        store.migrate()
        self.addCleanup(store.close)
        return store

    def setUp(self):
        super().setUp()
        self.phase = 0
        self.clock = 0.0
        self.pages = [markup(1, 9), markup(6, 14), markup(11, 19)]
        clock = patch.object(browser_renderer.time, "monotonic", side_effect=lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.page.content.side_effect = lambda: self.pages[self.phase]
        self.page.wait_for_timeout.side_effect = lambda ms: setattr(self, "clock", self.clock + ms / 1000)
        self.on_advance = None
        self.collection = Mock()
        self.collection.count.side_effect = lambda: len(self._cards())
        self.collection.all.side_effect = self._anchors
        self.collection.last.evaluate.side_effect = self._scroll
        self.more = Mock()
        self.more.click.side_effect = self._advance
        empty = Mock()
        empty.count.return_value = 0
        self.page.locator.side_effect = lambda selector: (
            self.collection if selector == RESULT_SELECTORS["card"] else
            self.more if selector == "button.load-more" else empty)

    def _cards(self):
        return result_parser.parse_cards(self.pages[self.phase])[0]

    def _anchors(self):
        anchors = []
        for card in self._cards():
            node = Mock()
            node.get_attribute.return_value = card.url
            node.locator.return_value.count.return_value = 1
            node.locator.return_value.first.inner_text.return_value = card.title_raw
            anchors.append(node)
        return anchors

    def _advance(self):
        self.phase = min(self.phase + 1, len(self.pages) - 1)
        if self.on_advance:
            self.on_advance()

    def _scroll(self, code, advance):
        if advance:
            self._advance()
        return {"can_scroll": True, "client_height": 900, "scroll_height": 4802,
                "scroll_top": self.phase * 900, "tag": "DIV"}

    def _enqueue(self, store, max_posts=15):
        return queue.enqueue(store, submission_key=uuid4().hex, search_url=prior.URL,
            query_fingerprint="offline-browser-pagination", policy_version="test",
            parser_version=PARSER_VERSION, max_pages=3, max_posts=max_posts, max_runtime_seconds=200)

    def _run(self, store, posts=15, pages=3):
        worker = Worker(store, limits=RunLimits(max_pages=pages, max_posts=posts))
        with patch.object(fetcher, "fetch_public_page", side_effect=AssertionError("No fallback")):
            worker.once()
        return worker

    def test_three_snapshots_one_browser_checkpoint_and_observations(self):
        store = self._store()
        job = self._enqueue(store)
        snapshots = []
        original = queue.checkpoint
        def capture(*args, **kwargs):
            snapshots.append(json.loads(json.dumps(kwargs["state"])))
            return original(*args, **kwargs)
        with patch.object(queue, "checkpoint", side_effect=capture):
            self._run(store)
        self.runtime.chromium.launch.assert_called_once()
        self.page.goto.assert_called_once()
        self.browser.close.assert_called_once()
        self.assertEqual(self.phase, 2)
        self.assertEqual([s["new_posts"] for s in snapshots], [9, 14, 15])
        self.assertEqual([len(s["pagination"]["seen_post_ids"]) for s in snapshots], [9, 14, 15])
        self.assertTrue(snapshots[-1]["pending_page"])
        with store.session() as db:
            posts = db.scalars(select(DivarPost).order_by(DivarPost.source_post_id)).all()
            self.assertEqual([p.source_post_id for p in posts], [f"fixture{i:02}" for i in range(1, 16)])
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 23)
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).stop_reason, "SAFETY_LIMIT_REACHED")
            self.assertEqual(len(db.scalars(select(DivarCrawlPage)).all()), 3)
            repeated = db.scalar(select(DivarPost).where(DivarPost.source_post_id == "fixture06"))
            self.assertGreater(repeated.last_seen_at, repeated.first_seen_at)

    def test_repository_enforces_budget_and_allows_reobservation_at_cap(self):
        store = self._store()
        self._enqueue(store, max_posts=2)
        claim = queue.claim(store, "test")
        def save(i):
            return repository.save_discovered_post(store, claim, source_post_id=f"fixture{i:02}",
                canonical_url=f"https://divar.ir/v/test/fixture{i:02}", parser_version=PARSER_VERSION)
        first = save(1)
        self.assertTrue(save(2)["created"])
        self.assertTrue(save(3)["limit_reached"])
        repeated = save(1)
        self.assertFalse(repeated["created"])
        self.assertEqual(first["first_seen_at"], repeated["first_seen_at"])
        self.assertGreater(repeated["last_seen_at"], first["last_seen_at"])
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 2)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 3)

    def test_partial_page_resume_keeps_unpersisted_ids_and_page_numbers(self):
        store = self._store()
        job = self._enqueue(store)
        self._run(store, posts=5)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            state = json.loads(row.checkpoint_json)
            self.assertEqual(len(state["pagination"]["seen_post_ids"]), 5)
            self.assertTrue(state["pending_page"])
            first_seen = db.scalar(select(DivarPost)).first_seen_at
            # Simulate an explicit operator resume of the same test job.
            row.status = "queued"
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = "pending", now()
        self.phase = 0
        self._run(store)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            from divar_collector.models import DivarCrawlError
            self.assertEqual((row.new_posts, row.pages_seen), (15, 3),
                (row.status, row.stop_reason, [e.error_code for e in db.scalars(select(DivarCrawlError))]))
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 15)
            self.assertEqual(db.scalar(select(DivarPost)).first_seen_at, first_seen)
            self.assertEqual(json.loads(row.checkpoint_json)["pagination"]["page_sequence"], 3)

    def test_resume_rejects_changed_dom_before_persisting(self):
        store = self._store()
        job = self._enqueue(store)
        self._run(store, posts=5)
        with store.session() as db:
            db.get(DivarCrawlJob, job["id"]).status = "queued"
            task = db.scalar(select(DivarQueueTask))
            task.status, task.available_at = "pending", now()
        self.pages[0] = markup(2, 10)
        self._run(store)
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 5)
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "failed")

    def test_second_snapshot_restriction_preserves_checkpoint(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.phase = 0
                store = self._store()
                job = self._enqueue(store)
                def restrict():
                    response = Mock(status=status, url="https://api.divar.ir/observed-fixture")
                    response.request.resource_type = "xhr"
                    self.context.on.call_args.args[1](response)
                self.on_advance = restrict
                self._run(store)
                with store.session() as db:
                    row = db.get(DivarCrawlJob, job["id"])
                    self.assertEqual((row.pages_seen, row.new_posts, row.stop_reason), (1, 9, "BLOCKED_BY_SOURCE"))
                self.assertEqual(self.phase, 1)

    def test_second_snapshot_captcha_stops(self):
        self.pages[1] = '<html><div id="captcha-page">verify you are human</div></html>'
        store = self._store()
        job = self._enqueue(store)
        self._run(store)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts, row.stop_reason), (1, 9, "BLOCKED_BY_SOURCE"))

    def test_no_new_hrefs_times_out_without_a_third_action(self):
        self.pages[1] = self.pages[0]
        store = self._store()
        job = self._enqueue(store)
        self._run(store)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts, row.status), (1, 9, "failed"))
        self.assertEqual(self.phase, 1)
        self.assertEqual(queue.health(store)["outstanding"], 0)

    def test_two_page_budget_does_not_perform_third_action(self):
        store = self._store()
        job = self._enqueue(store)
        self._run(store, pages=2)
        self.assertEqual(self.phase, 1)
        with store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).new_posts, 14)

    def test_disjoint_scroll_window_is_rejected_without_losing_middle_cards(self):
        self.pages[1] = markup(12, 20)
        store = self._store()
        job = self._enqueue(store)
        self._run(store)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.new_posts, row.pages_seen, row.stop_reason), (9, 1, "CURSOR_INVALID"))

    def test_crash_between_repository_commit_and_checkpoint_reconciles_count(self):
        store = self._store()
        job = self._enqueue(store)
        claim = queue.claim(store, 'simulated-crash')
        for i in range(1, 4):
            repository.save_discovered_post(store, claim, source_post_id=f'fixture{i:02}',
                canonical_url=f'https://divar.ir/v/example/fixture{i:02}', parser_version=PARSER_VERSION)
        queue.fail(store, claim, 'simulated-crash', retryable=True)
        with store.session() as db:
            db.scalar(select(DivarQueueTask)).available_at = now()
        self._run(store)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job['id'])
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 15)
            self.assertEqual(row.new_posts, 15)

    def test_load_more_uses_observed_control(self):
        self.pages = [markup(1, 9, '<button class="load-more">More</button>'), markup(6, 14)]
        store = self._store()
        self._enqueue(store)
        self._run(store, pages=2)
        self.more.click.assert_called_once()
        self.collection.last.evaluate.assert_called_once()  # inspect second page only

    def test_explicit_next_url_keeps_path_and_query(self):
        self.assertEqual(_absolute('?observed=fixture', prior.URL), prior.URL + '?observed=fixture')
        self.assertEqual(_absolute('next', prior.URL), 'https://divar.ir/s/tabriz/next')

    def test_cancellation_closes_browser_without_advancing_checkpoint(self):
        store = self._store()
        job = self._enqueue(store)
        worker = Worker(store, limits=RunLimits(max_pages=3, max_posts=15))
        self.on_advance = worker.stop.set
        worker.once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts, row.status), (1, 9, "failed"))
        self.browser.close.assert_called_once()


if __name__ == '__main__':
    names = [name for name in BrowserPaginationTests.__dict__ if name.startswith('test_')]
    if len(sys.argv) > 1:
        names = [name for name in names if any(part in name for part in sys.argv[1:])]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(BrowserPaginationTests(n) for n in names))
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    prior.TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
