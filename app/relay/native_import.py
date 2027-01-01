"""Migrate native artifacts between Windows and Ubuntu stores in both directions.

This is intentionally separate from an IR writer: native records, unknown
fields, branch history and tool arguments are retained instead of synthesized.
It never launches an agent or copies account configuration.
"""
from __future__ import annotations

from .messages import text as message_text

import copy
import contextlib
import datetime as dt
import json
import os
import ntpath
import platform
import re
import shlex
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

from .adapters.base import _norm_cwd
from .adapters.codebuddy import _CodeBuddyCliWriter
from .adapters.dsh import read_records
from .paths import read_bounded, read_jsonl, atomic_write, ensure_directory, validate_session_id
from . import oplog
from .windows import WindowsSource

MAX_BYTES = 32 * 1024 * 1024


def _jsonl(path, *, allow_final_record=False):
    if str(path).endswith('.jsonl.zst') or (Path(path).name.startswith('rollout-') and Path(path).stat().st_size > MAX_BYTES):
        from .adapters.codex import MAX_SCAN_BYTES
        if not str(path).endswith('.zst'):
            with Path(path).open('rb') as source:
                source.seek(-1, 2)
                if source.read(1) != b'\n':
                    raise ValueError(message_text('err.native_session_last_line_is_incomplete_close_the_source_app_and_retry'))
        records = []
        for row, truncated in read_jsonl(str(path), MAX_SCAN_BYTES, strict=True):
            if truncated:
                raise ValueError(message_text('err.codex_too_large'))
            records.append(row)
        if not records:
            raise ValueError(message_text('err.invalid_codex_session_metadata'))
        return records
    with Path(path).open('rb') as stream:
        raw = read_bounded(stream, MAX_BYTES)
    return list(_jsonl_objects(raw, allow_final_record=allow_final_record))


def _jsonl_objects(raw, *, allow_final_record=False):
    """Validate native JSONL one line at a time, without retaining all decoded objects."""
    if not raw:
        raise ValueError(message_text('err.native_session_is_empty_or_exceeds_32_mib_complete_migration_is_not_possible'))
    if not raw.endswith(b"\n") and not allow_final_record:
        raise ValueError(message_text('err.native_session_last_line_is_incomplete_close_the_source_app_and_retry'))
    found = False
    for index, line in enumerate(BytesIO(raw)):
        try:
            value = line.decode('utf-8' if index else 'utf-8-sig')
            if not value.strip():
                continue
            row = json.loads(value)
        except (ValueError, RecursionError) as exc:
            raise ValueError(message_text('err.native_session_contains_corrupt_records_migration_stopped')) from exc
        if not isinstance(row, dict):
            raise ValueError(message_text('err.every_native_jsonl_line_must_be_an_object'))
        found = True
        yield row
    if not found:
        raise ValueError(message_text('err.every_native_jsonl_line_must_be_an_object'))


def _project_key(cwd):
    # Claude's official SDK sanitizer and signed 32-bit/base36 path hash.
    # JavaScript regex and charCodeAt both operate on UTF-16 code units.
    # A supplementary character contributes two separators and two hash terms.
    encoded = cwd.encode('utf-16-le', errors='surrogatepass')
    units = [int.from_bytes(encoded[i:i + 2], 'little') for i in range(0, len(encoded), 2)]
    key = ''.join(chr(unit) if unit < 128 and chr(unit).isalnum() else '-' for unit in units)
    if len(key) > 200:
        value = 0
        for unit in units:
            value = (value * 31 + unit) & 0xFFFFFFFF
        value = abs(value if value < 0x80000000 else value - 0x100000000)
        hashed = ""
        while value:
            hashed = "0123456789abcdefghijklmnopqrstuvwxyz"[value % 36] + hashed
            value //= 36
        key = key[:200] + "-" + (hashed or "0")
    return key


@contextmanager
def _exclusive_lock(path):
    path.open("x").close()
    try:
        yield
    finally:
        path.unlink()


