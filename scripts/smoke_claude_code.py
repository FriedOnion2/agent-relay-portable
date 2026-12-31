#!/usr/bin/env python3
"""Check Claude Code's offline session lookup before and after a synthetic import."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import ir
from relay.adapters.claude import ClaudeAdapter


def resume(run, sid, *, missing):
    result = run('--safe-mode', '--no-session-persistence', '--resume', sid, '--setting-sources', '',
                 '--tools', '', '--strict-mcp-config', '--print', '--input-format', 'stream-json',
                 '--output-format', 'stream-json', '--verbose')
    events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if missing:
        # A config error or a client that silently ignores --resume must fail this control.
        if result.returncode == 1 and len(events) == 1:
            event = events[0]
            if (event.get('session_id') == sid and event.get('startup_failure_reason') == 'resume_target_not_found'
                    and event.get('is_error') and event.get('num_turns') == 0):
                return
        raise RuntimeError('Claude Code did not report the expected missing session')
    if result.returncode or events or result.stderr.strip():
        raise RuntimeError('Claude Code did not accept the imported session with empty input')


def main():
    client = shutil.which(os.environ.get('RELAY_CLAUDE_BIN', 'claude'))
    if not client:
        print('skip: install Claude Code or set RELAY_CLAUDE_BIN to its native executable')
        return 77
    with tempfile.TemporaryDirectory(prefix='relay-claude-code-') as folder:
        root = Path(folder).resolve()
        project = root / 'Atlas 3.0_中文'
        project.mkdir()
        home = root / '.claude'
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'SYSTEMROOT', 'PATHEXT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME'):
            env[key] = str(root)
        local = 'http://127.0.0.1:1'
        env.update(PATH=os.defpath, CLAUDE_CONFIG_DIR=str(home), DISABLE_AUTOUPDATER='1', DISABLE_TELEMETRY='1',
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', ANTHROPIC_BASE_URL=local, CI='1', NO_COLOR='1',
                   HTTP_PROXY=local, HTTPS_PROXY=local, GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL='file')

        def run(*args):
            return subprocess.run([client, *args], cwd=project, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, encoding='utf-8', timeout=45)

        version = run('--version')
        version.check_returncode()
        sid = str(uuid.uuid4())
        resume(run, sid, missing=True)
        sample = ir.Conversation(title='Synthetic Atlas', turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('检查 Atlas')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('Verified build.')])])
        path = Path(ClaudeAdapter(home=str(home)).write(sample, cwd=str(project), session_id=sid))
        original = path.read_bytes()
        resume(run, sid, missing=False)
        if path.read_bytes() != original:
            raise RuntimeError('Claude Code changed the imported session during offline resume')
        print(version.stdout.strip(), 'rejected the missing ID and accepted it after import, no model call')
    return 0


if __name__ == '__main__':
    sys.exit(main())
