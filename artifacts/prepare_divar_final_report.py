"""Prepare read-only SQLite verification/report generation; no live imports."""
from pathlib import Path
root = Path(__file__).resolve().parents[1]
source = root/'artifacts/divar-controlled-250-20261130-130100/finalize_offline.py'
out = root/'artifacts/divar-final-controlled-250-20261130-132300'
prefix = source.read_text(encoding='utf-8').split("r['stop_diagnosis'] =")[0]
suffix = r'''
last = r['pages'][-1] if r['pages'] else {}
diag = last.get('renderer_diagnostics', {})
reason = r['errors'][-1]['code'] if r['errors'] else r['stop_reason']
if len(posts) == 250:
    explanation = 'Stopped at the configured 250-record budget. Source exhaustion was not tested.'
elif diag.get('stop_reason') == 'no_new_ids':
    explanation = 'No new public IDs within the bounded scroll/settling window and no pending result request. This does not prove source exhaustion.'
elif reason == 'browser_timeout':
    explanation = ('Bounded wait expired with a pending result request.' if diag.get('pending_result_requests') else
        'Browser/DOM deadline expired; no completed new DOM was returned. Source exhaustion is unproved.')
else:
    explanation = 'Stopped under the recorded worker/source policy; see errors and renderer evidence.'
r['stop_diagnosis'] = dict(code=reason, explanation=explanation,
    source_end_confirmed=False, source_has_no_more_listings='unconfirmed',
    renderer_missed_new_dom='not demonstrated by available evidence',
    last_scroll_position=(diag.get('scroll') or {}).get('scroll_top'),
    scroll_height=(diag.get('scroll') or {}).get('scroll_height'),
    client_height=(diag.get('scroll') or {}).get('client_height'),
    last_post_ids=diag.get('last_post_ids'), new_ids=diag.get('new_ids'),
    new_id_count=len(diag.get('new_ids',[])),
    pending_result_requests=diag.get('pending_result_requests',[]),
    pending_telemetry_requests=diag.get('pending_telemetry_requests',[]),
    renderer_evidence=diag, final_render_ms=last.get('fetch_ms'), retry_attempted=False)
before = json.loads((out/'collector-code-before.json').read_text(encoding='utf-8'))
root = out.parents[1]
code_unchanged = all(hashlib.sha256((root/name).read_bytes()).hexdigest()==value for name,value in before.items())
r['collector_code_unchanged'] = code_unchanged
r['ready_for_controlled_1000_test'] = bool(success and code_unchanged and r.get('browser_closed') and r['server_pagination_success'])
r['pagination_goal_complete'] = bool(success and r['server_pagination_success'])
r['milestone_measurement_note'] = 'Measured immediately after every 50th committed main-row insert; elapsed includes process startup. No interpolation for unreached milestones.'
r['renderer_stop_note'] = 'Geometry/IDs are the last captured snapshot, not a post-cleanup live browser query. Exhaustion is not inferred from a quiet DOM.'
(out/'report.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')

lines = [
    '# Final controlled Divar live test — 250 listing limit', '',
    f"Result: **{'250-listing target verified' if success else 'Incomplete: 250-listing target not achieved'}**.",
    f"Job `{r['job_id']}`; status `{r['job_status']} / {r['stop_reason']}`.", '',
    '| Metric | Actual |', '|---|---:|',
    f"| SQLite records / unique stored IDs | {len(posts)} / {len(ids)} |",
    f"| Observed cards / unique discovered IDs | {observed} / {len(all_ids)} |",
    f"| Fully parsed cards / repeated full parses | {full} / {stats['repeated_full_parses']} |",
    f"| Duplicate card sightings / duplicate main inserts | {stats['duplicate_card_sightings']} / {r['deduplication']['new_records']} |",
    f"| Inserts / updates including last_seen | {inserts} / {updates} |",
    f"| Parser calls / normalizations | {stats['parser_calls']} / {stats['normalizations']} |",
    f"| Requests / HTTP response events | {stats['request_events']} / {stats['http_responses']} |",
    f"| HTTP status counts | {dict(status_counts)} |",
    f"| Requests without response headers | {stats['requests_without_response_headers']} |",
    f"| Scrolls / successful DOM snapshots | {r['scrolls']} / {stats['dom_snapshots_successful']} |",
    f"| Observed continuation responses carrying new listings | {stats['result_continuation_responses']} |",
    f"| Initial HTML cards / embedded IDs subsequently stored | {stats['initial_html_cards']} / {stats['initial_embedded_ids_persisted']} |",
    f"| Total seconds / stored listings per second | {stats['seconds']:.3f} / {stats['records_per_second']:.3f} |",
    f"| Observations | {observations} |",
    f"| Worker errors / first-party network failures | {len(r['errors'])} / {len(r['network_failures'])} |", '',
    '## Time for each 50 committed listings', '',
    '| Stored records | Elapsed seconds from process start | Seconds for this block of 50 |', '|---|---:|---:|',
]
reached = {m['records']: m for m in r.get('milestones_50',[])}
for n in (50,100,150,200,250):
    m = reached.get(n)
    lines.append(f"| {n} | {m['elapsed_seconds']:.3f} | {m['batch_50_seconds']:.3f} |" if m else f'| {n} | Not reached | — |')
lines += ['', '## Process resources', '',
    f'CPU percentages are fractions of {cpus} logical CPUs. RAM is time-weighted working-set MiB, summed per process group; shared pages may be counted more than once. One-second sampling can miss short spikes.', '',
    '| Group | CPU average % | CPU peak % | RAM average MiB | RAM peak MiB |', '|---|---:|---:|---:|---:|']
for name,v in resources.items():
    lines.append(f"| {name} | {v['cpu_average_machine_percent']:.2f} | {v['cpu_peak_machine_percent']:.2f} | {v['working_set_average_mib']:.2f} | {v['working_set_peak_mib']:.2f} |")
lines += ['', '## Renderer stop evidence', '', explanation, '',
    '- Actual end of source results: **unconfirmed**.',
    '- Whether Divar has no more listings: **unconfirmed**.',
    '- Failure to recognize new DOM: **not demonstrated**; use the captured evidence below.', '',
    '```json', json.dumps(r['stop_diagnosis'],ensure_ascii=False,indent=2), '```', '',
    'All per-batch diagnostics and any intermediate stop evidence are included in the JSON report.', '',
    '## SQLite, checkpoint and cleanup', '',
    '```json', json.dumps(verification,ensure_ascii=False,indent=2), '```', '',
    f"- Checkpoint IDs equal database IDs: {seen==ids}; committed count {checkpoint.get('new_posts')}; pending_page={checkpoint.get('pending_page')}.",
    f"- Worker: {r['worker_final_state']}; outstanding tasks: {r['outstanding_tasks']}; free slot: {r['slot_free']}; browser closed: {r.get('browser_closed')}.",
    f"- Duplicate observations: {r['deduplication']}; details requested: {len(r['detail_requests'])}.",
    f"- Worker errors: {r['errors']}; first-party request failures: {r['network_failures']}; resource stop: {r.get('resource_stop')}.",
    f"- Production was untouched; local process flags ended at {r['final_process_flags']}.",
    f"- Collector source hashes unchanged: {code_unchanged}. No offline suites rerun, no retries, no live resume or second job.",
    f"- Real server pagination observed: {r['server_pagination_success']}; target pagination complete: {r['pagination_goal_complete']}.",
    f"- Ready for a separately authorized controlled 1000-listing test: {r['ready_for_controlled_1000_test']}. This is not a guarantee of 1000 listings or exhaustion of source results.",
    '', '[JSON report](./report.json) · [Independent SQLite](./collector-test.sqlite3) · [Execution log](./live-run.log)',
]
(out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps(dict(full_250_success=success,summary=stats,verification=verification,
    resources=resources,stop_diagnosis=r['stop_diagnosis'],milestones=r.get('milestones_50'),
    ready_for_1000=r['ready_for_controlled_1000_test']),indent=2))
'''
(out/'finalize_offline.py').write_text(prefix+suffix,encoding='utf-8')
print(out/'finalize_offline.py')
