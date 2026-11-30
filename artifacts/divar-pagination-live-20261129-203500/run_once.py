"""One local job, one browser, at most three DOM batches and fifteen posts."""
from pathlib import Path
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import platform
import sqlite3
import sys
import threading
import time
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

assert os.name == "nt" and platform.system() == "Windows"
sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT))
DB = OUT / "collector-test.sqlite3"
assert not DB.exists(), "This live test must never automatically repeat"
URL = "https://divar.ir/s/tabriz/buy-apartment"
os.environ.update(DATABASE_URL="sqlite:///" + DB.as_posix(),
    DIVAR_COLLECTOR_DATABASE_URL="sqlite:///" + DB.as_posix(),
    APP_SECRET_KEY="local-pagination-test-only", ADVISOR24_AUTO_SCHEMA="0",
    DIVAR_COLLECTOR_ENABLED="1", DIVAR_COLLECTOR_LIVE_FETCH="1", DIVAR_COLLECTOR_BROWSER="1",
    DIVAR_COLLECTOR_CONCURRENCY="1", DIVAR_COLLECTOR_REQUEST_INTERVAL="2")

from sqlalchemy import select
from playwright.sync_api import BrowserType, Page
from lxml import html
from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser
from divar_collector.models import (Base, DivarCrawlJob, DivarCrawlPage, DivarCrawlError,
    DivarPost, DivarPostObservation, DivarQueueTask, DivarWorker, DivarWorkerSlot)
from divar_collector.selectors import PARSER_VERSION, RESULT_SELECTORS
from divar_collector.store import Store, Limits
from divar_collector.worker import Worker, RunLimits

report = {"platform": platform.platform(), "sqlite": str(DB), "search_url": URL,
    "scope": {"max_pages": 3, "max_posts": 15, "jobs": 1, "workers": 1, "browsers": 1,
              "detail_fetch": False, "login": False, "proxy": None, "solver": False},
    "browser_launches": 0, "navigations": 0, "render_calls": 0, "pages": [],
    "network": [], "network_failures": [], "success": False}
network_bodies = []
initial_html = ""
active_page = None
all_cards = {}
post_times = {}
duplicate_checks = []
page_started = {}
store = Store("sqlite:///" + DB.as_posix(), Limits(slots=1, deadline_seconds=180,
    lease_seconds=240, request_interval=2, max_pages_per_job=3, max_posts_per_job=15))
Base.metadata.create_all(store.engine)  # Only this new disposable SQLite; no migrations.
with store.session() as db:
    db.add(DivarWorkerSlot(id=1))
job = queue.enqueue(store, submission_key="live-pagination-" + uuid4().hex,
    search_url=URL, query_fingerprint="local-tab-bounded-pagination", policy_version=policy.POLICY_VERSION,
    parser_version=PARSER_VERSION, max_pages=3, max_posts=15, max_runtime_seconds=180,
    detail_fetch_enabled=False)
report["job_id"] = job["id"]
with store.session() as db:
    db.scalar(select(DivarQueueTask)).max_attempts = 1
worker = Worker(store, limits=RunLimits(max_pages=3, max_posts=15, max_runtime_seconds=180))


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "available", "total_page", "available_page",
                                               "total_virtual", "available_virtual", "available_extended")]


def resource_sample(previous=None):
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    times = [wintypes.FILETIME() for _ in range(3)]
    assert ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(item) for item in times))
    ticks = [item.dwLowDateTime + (item.dwHighDateTime << 32) for item in times]
    cpu = None
    if previous is not None:
        idle, kernel, user = [a - b for a, b in zip(ticks, previous)]
        total = kernel + user
        cpu = round(100 * (total - idle) / total, 2) if total else 0
    return {"time": time.time(), "available_ram_mb": round(memory.available / 1048576, 2),
            "total_ram_mb": round(memory.total / 1048576, 2), "cpu_percent": cpu}, ticks


