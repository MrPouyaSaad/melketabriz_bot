"""Prepare the NEW cards-only run, without executing any source request."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / 'artifacts/divar-250-cards-20261130-120600'
out.mkdir(exist_ok=True)
text = (root / 'artifacts/divar-250-capacity-20261130-120100/run_once.py').read_text(encoding='utf-8')
text = text.replace('detail_fetch_enabled=True', 'detail_fetch_enabled=False').replace('"detail_fetch": True', '"detail_fetch": False')
text = text.replace('max_posts_per_job=50', 'max_posts_per_job=250')
text = text.replace('1200', '600').replace('1190', '590').replace('1260', '660')
text = text.replace('from pathlib import Path', 'from pathlib import Path\nfrom process_resources import ProcessTreeSampler')
text = text.replace('resources = []', 'process_sampler = ProcessTreeSampler()\nprocess_resources = [process_sampler.sample()]\nresources = []')
text = text.replace('        resources.append(sample)', "        resources.append(sample)\n        process_resources.append(process_sampler.sample())")
text = text.replace("    report['resources'] = resources", "    process_resources.append(process_sampler.sample())\n    report['collector_process_resources'] = process_resources\n    process_sampler.close()\n    report['resources'] = resources")
text = text.replace('    response = request.response()\n    if response is None:',
    "    try:\n        response = request.response()\n    except Exception as exc:\n        report.setdefault('network_observer_errors', []).append(type(exc).__name__)\n        return\n    if response is None:")
text = text.replace("         patch.object(detail_fetcher, 'fetch_detail', side_effect=measured_detail):",
    "         patch.object(detail_fetcher, 'fetch_detail', side_effect=AssertionError('Details OFF')), \\\n+         patch.object(fetcher, 'fetch_public_page', side_effect=AssertionError('No HTTP fallback')):")
text = text.replace('\n+         patch.', '\n         patch.')
text = text.replace("        worker.once()", "        assert store.limits.max_posts_per_job == 250\n        assert not report['scope']['detail_fetch']\n        worker.once()")
text = text.replace("    report['within_600_seconds'] = report['total_ms'] <= 6000000", "    report['within_600_seconds'] = report['total_ms'] <= 600000")
(out / 'run_once.py').write_text(text, encoding='utf-8')
print(out)
