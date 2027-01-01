"""Synthetic regressions for client-visible history and failed publication."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import ir, paths  # noqa: E402
from relay.adapters import codex  # noqa: E402
from relay.adapters.codex import CodexAdapter  # noqa: E402


def conversation():
    return ir.Conversation(source='fixture', title='synthetic', turns=[
        ir.Turn(ir.USER, [ir.Block.text_block('request')]),
        ir.Turn(ir.ASSISTANT, [ir.Block.thinking_block('check first'),
            ir.Block.tool_call('c1', 'Bash', '{"command":"pwd"}'),
            ir.Block.text_block('commentary'), ir.Block.tool_result('c1', '/fixture'),
            ir.Block.tool_call('c2', 'Read', 'non-json arguments'), ir.Block.tool_result('c2', '', True),
            ir.Block.tool_call('missing', 'Read', '{}'), ir.Block.tool_result('orphan', 'standalone'),
            ir.Block.text_block('done')]),
    ])


class CodexHistoryTests(unittest.TestCase):
    def _replay(self, *rows):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            directory = Path(adapter.home)
            directory.mkdir()
            path = directory / 'rollout-replay.jsonl'
            data = [{'type': 'session_meta', 'payload': {'id': 'replay'}}]
            for row in rows:
                if isinstance(row, str):
                    row = {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': row}]}
                if isinstance(row, int):
                    row = {'payload': {'type': 'thread_rolled_back', 'num_turns': row}, 'type': 'event_msg'}
                data.append(row if 'payload' in row else {'type': 'response_item', 'payload': row})
            path.write_text('\n'.join(map(json.dumps, data)), encoding='utf-8')
            listed = next(iter(adapter.discover()))
            conv = adapter._parse(str(path))
            self.assertEqual(listed.turns, len(conv.turns))
            if conv.title:
                self.assertEqual(listed.title, conv.title)
            return conv

    def test_rollbacks_remove_logical_turns_with_tools_and_not_future_messages(self):
        answer = {'type': 'message', 'role': 'assistant', 'content': 'answer'}
        doc = self._replay(2, 'first', answer, 'gone',
                           {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'gone'}},
                           {'type': 'function_call', 'name': 'shell', 'call_id': 'a'},
                           {'type': 'function_call_output', 'call_id': 'a', 'output': 'discarded'},
                           {'type': 'reasoning', 'encrypted_content': 'opaque'}, 1, 'again', 0, answer)
        self.assertEqual([t.text() for t in doc.turns], ['first', 'answer', 'again', 'answer'])
        self.assertNotIn('encrypted_reasoning', doc.meta)
        self.assertEqual(self._replay('gone', answer, 50, 'fresh').title, 'fresh')
        self.assertTrue(self._replay('gone', 1).meta['history_cleared'])
        self.assertEqual([t.text() for t in self._replay(answer, 'gone', 99).turns], ['answer'])
        for invalid in (-1, True, 2**32):
            with self.assertRaises(ValueError):
                self._replay('gone', invalid)

    def test_context_updates_do_not_consume_a_rollback_and_inter_agent_messages_do(self):
        realtime = {'type': 'response_item', 'metadata': {'realtime_session_end_input': True},
                    'payload': {'type': 'message', 'role': 'user', 'content': 'saved audio'}}
        doc = self._replay('keep', 'remove', '<environment_context>ignored</environment_context>',
                           '<skill>context</skill>', '<external_ref>hint</external_ref>',
                           '# AGENTS.md instructions\n<INSTRUCTIONS>local</INSTRUCTIONS>', realtime, 1)
        self.assertEqual([t.text() for t in doc.turns], ['keep'])
        earlier = {'type': 'message', 'role': 'assistant', 'content': 'keep answer'}
        inter = {'author': '/sender', 'recipient': '/target', 'content': 'new request', 'trigger_turn': True}
        for item in [dict(inter, type='agent_message'), {'type': 'message', 'role': 'assistant',
                     'content': [{'type': 'output_text', 'text': json.dumps(inter)}]}]:
            doc = self._replay('keep', earlier, item, earlier, 1)
            self.assertEqual([t.text() for t in doc.turns], ['keep', 'keep answer'])

    def test_adjacent_user_events_only_merge_when_content_and_attachments_match(self):
        event = {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'child'}}
        self.assertEqual([t.text() for t in self._replay('parent', event, 1).turns], ['parent'])
        self.assertEqual([t.text() for t in self._replay('parent', event).turns], ['parent', 'child'])
        self.assertEqual([t.text() for t in self._replay('child', {'type': 'reasoning'}, event, 1).turns], ['child'])
        parts = [{'type': 'input_text', 'text': 'chi'}, {'type': 'input_text', 'text': 'ld'},
                 {'type': 'input_image', 'file_id': 'f'}, {'type': 'input_audio', 'audio_url': 'clip'}]
        item = {'type': 'message', 'role': 'user', 'content': parts}
        self.assertEqual(len(self._replay(item, event, 1).turns), 1)
        event['payload'].update(file_ids=['f'], image_order=['file'], audio=['clip'])
        self.assertFalse(self._replay(item, event, 1).turns)
        event['payload']['local_images'] = ['unread.png']
        self.assertEqual(len(self._replay(item, event, 1).turns), 1)
        meta = {'type': 'inter_agent_communication_metadata', 'payload': {}}
        message = {'type': 'agent_message', 'content': 'side request'}
        self.assertEqual([t.text() for t in self._replay('keep', meta, message, 1).turns], ['keep'])
        self.assertFalse(self._replay('gone', meta, message, 2).turns)
        delivered = {'type': 'inter_agent_communication', 'payload': {}}
        self.assertEqual([t.text() for t in self._replay('keep', delivered, 1).turns], ['keep'])

    def test_title_index_reuses_unchanged_bytes_and_reads_same_size_renames(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            day = Path(adapter.home)
            day.mkdir()
            (day / 'rollout-example.jsonl').write_text(
                '{"type":"session_meta","payload":{"id":"example"}}\n', encoding='utf-8')
            index = Path(adapter.index_path)
            original = b'\xef\xbb\xbf{"id":"example","thread_name":"Before"}\r\n'
            index.write_bytes(original + b'{invalid}\n[]\n')
            with patch.object(codex, 'parse_jsonl_lines', wraps=codex.parse_jsonl_lines) as parse:
                self.assertEqual(next(iter(adapter.discover())).title, 'Before')
                self.assertEqual(adapter.read('example').title, 'Before')
                self.assertEqual(parse.call_count, 1)
                stamp = index.stat()
                index.write_bytes(original.replace(b'Before', b'After!') + b'{invalid}\n[]\n')
                os.utime(index, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertEqual(index.stat().st_size, stamp.st_size)
                self.assertEqual(adapter.read('example').title, 'After!')
                self.assertEqual(next(iter(adapter.discover())).title, 'After!')
                self.assertEqual(parse.call_count, 2)
                index.unlink()
                self.assertNotEqual(next(iter(adapter.discover())).title, 'After!')

    def test_partial_rollback_record_blocks_export_until_the_client_finishes_writing(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            path = Path(adapter.write(conversation(), session_id='unfinished'))
            with path.open('a', encoding='utf-8') as log:
                log.write('{"type":"event_msg","payload":{"type":"thread_rolled_back","num_turns":')
            self.assertFalse(next(iter(adapter.discover())).readable)
            with self.assertRaises(ValueError):
                adapter.read('unfinished')
            with path.open('a', encoding='utf-8') as log:
                log.write('1}}\n')
            self.assertEqual(adapter.read('unfinished').turns, [])

    def test_oversized_title_index_still_reads_last_title(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            index = Path(adapter.index_path)
            index.write_bytes(b'{"id":"s","thread_name":"first"}\n{"id":"s","thread_name":"last"}')
            with patch.object(codex, 'NAME_CACHE_BYTES', 12):
                self.assertEqual(adapter._name_index()['s']['name'], 'last')
                self.assertIsNone(adapter._name_cache)

    def test_warm_discovery_reuses_summaries_across_multiple_pages(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            day = Path(adapter.home)
            day.mkdir()
            for i in range(520):
                (day / f'rollout-{i}.jsonl').write_text(json.dumps({
                    'type': 'session_meta', 'payload': {'id': str(i), 'cwd': '/fixture'},
                }) + '\n', encoding='utf-8')
            cold = {row.id: row.to_dict() for row in adapter.discover()}
            self.assertEqual(len(cold), 520)
            with patch.object(adapter, '_peek', wraps=adapter._peek) as peek:
                warm = {row.id: row.to_dict() for row in adapter.discover()}
                self.assertEqual(warm, cold)
                self.assertEqual(peek.call_count, 0)

                (day / 'rollout-0.jsonl').write_text(json.dumps({
                    'type': 'session_meta', 'payload': {'id': '0', 'cwd': '/updated-fixture'},
                }) + '\n', encoding='utf-8')
                (day / 'rollout-1.jsonl').unlink()
                current = {row.id: row for row in adapter.discover()}
                self.assertEqual(len(current), 519)
                self.assertNotIn('1', current)
                self.assertEqual(current['0'].cwd, '/updated-fixture')
                peek.assert_called_once()
            self.assertEqual(peek.call_args.args[0], str(day / 'rollout-0.jsonl'))

    def test_completed_history_includes_reasoning_arguments_results_and_order(self):
        with tempfile.TemporaryDirectory() as root:
            output = CodexAdapter(home=root).write(conversation(), session_id='history', remap_tools=False)
            rows = [row for row, _ in paths.read_jsonl(output)]
            items = [row['payload']['item'] for row in rows
                     if row['type'] == 'event_msg' and row['payload']['type'] == 'item_completed']
            self.assertEqual([item['type'] for item in items], [
                'UserMessage', 'Reasoning', 'DynamicToolCall', 'AgentMessage',
                'DynamicToolCall', 'DynamicToolCall', 'DynamicToolCall', 'AgentMessage'])
            self.assertEqual(items[1]['summary_text'], ['check first'])
            self.assertEqual(items[2]['arguments'], {'command': 'pwd'})
            self.assertEqual(items[2]['content_items'][0]['text'], '/fixture')
            self.assertEqual(items[4]['arguments'], 'non-json arguments')
            self.assertEqual(items[4]['status'], 'failed')
            self.assertFalse(items[4]['success'])
            self.assertEqual(items[4]['content_items'][0]['text'], '')
            self.assertIsNone(items[5]['success'])
            self.assertIsNone(items[5]['content_items'])
            self.assertEqual(items[6]['tool'], 'unpaired_result')
            self.assertEqual(items[6]['content_items'][0]['text'], 'standalone')
            self.assertEqual(len({item['id'] for item in items}), len(items))
            # Original response records remain usable by the relay reader.
            restored = CodexAdapter(home=root).read('history')
            self.assertEqual(restored.stats()['tool_call'], 3)
            self.assertEqual(restored.stats()['tool_result'], 3)
            self.assertEqual([(block.call_id, block.output, block.is_error)
                              for turn in restored.turns for block in turn.blocks if block.kind == ir.TOOL_RESULT],
                             [('c1', '/fixture', False), ('c2', '', True), ('orphan', 'standalone', False)])

    def test_result_error_annotation_is_explicit_and_never_inferred_from_text(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            for kind in ('function_call_output', 'custom_tool_call_output'):
                for value in (None, False, True, 'false', 'true', 1):
                    with self.subTest(kind=kind, annotation=value):
                        payload = {'type': kind, 'call_id': 'c', 'output': 'Error: synthetic output'}
                        if value is not None:
                            payload['relay_is_error'] = value
                        _, blocks = adapter._response_blocks(payload)
                        self.assertEqual(blocks[0].is_error, value is True)
                        self.assertEqual(blocks[0].output, payload['output'])

    def test_thinking_exclusion_removes_client_visible_reasoning_too(self):
        with tempfile.TemporaryDirectory() as root:
            output = CodexAdapter(home=root).write(conversation(), include_thinking=False)
            rows = [row for row, _ in paths.read_jsonl(output)]
            self.assertFalse(any(row['payload'].get('item', {}).get('type') == 'Reasoning' for row in rows))
            self.assertEqual(CodexAdapter(home=root)._parse(output).stats()['thinking'], 0)

    def test_list_counts_match_retained_content_for_clean_and_raw_views(self):
        payloads = [
            {'type': 'message', 'role': 'user', 'content': 'request'},
            {'type': 'reasoning', 'summary': [{'type': 'summary_text', 'text': 'working'}]},
            {'type': 'message', 'role': 'user', 'content': 'follow up'},
            {'type': 'message', 'role': 'assistant', 'content': '<environment_context>injected</environment_context>'},
            {'type': 'agent_message', 'content': ''},
            {'type': 'message', 'role': 'user', 'content': 'last request'},
            {'type': 'reasoning', 'summary': [], 'encrypted_content': 'opaque'},
        ]
        with tempfile.TemporaryDirectory() as root:
            day = Path(root) / 'sessions' / '2026' / '10' / '09'
            day.mkdir(parents=True)
            rows = [{'type': 'session_meta', 'payload': {'id': 'counts'}}]
            rows += [{'type': 'response_item', 'payload': payload} for payload in payloads]
            (day / 'rollout-counts.jsonl').write_text('\n'.join(json.dumps(row) for row in rows), encoding='utf-8')
            for clean, expected in [(True, 4), (False, 5)]:
                with self.subTest(clean=clean):
                    adapter = CodexAdapter(home=root, clean=clean)
                    self.assertEqual(list(adapter.discover())[0].turns, expected)
                    self.assertEqual(adapter.read('counts').stats()['turns'], expected)

    def test_invalid_title_index_leaves_no_session_and_allows_retry(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            index = Path(adapter.index_path)
            index.mkdir()
            with self.assertRaises(OSError):
                adapter.write(conversation(), session_id='retry')
            self.assertEqual(list(Path(root).rglob('rollout-*.jsonl')), [])
            self.assertFalse((Path(root) / '.relay-import.publish-lock').exists())
            index.rmdir()
            self.assertTrue(Path(adapter.write(conversation(), session_id='retry')).is_file())

    def test_title_publication_failure_preserves_existing_index_and_rolls_back(self):
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as root:
                adapter = CodexAdapter(home=root)
                index = Path(adapter.index_path)
                original = b'{"id":"old","thread_name":"old"}'
                if existing:
                    index.write_bytes(original)

                def fail_index(path, lines, index_path=adapter.index_path, **options):
                    if path == index_path:
                        raise OSError('simulated full disk')
                    return paths.atomic_write(path, lines, **options)

                with patch('relay.adapters.codex.atomic_write', side_effect=fail_index), self.assertRaises(OSError):
                    adapter.write(conversation(), session_id='retry')
                self.assertEqual(list(Path(root).rglob('rollout-*.jsonl')), [])
                self.assertEqual(index.read_bytes() if index.exists() else b'', original if existing else b'')
                adapter.write(conversation(), session_id='retry')
                self.assertEqual(len(list(paths.read_jsonl(adapter.index_path))), 2 if existing else 1)

    def test_external_index_change_is_kept_and_owned_rollout_is_removed(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = CodexAdapter(home=root)
            index = Path(adapter.index_path)
            external = b'{"id":"other","thread_name":"external"}\n'

            def changing_index(path, lines, **options):
                result = paths.atomic_write(path, lines, **options)
                if path != adapter.index_path:
                    index.write_bytes(external)
                return result

            with patch('relay.adapters.codex.atomic_write', side_effect=changing_index), self.assertRaisesRegex(
                    ValueError, '正在变化'):
                adapter.write(conversation(), session_id='retry')
            self.assertEqual(index.read_bytes(), external)
            self.assertEqual(list(Path(root).rglob('rollout-*.jsonl')), [])


if __name__ == '__main__':
    unittest.main()
