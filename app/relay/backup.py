"""Portable multi-agent backups built from the existing verified native packages."""
import hashlib
import os
import re
import tempfile
import uuid
from collections import Counter
from datetime import date
from io import BytesIO
from pathlib import Path

from . import archive, native_import, preview, registry, sensitive, session_store, skill_store
from .adapters.markdown import render as render_markdown
from .messages import text as message_text, error_text
from .paths import _zstd_lines, iso, parse_iso, validate_session_id

KIND = 'agentrelay-backup'
READING_KIND = 'agentrelay-reading'
MODES = ('all', 'sessions', 'markdown')
MAX_UPLOAD = archive.MAX_TOTAL + archive.MAX_MANIFEST + 4 * 1024 * 1024


def _fail(code):
    raise ValueError(message_text('msg.backup_' + code))


def _notify(progress, processed, errors):
    if progress:
        progress({'processed': processed, 'errors': list(errors)})


def _item_fingerprint(manifest, origin=None):
    session = manifest.get('session')
    identity = ([manifest['agent'], manifest.get('source'), session.get('selection_id') or session['id']]
                if session is not None else [manifest['agent'], 'skill', manifest['skill']['name']])
    stable = {key: manifest[key] for key in ('files', 'session', 'skill', 'entry', 'root_count') if key in manifest}
    stable['files'] = sorted(stable['files'], key=lambda row: row['path'])
    return preview.fingerprint([origin, identity] if origin else identity), preview.fingerprint(stable)


def _baseline(path):
    if not path:
        return {}, None
    manifest, _ = _read(path)
    if manifest.get('errors'):
        _fail('baseline_incomplete')
    fingerprint = preview.fingerprint(manifest)
    snapshot = manifest.get('snapshot', {})
    if (not isinstance(snapshot, dict) or any(
            not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', key) or
            not re.fullmatch(r'[0-9a-f]{64}', value) for key, value in snapshot.items())):
        _fail('invalid_package')
    current = dict(_item_fingerprint(item['manifest'], item.get('origin')) for item in manifest['items'])
    if any(key in snapshot and snapshot[key] != value for key, value in current.items()):
        _fail('invalid_package')
    return {**snapshot, **current}, fingerprint


