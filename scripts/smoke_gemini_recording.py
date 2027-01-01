#!/usr/bin/env python3
"""Check Gemini CLI's recording reader with synthetic JSON and JSONL, offline."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import conversion

READ = r"""
const {loadConversationRecord} = await import(process.argv[1]);
const results = [];
for (const file of process.argv.slice(2)) {
  const chat = await loadConversationRecord(file);
  if (!chat) throw new Error('Recording reader returned no messages');
  results.push(chat.messages.map(m => [m.type, typeof m.content === 'string'
    ? m.content : m.content.map(p => p.text).join('')]));
}
console.log(JSON.stringify(results));
"""


def main():
    node = shutil.which('node.exe' if os.name == 'nt' else 'node')
    modules = os.environ.get('RELAY_GEMINI_MODULES')
    if not node or not modules:
        print('skip: set RELAY_GEMINI_MODULES to the test node_modules directory')
        return 77
    core = Path(modules).resolve() / '@google' / 'gemini-cli-core'
    reader = core / 'dist' / 'src' / 'services' / 'chatRecordingService.js'
    version = json.loads((core / 'package.json').read_text(encoding='utf-8'))['version']
    with tempfile.TemporaryDirectory(prefix='relay-gemini-') as folder:
        root = Path(folder)
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME'):
            env[key] = folder
        plain, log = root / 'import.json', root / 'recording.jsonl'
        raw = [{'role': 'user', 'content': '检查 Atlas'},
               {'role': 'assistant', 'content': 'Verified build.', 'thinking': 'private'}]
        conversion.dump(conversion.parse(json.dumps(raw).encode()), plain, 'gemini-session')
        sample = json.loads(plain.read_text(encoding='utf-8'))
        question, answer = sample.pop('messages')
        entries = [{'$set': dict(sample, messages=[question, dict(answer, content='old')])},
                   {'$patch': {'updates': [{'id': answer['id'], 'content': answer['content']}]}},
                   dict(question, id='x', content='removed'), {'$rewindTo': 'x'}]
        log.write_text('\n'.join(map(json.dumps, entries)) + '\n', encoding='utf-8')
        result = subprocess.run([node, '--input-type=module', '-e', READ, reader.as_uri(), str(plain), str(log)],
                                cwd=root, env=env, timeout=60, capture_output=True, encoding='utf-8',
                                stdin=subprocess.DEVNULL)
        if result.returncode or not result.stdout.strip():
            raise RuntimeError('Gemini reader returned no usable transcript. ' + result.stderr[-750:])
        chats = json.loads(result.stdout.splitlines()[-1])
        expected = [['user', '检查 Atlas'], ['gemini', 'Verified build.']]
        if chats != [expected, expected]:
            raise ValueError('Unexpected Gemini transcript')
        for path in (plain, log):
            conv = conversion.load(path, 'gemini')[0]
            if [turn.text() for turn in conv.turns] != [r[1] for r in expected]:
                raise ValueError('Relay and Gemini disagree on the visible history')
        print('Gemini CLI core', version, 'read generated JSON and matched JSONL patch and rewind')
    return 0


if __name__ == '__main__':
    sys.exit(main())
