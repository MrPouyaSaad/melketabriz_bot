"""Read-only, independent verification of the bounded incremental live run."""
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
from urllib.parse import urljoin, urlsplit

out = Path(__file__).resolve().parent
r = json.loads((out / 'report.json').read_text(encoding='utf-8'))
baseline = json.loads((out.parent / 'divar-250-cards-20261130-120600/report.json').read_text(encoding='utf-8'))
benchmark = json.loads((out.parent / 'divar-incremental-20261130-122300/offline-benchmark.json').read_text(encoding='utf-8'))
first_attempt = json.loads((out.parent / 'divar-incremental-20261130-122300/report.json').read_text(encoding='utf-8'))
with sqlite3.connect('file:' + (out / 'collector-test.sqlite3').as_posix() + '?mode=ro', uri=True) as db:
    db.row_factory = sqlite3.Row
    posts = db.execute('select * from divar_posts').fetchall()
    ids = {p['source_post_id'] for p in posts}
    dom = {urljoin(page['url'], s['href']): s['title'] for page in r['pages'] for s in page.get('dom_samples', [])}
    state = r['checkpoint'] or {}
    seen = set((state.get('pagination') or {}).get('seen_post_ids', []))
    verified = dict(quick_check=db.execute('pragma quick_check').fetchone()[0], records=len(posts), unique_ids=len(ids),
        ids_valid=all(re.fullmatch('[A-Za-z0-9_-]{6,64}', p['source_post_id']) for p in posts),
        urls_valid=all(urlsplit(p['canonical_url']).hostname == 'divar.ir' and
            urlsplit(p['canonical_url']).path.rsplit('/', 1)[-1] == p['source_post_id'] for p in posts),
        titles_urls_match_dom=all(p['title_raw'] and dom.get(p['canonical_url']) == p['title_raw'] for p in posts),
        checkpoint_ids_match=seen == ids, cache_ids_match=set(state.get('card_cache', {})) == ids,
        checkpoint_counter_match=state.get('new_posts') == len(posts),
        detail_pending=sum(p['detail_status'] == 'pending' for p in posts))
    assert db.execute('select count(*) from divar_post_observations').fetchone()[0] == r['observations']

process = r['collector_process_resources']
interval = process[-1]['monotonic'] - process[0]['monotonic']
cpu = process[-1]['cpu_seconds_cumulative'] - process[0]['cpu_seconds_cumulative']
resource = dict(cpu_seconds=cpu, cpu_average_machine_percent=100*cpu/interval/(os.cpu_count() or 1),
    cpu_peak_machine_percent=max(p['cpu_percent_machine_capacity'] or 0 for p in process),
    peak_working_set_sum_mib=max(p['working_set_sum_mib'] for p in process),
    peak_private_bytes_sum_mib=max(p['private_bytes_sum_mib'] for p in process),
    memory_read_failures=any(p['memory_read_failed_pids'] for p in process), logical_cpus=os.cpu_count())
observed = sum(p.get('incremental', {}).get('observed', 0) for p in r['pages'])
full = sum(p.get('incremental', {}).get('full_parsed', 0) for p in r['pages'])
unique = len(r['listing_sources'])
incremental = dict(cards_observed=observed, unique_ids_discovered=unique, full_parses=full,
    cached_returns=observed-full, conservative_reparses=full-unique,
    normalizations=r['call_counts']['normalize'], full_repository_calls=r['full_repository_calls'],
    lightweight_observations=r['light_observation_calls'], records_persisted=len(posts),
    observations=r['observations'], not_persisted_due_to_budget=unique-len(posts),
    normalize_ms_per_persisted_record=r['timings_ms']['normalize']/len(posts),
    parse_ms_per_observed_card=r['timings_ms']['parse_cards']/observed,
    full_repository_and_observation_ms_per_seen_card=r['timings_ms']['database_repository']/observed,
    wall_seconds_per_persisted_record=r['total_ms']/1000/len(posts))
success = bool(len(posts)==100 and verified['unique_ids']==100 and verified['ids_valid'] and verified['urls_valid'] and
    verified['titles_urls_match_dom'] and verified['checkpoint_ids_match'] and verified['cache_ids_match'] and
    verified['checkpoint_counter_match'] and verified['detail_pending']==100 and not r['errors'] and not r['detail_requests'])
