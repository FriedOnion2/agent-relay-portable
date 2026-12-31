#!/usr/bin/env python3
"""Real-client smoke test: a conversation written by AgentRelay must load in the installed DSH.

Builds the synthetic fixture used by tests/test_dsh_write.py, writes it with the DSH adapter into a throw-away
DSH_HOME and runs tests/dsh_native_smoke.mjs, which opens it with DSH's own session persistence packages
(list, restore, message projection, continuation write, reload). Needs ``dsh`` (and node) on PATH and
``zstandard``. Exit codes: 0 = passed, 1 = failed, 77 = prerequisite missing (skipped).
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))

SESSION_ID = '0199aaaa-0000-7000-8000-0000000000b1'


def dsh_modules():
    if os.environ.get('RELAY_DSH_MODULES'):
        return Path(os.environ['RELAY_DSH_MODULES']).resolve()
    dsh = shutil.which('dsh')
    if not dsh:
        return None
    package = Path(os.path.realpath(dsh)).parent.parent
    candidates = [package / 'node_modules', package.parent.parent / 'node_modules']
    # Windows / some prefixes put the shim next to a global node_modules instead of under lib/.
    npm = shutil.which('npm')
    if npm:
        root = subprocess.run([npm, 'root', '-g'], capture_output=True, text=True, encoding='utf-8').stdout.strip()
        if root:
            candidates += [Path(root) / '@deepseek-ai' / 'dsh' / 'node_modules', Path(root)]
    for candidate in candidates:
        if (candidate / '@deepseek-ai' / 'dsh-session').is_dir():
            return candidate
    return None


def main():
    try:
        import zstandard  # noqa: F401
    except ImportError:
        print('skip: zstandard not installed')
        return 77
    modules = dsh_modules()
    node = shutil.which('node.exe' if os.name == 'nt' else 'node')
    if not modules or not node:
        print('skip: dsh / node not found (looked for @deepseek-ai/dsh-session next to the dsh binary)')
        return 77
    from relay.adapters.dsh import DshAdapter
    from test_dsh_write import conversation
    import json
    package = modules / '@deepseek-ai' / 'dsh-session' / 'package.json'
    version = json.loads(package.read_text(encoding='utf-8'))['version']
    with tempfile.TemporaryDirectory() as home:
        adapter = DshAdapter(home=home)
        adapter.write(conversation(), session_id=SESSION_ID, remap_tools=False)
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            'PATH', 'PATHEXT', 'SYSTEMROOT', 'PROGRAMFILES', 'WINDIR', 'COMSPEC', 'PROCESSOR_ARCHITECTURE')}
        env.update(HOME=home, USERPROFILE=home, DSH_HOME=home, APPDATA=home, LOCALAPPDATA=home,
                   TMP=home, TEMP=home, TMPDIR=home)
        result = subprocess.run([node, str(ROOT / 'tests' / 'dsh_native_smoke.mjs'), str(modules), home, SESSION_ID],
                                cwd=home, env=env, capture_output=True, text=True, encoding='utf-8', timeout=120)
        sqlite_plugin = modules / '@deepseek-ai' / 'dsh-session-persistence-sqlite' / 'lib' / 'index.js'
        if not result.returncode and sqlite_plugin.is_file():
            from relay.adapters.dsh_sqlite import DshSqliteAdapter
            source = DshSqliteAdapter(home=home, restored_home=Path(home) / 'imports')
            restored = source.read(SESSION_ID)
            assert restored.turns[0].text() == '请读取文件'
            assert restored.turns[-1].text() == '继续导入的会话'
            assert restored.stats()['tool_call'] == restored.stats()['tool_result'] == 1
            assert [b.output for t in restored.turns for b in t.blocks if b.kind == 'tool_result'] == ['你好\n第二行']
    if result.returncode != 0 or 'PASS:' not in result.stdout:
        print('FAIL (dsh %s):\n%s%s' % (version, result.stdout[-1500:], result.stderr[-1500:]))
        return 1
    print('ok (dsh %s): %s' % (version, result.stdout.strip().splitlines()[-1]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
