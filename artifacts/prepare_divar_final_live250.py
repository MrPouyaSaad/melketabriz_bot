"""Prepare only the new controlled run; never execute previous run scripts."""
from pathlib import Path
root = Path(__file__).resolve().parents[1]
out = root / 'artifacts/divar-controlled-250-20261130-130100'
out.mkdir(exist_ok=True)
source = root / 'artifacts/divar-incremental-validated-20261130-122900'
sampler = (source/'process_resources.py').read_text(encoding='utf-8')
sampler = sampler.replace('        self.previous = None', '        self.previous = None\n        self.names = {}\n        self.previous_groups = {}')
sampler = sampler.replace('entries.append((entry.pid, entry.parent))', "entries.append((entry.pid, entry.parent))\n                self.names[entry.pid] = entry.exe")
sampler = sampler.replace('        cpu = 0', "        groups = {name: dict(cpu_seconds_cumulative=0, working_set_sum_mib=0, private_bytes_sum_mib=0, live_process_count=0) for name in ('main', 'browser', 'driver')}\n        cpu = 0")
sampler = sampler.replace('            times = [w.FILETIME()', "            group_name = 'main' if pid == self.root else ('browser' if any(s in self.names.get(pid, '').lower() for s in ('chrome', 'msedge')) else 'driver')\n            group = groups[group_name]\n            times = [w.FILETIME()")
sampler = sampler.replace("                cpu += sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7", "                process_cpu = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7\n                cpu += process_cpu\n                group['cpu_seconds_cumulative'] += process_cpu")
sampler = sampler.replace('                live += 1', "                live += 1\n                group['live_process_count'] += 1")
sampler = sampler.replace('                    private += mem.private', "                    private += mem.private\n                    group['working_set_sum_mib'] += mem.working / 1048576\n                    group['private_bytes_sum_mib'] += mem.private / 1048576")
sampler = sampler.replace('        self.previous = (stamp, cpu)', "        for name, group in groups.items():\n            old = self.previous_groups.get(name)\n            pct = None if old is None else max(0, (group['cpu_seconds_cumulative']-old[1])/(stamp-old[0])*100)\n            group['cpu_percent_machine_capacity'] = None if pct is None else pct/(os.cpu_count() or 1)\n            self.previous_groups[name] = (stamp, group['cpu_seconds_cumulative'])\n        self.previous = (stamp, cpu)")
sampler = sampler.replace("return {'monotonic': stamp,", "return {'groups': groups, 'monotonic': stamp,")
(out/'process_resources.py').write_text(sampler, encoding='utf-8')
text = (source/'run_once.py').read_text(encoding='utf-8')
text = text.replace('max_posts": 100', 'max_posts": 250').replace('max_posts_per_job=100', 'max_posts_per_job=250').replace('max_posts=100', 'max_posts=250').replace('== 100', '== 250')
text = text.replace('max_dom_batches": 26', 'max_dom_batches": 81').replace('max_scrolls": 25', 'max_scrolls": 80')
text = text.replace('max_pages_per_job=26', 'max_pages_per_job=81').replace('max_pages=26', 'max_pages=81').replace("report['scrolls'] < 25", "report['scrolls'] < 80").replace('report["render_calls"] < 26', 'report["render_calls"] < 81')
text = text.replace('120', '600').replace('110', '590').replace('lease_seconds=180', 'lease_seconds=660')
text = text.replace("report['browser_requests_first_party'] = 0", "report['browser_requests_first_party'] = 0\nreport['http_requests'] = []\nrequest_entries = {}")
text = text.replace("    report['browser_requests_total'] += 1", "    report['browser_requests_total'] += 1\n    entry = dict(request_id=report['browser_requests_total'], url=safe_url(request.url), method=request.method, resource_type=request.resource_type, started_ms=(time.monotonic()-RUN_STARTED)*1000)\n    report['http_requests'].append(entry)\n    request_entries[request] = entry")
text = text.replace('def timed(name, fn):', '''def responded(response):
    entry = request_entries.get(response.request)
    if entry is not None:
        entry.update(status=response.status, content_type=response.headers.get('content-type'),
                     response_headers_ms=(time.monotonic()-RUN_STARTED)*1000)


def timed(name, fn):''')
text = text.replace('    self.on("request", browser_requested)', '    self.on("request", browser_requested)\n    self.on("response", responded)')
text = text.replace("    all_cards.update({card.post_id: card for card in cards})", "    samples = {urljoin(current['url'], s['href']): s['title'] for s in current.get('dom_samples', [])}\n    current['titles_and_urls_match_browser'] = all(samples.get(c.url) == c.title_raw for c in cards)\n    all_cards.update({card.post_id: card for card in cards})")
start = text.index('real_observe = repository.record_card_observation')
end = text.index('started = time.perf_counter()\ntry:', start)
text = text[:start] + '''real_observe = repository.record_card_observations
def measured_observe(*args, **kwargs):
    report['batch_observation_calls'] = report.get('batch_observation_calls', 0) + 1
    results = timed('database_repository', real_observe)(*args, **kwargs)
    page = report['pages'][-1]
    page['records_updated'] += len(results)
    report['light_observations'] = report.get('light_observations', 0) + len(results)
    for post_id, result in results.items():
        old = post_times.get(post_id)
        if old:
            duplicate_checks.append({'source_post_id': post_id,
                'first_seen_preserved': old['first_seen_at'] == result['first_seen_at'],
                'last_seen_advanced': old['last_seen_at'] < result['last_seen_at'], 'new_record': result['created']})
        post_times[post_id] = result
    return results

''' + text[end:]
text = text.replace("patch.object(repository, 'record_card_observation', side_effect=measured_observe)", "patch.object(repository, 'record_card_observations', side_effect=measured_observe)")
text = text.replace('One local 100-post job', 'One local 250-post job')
(out/'run_once.py').write_text(text, encoding='utf-8')
print(out)
