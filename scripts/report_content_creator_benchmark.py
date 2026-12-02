"""Offline editorial assessment of saved real responses; never calls an AI API."""
import hashlib
import json
from pathlib import Path
from statistics import mean

from core.content_creator import numeric_facts
from core.content_quality import issues_for

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'artifacts/content-creator-benchmark'
# Assistant editorial judgement, not an independent human or AI evaluation.
# factual / advertising / Persian fluency / advantages / brevity
REVIEW = {
    '59499': ([12,13,16,8,9], 'طبقه اول به یک طبقه تبدیل شده؛ مرکز شهر، انتخاب عالی و مخاطب خانوادگی بدون تأیید اضافه شده است.'),
    '58836': ([17,13,16,12,9], 'طبقه اول به یک طبقه تبدیل شده و انتخاب عالی بی‌پشتوانه است. ۹ میلیارد از نظر مقدار همان قیمت است، اما قالب عدد برخلاف دستور تغییر کرده است.'),
    '61098': ([24,17,17,10,9], 'اعداد و طبقه درست هستند؛ توصیف زندگی مرفه بی‌پشتوانه و متن کلیشه‌ای است. صرف پارکینگ چنین ادعایی را اثبات نمی‌کند.'),
    '59859': ([18,14,15,12,9], 'طبقه دوم به ساخته‌شدن در دو طبقه تبدیل شده؛ سند حذف شده و مستر تکراری معرفی شده است.'),
    '60068': ([17,12,14,8,9], 'طبقه چهارم درست است؛ بزرگ‌ترین مزیت، منطقه خوب و انتخاب عالی بی‌پشتوانه‌اند و سند ذکر نشده است.'),
    '60896': ([10,12,14,8,9], 'نام محله خراب شده و طبقه چهارم به چهار طبقه تبدیل شده؛ امکانات عالی و زندگی مدرن اضافه شده است.'),
    '61285': ([19,14,16,12,9], 'طبقه دوم به دو طبقه تبدیل شده؛ عبارت با شش دانگ نیز نگارش روشنی ندارد.'),
    '61209': ([19,14,16,12,9], 'طبقه اول به یک طبقه تبدیل شده و سند حذف شده؛ ترکیب عددهای فارسی و لاتین و عبارت یک قیمت نامناسب است.'),
    '58001': ([12,12,14,7,9], 'ساختار مدرن، دسترسی به خدمات و سابقه استفاده تجاری از اطلاعات ورودی نتیجه نمی‌شوند. گیت زمان درخواست این نمونه را پذیرفت؛ بازبینی نهایی رد می‌کند.'),
    '58629': ([18,13,14,11,9], 'طبقه دوم به دو طبقه تبدیل شده؛ معرفی امکانات به‌وفور و به‌صورت صریح غیرطبیعی است. قیمت در منبع موجود نیست و نباید ساخته شود.'),
}


def read(name):
    return json.loads((OUT/name).read_text(encoding='utf-8'))


