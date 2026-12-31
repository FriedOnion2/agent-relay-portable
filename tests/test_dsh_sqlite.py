"""Isolated fixtures for the schema-3 DSH SQLite reader. No native user data."""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import backup, corpus, oplog, preview, registry, session_store, skill_store
from relay.adapters import dsh_sqlite
from relay.health import _dsh_sqlite_fixture

try:
    import zstandard as zstd
except ImportError:
    zstd = None

SID = 'health-session-1'
SOURCE = 'dsh_sqlite'


class SegmentStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='relay dsh 读写隔离 ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = dsh_sqlite.DshSqliteAdapter(str(self.root / 'client'), restored_home=self.root / 'imports')
        self.path = self.source.database
        _dsh_sqlite_fixture(self.path)
        for p in [patch.dict(registry._CACHE, {SOURCE: self.source}, clear=True),
                  patch.dict(os.environ, {'RELAY_DSH_SQLITE_HOME': self.source.home}),
                  patch('relay.adapters.context.portable_home', return_value=self.source.restored_home),
                  patch.dict(os.environ, {'RELAY_STORAGE_HOME': str(self.root / 'storage')}),
                  patch.object(oplog, 'log_path', return_value=self.root / 'operations.jsonl')]:
            p.start()
            self.addCleanup(p.stop)

    @contextmanager
    def edit(self):
        with closing(sqlite3.connect(str(self.path))) as db, db:
            yield db

    def branch(self):
        child = dict(id='fork', version=4, isSeeded=True, parentSession=SID,
                     createdAt=1767225600010, cwd='/fork')
        with self.edit() as db:
            db.execute('INSERT INTO segments VALUES(2,1,1)')
            db.execute('INSERT INTO segment_paths VALUES(2,2,?)', (dsh_sqlite.OPEN_END,))
            db.execute('INSERT INTO segment_paths VALUES(2,1,1)')
            db.execute('INSERT INTO sessions VALUES(?,?,2,1)', ('fork', json.dumps(child)))
            for seq, kind, data in [(1, 'session/end-seed', {'inherited': True}),
                                    (2, 'user/message', {'content': 'child-only'}),
                                    (3, 'session/title', {'title': 'new title'})]:
                db.execute('INSERT INTO events(segment_id,seq,time,type,codec,data) VALUES(2,?,?,?,0,?)',
                           (seq, child['createdAt'] + seq, kind, json.dumps(data)))

    def test_unknown_extensions_require_explicit_permission_to_skip(self):
        with self.edit() as db:
            db.execute("INSERT INTO events(segment_id,seq,time,type,codec,data,ignorable) "
                       "VALUES(1,3,1767225600005,'plugin/private',0,'[1,2,3]',1)")
        self.assertEqual(self.source.read(SID).first_user_text(), 'health fixture request')
        with self.edit() as db:
            db.execute("UPDATE events SET ignorable=NULL,data='{}' WHERE seq=3")
        with self.assertRaises(ValueError):
            self.source.read(SID)

    def test_fork_cut_must_identify_last_inherited_marker(self):
        self.branch()
        with self.edit() as db:
            db.execute("UPDATE sessions SET inherited_count=2 WHERE session_id='fork'")
        with self.assertRaises(ValueError):
            self.source.read('fork')
        with self.edit() as db:
            db.execute("UPDATE events SET type='session/end-seed',data=? WHERE segment_id=1 AND seq=2",
                       (json.dumps({'inherited': True}),))
        with self.assertRaises(ValueError):
            self.source.read(SID)

    def test_reading_package_excludes_inline_files_and_uris(self):
        body = {'content': [{'type': 'text', 'text': 'Visible text'},
                            {'type': 'file', 'uri': 'file:///PRIVATE', 'data': 'PRIVATE'}]}
        with self.edit() as db:
            db.execute("UPDATE events SET data=? WHERE seq=0", (json.dumps(body),))
        result = backup.export('markdown', [SOURCE], redact_secrets=True)
        self.assertTrue(result['ok'], result)
        with zipfile.ZipFile(result['path']) as archive:
            data = b''.join(archive.read(name) for name in archive.namelist())
        self.assertIn(b'Visible text', data)
        self.assertNotIn(b'PRIVATE', data)

    def test_shared_ancestor_never_exposes_later_parent_events(self):
        self.branch()
        before = self.path.read_bytes()
        rows = {r.id: r for r in self.source.discover()}
        self.assertEqual(set(rows), {SID, 'fork'})
        self.assertEqual(rows['fork'].title, 'new title')
        self.assertNotIn('dependencies', rows['fork'].to_dict())
        child = self.source.read('fork')
        self.assertEqual([t.text() for t in child.turns], ['health fixture request', 'child-only'])
        self.assertEqual(child.cwd, '/fork')
        self.assertEqual(self.source.read(SID).stats()['tool_result'], 1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(preview.source_files(child), {})
        self.assertFalse(self.source.info()['can_write'])
        with self.assertRaises(ValueError):
            self.source.write(child)
        with self.assertRaises(ValueError):
            skill_store.skill_roots(SOURCE)

    def test_fork_summary_uses_only_ancestor_content_before_the_cut(self):
        self.branch()
        with self.edit() as db:
            db.execute("DELETE FROM events WHERE segment_id=2 AND type='session/title'")
            db.execute("UPDATE events SET type='session/title',data=? WHERE segment_id=1 AND seq=2",
                       (json.dumps({'title': 'later, private'}),))
        child = next(r for r in self.source.discover() if r.id == 'fork')
        self.assertEqual(child.title, 'health fixture request')
        self.assertEqual(child.title, self.source.read(child.id).title)

    def test_discovery_skips_empty_or_internal_prompts_and_empty_titles(self):
        with self.edit() as db:
            db.execute("UPDATE events SET type='user/message' WHERE seq=1")
            db.execute("UPDATE events SET data=? WHERE seq=1", (json.dumps({'content': 'visible'}),))
        for data in ({'content': '   '}, {'content': [{'type': 'image'}]},
                     {'source': {'kind': 'agent'}, 'content': 'private'}):
            with self.edit() as db:
                db.execute('UPDATE events SET data=? WHERE seq=0', (json.dumps(data),))
            self.assertEqual(next(self.source.discover()).title, 'visible')
            self.assertEqual(self.source.read(SID).title, 'visible')
        self.branch()
        with self.edit() as db:
            db.execute("DELETE FROM events WHERE segment_id=2 AND type='session/title'")
            for seq, label in [(0, 'T' * 74), (1, '')]:
                db.execute("UPDATE events SET type='session/title',data=? WHERE segment_id=1 AND seq=?",
                           (json.dumps({'title': label}), seq))
        self.assertEqual({row.title for row in self.source.discover()}, {'T' * 74})
        self.assertEqual(self.source.read('fork').title, 'T' * 74)

    def test_package_is_one_normalized_session_and_restores_outside_client(self):
        self.branch()
        before = self.path.read_bytes()
        bundle = backup.export('sessions', [SOURCE])
        self.assertEqual(backup.inspect(bundle['path'])['health']['agents'], {SOURCE: 2})
        package = session_store.store_session(SOURCE, 'fork')['path']
        with zipfile.ZipFile(package) as z:
            self.assertFalse(any('.sqlite' in name for name in z.namelist()))
            all_bytes = b''.join(z.read(name) for name in z.namelist())
            self.assertIn(b'child-only', all_bytes)
            self.assertNotIn(b'fixture result', all_bytes)
            self.assertNotIn(b'fixture response', all_bytes)
        self.assertTrue(preview.package(package, '')['blockers'])
        with self.assertRaises(FileExistsError):
            session_store.restore_session(package, '')
        plan = preview.package(package, '', session_id='copy')
        session_store.restore_session(package, '', session_id='copy', preview_token=plan['token'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue((self.source.restored_home / 'copy.json').is_file())
        self.assertEqual(self.source.read('copy').turns[-1].text(), 'child-only')
        self.path.unlink()
        self.assertEqual([r.id for r in self.source.discover()], ['copy'])
        self.assertEqual(self.source.read('copy').title, 'new title')
        self.assertFalse(self.path.exists())

    def test_wrong_store_or_schema_is_rejected_without_repair(self):
        for change in ('PRAGMA user_version=99', 'PRAGMA application_id=0', 'DROP TABLE segment_paths',
                       'DROP TABLE events; CREATE VIEW events AS SELECT 1 AS seq'):
            with self.subTest(change=change):
                before = self.path.read_bytes()
                with self.edit() as db:
                    db.executescript(change)
                after = self.path.read_bytes()
                self.assertFalse(next(self.source.discover()).readable)
                with self.assertRaises(ValueError):
                    self.source.read(SID)
                self.assertEqual(self.path.read_bytes(), after)
                self.path.write_bytes(before)

    def test_sqlite_json_operator_support_is_probed_and_schema_errors_explain_the_remedy(self):
        before = self.path.read_bytes()
        with patch.object(dsh_sqlite.sqlite3, 'connect', side_effect=sqlite3.DatabaseError('near ">>": syntax error')):
            self.assertFalse(dsh_sqlite.supports_native_schema())
            summary = next(self.source.discover())
            self.assertFalse(summary.readable)
            self.assertIn('3.38', summary.error)
            with self.assertRaisesRegex(ValueError, 'SQLite 3.38'):
                self.source.read(SID)
        self.assertEqual(self.path.read_bytes(), before)

    def test_sqlite_operator_check_matches_the_native_generated_column(self):
        with closing(sqlite3.connect(':memory:')) as db:
            try:
                db.execute("""CREATE TABLE sessions(header TEXT, cwd TEXT GENERATED ALWAYS AS
                    (CASE WHEN json_valid(header) AND json_type(header,'$.cwd') = 'text'
                    THEN header ->> '$.cwd' END) VIRTUAL) STRICT""")
            except sqlite3.Error:
                supported = False
            else:
                supported = True
        self.assertEqual(dsh_sqlite.supports_native_schema(), supported)

    def test_corrupt_lineage_payload_and_invalid_tool_types_are_rejected(self):
        self.branch()
        for sql, sid in [
            ('UPDATE segments SET parent_id=2 WHERE segment_id=2', 'fork'),
            ('UPDATE segments SET base_seq=2 WHERE segment_id=2', 'fork'),
            ('UPDATE segment_paths SET end_seq=3 WHERE segment_id=2 AND member_id=1', 'fork'),
            ('DELETE FROM events WHERE segment_id=1 AND seq=0', 'fork'),
            ('UPDATE sessions SET inherited_count=10', 'fork'),
            ('UPDATE sessions SET header=\'{"version": 3}\'', SID),
            ('UPDATE sessions SET header=zeroblob(70000)', SID),
            ('UPDATE events SET time=NULL', SID),
            ('UPDATE events SET codec=255', SID),
            ('UPDATE events SET codec=254, data=x\'\'', SID),
            ('UPDATE events SET data=\'{"message":{"role":"tool","toolCallId":1}}\' WHERE seq=2', SID),
            ('UPDATE events SET data=\'{"message":{"content":[{"type":"text","text":4}]}}\' WHERE seq=1', SID),
            ('UPDATE events SET source_seqs=\'[-1]\'', SID),
            ('UPDATE events SET surface_op=\'invalid\'', SID),
            ('UPDATE events SET surface_op=zeroblob(70000)', SID),
            ('UPDATE events SET ignorable=2', SID),
            ('UPDATE events SET seq=10 WHERE seq=1', SID),
        ]:
            with self.subTest(sql=sql):
                before = self.path.read_bytes()
                with self.edit() as db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    self.source.read(sid)
                self.path.write_bytes(before)

    def test_review_budget_and_unexpected_path_links(self):
        with patch.object(dsh_sqlite, 'MAX_EVENTS', 2), self.assertRaises(ValueError):
            self.source.read(SID)
        with patch.object(dsh_sqlite.archive, 'is_link', side_effect=lambda p: p == self.path.parent):
            with self.assertRaises(ValueError):
                self.source.read(SID)
        with patch.object(dsh_sqlite, '_stat', side_effect=[1, None, 2, None]):
            with self.assertRaises(ValueError):
                self.source.read(SID)

    def test_closed_db_commit_with_unchanged_size_and_mtime_invalidates_index(self):
        index = corpus.Corpus(self.root / 'index')
        def answer(body):
            with self.edit() as db:
                db.execute("UPDATE events SET data=?, type='assistant/message' WHERE seq=2",
                           (json.dumps({'message': {'content': body}}),))
        with patch.object(corpus, '_stamp', return_value='stable'):
            answer('removedmarker')
            before = self.path.stat()
            self.assertEqual(index.update(sources=[SOURCE], packages=False)['indexed'], 1)
            self.assertTrue(index.search('removedmarker')['results'])
            answer('updatedmarker')
            os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(self.path.stat().st_size, before.st_size)
            self.assertEqual(index.update(sources=[SOURCE], packages=False)['indexed'], 1)
            self.assertFalse(index.search('removedmarker')['results'])
            self.assertTrue(index.search('updatedmarker')['results'])

    def test_wal_only_changes_invalidate_index_without_checkpoint(self):
        index = corpus.Corpus(self.root / 'index')
        with self.edit() as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute("UPDATE events SET surface_op='append',source_seqs='[0,1]',ignorable=1 WHERE seq=2")
            writer.commit()
            before = self.path.read_bytes()
            self.assertTrue(index.update(sources=[SOURCE], packages=False)['ok'])
            self.assertEqual(index.update(sources=[SOURCE], packages=False)['unchanged'], 1)
            self.assertTrue(index.search('request')['results'])
            writer.execute('UPDATE events SET data=? WHERE seq=0', (json.dumps({'content': 'walvalue'}),))
            writer.commit()
            wal = Path(str(self.path) + '-wal')
            before_wal = wal.read_bytes()
            self.assertEqual(self.source.read(SID).turns[0].text(), 'walvalue')
            result = index.update(sources=[SOURCE], packages=False)
            self.assertTrue(result['ok'], result)
            self.assertTrue(index.search('walvalue')['results'])
            self.assertFalse(index.search('request')['results'])
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(wal.read_bytes(), before_wal)

    def test_missing_optional_decoder_never_hides_available_plain_sessions(self):
        _dsh_sqlite_fixture(self.path, 2)
        with self.edit() as db:
            db.execute("UPDATE events SET codec=1, data=x'11' WHERE segment_id=1")
        with patch.dict(sys.modules, {'zstandard': None}):
            with self.assertRaisesRegex(ValueError, 'zstandard'):
                self.source.read(SID)
            self.assertEqual(self.source.read('health-session-2').stats()['tool_call'], 1)

    @unittest.skipUnless(zstd, 'optional zstandard')
    def test_compressed_frame_length_corruption_and_expansion_limits(self):
        data = json.dumps({'content': 'compressed'}).encode()
        good = zstd.ZstdCompressor().compress(data)
        with self.edit() as db:
            db.execute('UPDATE events SET codec=1, data=? WHERE seq=0', (good,))
        self.assertEqual(self.source.read(SID).turns[0].text(), 'compressed')
        self.assertEqual(next(self.source.discover()).title, 'compressed')
        for bad in (good[:-1], good + good, b'garbage'):
            with self.assertRaises(ValueError):
                dsh_sqlite._decompress(bad, 10000)
        for flag in (False, True):
            frame = zstd.ZstdCompressor(write_content_size=flag).compress(data)
            with self.assertRaises(ValueError):
                dsh_sqlite._decompress(frame, len(data) - 1)

    def cold(self):
        name = '12111111-1111-4111-8111-111111111111'
        folder = Path(str(self.path) + '.cold')
        folder.mkdir()
        path = folder / (name + '.jsonl.zst')
        with self.edit() as db:
            header = json.loads(db.execute('SELECT header FROM sessions').fetchone()[0])
            events = [dict(seq=n, type=kind, time=t, data=json.loads(raw))
                      for n, kind, t, raw in db.execute('SELECT seq,type,time,data FROM events ORDER BY seq')]
            data = ''.join(json.dumps(row) + '\n' for row in [header, *events]).encode()
            raw = zstd.ZstdCompressor().compress(data)
            path.write_bytes(raw)
            db.execute('INSERT INTO cold_segments VALUES(1,?,?,?)', (name, hashlib.sha256(raw).hexdigest(), len(raw)))
            db.execute("UPDATE events SET codec=254, data=x''")
        return path

    @unittest.skipUnless(zstd, 'optional zstandard')
    def test_small_cold_summaries_consume_actual_bytes_and_remain_bounded(self):
        self.cold()
        with self.source._snapshot() as db:
            row = db.execute(dsh_sqlite.SUMMARY).fetchone()
            header = dsh_sqlite._check_header(row)
            summaries = dsh_sqlite._Summaries(db, self.path)
            for _ in range(25):
                self.assertEqual(summaries.title(row, header), 'health fixture request')
            self.assertGreater(summaries.remaining, 7 * 1024 * 1024)
            summaries.remaining = 32
            self.assertEqual(summaries.title(row, header), SID)

    @unittest.skipUnless(zstd, 'optional zstandard')
    def test_cold_snapshot_only_accepts_exact_pinned_identity_and_metadata(self):
        path = self.cold()
        self.assertEqual(next(self.source.discover()).title, 'health fixture request')
        self.assertEqual(self.source.read(SID).turns[0].text(), 'health fixture request')
        for sql in ["UPDATE cold_segments SET archive='../other'", "UPDATE cold_segments SET sha256='bad'",
                    "UPDATE cold_segments SET bytes=bytes+1", "UPDATE events SET time=time+1",
                    "UPDATE events SET surface_op='append'", 'DELETE FROM events WHERE seq=2',
                    'UPDATE sessions SET header=replace(header,\'fixture\',\'other\')']:
            with self.subTest(sql=sql):
                before = self.path.read_bytes()
                with self.edit() as db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    self.source.read(SID)
                self.path.write_bytes(before)
        index = corpus.Corpus(self.root / 'index')
        self.assertTrue(index.update(sources=[SOURCE], packages=False)['ok'])
        path.write_bytes(b'corrupt')
        self.assertFalse(index.update(sources=[SOURCE], packages=False)['ok'])
        self.assertTrue(index.search('request')['results'])


if __name__ == '__main__':
    unittest.main()
