"""Synthetic Grok Build session fixtures only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from relay.adapters.grok import GrokAdapter


class GrokTests(unittest.TestCase):
    def test_prompt_overrides_hidden_origins_and_skill_bodies_follow_display_history(self):
        from relay.adapters.grok import read_log

        def user(body, info=None, meta=None, origin=''):
            content = {'type': 'text', 'text': body, '_meta': info or {}}
            return {'params': {'_meta': {'promptId': origin}, 'update': {
                'sessionUpdate': 'user_message_chunk', 'content': content, '_meta': meta or {}}}}

        command = '<command-name>implement</command-name>\n<command-args>fix checkout</command-args>'
        events = [
            user('PRIVATE', {'displayText': 'Visible'}),
            user('PRIVATE', {'displayText': ''}),
            user('PRIVATE', {'combinedDisplayTexts': ['First', '', None, 'Next']}),
            user('PRIVATE', meta={'hideFromScrollback': True}),
            user(command), user('PRIVATE skill body'),
            user(command, {'displayText': '/custom'}), user('PRIVATE skill body'),
            user('# /loop -- PRIVATE\r\n## Input\r\n5m deploy'),
            user('<system-reminder>PRIVATE</system-reminder>'),
            user('<system-reminder>scheduled task execution PRIVATE</system-reminder>\ncheck deploy'),
            user('<monitor-event name="test">PRIVATE</monitor-event>'),
            user('1 monitor events from PRIVATE (use test)'),
            user('PRIVATE', origin='task-completed-1'),
            user('PRIVATE', origin='notifications-2'),
            user('Real follow-up', origin='parent-message-3'),
        ]
        turns = read_log('\n'.join(map(json.dumps, events)).encode(), True)
        self.assertEqual([t.text() for t in turns], ['Visible', 'First', 'Next', '/implement fix checkout',
                          '/custom', '/loop 5m deploy', 'check deploy', 'Real follow-up'])
        self.assertFalse(read_log(json.dumps(events[1]).encode(), True))

    def test_rewind_counts_wire_prompts_before_hiding_and_expanding_display_segments(self):
        from relay.adapters.grok import read_log
        events = []
        for index, hidden in enumerate((False, True, False)):
            events.append({'update': {'sessionUpdate': 'user_message_chunk',
                'content': {'type': 'text', 'text': 'PRIVATE', '_meta': {
                    'combinedDisplayTexts': ['A', 'B'] if index == 0 else []}},
                '_meta': {'promptIndex': index, 'hideFromScrollback': hidden}}})
        events.append({'method': '_x.ai/session/update', 'update': {
            'sessionUpdate': 'rewind_marker', 'target_prompt_index': 2}})
        turns = read_log('\n'.join(map(json.dumps, events)).encode(), True)
        self.assertEqual([turn.text() for turn in turns], ['A', 'B'])

    def write_session(self, root, sid="fixture-session"):
        directory = Path(root) / "sessions" / "C--fixture-project" / sid
        directory.mkdir(parents=True)
        (directory / "summary.json").write_text(json.dumps({
            "info": {"cwd": "C:/fixture/project", "current_model_id": "grok-test"},
            "session_summary": "Fallback title",
            "generated_title": "Grok fixture",
            "created_at": "2026-12-31T10:00:00Z",
            "updated_at": "2026-12-31T10:05:00Z",
            "num_chat_messages": 4,
        }), encoding="utf-8")
        items = [
            {"type": "user", "content": [{"type": "text", "text": "Inspect the release plan."}]},
            {"type": "assistant", "content": "I will inspect the release artifacts.", "model_id": "grok-test",
             "tool_calls": [{"id": "call-1", "name": "shell", "arguments": "{\"cmd\":\"pwd\"}"}]},
            {"type": "tool_result", "tool_call_id": "call-1", "content": "C:/fixture/project"},
            {"type": "assistant", "content": "The release is ready."},
        ]
        (directory / "chat_history.jsonl").write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")
        return directory

    def test_chat_history_discovery_and_ir(self):
        with tempfile.TemporaryDirectory() as root:
            self.write_session(root)
            adapter = GrokAdapter(home=root)
            rows = list(adapter.discover())
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].title, "Grok fixture")
            self.assertEqual(rows[0].turns, 4)
            conversation = adapter.read(rows[0].id)
            self.assertEqual(conversation.source, "grok")
            self.assertIn("Inspect the release plan", conversation.first_user_text())
            self.assertEqual(conversation.stats()["tool_call"], 1)
            self.assertEqual(conversation.stats()["tool_result"], 1)

    def test_untitled_native_and_restored_snapshots_keep_id_out_of_conversion(self):
        from relay import conversion
        from relay.adapters.context import encode_context, decode_context
        with tempfile.TemporaryDirectory() as root:
            sid = 'PRIVATE_NATIVE_ID'
            directory = self.write_session(root, sid)
            (directory / 'summary.json').write_text('{"info":{}}', encoding='utf-8')
            native = GrokAdapter(home=root, restored_home=Path(root) / 'imports').read(sid)
            self.assertEqual(native.title, sid)
            saved = json.loads(encode_context(native))
            saved['id'] = 'restored'
            restored = decode_context(json.dumps(saved).encode(), 'grok')
            for source in (native, restored):
                self.assertEqual(conversion.choices([source])[0]['title'], '')
                for target in conversion.TARGETS:
                    self.assertNotIn(sid, conversion.render([source], target))

    def test_counts_fall_back_to_summary_or_stay_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.write_session(root) / 'summary.json'
            adapter = GrokAdapter(home=root)
            for counts, expected in [({'num_messages': 3}, 3), ({'num_chat_messages': 0, 'num_messages': 3}, 3),
                                     ({'num_chat_messages': True}, None), ({}, None)]:
                path.write_text(json.dumps(dict(counts, info={})), encoding='utf-8')
                self.assertEqual(next(adapter.discover()).turns, expected)

    def test_updates_fallback_filters_rewound_branch(self):
        with tempfile.TemporaryDirectory() as root:
            directory = self.write_session(root)
            (directory / "chat_history.jsonl").unlink()
            lines = [
                {"method": "session/update", "params": {"update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "old"}, "_meta": {"promptIndex": 0}}}},
                {"method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "old answer"}}}},
                {"method": "_x.ai/session/update", "params": {"update": {"sessionUpdate": "rewind_marker", "target_prompt_index": 0}}},
                {"method": "session/update", "params": {"update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "new"}, "_meta": {"promptIndex": 0}}}},
            ]
            (directory / "updates.jsonl").write_text("\n".join(json.dumps(i) for i in lines), encoding="utf-8")
            conversation = GrokAdapter(home=root).read("fixture-session")
            text = "\n".join(turn.text() for turn in conversation.turns)
            self.assertIn("new", text)
            self.assertNotIn("old answer", text)


    def test_updates_win_over_stale_cache_and_fragment_boundaries_survive(self):
        with tempfile.TemporaryDirectory() as root:
            directory = self.write_session(root)
            rows = []
            for index, body in [(0, 'first'), (1, 'gone')]:
                rows.append({'method': 'session/update', 'params': {'update': {'sessionUpdate': 'user_message_chunk',
                    'content': {'type': 'text', 'text': body}, '_meta': {'promptIndex': index}}}})
            rows.append({'method': '_x.ai/session/update', 'params': {'update': {
                'sessionUpdate': 'rewind_marker', 'target_prompt_index': 1}}})
            for tag, body in [('agent_message_chunk', 'an'), ('agent_message_chunk', 'swer'),
                              ('agent_thought_chunk', 'private')]:
                rows.append({'method': 'session/update', 'params': {'update': {'sessionUpdate': tag,
                    'content': {'type': 'text', 'text': body}}}})
            replay = directory / 'updates.jsonl'
            replay.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
            adapter = GrokAdapter(home=root)
            doc = adapter.read(directory.name)
            self.assertEqual([turn.text() for turn in doc.turns], ['first', 'answer', 'private'])
            self.assertEqual(doc.stats()['thinking'], 1)
            self.assertFalse(adapter.info()['can_write'])
            replay.write_text('{broken', encoding='utf-8')
            with self.assertRaises(ValueError):
                adapter.read(directory.name)

    def test_unknown_generation_and_duplicate_native_ids_fail_closed(self):
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            (folder / 'summary.json').write_text('{"info":{},"chat_format_version":22}', encoding='utf-8')
            adapter = GrokAdapter(home=root)
            self.assertFalse(next(adapter.discover()).readable)
            import shutil
            shutil.copytree(folder, folder.parents[1] / 'other' / folder.name)
            self.assertFalse(any(row.readable for row in adapter.discover()))

    def test_hidden_sessions_and_display_text_never_expose_context(self):
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            adapter = GrokAdapter(home=root, restored_home=Path(root) / 'relay')
            summary = folder / 'summary.json'
            doc = json.loads(summary.read_text())
            rows = [{'sessionUpdate': 'user_message_chunk', 'content': {'type': 'text', 'text': value}}
                    for value in ('<fork-context>internal', '</fork-context> visible', '<resume-context>info</resume-context>')]
            rows.append({'sessionUpdate': 'user_message_chunk', '_meta': {'interjection': True},
                         'content': {'type': 'text', 'text': 'framed', 'displayText': 'typed'}})
            (folder / 'updates.jsonl').write_text('\n'.join(json.dumps({'update': row}) for row in rows))
            self.assertEqual([t.text() for t in adapter.read(folder.name).turns], ['visible', 'typed'])
            for fields in ({'hidden': True}, {'session_kind': 'subagent-review'}):
                summary.write_text(json.dumps(dict(doc, **fields)))
                self.assertEqual(list(adapter.discover()), [])
                with self.assertRaises(ValueError):
                    adapter.read(folder.name)
            summary.write_text(json.dumps(dict(doc, hidden=False, session_kind='subagent-review')))
            self.assertTrue(next(adapter.discover()).readable)

    def test_interjection_meta_and_cached_model_frame_keep_only_the_displayed_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            source = GrokAdapter(home=root, restored_home=Path(root) / 'relay')
            frame = 'Internal instruction\n<user_query>Correction</user_query>\nContinue.\n<skill_information>PRIVATE</skill_information>'
            rows = [{'sessionUpdate': 'user_message_chunk', 'content': {'type': 'text', 'text': frame,
                     '_meta': {'displayText': 'Correction'}}, '_meta': {'interjection': True}},
                    {'sessionUpdate': 'user_message_chunk', 'content': 'Next prompt'}]
            replay = folder / 'updates.jsonl'
            replay.write_text('\n'.join(json.dumps({'update': row}) for row in rows))
            self.assertEqual([t.text() for t in source.read(folder.name).turns], ['Correction', 'Next prompt'])
            replay.unlink()
            cache = folder / 'chat_history.jsonl'
            cache.write_text('\n'.join(map(json.dumps, [
                {'type': 'user', 'prompt_index': 0, 'content': '<user_info>PRIVATE</user_info><user_query>Ask</user_query>'},
                {'type': 'user', 'synthetic_reason': 'interjection', 'content': frame},
                {'type': 'user', 'content': 'Follow up<skill_information>PRIVATE</skill_information>'}])))
            self.assertEqual([t.text() for t in source.read(folder.name).turns], ['Ask', 'Correction', 'Follow up'])

    def test_cache_filters_nested_instructions_before_selecting_the_user_question(self):
        from relay.adapters.grok import read_log
        rows = [
            {'type': 'user', 'content': '<user_info><user_query>PRIVATE</user_query></user_info>instructions'},
            {'type': 'user', 'prompt_index': 0, 'content':
                '<skill_information><user_query>PRIVATE</user_query></skill_information><user_query>Ask</user_query>'},
            {'type': 'user', 'content': 'How to escape <user_query> tags?'}]
        turns = read_log('\n'.join(map(json.dumps, rows)).encode(), False)
        self.assertEqual([t.text() for t in turns], ['Ask', 'How to escape <user_query> tags?'])

    def test_cached_commands_and_legacy_reasoning_use_distinct_visible_fields(self):
        from relay import conversion
        from relay.adapters.grok import read_log
        reason = {'type': 'reasoning', 'summary': [{'type': 'summary_text', 'text': 'step1'}],
                  'content': [{'type': 'reasoning_text', 'text': 'step2'}], 'encrypted_content': 'PRIVATE'}
        rows = [
            {'type': 'user', 'content': [{'type': 'text', 'text': '<command-name>run</command-name>'},
                                        {'type': 'text', 'text': 'PRIVATE skill'}]},
            {'type': 'assistant', 'content': 'done', 'raw_output': [reason, {'type': 'message', 'text': 'PRIVATE'}],
             'reasoning': {'text': 'PRIVATE duplicate'}},
            {'type': 'user', 'content': '<system-reminder>PRIVATE</system-reminder>'},
            {'type': 'user', 'content': '# /loop -- PRIVATE\n## Input\ncheck'},
            {'type': 'assistant', 'content': 'ok', 'reasoning': {'text': 'step3', 'encrypted': 'PRIVATE'}},
            {'role': 'assistant', 'content': 'ok', 'reasoning_content': 'step4'},
            dict(reason, summary='step5', content=None),
            {'type': 'user', 'content': '<monitor-event>PRIVATE</monitor-event>'}]
        turns = read_log('\n'.join(map(json.dumps, rows)).encode(), False)
        self.assertEqual([t.text() for t in turns], ['/run', 'step1\nstep2\ndone', '/loop check',
                                                     'step3\nok', 'step4\nok', 'step5'])
        from relay import ir
        conversations = [ir.Conversation(turns=turns)]
        for target in conversion.TARGETS:
            self.assertNotIn('step', conversion.render(conversations, target))
            visible = conversion.render(conversations, target, include_thinking=True)
            self.assertNotIn('PRIVATE', visible)
            self.assertEqual('step5' in visible, target not in conversion.SESSION_TARGETS)

    def test_hidden_wrappers_cannot_fall_back_to_private_tools_or_plain_answers(self):
        from relay import conversion, ir
        from relay.adapters.grok import read_log
        hidden = {'is_visually_hidden_from_conversation': True}
        cached = [
            {'type': 'user', 'content': 'visible'},
            {'type': 'assistant', 'channel': 'analysis', 'content': 'opt-in'},
            {'type': 'assistant', 'content': 'answer', 'reasoning': {'text': 'PRIVATE', **hidden},
             'tool_calls': [{'id': 'a', 'function': {'arguments': 'PRIVATE', 'name': 'tool', **hidden}}]}]
        updates = [
            {'update': {'sessionUpdate': 'user_message_chunk', 'content': 'visible'}},
            {'update': {'sessionUpdate': 'agent_message_chunk', 'content': 'opt-in'}, 'channel': 'analysis'},
            {'update': {'sessionUpdate': 'agent_message_chunk', 'content': 'PRIVATE', **hidden}},
            {'update': {'sessionUpdate': 'tool_call', 'toolCallId': 't', 'title': 'example'}},
            {'update': {'sessionUpdate': 'tool_call_update', 'toolCallId': 't', 'status': 'completed',
                        'content': [{'text': 'PRIVATE', **hidden}], 'rawOutput': 'PRIVATE raw response'}}]
        for rows, replay in [(cached, False), (updates, True)]:
            turns = read_log('\n'.join(map(json.dumps, rows)).encode(), replay)
            conv = ir.Conversation(turns=turns)
            self.assertNotIn('PRIVATE', str(conv.to_dict()))
            self.assertNotIn('opt-in', conversion.render([conv]))
            self.assertIn('opt-in', conversion.render([conv], include_thinking=True))

    def test_tool_output_uses_display_text_and_only_one_completion(self):
        from relay.adapters.grok import read_log
        events = [{'sessionUpdate': 'tool_call', 'title': 'Read'},
                  {'status': 'in_progress', 'rawInput': {'page': 2}},
                  {'status': 'completed', 'content': [{'type': 'content',
                    'content': {'type': 'text', 'text': 'visible'}}], 'rawOutput': {'raw': 'private'}},
                  {'status': 'completed', 'rawOutput': 'duplicate'}]
        rows = [json.dumps({'update': {'sessionUpdate': 'tool_call_update', 'toolCallId': 'c', **ev}}) for ev in events]
        call, result = read_log('\n'.join(rows).encode(), True)
        self.assertEqual(json.loads(call.blocks[0].arguments), {'page': 2})
        self.assertEqual(result.blocks[0].output, 'visible')

    def test_new_duplicate_cannot_bypass_cached_resolution(self):
        import shutil
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            adapter = GrokAdapter(home=root, restored_home=Path(root) / 'relay')
            self.assertTrue(next(adapter.discover()).readable)
            shutil.copytree(folder, folder.parents[1] / 'moved' / folder.name)
            with self.assertRaises(ValueError):
                adapter.read(folder.name)

    def test_split_tool_json_is_reassembled_before_filtering_private_fields(self):
        from relay import conversion
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            events = [{'sessionUpdate': 'user_message_chunk', 'content': {'type': 'text', 'text': 'Inspect'}},
                      {'sessionUpdate': 'tool_call', 'title': 'Read', 'toolCallId': 'a'},
                      {'sessionUpdate': 'tool_call_update', 'toolCallId': 'a', 'status': 'completed',
                       'content': [{'type': 'content', 'content': {'type': 'text', 'text': part}}
                                   for part in ('{"value":"one', 'two","thoughtSignature":"PRIVATE"}')]}]
            (folder / 'updates.jsonl').write_text(
                '\n'.join(json.dumps({'update': event}) for event in events), encoding='utf-8')
            conv = GrokAdapter(home=root).read(folder.name)
            self.assertEqual(json.loads(conv.turns[-1].blocks[-1].output), {'value': 'onetwo'})
            for target in conversion.TARGETS:
                self.assertNotIn('PRIVATE', conversion.render([conv], target, include_thinking=True))

    def test_tool_patches_and_legacy_session_prefix(self):
        from relay.adapters.grok import read_log
        chat = [{'type': 'user', 'content': '<user_info>PRIVATE</user_info>rules'},
                {'type': 'user', 'content': [
                    {'type': 'text', 'text': 'hello <fork-context>private'},
                    {'type': 'image'}, {'type': 'text', 'text': 'hiddenTail</fork-context> public'}]}]
        self.assertEqual([t.text() for t in read_log('\n'.join(map(json.dumps, chat)).encode(), False)],
                         ['hello \npublic'])
        events = [{'sessionUpdate': 'tool_call', 'title': 'init'},
                  {'title': 'read', 'rawInput': 'correct', 'content': [{'type': 'content',
                    'content': {'type': 'text', 'text': 'result'}}]},
                  {'status': 'in_progress', 'rawInput': 'ignore'}, {'status': 'completed'}]
        rows = [json.dumps({'update': {'sessionUpdate': 'tool_call_update', 'toolCallId': 'id', **ev}}) for ev in events]
        call, result = read_log('\n'.join(rows).encode(), True)
        self.assertEqual((call.blocks[0].name, call.blocks[0].arguments), ('read', 'correct'))
        self.assertEqual(result.blocks[0].output, 'result')

    def test_empty_rewind_removes_index_but_malformed_logs_preserve_cache(self):
        from relay import corpus, registry
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            folder = self.write_session(root)
            replay = folder / 'updates.jsonl'
            prompt = json.dumps({'update': {'sessionUpdate': 'user_message_chunk', 'content': 'replayprompt'}})
            marker = json.dumps({'method': '_x.ai/session/update', 'update': {
                'sessionUpdate': 'rewind_marker', 'target_prompt_index': 0}})
            store = corpus.Corpus(Path(root) / 'index')
            source = GrokAdapter(home=root, restored_home=Path(root) / 'imports')
            with patch.object(registry, 'get', return_value=source):
                replay.write_text(prompt)
                self.assertTrue(store.update(sources=['grok'], packages=False)['ok'])
                self.assertTrue(store.search('replayprompt')['results'])
                replay.write_text('{malformed')
                self.assertFalse(store.update(sources=['grok'], packages=False)['ok'])
                self.assertTrue(store.search('replayprompt')['results'])
                replay.write_text(prompt + '\n' + marker)
                result = store.update(sources=['grok'], packages=False)
                self.assertTrue(result['ok'], result)
                self.assertFalse(store.search('replayprompt')['results'])
                self.assertEqual(store.status()['documents'], 0)
                replay.write_text(prompt)
                with patch.object(source, '_logs', wraps=source._logs) as scans:
                    self.assertTrue(store.update(sources=['grok'], packages=False)['ok'])
                    self.assertEqual(scans.call_count, 1)
                broken = self.write_session(root, 'broken')
                (broken / 'summary.json').write_text('{invalid')
                (folder / 'summary.json').write_text('{"info":{},"hidden":true}')
                self.assertFalse(store.update(sources=['grok'], packages=False)['ok'])
                self.assertFalse(store.search('replayprompt')['results'])

    def test_grok_store_restores_to_portable_imports_only(self):
        from relay import registry, session_store, preview, oplog
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            native = Path(root) / 'native'
            folder = self.write_session(native)
            imports = Path(root) / 'moved' / 'imports'
            original = GrokAdapter(home=str(native), restored_home=imports)
            target = GrokAdapter(home=str(Path(root) / 'empty'), restored_home=imports)
            with patch.dict(registry._CACHE, {'grok': original}), patch.object(
                    oplog, 'log_path', return_value=Path(root) / 'log.jsonl'):
                result = session_store.store_session('grok', folder.name, root=Path(root) / 'storage')
                (folder / 'summary.json').write_text('{broken')
                self.assertTrue(preview.package(result['path'], '')['blockers'])
                with self.assertRaises(FileExistsError):
                    session_store.restore_session(result['path'], '')
                self.assertFalse(preview.package(result['path'], '', session_id='copy')['blockers'])
                registry._CACHE['grok'] = target
                token = preview.package(result['path'], '')['token']
                session_store.restore_session(result['path'], '', preview_token=token)
                restored = target.read(folder.name)
                self.assertEqual(restored.stats()['tool_result'], 1)
                self.assertEqual(restored.cwd, 'C:/fixture/project')
                self.assertEqual(Path(restored.path).parent, imports)
                self.assertFalse(Path(target.home).exists())


if __name__ == "__main__":
    unittest.main()
