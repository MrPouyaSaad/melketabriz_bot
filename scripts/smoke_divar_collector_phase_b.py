"""Phase B tests: fetch/parse/normalize/dedup/pagination. No real network.

Uses public-shaped HTML fixtures modelled on the documented sample selectors.
Nothing here bypasses CAPTCHA or access limits; 403/429 fixtures assert a safe
BLOCKED_BY_SOURCE stop. Run after Phase A.
"""
from __future__ import annotations

import os
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-divar-phase-b-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'main.db').as_posix()}",
                  APP_SECRET_KEY="divar-phase-b-test-only")

from divar_collector import (detail_parser, fetcher, normalizer, pagination,
                             policy, repository, result_parser, url_builder)
from divar_collector import queue
from divar_collector.worker import Worker, RunLimits, _load_checkpoint
from divar_collector.models import (DivarCrawlError, DivarCrawlJob, DivarCrawlPage,
                                    DivarPost, DivarPostObservation, now)
from sqlalchemy import select
from divar_collector.selectors import PARSER_VERSION
from divar_collector.store import Store, Limits

# A result page fixture with two valid cards, one missing id, and a next link.
RESULT_HTML = """
<html><body>
<div class="kt-post-card">
  <a class="kt-post-card__action" href="/v/example/gakvkyPJ">
    <div class="kt-post-card__title">فروش آپارتمان در ولیعصر رشدیه نصر</div>
    <div class="kt-post-card__description">۲۶,۵۰۰,۰۰۰,۰۰۰ تومان</div>
    <div class="kt-post-card-thumbnail"><img src="/img/a.jpg"></div>
    <span class="kt-post-card-thumbnail__badge">پله</span>
  </a>
</div>
<div class="kt-post-card">
  <a class="kt-post-card__action" href="https://divar.ir/v/example/abc12345">
    <div class="kt-post-card__title">آپارتمان نوساز</div>
    <div class="kt-post-card__description">۱۲,۰۰۰,۰۰۰,۰۰۰ تومان</div>
  </a>
</div>
<div class="kt-post-card">
  <a class="kt-post-card__action" href="/v/example/x">بدون شناسه معتبر</a>
</div>
<a rel="next" href="/s/tabriz/buy-apartment?page=2">بعدی</a>
</body></html>
"""

DETAIL_HTML = """
<html><body>
<h1 class="kt-page-title__title">فروش آپارتمان ۱۵۵ متری ولیعصر</h1>
<dl>
  <div class="kt-group-row"><dt>متراژ</dt><dd>۱۵۵ متر</dd></div>
  <div class="kt-group-row"><dt>سال ساخت</dt><dd>۱۴۰۰</dd></div>
  <div class="kt-group-row"><dt>اتاق</dt><dd>۳</dd></div>
  <div class="kt-group-row"><dt>طبقه</dt><dd>۴</dd></div>
  <div class="kt-group-row"><dt>کل طبقات</dt><dd>۵</dd></div>
  <div class="kt-group-row"><dt>قیمت کل</dt><dd>۲۶,۵۰۰,۰۰۰,۰۰۰ تومان</dd></div>
  <div class="kt-group-row"><dt>پارکینگ</dt><dd>دارد</dd></div>
  <div class="kt-group-row"><dt>آسانسور</dt><dd>دارد</dd></div>
  <div class="kt-group-row"><dt>انباری</dt><dd>ندارد</dd></div>
</dl>
<div class="kt-description-row__text">توضیحات نمونه آگهی عمومی</div>
</body></html>
"""


def make_store():
    store = Store(f"sqlite:///{(Path(TEMP.name) / (uuid4().hex + '.db')).as_posix()}",
                  Limits(request_interval=0.001, deadline_seconds=1, lease_seconds=5))
    store.migrate()
    return store


class FakeResponse:
    def __init__(self, status=200, body="", content_type="text/html; charset=utf-8",
                 final_url=None, headers=None):
        self.status_code = status
        self._body = body.encode("utf-8")
        self.headers = {"Content-Type": content_type}
        if headers:
            self.headers.update(headers)
        self.url = final_url or "https://divar.ir/s/tabriz/buy-apartment"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, chunk_size):
        yield self._body


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class URLBuilder(unittest.TestCase):
    def test_basic_and_encoding(self):
        url = url_builder.build_search_url(city="tabriz", category="buy-apartment", query_text="ولیعصر")
        self.assertTrue(url.startswith("https://divar.ir/s/tabriz/buy-apartment"))
        self.assertIn("q=", url)

    def test_reproducible_and_reparseable(self):
        a = url_builder.build_search_url(query_text="ولیعصر", min_area=100, max_area=200, rooms=3)
        b = url_builder.build_search_url(query_text="ولیعصر", min_area=100, max_area=200, rooms=3)
        self.assertEqual(a, b)
        self.assertIn("min_area=100", a)
        self.assertIn("rooms=3", a)

    def test_rejects_bad_category_and_negative(self):
        with self.assertRaises(url_builder.URLBuildError):
            url_builder.build_search_url(category="private-api")
        with self.assertRaises(url_builder.URLBuildError):
            url_builder.build_search_url(min_price=-5)

    def test_bbox_passthrough_only_when_supplied(self):
        url = url_builder.build_search_url(bbox="45.7,37.8,46.7,38.3")
        self.assertIn("bbox=45.7", url)
        self.assertIn("46.7", url)
        self.assertNotIn(" ", url)


