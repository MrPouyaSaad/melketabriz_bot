"""Acquire published property fixtures through the existing isolated test adapter."""
import json
import os
import re
import sys
import hashlib
from pathlib import Path

os.environ.update(BOT_ENVIRONMENT='test', BOT_RUNTIME_ID='test_bot',
    BOT_RUNTIME_ALLOWED_IDS='test_bot', BOT_RUNTIME_DISABLED_IDS='tenant_001,sales_bot',
    ADVISOR24_PUBLISHING_DRY_RUN='true', ADVISOR24_AUTO_SCHEMA='0', BOT_MOCK_DATA='')

from bot import api_client


def main():
    if '--examples' in sys.argv:
        return real_examples()
    if '--cached' in sys.argv:
        return cached_fixtures()
    result = api_client.fetch_properties({}, page=1, limit=60)
    if not result.get('status') or not result.get('list'):
        raise RuntimeError('Real published source unavailable; no synthetic substitutions')
    rows = result['list']
    print('published_rows=', len(rows))
    print('raw_keys=', list(rows[0]))
    parsed = [api_client.parse_property(row) for row in rows]
    print('parsed_keys=', list(parsed[0]))
    # Only public property attributes; exclude owners, contacts, exact addresses,
    # images and raw descriptions which may contain private contact information.
    allowed = {'code', 'title', 'city', 'area', 'area_name', 'space', 'price', 'totalPrice',
        'rooms', 'age', 'year', 'construction_year', 'floor', 'parking', 'elevator',
        'warehouse', 'ptype', 'trade', 'deposit', 'rent', 'build_year', 'inputs'}
    safe = [{k: v for k, v in row.items() if k in allowed} for row in parsed]
    output = Path('artifacts/content-creator-benchmark')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'source-candidates.json').write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding='utf-8')
    print('public_fixtures_saved=', len(safe))


def cached_fixtures():
    """Use genuine saved Share snapshots; do not imply present availability."""
    path = Path('share_cache.json')
    source = json.loads(path.read_text(encoding='utf-8-sig'))
    labels = {'متراژ', 'طبقه', 'تعداد اتاق', 'سال ساخت', 'قیمت', 'ودیعه', 'اجاره',
              'کل طبقات', 'تعداد واحد در طبقه', 'نوع سند', 'نوع ساخت', 'موقعیت'}
    records = {}
    for key, text in source.items():
        match = re.search(r'(\d+)$', key)
        if not match or not isinstance(text, str):
            continue
        code = match[1]
        title = next((line.strip('💥 *') for line in text.splitlines() if line.startswith('💥')), '')
        if not title or 'در ' not in title:
            continue
        fields = {'نوع معامله و ملک': title.split(' در ', 1)[0], 'منطقه': title.split(' در ', 1)[1]}
        amenities = []
        for line in text.splitlines():
            if line.startswith(('🔸', '💰')):
                for part in line.strip('🔸💰 *').split('|'):
                    label, sep, value = part.partition(':')
                    if sep and label.strip() in labels and value.strip():
                        fields[label.strip()] = value.strip(' *')
                if ':' not in line and line.startswith('🔸'):
                    amenities.extend(part.strip('🔸 *') for part in line.split('|'))
        if not fields.get('متراژ'):
            continue
        fields['امکانات صریح'] = '، '.join(amenities)
        records[code] = {'code': code, 'source': f'https://melketabriz.com/p/{code}',
            'provenance': 'existing_saved_share_snapshot_not_current_availability',
            'source_sha256': hashlib.sha256(text.encode()).hexdigest(), 'fields': fields,
            'advantages': 'اتاق مستر' if any('مستر' in value for value in amenities) else ''}
    # Diverse floor/area/region/price first, deterministic codes for repeatability.
    values = sorted(records.values(), key=lambda row: (row['fields']['منطقه'], row['fields']['متراژ']))
    output = Path('artifacts/content-creator-benchmark')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'source-candidates.json').write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding='utf-8')
    print('genuine_cached_public_records=', len(values))
    for row in values:
        print(json.dumps({'code': row['code'], 'fields': row['fields'], 'advantages': row['advantages']}, ensure_ascii=True))


BENCHMARK_CODES = ['59499', '58836', '61098', '59859', '60068', '60896', '61285', '61209', '58001', '58629']


