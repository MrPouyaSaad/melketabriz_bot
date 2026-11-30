"""Offline renderer/Worker contract tests. No browser or network is launched."""
from pathlib import Path
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from smoke_divar_collector_phase_b import make_store, TEMP
from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser
from divar_collector.models import DivarCrawlJob, DivarCrawlError, DivarPost, DivarPostObservation, DivarQueueTask
from divar_collector.selectors import PARSER_VERSION, RESULT_SELECTORS
from divar_collector.worker import Worker, RunLimits
from sqlalchemy import select

CAPTURE = ROOT / "artifacts/divar-browser-discovery-20261129-192531"
FINAL = (CAPTURE / "final-sanitized.html").read_text(encoding="utf-8")
INITIAL = (CAPTURE / "initial-sanitized.html").read_text(encoding="utf-8")
EXPECTED = json.loads((CAPTURE / "report.json").read_text(encoding="utf-8"))["cards"]
URL = "https://divar.ir/s/tabriz/buy-apartment"


class BrowserRendererTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, DIVAR_COLLECTOR_ENABLED="1", DIVAR_COLLECTOR_LIVE_FETCH="1",
                         DIVAR_COLLECTOR_BROWSER="1")
        env.start()
        self.addCleanup(env.stop)
        self.runtime = Mock()
        manager = Mock()
        manager.__enter__ = Mock(return_value=self.runtime)
        manager.__exit__ = Mock(return_value=False)
        factory = patch.object(browser_renderer, "_playwright", return_value=manager)
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        network = patch("requests.sessions.Session.request", side_effect=AssertionError("No network in offline tests"))
        network.start()
        self.addCleanup(network.stop)
        self.browser = self.runtime.chromium.launch.return_value
        self.context = self.browser.new_context.return_value
        self.page = self.context.new_page.return_value
        self.page.url = URL
        self.page.content.return_value = FINAL
        self.response = Mock(status=200, headers={"content-type": "text/html"}, url=URL)
        self.response.text.return_value = INITIAL
        self.response.request.resource_type = "document"
        self.response.request.is_navigation_request.return_value = True
        self.response.request.frame = self.page.main_frame
        self.response.request.url = URL
        self.response.request.redirected_from = None
        def navigate(*args, **kwargs):
            route = Mock(request=self.response.request)
            self.context.route.call_args.args[1](route)
            self.context.on.call_args.args[1](self.response)
            return self.response
        self.page.goto.side_effect = navigate
        self.anchors = Mock()
        self.anchors.count.return_value = 9
        anchor_mocks = []
        for expected in EXPECTED:
            anchor = Mock()
            anchor.get_attribute.return_value = expected["url"]
            anchor.locator.return_value.count.return_value = 1
            anchor.locator.return_value.first.inner_text.return_value = expected["title"]
            anchor_mocks.append(anchor)
        self.anchors.all.return_value = anchor_mocks
        empty = Mock()
        empty.count.return_value = 0
        self.page.locator.side_effect = lambda selector: self.anchors if selector == RESULT_SELECTORS["card"] else empty

    def _store(self):
        store = make_store()
        self.addCleanup(store.close)
        return store

    def _job(self, store):
        return queue.enqueue(store, submission_key=uuid4().hex, search_url=URL,
                             query_fingerprint="browser-fixture", policy_version=policy.POLICY_VERSION,
                             parser_version=PARSER_VERSION, max_pages=1, max_posts=5,
                             detail_fetch_enabled=False)

    def test_final_dom_contract_and_one_navigation(self):
        result = browser_renderer.render_public_page(URL)
        self.assertIsInstance(result, fetcher.FetchResult)
        self.assertFalse(result.blocked)
        self.assertEqual((result.body, result.dom_card_count, result.navigation_count), (FINAL, 9, 1))
        cards, skipped = result_parser.parse_cards(result.body)
        self.assertEqual(skipped, [])
        self.assertEqual([(c.post_id, c.title_raw, c.url) for c in cards[:5]],
                         [(c["source_post_id"], c["title"], c["url"]) for c in EXPECTED])
        self.page.goto.assert_called_once()
        self.browser.close.assert_called_once()
        self.assertIn("--no-proxy-server", self.runtime.chromium.launch.call_args.kwargs["args"])

    def test_worker_selects_renderer_and_persists_five(self):
        store = self._store()
        job = self._job(store)
        with patch.object(fetcher, "fetch_public_page", side_effect=AssertionError("HTTP fallback forbidden")):
            Worker(store, limits=RunLimits(max_pages=1, max_posts=5)).once()
        with store.session() as db:
            posts = db.scalars(select(DivarPost)).all()
            self.assertEqual({p.source_post_id for p in posts}, {p["source_post_id"] for p in EXPECTED})
            for post in posts:
                expected = next(c for c in EXPECTED if c["source_post_id"] == post.source_post_id)
                self.assertEqual((post.title_raw, post.canonical_url), (expected["title"], expected["url"]))
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts, row.details_fetched), (1, 5, 0))
            self.assertIsInstance(json.loads(row.checkpoint_json), dict)
        # Re-observe exactly those five through the existing fenced repository.
        self._job(store)
        claimed = queue.claim(store, "offline-dedup")
        for card in result_parser.parse_cards(FINAL)[0][:5]:
            saved = repository.save_discovered_post(store, claimed, source_post_id=card.post_id,
                    canonical_url=card.url, parser_version=PARSER_VERSION,
                    title_raw=card.title_raw, price_text_raw=card.price_text_raw)
            self.assertFalse(saved["created"])
        with store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPost)).all()), 5)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 10)

    def test_http_fetcher_is_preserved_when_browser_flag_off(self):
        os.environ["DIVAR_COLLECTOR_BROWSER"] = "0"
        response = fetcher.FetchResult(URL, 200, "text/html", FINAL, 0, False, URL)
        store = self._store()
        self._job(store)
        with patch.object(fetcher, "fetch_public_page", return_value=response) as http:
            Worker(store, limits=RunLimits(max_pages=1, max_posts=5)).once()
        http.assert_called_once()
        self.factory.assert_not_called()

    def test_disabled_browser_never_launches(self):
        os.environ["DIVAR_COLLECTOR_BROWSER"] = "0"
        with self.assertRaises(fetcher.FetchError) as caught:
            browser_renderer.render_public_page(URL)
        self.assertEqual(caught.exception.code, "browser_disabled")
        self.factory.assert_not_called()

    def test_live_fetch_off_blocks_default_worker(self):
        os.environ["DIVAR_COLLECTOR_LIVE_FETCH"] = "0"
        store = self._store()
        job = self._job(store)
        Worker(store).once()
        self.factory.assert_not_called()
        with store.session() as db:
            self.assertEqual(db.get(DivarCrawlJob, job["id"]).status, "failed")

    def test_captcha_and_access_statuses_stop_without_retry(self):
        for status, body in ((200, "<form id='challenge-form'></form>"), (401, ""), (403, ""), (429, "")):
            with self.subTest(status=status):
                self.response.status = status
                self.response.text.return_value = body
                self.page.content.return_value = body
                result = browser_renderer.render_public_page(URL)
                self.assertTrue(result.blocked)
                self.assertEqual(result.status_code, status)
        self.assertEqual(self.page.goto.call_count, 4)
        self.assertEqual(self.browser.close.call_count, 4)

    def test_async_source_restriction_stops_before_cards(self):
        def content():
            restricted = Mock(status=429, url="https://api.divar.ir/observed-test-only")
            restricted.request.resource_type = "xhr"
            self.context.on.call_args.args[1](restricted)
            return FINAL
        self.page.content.side_effect = content
        result = browser_renderer.render_public_page(URL)
        self.assertTrue(result.blocked)
        self.assertEqual((result.status_code, result.dom_card_count), (429, 0))
        self.anchors.count.assert_not_called()

    def test_timeout_closes_browser_and_worker_fails_terminally(self):
        store = self._store()
        job = self._job(store)
        self.page.goto.side_effect = TimeoutError("offline timeout")
        Worker(store).once()
        self.browser.close.assert_called_once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.status, row.stop_reason), ("failed", "NETWORK_ERROR"))
            task = db.scalar(select(DivarQueueTask))
            self.assertEqual((task.status, task.attempts), ("failed", 1))
            self.assertEqual(db.scalar(select(DivarCrawlError)).error_code, "browser_timeout")
            self.assertEqual(db.scalars(select(DivarPost)).all(), [])

    def test_unknown_dom_timeout_and_payload_limit(self):
        self.page.content.return_value = INITIAL
        self.anchors.count.return_value = 0
        with self.assertRaises(fetcher.FetchError) as caught:
            browser_renderer.render_public_page(URL, timeout=0.001)
        self.assertEqual(caught.exception.code, "browser_timeout")
        with self.assertRaises(fetcher.FetchError) as caught:
            browser_renderer.render_public_page(URL, max_bytes=100)
        self.assertEqual(caught.exception.code, "payload_limit")
        self.assertEqual(self.browser.close.call_count, 2)

    def test_chromium_network_timeout_is_classified_as_timeout(self):
        # Chromium reports net::ERR_TIMED_OUT as Playwright Error, rather than
        # the separate Playwright TimeoutError used for API deadlines.
        self.page.goto.side_effect = RuntimeError("Page.goto: net::ERR_TIMED_OUT")
        with self.assertRaises(fetcher.FetchError) as caught:
            browser_renderer.render_public_page(URL)
        self.assertEqual(caught.exception.code, "browser_timeout")
        self.assertFalse(caught.exception.retryable)
        self.browser.close.assert_called_once()

    def test_offhost_url_does_not_launch(self):
        with self.assertRaises(fetcher.FetchError):
            browser_renderer.render_public_page("https://example.org/")
        self.factory.assert_not_called()


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    if "core.app_logging" in sys.modules:
        sys.modules["core.app_logging"].shutdown_database_logs(timeout=3)
    if "core.db" in sys.modules:
        sys.modules["core.db"].engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
