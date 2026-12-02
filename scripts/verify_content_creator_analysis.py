"""Opt-in provider check with synthetic input; sends no bot messages."""
import argparse
import asyncio
import json
from pathlib import Path

from core import content_creator as creator

SAMPLE = ('آپارتمان ۱۵۰ متری در ولیعصر، ۲ خواب، طبقه ۵ از ۷، ساخت ۱۴۰۰، '
          'قیمت ۲۴ میلیارد تومان. پذیرایی بزرگ و یکدست، تراس بزرگ و قابل چیدمان، '
          'همه اتاق‌ها مستر هستند. آشپزخانه جزیره‌ای دارد. پارکینگ ندارد.')


async def main(*, replay=False, partial=False):
    sample = 'آپارتمان دوخوابه، تراس دارد و پارکینگ ندارد.' if partial else SAMPLE
    stem = 'analysis-partial' if partial else 'analysis'
    root = Path(__file__).resolve().parents[1] / 'artifacts/content-creator-v4'
    if replay:
        from core.content_analysis import parse_analysis
        from core.content_property import prepare, render
        from core.content_copy import parse_copy
        from core.content_style import eligible_examples, validate_style
        saved = json.loads((root / (stem + '-live.json')).read_text(encoding='utf-8'))
        # The last extraction and copy are real responses from the successful
        # live run. Revalidate them against the final local rules without billing.
        response = next(text for text in reversed(saved['candidates'])
                        if text.lstrip().startswith('{"facts"'))
        analysis = parse_analysis(response, saved['sample'])
        prop = prepare(analysis['raw'], creator.advantages_text(analysis['selected']))
        copy = parse_copy(saved['candidates'][-1], prop, require_benefit=False, examples=eligible_examples(prop))
        validate_style(copy, prop)
        result = {'mode': 'offline_replay_of_real_provider_responses',
                  'analysis': analysis, 'text': render(prop, copy)}
        (root / (stem + '-replay.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'ok': True, 'selected': list(analysis['selected'])}))
        return
    from dotenv import load_dotenv
    load_dotenv()
    candidates = []
    from unittest.mock import patch
    original = creator.ai_provider.chat_completion
    async def observe(messages, **kwargs):
        validate = kwargs.get('validate')
        def capture(text):
            candidates.append(text)  # Controlled synthetic input only.
            if validate:
                validate(text)
        kwargs['validate'] = capture
        return await original(messages, **kwargs)
    with patch.object(creator.ai_provider, 'chat_completion', side_effect=observe):
        analysis = await creator.analyze(sample)
        result = None
        if analysis.get('ok'):
            result = await creator.generate(analysis['raw'],
                advantages=creator.advantages_text(analysis['selected']))
    root.mkdir(parents=True, exist_ok=True)
    record = {'sample': sample, 'analysis': analysis, 'generation': result, 'candidates': candidates}
    (root / (stem + '-live.json')).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(record, ensure_ascii=True, indent=2))
    if not analysis.get('ok') or not result or not result.get('ok'):
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live', action='store_true')
    mode.add_argument('--replay', action='store_true')
    parser.add_argument('--partial', action='store_true')
    args = parser.parse_args()
    asyncio.run(main(replay=args.replay, partial=args.partial))