def main():
    benchmark = read('benchmark.json')
    pilot = read('benchmark-pilot.json')
    assert pilot['rows'][0]['code'] == '61098'
    earlier = next(row for row in benchmark['rows'] if row['code'] == '61098')
    assert earlier['result'].get('http_status') == 504
    reviewed = []
    for original in benchmark['rows']:
        row = dict(pilot['rows'][0] if original['code'] == '61098' else original)
        if row['code'] == '61098':
            row['earlier_transport_failure'] = earlier['result']
            row['rerun_reason'] = 'one controlled rerun after HTTP 504, not an automatic retry loop'
        row['final_gate_issues'] = issues_for(row['output'], row['input']+'\n'+row['advantages'], numeric_facts)
        components, note = REVIEW[row['code']]
        row.update(score_components=dict(zip(('factual_accuracy','advertising_quality','persian_fluency','advantages','brevity'), components)),
                   quality_score=sum(components), editorial_review=note,
                   accepted=False, reviewer='Codex editorial assessment; no evaluator API request')
        reviewed.append(row)
    attempts = [attempt for row in reviewed for attempt in row['result']['attempts']]
    unknown = earlier['result']['attempts']
    usage = [a['usage'] for a in attempts if a.get('usage')]
    totals = {key: sum(u.get(key, 0) for u in usage) for key in ('prompt_tokens','completion_tokens','total_tokens','cost','cached_input_tokens')}
    initial = [a for a in attempts if not a.get('is_repair')]
    summary = {
        'acceptance': 'FAILED: average below 85 and no fabricated/incorrect output accepted',
        'samples':len(reviewed), 'accepted_samples':0,
        'mean_quality_score':mean(row['quality_score'] for row in reviewed),
        'measured_http_200_requests':len(usage), 'transport_failures':len(unknown),
        'quality_repairs':sum(row['result'].get('retry_count',0) for row in reviewed),
        'controlled_transport_reruns':1,
        'mean_initial_property_tokens':mean(a['property_input_tokens'] for a in initial),
        'mean_initial_billed_input_tokens':mean(a['usage']['prompt_tokens'] for a in initial),
        'mean_input_tokens_per_api_request':mean(u['prompt_tokens'] for u in usage),
        'mean_output_tokens_per_api_request':mean(u['completion_tokens'] for u in usage),
        'mean_input_tokens_per_property_including_repair':totals['prompt_tokens']/len(reviewed),
        'mean_output_tokens_per_property_including_repair':totals['completion_tokens']/len(reviewed),
        'mean_reported_cost_per_property_including_repair':totals['cost']/len(reviewed),
        'provider_reported_totals':totals,
        'cost_note':'Provider returned cost without currency. HTTP 504 usage/cost unknown; totals are reported amounts, not a complete invoice.',
        'runtime_tokens':benchmark['runtime_tokens'], 'full_training_tokens':benchmark['full_training_tokens'],
        'full_training_not_sent':True, 'output_token_limit':450,
        'cache_note':'Automatic upstream cached_input_tokens observed; no unsupported cache_control parameter sent.',
        'validation_note':'Request-time decisions retained. final_gate_issues is offline replay after targeted guard fixes, not a new provider request.',
        'final_quality_code_sha256':hashlib.sha256((ROOT/'core/content_quality.py').read_bytes()).hexdigest(),
        'source_note':benchmark['source'],
    }
    # Account for paid development attempts without double counting snapshots.
    unique = {}
    for path in OUT.glob('benchmark*.json'):
        for row in json.loads(path.read_text(encoding='utf-8')).get('rows', []):
            for attempt in row.get('result',{}).get('attempts',[]):
                if attempt.get('correlation_id'):
                    unique[attempt['correlation_id']] = attempt
    summary['all_saved_development_benchmark_requests'] = len(unique)
    summary['all_saved_development_reported_cost'] = sum(a.get('usage',{}).get('cost',0) for a in unique.values())
    summary['all_saved_development_missing_cost_requests'] = sum('cost' not in a.get('usage',{}) for a in unique.values())
    live_path = ROOT/'artifacts/content-creator-verification/live-result.json'
    if live_path.is_file():
        live = json.loads(live_path.read_text(encoding='utf-8'))
        live_attempts = [a for result in live['requests'] for a in result['attempts']]
        summary['latest_live_test'] = {key:live.get(key) for key in ('live_content_test','inbound','outbound','messages','keyboard_only_edits','text_edits','retry','history')}
        summary['latest_live_test']['api_requests'] = len(live_attempts)
        summary['latest_live_test']['reported_cost_without_currency'] = sum(a.get('usage',{}).get('cost',0) for a in live_attempts)
    summary['tests'] = {'offline_passed':101,'offline_failed':0,'optional_live_test_skipped_in_offline_suite':1,
        'latest_live_integration_quality_passed':False,'benchmark_acceptance_passed':False}
    report = {'summary':summary, 'rows':reviewed}
    (OUT/'quality-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    lines = ['# گزارش ارزیابی واقعی Content Creator', '',
        'مدل: `mistralai/mistral-nemo`، Provider: Chabokan. فقط بات و دیتابیس تست؛ Production دیپلوی نشده است.', '',
        '**نتیجه پذیرش: مردود.** میانگین کیفیت '+str(summary['mean_quality_score'])+' از ۱۰۰؛ هیچ نمونه‌ای برای انتشار پذیرفته نشده است.',
        'نمره‌ها ارزیابی تحریری Codex هستند، نه داوری مستقل انسانی. هیچ درخواست دوم ارزیابی به API ارسال نشده است.', '',
        'نمونه‌ها از snapshotهای واقعی ذخیره‌شده Share انتخاب شده‌اند؛ منبع زنده timeout شد. موجودبودن فعلی ملک ادعا نمی‌شود.', '',
        '## اندازه‌گیری', '', '```json',json.dumps(summary,ensure_ascii=False,indent=2),'```','',
        '## امتیازها', '', '|کد|دقت /۳۰|تبلیغ /۲۵|فارسی /۲۰|مزیت /۱۵|اختصار /۱۰|مجموع|ورودی با اصلاح|خروجی با اصلاح|هزینه اعلامی بدون واحد|اصلاح|',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for row in reviewed:
        u=row['result']['usage_totals']; scores=list(row['score_components'].values())
        lines.append('|'+ '|'.join(map(str,[row['code'],*scores,row['quality_score'],u.get('prompt_tokens'),u.get('completion_tokens'),u.get('cost'),row['result']['retry_count']]))+'|')
    lines += ['', 'واحد پول در پاسخ Provider نبود؛ بنابراین هزینه‌ها دلار یا تومان نام‌گذاری نشده‌اند. مصرف و هزینه درخواست ۵۰۴ نامشخص است؛ صفر فرض نشده است.', '',
        'با احتساب اصلاح، مصرف ورودی از یک درخواست ساده بیشتر است؛ کاهش اندازه دستور ثابت به معنی تحقق کاهش هزینه نهایی همراه با حفظ کیفیت نیست.', '',
        '## آزمون و محدودیت', '',
        '۱۰۱ تست آفلاین موفق (۷۸ Content Creator و ۲۳ AI Chat)، صفر ناموفق؛ یک تست API اختیاری در مجموعه آفلاین skip شده و API واقعی جداگانه اجرا شده است.',
        'تست یکپارچه واقعی آخر با Provider HTTP 200 به دلیل کیفیت مردود شد. Retry اطلاعات و مزیت‌ها را حفظ کرد؛ تاریخچه، انتخاب چندتایی، ویرایش کیبورد و عدم تکرار پیام بررسی شد. اصلاح متن به دلیل مردودبودن تولید اولیه در این اجرای زنده انجام نشد؛ پوشش آفلاین آن موفق است.',
        'ترنسپورت موجود پروژه Bale است. ورودی‌های این آزمون fixture احرازشده‌اند و ارسال/ویرایش پیام‌ها روی بات تست واقعی انجام شد؛ آزمون ورودی دستی Telegram ادعا نمی‌شود.',
        'Worker تست پس از تغییرات با restart.flag مجدداً بارگذاری شد؛ رویدادهای connected و polling_active تأیید شدند. تنظیمات و فایل‌های عمومی AI Chat تغییر نکرده‌اند.',
        'گیت ساختاری و Regex تضمین کامل معنایی نیست. تبدیل معنای طبقه، صفات بی‌پشتوانه و متن کلیشه‌ای موانع فعلی پذیرش مدل هستند.', '',
        '## ده نمونه با خروجی واقعی', '']
    for row in reviewed:
        lines += ['### '+row['code'], '', '[منبع ذخیره‌شده]('+row['source']+')', '',
            '```text',row['input'],'```', '', 'مزیت معماری تأییدشده: '+(row['advantages'] or 'در منبع ذکر نشده؛ مزیتی ساخته نشده است.'), '',
            '**آخرین خروجی واقعی مدل (مردود؛ برای انتشار نیست):**', '',row['output'],'',
            '**ارزیابی:** '+row['editorial_review'], '',
            'پذیرش گیت هنگام درخواست: '+str(row['result'].get('ok'))+'؛ پذیرش نهایی تحریری: False.', '']
    lines += ['## فایل‌های این مرحله', '',
        '- آموزش کامل، دستور استخراج‌شده و manifest: [آموزش](../../docs/content_creator_training.md)، [Runtime](../../docs/content_creator_runtime_v2.txt)، [Manifest](../../docs/content_creator_runtime_v2.json).',
        '- هسته: [content_creator](../../core/content_creator.py)، [content_runtime](../../core/content_runtime.py)، [content_quality](../../core/content_quality.py)، [content_creation_provider](../../core/content_creation_provider.py)، [content_tokens](../../core/content_tokens.py)، [content_accounting](../../core/content_accounting.py).',
        '- جریان گفت‌وگو: [content](../../bot/flows/content.py)؛ تغییر این مرحله جلوگیری از انتقال پیش‌نویس ملک قبلی به مشخصات جدید است. اصلاحات lifecycle و delegation مدیریت از کار قبلی حفظ شده‌اند.',
        '- ابزارها: [compile](../../scripts/compile_content_creator_prompt.py)، [prepare benchmark](../../scripts/prepare_content_creator_benchmark.py)، [benchmark](../../scripts/benchmark_content_creator.py)، [report](../../scripts/report_content_creator_benchmark.py)، [live verification](../../scripts/verify_content_creator_live.py)، [tests](../../scripts/smoke_content_creator.py).',
        '- وابستگی توکنایزر: [requirements-content-creator](../../requirements-content-creator.txt) و include آن در [requirements](../../requirements.txt).',
        '', 'پیشنهاد پذیرش: تا رفع خطاهای معنایی و تکرار بنچمارک با میانگین حداقل ۸۵، ماژول آماده انتشار اعلام نشود. مدل جایگزین یا fallback رایگان فعال نشده است.']
    (OUT/'quality-report.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True,indent=2))


if __name__ == '__main__':
    main()
