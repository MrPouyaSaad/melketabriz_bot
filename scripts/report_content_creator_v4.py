"""Reproduce V4 evidence without another evaluator call or changing old scores."""
import hashlib
import html
import json
from pathlib import Path
from statistics import mean
from core.content_copy import parse_copy
from core.content_property import prepare,render
from core.content_style import eligible_examples,validate_style,is_obvious
from core.content_costs import estimate_usd

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'artifacts/content-creator-v4'
KEYS=('factual_accuracy','advertising_quality','persian_fluency','advantages','brevity')
# Same 30/25/20/15/10 rubric. Editorial judgement by Codex, never human scores.
REVIEWS={
 '59499':([30,18,18,13,9],'بازسازی در تیتر مشخص است؛ تعریف تکراری امکانات حذف شده است. فهرست بلند امکانات همچنان ریتم متن را محدود می‌کند.'),
 '58836':([30,16,18,12,10],'کوتاه‌تر و فاقد تعریف پارکینگ است؛ مزیت متمایز تازه‌ای در منبع وجود ندارد و جذابیت تبلیغاتی هنوز متوسط است.'),
 '61098':([30,18,18,13,9],'کاربرد آسانسور به طبقهٔ پنجم مرتبط شده است؛ عبارت بدون خستگی در تلاش قبلی رد شد. جملهٔ پذیرفته‌شده هنوز ساده است.'),
 '59859':([30,19,18,14,8],'مستر به ترجیح حریم شخصی پیوند خورده؛ تعریف سرویس متصل حذف شده است. عبارت از دلایل توجه کمی غیرمستقیم است و می‌تواند روان‌تر شود.'),
 '60068':([30,18,18,13,9],'طبقهٔ چهارم و ساختمان هشت‌طبقه روشن‌اند؛ ارزش زمینه‌دار آسانسور بهتر از تعریف آن است. تیتر همچنان ساده است.'),
 '60896':([30,18,18,14,9],'نام کامل محله حفظ و توضیحات بدیهی پارکینگ و انباری حذف شده‌اند؛ جملهٔ آسانسور با دو نمونهٔ دیگر یکسان است.'),
 '61285':([30,17,18,12,10],'معرفی کوتاه و خواناتر است؛ امکانات کامل‌اند. زاویهٔ تبلیغاتی متمایز و تأییدشده‌ای موجود نیست.'),
 '61209':([30,16,18,13,10],'قیمت کامل و متن فشرده است؛ حذف جمله‌های بدیهی به اختصار کمک کرده، اما تیتر و لحن هنوز قالبی‌اند.'),
 '58001':([30,12,18,12,10],'اطلاعات مغازه دقیق و کوتاه است؛ قیمت و پاخور ساخته نشده‌اند. دادهٔ تمایزبخش ناکافی است و این نمونه همچنان زیر ۸۵ است.'),
 '58629':([30,17,18,12,10],'ویوی بی‌شرح فقط عیناً فهرست شده؛ تعریف امکانات حذف شده است. توصیف منظره یا قیمت ناموجود ساخته نشده، اما زاویهٔ نگارشی محدود است.'),
}
CHANGED=[
 'docs/content_creator_training.md','docs/archive/content_creator_training_v3_2.md',
 'docs/content_creator_runtime_v4.txt','docs/content_creator_runtime_v4.json',
 'core/content_creator.py','core/content_property.py','core/content_copy.py',
 'core/content_runtime.py','core/content_style.py','scripts/test_content_creator_v3.py',
 'scripts/test_content_creator_v4.py','scripts/compile_content_creator_prompt_v4.py',
 'scripts/benchmark_content_creator_v4.py','scripts/report_content_creator_v4.py',
]


def load(path):return json.loads(path.read_text(encoding='utf-8'))
def cost(result):
    estimates=[estimate_usd(a.get('usage',{})) for a in result.get('attempts',[])]
    return sum(x['estimated_cost_usd'] for x in estimates if 'estimated_cost_usd' in x)
