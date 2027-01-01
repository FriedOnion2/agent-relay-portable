#!/usr/bin/env python3
"""Pass a generated transcript through OpenCode 2's isolated import and export."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay import conversion


def main():
    client = shutil.which(os.environ.get('RELAY_OPENCODE_BIN', 'opencode'))
    if not client:
        print('skip: OpenCode 2 CLI not installed')
        return 77
    with tempfile.TemporaryDirectory(prefix='relay-private-opencode-') as temp:
        root = Path(temp)
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'OPENCODE_TEST_HOME'):
            env[key] = temp
        env.update(OPENCODE_DISABLE_AUTOUPDATE='1', OPENCODE_DISABLE_MODELS_FETCH='1',
                   OPENCODE_DISABLE_DEFAULT_PLUGINS='1', OPENCODE_DISABLE_PROJECT_CONFIG='1',
                   NO_COLOR='1', OPENCODE_DISABLE_SHARE='1')

        def run(*args):
            result = subprocess.run([client, *args], env=env, cwd=root, capture_output=True, timeout=75,
                                    stdin=subprocess.DEVNULL, encoding='utf-8')
            if result.returncode:
                raise RuntimeError(result.stderr[-400:] or 'OpenCode CLI failed')
            return result.stdout.strip()

        version = run('--version')
        if not version.split()[-1].lstrip('v').startswith('2.'):
            print('skip: requires OpenCode 2')
            return 77
        # OpenCode includes the destination path, e.g. /private/var on macOS.
        # Use a unique marker so we still check for leakage anywhere in the export.
        hidden = 'relay-omitted-thought-9b04318f'
        sample = {'messages': [{'role': 'user', 'content': '检查 Atlas'},
                               {'role': 'assistant', 'content': 'Verified build.', 'thinking': hidden}]}
        data = conversion.parse(json.dumps(sample).encode())
        path = root / 'source.json'
        conversion.dump(data, path, 'opencode-session')
        source = json.loads(path.read_text(encoding='utf-8'))
        sid = source['info']['id']
        if sid not in run('--standalone', 'session', 'import', str(path)):
            raise ValueError('Import failed')
        exported = run('--standalone', 'session', 'export', sid)
        rows = conversion.parse(exported.encode('utf-8'), 'opencode')
        if hidden in exported:
            raise ValueError('OpenCode export contains the omitted thinking block')
        if len(rows) != 1 or [(t.role, t.text()) for t in rows[0].turns] != [
                ('user', '检查 Atlas'), ('assistant', 'Verified build.')]:
            raise ValueError('OpenCode and Relay transcripts differ')
        print(version, 'imported and re-exported 2 synthetic messages without a model call')
    return 0


if __name__ == '__main__':
    sys.exit(main())