class ResultParser(unittest.TestCase):
    def test_url_safe_ids_are_bounded_ascii(self):
        for post_id in ("waAwo6Y_", "ab-CD_12", "abc123", "A" * 64):
            with self.subTest(post_id=post_id):
                self.assertEqual(result_parser._post_id_from_href("/v/sample/" + post_id), post_id)
        self.assertEqual(result_parser._post_id_from_href("/v/sample/waAwo6Y_?q=1#fragment"), "waAwo6Y_")
        self.assertIsNone(result_parser._post_id_from_href(None))
        self.assertIsNone(result_parser._post_id_from_href(""))
        for post_id in ("abc12", "A" * 65, "abcdef!", "abc.defg", "abc+defg", "abcdef%5F", "abcdefش"):
            with self.subTest(post_id=post_id):
                self.assertIsNone(result_parser._post_id_from_href("/v/sample/" + post_id))

    def test_extract_cards_and_skip_invalid(self):
        cards, skipped = result_parser.parse_cards(RESULT_HTML)
        self.assertEqual(len(cards), 2)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(cards[0].post_id, "gakvkyPJ")
        self.assertEqual(cards[0].url, "https://divar.ir/v/example/gakvkyPJ")
        self.assertIn("ولیعصر", cards[0].title_raw)
        self.assertEqual(cards[0].badges, ["پله"])

    def test_missing_fields_are_none_not_guessed(self):
        cards, _ = result_parser.parse_cards(RESULT_HTML)
        self.assertIsNone(cards[1].thumbnail_url)
        self.assertEqual(cards[1].badges, [])

    def test_schema_change_and_empty(self):
        self.assertTrue(result_parser.schema_anomaly([]))
        cards, _ = result_parser.parse_cards("<html><body>بدون کارت</body></html>")
        self.assertEqual(cards, [])


class DetailParser(unittest.TestCase):
    def test_extract_fields_order_independent(self):
        detail = detail_parser.parse_detail(DETAIL_HTML, post_id="gakvkyPJ")
        fields = detail_parser.detail_to_fields(detail)
        self.assertEqual(fields["area_sqm"], normalizer.parse_decimal("۱۵۵"))
        self.assertEqual(fields["build_year"], 1400)
        self.assertEqual(fields["rooms"], 3)
        self.assertEqual(fields["floor"], 4)
        self.assertEqual(fields["total_floors"], 5)
        self.assertEqual(fields["price_unit"], "toman")
        self.assertEqual(fields["amenities"]["parking"], "YES")
        self.assertEqual(fields["amenities"]["storage"], "NO")
        self.assertEqual(fields["amenities"]["balcony"], "UNKNOWN")

    def test_no_contact_extraction(self):
        detail = detail_parser.parse_detail(DETAIL_HTML)
        self.assertNotIn("phone", detail.rows)
        self.assertNotIn("09121112222", str(detail.rows))


class Normalizer(unittest.TestCase):
    def test_persian_and_arabic_digits(self):
        self.assertEqual(normalizer.parse_int("۱۵۵"), 155)
        self.assertEqual(normalizer.parse_int("١٥٥"), 155)
        self.assertEqual(normalizer.parse_decimal("۲۶,۵۰۰,۰۰۰,۰۰۰"), 26500000000)

    def test_missing_is_none_not_zero(self):
        self.assertIsNone(normalizer.parse_int(None))
        self.assertIsNone(normalizer.parse_int(""))
        self.assertIsNone(normalizer.parse_decimal("abc"))

    def test_price_unit_detection_no_conversion(self):
        amount, unit = normalizer.normalize_price("۲۶,۵۰۰,۰۰۰,۰۰۰ تومان")
        self.assertEqual(unit, "toman")
        self.assertEqual(amount, 26500000000)
        self.assertEqual(normalizer.detect_price_unit("۱۰۰ ریال"), "rial")
        self.assertEqual(normalizer.detect_price_unit("۱۰۰"), "unknown")


