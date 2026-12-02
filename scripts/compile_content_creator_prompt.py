"""Extract the reviewed runtime block; record reproducible hashes and real counts."""
import hashlib
import json
from pathlib import Path
from core.content_tokens import count_tokens

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs/content_creator_training.md'
TARGET = ROOT / 'docs/content_creator_runtime_v2.txt'
MANIFEST = ROOT / 'docs/content_creator_runtime_v2.json'


def compile_prompt():
    source = SOURCE.read_text(encoding='utf-8-sig')
    runtime = source.split('<!-- content-runtime:v2:start -->', 1)[1].split(
        '<!-- content-runtime:v2:end -->', 1)[0].strip()
    count = count_tokens(runtime)
    if not 500 <= count <= 800:
        raise ValueError(f'Runtime prompt budget: {count}, expected 500..800 actual NeMo tokens')
    TARGET.write_text(runtime + '\n', encoding='utf-8')
    manifest = {'version': '2.1', 'source': SOURCE.name,
        'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
        'runtime_sha256': hashlib.sha256(runtime.encode()).hexdigest(),
        'tokenizer': 'mistral-common:NeMo-v3-Tekken', 'runtime_tokens': count,
        'full_training_tokens': count_tokens(source), 'extraction': 'content-runtime:v2 markers'}
    MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest))
    return manifest


if __name__ == '__main__':
    compile_prompt()
