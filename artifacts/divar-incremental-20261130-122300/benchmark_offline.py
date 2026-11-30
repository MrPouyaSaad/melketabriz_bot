"""Matched fixture comparison; does not make source requests or write records."""
from pathlib import Path
import json
import sys
import time
import ast

out = Path(__file__).resolve().parent
sys.path.insert(0, str(out.parents[1]))
from divar_collector import result_parser
from process_resources import ProcessTreeSampler

source = (out / 'run_once.py').read_text(encoding='utf-8')
tree = ast.parse(source)
for node in ast.walk(tree):
    if isinstance(node, ast.With):
        assert all(not isinstance(item.context_expr, ast.UnaryOp) for item in node.items)
assert 'max_posts_per_job=100' in source and 'detail_fetch_enabled=False' in source
fixture = (out.parent / 'divar-browser-discovery-20261129-192531/final-sanitized.html').read_text(encoding='utf-8')
report = {'repeats': 100, 'fixture': '../divar-browser-discovery-20261129-192531/final-sanitized.html'}
for name, cache in [('before', None), ('after', result_parser.CardCache())]:
    sampler = ProcessTreeSampler()
    samples = [sampler.sample()]
    start, cpu_start = time.perf_counter(), time.process_time()
    full = observed = 0
    expected, _ = result_parser.parse_cards(fixture)
    for i in range(100):
        cards, _ = result_parser.parse_cards(fixture, cache=cache)
        assert cards == expected
        full += len(cards) if cache is None else cache.stats['full_parsed']
        observed += len(cards)
        if i % 10 == 0:
            samples.append(sampler.sample())
    elapsed, cpu = time.perf_counter()-start, time.process_time()-cpu_start
    samples.append(sampler.sample())
    sampler.close()
    report[name] = dict(observed=observed, unique=len({c.post_id for c in cards}), full_parsed=full,
        duplicate_full_parses=full-len(cards), seconds=elapsed, cpu_seconds=cpu,
        ms_per_observed_card=elapsed*1000/observed,
        peak_working_set_mib=max(s['working_set_sum_mib'] for s in samples),
        titles_urls_identical=True)
(out / 'offline-benchmark.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
