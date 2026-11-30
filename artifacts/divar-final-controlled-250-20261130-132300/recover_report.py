"""Offline cleanup and evidence recovery after the live process was interrupted.

Does not start a Worker, Browser, navigation, retry or additional job.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
import sys
from urllib.parse import urlsplit

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
DB = OUT/'collector-test.sqlite3'
sys.path.insert(0,str(ROOT))
os.environ.update(DATABASE_URL='sqlite:///'+DB.as_posix(),
    DIVAR_COLLECTOR_DATABASE_URL='sqlite:///'+DB.as_posix(),
    ADVISOR24_AUTO_SCHEMA='0', APP_SECRET_KEY='local-pagination-test-only',
    DIVAR_COLLECTOR_ENABLED='0', DIVAR_COLLECTOR_LIVE_FETCH='0', DIVAR_COLLECTOR_BROWSER='0')
assert not (OUT/'report.json').exists(), 'Preserve any existing final report'
with sqlite3.connect(DB) as db:
    db.row_factory = sqlite3.Row
    job = dict(db.execute('select * from divar_crawl_jobs').fetchone())
    workers = [dict(row) for row in db.execute('select * from divar_workers')]
    tasks = [dict(row) for row in db.execute('select * from divar_queue_tasks')]
    assert db.execute('select count(*) from divar_crawl_jobs').fetchone()[0] == 1
before = dict(job_status=job['status'],stop_reason=job['stop_reason'],
    workers=[{k:w[k] for k in ('id','state','active_tasks')} for w in workers],
    tasks=[{k:t[k] for k in ('id','status','attempts','max_attempts')} for t in tasks])
from divar_collector import queue
from divar_collector.store import Store
store = Store('sqlite:///'+DB.as_posix())
queue.cancel(store,job['id'],stop_reason='EXECUTION_INTERRUPTED')
for worker in workers:
    queue.heartbeat(store,worker['id'],'stopped',0)
outstanding = queue.health(store)['outstanding']
store.close()

with sqlite3.connect('file:'+DB.as_posix()+'?mode=ro',uri=True) as db:
    db.row_factory = sqlite3.Row
    job = dict(db.execute('select * from divar_crawl_jobs').fetchone())
    posts = [dict(row) for row in db.execute('select * from divar_posts order by first_seen_at')]
    ids = {p['source_post_id'] for p in posts}
    checkpoint = json.loads(job['checkpoint_json'])
    seen = set(checkpoint['pagination']['seen_post_ids'])
    cache = checkpoint.get('card_cache',{})
    observations = db.execute('select count(*) from divar_post_observations').fetchone()[0]
    pages = [dict(row) for row in db.execute('select * from divar_crawl_pages order by page_sequence')]
    errors = [dict(row) for row in db.execute('select * from divar_crawl_errors')]
    slots = [dict(row) for row in db.execute('select * from divar_worker_slots')]
    integrity = db.execute('pragma quick_check').fetchone()[0]
    no_duplicates = db.execute('select count(*) from (select source_post_id from divar_posts group by source_post_id having count(*)>1)').fetchone()[0] == 0
valid_ids = all(re.fullmatch('[A-Za-z0-9_-]{6,64}',p['source_post_id']) for p in posts)
valid_urls = all(urlsplit(p['canonical_url']).hostname=='divar.ir' and
    urlsplit(p['canonical_url']).path.rstrip('/').rsplit('/',1)[-1]==p['source_post_id'] for p in posts)
cache_matches = set(cache)==ids and all(cache[p['source_post_id']]['card']['title_raw']==p['title_raw'] and
    cache[p['source_post_id']]['card']['url']==p['canonical_url'] for p in posts)
code_before = json.loads((OUT/'collector-code-before.json').read_text(encoding='utf-8'))
unchanged = all(hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==value for name,value in code_before.items())
r = dict(job_id=job['id'],job_status=job['status'],stop_reason=job['stop_reason'],
    target=250,records_persisted=len(posts),unique_ids_persisted=len(ids),full_250_success=False,
    ready_for_controlled_1000_test=False,scope=dict(max_scrolls=80,max_seconds=600,detail_fetch=False,
        jobs=1,workers=1,browsers=1,automatic_retry=False,production_touched=False),
    execution_interrupted=True,interruption_evidence=dict(tool_call_status='aborted',
        original_exec_session_no_longer_exists=True,python_collector_process_present_after_interruption=False,
        no_playwright_browser_or_driver_process_observed_after_interruption=True,
        live_finally_report_not_written=True,pre_cleanup=before),
    stop_explanation='Execution tool was interrupted. The live process exited without its finally report. No browser/source timeout, exhaustion or access block can be inferred.',
    recorded_cards_seen=job['cards_seen'],recorded_pages=len(pages),
    full_parse_total=None,duplicate_sightings_total=None,scrolls=None,request_events=None,
    http_response_events=None,total_seconds=None,cpu_average=None,cpu_peak=None,ram_average=None,ram_peak=None,
    unavailable_measurements_reason='Measurements were held in process memory and lost when execution was interrupted. These are unknown, not zero.',
    milestones_50=[dict(records=n,reached=False) for n in (50,100,150,200,250)],
    persisted_pages=pages,recorded_worker_errors=errors,
    renderer_stop=dict(last_scroll_position=None,scroll_height=None,last_dom_post_ids=None,
        new_id_count=None,pending_result_requests=None,pending_telemetry_requests=None,
        reason='EXECUTION_INTERRUPTED',source_end_confirmed=False,source_has_no_more_listings='unknown',
        renderer_missed_new_dom='unknown',note='No stop-time snapshot survived; checkpoint IDs are not the final DOM IDs.'),
    checkpoint=checkpoint,verification=dict(sqlite_quick_check=integrity,no_duplicate_main_rows=no_duplicates,
        valid_ids=valid_ids,valid_urls=valid_urls,nonempty_titles=all(p['title_raw'] for p in posts),
        checkpoint_ids_equal_sqlite=seen==ids,checkpoint_count_equals_sqlite=checkpoint['new_posts']==len(posts),
        cache_matches_sqlite=cache_matches,observations=observations,titles_urls_match_live_dom=None),
    cleanup=dict(outstanding_tasks=outstanding,slot_free=all(s['task_id'] is None for s in slots),
        worker_state='stopped',browser_process_present=False,graceful_browser_close_unverified=True,
        local_flags=dict(enabled=0,live_fetch=0,browser=0)),
    collector_code_unchanged=unchanged,offline_tests_reexecuted=False,additional_live_jobs_launched=False,
    pagination_proven_this_run=False,live_resume_attempted=False,
    records=[dict(source_post_id=p['source_post_id'],title=p['title_raw'],url=p['canonical_url'],
        price=p['price_text_raw'],first_seen=p['first_seen_at'],last_seen=p['last_seen_at']) for p in posts],
    sqlite_sha256=hashlib.sha256(DB.read_bytes()).hexdigest())
(OUT/'report.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
text = f'''# Final Controlled Divar Live Test — interrupted

**Incomplete: {len(posts)} real unique SQLite records; the 250-listing target was not reached.**

Job: `{job['id']}`. Final status after offline cleanup: `{job['status']} / {job['stop_reason']}`.

## What happened

The execution tool call was aborted. The Python Collector process and its execution session were subsequently absent. The live harness did not reach its final reporting/cleanup block. Its log contains the single job start and `CHECKPOINT 9`. This is an execution interruption; evidence does not identify a source error or Renderer timeout.

No additional job, retry, resume or navigation was launched. The only cleanup changes affected this new test SQLite, through the existing queue cancellation and worker-heartbeat functions.

## Verified evidence

| Metric | Value |
|---|---:|
| Actual SQLite records / unique IDs | {len(posts)} / {len(ids)} |
| Cards recorded in committed job state | {job['cards_seen']} |
| Persisted result-page snapshots | {len(pages)} |
| Recorded result-page HTTP status | {pages[0]['response_status'] if pages else 'unknown'} |
| Observations | {observations} |
| Duplicate main rows | {0 if no_duplicates else 'detected'} |
| Details fetched | {job['details_fetched']} |
| SQLite quick_check | {integrity} |
| Checkpoint IDs/count equal SQLite | {seen==ids} / {checkpoint['new_posts']==len(posts)} |
| Cached title and URL equal SQLite | {cache_matches} |
| IDs / URLs valid | {valid_ids} / {valid_urls} |
| Collector code unchanged | {unchanged} |

Full parse count, total sightings/duplicates, request/response totals, scroll count, elapsed runtime and CPU/RAM samples did not survive process interruption and are **unknown**, not zero. No milestone of 50, 100, 150, 200 or 250 stored listings was reached. The single persisted HTTP 200 is not evidence that the whole test succeeded. Cache/SQLite agreement is not an independent final-DOM title/URL comparison.

## Renderer and pagination

Final scroll position, height, DOM IDs, new-ID count and separate pending result/telemetry requests were not flushed before interruption. Their values cannot be reconstructed honestly. The checkpoint contains committed IDs, not a final browser snapshot.

- Actual end of results: **unconfirmed**.
- Divar providing no more listings: **unknown**.
- Renderer failing to detect new DOM: **unknown**.
- Server pagination proven in this run: **no**.
- 250-listing success: **no**.
- Ready for the 1000-listing test based on this run: **no; a completed controlled 250 run is still needed**.

## Cleanup

Worker stopped; outstanding tasks `{outstanding}`; slot free `{all(s['task_id'] is None for s in slots)}`. No Playwright browser/driver process was observed after interruption, although graceful browser close could not be verified. Local cleanup process flags are off. Checkpoint and the nine real records remain intact. No offline tests were repeated; Production, SSH, deploy and migrations were untouched.

[JSON report](./report.json) · [Independent SQLite](./collector-test.sqlite3) · [Live log](./live-run.log)
'''
(OUT/'report.md').write_text(text,encoding='utf-8')
print(json.dumps(dict(records=len(posts),verification=r['verification'],cleanup=r['cleanup'],job_status=job['status']),ensure_ascii=True))
