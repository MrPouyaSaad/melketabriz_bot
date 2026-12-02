"""V4 editorial policy layered over V3 immutable facts and copy validation."""
import re
from core.content_quality import normal, QualityError

VALUE_EXAMPLES={
 'master':'این واحد اتاق‌خواب مستر دارد.',
 'parents_master_bedroom':'اتاق‌خواب والدین مستر است.',
 'all_bedrooms_master':'تمام اتاق‌خواب‌ها مستر هستند.',
 'reception_large_uniform':'پذیرایی بزرگ و یکدست است.',
 'reception_separated_private':'پذیرایی و نشیمن از هم تفکیک شده‌اند.',
 'private_public_separation':'فضای خصوصی و عمومی از هم تفکیک شده‌اند.',
 'ceiling_high':'ارتفاع سقف بالاتر از معمول است.',
 'terrace_large_arrangeable':'تراس بزرگ و قابل چیدمان است.',
 'kitchen_facing_terrace':'آشپزخانه رو به تراس است.',
 'kitchen_cold_warm':'این واحد آشپزخانه سرد و گرم دارد.',
 'bedrooms_large_functional':'اتاق‌خواب‌ها بزرگ هستند.',
 'staircase_large_well_built':'راه‌پله بزرگ است.',
 'elevator_entry_filter':'ورودی دارای فضای فیلتر است.',
 'elevator':'در این طبقه، وجود آسانسور می‌تواند رفت‌وآمد روزانه را کم‌دردسرتر کند.',
}
EXTRA_WORDS='''اگر برایتان اولویت مهم اهمیت توجه انتخاب انتخابی کسانی کسی که می‌دهند می‌دانند
نکته نکته‌ای دلایل دلیل می‌تواند می‌توانند به شما کمک می‌کند می‌کنند می‌گذارد باز می‌گذارند
باشد هنگام با تا روزانه روزمره بخش فضای فضای داخلی این واحد ملک می‌پسندد ترجیح می‌دهید
مورد نظر راحت‌تر آسان‌تر کم‌دردسرتر می‌شود می‌شوند فراهم می‌کند دست دهد دارد دارد'''
FEATURE_WORDS={
 'master':'حریم خصوصی خصوصی‌تر شخصی استقلال والدین',
 'parents_master_bedroom':'حریم خصوصی خصوصی‌تر شخصی استقلال والدین آن‌ها',
 'all_bedrooms_master':'حریم خصوصی خصوصی‌تر شخصی استقلال همه تمام اتاق‌ها استفاده‌کنندگان',
 'reception_large_uniform':'آزادی انعطاف دست بازتر چیدمان مبلمان انتخاب سلیقه',
 'reception_separated_private':'مهمان مهمان‌ها پذیرایی نشیمن تداخل کمتر کمتری حریم شخصی',
 'private_public_separation':'مهمان مهمان‌ها حریم حفظ شخصی پذیرایی جدا',
 'terrace_large_arrangeable':'نشستن چیدن چیدمان هوا هوای آزاد فرصت فضایی',
 'kitchen_cold_warm':'تقسیم کار کارها کارهای پخت‌وپز میان دو',
 'elevator':'روزانه کم‌دردسرتر طبقه رفت‌وآمد بار پله نیاز وابستگی کمتر',
}
FORBIDDEN=[r'(?<!\w)خاص(?!\w)',r'کمیاب',r'خوش\s*نقشه',r'خوش\s*ساخت',r'ویودار',r'پرسود',
           r'بی\s*نظیر',r'بهترین',r'لوکس',r'لاکچری',r'ممتاز']


def eligible_examples(prop):
    """Ordinary amenities stay in A; promote only a contextual, verified value."""
    result={}
    floor=normal(dict(prop.facts).get('طبقه واحد',''))
    elevated=bool(re.fullmatch(r'\d+',floor)) and int(floor)>=3
    for key,_ in prop.benefits:
        if key in VALUE_EXAMPLES and (key!='elevator' or elevated):
            result[key]=VALUE_EXAMPLES[key]
    return result


def is_obvious(text):
    text=normal(text)
    patterns=[r'پارکینگ.*(?:جای|محل|برای|امکان).*?(?:توقف|پارک)\s*(?:خودرو|ماشین)',
        r'(?:آسانسور|جابجایی|جابه جایی).*?(?:بین طبقات|میان طبقات)',
        r'انباری.*?(?:نگهداری|ذخیره|جا دادن|گذاشتن)\s*(?:وسایل|وسیله)',
        r'اتاق(?: خواب)?.*?برای استراحت']
    if any(re.search(pattern,text) for pattern in patterns):
        return True
    return bool(re.search(r'مستر.*?(?:سرویس متصل|دارای سرویس|سرویس دارد)',text)
                and not re.search(r'حریم|خصوصی|استقلال',text))


