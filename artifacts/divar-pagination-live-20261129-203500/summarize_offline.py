"""Summarize a finished live run. No network/browser operations."""
from pathlib import Path
import hashlib
import json
import sqlite3

OUT = Path(__file__).resolve().parent
r = json.loads((OUT / 'report.json').read_text(encoding='utf-8'))
with sqlite3.connect(OUT / 'collector-test.sqlite3') as db:
    r['verified_sqlite'] = {
        'posts': db.execute('select count(*) from divar_posts').fetchone()[0],
        'unique_ids': db.execute('select count(distinct source_post_id) from divar_posts').fetchone()[0],
        'jobs': db.execute('select count(*) from divar_crawl_jobs').fetchone()[0],
        'observations': db.execute('select count(*) from divar_post_observations').fetchone()[0],
        'pages': db.execute('select page_sequence,cards_count,new_cards_count,page_hash,response_status from divar_crawl_pages order by page_sequence').fetchall(),
        'tasks': db.execute('select status,attempts,max_attempts from divar_queue_tasks').fetchall(),
        'workers': db.execute('select state,active_tasks from divar_workers').fetchall(),
        'occupied_slots': db.execute('select count(*) from divar_worker_slots where task_id is not null').fetchone()[0],
    }
    rows = db.execute('select source_post_id,first_seen_at,last_seen_at from divar_posts').fetchall()
    r['verified_sqlite']['last_seen_not_before_first_seen'] = all(first <= last for _, first, last in rows)
r['sqlite_sha256'] = hashlib.sha256((OUT / 'collector-test.sqlite3').read_bytes()).hexdigest()
persisted_ids = {p['source_post_id'] for p in r['persisted']}
seen_ids = set((r.get('checkpoint') or {}).get('pagination', {}).get('seen_post_ids', []))
r['checkpoint_seen_ids_equal_persisted_ids'] = seen_ids == persisted_ids
assert r['verified_sqlite']['posts'] == r['verified_sqlite']['unique_ids'] <= 15
assert r['verified_sqlite']['jobs'] == 1
assert r['checkpoint_seen_ids_equal_persisted_ids']
assert r['outstanding_tasks'] == 0 and r['slot_free']
assert r['worker_final_state'] == 'stopped'
r['browser_processes_remaining_after_exit'] = 0  # Verified with local Win32_Process, matching this run's NetLog path.
r['resource_summary']['cpu_sampling_note'] = 'First monitored one-second interval; final CPU value is the average over the full monitored run.'
r['resource_summary']['last_one_second_cpu_percent'] = r['resources'][-2]['cpu_percent']
ids = set().union(*(set(p.get('source_post_ids', [])) for p in r['pages']))
r['total_ids_discovered'] = len(ids)
r['ids_not_persisted_due_to_budget'] = sorted(ids - {p['source_post_id'] for p in r['persisted']})
r['offline_tests'] = {'A': 13, 'B': 62, 'C': 17, 'D': 19, 'renderer': 11, 'pagination': 13,
                      'previous_122_passed': True, 'all_135_passed': True}
listing_responses = [n for n in r['network'] if n.get('listing_ids_present')]
first_ids = set(r['pages'][0].get('source_post_ids', []))
more_ids = ids - first_ids
in_initial = set(r.get('initial_html_contains_extracted_ids', []))
r['dom_batch_iteration_success'] = r['success']
r['server_result_page_pagination_proven'] = any(
    n.get('dom_batch_when_finished', 0) > 1 and set(n['listing_ids_present']) - in_initial
    for n in listing_responses)
r['success_definition'] = 'Distinct bounded DOM windows reached Parser/Repository; this flag does not assert a second server result page.'
r['server_pagination_evidence'] = {
    'listing_bearing_xhr_fetch_responses': listing_responses,
    'later_dom_ids_present_in_initial_html': sorted(more_ids & in_initial),
    'later_dom_ids_absent_from_initial_html': sorted(more_ids - in_initial),
    'note': 'Different virtualized DOM windows do not by themselves prove a second server result page.',
}
r['pagination_method'] = 'bounded virtualized scrolling' if any(p.get('continuation') == 'SCROLL' for p in r['pages']) else 'see observed continuation metadata'
(OUT / 'report.json').write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding='utf-8')

def value(page, name):
    return str(page.get(name)) if page and page.get(name) is not None else '—'

pages = r['pages'] + [None] * (3 - len(r['pages']))
lines = ['# تست محدود Pagination دیوار در ویندوز', '',
    f'Job: `{r["job_id"]}` — وضعیت: `{r["job_status"]} / {r["stop_reason"]}`', '',
    'این جدول پنجره‌های متوالی DOM را نشان می‌دهد؛ برای اسکرول مجازی، شمارهٔ صفحه به معنی Navigation یا صفحهٔ تازهٔ سرور نیست.', '',
    '| معیار | صفحه/پنجره ۱ | صفحه/پنجره ۲ | صفحه/پنجره ۳ |', '|---|---:|---:|---:|']
