#!/usr/bin/env python3
"""Merge the per-OS JSON files written by smoke_all.py into one Markdown support table (stdout)."""
import json
import re
import sys
from pathlib import Path

ICON = {'pass': '✅ 通过', 'fail': '❌ 失败', 'skip': '⏭ 跳过'}
ORDER = ['Linux', 'macOS', 'Windows']


def status(row):
    if row is None:
        return '—'
    label = ICON[row['status']]
    if row['status'] == 'pass':
        version = re.search(r'\b[vV]?(\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?)\b', row['detail'])
        if version:
            return label + ' ' + version[1]
    return label


def main(folder):
    rows = [row for path in sorted(Path(folder).rglob('*.json')) for row in json.loads(path.read_text(encoding='utf-8'))]
    missing = [o for o in ORDER if not any(r['os'] == o for r in rows)]
    clients = list(dict.fromkeys(r['client'] for r in rows))
    cell = {(r['os'], r['client']): r for r in rows}
    out = ['| 软件 | ' + ' | '.join(ORDER) + ' |', '|---|' + '---|' * len(ORDER)]
    for client in clients:
        out.append('| %s | %s |' % (client, ' | '.join(status(cell.get((o, client))) for o in ORDER)))
    if missing:
        out += ['', '缺少报告：' + '、'.join(missing)]
    out += ['', '跳过 / 失败原因：']
    for r in rows:
        if r['status'] != 'pass':
            out.append('- %s · %s：%s' % (r['os'], r['client'], r['detail'].replace('\n', ' ')))
    print('\n'.join(out))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '.')
