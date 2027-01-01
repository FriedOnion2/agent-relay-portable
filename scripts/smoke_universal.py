"""Verify the actual all-platform download and host launcher with isolated data."""
import json
import http.client
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from relay import ir
from relay.adapters.workbuddy import WorkBuddyAdapter


def smoke(asset):
    from smoke_release import fixture_environment, smoke as smoke_runtime
    asset = Path(asset).resolve()
    with zipfile.ZipFile(asset) as archive:
        names = archive.namelist()
        assert len([name for name in names if '/runtimes/' in name]) == 4
        assert not any('/tests/' in name or '/docs/' in name or '/.git/' in name or name.endswith('.md') for name in names)
    # Keep the isolated launcher cache beside the Unicode media path. Nesting
    # both can push bundled Windows extensions past the loader's path limit.
    with tempfile.TemporaryDirectory(prefix='ar-') as profile, \
            tempfile.TemporaryDirectory(prefix='AgentRelay universal 中文 ') as folder:
        destination = Path(folder)
        if sys.platform == 'darwin':
            subprocess.run(['/usr/bin/ditto', '-x', '-k', str(asset), folder], check=True)
        else:
            with zipfile.ZipFile(asset) as archive:
                archive.extractall(destination)
        root = next(path for path in destination.iterdir() if path.is_dir()).resolve()
        env = fixture_environment(Path(profile), launcher=True)
        homes = {name: str(destination / 'fixtures' / name) for name in ('workbuddy', 'workbuddy_ai', 'dsh', 'codebuddy', 'claude', 'claude_sdk', 'codex', 'yuanbao', 'gemini', 'antigravity', 'gemini_apps', 'grok', 'dsh_sqlite')}
        for home in homes.values():
            Path(home).mkdir(parents=True)
        config = {'agent_homes': homes, 'open_browser': False}
        (root / 'config.json').write_text(json.dumps(config), encoding='utf-8')
        conversation = ir.Conversation(source='fixture', title='Universal fixture', cwd=str(destination), turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('portable test')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('ready')]),
        ])
        WorkBuddyAdapter(home=homes['workbuddy']).write(conversation, session_id='fixture')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def request(port, path='/', body=None):
            options = {} if body is None else {'data': json.dumps(body).encode(), 'headers': {'Content-Type':'application/json'}}
            req = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path), **options)
            with opener.open(req, timeout=3) as response:
                assert response.headers.get('Server', '').startswith('AgentRelay/'), 'Unexpected service'
                data = response.read()
                return json.loads(data) if path.startswith('/api/') else data
        def wait(port, process=None):
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                if process is not None and process.poll() is not None:
                    raise AssertionError('Launcher exited early: ' + process.stderr.read().decode('utf-8', 'replace'))
                try:
                    assert b'selectAllSkills' in request(port)
                    return
                except (OSError, http.client.HTTPException):
                    time.sleep(.2)
            raise AssertionError('Universal launcher did not become ready')
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', 0)); occupied.listen()
            port = occupied.getsockname()[1]
            if port > 65530:
                raise AssertionError('Ephemeral port too high; retry')
            if sys.platform == 'win32':
                powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
                command = [str(powershell), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(root / 'Start-AgentRelay.ps1')]
            else:
                command = ['/bin/bash', str(root / ('启动_AgentRelay.command' if sys.platform == 'darwin' else '启动_AgentRelay.sh'))]
            process = subprocess.Popen(command + ['--no-browser', '--port', str(port)], cwd=destination, env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                actual = None
                deadline = time.monotonic() + 100
                while actual is None and time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise AssertionError('Launcher exited early: ' + process.stderr.read().decode('utf-8', 'replace'))
                    for candidate in range(port + 1, min(port + 6, 65536)):
                        try:
                            if b'selectAllSkills' in request(candidate):
                                actual = candidate
                                break
                        except (OSError, http.client.HTTPException):
                            pass
                    if actual is None:
                        time.sleep(.2)
                assert actual is not None, 'Universal launcher did not become ready'
                assert b'.task-panel' in request(actual, '/static/workflow.css'), 'Universal task stylesheet missing'
                for asset in ('app-core.js', 'app-start.js', 'app.css'):
                    assert request(actual, '/static/' + asset), 'Universal page asset missing: ' + asset
                environment = request(actual, '/api/environment')
                assert environment['runtime']['bundled'] and environment['runtime']['zstandard']
                binary = environment['runtime']['executable']
                assert Path(binary).resolve().is_relative_to(Path(profile).resolve()), binary
                health = request(actual, '/api/health')
                assert health['healthy'], health
                stored = request(actual, '/api/store-session', {'source':'workbuddy', 'id':'fixture'})
                assert stored['ok']
                assert Path(stored['path']).is_relative_to(root / 'storage'), stored
                payload = {'source':'workbuddy', 'id':'fixture', 'target':'dsh', 'cwd':str(destination)}
                plan = request(actual, '/api/preview', payload)
                assert plan['ok'] and not plan['blockers']
                imported = request(actual, '/api/transfer', dict(payload, preview_token=plan['token']))
                assert imported['ok'], imported
                assert request(actual, '/api/shutdown', {})['ok']
                assert process.wait(timeout=20) == 0
            finally:
                if process.poll() is None:
                    try:
                        if actual is not None:
                            request(actual, '/api/shutdown', {})
                        process.wait(timeout=10)
                    except Exception:
                        process.terminate(); process.wait(timeout=10)
                process.stderr.close()
        # Reuse the cached runtime with fresh portable roots, independent of the
        # launcher cache and of any Python/Node installation on the host.
        smoke_runtime(binary)
        if sys.platform == 'darwin':
            # The Finder entry must also retain the root config/storage instead of cache paths.
            with socket.socket() as free:
                free.bind(('127.0.0.1', 0)); native_port = free.getsockname()[1]
            config['port'] = native_port
            (root / 'config.json').write_text(json.dumps(config), encoding='utf-8')
            subprocess.run(['/usr/bin/open', '-n', str(root / 'AgentRelay.app')], env=env, check=True)
            ready = False
            try:
                wait(native_port)
                ready = True
                stored = request(native_port, '/api/store-session', {'source':'workbuddy', 'id':'fixture'})
                assert Path(stored['path']).is_relative_to(root / 'storage')
            except Exception as exc:
                # These are isolated fixture logs. Retain diagnostics before
                # TemporaryDirectory removes them, and keep the original error.
                diagnostics = '\n'.join(path.name + ':\n' + path.read_text(encoding='utf-8', errors='replace')[-8000:]
                                        for path in sorted((root / 'logs').glob('server-*.log'))[-3:])
                raise AssertionError('Finder launcher failed: %s\n%s' % (exc, diagnostics or 'No launcher log created')) from exc
            finally:
                if ready:
                    request(native_port, '/api/shutdown', {})
            # Confirm no service is left pointing at the temporary root.
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    request(native_port)
                except OSError:
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Finder-launched service did not exit')
        print('PASS: universal package on %s/%s; shared storage, bundled DSH and exit' % (platform.system(), platform.machine()))


def smoke_host_runtime(asset, tag):
    """Test the host launcher without downloading other systems' builds.

    Non-host archives are inert fixtures, never executed or published. The
    full release workflow still validates the real four-platform download.
    """
    from assemble_release import assemble, PLATFORMS
    asset = Path(asset).resolve()
    with tempfile.TemporaryDirectory(prefix='AgentRelay host launcher ') as temporary:
        root = Path(temporary)
        assets = root / 'assets'
        assets.mkdir()
        expected = ['AgentRelay-%s-%s%s' % (tag, target, '.tar.gz' if target.startswith('linux') else '.zip')
                    for target in PLATFORMS]
        if asset.name not in expected:
            raise ValueError('Unexpected host runtime asset name: ' + asset.name)
        for name in expected:
            if name == asset.name:
                shutil.copyfile(asset, assets / name)
            else:
                (assets / name).write_bytes(b'Unused non-host fixture: never execute or distribute')
        smoke(assemble(tag, assets, root / 'output'))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('asset')
    parser.add_argument('--host-runtime', action='store_true')
    parser.add_argument('--tag')
    args = parser.parse_args()
    if args.host_runtime:
        if not args.tag:
            parser.error('--host-runtime requires --tag')
        smoke_host_runtime(args.asset, args.tag)
    else:
        smoke(args.asset)