class FetcherSafety(unittest.TestCase):
    def test_host_validation(self):
        with self.assertRaises(fetcher.FetchError):
            fetcher.fetch_public_page("https://evil.example/x")

    def test_403_blocks_without_retry(self):
        session = FakeSession(FakeResponse(status=403, body="<html>denied</html>"))
        result = fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)
        self.assertTrue(result.blocked)
        self.assertEqual(result.block_code, "BLOCKED_BY_SOURCE")
        self.assertEqual(len(session.calls), 1)  # no circumvention retry

    def test_429_blocks(self):
        session = FakeSession(FakeResponse(status=429, body="rate"))
        result = fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)
        self.assertTrue(result.blocked)

    def test_challenge_detection(self):
        session = FakeSession(FakeResponse(status=200, body="<title>attention required</title>"))
        result = fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)
        self.assertTrue(result.blocked)

    def test_redirect_off_host_blocked(self):
        session = FakeSession(FakeResponse(status=200, body="<html></html>",
                                           final_url="https://evil.example/landing"))
        with self.assertRaises(fetcher.FetchError):
            fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)

    def test_timeout_is_retryable(self):
        import requests
        class TimeoutSession:
            def get(self, url, **kwargs):
                raise requests.Timeout()
        with self.assertRaises(fetcher.FetchError) as caught:
            fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=TimeoutSession())
        self.assertTrue(caught.exception.retryable)


class Pagination(unittest.TestCase):
    def test_duplicate_page_detection(self):
        cards, _ = result_parser.parse_cards(RESULT_HTML)
        state = pagination.PageState()
        first = pagination.advance(state, cards, next_href="/s/tabriz/buy-apartment?page=2")
        self.assertEqual(first, "NEXT_URL")
        # Same page again (no new cards) with no continuation -> stop.
        state2 = pagination.PageState()
        pagination.advance(state2, cards, next_href=None)
        status = pagination.advance(state2, cards, next_href=None)
        self.assertIn(status, (pagination.NO_NEXT_PAGE, pagination.POSSIBLE_END_UNCONFIRMED))

    def test_explicit_end_and_blocked(self):
        cards, _ = result_parser.parse_cards(RESULT_HTML)
        self.assertEqual(pagination.advance(pagination.PageState(), cards, explicit_end=True), pagination.END_CONFIRMED)
        self.assertEqual(pagination.advance(pagination.PageState(), cards, blocked=True), pagination.BLOCKED_BY_SOURCE)

    def test_safety_limit(self):
        cards, _ = result_parser.parse_cards(RESULT_HTML)
        state = pagination.PageState(page_sequence=50)
        self.assertEqual(pagination.advance(state, cards, next_href="/x", max_cycles=50), pagination.SAFETY_LIMIT_REACHED)

    def test_no_next_link_means_no_guess(self):
        self.assertIsNone(pagination.next_page_link("<html><body>no link</body></html>"))


