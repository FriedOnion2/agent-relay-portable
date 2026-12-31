"""Read DeepSeek Harness v4 sessions in a schema-3 SQLite segment store.

Native files belong to DSH. Only a selected session's normalized conversation
can be copied to AgentRelay. Neither a database nor its WAL enters a package.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from functools import lru_cache, partial
from pathlib import Path

from .. import archive, ir
from ..messages import Message, error_text, text
from ..paths import validate_session_id
from .base import SessionInfo
from .context import ContextSource
from .dsh import parse_records

APPLICATION = 0x44535043
SCHEMA = 3
TABLES = {'sessions', 'segments', 'segment_paths', 'events', 'cold_segments'}
MAX_EVENTS = 100000
MAX_HEADER = 64 * 1024
MAX_SEGMENTS = 4096
OPEN_END = 9007199254740991
# DeepSeek Harness 0.4.0-rc.2, dsh-session known-event-types, v4.
# An unknown required event can change the meaning of the rest of the log.
EVENT_TYPES = frozenset("""
action-cards/decision agent-preset/selected agent/inbox/spliced approval/asked approval/decided
approval/policy assistant/attempt assistant/message command/done command/run compaction/end
compaction/prune compaction/start compaction/summary deliverables/presented developer/message
environment/change feedback/message-delete feedback/message-put feedback/record goal/change hook/invoked
hook/result image/offload job/registered job/settled llm/retry llm/retry-started model/selection
permission/preset plan/mode request/context request/header sandbox/mode schedule/change
session-log-deepseek/delivery-accepted session/end-seed session/title session/title-llm-request step/end
step/start subagent/catalog subagent/descriptor subagent/model-selection-policy system/message
team/member team/message/delivered team/message/queued team/mode team/task todo/write
tool-workflow/agent-end tool-workflow/agent-start tool-workflow/run-end tool-workflow/run-start
tool/call tool/ptc-dispatch tool/ptc-dispatch-start tool/result turn/end turn/start user/message
web/deepseek-search-llm-request working-directory/change workspace-root/change workspace/changes
""".split())
HEADER = """SELECT session_id, head_segment_id, inherited_count,
    CASE WHEN length(cast(header AS blob)) <= 65536 THEN header END AS header
    FROM sessions"""
SUMMARY = """SELECT s.*, tail.time AS updated, cold.archive, cold.bytes, cold.sha256
    FROM (""" + HEADER + """) AS s
    LEFT JOIN cold_segments cold ON cold.segment_id = s.head_segment_id
    LEFT JOIN events tail ON tail.event_no = (
        SELECT event_no FROM events WHERE segment_id = s.head_segment_id ORDER BY seq DESC LIMIT 1)"""


def _invalid():
    return ValueError(text('err.dsh_db_record'))


def supports_native_schema():
    # DSH generates virtual columns with ->>. The simple segment fixture does
    # not need them, and SQLite can be built without JSON even on recent hosts.
    try:
        with closing(sqlite3.connect(':memory:')) as db:
            return db.execute("SELECT json_valid('{}'), json_type('{}'), '[1]' ->> 0").fetchone() == (1, 'object', 1)
    except sqlite3.Error:
        return False


def runtime_error():
    return text('err.dsh_db_runtime', version=sqlite3.sqlite_version)


def _check_header(row):
    if row is None or not isinstance(row['header'], str):
        raise _invalid()
    data = json.loads(row['header'])
    if (not isinstance(data, dict) or data.get('version') != 4 or data.get('id') != row['session_id']
            or not isinstance(data.get('cwd', ''), str) or type(data.get('createdAt')) is not int
            or not 0 <= data['createdAt'] < 253402214400000 or type(data.get('isSeeded')) is not bool
            or type(row['inherited_count']) is not int or not 0 <= row['inherited_count'] <= MAX_EVENTS
            or (not data['isSeeded'] and row['inherited_count'])):
        raise _invalid()
    validate_session_id(data['id'])
    return data


def _label(kind, data):
    from .dsh import blocks
    if kind == 'session/title':
        label = data.get('title')
        if isinstance(label, str) and label.strip():
            return ir.summarize_line(label, 80)
    if kind == 'user/message' and (data.get('source') or {}).get('kind', 'user') == 'user':
        words = [b.text for b in blocks(data.get('content')) if b.kind == ir.TEXT and b.text]
        return ir.summarize_line("\n".join(words), 60)
    return ''


def _segment_summary(db, segment, base, end):
    # Two small index walks on (segment_id, type, seq) avoid sorting a
    # shared ancestor's entire history for each fork. Skip blank candidates.
    query = """SELECT codec, CASE WHEN length(cast(data AS blob)) <= 65536 THEN data END AS data
        FROM events WHERE segment_id=? AND type=? AND seq>=? AND seq<? ORDER BY seq """
    for kind, order in (('session/title', 'DESC'), ('user/message', 'ASC')):
        for entry in db.execute(query + order + ' LIMIT 16', (segment, kind, base, end)):
            data = entry['data']
            if data is None:
                continue
            if entry['codec'] == 1:
                data = _decompress(data, MAX_HEADER)
            elif entry['codec'] != 0 or not isinstance(data, str):
                continue
            value = _label(kind, json.loads(data))
            if value:
                return kind, value
    return '', ''


class _Summaries:
    """Budgets and ancestor cache live only as long as one read snapshot."""

    def __init__(self, db, database):
        self.db = db
        self.database = database
        self.segment = lru_cache(maxsize=1024)(partial(_segment_summary, db))
        self.remaining = 8 * 1024 * 1024
        self.files = 256

    def _cold_title(self, row, header):
        limit = min(self.remaining, 512 * 1024)
        if not self.files or not 0 < row['bytes'] <= limit:
            return ''
        self.files -= 1
        # Reserve the full allowance on failures, refund unused bytes only
        # after the pinned archive has been successfully decoded.
        self.remaining -= limit
        events, size = _cold(self.database, row, header, row['inherited_count'], limit)
        self.remaining += limit - max(row['bytes'], size)
        value = ''
        for event in events:
            if not value or event['type'] == 'session/title':
                value = _label(event['type'], event['data']) or value
        return value

    def title(self, row, header):
        try:
            if row['archive'] is not None:
                return self._cold_title(row, header) or header['id']
            head = row['head_segment_id']
            lineage = _lineage(self.db, head) if header['isSeeded'] else [(head, 0, OPEN_END)]
            value = ''
            for segment, base, end in lineage:
                kind, label = self.segment(segment, base, end)
                if not value or kind == 'session/title':
                    value = label
            return value or header['id']
        except (ValueError, OSError, AttributeError, TypeError, KeyError, RecursionError):
            # Full event validation and larger reads happen only on open.
            return header['id']


def _decompress(value, limit):
    if not isinstance(value, bytes) or not value or len(value) > archive.MAX_FILE or limit <= 0:
        raise _invalid()
    try:
        import zstandard as zstd
    except ImportError:
        raise ValueError(text('err.compressed_dsh_session_detected_install_zstandard_from_requirements_optional_txt')) from None
    try:
        size = zstd.frame_content_size(value)
        if size > limit:
            raise ValueError(text('err.decompressed_dsh_content_exceeds_the_32_mib_read_limit'))
        decoder = zstd.ZstdDecompressor(max_window_size=archive.MAX_FILE).decompressobj()
        result = bytearray()
        for start in range(0, len(value), 256):
            if decoder.eof:
                raise _invalid()
            result.extend(decoder.decompress(value[start:start + 256]))
            if len(result) > limit:
                raise ValueError(text('err.decompressed_dsh_content_exceeds_the_32_mib_read_limit'))
        if not decoder.eof or decoder.unused_data:
            raise _invalid()
        return bytes(result)
    except zstd.ZstdError:
        raise _invalid() from None


def _cold_path(database, name):
    if not isinstance(name, str) or str(uuid.UUID(name)) != name:
        raise _invalid()
    directory = Path(str(database) + '.cold')
    if not directory.is_dir() or archive.is_link(directory):
        raise _invalid()
    return directory / (name + '.jsonl.zst')


def _cold(database, locator, header, inherited, limit=archive.MAX_FILE):
    # The SQLite reference pins a complete, self-contained snapshot. Do not
    # search for similarly named archives or warm the original database.
    path = _cold_path(database, locator['archive'])
    if archive.is_link(path) or path.stat().st_size != locator['bytes'] or locator['bytes'] > limit:
        raise _invalid()
    raw = archive.read_file(path)
    if len(raw) != locator['bytes'] or hashlib.sha256(raw).hexdigest() != locator['sha256']:
        raise _invalid()
    body = _decompress(raw, limit)
    if not body.endswith(b'\n') or body.count(b'\n') > MAX_EVENTS + 1:
        raise _invalid()
    first, _, rest = body.partition(b'\n')
    meta = json.loads(first.decode('utf-8'))
    if (not isinstance(meta, dict) or meta.pop('inheritedEventCount', 0) != inherited
            or dict({'delegationDepth': 0}, **meta) != dict({'delegationDepth': 0}, **header)):
        raise _invalid()
    return [json.loads(line.decode('utf-8')) for line in rest.split(b'\n')[:-1]], len(body)


def _lineage(db, head):
    """Cross-check materialized path cuts against the actual parent chain."""
    rows = db.execute('SELECT member_id,end_seq FROM segment_paths WHERE segment_id=? LIMIT ?',
                      (head, MAX_SEGMENTS + 1)).fetchall()
    paths = dict(rows)
    if not paths or len(paths) != len(rows) or len(paths) > MAX_SEGMENTS:
        raise _invalid()
    lineage = []
    segment, end = head, OPEN_END
    while segment is not None:
        if paths.pop(segment, None) != end:
            raise _invalid()
        row = db.execute('SELECT parent_id,base_seq FROM segments WHERE segment_id=?', (segment,)).fetchone()
        if not row or type(row['base_seq']) is not int or not 0 <= row['base_seq'] <= end:
            raise _invalid()
        lineage.append((segment, row['base_seq'], end))
        segment, end = row
    if paths or end != 0:
        raise _invalid()
    return reversed(lineage)


def _envelope(entry, seq):
    if (seq >= MAX_EVENTS or seq != entry['seq'] or type(entry['time']) is not int
            or not isinstance(entry['type'], str) or not entry['type'] or len(entry['type']) > 128
            or entry['ignorable'] not in (None, 1) or type(entry['codec']) is not int):
        raise _invalid()
    event = {'seq': seq, 'type': entry['type'], 'time': entry['time']}
    op = entry['surface_op']
    if op is not None:
        if not isinstance(op, str):
            raise _invalid()
        if op != 'append':
            op = json.loads(op)
            if (not isinstance(op, dict) or op.get('op') != 'replace' or set(op) != {'op', 'startSeq', 'endSeq'}
                    or any(type(op[key]) is not int or op[key] < 0 for key in ('startSeq', 'endSeq'))):
                raise _invalid()
        event['surfaceOp'] = op
    if entry['source_seqs'] is not None:
        if not isinstance(entry['source_seqs'], str):
            raise _invalid()
        refs = json.loads(entry['source_seqs'])
        if not isinstance(refs, list) or any(type(n) is not int or n < 0 for n in refs):
            raise _invalid()
        event['sourceEventSeqs'] = refs
    if entry['ignorable']:
        event['ignorable'] = True
    return event


# The UNIQUE(segment_id,seq) index lets SQLite stream a segment in order
# without sorting the complete history (including every BLOB) in a temp file.
EVENTS = """SELECT seq,time,codec,ignorable,
    CASE WHEN length(cast(type AS blob)) <= 128 THEN type END AS type,
    CASE WHEN length(cast(surface_op AS blob)) > 65536 THEN 0 ELSE surface_op END AS surface_op,
    CASE WHEN length(cast(source_seqs AS blob)) > 65536 THEN 0 ELSE source_seqs END AS source_seqs,
    CASE WHEN length(cast(data AS blob)) <= ? THEN data END AS data
    FROM events WHERE segment_id=? AND seq<? ORDER BY seq LIMIT ?"""


def _events(db, database, row, header):
    head = row['head_segment_id']
    lineage = _lineage(db, head)
    locator = db.execute('SELECT archive,bytes,sha256 FROM cold_segments WHERE segment_id=?', (head,)).fetchone()
    archived = _cold(database, locator, header, row['inherited_count'])[0] if locator else None
    remaining = archive.MAX_FILE
    result = []
    for segment, base, end in lineage:
        if len(result) != base:
            raise _invalid()
        for entry in db.execute(EVENTS, (archive.MAX_FILE, segment, end, MAX_EVENTS + 1 - base)):
            seq = len(result)
            event = _envelope(entry, seq)
            data = entry['data']
            if archived is not None:
                if (entry['codec'] != 254 or segment != head or data != b'' or seq >= len(archived)
                        or not isinstance(archived[seq], dict)
                        or {k: v for k, v in archived[seq].items() if k != 'data'} != event):
                    raise _invalid()
                result.append(archived[seq])
                continue
            if entry['codec'] == 0 and isinstance(data, str):
                raw = data.encode('utf-8')
            elif entry['codec'] == 1:
                raw = _decompress(data, remaining)
            else:
                raise _invalid()
            remaining -= len(raw) + len(entry['surface_op'] or '') + len(entry['source_seqs'] or '')
            if remaining < 0:
                raise ValueError(text('err.dsh_log_exceeds_the_32_mib_read_limit'))
            event['data'] = json.loads(raw.decode('utf-8'))
            result.append(event)
    if len(result) < row['inherited_count'] or (archived is not None and len(archived) != len(result)):
        raise _invalid()
    last_marker = None
    for event in result:
        kind = event['type']
        if kind not in EVENT_TYPES:
            if event.get('ignorable') is not True:
                raise ValueError(text('err.dsh_required_event'))
            # Extensions may carry arbitrary JSON. Keep sequence positions
            # without interpreting a plugin's data as a core message.
            event['data'] = {}
        elif not isinstance(event.get('data'), dict):
            raise _invalid()
        elif kind == 'session/end-seed' and event['data'].get('inherited') is True:
            last_marker = event['seq']
    expected = row['inherited_count'] if header['isSeeded'] else None
    if last_marker != expected:
        raise _invalid()
    return result


def _stat(path):
    try:
        info = path.stat()
        # Content changes on a closed DB advance SQLite's change counter.
        # WAL resets replace its header salts. The live index header also
        # records commits that reuse an already allocated WAL.
        limit = 32 if path.name.endswith('-wal') else 100
        with path.open('rb') as stream:
            header = stream.read(limit)
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns, info.st_ino, header


def _store_stamp(path, wal):
    database = _stat(path)
    change = _stat(wal)
    live = None
    if change and change[0]:
        # Refuse orphaned WALs instead of letting SQLite create sidecars
        # inside the client's store.
        shm = Path(str(path) + '-shm')
        if not shm.is_file():
            raise _invalid()
        with shm.open('rb') as stream:
            live = stream.read(96)  # both copies of the wal-index header, excluding reader marks
    return database, change, live


class DshSqliteAdapter(ContextSource):
    name = 'dsh_sqlite'
    label = 'DeepSeek Harness · SQLite'

    def __init__(self, home=None, clean=True, restored_home=None):
        super().__init__(home, clean, restored_home)
        self.database = Path(self.home) / 'sessions' / '.segments' / 'sessions.sqlite'

    def available(self):
        return self.database.is_file() or self.restored_home.is_dir()

    @contextmanager
    def _snapshot(self):
        path = self.database
        wal = Path(str(path) + '-wal')
        try:
            for candidate in (path.parent.parent, path.parent, path, wal, Path(str(path) + '-shm'),
                              Path(str(path) + '-journal')):
                if os.path.lexists(candidate) and archive.is_link(candidate):
                    raise _invalid()
            path.resolve().relative_to(Path(self.home).resolve())
            stamp = _store_stamp(path, wal)
            # Never ignore an existing WAL. On a closed database immutable
            # mode avoids the SQLite sidecar files even on a read-only disk.
            live = stamp[1] and stamp[1][0]
            uri = path.resolve().as_uri() + '?mode=ro' + ('' if live else '&immutable=1')
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA query_only=ON')
                if hasattr(db, 'setlimit'):
                    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, archive.MAX_FILE + MAX_HEADER)
                deadline = time.monotonic() + 8
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 20000)
                db.execute('BEGIN')
                if (db.execute('PRAGMA application_id').fetchone()[0] != APPLICATION
                        or db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA):
                    raise ValueError(text('err.dsh_db_schema'))
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                   "AND upper(sql) NOT LIKE '%VIRTUAL TABLE%'")}
                if not TABLES.issubset(tables):
                    raise ValueError(text('err.dsh_db_schema'))
                yield db
            if stamp != _store_stamp(path, wal):
                raise ValueError(text('err.source_file_is_changing_update_the_index_again'))
        except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, RecursionError,
                KeyError, IndexError, AttributeError) as exc:
            if isinstance(exc, sqlite3.Error) and not supports_native_schema():
                raise ValueError(runtime_error()) from None
            if exc.args and isinstance(exc.args[0], Message):
                raise
            raise _invalid() from None

    def discover(self):
        restored = {row.id: row for row in super().discover()}
        if self.database.is_file():
            try:
                with self._snapshot() as db:
                    rows = []
                    stamp = _store_stamp(self.database, Path(str(self.database) + '-wal'))
                    change = hashlib.sha256(repr(stamp).encode('ascii')).hexdigest()
                    summaries = _Summaries(db, self.database)
                    for row in db.execute(SUMMARY):
                        sid = row['session_id']
                        try:
                            if sid in restored:
                                restored.pop(sid)
                                raise _invalid()
                            header = _check_header(row)
                            updated = row['updated'] if row['updated'] is not None else header['createdAt']
                            if type(updated) is not int or not 0 <= updated < 253402214400000:
                                raise _invalid()
                            paths = (_cold_path(self.database, row['archive']),) if row['archive'] is not None else ()
                            title = summaries.title(row, header)
                            rows.append(SessionInfo(self.name, sid, title, header.get('cwd', ''), '',
                                header['createdAt'], updated, 0, None, str(self.database),
                                native_id=sid, dependencies=paths, dependency_digest=change))
                        except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
                            rows.append(SessionInfo(self.name, str(sid), str(sid), '', '', None, None, 0, None,
                                                    str(self.database), False, text('err.dsh_db_record')))
                yield from rows
            except ValueError as exc:
                yield SessionInfo(self.name, 'unreadable:sqlite', self.label, '', '', None, None, 0, None,
                                  str(self.database), False, error_text(exc))
        yield from restored.values()

    def _native(self, sid):
        with self._snapshot() as db:
            row = db.execute(HEADER + ' WHERE session_id=?', (sid,)).fetchone()
            header = _check_header(row)
            events = _events(db, self.database, row, header)
            conv = parse_records([dict(header, type='session'), *events], str(self.database), self.name)
            conv.meta['source_format'] = 'dsh-sqlite-v3'
            if not conv.turns:
                raise _invalid()
        return conv

    def reserved_id(self, sid):
        if (self.restored_home / (validate_session_id(sid) + '.json')).exists():
            return True
        if not self.database.is_file():
            return False
        with self._snapshot() as db:
            return db.execute('SELECT 1 FROM sessions WHERE session_id=?', (sid,)).fetchone() is not None

    def read(self, sid):
        restored = self.restored_home / (validate_session_id(sid) + '.json')
        if restored.is_file():
            if self.database.is_file():
                with self._snapshot() as db:
                    if db.execute('SELECT 1 FROM sessions WHERE session_id=?', (sid,)).fetchone():
                        raise _invalid()
            return super()._read(restored, self.restored_home, True)
        return self._native(sid)