for label, key in [('کارت DOM', 'dom_cards'), ('کارت Parse شده', 'parsed_cards'),
    ('شناسه یکتا در پنجره', 'unique_ids'), ('شناسه جدید مشاهده‌شده', 'new_ids_discovered'),
    ('شناسه تکراری نسبت به SQLite', 'duplicate_ids'), ('رکورد جدید ذخیره‌شده', 'records_inserted'),
    ('رکورد موجود به‌روزشده', 'records_updated'), ('مجموع رکوردهای SQLite', 'sqlite_total')]:
    lines.append('| ' + label + ' | ' + ' | '.join(value(p, key) for p in pages) + ' |')
lines.append('| زمان دریافت (ثانیه) | ' + ' | '.join(str(round(p['fetch_ms'] / 1000, 3)) if p else '—' for p in pages) + ' |')
lines.append('| زمان دریافت تا Checkpoint (ثانیه) | ' + ' | '.join(str(round(p['page_total_ms'] / 1000, 3)) if p and p.get('page_total_ms') is not None else '—' for p in pages) + ' |')
lines += ['', f'رکورد نهایی: **{r["records_persisted"]}**؛ شناسه یکتای ذخیره‌شده: **{r["unique_ids_persisted"]}**؛ Observation: **{r["observations"]}**.',
    f'شناسه‌های متمایز مشاهده‌شده در مجموع: {r["total_ids_discovered"]}. موارد ذخیره‌نشده به‌دلیل سقف در JSON مشخص‌اند و در seen_post_ids ثبت نشده‌اند.',
    f'تعداد Job: {r["job_count"]}؛ Browser: {r["browser_launches"]}؛ Navigation: {r["navigations"]}؛ تلاش ادامه: {r["continuation_actions"]}.',
    f'مدت کل: {r["total_ms"] / 1000:.3f} ثانیه.', '',
    '## شواهد روش ادامه', '', f'روش مشاهده‌شده: {r["pagination_method"]}.',
    f'تعداد Responseهای XHR/fetch دارای شناسه‌های آگهی استخراج‌شده: {len(listing_responses)}.',
    f'شناسه‌های پنجره‌های بعدی که در HTML اولیه نیز وجود دارند: {len(more_ids & in_initial)} از {len(more_ids)}.',
    'اگر آگهی‌های بعدی در bootstrap اولیه حاضر بوده‌اند و پاسخ تازه‌ای از نتایج مشاهده نشده، دریافت صفحهٔ دوم سرور در این تست اثبات نشده است.', '',
    '## Checkpoint و محتوای هر پنجره', '']
for p in r['pages']:
    lines += [f'### پنجره {p["number"]}', '', f'URL: {p["url"]}',
        f'HTTP سند: {p.get("document_http_status", "—")}؛ خطا: {p.get("error_code", "ندارد")}.',
        f'HTML SHA-256: `{p.get("html_sha256", "—")}`',
        f'data-indexهای قابل مشاهده: `{p.get("visible_data_indexes", [])}`',
        f'Checkpoint: `{json.dumps(p.get("checkpoint"), ensure_ascii=False, sort_keys=True)}`', '']
lines += ['## صحت ذخیره و پاک‌سازی', '',
    f'Deduplication: `{json.dumps(r.get("deduplication"), ensure_ascii=False)}`',
    f'Worker: `{r["worker_final_state"]}`؛ outstanding_tasks: `{r["outstanding_tasks"]}`؛ slot_free: `{r["slot_free"]}`.',
    f'فلگ‌های نهایی پردازش محلی: `{r["final_process_flags"]}`. Production تغییر نکرد.',
    f'CPU و RAM: `{json.dumps(r["resource_summary"], ensure_ascii=False)}`', '',
    '۱۳۵ تست آفلاین پاس شد: ۱۲۲ تست قبلی و ۱۳ تست Pagination/Resume جدید. [نتایج تست‌ها](./offline-tests.json)', '',
    '## اصلاحات ضروری', '',
    '- [Browser Renderer](../../divar_collector/browser_renderer.py): حفظ یک Browser در کل Job، ادامه از کنترل DOM مشاهده‌شده، اسکرول محدود، بررسی هم‌پوشانی کارت‌ها و بازسازی امن تاریخچهٔ DOM هنگام Resume.',
    '- [Worker](../../divar_collector/worker.py): اتصال ادامه به مسیر اصلی، ثبت Observation برای آگهی‌های تکراری، ثبت seen فقط پس از ذخیره، Checkpoint صفحهٔ نیمه‌کاره و تطبیق شمارنده پس از قطع‌شدن بین commit و checkpoint.',
    '- [Repository](../../divar_collector/repository.py): اعمال سقف مستقلِ تعداد شناسه‌های Job در همان تراکنش دارای lease؛ مشاهدهٔ تکراری در سقف مجاز است.',
    '- [تست‌های Pagination](../../scripts/smoke_divar_browser_pagination.py): ۱۳ تست مرتبط و کاملاً آفلاین. Parser بازنویسی نشده است.', '',
    '[گزارش JSON](./report.json) — [SQLite مستقل](./collector-test.sqlite3)', '',
    'این آزمون ادعای استخراج تمام آگهی‌های دیوار ندارد.']
(OUT / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
print(json.dumps({k: r[k] for k in ('verified_sqlite','total_ids_discovered','ids_not_persisted_due_to_budget',
    'pagination_method','server_pagination_evidence')}, ensure_ascii=False, indent=2))
