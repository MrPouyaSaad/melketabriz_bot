"""Read-only SQLite verification and capacity report; no collector/network imports."""
from pathlib import Path
import hashlib
import json
import sqlite3

out = Path(__file__).resolve().parent
report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
baseline = json.loads((out.parent / 'divar-50-live-20261130-111300/report.json').read_text(encoding='utf-8'))
with sqlite3.connect('file:' + (out / 'collector-test.sqlite3').as_posix() + '?mode=ro', uri=True) as db:
    db.row_factory = sqlite3.Row
    posts = db.execute('select * from divar_posts').fetchall()
    checks = {
        'quick_check': db.execute('pragma quick_check').fetchone()[0],
        'records': len(posts),
        'unique_ids': len({p['source_post_id'] for p in posts}),
        'details_available': sum(p['detail_status'] == 'available' for p in posts),
        'details_pending': sum(p['detail_status'] == 'pending' for p in posts),
    }
    samples = {s['href'].rsplit('/', 1)[-1]: s for s in report['pages'][0]['dom_samples']}
    checks['persisted_urls_match_dom'] = all(p['canonical_url'].endswith(samples[p['source_post_id']]['href'])
        or p['canonical_url'] == samples[p['source_post_id']]['href'] for p in posts)
    # Successful detail parsing may update the title; verify the saved public
    # card title separately against the DOM snapshot captured before fetching.
    checks['card_titles_match_dom'] = all(next(c['title'] for c in report['persisted'] if c['source_post_id'] == p['source_post_id']) ==
        samples[p['source_post_id']]['title'] for p in posts)

report['independent_sqlite_verification'] = checks
report['test_results'] = {'new_focused_tests': 5, 'passed': 5,
    'log': 'focused-tests.log', 'baseline_145_reexecuted': False, 'baseline_50_live_reexecuted': False}
report['preflight'] = {'folder': '../divar-250-capacity-20261130-120000',
    'local_wrapper_error': "unary '+' on patch context manager", 'navigations': 0,
    'source_requests': 0, 'disposition': 'isolated preflight job cancelled; no live attempt'}
