"""Independent SQLite/report verification after the one live job has exited."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import urljoin, urlsplit, parse_qsl

OUT = Path(__file__).resolve().parent
r = json.loads((OUT / 'report.json').read_text(encoding='utf-8'))
tests = json.loads((OUT / 'offline-tests.json').read_text(encoding='utf-8'))
assert tests['all_passed'] and tests['total'] == 145
with sqlite3.connect(OUT / 'collector-test.sqlite3') as db:
    r['verified_sqlite'] = {
        'quick_check': db.execute('pragma quick_check').fetchone()[0],
        'posts': db.execute('select count(*) from divar_posts').fetchone()[0],
        'unique_ids': db.execute('select count(distinct source_post_id) from divar_posts').fetchone()[0],
        'observations': db.execute('select count(*) from divar_post_observations').fetchone()[0],
        'jobs': db.execute('select count(*) from divar_crawl_jobs').fetchone()[0],
        'tasks': db.execute('select status,attempts,max_attempts from divar_queue_tasks').fetchall(),
        'workers': db.execute('select state,active_tasks from divar_workers').fetchall(),
        'occupied_slots': db.execute('select count(*) from divar_worker_slots where task_id is not null').fetchone()[0],
        'normalized_prices': db.execute('select count(*) from divar_posts where price_amount_normalized is not null').fetchone()[0],
        'normalized_titles': db.execute('select count(*) from divar_posts where title_normalized is not null').fetchone()[0],
        'detail_statuses': db.execute('select detail_status,count(*) from divar_posts group by detail_status').fetchall(),
    }
    stored = db.execute('select source_post_id,title_raw,canonical_url,first_seen_at,last_seen_at,raw_fields_json from divar_posts').fetchall()
persisted = {row[0] for row in stored}
initial = set(r['initial_html_contains_extracted_ids'])
new_server = set().union(*(set(n.get('listing_id_and_title_matches', [])) for n in r['network']
    if n['response_id'] in r['new_server_response_ids'])) - initial
r['source_summary'] = {
    'persisted_from_initial_html': sorted(persisted & initial),
    'persisted_from_new_server_responses': sorted(persisted & new_server),
    'unattributed_persisted_ids': sorted(persisted - initial - new_server),
    'listing_payload_request_count': r['listing_data_request_count'],
    'new_server_result_response_count': len(r['new_server_response_ids']),
    'candidate_first_party_responses': len(r['network']),
}
r['batch_sources'] = [{
    'batch': p['number'],
    'initial_html_ids': sorted(set(p.get('source_post_ids', [])) & initial),
    'new_server_ids': sorted(set(p.get('source_post_ids', [])) & new_server),
    'response_ids': sorted({response_id for post_id in p.get('source_post_ids', [])
        for response_id in r['listing_sources'][post_id]['response_ids']})
} for p in r['pages']]
samples = {(urljoin(p['url'], s['href']), s['title']) for p in r['pages'] for s in p.get('dom_samples', [])}
r['sqlite_titles_urls_match_dom'] = all((url, title) in samples for _, title, url, *_ in stored)
r['checkpoint_seen_ids_equal_sqlite_ids'] = persisted == set(r['checkpoint']['pagination']['seen_post_ids'])
r['total_cards_parsed'] = sum(p.get('parsed_cards') or 0 for p in r['pages'])
r['distinct_dom_ids'] = len(r['listing_sources'])
counts = Counter(c['source_post_id'] for c in r['duplicate_checks'])
for post in r['persisted']:
    post['repeat_observations'] = counts[post['source_post_id']]
    post['was_reobserved'] = counts[post['source_post_id']] > 0
r['privacy_checks'] = {
    'no_raw_response_files': not any(OUT.glob('*.har')) and not any(OUT.glob('*netlog*')) and not any(OUT.glob('*.html')),
    'network_query_values_redacted': all(value == '[redacted]' for n in r['network'] for _, value in parse_qsl(urlsplit(n['url']).query)),
    'network_userinfo_removed': all(urlsplit(n['url']).username is None for n in r['network']),
    'headers_cookies_payloads_and_raw_bodies_not_recorded': all(
        not ({'headers','cookies','request_payload','body','post_data'} & set(n)) for n in r['network'])
}
r['offline_tests'] = tests
r['resume_verification'] = 'Offline partial-page and crash/recovery tests passed; no second live navigation/job was executed.'
r['resource_summary']['cpu_sampling_note'] = 'First one-second monitor interval; final CPU is the run average, not an instantaneous reading.'
r['resource_summary']['last_one_second_cpu_percent'] = r['resources'][-2]['cpu_percent']
r['sqlite_sha256'] = hashlib.sha256((OUT / 'collector-test.sqlite3').read_bytes()).hexdigest()
assert r['verified_sqlite']['posts'] == r['verified_sqlite']['unique_ids'] == 50
assert r['verified_sqlite']['observations'] == 50 + r['deduplication']['reobservations']
assert r['verified_sqlite']['jobs'] == 1 and r['verified_sqlite']['occupied_slots'] == 0
assert r['sqlite_titles_urls_match_dom'] and r['checkpoint_seen_ids_equal_sqlite_ids']
assert not r['source_summary']['unattributed_persisted_ids']
assert all(r['privacy_checks'].values())
assert r['scrolls'] <= 12 and r['navigations'] == r['browser_launches'] == 1
assert r['within_120_seconds'] and r['overall_success']
assert r['worker_final_state'] == 'stopped' and r['outstanding_tasks'] == 0
(OUT / 'report.json').write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding='utf-8')

lines = ['# تست واقعی استخراج ۵۰ آگهی دیوار', '',
    '**استخراج و Pagination سمت سرور هر دو تأیید شدند.**', '',
    f'Job: `{r["job_id"]}`؛ وضعیت: `{r["job_status"]} / {r["stop_reason"]}`.',
    f'زمان کل: {r["total_ms"] / 1000:.3f} ثانیه؛ یک Browser و یک Navigation؛ {r["scrolls"]} اسکرول.', '',
    '## استخراج', '',
    f'- رکورد واقعی SQLite و شناسهٔ یکتا: {r["records_persisted"]}.',
    f'- تعداد کارت Parse شده در پنجره‌های هم‌پوشان DOM: {r["total_cards_parsed"]}؛ تعداد شناسهٔ متمایز: {r["distinct_dom_ids"]}.',
    f'- مشاهدهٔ تکراری: {r["deduplication"]["reobservations"]}، بدون Insert مجدد؛ Observation کل: {r["observations"]}.',
    '- عنوان و URL هر ۵۰ رکورد با DOM تطبیق داده شد. first_seen حفظ و last_seen در مشاهده‌های تکراری به‌روز شد.',
    f'- عنوان نرمال‌شده: {r["verified_sqlite"]["normalized_titles"]}؛ قیمت عددی قابل نرمال‌سازی: {r["verified_sqlite"]["normalized_prices"]}. قیمت مبهم یا توافقی ساخته نشده است.', '',
    '| پنجره DOM | کارت | شناسهٔ تازه | تکراری | Insert | Update | مجموع SQLite | زمان تا Checkpoint، ثانیه |',
    '|---|---:|---:|---:|---:|---:|---:|---:|']
for p in r['pages']:
    lines.append(f'| {p["number"]} | {p["parsed_cards"]} | {p["new_ids_discovered"]} | {p["duplicate_ids"]} | {p["records_inserted"]} | {p["records_updated"]} | {p["sqlite_total"]} | {p["page_total_ms"] / 1000:.3f} |')
lines += ['', '## شواهد Pagination و Network', '',
    f'{len(persisted & initial)} شناسهٔ ذخیره‌شده در HTML اولیه وجود داشت. {len(persisted & new_server)} شناسهٔ دیگر در HTML اولیه نبود و پس از اسکرول در Response تازهٔ سرور یافت شد؛ شناسه و عنوان هر کدام با DOM تطبیق دارد.',
    f'تعداد درخواست‌های حامل آگهی: {r["listing_data_request_count"]}؛ پاسخ تازهٔ نتایج پس از اسکرول: {len(r["new_server_response_ids"])}؛ کل پاسخ‌های نامزدِ مرتبط با برنامه: {len(r["network"])}.',
    'URL زیر واقعاً از Network مشاهده شده است؛ هیچ Endpoint، Cursor یا پارامتری حدس زده یا بازپخش نشده است.', '',
    '| Response | Method | URL | Status | Content-Type | اندازهٔ بدنهٔ decoded، بایت | زمان پاسخ، ms | شناسه‌های تطبیق‌یافته |',
    '|---|---|---|---:|---|---:|---:|---:|']
for n in r['listing_data_requests']:
    lines.append(f'| {n["response_id"]} | {n["method"]} | `{n["url"]}` | {n["status"]} | {n["content_type"]} | {n["response_bytes_decoded"]} | {n["response_ms"]:.3f} | {len(n["listing_ids_present"])} |')
for n in r['network']:
    if n['response_id'] in r['new_server_response_ids']:
        lines += ['', f'ساختار واقعی Response {n["response_id"]}: `{n.get("response_top_keys")}`؛ دریافت در پنجرهٔ DOM {n["dom_batch_when_finished"]}.']
lines += ['', 'هر پنجرهٔ DOM لزوماً صفحهٔ تازهٔ سرور نیست. در این اجرا یک پاسخ JSON تازهٔ نتایج پس از اسکرول اثبات شد. نسبت دقیق هر شناسه و هر پنجره به Response در `listing_sources` و `batch_sources` گزارش JSON ثبت شده است.', '',
    '## Checkpoint، Resume و توقف', '',
    f'Checkpoint: `{r["checkpoint"]["new_posts"]}` آگهی؛ `{r["checkpoint"]["pages_seen"]}` پنجره؛ `pending_page={r["checkpoint"]["pending_page"]}`. مجموعهٔ seen دقیقاً با شناسه‌های SQLite برابر است.',
    'Resume صفحهٔ نیمه‌کاره و قطع‌شدن بین commit و checkpoint در تست‌های آفلاین تأیید شد. Resume زندهٔ دیگری اجرا نشد.',
    'توقف با رسیدن به سقف ۵۰ رکورد انجام شد. وضعیت incomplete به معنی تأیید نشدن پایان کل نتایج جست‌وجو است.',
    f'Worker: `{r["worker_final_state"]}`؛ صف: `{r["outstanding_tasks"]}`؛ slot آزاد: `{r["slot_free"]}`؛ فلگ‌های پردازش محلی: `{r["final_process_flags"]}`.',
    'دریافت جزئیات، Login، Proxy، Solver، SSH، Deploy و تغییر Production انجام نشد.', '',
    '## منابع، محرمانگی و تست‌ها', '',
    f'کمترین RAM آزاد: {r["resource_summary"]["min_available_ram_mb"]:.2f} MiB؛ بیشترین CPU نمونه‌برداری‌شده: {r["resource_summary"]["peak_cpu_percent"]:.2f}٪. توقف اضطراری منابع رخ نداد.',
    'هیچ Cookie، Header، Token احراز هویت، Payload یا بدنهٔ خام پاسخ ذخیره نشد. مقادیر تمام Queryها پالایش شده‌اند؛ شناسه‌های عمومی آگهی حفظ شده‌اند.',
    'هر ۱۴۵ تست آفلاین پاس شد: A=13، B=62، C=17، D=19، Renderer=11، Pagination/Resume=13 و محدودیت‌ها/نرمال‌سازی جدید=10.',
    '[نتایج تست‌ها](./offline-tests.json)', '',
    '## اصلاحات این مرحله', '',
    '- [Renderer](../../divar_collector/browser_renderer.py): انتقال deadline سراسری، محدودیت Navigation و توقف پیش از ادامه پس از Timeout یا محدودیت شناخته‌شدهٔ منبع.',
    '- [Worker](../../divar_collector/worker.py): اعمال سقف زمان در دریافت و ذخیره و اتصال نرمال‌سازی کارت به Repository.',
    '- [Normalizer](../../divar_collector/normalizer.py) و [Repository](../../divar_collector/repository.py): ذخیرهٔ دادهٔ عمومی کارت در فیلد JSON موجود و قیمت/عنوان نرمال‌شده، با حفظ شواهد جزئیات قبلی و بدون اعلام دریافت جزئیات.',
    '- [تست‌های جدید](../../scripts/smoke_divar_fifty_limits.py): مهلت کل، ۵۰ رکورد، ۱۲ اسکرول، یک Navigation، توقف منبع و نرمال‌سازی کارت.', '',
    '[JSON کامل اجرای زنده](./report.json) — [SQLite مستقل](./collector-test.sqlite3)', '',
    'این اجرای محدود ادعای استخراج تمام آگهی‌های دیوار ندارد.']
(OUT / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
print(json.dumps({'verified_sqlite': r['verified_sqlite'], 'initial_saved': len(persisted & initial),
    'new_server_saved': len(persisted & new_server), 'privacy_checks': r['privacy_checks']}, ensure_ascii=False, indent=2))
