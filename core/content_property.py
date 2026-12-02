"""Validated property facts for structured input and reviewed AI extraction."""
import re
from dataclasses import dataclass
from core.content_quality import fields, normal, QualityError

LABELS = ('نوع معامله و ملک','منطقه','محله','متراژ','قیمت','قیمت کل','قیمت متری','ودیعه','اجاره',
          'طبقه','طبقه واحد','کل طبقات','تعداد طبقات ساختمان','تعداد اتاق','سال ساخت','سن بنا',
          'نوع سند','نوع ساخت','امکانات صریح','امکانات','امکانات و سایر توضیحات',
          'توضیحات تکمیلی')
ALIASES = {'قیمت کل':'قیمت','طبقه':'طبقه واحد','کل طبقات':'تعداد طبقات ساختمان',
           'امکانات':'امکانات صریح','امکانات و سایر توضیحات':'امکانات صریح'}
AMENITIES = {'parking':'پارکینگ','elevator':'آسانسور','storage':'انباری',
            'master':'مستر','terrace':'تراس','renovation':'بازسازی','guard':'نگهبانی'}
# Meanings constrain C, never add anything to immutable A/B.
MEANINGS = {
    'parking':'جای توقف خودرو؛ نه اختصاصی، مسقف، امنیت یا تضمین دسترسی',
    'elevator':'جابجایی بین طبقات؛ نه اختصاصی، مدرن یا دسترسی بی‌پله',
    'storage':'نگهداری وسایل؛ نه اندازه یا نظم تضمینی',
    'master':'سرویس متصل به اتاق مستر؛ نه تمام اتاق‌ها یا جکوزی',
    'terrace':'استفاده از فضای تراس؛ نه ویو، باغ یا نور',
    'renovation':'بازسازی ذکرشده؛ نه نوساز یا کیفیت اجرای تضمینی',
    'guard':'وجود نگهبانی؛ نه امنیت تضمینی یا شبانه‌روزی',
    'reception_large_uniform':'چیدمان پذیرایی بزرگ و یکدست؛ نه ابعاد یا نور',
    'reception_separated_private':'کاربری جداگانه پذیرایی و نشیمن؛ نه عایق صدا',
    'private_public_separation':'تفکیک کاربری خصوصی و عمومی؛ نه عایق صدا',
    'ceiling_high':'ارتفاع سقف بالاتر از معمول؛ نه اندازه یا خنکی',
    'terrace_large_arrangeable':'چیدمان تراس بزرگ؛ نه ویو یا باغ',
    'kitchen_facing_terrace':'آشپزخانه رو به تراس؛ نه دسترسی مستقیم تأییدنشده',
    'kitchen_cold_warm':'تفکیک کاربرد آشپزخانه سرد و گرم؛ نه تجهیزات',
    'bedrooms_large_functional':'چیدمان اتاق‌های بزرگ؛ نه تعداد یا ابعاد',
    'parents_master_bedroom':'سرویس متصل به مستر والدین؛ نه تمام اتاق‌ها',
    'all_bedrooms_master':'مستر بودن تمام اتاق‌های تأییدشده؛ نه جکوزی',
    'staircase_large_well_built':'راه‌پله بزرگ؛ نه ایمنی یا کیفیت سازه',
    'elevator_entry_filter':'فضای واسط ورودی؛ نه آسانسور اختصاصی',
}
EXAMPLES = {
 'parking':'پارکینگ، جای توقف خودرو را فراهم می‌کند.',
 'elevator':'آسانسور، جابه‌جایی بین طبقات را آسان‌تر می‌کند.',
 'storage':'انباری، فضایی برای نگهداری وسایل در اختیار شما می‌گذارد.',
 'master':'اتاق مستر با سرویس متصل، استفاده از سرویس را برای همان اتاق فراهم می‌کند.',
 'terrace':'فضای تراس، امکان استفاده از فضای بیرونی را فراهم می‌کند.',
 'renovation':'بازسازیِ ذکرشده، بخشی از مشخصات این ملک است.',
 'guard':'نگهبانی در مشخصات این ملک ثبت شده است.',
 'reception_large_uniform':'پذیرایی بزرگ و یکدست، امکان چیدمان مبلمان را فراهم می‌کند.',
 'reception_separated_private':'تفکیک پذیرایی و نشیمن، کاربری جداگانه این فضاها را فراهم می‌کند.',
 'private_public_separation':'تفکیک فضای خصوصی و عمومی، کاربری جداگانه این فضاها را فراهم می‌کند.',
 'ceiling_high':'ارتفاع سقف بالاتر از معمول، از ویژگی‌های فضای داخلی این ملک است.',
 'terrace_large_arrangeable':'تراس بزرگ، فضایی برای چیدمان در فضای بیرونی است.',
 'kitchen_facing_terrace':'آشپزخانه رو به تراس، از ویژگی‌های نقشه این ملک است.',
 'kitchen_cold_warm':'آشپزخانه سرد و گرم، امکان تفکیک کاربرد این فضاها را فراهم می‌کند.',
 'bedrooms_large_functional':'اتاق‌خواب‌های بزرگ، فضای چیدمان مبلمان را فراهم می‌کنند.',
 'parents_master_bedroom':'اتاق مستر والدین با سرویس متصل، استفاده از سرویس را برای همان اتاق فراهم می‌کند.',
 'all_bedrooms_master':'مستر بودن تمام اتاق‌خواب‌ها، سرویس متصل برای هر اتاق را فراهم می‌کند.',
 'staircase_large_well_built':'راه‌پله بزرگ، از ویژگی‌های فضای رفت‌وآمد این ملک است.',
 'elevator_entry_filter':'فضای فیلتر ورودی، فضایی واسط در ورودی این ملک است.',
}


