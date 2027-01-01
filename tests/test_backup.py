"""Synthetic multi-agent backups; no reads or writes to real client stores."""
import copy
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import archive, backup, registry, session_store
from relay.adapters.workbuddy import WorkBuddyAdapter
from relay.adapters.workbuddy_ai import WorkBuddyAIAdapter
from relay.adapters.dsh import DshAdapter
from relay.adapters.dsh_write import history_events
from test_relay import sample


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='relay backup 中文 ')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / 'old project'
        self.project.mkdir()
        self.local = self.root / 'new project'
        self.local.mkdir()
        self.agents = ['workbuddy', 'workbuddy_ai']
        self.sources = {key: cls(home=str(self.root / 'source' / key)) for key, cls in
                        [('workbuddy', WorkBuddyAdapter), ('workbuddy_ai', WorkBuddyAIAdapter)]}
        for source in self.sources.values():
            source.write(sample(), cwd=str(self.project), session_id='same-id')
        self.turns = {key: len(source.read('same-id').turns) for key, source in self.sources.items()}
        self.skill = Path(self.sources['workbuddy'].root) / 'skills' / 'fixture-skill'
        self.skill.mkdir(parents=True)
        (self.skill / 'SKILL.md').write_text('---\nname: fixture-skill\n---\nSynthetic only\n', encoding='utf-8')
        (self.skill / 'script.sh').write_bytes(b'#!/bin/sh\nexit 99\n')
        (self.skill / '.env').write_text('excluded fixture', encoding='utf-8')
        for context in [patch.dict(registry._CACHE, self.sources, clear=True),
                        patch.dict(os.environ, {'RELAY_STORAGE_HOME': str(self.root / 'storage')}),
                        patch('relay.oplog.log_path', return_value=self.root / 'operations.jsonl')]:
            context.start()
            self.addCleanup(context.stop)
        self.original = self.sources['workbuddy'].read('same-id').cwd
        self.options = {'projects': {source.read('same-id').cwd: str(self.local) for source in self.sources.values()}}

    def targets(self):
        targets = {key: type(source)(home=str(self.root / 'target' / key)) for key, source in self.sources.items()}
        registry._CACHE.update(targets)
        return targets

    def export(self, mode='all'):
        result = backup.export(mode, self.agents)
        self.assertTrue(result['ok'], result)
        return result['path']

    def rewrite(self, path, mutation):
        manifest, files = archive.read_package(path)
        mutation(manifest, files)
        destination = self.root / ('modified-' + str(len(list(self.root.glob('modified-*')))) + '.zip')
        archive.write_package(destination, manifest, files)
        return destination

    def dsh_package(self, headers):
        source = DshAdapter(home=str(self.root / 'source-dsh'))
        for sid, extra in headers:
            events = history_events(sample(), True, False, 1700000000000)
            header = dict(type='session', version=0, id=sid, createdAt=1700000000000,
                          cwd=str(self.project), delegationDepth=0, seedLength=len(events) - 1)
            header.update(extra)
            path = Path(source.home) / 'fixture-project' / sid / 'session.jsonl'
            path.parent.mkdir(parents=True)
            path.write_text(''.join(json.dumps(row) + '\n' for row in [header] + events), encoding='utf-8')
        registry._CACHE['dsh'] = source
        result = backup.export('sessions', ['dsh'])
        self.assertTrue(result['ok'], result)
        # Always put child before parent, regardless of adapter ordering.
        package = self.rewrite(result['path'], lambda m, f: m['items'].sort(
            key=lambda item: item['manifest']['session']['id'].endswith('/parent')))
        target = DshAdapter(home=str(self.root / 'target-dsh'))
        registry._CACHE['dsh'] = target
        return package, target, {'projects': {str(self.project): str(self.local)}}

    def test_dsh_parent_is_restored_first_and_retries_skip_native_ids_after_project_mapping(self):
        package, target, options = self.dsh_package([('child', {'parentSession': 'parent'}), ('parent', {})])
        report = backup.plan(package, options)
        self.assertEqual((report['ready'], report['blocked']), (2, 0), report)
        self.assertEqual([row['native_id'] for row in report['rows']], ['parent', 'child'])
        result = backup.restore(package, options, report['token'])
        self.assertTrue(result['ok'], result)
        self.assertEqual(len(list(target.discover())), 2)
        self.assertEqual(backup.plan(package, options)['skip'], 2)

    def test_legacy_codebuddy_backup_retry_checks_the_restored_id_after_remapping(self):
        source = registry.get('codebuddy', home=str(self.root / 'old-codebuddy'))
        legacy = Path(source.root) / 'projects' / '-old--workspace'
        legacy.mkdir(parents=True)
        for filename, native in [('renamed', 'inside'), ('fallback', None)]:
            row = dict(type='message', id='user', role='user', cwd=str(self.project),
                       content=[{'type': 'text', 'text': 'Atlas'}])
            if native:
                row['sessionId'] = native
            (legacy / (filename + '.jsonl')).write_bytes(json.dumps(row).encode('utf-8-sig'))
        registry._CACHE['codebuddy'] = source
        package = backup.export('sessions', ['codebuddy'])['path']
        target = registry.get('codebuddy', home=str(self.root / 'new-codebuddy'))
        registry._CACHE['codebuddy'] = target
        projects = {cwd: str(self.local) for cwd in backup.inspect(package)['projects']}
        for policy in ('skip', 'copy'):
            options = {'projects': projects, 'conflict': policy}
            report = backup.plan(package, options)
            self.assertEqual((report['ready'], report['blocked']), (2, 0), report)
            result = backup.restore(package, options, report['token'])
            self.assertTrue(result['ok'], result)
            before = {r.native_id: Path(r.path).read_bytes() for r in target.discover()}
            if policy == 'skip':
                self.assertEqual(set(before), {'inside', 'fallback'})
            else:
                self.assertEqual(len(before), 4)
            retry = backup.plan(package, options)
            self.assertEqual((retry['ready'], retry['skip'], retry['blocked']), (0, 2, 0), retry)
            self.assertTrue(backup.restore(package, options, retry['token'])['ok'])
            self.assertEqual({r.native_id: Path(r.path).read_bytes() for r in target.discover()}, before)

    def test_codebuddy_plan_reserves_empty_cli_files_but_ignores_subagents(self):
        source = registry.get('codebuddy', home=str(self.root / 'source-cli'))
        for sid in ('empty', 'unknown', 'nested'):
            source.write(sample(), cwd=str(self.project), session_id=sid)
        registry._CACHE['codebuddy'] = source
        package = backup.export('sessions', ['codebuddy'])['path']
        target = registry.get('codebuddy', home=str(self.root / 'target-cli'))
        registry._CACHE['codebuddy'] = target
        legacy = Path(target.root) / 'projects' / '-legacy'
        (legacy / 'subagents').mkdir(parents=True)
        empty = legacy / ('EMPTY.jsonl' if os.name == 'nt' else 'empty.jsonl')
        empty.touch()
        (legacy / 'unknown.jsonl').write_bytes(b'{}\n')
        (legacy / 'subagents' / 'nested.jsonl').touch()
        report = backup.plan(package)
        self.assertEqual((report['ready'], report['skip'], report['blocked']), (1, 2, 0), report)
        result = backup.restore(package, preview_token=report['token'])
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['restored'][0]['result']['to']['native_id'], 'nested')
        self.assertEqual(empty.read_bytes(), b'')
        self.assertEqual((legacy / 'unknown.jsonl').read_bytes(), b'{}\n')
        self.assertEqual(backup.plan(package)['skip'], 3)

    def test_dsh_missing_parent_cycle_subagent_and_copy_dependency_block_before_writes(self):
        for headers, conflict in [([('child', {'parentSession': 'missing'})], 'skip'),
                                  ([('child', {'parentSession': 'parent'}), ('parent', {'parentSession': 'child'})], 'skip'),
                                  ([('child', {'origin': 'subagent'})], 'skip'),
                                  ([('child', {'parentSession': 'parent'}), ('parent', {})], 'copy')]:
            with self.subTest(headers=headers, conflict=conflict):
                # Each case uses a fresh source and target.
                with tempfile.TemporaryDirectory(dir=self.root) as root:
                    previous = self.root
                    self.root = Path(root)
                    try:
                        package, target, options = self.dsh_package(headers)
                        options['conflict'] = conflict
                        report = backup.plan(package, options)
                        self.assertGreater(report['blocked'], 0, report)
                        with self.assertRaises(ValueError):
                            backup.restore(package, options, report['token'])
                        self.assertFalse(Path(target.home).exists())
                    finally:
                        self.root = previous

    def test_full_backup_moves_both_editions_and_skill_without_executing_or_copying_credentials(self):
        package = self.export()
        summary = backup.inspect(package)
        self.assertEqual(summary['count'], 3)
        self.assertEqual(summary['skill_agents'], ['workbuddy'])
        manifest, files = archive.read_package(package)
        self.assertFalse(any(name.endswith('.env') for name in files))
        self.assertEqual({item['manifest']['agent'] for item in manifest['items']}, set(self.agents))
        targets = self.targets()
        plan = backup.plan(package, self.options)
        self.assertEqual((plan['ready'], plan['blocked']), (3, 0))
        result = backup.restore(package, self.options, plan['token'])
        self.assertTrue(result['ok'], result)
        for key, target in targets.items():
            self.assertEqual(Path(target.read('same-id').cwd).resolve(), self.local)
            self.assertEqual(len(target.read('same-id').turns), self.turns[key])
        restored = Path(targets['workbuddy'].root) / 'skills' / 'fixture-skill'
        self.assertEqual((restored / 'script.sh').read_bytes(), b'#!/bin/sh\nexit 99\n')
        self.assertFalse((restored / '.env').exists())
        self.assertEqual(len(result['restored']), 3)

    def test_yuanbao_multi_session_file_is_backed_up_and_retries_skip_native_ids(self):
        from relay.adapters.yuanbao import YuanbaoAdapter

        source = YuanbaoAdapter(home=str(self.root / 'yuanbao-source'))
        Path(source.home).mkdir()
        entries = [
            {'id': sid, 'title': sid, 'cwd': str(self.project),
             'messages': [{'role': 'user', 'content': sid}]}
            for sid in ('yuanbao-one', 'yuanbao-two')
        ]
        (Path(source.home) / 'batch.json').write_text(
            json.dumps({'exportTime': 'fixture', 'conversations': entries}), encoding='utf-8')
        registry._CACHE['yuanbao'] = source
        reading = backup.export('markdown', ['yuanbao'])
        self.assertEqual(len(archive.read_package(reading['path'])[1]), 2)
        package = backup.export('sessions', ['yuanbao'])['path']
        target = YuanbaoAdapter(home=str(self.root / 'yuanbao-target'))
        registry._CACHE['yuanbao'] = target
        for policy in ('skip', 'copy'):
            options = {**self.options, 'conflict': policy}
            plan = backup.plan(package, options)
            self.assertEqual((plan['ready'], plan['blocked']), (2, 0))
            self.assertEqual(len(backup.restore(package, options, plan['token'])['restored']), 2)
            retry = backup.plan(package, options)
            self.assertEqual((retry['ready'], retry['skip']), (0, 2))
            self.assertTrue(backup.restore(package, options, retry['token'])['ok'])

    def test_sessions_and_reading_modes_are_distinct_and_reading_cannot_be_imported(self):
        package = self.export('sessions')
        self.assertEqual(backup.inspect(package)['count'], 2)
        self.assertFalse(backup.inspect(package)['skill_agents'])
        reading = self.export('markdown')
        manifest, files = archive.read_package(reading)
        self.assertEqual(manifest['kind'], backup.READING_KIND)
        self.assertEqual(len(files), 2)
        self.assertTrue(all(name.endswith('.md') for name in files))
        self.assertTrue(all('你好' in data.decode('utf-8') for data, executable in files.values()))
        with self.assertRaises(ValueError):
            backup.inspect(reading)

    def test_codex_compressed_scan_and_reading_package_metadata_redaction(self):
        from relay.adapters.codex import CodexAdapter
        try:
            import zstandard
        except ImportError:
            self.skipTest('requires zstandard')
        source = CodexAdapter(home=str(self.root / 'source-codex'))
        registry._CACHE['codex'] = source
        path = Path(source.home) / 'rollout-sample.jsonl.zst'
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = 'ghp_' + 'A1' * 18
        records = [
            {'type': 'session_meta', 'payload': {'id': 'sample', 'cwd': str(self.project)}},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
             'content': [{'type': 'input_text', 'text': 'token=' + secret}]}}
        ]
        raw = b''.join(json.dumps(row).encode() + b'\n' for row in records)
        path.write_bytes(zstandard.ZstdCompressor().compress(raw))
        result = backup.export('sessions', ['codex'])
        self.assertEqual(result['findings'], {'sessions': 1, 'total': 1, 'unscanned': 0})
        reading = backup.export('markdown', ['codex'], redact_secrets=True)
        manifest, files = archive.read_package(reading['path'], backup.READING_KIND)
        self.assertNotIn(secret, json.dumps(manifest))
        self.assertFalse(any(secret.encode() in data for data, _ in files.values()))
        self.assertTrue(any(b'[REDACTED:github-token]' in data for data, _ in files.values()))

    def test_codex_streamed_backup_restores_once_and_retains_last_message(self):
        from relay.adapters.codex import CodexAdapter
        import importlib.util
        if not importlib.util.find_spec('zstandard'):
            self.skipTest('requires zstandard')
        source = CodexAdapter(home=str(self.root / 'source-codex'))
        registry._CACHE['codex'] = source
        path = Path(source.write(sample(), cwd=str(self.project)))
        original = path.read_bytes()
        path.write_bytes(b'{"type":"event_msg","payload":{}}\n' * 5000 + original)
        sid = next(source.discover()).id
        with patch.object(archive, 'MAX_FILE', 16384):
            package = backup.export('sessions', ['codex'])
            self.assertTrue(package['ok'], package)
            self.assertEqual(backup.export('sessions', ['codex'], baseline=package['path'])['unchanged'], 1)
            target = CodexAdapter(home=str(self.root / 'target-codex'))
            registry._CACHE['codex'] = target
            options = {'projects': {source.read(sid).cwd: str(self.local)}}
            report = backup.plan(package['path'], options)
            self.assertEqual(report['ready'], 1, report)
            self.assertTrue(backup.restore(package['path'], options, report['token'])['ok'])
            self.assertEqual(target.read(sid).first_user_text(), source.read(sid).first_user_text())
            self.assertEqual(backup.plan(package['path'], options)['skip'], 1)

    def test_conflicts_skip_and_copy_are_repeatable_without_overwrite(self):
        package = self.export()
        # Existing source records and Skill are protected, even on the same device.
        before = {key: Path(source.read('same-id').path).read_bytes() for key, source in self.sources.items()}
        report = backup.plan(package, self.options)
        self.assertEqual(report['skip'], 3)
        self.assertFalse(backup.restore(package, self.options, report['token'])['restored'])
        options = dict(self.options, conflict='copy')
        report = backup.plan(package, options)
        self.assertEqual(report['ready'], 3)
        self.assertTrue(backup.restore(package, options, report['token'])['ok'])
        self.assertEqual(backup.plan(package, options)['skip'], 3)
        for key, source in self.sources.items():
            self.assertEqual(Path(source.read('same-id').path).read_bytes(), before[key])

    def test_preview_is_readonly_and_missing_mapping_or_stale_token_prevents_all_writes(self):
        package = self.export()
        targets = self.targets()
        bad = {'projects': {self.original: str(self.root / 'missing')}}
        report = backup.plan(package, bad)
        self.assertEqual(report['blocked'], 2)
        with self.assertRaises(ValueError):
            backup.restore(package, bad, report['token'])
        for target in targets.values():
            self.assertFalse(Path(target.root).exists())
        report = backup.plan(package, self.options)
        changed = {'projects': {self.original: str(self.project)}}
        with self.assertRaises(ValueError):
            backup.restore(package, changed, report['token'])
        with self.assertRaises(ValueError):
            backup.restore(package, self.options)
        # Changing the configured native home also invalidates confirmation.
        registry._CACHE['workbuddy'] = WorkBuddyAdapter(home=str(self.root / 'other-target'))
        with self.assertRaises(ValueError):
            backup.restore(package, self.options, report['token'])
        self.assertFalse((self.root / 'other-target').exists())

    def test_incremental_backups_cover_all_builtin_sources_and_chain(self):
        writers = {}
        portable = self.root / 'portable-imports'
        restore_home = patch('relay.adapters.context.portable_home', side_effect=lambda agent: portable / agent)
        self.addCleanup(restore_home.stop)
        restore_home.start()
        for agent in registry._ADAPTERS:
            home = str(self.root / 'incremental' / agent)
            registry._CACHE[agent] = registry.get(agent, home=home)
            if agent in registry.cross_system_keys():
                writable = {'claude_sdk': 'claude', 'codebuddy': 'workbuddy'}.get(agent, agent)
                writers[agent] = registry.get(writable, home=home)

        def seed(n):
            from relay.gemini_apps import import_file
            from relay.health import _dsh_sqlite_fixture
            _dsh_sqlite_fixture(registry.get('dsh_sqlite').database, n, str(self.project))
            takeout = self.root / 'MyActivity.json'
            takeout.write_text(json.dumps([{
                'header': 'Gemini Apps', 'title': 'Prompted Gemini activity %d' % n,
                'time': '2026-01-0%dT10:00:00Z' % n,
            }]), encoding='utf-8')
            self.assertEqual(import_file(str(takeout))['imported'], 1)
            for writer in writers.values():
                writer.write(sample(), cwd=str(self.project),
                             session_id='11111111-1111-4111-8111-11111111111%d' % n)
            session = Path(registry.get('grok').home) / 'sessions' / 'project' / ('grok-%d' % n)
            session.mkdir(parents=True, exist_ok=True)
            (session / 'summary.json').write_text(json.dumps({'info': {'cwd': str(self.project)},
                'created_at': '2026-01-01T10:00:00Z'}), encoding='utf-8')
            (session / 'chat_history.jsonl').write_text(json.dumps({'type': 'user', 'content': 'fixture-%d' % n}),
                                                       encoding='utf-8')
            chats = Path(registry.get('gemini').home) / 'sample' / 'chats'
            chats.mkdir(parents=True, exist_ok=True)
            (chats / ('session-%d.json' % n)).write_text(json.dumps({
                'sessionId': 'gemini-%d' % n, 'projectHash': 'sample', 'cwd': str(self.project),
                'messages': [{'id': 'request', 'type': 'user', 'content': 'gemini-fixture-%d' % n}],
            }), encoding='utf-8')
            artifacts = Path(registry.get('antigravity').home)
            artifacts.mkdir(exist_ok=True)
            (artifacts / ('artifact-%d.md' % n)).write_text('# artifact %d' % n, encoding='utf-8')
            adapter = registry._CACHE['yuanbao']
            folder = Path(adapter.home)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ('sample-%d.json' % n)).write_text(json.dumps({
                'source': 'yuanbao', 'id': 'yuanbao-%d' % n, 'cwd': str(self.project),
                'messages': [{'role': 'user', 'content': 'fixture-%d' % n}],
            }), encoding='utf-8')

        agents = list(registry._ADAPTERS)
        seed(1)
        matches = backup.export('sessions', agents, project='old project', since='2000-01-01')
        self.assertEqual(set(backup.inspect(matches['path'])['health']['agents']), set(agents) - {'antigravity', 'gemini_apps'})
        with patch('relay.skill_store.Path.home', return_value=self.root):
            full = backup.export('all', agents, since='2000-01-01')
        self.assertTrue(full['ok'], full)
        expected = set(agents)
        self.assertEqual(set(backup.inspect(full['path'])['health']['agents']), expected)
        self.assertEqual(backup.export('sessions', agents, baseline=full['path'])['unchanged'], len(agents))
        self.assertTrue(backup.export('sessions', agents, project='no-match')['empty'])
        seed(2)
        delta = backup.export('sessions', agents, baseline=full['path'])
        self.assertTrue(delta['ok'], delta)
        self.assertEqual((delta['processed'], delta['unchanged']), (len(agents), len(agents)))
        check = backup.inspect(delta['path'])['health']
        self.assertTrue(check['incremental'])
        self.assertEqual(set(check['agents']), expected)
        self.assertEqual(backup.export('sessions', agents, baseline=delta['path'])['unchanged'], 2 * len(agents))

        for agent, path in [('yuanbao', 'sample-1.json'), ('gemini', 'sample/chats/session-1.json'),
                            ('antigravity', 'artifact-1.md')]:
            changed = Path(registry.get(agent).home) / path
            changed.write_text(changed.read_text(encoding='utf-8')
                               .replace('fixture-1', 'edited content').replace('artifact 1', 'edited artifact'),
                               encoding='utf-8')
        newer = backup.export('sessions', agents, baseline=delta['path'])
        self.assertEqual((newer['processed'], newer['unchanged']), (3, 2 * len(agents) - 3))
        self.assertEqual(backup.inspect(newer['path'])['health']['agents'],
                         {'yuanbao': 1, 'gemini': 1, 'antigravity': 1})

        registry._CACHE.update({
            agent: registry.get(agent, home=str(self.root / 'restored' / agent)) for agent in agents
        })
        for package in (full, delta):
            plan = backup.plan(package['path'])
            self.assertEqual((plan['ready'], plan['blocked']), (len(agents), 0), plan)
            result = backup.restore(package['path'], preview_token=plan['token'])
            self.assertTrue(result['ok'], result)
            self.assertEqual(len(result['restored']), len(agents))
        self.assertTrue(all(len(list(registry.get(agent).discover())) == 2 for agent in agents))
        for agent in ('gemini', 'antigravity'):
            self.assertFalse(Path(registry.get(agent).home).exists())
            self.assertTrue((portable / agent).is_dir())
        latest = backup.plan(newer['path'], {'conflict': 'copy'})
        self.assertEqual(latest['ready'], 3, latest)
        changed = backup.restore(newer['path'], {'conflict': 'copy'}, latest['token'])
        self.assertTrue(changed['ok'], changed)

    def test_batch_archive_uses_one_zip_and_skill_restore_has_an_undo_receipt(self):
        from relay import oplog

        with patch.object(archive, 'write_package', wraps=archive.write_package) as write:
            package = self.export()
        self.assertEqual(write.call_count, 1)
        self.targets()
        with patch.object(archive, 'write_package', side_effect=AssertionError('unexpected inner ZIP')):
            report = backup.plan(package, self.options)
            self.assertTrue(backup.restore(package, self.options, report['token'])['ok'])
        skill = next(row for row in oplog.list_operations() if row['kind'] == 'skill-package-import')
        self.assertTrue(oplog.undo(skill['id'])['complete'])
        self.assertFalse(Path(skill['path']).exists())

    def test_partial_restore_reports_errors_and_retries_skip_completed_items(self):
        package = self.export()
        self.targets()
        plan = backup.plan(package, self.options)
        original = session_store.restore_package
        calls = []
        def restore(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise OSError('isolated fixture failure')
            return original(*args, **kwargs)
        with patch.object(session_store, 'restore_package', side_effect=restore):
            result = backup.restore(package, self.options, plan['token'])
        self.assertFalse(result['ok'])
        self.assertEqual((len(result['restored']), len(result['errors'])), (2, 1))
        report = backup.plan(package, self.options)
        self.assertEqual((report['ready'], report['skip']), (1, 2))
        self.assertTrue(backup.restore(package, self.options, report['token'])['ok'])

    def test_export_errors_are_embedded_and_cancellation_publishes_nothing(self):
        with patch.object(self.sources['workbuddy'], '_parse', side_effect=ValueError('fixture unreadable')):
            result = backup.export('sessions', self.agents)
        self.assertFalse(result['ok'])
        self.assertEqual(result['processed'], 1)
        self.assertTrue(backup.inspect(result['path'])['errors'])
        count = len(list((self.root / 'storage' / 'backups').glob('*.zip')))
        cancel = threading.Event()
        canceled = backup.export('all', self.agents, progress=lambda row: cancel.set(), cancel=cancel)
        self.assertTrue(canceled['canceled'])
        self.assertNotIn('path', canceled)
        self.assertEqual(len(list((self.root / 'storage' / 'backups').glob('*.zip'))), count)

    def test_batch_uses_a_single_scan_even_when_the_listing_cache_is_too_small(self):
        for agent, source in self.sources.items():
            for i in range(5):
                source.write(sample(), cwd=str(self.project), session_id='batch-%d' % i)
            for mode in ('markdown', 'sessions', 'individual'):
                with self.subTest(agent=agent, mode=mode), patch.object(source, '_summary_cache_limit', 2), \
                        patch.object(source, 'discover', wraps=source.discover) as scans:
                    if mode == 'individual':
                        result = session_store.store_sessions(agent, all_sessions=True)
                        self.assertEqual(len(result['stored']), 6)
                    else:
                        result = backup.export(mode, [agent])
                        self.assertEqual(result['processed'], 6)
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(scans.call_count, 1)

    def test_batch_rejects_duplicate_ids_even_if_only_one_matches_a_project_filter(self):
        source = self.sources['workbuddy']
        source.write(sample(), cwd=str(self.local), session_id='same-id')
        for mode in ('markdown', 'sessions'):
            result = backup.export(mode, ['workbuddy'], project='old project')
            self.assertFalse(result['ok'])
            self.assertEqual(result['processed'], 0)
            self.assertTrue(result['errors'])

    def test_project_backup_does_not_mix_in_a_replaced_or_rewound_session(self):
        source = self.sources['workbuddy']
        source.write(sample(), cwd=str(self.project), session_id='second-id')
        row = list(source.discover())[-1]
        path = Path(row.path)
        before = path.read_bytes()
        self.assertNotIn('file_stamp', row.to_dict())
        for mode in ('markdown', 'sessions'):
            def replace_sibling(state, path=path):
                path.write_text(json.dumps(dict(type='message', role='user', content='privateproject',
                                                cwd=str(self.local))) + '\n', encoding='utf8')
            with self.subTest(mode=mode):
                path.write_bytes(before)
                result = backup.export(mode, ['workbuddy'], project='old project', progress=replace_sibling)
                self.assertFalse(result['ok'])
                self.assertEqual(result['processed'], 1)
                self.assertEqual(result['errors'][0]['id'], row.id)
                _, files = archive.read_package(result['path'])
                self.assertNotIn(b'privateproject', b''.join(data for data, _ in files.values()))

    def test_workbuddy_process_metadata_supplies_the_same_project_for_read_and_backup(self):
        for agent, source in self.sources.items():
            log = Path(source.home) / 'fixture' / 'meta-only.jsonl'
            log.parent.mkdir(parents=True)
            log.write_text('{"type":"message","role":"user","content":"question"}\n', encoding='utf-8')
            info = Path(source.sessions_meta_dir) / '123.json'
            info.parent.mkdir(parents=True, exist_ok=True)
            info.write_text(json.dumps({'sessionId': 'meta-only', 'cwd': '/metadata'}), encoding='utf-8')
            self.assertEqual(source.read('meta-only').cwd, '/metadata')
            for mode in ('markdown', 'sessions'):
                with self.subTest(source=agent, mode=mode):
                    result = backup.export(mode, [agent], project='/metadata')
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(result['processed'], 1)

    def test_codebuddy_package_rejects_replaced_messages_after_parsing(self):
        from test_sources import CodeBuddyTests
        home = self.root / 'ide'
        folder = CodeBuddyTests().fixture(str(home))
        agent = registry.get('codebuddy', home=str(home))
        path = folder / 'messages' / 'z.json'
        original = path.read_bytes()
        registry._CACHE['codebuddy'] = agent
        read = agent._read_selected

        def replace_after_parse(*args, **kwargs):
            conv = read(*args, **kwargs)
            self.assertNotIn('source_digest', conv.to_dict())
            path.write_bytes(original.replace(b'real query', b'other text'))
            return conv

        with patch.object(agent, '_read_selected', side_effect=replace_after_parse):
            for mode in ('sessions', 'individual'):
                with self.subTest(mode=mode):
                    path.write_bytes(original)
                    result = (session_store.store_sessions('codebuddy', all_sessions=True) if mode == 'individual'
                              else backup.export(mode, ['codebuddy']))
                    self.assertFalse(result['ok'], result)
                    self.assertFalse(result.get('path') or result.get('stored'))
                    self.assertEqual(len(result['errors']), 1)

    def test_yuanbao_batch_uses_one_snapshot_and_only_reindexes_modified_rows(self):
        from relay.adapters.yuanbao import decode
        from relay.corpus import Corpus
        home = self.root / 'yuanbao'
        home.mkdir()
        path = home / 'batch.json'
        rows = [dict(id=str(i), cwd='/original', messages=[dict(role='user', content='initial%d' % i)])
                for i in range(3)]
        original = json.dumps(dict(exportTime='fixture', conversations=rows)).encode()
        registry._CACHE['yuanbao'] = registry.get('yuanbao', home=str(home))

        def edit(state):
            if state['processed'] == 1:
                path.write_bytes(original.replace(b'original', b'unlisted').replace(b'initial', b'changed'))

        for mode in ('markdown', 'sessions'):
            with self.subTest(mode=mode), patch('relay.adapters.yuanbao.decode', wraps=decode) as parses:
                path.write_bytes(original)
                result = backup.export(mode, ['yuanbao'], project='/original', progress=edit)
                self.assertTrue(result['ok'], result)
                self.assertEqual((parses.call_count, result['processed']), (1, 3))
                _, files = archive.read_package(result['path'])
                payload = b''.join(data for data, _ in files.values())
                self.assertNotIn(b'changed', payload)
                self.assertIn(b'initial2', payload)
        store = Corpus(self.root)
        with patch.dict(os.environ, {'RELAY_YUANBAO_HOME': str(home)}):
            path.write_bytes(original)
            self.assertEqual(store.update(sources=['yuanbao'], packages=False, progress=edit)['indexed'], 3)
            self.assertFalse(store.search('changed2')['results'])
            path.write_bytes(original.replace(b'initial2', b'changed2'))
            result = store.update(sources=['yuanbao'], packages=False)
            self.assertEqual((result['indexed'], result['unchanged']), (1, 2))
            self.assertTrue(store.search('changed2')['results'])

    def test_limits_fail_before_publishing_a_truncated_backup(self):
        first_size = len(Path(self.sources['workbuddy'].read('same-id').path).read_bytes())
        with patch.object(archive, 'MAX_TOTAL', first_size + 5):
            with self.assertRaises(ValueError):
                backup.export('all', self.agents)
        self.assertFalse((self.root / 'storage' / 'backups').exists())

    def test_duplicate_shared_store_paths_are_exported_once(self):
        registry._CACHE['claude_sdk'] = self.sources['workbuddy']
        result = backup.export('sessions', ['workbuddy', 'claude_sdk'])
        self.assertEqual(result['processed'], 1)

    def test_untrusted_inner_manifests_and_undeclared_payloads_are_rejected(self):
        package = self.export()
        mutations = [
            lambda m, f: m['items'].append(copy.deepcopy(m['items'][0])),
            lambda m, f: m['items'][0]['manifest'].update(agent=[]),
            lambda m, f: m['items'][0]['manifest']['session'].update(cwd=[]),
            lambda m, f: m['items'][0]['manifest']['files'][0].update(path='../escape'),
            lambda m, f: m['items'][0]['manifest']['files'][0].update(sha256='0' * 64),
            lambda m, f: f.update({'orphan': (b'undeclared item', False)}),
        ]
        for mutation in mutations:
            altered = self.rewrite(package, mutation)
            with self.subTest(path=altered), self.assertRaises(ValueError):
                backup.inspect(altered)

    def test_upload_is_bounded_verified_and_truncated_uploads_are_removed(self):
        package = self.export()
        raw = Path(package).read_bytes()
        uploaded = backup.receive(io.BytesIO(raw), len(raw))
        self.assertEqual(uploaded['count'], 3)
        self.assertEqual(backup.download_path(uploaded['id']).read_bytes(), raw)
        before = set((self.root / 'storage' / 'backups').iterdir())
        for content, length in [(raw[:10], len(raw)), (b'not a zip', 9), (b'', backup.MAX_UPLOAD + 1)]:
            with self.assertRaises(ValueError):
                backup.receive(io.BytesIO(content), length)
        self.assertEqual(set((self.root / 'storage' / 'backups').iterdir()), before)
        with self.assertRaises(ValueError):
            backup.download_path('../../config')

    def test_invalid_options_and_empty_sources_cannot_be_reported_as_success(self):
        for agents in ([], ['plugin-fixture'], 'workbuddy', [None]):
            with self.assertRaises(ValueError):
                backup.export(agents=agents)
        empty = WorkBuddyAdapter(home=str(self.root / 'empty'))
        with patch.dict(registry._CACHE, {'workbuddy': empty}, clear=True):
            result = backup.export(agents=['workbuddy'])
            self.assertTrue(result['empty'])
            self.assertFalse(result['ok'])
        package = self.export()
        for options in ({'projects': []}, {'conflict': 'overwrite'}, {'unknown': True}):
            with self.assertRaises(ValueError):
                backup.plan(package, options)

    def test_backup_secret_scan_markdown_redaction_and_list_backups(self):
        from relay import ir
        secret = 'ghp_' + 'A1' * 18
        conv = ir.Conversation(turns=[ir.Turn(ir.USER, [ir.Block.text_block('token=' + secret)])])
        self.sources['workbuddy'].write(conv, cwd=str(self.project), session_id='secret-id')
        native_result = backup.export('sessions', ['workbuddy'], redact_secrets=True)
        self.assertGreaterEqual(native_result['findings']['total'], 1)
        self.assertEqual(native_result['findings']['unscanned'], 0)
        _, native_files = archive.read_package(native_result['path'], backup.KIND)
        self.assertTrue(any(secret.encode('utf-8') in data for data, _ in native_files.values()))
        self.assertGreaterEqual(backup.inspect(native_result['path'])['health']['findings']['total'], 1)
        md_result = backup.export('markdown', ['workbuddy'], redact_secrets=True)
        self.assertEqual(md_result['findings']['total'], 0)
        _, md_files = archive.read_package(md_result['path'], backup.READING_KIND)
        self.assertTrue(any(b'[REDACTED:github-token]' in data for data, _ in md_files.values()))
        self.assertFalse(any(secret.encode('utf-8') in data for data, _ in md_files.values()))
        with patch.object(session_store, 'collect_session', return_value=(
            None, {'kind': session_store.KIND, 'agent': 'workbuddy', 'session': {'id': 'z', 'cwd': str(self.project)}},
            {'session.jsonl.zstd': (b'not-zstd', False)}
        )):
            unscanned_res = backup.export('sessions', ['workbuddy'])
        self.assertGreaterEqual(unscanned_res['findings']['unscanned'], 1)
        listed = backup.list_backups()
        self.assertEqual(len(listed), 3)
        self.assertEqual({row['mode'] for row in listed}, {'sessions', 'markdown'})

    def test_backup_zstd_secret_scan_covers_multiframe_truncated_and_oversized_limits(self):
        try:
            import zstandard as zstd
        except ImportError:
            self.skipTest('zstandard not installed')
        secret = 'ghp_' + 'B2' * 18
        cctx = zstd.ZstdCompressor()
        multi = cctx.compress(b'line 1\n') + cctx.compress(('token=' + secret + '\n').encode('utf-8'))
        with patch.object(session_store, 'collect_session', return_value=(
            None, {'kind': session_store.KIND, 'agent': 'workbuddy', 'session': {'id': 'z1', 'cwd': str(self.project)}},
            {'session.jsonl.zstd': (multi, False)}
        )):
            res = backup.export('sessions', ['workbuddy'])
        self.assertGreaterEqual(res['findings']['total'], 1)
        self.assertEqual(res['findings']['unscanned'], 0)
        truncated = multi[:-5]
        with patch.object(session_store, 'collect_session', return_value=(
            None, {'kind': session_store.KIND, 'agent': 'workbuddy', 'session': {'id': 'z2', 'cwd': str(self.project)}},
            {'session.jsonl.zstd': (truncated, False)}
        )):
            trunc_res = backup.export('sessions', ['workbuddy'])
        self.assertEqual(trunc_res['findings']['unscanned'], 1)
        bomb = cctx.compress(b'A' * 4096)
        with patch.object(archive, 'MAX_FILE', 1024), patch.object(session_store, 'collect_session', return_value=(
            None, {'kind': session_store.KIND, 'agent': 'workbuddy', 'session': {'id': 'z3', 'cwd': str(self.project)}},
            {'session.jsonl.zstd': (bomb, False)}
        )):
            bomb_res = backup.export('sessions', ['workbuddy'])
        self.assertEqual(bomb_res['findings']['unscanned'], 1)
