"""V4 value writing must never weaken V3 immutable facts or bounded repair."""
import json
import unittest
from unittest.mock import patch
from core import content_creator as creator
from core.content_copy import parse_copy
from core.content_property import prepare,render
from core.content_quality import QualityError
from core.content_style import eligible_examples,is_obvious,validate_style,VALUE_EXAMPLES,title_for
from scripts.test_content_creator_v3 import RAW,CTA


def check(prop,benefits):
    value=json.dumps({'benefits':benefits,'cta':CTA},ensure_ascii=False)
    data=parse_copy(value,prop,require_benefit=False,examples=eligible_examples(prop))
    validate_style(data,prop)
    return data


class StyleTests(unittest.TestCase):
    def test_human_review_titles_preserve_area_and_confirmed_advantage(self):
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        saved=json.loads((root/'artifacts/content-creator-v4/acceptance/benchmark.json').read_text(encoding='utf-8'))
        for code in ('59499','58836','59859'):
            row=next(r for r in saved['rows'] if r['code']==code)
            prop=prepare(row['input'],row['advantages'])
            title=title_for(prop)
            self.assertIn(dict(prop.facts)['متراژ'],title)
            if code=='59499':self.assertIn('بازسازی شده',title)
            if code=='59859':self.assertIn('اتاق مستر',title)
            if code=='58836':self.assertNotIn('؛',title)

    def test_definitions_rejected(self):
        for text in ('پارکینگ، جای توقف خودرو را فراهم می‌کند.',
                     'آسانسور، جابه‌جایی بین طبقات را آسان‌تر می‌کند.',
                     'انباری، فضایی برای نگهداری وسایل در اختیار شما می‌گذارد.',
                     'اتاق خواب برای استراحت استفاده می‌شود.'):
            with self.subTest(text=text):self.assertTrue(is_obvious(text))

    def test_ordinary_amenities_need_no_sentence(self):
        p=prepare(RAW)
        self.assertEqual(eligible_examples(p),{})
        result=render(p,check(p,[]))
        self.assertIn('پارکینگ، آسانسور',result)
        self.assertNotIn('توقف خودرو',result)

    def test_elevator_uses_unit_floor_not_building_floor_count(self):
        p=prepare(RAW.replace('طبقه واحد: ۲','طبقه واحد: ۱').replace('۵ طبقه','۱۰ طبقه'))
        self.assertNotIn('elevator',eligible_examples(p))
        p=prepare(RAW.replace('طبقه واحد: ۲','طبقه واحد: ۴'))
        self.assertIn('elevator',eligible_examples(p))
        check(p,[{'id':'elevator','text':VALUE_EXAMPLES['elevator']}])

    def test_master_is_direct_not_bathroom_definition(self):
        p=prepare(RAW.replace('پارکینگ، آسانسور','اتاق مستر'))
        check(p,[{'id':'master','text':VALUE_EXAMPLES['master']}])
        with self.assertRaises(QualityError):check(p,[{'id':'master','text':'اتاق مستر دارای سرویس متصل است.'}])

    def test_selected_architecture_allows_short_list_without_forced_prose(self):
        p=prepare(RAW,'پذیرایی بزرگ و یکدست')
        check(p,[])
        self.assertIn('پذیرایی بزرگ و یکدست',render(p,check(p,[])))
        check(p,[{'id':'reception_large_uniform','text':VALUE_EXAMPLES['reception_large_uniform']}])

    def test_unselected_amenities_and_adjectives_rejected(self):
        p=prepare(RAW,'پذیرایی بزرگ و یکدست')
        for key,text in [('pool','استخر دارد.'),('parking','پارکینگ برای خودرو است.'),
                         ('reception_large_uniform','پذیرایی لوکس و خاص است.'),
                         ('reception_large_uniform','پذیرایی برای سه اتاق مناسب است.')]:
            with self.subTest(key=key,text=text),self.assertRaises(QualityError):
                check(p,[{'id':key,'text':text}])

    def test_render_keeps_all_exact_values_and_floor_roles(self):
        p=prepare(RAW)
        output=render(p,check(p,[]))
        for _,value in p.facts:self.assertIn(value,output)
        self.assertIn('طبقهٔ ۲ ساختمانی با ۵ طبقه',output)
        self.assertLessEqual(len(title_for(p).split()),12)

    def test_full_guide_not_sent(self):
        from pathlib import Path
        full=Path(creator.TRAINING_PATH).read_text(encoding='utf-8')
        messages=creator.build_messages(RAW)
        self.assertNotEqual(full,messages[0]['content'])
        self.assertIn('Never write dictionary definitions',messages[0]['content'])
        self.assertEqual(len(messages),2)

    def test_observed_provider_wrappers_never_bypass_claim_checks(self):
        p=prepare(RAW)
        for phrase in ("JSON object", "JSON object following your guidelines", "output"):
            prefix="Based on the provided data, here's the "+phrase+":\n\n```json\n"
            valid=json.dumps({'benefits':[],'cta':CTA},ensure_ascii=False)
            self.assertEqual(parse_copy(prefix+valid+'\n```',p,require_benefit=False,examples={})['benefits'],[])
            invalid=json.dumps({'benefits':[{'id':'pool','text':'استخر دارد.'}],'cta':CTA},ensure_ascii=False)
            with self.assertRaises(QualityError):parse_copy(prefix+invalid+'\n```',p,require_benefit=False,examples={})
            wrapped=prefix+valid+"\n```\nI've shortened the text as requested."
            self.assertEqual(parse_copy(wrapped,p,require_benefit=False,examples={})['benefits'],[])
            with self.assertRaises(QualityError):parse_copy(wrapped+'\n```json\n'+valid+'\n```',p,require_benefit=False,examples={})

    def test_compiled_prompt_matches_authoritative_version(self):
        import hashlib
        from pathlib import Path
        source=Path(creator.TRAINING_PATH).read_text(encoding='utf-8')
        block=source.split('<!-- content-runtime:v4:start -->')[1].split('<!-- content-runtime:v4:end -->')[0].strip()
        runtime=creator.load_training()
        self.assertEqual(block,runtime)
        manifest=json.loads(Path(creator.RUNTIME_PATH).with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(hashlib.sha256(runtime.encode()).hexdigest(),manifest['runtime_sha256'])
        self.assertLessEqual(manifest['runtime_tokens'],750)


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_forced_definition_or_retry(self):
        async def completion(messages,**kwargs):
            value=json.dumps({'benefits':[],'cta':CTA},ensure_ascii=False)
            kwargs['validate'](value)
            return value
        with patch.object(creator.ai_provider,'chat_completion',side_effect=completion) as call:
            result=await creator.generate(RAW)
        self.assertTrue(result['ok'])
        self.assertEqual(call.call_count,1)
        self.assertEqual(result['retry_count'],0)

    async def test_invalid_value_has_one_targeted_repair_only(self):
        captured=[]
        async def completion(messages,**kwargs):
            captured.append(messages)
            value=json.dumps({'benefits':[{'id':'parking','text':'پارکینگ برای پارک خودرو است.'}],'cta':CTA},ensure_ascii=False)
            kwargs['validate'](value)
            return value
        with patch.object(creator.ai_provider,'chat_completion',side_effect=completion):
            result=await creator.generate(RAW)
        self.assertFalse(result['ok'])
        self.assertEqual(len(captured),2)
        self.assertEqual(result['retry_count'],1)
        self.assertNotIn(RAW,captured[1][-1]['content'])
        self.assertEqual(captured[0][0],captured[1][0])


if __name__=='__main__':unittest.main()
