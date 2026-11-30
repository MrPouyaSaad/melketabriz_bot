"""One local 250-post job. No raw headers, cookies, bodies or NetLog saved."""
from pathlib import Path
from process_resources import ProcessTreeSampler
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
RUN_STARTED = time.monotonic()
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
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
from playwright.sync_api import BrowserType, Page, Locator
from lxml import html
from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser, normalizer, detail_fetcher, detail_parser
from divar_collector.models import (Base, DivarCrawlJob, DivarCrawlPage, DivarCrawlError,
    DivarPost, DivarPostObservation, DivarQueueTask, DivarWorker, DivarWorkerSlot)
from divar_collector.selectors import PARSER_VERSION, RESULT_SELECTORS
from divar_collector.store import Store, Limits
from divar_collector.worker import Worker, RunLimits

report = {"platform": platform.platform(), "sqlite": str(DB), "search_url": URL,
    "scope": {"max_dom_batches": 81, "max_scrolls": 80, "max_posts": 250, "max_seconds": 600,
              "work_seconds": 590, "cleanup_reserve_seconds": 10, "jobs": 1, "workers": 1, "browsers": 1,
              "detail_fetch": False, "login": False, "proxy": None, "solver": False},
    "browser_launches": 0, "navigations": 0, "scrolls": 0, "render_calls": 0, "pages": [],
    "network": [], "network_failures": [], "success": False}
network_bodies = []
report['milestones_50'] = []
report['renderer_stops'] = []
committed_inserts = 0
initial_html = ""
active_page = None
all_cards = {}
post_times = {}
duplicate_checks = []
page_started = {}
store = Store("sqlite:///" + DB.as_posix(), Limits(slots=1, deadline_seconds=600,
    lease_seconds=660, request_interval=2, max_pages_per_job=81, max_posts_per_job=250))
Base.metadata.create_all(store.engine)  # Only this new disposable SQLite; no migrations.
with store.session() as db:
    db.add(DivarWorkerSlot(id=1))
job = queue.enqueue(store, submission_key="live-pagination-" + uuid4().hex,
    search_url=URL, query_fingerprint="local-tab-bounded-pagination", policy_version=policy.POLICY_VERSION,
    parser_version=PARSER_VERSION, max_pages=81, max_posts=250, max_runtime_seconds=600,
    detail_fetch_enabled=False)
report["job_id"] = job["id"]
with store.session() as db:
    db.scalar(select(DivarQueueTask)).max_attempts = 1
worker = Worker(store, limits=RunLimits(max_pages=81, max_posts=250,
    max_runtime_seconds=max(.1, 590 - (time.monotonic() - RUN_STARTED)), max_browser_navigations=1))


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


process_sampler = ProcessTreeSampler()
process_resources = [process_sampler.sample()]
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
        process_resources.append(process_sampler.sample())
        if time.monotonic() - RUN_STARTED >= 590:
            report['deadline_stop'] = True
            worker.stop.set()
            return
        hot_seconds = hot_seconds + 1 if sample["cpu_percent"] >= 95 else 0
        low_ram = sample["available_ram_mb"] < max(512, first_sample["available_ram_mb"] * 0.25)
        if low_ram or hot_seconds >= 15:
            report["resource_stop"] = "severe_ram_drop" if low_ram else "cpu_above_95_percent_for_15_seconds"
            worker.stop.set()
            return


monitor_thread = threading.Thread(target=monitor, daemon=True)
monitor_thread.start()
real_launch, real_goto = BrowserType.launch, Page.goto
real_browser_close = __import__("playwright.sync_api", fromlist=["Browser"]).Browser.close
real_evaluate = Locator.evaluate
real_render, real_parse = browser_renderer.render_public_page, result_parser.parse_cards
real_save, real_checkpoint = repository.save_discovered_post, queue.checkpoint
real_card_fields = normalizer.card_fields
real_detail_fields = detail_parser.detail_to_fields
real_detail_fetch = detail_fetcher.fetch_detail
real_detail_parse = detail_parser.parse_detail
real_public_fetch = fetcher.fetch_public_page
report['timings_ms'] = {'normalize': 0, 'database_repository': 0, 'detail_fetch_including_rate_wait': 0,
    'parse_cards': 0, 'parse_details': 0, 'checkpoint': 0}
