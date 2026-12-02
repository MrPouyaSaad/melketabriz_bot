"""V3 structural and conservative lexical checks on the model's C-only prose."""
import json
import re
from core.content_quality import CLAIMS, normal, QualityError

COMMON = '''این آن از به با و یا که را برای در بین یک هم موجود دارای می تواند توانند داشتن وجود امکان کمک کند کنند
است هستند دارد دارند باشد شود شوند شدن استفاده فراهم می‌کند می‌کند می‌کنند فضای فضا بخشی
روزمره نیاز نیازهای شما خود جای مناسب تر بیشتر جدا جداگانه بخش بخش‌های مختلف بهتر نیز
می توان می توانست تا کرده کار کاربری کاربرد کاربردی حفظ دهد دادن اجازه بدون داخل رفت آمد
آسان‌تر ساده‌تر راحت‌تر سامان‌دهی چیدمان قابل می‌دهد می‌دهد می‌دهد می‌کند می‌کند می‌کند
پاسخ کنار فراهم‌تر خانه منزل زندگی آسان آسانی راحت راحتی سهولت کمک‌کننده دسترس می‌شود'''
WORDS = {
 'parking':'پارکینگ توقف خودرو ماشین خودروهای خودروها جست‌وجو جای پارک اختیار شماست',
 'elevator':'آسانسور جابجایی جابه‌جایی رفت‌وآمد طبقات حمل وسایل تردد',
 'storage':'انباری نگهداری وسایل وسیله وسایل اضافی سامان‌دهی نظم ذخیره شخصی خانگی',
 'master':'مستر اتاق خواب سرویس والدین متصل شخصی حمام',
 'terrace':'تراس استفاده فضای بیرونی',
 'renovation':'بازسازی تغییرات بازسازی‌شده ذکرشده روز',
 'guard':'نگهبانی نگهبان',
 'reception_large_uniform':'پذیرایی بزرگ یکدست مبلمان چیدمان',
 'reception_separated_private':'پذیرایی نشیمن تفکیک تفکیک‌شده',
 'private_public_separation':'خصوصی عمومی تفکیک فضاهای تفکیک‌شده',
 'ceiling_high':'ارتفاع سقف بلند بالاتر معمول',
 'terrace_large_arrangeable':'تراس بزرگ چیدمان قابل',
 'kitchen_facing_terrace':'آشپزخانه رو تراس',
 'kitchen_cold_warm':'آشپزخانه سرد گرم تفکیک پخت‌وپز',
 'bedrooms_large_functional':'اتاق خواب بزرگ چیدمان مبلمان',
 'parents_master_bedroom':'اتاق خواب مستر والدین متصل سرویس حمام',
 'all_bedrooms_master':'تمام اتاق خواب مستر متصل سرویس حمام',
 'staircase_large_well_built':'راه پله راه‌پله بزرگ تردد',
 'elevator_entry_filter':'فضای فیلتر واسط ورودی تفکیک',
}
CTA_WORDS='و یا جهت کسب بررسی برای دریافت اطلاعات جزئیات بیشتر هماهنگی تعیین زمان بازدید تماس بگیرید با ما لطفاً لطفا تماس حاصل کنید گفتگو گفت‌وگو درباره ملک پاسخ پرسش سوال سؤالات شما آماده هستیم هستم'


def words(text):
    return set(re.findall(r'[آ-ی]+',normal(text)))


