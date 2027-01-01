"""Portable, bounded conversation corpus shared by search and Skill discovery.

DELETE journaling keeps completed transactions in one movable SQLite file.
Only an explicit update reads agent data; queries never create a database.
"""

from .messages import text as message_text, error_text, Message
import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from . import archive, device, ir, registry, session_store
from .paths import iso, parse_iso
from .runtime import project_root
from .search import LEXEMES, locations, matcher, query_words, snippet

VERSION = 1
MAX_TEXT = 200000
MAX_DOCUMENTS = 10000
MAX_SECONDS = 120
REPLAY_VERSION = 'replay-v5'
# A local row was last checked on its own device. Rank by the availability
# reported by _public() before choosing one copy of each conversation.
_RESULT_ORDER = (" ORDER BY (offline OR (origin='local' AND device IS NOT ?)),"
                 " CASE origin WHEN 'package' THEN 0 ELSE 1 END, updated_ms DESC, key")


def terms(value):
    """ASCII encodings give FTS5 reliable Chinese single/bigram matching."""
    result = []
    for word in LEXEMES.findall(value.casefold()):
        if '\u3400' <= word[0] <= '\u9fff':
            result.extend('c%x' % ord(c) for c in word)
            result.extend('b%x_%x' % (ord(a), ord(b)) for a, b in zip(word, word[1:]))
        else:
            result.append('w' + word.encode('utf-8').hex())
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _stamp(paths):
    result = []
    for path in paths:
        p = Path(path)
        try:
            st = p.stat()
            result.append((str(p.resolve()), st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        except FileNotFoundError:
            result.append((str(p), None))
    return digest(result)


def _dependencies(adapter, row):
    native = getattr(adapter, 'adapter', adapter)
    if isinstance(native, registry.YuanbaoAdapter) and row.dependency_digest:
        # One export can contain thousands of independently selected records.
        return digest([REPLAY_VERSION, row.id, row.dependency_digest])
    paths = [row.path, *getattr(row, 'dependencies', ())]
    if native.name == 'grok' and Path(row.path).suffix == '.jsonl':
        folder = Path(row.path).parent
        paths.extend((folder / 'summary.json', folder / 'updates.jsonl'))
    if native.name == 'dsh_sqlite' and Path(row.path).suffix == '.sqlite':
        paths.append(row.path + '-wal')
    # Codex discovery has already resolved this thread's title. The shared
    # file is checked for concurrent edits, not hashed into every rollout.
    if hasattr(native, 'index_path') and not isinstance(native, registry.CodexAdapter):
        paths.append(native.index_path)
    if native.name == 'codebuddy' and Path(row.path).name == 'index.json':
        manifest = native._json(row.path)
        refs = manifest.get('messages', [])
        if len(refs) > archive.MAX_FILES:
            raise ValueError(message_text('err.too_many_codebuddy_referenced_files'))
        from .paths import validate_session_id
        paths.extend(Path(row.path).parent / 'messages' / (validate_session_id(r['id']) + '.json') for r in refs)
        paths.append(Path(row.path).parent.parent / 'index.json')
    stamp = _stamp(paths)
    if getattr(row, 'dependency_digest', ''):
        stamp = digest([stamp, row.dependency_digest])
    # A file need not change when a reader learns to discard stale history.
    # Rebuild only the affected clients' old cache entries on the next update.
    if native.name in ('codex', 'claude', 'claude_sdk', 'gemini', 'codebuddy', 'grok', 'workbuddy', 'workbuddy_ai',
                       'dsh', 'dsh_sqlite'):
        return REPLAY_VERSION + ':' + stamp
    return stamp


def _package_stamp(path, include_thinking):
    # A valid replacement ZIP may keep its old size and times. Every payload
    # is pinned by the manifest so unchanged packages need no decompression
    # beyond manifest.json.
    manifest, _ = archive.read_package(path, session_store.KIND, full=False)
    return digest([REPLAY_VERSION, _stamp([path]), manifest, include_thinking])


def _package_paths(directory):
    # Path.glob suppresses directory access errors on several Python versions.
    # A partially enumerated backup drive must not authorize cache deletion.
    with os.scandir(directory) as agents:
        for agent in agents:
            if agent.is_dir():
                with os.scandir(agent.path) as files:
                    for entry in files:
                        path = Path(entry.path)
                        if path.match('*.zip'):
                            yield path


class _FtsRows:
    """Resolve v1's unindexed key column at most once per writer snapshot."""

    def __init__(self, db):
        self.db = db
        self.version = None
        self.ids = {}

    def get(self, key):
        # Called after acquiring the write lock on docs. Other processes can
        # commit between documents. The two tables have independent rowids.
        version = self.db.execute('PRAGMA data_version').fetchone()[0]
        if version != self.version:
            self.ids = dict(self.db.execute('SELECT key,rowid FROM search_fts'))
            self.version = version
        return self.ids.get(key)


def _delete_document(db, fts, key):
    db.execute('DELETE FROM docs WHERE key=?', (key,))
    db.execute('DELETE FROM search_fts WHERE rowid=? AND key=?', (fts.get(key), key))
    fts.ids.pop(key, None)


def _finish_scan(db, fts, online, complete, scope, source=None, owner=None, roots=None):
    """Reconcile availability once, leaving a completely unchanged source untouched."""
    if source is None:
        where, args = "origin='package'", ()
    else:
        where, args = "origin='local' AND device=? AND source=?", (owner, source)
    changes, missing = [], []
    for row in db.execute('SELECT key,scope,offline,locator FROM docs WHERE ' + where, args):
        key = row['key']
        offline = key not in online
        if offline and complete and row['scope'] == scope:
            accessible = roots is None
            for root in roots or ():
                if root and Path(root).is_dir():
                    try:
                        Path(row['locator']).resolve().relative_to(Path(root).resolve())
                        accessible = True
                        break
                    except ValueError:
                        continue
            if accessible:
                missing.append(key)
                continue
        if offline != row['offline']:
            changes.append((int(offline), key))
    with db:
        if changes:
            db.executemany('UPDATE docs SET offline=? WHERE key=?', changes)
        for key in missing:
            _delete_document(db, fts, key)


def _snapshot(conv, include_thinking):
    # Retain only searchable fields and bounded IR; raw/image metadata never enters the index.
    texts, tools, thinking, turns = [], [], [], []
    used = 0
    partial = bool(conv.truncated)
    for turn in conv.turns[:4000]:
        blocks = []
        for b in turn.blocks[:256]:
            if b.kind not in (ir.TEXT, ir.THINKING, ir.TOOL_CALL, ir.TOOL_RESULT):
                continue
            if b.kind == ir.THINKING and not include_thinking:
                continue
            value = b.text if b.kind in (ir.TEXT, ir.THINKING) else b.arguments if b.kind == ir.TOOL_CALL else b.output
            remaining = max(0, MAX_TEXT - used)
            text = value[:remaining]
            partial |= len(value) > remaining
            used += len(text)
            name = b.name[:200]
            blocks.append(dict(kind=b.kind, text=text if b.kind in (ir.TEXT, ir.THINKING) else '',
                               name=name, arguments=text if b.kind == ir.TOOL_CALL else '',
                               output=text if b.kind == ir.TOOL_RESULT else '',
                               call_id=b.call_id[:200], is_error=b.is_error))
            if b.kind == ir.TEXT:
                texts.append(text)
            elif b.kind == ir.THINKING:
                thinking.append(text)
            else:
                tools.append(name + '\n' + text)
        partial |= len(turn.blocks) > 256
        turns.append(dict(role=turn.role, blocks=blocks))
        if used >= MAX_TEXT:
            partial = True
            break
    partial |= len(conv.turns) > 4000
    payload = dict(source=conv.source, id=conv.id, title=conv.title[:1000], cwd=conv.cwd[:4000],
                   turns=turns, truncated=partial)
    if not conv.title:
        payload['title_message'] = message_text('ui.untitled_session').descriptor()
    elif isinstance(conv.title, Message):
        payload['title_message'] = conv.title.descriptor()
    return payload, '\n'.join(texts), '\n'.join(tools), '\n'.join(thinking), partial


class Corpus:
    def __init__(self, root=None):
        self.root = (Path(root) if root else project_root()).resolve()
        self.path = self.root / 'index' / 'corpus.sqlite3'
        self.owner = device.identity()

    def _connect(self, write=False):
        if not write and not self.path.exists():
            return None
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path) if write else self.path.resolve().as_uri() + '?mode=ro',
                             uri=not write, timeout=5)
        db.row_factory = sqlite3.Row
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != VERSION and (version or db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]):
            if write:
                backup = self.path.with_name('corpus-schema-%d-%d.sqlite3' % (version, time.time_ns()))
                target = sqlite3.connect(str(backup))
                try:
                    db.backup(target)
                finally:
                    target.close()
            db.close()
            raise ValueError(message_text('err.incompatible_index_version_original_database_preserved_backed_up_before_updating_use_a_mat'))
        if write and version == 0:
            try:
                db.executescript('''
                    PRAGMA journal_mode=DELETE;
                    CREATE TABLE docs (key TEXT PRIMARY KEY, scope TEXT, source TEXT, sid TEXT,
                        origin TEXT, device TEXT, locator TEXT, stamp TEXT, title TEXT, cwd TEXT,
                        updated_ms INTEGER, body TEXT, tools TEXT, thinking TEXT, payload TEXT,
                        canonical TEXT, partial INTEGER, offline INTEGER DEFAULT 0, thinking_enabled INTEGER);
                    CREATE INDEX scope_docs ON docs(scope);
                    CREATE VIRTUAL TABLE search_fts USING fts5(key UNINDEXED, body, tools, thinking, tokenize='unicode61');
                    PRAGMA user_version=1;
                ''')
            except Exception:
                db.close()
                raise
        return db

    def status(self):
        db = self._connect()
        if db is None:
            return dict(ok=True, exists=False, documents=0, schema=VERSION)
        try:
            count = db.execute('SELECT count(*) FROM docs').fetchone()[0]
            try:
                file_updated_at = iso(int(self.path.stat().st_mtime * 1000))
            except OSError:
                file_updated_at = None
            return dict(ok=True, exists=True, documents=count, schema=VERSION, path=str(self.path),
                        thinking_documents=db.execute('SELECT count(*) FROM docs WHERE thinking_enabled=1').fetchone()[0],
                        file_updated_at=file_updated_at)
        finally:
            db.close()

    def _put(self, db, key, scope, source, sid, origin, owner, locator, stamp, conv, include_thinking, fts=None,
             *, fallback_ms=None):
        payload, body, tools, thinking, partial = _snapshot(conv, include_thinking)
        native = source.removeprefix('windows_').removeprefix('ubuntu_') if hasattr(str, 'removeprefix') else re.sub(r'^(windows_|ubuntu_)', '', source)
        if native == 'claude_sdk':
            native = 'claude'
        # Same native session in Claude/SDK or copied packages is one independent evidence.
        evidence = digest([native, conv.id or sid, [dict(t, blocks=[b for b in t['blocks'] if b['kind'] != ir.THINKING]) for t in payload['turns']]])
        updated_ms = parse_iso(conv.updated_at or conv.created_at)
        values = (key, scope, source, sid, origin, owner, locator, stamp, payload['title'], payload['cwd'],
                  updated_ms if updated_ms is not None else fallback_ms, body, tools, thinking,
                  json.dumps(payload, ensure_ascii=False), evidence, int(partial), 0, int(include_thinking))
        fts = fts or _FtsRows(db)
        tokens = (' '.join(terms(payload['title'] + '\n' + payload['cwd'] + '\n' + body)),
                  ' '.join(terms(tools)), ' '.join(terms(thinking)))
        with db:
            db.execute('INSERT OR REPLACE INTO docs VALUES (' + ','.join('?' * 19) + ')', values)
            inserted = db.execute('INSERT OR REPLACE INTO search_fts(rowid,key,body,tools,thinking) VALUES (?,?,?,?,?)',
                                  (fts.get(key), key, *tokens))
        fts.ids[key] = inserted.lastrowid

    def update(self, sources=None, include_thinking=False, packages=True, progress=None, cancel=None,
               max_documents=MAX_DOCUMENTS, max_seconds=MAX_SECONDS):
        if type(include_thinking) is not bool or type(packages) is not bool:
            raise ValueError(message_text('err.index_options_must_be_booleans'))
        sources = registry.all_keys() if sources is None else sources
        if not isinstance(sources, list) or any(not isinstance(s, str) or s not in registry.all_keys() for s in sources):
            raise ValueError(message_text('err.invalid_index_source_list'))
        if not 1 <= max_documents <= MAX_DOCUMENTS or not 0 < max_seconds <= MAX_SECONDS:
            raise ValueError(message_text('err.invalid_index_scan_limit'))
        state = dict(ok=True, processed=0, indexed=0, unchanged=0, errors=[], warnings=[], canceled=False, limited=False, source='')
        start, owner = time.monotonic(), self.owner
        attempts = 0

        def stopped():
            state['canceled'] = bool(cancel and cancel.is_set())
            state['limited'] |= time.monotonic() - start >= max_seconds
            return state['canceled'] or state['limited']
        def report():
            if progress:
                progress(dict(state, errors=list(state['errors']), warnings=list(state['warnings'])))

        db = self._connect(write=True)
        fts = _FtsRows(db)
        try:
            # Explicitly switching the option off removes previously retained thought content,
            # including offline records; no later search can reveal it.
            with db:
                if not include_thinking:
                    keys = [row[0] for row in db.execute('SELECT key FROM docs WHERE thinking_enabled=1')]
                    for key in keys:
                        payload = json.loads(db.execute('SELECT payload FROM docs WHERE key=?', (key,)).fetchone()[0])
                        for turn in payload['turns']:
                            turn['blocks'] = [b for b in turn['blocks'] if b['kind'] != ir.THINKING]
                        db.execute("UPDATE docs SET thinking='',payload=?,thinking_enabled=0,stamp='' WHERE key=?",
                                   (json.dumps(payload, ensure_ascii=False), key))
                        db.execute("UPDATE search_fts SET thinking='' WHERE rowid=? AND key=?", (fts.get(key), key))
            for source in dict.fromkeys(sources):
                if stopped():
                    break
                state['source'] = source
                online, complete = set(), False
                scope = roots = None
                try:
                    from . import plugins
                    adapter = registry.get(source) if source in plugins.entries else registry.get(source, clean=True)
                    if not adapter.available():
                        state['warnings'].append(message_text('msg.source_offline_cache_kept', source=source))
                        continue
                    native = getattr(adapter, 'adapter', adapter)
                    roots = getattr(native, 'roots', [getattr(native, 'root', native.home)])
                    scope = digest([owner, source, [str(Path(p).resolve()) for p in roots if p]])
                    title_index = [native.index_path] if isinstance(native, registry.CodexAdapter) else []
                    title_stamp = _stamp(title_index) if title_index else None
                    complete = True
                    for row, read in registry.session_readers(adapter, stopped, indexing=True):
                        if stopped():
                            complete = False
                            break
                        state['processed'] += 1
                        key = digest([scope, row.id])
                        try:
                            if not row.readable:
                                raise ValueError(message_text('err.unreadable_session', detail=error_text(row.error) if row.error else message_text('msg.session_unreadable')))
                            dependency_stamp = _dependencies(adapter, row)
                            stamp = digest([dependency_stamp, row.title, row.cwd, include_thinking])
                            fallback_ms = row.updated_ms if row.updated_ms is not None else row.created_ms
                            old = db.execute('SELECT stamp,updated_ms FROM docs WHERE key=?', (key,)).fetchone()
                            if old and old['stamp'] == stamp and source not in plugins.entries:
                                # Backfill older v1 indexes without re-reading or re-tokenizing
                                # the conversation. Never use ZIP creation time as a session date.
                                if old['updated_ms'] is None and fallback_ms is not None:
                                    with db:
                                        db.execute('UPDATE docs SET updated_ms=? WHERE key=? AND stamp=? AND updated_ms IS NULL',
                                                   (fallback_ms, key, stamp))
                                state['unchanged'] += 1
                            else:
                                if attempts >= max_documents:
                                    state['limited'] = True
                                    complete = False
                                    break
                                attempts += 1
                                conv = read()
                                if (dependency_stamp != _dependencies(adapter, row)
                                        or (title_index and title_stamp != _stamp(title_index))
                                        or (isinstance(adapter, registry.CodexAdapter) and conv.id != row.native_id)):
                                    raise ValueError(message_text('err.source_file_is_changing_update_the_index_again'))
                                if not conv.turns and conv.meta.get('history_cleared'):
                                    # An explicit rewind is authoritative, even if a
                                    # different record fails during this same scan.
                                    with db:
                                        _delete_document(db, fts, key)
                                else:
                                    self._put(db, key, scope, source, row.id, 'local', owner, str(row.path), stamp, conv,
                                              include_thinking, fts, fallback_ms=fallback_ms)
                                    state['indexed'] += 1
                            online.add(key)
                        except Exception as exc:
                            complete = False
                            state['errors'].append(dict(source=source, id=row.id, error=error_text(exc)))
                        report()
                    # Codex titles live in a shared index. It can change after
                    # the last session was read, so keep the old cache intact
                    # and ask for another scan instead of claiming success.
                    if complete and title_index and title_stamp != _stamp(title_index):
                        complete = False
                        state['errors'].append(dict(
                            source=source,
                            error=error_text(message_text('err.source_file_is_changing_update_the_index_again')),
                        ))
                except Exception as exc:
                    complete = False
                    state['errors'].append(dict(source=source, error=error_text(exc)))
                finally:
                    _finish_scan(db, fts, online, not stopped() and complete, scope, source, owner, roots)
                report()
            if packages and not stopped():
                state['source'] = 'packages'
                storage = archive.storage_root()
                try:
                    locator = storage.relative_to(self.root).as_posix()
                except ValueError:
                    locator = str(storage)
                scope = digest(['packages', locator])
                online, complete = set(), True
                directory = storage / 'conversations'
                if not directory.is_dir():
                    state['warnings'].append(message_text('msg.packages_offline_cache_kept'))
                    complete = False
                try:
                    for path in _package_paths(directory) if complete else ():
                        if stopped():
                            complete = False
                            break
                        state['processed'] += 1
                        relative = path.relative_to(storage).as_posix()
                        key = digest([scope, relative])
                        try:
                            stamp = _package_stamp(path, include_thinking)
                            old = db.execute('SELECT stamp FROM docs WHERE key=?', (key,)).fetchone()
                            if old and old['stamp'] == stamp:
                                state['unchanged'] += 1
                                online.add(key)
                                report()
                                continue
                            if attempts >= max_documents:
                                state['limited'] = True
                                complete = False
                                break
                            attempts += 1
                            data = session_store.SessionPackage.read(path)
                            with data.open_source() as source:
                                conv = source.read(data.session['id'])
                                if stamp != _package_stamp(path, include_thinking):
                                    raise ValueError(message_text('err.source_file_is_changing_update_the_index_again'))
                                if not conv.turns and conv.meta.get('history_cleared'):
                                    with db:
                                        _delete_document(db, fts, key)
                                else:
                                    self._put(db, key, scope, data.agent, data.session['id'], 'package', '', locator + '/' + relative,
                                              stamp, conv, include_thinking, fts)
                                    state['indexed'] += 1
                            online.add(key)
                        except Exception as exc:
                            complete = False
                            state['errors'].append(dict(source='package', id=relative, error=error_text(exc)))
                        report()
                except OSError as exc:
                    complete = False
                    state['errors'].append(dict(source='package', error=error_text(exc)))
                _finish_scan(db, fts, online, not stopped() and complete, scope)
            state['ok'] = not state['errors']
            report()
            return state
        finally:
            db.close()

    def _public(self, row):
        value = {k:row[k] for k in ('key','source','sid','origin','title','cwd','updated_ms','partial')}
        payload = json.loads(row['payload'])
        if 'title_message' in payload:
            value['title_message'] = payload['title_message']
        value['offline'] = bool(row['offline'] or (row['origin'] == 'local' and row['device'] != self.owner))
        return value

    def _browse_page(self, db, clauses, args, include_thinking, limit, offset, pattern):
        # Keep large transcript columns out of the sort and skipped rows. A
        # single read snapshot keeps picked keys stable across both queries.
        db.execute('BEGIN')
        keys, seen = [], set()
        for row in db.execute('SELECT key,canonical' + clauses, args):
            canonical = row['canonical']
            if canonical in seen:
                continue
            seen.add(canonical)
            if len(seen) <= offset:
                continue
            keys.append(row['key'])
            if len(keys) > limit:
                break
        page = keys[:limit]
        results = []
        if page:
            marks = ','.join('?' for _ in page)
            rows = {row['key']: row for row in db.execute(
                'SELECT * FROM docs WHERE key IN (' + marks + ')', page)}
            for key in page:
                row = rows[key]
                value = self._public(row)
                value.update(snippet(self._snippet_text(row, include_thinking), pattern))
                results.append(value)
        return dict(ok=True, results=results, indexed=True, more=len(keys) > limit)

    @staticmethod
    def _snippet_text(row, include_thinking):
        return '\n'.join([row['title'], row['cwd'], row['body'], row['tools']]
                         + ([row['thinking']] if include_thinking else []))

    def search(self, query='', source='', project='', tool='', after='', before='', include_thinking=False, limit=50, offset=0):
        if any(not isinstance(v, str) for v in (query, source, project, tool, after, before)) or type(include_thinking) is not bool:
            raise ValueError(message_text('err.invalid_search_field_type'))
        if len(query) > 256 or len(project) > 1000 or len(tool) > 200 or type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise ValueError(message_text('err.search_scope_is_too_large'))
        words = query_words(query)
        expressions = []
        for word in words:
            tokens = terms(word)
            tokens = tokens[len(word):] if '\u3400' <= word[0] <= '\u9fff' and len(word) > 1 else tokens
            expressions.extend('"' + t + '"' for t in tokens)
        where, args = [], []
        if expressions:
            fields = '{body tools thinking}' if include_thinking else '{body tools}'
            where.append('key IN (SELECT key FROM search_fts WHERE search_fts MATCH ?)')
            args.append(fields + ' : (' + ' AND '.join(expressions) + ')')
            # FTS matches whole non-Han tokens and Han characters/pairs.
            # Longer phrases also need an adjacency check before deduplication.
            columns = ['title', 'cwd', 'body', 'tools'] + (['thinking'] if include_thinking else [])
            for word in words:
                if len(word) > 2 and '\u3400' <= word[0] <= '\u9fff':
                    where.append('(' + ' OR '.join('instr(' + col + ',?)>0' for col in columns) + ')')
                    args.extend([word] * len(columns))
        for column, value in (('source', source),):
            if value:
                where.append(column + '=?'); args.append(value)
        for column, value in (('cwd', project), ('tools', tool)):
            if value:
                where.append('instr(lower(' + column + '),lower(?))>0'); args.append(value)
        for value, operator in ((after, '>='), (before, '<=')):
            if value:
                ms = parse_iso(value)
                if ms is None:
                    raise ValueError(message_text('err.time_filters_require_an_iso_date'))
                if operator == '<=' and len(value) == 10:
                    ms += 86400000 - 1
                where.append('updated_ms' + operator + '?'); args.append(ms)
        db = self._connect()
        if db is None:
            return dict(ok=True, results=[], indexed=False, more=False)
        try:
            clauses = ' FROM docs' + (' WHERE ' + ' AND '.join(where) if where else '') + _RESULT_ORDER
            args.append(self.owner)
            return self._browse_page(db, clauses, args, include_thinking, limit, offset, matcher(words))
        finally:
            db.close()

    def document(self, key, include_thinking=False, query=''):
        pattern = matcher(query_words(query))
        db = self._connect()
        try:
            row = db.execute('SELECT * FROM docs WHERE key=?', (key,)).fetchone() if db else None
            if row is None:
                raise FileNotFoundError(message_text('err.session_not_found_in_the_index'))
            value = self._public(row)
            value['can_open'] = False
            if row['origin'] == 'local' and row['device'] == self.owner and not row['offline']:
                try:
                    from . import plugins
                    adapter = registry.get(row['source']) if row['source'] in plugins.entries else registry.get(row['source'], clean=True)
                    available = adapter.available()
                    native = getattr(adapter, 'adapter', adapter)
                    roots = getattr(native, 'roots', [getattr(native, 'root', native.home)])
                    scope = digest([self.owner,row['source'],[str(Path(p).resolve()) for p in roots if p]])
                    value['can_open'] = available and scope == row['scope'] and Path(row['locator']).is_file()
                except (OSError,ValueError,KeyError):
                    pass
            payload = json.loads(row['payload'])
            if not include_thinking:
                for t in payload['turns']:
                    t['blocks'] = [b for b in t['blocks'] if b['kind'] != ir.THINKING]
            if pattern:
                value.update(locations(payload, pattern))
            value.update(conversation=payload, locator=row['locator'], canonical=row['canonical'])
            return value
        finally:
            if db:
                db.close()

    def evidence(self, limit=500):
        """Bounded, complete, independent cached records; no original source reads."""
        db = self._connect()
        if db is None:
            return []
        try:
            rows = db.execute('SELECT * FROM docs WHERE partial=0' + _RESULT_ORDER, (self.owner,))
            documents, seen = [], set()
            for row in rows:
                if row['canonical'] not in seen:
                    seen.add(row['canonical'])
                    payload = json.loads(row['payload'])
                    for t in payload['turns']:
                        t['blocks'] = [b for b in t['blocks'] if b['kind'] != ir.THINKING]
                    documents.append(dict(self._public(row), conversation=payload, canonical=row['canonical'], can_open=False))
                if len(documents) >= limit:
                    break
            return documents
        finally:
            db.close()
