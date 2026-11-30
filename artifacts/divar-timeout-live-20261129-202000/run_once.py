"""Measure the normal Worker -> optional Renderer path once, in isolated local SQLite."""
from pathlib import Path
import hashlib
import json
import os
import platform
import sqlite3
import sys
import time
from unittest.mock import patch
from urllib.parse import urljoin
from uuid import uuid4

assert os.name == "nt" and platform.system() == "Windows"
sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT))
DB = OUT / "collector-test.sqlite3"
assert not DB.exists(), "Never implicitly repeat the live test"
URL = "https://divar.ir/s/tabriz/buy-apartment"
os.environ.update(DATABASE_URL="sqlite:///" + DB.as_posix(),
                  DIVAR_COLLECTOR_DATABASE_URL="sqlite:///" + DB.as_posix(),
                  APP_SECRET_KEY="local-renderer-test-only", ADVISOR24_AUTO_SCHEMA="0",
                  DIVAR_COLLECTOR_ENABLED="1", DIVAR_COLLECTOR_LIVE_FETCH="1",
                  DIVAR_COLLECTOR_BROWSER="1", DIVAR_COLLECTOR_CONCURRENCY="1",
                  DIVAR_COLLECTOR_REQUEST_INTERVAL="2")

from sqlalchemy import select
from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser
from divar_collector.models import (
    Base, DivarCrawlJob, DivarCrawlPage, DivarCrawlError, DivarPost,
    DivarPostObservation, DivarQueueTask, DivarWorker, DivarWorkerSlot,
)
from divar_collector.selectors import PARSER_VERSION
from divar_collector.store import Limits, Store
from divar_collector.worker import Worker, RunLimits

report = {"platform": platform.platform(), "search_url": URL, "sqlite": str(DB),
          "scope": {"pages": 1, "posts": 5, "details": False, "pagination": False,
                    "proxy": None, "login": False, "solver": False},
          "renderer_calls": 0, "navigation_count": 0, "http_status": None,
          "dom_cards": 0, "parsed_cards": 0, "unique_ids": 0,
          "records_persisted": 0, "storage_ms": 0.0, "success": False}
store = Store("sqlite:///" + DB.as_posix(), Limits(slots=1, deadline_seconds=90,
              lease_seconds=150, request_interval=2, max_pages_per_job=1, max_posts_per_job=5))
# Schema creation solely for this new disposable SQLite file, no migration runner.
Base.metadata.create_all(store.engine)
with store.session() as db:
    db.add(DivarWorkerSlot(id=1))


def new_job(label):
    return queue.enqueue(store, submission_key=label + "-" + uuid4().hex,
                         search_url=URL, query_fingerprint="local-browser-live",
                         policy_version=policy.POLICY_VERSION, parser_version=PARSER_VERSION,
                         max_pages=1, max_posts=5, max_runtime_seconds=90, detail_fetch_enabled=False)


job = new_job("live")
report["job_id"] = job["id"]
with store.session() as db:
    db.scalar(select(DivarQueueTask)).max_attempts = 1
captured = {}
real_render = browser_renderer.render_public_page
real_parse = result_parser.parse_cards
real_save = repository.save_discovered_post


def measured_render(*args, **kwargs):
    assert report["renderer_calls"] == 0, "A second browser run is forbidden"
    report["renderer_calls"] += 1
    try:
        result = real_render(*args, **kwargs)
    except fetcher.FetchError as exc:
        report["render_error"] = exc.code
        cause = exc.__cause__ or exc.__context__
        if cause is not None:
            report["render_error_details"] = type(cause).__name__ + ": " + str(cause)[:1000]
        raise
    captured["result"] = result
    report.update(navigation_count=result.navigation_count, http_status=result.status_code,
                  document_http_status=result.document_status, content_type=result.content_type,
                  blocked=result.blocked, block_code=result.block_code,
                  blocked_url=result.headers.get("x-divar-blocked-url"),
                  challenge_marker=policy.challenge_marker(result.body), dom_cards=result.dom_card_count,
                  renderer_ms=result.elapsed_ms, final_dom_bytes=len(result.body.encode("utf-8")),
                  browser_closed=True,
                  final_dom_sha256=hashlib.sha256(result.body.encode("utf-8")).hexdigest(),
                  browser_samples=result.dom_samples)
    # DOM fixture excludes scripts/form values; listing markup remains available offline.
    if result.body:
        from lxml import html
        tree = html.fromstring(result.body)
        for node in tree.xpath("//script | //comment()"):
            if node.getparent() is not None:
                node.getparent().remove(node)
        for node in tree.iter():
            for attr in list(node.attrib):
                if attr.startswith("on") or attr in {"value", "nonce"}:
                    del node.attrib[attr]
        (OUT / "final-sanitized.html").write_text(html.tostring(tree, encoding="unicode"), encoding="utf-8")
    return result


