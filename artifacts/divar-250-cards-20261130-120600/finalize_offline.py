"""Independent verification/report generation after the ONE live job exits."""
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
from urllib.parse import urljoin, urlsplit, unquote

out = Path(__file__).resolve().parent
r = json.loads((out / 'report.json').read_text(encoding='utf-8'))
with sqlite3.connect('file:' + (out / 'collector-test.sqlite3').as_posix() + '?mode=ro', uri=True) as db:
    db.row_factory = sqlite3.Row
    posts = db.execute('select * from divar_posts').fetchall()
    ids = {p['source_post_id'] for p in posts}
    samples = {}
    for page in r['pages']:
        for s in page.get('dom_samples', []):
            samples[urljoin(page['url'], s['href'])] = s['title']
    observed = set().union(*(set(p.get('source_post_ids', [])) for p in r['pages']))
    checkpoint = r['checkpoint'] or {}
    checkids = set((checkpoint.get('pagination') or {}).get('seen_post_ids', []))
    verified = {
        'quick_check': db.execute('pragma quick_check').fetchone()[0],
        'records': len(posts), 'unique_persisted_ids': len(ids),
        'valid_ids': all(re.fullmatch(r'[A-Za-z0-9_-]{6,64}', p['source_post_id']) for p in posts),
        'valid_urls': all(urlsplit(p['canonical_url']).hostname == 'divar.ir' and
            unquote(urlsplit(p['canonical_url']).path).rsplit('/', 1)[-1] == p['source_post_id'] for p in posts),
        'all_titles_and_urls_match_dom': all(p['title_raw'] and samples.get(p['canonical_url']) == p['title_raw'] for p in posts),
        'no_duplicate_main_rows': len(posts) == len(ids),
        'details_pending': sum(p['detail_status'] == 'pending' for p in posts),
        'checkpoint_ids_equal_database': checkids == ids,
        'checkpoint_new_posts_equal_database': checkpoint.get('new_posts') == len(posts),
        'checkpoint_pages': checkpoint.get('pages_seen'),
        'checkpoint_pending_page': checkpoint.get('pending_page'),
    }

samples = r['collector_process_resources']
valid_cpu = [p for p in samples if p['cpu_percent_one_core'] is not None]
elapsed = samples[-1]['monotonic'] - samples[0]['monotonic']
cpu_seconds = samples[-1]['cpu_seconds_cumulative'] - samples[0]['cpu_seconds_cumulative']
resources = {
    'scope': 'Python collector process and descendants: Playwright driver and Chromium processes; excludes unrelated processes',
    'sampling_seconds': 1, 'sample_count': len(samples), 'logical_cpu_count': os.cpu_count(),
    'cpu_seconds_between_first_and_last_samples': cpu_seconds,
    'cpu_average_percent_one_core': cpu_seconds / elapsed * 100,
    'cpu_average_percent_machine_capacity': cpu_seconds / elapsed * 100 / (os.cpu_count() or 1),
    'cpu_peak_percent_one_core': max((p['cpu_percent_one_core'] for p in valid_cpu), default=0),
    'cpu_peak_percent_machine_capacity': max((p['cpu_percent_machine_capacity'] for p in valid_cpu), default=0),
    'peak_working_set_sum_mib': max(p['working_set_sum_mib'] for p in samples),
    'peak_private_bytes_sum_mib': max(p['private_bytes_sum_mib'] for p in samples),
    'before_working_set_mib': samples[0]['working_set_sum_mib'],
    'after_working_set_mib': samples[-1]['working_set_sum_mib'],
    'peak_live_processes': max(p['live_process_count'] for p in samples),
    'any_memory_read_failures': any(p['memory_read_failed_pids'] for p in samples),
    'notes': ['Working-set sum can count shared pages in more than one process; private bytes are committed private memory.',
        'CPU percent one core may exceed 100%; machine capacity divides by logical CPU count.',
        'Polling can miss processes that start and exit between samples; cached process handles retain CPU time for observed exited children.',
        'Measurement overhead is included. Imports before the first sampler invocation are excluded from CPU interval.'],
}
parsed = sum(p.get('parsed_cards') or 0 for p in r['pages'])
continuations = [x for x in r['network'] if x['response_id'] in r['new_server_response_ids']]
r.update(independent_verification=verified, collector_resource_summary=resources,
    successful_dom_snapshots=sum(p.get('parsed_cards') is not None for p in r['pages']),
    cards_parsed_total=parsed, unique_ids_discovered=len(observed),
    duplicate_cards_seen=parsed-len(observed), persisted_duplicate_inserts=0 if verified['no_duplicate_main_rows'] else None,
    actual_continuation_response_count=len(continuations),
    initial_embedded_ids_discovered=len(set(r['initial_html_contains_extracted_ids'])),
    initial_embedded_ids_persisted=len(set(r['initial_html_contains_extracted_ids']) & ids),
    records_per_second=len(posts)/(r['total_ms']/1000),
    sqlite_sha256=hashlib.sha256((out / 'collector-test.sqlite3').read_bytes()).hexdigest(),
    new_tests={'count': 2, 'passed': 2, 'scope': 'new process tree instrumentation and cards-only harness bounds; offline',
        'baseline_145_reexecuted': False, 'prior_live_runs_reexecuted': False},
    resume_note='Checkpoint verified against SQLite. No additional live resume/navigation/job was run.',
    request_count_note='Continuation count includes only actually observed xhr/fetch responses with DOM-matched new IDs and titles absent from initial HTML; DOM windows are not server pages.')
