"""Resolve Codex paginated rollouts without loading a parent past its bookmark."""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import uuid
from contextlib import closing
from itertools import chain, islice
from pathlib import Path

from .. import archive
from ..messages import text
from ..paths import _zstd_lines, parse_jsonl_lines

MAX_SEGMENTS = 64
_UUID = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
_NAME = re.compile(r'rollout-(\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d)-(' + _UUID + r')(?:_(' + _UUID + r'))?\.jsonl(?:\.zst)?')


def invalid():
    return ValueError(text('err.codex_lineage'))


def _identities(path):
    match = _NAME.fullmatch(os.path.basename(path))
    if not match:
        return None
    date, owner, physical = match.groups()
    try:
        datetime.datetime.strptime(date, '%Y-%m-%dT%H-%M-%S')
    except ValueError:
        return None
    return owner.lower(), (physical or owner).lower()


def _position(value):
    if not isinstance(value, dict):
        raise invalid()
    parent = value.get('thread_id')
    end = value.get('end_ordinal_exclusive')
    offset = value.get('end_byte_offset')
    if (not isinstance(parent, str) or not re.fullmatch(_UUID, parent)
            or type(end) is not int or not 1 <= end < 2**64 - 1 or type(offset) is not int or offset <= 0):
        raise invalid()
    return str(uuid.UUID(parent)), end, offset


