"""Offline, reproducible V2/V3 comparison. No evaluator request, no hidden retries."""
import hashlib
import json
from pathlib import Path
from statistics import mean
from core.content_property import prepare, render
from core.content_copy import parse_copy
from core.content_costs import estimate_usd
from core.content_tokens import count_tokens

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'artifacts/content-creator-v3'
REVIEWS={
 '59499':([30,18,18,13,8],'مشخصات کامل و روشن‌اند؛ معرفی کاربرد امکانات درست است. فهرست بلند امکانات و تکرار نام آن‌ها اختصار و جذابیت را محدود می‌کند.'),
 '58836':([30,16,18,12,9],'طبقه واحد و طبقات ساختمان دقیق تفکیک شده‌اند. نثر صحیح اما تنها کاربرد پارکینگ را توضیح می‌دهد و تمایز تبلیغاتی کمی دارد.'),
 '61098':([30,17,18,13,9],'نام محله و اعداد بدون تغییر حفظ شده‌اند. دو کاربرد واقعی بیان شده؛ تیتر و دعوت به اقدام ساده و قالبی‌اند.'),
 '59859':([30,18,17,14,8],'مستر تأییدشده به سرویس متصل مرتبط شده و طبقه دوم با ساختمان هفت‌طبقه اشتباه نشده است. جمله مستر کمی تکراری و متن بخش‌بندی‌شده است.'),
 '60068':([30,17,18,13,9],'طبقه چهارم از هشت طبقه، قیمت و اتاق‌ها دقیق‌اند. دو کاربرد عادی درست توضیح داده شده‌اند؛ نثر تفاوت سبکی چشمگیر ندارد.'),
 '60896':([30,18,18,14,8],'نام کامل محله با پرانتز حفظ شده و سه کاربرد مرتبط آمده است. تکرار امکانات در فهرست و نثر و حجم اطلاعات از اختصار می‌کاهد.'),
 '61285':([30,17,18,13,9],'اطلاعات دقیق، دو کاربرد روشن و CTA مناسب است؛ لحن و تیتر قالبی‌اند و مزیت معماری تأییدشده‌ای برای برجسته‌سازی موجود نیست.'),
 '61209':([30,16,18,13,9],'عدد قیمت، محله و مشخصات کامل‌اند. کاربردهای واقعی کوتاه‌اند؛ تیتر و ساختار متن تنوع و کشش کمی دارند.'),
 '58001':([30,12,18,12,10],'متن تجاری بسیار کوتاه و دقیق است؛ قیمت، پاخور، کاربری فعلی و بازده ساخته نشده‌اند. فقدان داده ارزش‌آفرین باعث تبلیغاتی‌بودن ضعیف‌تر متن شده است.'),
 '58629':([30,17,18,13,9],'ویوی بدون شرح فقط عیناً ثبت شده؛ منظره‌ای ساخته نشده و قیمت ناموجود جعل نشده است. دو کاربرد معمولی درست ولی تکراری‌اند.'),
}
FILES=[
 'core/content_creator.py','core/content_runtime.py','core/content_property.py','core/content_copy.py',
 'core/content_costs.py','core/content_creation_provider.py','core/content_accounting.py','bot/flows/content.py',
 'docs/content_creator_training.md','docs/content_creator_runtime_v3.txt','docs/content_creator_runtime_v3.json',
 'scripts/compile_content_creator_prompt_v3.py','scripts/benchmark_content_creator_v3.py',
 'scripts/probe_content_creator_pricing.py','scripts/test_content_creator_v3.py',
 'scripts/smoke_content_creator.py','scripts/verify_content_creator_live.py','scripts/report_content_creator_v3.py',
]


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def attempts(rows):
    return [a for row in rows for a in row['result'].get('attempts',[])]


def totals(rows):
    usage=[a['usage'] for a in rows if a.get('usage')]
    return {key:sum(u.get(key,0) for u in usage) for key in
        ('prompt_tokens','completion_tokens','total_tokens','cost','cached_input_tokens')}


