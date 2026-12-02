"""Free-text extraction, grounded rendering and conversation regressions; offline."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from core import content_creator as creator
from core.content_analysis import analyze, parse_analysis
from core.content_property import prepare, render, PropertyError
from core.content_style import VALUE_EXAMPLES, eligible_examples, validate_style
from core.content_copy import parse_copy
from core.content_quality import QualityError
from scripts.test_content_creator_v3 import CTA, RAW

FREE = ('آپارتمان ۱۵۰ متری در ولیعصر، دو خواب، طبقه ۵ از ۷، ساخت ۱۴۰۰، '
        'قیمت ۲۴ میلیارد؛ پذیراییش بزرگ و یکدسته؛ همه اتاق‌ها مسترن؛ '
        'آشپزخانه جزیره‌ای؛ پارکینگ ندارد')


def extracted():
    return {'facts': {'نوع معامله و ملک': 'آپارتمان', 'منطقه': 'ولیعصر',
            'متراژ': '۱۵۰', 'تعداد اتاق': 'دو', 'طبقه واحد': '۵',
            'تعداد طبقات ساختمان': '۷', 'سال ساخت': '۱۴۰۰', 'قیمت': '۲۴ میلیارد'},
            'features': [{'id': 'reception_large_uniform', 'text': 'پذیراییش بزرگ و یکدسته'},
                         {'id': 'all_bedrooms_master', 'text': 'همه اتاق‌ها مسترن'},
                         {'id': '', 'text': 'آشپزخانه جزیره‌ای'},
                         {'id': '', 'text': 'پارکینگ ندارد'}]}


def decode(data=None, raw=FREE):
    return parse_analysis(json.dumps(data or extracted(), ensure_ascii=False), raw)


class AnalysisTests(unittest.TestCase):
    def test_observed_provider_empty_optional_fields_are_omitted(self):
        raw='آپارتمان دوخوابه، تراس دارد و پارکینگ ندارد.'
        data={'facts':{field:'' for field in ('منطقه','محله','متراژ','قیمت','تعداد اتاق','طبقه واحد')},
              'features':[{'id':'','text':'تراس دارد و پارکینگ ندارد.'}]}
        data['facts'].update({'نوع معامله و ملک':'آپارتمان دوخوابه','سن بنا':None,'سال ساخت':'نامشخص'})
        result=decode(data,raw)
        self.assertTrue(result['ok'])
        self.assertNotIn('متراژ:',result['raw'])
        prop=prepare(result['raw'])
        output=render(prop,{'benefits':[],'cta':CTA})
        self.assertIn('پارکینگ ندارد',output)
        self.assertNotIn('مترمربع',output)
        self.assertNotIn('نامشخص',output)

    def test_partial_descriptions_need_neither_area_nor_location(self):
        samples = [
            ('آپارتمان دوخوابه، تراس دارد', {'نوع معامله و ملک': 'آپارتمان', 'تعداد اتاق': 'دو'},
             [{'id': '', 'text': 'تراس دارد'}]),
            ('در ولیعصر', {'منطقه': 'ولیعصر'}, []),
            ('۱۵۰ متری', {'متراژ': '۱۵۰'}, []),
            ('پذیرایی بزرگ و یکدست', {}, [{'id': 'reception_large_uniform', 'text': 'پذیرایی بزرگ و یکدست'}]),
            ('پارکینگ ندارد', {}, [{'id': '', 'text': 'پارکینگ ندارد'}]),
        ]
        for raw, facts, features in samples:
            with self.subTest(raw=raw):
                result=decode({'facts':facts,'features':features},raw)
                prop=prepare(result['raw'],creator.advantages_text(result['selected']))
                output=render(prop,{'benefits':[],'cta':CTA})
                self.assertTrue(result['ok'])
                self.assertNotIn('None',output)
                self.assertNotIn('این ملک دارد.',output)
                self.assertNotIn('این واحد دارد.',output)
                for absent in ('متراژ','منطقه','قیمت'):
                    if absent not in facts:self.assertNotIn(absent,dict(prop.facts))

    def test_colloquial_text_becomes_fields_and_reviewable_advantages(self):
        result = decode()
        self.assertEqual(set(result['selected']), {'reception_large_uniform', 'all_bedrooms_master'})
        p = prepare(result['raw'], creator.advantages_text(result['selected']))
        output = render(p, {'benefits': [], 'cta': CTA})
        for text in ('۱۵۰ مترمربع', '۵ ساختمانی با ۷ طبقه', 'سال ساخت: ۱۴۰۰',
                     '۲۴ میلیارد', 'آشپزخانه جزیره‌ای', 'پارکینگ ندارد', 'تمام اتاق‌خواب‌ها مستر'):
            self.assertIn(text, output)
        self.assertNotIn('تومان', output)
        self.assertNotIn('parking', dict(p.benefits))

    def test_invented_values_unparsed_numbers_and_unknown_ids_rejected(self):
        for field, value in [('منطقه', 'رشدیه'), ('متراژ', '۲۰۰'), ('قیمت', '۲۴ میلیارد تومان')]:
            data = extracted()
            data['facts'][field] = value
            with self.subTest(field=field), self.assertRaises(PropertyError):
                decode(data)
        data = extracted()
        del data['facts']['تعداد طبقات ساختمان']
        with self.assertRaises(PropertyError): decode(data)
        data = extracted()
        data['features'][0]['id'] = 'pool'
        with self.assertRaises(PropertyError): decode(data)

    def test_negative_and_uncertain_features_never_preselected(self):
        data = extracted()
        data['features'].append({'id': 'terrace_large_arrangeable', 'text': 'تراس بزرگ نیست'})
        result = decode(data, FREE + '؛ تراس بزرگ نیست')
        self.assertNotIn('terrace_large_arrangeable', result['selected'])
        self.assertIn('تراس بزرگ نیست', result['raw'])
        raw = 'منطقه ولیعصر، ۱۵۰ متری؛ شاید پذیرایی بزرگ و یکدست'
        uncertain = {'facts': {'منطقه': 'ولیعصر', 'متراژ': '۱۵۰'}, 'features': [
            {'id': 'reception_large_uniform', 'text': 'شاید پذیرایی بزرگ و یکدست'}]}
        result = decode(uncertain, raw)
        self.assertEqual(result['selected'], {})
        p = prepare(result['raw'])
        self.assertEqual(p.advantages, ())

    def test_dimensions_not_lost_when_mapping_to_button(self):
        data = extracted()
        data['features'].append({'id': 'terrace_large_arrangeable', 'text': 'تراس ۲۰ متری'})
        result = decode(data, FREE + '؛ تراس ۲۰ متری')
        self.assertIn('تراس ۲۰ متری', result['raw'])

    def test_observed_provider_empty_ids_are_classified_without_duplicate_prose(self):
        raw = 'آپارتمان ۱۵۰ متری در ولیعصر، پذیرایی بزرگ و یکدست، تراس بزرگ و قابل چیدمان، پارکینگ ندارد'
        data = {'facts': {'نوع معامله و ملک': 'آپارتمان', 'منطقه': 'ولیعصر', 'متراژ': '۱۵۰'},
                'features': [{'id': '', 'text': text} for text in
                             ('پذیرایی بزرگ و یکدست', 'تراس بزرگ و قابل چیدمان', 'پارکینگ ندارد')]}
        result = decode(data, raw)
        self.assertEqual(set(result['selected']), {'reception_large_uniform', 'terrace_large_arrangeable'})
        p = prepare(result['raw'], creator.advantages_text(result['selected']))
        output = render(p, {'benefits': [{'id': key, 'text': VALUE_EXAMPLES[key]}
                                       for key in eligible_examples(p)], 'cta': CTA})
        self.assertEqual(output.count('پذیرایی بزرگ و یکدست'), 1)
        self.assertEqual(output.count('تراس بزرگ و قابل چیدمان'), 1)
        self.assertEqual(output.count('پارکینگ ندارد'), 1)

    def test_malformed_model_output_rejected(self):
        for value in ('[]', '{}', '{"facts":[],"features":{}}', 'متن تبلیغاتی'):
            with self.subTest(value=value), self.assertRaises(PropertyError):
                parse_analysis(value, FREE)

    def test_bare_area_and_year_are_normalized_for_structured_input_too(self):
        p = prepare('منطقه: ولیعصر\nمتراژ: ۱۵۰\nسن بنا: ۱۴۰۰\nقیمت: ۲۴ میلیارد')
        out = render(p, {'benefits': [], 'cta': CTA})
        self.assertIn('ملک ۱۵۰ مترمربع در ولیعصر', out)
        self.assertIn('سال ساخت: ۱۴۰۰', out)
        self.assertNotIn('سن بنا:', out)
        self.assertNotIn('تومان', out)
        old = prepare('منطقه: ولیعصر\nمتراژ: ۱۵۰\nسن بنا: ۵ سال')
        self.assertIn(('سن بنا', '۵ سال'), old.facts)

    def test_user_reported_filler_rejected_and_direct_copy_accepted(self):
        p = prepare(RAW, 'پذیرایی بزرگ و یکدست\nتراس بزرگ و قابل چیدمان\nتمام اتاق‌خواب‌ها مستر')
        for key, text in [('reception_large_uniform', 'پذیرایی بزرگ و یکدست، دست شما را برای انتخاب چیدمان مبلمان باز می‌گذارد.'),
                          ('terrace_large_arrangeable', 'تراس بزرگ و قابل چیدمان، فرصت چیدن فضایی برای نشستن در هوای آزاد را به شما می‌دهد.'),
                          ('all_bedrooms_master', 'مستر بودن تمام اتاق‌خواب‌ها، برای کسانی که استقلال فضای شخصی را مهم می‌دانند مزیتی قابل توجه است.')]:
            with self.subTest(key=key), self.assertRaises(QualityError):
                validate_style({'benefits': [{'id': key, 'text': text}], 'cta': CTA}, p)
        data = {'benefits': [{'id': key, 'text': VALUE_EXAMPLES[key]} for key in eligible_examples(p)], 'cta': CTA}
        parsed = parse_copy(json.dumps(data, ensure_ascii=False), p, examples=eligible_examples(p))
        validate_style(parsed, p)
        output = render(p, parsed)
        self.assertNotIn('ویژگی‌ها:', output)


class AnalysisRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_property_analysis_then_final_generation(self):
        responses=iter([json.dumps({'facts':{'نوع معامله و ملک':'آپارتمان','تعداد اتاق':'دو'},
                        'features':[{'id':'','text':'تراس دارد'}]},ensure_ascii=False),
                        json.dumps({'benefits':[],'cta':CTA},ensure_ascii=False)])
        async def completion(messages,**kwargs):
            text=next(responses)
            kwargs['validate'](text)
            return text
        with patch.object(creator.ai_provider,'chat_completion',side_effect=completion):
            analyzed=await analyze('آپارتمان دوخوابه، تراس دارد')
            self.assertTrue(analyzed['ok'])
            result=await creator.generate(analyzed['raw'])
        self.assertTrue(result['ok'])
        self.assertIn('دو اتاق',result['text'])
        self.assertIn('تراس دارد',result['text'])
        self.assertNotIn('مترمربع',result['text'])
        self.assertNotIn('قیمت:',result['text'])

    async def test_extraction_has_only_one_repair_and_keeps_original_source(self):
        messages_seen = []
        async def completion(messages, **kwargs):
            messages_seen.append(list(messages))
            text = '{}'
            kwargs['validate'](text)
            return text
        with patch.object(creator.ai_provider, 'chat_completion', side_effect=completion):
            result = await analyze(FREE)
        self.assertFalse(result['ok'])
        self.assertEqual(len(messages_seen), 2)
        self.assertEqual(messages_seen[0][1], messages_seen[1][1])

    async def test_observed_english_commentary_accepted_without_unnecessary_repair(self):
        responses = iter([json.dumps(extracted(), ensure_ascii=False) + '\nExplanation: source facts.',
                          json.dumps(extracted(), ensure_ascii=False)])
        async def completion(messages, **kwargs):
            text = next(responses)
            kwargs['validate'](text)
            return text
        with patch.object(creator.ai_provider, 'chat_completion', side_effect=completion):
            result = await analyze(FREE)
        self.assertTrue(result['ok'])
        self.assertEqual([row['ok'] for row in result['attempts']], [True])

    async def test_real_validation_callback_and_provider_errors(self):
        async def completion(messages, **kwargs):
            self.assertIn(FREE, json.loads(messages[1]['content'])['text'])
            self.assertGreater(kwargs['max_output_tokens'], 450)
            text = json.dumps(extracted(), ensure_ascii=False)
            kwargs['validate'](text)
            return text
        with patch.object(creator.ai_provider, 'chat_completion', side_effect=completion) as call:
            result = await analyze(FREE)
        self.assertTrue(result['ok'])
        self.assertEqual(call.call_count, 1)
        with patch.object(creator.ai_provider, 'chat_completion', side_effect=creator.ai_provider.AIError('timeout')):
            self.assertEqual((await analyze(FREE))['error_code'], 'timeout')

    async def test_cancellation_propagates(self):
        with patch.object(creator.ai_provider, 'chat_completion', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError): await analyze(FREE)


if __name__ == '__main__':
    unittest.main()
