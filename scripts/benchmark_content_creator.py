"""Real NeMo requests over ten genuine saved property snapshots; no AI evaluator."""
import asyncio
import json
import os
import hashlib
from pathlib import Path

os.environ.update(BOT_ENVIRONMENT='test', BOT_RUNTIME_ID='test_bot',
    BOT_RUNTIME_ALLOWED_IDS='test_bot', BOT_RUNTIME_DISABLED_IDS='tenant_001,sales_bot',
    ADVISOR24_PUBLISHING_DRY_RUN='true', ADVISOR24_AUTO_SCHEMA='0')

from core import content_creator as creator
from core.content_quality import issues_for
from core.content_tokens import count_tokens
from scripts.verify_local_test_bot import main as preflight

OUTPUT = Path('artifacts/content-creator-benchmark')
QUALITY_HASH = hashlib.sha256(Path('core/content_quality.py').read_bytes()).hexdigest()
FIELDS = ('نوع معامله و ملک', 'منطقه', 'متراژ', 'تعداد اتاق', 'طبقه', 'سال ساخت',
          'قیمت', 'ودیعه', 'اجاره', 'نوع سند', 'امکانات صریح')


async def run():
    if preflight() != 0:
        raise RuntimeError('test preflight failed')
    assert os.getenv('CONTENT_CREATION_API_KEY', '').strip(), 'Content credential unavailable'
    fixtures = json.loads((OUTPUT/'fixtures.json').read_text(encoding='utf-8'))
    pilot = os.getenv('CONTENT_BENCHMARK_PILOT', '')
    if pilot:
        fixtures = [row for row in fixtures if row['code'] == pilot]
        assert len(fixtures) == 1
    original = creator.ai_provider.chat_completion
    drafts = []

    async def observed(messages, **kwargs):
        assert messages[0]['content'] == creator.load_training()
        check = kwargs['validate']
        def inspect(text):
            drafts.append(text)
            check(text)
        kwargs['validate'] = inspect
        return await original(messages, **kwargs)

    creator.ai_provider.chat_completion = observed
    rows = []
    try:
        for fixture in fixtures:
            drafts.clear()
            fields = fixture['fields']
            raw = '\n'.join(key+': '+fields[key] for key in FIELDS if fields.get(key))
            advantages = fixture['advantages']
            result = await creator.generate(raw, advantages=advantages)
            final = result.get('text') or (drafts[-1] if drafts else '')
            problems = issues_for(final, raw+'\n'+advantages, creator.numeric_facts) if final else [{'kind':'no_output'}]
            row = {**fixture, 'input': raw, 'raw_outputs': list(drafts), 'output': final,
                   'result': result, 'factual_gate_pass': bool(result.get('ok')) and not problems,
                   'issues': problems, 'quality_score': None, 'score_components': None}
            rows.append(row)
            report = {'model': creator.ai_provider.MODEL, 'runtime_tokens': count_tokens(creator.load_training()),
                'runtime_sha256': hashlib.sha256(creator.load_training().encode()).hexdigest(),
                'quality_code_sha256': QUALITY_HASH,
                'full_training_tokens': count_tokens(creator.TRAINING_PATH.read_text(encoding='utf-8')),
                'source': 'genuine_saved_share_snapshots; current source timed out; not current market availability',
                'scoring': 'editorial review pending; no separate evaluator API request', 'rows': rows}
            filename = 'benchmark-pilot.json' if pilot else 'benchmark.json'
            (OUTPUT/filename).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'code': fixture['code'], 'ok': result.get('ok'),
                'retry_count': result.get('retry_count'), 'usage': result.get('usage_totals'),
                'issue_kinds': [p['kind'] for p in problems]}), flush=True)
    finally:
        creator.ai_provider.chat_completion = original


if __name__ == '__main__':
    asyncio.run(run())