class RepositoryPipeline(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.addCleanup(self.store.close)
        self.job = queue.enqueue(self.store, submission_key=uuid4().hex,
                                 search_url="https://divar.ir/s/tabriz/buy-apartment",
                                 query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                                 parser_version=PARSER_VERSION)
        self.claimed = queue.claim(self.store, "w")

    def test_full_pipeline_dedup_and_price_change(self):
        detail = detail_parser.parse_detail(DETAIL_HTML, post_id="gakvkyPJ")
        fields = detail_parser.detail_to_fields(detail)
        first = repository.save_discovered_post(self.store, self.claimed,
            source_post_id="gakvkyPJ", canonical_url="https://divar.ir/v/example/gakvkyPJ",
            parser_version=PARSER_VERSION, fields=fields)
        self.assertTrue(first["created"])
        self.assertEqual(first["change"]["type"], "initial")
        # Re-run same data: no duplicate, unchanged.
        second = repository.save_discovered_post(self.store, self.claimed,
            source_post_id="gakvkyPJ", canonical_url="https://divar.ir/v/example/gakvkyPJ",
            parser_version=PARSER_VERSION, fields=fields)
        self.assertFalse(second["created"])
        self.assertEqual(second["change"]["type"], "unchanged")
        self.assertEqual(first["first_seen_at"], second["first_seen_at"])
        # Price change is tracked.
        changed = dict(fields)
        changed["price_amount"] = normalizer.parse_decimal("۲۷,۰۰۰,۰۰۰,۰۰۰")
        third = repository.save_discovered_post(self.store, self.claimed,
            source_post_id="gakvkyPJ", canonical_url="https://divar.ir/v/example/gakvkyPJ",
            parser_version=PARSER_VERSION, fields=changed)
        self.assertEqual(third["change"]["type"], "changed")
        with self.store.session() as db:
            from sqlalchemy import select, func
            self.assertEqual(db.scalar(select(func.count()).select_from(DivarPost)), 1)
            self.assertEqual(db.scalar(select(func.count()).select_from(DivarPostObservation)), 3)
            post = db.scalar(select(DivarPost))
            self.assertIsNotNone(post.price_amount_normalized)

    def test_missing_detail_keeps_card_unavailable(self):
        repository.record_detail_unavailable(self.store, self.claimed,
            source_post_id="nocard", canonical_url="https://divar.ir/v/example/nocard",
            parser_version=PARSER_VERSION)
        with self.store.session() as db:
            post = db.scalar(select(DivarPost))
            self.assertEqual(post.detail_status, "unavailable")
            self.assertIsNone(post.price_amount_normalized)

    def test_incomplete_html_no_guess(self):
        cards, skipped = result_parser.parse_cards("<html><body><div>ناقص</div></body></html>")
        self.assertEqual(cards, [])
        detail = detail_parser.parse_detail("<html><body>ناقص</body></html>")
        fields = detail_parser.detail_to_fields(detail)
        self.assertIsNone(fields["area_sqm"])
        self.assertIsNone(fields["price_amount"])


class RenderedDOMFixture(unittest.TestCase):
    """Real captured page.content() enters the existing Worker.fetch contract."""

    @classmethod
    def setUpClass(cls):
        capture = ROOT / "artifacts/divar-browser-discovery-20261129-192531"
        cls.rendered = (capture / "final-sanitized.html").read_text(encoding="utf-8")
        cls.initial = (capture / "initial-sanitized.html").read_text(encoding="utf-8")
        cls.expected = json.loads((capture / "report.json").read_text(encoding="utf-8"))["cards"]
        assert [card["source_post_id"] for card in cls.expected] == [
            "waAwo6Y_", "gaMY2fON", "waIwThoG", "ga931zsS", "ganT2CS9"]

    def setUp(self):
        flags = patch.dict(os.environ, DIVAR_COLLECTOR_ENABLED="1", DIVAR_COLLECTOR_LIVE_FETCH="0",
                           DIVAR_COLLECTOR_BROWSER="0")
        flags.start()
        self.addCleanup(flags.stop)
        self.store = make_store()
        self.addCleanup(self.store.close)

    def _job(self):
        return queue.enqueue(self.store, submission_key=uuid4().hex,
                             search_url="https://divar.ir/s/tabriz/buy-apartment",
                             query_fingerprint="real-rendered-fixture", policy_version=policy.POLICY_VERSION,
                             parser_version=PARSER_VERSION, max_pages=1, max_posts=5,
                             detail_fetch_enabled=False)

    def _assert_five(self, rows):
        actual = {row.source_post_id: row for row in rows}
        self.assertEqual(set(actual), {card["source_post_id"] for card in self.expected})
        for expected in self.expected:
            row = actual[expected["source_post_id"]]
            self.assertEqual(row.title_raw, expected["title"])
            self.assertEqual(row.canonical_url, expected["url"])

    def test_first_five_cards_match_browser_capture(self):
        cards, skipped = result_parser.parse_cards(self.rendered)
        self.assertEqual(skipped, [])
        self.assertEqual(len(cards), 9)  # Full capture has nine; inspect only the first five.
        for card, expected in zip(cards[:5], self.expected):
            self.assertEqual((card.post_id, card.title_raw, card.url),
                             (expected["source_post_id"], expected["title"], expected["url"]))

    def test_worker_accepts_final_dom_and_persists_exactly_five(self):
        job = self._job()
        calls = []
        def captured_dom(url, throttle):
            calls.append(url)
            return fetcher.FetchResult(url=url, status_code=200, content_type="text/html",
                                       body=self.rendered, elapsed_ms=0, redirected=False, final_url=url)
        with patch("requests.sessions.Session.request", side_effect=AssertionError("Network forbidden")):
            Worker(self.store, fetch=captured_dom, limits=RunLimits(max_pages=1, max_posts=5)).once()
        self.assertEqual(calls, [job["search_url"]])
        with self.store.session() as db:
            self._assert_five(db.scalars(select(DivarPost)).all())
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts, row.details_fetched), (1, 5, 0))
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 5)
            self.assertEqual(db.scalars(select(DivarCrawlError)).all(), [])
            self.assertIsInstance(json.loads(row.checkpoint_json), dict)

    def test_same_five_cards_are_not_inserted_twice(self):
        self._job()
        claimed = queue.claim(self.store, "rendered-fixture-dedup")
        cards, _ = result_parser.parse_cards(self.rendered)
        for pass_number in range(2):
            for card in cards[:5]:
                saved = repository.save_discovered_post(
                    self.store, claimed, source_post_id=card.post_id, canonical_url=card.url,
                    parser_version=PARSER_VERSION, title_raw=card.title_raw, price_text_raw=card.price_text_raw)
                self.assertEqual(saved["created"], pass_number == 0)
            with self.store.session() as db:
                self._assert_five(db.scalars(select(DivarPost)).all())
        with self.store.session() as db:
            # A second observation is allowed; the listing row remains unique.
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 10)

    def test_initial_html_is_not_treated_as_rendered_results(self):
        self.assertFalse(policy.inspect_response(200, self.initial).blocked)
        self.assertEqual(result_parser.parse_cards(self.initial)[0], [])
        self.assertTrue(result_parser.schema_anomaly([], document=self.initial))
        job = self._job()
        result = fetcher.FetchResult(url=job["search_url"], status_code=200, content_type="text/html",
                                     body=self.initial, elapsed_ms=0, redirected=False, final_url=job["search_url"])
        with patch("requests.sessions.Session.request", side_effect=AssertionError("Network forbidden")):
            Worker(self.store, fetch=lambda url, throttle: result).once()
        with self.store.session() as db:
            self.assertEqual(db.scalars(select(DivarPost)).all(), [])
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.status, row.stop_reason), ("failed", "PARSER_SCHEMA_CHANGED"))