def parse_copy(text, prop, *, require_benefit=True, examples=None):
    if not isinstance(text,str) or not text.strip():
        from core.ai_provider import AIError
        raise AIError('invalid_response')
    # Some providers wrap valid JSON in one Markdown fence. Remove formatting
    # only, then run every structural and semantic check on the decoded data.
    formatted=text.strip()
    # NeMo sometimes surrounds one fenced object with English meta commentary,
    # especially on wording corrections. Strip only bounded ASCII prose around
    # one fence, never property facts or a second JSON/code block. All decoded
    # claims still pass the same closed-vocabulary and factual checks below.
    wrapper=re.fullmatch(r"[A-Za-z\s.,:'\"!?()\-]{0,600}```json\s*\n?(.*?)\n?```[A-Za-z\s.,:'\"!?()\-]{0,600}",formatted,re.S)
    if wrapper:
        formatted=wrapper[1].strip()
    text=formatted
    fenced=re.fullmatch(r'\s*```(?:json)?\s*\n?(.*?)\n?```\s*',formatted,re.S)
    if fenced:
        text=fenced[1]
    try:
        data=json.loads(text)
    except (TypeError,ValueError):
        if not re.search('[آ-ی]',text):
            from core.ai_provider import AIError
            raise AIError('invalid_response') from None
        raise QualityError([{'kind':'copy_schema','expected':'JSON فقط با benefits و cta؛ مشخصات را بازنویسی نکن'}]) from None
    if not isinstance(data,dict) or set(data)!={'benefits','cta'} or not isinstance(data['benefits'],list) or not isinstance(data['cta'],str):
        raise QualityError([{'kind':'copy_schema','expected':'{"benefits":[{"id":"...","text":"..."}],"cta":"..."}'}])
    problems=[]
    allowed=dict(prop.benefits)
    if examples is not None:
        allowed={key:label for key,label in allowed.items() if key in examples}
    if len(data['benefits'])>3:
        problems.append({'kind':'too_many_highlighted_advantages'})
    seen=set()
    for item in data['benefits']:
        if not isinstance(item,dict) or set(item)!={'id','text'} or not isinstance(item['id'],str) or item['id'] not in allowed or not isinstance(item['text'],str) or item['id'] in seen:
            problems.append({'kind':'unselected_benefit','expected':('فقط این idها بدون تکرار: '+','.join(allowed)) if allowed else 'benefits باید [] باشد'}); continue
        key,prose=item['id'],item['text']
        seen.add(key)
        if not prose.strip() or len(prose)>350 or re.search(r'[0-9۰-۹٠-٩a-zA-Z]',prose) or re.search(r'(?<!\w)یک\s+(?:اتاق|طبقه|سال|متر|پارکینگ|خودرو|جای)',normal(prose)):
            problems.append({'kind':'copy_facts_forbidden','remove':prose}); continue
        # Closed vocabulary is intentionally conservative: uncertain semantics fail.
        # Property-type nouns are permitted only if present in immutable A.
        type_words=words(dict(prop.facts).get('نوع معامله و ملک','')+' '+dict(prop.facts).get('نوع ساخت',''))
        from core.content_property import EXAMPLES
        from core.content_style import EXTRA_WORDS, FEATURE_WORDS
        current_examples=EXAMPLES if examples is None else examples
        # Only the current feature's reviewed example extends its vocabulary.
        neutral='قرار گیرد موجود دارای کنید ملک'
        if any(word in dict(prop.facts).get('نوع معامله و ملک','') for word in ('آپارتمان','مغازه','خانه','ویلایی')):
            neutral+=' ساختمان واحد'
        unknown=words(prose)-words(COMMON+' '+WORDS[key]+' '+current_examples.get(key,'')+' '+neutral+' '+EXTRA_WORDS+' '+FEATURE_WORDS.get(key,''))-type_words
        if unknown:
            problems.append({'kind':'uncertain_claim','remove':'، '.join(sorted(unknown))})
        for pattern in CLAIMS+[r'اختصاصی',r'ممتاز',r'نوساز',r'تضمین',r'امنیت',r'بدون.*نگرانی']:
            found=re.search(pattern,normal(prose))
            if found:
                problems.append({'kind':'unconfirmed_claim','remove':found[0]})
        # Don't accept a generic filler sentence under an unrelated benefit ID.
        if not words(prose)&words(WORDS[key]):
            problems.append({'kind':'missing_benefit_meaning','expected':allowed[key]})
        from core.content_property import EXAMPLES
        for problem in problems:
            if 'id' not in problem and problem['kind'] in {'uncertain_claim','unconfirmed_claim','copy_facts_forbidden','missing_benefit_meaning'}:
                problem.update(id=key,expected=current_examples.get(key,'این جمله را حذف کن.'))
    cta=data['cta']
    if not cta.strip() or len(cta)>200 or words(cta)-words(CTA_WORDS) or re.search(r'[0-9۰-۹٠-٩a-zA-Z]',cta) or not re.search(r'تماس|بازدید|جزئیات',cta):
        problems.append({'kind':'cta','expected':'برای دریافت جزئیات و هماهنگی بازدید تماس بگیرید.'})
    if require_benefit and allowed and not data['benefits']:
        problems.append({'kind':'missing_benefit','expected':next(iter(allowed))})
    if problems:
        raise QualityError(problems)
    return data
