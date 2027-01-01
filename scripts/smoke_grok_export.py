#!/usr/bin/env python3
"""Compare Grok Build's Markdown export with the same isolated replay in Relay."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay.adapters.grok import GrokAdapter


def main():
    client = shutil.which(os.environ.get('RELAY_GROK_BIN', 'grok'))
    if not client:
        print('skip: Grok Build CLI not installed')
        return 77
    with tempfile.TemporaryDirectory(prefix='grok-fixture-') as folder:
        root = Path(folder)
        home = root / '.grok'
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for var in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                    'XDG_DATA_HOME', 'XDG_STATE_HOME', 'TEMP', 'TMP', 'TMPDIR'):
            env[var] = folder
        env.update(GROK_HOME=str(home), GROK_DISABLE_AUTO_UPDATE='1', NO_COLOR='1')
        sid = '11111111-1111-4111-8111-111111111111'
        session = home / 'sessions' / 'isolated' / sid
        session.mkdir(parents=True)
        stamp = '2026-12-30T09:00:00Z'
        summary = {'info': {'id': sid, 'cwd': folder}, 'generated_title': 'Synthetic export',
                   'created_at': stamp, 'updated_at': stamp, 'num_messages': 2,
                   'current_model_id': 'fixture', 'session_summary': 'Atlas'}
        (session / 'summary.json').write_text(json.dumps(summary), encoding='utf-8')
        rows = []
        for tag, value in [('user', 'Internal expansion'), ('agent', 'Build '), ('agent', 'succeeded'),
                           ('user', 'Internal notification'), ('user', 'Combined input'),
                           ('agent', 'All clear')]:
            update = {'sessionUpdate': tag + '_message_chunk', 'content': {'type': 'text', 'text': value}}
            if value == 'Internal expansion':
                update['content']['_meta'] = {'displayText': 'Review the deployment'}
            elif value == 'Internal notification':
                update['_meta'] = {'hideFromScrollback': True}
            elif value == 'Combined input':
                update['content']['_meta'] = {'combinedDisplayTexts': ['Check signatures', 'Review rollback']}
            rows.append(json.dumps({'timestamp': 1798641000000 + len(rows), 'method': 'session/update',
                                    'params': {'sessionId': sid, 'update': update}}))
        (session / 'updates.jsonl').write_text('\n'.join(rows) + '\n', encoding='utf-8')

        def run(*args):
            return subprocess.run([client, *args], cwd=folder, env=env, capture_output=True, check=True,
                                  stdin=subprocess.DEVNULL, encoding='utf-8', timeout=45).stdout.strip()

        version = run('--version')
        exported = run('export', sid)
        local = GrokAdapter(home=str(home), restored_home=root / 'imports').read(sid)
        turns = [(turn.role, turn.text()) for turn in local.turns]
        if turns != [('user', 'Review the deployment'), ('assistant', 'Build succeeded'),
                     ('user', 'Check signatures'), ('user', 'Review rollback'), ('assistant', 'All clear')]:
            raise ValueError('Unexpected Relay transcript')
        if [line for line in exported.splitlines() if line and not line.startswith('#')] != [t[1] for t in turns]:
            raise ValueError('Grok Build and Relay exports differ')
        print(version, 'matched 5 synthetic turns via grok export (display overrides, hidden and combined prompts)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