class CaptchaClassification(unittest.TestCase):
    """Offline regression: CAPTCHA must block, never look like an empty page."""

    # CAPTCHA marker placed well past the first 2 KiB (the old blind spot).
    CAPTCHA_HTML = ("<html><head></head><body>" + ("<div>" + "x" * 3000 + "</div>")
                    + "<script>window.__challenge = 'captcha';</script></body></html>")
    EMPTY_HTML = "<html><body><div class='kt-post-card__empty'>نتیجه‌ای یافت نشد</div></body></html>"

    def setUp(self):
        self._prev = os.environ.get("DIVAR_COLLECTOR_ENABLED")
        os.environ["DIVAR_COLLECTOR_ENABLED"] = "1"
        self.addCleanup(lambda: (os.environ.__setitem__("DIVAR_COLLECTOR_ENABLED", self._prev)
                                 if self._prev is not None else
                                 os.environ.pop("DIVAR_COLLECTOR_ENABLED", None)))

    def _fetch(self, status, body):
        session = FakeSession(FakeResponse(status=status, body=body))
        return fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)

    def _result(self, status, body):
        return fetcher.FetchResult(url="https://divar.ir/s/tabriz/buy-apartment",
                                   status_code=status, content_type="text/html",
                                   body=body, elapsed_ms=1, redirected=False,
                                   final_url="https://divar.ir/s/tabriz/buy-apartment")

    def _run_worker(self, result, detail_fetch=None):
        store = make_store()
        self.worker_store = store
        self.addCleanup(store.close)
        job = queue.enqueue(store, submission_key=uuid4().hex,
                            search_url="https://divar.ir/s/tabriz/buy-apartment",
                            query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                            parser_version=PARSER_VERSION, max_pages=1, max_posts=5,
                            detail_fetch_enabled=detail_fetch is not None)
        Worker(store, fetch=lambda url, throttle: result,
               detail_fetch=detail_fetch,
               limits=RunLimits(max_pages=1, max_posts=5, max_runtime_seconds=30)).once()
        with store.session() as db:
            from sqlalchemy import func
            row = db.get(DivarCrawlJob, job["id"])
            posts = db.scalar(select(func.count()).select_from(DivarPost))
            pages = db.scalar(select(func.count()).select_from(DivarCrawlPage))
            errors = db.scalars(select(DivarCrawlError)).all()
            return row, posts, pages, errors

    def test_marker_beyond_head_is_detected(self):
        self.assertGreater(self.CAPTCHA_HTML.lower().find("captcha"), 2048)
        self.assertEqual(policy.challenge_marker(self.CAPTCHA_HTML), "captcha")
        self.assertTrue(policy.inspect_response(200, self.CAPTCHA_HTML).blocked)

    def test_http200_captcha_blocks(self):
        result = self._fetch(200, self.CAPTCHA_HTML)
        self.assertTrue(result.blocked)
        self.assertEqual(result.block_code, "CHALLENGE_DETECTED")

    def test_http200_empty_page_not_blocked(self):
        result = self._fetch(200, self.EMPTY_HTML)
        self.assertFalse(result.blocked)
        cards, _ = result_parser.parse_cards(self.EMPTY_HTML)
        self.assertEqual(cards, [])
        self.assertEqual(pagination.advance(pagination.PageState(), cards, next_href=None),
                         pagination.NO_NEXT_PAGE)

    def test_http200_cards_not_blocked(self):
        result = self._fetch(200, RESULT_HTML)
        self.assertFalse(result.blocked)
        cards, _ = result_parser.parse_cards(RESULT_HTML)
        self.assertEqual(len(cards), 2)

    def test_recaptcha_script_is_not_a_challenge(self):
        # Benign Google reCAPTCHA include on a normal 200 listing page (the
        # production false positive: "captcha" is a substring of "recaptcha").
        body = ("<html><head><script src='https://www.google.com/recaptcha/api.js'></script>"
                "</head><body>" + RESULT_HTML + "</body></html>")
        result = self._fetch(200, body)
        self.assertFalse(result.blocked)
        cards, _ = result_parser.parse_cards(body)
        self.assertEqual(len(cards), 2)

    def test_grecaptcha_render_is_not_a_challenge(self):
        body = "<html><body><script>grecaptcha.render('x');</script></body></html>"
        self.assertFalse(self._fetch(200, body).blocked)
        self.assertIsNone(policy.challenge_marker(body))

    def test_standalone_captcha_blocks(self):
        body = "<html><body><div id='captcha'>verify you are human</div></body></html>"
        result = self._fetch(200, body)
        self.assertTrue(result.blocked)
        self.assertEqual(result.block_code, "CHALLENGE_DETECTED")

    def test_worker_recaptcha_page_persists_cards(self):
        body = ("<html><head><script src='https://www.google.com/recaptcha/api.js'></script>"
                "</head><body>" + RESULT_HTML + "</body></html>")
        row, posts, pages, errors = self._run_worker(self._result(200, body))
        self.assertEqual(posts, 2)
        self.assertEqual(row.new_posts, 2)
        self.assertEqual(errors, [])

    def test_http403_and_429_block(self):
        for status in (403, 429):
            result = self._fetch(status, "denied")
            self.assertTrue(result.blocked)
            self.assertEqual(result.block_code, "BLOCKED_BY_SOURCE")

    def test_captcha_site_key_configuration_is_allowed(self):
        self.assertFalse(self._fetch(200, '<script>window.CAPTCHA_SITE_KEY="public";</script>').blocked)

    def test_captcha_domain_configuration_is_allowed(self):
        self.assertFalse(self._fetch(200, '<script>window.CAPTCHA_DOMAIN="divar.ir";</script>').blocked)

    def test_four_card_fixture_reaches_parser(self):
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        result = self._fetch(200, body)
        self.assertFalse(result.blocked)
        cards, skipped = result_parser.parse_cards(result.body)
        self.assertEqual([card.post_id for card in cards], ["fixture1", "fixture2", "fixture3", "fixture4"])
        self.assertEqual(skipped, [])

    def test_large_normal_html_with_captcha_configuration_is_allowed(self):
        # Representative fixture, not a captured live response. Keep the cards
        # after a large application script to cover the production page shape.
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        body = body.replace("</head>", "<script>/*" + "x" * (694 * 1024) + "*/</script></head>")
        result = self._fetch(200, body)
        self.assertFalse(result.blocked)
        self.assertEqual(len(result_parser.parse_cards(result.body)[0]), 4)

    def test_challenge_with_stale_cards_still_blocks(self):
        body = (ROOT / "scripts/fixtures/divar/challenge.html").read_text(encoding="utf-8") + RESULT_HTML
        result = self._fetch(200, body)
        self.assertTrue(result.blocked)
        row, posts, pages, errors = self._run_worker(result)
        self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")
        self.assertIsNone(row.checkpoint_json)
        self.assertEqual((posts, pages), (0, 0))

    def test_configuration_strings_and_comments_are_not_challenges(self):
        body = ('<!-- captcha-page access denied --><script type="application/json">'
                '{"captcha": {"error": "unusual traffic", "type": "geetest"}}</script>'
                '<script>window.CAPTCHA_SITE_KEY="public";</script>')
        self.assertFalse(self._fetch(200, body).blocked)

    def test_visible_instructions_and_security_markup_block(self):
        for body in ("<h1>Complete the CAPTCHA to continue</h1>",
                     "<h1>لطفاً تأیید کنید که ربات نیستید</h1>",
                     '<form id="challenge-form"></form>',
                     '<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1"></script>'):
            with self.subTest(body=body):
                self.assertTrue(self._fetch(200, body).blocked)

    def test_four_cards_persist_and_checkpoint(self):
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        row, posts, pages, errors = self._run_worker(self._fetch(200, body))
        self.assertEqual((posts, pages, row.new_posts), (4, 1, 4))
        self.assertEqual(errors, [])
        self.assertIsNotNone(row.checkpoint_json)
        with self.worker_store.session() as db:
            saved = db.scalars(select(DivarPost).order_by(DivarPost.source_post_id)).all()
            self.assertEqual([post.source_post_id for post in saved],
                             ["fixture1", "fixture2", "fixture3", "fixture4"])
            cards, _ = result_parser.parse_cards(body)
            for post, card in zip(saved, cards):
                self.assertEqual(post.canonical_url, card.url)
                self.assertEqual(post.title_raw, card.title_raw)
                self.assertEqual(post.price_text_raw, card.price_text_raw)
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 4)
        # No explicit continuation or confirmed end: extraction worked, but
        # complete coverage must not be claimed from consuming ids twice.
        self.assertEqual(row.status, "incomplete")
        self.assertEqual(row.stop_reason, "POSSIBLE_END_UNCONFIRMED")

    def test_checkpoint_is_an_object_with_completed_page_state(self):
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        row, posts, pages, errors = self._run_worker(self._fetch(200, body))
        data = json.loads(row.checkpoint_json)
        self.assertIsInstance(data, dict)
        self.assertEqual(data["pagination"]["page_sequence"], 1)
        self.assertEqual(len(data["pagination"]["seen_page_hashes"]), 1)
        self.assertEqual(data["pagination"]["last_post_id"], "fixture4")
        restored = _load_checkpoint(row.checkpoint_json)
        self.assertEqual(restored["pagination"].seen_post_ids,
                         {"fixture1", "fixture2", "fixture3", "fixture4"})
        self.assertEqual(restored["pages_seen"], 1)

    def test_legacy_double_encoded_checkpoint_is_loadable(self):
        data = {"pagination": {"seen_post_ids": ["fixture1"]}, "new_posts": 1}
        restored = _load_checkpoint(json.dumps(json.dumps(data)))
        self.assertEqual(restored["new_posts"], 1)
        self.assertEqual(restored["pagination"].seen_post_ids, {"fixture1"})

    def test_retry_resumes_saved_url_and_preserves_page_history(self):
        from datetime import timedelta
        store = make_store()
        self.addCleanup(store.close)
        job = queue.enqueue(store, submission_key=uuid4().hex,
                            search_url="https://divar.ir/s/tabriz/buy-apartment",
                            query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                            parser_version=PARSER_VERSION, max_pages=3, max_posts=10)
        calls = []
        def interrupted_fetch(url, throttle):
            calls.append(url)
            if len(calls) == 1:
                return self._fetch(200, RESULT_HTML)
            raise fetcher.FetchError("timeout")
        Worker(store, fetch=interrupted_fetch).once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertNotEqual(row.status, "succeeded")
            task = db.scalar(select(queue.DivarQueueTask).where(queue.DivarQueueTask.job_id == job["id"]))
            self.assertEqual(task.status, "retry")
            task.available_at = now() - timedelta(seconds=1)
        def resumed_fetch(url, throttle):
            calls.append(url)
            return self._fetch(200, self.EMPTY_HTML)
        self.assertTrue(Worker(store, fetch=resumed_fetch).once())
        self.assertEqual(calls[1:], ["https://divar.ir/s/tabriz/buy-apartment?page=2"] * 2)
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual((row.pages_seen, row.new_posts), (2, 2))
            self.assertEqual(row.status, "succeeded")
            pages = db.scalars(select(DivarCrawlPage).order_by(DivarCrawlPage.page_sequence)).all()
            self.assertEqual([page.page_sequence for page in pages], [1, 2])
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 2)

    def test_duplicate_cards_do_not_repeat_observations(self):
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        duplicate = '<a class="kt-post-card__action" href="/v/sample/fixture4"></a>'
        self._run_worker(self._fetch(200, body.replace("</body>", duplicate + "</body>")))
        with self.worker_store.session() as db:
            self.assertEqual(len(db.scalars(select(DivarPostObservation)).all()), 4)

    def test_unknown_html_fails_instead_of_claiming_empty_success(self):
        for body in ("", "<html><body>unexpected structure</body></html>",
                     '<html><body><div class="kt-post-card">changed markup</div></body></html>'):
            with self.subTest(body=body):
                row, posts, pages, errors = self._run_worker(self._fetch(200, body))
                self.assertEqual(row.status, "failed")
                self.assertEqual(row.stop_reason, "PARSER_SCHEMA_CHANGED")
                self.assertIsNone(row.checkpoint_json)
                self.assertEqual((posts, pages), (0, 0))
                self.assertEqual(errors[0].stage, "parse")

    def test_invalid_cards_are_not_an_empty_page(self):
        body = self.EMPTY_HTML.replace("</body>", '<a class="kt-post-card__action" href="/v/example/x"></a></body>')
        row, posts, pages, errors = self._run_worker(self._fetch(200, body))
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.stop_reason, "PARSER_SCHEMA_CHANGED")

    def test_detail_error_never_reports_job_success(self):
        def offline_detail(url, throttle):
            raise fetcher.FetchError("timeout")
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        row, posts, pages, errors = self._run_worker(self._fetch(200, body), offline_detail)
        self.assertNotEqual(row.status, "succeeded")
        self.assertTrue(errors)

    def test_duplicate_ids_persist_once_and_missing_fields_stay_null(self):
        body = (ROOT / "scripts/fixtures/divar/normal_four_cards.html").read_text(encoding="utf-8")
        duplicate = '<a class="kt-post-card__action" href="/v/sample/fixture4"></a>'
        body = body.replace("</body>", duplicate + "</body>")
        row, posts, pages, errors = self._run_worker(self._fetch(200, body))
        self.assertEqual((posts, row.new_posts), (4, 4))
        # Verify the actual repository output, including the fieldless fourth card.
        store = make_store()
        self.addCleanup(store.close)
        job = queue.enqueue(store, submission_key=uuid4().hex,
                            search_url="https://divar.ir/s/tabriz/buy-apartment",
                            query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                            parser_version=PARSER_VERSION, max_pages=1, max_posts=5)
        Worker(store, fetch=lambda url, throttle: self._fetch(200, body)).once()
        with store.session() as db:
            post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == "fixture4"))
            for name in ("title_raw", "price_text_raw", "area_sqm", "rooms", "price_amount_normalized"):
                self.assertIsNone(getattr(post, name), name)

    def test_http_status_blocks_never_checkpoint_or_retry(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                session = FakeSession(FakeResponse(status=status, body=RESULT_HTML))
                result = fetcher.fetch_public_page("https://divar.ir/s/tabriz/buy-apartment", session=session)
                row, posts, pages, errors = self._run_worker(result)
                self.assertEqual(len(session.calls), 1)
                self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")
                self.assertIsNone(row.checkpoint_json)
                self.assertEqual((posts, pages), (0, 0))

    def test_incomplete_html_allowed_without_fabricated_cards(self):
        for body in ("", "<html><body><div", "<html><body>empty", "not html"):
            with self.subTest(body=body):
                result = self._fetch(200, body)
                self.assertFalse(result.blocked)
                self.assertEqual(result_parser.parse_cards(body)[0], [])

    def test_blocked_second_page_preserves_existing_checkpoint(self):
        store = make_store()
        self.addCleanup(store.close)
        job = queue.enqueue(store, submission_key=uuid4().hex,
                            search_url="https://divar.ir/s/tabriz/buy-apartment",
                            query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                            parser_version=PARSER_VERSION, max_pages=3, max_posts=5)
        calls = []
        saved = []
        def offline_fetch(url, throttle):
            calls.append(url)
            if len(calls) == 1:
                return self._fetch(200, RESULT_HTML)
            with store.session() as db:
                saved.append(db.get(DivarCrawlJob, job["id"]).checkpoint_json)
            return self._fetch(200, self.CAPTCHA_HTML)
        Worker(store, fetch=offline_fetch).once()
        with store.session() as db:
            row = db.get(DivarCrawlJob, job["id"])
            self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")
            self.assertEqual(row.checkpoint_json, saved[0])
            self.assertEqual(row.pages_seen, 1)
        self.assertEqual(len(calls), 2)

    def test_blocked_detail_stops_entire_source_before_checkpoint(self):
        for status, body in ((401, ""), (403, ""), (429, ""), (200, self.CAPTCHA_HTML)):
            with self.subTest(status=status):
                calls = []
                def offline_detail(url, throttle):
                    calls.append(url)
                    return self._fetch(status, body)
                row, posts, pages, errors = self._run_worker(self._fetch(200, RESULT_HTML), offline_detail)
                self.assertEqual(row.status, "failed")
                self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")
                self.assertIsNone(row.checkpoint_json)
                self.assertEqual(pages, 0)
                self.assertEqual(len(calls), 1)
                self.assertEqual(errors[0].stage, "detail")

    def test_worker_captcha_terminal_blocked_no_success(self):
        row, posts, pages, errors = self._run_worker(self._result(200, self.CAPTCHA_HTML))
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.stop_reason, "BLOCKED_BY_SOURCE")
        self.assertIsNone(row.checkpoint_json)  # checkpoint never advanced
        self.assertEqual(posts, 0)              # no extraction claimed
        self.assertEqual(pages, 0)              # no page recorded
        self.assertTrue(errors)
        err = errors[0]
        self.assertEqual(err.http_status, 200)
        self.assertEqual(err.error_code, "CHALLENGE_DETECTED")
        self.assertIn("divar.ir", err.message_sanitized)

    def test_worker_empty_page_completes_normally(self):
        row, posts, pages, errors = self._run_worker(self._result(200, self.EMPTY_HTML))
        self.assertEqual(row.status, "succeeded")
        self.assertEqual(row.stop_reason, "NO_NEXT_PAGE")
        self.assertEqual(row.pages_seen, 1)
        self.assertIsNotNone(row.checkpoint_json)
        self.assertEqual(posts, 0)

    def test_worker_cards_page_parses(self):
        row, posts, pages, errors = self._run_worker(self._result(200, RESULT_HTML))
        self.assertEqual(posts, 2)
        self.assertEqual(row.new_posts, 2)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    # queue's audit imports can open core.db's independent SQLite pool. Release
    # it before deleting main.db; hiding WinError 32 would mask a failed gate.
    if "core.db" in sys.modules:
        sys.modules["core.db"].engine.dispose()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
