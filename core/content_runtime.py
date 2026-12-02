"""Compact Content Creator requests and one targeted, locally validated repair."""
import asyncio
import json
import logging
import re
import time
from core import content_creation_provider as provider
from core.content_quality import QualityError, issues_for
from core.content_property import prepare, render
from core.content_copy import parse_copy
from core.content_style import eligible_examples,validate_style

VERSION = '4.1'


def build_messages(raw_text, advantages=None, *, previous='', correction=''):
    from core.content_creator import load_training
    # Exact duplicate lines add no information. No history from other properties.
    data = prepare(raw_text, advantages).groups()
    if previous and correction:
        data.update(previous=previous, correction=correction)
    return [{'role': 'system', 'content': load_training()},
            {'role': 'user', 'content': json.dumps(data, ensure_ascii=False, separators=(',', ':'))}]


def clean_text(text):
    # Formatting-only normalization; never repair facts using a local template.
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    return re.sub(r'(?m)^\s*(?:تیتر|عنوان|متن|توضیح)\s*[:：]\s*', '', text).strip()


def validate_generated(text, source):
    from core.content_creator import numeric_facts
    if not isinstance(text, str) or not text.strip() or not re.search(r'[\u0600-\u06ff]', text):
        raise provider.AIError('invalid_response')
    problems = issues_for(text, source, numeric_facts)
    if problems:
        raise QualityError(problems)


def aggregate_usage(attempts):
    rows = [attempt.get('usage', {}) for attempt in attempts]
    result = {}
    for field in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'cost', 'cost_usd', 'cached_input_tokens'):
        values = [row[field] for row in rows if field in row]
        if values:
            result[field] = sum(values)
    currencies = {row.get('currency') for row in rows}
    if len(currencies) == 1 and None not in currencies:
        result['currency'] = currencies.pop()
    return result


async def generate(raw_text, *, advantages=None, timeout=provider.DEFAULT_TIMEOUT, previous='', correction=''):
    started, attempts = time.monotonic(), []
    metadata = {}
    try:
        prop = prepare(raw_text, advantages)
        messages = build_messages(raw_text, advantages, previous=previous, correction=correction)
        source = raw_text + '\n' + (advantages or '')
        for attempt in range(2):
            metadata = {'runtime_version': VERSION, 'is_repair': bool(attempt)}
            candidate = {}

            def validate(text):
                candidate['text'] = text
                candidate['copy'] = parse_copy(text, prop,require_benefit=False,examples=eligible_examples(prop))
                validate_style(candidate['copy'],prop)

            try:
                text = await provider.chat_completion(messages, timeout=timeout, validate=validate, metadata=metadata)
                advertisement = render(prop, candidate['copy'])
                # A/B are generated exclusively from server-owned exact values.
                if any(value not in advertisement for _, value in prop.facts) or any(value not in advertisement for value in prop.advantages):
                    raise QualityError([{'kind':'render_integrity'}])
                attempts.append(dict(metadata, ok=True))
                return {**metadata, 'ok': True, 'text': advertisement, 'copy':candidate['copy'], 'attempts': attempts,
                    'retry_count': attempt, 'usage_totals': aggregate_usage(attempts),
                    'latency_ms': int((time.monotonic()-started)*1000)}
            except QualityError as exc:
                attempts.append(dict(metadata, ok=False, error_code=exc.code,
                                     quality_issue_kinds=[item['kind'] for item in exc.issues]))
                if attempt == 0 and candidate.get('text'):
                    # Stateless endpoint: reuse the rejected draft as context,
                    # send only exact corrections, never duplicate raw property.
                    messages = [messages[0], {'role': 'assistant', 'content': candidate['text']},
                        {'role': 'user', 'content': json.dumps({'اصلاحات الزامی': repair_instructions(exc.issues),
                            'دستور': 'فقط خطاهای مشخص‌شده را اصلاح کن. واژه‌های نامطمئن و ادعای تأییدنشده را حذف کن. هیچ ادعای تازه اضافه نکن. فقط JSON با benefits و cta بده؛ مشخصات A و B در سرور محفوظ است.'},
                            ensure_ascii=False, separators=(',', ':'))}]
                    continue
                return {**metadata, 'ok': False, 'error_code': exc.code, 'attempts': attempts,
                    'retry_count': attempt, 'usage_totals': aggregate_usage(attempts),
                    'latency_ms': int((time.monotonic()-started)*1000)}
    except (TimeoutError, provider.AIError) as exc:
        code = getattr(exc, 'code', 'timeout')
        if metadata.get('correlation_id'):
            attempts.append(dict(metadata, ok=False, error_code=code))
        return {**metadata, 'ok': False, 'error_code': code, 'http_status': getattr(exc, 'http_status', None),
                'attempts': attempts, 'retry_count': max(0, len(attempts)-1),
                'usage_totals': aggregate_usage(attempts), 'latency_ms': int((time.monotonic()-started)*1000)}
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.getLogger(__name__).error('content_runtime category=unexpected')
        return {**metadata, 'ok': False, 'error_code': 'unexpected', 'attempts': attempts,
                'retry_count': max(0, len(attempts)-1), 'latency_ms': int((time.monotonic()-started)*1000)}


def repair_instructions(issues):
    corrections = []
    for issue in issues:
        kind = issue['kind']
        if kind == 'numbers':
            corrections.append({'kind': kind, 'اعداد حذف‌شده را برگردان': issue['missing'],
                                'اعداد اضافه را حذف کن': issue['unexpected']})
        elif 'expected' in issue:
            corrections.append({'kind': kind, 'فیلد': issue.get('field', ''),
                                'id':issue.get('id',''),
                                'مقدار صحیح که باید عیناً در متن باشد': issue['expected']})
        elif 'remove' in issue:
            corrections.append({'kind': kind, 'این ادعای تأییدنشده را کامل حذف کن': issue['remove']})
        else:
            corrections.append({'kind': kind, 'دستور': 'حداکثر سه مزیت اصلی را برجسته کن.'})
    return corrections
