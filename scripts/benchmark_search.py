#!/usr/bin/env python3
"""Time a repeatable, isolated WorkBuddy-to-FTS5 workflow with synthetic histories."""
import argparse
import json
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import corpus, registry
from relay.adapters.workbuddy import WorkBuddyAdapter


def measure(action, runs):
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        action()
        samples.append(round(1000 * (time.perf_counter() - start), 2))
    return {'median_ms': statistics.median(samples), 'samples_ms': samples}


def benchmark(count, length, runs):
    with tempfile.TemporaryDirectory(prefix='relay-benchmark-') as tmp:
        root = Path(tmp)
        source = root / 'fixture'
        project = source / 'projects' / 'atlas'
        project.mkdir(parents=True)
        prefix = 'unit example review complete '
        filler = (prefix * (length // len(prefix) + 1))[:length]
        for i in range(count):
            suffix = ' lookup 测试流程 %d' % i
            row = {'type': 'message', 'role': 'user', 'cwd': '/atlas',
                   'content': [{'type': 'input_text', 'text': filler[:-len(suffix)] + suffix}]}
            (project / ('row-%06d.jsonl' % i)).write_text(json.dumps(row, ensure_ascii=False) + '\n', encoding='utf-8')
        store = corpus.Corpus(root)

        def refresh(expected):
            state = store.update(sources=['workbuddy'], packages=False)
            if (not state['ok'] or state['limited'] or state['processed'] != count or state['indexed'] != expected
                    or state['unchanged'] != count - expected):
                raise RuntimeError(str(state)[:500])

        def page(query, offset):
            result = store.search(query, offset=offset, limit=10)
            if len(result['results']) != 10 or not result['more']:
                raise RuntimeError('The test query did not find a full page and more results')

        result = dict(os=platform.system(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                      documents=count, characters_each=length)
        adapter = WorkBuddyAdapter(home=str(source))
        with patch.object(registry, 'get', return_value=adapter):
            result['create'] = measure(lambda: refresh(count), 1)
            result['unchanged'] = measure(lambda: refresh(0), runs)
            result['chinese'] = measure(lambda: page('测试流程', 0), runs)
            result['english_page'] = measure(lambda: page('lookup', count // 2), runs)
            result['database_bytes'] = store.path.stat().st_size
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=120)
    parser.add_argument('--length', type=int, default=80)
    parser.add_argument('--runs', type=int, default=5)
    args = parser.parse_args()
    if not (22 <= args.count <= 10000 and 32 <= args.length <= 190000 and 1 <= args.runs <= 50
            and args.count * args.length <= 20000000):
        parser.error('Use 22–10000 documents of 32–190000 characters, at most 20M characters total, 1–50 runs')
    print(json.dumps(benchmark(args.count, args.length, args.runs), indent=2))
