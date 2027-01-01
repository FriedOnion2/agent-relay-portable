#!/usr/bin/env python3
"""Check whether CodeBuddy Code resolves a new session ID, without sending a prompt."""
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
from relay.adapters.codebuddy import CodeBuddyAdapter


def resume(node, client, project, env, sid, *, missing):
    # With empty input the CLI returns zero in BOTH cases. It writes an error
    # event only for an unknown session, so a negative control is essential.
    result = subprocess.run([
        node, str(client), '--resume', sid, '--setting-sources', '', '--tools', '', '--strict-mcp-config',
        '--print', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
    ], cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', timeout=45)
    if result.returncode or result.stderr.strip():
        raise RuntimeError('CodeBuddy did not complete the offline resume check. ' + result.stderr[-500:])
    events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    expected = [{'type': 'error', 'error': 'No conversation found with session ID: ' + sid}] if missing else []
    if events != expected:
        raise RuntimeError('Unexpected CodeBuddy response ' + ('before' if missing else 'after') + ' writing the session')


def main():
    node = shutil.which('node.exe' if os.name == 'nt' else 'node')
    modules = os.environ.get('RELAY_CODEBUDDY_MODULES')
    if not node or not modules:
        print('skip: set RELAY_CODEBUDDY_MODULES to the test node_modules directory and install Node')
        return 77
    package = Path(modules).resolve() / '@tencent-ai' / 'codebuddy-code'
    version = json.loads((package / 'package.json').read_text(encoding='utf-8'))['version']
    client = package / 'bin' / 'codebuddy'
    with tempfile.TemporaryDirectory(prefix='relay-codebuddy-') as folder:
        root = Path(folder).resolve()
        project = root / 'Atlas--3.0 中文_测试'
        project.mkdir()
        home = root / '.codebuddy'
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME'):
            env[key] = str(root)
        env.update(CODEBUDDY_HOME=str(home), CODEBUDDY_DISABLE_AUTO_UPDATE='1', DISABLE_TELEMETRY='1',
                   HTTP_PROXY='http://127.0.0.1:1', HTTPS_PROXY='http://127.0.0.1:1', CI='1', NO_COLOR='1')
        sid = str(uuid.uuid4())
        resume(node, client, project, env, sid, missing=True)
        sample = ir.Conversation(title='Synthetic Atlas', turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('检查 Atlas')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('Verified build.')])])
        path = Path(CodeBuddyAdapter(home=str(home)).write(sample, cwd=str(project), session_id=sid))
        original = path.read_bytes()
        resume(node, client, project, env, sid, missing=False)
        if path.read_bytes() != original:
            raise RuntimeError('CodeBuddy changed the imported session during offline resume')
        print('CodeBuddy Code', version, 'rejected the missing ID and accepted it after import, no model call')
    return 0


if __name__ == '__main__':
    sys.exit(main())
