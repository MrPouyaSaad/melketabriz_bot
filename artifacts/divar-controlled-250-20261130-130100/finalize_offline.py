"""Independent read-only verification/report; no collector/network imports."""
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import os
import re
import sqlite3
from urllib.parse import urljoin, urlsplit

out = Path(__file__).resolve().parent
r = json.loads((out/'report.json').read_text(encoding='utf-8'))
with sqlite3.connect('file:'+(out/'collector-test.sqlite3').as_posix()+'?mode=ro', uri=True) as db:
    db.row_factory = sqlite3.Row
    posts = db.execute('select * from divar_posts').fetchall()
    ids = {p['source_post_id'] for p in posts}
    checkpoint = r['checkpoint'] or {}
    seen = set((checkpoint.get('pagination') or {}).get('seen_post_ids', []))
    cache = checkpoint.get('card_cache') or {}
    dom = defaultdict(set)
    for page in r['pages']:
        for sample in page.get('dom_samples', []):
            dom[urljoin(page['url'], sample['href'])].add(sample['title'])
    rows = {p['source_post_id']: p for p in posts}
    valid_cache = True
    for key, entry in cache.items():
        card = entry.get('card') or {}
        valid_cache &= bool(key in rows and card.get('post_id') == key and card.get('title_raw') == rows[key]['title_raw']
            and card.get('url') == rows[key]['canonical_url'] and card.get('price_text_raw') == rows[key]['price_text_raw'])
    observations = db.execute('select count(*) from divar_post_observations').fetchone()[0]
    obs_ids = {row[0] for row in db.execute('select distinct source_post_id from divar_post_observations')}
    verification = dict(quick_check=db.execute('pragma quick_check').fetchone()[0],
        records=len(posts), unique_ids=len(ids), no_duplicate_main_rows=len(posts)==len(ids),
        valid_ids=all(re.fullmatch('[A-Za-z0-9_-]{6,64}', p['source_post_id']) for p in posts),
        valid_urls=all(urlsplit(p['canonical_url']).hostname=='divar.ir' and
            urlsplit(p['canonical_url']).path.rstrip('/').rsplit('/',1)[-1]==p['source_post_id'] for p in posts),
        titles_urls_match_dom=all(p['title_raw'] and p['title_raw'] in dom[p['canonical_url']] for p in posts),
        checkpoint_ids_equal_database=seen==ids, checkpoint_count_equals_database=checkpoint.get('new_posts')==len(posts),
        cache_ids_subset_of_database=set(cache)<=ids, cache_data_matches_database=bool(valid_cache),
        cache_entries=len(cache), observations=observations, observation_ids_equal_database=obs_ids==ids,
        details_pending=sum(p['detail_status']=='pending' for p in posts))
db.close()

samples = r['collector_process_resources']
span = samples[-1]['monotonic']-samples[0]['monotonic']
cpus = os.cpu_count() or 1
resources = {}
for name in ('main','browser','driver','combined'):
    def value(sample):
        return sample if name=='combined' else sample['groups'][name]
    cpu_seconds = value(samples[-1])['cpu_seconds_cumulative']-value(samples[0])['cpu_seconds_cumulative']
    ram_mean = sum(value(a)['working_set_sum_mib']*(b['monotonic']-a['monotonic']) for a,b in zip(samples,samples[1:]))/span
    private_mean = sum(value(a)['private_bytes_sum_mib']*(b['monotonic']-a['monotonic']) for a,b in zip(samples,samples[1:]))/span
    resources[name] = dict(cpu_seconds=cpu_seconds, cpu_average_machine_percent=cpu_seconds/span*100/cpus,
        cpu_peak_machine_percent=max(value(s).get('cpu_percent_machine_capacity') or 0 for s in samples),
        working_set_average_mib=ram_mean, working_set_peak_mib=max(value(s)['working_set_sum_mib'] for s in samples),
        private_bytes_average_mib=private_mean, private_bytes_peak_mib=max(value(s)['private_bytes_sum_mib'] for s in samples))