def export(mode='all', agents=None, include_thinking=True, progress=None, cancel=None, lang='zh',
           *, project='', since='', baseline='', redact_secrets=False):
    if mode not in MODES or type(include_thinking) is not bool or type(redact_secrets) is not bool:
        _fail('invalid_options')
    agents = list(registry._ADAPTERS) if agents is None else agents
    if (not isinstance(agents, list) or not agents or
            any(not isinstance(a, str) or a not in registry._ADAPTERS for a in agents)):
        _fail('invalid_agents')
    if any(not isinstance(value, str) for value in (project, since, baseline)) or (baseline and mode == 'markdown'):
        _fail('invalid_options')
    try:
        cutoff = parse_iso(date.fromisoformat(since).isoformat() + 'T00:00:00Z') if since else None
    except ValueError:
        _fail('invalid_options')
    previous, parent = _baseline(baseline)
    snapshot = dict(previous)
    scope = project.strip().replace('\\', '/').casefold()
    unchanged = 0
    finding_sessions, finding_total, finding_unscanned = 0, 0, 0
    files, items, errors, seen = {}, [], [], set()
    codex_titles = None
    total = 0

    def _record_findings(hits):
        nonlocal finding_sessions, finding_total
        if hits:
            finding_sessions += 1
            finding_total += hits

    def _decode_member_text(name, data):
        if not name.endswith('.zstd'):
            return data.decode('utf-8', 'ignore'), False
        try:
            import zstandard as zstd
        except ImportError:
            return '', True
        try:
            decoded = bytearray()
            offset = 0
            while offset < len(data):
                decoder = zstd.ZstdDecompressor(max_window_size=archive.MAX_FILE).decompressobj()
                while offset < len(data) and not decoder.eof:
                    # Cap input slice to 64 bytes so even maximally packed RLE blocks expand to <= 2 MiB per call.
                    chunk = data[offset:offset + 64]
                    offset += len(chunk)
                    out = decoder.decompress(chunk)
                    if len(decoded) + len(out) > archive.MAX_FILE:
                        return '', True
                    decoded.extend(out)
                if not decoder.eof:
                    return '', True
                offset -= len(decoder.unused_data)
            return decoded.decode('utf-8', 'ignore'), False
        except (zstd.ZstdError, ValueError):
            return '', True

    def add(agent, kind, source, read=None, *, adapter=None):
        nonlocal total, unchanged, finding_unscanned
        path = source.path if kind == 'session' else source
        # One physical JSON export or SQLite database may hold many sessions.
        entry = source.id if kind == 'session' and agent in ('yuanbao', 'dsh_sqlite') else None
        identity = (kind, str(Path(path).resolve()), entry)
        if identity in seen:
            return
        key = uuid.uuid4().hex
        if mode == 'markdown':
            conv = read()
            if scope and scope not in (conv.cwd or '').replace('\\', '/').casefold():
                raise ValueError(message_text('err.session_changed_during_scan'))
            if conv.truncated:
                _fail('incomplete')
            if redact_secrets:
                conv = sensitive.redact_conversation(conv)
            else:
                _record_findings(sensitive.scan_conversation(conv)['total'])
            text = render_markdown(conv, include_thinking=include_thinking, lang=lang)
            if redact_secrets:
                text = sensitive.redact_text(text)
            content = {'conversations/%s/%s.md' % (agent, key): (text.encode('utf-8'), False)}
            item = {'key': key, 'agent': agent, 'title': conv.title, 'id': source.id}
            if redact_secrets:
                item.update(title=sensitive.redact_text(conv.title), id=sensitive.redact_text(source.id))
        else:
            if kind == 'session':
                titles = codex_titles if agent == 'codex' else None
                _, manifest, native = session_store.collect_session(
                    agent, source.id, read=read, source=adapter, codex_titles=titles)
                source.check_current()
                if scope and scope not in (manifest['session'].get('cwd') or '').replace('\\', '/').casefold():
                    raise ValueError(message_text('err.session_changed_during_scan'))
            else:
                _, manifest, native = skill_store.collect_skill(agent, source)
            metadata, _ = archive.prepare_manifest(manifest, native)
            origin = preview.fingerprint(str(Path(path).resolve()) if kind == 'skill' else str(adapter.home))
            entry_key, stamp = _item_fingerprint(metadata, origin)
            legacy_key, _ = _item_fingerprint(metadata)
            if previous.get(entry_key, previous.get(legacy_key)) == stamp:
                unchanged += 1
                seen.add(identity)
                return
            if baseline:
                snapshot[entry_key] = stamp
            if kind == 'session':
                hits = 0
                for name, (data, _) in native.items():
                    if agent == 'codex' and name.endswith('.jsonl.zst'):
                        from .adapters.codex import MAX_SCAN_BYTES
                        try:
                            for line in _zstd_lines(BytesIO(data), MAX_SCAN_BYTES):
                                hits += len(sensitive.scan_text(line.decode('utf-8')))
                        except ValueError:
                            finding_unscanned += 1
                        continue
                    text_data, skipped_scan = _decode_member_text(name, data)
                    if skipped_scan:
                        finding_unscanned += 1
                    elif text_data:
                        hits += len(sensitive.scan_text(text_data))
                _record_findings(hits)
            content = {'items/%s/%s' % (key, name): data for name, data in native.items()}
            item = {'key': key, 'origin': origin, 'manifest': metadata}
        size = sum(len(data) for data, executable in content.values())
        if (any(len(data) > archive.MAX_FILE for data, executable in content.values()) or
                total + size > archive.MAX_TOTAL or len(files) + len(content) > archive.MAX_FILES):
            _fail('limit')
        files.update(content)
        total += size
        items.append(item)
        seen.add(identity)
        _notify(progress, len(items), errors)

    for agent in dict.fromkeys(agents):
        if cancel and cancel.is_set():
            return {'ok': False, 'canceled': True, 'processed': len(items), 'errors': errors}
        try:
            # A directory change in another tab applies to the next scan. Keep
            # this scan, its native files, Skills and incremental origin together.
            source = registry.get(agent)
            if agent == 'codex' and mode != 'markdown':
                codex_titles = session_store.title_snapshot(source)
            names = codex_titles.names if agent == 'codex' and codex_titles else None
            for row, read in registry.session_readers(source, lambda: cancel and cancel.is_set(), codex_names=names):
                if cancel and cancel.is_set():
                    return {'ok': False, 'canceled': True, 'processed': len(items), 'errors': errors}
                project_path = (row.cwd or '').replace('\\', '/').casefold()
                if scope and scope not in project_path:
                    continue
                stamp = row.updated_ms or row.created_ms
                if cutoff is not None and stamp is not None and stamp < cutoff:
                    continue
                try:
                    if not row.readable:
                        raise ValueError(row.error or message_text('msg.session_unreadable'))
                    add(agent, 'session', row, read, adapter=source)
                except (OSError, ValueError, KeyError) as exc:
                    # Capacity errors abort instead of labelling a truncated
                    # archive as a complete backup.
                    if exc.args and getattr(exc.args[0], 'code', '') == 'msg.backup_limit':
                        raise
                    errors.append({'agent': agent, 'id': row.id, 'error': error_text(exc)})
            if cancel and cancel.is_set():
                return {'ok': False, 'canceled': True, 'processed': len(items), 'errors': errors}
            if mode == 'all' and 'skill_store' in source.info().get('capabilities', []):
                discovered = skill_store.discover_skills(agent, source=source)
                errors.extend(dict(row, agent=agent) for row in discovered['errors'])
                for row in discovered['skills']:
                    if cancel and cancel.is_set():
                        return {'ok': False, 'canceled': True, 'processed': len(items), 'errors': errors}
                    try:
                        add(agent, 'skill', row['path'])
                    except (OSError, ValueError, KeyError) as exc:
                        if exc.args and getattr(exc.args[0], 'code', '') == 'msg.backup_limit':
                            raise
                        errors.append({'agent': agent, 'path': row['path'], 'error': error_text(exc)})
        except (OSError, ValueError, KeyError) as exc:
            if exc.args and getattr(exc.args[0], 'code', '') == 'msg.backup_limit':
                raise
            errors.append({'agent': agent, 'error': error_text(exc)})
    if codex_titles:
        try:
            codex_titles.check_current()
        except (OSError, ValueError) as exc:
            errors.append({'agent': 'codex', 'error': error_text(exc)})
            return {'ok': False, 'processed': 0, 'errors': errors, 'unchanged': unchanged}
    if not items:
        return {'ok': bool(baseline and not errors), 'processed': 0, 'errors': errors, 'empty': True, 'unchanged': unchanged}
    if cancel and cancel.is_set():
        return {'ok': False, 'canceled': True, 'processed': len(items), 'errors': errors}
    key = uuid.uuid4().hex
    if mode == 'markdown' and redact_secrets:
        errors = [{k: sensitive.redact_text(v) if isinstance(v, str) else v for k, v in row.items()} for row in errors]
    manifest = {'kind': READING_KIND if mode == 'markdown' else KIND,
                'mode': mode, 'created_at': iso(), 'items': items, 'errors': errors}
    findings = {'sessions': finding_sessions, 'total': finding_total, 'unscanned': finding_unscanned}
    if finding_total or finding_unscanned:
        manifest['findings'] = findings
    if parent:
        manifest.update(baseline=parent, snapshot=snapshot)
    result = archive.write_package(archive.storage_root() / 'backups' / (key + '.zip'), manifest, files)
    return {'ok': not errors, 'id': key, 'path': result['path'], 'processed': len(items), 'errors': errors,
            'download': '/api/backup-download?id=' + key, 'unchanged': unchanged,
            'findings': findings}


