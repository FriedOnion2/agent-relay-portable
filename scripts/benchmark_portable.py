#!/usr/bin/env python3
"""Measure synthetic backups and conversion previews without using a client profile."""
import argparse
import json
import os
import platform
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import archive, backup, conversion, registry
from relay.adapters.codex import CodexAdapter
from relay.adapters.workbuddy import WorkBuddyAdapter


def line(row):
    return (json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8')


def fixtures(source, count):
    folder = Path(source.home)
    titles = []
    expected = {}
    for i in range(count):
        if source.name == 'workbuddy':
            sid = 'row-%d' % i
            path = folder / 'projects' / 'atlas' / (sid + '.jsonl')
            data = line({'type': 'message', 'role': 'user', 'cwd': '/atlas',
                         'content': [{'type': 'input_text', 'text': 'lookup 样本%d ' % i + 'workbench ' * 60}]})
        else:
            sid = '0199aaaa-0000-7000-8000-%012x' % i
            path = folder / ('rollout-2026-09-01T01-01-01-' + sid + '.jsonl')
            data = line({'type': 'session_meta', 'payload': {'id': sid, 'cwd': '/atlas'}})
            data += line({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
                          'content': [{'type': 'input_text', 'text': '合成样例 %d' % i}]}})
            titles.append([line({'id': sid, 'thread_name': '合成标题 %d-%d' % (i, n),
                                 'updated_at': '2026-09-01T01:01:01Z'}) for n in range(10)])
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        expected[sid] = data, b''.join(titles[i]) if titles else b''
    if titles:
        Path(source.index_path).write_bytes(b''.join(row for group in zip(*titles) for row in group))
    return expected


def measure_backup(agent, count):
    with tempfile.TemporaryDirectory(prefix='relay-native-') as temp:
        root = Path(temp)
        cls = CodexAdapter if agent == 'codex' else WorkBuddyAdapter
        source = cls(home=str(root / agent))
        expected = fixtures(source, count)
        with patch.dict(registry._CACHE, {agent: source}, clear=True), \
                patch.dict(os.environ, RELAY_STORAGE_HOME=str(root / 'storage'), RELAY_PORTABLE_ROOT=temp):
            start = time.perf_counter()
            result = backup.export('sessions', [agent])
            elapsed = time.perf_counter() - start
        if not result['ok'] or result['processed'] != count:
            raise RuntimeError(str(result)[:500])
        manifest, files = archive.read_package(result['path'], backup.KIND)
        for item in manifest['items']:
            prefix = 'items/%s/' % item['key']
            session = item['manifest']['session']
            body = files[prefix + item['manifest']['entry']][0]
            history = files.get(prefix + 'root0/session_index.jsonl', (b'', False))[0]
            if (body, history) != expected.pop(session['id']):
                raise RuntimeError('Native bytes or title history changed')
            if history and json.loads(history.splitlines()[-1])['thread_name'] != session['title']:
                raise RuntimeError('Title in manifest disagrees with the packaged index')
        if expected:
            raise RuntimeError('Incomplete backup')
        return dict(agent=agent, sessions=count, files=len(files), seconds=round(elapsed, 3))


def measure_preview(count):
    # Allocate the input before measuring. One non-BMP character can widen
    # an entire concatenated Python string from one to four bytes per character.
    rows = [{'role': 'user', 'content': 'local history ' + 'x' * 1010}] * (count - 1)
    raw = line(rows + [{'role': 'assistant', 'content': 'ok 💼'}])
    items = conversion.parse(raw)
    tracemalloc.start()
    try:
        report = conversion.preview(items, 'agentrelay-json')
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    if not report['ok'] or report['stats']['turns'] != count:
        raise RuntimeError('Wrong number of turns in preview')
    return dict(turns=count, input_bytes=len(raw), preview_python_peak_bytes=peak)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbuddy', type=int, default=300)
    parser.add_argument('--codex', type=int, default=600)
    parser.add_argument('--turns', type=int, default=24000)
    args = parser.parse_args()
    if not (1 <= args.workbuddy <= 600 and 1 <= args.codex <= 600 and 1 <= args.turns <= 24000):
        parser.error('Use 1–600 sessions per agent and 1–24000 turns')
    print(json.dumps(dict(os=platform.system(), python=platform.python_version(),
                          backups=[measure_backup('workbuddy', args.workbuddy), measure_backup('codex', args.codex)],
                          preview=measure_preview(args.turns)), indent=2))
