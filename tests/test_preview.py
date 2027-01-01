import json
import unittest
from pathlib import Path

import test_native_import
from relay import ir, preview, registry, native_import, session_store


class PreviewTests(unittest.TestCase):
    setUp = test_native_import.NativeImportTests.setUp
    snapshot = test_native_import.NativeImportTests.snapshot

    def test_a_filtered_session_cannot_create_empty_files_or_operation_records(self):
        adapter = self.targets['claude']
        path = Path(adapter.home) / 'project' / 'filtered.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        cases = [
            ('assistant', {'type': 'thinking', 'thinking': 'omit'}, False),
            ('assistant', {'type': 'future-block', 'data': 'opaque'}, False),
            ('user', {'type': 'image', 'source': {'data': 'binary'}}, True),
            ('system', {'type': 'text', 'text': 'source setup'}, True),
        ]
        opts = dict(cwd=str(self.cwd), include_thinking=False, redact_secrets=True)
        for role, content, dsh_ok in cases:
            row = {'type': 'user' if role == 'system' else role, 'message': {'role': role, 'content': [content]}}
            path.write_text(json.dumps(row) + '\n', encoding='utf-8')
            before = self.snapshot(self.root)
            for target in registry.writable_keys():
                with self.subTest(role=role, kind=content['type'], target=target):
                    plan = preview.conversion('claude', 'filtered', target, **opts)
                    if target == 'dsh' and dsh_ok:
                        self.assertFalse(plan['blockers'])
                        self.assertTrue(plan['degraded'])
                        continue
                    self.assertTrue(plan['blockers'])
                    with self.assertRaisesRegex(ValueError, '无法保留'):
                        registry.transfer('claude', 'filtered', target, preview_token=plan['token'], **opts)
            self.assertEqual(before, self.snapshot(self.root))

    def test_opaque_attachments_and_encrypted_thoughts_never_become_transcript_text(self):
        source = self.targets['claude']
        path = Path(source.home) / 'project' / 'private.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'type': 'user', 'message': {'content': [
                    {'type': 'text', 'text': 'question'},
                    {'type': 'document', 'source': {'type': 'base64', 'data': 'PRIVATE_DOCUMENT'}},
                    {'type': 'image', 'source': {'type': 'base64', 'data': 'PRIVATE_IMAGE'}}]}},
                {'type': 'assistant', 'message': {'content': [
                    {'type': 'redacted_thinking', 'data': 'PRIVATE_ENCRYPTED'},
                    {'type': 'thinking', 'thinking': 'PRIVATE_THOUGHT'},
                    {'type': 'text', 'text': 'PRIVATE_HIDDEN', 'is_visually_hidden_from_conversation': True},
                    {'type': 'tool_use', 'id': 'read', 'name': 'Read',
                     'input': {'normal': 'keep', 'reasoning_content': 'PRIVATE_ARGUMENT',
                               'metadata': {'type': 'image', 'data': 'PRIVATE_BINARY'}}},
                    {'type': 'text', 'text': 'answer'}]}},
                {'type': 'assistant', 'message': {'content': 'PRIVATE_WRAPPER',
                                                   'is_visually_hidden_from_conversation': True}},
                {'type': 'assistant', 'channel': 'analysis', 'message': {'content': 'PRIVATE_ANALYSIS'}}]
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        raw = path.read_bytes()
        conv = source.read('private')
        self.assertEqual(conv.meta['encrypted_reasoning'], 1)
        self.assertNotIn('PRIVATE_ENCRYPTED', str(conv.to_dict()))
        self.assertNotIn('PRIVATE_WRAPPER', str(conv.to_dict()))
        self.assertEqual(conv.stats()['thinking'], 3)
        for redact in (False, True):
            options = dict(include_thinking=False, redact_secrets=redact)
            md = registry.export_markdown('claude', 'private', **options)
            self.assertNotIn('PRIVATE', md)
            self.assertIn('keep', md)
            for target in registry.writable_keys():
                with self.subTest(target=target, redact=redact):
                    result = registry.transfer('claude', 'private', target, cwd=str(self.cwd), **options)
                    dest = Path(result['to']['path'])
                    new = next(r for r in self.targets[target].discover() if Path(r.path) == dest)
                    written = self.targets[target].read(new.id)
                    self.assertNotIn('PRIVATE', str(written.to_dict()))
                    for marker in ('question', 'keep', 'answer'):
                        self.assertIn(marker, str(written.to_dict()))
        self.assertEqual(path.read_bytes(), raw)

    def test_preview_never_writes_and_detects_changed_source_and_options(self):
        adapter = self.targets['claude']
        conv = ir.Conversation(source='fixture', cwd=str(self.cwd), turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('original')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('reply'), ir.Block.thinking_block('analysis')])])
        path = Path(adapter.write(conv, session_id='original'))
        before = self.snapshot(self.root)
        plan = preview.conversion('claude', 'original', 'codex', cwd=str(self.cwd), include_thinking=False)
        self.assertTrue(plan['dropped'])
        self.assertEqual(before, self.snapshot(self.root))
        with self.assertRaisesRegex(ValueError, '重新预览'):
            registry.transfer('claude', 'original', 'codex', cwd=str(self.cwd), preview_token=plan['token'])
        path.write_text(path.read_text(encoding='utf-8').replace('"text": "original"', '"text": "changed"'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '重新预览'):
            registry.transfer('claude', 'original', 'codex', cwd=str(self.cwd), include_thinking=False, preview_token=plan['token'])
        plan = preview.conversion('claude', 'original', 'codex', cwd=str(self.cwd), include_thinking=False)
        result = registry.transfer('claude', 'original', 'codex', cwd=str(self.cwd), include_thinking=False, preview_token=plan['token'])
        self.assertEqual(result['preview']['token'], plan['token'])

    def test_report_distinguishes_system_images_raw_and_dsh_unpaired_tools(self):
        conv = ir.Conversation(turns=[ir.Turn(ir.SYSTEM,[ir.Block.text_block('system')]),
               ir.Turn(ir.ASSISTANT,[ir.Block(ir.IMAGE,meta={'url':'fixture'}),
                   ir.Block(ir.RAW,meta={'unknown':'retained text'}),
                   ir.Block.tool_call('unpaired','Bash','{}')])])
        options = dict(include_thinking=True, remap_tools=True)
        codex = preview.report(conv,'codex',options,'fixture')
        self.assertIn('图片', str(codex['dropped']))
        self.assertIn('系统', str(codex['dropped']))
        self.assertIn('文本', str(codex['degraded']))
        dsh = preview.report(conv,'dsh',options,'fixture')
        self.assertIn('未配对',str(dsh['degraded']))

    def test_native_preview_and_consistency_token_cover_same_app_import(self):
        # Sources are created in the selected foreign profile by the fixture.
        source = registry.get('windows_codex')
        sid = next(source.discover()).id
        before = self.snapshot(self.root)
        plan = preview.native('windows_codex',sid,'import-windows',str(self.cwd))
        self.assertEqual(plan['mode'],'native')
        self.assertEqual(before,self.snapshot(self.root))
        result = native_import.import_windows('windows_codex',sid,str(self.cwd),preview_token=plan['token'])
        self.assertEqual(result['preview']['token'],plan['token'])

    def test_package_preview_is_checked_before_install_and_rejects_changed_options(self):
        adapter=self.targets['workbuddy']
        adapter.write(ir.Conversation(cwd=str(self.cwd),turns=[ir.Turn(ir.USER,[ir.Block.text_block('fixture')])]),session_id='sample')
        package=session_store.store_session('workbuddy','sample',self.root/'store')['path']
        plan=preview.package(package,str(self.cwd),session_id='copy')
        before=self.snapshot(self.root)
        with self.assertRaisesRegex(ValueError,'重新预览'):
            session_store.restore_session(package,str(self.cwd),session_id='other',preview_token=plan['token'])
        self.assertEqual(before,self.snapshot(self.root))
        restored=session_store.restore_session(package,str(self.cwd),session_id='copy',preview_token=plan['token'])
        self.assertTrue(restored['ok'])
