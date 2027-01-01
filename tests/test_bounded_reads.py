"""Real local files, including changes between opening and reading."""
import os
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import archive, native_import
from relay.adapters import codex, dsh


class BoundedReadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.adapter = codex.CodexAdapter(home=directory.name)
        self.path = Path(self.adapter.index_path)
        self.raw = b'{"id":"fixture","thread_name":"hello"}\n'
        self.path.write_bytes(self.raw)

    def test_tiny_files_do_not_allocate_the_entire_read_budget(self):
        # Measure the real allocation, not the number of OS reads or wall time.
        for read in (archive.read_file, native_import._jsonl, dsh.read_records, lambda _: self.adapter._name_index()):
            with self.subTest(reader=read):
                tracemalloc.start()
                try:
                    self.assertTrue(read(str(self.path)))
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 1024 * 1024)

    def test_exact_size_limit_and_one_byte_over(self):
        for module, key, read in ((archive, 'MAX_FILE', archive.read_file),
                                  (native_import, 'MAX_BYTES', native_import._jsonl),
                                  (dsh, 'MAX_SCAN_BYTES', dsh.read_records)):
            with self.subTest(module=module), patch.object(module, key, len(self.raw)):
                self.path.write_bytes(self.raw)
                self.assertTrue(read(str(self.path)))
                self.path.write_bytes(self.raw + b'\n')
                with self.assertRaises(ValueError):
                    read(str(self.path))

    def test_reject_a_racing_append_or_truncation_even_when_both_versions_fit(self):
        stat = os.fstat
        for replacement in (self.raw * 2, b'{}\n'):
            def change(fd, replacement=replacement):
                before = stat(fd)
                self.path.write_bytes(replacement)
                return before
            with self.subTest(size=len(replacement)), patch.object(os, 'fstat', change):
                self.path.write_bytes(self.raw)
                with self.assertRaises(ValueError):
                    archive.read_file(self.path)

    def test_empty_file_is_valid_for_archives_only(self):
        self.path.write_bytes(b'')
        self.assertEqual(archive.read_file(self.path), b'')
        for read in (native_import._jsonl, dsh.read_records):
            with self.subTest(reader=read), self.assertRaises(ValueError):
                read(str(self.path))
