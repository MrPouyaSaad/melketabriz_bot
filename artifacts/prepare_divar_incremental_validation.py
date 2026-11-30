"""Fresh, bounded validation after the atomic-DOM bug was reproduced offline."""
from pathlib import Path
import shutil
root = Path(__file__).resolve().parents[1]
before = root / 'artifacts/divar-incremental-20261130-122300'
out = root / 'artifacts/divar-incremental-validated-20261130-122900'
out.mkdir(exist_ok=True)
shutil.copyfile(before / 'process_resources.py', out / 'process_resources.py')
text = (before / 'run_once.py').read_text(encoding='utf-8')
text = text.replace("        began = time.perf_counter()\n        try:",
    "        report.setdefault('call_counts', {}).setdefault(name, 0)\n        report['call_counts'][name] += 1\n        began = time.perf_counter()\n        try:")
text = text.replace("    result = timed('database_repository', real_save)(*args, **kwargs)",
    "    report['full_repository_calls'] = report.get('full_repository_calls', 0) + 1\n    result = timed('database_repository', real_save)(*args, **kwargs)")
text = text.replace("    result = timed('database_repository', real_observe)(*args, **kwargs)",
    "    report['light_observation_calls'] = report.get('light_observation_calls', 0) + 1\n    result = timed('database_repository', real_observe)(*args, **kwargs)")
(out / 'run_once.py').write_text(text, encoding='utf-8')
print(out)
