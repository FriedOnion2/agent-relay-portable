"""Test the Claude Code offline lookup controls without installing the client."""
import importlib.util
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / 'scripts' / 'smoke_claude_code.py'
spec = importlib.util.spec_from_file_location('claude_code_smoke', path)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def error_event(sid):
    return json.dumps({'session_id': sid, 'startup_failure_reason': 'resume_target_not_found',
                       'num_turns': 0, 'is_error': True})


class ClaudeCodeSmokeTests(unittest.TestCase):
    def test_exit_status_and_exact_missing_id_must_agree(self):
        for missing, code, output in [(True, 0, ''), (True, 1, ''), (True, 1, error_event('other')),
                                      (False, 0, error_event('expected')), (False, 1, '')]:
            result = subprocess.CompletedProcess([], code, output, '')
            with self.subTest(missing=missing, code=code, output=output), self.assertRaises(RuntimeError):
                smoke.resume(lambda *args, reply=result: reply, 'expected', missing=missing)

    def test_resume_reads_only_the_isolated_project_with_empty_input(self):
        ids = []

        def run(args, *, cwd, env, stdin, **kwargs):
            self.assertEqual(stdin, subprocess.DEVNULL)
            self.assertNotIn('ANTHROPIC_API_KEY', env)
            self.assertEqual(Path(env['HOME']), cwd.parent)
            self.assertEqual(Path(env['CLAUDE_CONFIG_DIR']), cwd.parent / '.claude')
            self.assertEqual(env['ANTHROPIC_BASE_URL'], 'http://127.0.0.1:1')
            if '--version' in args:
                return subprocess.CompletedProcess(args, 0, 'fixture', '')
            self.assertIn('--no-session-persistence', args)
            self.assertIn('--safe-mode', args)
            self.assertEqual(args[args.index('--tools') + 1], '')
            sid = args[args.index('--resume') + 1]
            ids.append(sid)
            present = list(Path(env['CLAUDE_CONFIG_DIR']).glob('projects/*/' + sid + '.jsonl'))
            self.assertEqual(len(present), len(ids) - 1)
            if not present:
                return subprocess.CompletedProcess(args, 1, error_event(sid), 'missing')
            return subprocess.CompletedProcess(args, 0, '', '')

        with patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'unused'}), \
                patch.object(smoke.shutil, 'which', return_value='claude'), \
                patch.object(smoke.subprocess, 'run', side_effect=run), patch('builtins.print'):
            self.assertEqual(smoke.main(), 0)
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids[0], ids[1])
