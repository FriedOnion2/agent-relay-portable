"""Codex title history must stay consistent with the packaged rollout."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import archive, backup, native_import, preview, registry, session_store
from relay.adapters.codex import CodexAdapter
from relay.ubuntu import UbuntuSource
from relay.windows import WindowsSource


class CodexBackupTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.source = CodexAdapter(home=str(self.root / '.codex'))
        self.index = Path(self.source.index_path)
        Path(self.source.home).mkdir(parents=True)
        self.storage = self.root / 'storage'
        for ctx in (patch.dict(registry._CACHE, {'codex': self.source}, clear=True),
                    patch.dict(os.environ, RELAY_STORAGE_HOME=str(self.storage))):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.ids = ['0199aaaa-0000-7000-8000-%012d' % n for n in range(4)]
        self.rows = []
        for sid in self.ids:
            row = {'type': 'session_meta', 'payload': {'id': sid, 'cwd': '/atlas'}}
            (Path(self.source.home) / ('rollout-' + sid + '.jsonl')).write_bytes((json.dumps(row) + '\n').encode())
            self.rows.append({'id': sid, 'thread_name': '初始', 'unknown': [1, 2]})
        self.rows.append({'id': 'other', 'thread_name': 'private'})
        self.rows.extend({'thread_id': sid, 'thread_name': 'new-' + sid[-1]} for sid in self.ids)
        self.raw = b'\xef\xbb\xbf' + b''.join(json.dumps(row).encode() + b'\r\n' for row in self.rows)
        self.index.write_bytes(self.raw)

    def check_session(self, manifest, data):
        sid = manifest['session']['id']
        n = self.ids.index(sid)
        self.assertEqual(manifest['session']['title'], 'new-' + sid[-1])
        # Match the bytes written by pre-optimization releases for incremental backups.
        self.assertEqual(data, ''.join(json.dumps(self.rows[k], ensure_ascii=False) + '\n'
                                       for k in (n, n + 5)).encode())

    def test_title_rows_are_decoded_once_per_job_and_never_leak_other_sessions(self):
        decode = json.loads
        for mode in ('sessions', 'individual'):
            decoded = []

            def count(*args, decoded=decoded, **kwargs):
                obj = decode(*args, **kwargs)
                if isinstance(obj, dict) and 'thread_name' in obj:
                    decoded.append(obj)
                return obj

            with self.subTest(mode=mode), patch.object(json, 'loads', count):
                if mode == 'sessions':
                    result = backup.export('sessions', ['codex'])
                    self.assertTrue(result['ok'], result)
                    manifest, files = archive.read_package(result['path'], backup.KIND)
                    self.assertEqual(len(manifest['items']), 4)
                    for item in manifest['items']:
                        self.check_session(item['manifest'], files['items/%s/root0/session_index.jsonl' % item['key']][0])
                else:
                    result = session_store.store_sessions('codex', all_sessions=True)
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(len(result['stored']), 4)
                    for item in result['stored']:
                        manifest, files = archive.read_package(item['path'], session_store.KIND)
                        self.check_session(manifest, files['root0/session_index.jsonl'][0])
                self.assertEqual(len(decoded), len(self.rows))

    def test_a_changed_title_index_cannot_publish_a_mixed_backup(self):
        for kind in ('same-size', 'removed', 'created', 'last-row', 'corrupt'):
            self.index.write_bytes(self.raw)
            if kind == 'created':
                self.index.unlink()

            def mutate(status, kind=kind):
                if status['processed'] != (4 if kind == 'last-row' else 1):
                    return
                if kind == 'created':
                    self.index.write_bytes(self.raw)
                elif kind == 'removed':
                    self.index.unlink()
                elif kind == 'corrupt':
                    self.index.write_bytes(self.raw + b'{"id":')
                else:
                    stamp = self.index.stat()
                    self.index.write_bytes(self.raw.replace(b'new-', b'old-'))
                    os.utime(self.index, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

            with self.subTest(kind=kind):
                result = backup.export('sessions', ['codex'], progress=mutate)
                self.assertFalse(result['ok'])
                self.assertTrue(result['errors'])
                self.assertNotIn('path', result)
                self.assertFalse(list(self.storage.rglob('*.zip')))

    def test_incremental_backups_track_only_the_affected_ids_and_refresh_between_jobs(self):
        first = backup.export('sessions', ['codex'])
        self.index.write_bytes(self.raw.replace(b'private', b'renamed'))
        result = backup.export('sessions', ['codex'], baseline=first['path'])
        self.assertEqual((result['unchanged'], result['processed']), (4, 0))
        self.index.write_bytes(self.raw.replace(b'new-2', b'other'))
        delta = backup.export('sessions', ['codex'], baseline=first['path'])
        self.assertEqual((delta['unchanged'], delta['processed']), (3, 1))
        manifest, _ = archive.read_package(delta['path'], backup.KIND)
        self.assertEqual(manifest['items'][0]['manifest']['session']['title'], 'other')
        self.assertEqual(backup.export('sessions', ['codex'], baseline=delta['path'])['unchanged'], 4)

    def test_missing_or_empty_index_is_optional_but_nonempty_requires_complete_json_objects(self):
        for data in (None, b'', b'  \n', b'not-json\n', b'[]\n', self.raw.rstrip(), b'{}\n\xff\n'):
            with self.subTest(data=data):
                if data is None:
                    self.index.unlink()
                else:
                    self.index.write_bytes(data)
                result = backup.export('sessions', ['codex'])
                if not data:
                    self.assertTrue(result['ok'], result)
                    _, files = archive.read_package(result['path'], backup.KIND)
                    self.assertEqual(len(files), 4)
                else:
                    self.assertFalse(result['ok'], result)
                    self.assertNotIn('path', result)
        self.index.write_bytes(self.raw)
        with patch.object(native_import, 'MAX_BYTES', len(self.raw) - 1):
            self.assertFalse(backup.export('sessions', ['codex'])['ok'])

    def test_variants_share_native_history_but_keep_distinct_selection_ids(self):
        sid = self.ids[0]
        folder = Path(self.source.home)
        (folder / ('rollout-copy-' + sid + '.jsonl')).write_bytes((folder / ('rollout-' + sid + '.jsonl')).read_bytes())
        result = backup.export('sessions', ['codex'])
        manifest, files = archive.read_package(result['path'], backup.KIND)
        variants = [item for item in manifest['items'] if item['manifest']['session']['id'] == sid]
        self.assertEqual(len({it['manifest']['session']['selection_id'] for it in variants}), 2)
        for item in variants:
            self.check_session(item['manifest'], files['items/%s/root0/session_index.jsonl' % item['key']][0])

    def test_mounted_and_selected_sessions_read_the_same_snapshot_even_after_transient_renames(self):
        original = archive.write_package
        for source in (self.source, WindowsSource('codex', CodexAdapter, str(self.root)),
                       UbuntuSource('codex', CodexAdapter, str(self.root))):
            native = getattr(source, 'adapter', source)
            for all_sessions in (True, False):
                saved = []
                self.index.write_bytes(self.raw)

                def change(*args, saved=saved, **kwargs):
                    result = original(*args, **kwargs)
                    saved.append(result)
                    self.index.write_bytes(self.raw.replace(b'new-', b'alt-') if len(saved) == 1 else self.raw)
                    return result

                ids = None if all_sessions else [self.ids[2], self.ids[1], self.ids[2], self.ids[0]]
                with self.subTest(source=source.name, all=all_sessions), \
                        patch.object(registry, 'get', return_value=source), \
                        patch.object(native, 'discover', wraps=native.discover) as scans, \
                        patch.object(archive, 'write_package', change):
                    result = session_store.store_sessions(source.name, all_sessions=all_sessions, ids=ids)
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(len(result['stored']), 4 if all_sessions else 3)
                    for item in result['stored']:
                        manifest, files = archive.read_package(item['path'], session_store.KIND)
                        self.assertEqual(manifest['source'], source.name)
                        self.check_session(manifest, files['root0/session_index.jsonl'][0])
                    if ids:
                        self.assertEqual([it['manifest']['session']['id'] for it in saved], list(dict.fromkeys(ids)))
                    self.assertEqual(scans.call_count, 1)

    def test_invalid_native_title_cannot_create_a_backup_that_fails_inspection(self):
        for value in (123, True, ['wrong'], {'value': 'wrong'}, None, ''):
            self.index.write_bytes(self.raw + (json.dumps({'id': self.ids[1], 'thread_name': value}) + '\n').encode())
            with self.subTest(title=value):
                result = backup.export('sessions', ['codex'])
                self.assertEqual(result['ok'], value in (None, ''))
                self.assertEqual(result['processed'], 4 if value in (None, '') else 3)
                backup.inspect(result['path'])

    def test_invalid_unicode_in_one_index_row_does_not_block_other_ids(self):
        for sid in ('other', self.ids[1]):
            for key in ('thread_name', 'extra'):
                self.index.write_bytes(self.raw + (json.dumps({'id': sid, key: chr(0xd800)}) + '\n').encode())
                with self.subTest(sid=sid, key=key):
                    result = backup.export('sessions', ['codex'])
                    self.assertEqual(result['processed'], 4 if sid == 'other' else 3)
                    self.assertEqual([err['id'] for err in result['errors']], [] if sid == 'other' else [sid])
                    backup.inspect(result['path'])

    def test_changing_directory_during_backup_keeps_original_sessions_skills_and_incremental_origin(self):
        second = CodexAdapter(home=str(self.root / 'alternate'))
        shutil.copytree(self.source.root, second.root)
        for adapter, label in ((self.source, 'first'), (second, 'second')):
            skill = Path(adapter.root) / 'skills' / label
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_bytes(label.encode())
        prepare = archive.prepare_manifest

        def change_directory(*args, **kwargs):
            result = prepare(*args, **kwargs)
            registry._CACHE['codex'] = second
            return result

        with patch.object(Path, 'home', return_value=self.root), \
                patch.object(archive, 'prepare_manifest', change_directory):
            result = backup.export('all', ['codex'])
        self.assertTrue(result['ok'], result)
        manifest, _ = archive.read_package(result['path'], backup.KIND)
        sessions = [item for item in manifest['items'] if 'session' in item['manifest']]
        self.assertEqual([item['origin'] for item in sessions], [preview.fingerprint(self.source.home)] * 4)
        self.assertEqual([item['manifest']['skill']['name'] for item in manifest['items']
                          if 'skill' in item['manifest']], ['first'])
        delta = backup.export('sessions', ['codex'], baseline=result['path'])
        self.assertEqual((delta['processed'], delta['unchanged']), (4, 0))

    def test_explicit_full_ids_use_the_index_and_keep_the_selected_directory(self):
        original = archive.write_package
        second = CodexAdapter(home=str(self.root / 'alternate'))

        def change_directory(*args, **kwargs):
            result = original(*args, **kwargs)
            registry._CACHE['codex'] = second
            return result

        with patch.object(archive, 'write_package', change_directory), \
                patch.object(self.source, 'find_path', wraps=self.source.find_path) as fallback:
            result = session_store.store_sessions('codex', self.ids)
            self.assertTrue(result['ok'], result)
            self.assertEqual(len(result['stored']), len(self.ids))
            fallback.assert_not_called()

    def test_interleaved_jobs_cannot_replace_each_others_snapshot(self):
        saved = []

        def other_job(status):
            if status['processed'] == 1:
                self.index.write_bytes(self.raw.replace(b'new-', b'alt-'))
                saved.append(backup.export('sessions', ['codex']))

        original = backup.export('sessions', ['codex'], progress=other_job)
        self.assertFalse(original['ok'])
        self.assertNotIn('path', original)
        self.assertTrue(saved[0]['ok'])
        manifest, files = archive.read_package(saved[0]['path'], backup.KIND)
        self.assertEqual(len(manifest['items']), 4)
        for item in manifest['items']:
            session = item['manifest']['session']
            history = files['items/%s/root0/session_index.jsonl' % item['key']][0]
            self.assertEqual(session['title'], 'alt-' + session['id'][-1])
            self.assertEqual(json.loads(history.splitlines()[-1])['thread_name'], session['title'])

    def test_missing_selected_variant_never_resolves_to_another_rollout(self):
        sid = self.ids[0]
        path = Path(self.source.home) / ('rollout-' + sid + '.jsonl')
        other = path.with_name('rollout-sibling-' + sid + '.jsonl')
        other.write_bytes(path.read_bytes())
        rows = {Path(row.path): row.id for row in self.source.discover()}
        other.unlink()
        selected = session_store.store_sessions('codex', [rows[other], rows[path]])
        self.assertEqual([err['id'] for err in selected['errors']], [rows[other]])
        self.assertEqual([it['manifest']['session']['selection_id'] for it in selected['stored']], [rows[path]])

    def test_selected_short_ids_remain_unambiguous_and_missing_ids_do_not_block_good_ones(self):
        result = session_store.store_sessions('codex', ['000000000002', 'missing', '0199aaaa', self.ids[0]])
        self.assertEqual([err['id'] for err in result['errors']], ['missing', '0199aaaa'])
        self.assertEqual([item['manifest']['session']['id'] for item in result['stored']], [self.ids[2], self.ids[0]])