def validate_style(data,prop):
    eligible=eligible_examples(prop)
    problems=[]
    for item in data['benefits']:
        key,text=item['id'],item['text']
        if key not in eligible:
            problems.append({'kind':'list_only_amenity','id':key,'expected':'این جمله را حذف کن؛ امکان در فهرست مشخصات باقی می‌ماند.'})
        elif is_obvious(text):
            problems.append({'kind':'obvious_definition','id':key,'expected':eligible[key]})
        elif re.search(r'برای کسانی|برای کسی|اگر .*اولویت|نکته ای قابل توجه|مزیتی قابل توجه|از دلایل توجه|دست شما را|فرصت چیدن|هوای آزاد', normal(text)):
            problems.append({'kind':'editorial_filler','id':key,'expected':eligible[key]})
        if any(re.search(pattern,normal(text)) for pattern in FORBIDDEN):
            problems.append({'kind':'unsupported_adjective','id':key,'expected':eligible.get(key,'جمله را حذف کن.')})
        if re.search(r'خانواده|زوج|والدین',normal(text)) and key!='parents_master_bedroom' and not re.search(r'اگر|برای کسانی|برای کسی|اهمیت|اولویت',normal(text)):
            problems.append({'kind':'unsupported_audience_fit','id':key,'expected':eligible.get(key,'جمله را حذف کن.')})
    # A concise feature list already preserves every advantage; never force
    # explanatory prose merely because the property has selected features.
    # One CTA sentence; no pressure, invented telephone or second invitation.
    if len(re.findall(r'[.!؟?]+',data['cta']))>1:
        problems.append({'kind':'cta','expected':'برای بررسی جزئیات و هماهنگی بازدید، تماس بگیرید.'})
    if problems:
        raise QualityError(problems)


def title_for(prop):
    facts=dict(prop.facts)
    base=facts.get('نوع معامله و ملک','ملک')
    if facts.get('متراژ'):
        base+=' '+facts['متراژ']
    region=facts.get('منطقه') or facts.get('محله')
    if region:
        base+=' در '+region
    amenity=normal(facts.get('امکانات صریح',''))
    highlight=prop.advantages[0] if prop.advantages else ''
    if not highlight and re.search(r'بازسازی شده',amenity) and not re.search(r'بازسازی (?:شده )?(?:نیست|نشده|ندارد)|بدون بازسازی',amenity):
        highlight='بازسازی شده'
    # Area and the principal confirmed advantage outrank the preferred word
    # count. Never truncate an immutable field to shorten a long headline.
    return base+'؛ '+highlight if highlight else base


def render_advertisement(prop,data):
    """Natural presentation only. No A/B fact is generated by the model."""
    facts=dict(prop.facts)
    title=title_for(prop)
    subject='این واحد' if 'آپارتمان' in facts.get('نوع معامله و ملک','') else 'این ملک'
    details=[]
    if facts.get('متراژ'):
        details.append(facts['متراژ']+' مساحت')
    if facts.get('تعداد اتاق'):
        room=facts['تعداد اتاق']
        details.append(room+('' if 'اتاق' in room or 'خواب' in room else ' اتاق'))
    intro=subject+' '+' و '.join(details)+' دارد.' if details else ''
    floor=facts.get('طبقه واحد','')
    floors=facts.get('تعداد طبقات ساختمان','')
    if floor:
        intro+=(' ' if intro else '')+'واحد در طبقهٔ '+floor
        if floors:
            intro+=' ساختمانی با '+floors+('' if 'طبقه' in floors else ' طبقه')
        intro+=' قرار دارد.'
    elif floors:
        intro+=(' ' if intro else '')+'تعداد طبقات ساختمان '+floors+' است.'
    labels=dict(prop.benefits)
    prose=' '.join(item['text'] for item in data['benefits'] if labels.get(item['id'], '') not in title)
    expressed={key for key,_ in prop.benefits if key in {item['id'] for item in data['benefits']}}
    described={label for key,label in prop.benefits if key in expressed}
    remaining=[value for value in prop.advantages if value not in title+' '+prose and value not in described]
    specs='؛ '.join(key+': '+value for key,value in prop.facts if key not in {
        'نوع معامله و ملک','منطقه','متراژ','تعداد اتاق','طبقه واحد','تعداد طبقات ساختمان',
        'قیمت','ودیعه','اجاره','امکانات صریح'})
    if remaining:
        specs+=('؛ ' if specs else '')+'ویژگی‌ها: '+'، '.join(remaining)
    amenity=facts.get('امکانات صریح','')
    if amenity:
        specs+=('؛ ' if specs else '')+'امکانات: '+amenity
    money='؛ '.join(key+': '+facts[key] for key in ('قیمت','ودیعه','اجاره') if key in facts)
    return '\n\n'.join(part for part in (title,intro,prose,specs,money,data['cta']) if part)
