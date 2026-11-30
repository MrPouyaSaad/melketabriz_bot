"""One Windows-local measurement using the existing collector, not a collector implementation."""
from pathlib import Path
import hashlib
import json
import os
import platform
import sys
import time
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

assert os.name == "nt" and platform.system() == "Windows"
sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT))
DB = OUT / "collector-test.sqlite3"
assert not DB.exists(), "Never reuse a database or repeat a live test implicitly"
URL = "https://divar.ir/s/tabriz/buy-apartment"
os.environ.update(
    DATABASE_URL="sqlite:///" + DB.as_posix(),
    DIVAR_COLLECTOR_DATABASE_URL="sqlite:///" + DB.as_posix(),
    APP_SECRET_KEY="local-divar-live-test-only",
    ADVISOR24_AUTO_SCHEMA="0",
    DIVAR_COLLECTOR_ENABLED="1", DIVAR_COLLECTOR_LIVE_FETCH="1",
    DIVAR_COLLECTOR_BROWSER="0", DIVAR_COLLECTOR_CONCURRENCY="1",
    DIVAR_COLLECTOR_REQUEST_INTERVAL="2",
)

import requests
from sqlalchemy import select
from divar_collector import fetcher, normalizer, policy, queue, repository, result_parser
from divar_collector.models import (
    Base, DivarCrawlError, DivarCrawlJob, DivarCrawlPage, DivarPost,
    DivarPostObservation, DivarQueueTask, DivarWorkerSlot,
)
from divar_collector.selectors import PARSER_VERSION
from divar_collector.store import Limits, Store
from divar_collector.worker import RunLimits, Worker

report = {
    "platform": platform.platform(), "python": platform.python_version(),
    "url": URL, "database": str(DB), "production_access": False,
    "limits": {"pages": 1, "posts": 5, "attempts": 1, "slots": 1,
               "details": False, "browser": False, "proxy": None, "redirects": False},
    "http_send_attempts": 0, "http_responses": 0,
    "http_status": None, "content_type": None, "html_bytes": 0,
    "cards_detected": 0, "cards_parsed": 0, "unique_ids": 0,
    "digit_normalized_cards": 0, "persisted_normalized_records": 0,
    "records_persisted": 0, "duplicates_in_html": 0,
    "duplicate_records": 0, "storage_calls": 0, "storage_ms": 0.0,
    "request_ms": None, "success": False,
}
captured = {}


class OneRequestSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False  # Includes environment/system proxy discovery.
        self.proxies.clear()
        self.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))

    def send(self, request, **kwargs):
        assert request.method == "GET" and request.url == URL
        assert report["http_send_attempts"] == 0, "Second request forbidden"
        assert not kwargs.get("proxies"), "Proxy forbidden"
        kwargs["allow_redirects"] = False
        report["http_send_attempts"] += 1
        try:
            response = super().send(request, **kwargs)
        except requests.RequestException as exc:
            report["transport_error"] = {"type": type(exc).__name__, "message": str(exc)}
            raise
        report.update(http_responses=1, http_status=response.status_code,
                      content_type=response.headers.get("Content-Type"),
                      content_length_header=response.headers.get("Content-Length"))
        original_chunks = response.iter_content
        def measured_chunks(*args, **kw):
            for chunk in original_chunks(*args, **kw):
                report["html_bytes"] += len(chunk)
                yield chunk
        response.iter_content = measured_chunks
        return response


session = OneRequestSession()
store = Store("sqlite:///" + DB.as_posix(),
              Limits(slots=1, deadline_seconds=45, lease_seconds=120,
                     request_interval=2, max_pages_per_job=1, max_posts_per_job=5))
# Initialize only the brand-new disposable SQLite fixture. No migration runner,
# schema upgrade, existing database, application startup or service is invoked.
Base.metadata.create_all(store.engine)
with store.session() as db:
    db.add(DivarWorkerSlot(id=1))
job = queue.enqueue(store, submission_key="local-live-" + uuid4().hex,
                    search_url=URL, query_fingerprint="local-live-tabriz",
                    policy_version=policy.POLICY_VERSION, parser_version=PARSER_VERSION,
                    max_pages=1, max_posts=5, max_runtime_seconds=45,
                    detail_fetch_enabled=False)
report["job_id"] = job["id"]
with store.session() as db:
    task = db.scalar(select(DivarQueueTask).where(DivarQueueTask.job_id == job["id"]))
    task.max_attempts = 1

original_parse = result_parser.parse_cards
original_save = repository.save_discovered_post


def measured_parse(*args, **kwargs):
    cards, skipped = original_parse(*args, **kwargs)
    captured["cards"] = cards
    report.update(cards_detected=len(cards) + len(skipped), cards_parsed=len(cards),
                  unique_ids=len({card.post_id for card in cards}),
                  duplicates_in_html=len(cards) - len({card.post_id for card in cards}),
                  skipped_cards=skipped,
                  digit_normalized_cards=len({card.post_id for card in cards
                                             if card.area_text_raw is not None}))
    return cards, skipped


