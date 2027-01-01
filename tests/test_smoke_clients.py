"""Test the compatibility workflow against local fixtures, without installing clients."""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import smoke_all
import smoke_prepare
import smoke_table


class CompatibilityChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_pinned_client_bytes_are_checked_before_extraction(self):
        for name in ('grok.exe', 'grok', 'opencode-windows-x64.zip',
                     'opencode-darwin-arm64.zip', 'opencode-linux-x64.tar.gz'):
            with self.subTest(name=name):
                home = self.root / ('case-' + name)
                home.mkdir()
                archive = home / ('download-' + name)
                exe = ('opencode' if 'opencode' in name else 'grok') + (
                    '.exe' if 'windows' in name or name.endswith('.exe') else '')
                payload = b'client fixture'
                if name.endswith('.zip'):
                    with zipfile.ZipFile(archive, 'w') as z:
                        z.writestr(exe, payload)
                        z.writestr('unrelated', b'ignore')
                elif name.endswith('.tar.gz'):
                    with tarfile.open(archive, 'w:gz') as z:
                        member = tarfile.TarInfo('./opencode')
                        member.size = len(payload)
                        z.addfile(member, io.BytesIO(payload))
                else:
                    archive.write_bytes(payload)
                target = home / exe
                with self.assertRaises(ValueError):
                    smoke_prepare.unpack(archive, '0' * 64, target)
                self.assertFalse(target.exists())
                smoke_prepare.unpack(archive, hashlib.sha256(archive.read_bytes()).hexdigest(), target)
                self.assertEqual(target.read_bytes(), payload)
                self.assertFalse((home / 'unrelated').exists())

    def test_all_ci_platforms_have_a_digest_for_each_native_download(self):
        for platform in ('linux-x64', 'darwin-arm64', 'win32-x64'):
            downloads = smoke_prepare.assets(platform)
            self.assertEqual(set(downloads), {'grok', 'opencode'})
            for url, digest in downloads.values():
                self.assertTrue(url.startswith(('https://x.ai/cli/', 'https://github.com/anomalyco/opencode/')))
                self.assertRegex(digest, '^[0-9a-f]{64}$')

    def test_unreadable_client_output_or_launch_error_is_a_single_failed_row(self):
        for exc in (OSError('no executable'), UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'bad byte')):
            with patch.object(smoke_all.subprocess, 'run', side_effect=exc):
                status, reason = smoke_all.run_one('unused.py')
                self.assertEqual(status, 'fail')
                self.assertIn(type(exc).__name__, reason)

    @patch.dict(os.environ, {key: 'installed' for _, _, key in smoke_all.CLIENTS})
    def test_ci_requires_each_automated_client_but_writes_the_report_on_skip(self):
        path = self.root / 'clients.json'
        with patch.object(smoke_all, 'run_one', return_value=('pass', 'ok')) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(smoke_all.main(['--require-all', '--json', str(path)]), 0)
            self.assertEqual(run.call_count, 8)
            rows = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual([r['client'] for r in rows if r['status'] == 'skip'],
                             ['WorkBuddy', 'WorkBuddy AI (International)'])
            with patch.dict(os.environ, RELAY_GROK_BIN=''):
                run.reset_mock()
                self.assertEqual(smoke_all.main(['--require-all', '--json', str(path)]), 1)
                self.assertEqual(run.call_count, 7)
                self.assertNotIn('smoke_grok_export.py', [call.args[0] for call in run.call_args_list])
                rows = json.loads(path.read_text(encoding='utf-8'))
                self.assertIn('RELAY_GROK_BIN', next(r['detail'] for r in rows if r['client'] == 'Grok Build'))
            run.side_effect = lambda file: ('skip', 'missing') if file == 'smoke_grok_export.py' else ('pass', 'ok')
            self.assertEqual(smoke_all.main([]), 0)
            self.assertEqual(smoke_all.main(['--require-all', '--json', str(path)]), 1)
            rows = json.loads(path.read_text(encoding='utf-8'))
            grok = next(r for r in rows if r['client'] == 'Grok Build')
            self.assertEqual((grok['status'], grok['detail']), ('skip', 'missing'))
            run.side_effect = None
            run.return_value = ('fail', 'bad transcript')
            self.assertEqual(smoke_all.main([]), 1)

    def test_results_distinguish_versions_skips_failures_and_missing_cells(self):
        rows = [
            ('Linux', 'DSH', 'pass', 'ok (dsh 0.4.0-rc.2): PASS'),
            ('Windows', 'DSH', 'skip', 'unavailable'),
            ('Linux', 'OpenCode 2', 'pass', 'opencode v2.7.0 imported'),
            ('Windows', 'Grok Build', 'fail', 'unexpected output'),
            ('Linux', 'Codex', 'pass', 'ok (codex-cli 0.180.0): resumed 2 turns'),
            ('Windows', 'Claude Code', 'pass', '2.1.358 (Claude Code) verified'),
        ]
        (self.root / 'clients.json').write_text(json.dumps([
            dict(os=os_name, client=client, status=status, detail=detail)
            for os_name, client, status, detail in rows]), encoding='utf-8')
        with redirect_stdout(io.StringIO()) as out:
            smoke_table.main(self.root)
        table = out.getvalue()
        for expected in ('0.4.0-rc.2', '2.7.0', '0.180.0', '2.1.358', '⏭ 跳过', '❌ 失败', '—', 'unavailable',
                         'Linux | macOS | Windows', '缺少报告：macOS'):
            self.assertIn(expected, table)