observed = sum(p.get('incremental',{}).get('observed',0) for p in r['pages'])
full = sum(p.get('incremental',{}).get('full_parsed',0) for p in r['pages'])
all_ids = set().union(*(set(p.get('source_post_ids',[])) for p in r['pages']))
inserts = sum(p.get('records_inserted',0) for p in r['pages'])
updates = sum(p.get('records_updated',0) for p in r['pages'])
http = r['http_requests']
status_counts = Counter(str(x['status']) for x in http if x.get('status') is not None)
stats = dict(request_events=len(http), http_responses=sum(status_counts.values()), http_status_counts=dict(status_counts),
    requests_without_response_headers=sum(x.get('status') is None for x in http),
    first_party_request_events=r['browser_requests_first_party'],
    initial_navigations=r['navigations'], browser_launches=r['browser_launches'],
    scrolls=r['scrolls'], renderer_attempts=r['render_calls'],
    dom_snapshots_successful=sum(p.get('parsed_cards') is not None for p in r['pages']),
    result_continuation_responses=len(r['new_server_response_ids']),
    initial_html_cards=r.get('initial_html_cards'),
    initial_embedded_ids_persisted=len(set(r['initial_html_contains_extracted_ids'])&ids),
    observed_cards=observed, unique_ids_discovered=len(all_ids), full_card_parses=full,
    parser_calls=r.get('call_counts',{}).get('parse_cards',0), normalizations=r.get('call_counts',{}).get('normalize',0),
    duplicate_card_sightings=observed-len(all_ids), repeated_full_parses=full-len(all_ids),
    inserts=inserts, updates=updates, observations=observations,
    full_repository_calls=r.get('full_repository_calls',0), batch_observation_calls=r.get('batch_observation_calls',0),
    lightweight_observations=r.get('light_observations',0), unique_records=len(posts),
    records_per_second=len(posts)/(r['total_ms']/1000), seconds=r['total_ms']/1000,
    unique_discovered_but_not_persisted=len(all_ids-ids),
    worker_errors=len(r['errors']), network_failures=len(r['network_failures']))
success = bool(len(posts)==250 and verification['quick_check']=='ok' and verification['no_duplicate_main_rows']
    and verification['valid_ids'] and verification['valid_urls'] and verification['titles_urls_match_dom']
    and verification['checkpoint_ids_equal_database'] and verification['checkpoint_count_equals_database']
    and verification['cache_ids_subset_of_database'] and verification['cache_data_matches_database']
    and verification['observation_ids_equal_database'] and verification['details_pending']==250
    and not r['errors'] and not r.get('resource_stop') and not r['detail_requests']
    and r['scrolls']<=80 and r['total_ms']<=600000 and r['job_count']==1 and r['browser_launches']==1
    and r['outstanding_tasks']==0 and r['slot_free'] and r['worker_final_state']=='stopped')
r.update(independent_verification=verification, summary=stats, process_resource_summary=resources,
    full_250_success=success, offline_tests_reexecuted=False, additional_live_jobs_launched=False,
    resume=dict(pending_page=checkpoint.get('pending_page'), checkpoint_page_count=checkpoint.get('pages_seen'),
        checkpoint_new_posts=checkpoint.get('new_posts'), ids_match_database=seen==ids,
        browser_history_length=len((checkpoint.get('browser') or {}).get('history',[])),
        live_resume_attempted=False, note='Resume state verified only; no second job/navigation was launched.'),
    sqlite_sha256=hashlib.sha256((out/'collector-test.sqlite3').read_bytes()).hexdigest(),
    resource_measurement_notes=['One-second Windows sampling of the actual Python process and observed descendants.',
        'main=Python Collector; browser=Chromium processes by executable name; driver=Playwright/other descendants.',
        'CPU percentages divide by logical CPU count; averages span sampler start through cleanup. Imports before sampler start are excluded.',
        'RAM average is time weighted; working-set sums can count shared pages more than once. Private bytes are private committed memory.',
        'Polling may miss very short-lived children between samples.'],
    http_measurement_note='Counts are actual browser request and response events; request events without response headers can include cancelled/pending traffic. No remote arrival is assumed for those.',
    pages_note='DOM snapshots/scrolls are not server pages. Continuation count requires actually observed responses carrying DOM-matched fresh listing IDs/titles absent from initial HTML.')