report['detail_requests'] = []
report['details_with_content'] = 0
report['browser_requests_total'] = 0
report['browser_requests_first_party'] = 0
report['http_requests'] = []
request_entries = {}

def browser_requested(request):
    report['browser_requests_total'] += 1
    entry = dict(request_id=report['browser_requests_total'], url=safe_url(request.url), method=request.method, resource_type=request.resource_type, started_ms=(time.monotonic()-RUN_STARTED)*1000)
    report['http_requests'].append(entry)
    request_entries[request] = entry
    host = (urlsplit(request.url).hostname or '').lower()
    if host == 'divar.ir' or host.endswith('.divar.ir'):
        report['browser_requests_first_party'] += 1

def responded(response):
    entry = request_entries.get(response.request)
    if entry is not None:
        entry.update(status=response.status, content_type=response.headers.get('content-type'),
                     response_headers_ms=(time.monotonic()-RUN_STARTED)*1000)


def timed(name, fn):
    def wrapped(*args, **kwargs):
        report.setdefault('call_counts', {}).setdefault(name, 0)
        report['call_counts'][name] += 1
        began = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            report['timings_ms'][name] += (time.perf_counter() - began) * 1000
    return wrapped

def measured_detail(*args, **kwargs):
    began = time.perf_counter()
    entry = {'url': safe_url(args[0])}
    report['detail_requests'].append(entry)
    print('DETAIL_REQUEST', len(report['detail_requests']), flush=True)
    try:
        result = real_detail_fetch(*args, **kwargs)
        entry.update(status=result.status_code, content_type=result.content_type,
            html_bytes=len(result.body.encode()), response_ms=result.elapsed_ms,
            blocked=result.blocked, block_code=result.block_code)
        return result
    except fetcher.FetchError as exc:
        entry.update(error_code=exc.code, http_status=exc.http_status)
        raise
    finally:
        entry['total_ms'] = (time.perf_counter() - began) * 1000
        report['timings_ms']['detail_fetch_including_rate_wait'] += entry['total_ms']

def measured_detail_parse(*args, **kwargs):
    began = time.perf_counter()
    try:
        detail = real_detail_parse(*args, **kwargs)
        valid = bool(detail.title_raw and (detail.rows or detail.description_raw))
        report['details_with_content'] += int(valid)
        report['detail_requests'][-1].update(parsed_title_present=bool(detail.title_raw),
            parsed_field_count=len(detail.rows), parsed_description_present=bool(detail.description_raw))
        if not valid:
            raise fetcher.FetchError('detail_content_missing', retryable=False)
        return detail
    finally:
        report['timings_ms']['parse_details'] += (time.perf_counter() - began) * 1000



def logged_close(self, *args, **kwargs):
    result = real_browser_close(self, *args, **kwargs)
    report['browser_closed'] = not self.is_connected()
    return result


def logged_launch(self, *args, **kwargs):
    assert report["browser_launches"] == 0, "Only one Browser permitted"
    report["browser_launches"] += 1
    result = real_launch(self, *args, **kwargs)
    report["browser_version"] = result.version
    return result


def logged_evaluate(self, expression, arg=None, **kwargs):
    if expression == browser_renderer._SCROLLER and arg is True:
        assert report['scrolls'] < 80
        report['scrolls'] += 1
    return real_evaluate(self, expression, arg, **kwargs)


def safe_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ''
    if parts.port:
        host += ':' + str(parts.port)
    # Keep the observed endpoint and query names; redact every query value.
    query = urlencode([(key, '[redacted]') for key, _ in parse_qsl(parts.query, keep_blank_values=True)])
    return urlunsplit((parts.scheme, host, parts.path, query, ''))


def relevant(request):
    host = (urlsplit(request.url).hostname or '').lower()
    return (host == 'divar.ir' or host.endswith('.divar.ir')) and request.resource_type in {'document', 'xhr', 'fetch'}


def public_text(data):
    if isinstance(data, str):
        return ' '.join(data.split())
    if isinstance(data, dict):
        return '\n'.join(public_text(value) for value in data.values())
    if isinstance(data, list):
        return '\n'.join(public_text(value) for value in data)
    return ''


