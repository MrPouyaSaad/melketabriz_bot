"""Prepare one NEW 100-post incremental job; no network during preparation."""
from pathlib import Path
import shutil

root = Path(__file__).resolve().parents[1]
source = root / 'artifacts/divar-250-cards-20261130-120600'
out = root / 'artifacts/divar-incremental-20261130-122300'
out.mkdir(exist_ok=True)
shutil.copyfile(source / 'process_resources.py', out / 'process_resources.py')
text = (source / 'run_once.py').read_text(encoding='utf-8')
text = text.replace('250', '100').replace('max_pages_per_job=81', 'max_pages_per_job=26').replace('max_pages=81', 'max_pages=26')
text = text.replace('max_dom_batches": 81', 'max_dom_batches": 26').replace('max_scrolls": 80', 'max_scrolls": 25')
text = text.replace("report['scrolls'] < 80", "report['scrolls'] < 25").replace('report["render_calls"] < 81', 'report["render_calls"] < 26')
text = text.replace('600', '120').replace('590', '110').replace('660', '180')
text = text.replace("    cards, skipped = timed('parse_cards', real_parse)(*args, **kwargs)",
    "    cards, skipped = timed('parse_cards', real_parse)(*args, **kwargs)\n    cache = kwargs.get('cache')\n    if cache is not None:\n        report['pages'][-1]['incremental'] = dict(cache.stats)")
text = text.replace("started = time.perf_counter()\ntry:", '''real_observe = repository.record_card_observation
def measured_observe(*args, **kwargs):
    result = timed('database_repository', real_observe)(*args, **kwargs)
    if result is not None:
        page = report['pages'][-1]
        page['records_updated'] += 1
        post_id = kwargs['source_post_id']
        old = post_times.get(post_id)
        if old:
            duplicate_checks.append({'source_post_id': post_id,
                'first_seen_preserved': old['first_seen_at'] == result['first_seen_at'],
                'last_seen_advanced': old['last_seen_at'] < result['last_seen_at'], 'new_record': result['created']})
        post_times[post_id] = result
    return result

started = time.perf_counter()
try:''')
text = text.replace("         patch.object(queue, 'checkpoint', side_effect=measured_checkpoint),", 
    "         patch.object(queue, 'checkpoint', side_effect=measured_checkpoint), \\\n+         patch.object(repository, 'record_card_observation', side_effect=measured_observe),")
text = text.replace('\n+         patch.', '\n         patch.')
(out / 'run_once.py').write_text(text, encoding='utf-8')
print(out)
