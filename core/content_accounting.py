"""Dedicated private billing journal; no prompts, properties or credentials."""
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
ALLOWED = {'model', 'correlation_id', 'category', 'system_prompt_tokens', 'property_input_tokens',
    'repair_input_tokens', 'history_tokens', 'output_tokens', 'total_tokens', 'reported_input_tokens',
    'reported_api_cost', 'currency', 'local_output_tokens', 'cached_input_tokens', 'duration_ms',
    'estimated_cost_usd', 'cost_currency_basis'}


def journal_path():
    configured = os.getenv('BOT_DATA_DIR', '').strip()
    if configured:
        root = Path(configured)
    else:
        # Never assume an unscoped invocation is a production runtime.
        env = os.getenv('BOT_ENVIRONMENT', 'unscoped')
        bot = os.getenv('BOT_RUNTIME_ID', 'content_creator')
        safe = lambda value: ''.join(c for c in value if c.isalnum() or c in '_-') or 'unscoped'
        root = Path(__file__).resolve().parents[1] / 'runtime_data' / safe(env) / safe(bot)
    return root / 'content_token_usage.jsonl'


def record(entry):
    safe = {key: value for key, value in entry.items() if key in ALLOWED}
    safe['at'] = datetime.now(timezone.utc).isoformat()
    try:
        path = journal_path()
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(safe, ensure_ascii=True, separators=(',', ':')) + '\n')
    except OSError:
        logging.getLogger(__name__).warning('content_accounting category=journal_unavailable')