def finished(request):
    if not relevant(request):
        return
    try:
        response = request.response()
    except Exception as exc:
        report.setdefault('network_observer_errors', []).append(type(exc).__name__)
        return
    if response is None:
        return
    entry = {"response_id": len(report['network']) + 1, "url": safe_url(response.url), "method": request.method, "status": response.status,
             "resource_type": request.resource_type, "content_type": response.headers.get("content-type"),
             "dom_batch_when_finished": report['render_calls']}
    report["network"].append(entry)
    try:
        raw = response.body()
        body = raw.decode('utf-8', errors='replace')
        entry['response_bytes_decoded'] = len(raw)
        entry['response_ms'] = request.timing.get('responseEnd')
        entry['received_at_ms'] = round((time.monotonic() - RUN_STARTED) * 1000, 3)
        searchable = body
        if 'json' in (entry['content_type'] or ''):
            data = json.loads(body)
            entry["response_top_keys"] = list(data) if isinstance(data, dict) else "array"
            searchable = public_text(data)
        network_bodies.append((entry, body, searchable))  # memory only; never persist response bodies
    except Exception as exc:
        entry["diagnostic_read_error"] = type(exc).__name__


def logged_goto(self, *args, **kwargs):
    global active_page, initial_html
    report["navigations"] += 1
    assert report["navigations"] == 1, 'Only one initial navigation'
    active_page = self
    self.on("request", browser_requested)
    self.on("response", responded)
    self.on("requestfinished", finished)
    self.on("requestfailed", lambda r: report["network_failures"].append({
        "url": safe_url(r.url), "resource_type": r.resource_type, "failure": r.failure}) if relevant(r) else None)
    response = real_goto(self, *args, **kwargs)
    if not initial_html and response is not None:
        initial_html = response.text()
        report["initial_html_bytes"] = len(initial_html.encode())
        report["initial_html_cards"] = len(real_parse(initial_html)[0])
    return response


def measured_render(*args, **kwargs):
    assert report["render_calls"] < 81, "DOM batch limit reached"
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
        page["error_diagnostics"] = getattr(exc, "diagnostics", {})
        cause = exc.__cause__ or exc.__context__
        if cause is not None:
            page["error_details"] = type(cause).__name__ + ': ' + str(cause)[:1000]
        raise
    finally:
        page["fetch_ms"] = round((time.perf_counter() - began) * 1000, 3)
        session = kwargs.get('session')
        if session is not None:
            diagnostic = dict(session.wait_diagnostics)
            diagnostic['pending_telemetry_requests'] = [dict(method=r.method,
                host=urlsplit(r.url).hostname, path=urlsplit(r.url).path)
                for r in session.pending_background]
            diagnostic['pending_result_requests'] = [dict(method=r.method,
                host=urlsplit(r.url).hostname, path=urlsplit(r.url).path)
                for r in session.pending_results]
            page['renderer_diagnostics'] = diagnostic
            if page.get('error_code') or diagnostic.get('stop_reason') == 'no_new_ids' or session.restricted:
                report['renderer_stops'].append(dict(page=page['number'], diagnostic=diagnostic,
                    error_code=page.get('error_code'), restriction=dict(session.restricted)))
    page.update(url=result.final_url, document_http_status=result.document_status, http_status=result.status_code,
        blocked=result.blocked, block_code=result.block_code, dom_cards=result.dom_card_count,
        continuation=result.continuation, scroll_geometry=result.continuation_evidence,
        html_sha256=hashlib.sha256(result.body.encode()).hexdigest(),
        dom_samples=result.dom_samples, renderer_ms=result.elapsed_ms)
    if result.body:
        page["visible_data_indexes"] = active_page.locator(RESULT_SELECTORS["card"]).evaluate_all(
            "nodes => nodes.map(n => n.closest('[data-index]')?.getAttribute('data-index') ?? null)")
    return result


def measured_parse(*args, **kwargs):
    cards, skipped = timed('parse_cards', real_parse)(*args, **kwargs)
    cache = kwargs.get('cache')
    if cache is not None:
        report['pages'][-1]['incremental'] = dict(cache.stats)
    current = report["pages"][-1]
    ids = {card.post_id for card in cards}
    with store.session() as db:
        previous = set(db.scalars(select(DivarPost.source_post_id)).all())
    current.update(parsed_cards=len(cards), unique_ids=len(ids), source_post_ids=sorted(ids),
        new_ids_discovered=len(ids - previous), duplicate_ids=len(ids & previous),
        duplicate_cards_within_dom=len(cards) - len(ids), parse_skipped=skipped)
    samples = {urljoin(current['url'], s['href']): s['title'] for s in current.get('dom_samples', [])}
    current['titles_and_urls_match_browser'] = all(samples.get(c.url) == c.title_raw for c in cards)
    all_cards.update({card.post_id: card for card in cards})
    return cards, skipped


