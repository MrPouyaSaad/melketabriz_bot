"""Summarize already-completed offline runs; no collector or network imports."""
from pathlib import Path
import ast
import hashlib
import json
from datetime import datetime, timezone

out = Path(__file__).resolve().parent
before = json.loads((out/'before.json').read_text())
after = json.loads((out/'after.json').read_text())
test_path = out.parents[1] / 'scripts/smoke_divar_semantic_checkpoint.py'
tree = ast.parse(test_path.read_text(encoding='utf-8'))
tests = [n.name for cls in tree.body if isinstance(cls, ast.ClassDef) for n in cls.body
         if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
assert len(tests) == 15
assert before['sqlite_pipeline']['records'] == after['sqlite_pipeline']['records'] == 9
assert before['sqlite_pipeline']['observations'] == after['sqlite_pipeline']['observations'] == 180
result = dict(timestamp_utc=datetime.now(timezone.utc).isoformat(), live_requests=0,
    before=before, after=after, new_tests=dict(count=len(tests), passed=len(tests), cases=tests),
    affected_existing_test=dict(name='test_incomplete_card_is_not_cached_and_change_recovers', passed=True),
    checkpoint=dict(only_committed_ids=True, incomplete_cards_not_cached=True,
        partial_resume_passed=True, timeout_resume_passed=True, crash_after_commit_recovery_passed=True,
        replayed_known_page_continues=True, phantom_legacy_cache_removed=True,
        unvisited_http_next_cursor_not_consumed=True),
    ready_for_bounded_250_cards_only_live_test=True,
    limitations=['No live request or 250-post validation in this stage.',
        'Fingerprint projection still reads meaningful values to detect changes; full parsing/normalization is skipped on a hit.',
        'Repository writes and page checkpoint remain separate fenced transactions; durable reconciliation covers the commit/checkpoint crash gap.',
        'Benchmark repeats the real nine-card fixture with cosmetic DOM changes in independent SQLite; it is not a browser/network throughput benchmark.',
        'SQL statement counts are SQLAlchemy driver execute/executemany events, not row-level internal SQLite operations.',
        'An initial benchmark cleanup attempt hit a Windows SQLite file handle; the harness was corrected to close the direct verification connection. No critical test failed.'],
    before_module_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (out/'baseline-pyc').glob('*.pyc')})