def measured_save(*args, **kwargs):
    started = time.perf_counter()
    try:
        return original_save(*args, **kwargs)
    finally:
        report["storage_calls"] += 1
        report["storage_ms"] += (time.perf_counter() - started) * 1000


def live_fetch(url, throttle):
    assert url == URL
    started = time.perf_counter()
    try:
        result = fetcher.fetch_public_page(url, session=session, timeout=15, throttle=throttle)
        captured["result"] = result
        report.update(blocked=result.blocked, block_code=result.block_code,
                      challenge_marker=policy.challenge_marker(result.body),
                      html_sha256=hashlib.sha256(result.body.encode("utf-8")).hexdigest(),
                      captcha_config_present="CAPTCHA_SITE_KEY" in result.body,
                      captcha_domain_present="CAPTCHA_DOMAIN" in result.body,
                      recaptcha_script_present="recaptcha" in result.body.lower())
        return result
    except fetcher.FetchError as exc:
        report["fetch_error"] = exc.code
        raise
    finally:
        report["request_ms"] = round((time.perf_counter() - started) * 1000, 3)


worker = Worker(store, fetch=live_fetch,
                limits=RunLimits(max_pages=1, max_posts=5, max_runtime_seconds=45))
started = time.perf_counter()
try:
    print(json.dumps({"starting_one_local_job": job["id"], "database": str(DB)}), flush=True)
    with patch.object(result_parser, "parse_cards", measured_parse), \
         patch.object(repository, "save_discovered_post", measured_save):
        worker.once()  # Deliberately never Worker.run(), retry or a second once().
    with store.session() as db:
        row = db.get(DivarCrawlJob, job["id"])
        task = db.scalar(select(DivarQueueTask).where(DivarQueueTask.job_id == job["id"]))
        posts = db.scalars(select(DivarPost)).all()
        errors = db.scalars(select(DivarCrawlError)).all()
        observations = db.scalars(select(DivarPostObservation)).all()
        report.update(job_status=row.status, stop_reason=row.stop_reason,
                      task_status=task.status, attempts=task.attempts,
                      pages_recorded=len(db.scalars(select(DivarCrawlPage)).all()),
                      records_persisted=len(posts), observations=len(observations),
                      checkpoint=json.loads(row.checkpoint_json) if row.checkpoint_json else None,
                      persisted_normalized_records=sum(post.title_normalized is not None or
                                                       post.price_amount_normalized is not None for post in posts),
                      duplicate_records=len(posts) - len({post.source_post_id for post in posts}),
                      errors=[{"stage": e.stage, "code": e.error_code,
                               "http_status": e.http_status, "message": e.message_sanitized} for e in errors],
                      samples=[{"source_post_id": p.source_post_id, "title": p.title_raw,
                                "price": p.price_text_raw, "url": p.canonical_url,
                                "normalized_price": str(p.price_amount_normalized)
                                if p.price_amount_normalized is not None else None} for p in posts[:3]])
        report["success"] = bool(posts) and not report.get("blocked", False)
    result = captured.get("result")
    if result is not None and not report["success"]:
        from lxml import html
        tree = html.fromstring(result.body or "<html></html>")
        report["response_title"] = tree.xpath("string(//title)")[:200]
        # Diagnostic fixture retains DOM/cards, without scripts, cookies or form secrets.
        for node in tree.xpath("//script | //comment()"):
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
        for node in tree.iter():
            for attr in list(node.attrib):
                if attr.lower().startswith("on") or attr.lower() in {"value", "nonce", "integrity"}:
                    del node.attrib[attr]
            if node.tag == "meta" and "content" in node.attrib:
                del node.attrib["content"]
            for attr in ("src", "href", "action"):
                if node.get(attr):
                    parts = urlsplit(node.get(attr))
                    node.set(attr, urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")))
        fixture = OUT / "response-sanitized.html"
        fixture.write_text(html.tostring(tree, encoding="unicode"), encoding="utf-8")
        report["diagnostic_fixture"] = str(fixture)
finally:
    worker.stop.set()
    queue.heartbeat(store, worker.id, "stopped", 0)
    if queue.health(store)["outstanding"]:
        queue.cancel(store, job["id"])
    report["outstanding_tasks"] = queue.health(store)["outstanding"]
    with store.session() as db:
        report["slot_free"] = db.get(DivarWorkerSlot, 1).task_id is None
    os.environ.update(DIVAR_COLLECTOR_ENABLED="0", DIVAR_COLLECTOR_LIVE_FETCH="0")
    report.update(worker_final_status="stopped", final_feature_flags={"enabled": 0, "live_fetch": 0},
                  total_ms=round((time.perf_counter() - started) * 1000, 3))
    report["storage_ms"] = round(report["storage_ms"], 3)
    session.close()
    if "core.app_logging" in sys.modules:
        sys.modules["core.app_logging"].shutdown_database_logs(timeout=3)
    if "core.db" in sys.modules:
        sys.modules["core.db"].engine.dispose()
    store.close()
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
