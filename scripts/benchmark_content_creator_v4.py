"""Real V4 benchmark, same ten immutable V3 sources, separate output history."""
import asyncio
import hashlib
import os
from pathlib import Path
from scripts import benchmark_content_creator_v3 as benchmark

benchmark.OUT=Path(__file__).resolve().parents[1]/'artifacts/content-creator-v4'
if os.getenv('CONTENT_V4_RUN'):
    benchmark.OUT=benchmark.OUT/os.environ['CONTENT_V4_RUN']
benchmark.IMPLEMENTATION_HASH=hashlib.sha256(b''.join((benchmark.ROOT/path).read_bytes() for path in
    ('core/content_runtime.py','core/content_property.py','core/content_copy.py','core/content_style.py',
     'docs/content_creator_runtime_v4.txt'))).hexdigest()
# Reuse the audited test-only preflight and exact source selection. Never write V3.
if __name__=='__main__':
    asyncio.run(benchmark.run())
