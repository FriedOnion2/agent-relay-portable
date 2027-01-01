"""Prepare optional test clients on a disposable Actions runner only.

Never run during package builds or when launching AgentRelay. Grok Build and
OpenCode 2 are pinned to reviewed native downloads. The other readers follow
their npm releases, each in a separate prefix.
"""
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GROK = '1.0.122'
OPENCODE = '2.7.0'
PINNED = {
    'linux-x64': ('linux-x86_64', 'a13cf78925562bfd98517f272675d735f6881b4983ca40862bc89dee8f9e87f3',
                  'linux-x64.tar.gz', 'da3079ad0a80fa2c4c751ac5a14e1d6f7877f2529cbc417a039fe563e7171c60'),
    'darwin-arm64': ('macos-aarch64', '0a819a8818d0fa17c3bba861eb733e4d92998730af2c786bd9e616bd8501fd39',
                     'darwin-arm64.zip', '241b846a3008c6b5ca091f50d9cedcfcebd21b298d51e9b83c451bb2821a055c'),
    'win32-x64': ('windows-x86_64.exe', '6f6a4f4ecf60f426ebfdc92591b5dbdcb252430b3a52455b986bcfdc29b58d93',
                  'windows-x64.zip', 'f4c6984bf4c2a1992ddaba521ffb6d2010928257b625a73c503f7f793c0dd7fa'),
}
MODULES = {
    'CODEX': ['@openai/codex'],
    'DSH': ['@deepseek-ai/dsh-session', '@deepseek-ai/dsh-session-persistence-sqlite'],
    'GEMINI': ['@google/gemini-cli-core'],
    'CODEBUDDY': ['@tencent-ai/codebuddy-code'],
    'CLAUDE_SDK': ['@anthropic-ai/claude-agent-sdk'],
}


def assets(platform):
    grok, grok_sha, opencode, opencode_sha = PINNED[platform]
    return {
        'grok': (f'https://x.ai/cli/grok-{GROK}-{grok}', grok_sha),
        'opencode': (f'https://github.com/anomalyco/opencode/releases/download/v{OPENCODE}/opencode-{opencode}',
                     opencode_sha),
    }


def unpack(download, expected, target):
    digest = hashlib.sha256()
    with download.open('rb') as source:
        while part := source.read(1024 * 1024):
            digest.update(part)
    if digest.hexdigest() != expected:
        raise ValueError('Unexpected SHA-256 for ' + download.name)
    if download.suffix == '.zip':
        with zipfile.ZipFile(download) as package, package.open(target.name) as source, target.open('xb') as out:
            shutil.copyfileobj(source, out)
    elif download.name.endswith('.tar.gz'):
        with tarfile.open(download, 'r:gz') as package:
            member, = (m for m in package if m.isfile() and m.name in (target.name, './' + target.name))
            with package.extractfile(member) as source, target.open('xb') as out:
                shutil.copyfileobj(source, out)
    else:
        download.rename(target)
    target.chmod(0o700)


def prepare(root, platform, client):
    if client in MODULES:
        prefix = root / client
        npm = 'npm.cmd' if os.name == 'nt' else 'npm'
        subprocess.run([npm, 'install', '--no-audit', '--no-fund', '--ignore-scripts', '--prefix', str(prefix),
                        *MODULES[client]], cwd=root, check=True, timeout=300)
        modules = prefix / 'node_modules'
        if client == 'CODEX':
            return {'RELAY_CODEX_BIN': modules / '.bin' / ('codex.cmd' if os.name == 'nt' else 'codex')}
        settings = {'RELAY_' + client + '_MODULES': modules}
        if client == 'CLAUDE_SDK':
            name = 'claude.exe' if os.name == 'nt' else 'claude'
            binary = modules / '@anthropic-ai' / ('claude-agent-sdk-' + platform) / name
            if os.name != 'nt':
                binary.chmod(0o700)
            settings['RELAY_CLAUDE_BIN'] = binary
        return settings
    url, digest = assets(platform)[client]
    download = root / url.rsplit('/', 1)[-1]
    target = root / (client + ('.exe' if os.name == 'nt' else ''))
    subprocess.run(['curl', '--proto', '=https', '--proto-redir', '=https', '--fail', '--silent', '--show-error',
                    '--location', '--retry', '2', '--max-time', '150', '--max-filesize', '350000000',
                    '--output', str(download), url], check=True, timeout=320)
    unpack(download, digest, target)
    return {'RELAY_' + client.upper() + '_BIN': target}


def main():
    platform = subprocess.check_output(['node', '-p', 'process.platform+"-"+process.arch'], text=True).strip()
    root = Path(tempfile.mkdtemp(prefix='ar-', dir=os.environ['RUNNER_TEMP']))
    jobs = [*assets(platform), *MODULES]
    with ThreadPoolExecutor(max_workers=3) as pool, open(os.environ['GITHUB_ENV'], 'a', encoding='utf-8') as output:
        tasks = {name: pool.submit(prepare, root, platform, name) for name in jobs}
        for name, task in tasks.items():
            try:
                settings = task.result()
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                # A failed install is a skip in the report. A digest mismatch
                # or archive layout change must fail this job before execution.
                print('::warning::Could not install %s (%s)' % (name, type(exc).__name__))
                continue
            for key, path in settings.items():
                if not path.exists():
                    raise FileNotFoundError(path)
                print(f'{key}={path}', file=output)


if __name__ == '__main__':
    main()
