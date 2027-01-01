"""One native session per package, grouped by agent for device-to-device transfer."""

from .messages import text as message_text, error_text
import hashlib
from contextlib import contextmanager
import json
import platform
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from . import archive, registry, native_import
from .paths import iso, read_bounded, validate_session_id

KIND = "agentrelay-session"


class CodexTitles:
    """One native packaging job's title history, separate from the forgiving list cache."""

    def __init__(self, source):
        self.source = source
        self.adapter = getattr(source, 'adapter', source)
        self.path = Path(self.adapter.index_path)
        self._readers = None
        self._exact = {}
        self.names = {}
        self.history = {}
        self.invalid_ids = set()
        self.error = None
        self.used = False
        try:
            raw = self._read()
            self.digest = self._digest(raw)
            if raw:
                for row in native_import._jsonl_objects(raw):
                    key = row.get('id') or row.get('thread_id')
                    if not key:
                        continue
                    key = str(key)
                    title = row.get('thread_name')
                    if title is not None and not isinstance(title, str):
                        self.invalid_ids.add(key)
                        continue
                    # Match the canonical bytes of older incremental backups.
                    try:
                        line = (json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8')
                    except (UnicodeEncodeError, RecursionError):
                        self.invalid_ids.add(key)
                        continue
                    self.names[key] = {'name': title or ''}
                    self.history.setdefault(key, bytearray()).extend(line)
        except (OSError, ValueError) as exc:
            # A filtered-out Codex source must not block unrelated agents or Skills.
            self.names.clear()
            self.history.clear()
            self.error = error_text(exc)

    def _read(self):
        try:
            if archive.is_link(self.path) or not self.path.is_file():
                raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
            with self.path.open('rb') as stream:
                raw = read_bounded(stream, native_import.MAX_BYTES)
        except FileNotFoundError:
            return None
        if raw is None:
            raise ValueError(message_text('err.native_session_is_empty_or_exceeds_32_mib_complete_migration_is_not_possible'))
        return raw

    @staticmethod
    def _digest(raw):
        return None if raw is None else hashlib.sha256(raw).digest()

    def for_session(self, adapter, sid):
        if self.error is not None:
            raise ValueError(self.error)
        if sid in self.invalid_ids:
            raise ValueError(message_text('err.native_session_contains_corrupt_records_migration_stopped'))
        if Path(adapter.index_path) != self.path:
            raise ValueError(message_text('err.session_changed_during_scan'))
        self.used = True
        return bytes(self.history.get(sid, b''))

    def select(self, sid):
        # Explicit IDs keep the normal short-ID and variant lookup rules but
        # use a single discovery pass and the same names as native history.
        if self._readers is None:
            readers = registry.session_readers(self.source, codex_names=self.names)
            self._readers = {row.path: (row, read) for row, read in readers}
            for row, _ in self._readers.values():
                if '@' not in row.id or row.variant_count > 1:
                    self._exact[row.id] = row.path if row.id not in self._exact else None
        if isinstance(sid, str) and sid.strip() and self._exact.get(sid):
            return self._readers[self._exact[sid]]
        path = self.adapter.find_path(sid, rows=(row for row, _ in self._readers.values()))
        if not path:
            raise FileNotFoundError(message_text('err.codex_session_not_found_sid', sid=sid))
        return self._readers[path]

    def check_current(self):
        if self.used and self._digest(self._read()) != self.digest:
            raise ValueError(message_text('err.codex_title_index_is_changing_close_the_app_and_retry'))


def title_snapshot(source):
    if getattr(source, 'source', source.name) == 'codex':
        return CodexTitles(source)
    return None


def store_session(agent, sid, root=None):
    path, manifest, files = collect_session(agent, sid, root)
    return archive.write_package(path, manifest, files)


def collect_session(agent, sid, root=None, *, read=None, source=None, codex_titles=None):
    if source is None:
        source = registry.get(agent)
    if getattr(source, 'portable_context', False):
        from . import context_store
        return context_store.collect(source, sid, root, read=read)
    if source.name == 'yuanbao':
        from . import yuanbao
        return yuanbao.collect(source, sid, root, read=read)
    if source.info().get('community'):
        raise ValueError(message_text('err.community_plugins_only_support_reading_and_conversion_native_session_packaging_is_not_avai'))
    native = getattr(source, "source", source.name)
    adapter = getattr(source, "adapter", source)
    titles = codex_titles or title_snapshot(source)
    selected = None
    if titles and read is None:
        selected, read = titles.select(sid)
    conv = read() if read is not None else source.read(sid)
    if conv.meta.get('native_blocker'):
        raise ValueError(conv.meta['native_blocker'])
    if conv.truncated:
        raise ValueError(message_text('err.source_session_is_incomplete_cannot_save_a_native_storage_package'))
    roots = [Path(value).resolve() for value in getattr(adapter, "roots", [adapter.root])]
    files = {}
    total = 0
    def add(path, data=None):
        nonlocal total
        path = Path(path)
        root_index = next((i for i, base in enumerate(roots) if native_import._inside(path, base)), None)
        if root_index is None:
            raise ValueError(message_text('err.source_session_file_is_outside_the_agent_storage_directory'))
        relative = path.resolve().relative_to(roots[root_index]).as_posix()
        name = "root%d/" % root_index + relative
        if name not in files and len(files) >= archive.MAX_FILES:
            raise ValueError(message_text('err.too_many_files_in_the_session_package'))
        if native == 'codex' and data is None and name.endswith('.jsonl') and path.stat().st_size > archive.MAX_FILE:
            # Keep the original JSONL bytes losslessly inside the existing ZIP member limit.
            from .adapters.codex import MAX_SCAN_BYTES
            from io import BytesIO
            try:
                import zstandard
            except ImportError:
                raise ValueError(message_text('err.codex_zstd_missing')) from None
            if archive.is_link(path) or not path.is_file():
                raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
            buffer = BytesIO()
            with path.open('rb') as stream, zstandard.ZstdCompressor().stream_writer(buffer, closefd=False) as writer:
                while chunk := stream.read(1024 * 1024):
                    if stream.tell() > MAX_SCAN_BYTES:
                        raise ValueError(message_text('err.codex_too_large'))
                    writer.write(chunk)
                    if buffer.tell() > archive.MAX_FILE:
                        raise ValueError(message_text('err.a_file_exceeds_32_mib'))
            data = buffer.getvalue()
            name += '.zst'
        data = archive.read_file(path) if data is None else data
        total += len(data) - (len(files[name][0]) if name in files else 0)
        if total > archive.MAX_TOTAL:
            raise ValueError(message_text('err.original_session_package_files_exceed_256_mib_in_total'))
        files[name] = (data, False)
        return name
    entry = add(conv.path)
    if native == "codebuddy" and conv.meta.get("source_format") == "codebuddy-ide-manifest":
        from .adapters.codebuddy import object_value, update_digest
        path = Path(conv.path)
        # Match exactly the bytes used to select and parse this IDE conversation.
        # The workspace index is scoped to this session only after verification.
        digest = hashlib.sha256()
        update_digest(digest, files[entry][0])
        manifest = object_value(json.loads(files[entry][0].decode('utf-8-sig')))
        workspace_index = path.parent.parent / "index.json"
        index = adapter._json(str(workspace_index), digest=digest)
        if not isinstance(manifest.get('messages'), list):
            raise ValueError(message_text('err.not_a_codebuddy_ide_session_manifest'))
        for ref in manifest["messages"]:
            mid = validate_session_id(object_value(ref).get('id'))
            member = add(path.parent / "messages" / (mid + ".json"))
            update_digest(digest, files[member][0])
        if digest.hexdigest() != conv.source_digest:
            raise ValueError(message_text('err.session_changed_during_scan'))
        entries = [row for row in index.get("conversations", []) if isinstance(row, dict) and row.get("id") == path.parent.name]
        if len(entries) != 1:
            raise ValueError(message_text('err.codebuddy_workspace_index_lacks_a_unique_session_entry'))
        index["conversations"] = entries
        add(workspace_index, (json.dumps(index, ensure_ascii=False) + "\n").encode("utf-8"))
    if native == "codex":
        if selected is not None:
            selected.check_current()
        history = titles.for_session(adapter, conv.id)
        if history:
            add(titles.path, history)
        if codex_titles is None:
            titles.check_current()
    manifest = {"kind":KIND, "agent":native, "created_at":iso(), "platform":platform.system(),
                "source":agent, "root_count":len(roots), "entry":entry,
                # A ZIP contains only the chosen rollout. Keep its native ID
                # as the lookup key so older v1 package readers can restore it.
                "session":{"id":conv.id if native == "codex" else sid, "selection_id":sid, "native_id":conv.id,
                           "title":conv.title, "cwd":conv.cwd, "format":conv.meta.get("source_format"),
                           "stats":conv.stats()},
                "notes":[message_text('msg.native_session_and_required_title_workspace_indexes_excludes_account_settings_credentials_')]}
    path = archive.storage_root(root) / "conversations" / native / (uuid.uuid4().hex + ".zip")
    if any(native_import._inside(path, base) for base in roots):
        raise ValueError(message_text('err.storage_directory_cannot_be_inside_the_source_agent_data_directory'))
    return path, manifest, files


def store_sessions(agent, ids=None, all_sessions=False, root=None):
    ids = list(ids or [])
    if all_sessions and ids:
        raise ValueError(message_text('err.all_cannot_be_used_together_with_specific_session_ids'))
    # Consume one export at a time. Holding every bound reader here would
    # keep the contents of all multi-conversation JSON exports in memory.
    source = registry.get(agent)
    titles = title_snapshot(source)
    if all_sessions:
        readers = registry.session_readers(source, codex_names=titles.names if titles else None)
        selected = ((row.id, row, read) for row, read in readers)
    else:
        selected = ((sid, None, None) for sid in dict.fromkeys(ids))
    results, errors = [], []
    seen = set()
    for sid, row, read in selected:
        if sid in seen:
            continue
        seen.add(sid)
        try:
            if row is not None and not row.readable:
                raise ValueError(row.error or message_text('msg.session_unreadable'))
            package = collect_session(agent, sid, root, read=read, source=source, codex_titles=titles)
            if row is not None:
                row.check_current()
            results.append(archive.write_package(*package))
        except (OSError, ValueError, KeyError) as exc:
            errors.append({"id":sid, "error":error_text(exc)})
    if not seen:
        raise ValueError(message_text('err.select_session_ids_or_all_no_readable_sessions_found'))
    if titles:
        try:
            titles.check_current()
        except (OSError, ValueError) as exc:
            errors.append({'id': '', 'error': error_text(exc)})
    return {"ok":not errors, "stored":results, "errors":errors}


class SessionPackage:
    """A session manifest and its already verified member bytes."""

    @classmethod
    def read(cls, path):
        return cls(*archive.read_package(path, KIND))

    def __init__(self, manifest, files):
        self.manifest = manifest
        self.files = files
        self.agent = manifest.get("agent")
        if not isinstance(self.agent, str) or self.agent not in registry._ADAPTERS:
            raise ValueError(message_text('msg.unknown_native_package_source'))
        self.count = manifest.get("root_count")
        self.session = manifest.get("session")
        if (type(self.count) is not int or self.count not in (1, 2) or
                not isinstance(self.session, dict) or not isinstance(self.session.get("id"), str)):
            raise ValueError(message_text('msg.invalid_session_package_metadata'))
        self.entry = archive.safe_name(manifest.get("entry"))
        prefixes = tuple("root%d/" % index for index in range(self.count))
        if self.entry not in files or any(not name.startswith(prefixes) for name in files):
            raise ValueError(message_text('msg.invalid_session_package_entry_or_agent_root_declaration'))
        self.context_conversation = None
        if getattr(registry._ADAPTERS[self.agent], 'portable_context', False):
            from . import context_store
            self.context_conversation = context_store.load(self)
        self.yuanbao_row = None
        if self.agent == "yuanbao":
            from . import yuanbao
            self.yuanbao_row = yuanbao.decode_package(manifest, files)

    @contextmanager
    def open_source(self):
        if self.context_conversation is not None:
            yield SimpleNamespace(read=lambda sid: replace(self.context_conversation))
            return
        if self.yuanbao_row is not None:
            from . import yuanbao
            yield SimpleNamespace(read=lambda sid: yuanbao.conversation(self.yuanbao_row))
            return
        with tempfile.TemporaryDirectory(prefix="agentrelay-session-") as temporary:
            archive.unpack(self.files, temporary)
            roots = [str(Path(temporary) / ("root%d" % i)) for i in range(self.count)]
            adapter = registry.get(self.agent, home=roots[0])
            if self.agent == "codebuddy":
                adapter.roots = roots
            conv = adapter.read(self.session["id"])
            if Path(conv.path).resolve() != (Path(temporary) / self.entry).resolve():
                raise ValueError(message_text('err.session_package_id_does_not_match_the_declared_entry'))
            if not conv.cwd and isinstance(self.session.get("cwd"), str):
                conv = replace(conv, cwd=self.session["cwd"])
            yield SimpleNamespace(source=self.agent, name=self.manifest.get("source") or self.agent,
                                  adapter=adapter, roots=roots, read=lambda sid: conv)


def restore_session(package, cwd, session_id=None, dsh_compression="zstd", preview_token=None):
    return restore_package(SessionPackage.read(package), package, cwd, session_id, dsh_compression, preview_token)


def restore_package(data, package_path, cwd, session_id=None, dsh_compression="zstd", preview_token=None):
    from . import preview
    if data.context_conversation is not None:
        from . import context_store
        return context_store.restore(data, package_path, cwd, session_id, preview_token)
    if data.yuanbao_row is not None:
        from . import yuanbao
        return yuanbao.restore_package(data, package_path, cwd, session_id, dsh_compression, preview_token)
    if preview_token:
        preview.check_token(preview_token, preview.package_report(data, cwd, session_id, dsh_compression)['token'])
    system = platform.system()
    cwd = project_directory(cwd)
    with data.open_source() as source:
        result = native_import._migrate(source, registry.get(data.agent), data.session["id"], cwd, session_id,
                        dsh_compression, "native-package-import", data.agent, system)
    result["from"]["path"] = str(Path(package_path).resolve())
    result["notes"].append(message_text('msg.session_package_verified'))
    return result


def project_directory(cwd):
    if platform.system() == "Windows":
        return native_import._windows_cwd(cwd)
    if not isinstance(cwd, str) or not cwd or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise ValueError(message_text('msg.restoring_needs_an_absolute_project_directory_that_exists_on_this_device'))
    return str(Path(cwd).resolve())