def _units(text):
    encoded = text.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)]


def dsh_segment(text):
    if text in (".", ".."):
        return "~002E" * len(text)
    return "".join(chr(code) if code < 128 and re.fullmatch(r"[A-Za-z0-9._-]", chr(code))
                   else f"~{code:04X}" for code in _units(text))


def dsh_project(cwd):
    readable, separator = "", False
    for code in _units(cwd):
        char = chr(code)
        if char in "/\\:":
            if not separator:
                readable += "-"
            separator = True
        else:
            readable += char if code < 128 and re.fullmatch(r"[A-Za-z0-9._-]", char) else f"~{code:04X}"
            separator = False
    return "--" + (readable.lstrip("-") or "root")[:251] + "--"


def _inside(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    return path == root or root in path.parents


def _check_destination(path, source):
    profile = getattr(source, "profile", None)
    if (profile and _inside(path, profile)) or any(
            _inside(path, root) or _inside(root, path) for root in source.roots):
        raise ValueError(message_text('err.target_overlaps_the_source_writing_stopped_fix_user_directory_agent_homes_environment_vari'))


def _map_path(value, old_cwd, new_cwd):
    if not isinstance(value, str) or not old_cwd:
        return value
    normalized = value.replace("\\", "/")
    old = old_cwd.replace("\\", "/").rstrip("/")
    if _norm_cwd(normalized) == _norm_cwd(old):
        return new_cwd
    windows = len(old) > 1 and old[1] == ":"
    candidate, prefix = (normalized.lower(), old.lower()) if windows else (normalized, old)
    if candidate.startswith(prefix + "/"):
        suffix = normalized[len(old):]
        if "\\" in new_cwd and PureWindowsPath(new_cwd).is_absolute():
            return new_cwd.rstrip("/\\") + suffix.replace("/", "\\")
        return new_cwd.rstrip("/") + suffix
    return value


def _metadata(row, old_cwd, cwd, sid, old_id):
    for key in ("cwd", "workingDirectory", "projectPath", "workspaceRoot"):
        if key in row:
            row[key] = _map_path(row[key], old_cwd, cwd)
    for key in ("workspace_roots", "runtime_workspace_roots", "writable_roots"):
        if isinstance(row.get(key), list):
            row[key] = [_map_path(value, old_cwd, cwd) for value in row[key]]
    for key in ("sessionId", "session_id"):
        if key in row and row[key] == old_id:
            row[key] = sid


def _publish_jsonl(path, rows, *, journal=True):
    atomic_write(str(path), [json.dumps(row, ensure_ascii=False) for row in rows], overwrite=False, journal=journal)


def _find_native_id(rows, fallback):
    return next((str(row["sessionId"]) for row in rows if row.get("sessionId")), fallback)


def _native_jsonl(source, target, conv, cwd, requested_id):
    native = source.source
    # Tencent clients can close a complete JSON object without a final LF.
    # Parse all rows strictly before publishing canonical newline-delimited JSON.
    rows = _jsonl(conv.path, allow_final_record=native in ('workbuddy', 'workbuddy_ai', 'codebuddy'))
    if native == "codex" and any(
            r.get("type") == "session_meta" and any((r.get("payload") or {}).get(k) is not None for k in
                                                      ("history_base", "subagent_history_start_ordinal")) for r in rows):
        raise ValueError(message_text('err.codex_dependent_native'))
    old_id = _find_native_id(rows, Path(conv.path).stem) if native in ("workbuddy", "workbuddy_ai", "codebuddy") else conv.id
    sid = validate_session_id(requested_id or old_id)
    if requested_id and native in ("claude", "claude_sdk", "codex"):
        try:
            canonical = str(uuid.UUID(requested_id))
        except ValueError:
            canonical = ""
        if canonical != requested_id.lower():
            raise ValueError(message_text('err.new_claude_sdk_codex_session_ids_must_be_uuids_use_generate_new_id_in_the_web_interface'))
    if native == "codebuddy":
        writer = _CodeBuddyCliWriter(home=target.root)
        path = Path(writer.home) / writer.project_dir_for(cwd) / (sid + ".jsonl")
        # CodeBuddy exposes path-prefixed IDs, so check native file basenames.
        if any(Path(row.path).stem == sid for row in target.discover() if row.id.startswith("cli:")):
            raise FileExistsError(message_text('err.target_codebuddy_cli_session_id_already_exists_choose_a_new_session_id'))
    else:
        if target.find_path(sid):
            raise FileExistsError(message_text('err.target_session_id_already_exists_choose_a_new_session_id'))
        if native in ("claude", "claude_sdk"):
            path = Path(target.home) / target.project_dir_for(cwd) / (sid + ".jsonl")
        elif native == "codex":
            now = dt.datetime.now(dt.timezone.utc)
            path = Path(target.home) / now.strftime("%Y/%m/%d") / f"rollout-{now.strftime('%Y-%m-%dT%H-%M-%S')}-{sid}.jsonl"
        else:
            path = Path(target.home) / target.project_dir_for(cwd) / (sid + ".jsonl")
    for row in rows:
        _metadata(row, conv.cwd, cwd, sid, old_id)
        if isinstance(row.get("meta"), dict):
            _metadata(row["meta"], conv.cwd, cwd, sid, old_id)
        if native == "codex" and row.get("type") in ("session_meta", "turn_context"):
            payload = row.get("payload")
            if not isinstance(payload, dict):
                raise ValueError(message_text('err.invalid_codex_session_metadata'))
            _metadata(payload, conv.cwd, cwd, sid, old_id)
            if row["type"] == "session_meta":
                payload["id"] = sid
                payload["cwd"] = cwd
            else:
                payload["cwd"] = cwd
                if isinstance(payload.get("sandbox_policy"), dict):
                    _metadata(payload["sandbox_policy"], conv.cwd, cwd, sid, old_id)
        elif native == "codex" and row.get("type") == "event_msg":
            event = row.get("payload")
            # Only rewrite references to the very thread we are copying.
            # Fork ancestry and tool arguments can refer to other threads.
            if (isinstance(event, dict) and event.get("type") in ("item_started", "item_completed")
                    and event.get("thread_id") == old_id):
                event["thread_id"] = sid
        elif native in ("claude", "claude_sdk", "workbuddy", "workbuddy_ai", "codebuddy") and "cwd" in row:
            # A record may describe an old working directory; only map matching
            # roots, retaining the history of directory changes.
            _metadata(row, conv.cwd, cwd, sid, old_id)
    _check_destination(path, source)
    if native == "codex":
        entry = None
        source_index = Path(source.adapter.index_path)
        if source_index.is_file() and source_index.stat().st_size:
            for row in _jsonl(source_index):
                if str(row.get("id") or row.get("thread_id")) == conv.id:
                    entry = copy.deepcopy(row)
                    for key in ("id", "thread_id"):
                        if key in entry:
                            entry[key] = sid
        if entry:
            root = Path(target.root)
            ensure_directory(root)
            with _exclusive_lock(root / ".relay-import.publish-lock"):
                index = Path(target.index_path)
                original = index.read_bytes() if index.exists() else b""
                if len(original) > MAX_BYTES:
                    raise ValueError(message_text('err.target_codex_title_index_is_too_large_migration_stopped'))
                current = _jsonl(index) if original else []
                if any(str(row.get("id") or row.get("thread_id")) == sid for row in current):
                    raise FileExistsError(message_text('err.target_codex_title_index_already_contains_this_id_choose_a_new_session_id'))
                _publish_jsonl(path, rows)
                try:
                    if (index.read_bytes() if index.exists() else b"") != original:
                        raise ValueError(message_text('err.codex_title_index_is_changing_close_the_app_and_retry'))
                    separator = b"\n" if original and not original.endswith(b"\n") else b""
                    encoded = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
                    atomic_write(str(index), [original, separator, encoded], encoding=None, append_to=original)
                except BaseException:
                    path.unlink()
                    raise
        else:
            _publish_jsonl(path, rows)
    else:
        _publish_jsonl(path, rows)
    return path, sid


def _native_dsh(source, target, conv, cwd, requested_id, compression):
    rows = read_records(conv.path)
    header = rows[0]
    version = header.get("version")
    seeded_v0 = (version == 0 and type(header.get("seedLength")) is int and header["seedLength"] >= 0
                 and header["seedLength"] + 1 < len(rows)
                 and rows[header["seedLength"] + 1].get("type") == "session/end-seed")
    if version != 4 and not seeded_v0:
        raise ValueError(message_text('err.same_app_dsh_migration_requires_complete_v4_or_a_closed_v0_seed_upgrade_older_generations_'))
    if (type(header.get("delegationDepth")) is not int or header["delegationDepth"] < 0
            or (version == 4 and type(header.get("isSeeded")) is not bool)):
        raise ValueError(message_text('err.native_dsh_header_lacks_valid_delegationdepth_isseeded_cannot_construct_a_resumable_sessio'))
    allowed = {"type", "version", "id", "createdAt", "cwd", "parentSession", "isSeeded",
               "origin", "delegationDepth", "agentPreset"}
    if seeded_v0:
        allowed.add("seedLength")
    if set(header) - allowed or type(header.get("createdAt")) is not int or header["createdAt"] < 0:
        raise ValueError(message_text('err.dsh_header_does_not_match_the_official_v4_native_format'))
    sid = validate_session_id(requested_id) if requested_id else header["id"]
    encoded = dsh_segment(sid)
    if not encoded or len(encoded) > 255:
        raise ValueError(message_text('err.encoded_dsh_session_id_exceeds_the_filename_limit'))
    existing = [target.read(row.id).meta["header"]["id"] for row in target.discover() if row.readable]
    if sid in existing:
        raise FileExistsError(message_text('err.target_dsh_session_id_already_exists_choose_a_new_session_id'))
    if any(Path(path).parent.name == encoded for path, _ in target._candidates()):
        raise FileExistsError(message_text('err.target_dsh_already_has_a_session_directory_with_this_id_unreadable_directories_are_never_o'))
    parent = header.get("parentSession")
    if parent and parent not in existing:
        raise ValueError(message_text('err.this_dsh_session_depends_on_a_parent_session_migrate_the_parent_first_and_keep_its_origina'))
    if header.get("origin") == "subagent":
        raise ValueError(message_text('err.a_dsh_subagent_session_needs_its_complete_parent_relationship_and_cannot_be_imported_alone'))
    header.update(id=sid, cwd=cwd)
    directory = Path(target.home) / dsh_project(cwd) / encoded
    _check_destination(directory, source)
    if directory.exists():
        raise FileExistsError(message_text('err.target_dsh_session_directory_already_exists'))
    filename = ("session.jsonl" if version == 0 else "session.v4.jsonl") + (".zstd" if compression == "zstd" else "")
    path = directory / filename
    if compression == "zstd":
        try:
            import zstandard as zstd
        except ImportError:
            raise ValueError(message_text('err.native_dsh_import_requires_zstandard_install_requirements_optional_txt_with_the_launcher_s')) from None
        compressor = zstd.ZstdCompressor(write_checksum=True)
        # The first independent frame must contain exactly the header line.
        data = compressor.compress((json.dumps(header, ensure_ascii=False) + "\n").encode("utf-8"))
        if len(rows) > 1:
            data += compressor.compress(("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows[1:])).encode("utf-8"))
    else:
        data = ("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)).encode("utf-8")
    ensure_directory(directory.parent)
    directory.mkdir()  # exclusive ownership
    oplog.created_directory(directory)
    try:
        atomic_write(str(path), [data], encoding=None, overwrite=False)
    except BaseException:
        with contextlib.suppress(OSError):
            directory.rmdir()
        raise
    return path, sid


def _ide_user_workspace(env, old_cwd, cwd):
    if env.get("role") != "user":
        return
    inner = env.get("message")
    encoded = isinstance(inner, str)
    inner = json.loads(inner) if encoded else inner
    if not isinstance(inner, dict):
        return
    for block in inner.get("content", []):
        if not isinstance(block, dict) or not isinstance(block.get("text"), str):
            continue
        text = block["text"]
        if "<user_query>" not in text:
            continue
        prefix, query = text.split("<user_query>", 1)
        def rewrite(match):
            value = match[1].strip()
            return "Workspace Folder: " + (cwd if _norm_cwd(value) == _norm_cwd(old_cwd) else value)
        block["text"] = re.sub(r"Workspace Folder:\s*([^\r\n<]+)", rewrite, prefix) + "<user_query>" + query
    env["message"] = json.dumps(inner, ensure_ascii=False) if encoded else inner


def _native_ide(source, target, conv, cwd, requested_id):
    workspaces = set()
    for row in target.discover():
        if row.readable and row.id.startswith("ide:") and _norm_cwd(row.cwd) == _norm_cwd(cwd):
            workspaces.add(Path(row.path).parent.parent)
    if len(workspaces) != 1:
        raise ValueError(message_text('err.create_a_session_in_the_target_project_with_codebuddy_ide_on_the_target_system_and_close_t'))
    workspace = workspaces.pop()
    _check_destination(workspace, source)
    path = Path(conv.path)
    sid = validate_session_id(requested_id or path.parent.name)
    destination = workspace / sid
    manifest = source.adapter._json(str(path))
    source_index = source.adapter._json(str(path.parent.parent / "index.json"))
    entry = next((copy.deepcopy(item) for item in source_index.get("conversations", [])
                  if isinstance(item, dict) and item.get("id") == path.parent.name), None)
    if entry is None:
        raise ValueError(message_text('err.source_codebuddy_workspace_index_lacks_this_session_complete_migration_is_not_possible'))
    entry["id"] = sid
    _metadata(entry, conv.cwd, cwd, sid, path.parent.name)
    _metadata(manifest, conv.cwd, cwd, sid, path.parent.name)
    if manifest.get("id") == path.parent.name:
        manifest["id"] = sid
    documents = {"index.json": manifest}
    for ref in manifest["messages"]:
        mid = validate_session_id(ref["id"])
        env = source.adapter._json(str(path.parent / "messages" / (mid + ".json")))
        _metadata(env, conv.cwd, cwd, sid, path.parent.name)
        _ide_user_workspace(env, conv.cwd, cwd)
        documents["messages/" + mid + ".json"] = env
    index = workspace / "index.json"
    # Native apps must be closed; this lock serializes Relay imports and the
    # snapshot check refuses an observed external edit before publication.
    lock = workspace / ".relay-import.publish-lock"
    with _exclusive_lock(lock):
        stage = None
        published = False
        try:
            original = index.read_bytes()
            current = json.loads(original.decode("utf-8-sig"))
            conversations = current.get("conversations")
            if not isinstance(conversations, list):
                raise ValueError(message_text('err.unsupported_target_codebuddy_workspace_index_format'))
            if destination.exists() or any(isinstance(item, dict) and item.get("id") == sid for item in conversations):
                raise FileExistsError(message_text('err.target_codebuddy_ide_session_already_exists_choose_a_new_session_id'))
            stage = Path(tempfile.mkdtemp(prefix=".relay-", suffix=".partial", dir=str(workspace)))
            for relative, doc in documents.items():
                _publish_jsonl(stage / relative, [doc], journal=False)
            if index.read_bytes() != original:
                raise ValueError(message_text('err.codebuddy_index_is_changing_close_the_app_and_retry'))
            evidence = {relative: oplog.file_evidence(stage / relative) for relative in documents}
            destination.mkdir()  # refuses even an existing empty session
            published = True
            if (stage / "messages").exists():
                os.rename(str(stage / "messages"), str(destination / "messages"))
            os.rename(str(stage / "index.json"), str(destination / "index.json"))
            conversations.append(entry)
            atomic_write(str(index), [json.dumps(current, ensure_ascii=False)])
            oplog.created_directory(destination)
            if (destination / "messages").is_dir():
                oplog.created_directory(destination / "messages")
            for relative, receipt in evidence.items():
                oplog.published(destination / relative, receipt)
            return destination / "index.json", sid
        except BaseException:
            if published:
                shutil.rmtree(destination)
            raise
        finally:
            if stage is not None and stage.exists():
                shutil.rmtree(stage)


def import_windows(agent, sid, cwd, session_id=None, dsh_compression="zstd", preview_token=None):
    source, target, cwd, target_name, target_os = context('import-windows', agent, cwd)
    return _migrate(source, target, sid, cwd, session_id, dsh_compression,
                    'native-windows-import', target_name, target_os, preview_token)


def context(mode, agent, cwd, project_path=None):
    from . import registry
    if mode == 'import-ubuntu':
        from .ubuntu import UbuntuSource
        source = registry.get(agent if agent.startswith('ubuntu_') else 'ubuntu_' + agent)
        if not isinstance(source, UbuntuSource):
            raise ValueError(message_text('err.select_an_ubuntu_source'))
        return source, registry.get(source.source), _windows_cwd(cwd), source.source, 'Windows'
    if mode == 'export-windows':
        from .windows import selected_profile
        if platform.system() != 'Linux':
            raise ValueError(message_text('err.export_windows_runs_on_ubuntu_linux'))
        if agent not in registry.cross_system_keys():
            raise ValueError(message_text('err.select_a_local_agent_source'))
        profile = selected_profile()
        if not profile or not Path(profile).is_dir():
            raise ValueError(message_text('err.select_an_accessible_windows_user_directory_with_windows_use_first'))
        local = registry.get(agent)
        source = SimpleNamespace(source=agent, adapter=local, name=agent, read=local.read,
                                 roots=getattr(local, 'roots', [getattr(local, 'root', local.home)]))
        return source, registry.get('windows_' + agent).adapter, _windows_cwd(cwd, project_path), 'windows_' + agent, 'Windows'
    if mode != 'import-windows':
        raise ValueError(message_text('err.unknown_native_migration_mode'))
    source = registry.get(agent if agent.startswith("windows_") else "windows_" + agent)
    if not isinstance(source, WindowsSource):
        raise ValueError(message_text('err.select_a_windows_source'))
    if not cwd or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise ValueError(message_text('err.an_existing_ubuntu_project_directory_is_required_cwd_home'))
    cwd = str(Path(cwd).resolve()).replace("\\", "/")
    target = registry.get(source.source)
    return source, target, cwd, source.source, 'Ubuntu'


def _windows_cwd(cwd, project_path=None):
    if not isinstance(cwd, str) or not PureWindowsPath(cwd).is_absolute() or any(ord(c) < 32 for c in cwd):
        raise ValueError(message_text('err.a_windows_absolute_project_path_such_as_d_project_is_required_do_not_use_an_ubuntu_mounted'))
    cwd = ntpath.normpath(cwd)
    for component in PureWindowsPath(cwd).parts[1:]:
        if re.search(r'[<>:"|?*]', component) or component.endswith((".", " ")):
            raise ValueError(message_text('err.windows_project_path_contains_invalid_filename_characters_or_endings'))
    if platform.system() == "Windows":
        accessible = Path(cwd)
    else:
        if not project_path or not Path(project_path).is_absolute():
            raise ValueError(message_text('err.writing_back_to_windows_from_ubuntu_requires_project_path_the_project_mount_path_in_ubuntu'))
        accessible = Path(project_path)
    if not accessible.is_dir():
        raise ValueError(message_text('err.target_project_directory_is_inaccessible_check_cwd_project_path_and_partition_mounts'))
    return cwd


def export_windows(agent, sid, cwd, project_path=None, session_id=None, dsh_compression="zstd", preview_token=None):
    """On Ubuntu, publish a local session to an explicitly selected Windows home."""
    source, target, cwd, target_name, target_os = context('export-windows', agent, cwd, project_path)
    return _migrate(source, target, sid, cwd, session_id,
                    dsh_compression, 'native-windows-export', target_name, target_os, preview_token)


def import_ubuntu(agent, sid, cwd, session_id=None, dsh_compression="zstd", preview_token=None):
    """On Windows, import an accessible Ubuntu home backup into local native stores."""
    source, target, cwd, target_name, target_os = context('import-ubuntu', agent, cwd)
    return _migrate(source, target, sid, cwd, session_id,
                    dsh_compression, 'native-ubuntu-import', target_name, target_os, preview_token)


def _migrate(source, target, sid, cwd, session_id, dsh_compression, mode, target_name, target_os, preview_token=None):
    if dsh_compression not in ("zstd", "none"):
        raise ValueError(message_text('err.dsh_compression_must_be_zstd_or_none'))
    for root in getattr(target, "roots", [getattr(target, "root", target.home)]):
        _check_destination(root, source)
    conv = source.read(sid)
    if conv.meta.get('native_blocker'):
        raise ValueError(conv.meta['native_blocker'])
    if conv.truncated:
        raise ValueError(message_text('err.source_session_exceeds_the_read_limit_complete_migration_is_not_possible'))
    from . import preview
    plan = preview.report(conv, target_name, dict(cwd=cwd, session_id=session_id, dsh_compression=dsh_compression), target.home, native=True)
    preview.check_token(preview_token, plan['token'])
    notes = [message_text('msg.native_records_mapped'),
             message_text('msg.native_resume_check')]
    from . import registry
    with oplog.track(mode, registry._write_roots(target), source=source.name, target=target_name,
                     session=sid, title=conv.title) as record:
        if source.source == "dsh":
            path, native_id = _native_dsh(source, target, conv, cwd, session_id, dsh_compression)
        elif source.source == "codebuddy" and conv.meta.get("source_format") == "codebuddy-ide-manifest":
            path, native_id = _native_ide(source, target, conv, cwd, session_id)
            notes.append(message_text('msg.codebuddy_workspace_updated'))
        else:
            path, native_id = _native_jsonl(source, target, conv, cwd, session_id)
        record["path"] = str(path)
    if source.source == "codex":
        notes.append(message_text('msg.codex_desktop_index_unchanged'))
    if source.source == "claude_sdk":
        notes.append(message_text('msg.sdk_resume_application'))
    resume = ""
    if source.source in ("claude", "codex"):
        command = "claude --resume" if source.source == "claude" else "codex resume"
        if target_os == "Windows":
            quote = lambda value: "'" + value.replace("'", "''") + "'"
            resume = "Set-Location -LiteralPath " + quote(cwd) + "; if ($?) { " + command + " " + quote(native_id) + " }"
        else:
            resume = "cd -- " + shlex.quote(cwd) + " && " + command + " " + shlex.quote(native_id)
    if source.source == "codebuddy":
        lookup_id = next(row.id for row in target.discover() if Path(row.path).resolve() == Path(path).resolve())
    elif source.source == "dsh":
        lookup_id = str(path.parent.relative_to(Path(target.home))).replace("\\", "/")
    else:
        lookup_id = native_id
    return {"ok": True, "mode": mode, "target_os": target_os,
            "from": {"source": source.name, "id": sid, "path": conv.path, "title": conv.title},
            "to": {"source": target_name, "id": lookup_id, "native_id": native_id,
                   "cwd": cwd, "path": str(path)}, "resume_command": resume,
            "notes": notes, "stats": conv.stats(), "truncated": False, "preview":plan}
