"""V3 invariants grounded in the original ten sources and real failure cases."""
import json
from pathlib import Path
import unittest
from core.content_property import prepare, render, LABELS
from core.content_copy import parse_copy
from core.content_quality import QualityError
from core import content_creator as creator

RAW='نوع معامله و ملک: فروش آپارتمان\nمنطقه: ولیعصر\nمتراژ: ۱۲۰ مترمربع\nقیمت: ۸ میلیارد تومان\nطبقه واحد: ۲\nتعداد طبقات ساختمان: ۵ طبقه\nتعداد اتاق: ۳\nسال ساخت: ۱۳۹۵\nنوع سند: شش دانگ\nامکانات صریح: پارکینگ، آسانسور'
CTA='برای دریافت جزئیات و هماهنگی بازدید تماس بگیرید.'


def copy(key='parking',text='پارکینگ برای توقف خودرو است.'):
    return json.dumps({'benefits':[{'id':key,'text':text}],'cta':CTA},ensure_ascii=False)


class V3Tests(unittest.TestCase):
    def test_floor_and_building_count_are_separate_and_verbatim(self):
        prop=prepare(RAW)
        output=render(prop,parse_copy(copy(),prop))
        self.assertIn('طبقهٔ ۲',output)
        self.assertIn('ساختمانی با ۵ طبقه',output)

    def test_all_original_ten_sources_survive_rendering(self):
        root=Path(__file__).resolve().parents[1]
        fixtures=json.loads((root/'artifacts/content-creator-benchmark/fixtures.json').read_text(encoding='utf-8'))
        self.assertEqual([f['code'] for f in fixtures],['59499','58836','61098','59859','60068','60896','61285','61209','58001','58629'])
        for f in fixtures:
            with self.subTest(code=f['code']):
                prop=prepare('\n'.join(k+': '+v for k,v in f['fields'].items() if k in LABELS),f['advantages'])
                output=render(prop,{'benefits':[],'cta':CTA})
                self.assertTrue(all(value in output for _,value in prop.facts))
                self.assertTrue(all(value in output for value in prop.advantages))

    def test_model_cannot_return_facts(self):
        p=prepare(RAW)
        for change in ({'A':{'طبقه واحد':'۹'}},{'title':'آپارتمان لوکس'},{'price':'۵ تومان'}):
            with self.subTest(change=change),self.assertRaises(QualityError):
                parse_copy(json.dumps({'benefits':[],'cta':CTA,**change}),p)

    def test_numeric_claims_in_c_forbidden(self):
        for text in ('پارکینگ ۲ خودرو دارد.','پارکینگ 2 خودرو دارد.','پارکینگ ٢ خودرو دارد.'):
            with self.assertRaises(QualityError):parse_copy(copy(text=text),prepare(RAW))

    def test_floor_reinterpretation_forbidden(self):
        for text in ('ساختمان دوطبقه است.','این واحد در طبقه سوم است.'):
            with self.assertRaises(QualityError):parse_copy(copy(text=text),prepare(RAW))

    def test_unconfirmed_qualifiers_forbidden(self):
        for text in ('پارکینگ اختصاصی است.','پارکینگ لوکس و مدرن است.','پارکینگ ممتاز است.','پارکینگ امنیت را تضمین می‌کند.'):
            with self.assertRaises(QualityError):parse_copy(copy(text=text),prepare(RAW))

    def test_unselected_amenity_and_architecture_forbidden(self):
        for key in ('pool','master','ceiling_high'):
            with self.assertRaises(QualityError):parse_copy(copy(key=key),prepare(RAW))

    def test_wrong_neighborhood_forbidden_in_c(self):
        with self.assertRaises(QualityError):parse_copy(copy(text='پارکینگ در رشدیه قرار دارد.'),prepare(RAW))

    def test_uncertain_benefit_meaning_rejected(self):
        with self.assertRaises(QualityError):parse_copy(copy(text='پارکینگ امکان شارژ خودرو دارد.'),prepare(RAW))

    def test_negative_amenity_is_preserved_not_marketed(self):
        p=prepare(RAW.replace('پارکینگ، آسانسور','پارکینگ ندارد'))
        self.assertNotIn('parking',dict(p.benefits))
        self.assertIn('پارکینگ ندارد',render(p,{'benefits':[],'cta':CTA}))

    def test_total_and_per_metre_prices_both_preserved(self):
        p=prepare(RAW+'\nقیمت متری: ۶۶٬۶۶۶٬۶۶۷ تومان')
        output=render(p,parse_copy(copy(),p))
        self.assertIn('قیمت: ۸ میلیارد تومان',output)
        self.assertIn('قیمت متری: ۶۶٬۶۶۶٬۶۶۷ تومان',output)

    def test_duplicate_input_is_not_duplicated_in_payload(self):
        self.assertEqual(creator.build_messages(RAW),creator.build_messages(RAW+'\n'+RAW))

    def test_conflicting_input_rejected_without_guessing(self):
        with self.assertRaises(QualityError):prepare(RAW+'\nطبقه: ۹')

    def test_partial_property_accepted_without_guessing_missing_fields(self):
        prop=prepare('متراژ: ۱۲۰ مترمربع')
        output=render(prop,{'benefits':[],'cta':CTA})
        self.assertIn('۱۲۰ مترمربع',output)
        self.assertNotIn('منطقه',dict(prop.facts))

    def test_json_schema_wrong_types_and_unknown_ids_rejected(self):
        for value in ('[]','{}',json.dumps({'benefits':[{'id':[],'text':'پارکینگ'}],'cta':CTA})):
            with self.assertRaises(QualityError):parse_copy(value,prepare(RAW))

    def test_maximum_three_benefits_and_no_duplicate_ids(self):
        item={'id':'parking','text':'پارکینگ برای توقف خودرو است.'}
        with self.assertRaises(QualityError):parse_copy(json.dumps({'benefits':[item]*4,'cta':CTA}),prepare(RAW))

    def test_supported_use_of_ordinary_amenity(self):
        self.assertTrue(parse_copy(copy(),prepare(RAW)))
        self.assertTrue(parse_copy(copy('elevator','آسانسور برای جابجایی بین طبقات است.'),prepare(RAW)))

    def test_no_invented_prices_on_unpriced_property(self):
        p=prepare(RAW.replace('قیمت: ۸ میلیارد تومان\n',''))
        self.assertNotIn('قیمت',render(p,parse_copy(copy(),p)))

    def test_selected_advantage_remains_literal_and_current(self):
        p=prepare(RAW,'پذیرایی بزرگ و یکدست')
        self.assertIn('reception_large_uniform',dict(p.benefits))
        self.assertIn('پذیرایی بزرگ و یکدست',render(p,parse_copy(copy('reception_large_uniform','پذیرایی بزرگ برای چیدمان مبلمان است.'),p)))

    def test_unparsed_numeric_fact_rejected_without_loss(self):
        with self.assertRaises(QualityError):prepare(RAW+'\nعرض گذر: ۱۹ متر')

    def test_unparsed_non_numeric_fact_not_silently_omitted(self):
        with self.assertRaises(QualityError):prepare('آپارتمان ۱۲۰ متری در ولیعصر، آشپزخانه جزیره‌ای')

    def test_usd_estimates_preserve_currency_provenance(self):
        from core.content_costs import estimate_usd
        self.assertEqual(estimate_usd({'cost_usd':0.1})['cost_currency_basis'],'provider_cost_usd')
        self.assertEqual(estimate_usd({'cost':0.2,'currency':'USD'})['estimated_cost_usd'],0.2)
        self.assertIn('unverified',estimate_usd({'cost':0.2})['cost_currency_basis'])
        self.assertEqual(estimate_usd({'cost':20,'currency':'IRT'}),{})

    def test_all_reviewed_feature_examples_pass_their_own_gate(self):
        from core.content_property import EXAMPLES, Property
        for key,text in EXAMPLES.items():
            with self.subTest(key=key):
                prop=Property((('نوع معامله و ملک','آپارتمان'),),(),((key,key),))
                self.assertTrue(parse_copy(copy(key,text),prop))

    def test_fenced_json_is_still_checked_for_fabrication(self):
        p=prepare(RAW)
        self.assertTrue(parse_copy('```json\n'+copy()+'\n```',p))
        with self.assertRaises(QualityError) as caught:
            parse_copy('```json\n'+copy(text='پارکینگ بدون نگرانی فراهم است.')+'\n```',p)
        self.assertEqual(caught.exception.issues[0]['id'],'parking')
        self.assertIn('expected',caught.exception.issues[0])

    def test_english_and_spelled_counts_in_copy_are_rejected(self):
        for text in ('پارکینگ درhouse است.','یک پارکینگ دارد.'):
            with self.assertRaises(QualityError):parse_copy(copy(text=text),prepare(RAW))

    def test_correction_can_send_only_previous_c_not_previous_facts(self):
        messages=creator.build_messages(RAW,previous=copy(),correction='کوتاه‌تر بنویس')
        payload=json.loads(messages[1]['content'])
        self.assertNotIn('ولیعصر',payload['previous'])
        self.assertNotIn('میلیارد',payload['previous'])
        self.assertIn('parking',payload['previous'])

    def test_known_provider_preamble_is_formatting_not_property_text(self):
        prefix="Based on the provided information, here's the JSON object:\n\n```json\n"
        p=prepare(RAW)
        self.assertTrue(parse_copy(prefix+copy()+'\n```',p))
        with self.assertRaises(QualityError):
            parse_copy(prefix+copy('pool','استخر دارد.')+'\n```',p)


if __name__=='__main__':
    unittest.main(verbosity=2)
