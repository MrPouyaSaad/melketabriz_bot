"""Deterministic factual gates; semantic rules target known risky assertions.

This deliberately does not pretend regex is a proof of all natural language.
Human benchmark review remains separate from the mechanical acceptance gate.
"""
import re
from core.ai_provider import AIError


class QualityError(AIError):
    def __init__(self, issues):
        super().__init__('changed_facts')
        self.issues = issues


def normal(text):
    text = text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك', '01234567890123456789یک'))
    text = re.sub(r'[\u064b-\u065f]', '', text)
    return re.sub(r'[\s\u200c\u200f]+', ' ', text).strip()


NUM = r'\d+(?:[.,٬٫]\d+)*'
LABELS = {'متراژ': ('متراژ', 'مساحت'), 'قیمت': ('قیمت', 'بهای ملک'),
          'ودیعه': ('ودیعه', 'رهن'), 'اجاره': ('اجاره ماهانه', 'اجاره'),
          'اتاق': ('تعداد اتاق', 'اتاق خواب', 'اتاق'), 'طبقه': ('طبقه',),
          'سال ساخت': ('سال ساخت', 'ساخت'), 'سن بنا': ('سن بنا', 'سن ساختمان'),
          'منطقه': ('منطقه', 'محله'), 'نوع سند': ('نوع سند', 'سند')}


def fields(text):
    """Prefer exact labelled values; then recognize common free-form facts."""
    value = normal(text).replace('؛', '\n')
    # Preserve original newlines as field delimiters, while normalizing letters.
    lines = text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك', '01234567890123456789یک'))
    result = {}
    for field, labels in LABELS.items():
        for label in labels:
            match = re.search(r'(?:^|\n)\s*' + label + r'\s*[:：]\s*([^\n]+)', lines)
            if match:
                result[field] = normal(match[1]); break
    patterns = {'متراژ': '(' + NUM + r')\s*(?:متر|متری)',
        'قیمت': r'قیمت\s*[:：]?\s*(' + NUM + r'\s*(?:(?:میلیارد|میلیون|هزار)\s*)?(?:تومان|ریال)?)',
        'ودیعه': r'(?:ودیعه|رهن)\s*[:：]?\s*(' + NUM + r'\s*(?:(?:میلیارد|میلیون|هزار)\s*)?(?:تومان|ریال)?)',
        'اجاره': r'اجاره(?: ماهانه)?\s*[:：]?\s*(' + NUM + r'\s*(?:(?:میلیارد|میلیون|هزار)\s*)?(?:تومان|ریال)?)',
        'اتاق': '(' + NUM + r'|یک|دو|سه|چهار|پنج|شش)\s*[- ]?\s*(?:اتاق|خواب)',
        'طبقه': r'طبقه\s*[:：]?\s*(' + NUM + r'|اول|دوم|سوم|چهارم|پنجم|ششم|هفتم|هشتم|نهم|دهم|نخست|همکف)',
        'سال ساخت': r'(?:سال ساخت|ساخت|سال)\s*[:：]?\s*(\d{4})(?!\d)',
        'سن بنا': r'سن بنا\s*[:：]?\s*(' + NUM + r'\s*سال?)',
        'منطقه': r'(?:منطقه|محله)\s*[:：]?\s*([^،؛\n.]+)',
        'نوع سند': r'سند\s*[:：]?\s*((?:شش|6)\s*دانگ)'}
    for field, pattern in patterns.items():
        match = re.search(pattern, value)
        if field not in result and match:
            result[field] = match[1].strip()
    if 'قیمت' not in result:
        price = re.search('(' + NUM + r'\s*(?:(?:میلیارد|میلیون|هزار)\s*)?(?:تومان|ریال))\s*(?:قیمت|بها)', value)
        if price:
            result['قیمت'] = price[1]
        else:
            amounts = re.findall(NUM + r'\s*(?:(?:میلیارد|میلیون|هزار)\s*)?(?:تومان|ریال)', value)
            if len(set(amounts)) == 1:
                result['قیمت'] = amounts[0]
    if 'سال ساخت' not in result:
        year = re.search(r'(\d{4})\s*(?:ساخته|ساخت)', value)
        if year:
            result['سال ساخت'] = year[1]
    if 'طبقه' not in result:
        floor = re.search(r'(اولین|دومین|سومین|چهارمین|پنجمین|ششمین|هفتمین|هشتمین|نهمین|دهمین)\s+طبقه', value)
        if floor:
            result['طبقه'] = floor[1]
    if 'نوع سند' not in result:
        deed = re.search(r'((?:شش|6)\s*دانگ)', value)
        if deed:
            result['نوع سند'] = deed[1]
    if 'منطقه' not in result:
        location = re.search(r'\bدر\s+([^،؛\n]+)', text)
        if location:
            result['منطقه'] = normal(location[1])
    return result


AMENITIES = [('پارکینگ',), ('آسانسور',), ('انباری',), ('استخر',), ('سونا',), ('جکوزی',),
             ('مستر', 'مستردار', 'سرویس اختصاصی'), ('تراس', 'بالکن'), ('کمد دیواری',),
             ('بازسازی', 'بازسازی شده'), ('لابی',), ('نگهبانی',), ('سند',), ('نوساز',)]
