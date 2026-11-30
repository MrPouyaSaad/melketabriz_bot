"""Prepare (not execute) a bounded measurement wrapper around the existing worker."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / 'artifacts/divar-250-capacity-20261130-120100'
out.mkdir(exist_ok=True)
source = (root / 'artifacts/divar-50-live-20261130-111300/run_once.py').read_text(encoding='utf-8')
source = source.replace('fifty-post', '250-post').replace('max_posts": 50', 'max_posts": 250')
source = source.replace('max_posts=50', 'max_posts=250').replace('== 50', '== 250')
source = source.replace('max_dom_batches": 13', 'max_dom_batches": 81').replace('max_scrolls": 12', 'max_scrolls": 80')
source = source.replace('max_pages_per_job=13', 'max_pages_per_job=81').replace('max_pages=13', 'max_pages=81')
source = source.replace("report['scrolls'] < 12", "report['scrolls'] < 80").replace('report["render_calls"] < 13', 'report["render_calls"] < 81')
source = source.replace('No thirteenth scroll', 'DOM batch limit reached')
source = source.replace('120', '1200').replace('110', '1190').replace('lease_seconds=180', 'lease_seconds=1260')
source = source.replace('detail_fetch_enabled=False', 'detail_fetch_enabled=True').replace('"detail_fetch": False', '"detail_fetch": True')
source = source.replace('from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser',
    'from divar_collector import browser_renderer, fetcher, policy, queue, repository, result_parser, normalizer, detail_fetcher, detail_parser')
source = source.replace("matched = samples.get(kwargs['canonical_url']) == kwargs.get('title_raw')",
    "matched = (not kwargs.get('card_only')) or samples.get(kwargs['canonical_url']) == kwargs.get('title_raw')")
source = source.replace("        if post_id in post_times:", "        if kwargs.get('card_only') and post_id in post_times:")
source = source.replace("real_save, real_checkpoint = repository.save_discovered_post, queue.checkpoint", '''real_save, real_checkpoint = repository.save_discovered_post, queue.checkpoint
real_card_fields = normalizer.card_fields
real_detail_fields = detail_parser.detail_to_fields
real_detail_fetch = detail_fetcher.fetch_detail
real_detail_parse = detail_parser.parse_detail
real_public_fetch = fetcher.fetch_public_page
report['timings_ms'] = {'normalize': 0, 'database_repository': 0, 'detail_fetch_including_rate_wait': 0,
    'parse_cards': 0, 'parse_details': 0, 'checkpoint': 0}
report['detail_requests'] = []
report['details_with_content'] = 0
report['browser_requests_total'] = 0
report['browser_requests_first_party'] = 0

def browser_requested(request):
    report['browser_requests_total'] += 1
    host = (urlsplit(request.url).hostname or '').lower()
    if host == 'divar.ir' or host.endswith('.divar.ir'):
        report['browser_requests_first_party'] += 1

def timed(name, fn):
    def wrapped(*args, **kwargs):
        began = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            report['timings_ms'][name] += (time.perf_counter() - began) * 1000
    return wrapped

def measured_detail(*args, **kwargs):
    began = time.perf_counter()
    entry = {'url': safe_url(args[0])}
    report['detail_requests'].append(entry)
    print('DETAIL_REQUEST', len(report['detail_requests']), flush=True)
    try:
        result = real_detail_fetch(*args, **kwargs)
        entry.update(status=result.status_code, content_type=result.content_type,
            html_bytes=len(result.body.encode()), response_ms=result.elapsed_ms,
            blocked=result.blocked, block_code=result.block_code)
        return result
    except fetcher.FetchError as exc:
        entry.update(error_code=exc.code, http_status=exc.http_status)
        raise
    finally:
        entry['total_ms'] = (time.perf_counter() - began) * 1000
        report['timings_ms']['detail_fetch_including_rate_wait'] += entry['total_ms']

def measured_detail_parse(*args, **kwargs):
    began = time.perf_counter()
    try:
        detail = real_detail_parse(*args, **kwargs)
        valid = bool(detail.title_raw and (detail.rows or detail.description_raw))
        report['details_with_content'] += int(valid)
        report['detail_requests'][-1].update(parsed_title_present=bool(detail.title_raw),
            parsed_field_count=len(detail.rows), parsed_description_present=bool(detail.description_raw))
        if not valid:
            raise fetcher.FetchError('detail_content_missing', retryable=False)
        return detail
    finally:
        report['timings_ms']['parse_details'] += (time.perf_counter() - began) * 1000
''')
source = source.replace('    self.on("requestfinished", finished)', '    self.on("request", browser_requested)\n    self.on("requestfinished", finished)')
source = source.replace('    cards, skipped = real_parse(*args, **kwargs)',
    "    cards, skipped = timed('parse_cards', real_parse)(*args, **kwargs)")
source = source.replace('    result = real_save(*args, **kwargs)',
    "    result = timed('database_repository', real_save)(*args, **kwargs)")
source = source.replace('    result = real_checkpoint(*args, **kwargs)',
    "    result = timed('checkpoint', real_checkpoint)(*args, **kwargs)\n    print('CHECKPOINT', kwargs.get('new_posts'), flush=True)")
source = source.replace("patch.object(fetcher, 'fetch_public_page', side_effect=AssertionError('No HTTP fallback')):",
    "patch.object(normalizer, 'card_fields', side_effect=timed('normalize', real_card_fields)), \\\n+         patch.object(detail_parser, 'detail_to_fields', side_effect=timed('normalize', real_detail_fields)), \\\n+         patch.object(detail_parser, 'parse_detail', side_effect=measured_detail_parse), \\\n+         patch.object(detail_fetcher, 'fetch_detail', side_effect=measured_detail):")
source = source.replace("    report['within_1200_seconds']", "    report['within_1200_seconds']")
source = source.replace("    report['extraction_success'] =", "    report['timings_ms']['initial_result_render'] = report['pages'][0]['fetch_ms'] if report['pages'] else 0\n    report['timings_ms']['scroll_and_result_render'] = sum(p['fetch_ms'] for p in report['pages'][1:])\n    report['details_successful_http'] = sum(r.get('status') == 200 for r in report['detail_requests'])\n    report['details_unique_requests'] = len({r['url'] for r in report['detail_requests']})\n    report['extraction_success'] =")
source = source.replace('\n+         patch.', '\n         patch.')
(out / 'run_once.py').write_text(source, encoding='utf-8')
print(out)
