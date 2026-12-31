"""Synthetic Codex paginated files with byte-exact cutoffs and archived ancestors."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import conversion, corpus, preview, registry, session_store
from relay.adapters.codex import CodexAdapter

OWNER = '01234567-89ab-4def-8000-111111111111'
PARENT = '01234567-89ab-4def-8000-222222222222'
CHILD = '01234567-89ab-4def-8000-333333333333'
FORK = '01234567-89ab-4def-8000-444444444444'


def meta(owner, ordinal=0, **extra):
    return dict(type='session_meta', ordinal=ordinal,
                payload=dict(id=owner, cwd='/fixture/' + owner, history_mode='paginated', **extra))


def message(ordinal, body, **extra):
    return dict(type='response_item', ordinal=ordinal, payload=dict(type='message', role='user',
                content=[{'type': 'input_text', 'text': body}]), **extra)


def encode(*records):
    return b''.join((json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8') for row in records)


def position(physical, ordinal, prefix):
    return dict(thread_id=physical, end_ordinal_exclusive=ordinal, end_byte_offset=len(prefix))


class PaginatedHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.source = CodexAdapter(str(self.home))
        self.prefix = encode(meta(OWNER), message(1, 'shared 中文'))
        self.parent = self.path(OWNER + '_' + PARENT, archived=True)
        self.parent.write_bytes(self.prefix + encode(message(2, 'never copy')))
        self.child = self.path(CHILD)
        self.base = position(PARENT, 2, self.prefix)
        self.child_prefix = encode(meta(CHILD, 2, history_base=self.base), message(3, 'first child'))
        self.child.write_bytes(self.child_prefix + encode(message(4, 'later child')))

    def path(self, sid, archived=False):
        folder = self.home / ('archived_sessions' if archived else 'sessions') / '2026'
        folder.mkdir(exist_ok=True, parents=True)
        return folder / ('rollout-2026-01-01T00-00-00-' + sid + '.jsonl')

    def test_recursive_prefix_never_reads_or_packages_ancestor_tail(self):
        self.parent.write_bytes(self.prefix + b'{"a torn later record')
        child = self.source.read(CHILD)
        self.assertEqual([t.text() for t in child.turns], ['shared 中文', 'first child', 'later child'])
        self.assertEqual(child.id, CHILD)
        self.assertEqual(child.cwd, '/fixture/' + CHILD)
        third = self.path(FORK)
        third.write_bytes(encode(meta(FORK, 4, history_base=position(CHILD, 4, self.child_prefix)), message(5, 'third')))
        result = self.source.read(FORK)
        self.assertEqual([t.text() for t in result.turns], ['shared 中文', 'first child', 'third'])
        self.assertNotIn('later child', conversion.render([result]))
        self.assertFalse(preview.report(result, 'claude', {}, 'target')['blockers'])
        self.assertTrue(preview.report(result, 'codex', {}, 'target', native=True)['blockers'])
        with patch.dict(registry._CACHE, {'codex': self.source}):
            with self.assertRaises(ValueError):
                session_store.store_session('codex', FORK, root=self.home / 'storage')
        self.assertFalse((self.home / 'storage').exists())

    def test_changed_and_ambiguous_parent_invalidates_discovery_and_index(self):
        index = corpus.Corpus(self.home / 'index')
        with patch.dict(os.environ, {'RELAY_CODEX_HOME': str(self.home)}):
            self.assertEqual(next(self.source.discover()).title, 'shared 中文')
            self.assertEqual(index.update(sources=['codex'], packages=False)['indexed'], 1)
            self.assertEqual(index.update(sources=['codex'], packages=False)['unchanged'], 1)
            self.parent.write_bytes(self.prefix.replace(b'shared', b'edited'))
            self.assertEqual(next(self.source.discover()).title, 'edited 中文')
            self.assertEqual(index.update(sources=['codex'], packages=False)['indexed'], 1)
            self.assertFalse(index.search('shared')['results'])
            self.assertTrue(index.search('edited')['results'])
            duplicate = self.parent.parent / self.parent.name.replace('00-00-00-', '00-00-01-')
            duplicate.write_bytes(self.prefix)
            self.assertFalse(next(self.source.discover()).readable)
            self.assertFalse(index.update(sources=['codex'], packages=False)['ok'])
            with self.assertRaises(ValueError):
                self.source.read(CHILD)

    def test_reject_missing_or_malformed_cutoffs_identity_and_cycle(self):
        for base in ({}, {'thread_id': 'parent'}, dict(self.base, thread_id='../bad'),
                     dict(self.base, thread_id=CHILD), dict(self.base, thread_id=FORK),
                     dict(self.base, end_byte_offset=0), dict(self.base, end_byte_offset=len(self.prefix)-1),
                     dict(self.base, end_byte_offset=len(self.prefix)+1), dict(self.base, end_ordinal_exclusive=3),
                     dict(self.base, end_ordinal_exclusive=True)):
            self.child.write_bytes(encode(meta(CHILD, 2, history_base=base), message(3, 'child')))
            with self.subTest(base=base), self.assertRaises(ValueError):
                self.source._parse(str(self.child))
        self.child.write_bytes(self.child_prefix)
        for body in (self.prefix.replace(OWNER.encode(), CHILD.encode()), self.prefix.replace(b'paginated', b'legacyxxx'),
                     self.prefix.replace(b'"ordinal": 1', b'"ordinal": 2'), self.prefix[:30],
                     encode(meta(OWNER, 1, history_base=position(CHILD, 1, b'x')))):
            self.parent.write_bytes(body)
            with self.assertRaises(ValueError):
                self.source._parse(str(self.child))

    def test_attached_projection_and_explicit_subagent_boundary(self):
        self.parent.unlink()  # invisible attached history must never be opened
        header = meta(CHILD, 2, history_base=self.base, attached_thread=True, forked_from_id=OWNER,
                      forked_from_ordinal_exclusive=2)
        self.child.write_bytes(encode(header, message(3, 'model guidance'),
            dict(type='event_msg', ordinal=4, payload={'type': 'turn_aborted'}), message(5, 'child question')))
        self.assertEqual([t.text() for t in self.source.read(CHILD).turns], ['child question'])
        for start in (3, 4, 5):
            self.child.write_bytes(encode(meta(CHILD, subagent_history_start_ordinal=start),
                message(1, 'hidden parent'), message(2, 'hidden input'), message(3, 'visible child')))
            if start == 5:
                with self.assertRaises(ValueError):
                    self.source.read(CHILD)
                continue
            row = next(self.source.discover())
            conv = self.source.read(CHILD)
            self.assertNotIn('hidden', row.title)
            self.assertEqual([t.text() for t in conv.turns], ['visible child'] if start == 3 else [])
            self.assertEqual(row.turns, len(conv.turns))
            if start == 4:
                self.assertTrue(conv.meta['history_cleared'])

    def test_shared_images_are_never_followed_and_linked_ancestors_are_rejected(self):
        self.child.write_bytes(self.child_prefix + encode(message(4, 'visible', images=[{
            'pointer': '../../private', 'digest': 'never-export'}])))
        conv = self.source.read(CHILD)
        self.assertTrue(conv.meta.get('notes'))
        self.assertNotIn('never-export', conversion.render([conv]))
        from relay import archive
        original = archive.is_link
        with patch.object(archive, 'is_link', side_effect=lambda p: Path(p) == self.parent or original(p)):
            with self.assertRaises(ValueError):
                self.source.read(CHILD)

    def test_compressed_parent_uses_uncompressed_prefix_length(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest('optional zstandard')
        packed = Path(str(self.parent) + '.zst')
        packed.write_bytes(zstandard.ZstdCompressor().compress(self.parent.read_bytes()))
        self.parent.unlink()
        self.assertEqual([t.text() for t in self.source.read(CHILD).turns], ['shared 中文', 'first child', 'later child'])
        self.parent.write_bytes(self.prefix.replace(b'shared', b'edited'))
        self.assertEqual(self.source.read(CHILD).turns[0].text(), 'edited 中文')

    def test_compressed_parent_does_not_charge_the_unrelated_tail(self):
        try:
            import zstandard
        except ImportError:
            self.skipTest('optional zstandard')
        packed = Path(str(self.parent) + '.zst')
        self.parent.unlink()
        budget = self.child.stat().st_size + len(self.prefix)
        for tail in (encode(message(2, 'z' * 5000)), os.urandom(8192)):
            packed.write_bytes(zstandard.ZstdCompressor().compress(self.prefix + tail))
            with patch('relay.adapters.codex.MAX_SCAN_BYTES', budget):
                self.assertEqual(self.source.read(CHILD).turns[0].text(), 'shared 中文')
            with patch('relay.adapters.codex.MAX_SCAN_BYTES', budget - 1), self.assertRaises(ValueError):
                self.source.read(CHILD)

    def test_paginated_projection_skips_invalid_positions_and_allows_forward_gaps(self):
        self.child.write_bytes(encode(meta(CHILD), message(1, 'first'), message(1, 'repeated'),
                                      message(None, 'missing'), message(0, 'reversed'), message(4, 'last')))
        self.assertEqual([t.text() for t in self.source.read(CHILD).turns], ['first', 'last'])
        self.child.write_bytes(encode(meta(CHILD, subagent_history_start_ordinal=3),
                                      message(1, 'hidden'), message(3, 'shown')))
        self.assertEqual([t.text() for t in self.source.read(CHILD).turns], ['shown'])

    def test_unpositioned_rollback_must_not_expose_parent_history(self):
        rollback = dict(type='event_msg', payload={'type': 'thread_rolled_back', 'num_turns': 1})
        self.child.write_bytes(self.child_prefix + encode(rollback))
        with self.assertRaises(ValueError):
            self.source.read(CHILD)

    def test_parent_body_change_with_same_timestamp_refreshes_the_index(self):
        prefix = self.prefix + encode(message(2, 'alphaold'))
        self.parent.write_bytes(prefix)
        self.child.write_bytes(encode(meta(CHILD, 3, history_base=position(PARENT, 3, prefix)),
                                      message(4, 'child')))
        index = corpus.Corpus(self.home / 'index')
        with patch.dict(os.environ, {'RELAY_CODEX_HOME': str(self.home)}):
            self.assertEqual(index.update(sources=['codex'], packages=False)['indexed'], 1)
            before = next(self.source.discover())
            original = self.parent.stat()
            self.parent.write_bytes(prefix.replace(b'alphaold', b'betaneww'))
            os.utime(self.parent, ns=(original.st_atime_ns, original.st_mtime_ns))
            after = next(self.source.discover())
            self.assertEqual(before.title, after.title)
            self.assertNotEqual(before.dependency_digest, after.dependency_digest)
            self.assertNotIn('dependency_digest', after.to_dict())
            self.assertEqual(index.update(sources=['codex'], packages=False)['indexed'], 1)
            self.assertFalse(index.search('alphaold')['results'])
            self.assertTrue(index.search('betaneww')['results'])


if __name__ == '__main__':
    unittest.main()
