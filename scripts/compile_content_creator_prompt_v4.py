"""Extract V4 from its authoritative guide and measure real NeMo token counts."""
import hashlib
import json
from pathlib import Path
from core.content_tokens import count_tokens

ROOT=Path(__file__).resolve().parents[1]


def main():
    source=(ROOT/'docs/content_creator_training.md').read_text(encoding='utf-8')
    runtime=source.split('<!-- content-runtime:v4:start -->')[1].split('<!-- content-runtime:v4:end -->')[0].strip()
    tokens=count_tokens(runtime)
    assert 500 <= tokens <= 750,tokens
    target=ROOT/'docs/content_creator_runtime_v4.txt'
    target.write_text(runtime+'\n',encoding='utf-8')
    manifest={'version':'4.1','source':'content_creator_training.md','runtime_tokens':tokens,
        'full_training_tokens':count_tokens(source),'tokenizer':'mistral-common:NeMo-v3-Tekken',
        'source_sha256':hashlib.sha256(source.encode()).hexdigest(),
        'runtime_sha256':hashlib.sha256(runtime.encode()).hexdigest()}
    target.with_suffix('.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(manifest))


if __name__=='__main__':
    main()