def measured_save(*args, **kwargs):
    global committed_inserts
    report['full_repository_calls'] = report.get('full_repository_calls', 0) + 1
    result = timed('database_repository', real_save)(*args, **kwargs)
    page = report['pages'][-1]
    if not result.get('limit_reached'):
        if result['created']:
            committed_inserts += 1
            if committed_inserts % 50 == 0:
                milestone = dict(records=committed_inserts, elapsed_seconds=time.monotonic()-RUN_STARTED)
                previous = report['milestones_50'][-1]['elapsed_seconds'] if report['milestones_50'] else 0
                milestone['batch_50_seconds'] = milestone['elapsed_seconds']-previous
                report['milestones_50'].append(milestone)
                print('MILESTONE', json.dumps(milestone), flush=True)
        post_id = kwargs['source_post_id']
        if kwargs.get('card_only') and post_id in post_times:
            old = post_times[post_id]
            duplicate_checks.append({'source_post_id': post_id,
                'first_seen_preserved': old['first_seen_at'] == result['first_seen_at'],
                'last_seen_advanced': old['last_seen_at'] < result['last_seen_at'],
                'new_record': result['created']})
        post_times[post_id] = result
        page['records_inserted' if result['created'] else 'records_updated'] += 1
        samples = {urljoin(page['url'], s['href']): s['title'] for s in page['dom_samples']}
        matched = (not kwargs.get('card_only')) or samples.get(kwargs['canonical_url']) == kwargs.get('title_raw')
        page['titles_and_urls_match_browser'] = page.get('titles_and_urls_match_browser', True) and matched
    return result


def measured_checkpoint(*args, **kwargs):
    result = timed('checkpoint', real_checkpoint)(*args, **kwargs)
    print('CHECKPOINT', kwargs.get('new_posts'), flush=True)
    page = report['pages'][-1]
    page['checkpoint'] = kwargs['state']
    with store.session() as db:
        page['sqlite_total'] = len(db.scalars(select(DivarPost)).all())
        page['observations_total'] = len(db.scalars(select(DivarPostObservation)).all())
    page['page_total_ms'] = round((time.perf_counter() - page_started[page['number']]) * 1000, 3)
    return result


real_observe = repository.record_card_observations
def measured_observe(*args, **kwargs):
    report['batch_observation_calls'] = report.get('batch_observation_calls', 0) + 1
    results = timed('database_repository', real_observe)(*args, **kwargs)
    page = report['pages'][-1]
    page['records_updated'] += len(results)
    report['light_observations'] = report.get('light_observations', 0) + len(results)
    for post_id, result in results.items():
        old = post_times.get(post_id)
        if old:
            duplicate_checks.append({'source_post_id': post_id,
                'first_seen_preserved': old['first_seen_at'] == result['first_seen_at'],
                'last_seen_advanced': old['last_seen_at'] < result['last_seen_at'], 'new_record': result['created']})
        post_times[post_id] = result
    return results

started = time.perf_counter()
try:
    print('STARTING_ONE_LIVE_PAGINATION_JOB ' + job['id'], flush=True)
    with patch.object(BrowserType, 'launch', new=logged_launch), patch.object(Page, 'goto', new=logged_goto), \
         patch.object(__import__('playwright.sync_api', fromlist=['Browser']).Browser, 'close', new=logged_close), \
         patch.object(Locator, 'evaluate', new=logged_evaluate), \
         patch.object(browser_renderer, 'render_public_page', side_effect=measured_render), \
         patch.object(result_parser, 'parse_cards', side_effect=measured_parse), \
         patch.object(repository, 'save_discovered_post', side_effect=measured_save), \
         patch.object(queue, 'checkpoint', side_effect=measured_checkpoint), \
         patch.object(repository, 'record_card_observations', side_effect=measured_observe), \
         patch.object(normalizer, 'card_fields', side_effect=timed('normalize', real_card_fields)), \
         patch.object(detail_parser, 'detail_to_fields', side_effect=timed('normalize', real_detail_fields)), \
         patch.object(detail_parser, 'parse_detail', side_effect=measured_detail_parse), \
         patch.object(detail_fetcher, 'fetch_detail', side_effect=AssertionError('Details OFF')), \
         patch.object(fetcher, 'fetch_public_page', side_effect=AssertionError('No HTTP fallback')):
        assert store.limits.max_posts_per_job == 250
        assert not report['scope']['detail_fetch']
        worker.once()