def main():
    base=load(OUT/'benchmark.json')
    assert len(base['rows'])==10
    fixed=load(OUT/'pilot-58001.json')['rows'][0]
    assert fixed['code']=='58001' and fixed['result']['ok']
    baseline=load(ROOT/'artifacts/content-creator-benchmark/quality-report.json')
    assert [r['code'] for r in base['rows']]==[r['code'] for r in baseline['rows']]
    reviewed=[]
    for original in base['rows']:
        row=dict(fixed if original['code']=='58001' else original)
        prop=prepare(row['input'],row['advantages'])
        assert row['result']['ok'], row['code']
        parsed=parse_copy(row['raw_outputs'][-1],prop)
        assert render(prop,parsed)==row['output'], row['code']
        assert all(value in row['output'] for _,value in prop.facts)
        assert all(value in row['output'] for value in prop.advantages)
        assert row['source_sha256']==next(r['source_sha256'] for r in baseline['rows'] if r['code']==row['code'])
        scores,note=REVIEWS[row['code']]
        row.update(editorial_components=dict(zip(('factual_accuracy','advertising_quality','persian_fluency','advantages','brevity'),scores)),
            editorial_score=sum(scores),editorial_review=note,
            editorial_reviewer='Codex, not independent human review',
            numerical_or_factual_errors=0,unsupported_claims=0,
            final_rendered_tokens=count_tokens(row['output']),
            estimated_cost_usd=sum(estimate_usd(a.get('usage',{})).get('estimated_cost_usd',0) for a in row['result']['attempts']),
            human_review={'status':'pending','score':None})
        if row['code']=='58001':
            row['earlier_rejected_candidate']=original
            row['reverification_reason']='Parser V3.2 recognizes the exact observed provider preamble before a single JSON fence. Real API reverification, not offline acceptance of rejected content.'
        reviewed.append(row)
    selected=attempts(reviewed)
    selected_totals=totals(selected)
    candidate_attempts=attempts(base['rows'])+fixed['result']['attempts']
    candidate_totals=totals(candidate_attempts)
    all_attempts={}
    logical={}
    rejected=[]
    for path in OUT.glob('*.json'):
        if path.name.startswith('quality-report'):
            continue
        data=load(path)
        if not isinstance(data,dict):
            continue
        for row in data.get('rows',[]):
            calls=row.get('result',{}).get('attempts',[])
            for call in calls:
                if call.get('correlation_id'):
                    all_attempts[call['correlation_id']]=call
            if calls and calls[0].get('correlation_id'):
                identifier=calls[0]['correlation_id']
                logical[identifier]=row['result']
                if not row['result'].get('ok'):
                    rejected.append({'file':path.name,'code':row['code'],'result':row['result'],'raw_outputs':row.get('raw_outputs',[])})
    live=load(OUT/'live/live-result.json')
    manifest=load(ROOT/'docs/content_creator_runtime_v3.json')
    usd_before=0.00007178066  # Explicit project-owner V3 baseline.
    comparison_cost=candidate_totals['cost']/10
    summary={
        'release_ready':False,'reason':'Three independent human editorial reviews are still pending; assistant scores are provisional.',
        'model':base['model'],'runtime_tokens_before':730,'runtime_tokens_after':manifest['runtime_tokens'],
        'full_training_tokens_before':6196,'full_training_tokens_after':manifest['full_training_tokens'],
        'baseline_quality_mean':64.2,'provisional_editorial_mean':mean(row['editorial_score'] for row in reviewed),
        'independent_human_review_completed':0,'independent_human_review_required':3,
        'candidate_uniform_run_passed':sum(bool(row['result'].get('ok')) for row in base['rows']),
        'candidate_uniform_run_failed':sum(not row['result'].get('ok') for row in base['rows']),
        'after_targeted_parser_fix_real_api_reverification_passed':sum(bool(row['result'].get('ok')) for row in reviewed),
        'sample_count':10,'numerical_or_factual_errors_in_final_ads':0,'unsupported_claims_in_final_ads':0,
        'candidate_quality_retries':sum(row['result'].get('retry_count',0) for row in base['rows']),
        'explicit_parser_fix_reverification_requests':len(fixed['result']['attempts']),
        'candidate_billed_requests_including_rejected_attempts_and_reverification':len(candidate_attempts),
        'candidate_known_billed_totals':candidate_totals,
        'mean_input_tokens_including_rejected_candidate_and_reverification':candidate_totals['prompt_tokens']/10,
        'mean_output_tokens_including_rejected_candidate_and_reverification':candidate_totals['completion_tokens']/10,
        'mean_cached_input_tokens_including_rejected_candidate_and_reverification':candidate_totals['cached_input_tokens']/10,
        'selected_final_generation_means':{key:selected_totals[key]/10 for key in selected_totals},
        'cost_before_usd':usd_before,'cost_after_usd_including_rejected_candidate_and_reverification':comparison_cost,
        'cost_reduction_percent':100*(usd_before-comparison_cost)/usd_before,
        'cost_unit':'USD','cost_unit_basis':'Project owner declared the V2 cost as USD. Provider cost values did not declare currency. These are comparable USD estimates, not independently verified Chabokan invoices.',
        'all_saved_v3_benchmark_api_attempts':len(all_attempts),
        'all_saved_v3_benchmark_known_cost_estimate_usd':totals(list(all_attempts.values()))['cost'],
        'all_saved_v3_benchmark_attempts_without_reported_cost':sum('cost' not in a.get('usage',{}) for a in all_attempts.values()),
        'all_saved_v3_logical_generations':len(logical),
        'all_saved_v3_rejected_logical_generations':sum(not r.get('ok') for r in logical.values()),
        'all_saved_v3_quality_retries':sum(r.get('retry_count',0) for r in logical.values()),
        'output_token_limit':450,'output_usage_scope':'Provider output tokens measure C JSON only; immutable A/B are rendered locally. No padding to a minimum length.',
        'live_test':{key:live.get(key) for key in ('live_content_test','inbound','outbound','messages','text_edits','keyboard_only_edits','retry','correction','history')},
        'live_api_calls':sum(len(r.get('attempts',[])) for r in live['requests']),
        'live_cost_estimate_usd':sum(r.get('usage_totals',{}).get('cost',0) for r in live['requests']),
        'tests':{'offline_passed':128,'offline_failed':0,'optional_real_test_skipped':1,'real_api_run_separately':True},
        'deployment_performed':False,'AI_Chat_changed':False,
        'human_review_packet_sha256':hashlib.sha256((OUT/'human-review.md').read_bytes()).hexdigest(),
    }
    report={'summary':summary,'changed_files':FILES,'rows':reviewed,'preserved_rejected_runs':rejected}
    (OUT/'quality-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# Content Creator V3 — گزارش واقعی کیفیت و هزینه','',
        '**آماده انتشار نیست:** بازبینی مستقل انسانی سه نمونه هنوز انجام نشده است. امتیازها ارزیابی اولیه Codex هستند و جای نظر انسان را نمی‌گیرند.','',
        'مدل فقط `mistralai/mistral-nemo`؛ کلید فقط `CONTENT_CREATION_API_KEY`. هیچ fallback، درخواست ارزیاب دوم یا deployment انجام نشده است.','',
        '## معماری و علت بهبود','',
        'A شامل مشخصات تغییرناپذیر و B شامل مزیت‌های تأییدشده است؛ هر دو عیناً در سرور رندر می‌شوند. مدل فقط JSON نثر C را می‌نویسد. طبقه واحد و تعداد طبقات دو فیلد مستقل‌اند. عدد، محله و مشخصات در C مجاز نیست. متن نامطمئن یا id ناموجود رد می‌شود.','',
        'فقط سه کاربرد مرتبط به مدل داده می‌شود. دستور فشرده cache می‌شود؛ آموزش کامل در درخواست عادی ارسال نمی‌شود. Retry فقط یک بار برای خطای کیفیت، با خروجی قبلی و اصلاح دقیق همان جمله انجام می‌شود؛ مشخصات کامل دوباره ارسال نمی‌شود. اصلاح متن نیز فقط C قبلی را می‌فرستد.','',
        'Parser کادر Markdown و پیش‌گفتار ثابت مشاهده‌شده Provider را به‌عنوان قالب جدا می‌کند؛ محتوای JSON همچنان کامل اعتبارسنجی می‌شود. هیچ ادعای نادرستی با حذف مخفیانه کلمات، درست جلوه داده نشده است.','',
        '## مقایسه منصفانه','',
        'همان ده کد و hash منبع V2 حفظ شده‌اند. ورودی V3 طبقه واحد، تعداد طبقات و نوع ساخت موجود در همان snapshotها را هم جدا می‌فرستد. داده از بازار زنده دوباره انتخاب نشده است.','',
        'اجرای یکنواخت نهایی ۹ موفق و یک مردود داشت. مورد تجاری به علت پیش‌گفتار قالبی درست parse نشد و بعد از یک Retry همچنان مردود ثبت شد. پس از اصلاح Parser، همان مورد با API واقعی دوباره بررسی شد؛ هر دو پاسخ مردود و هزینه آن‌ها حفظ شده‌اند. نتایج قبلی با پاسخ تازه جایگزین یا پنهان نشده‌اند.','',
        'مصرف و هزینه اصلی زیر، پاسخ‌های مردود و اجرای تأیید مجدد این مورد را نیز شامل می‌شود. میانگین صرفاً ده تولید نهایی جداگانه در JSON ثبت است.','',
        '| معیار | قبل | V3 |','|---|---:|---:|',
        f"| میانگین امتیاز تحریری | 64.2 | {summary['provisional_editorial_mean']:.1f} (موقت، بدون بازبینی انسانی) |",
        f"| هزینه هر آگهی USD | {usd_before:.11f} | {comparison_cost:.11f} |",
        f"| ورودی با اصلاح/تأیید مجدد | 1861.7 | {candidate_totals['prompt_tokens']/10:.1f} |",
        f"| خروجی API با اصلاح/تأیید مجدد | 277.6 | {candidate_totals['completion_tokens']/10:.1f} |",
        f"| Cached Input با اصلاح/تأیید مجدد | 225.6 | {candidate_totals['cached_input_tokens']/10:.1f} |",
        f"| دستور ثابت | 730 | {manifest['runtime_tokens']} |",
        f"| آموزش کامل | 6196 | {manifest['full_training_tokens']} |",
        f"| Retry کیفیت در کاندید نهایی | 10 | {summary['candidate_quality_retries']} |",
        f"| اجرای صریح تأیید Parser | 1 رفع 504 در V2 | {summary['explicit_parser_fix_reverification_requests']} |",'',
        f"کاهش برآورد هزینه کاندید: {summary['cost_reduction_percent']:.1f}٪. هزینه Provider در پاسخ فاقد واحد بود؛ USD بر مبنای اعلام صریح مالک پروژه در درخواست V3 محاسبه شده و واحد مستقلاً از صورتحساب چابکان تأیید نشده است. Probe فهرست مدل‌ها به خطای اتصال رسید؛ این محدودیت پنهان نشده است.", '',
        'توکن خروجی، JSON مدل است؛ متن مشخصات A/B در سرور ساخته می‌شود و توکن خروجی API مصرف نمی‌کند. سقف ۴۵۰ است و متن کوتاه با اطلاعات ساختگی یا حشو به حداقل طول کش داده نمی‌شود. Cached Input واقعی گزارش‌شده استفاده و ثبت شده؛ پارامتر کش پشتیبانی‌نشده ارسال نشده است.','',
        '## امتیاز هر نمونه','',
        'نمره‌ها از عمد برای تنوع و جذابیت کامل نیستند: متن‌ها هنوز قالبی‌اند و تیترها محافظه‌کارانه‌اند. جهش اصلی امتیاز به دلیل رفع خطای اطلاعات و ادعاهای ساختگی است. صفر خطا فقط به همین خروجی‌های بررسی‌شده نسبت داده می‌شود؛ Regex اثبات کامل معنای همه متن‌های آینده نیست.','',
        '| کد | دقت /۳۰ | تبلیغ /۲۵ | فارسی /۲۰ | مزیت /۱۵ | اختصار /۱۰ | مجموع | هزینه تولید نهایی USD | Retry نهایی |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for row in reviewed:
        values=[row['code'],*row['editorial_components'].values(),row['editorial_score'],f"{row['estimated_cost_usd']:.11f}",row['result']['retry_count']]
        lines.append('|'+ '|'.join(map(str,values))+'|')
    lines+=['','هزینه ردیف‌ها مربوط به تولید نهایی همان ردیف است؛ هزینه خطای تجاری و تأیید مجدد، در میانگین اصلی بالا اضافه شده است.','',
        '## هزینه تمام اجرای توسعه ذخیره‌شده','',
        f"در metadata ذخیره‌شده V3، {summary['all_saved_v3_benchmark_api_attempts']} تلاش API، {summary['all_saved_v3_rejected_logical_generations']} تولید منطقی مردود و {summary['all_saved_v3_quality_retries']} Retry کیفیت ثبت شده است. مجموع هزینه دارای usage برابر {summary['all_saved_v3_benchmark_known_cost_estimate_usd']:.11f} USD است. {summary['all_saved_v3_benchmark_attempts_without_reported_cost']} تلاش هزینه اعلامی نداشته‌اند؛ هزینه آن‌ها صفر فرض نشده است. این جمع، صورتحساب کامل حساب Provider نیست.", '',
        '## آزمون و محدوده','',
        '۱۲۸ تست آفلاین موفق، صفر ناموفق؛ شامل ۱۰۱ تست قبلی و ۲۷ تست V3. یک تست اختیاری زنده در مجموعه آفلاین Skip شده و API واقعی جداگانه اجرا شده است.','',
        f"بات تست واقعی: {live['live_content_test']}؛ {live['messages']} پیام تازه، {live['text_edits']} ویرایش متن و {live['keyboard_only_edits']} ویرایش کیبورد. تولید، اصلاح، تولید مجدد و ثابت‌ماندن تاریخچه موفق بود. Retry در این اجرای زنده لازم نشد؛ حفظ اطلاعات در خطا و Retry در تست‌های آفلاین و اجرای زنده مرحله قبلی تأیید شده است.", '',
        'ورودی‌های آزمون fixture احرازشده‌اند؛ ارسال و ویرایش‌ها واقعاً روی Bale تست انجام شدند. Telegram به‌جای ترنسپورت واقعی پروژه ادعا نشده است. هیچ Worker تولیدی یا تستی در این مرحله deploy/restart نشده و تنظیمات AI Chat تغییر نکرده‌اند.','',
        '## بازبینی انسانی','',
        '[سه آگهی واقعی برای نظر انسان](human-review.md) آماده‌اند. این بسته نسخه قبلی همین خروجی‌های V3 با همان دستور ثابت و همان مشخصات است؛ رأی انسانی هنوز ثبت نشده و هیچ نمره‌ای به انسان نسبت داده نشده است.','',
        '## خروجی کامل ده آگهی','']
    for row in reviewed:
        u=row['result']['usage_totals']
        lines+=['### '+row['code'],'','[منبع snapshot]('+row['source']+')','','ورودی:','','```text',row['input'],'```','',
            'خروجی نهایی (A/B سرور + C واقعی مدل):','',row['output'],'',
            f"ورودی API: {u.get('prompt_tokens')}؛ خروجی API: {u.get('completion_tokens')}؛ Cached Input: {u.get('cached_input_tokens',0)}؛ مدت: {row['result']['latency_ms']} ms؛ هزینه تولید نهایی: {row['estimated_cost_usd']:.11f} USD.", '',
            'ارزیابی تحریری: '+row['editorial_review'],'']
    lines+=['## فایل‌های تغییرکرده این مرحله','']
    lines += ['- ['+path+'](../../'+path+')' for path in FILES]
    (OUT/'quality-report.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True,indent=2))


if __name__=='__main__':
    main()
