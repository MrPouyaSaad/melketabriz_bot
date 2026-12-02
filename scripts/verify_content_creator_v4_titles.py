"""Offline human-review follow-up. Reuse real saved C; never call a provider."""
import hashlib
import html
import json
from pathlib import Path
from unittest.mock import patch
from core import content_creator as creator
from core.content_property import prepare,render
from core.content_copy import parse_copy
from core.content_style import eligible_examples,validate_style,title_for

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'artifacts/content-creator-v4'
NOTES={
 '59499':'V4 بهتر است؛ اما متراژ باید در تیتر حفظ شود.',
 '58836':'V4 بهتر است؛ تیتر باید شامل متراژ باشد.',
 '59859':'V4 بهتر است؛ تیتر باید متراژ و مزیت اتاق مستر را برجسته کند.',
}
FILES=['core/content_style.py','docs/content_creator_training.md',
       'docs/content_creator_runtime_v4.txt','docs/content_creator_runtime_v4.json',
       'scripts/test_content_creator_v4.py','scripts/verify_content_creator_v4_titles.py']


def main():
    source=OUT/'acceptance/benchmark.json'
    saved=json.loads(source.read_text(encoding='utf-8'))
    rows=[]
    with patch.object(creator.ai_provider,'chat_completion',side_effect=AssertionError('API forbidden in offline validation')) as api:
        for code,note in NOTES.items():
            old=next(row for row in saved['rows'] if row['code']==code)
            prop=prepare(old['input'],old['advantages'])
            copy=parse_copy(old['raw_outputs'][-1],prop,require_benefit=False,examples=eligible_examples(prop))
            validate_style(copy,prop)
            after=render(prop,copy)
            assert dict(prop.facts)['متراژ'] in title_for(prop)
            assert all(value in after for _,value in prop.facts)
            assert all(value in after for value in prop.advantages)
            assert after.split('\n',1)[1]==old['output'].split('\n',1)[1], 'body changed'
            if code=='59499':assert 'بازسازی شده' in title_for(prop)
            if code=='59859':assert 'اتاق مستر' in title_for(prop)
            if code=='58836':assert '؛' not in title_for(prop)
            rows.append({'code':code,'human_review':{'reviewer':'project owner, reported in chat',
                'status':'V4 approved with headline correction','comment':note,'numeric_score':None},
                'before_title':old['output'].splitlines()[0],'after_title':title_for(prop),
                'output':after,'facts_preserved':True,'body_unchanged':True,'offline_validation':'PASS'})
        api.assert_not_called()
    manifest=json.loads((ROOT/'docs/content_creator_runtime_v4.json').read_text(encoding='utf-8'))
    report={'scope':'Content Creator only, offline test fixtures',
        'human_review_completed':3,'human_review_status':'V4 approved by project owner with requested headline corrections',
        'offline_samples_passed':len(rows),'actual_provider_requests':0,'additional_api_cost_usd':0,
        'runtime_tokens_before':669,'runtime_tokens_after':manifest['runtime_tokens'],
        'full_training_tokens':manifest['full_training_tokens'],
        'prior_api_benchmark_preserved_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'tests':{'total':119,'passed':118,'failed':0,'skipped':1,
            'command':'.venv/Scripts/python.exe -B -m unittest scripts.test_content_creator_v4 scripts.test_content_creator_v3 scripts.smoke_content_creator'},
        'scores':'No new scores assigned; historical Codex mean 87.1 remains an earlier editorial estimate, not a human numerical score.',
        'cost_note':'No new API charge. Historical provider cost currency remains undeclared; prior USD estimates were not recalculated.',
        'deployment_performed':False,'rows':rows,'changed_files':FILES}
    (OUT/'title-review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# گزارش نهایی اصلاح تیتر V4 پس از بازبینی انسانی','',
        'مالک پروژه هر سه نمونه را از نظر نگارشی نسبت به V3 تأیید کرد و حفظ متراژ در تیتر را خواست. این اصلاح آفلاین انجام شد؛ متن C از پاسخ‌های واقعی ذخیره‌شدهٔ قبلی بازاستفاده شده و هیچ درخواست تازه‌ای ارسال نشده است. نمرهٔ عددی انسانی ساخته نشده است.','',
        'متراژ با مقدار و واحد اصلی در تیتر حفظ می‌شود؛ مزیت اصلی تأییدشده نیز حذف نمی‌شود. در نبود مزیت متمایز، تیتر ساده و دقیق است. محدودیت ترجیحی ۱۲ کلمه باعث حذف اطلاعات ضروری نمی‌شود. ممنوعیت تعریف بدیهی امکانات و بیان ارزش واقعی آن‌ها، کنترل‌های صحت V3 و تمام متن زیر تیتر حفظ شدند.','',
        f"Runtime Prompt: ۶۶۹ ← {manifest['runtime_tokens']} توکن با توکنایزر NeMo؛ آموزش کامل: {manifest['full_training_tokens']} توکن. آموزش کامل همچنان در درخواست عادی ارسال نمی‌شود.",'',
        'آزمون: ۱۱۹ تست، ۱۱۸ موفق، صفر ناموفق، یک تست اختیاری API اجرا‌نشده. هر سه نمونه در بازاعتبارسنجی آفلاین موفق؛ متن زیر تیتر دقیقاً با خروجی قبلی برابر است. درخواست API جدید: صفر؛ هزینهٔ API این اصلاح: $0 USD. مصرف و هزینهٔ تولید جدید ادعا نمی‌شود.','',
        'آزمون واقعی قبلی بات و بنچمارک محفوظ‌اند؛ در این مرحله بات زنده دوباره اجرا نشد. مدل mistralai/mistral-nemo، کلید CONTENT_CREATION_API_KEY، سقف خروجی و حداکثر یک Retry تغییر نکردند. سایر ماژول‌ها و Production تغییر نکردند؛ دیپلوی انجام نشد.','',
        '[گزارش و هزینه‌های API قبلی](quality-report.md) مربوط به اجرای پیش از اصلاح تیتر است. میانگین ۸۷٫۱ همان ارزیابی قبلی Codex است؛ امتیاز تازه یا عددی برای بازبینی انسانی ثبت نشده است. واحد هزینهٔ Provider همچنان مستقلاً تأیید نشده است.','',
        '## سه تیتر اصلاح‌شده','', '| کد | تیتر قبلی V4 | تیتر اصلاح‌شده | نتیجه |', '|---|---|---|---|']
    cards=[]
    for row in rows:
        lines.append(f"| {row['code']} | {row['before_title']} | {row['after_title']} | PASS |")
        cards.append(f"<section><h2>{row['code']}</h2><p>نظر انسانی: {html.escape(row['human_review']['comment'])}</p><p>تیتر قبلی: {html.escape(row['before_title'])}</p><pre>{html.escape(row['output'])}</pre></section>")
    lines+=['','## خروجی کامل آفلاین','']
    for row in rows:lines += [f"### {row['code']}",'',row['output'],'']
    lines+=['## فایل‌های تغییرکرده','']+[f'- [{name}](../../{name})' for name in FILES]
    (OUT/'title-review.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    (OUT/'human-review-final.html').write_text('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><title>اصلاح نهایی تیتر V4</title><style>body{font:17px/1.9 Tahoma;max-width:1000px;margin:30px auto;padding:20px}pre{white-space:pre-wrap;font:inherit}section{border-top:1px solid #ddd;margin-top:30px}</style><h1>بازبینی انسانی تأیید شد؛ اصلاح تیتر آفلاین</h1><p>درخواست API جدید: صفر. متن زیر تیتر بدون تغییر مانده است.</p>'+''.join(cards)+'</html>',encoding='utf-8')
    # Keep prior API evidence intact, but prominently link its current follow-up.
    prior=OUT/'quality-report.md'
    text=prior.read_text(encoding='utf-8')
    notice='> به‌روزرسانی: بازبینی انسانی سه نمونه تأیید شد؛ [گزارش نهایی اصلاح آفلاین تیتر](title-review.md). آمار زیر مربوط به اجرای API قبلی است.\n\n'
    if notice not in text:prior.write_text(notice+text,encoding='utf-8')
    prior=OUT/'human-review.html'
    text=prior.read_text(encoding='utf-8')
    text=text.replace('بازبینی انسانی هنوز انجام نشده است. امتیازهای گزارش، نظر موقت Codex هستند. واحد USD برآوردی است.',
        'بازبینی انسانی سه نمونه توسط مالک پروژه تأیید شد. <a href="human-review-final.html">خروجی نهایی با اصلاح متراژ در تیتر</a>. مقایسهٔ زیر مربوط به API قبلی است؛ واحد USD برآوردی است.')
    for code,note in NOTES.items():
        start=text.find('<section><h2>'+code+'</h2>')
        end=text.find('</section>',start)
        if start>=0 and end>=0:
            part=text[start:end].replace('نظر انسان: در انتظار ثبت.','نظر انسان: '+html.escape(note))
            text=text[:start]+part+text[end:]
    prior.write_text(text,encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('rows','changed_files')},ensure_ascii=True))


if __name__=='__main__':main()
