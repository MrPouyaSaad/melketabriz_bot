"""Same immutable ten sources, real V3 provider calls; never overwrites V2."""
import asyncio
import hashlib
import json
import os
from pathlib import Path

os.environ.update(BOT_ENVIRONMENT='test',BOT_RUNTIME_ID='test_bot',BOT_RUNTIME_ALLOWED_IDS='test_bot',
    BOT_RUNTIME_DISABLED_IDS='tenant_001,sales_bot',ADVISOR24_PUBLISHING_DRY_RUN='true',ADVISOR24_AUTO_SCHEMA='0')
from core import content_creator as creator
from core.content_property import prepare, LABELS
from core.content_tokens import count_tokens
from scripts.verify_local_test_bot import main as preflight

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'artifacts/content-creator-v3'
IMPLEMENTATION_HASH=hashlib.sha256(b''.join((ROOT/path).read_bytes() for path in
    ('core/content_runtime.py','core/content_property.py','core/content_copy.py'))).hexdigest()


async def run():
    assert preflight()==0
    assert os.getenv('CONTENT_CREATION_API_KEY','').strip(), 'content credential missing'
    source=ROOT/'artifacts/content-creator-benchmark/fixtures.json'
    fixtures=json.loads(source.read_text(encoding='utf-8'))
    pilot=os.getenv('CONTENT_V3_PILOT','')
    codes=os.getenv('CONTENT_V3_CODES','')
    if pilot:
        fixtures=[row for row in fixtures if row['code']==pilot]
        assert len(fixtures)==1
    if codes:
        requested=codes.split(',')
        fixtures=[row for row in fixtures if row['code'] in requested]
        assert len(fixtures)==len(requested)
    OUT.mkdir(parents=True,exist_ok=True)
    completion=creator.ai_provider.chat_completion
    drafts=[]
    async def observe(messages,**kwargs):
        assert messages[0]['content']==creator.load_training()
        check=kwargs['validate']
        def validate(text):
            drafts.append(text)
            check(text)
        kwargs['validate']=validate
        return await completion(messages,**kwargs)
    creator.ai_provider.chat_completion=observe
    rows=[]
    try:
        for fixture in fixtures:
            drafts.clear()
            raw='\n'.join(k+': '+v for k,v in fixture['fields'].items() if k in LABELS)
            prop=prepare(raw,fixture['advantages'])
            result=await creator.generate(raw,advantages=fixture['advantages'])
            rows.append({**fixture,'input':raw,'groups':prop.groups(),'raw_outputs':list(drafts),
                'output':result.get('text',''),'result':result,'editorial_score':None,'human_review':None})
            report={'model':creator.ai_provider.MODEL,'runtime_tokens':count_tokens(creator.load_training()),
                'implementation_sha256':IMPLEMENTATION_HASH,
                'runtime_sha256':hashlib.sha256(creator.load_training().encode()).hexdigest(),
                'fixture_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
                'currency_basis':'USD per project owner declaration; provider currency not assumed',
                'rows':rows}
            filename='pilot-'+pilot+'.json' if pilot else 'benchmark-final-rerun.json' if codes else 'benchmark.json'
            (OUT/filename).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps({'code':fixture['code'],'ok':result.get('ok'),'error':result.get('error_code'),
                'retry_count':result.get('retry_count'),'usage':result.get('usage_totals')},ensure_ascii=True),flush=True)
    finally:
        creator.ai_provider.chat_completion=completion


if __name__=='__main__':
    asyncio.run(run())