def download_path(key):
    if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{32}', key):
        _fail('invalid_package')
    # Resolve an existing server-owned entry, never construct a path from HTTP input.
    for path in (archive.storage_root() / 'backups').iterdir():
        if path.name == key + '.zip':
            if archive.is_link(path) or not path.is_file():
                _fail('invalid_package')
            return path
    raise FileNotFoundError(message_text('msg.backup_invalid_package'))


def receive(stream, length):
    if type(length) is not int or not 0 < length <= MAX_UPLOAD:
        _fail('limit')
    key = uuid.uuid4().hex
    root = archive.storage_root() / 'backups'
    root.mkdir(parents=True, exist_ok=True)
    path = root / (key + '.zip')
    try:
        with path.open('xb') as output:
            remaining = length
            while remaining:
                data = stream.read(min(1024 * 1024, remaining))
                if not data:
                    _fail('invalid_package')
                output.write(data)
                remaining -= len(data)
        summary = inspect(path)
        return dict(summary, path=str(path), id=key)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _read(package):
    manifest, files = archive.read_package(package)
    if manifest.get('kind') == READING_KIND:
        _fail('reading_only')
    items = manifest.get('items')
    if manifest.get('kind') != KIND or manifest.get('mode') not in ('all', 'sessions') or not isinstance(items, list) or not items:
        _fail('invalid_package')
    used, keys = set(), set()
    for item in items:
        if not isinstance(item, dict):
            _fail('invalid_package')
        key, inner = item.get('key'), item.get('manifest')
        if (not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{32}', key) or key in keys or
                not isinstance(inner, dict) or type(inner.get('version')) is not int or inner['version'] != 1 or
                inner.get('kind') not in (session_store.KIND, skill_store.KIND) or
                not isinstance(inner.get('agent'), str) or inner['agent'] not in registry._ADAPTERS):
            _fail('invalid_package')
        if 'origin' in item and (not isinstance(item['origin'], str) or not re.fullmatch(r'[0-9a-f]{64}', item['origin'])):
            _fail('invalid_package')
        keys.add(key)
        rows = inner.get('files')
        if not isinstance(rows, list) or not rows:
            _fail('invalid_package')
        for row in rows:
            if not isinstance(row, dict):
                _fail('invalid_package')
            name = 'items/%s/%s' % (key, archive.safe_name(row.get('path')))
            if name not in files or name in used:
                _fail('invalid_package')
            data, executable = files[name]
            if (type(row.get('size')) is not int or row['size'] != len(data) or
                    row.get('sha256') != hashlib.sha256(data).hexdigest() or
                    type(row.get('executable')) is not bool or row['executable'] != executable):
                _fail('invalid_package')
            used.add(name)
        field = 'session' if inner['kind'] == session_store.KIND else 'skill'
        if not isinstance(inner.get(field), dict) or not isinstance(inner[field].get('id' if field == 'session' else 'name'), str):
            _fail('invalid_package')
        if field == 'session' and any(inner[field].get(name) is not None and not isinstance(inner[field][name], str)
                                      for name in ('cwd', 'title', 'native_id')):
            _fail('invalid_package')
        if field == 'skill' and ('skill/SKILL.md' not in {row['path'] for row in rows} or
                                any(not row['path'].startswith('skill/') for row in rows)):
            _fail('invalid_package')
        if manifest['mode'] == 'sessions' and field != 'session':
            _fail('invalid_package')
    if used != set(files):
        _fail('invalid_package')
    if not isinstance(manifest.get('errors', []), list) or any(not isinstance(row, dict) for row in manifest.get('errors', [])):
        _fail('invalid_package')
    return manifest, files


