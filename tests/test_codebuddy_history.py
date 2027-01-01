"""CodeBuddy CLI branch markers, IDE manifest resolution and index freshness."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import archive, conversion, corpus, preview
from relay.adapters.codebuddy import CodeBuddyAdapter, _CodeBuddyCliWriter
from relay.adapters.workbuddy import WorkBuddyAdapter
from relay.adapters.workbuddy_ai import WorkBuddyAIAdapter


def message(identity, parent, body, role='user', **flags):
    return dict(id=identity, type='message', parentId=parent, role=role, content=[dict(type='text', text=body)],
                providerData=flags)


class CodeBuddyReplayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / 'client'
        self.source = CodeBuddyAdapter(str(self.home))
        self.path = self.home / 'projects' / 'project' / 'session.jsonl'
        self.path.parent.mkdir(parents=True)
        self.origin = [message('a', None, 'first'), message('b', 'a', 'second', 'assistant'),
                       message('c', 'b', 'discarded'), message('d', 'c', 'previous', 'assistant')]
        env = patch.dict(os.environ, {'RELAY_CODEBUDDY_HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def read(self, rows):
        self.path.write_bytes(b''.join(json.dumps(r).encode() + b'\n' for r in rows))
        listed = next(self.source.discover())
        conv = self.source.read(listed.id)
        self.assertTrue(listed.readable)
        self.assertEqual(len(conv.turns), listed.turns)
        return conv

    def test_cli_directories_match_official_workspace_names_across_platforms(self):
        writer = _CodeBuddyCliWriter(home=str(self.home))
        for cwd, expected in (
                ('/home/alice/Atlas 3.0_测试', 'home-alice-Atlas 3.0_测试'),
                ('/Users/alice/code--samples/-Atlas-', 'Users-alice-code-samples-Atlas'),
                ('C:/Users/Alice/Dev--Space/中文 项目', 'C-Users-Alice-Dev-Space-中文 项目'),
                (r'\\server\share\Dev--Space\中文 项目', 'server-share-Dev-Space-中文 项目'),
                ('/home/' + '中文😀-' * 80, 'home-' + '中文😀-' * 15 + '中文😀' + '-15s3koa')):
            with self.subTest(cwd=cwd):
                self.assertEqual(writer.project_dir_for(cwd), expected)

    def test_workspace_names_do_not_resolve_paths_from_history(self):
        writers = (self.source, WorkBuddyAIAdapter(str(self.home)))
        for writer in writers:
            for cwd, expected in (
                    ('/var/tmp/Atlas--Docs', 'var-tmp-Atlas-Docs'),
                    ('C:/Archived/Atlas--Docs', 'C-Archived-Atlas-Docs'),
                    (r'\\server\share\Atlas--Docs', 'server-share-Atlas-Docs')):
                with self.subTest(writer=writer.name, cwd=cwd), \
                        patch.object(Path, 'resolve', side_effect=AssertionError('resolved history cwd')), \
                        patch.object(os.path, 'realpath', side_effect=AssertionError('resolved history cwd')):
                    self.assertEqual(writer.project_dir_for(cwd), expected)

    def test_cli_import_uses_canonical_project_and_keeps_legacy_directories_readable(self):
        sample = self.read(self.origin)
        project = self.root / 'Atlas--3.0_测试'
        project.mkdir()
        legacy = self.path.read_bytes()
        path = Path(self.source.write(sample, cwd=str(project), session_id='cli-copy'))
        self.assertTrue(path.parent.name.endswith('-Atlas-3.0_测试'))
        self.assertFalse(path.parent.name.startswith('-'))
        self.assertEqual(self.path.read_bytes(), legacy)
        self.assertEqual({r.native_id for r in self.source.discover()}, {'session', 'cli-copy'})
        with self.assertRaises(FileExistsError):
            self.source.write(sample, cwd=str(project), session_id='session')
        self.assertEqual(self.path.read_bytes(), legacy)

    def test_shared_replay_respects_system_roles_hidden_context_and_snapshot_collisions(self):
        for cls in (WorkBuddyAdapter, WorkBuddyAIAdapter, CodeBuddyAdapter):
            with self.subTest(cls=cls):
                self.source = cls(str(self.home))
                rows = self.origin + [dict(type='file-history-snapshot', id='a'),
                                      dict(type='resend-fork-notice', id='n', parentId='b')]
                self.assertEqual([t.text() for t in self.read(rows).turns], ['first', 'second'])
                for role in ('developer', 'system', 'current-context', 'user-context'):
                    conv = self.read(self.origin + [message('x', 'd', 'INTERNAL', role)])
                    for target in conversion.SESSION_TARGETS:
                        self.assertNotIn('INTERNAL', conversion.render([conv], target))
                nested = {'type': 'message', 'message': {'role': 'assistant', 'content': 'reply'}}
                self.assertEqual(self.read([nested]).turns[0].role, 'assistant')
                clear = message('clear-id', 'd', 'divider', 'system', isSessionSeparator=True)
                self.assertEqual(self.read(self.origin + [clear, message('e', 'clear-id', 'fresh')]).title, 'fresh')

    def test_written_and_legacy_linear_transcripts_rewind_to_the_full_prefix(self):
        sample = self.read(self.origin)
        for cls in (WorkBuddyAdapter, WorkBuddyAIAdapter, CodeBuddyAdapter):
            with self.subTest(cls=cls):
                target = cls(str(self.root / cls.name))
                path = Path(target.write(sample, cwd=str(self.home)))
                rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                items = [row for row in rows if row['type'] == 'message']
                self.assertEqual(items[1]['parentId'], items[0]['id'])
                rows.append(dict(type='resend-fork-notice', parentId=items[1]['id']))
                for legacy in (False, True):
                    if legacy:
                        for row in items:
                            row.pop('parentId', None)
                    path.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
                    conv = target.read(next(target.discover()).id)
                    self.assertEqual([t.text() for t in conv.turns], ['first', 'second'])

    def test_rewind_followed_by_metadata_and_resend(self):
        rows = self.origin + [dict(type='resend-fork-notice', id='x', parentId='b'),
                              dict(type='file-history-snapshot', id='meta')]
        self.assertEqual([t.text() for t in self.read(rows).turns], ['first', 'second'])
        rows += [message('e', 'b', 'edited'), message('f', 'e', 'latest', 'assistant')]
        self.assertEqual([t.text() for t in self.read(rows).turns], ['first', 'second', 'edited', 'latest'])
        rows.append(dict(type='resend-fork-notice', id='y'))
        self.assertTrue(self.read(rows).meta['history_cleared'])
        rows += [message('g', None, 'new root')]
        self.assertEqual([t.text() for t in self.read(rows).turns], ['new root'])

    def test_legacy_linear_prefix_survives_resends_and_repeated_forks(self):
        prefix = [{k: v for k, v in row.items() if k != 'parentId'} for row in self.origin]
        marker = dict(type='resend-fork-notice', id='n', parentId='b')
        for cls in (WorkBuddyAdapter, WorkBuddyAIAdapter, CodeBuddyAdapter):
            self.source = cls(str(self.home))
            for parent in ('b', 'n'):
                with self.subTest(cls=cls, parent=parent):
                    rows = prefix + [marker, message('e', parent, 'edited')]
                    self.assertEqual([t.text() for t in self.read(rows).turns], ['first', 'second', 'edited'])
                    rows.append(dict(type='resend-fork-notice', id='again', parentId='b'))
                    self.assertEqual([t.text() for t in self.read(rows).turns], ['first', 'second'])
            # Once a journal has real parent links, an unlinked item starts a new root.
            mixed = prefix[:1] + [self.origin[1], prefix[2], dict(marker, parentId='c')]
            self.assertEqual([t.text() for t in self.read(mixed).turns], ['discarded'])

    def test_filtered_branch_and_split_context_are_excluded_from_titles_and_exports(self):
        title = dict(type='ai-title', aiTitle='SECRET')
        notice = message('filtered', 'b', 'notice', 'assistant', contentFilterNotice=True)
        split = dict(type='message', role='user', content=[
            dict(type='text', text='<system-reminder>SECRET'),
            dict(type='text', text='</system-reminder><user_query>public</user_query>')])
        image = message('image', None, '<image_local_path>C:/SECRET/path.png</image_local_path>')
        for cls in (WorkBuddyAdapter, WorkBuddyAIAdapter, CodeBuddyAdapter):
            self.source = cls(str(self.home))
            for rows, expected in [
                (self.origin + [title, notice], 'first'),
                (self.origin + [dict(type='session-meta', meta={'codebuddy.ai/sessionTitle': [title]}), notice], 'first'),
                ([image, split], 'public'),
            ]:
                with self.subTest(cls=cls, expected=expected):
                    conv = self.read(rows)
                    self.assertEqual(conv.title, expected)
                    self.assertNotIn('SECRET', str(conv.to_dict()))
                    for target in conversion.SESSION_TARGETS:
                        self.assertNotIn('SECRET', conversion.render([conv], target))

    def test_ide_tool_role_never_becomes_assistant_text_or_duplicates_a_status(self):
        session = self.home / 'history' / 'workspace' / 'session'
        messages = session / 'messages'
        messages.mkdir(parents=True)
        (session / 'index.json').write_text('{"messages":[{"id":"q"},{"id":"t"}]}', encoding='utf8')
        (messages / 'q.json').write_text('{"role":"user","message":{"content":"visible"}}', encoding='utf8')
        for content in ('SECRET', [{'type': 'text', 'text': 'SECRET'}],
                        [{'type': 'tool-result', 'toolCallId': 'x', 'content': 'SECRET'}]):
            for extra in ({}, {'toolStatus': {'x': {'result': 'SECRET'}}}):
                with self.subTest(content=content, extra=extra):
                    row = {'role': 'tool', 'message': {'content': content, 'toolCallId': 'x'}, 'extra': extra}
                    (messages / 't.json').write_text(json.dumps(row), encoding='utf8')
                    conv = self.source.read(next(self.source.discover()).id)
                    self.assertEqual(conv.stats()['tool_result'], 1)
                    self.assertEqual(conv.turns[-1].blocks[0].call_id, 'x')
                    self.assertEqual(conv.turns[-1].blocks[0].output, 'SECRET')
                    self.assertEqual(conversion.render([conv], 'markdown').count('SECRET'), 1)
                    for target in conversion.SESSION_TARGETS:
                        self.assertNotIn('SECRET', conversion.render([conv], target))

    def test_ide_ignores_query_examples_inside_hidden_context(self):
        session = self.home / 'history' / 'workspace' / 'session'
        messages = session / 'messages'
        messages.mkdir(parents=True)
        (session / 'index.json').write_text('{"messages":[{"id":"q"}]}', encoding='utf8')
        for tag in ('system-reminder', 'user_info'):
            content = ('Workspace Folder: /project\n<%s>Doc example: <user_query>SECRET</user_query></%s>'
                       '<user_query>visible</user_query>' % (tag, tag))
            row = {'role': 'user', 'message': {'content': content}}
            (messages / 'q.json').write_text(json.dumps(row), encoding='utf8')
            conv = self.source.read(next(self.source.discover()).id)
            self.assertEqual(conv.title, 'visible')
            self.assertEqual(conv.cwd, '/project')
            self.assertEqual(conv.turns[0].text(), 'visible')

    def test_clear_and_content_filter_never_resurrect_old_turns(self):
        for row in [message('s', 'd', 'divider', 'system', isSessionSeparator=True),
                    message('clear-id', 'd', 'divider', 'system'),
                    message('session-separator-id', 'd', 'divider', 'system')]:
            rows = self.origin + [row]
            self.assertTrue(self.read(rows).meta['history_cleared'])
            rows.append(message('fresh', row['id'], 'fresh'))
            self.assertEqual([t.text() for t in self.read(rows).turns], ['fresh'])
        rows = self.origin + [message('filtered', 'b', 'notice', 'assistant', contentFilterNotice=True)]
        self.assertNotIn('discarded', str(self.read(rows).to_dict()))
        for role in ('user-context', 'current-context', 'additional-data'):
            self.assertFalse(self.read(self.origin + [message('hidden', 'd', 'secret', role)]).turns[-1].text() == 'secret')

    def test_no_fork_does_not_deduplicate_raw_shared_ids(self):
        rows = self.origin + [dict(type='function_call', id='d', parentId='d', name='inspect', arguments={})]
        self.assertEqual(self.read(rows).stats()['tool_call'], 1)
        for parent in ('absent', 'd'):
            with self.assertRaises(ValueError):
                self.read(rows + [dict(type='resend-fork-notice', id='marker', parentId=parent)])

    def test_title_precedence_and_missing_timestamps_are_stable(self):
        rows = self.origin + [dict(type='topic', topic='Topic'), dict(type='ai-title', aiTitle='(No content)')]
        self.assertEqual(self.read(rows).title, 'Topic')
        rows.append(dict(type='ai-title', aiTitle='Generated'))
        self.assertEqual(self.read(rows).title, 'Generated')
        rows += [dict(type='custom-title', customTitle='Recent', timestamp=100),
                 {'type': 'session-meta', 'meta': {'codebuddy.ai/sessionTitle': [
                     dict(type='custom-title', customTitle='Old', timestamp=10)]}}]
        self.assertEqual(self.read(rows).title, 'Recent')
        with patch('relay.paths.now_ms', side_effect=AssertionError('source has no timestamps')):
            for adapter in (self.source, WorkBuddyAdapter(str(self.home))):
                row = next(adapter.discover())
                conv = adapter.read(row.id)
                self.assertTrue(all(t.ts is None for t in conv.turns))
                self.assertEqual(preview.fingerprint(conv.to_dict()), preview.fingerprint(adapter.read(row.id).to_dict()))

    def test_ignore_subagent_files_and_reject_broken_lines(self):
        self.read(self.origin)
        sub = self.path.parent / 'session' / 'subagents' / 'log.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_bytes(self.path.read_bytes())
        self.assertEqual(len(list(self.source.discover())), 1)
        with self.path.open('ab') as f:
            f.write(b'{"type":"resend-fork-notice"')
        self.assertFalse(next(self.source.discover()).readable)

    def test_index_by_manifest_and_rewind_clear_remove_previously_indexed_history(self):
        self.read(self.origin)
        session = self.home / 'history' / 'ws' / 's'
        messages = session / 'messages'
        messages.mkdir(parents=True)
        (session / 'index.json').write_text('{"messages":[{"id":"q"}]}', encoding='utf8')
        path = messages / 'q.json'
        path.write_text('{"role":"user","message":{"content":"manifestbody"}}', encoding='utf8')
        db = corpus.Corpus(self.root / 'index')
        first = db.update(sources=['codebuddy'], packages=False)
        self.assertEqual(first['indexed'], 2, first)
        self.assertTrue(db.search('manifestbody')['results'])
        self.assertTrue(db.search('discarded')['results'])
        path.write_text('{"role":"user","message":{"content":"revised"}}', encoding='utf8')
        self.read(self.origin + [dict(type='resend-fork-notice', id='x')])
        update = db.update(sources=['codebuddy'], packages=False)
        self.assertTrue(update['ok'], update)
        self.assertFalse(db.search('discarded')['results'])
        self.assertFalse(db.search('manifestbody')['results'])
        self.assertTrue(db.search('revised')['results'])
        original = archive.is_link
        with patch.object(archive, 'is_link', side_effect=lambda p: Path(p) == messages or original(p)):
            row = next(r for r in self.source.discover() if r.id.startswith('ide:'))
            self.assertFalse(row.readable)
            with self.assertRaises(ValueError):
                self.source.read(row.id)

    def test_same_length_rewind_with_preserved_mtime_updates_index_and_cached_title(self):
        rows = [message('u', None, 'question'), message('a', 'u', 'removedanswer', 'assistant'),
                message('b', 'u', 'updatedanswer', 'assistant')]
        for cls in (WorkBuddyAdapter, WorkBuddyAIAdapter, CodeBuddyAdapter):
            adapter = cls(str(self.home))
            db = corpus.Corpus(self.root / ('index-' + adapter.name))
            with self.subTest(agent=adapter.name), patch('relay.registry.get', return_value=adapter):
                def write(parent, rows=rows):
                    data = rows + [dict(type='resend-fork-notice', parentId=parent)]
                    self.path.write_bytes(b''.join(json.dumps(row).encode() + b'\n' for row in data))
                write('a')
                stamp = self.path.stat()
                self.assertTrue(db.update(sources=[adapter.name], packages=False)['ok'])
                self.assertTrue(db.search('removedanswer')['results'])
                write('b')
                os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(stamp.st_size, self.path.stat().st_size)
                self.assertEqual(db.update(sources=[adapter.name], packages=False)['indexed'], 1)
                self.assertFalse(db.search('removedanswer')['results'])
                self.assertTrue(db.search('updatedanswer')['results'])
                self.path.write_bytes(self.path.read_bytes().replace(b'question', b'newtitle'))
                os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(next(adapter.discover()).title, 'newtitle')


if __name__ == '__main__':
    unittest.main()
