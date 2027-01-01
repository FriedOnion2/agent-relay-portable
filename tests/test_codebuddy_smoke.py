"""Verify offline CodeBuddy checks without installing the optional client."""
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / 'scripts' / 'smoke_codebuddy_resume.py'
spec = importlib.util.spec_from_file_location('codebuddy_smoke', path)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class CodeBuddySmokeTests(unittest.TestCase):
    def test_zero_exit_alone_is_not_evidence(self):
        error = json.dumps({'type': 'error', 'error': 'No conversation found with session ID: abc'})
        for missing, output in [(True, ''), (True, error.replace('abc', 'other')), (False, error)]:
            with self.subTest(missing=missing, output=output), patch.object(
                    smoke.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, '')):
                with self.assertRaises(RuntimeError):
                    smoke.resume('node', 'codebuddy', '.', {}, 'abc', missing=missing)

    def test_only_import_changes_the_outcome_in_an_isolated_home(self):
        ids = []

        def run(args, *, cwd, env, stdin, **kwargs):
            self.assertEqual(stdin, subprocess.DEVNULL)
            self.assertNotIn('CODEBUDDY_API_KEY', env)
            self.assertEqual(Path(env['HOME']), cwd.parent)
            self.assertEqual(Path(env['CODEBUDDY_HOME']), cwd.parent / '.codebuddy')
            self.assertEqual(args[args.index('--tools') + 1], '')
            sid = args[args.index('--resume') + 1]
            ids.append(sid)
            present = list(Path(env['CODEBUDDY_HOME']).glob('projects/*/' + sid + '.jsonl'))
            self.assertEqual(len(present), len(ids) - 1)
            output = '' if present else json.dumps({'type': 'error', 'error': 'No conversation found with session ID: ' + sid})
            return subprocess.CompletedProcess(args, 0, output, '')

        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / '@tencent-ai' / 'codebuddy-code'
            package.mkdir(parents=True)
            (package / 'package.json').write_text('{"version":"0.0.0"}', encoding='utf-8')
            with patch.dict(os.environ, {'RELAY_CODEBUDDY_MODULES': folder, 'CODEBUDDY_API_KEY': 'unused'}), \
                    patch.object(smoke.shutil, 'which', return_value='node'), \
                    patch.object(smoke.subprocess, 'run', side_effect=run), patch('builtins.print'):
                self.assertEqual(smoke.main(), 0)
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids[0], ids[1])
