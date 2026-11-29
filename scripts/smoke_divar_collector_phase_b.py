"""Phase B tests: fetch/parse/normalize/dedup/pagination. No real network.

Uses public-shaped HTML fixtures modelled on the documented sample selectors.
Nothing here bypasses CAPTCHA or access limits; 403/429 fixtures assert a safe
BLOCKED_BY_SOURCE stop. Run after Phase A.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-divar-phase-b-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{(Path(TEMP.name) / 'main.db').as_posix()}",
                  APP_SECRET_KEY="divar-phase-b-test-only")

from divar_collector import (detail_parser, fetcher, normalizer, pagination,
                             policy, repository, result_parser, url_builder)
from divar_collector import queue
from divar_collector.worker import Worker, RunLimits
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
        self.assertFalse(result_parser.schema_anomaly([]))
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

    def _run_worker(self, result):
        store = make_store()
        self.addCleanup(store.close)
        job = queue.enqueue(store, submission_key=uuid4().hex,
                            search_url="https://divar.ir/s/tabriz/buy-apartment",
                            query_fingerprint="fp", policy_version=policy.POLICY_VERSION,
                            parser_version=PARSER_VERSION, max_pages=1, max_posts=5)
        Worker(store, fetch=lambda url, throttle: result,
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

    def test_http403_and_429_block(self):
        for status in (403, 429):
            result = self._fetch(status, "denied")
            self.assertTrue(result.blocked)
            self.assertEqual(result.block_code, "BLOCKED_BY_SOURCE")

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
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)