def inspect(package):
    manifest, files = _read(package)
    projects, skills = set(), set()
    counts = Counter()
    for item in manifest['items']:
        inner = item['manifest']
        counts[inner['agent']] += 1
        if inner['kind'] == session_store.KIND:
            projects.add(inner['session'].get('cwd') or '')
        else:
            skills.add(inner['agent'])
    errors = manifest.get('errors', [])
    sessions = sum(item['manifest']['kind'] == session_store.KIND for item in manifest['items'])
    health = {'sessions': sessions, 'skills': len(manifest['items']) - sessions,
              'files': len(files), 'bytes': sum(len(data) for data, _ in files.values()),
              'missing': len(errors), 'agents': dict(counts), 'incremental': bool(manifest.get('baseline'))}
    if isinstance(manifest.get('findings'), dict):
        health['findings'] = manifest['findings']
    return {'ok': True, 'count': len(manifest['items']), 'mode': manifest['mode'],
            'health': health,
            'projects': sorted(projects), 'skill_agents': sorted(skills), 'errors': manifest.get('errors', [])}


def list_backups(limit=30):
    root = archive.storage_root() / 'backups'
    if not root.is_dir():
        return []
    rows = []
    for path in root.glob('*.zip'):
        try:
            if archive.is_link(path) or not path.is_file():
                continue
            manifest, _ = archive.read_package(path, full=False)
            if manifest.get('kind') not in (KIND, READING_KIND):
                continue
            rows.append({
                'id': path.stem,
                'path': str(path),
                'kind': manifest.get('kind'),
                'mode': manifest.get('mode', 'all'),
                'created_at': manifest.get('created_at', ''),
                'count': len(manifest.get('items', [])),
                'incremental': bool(manifest.get('baseline')),
            })
        except (OSError, ValueError, KeyError):
            continue
    rows.sort(key=lambda r: r['created_at'], reverse=True)
    return rows[:limit]