finally:
    worker.stop.set()
    queue.heartbeat(store, worker.id, 'stopped', 0)
    monitor_done.set()
    monitor_thread.join(timeout=3)
    final_sample, _ = resource_sample(first_ticks)
    resources.append(final_sample)
    process_resources.append(process_sampler.sample())
    report['collector_process_resources'] = process_resources
    process_sampler.close()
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
                        'price_amount_normalized': str(p.price_amount_normalized) if p.price_amount_normalized is not None else None,
                        'price_unit': p.price_unit, 'card_data': json.loads(p.raw_fields_json or '{}').get('card'),
                        'detail_status': p.detail_status,
                        'url': p.canonical_url, 'first_seen': p.first_seen_at.isoformat(),
                        'last_seen': p.last_seen_at.isoformat()} for p in posts])
    for entry, body, searchable in network_bodies:
        entry['listing_ids_present'] = sorted(post_id for post_id in all_cards if post_id in body)
        entry['listing_id_and_title_matches'] = sorted(post_id for post_id in entry['listing_ids_present']
            if all_cards[post_id].title_raw and ' '.join(all_cards[post_id].title_raw.split()) in searchable)
    report['initial_html_contains_extracted_ids'] = sorted(k for k in all_cards if k in initial_html)
    initial_ids = set(report['initial_html_contains_extracted_ids'])
    report['listing_sources'] = {post_id: {
        'in_initial_html': post_id in initial_ids,
        'response_ids': [entry['response_id'] for entry in report['network'] if post_id in entry.get('listing_ids_present', [])],
        'id_and_title_response_ids': [entry['response_id'] for entry in report['network'] if post_id in entry.get('listing_id_and_title_matches', [])]
        } for post_id in all_cards}
    new_responses = [entry for entry in report['network'] if entry['resource_type'] in {'xhr', 'fetch'}
                     and entry['dom_batch_when_finished'] > 1 and set(entry.get('listing_id_and_title_matches', [])) - initial_ids]
    report['listing_data_requests'] = [entry for entry in report['network'] if entry.get('listing_ids_present')]
    report['listing_data_request_count'] = len(report['listing_data_requests'])
    report['server_pagination_success'] = bool(new_responses)
    report['new_server_response_ids'] = [entry['response_id'] for entry in new_responses]
    network_bodies.clear()
    initial_html = ''
    report['continuation_actions'] = max(0, report['render_calls'] - 1)
    report['total_ms'] = round((time.perf_counter() - started) * 1000, 3)
    report['duplicate_checks'] = duplicate_checks
    verified = {'reobservations': len(duplicate_checks),
        'first_seen_preserved': all(c['first_seen_preserved'] for c in duplicate_checks),
        'last_seen_advanced': all(c['last_seen_advanced'] for c in duplicate_checks),
        'new_records': sum(c['new_record'] for c in duplicate_checks)}
    report['deduplication'] = verified
    report['success'] = (report['records_persisted'] == report['unique_ids_persisted'] == 250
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
    report['total_ms'] = round((time.monotonic() - RUN_STARTED) * 1000, 3)
    report['within_600_seconds'] = report['total_ms'] <= 600000
    report['timings_ms']['initial_result_render'] = report['pages'][0]['fetch_ms'] if report['pages'] else 0
    report['timings_ms']['scroll_and_result_render'] = sum(p['fetch_ms'] for p in report['pages'][1:])
    report['details_successful_http'] = sum(r.get('status') == 200 for r in report['detail_requests'])
    report['details_unique_requests'] = len({r['url'] for r in report['detail_requests']})
    report['extraction_success'] = report['success'] and report['within_600_seconds']
    report['overall_success'] = report['extraction_success'] and report['server_pagination_success']
    (OUT / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('FINAL', json.dumps({k: report.get(k) for k in ('job_id','job_status','stop_reason','records_persisted','scrolls','total_ms','errors','browser_closed','outstanding_tasks','slot_free')}), flush=True)
