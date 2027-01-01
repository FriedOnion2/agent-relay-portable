"""Only synthetic exports. Reading a file must never touch a client profile."""
import json
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import conversion, ir


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8')


def chat_node(parent, role, value, **extra):
    return {'parent': parent, 'message': {'author': {'role': role}, 'content': {'parts': [value]}, **extra}}


class ConversionTests(unittest.TestCase):
    def test_cli_preview_selection_and_language(self):
        import cli
        import io
        from contextlib import redirect_stdout, redirect_stderr
        with tempfile.TemporaryDirectory() as root, patch.object(cli, 'LANG', 'en'):
            src = Path(root) / 'chat.json'
            out = Path(root) / 'read.md'
            src.write_bytes(encode([{'title': name, 'messages': [{'role': 'user', 'content': name + ' body'}]}
                                    for name in ('first', 'second')]))
            cmd = ['--lang', 'en', 'convert-file', str(src), '-o', str(out)]
            with redirect_stdout(io.StringIO()) as log:
                self.assertEqual(cli.main(cmd + ['--preview']), 0)
                self.assertEqual(json.loads(log.getvalue())['count'], 2)
                self.assertFalse(out.exists())
                self.assertEqual(cli.main(cmd + ['--number', '2']), 0)
            content = out.read_text(encoding='utf-8')
            self.assertNotIn('first body', content)
            self.assertIn('second body', content)
            self.assertIn('User', content)
            with redirect_stderr(io.StringIO()) as error:
                self.assertEqual(cli.main(cmd), 1)
                self.assertIn('already exists', error.getvalue())

    def test_cli_local_session_supports_every_file_target_without_rewriting_the_source(self):
        import cli
        import io
        from contextlib import redirect_stdout, redirect_stderr
        from relay import registry
        from relay.adapters.grok import GrokAdapter
        with tempfile.TemporaryDirectory() as folder, patch.object(cli, 'LANG', 'en'):
            root = Path(folder)
            session = root / 'sessions' / 'project' / 'native-marker'
            session.mkdir(parents=True)
            (session / 'summary.json').write_text('{"info":{"id":"native-marker"}}', encoding='utf-8')
            events = [('user_message_chunk', 'Review'), ('agent_thought_chunk', 'private-thought'),
                      ('agent_message_chunk', 'Done, token=Abcdefghijklmnop')]
            source = session / 'updates.jsonl'
            raw = b'\n'.join(encode({'update': {'sessionUpdate': tag, 'content': value}}) for tag, value in events)
            source.write_bytes(raw)
            adapter = GrokAdapter(home=str(root), restored_home=root / 'imports')
            with patch.dict(registry._CACHE, {'grok': adapter}):
                for target in conversion.TARGETS:
                    out = root / (target + '.' + conversion.SUFFIX[target])
                    cmd = ['--lang', 'en', 'convert-session', 'grok', session.name, '--to', target,
                           '--redact-secrets', '-o', str(out)]
                    with self.subTest(target=target), redirect_stdout(io.StringIO()) as log:
                        self.assertEqual(cli.main(cmd + ['--preview']), 0)
                        self.assertFalse(out.exists())
                        report = json.loads(log.getvalue())
                        self.assertEqual(report['items'], [{'source': 'grok', 'turns': 3, 'title': ''}])
                        self.assertEqual(report['omitted']['thinking'], 1)
                        self.assertEqual(cli.main(cmd), 0)
                        body = out.read_text(encoding='utf-8')
                        for marker in ('native-marker', 'private-thought', 'Abcdefghijklmnop'):
                            self.assertNotIn(marker, body)
                        for word in ('Review', 'Done', 'REDACTED'):
                            self.assertIn(word, body)
                        with redirect_stderr(io.StringIO()):
                            self.assertEqual(cli.main(cmd + ['--include-thinking']), 1)
                        self.assertEqual(body, out.read_text(encoding='utf-8'))
            self.assertEqual(source.read_bytes(), raw)

    def test_chatgpt_follows_only_the_live_branch_and_drops_hidden_context(self):
        source = {'title': 'Atlas', 'conversation_id': 'c1', 'current_node': 'done', 'mapping': {
            'gone': chat_node('start', 'assistant', 'deleted'),
            'done': chat_node('next', 'assistant', 'final', create_time=1),
            'start': chat_node('root', 'user', 'hello', create_time=2),
            'next': chat_node('start', 'assistant', 'hidden', metadata={'is_visually_hidden_from_conversation': True}),
            'root': {'message': None, 'parent': None}}}
        conv = conversion.parse(encode([source]))[0]
        self.assertEqual(conv.title, 'Atlas')
        self.assertEqual([t.text() for t in conv.turns], ['hello', 'final'])
        self.assertTrue(conv.turns[1].ts.startswith('1970-01-01'))
        for parent in ('unknown', 'done'):
            source['mapping']['start']['parent'] = parent
            with self.assertRaises(ValueError):
                conversion.parse(encode(source))
        source.pop('current_node')
        with self.assertRaises(ValueError):
            conversion.parse(encode(source))

    def test_claude_grok_web_and_opencode_both_generations(self):
        inputs = [{'name': 'Claude', 'uuid': 'test-1', 'chat_messages': [
            {'sender': 'human', 'text': 'Hello'}, {'sender': 'assistant', 'text': 'duplicate',
             'content': [{'type': 'thinking', 'thinking': 'private'}, {'type': 'text', 'text': 'yes'}]}]},
            {'conversation': {'title': 'X', 'id': 'test-2'}, 'responses': [
                {'response': {'sender': 'human', 'message': 'Question',
                              'create_time': {'$date': {'$numberLong': '1737381600000'}}}},
                {'response': {'sender': 'assistant', 'message': 'Answer'}}]},
            {'info': {'title': 'OpenCode', 'id': '1'}, 'messages': [
                {'info': {'role': 'user'}, 'parts': [{'type': 'text', 'text': 'legacy'}]},
                {'info': {'role': 'assistant'}, 'parts': [{'type': 'tool', 'tool': 'check', 'callID': 'old',
                    'state': {'input': {'q': 2}, 'status': 'completed', 'output': 'tested'}}]}]},
            {'info': {'title': 'Modern', 'id': '2'}, 'messages': [
                {'type': 'user', 'text': 'modern'}, {'type': 'assistant', 'content': [
                    {'type': 'reasoning', 'text': 'private'}, {'type': 'text', 'text': 'visible'},
                    {'type': 'tool', 'name': 'check', 'id': 'new', 'state': {'input': {}, 'status': 'completed',
                     'content': [{'type': 'text', 'text': 'tested'}], 'metadata': {'secret': 'invisible'}}}]}]}]
        rows = conversion.parse(encode({'conversations': inputs}))
        self.assertEqual([c.source for c in rows], ['claude-export', 'grok-export', 'opencode', 'opencode'])
        self.assertEqual(rows[1].turns[0].ts, '2025-01-20T14:00:00.000Z')
        self.assertEqual(rows[0].stats()['thinking'], 1)
        self.assertNotIn('duplicate', rows[0].turns[1].text())
        for conv in rows[2:]:
            self.assertEqual(conv.stats()['tool_call'], 1)
            self.assertEqual(conv.stats()['tool_result'], 1)
            self.assertEqual(conv.turns[-1].blocks[-1].output, 'tested')
        self.assertNotIn('invisible', conversion.render(rows, 'agentrelay-json'))

    def test_hidden_and_analysis_markers_apply_to_wrappers_messages_and_parts(self):
        hidden = {'is_visually_hidden_from_conversation': True}
        thought = {'channel': 'analysis'}
        cases = [
            {'mapping': {'a': chat_node(None, 'user', 'visible'),
                         'b': chat_node('a', 'assistant', 'invisible-marker', **hidden),
                         'c': dict(chat_node('b', 'assistant', 'invisible-marker'), **hidden),
                         'd': chat_node('c', 'assistant', 'thinking-marker', **thought)}},
            {'sessionId': 'source', 'projectHash': 'p', 'messages': [
                {'type': 'user', 'content': 'visible'},
                {'type': 'gemini', 'metadata': hidden, 'content': 'invisible-marker'},
                {'type': 'gemini', 'content': [{'text': 'invisible-marker', **hidden},
                                               {'text': 'thinking-marker', **thought}]},
                {'type': 'gemini', 'content': 'thinking-marker', **thought}]},
            {'info': {}, 'messages': [
                {'type': 'user', 'text': 'visible'},
                {'type': 'assistant', 'text': 'invisible-marker', **hidden},
                {'info': {'role': 'assistant', **hidden}, 'parts': [{'text': 'invisible-marker'}]},
                {'type': 'assistant', 'content': [{'type': 'text', 'text': 'thinking-marker'}], **thought}]},
            {'turns': [
                {'role': 'user', 'blocks': [{'kind': 'text', 'text': 'visible'}]},
                {'role': 'assistant', 'blocks': [{'kind': 'text', 'text': 'invisible-marker'}], **hidden},
                {'role': 'assistant', 'blocks': [{'kind': 'text', 'text': 'invisible-marker', **hidden},
                                                 {'kind': 'text', 'text': 'thinking-marker', **thought}]},
                {'role': 'assistant', 'blocks': [{'kind': 'text', 'text': 'thinking-marker'}], **thought}]},
        ]
        for data in cases:
            rows = conversion.parse(encode(data))
            with self.subTest(source=rows[0].source):
                for target in conversion.TARGETS:
                    normal = conversion.render(rows, target)
                    self.assertNotIn('invisible-marker', normal)
                    self.assertNotIn('thinking-marker', normal)
                    extended = conversion.render(rows, target, include_thinking=True)
                    self.assertIn('visible', extended)
                    self.assertNotIn('invisible-marker', extended)
                    self.assertEqual('thinking-marker' in extended, target not in conversion.SESSION_TARGETS)

    def test_context_file_and_raw_ir_keep_display_titles_out_of_choices_and_all_outputs(self):
        from relay.adapters.context import encode_context
        from relay.adapters.google import gemini_conversation
        for role in ('user', 'gemini'):
            conv = gemini_conversation(encode({'sessionId': 'native-marker', 'projectHash': 'p', 'messages': [
                {'type': role, 'content': 'visible body'}]}), 'session.json', 'portable-id')
            for raw in (encode_context(conv), encode(conv.to_dict())):
                rows = conversion.parse(raw)
                self.assertEqual(conversion.choices(rows)[0]['title'], '')
                for target in conversion.TARGETS:
                    with self.subTest(target=target, role=role):
                        output = conversion.render(rows, target)
                        self.assertNotIn('native-marker', output)
                        self.assertEqual(output.count('visible body'), 1)

    def test_nested_visibility_survives_provider_wrappers_with_thinking_enabled(self):
        hidden = {'is_visually_hidden_from_conversation': True}
        redacted = {'content_type': 'redacted_thinking'}
        analysis = {'channel': 'analysis'}
        cases = [
            {'mapping': {
                'a': chat_node(None, 'user', 'visible'),
                'b': dict(chat_node('a', 'assistant', 'opt-in'), **analysis),
                'c': {'parent': 'b', 'message': {'author': {'role': 'assistant'},
                      'content': {'content_type': 'thoughts', 'thoughts': [
                          {'content': 'PRIVATE', **hidden}, {'type': 'redacted_thinking', 'summary': 'PRIVATE'}]}}}}},
            {'sessionId': 's', 'projectHash': 'p', 'messages': [
                {'type': 'user', 'content': 'visible'},
                {'type': 'gemini', 'content': [{'text': 'PRIVATE', **redacted}], 'thoughts': [
                    {'description': 'opt-in'}, {'type': 'redacted_thinking', 'description': 'PRIVATE'}]}]},
            {'info': {}, 'messages': [
                {'type': 'user', 'text': 'visible'},
                {'type': 'assistant', 'content': {'ignored': True, 'text': 'PRIVATE'}},
                {'type': 'assistant', 'content': {'synthetic': True, 'text': 'PRIVATE'}},
                {'type': 'shell', 'shellID': 'id', 'command': 'example', 'output': {'output': 'PRIVATE', **hidden}},
                {'type': 'assistant', 'content': {'type': 'reasoning', 'text': 'opt-in'}}]},
            {'messages': [
                {'role': 'user', 'content': 'visible'}, {'role': 'assistant', 'content': 'PRIVATE', **redacted},
                {'role': 'assistant', 'content': 'opt-in', **analysis},
                {'role': 'assistant', 'tool_calls': [
                    {'type': 'function', 'function': {'name': 'example', 'arguments': 'PRIVATE', **flag}}
                    for flag in (hidden, analysis, redacted)]},
                {'role': 'tool', 'tool_call_id': 'id', 'content': [{'text': 'PRIVATE', **redacted}]}]},
            {'responses': [{'sender': 'human', 'message': 'visible'},
                           {'response': {'sender': 'assistant', 'message': 'PRIVATE'}, 'type': 'redacted_thinking'},
                           {'sender': 'assistant', 'message': 'PRIVATE', **redacted},
                           {'sender': 'assistant', 'message': 'opt-in', **analysis}]},
            {'turns': [{'role': 'user', 'blocks': [{'kind': 'text', 'text': 'visible'}]},
                       {'role': 'assistant', 'blocks': [{'kind': 'text', 'text': 'PRIVATE', **redacted},
                                                        {'kind': 'thinking', 'text': 'opt-in'}]}]},
        ]
        for data in cases:
            rows = conversion.parse(encode(data))
            for target in conversion.TARGETS:
                for thinking in (True, False):
                    with self.subTest(source=rows[0].source, target=target, thinking=thinking):
                        output = conversion.render(rows, target, include_thinking=thinking)
                        self.assertIn('visible', output)
                        self.assertNotIn('PRIVATE', output)
                        self.assertEqual('opt-in' in output, thinking and target not in conversion.SESSION_TARGETS)

    def test_generic_messages_with_info_keep_tool_results_instead_of_switching_to_opencode(self):
        record = {'info': {'name': 'archive'}, 'messages': [
            {'role': 'user', 'content': 'keep'},
            {'role': 'tool', 'tool_call_id': 't', 'content': 'result-marker'}]}
        for fmt in ('auto', 'messages'):
            rows = conversion.parse(encode(record), fmt)
            self.assertEqual(rows[0].source, 'messages-json')
            self.assertEqual(rows[0].stats()['tool_result'], 1)
            for target in ('messages-json', 'messages-jsonl', 'agentrelay-json'):
                again = conversion.parse(conversion.render(rows, target).encode())
                self.assertEqual(again[0].turns[1].blocks[0].output, 'result-marker')
        record['info']['revert'] = {'messageID': 'ambiguous'}
        with self.assertRaises(ValueError):
            conversion.parse(encode(record))

    def test_tool_identity_is_checked_before_export_and_redaction(self):
        from relay import sensitive
        for name in ('', '  ', None):
            call = {'kind': 'tool_call', 'call_id': 'a'}
            if name is not None:
                call['name'] = name
            with self.assertRaises(ValueError):
                conversion.parse(encode({'turns': [{'role': 'assistant', 'blocks': [call]}]}))
        for malformed in ([], {}, 5):
            source = ir.Conversation(turns=[ir.Turn(ir.ASSISTANT, [ir.Block.tool_call(malformed, 'read')])])
            with self.assertRaises(ValueError):
                sensitive.redact_conversation(source)
            for redact in (False, True):
                with self.assertRaises(ValueError):
                    conversion.render([source], 'messages-json', redact_secrets=redact)

    def test_grok_active_branch_ignores_sibling_and_rejects_inconsistent_exports(self):
        def item(key, parent, body, sender='assistant', chat='chat'):
            return {'response': {'_id': key, 'parent_response_id': parent, 'message': body,
                                 'sender': sender, 'conversation_id': chat}}
        def load(*entries, leaf=None):
            return conversion.parse(encode({'conversation': {'id': 'chat', 'leaf_response_id': leaf},
                                             'responses': entries}), 'grok')
        q = item('q', None, 'Question', 'HUMAN')
        a = item('a', 'q', 'Answer', 'ASSISTANT')
        sibling = item('b', 'q', 'PRIVATE')
        c = item('c', 'a', 'Follow-up', 'human')
        for rows in (load(c, a, q), load(q, a, c, sibling, leaf='c'), load(c, sibling, q, a, leaf='c')):
            self.assertEqual([turn.text() for turn in rows[0].turns], ['Question', 'Answer', 'Follow-up'])
            for target in conversion.TARGETS:
                self.assertNotIn('PRIVATE', conversion.render(rows, target))
        for entries, leaf in [([q, a, sibling], None), ([a, c], 'c'), ([q, a], 'missing'),
                              ([q, q, a], 'a'), ([q, item('c', 'c', 'loop')], 'c'),
                              ([q, item('x', 'q', 'wrong', chat='other')], 'x')]:
            with self.assertRaises(ValueError):
                load(*entries, leaf=leaf)

    def test_jsonl_tools_redaction_and_no_overwrite(self):
        rows = [{'role': 'user', 'content': 'token: Abcdefghijklmnop'}, {'role': 'assistant', 'content': None,
                 'tool_calls': [{'id': 'call', 'function': {'name': 'read', 'arguments': '{"value":1}'}}]},
                {'role': 'tool', 'tool_call_id': 'call', 'content': 'ok'}]
        with tempfile.TemporaryDirectory() as root:
            src = Path(root) / 'messages.jsonl'
            output = Path(root) / 'nested' / 'out.json'
            data = b'\xef\xbb\xbf' + b'\n'.join(map(encode, rows))
            src.write_bytes(data)
            parsed = conversion.load(str(src))
            self.assertEqual(parsed[0].stats()['tool_result'], 1)
            self.assertIn('Abcdefghijklmnop', parsed[0].turns[0].text())
            conversion.dump(parsed, str(output), 'messages-json', redact_secrets=True)
            content = output.read_bytes()
            self.assertNotIn(b'Abcdefghijklmnop', content)
            self.assertEqual(conversion.parse(content)[0].stats(), parsed[0].stats())
            for path in (src, output):
                with self.assertRaises(FileExistsError):
                    conversion.dump(parsed, str(path))
            self.assertEqual(output.read_bytes(), content)
            self.assertEqual(src.read_bytes(), data)

    def test_all_outputs_filter_private_fields_before_serialization(self):
        conv = ir.Conversation(source='fixture', id='id', title='title', cwd='/PRIVATE/cwd', path='PRIVATE',
            meta={'notes': ['PRIVATE']}, turns=[
                ir.Turn(ir.USER, [ir.Block.text_block('show me'), ir.Block(ir.IMAGE, media_type='PRIVATE'),
                                  ir.Block(ir.RAW, meta={'x': 'PRIVATE'})]),
                ir.Turn(ir.ASSISTANT, [ir.Block(ir.TEXT, text='visible', output='PRIVATE',
                        meta={'x': 'PRIVATE'}), ir.Block.thinking_block('internal-only'),
                        ir.Block.tool_call('c', 'inspect', '{"token":"Abcdefghijklmnop"}'),
                        ir.Block.tool_result('c', 'complete')], meta={'x': 'PRIVATE'})])
        for target in conversion.TARGETS:
            with self.subTest(target=target):
                output = conversion.render([conv], target, redact_secrets=True)
                for omitted in ('PRIVATE', 'internal-only', 'Abcdefghijklmnop'):
                    self.assertNotIn(omitted, output)
                self.assertIn('visible', output)
                if target not in conversion.SESSION_TARGETS:
                    self.assertIn('internal-only', conversion.render([conv], target, include_thinking=True))
        restored = conversion.parse(conversion.render([conv], 'agentrelay-json', True).encode())[0]
        self.assertEqual(restored.stats(), conv.stats())
        self.assertEqual(restored.turns[1].blocks[2].name, 'inspect')
        self.assertEqual(conv.turns[1].blocks[0].output, 'PRIVATE')

    def test_opencode_transfer_is_single_redacted_text_with_fresh_ids(self):
        batch = conversion.parse(encode({'title': 'Atlas', 'messages': [
            {'role': 'system', 'content': 'private guidance'},
            {'role': 'user', 'timestamp': '2026-12-30T12:00:00Z', 'content': '检查 Atlas'},
            {'role': 'assistant', 'content': 'token=Abcdefghijklmnop', 'thinking': 'private thought'}]}))
        self.assertTrue(conversion.preview(batch, 'opencode-session')['redacted'])
        with self.assertRaises(ValueError):
            conversion.render(batch * 2, 'opencode-session')
        result = conversion.render(batch, 'opencode-session', include_thinking=True)
        self.assertNotIn('private', result)
        self.assertNotIn('Abcdefghijklmnop', result)
        batch[0].turns[1].model = 'C:/private/model.gguf'
        self.assertNotIn('private', conversion.render(batch, 'opencode-session'))
        spaces = ir.Conversation(turns=[ir.Turn(ir.USER, [ir.Block.text_block('  ')])])
        for target in conversion.SESSION_TARGETS:
            with self.assertRaises(ValueError):
                conversion.render([spaces], target)
        data = json.loads(result)
        self.assertNotEqual(data['info']['id'], json.loads(conversion.render(batch, 'opencode-session'))['info']['id'])
        self.assertEqual(data['info']['location'], {'directory': '/'})
        self.assertEqual(data['messages'][0]['time']['created'], 1798632000000)
        restored = conversion.parse(result.encode())[0]
        self.assertEqual(restored.source, 'opencode')
        self.assertEqual([t.role for t in restored.turns], ['user', 'assistant'])
        self.assertEqual(restored.first_user_text(), '检查 Atlas')
        self.assertIn('REDACTED', restored.turns[1].text())

    def test_jsonl_single_multiple_and_gemini_rewind(self):
        src = [{'sessionId': '123', 'projectHash': 'abc'},
               {'type': 'user', 'id': 'a', 'content': 'keep'},
               {'type': 'gemini', 'id': 'b', 'content': 'forgotten'}, {'$rewindTo': 'b'},
               {'type': 'gemini', 'id': 'c', 'content': 'after'}]
        rows = conversion.parse(b'\n'.join(map(encode, src)))
        for n in (1, 2):
            output = conversion.render(rows * n, 'messages-jsonl')
            self.assertNotIn('forgotten', output)
            self.assertEqual(len(conversion.parse(output.encode())), n)
        with self.assertRaises(ValueError):
            conversion.render(rows * 2, 'gemini-session')
        gemini = conversion.render(rows, 'gemini-session')
        self.assertEqual([turn.text() for turn in conversion.parse(gemini.encode())[0].turns], ['keep', 'after'])

    def test_invalid_mixed_oversized_and_nested_inputs_fail_closed(self):
        row = {'role': 'user', 'content': 'yes'}
        for raw in (b'{}', b'[]', b'"hello"', b'\xff', b'{"a":NaN}', b'[' * 88 + b']' * 88,
                    encode([row, 1]), encode({'messages': [row, {'role': 'user', 'content': 2}]}),
                    encode({'turns': [{'role': 'user', 'blocks': [{'kind': 'text', 'text': {}}]}]}),
                    encode({'messages': [row], 'truncated': True})):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                conversion.parse(raw)
        for key in ('MAX_MESSAGES', 'MAX_CONVERSATIONS'):
            with patch.object(conversion, key, 1), self.assertRaises(ValueError):
                conversion.parse(encode([{'messages': [row]}, {'messages': [row]}]))
        with self.assertRaises(ValueError):
            conversion.parse(encode([row]), 'chatgpt')
        with self.assertRaises(ValueError):
            conversion.render([], 'markdown')

    def test_display_only_titles_never_become_export_metadata(self):
        from relay.adapters.context import decode_context, encode_context
        from relay.registry import gemini_recording
        for role in ('user', 'gemini'):
            record = {'sessionId': 'PRIVATE_ID', 'projectHash': 'project',
                      'messages': [{'type': role, 'content': 'BODY_ONLY'}]}
            rows = conversion.parse(encode(record))
            for conv in (rows[0], decode_context(encode_context(rows[0]), 'gemini')):
                self.assertNotIn('BODY_ONLY', json.dumps(conversion.preview([conv])))
                self.assertNotIn('PRIVATE_ID', json.dumps(conversion.preview([conv])))
                self.assertEqual(gemini_recording(conv)['summary'], '')
                for target in conversion.TARGETS:
                    result = conversion.render([conv], target)
                    self.assertNotIn('PRIVATE_ID', result)
                    self.assertEqual(result.count('BODY_ONLY'), 1, target)
            record['summary'] = 'Explicit summary'
            named = conversion.parse(encode(record))
            self.assertEqual(conversion.preview(named)['items'][0]['title'], 'Explicit summary')

    def test_hidden_text_is_not_promoted_to_a_title_or_tool_output(self):
        gemini = {'sessionId': 'session', 'projectHash': 'project', 'messages': [
            {'type': 'user', 'content': [{'text': 'secret-thought', 'thought': True}, {'text': 'Hello'}]},
            {'type': 'gemini', 'content': 'ready', 'toolCalls': [{'id': 'a', 'name': 'read_file',
             'result': [{'inlineData': {'mimeType': 'image/png', 'data': 'private-bytes'}},
                        {'text': 'visible', 'thoughtSignature': 'private-bytes'},
                        {'functionResponse': {'response': {'fileData': {'fileUri': 'private-bytes'}}}}]}]}]}
        rows = conversion.parse(encode(gemini))
        report = conversion.preview(rows)
        self.assertEqual(rows[0].title, 'Hello')  # useful in the local session list
        self.assertEqual(report['items'][0]['title'], '')  # no message excerpts in the export preview
        self.assertGreaterEqual(report['omitted']['image'], 2)
        for target in conversion.TARGETS:
            output = conversion.render(rows, target)
            self.assertNotIn('secret-thought', output)
            self.assertNotIn('private-bytes', output)

    def test_mixed_empty_and_thinking_only_sessions_do_not_block_selection(self):
        data = [{'messages': []}, {'messages': [{'role': 'user', 'content': 'kept'}]},
                {'messages': [{'role': 'assistant', 'thinking': 'private'}]}]
        rows = conversion.parse(encode(data))
        report = conversion.preview(rows)
        self.assertEqual((report['count'], report['skipped'], len(report['items'])), (1, 2, 3))
        self.assertEqual(conversion.preview(rows, number=2)['count'], 1)
        self.assertEqual(conversion.preview(rows, include_thinking=True)['count'], 2)
        self.assertIn('kept', conversion.render(rows, 'messages-json'))
        with self.assertRaises(ValueError):
            conversion.render(conversion.select(rows, 1), 'markdown')

    def test_gemini_jsonl_sessions_are_not_merged_and_embedded_messages_are_counted(self):
        meta = {'sessionId': 'a', 'projectHash': 'project'}
        msg = {'type': 'user', 'id': 'same', 'content': 'first'}
        first = dict(meta, messages=[msg])
        second = dict(meta, sessionId='b', messages=[dict(msg, content='second')])
        data = conversion.parse(encode(first) + b'\n' + encode(second))
        self.assertEqual([c.first_user_text() for c in data], ['first', 'second'])
        with self.assertRaises(ValueError):
            conversion.parse(b'\n'.join(map(encode, [meta, msg, dict(meta, sessionId='b'), msg])))
        with patch.object(conversion, 'MAX_MESSAGES', 2), self.assertRaises(ValueError):
            conversion.parse(encode({'$set': dict(first, messages=[msg] * 4)}) + b'\n' + encode({'$set': meta}))

    def test_analysis_channels_and_structured_thoughts_require_explicit_opt_in(self):
        source = {'current_node': 'c', 'mapping': {
            'a': chat_node(None, 'user', 'visible'),
            'b': chat_node('a', 'assistant', 'secret-analysis', channel='analysis'),
            'c': {'parent': 'b', 'message': {'author': {'role': 'assistant'},
                  'content': {'content_type': 'thoughts', 'thoughts': [{'summary': 'summary', 'content': 'secret-thought'}]}}}}}
        rows = conversion.parse(encode(source))
        self.assertNotIn('secret', conversion.render(rows))
        extended = conversion.render(rows, include_thinking=True)
        self.assertIn('secret-analysis', extended)
        self.assertIn('secret-thought', extended)

    def test_legacy_opencode_uses_call_identity_and_visible_tool_parts(self):
        rows = conversion.parse(encode({'info': {}, 'messages': [{'info': {'role': 'assistant'}, 'parts': [
            {'type': 'tool', 'id': 'part', 'callID': 'call', 'tool': 'check', 'state': {'status': 'completed',
             'content': [{'type': 'output_text', 'text': 'success'}, {'type': 'image', 'bytes': 'hidden'}]}}]}]}))
        self.assertEqual(rows[0].turns[0].blocks[0].call_id, 'call')
        self.assertIn('success', conversion.render(rows))
        self.assertNotIn('hidden', conversion.render(rows))


    def test_web_attachments_and_embedded_media_in_native_tool_json_are_excluded(self):
        record = {'chat_messages': [{'sender': 'human', 'text': 'read this',
                  'attachments': [{'data': 'never-export'}], 'files': [{'name': 'never-export'}]},
                  {'sender': 'assistant', 'content': [{'type': 'tool_result', 'tool_use_id': 'a', 'content': [
                      {'type': 'image', 'data': 'never-export'}, {'type': 'text', 'text': 'done'}]}]}]}
        rows = conversion.parse(encode(record))
        rows[0].turns[-1].blocks.append(ir.Block.tool_result('b', json.dumps([
            {'type': 'text', 'text': 'other'}, {'type': 'image', 'source': {'data': 'never-export'}},
            {'type': 'thinking', 'thinking': 'internal-only'}])))
        self.assertEqual(conversion.preview(rows)['omitted'], {'image': 4, 'thinking': 1})
        for target in conversion.TARGETS:
            output = conversion.render(rows, target)
            self.assertNotIn('never-export', output)
            self.assertNotIn('internal-only', output)
        self.assertIn('internal-only', conversion.render(rows, include_thinking=True))

    def test_empty_chatgpt_and_gemini_documents_keep_the_original_number(self):
        rows = conversion.parse(encode([{'mapping': {}, 'current_node': None},
            {'sessionId': 'a', 'projectHash': 'b', 'messages': []},
            {'messages': [{'role': 'user', 'content': 'only this one'}]}]))
        report = conversion.preview(rows)
        self.assertEqual(report['included'], [3])
        self.assertEqual(report['skipped'], 2)
        self.assertEqual(conversion.preview(rows, number=3)['included'], [3])
        with self.assertRaises(ValueError):
            conversion.parse(encode([{'mapping': {}, 'current_node': 'missing'}, {'messages': []}]))

    def test_opencode_shell_output_uses_longer_markdown_fences_and_preserves_errors(self):
        body = 'readme\n````sh\nbuild\n````'
        rows = conversion.parse(encode({'info': {}, 'messages': [
            {'type': 'shell', 'shellID': 'shell-a', 'command': 'read README.md', 'status': 'exited',
             'exit': 1, 'output': {'output': body, 'truncated': True, 'size': 200, 'cursor': 100}},
            {'type': 'user', 'text': 'next question'}]}))
        blocks = rows[0].turns[0].blocks
        self.assertEqual([b.call_id for b in blocks[:2]], ['shell-a', 'shell-a'])
        self.assertTrue(blocks[1].is_error)
        self.assertIn('`````\n' + body + '\n`````\n', conversion.render(rows))
        self.assertEqual(conversion.preview(rows)['omitted'], {'raw': 1})

    def test_preview_and_download_use_the_same_output_size_limit(self):
        raw = encode([{'role': 'user', 'content': 'body'}])
        with patch.object(conversion.archive, 'MAX_FILE', len(raw) + 1):
            rows = conversion.parse(raw)
            for method in (conversion.preview, conversion.render):
                with self.assertRaises(ValueError):
                    method(rows, 'agentrelay-json')

    def test_multilingual_preview_and_file_size_include_the_exact_final_newline(self):
        turns = [ir.Turn(ir.USER, [ir.Block.text_block('测试 🧰 "x"\n\n')]),
                 ir.Turn(ir.ASSISTANT, [ir.Block.text_block('done\n\n\n')])]
        conv = ir.Conversation(title='工作', created_at='2026-12-31T00:00:00Z', turns=turns)
        for target in conversion.TARGETS:
            rows = [conv] if target in conversion.SESSION_TARGETS else [conv, conv]
            with self.subTest(target=target), tempfile.TemporaryDirectory() as root:
                content = conversion.render(rows, target).encode('utf-8')
                self.assertTrue(content.endswith(b'\n'))
                self.assertFalse(content.endswith(b'\n\n'))
                self.assertIn('测试 🧰'.encode(), content)
                output = Path(root) / 'file'
                with patch.object(conversion.archive, 'MAX_FILE', len(content) - 1):
                    for method in (conversion.preview, conversion.render):
                        with self.assertRaises(ValueError):
                            method(rows, target)
                    with self.assertRaises(ValueError):
                        conversion.dump(rows, output, target)
                    with self.assertRaises(ValueError):
                        conversion.dump(rows, Path(root) / 'new' / 'nested' / 'file', target)
                    self.assertEqual(list(Path(root).iterdir()), [])
                with patch.object(conversion.archive, 'MAX_FILE', len(content)):
                    self.assertTrue(conversion.preview(rows, target)['ok'])
                    self.assertEqual(conversion.dump(rows, output, target), len(rows))
                    self.assertEqual(output.stat().st_size, len(content))
                    if target not in conversion.SESSION_TARGETS:
                        self.assertEqual(output.read_bytes(), content)

    def test_preview_and_file_export_do_not_buffer_a_whole_large_transcript(self):
        # Separate small blocks with a final supplementary character: concatenating
        # them first would widen the whole transcript to four bytes per character.
        turns = [ir.Turn(ir.USER, [ir.Block.text_block('a' * 8192)]) for _ in range(256)]
        turns.append(ir.Turn(ir.ASSISTANT, [ir.Block.text_block('📦')]))
        rows = [ir.Conversation(title='Atlas', turns=turns)]
        for target in ('agentrelay-json', 'messages-json', 'messages-jsonl', 'markdown', 'txt'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as root:
                output = Path(root) / 'converted'
                tracemalloc.start()
                try:
                    self.assertTrue(conversion.preview(rows, target)['ok'])
                    self.assertEqual(conversion.dump(rows, output, target), 1)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertGreater(output.stat().st_size, 2 * 1024 * 1024)
                self.assertLess(peak, 2 * 1024 * 1024)

    def test_one_long_message_is_encoded_in_chunks_without_changing_escapes_or_newlines(self):
        body = ('a' * 65535 + '"\\\n测试\t\x00') * 32 + '📦' + '\n' * 131080
        rows = [ir.Conversation(title='Atlas', turns=[
            ir.Turn(ir.USER, [ir.Block.text_block(body)]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('next\n\n')])])]
        for target in ('markdown', 'txt', 'messages-json', 'agentrelay-json', 'messages-jsonl'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as root:
                out = Path(root) / 'converted'
                tracemalloc.start()
                try:
                    self.assertTrue(conversion.preview(rows, target)['ok'])
                    conversion.dump(rows, out, target)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 2 * 1024 * 1024)
                raw = out.read_bytes()
                if target in ('markdown', 'txt'):
                    self.assertIn(body.encode(), raw)
                    self.assertTrue(raw.endswith(b'next\n'))
                else:
                    data = conversion.parse(raw)
                    self.assertEqual(data[0].turns[0].blocks[0].text, body)
                    self.assertEqual(data[0].turns[1].blocks[0].text, 'next\n\n')
                    if target == 'messages-jsonl':
                        expected = ''.join(json.dumps(json.loads(line), ensure_ascii=False) + '\n'
                                           for line in raw.splitlines())
                    else:
                        expected = json.dumps(json.loads(raw), ensure_ascii=False, indent=2) + '\n'
                    self.assertEqual(raw, expected.encode())

    def test_explicit_hidden_analysis_and_grok_thought_markers(self):
        for data in [
            {'messages': [{'role': 'user', 'content': 'visible'},
                          {'role': 'assistant', 'content': 'internalA', 'channel': 'analysis'},
                          {'role': 'assistant', 'content': 'internalB', 'metadata': {'channel': 'analysis'}},
                          {'role': 'assistant', 'content': 'hidden', 'metadata': {
                              'is_visually_hidden_from_conversation': True}}]},
            {'responses': [{'sender': 'human', 'message': 'visible'},
                           {'response': {'sender': 'grok', 'is_thinking': True, 'message': 'internalA'}},
                           {'sender': 'assistant', 'isThinking': True, 'message': 'internalB'},
                           {'sender': 'assistant', 'is_visually_hidden_from_conversation': True, 'message': 'hidden'}]},
        ]:
            rows = conversion.parse(encode(data))
            self.assertEqual(rows[0].stats()['thinking'], 2)
            for target in conversion.TARGETS:
                rendered = conversion.render(rows, target, redact_secrets=True)
                self.assertIn('visible', rendered)
                self.assertNotIn('internal', rendered)
                self.assertNotIn('hidden', conversion.render(rows, target, include_thinking=True))
            self.assertIn('internalA', conversion.render(rows, include_thinking=True))

    def test_tool_json_keeps_normal_structured_answers_and_filters_nested_media(self):
        payload = {'content_type': 'image_asset_pointer', 'asset_pointer': 'never-export'}
        embedded = json.dumps([{'type': 'image', 'data': 'never-export'}, {'type': 'text', 'text': 'ok'}])
        rows = conversion.parse(encode({'messages': [
            {'role': 'user', 'content': 'visible'},
            {'role': 'assistant', 'content': [{'type': 'function_call', 'call_id': 'a', 'name': 'lookup',
             'arguments': {'result': payload, 'body': embedded}}]},
            {'role': 'tool', 'tool_call_id': 'a', 'content': {'answer': 'kept', 'count': 0, 'flag': False}}]}))
        self.assertEqual(rows[0].stats()['tool_call'], 1)
        self.assertEqual(json.loads(rows[0].turns[-1].blocks[0].output), {'answer': 'kept', 'count': 0, 'flag': False})
        self.assertEqual(conversion.preview(rows)['omitted']['image'], 2)
        for target in conversion.TARGETS:
            result = conversion.render(rows, target)
            self.assertNotIn('never-export', result)
            if target not in conversion.SESSION_TARGETS:
                self.assertIn('kept', result)

    def test_opencode_undo_excludes_reverted_rows_and_rejects_ambiguous_cuts(self):
        for legacy in (False, True):
            rows = []
            for i, value in enumerate(('kept', 'reverted', 'discarded')):
                identity = 'msg_' + str(i)
                rows.append({'info': {'id': identity, 'role': 'user'}, 'parts': [{'type': 'text', 'text': value}]}
                            if legacy else {'id': identity, 'type': 'user', 'text': value})
            data = {'info': {'revert': {'messageID': 'msg_1'}}, 'messages': rows}
            conv = conversion.parse(encode(data))[0]
            self.assertEqual([t.text() for t in conv.turns], ['kept'])
            for changes in (rows[:1], rows + [rows[1]]):
                with self.assertRaises(ValueError):
                    conversion.parse(encode(dict(data, messages=changes)))

    def test_single_gemini_set_epoch_and_invalid_tool_flags(self):
        raw = encode({'$set': {'sessionId': 's', 'projectHash': 'p', 'messages': [
            {'type': 'user', 'id': 'u', 'content': 'hey'}]}})
        for mode in ('auto', 'gemini', 'jsonl'):
            self.assertEqual(conversion.parse(raw, mode)[0].first_user_text(), 'hey')
        for value in (0, '1970-01-01T00:00:00Z'):
            data = [{'role': 'user', 'content': 'epoch', 'timestamp': value}]
            self.assertEqual(conversion.parse(encode(data))[0].turns[0].ts, '1970-01-01T00:00:00.000Z')
        for data in ([{'role': 'tool', 'content': 'ok', 'is_error': 'false'}],
                     [{'role': 'assistant', 'tool_calls': [{'function': {'name': 'check',
                                                                          'arguments': {chr(0xd800): 'bad'}}}]}]):
            with self.assertRaises(ValueError):
                conversion.parse(json.dumps(data).encode())

    def test_embedded_resources_nested_redaction_and_legacy_function_results(self):
        token = json.dumps({'nested': json.dumps({'token': 'Abcdefghijklmnop'})})
        payload = [{'type': 'resource', 'resource': {'uri': 'file:///PRIVATE', 'blob': 'PRIVATE'}},
                   {'type': 'resource_link', 'uri': 'file:///PRIVATE'}, {'count': 0, 'body': token}]
        rows = conversion.parse(encode({'messages': [
            {'role': 'user', 'content': 'visible'},
            {'role': 'assistant', 'function_call': {'name': 'inspect', 'arguments': {'items': payload}}},
            {'role': 'function', 'name': 'inspect', 'content': payload}]}))
        self.assertEqual(rows[0].stats()['tool_call'], 1)
        result = rows[0].turns[-1].blocks[-1]
        self.assertEqual(result.call_id, 'inspect')
        self.assertEqual(json.loads(result.output)[-1]['count'], 0)
        self.assertIn('Abcdefghijklmnop', conversion.render(rows, 'txt'))
        self.assertEqual(conversion.preview(rows)['omitted']['image'], 4)
        for target in conversion.TARGETS:
            output = conversion.render(rows, target, redact_secrets=True)
            self.assertNotIn('Abcdefghijklmnop', output)
            self.assertNotIn('PRIVATE', output)

    def test_dump_projects_each_conversation_once(self):
        rows = conversion.parse(encode([{'messages': []}, {'messages': [{'role': 'user', 'content': 'ok'}]}]))
        with tempfile.TemporaryDirectory() as root, patch.object(conversion, '_project', wraps=conversion._project) as project:
            self.assertEqual(conversion.dump(rows, Path(root) / 'converted.md'), 1)
            self.assertEqual(project.call_count, len(rows))


if __name__ == '__main__':
    unittest.main()