def _options(options):
    options = {} if options is None else options
    if not isinstance(options, dict) or set(options) - {'projects', 'skills', 'conflict'}:
        _fail('invalid_options')
    for key in ('projects', 'skills'):
        value = options.get(key, {})
        if not isinstance(value, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in value.items()):
            _fail('invalid_options')
    if options.get('conflict', 'skip') not in ('skip', 'copy'):
        _fail('invalid_options')
    return options


def _members(item, files):
    prefix = 'items/' + item['key'] + '/'
    return {row['path']: files[prefix + row['path']] for row in item['manifest']['files']}


def _plan(manifest, files, options):
    options = _options(options)
    rows, targets, existing = [], {}, {}
    with tempfile.TemporaryDirectory(prefix='relay-backup-preview-') as temporary:
        for item in manifest['items']:
            inner, key = item['manifest'], item['key']
            agent = inner['agent']
            is_session = inner['kind'] == session_store.KIND
            row = {'key': key, 'agent': agent, 'kind': 'session' if is_session else 'skill', 'status': 'ready'}
            try:
                target = registry.get(agent)
                targets[agent] = str(target.restored_home) if getattr(target, "portable_context", False) else target.home
                if is_session:
                    session = inner['session']
                    row.update(title=session.get('title') or session['id'], original_cwd=session.get('cwd') or '')
                    row['cwd'] = options.get('projects', {}).get(row['original_cwd'], row['original_cwd'])
                    if options.get('conflict') == 'copy':
                        row['session_id'] = str(uuid.uuid5(uuid.NAMESPACE_URL, preview.fingerprint(manifest) + key + target.home))
                    else:
                        row['session_id'] = None
                    is_cli = agent == 'codebuddy' and session['id'].startswith('cli:')
                    if agent == 'dsh':
                        from .adapters.dsh import read_records
                        entry = archive.safe_name(inner.get('entry'))
                        data, _ = files['items/%s/%s' % (key, entry)]
                        path = Path(temporary) / (uuid.uuid4().hex + ('.zstd' if entry.endswith('.zstd') else '.jsonl'))
                        path.write_bytes(data)
                        header = read_records(str(path))[0]
                        row.update(native_id=header['id'], parent=header.get('parentSession'), origin=header.get('origin'))
                    elif is_cli and not row['session_id']:
                        # v1 packages store a path-qualified selector in native_id.
                        # Apply the same ID precedence as native restore, even after a project move.
                        entry = archive.safe_name(inner.get('entry'))
                        raw, _ = files['items/%s/%s' % (key, entry)]
                        records = native_import._jsonl_objects(raw, allow_final_record=True)
                        row['native_id'] = validate_session_id(native_import._find_native_id(records, Path(entry).stem))
                    bucket = 'codebuddy-cli' if is_cli else agent
                    if bucket not in existing:
                        if is_cli:
                            existing[bucket] = target.existing_cli_ids()
                        elif agent == 'dsh':
                            existing[bucket] = {target.read(r.id).meta['header']['id'] for r in target.discover() if r.readable}
                        else:
                            existing[bucket] = {value for r in target.discover() for value in (r.id, r.native_id) if value}
                    sid = row['session_id'] or row.get('native_id') or session.get('native_id') or session['id']
                    if is_cli:
                        sid = os.path.normcase(sid)
                    if sid in existing[bucket] or (session['id'] in existing[bucket] and not row['session_id']):
                        row['status'] = 'skip'
                        row['reason'] = message_text('msg.backup_exists')
                    else:
                        data = session_store.SessionPackage(inner, _members(item, files))
                        if data.context_conversation is None and not Path(row['cwd']).is_absolute():
                            _fail('project_required')
                        # The shared native preview validates directory existence
                        # and Windows path rules before any target writes.
                        plan = preview.package_report(data, row['cwd'], row['session_id'], 'none')
                        if plan['blockers']:
                            raise ValueError(plan['blockers'][0])
                        existing[bucket].add(sid)
                else:
                    row['title'] = inner['skill']['name']
                    row['skills_dir'] = options.get('skills', {}).get(agent) or None
                    root = skill_store.skill_roots(agent, row['skills_dir'])[0]
                    row['name'] = skill_store.skill_name(row['title'] + ('-' + key[:8] if options.get('conflict') == 'copy' else ''))
                    row['destination'] = str(root / row['name'])
                    if Path(row['destination']).exists() or Path(row['destination']).is_symlink():
                        row['status'] = 'skip'
                        row['reason'] = message_text('msg.backup_exists')
            except (OSError, ValueError, KeyError) as exc:
                row.update(status='blocked', reason=error_text(exc))
            rows.append(row)
        rows = _order_dsh(rows, options)
    return {'ok': True, 'rows': rows, 'errors': manifest.get('errors', []),
            'token': preview.fingerprint({'manifest': manifest, 'options': options, 'targets': targets, 'rows': rows}),
            **{name: sum(row['status'] == name for row in rows) for name in ('ready', 'skip', 'blocked')}}


