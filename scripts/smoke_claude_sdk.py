#!/usr/bin/env python3
"""Read Relay-written Claude Code history with the official SDK's offline API."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import ir
from relay.adapters.claude import ClaudeAdapter

READ = r"""
const {listSessions, getSessionMessages} = await import(process.argv[1]);
const [dir, sid] = process.argv.slice(2);
const sessions = await listSessions({dir, includeWorktrees: false});
if (!sessions.find(s => s.sessionId === sid)) throw new Error('SDK did not list the generated session');
const rows = await getSessionMessages(sid, {dir});
const content = rows.flatMap(r => r.message.content);
if (rows.map(r => r.type).join() !== 'user,assistant,user,assistant'
    || content[0].text !== '检查 Atlas' || content[1].type !== 'tool_use' || content[1].id !== 'check'
    || content[2].tool_use_id !== 'check' || content[2].content !== 'ready'
    || content[3].text !== 'Verified build.') throw new Error('SDK transcript differs');
console.log('relay-sdk-ok');
"""


def main():
    node = shutil.which('node.exe' if os.name == 'nt' else 'node')
    modules = os.environ.get('RELAY_CLAUDE_SDK_MODULES')
    if not node or not modules:
        print('skip: set RELAY_CLAUDE_SDK_MODULES to the test node_modules directory')
        return 77
    sdk = Path(modules).resolve() / '@anthropic-ai' / 'claude-agent-sdk'
    version = json.loads((sdk / 'package.json').read_text(encoding='utf-8'))['version']
    with tempfile.TemporaryDirectory(prefix='relay-claude-') as folder:
        root = Path(folder)
        home = root / '.claude'
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME'):
            env[key] = folder
        env['CLAUDE_CONFIG_DIR'] = str(home)
        adapter = ClaudeAdapter(home=str(home))
        sample = ir.Conversation(title='Synthetic Atlas', turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('检查 Atlas')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.tool_call('check', 'Read', '{}'),
                                   ir.Block.tool_result('check', 'ready'), ir.Block.text_block('Verified build.')])])
        for name in ('Atlas', 'Atlas v2.1_中文'):
            project = root / name
            project.mkdir()
            path = Path(adapter.write(sample, cwd=str(project)))
            result = subprocess.run([node, '--input-type=module', '-e', READ, (sdk / 'sdk.mjs').as_uri(),
                                     str(project), path.stem], cwd=project, env=env, timeout=45,
                                    capture_output=True, encoding='utf-8', stdin=subprocess.DEVNULL)
            if result.returncode or 'relay-sdk-ok' not in result.stdout.splitlines():
                raise RuntimeError('Claude SDK did not verify the generated transcript. ' + result.stderr[-750:])
        print('Claude Agent SDK', version, 'listed and read two generated sessions with tools, no model call')
    return 0


if __name__ == '__main__':
    sys.exit(main())