class RolloutLookup:
    """One lazy lookup per discovery/index pass, scoped to a single home."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.lookup = None

    def parent(self, physical):
        if self.lookup is None:
            lookup = {}
            for folder in ('sessions', 'archived_sessions'):
                root = os.path.join(self.adapter.root, folder)
                for path in self.adapter._iter_files(root, 'rollout-*.jsonl*'):
                    ids = _identities(path)
                    if not ids or (path.endswith('.zst') and os.path.isfile(path[:-4])):
                        continue
                    lookup.setdefault(ids[1], []).append(path)
            self.lookup = lookup
        matches = self.lookup.get(physical, ())
        if len(matches) != 1:
            raise invalid()
        return matches[0]

    def check_path(self, path):
        # Never derive a path from a metadata field. Check each component
        # before opening an enumerated file, including Windows junctions.
        root = Path(self.adapter.root).absolute()
        candidate = Path(path).absolute()
        parts = candidate.relative_to(root).parts
        if not parts or parts[0] not in ('sessions', 'archived_sessions') or '..' in parts:
            raise invalid()
        current = root
        for name in parts:
            current /= name
            if archive.is_link(current):
                raise invalid()
        candidate.resolve().relative_to(root.resolve())
        if not candidate.is_file():
            raise invalid()


def _attached(meta, base, ids):
    if not meta.get('attached_thread') or not base:
        return False
    parent = meta.get('forked_from_id')
    end = meta.get('forked_from_ordinal_exclusive')
    if not parent:
        raise invalid()
    if end is None and (base[0] == parent or (ids and ids[0] == ids[1])):
        end = base[1]
    if type(end) is not int or end < 0:
        raise invalid()
    return base[1] <= end


def _child_only(records):
    # An attached mid-turn fork can store model guidance followed by an
    # inherited abort before the first child event. Never show that prefix.
    prefix = list(islice(records, 3))
    for i, row in enumerate(prefix):
        kind = row.get('type')
        event = (row.get('payload') or {}).get('type')
        if kind == 'event_msg' and event == 'turn_aborted':
            return chain(prefix[i + 1:], records)
        if kind != 'response_item' and not (kind == 'event_msg' and event == 'thread_settings_applied'):
            break
    return chain(prefix, records)


class History:
    def __init__(self, lookup, limit):
        self.lookup = lookup
        self.limit = self.remaining = limit
        self.dependencies = []
        self.parent_digest = hashlib.sha256()
        self.seen = set()
        self.has_parent = self.has_hidden_prefix = self.external_images = False
        self.start = 0

    def _physical(self, path, bookmark):
        """Count actual decoded bytes, preserving UTF-8 multibyte characters and LF."""
        self.lookup.check_path(path)
        size = os.path.getsize(path)
        compressed = path.endswith('.zst')
        offset = bookmark[2] if bookmark else None
        if (offset and offset > self.remaining) or (not bookmark and size > self.limit):
            raise ValueError(text('err.codex_too_large'))
        with open(path, 'rb') as stream:
            def lines():
                if compressed:
                    yield from _zstd_lines(stream, self.remaining, prefix_bytes=offset)
                    return
                while True:
                    line = stream.readline(self.remaining + 1)
                    if not line:
                        break
                    yield line

            def bounded():
                used = 0
                for line in lines():
                    self.remaining -= len(line)
                    if self.remaining < 0:
                        raise ValueError(text('err.codex_too_large'))
                    used += len(line)
                    if offset and (used > offset or not line.endswith(b'\n')):
                        raise invalid()
                    if offset:
                        # st_ctime is creation time on Windows. Catch same-size
                        # parent edits even if a sync tool preserves mtime.
                        self.parent_digest.update(line)
                    yield line
                    if offset and used == offset:
                        return  # Do not inspect later, unrelated parent records.
                if offset and used != offset:
                    raise invalid()

            for record, _ in parse_jsonl_lines(bounded(), strict=True):
                yield record

    def records(self, path):
        for row in self._walk(os.fspath(path), None):
            if row.get('images'):
                self.external_images = True
            yield row

    def _walk(self, path, bookmark):
        ids = _identities(path)
        if len(self.seen) >= MAX_SEGMENTS:
            raise invalid()
        if ids:
            if ids[1] in self.seen:
                raise invalid()
            self.seen.add(ids[1])
        with closing(self._physical(path, bookmark)) as physical:
            first = next(physical, None)
            # Older streamed exports can start with empty event envelopes.
            # No history, visibility or ordinal information is discarded here.
            while (first and not bookmark and first.get('type') == 'event_msg'
                   and first.get('payload') == {} and 'ordinal' not in first):
                first = next(physical, None)
            if not first or first.get('type') != 'session_meta':
                if bookmark:
                    raise invalid()
                if first:
                    yield first
                for row in physical:
                    if row.get('type') == 'session_meta':
                        raise invalid()
                    yield row
                return
            meta = first.get('payload')
            if not isinstance(meta, dict):
                raise invalid()
            base = _position(meta['history_base']) if meta.get('history_base') is not None else None
            start = meta.get('subagent_history_start_ordinal')
            strict = bool(bookmark or base or start is not None or meta.get('history_mode') == 'paginated')
            ordinal = base[1] if base else 0
            if strict:
                if (meta.get('history_mode') != 'paginated' or type(first.get('ordinal')) is not int
                        or first['ordinal'] != ordinal or (ids and ids[0] != meta.get('id'))
                        or (bookmark and (not ids or ids[1] != bookmark[0] or ordinal >= bookmark[1]))):
                    raise invalid()
                if start is not None:
                    if type(start) is not int or not 0 <= start < 2**64:
                        raise invalid()
                    self.has_hidden_prefix = True
                    self.start = max(self.start, start)
            if not bookmark:
                yield first
            attached = _attached(meta, base, ids)
            if base:
                self.has_parent = True
                # An explicit child boundary can make the entire parent invisible.
                if not attached and self.start < base[1]:
                    parent = self.lookup.parent(base[0])
                    self.dependencies.append(parent)
                    yield from self._walk(parent, base)
                elif base[0] in self.seen:
                    raise invalid()
            def segment():
                nonlocal ordinal
                for row in physical:
                    if row.get('type') == 'session_meta':
                        raise invalid()
                    if strict:
                        # Codex's paginated projection skips missing, repeated
                        # and regressing ordinals, but accepts forward gaps.
                        current = row.get('ordinal')
                        if current is None:
                            # Standalone imports may be followed by unnumbered
                            # legacy rollback events. Ignoring one would expose
                            # deleted turns. A shared prefix requires a position.
                            if (row.get('type') == 'event_msg'
                                    and (row.get('payload') or {}).get('type') == 'thread_rolled_back'):
                                if bookmark or base or start is not None:
                                    raise invalid()
                                yield dict(row, ordinal=ordinal)
                            continue
                        if type(current) is int and 0 <= current <= ordinal:
                            continue
                        if type(current) is not int or not 0 <= current < 2**64 - 1:
                            raise invalid()
                        ordinal = current
                    if bookmark and ordinal >= bookmark[1]:
                        raise invalid()
                    yield row
            records = segment()
            for row in _child_only(records) if attached else records:
                if not strict or row['ordinal'] >= self.start:
                    yield row
            if (bookmark and ordinal + 1 != bookmark[1]) or (not bookmark and ordinal + 1 < self.start):
                raise invalid()