def usage(result):return result.get('usage_totals',{})
def money(value):return f'${value:.11f} USD'


def main():
    data=load(OUT/'acceptance/benchmark.json')
    old=load(ROOT/'artifacts/content-creator-v3/quality-report.json')
    fixture=ROOT/'artifacts/content-creator-benchmark/fixtures.json'
    assert data['fixture_sha256']==hashlib.sha256(fixture.read_bytes()).hexdigest()
    assert [r['code'] for r in data['rows']]==[r['code'] for r in old['rows']]
    assert len(data['rows'])==10
    for row,prior in zip(data['rows'],old['rows']):
        assert row['source_sha256']==prior['source_sha256']
        assert row['result']['ok'],row['code']
        prop=prepare(row['input'],row['advantages'])
        decoded=parse_copy(row['raw_outputs'][-1],prop,require_benefit=False,examples=eligible_examples(prop))
        validate_style(decoded,prop)
        assert render(prop,decoded)==row['output']
        assert all(value in row['output'] for _,value in prop.facts)
        assert all(value in row['output'] for value in prop.advantages)
        assert not any(is_obvious(b['text']) for b in decoded['benefits'])
        scores,note=REVIEWS[row['code']]
        row.update(editorial_components=dict(zip(KEYS,scores)),editorial_score=sum(scores),
            editorial_review=note,reviewer='Codex; independent human review pending',
            estimated_cost_usd=cost(row['result']),numerical_or_factual_errors=0,unsupported_claims=0,
            human_review={'status':'pending','score':None})
    rows=data['rows']
    all_calls={}
    runs=[]
    for path in sorted(OUT.rglob('*.json')):
        if path.name=='quality-report.json':continue
        report=load(path)
        if not isinstance(report,dict) or not report.get('rows'):continue
        rr=report['rows']
        runs.append({'path':str(path.relative_to(OUT)),'samples':len(rr),
            'passed':sum(bool(r['result'].get('ok')) for r in rr),
            'failed':sum(not r['result'].get('ok') for r in rr),
            'quality_retries':sum(r['result'].get('retry_count',0) for r in rr),
            'estimated_cost_usd':sum(cost(r['result']) for r in rr)})
        for row in rr:
            for attempt in row['result'].get('attempts',[]):
                all_calls[attempt['correlation_id']]=attempt
    baseline=old['summary']['cost_after_usd_including_rejected_candidate_and_reverification']
    selected_before=old['summary']['selected_final_generation_means']
    avg=mean(row['estimated_cost_usd'] for row in rows)
    manifest=load(ROOT/'docs/content_creator_runtime_v4.json')
    live=load(OUT/'live-final/live-result.json')
    tests=load(OUT/'offline-tests.json')
    summary={
        'release_ready':False,'remaining_acceptance':'Three independent human editorial reviews are pending. Assistant scores are provisional; provider did not declare the cost currency.',
        'model':data['model'],'credential_available_verified_without_value':True,
        'fixture_sha256':data['fixture_sha256'],'runtime_tokens_before':663,
        'runtime_tokens_after':manifest['runtime_tokens'],'full_training_tokens':manifest['full_training_tokens'],
        'quality_mean_before':old['summary']['provisional_editorial_mean'],
        'quality_mean_after_provisional':mean(r['editorial_score'] for r in rows),
        'reviewer':'Codex, not independent human review','human_reviews_completed':0,
        'sample_count':10,'real_api_passed':sum(bool(r['result']['ok']) for r in rows),
        'quality_retries_final_run':sum(r['result'].get('retry_count',0) for r in rows),
        'numerical_or_factual_errors_final_run':0,'unsupported_claims_final_run':0,'obvious_definitions_final_run':0,
        'mean_input_tokens':mean(usage(r['result'])['prompt_tokens'] for r in rows),
        'mean_output_tokens':mean(usage(r['result'])['completion_tokens'] for r in rows),
        'mean_cached_input_tokens':mean(usage(r['result']).get('cached_input_tokens',0) for r in rows),
        'mean_cost_before_usd':baseline,'mean_cost_after_usd':avg,
        'cost_change_percent':(avg/baseline-1)*100,
        'selected_final_v3_mean_cost_usd':selected_before['cost'],
        'like_for_like_selected_cost_change_percent':(avg/selected_before['cost']-1)*100,
        'selected_final_v3_mean_input_tokens':selected_before['prompt_tokens'],
        'selected_final_v3_mean_output_tokens':selected_before['completion_tokens'],
        'selected_final_v3_mean_cached_input_tokens':selected_before['cached_input_tokens'],
        'cost_unit_basis':'Comparable USD estimate using owner V3 declaration; Chabokan usage.cost supplied no currency. Not a verified USD invoice.',
        'all_v4_benchmark_attempts':len(all_calls),
        'all_v4_benchmark_estimated_cost_usd':sum(estimate_usd(a.get('usage',{})).get('estimated_cost_usd',0) for a in all_calls.values()),
        'all_v4_benchmark_attempts_missing_cost':sum(not estimate_usd(a.get('usage',{})) for a in all_calls.values()),
        'benchmark_history':runs,'live':{k:v for k,v in live.items() if k!='requests'},
        'live_final_cost_estimate_usd':sum(cost(r) for r in live['requests']),
        'tests':tests,'output_limit':450,'quality_retry_limit':1,
        'output_tokens_scope':'Actual provider C JSON output; immutable A/B rendered locally. No artificial minimum output length.',
        'deployment_performed':False,'worker_restarted':False,'other_AI_modules_changed':False,
        'parser_note':'Final parser additionally accepts one bounded English wrapper around one JSON fence; stored real outputs revalidated with final parser. No facts are rewritten.',
    }
    evidence={'summary':summary,'rows':rows,'changed_files':CHANGED}
    (OUT/'quality-report.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# گزارش Content Creator V4','',
        'این گزارش از درخواست‌های واقعی Chabokan و همان ۱۰ snapshot تاریخی V3 ساخته شده است؛ هیچ نمونه‌ای حذف یا جایگزین نشده است. امتیازها بازبینی تحریری Codex هستند، نه داوری انسانی مستقل و نه نتیجهٔ مدل ارزیاب دوم. معیار ۳۰/۲۵/۲۰/۱۵/۱۰ و امتیازهای قبلی V3 تغییر نکرده‌اند.','',
        f"میانگین V3: {summary['quality_mean_before']}؛ میانگین موقت V4: {summary['quality_mean_after_provisional']}. بهبود محدود است؛ تیترها و ریتم بعضی متن‌ها همچنان قالبی‌اند. نمونهٔ 58001 امتیاز ۸۲ دارد و پنهان نشده است.",'',
        f"دستور اجرا: ۶۶۳ ← {manifest['runtime_tokens']} توکن؛ آموزش کامل: {manifest['full_training_tokens']} توکن. توکنایزر واقعی NeMo-v3-Tekken؛ آموزش کامل در درخواست عادی ارسال نمی‌شود.",'',
        f"میانگین ورودی: {summary['mean_input_tokens']}؛ خروجی API: {summary['mean_output_tokens']}؛ Cached Input گزارش‌شده: {summary['mean_cached_input_tokens']}. سقف خروجی ۴۵۰ است؛ خروجی C برای پُر کردن سقف طولانی نشده است.",'',
        f"هزینهٔ متوسط مبنای V3 با تلاش‌های ردشده: {money(baseline)}؛ اجرای نهایی V4: {money(avg)}؛ تغییر: {summary['cost_change_percent']:.2f}٪. تلاش‌های ردشده و هزینهٔ توسعه جداگانه در تاریخچهٔ زیر آمده‌اند.",'',
        f"برای مقایسهٔ هم‌مبنا، هزینهٔ نسل نهایی پذیرفته‌شدهٔ V3 بدون نامزد مردود و بازآزمایی {money(selected_before['cost'])} بود؛ کاهش نسبت به آن {abs(summary['like_for_like_selected_cost_change_percent']):.2f}٪ است. میانگین توکن همان نسل V3: ورودی {selected_before['prompt_tokens']}، خروجی {selected_before['completion_tokens']}، cache {selected_before['cached_input_tokens']}.",'',
        '**مبنای پول:** Provider مقدار واقعی usage.cost را گزارش کرده اما واحد آن را اعلام نکرده است. مقادیر USD این گزارش برآورد قابل مقایسه با مبنای دلاری اعلام‌شدهٔ پروژه‌اند؛ صورتحساب دلاری تأییدشده محسوب نمی‌شوند. برای cache فقط cached_input_tokens واقعی گزارش می‌شود؛ هیچ نرخ تخفیف فرض نشده است.','',
        f"اجرای نهایی: ۱۰ موفق، صفر Retry؛ صفر خطای عددی/مشخصات و ادعای ساختگی در خروجی پذیرفته‌شده. نسخه‌های اولیه خطا داشتند و در تاریخچه محفوظ‌اند. تست آفلاین: {tests['passed']} موفق، {tests['failed']} ناموفق، {tests['skipped']} تست اختیاری API ردشده از اجرا؛ API واقعی جدا اجرا شد.",'',
        f"بات واقعی: {live['live_content_test']}؛ ورودی مصنوعی احرازشده، ارسال و ویرایش واقعی روی Bale test_bot و دیتابیس تست. پیام جدید {live['messages']}، ویرایش متن {live['text_edits']}، ویرایش کیبورد {live['keyboard_only_edits']}؛ اصلاح {live['correction']}؛ تاریخچه {live['history']}. این آزمون استفادهٔ دستی انسان از Telegram نیست.",'',
        'هیچ worker یا زیرساخت انتشار تغییر/ری‌استارت نشد؛ Production و AI Chat و دیوار تغییر نکردند. کد از طریق harness تست اجرا شده و دیپلوی نشده است.','',
        '## نتیجهٔ هر آگهی','',
        '| کد | V3 | V4 | دقت/تبلیغ/فارسی/مزیت/اختصار | ورودی | خروجی | Cache | هزینهٔ برآوردی USD |','|---|---:|---:|---|---:|---:|---:|---:|']
    for row,prior in zip(rows,old['rows']):
        u=usage(row['result'])
        lines.append(f"| {row['code']} | {prior['editorial_score']} | {row['editorial_score']} | {'/'.join(map(str,row['editorial_components'].values()))} | {u['prompt_tokens']} | {u['completion_tokens']} | {u.get('cached_input_tokens',0)} | ${row['estimated_cost_usd']:.11f} |")
    lines+=['','## تاریخچهٔ کامل اجراهای توسعه','',
        '| فایل | نمونه | موفق | مردود | Retry | هزینهٔ برآوردی USD |','|---|---:|---:|---:|---:|---:|']
    for run in runs:lines.append(f"| {run['path']} | {run['samples']} | {run['passed']} | {run['failed']} | {run['quality_retries']} | ${run['estimated_cost_usd']:.11f} |")
    lines+=['',f"کل درخواست‌های بنچمارک V4: {len(all_calls)}؛ کل هزینهٔ برآوردی: {money(summary['all_v4_benchmark_estimated_cost_usd'])}. این هزینهٔ توسعه با هزینهٔ هر آگهی در اجرای نهایی یکی نیست.",'',
        'علت اصلاح‌ها: مثال‌های نامرتبط در دستور ثابت و جمله‌سازی اجباری امکانات حذف شد؛ C خالی قرارداد صریح دارد. پوشش انگلیسی پیرامون یک JSON محدود، بدون تغییر داده، حذف می‌شود. ادعای «بدون خستگی» رد شد؛ نمونهٔ 61098 در اجرای قبلی یک اصلاح و هزینهٔ بالاتر گزارش‌شده داشت و در تاریخچه باقی است. اولین آزمون بات واقعی نیز به دلیل پوشش متن در پاسخ اصلاحی رد شد و نتیجهٔ آن در پوشهٔ live محفوظ است.','',
        '## خروجی کامل همان ۱۰ آگهی','']
    for row in rows:lines += [f"### {row['code']}",'',row['output'],'',row['editorial_review'],'']
    lines+=['## فایل‌های V4','']+[f'- [{p}](../../{p})' for p in CHANGED]
    lines+=['','## موارد باقی‌مانده','',
        'بازبینی مستقل انسانی سه نمونه هنوز انجام نشده است. [مقایسهٔ کنارهم](human-review.html) و [نسخهٔ متنی مقایسه](human-review.md) برای ثبت نظر انسان آماده‌اند. کیفیت موقت بالای ۸۵ به معنی تأیید انسانی نیست. واحد هزینهٔ Provider نیز مستقلاً تأیید نشده است. تا رفع این موارد، آمادهٔ انتشار اعلام نمی‌شود.']
    (OUT/'quality-report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    packet=['# بازبینی انسانی V3 و V4','',
        'وضعیت: در انتظار بازبینی انسان. نظرهای زیر تحلیل Codex است؛ هیچ نمرهٔ انسانی ثبت نشده است. معیار ثابت: دقت ۳۰، تبلیغ ۲۵، فارسی ۲۰، مزیت ۱۵، اختصار ۱۰. هزینه‌ها برآورد USD با مبنای اعلام‌شدهٔ پروژه و بدون واحد تأییدشدهٔ Provider هستند.','']
    cards=[]
    for code in ('59499','58836','59859'):
        before=next(r for r in old['rows'] if r['code']==code)
        after=next(r for r in rows if r['code']==code)
        bu,au=usage(before['result']),usage(after['result'])
        stats=f"V3: input {bu['prompt_tokens']}, output {bu['completion_tokens']}, cache {bu.get('cached_input_tokens',0)}, {money(cost(before['result']))}؛ V4: input {au['prompt_tokens']}, output {au['completion_tokens']}, cache {au.get('cached_input_tokens',0)}, {money(cost(after['result']))}."
        note=after['editorial_review']
        packet += [f'## {code}','','### V3','',before['output'],'','### V4','',after['output'],'',stats,'',f'تحلیل Codex: {note}','','نظر و نمرهٔ انسان: ثبت نشده.','']
        cards.append(f'<section><h2>{code}</h2><div class="pair"><article><h3>V3</h3><pre>{html.escape(before["output"])}</pre></article><article><h3>V4</h3><pre>{html.escape(after["output"])}</pre></article></div><p>{html.escape(stats)}</p><p>تحلیل Codex: {html.escape(note)}</p><p>نظر انسان: در انتظار ثبت.</p></section>')
    (OUT/'human-review.md').write_text('\n'.join(packet),encoding='utf-8')
    page='<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><title>مقایسه V3 و V4</title><style>body{font:17px/1.9 Tahoma,sans-serif;max-width:1250px;margin:30px auto;padding:20px;color:#243244;background:#f4f6f8}.pair{display:grid;grid-template-columns:1fr 1fr;gap:20px}article{padding:20px;background:white;border:1px solid #ddd;border-radius:10px}pre{font:inherit;white-space:pre-wrap}section{margin-bottom:45px}h1,h2{color:#145b66}@media(max-width:800px){.pair{grid-template-columns:1fr}}</style><h1>مقایسهٔ کنارهم V3 و V4</h1><p>بازبینی انسانی هنوز انجام نشده است. امتیازهای گزارش، نظر موقت Codex هستند. واحد USD برآوردی است.</p>'+''.join(cards)+'</html>'
    (OUT/'human-review.html').write_text(page,encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
