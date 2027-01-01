#!/usr/bin/env python3
"""Run every real-client smoke test on this machine and print / save a per-client result.

Local runs may skip missing clients. CI requires explicit paths from smoke_prepare.py
for every automated check, so failed installs cannot fall back to a different client on PATH.
"""
import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent

# Display name, script, and the variable set by CI for that reader.
CLIENTS = [
    ('Codex', 'smoke_codex_resume.py', 'RELAY_CODEX_BIN'),
    ('DSH', 'smoke_dsh_native.py', 'RELAY_DSH_MODULES'),
    ('Grok Build', 'smoke_grok_export.py', 'RELAY_GROK_BIN'),
    ('Gemini CLI core', 'smoke_gemini_recording.py', 'RELAY_GEMINI_MODULES'),
    ('OpenCode 2', 'smoke_opencode_session.py', 'RELAY_OPENCODE_BIN'),
    ('Claude Agent SDK', 'smoke_claude_sdk.py', 'RELAY_CLAUDE_SDK_MODULES'),
    ('Claude Code', 'smoke_claude_code.py', 'RELAY_CLAUDE_BIN'),
    ('CodeBuddy', 'smoke_codebuddy_resume.py', 'RELAY_CODEBUDDY_MODULES'),
]
MANUAL = [
    ('WorkBuddy', '桌面应用，无法在无界面环境启动'),
    ('WorkBuddy AI (International)', '已覆盖隔离 JSONL 传输；桌面侧栏与真实续聊未验证'),
]


def os_name():
    return {'Linux': 'Linux', 'Darwin': 'macOS', 'Windows': 'Windows'}.get(platform.system(), platform.system())


def run_one(script):
    try:
        result = subprocess.run([sys.executable, str(SCRIPTS / script)], capture_output=True, text=True,
                                encoding='utf-8', timeout=300)
    except subprocess.TimeoutExpired:
        return 'fail', '超时（300 秒）'
    except (OSError, UnicodeError) as exc:
        return 'fail', f'{type(exc).__name__}: {exc}'[:400]
    detail = (result.stdout.strip().splitlines() or [''])[-1] or result.stderr.strip()[-200:]
    if result.returncode == 0:
        return 'pass', detail
    if result.returncode == 77:
        return 'skip', detail.replace('skip: ', '')
    return 'fail', (result.stdout + result.stderr).strip()[-400:]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', type=Path, help='write all results, including skips and failures')
    parser.add_argument('--require-all', action='store_true',
                        help='require explicit client paths and all automated checks to pass in CI')
    args = parser.parse_args(argv)
    rows = []
    failed = False
    for name, script, key in CLIENTS:
        if args.require_all and not os.environ.get(key):
            status, detail = 'skip', f'客户端安装未完成，缺少 {key}'
        else:
            status, detail = run_one(script)
        if status == 'fail' or (args.require_all and status == 'skip'):
            failed = True
        rows.append({'os': os_name(), 'client': name, 'status': status, 'detail': detail})
    for name, reason in MANUAL:
        rows.append({'os': os_name(), 'client': name, 'status': 'skip', 'detail': reason})
    for row in rows:
        print('%-12s %-5s %s' % (row['client'], row['status'], row['detail']))
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