resources = []
monitor_done = threading.Event()
first_sample, first_ticks = resource_sample()
resources.append(first_sample)
if first_sample['available_ram_mb'] < 512:
    report['resource_stop'] = 'insufficient_ram_before_navigation'
    worker.stop.set()


def monitor():
    previous = first_ticks
    hot_seconds = 0
    while not monitor_done.wait(1):
        sample, previous = resource_sample(previous)
        resources.append(sample)
        hot_seconds = hot_seconds + 1 if sample["cpu_percent"] >= 95 else 0
        low_ram = sample["available_ram_mb"] < max(512, first_sample["available_ram_mb"] * 0.25)
        if low_ram or hot_seconds >= 15:
            report["resource_stop"] = "severe_ram_drop" if low_ram else "cpu_above_95_percent_for_15_seconds"
            worker.stop.set()
            return


monitor_thread = threading.Thread(target=monitor, daemon=True)
monitor_thread.start()
real_launch, real_goto = BrowserType.launch, Page.goto
real_render, real_parse = browser_renderer.render_public_page, result_parser.parse_cards
real_save, real_checkpoint = repository.save_discovered_post, queue.checkpoint


def logged_launch(self, *args, **kwargs):
    assert report["browser_launches"] == 0, "Only one Browser permitted"
    report["browser_launches"] += 1
    kwargs["args"] = list(kwargs.get("args", [])) + ["--log-net-log=" + str(OUT / "netlog.json")]
    result = real_launch(self, *args, **kwargs)
    report["browser_version"] = result.version
    return result


def finished(request):
    response = request.response()
    if response is None:
        return
    entry = {"url": response.url, "method": request.method, "status": response.status,
             "resource_type": request.resource_type, "content_type": response.headers.get("content-type"),
             "dom_batch_when_finished": report['render_calls']}
    report["network"].append(entry)
    if (urlsplit(response.url).hostname or "").endswith("divar.ir") and \
            request.resource_type in {"xhr", "fetch"} and "json" in (entry["content_type"] or ""):
        try:
            body = response.text()
            data = json.loads(body)
            entry["response_top_keys"] = list(data) if isinstance(data, dict) else "array"
            entry["response_bytes"] = len(body.encode())
            entry["response_sha256"] = hashlib.sha256(body.encode()).hexdigest()
            if request.post_data:
                entry["request_payload_sha256"] = hashlib.sha256(request.post_data.encode()).hexdigest()
            network_bodies.append((entry, body))
        except Exception as exc:
            entry["diagnostic_read_error"] = type(exc).__name__


def logged_goto(self, *args, **kwargs):
    global active_page, initial_html
    report["navigations"] += 1
    assert report["navigations"] <= 3
    active_page = self
    self.on("requestfinished", finished)
    self.on("requestfailed", lambda r: report["network_failures"].append({
        "url": r.url.split("?")[0], "resource_type": r.resource_type, "failure": r.failure}))
    response = real_goto(self, *args, **kwargs)
    if not initial_html and response is not None:
        initial_html = response.text()
        report["initial_html_bytes"] = len(initial_html.encode())
        report["initial_html_cards"] = len(real_parse(initial_html)[0])
    return response


def sanitize(body, target):
    tree = html.fromstring(body)
    for node in tree.xpath('//script | //comment()'):
        if node.getparent() is not None:
            node.getparent().remove(node)
    for node in tree.iter():
        for attr in list(node.attrib):
            if attr.startswith('on') or attr in {'value', 'nonce'}:
                del node.attrib[attr]
    target.write_text(html.tostring(tree, encoding='unicode'), encoding='utf-8')