def _order_dsh(rows, options):
    """Read dependencies from verified payloads; restore parents before children."""
    pending, ordered = [], []
    for row in rows:
        if row['agent'] != 'dsh' or row['kind'] != 'session' or row['status'] != 'ready':
            ordered.append(row)
            continue
        try:
            if (row['origin'] == 'subagent' or
                    (row['parent'] and options.get('conflict') == 'copy')):
                _fail('dsh_dependency')
            pending.append(row)
        except (OSError, ValueError, KeyError) as exc:
            row.update(status='blocked', reason=error_text(exc))
            ordered.append(row)
    if not pending:
        return ordered
    target = registry.get('dsh')
    available = {target.read(r.id).meta['header']['id'] for r in target.discover() if r.readable}
    while pending:
        ready = [row for row in pending if not row['parent'] or row['parent'] in available]
        if not ready:
            for row in pending:
                row.update(status='blocked', reason=message_text('msg.backup_dsh_dependency'))
            ordered.extend(pending)
            break
        for row in ready:
            ordered.append(row)
            pending.remove(row)
            if not row['session_id']:
                available.add(row['native_id'])
    return ordered


def plan(package, options=None):
    manifest, files = _read(package)
    return _plan(manifest, files, options)


def restore(package, options=None, preview_token=None, progress=None, cancel=None):
    manifest, files = _read(package)
    report = _plan(manifest, files, options)
    if not preview_token:
        _fail('confirm')
    preview.check_token(preview_token, report['token'])
    if report['blocked']:
        _fail('blocked')
    results, skipped, errors = [], [], []
    items = {item['key']: item for item in manifest['items']}
    for row in report['rows']:
        if cancel and cancel.is_set():
            return {'ok': False, 'canceled': True, 'restored': results, 'skipped': skipped, 'errors': errors}
        if row['status'] == 'skip':
            skipped.append(row)
            continue
        try:
            item = items[row['key']]
            inner, members = item['manifest'], _members(item, files)
            if row['kind'] == 'session':
                result = session_store.restore_package(session_store.SessionPackage(inner, members), package,
                                                       row['cwd'], row['session_id'], 'none')
            else:
                result = skill_store.restore_package(inner, members, row['agent'], row['skills_dir'], row['name'])
            results.append({'key': row['key'], 'agent': row['agent'], 'title': row['title'], 'result': result})
        except (OSError, ValueError, KeyError) as exc:
            errors.append({'key': row['key'], 'agent': row['agent'], 'title': row['title'], 'error': error_text(exc)})
        _notify(progress, len(results) + len(skipped) + len(errors), errors)
    return {'ok': not errors, 'restored': results, 'skipped': skipped, 'errors': errors}