r['stop_diagnosis'] = dict(code=r['errors'][-1]['code'] if r['errors'] else None,
    final_render_ms=r['pages'][-1].get('fetch_ms'),
    final_renderer_attempt=r['pages'][-1]['number'],
    explanation='Renderer exhausted the bounded final-DOM wait after scrolling. This was not a second navigation or an observed HTTP transport timeout.',
    source_cause='Undetermined: no final DOM/geometry returned by the timed-out call. Do not infer source exhaustion or access blocking.',
    retry_attempted=False)
(out/'report.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
text = f'''# Controlled Live Divar — سقف ۲۵۰ آگهی

نتیجه: **{'موفقیت کامل هدف ۲۵۰تایی' if success else 'ناقص؛ موفقیت کامل اعلام نمی‌شود'}**؛ تعداد واقعی رکورد SQLite: **{len(posts)}**.
Job: `{r['job_id']}`؛ وضعیت `{r['job_status']} / {r['stop_reason']}`.

| معیار | مقدار واقعی |
|---|---:|
| Browser / Worker / Job / Navigation اولیه | ۱ / ۱ / {r['job_count']} / {r['navigations']} |
| Request event / HTTP Response | {stats['request_events']} / {stats['http_responses']} |
| وضعیت پاسخ‌ها | {dict(status_counts)} |
| درخواست بدون Header پاسخ تا پایان | {stats['requests_without_response_headers']} |
| پاسخ واقعی ادامه نتایج | {stats['result_continuation_responses']} |
| پنجره DOM موفق / تلاش Renderer | {stats['dom_snapshots_successful']} / {stats['renderer_attempts']} |
| اسکرول، شامل گام‌های داخلی Renderer | {r['scrolls']} |
| کارت HTML اولیه / شناسه تعبیه‌شده و ذخیره‌شده | {stats['initial_html_cards']} / {stats['initial_embedded_ids_persisted']} |
| کارت مشاهده‌شده / شناسه یکتای کشف‌شده | {observed} / {len(all_ids)} |
| مشاهده تکراری | {stats['duplicate_card_sightings']} |
| Parse کامل / Parse مجدد کامل | {full} / {stats['repeated_full_parses']} |
| فراخوانی Parser / Normalize | {stats['parser_calls']} / {stats['normalizations']} |
| Insert / Update شامل last_seen | {inserts} / {updates} |
| Repository کامل / Batch Observation | {stats['full_repository_calls']} / {stats['batch_observation_calls']} |
| رکورد یکتا / Observation | {len(posts)} / {observations} |
| شناسه کشف‌شدهٔ خارج از سقف ذخیره | {stats['unique_discovered_but_not_persisted']} |
| کل زمان / سرعت | {stats['seconds']:.3f} ثانیه / {stats['records_per_second']:.3f} آگهی در ثانیه |
| خطای Worker / رخداد شکست شبکه | {len(r['errors'])} / {len(r['network_failures'])} |

## منابع واقعی پردازش

CPU برحسب سهم ظرفیت {cpus} پردازنده منطقی، RAM برحسب MiB. RAM میانگین، وزن‌دهی زمانی دارد.

| گروه | CPU میانگین | CPU اوج یک‌ثانیه‌ای | RAM میانگین Working Set | RAM اوج Working Set | Private Bytes اوج |
|---|---:|---:|---:|---:|---:|
'''+ '\n'.join(f"| {name} | {v['cpu_average_machine_percent']:.2f}٪ | {v['cpu_peak_machine_percent']:.2f}٪ | {v['working_set_average_mib']:.2f} | {v['working_set_peak_mib']:.2f} | {v['private_bytes_peak_mib']:.2f} |" for name,v in resources.items()) + f'''

main پردازش Python Collector، browser پردازش‌های Chromium و driver شامل Playwright و سایر فرزندان همان پردازش است. Working Set مجموع ممکن است حافظهٔ مشترک را چند بار بشمارد؛ Private Bytes حافظهٔ خصوصی commitشده است. نمونه‌برداری یک‌ثانیه‌ای می‌تواند فرایند کوتاه‌تر را نبیند. این اندازه‌گیری، منابع کل سیستم نیست.

## اعتبارسنجی و توقف

- SQLite quick_check: `{verification['quick_check']}`؛ شناسه معتبر: `{verification['valid_ids']}`؛ URL معتبر: `{verification['valid_urls']}`؛ تطبیق عنوان و URL همه رکوردها با DOM: `{verification['titles_urls_match_dom']}`.
- رکورد اصلی تکراری: `{not verification['no_duplicate_main_rows']}`؛ Observationهای ثبت‌شده: {observations}؛ صحت first_seen/last_seen: `{r['deduplication']}`.
- Checkpoint دارای {checkpoint.get('new_posts')} رکورد و {checkpoint.get('pages_seen')} پنجره است؛ شناسه‌ها با SQLite برابرند: `{verification['checkpoint_ids_equal_database']}`. Cache قطعی با دادهٔ Repository منطبق است: `{verification['cache_data_matches_database']}`؛ pending_page=`{checkpoint.get('pending_page')}`.
- Resume زنده اجرا نشد؛ فقط وضعیت بازیابی و Checkpoint بررسی شد تا شرط یک Job حفظ شود. وضعیت incomplete در توقف روی سقف، به معنی پایان تمام نتایج منبع نیست.
- خطاهای Worker: `{r['errors']}`؛ شکست‌های شبکه: `{r['network_failures']}`؛ خطای ابزار ثبت پاسخ: `{r.get('network_observer_errors', [])}`؛ توقف منابع: `{r.get('resource_stop')}`.
- فراخوانی نهایی Renderer شماره {r['pages'][-1]['number']} پس از {r['pages'][-1].get('fetch_ms',0)/1000:.3f} ثانیه انتظار DOM، با `{r['errors'][-1]['code'] if r['errors'] else 'بدون خطا'}` پایان یافت. این انتظار DOM بود، نه Navigation دوم یا Timeout انتقال HTTP مشاهده‌شده. علت سمت منبع از داده‌های موجود مشخص نیست؛ پایان قطعی نتایج یا محدودیت دسترسی ادعا نمی‌شود. پاسخ‌های ثبت‌شده همگی HTTP 200 بودند؛ Retry انجام نشد.
- Worker نهایی `{r['worker_final_state']}`؛ outstanding=`{r['outstanding_tasks']}`؛ slot آزاد=`{r['slot_free']}`؛ فلگ‌های پردازش محلی `{r['final_process_flags']}`. جزئیات دریافت‌شده: {len(r['detail_requests'])}.

هیچ تست آفلاین قبلی تکرار نشد؛ کد اصلی تغییر نکرد. SQLite جدید مستقل بود؛ SSH، Deploy، Migration و تغییر Production انجام نشد. Header، Cookie، Token، Payload یا بدنهٔ خام پاسخ‌ها ذخیره نشد؛ مقادیر Query پالایش شدند. هیچ Endpoint یا Cursor ساخته یا بازپخش نشد.

[JSON کامل با شواهد Network، کارت‌ها و منابع](./report.json) — [SQLite مستقل](./collector-test.sqlite3) — [لاگ اجرا](./live-run.log)
'''
(out/'report.md').write_text(text,encoding='utf-8')
print(json.dumps(dict(full_250_success=success,summary=stats,verification=verification,resources=resources),indent=2))
