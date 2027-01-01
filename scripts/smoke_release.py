"""Verify frozen CLI, bundled Zstd, shared data root, HTTP and graceful exit."""
import json
import re
import http.client
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from relay import ir, registry
from relay.adapters.workbuddy import WorkBuddyAdapter
from relay.adapters.workbuddy_ai import WorkBuddyAIAdapter


def fixture_environment(profile, *, launcher=False):
    """Keep host storage, account overrides and launcher caches out of package tests."""
    profile.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith('RELAY_') and not key.upper().endswith('_HOME')
           and key.upper() != 'CLAUDE_CONFIG_DIR'}
    for key in ('USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                'XDG_STATE_HOME', 'XDG_DATA_HOME'):
        env[key] = str(profile)
    if not launcher:
        env['PATH'] = ''  # The frozen program cannot rely on Python or Node from the host.
    return env


def smoke(binary):
    binary = Path(binary).resolve()
    with tempfile.TemporaryDirectory(prefix='AgentRelay release 中文 ') as folder:
        root = Path(folder)
        homes = {name: str(root / name) for name in registry._ADAPTERS}
        for home in homes.values():
            Path(home).mkdir()
        (root / 'config.json').write_text(json.dumps({'agent_homes': homes, 'open_browser': False}), encoding='utf-8')
        env = fixture_environment(root / 'profile')
        env['RELAY_PORTABLE_ROOT'] = str(root)
        source = WorkBuddyAdapter(home=homes['workbuddy'])
        conversation = ir.Conversation(source='fixture', title='Release 打包测试', cwd=str(root), turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('portable fixture')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('ready')]),
        ])
        source.write(conversation, session_id='fixture')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def run(*args, device_root=None, failure=False):
            command_env = dict(env, RELAY_PORTABLE_ROOT=str(device_root or root))
            result = subprocess.run([str(binary), *args], env=command_env, cwd=folder,
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            if failure:
                assert result.returncode != 0, result.stdout
                return result.stdout + result.stderr
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
            return result.stdout
        run('--help')
        assert 'Status' in run('--lang', 'en', 'sources')
        assert '状态' in run('--lang', 'fr', 'sources')
        assert json.loads(run('--lang', 'en', 'plugins', 'list')) == json.loads(run('plugins', 'list'))
        assert 'Release 内置 Python' in run('doctor')
        environment = json.loads(run('device-config'))
        assert environment['runtime']['bundled'] and environment['runtime']['zstandard']
        assert environment['runtime']['fts5'] and environment['runtime']['sqlite']
        health = json.loads(run('health', '--output', str(root / 'health-output')))
        assert health['ok'] and {row['agent'] for row in health['adapters']} == set(homes)
        assert all(row['native_resume'] == 'not-tested' for row in health['adapters'])
        # Exercise both entry points in the frozen runtime, including readback
        # from a separate file, without a host interpreter or a real profile.
        converted = root / '便携会话.json'
        convert = ('convert-session', 'workbuddy', 'fixture', '--to', 'agentrelay-json',
                   '--redact-secrets', '-o', str(converted))
        report = json.loads(run(*convert, '--preview'))
        assert report['redacted'] and report['stats']['turns'] == 2 and not converted.exists(), report
        run(*convert)
        run(*convert, failure=True)
        text_file = root / 'portable.txt'
        run('convert-file', str(converted), '--to', 'txt', '-o', str(text_file))
        exported_text = text_file.read_text(encoding='utf-8')
        assert 'portable fixture' in exported_text and 'ready' in exported_text
        arguments = ('transfer', 'workbuddy', 'fixture', '--to', 'dsh', '--cwd', str(root), '--json')
        plan = json.loads(run(*arguments, '--dry-run'))
        assert not list(Path(homes['dsh']).rglob('session*'))
        assert '重新预览' in run(*arguments, '--preview-token', 'outdated', failure=True)
        transferred = json.loads(run(*arguments, '--preview-token', plan['token']))
        assert transferred['ok']
        run('store-sessions', 'workbuddy', 'fixture')
        # Execute FTS5 and the analysis module inside the frozen interpreter.
        for n in range(3):
            source.write(ir.Conversation(title='发布流程知识库', cwd=str(root), turns=[
                ir.Turn(ir.USER,[ir.Block.text_block('核对项目发布流程 portable release')]),
                ir.Turn(ir.ASSISTANT,[ir.Block.thinking_block('思考暗号 hiddenreason'),
                    ir.Block.tool_call('a','Read','{"file_path":"/private/fixture"}'),
                    ir.Block.tool_result('a','read complete'),
                    ir.Block.tool_call('b','Bash','{"command":"echo sensitive-example"}'),
                    ir.Block.tool_result('b','command complete'),ir.Block.text_block('release发布 ready')]),
            ]),session_id='workflow-%d' % n)
        indexed=json.loads(run('index','--source','workbuddy'))
        assert indexed['ok'] and indexed['indexed']==5, indexed
        for query in ('发','发布','release发布','portable 发布'):
            assert len(json.loads(run('search',query))['results'])==3, query
        assert not json.loads(run('search','hiddenreason','--include-thinking'))['results']
        run('index','--source','workbuddy','--include-thinking')
        assert not json.loads(run('search','hiddenreason'))['results']
        assert len(json.loads(run('search','hiddenreason','--include-thinking'))['results'])==3
        run('index','--source','workbuddy')
        assert not json.loads(run('search','hiddenreason','--include-thinking'))['results']
        candidates=json.loads(run('extract-skills'))['candidates']
        assert len(candidates)==1 and candidates[0]['evidence_count']==3
        english=json.loads(run('--lang', 'en', 'extract-skills'))
        assert len(english['candidates']) == 1
        generated=english['candidates'][0]['markdown'] + english['score_note']
        assert 'Workflow draft awaiting review' in generated and not re.search(r'[\u4e00-\u9fff]', generated)
        draft=root/'reviewed.md';draft.write_text(candidates[0]['markdown'],encoding='utf-8')
        assert 'sensitive-example' not in candidates[0]['markdown'] and not candidates[0]['selected']
        run('export-draft',str(draft),'--directory',str(root),failure=True)
        exported=json.loads(run('export-draft',str(draft),'--directory',str(root),'--confirm'))
        assert Path(exported['path']).is_file()
        run('export-draft',str(draft),'--directory',str(root),'--confirm',failure=True)
        assert list((root / 'storage/conversations/workbuddy').glob('*.zip'))
        # Full Skill files are transported; no script is ever executed.
        skill = root / 'fixture-skill'; (skill / 'resources').mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: fixture-skill\ndescription: portable fixture\n---\nFixture', encoding='utf-8')
        (skill / 'resources/data.bin').write_bytes(bytes(range(256)))
        run('store-skills', 'workbuddy', str(skill))
        # Separate international account scope and native archive survive a move.
        international_account = Path(homes['workbuddy_ai']) / 'user-fixture-personal'
        international_account.mkdir()
        WorkBuddyAIAdapter(home=homes['workbuddy_ai']).write(conversation, session_id='international-fixture')
        assert 'international-fixture' in run('list', 'workbuddy_ai', '--json')
        assert 'portable fixture' in run('export', 'workbuddy_ai', 'international-fixture')
        run('store-sessions', 'workbuddy_ai', 'international-fixture')
        # Yuanbao exports are carried separately from client-native history.
        yuanbao_json = root / '元宝导出.json'
        yuanbao_json.write_text(json.dumps({'exportTime': '2026-10-12 09:30:00', 'conversations': [
            {'id': 'yuanbao-fixture', 'title': '元宝便携测试', 'messages': [
                {'role': 'user', 'content': '元宝 portable question'},
                {'role': 'assistant', 'content': '元宝 portable answer', 'thinking': 'yuanbao reasoning'}]},
            {'id': 'yuanbao-other', 'title': 'unselected private title', 'messages': [
                {'role': 'user', 'content': 'unselected private body'}]}]}, ensure_ascii=False), encoding='utf-8')
        assert json.loads(run('import-yuanbao', str(yuanbao_json)))['imported'] == 2
        assert json.loads(run('import-yuanbao', str(yuanbao_json)))['skipped'] == 2
        yuanbao_rows = json.loads(run('list', 'yuanbao', '--json'))
        yuanbao_sid = next(row['id'] for row in yuanbao_rows if row['native_id'] == 'yuanbao-fixture')
        assert 'yuanbao reasoning' in run('export', 'yuanbao', yuanbao_sid)
        run('store-sessions', 'yuanbao', yuanbao_sid)
        context_samples = {'gemini': '便携对话样本', 'antigravity': '便携产物样本', 'grok': 'Grok 便携记录'}
        chat = Path(homes['gemini']) / 'demo' / 'chats' / 'session-smoke.jsonl'
        chat.parent.mkdir(parents=True)
        chat.write_text('\n'.join(json.dumps(record, ensure_ascii=False) for record in [
            {'sessionId': 'smoke', 'projectHash': 'demo'},
            {'id': 'question', 'type': 'user', 'content': context_samples['gemini']},
        ]), encoding='utf-8')
        (Path(homes['antigravity']) / 'sample.md').write_text('# ' + context_samples['antigravity'], encoding='utf-8')
        grok = Path(homes['grok']) / 'sessions' / 'project' / 'grok-fixture'
        grok.mkdir(parents=True)
        (grok / 'summary.json').write_text(json.dumps({'info': {'id': grok.name}}), encoding='utf-8')
        (grok / 'updates.jsonl').write_text(json.dumps({
            'method': 'session/update', 'params': {'sessionId': grok.name, 'update': {
                'sessionUpdate': 'user_message_chunk', 'content': {'type': 'text', 'text': context_samples['grok']}}}
        }) + '\n', encoding='utf-8')
        gemini_activity = root / 'MyActivity.json'
        gemini_activity.write_text(json.dumps([{'header': 'Gemini Apps', 'time': '2026-01-01T00:00:00Z',
            'title': 'Prompted portable question', 'safeHtmlItem': [{'html': '<p>便携客户端答复</p>'}]}],
            ensure_ascii=False), encoding='utf-8')
        assert json.loads(run('import-gemini-apps', str(gemini_activity)))['imported'] == 1
        assert json.loads(run('import-gemini-apps', str(gemini_activity)))['skipped'] == 1
        context_samples['gemini_apps'] = '便携客户端答复'
        for agent, sample in context_samples.items():
            sid = json.loads(run('list', agent, '--json'))[0]['id']
            assert sample in run('export', agent, sid)
            run('store-sessions', agent, sid)
        other = root / '设备 B new root'; other.mkdir()
        other_homes = {name:str(other / name) for name in homes}
        for name, home in other_homes.items():
            if name != 'gemini_apps':
                Path(home).mkdir()
        del other_homes['gemini_apps']
        (other / 'config.json').write_text(json.dumps({'agent_homes':other_homes}), encoding='utf-8')
        shutil.copytree(root / 'storage', other / 'storage')
        shutil.copytree(root / 'index', other / 'index')
        moved=json.loads(run('search','发布',device_root=other))['results']
        assert len(moved)==3
        assert not json.loads(run('indexed-session',moved[0]['key'],device_root=other))['can_open']
        assert len(json.loads(run('extract-skills',device_root=other))['candidates'])==1
        moved_index=json.loads(run('index','--source','workbuddy',device_root=other))
        assert moved_index['ok'],moved_index
        package = next((other / 'storage/conversations/workbuddy').glob('*.zip'))
        restore_args = ('restore-session', str(package), '--cwd', str(other))
        plan = json.loads(run(*restore_args, '--dry-run', device_root=other))
        run(*restore_args, '--preview-token', plan['token'], device_root=other)
        assert 'portable fixture' in run('export', 'workbuddy', 'fixture', device_root=other)
        international_package = next((other / 'storage/conversations/workbuddy_ai').glob('*.zip'))
        international_restore = json.loads(run('restore-session', str(international_package), '--cwd', str(other),
                                              device_root=other))
        assert international_restore['ok']
        assert 'portable fixture' in run('export', 'workbuddy_ai', 'international-fixture', device_root=other)
        assert run(*restore_args, device_root=other, failure=True)
        yuanbao_package = next((other / 'storage/conversations/yuanbao').glob('*.zip'))
        yuanbao_args = ('restore-session', str(yuanbao_package), '--cwd', str(other))
        yuanbao_plan = json.loads(run(*yuanbao_args, '--dry-run', device_root=other))
        assert yuanbao_plan['mode'] == 'yuanbao-export-json'
        restored = json.loads(run(*yuanbao_args, '--preview-token', yuanbao_plan['token'], device_root=other))
        markdown = run('export', 'yuanbao', restored['to']['id'], device_root=other)
        assert '元宝 portable answer' in markdown and 'yuanbao reasoning' in markdown
        assert 'unselected private' not in markdown
        run(*yuanbao_args, device_root=other, failure=True)
        copied = json.loads(run(*yuanbao_args, '--session-id', 'yuanbao-copy', device_root=other))
        assert copied['to']['native_id'] == 'yuanbao-copy'
        for agent, sample in context_samples.items():
            context_package = next((other / 'storage/conversations' / agent).glob('*.zip'))
            args = ('restore-session', str(context_package))
            context_plan = json.loads(run(*args, '--dry-run', device_root=other))
            restored = json.loads(run(*args, '--preview-token', context_plan['token'], device_root=other))
            assert Path(restored['to']['path']).parent == other.resolve() / 'imports' / agent
            if agent in other_homes:
                assert not list(Path(other_homes[agent]).iterdir())
            assert sample in run('export', agent, restored['to']['id'], device_root=other)
        print('PASS: local session and file conversion, Grok and Google snapshots restored outside native stores')
        skill_package = next((other / 'storage/skills/workbuddy').glob('*.zip'))
        target_skills = other / 'skills'
        skill_args = ('restore-skill', str(skill_package), '--skills-dir', str(target_skills))
        run(*skill_args, device_root=other)
        assert (target_skills / 'fixture-skill/resources/data.bin').read_bytes() == bytes(range(256))
        assert run(*skill_args, device_root=other, failure=True)
        # Exercise the exact frozen worker, dynamic CLI choices and hash gate.
        plugin = root / 'plaintext_adapter.py'
        shutil.copyfile(ROOT / 'examples/plaintext_adapter.py', plugin)
        (root / 'example-conversations').mkdir()
        (root / 'example-conversations/example.txt').write_text('plugin fixture 中文', encoding='utf-8')
        assert json.loads(run('plugins', 'enable', 'plaintext', str(plugin)))['community']
        assert 'plugin fixture 中文' in run('export', 'plaintext', 'example.txt')
        assert json.loads(run('index','--source','plaintext','--no-packages'))['ok']
        assert len(json.loads(run('search','plugin fixture 中文','--source','plaintext'))['results'])==1
        run('transfer', 'plaintext', 'example.txt', '--to', 'claude', '--cwd', str(root), '--json')
        plugin.write_text(plugin.read_text(encoding='utf-8') + '\n# changed\n', encoding='utf-8')
        assert '已改变' in run('export', 'plaintext', 'example.txt', failure=True)
        run('plugins', 'disable', 'plaintext')
        local = root / 'codex-local'; local.mkdir()
        run('device-config', '--agent', 'codex', '--home', str(local))
        assert json.loads(run('sources', '--json'))
        assert 'codex-local' not in (root / 'config.json').read_text(encoding='utf-8')
        print('PASS: frozen FTS5 Chinese/mixed search, thought purge, workflow drafts and relocated corpus; preview/token, formats, plugin, device and storage restore')
        # Run behind an occupied port to exercise the real packaged process.
        with socket.socket() as old:
            old.bind(('127.0.0.1', 0)); old.listen()
            port = old.getsockname()[1]
            if port > 65530:
                raise AssertionError('Ephemeral port too close to maximum; retry the build')
            process = subprocess.Popen([str(binary), 'serve', '--port', str(port), '--no-browser'], env=env,
                                       cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 60
                actual = None
                while time.monotonic() < deadline and actual is None:
                    if process.poll() is not None:
                        raise AssertionError(process.stderr.read().decode('utf-8', 'replace'))
                    for candidate in range(port + 1, port + 6):
                        try:
                            with opener.open('http://127.0.0.1:%d/' % candidate, timeout=.2) as response:
                                if response.headers.get('Server', '').startswith('AgentRelay/'):
                                    assert b'selectAllSessions' in response.read()
                                    actual = candidate
                                    break
                        except (OSError, http.client.HTTPException):
                            pass
                    if actual is None:
                        time.sleep(.1)
                assert actual, 'Packaged HTTP server did not start'
                with opener.open('http://127.0.0.1:%d/' % actual, timeout=5) as response:
                    page = response.read().decode('utf-8')
                assert '<script>' not in page, 'Page should only load external scripts'
                assets = re.findall(r'(?:src|href)="/static/([^"]+)"', page)
                assert 'app-core.js' in assets and assets[-1] == 'app-start.js', assets
                for asset in assets:
                    with opener.open('http://127.0.0.1:%d/static/%s' % (actual, asset), timeout=5) as response:
                        assert response.status == 200 and response.read(), 'Packaged page asset missing: ' + asset
                with opener.open('http://127.0.0.1:%d/static/workflow.css' % actual, timeout=5) as response:
                    assert b'.task-panel' in response.read(), 'Packaged task stylesheet missing'
                catalogs = {}
                for language in ('zh', 'en'):
                    with opener.open('http://127.0.0.1:%d/static/locales.%s.json' % (actual, language), timeout=5) as response:
                        assert response.headers.get_content_type() == 'application/json'
                        catalogs[language] = json.load(response)
                with opener.open('http://127.0.0.1:%d/static/i18n.js' % actual, timeout=5) as response:
                    javascript = response.read().decode('utf-8')
                invalid = urllib.request.Request('http://127.0.0.1:%d/api/preview' % actual, data=b'{}',
                                                 headers={'Content-Type': 'application/json'})
                try:
                    opener.open(invalid, timeout=5).close()
                    raise AssertionError('Empty preview request must fail')
                except urllib.error.HTTPError as response:
                    with response:
                        assert response.code == 400
                        error = json.load(response)
                # Execute the shipped translator with the shipped catalogs and a real
                # frozen-server error. Node is a build-time check, never a user dependency.
                check = """const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const data=JSON.parse(fs.readFileSync(0,'utf8'));const context=vm.createContext({});
vm.runInContext(data.javascript,context);const i=context.RelayI18n;
i.configure(data.catalogs.zh,data.catalogs.en);
assert.equal(i.message('zh',data.error.error_message),data.error.error);
assert.equal(i.message('en',data.error.error_message),data.catalogs.en[data.error.error_message.code]);
assert.notEqual(i.message('en',data.error.error_message),data.error.error);
"""
                subprocess.run(['node', '-e', check], input=json.dumps(dict(javascript=javascript, catalogs=catalogs, error=error)),
                               text=True, encoding='utf-8', check=True, timeout=15)
                request = urllib.request.Request('http://127.0.0.1:%d/api/shutdown' % actual, data=b'{}',
                                                 headers={'Content-Type': 'application/json'})
                with opener.open(request, timeout=5) as response:
                    assert json.load(response)['ok']
                assert process.wait(timeout=20) == 0
            finally:
                if process.poll() is None:
                    process.terminate(); process.wait(timeout=10)
                process.stderr.close()
        # New batch exports must also work inside the frozen runtime, without
        # a host Python/Node installation or access to real client histories.
        from relay import backup
        backup_skill = Path(source.root) / 'skills' / 'backup-fixture'
        backup_skill.mkdir(parents=True)
        (backup_skill / 'SKILL.md').write_text('---\nname: backup-fixture\n---\nSynthetic\n', encoding='utf-8')
        full = json.loads(run('backup', '--agents', 'workbuddy', 'workbuddy_ai'))
        assert full['ok'] and Path(full['path']).is_file(), full
        sessions = json.loads(run('backup', '--mode', 'sessions', '--agents', 'workbuddy'))
        assert sessions['ok'] and not backup.inspect(sessions['path'])['skill_agents']
        reading = json.loads(run('backup', '--mode', 'markdown', '--agents', 'workbuddy', '--no-thinking'))
        assert reading['ok'] and Path(reading['path']).is_file()
        summary = backup.inspect(full['path'])
        mapping = root / 'backup-mapping.json'
        mapping.write_text(json.dumps({'projects': {path: str(other) for path in summary['projects']},
                                       'conflict': 'copy'}), encoding='utf-8')
        batch_args = ('import-backup', full['path'], '--mapping', str(mapping))
        plan = json.loads(run(*batch_args, '--dry-run', device_root=other))
        assert plan['ready'] and not plan['blocked'], plan
        imported = json.loads(run(*batch_args, '--preview-token', plan['token'], device_root=other))
        assert imported['ok'] and imported['restored'], imported
        assert list((Path(other_homes['workbuddy']) / 'skills').glob('backup-fixture-*/SKILL.md'))
        assert not json.loads(run(*batch_args, '--dry-run', device_root=other))['ready']
        print('PASS: three backup modes and token-confirmed batch native/Skill import (PATH empty)')
        print('PASS: standalone CLI, Zstd DSH import, shared portable storage, occupied-port HTTP and exit (PATH empty)')


def smoke_relocation(binary):
    """Move the complete native distribution, not just its data override."""
    binary = Path(binary).resolve()
    distribution = binary.parents[3] if binary.parent.name == 'MacOS' else binary.parent
    relative_binary = binary.relative_to(distribution)
    with tempfile.TemporaryDirectory(prefix='AgentRelay move 中文 ') as temporary:
        parent = Path(temporary).resolve()
        root = parent / 'before'
        shutil.copytree(distribution, root, symlinks=True)
        homes = {name: 'fixtures/' + name for name in registry._ADAPTERS}
        for home in homes.values():
            (root / home).mkdir(parents=True, exist_ok=True)
        (root / 'config.json').write_text(json.dumps({'agent_homes': homes, 'open_browser': False}), encoding='utf-8')
        conversation = ir.Conversation(title='Moved portable fixture', cwd=str(parent), turns=[
            ir.Turn(ir.USER, [ir.Block.text_block('portable relocation marker')]),
            ir.Turn(ir.ASSISTANT, [ir.Block.text_block('ready')])])
        WorkBuddyAdapter(home=str(root / homes['workbuddy'])).write(conversation, session_id='relocation')
        env = fixture_environment(parent / 'profile')

        def run(*args):
            result = subprocess.run([str(root / relative_binary), *args], cwd=parent, env=env,
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            assert result.returncode == 0, result.stdout + result.stderr
            return json.loads(result.stdout)

        assert Path(run('device-config')['data_root']) == root
        stored = run('store-sessions', 'workbuddy', 'relocation')
        assert stored['ok'] and len(stored['stored']) == 1
        assert run('index', '--source', 'workbuddy')['ok']
        packages = {p.relative_to(root): p.read_bytes() for p in (root / 'storage').rglob('*.zip')}
        shared_config = (root / 'config.json').read_bytes()
        shutil.move(str(root), parent / 'after 中文 new mount')
        root = parent / 'after 中文 new mount'
        assert not (parent / 'before').exists()
        assert Path(run('device-config')['data_root']) == root
        assert run('list', 'workbuddy', '--json')[0]['id'] == 'relocation'
        assert run('search', 'relocation')['results']
        listed = run('stored-sessions', '--agent', 'workbuddy')['packages']
        assert len(listed) == 1 and Path(listed[0]['path']).is_file()
        assert run('restore-session', listed[0]['path'], '--cwd', str(parent), '--session-id', 'relocated-copy')['ok']
        assert (root / 'config.json').read_bytes() == shared_config
        assert all((root / path).read_bytes() == data for path, data in packages.items())
        assert (root / 'logs' / 'operations.jsonl').is_file()
        print('PASS: entire native distribution moved; relative config, archives, offline search and restore (PATH empty)')


if __name__ == '__main__':
    smoke(sys.argv[1])
    smoke_relocation(sys.argv[1])