class PropertyError(QualityError):
    def __init__(self, issues):
        super().__init__(issues)
        self.code='invalid_property'


@dataclass(frozen=True)
class Property:
    facts: tuple[tuple[str,str], ...]
    advantages: tuple[str, ...]
    benefits: tuple[tuple[str,str], ...]

    def groups(self):
        from core.content_style import eligible_examples
        return {'A':dict(self.facts),'B':list(self.advantages),
                'C_allowed':eligible_examples(self)}


def prepare(raw, advantages=''):
    from core.content_creator import ADVANTAGES, numeric_facts
    raw = '\n'.join(dict.fromkeys(line.strip() for line in raw.splitlines() if line.strip()))
    found = {}
    for line in raw.splitlines():
        match = re.fullmatch(r'([^:：]+)\s*[:：]\s*(.+)', line)
        if match and match[1].strip() in LABELS:
            key = ALIASES.get(match[1].strip(),match[1].strip())
            value = match[2].strip()
            if key in found and normal(found[key]) != normal(value):
                raise PropertyError([{'kind':'conflicting_input','field':key}])
            found[key] = value
    # Labelled input and AI extraction use the same unit/year rules.
    if 'متراژ' in found:
        area = found['متراژ']
        if re.fullmatch(r'[0-9۰-۹٠-٩.,٬٫]+', area):
            found['متراژ'] = area + ' مترمربع'
        else:
            found['متراژ'] = re.sub(r'\s*متری$', ' مترمربع', area)
    extracted = fields(raw)
    fallback = {'منطقه':'منطقه','متراژ':'متراژ','قیمت':'قیمت','ودیعه':'ودیعه','اجاره':'اجاره',
                'اتاق':'تعداد اتاق','طبقه':'طبقه واحد','سال ساخت':'سال ساخت','سن بنا':'سن بنا','نوع سند':'نوع سند'}
    for key, dest in fallback.items():
        if dest not in found and key in extracted:
            value=extracted[key]
            if re.search('[۰-۹]',raw):
                value=value.translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹'))
            found[dest] = value+' مترمربع' if dest=='متراژ' else value
    if 'سن بنا' in found and re.fullmatch(r'(?:13|14)\d{2}', normal(found['سن بنا'])):
        year = found.pop('سن بنا')
        if 'سال ساخت' in found and normal(found['سال ساخت']) != normal(year):
            raise PropertyError([{'kind':'conflicting_input','field':'سال ساخت'}])
        found['سال ساخت'] = year
    if 'نوع معامله و ملک' not in found:
        kind = re.search(r'آپارتمان|مغازه|ویلایی|زمین|خانه', raw)
        trade = re.search(r'فروش|اجاره',raw)
        if kind:
            found['نوع معامله و ملک'] = ((trade[0]+' ') if trade else '')+kind[0]
    if 'تعداد طبقات ساختمان' not in found:
        count = re.search(r'(?:تعداد طبقات ساختمان|کل طبقات)\s*[:：]?\s*([^،؛\n]+)',raw)
        if count:
            found['تعداد طبقات ساختمان'] = count[1].strip()
    if 'امکانات صریح' not in found:
        items=[]
        for label in dict.fromkeys([*AMENITIES.values(),'استخر','سونا','جکوزی','بالکن','کمد دیواری','نصبیات','حیاط','چشم انداز','نورگیر','نوساز']):
            if label in found.get('توضیحات تکمیلی', ''):
                continue  # The original clause is already rendered once.
            if label in raw:
                negative = re.search(r'(?:بدون|فاقد)\s*'+label+'|'+label+r'\s*[:：]?\s*(?:ندارد|نیست)',raw)
                items.append(label+' ندارد' if negative else label)
        if items:
            found['امکانات صریح']='، '.join(items)
    # Unknown numeric facts must not disappear in extraction (e.g. per-metre price).
    if numeric_facts(raw) - numeric_facts('\n'.join(k+': '+v for k,v in found.items())):
        raise PropertyError([{'kind':'unparsed_input_numbers'}])
    # Unknown prose is not silently discarded. Ask for labelled/stepwise facts.
    tokens=lambda text:set(re.findall('[آ-ی]+',normal(text)))
    grammar='ملک آزمایشی متری متر متراژ مترمربعی مساحت تبریز در با و دارای است به قیمت سال بنا اتاق خواب اتاقی طبقه طبقات واحد تعداد ساختمان ساخت سن فروش اجاره برای یک دو سه چهار پنج شش هفت هشت نه ده'
    known=tokens(' '.join(LABELS)+' '+grammar+' '+' '.join(found.values()))
    if tokens(raw)-known-tokens(advantages or ''):
        raise PropertyError([{'kind':'unparsed_input_words'}])
    chosen = tuple(dict.fromkeys(line.strip() for line in (advantages or '').splitlines() if line.strip()))
    if not found and not chosen:
        raise PropertyError([{'kind':'no_property_details'}])
    available = []
    architecture_source = '\n'.join(line for line in raw.splitlines()
                                    if not line.startswith('توضیحات تکمیلی:'))
    for key,label in ADVANTAGES:
        if label in chosen or (label in architecture_source and not re.search(
                r'(?:بدون|فاقد)\s*'+re.escape(label)+'|'+re.escape(label)+r'\s*(?:نیست|ندارد)', architecture_source)):
            available.append((key,label))
            if label not in chosen:
                chosen=(*chosen,label)
    selected_keys={key for key,_ in available}
    if any('مستر' in label for label in chosen) and not any('master' in key for key in selected_keys):
        available.append(('master','مستر'))
        selected_keys.add('master')
    amenity_source=normal(found.get('امکانات صریح',''))
    for key,label in AMENITIES.items():
        if label in amenity_source and not re.search(r'(?:بدون|فاقد)\s*'+label+'|'+label+r'\s*[:：]?\s*(?:ندارد|نیست)',amenity_source):
            available.append((key,label))
    # Preserve arbitrary confirmed B literally; do not infer its semantic meaning.
    ordered = tuple((k,found[k]) for k in dict.fromkeys(ALIASES.get(k,k) for k in LABELS) if k in found)
    if selected_keys:
        available=[(key,label) for key,label in available if key in selected_keys]
    return Property(ordered,chosen,tuple(dict(available).items())[:3])


def render(prop, copy):
    """Only the server owns A/B; V4 changes presentation, not fact ownership."""
    from core.content_style import render_advertisement
    return render_advertisement(prop,copy)