def measured_parse(*args, **kwargs):
    cards, skipped = real_parse(*args, **kwargs)
    captured["cards"] = cards
    report.update(parsed_cards=len(cards), unique_ids=len({c.post_id for c in cards}),
                  skipped=skipped, duplicate_cards=len(cards) - len({c.post_id for c in cards}))
    return cards, skipped


def measured_save(*args, **kwargs):
    started = time.perf_counter()
    try:
        return real_save(*args, **kwargs)
    finally:
        report["storage_ms"] += (time.perf_counter() - started) * 1000


worker = Worker(store, limits=RunLimits(max_pages=1, max_posts=5, max_runtime_seconds=90))
from playwright.sync_api import BrowserType, Page
real_launch = BrowserType.launch
real_goto = Page.goto
report["navigation_attempts"] = 0
report["network_responses"] = []
report["network_failures"] = []


def logged_launch(self, *args, **kwargs):
    # NetLog records transport evidence without changing the connection policy.
    kwargs["args"] = list(kwargs.get("args", [])) + ["--log-net-log=" + str(OUT / "netlog.json")]
    report["launch_settings"] = {"headless": kwargs.get("headless"), "args": kwargs["args"]}
    browser = real_launch(self, *args, **kwargs)
    report["browser_version"] = browser.version
    return browser


def logged_goto(self, *args, **kwargs):
    assert report["navigation_attempts"] == 0, "Exactly one navigation permitted"
    report["navigation_attempts"] += 1
    report["navigation_settings"] = kwargs.copy()
    self.on("response", lambda r: report["network_responses"].append({
        "url": r.url, "status": r.status, "resource_type": r.request.resource_type,
        "content_type": r.headers.get("content-type")}))
    self.on("requestfailed", lambda r: report["network_failures"].append({
        "url": r.url, "method": r.method, "resource_type": r.resource_type, "failure": r.failure}))
    navigation_started = time.perf_counter()
    try:
        result = real_goto(self, *args, **kwargs)
        report["completed_navigations"] = 1
        return result
    finally:
        report["navigation_ms"] = round((time.perf_counter() - navigation_started) * 1000, 3)