r.update(independent_verification=verified, incremental_summary=incremental, collector_resource_summary=resource,
    verified_success=success, new_tests={'passed':14, 'baseline_suites_reexecuted':False},
    prior_attempt=dict(folder='../divar-incremental-20261130-122300', records=first_attempt['records_persisted'],
        duration_ms=first_attempt['total_ms'], job_status=first_attempt['job_status'], errors=first_attempt['errors'],
        cause='HTML captured before JS cards and card list captured later; reproduced offline and fixed with atomic snapshot'),
    offline_benchmark=benchmark,
    sqlite_sha256=hashlib.sha256((out/'collector-test.sqlite3').read_bytes()).hexdigest(),
    notes=['Two new bounded live attempts: first stopped on local snapshot inconsistency with zero records; second reached 100 records. No restriction bypass or automatic retry.',
        'Full parse fallback occurs on raw DOM fingerprint changes, even if extracted fields are unchanged. 24 such conservative reparses remain; do not claim every card was fully parsed exactly once.',
        'Three discovered IDs exceed the 100-record budget and remain pending, not marked seen/committed. Resume validated offline only.',
        'Baseline and new live runs have different target sizes and live data; elapsed-time comparisons do not establish a controlled speedup.',
        'Working-set sums may count shared pages more than once; private bytes measure private committed memory. CPU is sampled for collector and observed descendants, normalized to logical CPUs.'])