def real_examples():
    candidates = json.loads(Path('artifacts/content-creator-benchmark/source-candidates.json').read_text(encoding='utf-8'))
    selected = [next(row for row in candidates if row['code'] == code) for code in BENCHMARK_CODES]
    path = Path('docs/content_creator_training.md')
    original = path.read_text(encoding='utf-8').split('<!-- real-examples:start -->')[0].rstrip()
    parts = ['\n\n<!-- real-examples:start -->\n## ۱۷. ده تبدیل آموزشی از فایل‌های واقعی\n',
        'منبع: نسخهٔ ذخیره‌شدهٔ Share در پروژه؛ متن‌های زیر بازنویسی آموزشی تحریریه‌اند، نه خروجی مدل و نه تأیید قیمت یا موجودی امروز. هر مثال فقط از دادهٔ فایل خودش استفاده می‌کند.\n']
    openings = [
        'آپارتمانی بازسازی‌شده در آخر عباسی، با آسانسور، پارکینگ و انباری.',
        'پارکینگ و آسانسور از امکانات این فایل در آخونی‌اند.',
        'انباری این واحد فضایی برای نگهداری وسایل در اختیار ساکن می‌گذارد.',
        'مستر بودن یکی از اتاق‌ها، امکان استفاده از سرویس همان اتاق را فراهم می‌کند.',
        'آپارتمان ۷۱ متری بارنج؛ دو اتاق در طبقهٔ چهارم.',
        'آسانسور، پارکینگ و انباری در مشخصات این واحد شمس تبریزی معرفی شده‌اند.',
        'دو اتاق در آپارتمان ۹۱ متری عباسی، به همراه آسانسور و پارکینگ.',
        'این آپارتمان قره آقاج در طبقهٔ اول معرفی شده است.',
        'مغازهٔ ۷۵ متری با عنوان تجاری‌خدماتی در مارالان.',
        '۱۳۵ متر مساحت در ولیعصر، به همراه دو اتاق و پارکینگ.'
    ]
    ctas = ['برای جزئیات بیشتر و هماهنگی بازدید تماس بگیرید.',
            'اگر این مشخصات با نیاز شما هماهنگ است، برای بازدید هماهنگ کنید.',
            'جزئیات تکمیلی و زمان بازدید را از مشاور بپرسید.',
            'برای آشنایی بیشتر با ملک و تعیین زمان بازدید در ارتباط باشید.']
    for index, row in enumerate(selected, 1):
        f = row['fields']
        kind = 'مغازه' if 'مغازه' in f['نوع معامله و ملک'] else 'آپارتمان'
        ad = openings[index-1] + f" این {kind} به مساحت {f['متراژ']} در {f['منطقه']} برای فروش معرفی می‌شود."
        if f.get('طبقه'): ad += ' واحد در طبقهٔ '+f['طبقه']+' قرار دارد.'
        if f.get('تعداد اتاق'): ad += ' تعداد اتاق‌های آن '+f['تعداد اتاق']+' است.'
        if f.get('سال ساخت'): ad += ' سال ساخت ملک '+f['سال ساخت']+' است.'
        if f.get('امکانات صریح'): ad += ' امکانات ثبت‌شده شامل ' + f['امکانات صریح'] + ' است.'
        if row['advantages']: ad += ' اتاق مستر، سرویس اختصاصی همان اتاق را در اختیار ساکن قرار می‌دهد.'
        if f.get('قیمت'): ad += ' قیمت اعلام‌شده ' + f['قیمت'] + ' است.'
        ad += ' ' + ctas[(index-1) % len(ctas)]
        raw = '؛ '.join(k + ': ' + f[k] for k in ('منطقه', 'متراژ', 'طبقه', 'تعداد اتاق', 'سال ساخت', 'قیمت', 'امکانات صریح') if f.get(k))
        parts.append(f"\n### مثال {index} — [فایل {row['code']}]({row['source']})\n\nورودی واقعی: {raw}\n\nبازنویسی مناسب: {ad}\n\nمرز ادعا: از نام محله، جهت یا تجهیزات هیچ ویژگی مستقل، سود یا کیفیت تأییدنشده نتیجه گرفته نمی‌شود.\n")
    path.write_text(original + ''.join(parts), encoding='utf-8')
    Path('artifacts/content-creator-benchmark/fixtures.json').write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding='utf-8')
    print('real_training_examples=', len(selected))


if __name__ == '__main__':
    main()