def measured_render(*args, **kwargs):
    assert report["render_calls"] < 3, "No fourth page"
    report["render_calls"] += 1
    page = {"number": report["render_calls"], "url": args[0], "dom_cards": None, "parsed_cards": None,
            "unique_ids": None, "new_ids_discovered": None, "duplicate_ids": None,
            "records_inserted": 0, "records_updated": 0, "parse_skipped": None}
    report["pages"].append(page)
    began = time.perf_counter()
    page_started[page['number']] = began
    try:
        result = real_render(*args, **kwargs)
    except fetcher.FetchError as exc:
        page["error_code"] = exc.code
        cause = exc.__cause__ or exc.__context__
        if cause is not None:
            page["error_details"] = type(cause).__name__ + ': ' + str(cause)[:1000]
        raise
    finally:
        page["fetch_ms"] = round((time.perf_counter() - began) * 1000, 3)
    page.update(url=result.final_url, document_http_status=result.document_status,
        blocked=result.blocked, block_code=result.block_code, dom_cards=result.dom_card_count,
        continuation=result.continuation, scroll_geometry=result.continuation_evidence,
        html_sha256=hashlib.sha256(result.body.encode()).hexdigest(),
        dom_samples=result.dom_samples, renderer_ms=result.elapsed_ms)
    if result.body:
        sanitize(result.body, OUT / f'page-{page["number"]}-sanitized.html')
        page["visible_data_indexes"] = active_page.locator(RESULT_SELECTORS["card"]).evaluate_all(
            "nodes => nodes.map(n => n.closest('[data-index]')?.getAttribute('data-index') ?? null)")
    return result


def measured_parse(*args, **kwargs):
    cards, skipped = real_parse(*args, **kwargs)
    current = report["pages"][-1]
    ids = {card.post_id for card in cards}
    with store.session() as db:
        previous = set(db.scalars(select(DivarPost.source_post_id)).all())
    current.update(parsed_cards=len(cards), unique_ids=len(ids), source_post_ids=sorted(ids),
        new_ids_discovered=len(ids - previous), duplicate_ids=len(ids & previous),
        duplicate_cards_within_dom=len(cards) - len(ids), parse_skipped=skipped)
    all_cards.update({card.post_id: card for card in cards})
    return cards, skipped


def measured_save(*args, **kwargs):
    result = real_save(*args, **kwargs)
    page = report['pages'][-1]
    if not result.get('limit_reached'):
        post_id = kwargs['source_post_id']
        if post_id in post_times:
            old = post_times[post_id]
            duplicate_checks.append({'source_post_id': post_id,
                'first_seen_preserved': old['first_seen_at'] == result['first_seen_at'],
                'last_seen_advanced': old['last_seen_at'] < result['last_seen_at'],
                'new_record': result['created']})
        post_times[post_id] = result
        page['records_inserted' if result['created'] else 'records_updated'] += 1
        samples = {urljoin(page['url'], s['href']): s['title'] for s in page['dom_samples']}
        matched = samples.get(kwargs['canonical_url']) == kwargs.get('title_raw')
        page['titles_and_urls_match_browser'] = page.get('titles_and_urls_match_browser', True) and matched
    return result


def measured_checkpoint(*args, **kwargs):
    result = real_checkpoint(*args, **kwargs)
    page = report['pages'][-1]
    page['checkpoint'] = kwargs['state']
    with store.session() as db:
        page['sqlite_total'] = len(db.scalars(select(DivarPost)).all())
        page['observations_total'] = len(db.scalars(select(DivarPostObservation)).all())
    page['page_total_ms'] = round((time.perf_counter() - page_started[page['number']]) * 1000, 3)
    return result


started = time.perf_counter()
try:
    print('STARTING_ONE_LIVE_PAGINATION_JOB ' + job['id'], flush=True)
    with patch.object(BrowserType, 'launch', new=logged_launch), patch.object(Page, 'goto', new=logged_goto), \
         patch.object(browser_renderer, 'render_public_page', side_effect=measured_render), \
         patch.object(result_parser, 'parse_cards', side_effect=measured_parse), \
         patch.object(repository, 'save_discovered_post', side_effect=measured_save), \
         patch.object(queue, 'checkpoint', side_effect=measured_checkpoint), \
         patch.object(fetcher, 'fetch_public_page', side_effect=AssertionError('No HTTP fallback')):
        worker.once()