ARCHITECTURE = [r'پذیرایی\s+(?:بزرگ|یکدست)', r'پذیرایی\s+تفکیک',
    r'(?:تفکیک|جدایی)\s+فضای\s+خصوصی', r'سقف\s+(?:بلند|بالا)', r'تراس\s+بزرگ',
    r'آشپزخانه\s+(?:رو به تراس|سرد و گرم)', r'اتاق(?:\s*خواب)?(?:\s*های?)?\s+بزرگ',
    r'تمام\s+اتاق(?:\s*خواب)?(?:\s*های?)?\s+مستر', r'راه پله\s+بزرگ',
    r'(?:فیلتر|واسط)(?:\s*مناسب)?\s+ورودی']
CLAIMS = [r'انتخاب عالی', r'گزینه عالی', r'موقعیت عالی', r'شگفت انگیز', r'بهترین',
          r'بی نظیر', r'بدون مشابه', r'ارزان ترین', r'سود تضمینی', r'سود قطعی',
          r'قلب شهر', r'مرکز شهر', r'منطقه محبوب', r'محله محبوب', r'لوکس', r'لاکچری',
          r'دسترسی (?:عالی|آسان)', r'منطقه (?:مرکزی|آرام)', r'محله (?:آرام|امن)',
          r'خانواده های (?:بزرگ|پرجمعیت)', r'سرمایه گذاری', r'ویو\s+ابدی',
          r'نورگیر', r'آفتاب گیر', r'عایق صدا', r'افزایش قطعی قیمت',
          r'(?:ویو|چشم انداز)\s+(?:کوه|رود|پارک)', r'در حال حاضر.*دسترس',
          r'(?:مکان|امکانات)\s+عالی', r'امکانات کامل', r'قیمت مناسب', r'ساختمان مدرن',
          r'بزرگ ترین', r'نما(?:ی|های)\s+زیبا', r'محیط آرام', r'امنیت را',
          r'(?:موقعیت|مکان|منطقه|محله)\s+مرکزی', r'امکانات شهری',
          r'پارکینگ\s+(?:اختصاصی|مسقف|مجزا)', r'آسانسور\s+(?:اختصاصی|مدرن)', r'تضمین',
          r'خانواده های کوچک', r'زوج های جوان', r'سالمندان', r'دانشجویان',
          r'(?<!\w)مدرن(?!\w)', r'دسترسی به (?:خدمات|امکانات)', r'زندگی\s+مرفه']


def issues_for(text, source, numbers):
    if not isinstance(text, str) or not text.strip() or not re.search(r'[\u0600-\u06ff]', text):
        return [{'kind': 'empty_or_non_persian'}]
    output, original = normal(text), normal(source)
    problems = []
    typed = re.search(r'(?:^|\n)نوع معامله و ملک\s*[:：]\s*([^\n]+)', source)
    if typed:
        type_text = normal(typed[1])
        for original_trade, wrong_trade in (('فروش', 'اجاره'), ('اجاره', 'فروش')):
            if original_trade in type_text and wrong_trade in output and wrong_trade not in original:
                problems.append({'kind':'trade_type', 'field':'نوع معامله', 'expected':original_trade})
        for property_type in ('آپارتمان', 'مغازه'):
            if property_type in type_text and property_type not in output:
                problems.append({'kind':'property_type', 'field':'نوع ملک', 'expected':property_type})
    if numbers(text) != numbers(source):
        problems.append({'kind': 'numbers', 'missing': sorted(numbers(source)-numbers(text)),
                         'unexpected': sorted(numbers(text)-numbers(source))})
    expected = fields(source)
    actual = fields(text)
    for field, value in expected.items():
        if field == 'منطقه':
            compact = lambda v: re.sub(r'[\s()،-]', '', normal(v))
            if compact(value) not in compact(output):
                problems.append({'kind': 'required_location', 'field': field, 'expected': value})
            continue
        contextual = lambda val: 'طبقه ' + val if field == 'طبقه' else val + ' اتاق' if field == 'اتاق' else val
        expected_numbers = numbers(contextual(value))
        actual_value = actual.get(field, '')
        actual_numbers = numbers(contextual(actual_value))
        # Free-form area/room/floor recognition handles the usual prose shape.
        if expected_numbers and expected_numbers != actual_numbers:
            problems.append({'kind': 'field_value', 'field': field, 'expected': value})
        if field in {'قیمت', 'ودیعه', 'اجاره'}:
            units = re.findall(r'میلیارد|میلیون|هزار|تومان|ریال', value)
            actual_units = re.findall(r'میلیارد|میلیون|هزار|تومان|ریال', actual_value)
            if set(units) != set(actual_units):
                problems.append({'kind': 'price_unit', 'field': field, 'expected': value})
    for options in AMENITIES:
        pattern = r'(?<!\w)(?:' + '|'.join(map(re.escape, options)) + r')(?!\w)'
        found = re.search(pattern, output)
        if found and not re.search(pattern, original):
            problems.append({'kind': 'unconfirmed_amenity', 'remove': found[0]})
        if found:
            for option in options:
                negative = r'(?:' + re.escape(option) + r'\s*[:：]?\s*(?:ندارد|نیست)|(?:بدون|فاقد)\s+' + re.escape(option) + ')'
                if re.search(negative, original) and not re.search(negative, output):
                    problems.append({'kind': 'negative_amenity', 'expected': option + ' ندارد'})
    for pattern in ARCHITECTURE + CLAIMS:
        found = re.search(pattern, output)
        if found and not re.search(pattern, original):
            problems.append({'kind': 'unconfirmed_claim', 'remove': found[0]})
    if sum(bool(re.search(pattern, output)) for pattern in ARCHITECTURE) > 3:
        problems.append({'kind': 'too_many_highlighted_advantages', 'maximum': 3})
    return problems