(out/'report.json').write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding='utf-8')
oldres = baseline['collector_resource_summary']
text = f'''# نتیجه واقعی بهینه‌سازی افزایشی

اعتبارسنجی مستقل: **{'موفق' if success else 'ناموفق'}**؛ **۱۰۰ رکورد یکتا** در SQLite، بدون جزئیات.
Job: `{r['job_id']}`؛ وضعیت `{r['job_status']} / {r['stop_reason']}`، توقف روی سقف آزمایش و نه پایان نتایج منبع.

| معیار زنده | قبل، اجرای قبلی | بعد، اجرای مستقل محدود |
|---|---:|---:|
| کارت مشاهده‌شده | ۸۱۰ | {observed} |
| شناسه یکتای کشف‌شده | ۲۴۲ | {unique} |
| کارت Parse کامل | ۸۱۰ | {full} |
| Parse کاملِ تکراری | ۵۶۸ | {full-unique}، fallback تغییر اثرانگشت |
| نرمال‌سازی و Repository کامل | ۸۱۰ | {r['call_counts']['normalize']} / {r['full_repository_calls']} |
| ثبت سبک مشاهده مجدد | ۰ | {r['light_observation_calls']} |
| رکورد اصلی ذخیره‌شده | ۲۴۲ | {len(posts)} |
| Insert تکراری | ۰ | ۰ |
| اسکرول | ۵۳ | {r['scrolls']} |
| پاسخ واقعی ادامه نتایج | ۹ | {len(r['new_server_response_ids'])} |
| زمان کل | ۱۹۶٫۷۱۳ ثانیه، شامل Timeout | {r['total_ms']/1000:.3f} ثانیه |
| CPU میانگین، سهم ظرفیت ماشین | {oldres['cpu_average_percent_machine_capacity']:.2f}٪ | {resource['cpu_average_machine_percent']:.2f}٪ |
| Working Set اوج مجموع پردازش‌ها | {oldres['peak_working_set_sum_mib']:.2f} MiB | {resource['peak_working_set_sum_mib']:.2f} MiB |
| Private Bytes اوج | {oldres['peak_private_bytes_sum_mib']:.2f} MiB | {resource['peak_private_bytes_sum_mib']:.2f} MiB |

مقیاس و داده‌های زنده دو اجرا یکسان نیست؛ این جدول اثبات شتاب دقیق یا ظرفیت ۲۵۰/۱۰۰۰تایی نیست. در اجرای جدید، ۱۰۰ رکورد فقط یک بار Normalize و از Repository کامل عبور کردند. Parser برای ۲۴ تغییر محافظه‌کارانهٔ اثرانگشت HTML دوباره اجرا شد؛ پس ادعای «هر کارت فقط یک Parse کامل» صحیح نیست. این fallback، احتمال تغییر واقعی را نادیده نمی‌گیرد. سه شناسهٔ اضافه در آخرین DOM کشف شدند، اما به علت سقف ۱۰۰ رکورد ذخیره نشدند و در seen/cache قطعی Checkpoint نیستند؛ pending_page=`{state.get('pending_page')}`.

## مقایسه همسان Fixture واقعی

همان Fixture واقعی ۹ کارتی، ۱۰۰ بار خوانده شد؛ عنوان و URL قبل و بعد یکسان بودند.

| معیار | بدون Cache | با Cache |
|---|---:|---:|
| کارت مشاهده‌شده | ۹۰۰ | ۹۰۰ |
| شناسه یکتا | ۹ | ۹ |
| Parse کامل / تکرار کامل | ۹۰۰ / ۸۹۱ | ۹ / ۰ |
| زمان | {benchmark['before']['seconds']:.6f} ثانیه | {benchmark['after']['seconds']:.6f} ثانیه |
| زمان CPU | {benchmark['before']['cpu_seconds']:.6f} ثانیه | {benchmark['after']['cpu_seconds']:.6f} ثانیه |
| Working Set اوج | {benchmark['before']['peak_working_set_mib']:.2f} MiB | {benchmark['after']['peak_working_set_mib']:.2f} MiB |

این اندازه‌گیری فقط Parser است، نه استخراج زنده یا DB. [JSON مقایسه](../divar-incremental-20261130-122300/offline-benchmark.json).

## صحت داده و هزینه پردازش

تطبیق عنوان و URL تمام ۱۰۰ رکورد با DOM: `{verified['titles_urls_match_dom']}`؛ ID/URL معتبر: `{verified['ids_valid'] and verified['urls_valid']}`؛ SQLite quick_check: `{verified['quick_check']}`. تعداد Observation: `{r['observations']}`؛ first_seen حفظ و last_seen در تمام مشاهده‌های مجدد به‌روز شد: `{r['deduplication']}`.

Checkpoint، Cache قطعی و SQLite دقیقاً ۱۰۰ شناسه یکسان دارند. Cache تنها پس از commit جلو می‌رود. تست توقف وسط صفحه و Resume آفلاین نشان داد رکورد ذخیره‌نشده گم نمی‌شود؛ Resume زنده دیگری انجام نشد.

زمان Parser برای هر مشاهده: {incremental['parse_ms_per_observed_card']:.3f} ms؛ Normalize برای هر رکورد ذخیره‌شده: {incremental['normalize_ms_per_persisted_record']:.3f} ms؛ Repository کامل و مشاهدهٔ سبک مجموعاً برای هر کارت دیده‌شده: {incremental['full_repository_and_observation_ms_per_seen_card']:.3f} ms. زمان دیواری کل به ازای رکورد: {incremental['wall_seconds_per_persisted_record']:.3f} ثانیه، شامل شبکه، محدودیت نرخ، راه‌اندازی و cleanup.

منابع فقط برای Collector، Playwright و Chromium متعلق به اجرا اندازه‌گیری شدند؛ CPU اوج یک‌ثانیه‌ای {resource['cpu_peak_machine_percent']:.2f}٪ ظرفیت {resource['logical_cpus']} CPU منطقی و مجموع زمان CPU {cpu:.3f} ثانیه بود. مجموع Working Set ممکن است حافظه مشترک را چند بار بشمارد؛ Private Bytes حافظه خصوصی commitشده است. نمونه‌برداری یک‌ثانیه‌ای ممکن است فرایند بسیار کوتاه را نبیند.

## تغییرات و تست‌های جدید

- [Parser](../../divar_collector/result_parser.py): شناسایی ID پیش از خواندن فیلدها، Cache و اثرانگشت محتوا، fallback برای Cache ناسالم، دو فرصت برای کارت ناقص بدون تغییر و پردازش مجدد در صورت تغییر محتوا.
- [Worker](../../divar_collector/worker.py): حذف Normalize و ذخیره کامل برای کارت ثابت، Cache قطعی در Checkpoint فقط پس از commit، حفظ تغییرات صفحه با شناسه‌های تکراری و جلوگیری از دریافت دوباره جزئیات موفق.
- [Repository](../../divar_collector/repository.py): ثبت سبک Observation و last_seen با همان fence و تراکنش؛ قیمت مشاهده از کارت Cacheشده حفظ می‌شود.
- [Renderer](../../divar_collector/browser_renderer.py): snapshot اتمیک HTML و کارت‌ها در یک فراخوانی، انتظار ادامه با سقف ۱۲ ثانیه و ثبات ۲۵۰ms، حداکثر دو اسکرول اضافی در فضای واقعی، توقف بدون شناسه جدید با پایان تأییدنشده. MutationObserver، Endpoint یا Cursor جدید اضافه نشد.
- [۱۴ تست جدید](../../scripts/smoke_divar_incremental.py): Fixture واقعی، هم‌پوشانی، تغییر قیمت، بازیافت کارت، کارت ناقص، Cache ناسالم، Observation، Resume، توقف وسط صفحه، مرز اسکرول، DOM اتمیک، CAPTCHA و جزئیات موفق؛ همه موفق. تست‌های قبلی دوباره اجرا نشدند؛ ادعای تأیید مجدد کل مجموعه نداریم.

اولین اجرای محدود این مرحله با صفر رکورد و PARSER_SCHEMA_CHANGED متوقف شد: HTML از پیش از ظاهرشدن کارت‌ها و snapshot کارت‌ها از لحظه بعد بود. پس از بازتولید آفلاین و اصلاح snapshot اتمیک، اعتبارسنجی مستقل حاضر انجام شد. این شکست در [گزارش اولیه](../divar-incremental-20261130-122300/report.json) حفظ شده است. هیچ Retry خودکار یا دورزدن محدودیت انجام نشد.

خطاهای اجرای نهایی: `{r['errors']}`؛ خطاهای Network: `{r['network_failures']}`. Worker `{r['worker_final_state']}`، outstanding=`{r['outstanding_tasks']}`، slot آزاد=`{r['slot_free']}` و فلگ‌های پردازش محلی صفرند. Production، Migration و Deploy تغییری نکردند.

[JSON کامل](./report.json) — [SQLite مستقل](./collector-test.sqlite3) — [لاگ](./live-run.log)
'''
(out/'report.md').write_text(text, encoding='utf-8')
print(json.dumps(dict(success=success, verified=verified, incremental=incremental, resources=resource), indent=2))
