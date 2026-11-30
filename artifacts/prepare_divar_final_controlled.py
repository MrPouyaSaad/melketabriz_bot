"""Prepare one new live harness; preparation itself performs no network I/O."""
from pathlib import Path
import ast
import hashlib
import json

root = Path(__file__).resolve().parents[1]
source = root / 'artifacts/divar-controlled-250-20261130-130100'
out = root / 'artifacts/divar-final-controlled-250-20261130-132300'
out.mkdir(exist_ok=False)
for name in ('process_resources.py',):
    (out/name).write_bytes((source/name).read_bytes())
code = (source/'run_once.py').read_text(encoding='utf-8')

def change(old, new):
    global code
    assert code.count(old) == 1, old[:100]
    code = code.replace(old, new)

change('network_bodies = []', "network_bodies = []\nreport['milestones_50'] = []\nreport['renderer_stops'] = []\ncommitted_inserts = 0")
change('real_launch, real_goto = BrowserType.launch, Page.goto',
       'real_launch, real_goto = BrowserType.launch, Page.goto\nreal_browser_close = __import__("playwright.sync_api", fromlist=["Browser"]).Browser.close')
change('def logged_launch(self, *args, **kwargs):', '''def logged_close(self, *args, **kwargs):
    result = real_browser_close(self, *args, **kwargs)
    report['browser_closed'] = not self.is_connected()
    return result


def logged_launch(self, *args, **kwargs):''')
change('        page["error_code"] = exc.code',
       '        page["error_code"] = exc.code\n        page["error_diagnostics"] = getattr(exc, "diagnostics", {})')
change('    finally:\n        page["fetch_ms"] = round((time.perf_counter() - began) * 1000, 3)', '''    finally:
        page["fetch_ms"] = round((time.perf_counter() - began) * 1000, 3)
        session = kwargs.get('session')
        if session is not None:
            diagnostic = dict(session.wait_diagnostics)
            diagnostic['pending_telemetry_requests'] = [dict(method=r.method,
                host=urlsplit(r.url).hostname, path=urlsplit(r.url).path)
                for r in session.pending_background]
            diagnostic['pending_result_requests'] = [dict(method=r.method,
                host=urlsplit(r.url).hostname, path=urlsplit(r.url).path)
                for r in session.pending_results]
            page['renderer_diagnostics'] = diagnostic
            if page.get('error_code') or diagnostic.get('stop_reason') == 'no_new_ids' or session.restricted:
                report['renderer_stops'].append(dict(page=page['number'], diagnostic=diagnostic,
                    error_code=page.get('error_code'), restriction=dict(session.restricted)))''')
change('def measured_save(*args, **kwargs):', 'def measured_save(*args, **kwargs):\n    global committed_inserts')
change("        post_id = kwargs['source_post_id']", '''        if result['created']:
            committed_inserts += 1
            if committed_inserts % 50 == 0:
                milestone = dict(records=committed_inserts, elapsed_seconds=time.monotonic()-RUN_STARTED)
                previous = report['milestones_50'][-1]['elapsed_seconds'] if report['milestones_50'] else 0
                milestone['batch_50_seconds'] = milestone['elapsed_seconds']-previous
                report['milestones_50'].append(milestone)
                print('MILESTONE', json.dumps(milestone), flush=True)
        post_id = kwargs['source_post_id']''')
change("with patch.object(BrowserType, 'launch', new=logged_launch), patch.object(Page, 'goto', new=logged_goto),", "with patch.object(BrowserType, 'launch', new=logged_launch), patch.object(Page, 'goto', new=logged_goto), \\\n         patch.object(__import__('playwright.sync_api', fromlist=['Browser']).Browser, 'close', new=logged_close),")
start = code.index('    print(json.dumps({k: v for k, v in report.items()')
code = code[:start] + "    print('FINAL', json.dumps({k: report.get(k) for k in ('job_id','job_status','stop_reason','records_persisted','scrolls','total_ms','errors','browser_closed','outstanding_tasks','slot_free')}), flush=True)\n"
ast.parse(code)
(out/'run_once.py').write_text(code, encoding='utf-8')
files = sorted((root/'divar_collector').glob('*.py'))
(out/'collector-code-before.json').write_text(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},indent=2), encoding='utf-8')
print(out)
