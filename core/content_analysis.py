"""Extract free-form property input before the user's advantage review.

The model classifies quoted source values. It cannot invent or rewrite facts;
the review screen exposes its interpretation before any advertisement is made.
"""
import asyncio
import json
import re

from core import content_creation_provider as provider
from core.content_property import LABELS, ALIASES, PropertyError, prepare
from core.content_quality import normal


def analysis_messages(raw):
    from core.content_creator import ADVANTAGE_LABELS
    from pathlib import Path
    instruction = (Path(__file__).resolve().parents[1] / 'docs/content_creator_analysis.txt').read_text(encoding='utf-8')
    return [{'role': 'system', 'content': instruction},
            {'role': 'user', 'content': json.dumps(
                {'text': raw, 'fields': list(dict.fromkeys(ALIASES.get(k, k) for k in LABELS)),
                 'advantage_ids': ADVANTAGE_LABELS}, ensure_ascii=False)}]


def parse_analysis(text, raw):
    from core.content_creator import ADVANTAGE_LABELS, numeric_facts
    try:
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
        data, end = json.JSONDecoder().raw_decode(text)
        # Some providers append an explanation despite requesting JSON only.
        # Ignore this formatting noise, while rejecting extra JSON payloads;
        # every decoded fact and feature still passes the source checks below.
        if re.search(r'[\[{]', text[end:]):
            raise ValueError()
        if not isinstance(data, dict) or set(data) != {'facts', 'features'}:
            raise ValueError()
        facts, features = data['facts'], data['features']
        if not isinstance(facts, dict) or not isinstance(features, list):
            raise ValueError()
        lines, selected, notes, quotes = [], {}, [], []
        for field, value in facts.items():
            if field in LABELS and (value is None or (isinstance(value, str) and (
                    not value.strip() or normal(value).lower() in {
                        'نامشخص', 'نامعلوم', 'ذکر نشده', 'مشخص نشده', 'unknown', 'not provided'}))):
                continue  # Optional missing fields are not extraction errors.
            if field not in LABELS or not isinstance(value, str) or not value.strip() or value not in raw or '\n' in value:
                raise PropertyError([{'kind': 'unquoted_field', 'field': field,
                                      'expected': 'Copy an exact source excerpt; never rewrite units or words.'}])
            lines.append(field + ': ' + value)
            quotes.append(value)
        for item in features:
            if not isinstance(item, dict) or set(item) != {'id', 'text'}:
                raise ValueError()
            key, quote = item['id'], item['text']
            if not isinstance(key, str) or (key and key not in ADVANTAGE_LABELS):
                raise ValueError()
            if not isinstance(quote, str) or not quote.strip() or quote not in raw or '\n' in quote:
                raise PropertyError([{'kind': 'unquoted_feature',
                                      'expected': 'Copy the feature clause verbatim, including negation.'}])
            quotes.append(quote)
            # Never promote a negative/uncertain statement or lose dimensions
            # by reducing a detailed description to a fixed button label.
            uncertain = re.search(r'نیست|نیستن|ندار|نبود|بدون|فاقد|شاید|احتمال|نمی|نه\s', quote)
            # The provider sometimes leaves a literal button label unclassified.
            # An exact affirmative label is safe to classify without guessing.
            if not key and not uncertain:
                key = next((option for option, label in ADVANTAGE_LABELS.items()
                            if re.fullmatch(re.escape(normal(label)) + r'(?: است| هست| دارد)?[.!؟]?', normal(quote))), '')
            if key and not uncertain and not numeric_facts(quote):
                selected[key] = True
            else:
                notes.append(quote)
        if numeric_facts(raw) - numeric_facts('\n'.join(lines + quotes)):
            raise PropertyError([{'kind': 'missing_numbers',
                                  'missing': sorted(numeric_facts(raw) - numeric_facts('\n'.join(lines + quotes))),
                                  'expected': 'Extract every room count, floor, year, price and other numeric detail.'}])
        if notes:
            lines.append('توضیحات تکمیلی: ' + '؛ '.join(dict.fromkeys(notes)))
        normalized = '\n'.join(lines)
        chosen = '\n'.join(ADVANTAGE_LABELS[key] for key in selected)
        prop = prepare(normalized, chosen)
        return {'ok': True, 'raw': normalized, 'selected': selected,
                'summary': '\n'.join(k + ': ' + v for k, v in prop.facts)}
    except (ValueError, TypeError, KeyError):
        raise PropertyError([{'kind': 'invalid_extraction'}]) from None


async def analyze(raw, *, timeout=provider.DEFAULT_TIMEOUT):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 8000:
        return {'ok': False, 'error_code': 'invalid_property'}
    candidate = {}
    metadata = {'runtime_version': '4.1-analysis', 'is_repair': False}
    attempts = []
    try:
        def validate(text):
            candidate['response'] = text
            candidate.update(parse_analysis(text, raw))
        messages = analysis_messages(raw)
        for attempt in range(2):
            metadata = {'runtime_version': '4.1-analysis', 'is_repair': bool(attempt)}
            try:
                await provider.chat_completion(messages, timeout=timeout,
                                               validate=validate, metadata=metadata,
                                               max_output_tokens=6000)
                attempts.append(dict(metadata, ok=True))
                candidate.pop('response', None)
                return {**candidate, 'metadata': metadata, 'attempts': attempts}
            except PropertyError as exc:
                attempts.append(dict(metadata, ok=False, error_code=exc.code))
                if attempt or not candidate.get('response'):
                    raise
                messages += [{'role': 'assistant', 'content': candidate['response']},
                             {'role': 'user', 'content': json.dumps({
                                 'fix': exc.issues,
                                 'instruction': 'Correct JSON only. Re-read the original text. Copy all values and clauses VERBATIM. Return every fact, including room count. No invented words or units.'},
                                 ensure_ascii=False)}]
    except (provider.AIError, TimeoutError) as exc:
        code = 'analysis_failed' if isinstance(exc, PropertyError) else getattr(exc, 'code', 'timeout')
        return {'ok': False, 'error_code': code, 'metadata': metadata, 'attempts': attempts}
    except (OSError, UnicodeError):
        return {'ok': False, 'error_code': 'knowledge_unavailable'}
    except asyncio.CancelledError:
        raise
