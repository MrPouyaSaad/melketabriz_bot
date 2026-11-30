"""Fixed offline fixture benchmark; socket connections forbidden."""
from pathlib import Path
import json
import sys
import time
from unittest.mock import patch
from tempfile import TemporaryDirectory
from uuid import uuid4

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parents[1]))
from lxml import html
from divar_collector import result_parser as parser, normalizer

if len(sys.argv) > 1 and sys.argv[1] == 'before':
    # Captured bytecode from the actual pre-change modules, same interpreter.
    import importlib.machinery
    import importlib.util
    import divar_collector
    for name in ('normalizer', 'result_parser', 'repository'):
        fullname = 'divar_collector.' + name
        loader = importlib.machinery.SourcelessFileLoader(fullname,
            str(OUT / 'baseline-pyc' / (name + '.cpython-313.pyc')))
        spec = importlib.util.spec_from_loader(fullname, loader)
        module = importlib.util.module_from_spec(spec)
        sys.modules[fullname] = module
        setattr(divar_collector, name, module)
        loader.exec_module(module)
    parser, normalizer = divar_collector.result_parser, divar_collector.normalizer


def run():
    fixture = (OUT.parent / 'divar-browser-discovery-20261129-192531/final-sanitized.html').read_text(encoding='utf-8')
    cache = parser.CardCache()
    observed = full = normalized = 0
    start = time.perf_counter()
    for index in range(100):
        tree = html.fromstring(fixture)
        for anchor in parser.selectors.query(tree, parser.RESULT_SELECTORS['card']):
            anchor.set('style', f'transform:translateY({index}px)')
            anchor.set('data-index', str(index))
            anchor.set('class', anchor.get('class') + f' presentation-{index}')
        cards, _ = parser.parse_cards(tree, cache=cache)
        full += cache.stats['full_parsed']
        observed += len(cards)
        for card in cards:
            if card.post_id in cache.changed_ids:
                normalizer.card_fields(card)
                normalized += 1
    elapsed = time.perf_counter()-start
    return dict(observed=observed, unique=len({c.post_id for c in cards}), full_parsed=full,
                normalized=normalized, parser_normalizer_seconds=elapsed)


def repository_run():
    import os
    from sqlalchemy import event
    from divar_collector import repository, queue
    from divar_collector.store import Store, Limits
    from divar_collector.models import Base, DivarWorkerSlot
    fixture = (OUT.parent / 'divar-browser-discovery-20261129-192531/final-sanitized.html').read_text(encoding='utf-8')
    with TemporaryDirectory() as folder:
        store = Store('sqlite:///' + Path(folder, 'benchmark.sqlite3').as_posix(),
            Limits(deadline_seconds=600, lease_seconds=660))
        Base.metadata.create_all(store.engine)
        with store.session() as db:
            db.add(DivarWorkerSlot(id=1))
        job = queue.enqueue(store, submission_key=uuid4().hex, search_url='https://divar.ir/s/tabriz/buy-apartment',
            query_fingerprint='offline-benchmark', policy_version='test', parser_version='test', max_posts=9)
        claim = queue.claim(store, 'offline-benchmark')
        queries = []
        event.listen(store.engine, 'before_cursor_execute', lambda *args: queries.append(1))
        cache = parser.CardCache()
        normalized = full = full_calls = light_calls = observed = 0
        prices = {}
        start = time.perf_counter()
        for index in range(20):
            tree = html.fromstring(fixture)
            for anchor in parser.selectors.query(tree, parser.RESULT_SELECTORS['card']):
                anchor.set('style', f'transform:translateY({index}px)')
                anchor.set('data-index', str(index))
            cards, _ = parser.parse_cards(tree, cache=cache)
            observed += len(cards)
            full += cache.stats['full_parsed']
            unchanged = []
            for card in cards:
                if card.post_id in cache.changed_ids:
                    fields = normalizer.card_fields(card)
                    normalized += 1
                    repository.save_discovered_post(store, claim, source_post_id=card.post_id,
                        canonical_url=card.url, parser_version='test', title_raw=card.title_raw,
                        price_text_raw=card.price_text_raw, fields=fields, card_only=True)
                    full_calls += 1
                    prices[card.post_id] = str(fields['price_amount']) if fields.get('price_amount') is not None else None
                else:
                    unchanged.append(dict(source_post_id=card.post_id, price_text_raw=card.price_text_raw,
                                          price_normalized=prices[card.post_id]))
            if unchanged:
                if hasattr(repository, 'record_card_observations'):
                    repository.record_card_observations(store, claim, observations=unchanged)
                    light_calls += 1
                else:
                    for item in unchanged:
                        repository.record_card_observation(store, claim, **item)
                        light_calls += 1
        elapsed = time.perf_counter() - start
        import sqlite3
        with sqlite3.connect(Path(folder, 'benchmark.sqlite3')) as db:
            records = db.execute('select count(*) from divar_posts').fetchone()[0]
            observations = db.execute('select count(*) from divar_post_observations').fetchone()[0]
        db.close()
        store.close()
        return dict(windows=20, observed=observed, full_parsed=full, normalized=normalized,
            repository_full_calls=full_calls, repository_light_calls=light_calls,
            sql_statements=len(queries), records=records, observations=observations, seconds=elapsed)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('OFFLINE ONLY')):
        result = run()
        result['sqlite_pipeline'] = repository_run()
    (OUT / (sys.argv[1] + '.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