started = time.perf_counter()
try:
    print("STARTING_ONE_LIVE_WORKER_JOB " + job["id"], flush=True)
    with patch.object(BrowserType, "launch", new=logged_launch), \
         patch.object(Page, "goto", new=logged_goto), \
         patch.object(browser_renderer, "render_public_page", side_effect=measured_render), \
         patch.object(result_parser, "parse_cards", side_effect=measured_parse), \
         patch.object(repository, "save_discovered_post", side_effect=measured_save), \
         patch.object(fetcher, "fetch_public_page", side_effect=AssertionError("No HTTP fallback")):
        worker.once()  # Actual default transport selection, not an injected fetch function.
    report["worker_ms"] = round((time.perf_counter() - started) * 1000, 3)
    with store.session() as db:
        posts = db.scalars(select(DivarPost)).all()
        row = db.get(DivarCrawlJob, job["id"])
        report.update(records_persisted=len(posts), job_status=row.status, stop_reason=row.stop_reason,
                      pages_recorded=len(db.scalars(select(DivarCrawlPage)).all()),
                      checkpoint=json.loads(row.checkpoint_json) if row.checkpoint_json else None,
                      observations_before_dedup=len(db.scalars(select(DivarPostObservation)).all()),
                      errors=[{"stage": e.stage, "code": e.error_code, "http_status": e.http_status,
                               "message": e.message_sanitized} for e in db.scalars(select(DivarCrawlError))],
                      persisted=[{"source_post_id": p.source_post_id, "title": p.title_raw,
                                  "price": p.price_text_raw, "url": p.canonical_url} for p in posts])
    result = captured.get("result")
    if posts and result is not None and not result.blocked:
        expected = {urljoin(result.final_url, s["href"]): s["title"] for s in result.dom_samples}
        report["titles_and_urls_match_browser"] = all(expected.get(p["url"]) == p["title"]
                                                        for p in report["persisted"])
        report["unique_ids_selected"] = len({p["source_post_id"] for p in report["persisted"]})
        # Verify re-registration offline using the same five captured cards.
        # This does not run Worker/Renderer or navigate a second time.
        os.environ.update(DIVAR_COLLECTOR_LIVE_FETCH="0", DIVAR_COLLECTOR_BROWSER="0")
        dedup_job = new_job("offline-dedup")
        claim = queue.claim(store, "offline-dedup-verification")
        report["dedup_verification_job_id"] = dedup_job["id"]
        checks = []
        selected = {p["source_post_id"] for p in report["persisted"]}
        for card in captured["cards"]:
            if card.post_id in selected:
                saved = repository.save_discovered_post(store, claim, source_post_id=card.post_id,
                    canonical_url=card.url, parser_version=PARSER_VERSION,
                    title_raw=card.title_raw, price_text_raw=card.price_text_raw)
                checks.append(saved["created"])
        queue.complete(store, claim, stop_reason="SAFETY_LIMIT_REACHED")
        with store.session() as db:
            report["records_after_dedup"] = len(db.scalars(select(DivarPost)).all())
            report["observations_after_dedup"] = len(db.scalars(select(DivarPostObservation)).all())
        report["dedup_new_records"] = sum(checks)
        report["dedup_reobserved"] = len(checks)
        report["success"] = (1 <= report["records_persisted"] <= 5 and
            report["titles_and_urls_match_browser"] and report["navigation_count"] == 1 and
            report["dedup_new_records"] == 0 and
            report["records_after_dedup"] == report["records_persisted"] and not report["errors"])
finally:
    worker.stop.set()
    queue.heartbeat(store, worker.id, "stopped", 0)
    if queue.health(store)["outstanding"]:
        # There is only this test's isolated database; do not leave retry work.
        with store.session() as db:
            pending = db.scalars(select(DivarCrawlJob).where(DivarCrawlJob.status.in_(["running", "queued"]))).all()
        for item in pending:
            queue.cancel(store, item.id)
    report["outstanding_tasks"] = queue.health(store)["outstanding"]
    with store.session() as db:
        report["slot_free"] = db.get(DivarWorkerSlot, 1).task_id is None
    report["worker_final_status"] = "stopped"
    os.environ.update(DIVAR_COLLECTOR_ENABLED="0", DIVAR_COLLECTOR_LIVE_FETCH="0", DIVAR_COLLECTOR_BROWSER="0")
    report["final_process_flags"] = {"enabled": 0, "live_fetch": 0, "browser": 0}
    if "core.app_logging" in sys.modules:
        sys.modules["core.app_logging"].shutdown_database_logs(timeout=3)
    if "core.db" in sys.modules:
        sys.modules["core.db"].engine.dispose()
    store.close()
    with sqlite3.connect(DB) as db:
        report["sqlite_direct_post_count"] = db.execute("select count(*) from divar_posts").fetchone()[0]
        report["sqlite_distinct_ids"] = db.execute("select count(distinct source_post_id) from divar_posts").fetchone()[0]
    report["storage_ms"] = round(report["storage_ms"], 3)
    report["total_ms"] = round((time.perf_counter() - started) * 1000, 3)
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