finally:
    worker.stop.set()
    queue.heartbeat(store, worker.id, 'stopped', 0)
    monitor_done.set()
    monitor_thread.join(timeout=3)
    final_sample, _ = resource_sample(first_ticks)
    resources.append(final_sample)
    report['resources'] = resources
    report['resource_summary'] = {'before': resources[1] if len(resources) > 2 else resources[0],
        'after': final_sample, 'min_available_ram_mb': min(r['available_ram_mb'] for r in resources),
        'peak_cpu_percent': max((r['cpu_percent'] or 0) for r in resources)}
    if queue.health(store)['outstanding']:
        queue.cancel(store, job['id'])
    report['outstanding_tasks'] = queue.health(store)['outstanding']
    with store.session() as db:
        row = db.get(DivarCrawlJob, job['id'])
        posts = db.scalars(select(DivarPost)).all()
        report.update(job_status=row.status, stop_reason=row.stop_reason, job_count=len(db.scalars(select(DivarCrawlJob)).all()),
            records_persisted=len(posts), unique_ids_persisted=len({p.source_post_id for p in posts}),
            observations=len(db.scalars(select(DivarPostObservation)).all()),
            pages_recorded=len(db.scalars(select(DivarCrawlPage)).all()),
            slot_free=db.get(DivarWorkerSlot, 1).task_id is None,
            worker_final_state=db.get(DivarWorker, worker.id).state,
            checkpoint=json.loads(row.checkpoint_json) if row.checkpoint_json else None,
            errors=[{'stage': e.stage, 'code': e.error_code, 'http_status': e.http_status} for e in db.scalars(select(DivarCrawlError))],
            persisted=[{'source_post_id': p.source_post_id, 'title': p.title_raw, 'price': p.price_text_raw,
                        'url': p.canonical_url, 'first_seen': p.first_seen_at.isoformat(),
                        'last_seen': p.last_seen_at.isoformat()} for p in posts])
    for entry, body in network_bodies:
        entry['listing_ids_present'] = sorted(post_id for post_id in all_cards if post_id in body)
    report['initial_html_contains_extracted_ids'] = sorted(k for k in all_cards if k in initial_html)
    report['continuation_actions'] = max(0, report['render_calls'] - 1)
    report['total_ms'] = round((time.perf_counter() - started) * 1000, 3)
    report['duplicate_checks'] = duplicate_checks
    verified = {'reobservations': len(duplicate_checks),
        'first_seen_preserved': all(c['first_seen_preserved'] for c in duplicate_checks),
        'last_seen_advanced': all(c['last_seen_advanced'] for c in duplicate_checks),
        'new_records': sum(c['new_record'] for c in duplicate_checks)}
    report['deduplication'] = verified
    report['success'] = (report['pages_recorded'] >= 2 and 1 <= report['records_persisted'] <= 15
        and report['browser_launches'] == 1 and report['job_count'] == 1 and not report['errors']
        and verified.get('new_records') == 0 and verified.get('reobservations', 0) > 0 and verified.get('first_seen_preserved')
        and verified.get('last_seen_advanced') and not report.get('resource_stop')
        and all(p.get('titles_and_urls_match_browser') for p in report['pages']))
    os.environ.update(DIVAR_COLLECTOR_ENABLED='0', DIVAR_COLLECTOR_LIVE_FETCH='0', DIVAR_COLLECTOR_BROWSER='0')
    report['final_process_flags'] = {'enabled': 0, 'live_fetch': 0, 'browser': 0}
    if 'core.app_logging' in sys.modules:
        sys.modules['core.app_logging'].shutdown_database_logs(timeout=3)
    if 'core.db' in sys.modules:
        sys.modules['core.db'].engine.dispose()
    store.close()
    with sqlite3.connect(DB) as db:
        report['sqlite_direct_count'] = db.execute('select count(*) from divar_posts').fetchone()[0]
        report['sqlite_distinct_ids'] = db.execute('select count(distinct source_post_id) from divar_posts').fetchone()[0]
    (OUT / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in {'network', 'resources', 'persisted'}},
                     ensure_ascii=False, indent=2), flush=True)