report['measurement_notes'] = [
    'Detail mode was enabled to measure the requested detail stage; baseline detail mode was OFF.',
    'The measurement wrapper rejected a parsed detail with no title/fields/description before repository save.',
    'The equivalent worker validation was added AFTER the live run and validated offline only.',
    'The third HTTP 200 body was not retained. Its underlying source-side cause is undetermined; CSR, deleted ad or challenge cannot be asserted.',
    'Browser requestfinished observer encountered TargetClosedError during cleanup at request.response(); network response capture may be incomplete.',
    'Request-start counts are 77 browser requests (11 first-party), plus 3 HTTP detail requests. No HTTP adapter-send counter was installed; redirect hops are not separately counted.',
    'RAM is system available RAM sampled every second, not isolated collector working set. The external process sampler started after exit and produced no samples.',
    'No page checkpoint was committed before the detail failure. Three posts and five observations are durable; live resume was not attempted.',
    'No HTTP-session, batch-write or concurrency optimization: the short failed run does not establish those as bottlenecks.',
]
report['timings_ms']['detail_transport_sum'] = sum(r['response_ms'] for r in report['detail_requests'])
report['partial_run_records_per_second'] = checks['records'] / (report['total_ms'] / 1000)
report['target_250_achieved'] = False
report['time_for_250_seconds'] = None
report['ready_for_1000_5000'] = False
report['resource_summary']['first_raw_sample'] = report['resources'][0]
report['resource_summary']['last_one_second_cpu_percent'] = report['resources'][-2]['cpu_percent']
report['resource_summary']['final_cpu_note'] = 'after.cpu_percent is the whole-run average; see last_one_second_cpu_percent for the last interval'
card_seconds_per_post = baseline['total_ms'] / 1000 / 50
successful_detail_mean = sum(r['total_ms'] for r in report['detail_requests'][:2]) / 1000 / 2
report['conditional_estimates'] = {
    'measured_250_basis_available': False,
    'card_seconds_per_post_from_existing_50_baseline': card_seconds_per_post,
    'mean_seconds_from_only_two_successful_detail_requests_including_wait': successful_detail_mean,
    'assumptions': ['Linear unchanged throughput', 'One serial worker and browser',
        'Every detail response contains usable fields', 'No source restrictions, failures or resume overhead',
        'All cards are unique; no duplicate detail fetching',
        'Card and detail times conservatively added; not measured at scale'],
    'confidence': 'very low; not a capacity commitment',
    'seconds_by_target': {str(n): {'cards_only': round(n * card_seconds_per_post, 2),
        'cards_plus_details': round(n * (card_seconds_per_post + successful_detail_mean), 2)}
        for n in (1000, 5000, 30000)},
}
report['sqlite_sha256'] = hashlib.sha256((out / 'collector-test.sqlite3').read_bytes()).hexdigest()
(out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
timings = report['timings_ms']
est = report['conditional_estimates']['seconds_by_target']
text = f'''# ظرفیت‌سنجی محدود Divar Collector

هدف ۲۵۰ آگهی محقق نشد. اجرای واقعی در {report['total_ms']/1000:.3f} ثانیه متوقف شد؛ ۳ آگهی یکتا در SQLite ذخیره شد. این زمان، زمان استخراج ۲۵۰ آگهی نیست.

Job: `{report['job_id']}`؛ وضعیت: `failed / detail_error`.

| معیار | نتیجه واقعی |
|---|---:|
| کارت DOM / Parse / شناسه کشف‌شده | ۹ / ۹ / ۹ |
| رکورد ذخیره‌شده / شناسه یکتا | ۳ / ۳ |
| Insert تکراری | ۰ |
| Observation | ۵: سه کارت و دو جزئیات |
| جزئیات HTTP 200 / جزئیات دارای محتوای قابل‌استخراج | ۳ / ۲ |
| خطای محتوایی | ۱ |
| Browser / Navigation / Scroll | ۱ / ۱ / ۰ |
| درخواست شروع‌شده مرورگر / درخواست جزئیات HTTP | ۷۷ / ۳ |
| پاسخ مرتبط ثبت‌شده مرورگر | ۹؛ ثبت پاسخ هنگام بستن مرورگر ممکن است ناقص باشد |
| سرعت اجرای ناقص | {report['partial_run_records_per_second']:.3f} رکورد بر ثانیه؛ معیار ظرفیت پایدار نیست |

## زمان مراحل

| مرحله | ثانیه |
|---|---:|
| دریافت و آماده‌شدن DOM اولیه | {timings['initial_result_render']/1000:.6f} |
| اسکرول / Pagination | ۰؛ انجام نشد |
| دریافت جزئیات، شامل انتظار نرخ | {timings['detail_fetch_including_rate_wait']/1000:.6f} |
| انتقال HTTP جزئیات، زیرمجموعه زمان بالا | {timings['detail_transport_sum']/1000:.6f} |
| Parse کارت / Parse جزئیات | {timings['parse_cards']/1000:.6f} / {timings['parse_details']/1000:.6f} |
| نرمال‌سازی | {timings['normalize']/1000:.6f} |
| Repository، شامل تراکنش‌های کارت و جزئیات | {timings['database_repository']/1000:.6f} |
| Checkpoint | ۰؛ پیش از پایان صفحه متوقف شد |

زمان‌های جدول تمام هزینه‌های اجرای کل را پوشش نمی‌دهند: import، claim، ابزار اندازه‌گیری و cleanup نیز زمان برده‌اند. زمان انتقال HTTP با دریافت جزئیات هم‌پوشانی دارد.

## علت توقف و حدود شواهد

دو پاسخ جزئیات اول، عنوان و پنج فیلد و توضیحات داشتند. پاسخ سوم HTTP 200 با Content-Type HTML و حجم ۲۸٬۳۱۶ بایت بود؛ عنوان، فیلد و توضیحات Parser همگی خالی بودند. کنترل محتوایی ابزار تست با `detail_content_missing` همان Job را متوقف کرد؛ پاسخ خالی ذخیره یا موفق محسوب نشد. این کنترل سپس به Worker منتقل و آفلاین تست شد.

بدنهٔ پاسخ سوم نگهداری نشده است؛ علت سمت منبع مشخص نیست. نمی‌توان آن را قطعاً CSR، آگهی حذف‌شده یا CAPTCHA نامید. سیاست موجود، پاسخ را challenge تشخیص نداد؛ هیچ 401/403/429 یا Timeout ثبت نشد. هنگام cleanup، callback ثبت پاسخ مرورگر در `request.response()` با TargetClosedError مواجه شد؛ خطای اصلی توقف، فقدان محتوای جزئیات بود.

RAM آزاد سیستم پیش از اجرای مرورگر: {report['resources'][0]['available_ram_mb']:.2f} MiB؛ کمترین مقدار: {report['resource_summary']['min_available_ram_mb']:.2f} MiB؛ پس از پایان: {report['resource_summary']['after']['available_ram_mb']:.2f} MiB. بیشترین CPU نمونه‌برداری‌شده: {report['resource_summary']['peak_cpu_percent']:.2f}٪. این‌ها منابع کل سیستم‌اند؛ مصرف اختصاصی Worker و Chromium اندازه‌گیری نشد و اختلاف RAM را نمی‌توان تماماً به Collector نسبت داد.

## اصلاحات محدود و تست‌ها

- [Worker](../../divar_collector/worker.py): جزئیات `available` دوباره دریافت نمی‌شود؛ دادهٔ ذخیره‌شده برای حفظ این رفتار پس از recovery بررسی می‌شود. تست سه آگهی و دو DOM هم‌پوشان، پیش از اصلاح چهار درخواست و پس از اصلاح سه درخواست ثبت کرد.
- [کنترل نرخ](../../divar_collector/queue.py): درخواست منتظر نیز نوبت خود را رزرو می‌کند؛ تست ساعت کنترل‌شده شکست نسخه قبلی و موفقیت اصلاح را نشان داد.
- [Worker](../../divar_collector/worker.py): پاسخ جزئیات فاقد عنوان و اطلاعات واقعی، `available` نمی‌شود و Job متوقف می‌شود. این اصلاح پس از تست زنده فقط آفلاین تأیید شده است.
- [پنج تست هدفمند](../../scripts/smoke_divar_capacity.py): جزئیات خالی، توقف 403، حفظ جزئیات قبلی، فاصله نرخ و کارت‌های هم‌پوشان؛ همگی موفق. [لاگ](./focused-tests.log). مجموعه ۱۴۵تایی و اجرای ۵۰تایی تکرار نشدند؛ عدم Regression کل مجموعه در این مرحله مجدداً سنجیده نشده است.

زمان DB حدود ۰٫۲۰۲ ثانیه بود؛ شواهد این اجرای کوتاه ضرورت Batch Write را نشان نمی‌دهد. سهم اصلی زمان مشاهده‌شده، آماده‌شدن مرورگر و دریافت جزئیات بود؛ DNS/TLS و هزینه ساخت Session جدا اندازه‌گیری نشده‌اند، بنابراین بهینه‌سازی Session یا افزایش هم‌زمانی انجام نشد.

Checkpoint صفحه ثبت نشد؛ داده‌های سه آگهی و پنج Observation واقعاً commit شده‌اند. Resume زنده اجرا نشده است. Browser بسته، Worker متوقف، outstanding=0 و slot آزاد است. فلگ‌های پردازش محلی صفر شده‌اند. Production، Deploy و Migration تغییری نکردند.

## برآورد مشروط، با اطمینان بسیار پایین

دادهٔ معتبر ۲۵۰تایی نداریم. برآورد زیر صرفاً خطی از اجرای قبلی ۵۰تایی (بدون تکرار) به‌علاوه میانگین دو جزئیات موفق فعلی است؛ دریافت همه جزئیات، نبود محدودیت و خطا، یک Worker و ثابت‌ماندن سرعت فرض شده است. این برآورد مجوز یا وعدهٔ اجرای وسیع نیست.

| هدف | فقط کارت، دقیقه | کارت و جزئیات، دقیقه |
|---|---:|---:|
''' + '\n'.join(f"| {n} | {est[str(n)]['cards_only']/60:.1f} | {est[str(n)]['cards_plus_details']/60:.1f} |" for n in (1000,5000,30000)) + '''

Collector برای مرحله ۱۰۰۰/۵۰۰۰ همراه جزئیات تأیید نمی‌شود؛ ابتدا باید علت پاسخ جزئیات بدون محتوای قابل‌استخراج روشن و اجرای کنترل‌شده ۲۵۰تایی تکمیل شود. هیچ اجرای زنده دیگری در این مرحله انجام نشد.

[JSON کامل](./report.json) — [SQLite مستقل](./collector-test.sqlite3) — [لاگ اجرا](./live-run.log)
'''
(out / 'report.md').write_text(text, encoding='utf-8')
print(json.dumps(checks))
print(json.dumps(report['conditional_estimates']['seconds_by_target']))