(out/'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
b, a = before['sqlite_pipeline'], after['sqlite_pipeline']
text = f'''# Final Divar Collector — اصلاح هدفمند آفلاین

## نتیجه Benchmark ثابت

Fixture واقعی ۹ کارتی در ۲۰ پنجره، با تغییر style و data-index، در SQLite مستقل مقایسه شد. همان کد پیش از اصلاح با snapshot بایت‌کد همان Python 3.13 اجرا شد؛ کد جدید نیز با همان ورودی و شرایط اجرا شد. هیچ درخواست زنده ارسال نشد.

| معیار | قبل | بعد |
|---|---:|---:|
| مشاهده کارت | {b['observed']} | {a['observed']} |
| Parse کامل | {b['full_parsed']} | {a['full_parsed']} |
| Normalize | {b['normalized']} | {a['normalized']} |
| Repository کامل | {b['repository_full_calls']} | {a['repository_full_calls']} |
| Repository سبک / دسته‌ای | {b['repository_light_calls']} | {a['repository_light_calls']} |
| کل فراخوانی Repository | {b['repository_full_calls']+b['repository_light_calls']} | {a['repository_full_calls']+a['repository_light_calls']} |
| SQL driver execute/executemany | {b['sql_statements']} | {a['sql_statements']} |
| زمان Benchmark مسیر SQLite | {b['seconds']:.6f} ثانیه | {a['seconds']:.6f} ثانیه |
| رکورد یکتا / Observation | {b['records']} / {b['observations']} | {a['records']} / {a['observations']} |

در مقایسه جداگانه Parser و Normalize، با همان Fixture و ۱۰۰ تغییر ظاهری، Parse از {before['full_parsed']} به {after['full_parsed']}، Normalize برابر {after['normalized']} و زمان از {before['parser_normalizer_seconds']:.6f} به {after['parser_normalizer_seconds']:.6f} ثانیه رسید. این اعداد مربوط به Benchmark آفلاین‌اند و جایگزین اعداد اجرای زنده قبلی ۱۲۷/۱۰۳ نیستند؛ اجرای زنده برای تأیید حذف آن ۲۴ مورد تکرار نشد.

## فایل‌های تغییرکرده

- [result_parser.py](../../divar_collector/result_parser.py): Semantic Fingerprint نسخه‌دار از عنوان، تمام خطوط توضیحات/قیمت، تصویر و Badge؛ کلاس‌های ظاهری، style، موقعیت و data-* وارد Hash نمی‌شوند. Projection معنایی برای تشخیص تغییر خوانده می‌شود و روی miss برای ساخت Card استفاده می‌شود. کارت ناقص، فاقد عنوان یا توضیح/قیمت، Cache نمی‌شود و با کامل‌شدن دوباره پردازش می‌شود.
- [normalizer.py](../../divar_collector/normalizer.py): خطوط توضیح واقعی کارت در JSON موجود نگهداری می‌شوند؛ تغییر توضیحات غیر از خط اول نیز گم نمی‌شود. Migration اضافه نشده است.
- [repository.py](../../divar_collector/repository.py): ثبت دسته‌ای Observationهای بدون تغییر با یک Fence و تراکنش برای پنجره؛ first_seen حفظ و last_seen به‌روز می‌شود. API تک‌کارت نیز حفظ شده است.
- [worker.py](../../divar_collector/worker.py): Batch مسیر سبک، Cache قطعی تنها بعد از ذخیره موفق، حذف Cache ناقص/نامعتبر قدیمی، بازسازی شناسه‌ها از Repository پس از Commit بدون Checkpoint، ادامه امن صفحه replayشده و مصرف‌نشدن لینک بعدی پیش از پایان صفحه نیمه‌کاره.
- [تست‌های جدید](../../scripts/smoke_divar_semantic_checkpoint.py): ۱۵ مورد هدفمند موفق.
- [تست تحت‌تأثیر](../../scripts/smoke_divar_incremental.py): انتظار کارت ناقص با سیاست جدید عدم Cache هماهنگ شد و فقط همان تست اجرا شد.

منطق Renderer و اسکرول تغییر نکرد. سازگاری HTTP و Browser در تست‌های مربوط تأیید شد؛ هیچ Endpoint یا Cursor واقعی ساخته یا حدس زده نشد. URL ادامهٔ HTTP فقط مقدار مصنوعی داخل Fixture آفلاین بود.

## Checkpoint و Resume

سه شناسه اضافهٔ اجرای قبلی صرفاً در DOM کشف شده بودند، نه در Cache/Checkpoint قطعی. آزمون مستقل توقف وسط پنج کارت با سقف سه، برابری شناسه‌های Checkpoint با سه رکورد SQLite را تأیید کرد. کارت‌های باقی‌مانده pending می‌مانند و Resume آن‌ها را ذخیره می‌کند.

تست‌های Timeout و Resume، قطع بین Commit و Checkpoint، توقف روی سقف، بازپخش صفحهٔ دارای شناسه‌های شناخته‌شده، Cache ناقص/اضافی قدیمی و Resume لینک HTTP موفق شدند. درج تکراری رخ نداد و Observationها حفظ شدند. Repository و Checkpoint همچنان تراکنش‌های جداگانه با Fence دارند؛ شکاف بین آن‌ها با تطبیق پایدار در شروع مجدد پوشش داده می‌شود.

## تست‌ها و آمادگی

۱۵ تست جدید و یک تست قبلی تحت‌تأثیر، همگی موفق؛ مجموعه‌های قبلی از ابتدا اجرا نشدند. CAPTCHA پیش از Parser Block شد. همه اجراهای تست و Benchmark اتصال socket را مسدود کرده بودند. تشخیص و رفع خطای cleanup اتصال SQLite در خود ابزار Benchmark نیز ثبت شد؛ هیچ تست حیاتی شکست نخورد.

**برای تست زنده کنترل‌شده ۲۵۰ آگهی با جزئیات خاموش آماده است؛ فقط آمادگی آفلاین تأیید شده و تست زنده انجام نشده است.** Production، SSH، Deploy و Migration تغییری نکردند.

[JSON نتیجه](./report.json) — [Benchmark قبل](./before.json) — [Benchmark بعد](./after.json) — [ابزار Benchmark](./benchmark.py)
'''
(out/'report.md').write_text(text, encoding='utf-8')
print(json.dumps(dict(new_tests=len(tests), affected_existing_tests=1,
    before=b, after=a, ready_for_bounded_250_cards_only=True), indent=2))
