"""CodeBuddy CLI journal replay. Keep the current branch and its title facts."""
from __future__ import annotations

from .. import ir
from ..messages import text
from ..paths import safe_ms

TITLES = {'custom-title': 'customTitle', 'ai-title': 'aiTitle', 'topic': 'topic'}
ITEMS = ('message', 'reasoning', 'function_call', 'function_call_result')
MARKER = 'resend-fork-notice'


def _separator(row):
    return ((row.get('providerData') or {}).get('isSessionSeparator') is True
            or (row.get('role') == 'system' and str(row.get('id')).startswith(('clear-', 'session-separator-'))))


def _generated(value):
    return (value.casefold() not in ('(no content)', '/compact') and
            not (value.startswith('<image_local_path>') and value.endswith('</image_local_path>')))


def _titles(rows):
    latest = {}
    for row in rows:
        facts = (row.get('meta') or {}).get('codebuddy.ai/sessionTitle') if row.get('type') == 'session-meta' else None
        for fact in (facts if isinstance(facts, list) else [row]):
            if not isinstance(fact, dict):
                continue
            kind = fact.get('type')
            if kind not in TITLES:
                continue
            value = fact.get(TITLES[kind])
            if not isinstance(value, str) or not value.strip():
                continue
            value = value.strip()
            if kind != 'custom-title' and not _generated(value):
                continue
            stamp = safe_ms(fact.get('timestamp'))
            previous = latest.get(kind)
            if previous and stamp is not None and previous[0] is not None and stamp < previous[0]:
                continue
            latest[kind] = (stamp, value)
    return next((latest[k][1] for k in TITLES if k in latest), '')


def _branch(rows, last_marker, separator_id):
    """Do not collapse ordinary transcripts: call and assistant IDs may be shared."""
    items = [(i, row) for i, row in enumerate(rows) if row.get('type') in ITEMS]
    if last_marker is None and not any((r.get('providerData') or {}).get('contentFilterNotice') is True
                                       for _, r in items):
        return [r for _, r in items]
    if last_marker is not None and (not items or items[-1][0] < last_marker):
        head = rows[last_marker].get('parentId')
    else:
        head = items[-1][1].get('id')
        if not head:
            raise ValueError(text('err.codebuddy_branch'))
    lookup = {}
    for index, row in enumerate(rows):
        identity = row.get('id')
        if isinstance(identity, str) and identity:
            lookup.setdefault(identity, []).append((index, row))
    selected = []
    end = len(rows)
    while head is not None and head != separator_id:
        if not isinstance(head, str) or len(lookup.get(head, ())) != 1:
            raise ValueError(text('err.codebuddy_branch'))
        index, entry = lookup[head][0]
        if index >= end:
            raise ValueError(text('err.codebuddy_branch'))
        if entry.get('type') in ITEMS:
            selected.append(entry)
        head, end = entry.get('parentId'), index
    selected.reverse()
    return selected


def replay(records):
    """Read metadata separately. A clear marker resets the visible title and history."""
    cut = next((i for i in reversed(range(len(records))) if _separator(records[i])), None)
    rows = records[cut + 1:] if cut is not None else records
    marker = next((i for i in reversed(range(len(rows))) if rows[i].get('type') == MARKER), None)
    selected = _branch(rows, marker, records[cut].get('id') if cut is not None else None)
    visible = [r for r in selected if r.get('role') not in ('user-context', 'current-context', 'additional-data')]
    metadata = [r for r in rows if r.get('type') == 'session-meta']
    cleared = (marker is not None or cut is not None) and not visible
    return metadata + visible, _titles(rows) if not cleared else '', cleared


def fallback_title(conv):
    for turn in conv.turns:
        if turn.role == ir.USER:
            value = '\n'.join(b.text for b in turn.blocks if b.kind == ir.TEXT).strip()
            if value and not value.startswith('/') and _generated(value):
                return ir.summarize_line(value, 80)
    return ''