r['verified_250_success'] = bool(r['extraction_success'] and verified['records'] == 250 and
    verified['valid_ids'] and verified['valid_urls'] and verified['all_titles_and_urls_match_dom'] and
    verified['checkpoint_ids_equal_database'] and verified['checkpoint_new_posts_equal_database'] and
    verified['details_pending'] == 250 and not r['detail_requests'] and r['outstanding_tasks'] == 0 and r['slot_free'])
r['ready_for_controlled_1000_cards_only'] = bool(r['verified_250_success'] and r['server_pagination_success'] and
    not r.get('resource_stop') and not r['errors'] and not r.get('network_observer_errors') and not resources['any_memory_read_failures'])
r['stop_diagnosis'] = {
    'code': r['errors'][-1]['code'] if r['errors'] else None,
    'last_render_ms': r['pages'][-1]['fetch_ms'],
    'scope': 'Final DOM wait after scroll; NOT a second Page.goto or an observed HTTP transport timeout',
    'evidence': 'One initial navigation; final render attempt 54 has browser_timeout after 45197.337 ms; checkpoint 53 retains 242 IDs; 9 observed continuation responses contain new IDs/titles.',
    'uncertainty': 'Final DOM/scroll geometry was not returned by the timed-out renderer. Whether the source had no further results, did not trigger another request, or DOM failed to stabilize is not determined.',
    'retry_performed': False,
}
(out / 'report.json').write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding='utf-8')
summary = f'''# تست واقعی ۲۵۰ آگهی، بدون جزئیات

نتیجه تأیید مستقل: **{'موفق' if r['verified_250_success'] else 'ناموفق / ناقص'}**؛ ذخیره واقعی **{len(posts)}** رکورد یکتا.
Job: `{r['job_id']}`؛ وضعیت `{r['job_status']} / {r['stop_reason']}`.

| معیار | مقدار واقعی |
|---|---:|
| کارت قابل Parse در HTML اولیه | {r.get('initial_html_cards', 0)} |
| شناسه آگهی موجود در دادهٔ تعبیه‌شده HTML اولیه و ذخیره‌شده | {r['initial_embedded_ids_persisted']} |
| کارت DOM نخست | {r['pages'][0].get('dom_cards')} |
| اسکرول | {r['scrolls']} |
| پاسخ واقعی ادامه نتایج با شناسه و عنوان تازه | {len(continuations)} |
| پنجره DOM موفق / کل تلاش Renderer | {r['successful_dom_snapshots']} / {r['render_calls']} |
| مجموع کارت Parse شده، شامل تکرار | {parsed} |
| شناسه یکتای مشاهده‌شده | {len(observed)} |
| کارت تکراری مشاهده‌شده | {r['duplicate_cards_seen']} |
| رکورد اصلی ذخیره‌شده | {len(posts)} |
| Insert تکراری | {r['persisted_duplicate_inserts']} |
| Observation ذخیره‌شده | {r['observations']} |
| کل زمان شامل راه‌اندازی و cleanup | {r['total_ms']/1000:.3f} ثانیه |
| سرعت | {r['records_per_second']:.3f} رکورد/ثانیه |
| خطاهای ثبت‌شده Worker | {len(r['errors'])} |
| درخواست جزئیات | {len(r['detail_requests'])} |

HTML اولیه ممکن است دادهٔ تعبیه‌شده آگهی‌ها داشته باشد، اما کارت قابل Parse آن با DOM پس از اجرای JavaScript یکسان نیست. اسکرول و تغییر پنجره DOM به‌تنهایی اثبات دریافت صفحه جدید سرور نیست؛ شمارش ادامه نتایج در جدول فقط بر اساس Network و تطبیق واقعی شناسه و عنوان انجام شده است. شمار شناسه‌های کشف‌شده ممکن است در آخرین پنجره از سقف ذخیره بیشتر باشد؛ Repository فقط ۲۵۰ رکورد اجازه می‌دهد.

## منابع پردازش Collector و فرزندانش

نمونه‌برداری یک‌ثانیه‌ای از Python، Playwright و Chromium متعلق به همین اجرا:

- اوج مجموع Working Set: **{resources['peak_working_set_sum_mib']:.2f} MiB**؛ مجموع Private Bytes: **{resources['peak_private_bytes_sum_mib']:.2f} MiB**.
- CPU میانگین: **{resources['cpu_average_percent_machine_capacity']:.2f}٪** از ظرفیت {resources['logical_cpu_count']} CPU منطقی؛ اوج یک‌ثانیه‌ای **{resources['cpu_peak_percent_machine_capacity']:.2f}٪**.
- زمان CPU مجموع: **{cpu_seconds:.3f} ثانیه CPU**؛ بیشترین فرایند هم‌زمان: {resources['peak_live_processes']}.
- Working Set ممکن است صفحات مشترک را چند بار بشمارد؛ Private Bytes حافظهٔ خصوصی commitشده است، نه RAM فیزیکی. پردازش‌های کوتاه‌تر از فاصله نمونه‌برداری ممکن است دیده نشوند. این اعداد به منابع کل سیستم مربوط نیستند.

## اعتبارسنجی و Checkpoint

SQLite quick_check: `{verified['quick_check']}`؛ شناسه و URL معتبر: `{verified['valid_ids'] and verified['valid_urls']}`؛ تطبیق عنوان و URL همه رکوردها با DOM: `{verified['all_titles_and_urls_match_dom']}`.
رکورد اصلی تکراری وجود ندارد: `{verified['no_duplicate_main_rows']}`. first_seen حفظ و last_seen در مشاهده مجدد به‌روز شده‌اند: `{r['deduplication']}`.

Checkpoint شامل `{checkpoint.get('new_posts')}` آگهی و `{checkpoint.get('pages_seen')}` پنجره است؛ pending_page=`{checkpoint.get('pending_page')}`. شناسه‌های Checkpoint دقیقاً برابر SQLite هستند: `{verified['checkpoint_ids_equal_database']}`. Resume زنده اجرا نشده است. وضعیت incomplete در توقف روی سقف، به معنی اتمام تمام نتایج منبع نیست.

خطاهای Worker: `{r['errors']}`؛ خطاهای Network: `{r['network_failures']}`؛ خطاهای observer: `{r.get('network_observer_errors', [])}`.
فراخوانی آخر Renderer در انتظار DOM پس از اسکرول، پس از {r['pages'][-1]['fetch_ms']/1000:.3f} ثانیه با browser_timeout متوقف شد. این خطا Timeout همان انتظار DOM است؛ Page.goto دوم یا Timeout انتقال HTTP مشاهده نشد. ۹ پاسخ ادامهٔ نتایج ثبت شد؛ دهمین پاسخ ادامهٔ نتایج ثبت نشده است. علتِ نبود DOM بعدی از شواهد فعلی مشخص نیست؛ DOM و هندسهٔ نهایی به‌علت خطا برنگشتند. از این رخداد نمی‌توان پایان قطعی نتایج یا محدودیت دسترسی منبع را نتیجه گرفت. خطای ERR_ABORTED مربوط به actionlog نیز ثبت شده است؛ ارتباط علّی آن با Timeout تأیید نشده است. Retry انجام نشد.
Worker نهایی `{r['worker_final_state']}`، صف `{r['outstanding_tasks']}` و slot آزاد `{r['slot_free']}`. فلگ‌های پردازش محلی `{r['final_process_flags']}`.

## محدوده و آمادگی

یک Job، یک Worker، یک Browser، یک Navigation؛ جزئیات خاموش، نرخ تنظیم‌شده دو ثانیه، بدون Proxy یا Retry خودکار. هیچ تغییر در کد اصلی این مرحله لازم نشد. فقط wrapper اندازه‌گیری و دو تست ابزار جدید اضافه شدند؛ هر دو موفق. تست ۵۰تایی، ۲۵۰تایی قبلی و مجموعه ۱۴۵تایی تکرار نشدند. Production، Migration و Deploy تغییر نکردند.

آمادگی برای **تست کنترل‌شده ۱۰۰۰ آگهی فقط کارت، با جزئیات خاموش**: **{'تأیید می‌شود' if r['ready_for_controlled_1000_cards_only'] else 'تأیید نمی‌شود'}**. این نتیجه تأیید ظرفیت ۱۰۰۰تایی یا حالت دریافت جزئیات نیست؛ اجرای ۱۰۰۰تایی در این مرحله انجام نشده است.

[JSON کامل با شواهد هر پاسخ و هر DOM](./report.json) — [SQLite مستقل](./collector-test.sqlite3) — [لاگ اجرا](./live-run.log)
'''
(out / 'report.md').write_text(summary, encoding='utf-8')
print(json.dumps({k:r[k] for k in ('verified_250_success', 'records_persisted', 'scrolls', 'actual_continuation_response_count',
    'total_ms', 'records_per_second', 'cards_parsed_total', 'unique_ids_discovered', 'duplicate_cards_seen',
    'ready_for_controlled_1000_cards_only')}, indent=2))
print(json.dumps(resources, indent=2))
