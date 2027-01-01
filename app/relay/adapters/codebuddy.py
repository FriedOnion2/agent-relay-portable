"""CodeBuddy CLI Tencent JSONL and CN IDE ordered message manifests."""
from __future__ import annotations

from ..messages import text as message_text, error_text
import hashlib
import json
import os
import re
from pathlib import Path
from .. import archive, ir
from ..clean import strip_scaffolding
from ..locations import resolve_home, default_home
from ..paths import compressed_workspace_name, is_windows_path, iso, safe_ms, validate_session_id
from .base import SessionInfo
from .workbuddy import WorkBuddyAdapter
from .dsh import blocks, json_text

MAX_SCAN_BYTES = 32 * 1024 * 1024


def update_digest(digest, raw):
    digest.update(len(raw).to_bytes(8, 'big'))
    digest.update(raw)


def object_value(value):
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError(message_text('err.codebuddy_message_extra_must_be_a_json_object'))
    return value


class _CodeBuddyCliWriter(WorkBuddyAdapter):
    def project_dir_for(self, cwd):
        cwd = os.fspath(cwd)
        if not is_windows_path(cwd) and not cwd.startswith(('/', '\\\\')):
            cwd = os.path.abspath(cwd)
        return compressed_workspace_name(cwd)


class CodeBuddyAdapter(_CodeBuddyCliWriter):
    name = "codebuddy"
    label = "CodeBuddy"

    def __init__(self, home=None, clean=True):
        self.root = resolve_home(self.name, home)
        explicit = home or os.environ.get("RELAY_CODEBUDDY_HOME") or os.environ.get("CODEBUDDY_HOME")
        self.roots = [self.root] if explicit and explicit.strip() else [self.root, default_home("codebuddy-ide")]
        self.home = self.root
        self.clean = clean

    def write(self, conv, **kwargs):
        # Only the CLI uses the shared Tencent projects/<slug>/<id>.jsonl format.
        if kwargs.get('session_id') is not None:
            self.require_new_cli_id(validate_session_id(kwargs['session_id']))
        return _CodeBuddyCliWriter(home=self.root, clean=self.clean).write(conv, **kwargs)

    def available(self):
        return any(os.path.isdir(root) for root in self.roots)

    def info(self):
        result = super().info()
        result["homes"] = self.roots
        return result

    def _cli_files(self, root, pattern):
        for path in self._iter_files(os.path.join(root, 'projects'), pattern):
            rel = os.path.relpath(path, root).replace("\\", "/")
            if "subagents" not in rel.split("/")[2:-1]:
                yield rel, path

    def require_new_cli_id(self, sid):
        # Older versions can place the same project under a different key.
        # Check exact CLI filenames without opening histories or IDE manifests.
        for root in self.roots:
            if next(self._cli_files(root, sid + '.jsonl'), None) is not None:
                raise FileExistsError(message_text('err.target_codebuddy_cli_session_id_already_exists_choose_a_new_session_id'))

    def existing_cli_ids(self):
        """Include reserved filenames even if a file is empty or cannot be replayed."""
        return {os.path.normcase(Path(path).stem) for root in self.roots
                for _, path in self._cli_files(root, '*.jsonl')}

    def _candidates(self):
        for root_index, root in enumerate(self.roots):
            for rel, path in self._cli_files(root, "*.jsonl"):
                yield f"cli:{root_index}:{rel}", path, "cli"
            for path in self._iter_files(root, "index.json"):
                relative = os.path.relpath(path, root).replace("\\", "/")
                parts = relative.split("/")
                # Only history/<workspace>/<session>/index.json, including nested IDE profiles.
                if len(parts) >= 4 and parts[-4] == "history":
                    yield f"ide:{root_index}:{relative}", path, "ide"

    def _json(self, path, budget=None, digest=None):
        file = Path(path)
        if (archive.is_link(file.parent) or not any(
                Path(root).resolve() in file.resolve().parents for root in self.roots)):
            raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
        raw = archive.read_file(file)
        if budget is not None:
            budget[0] += len(raw)
        if len(raw) > MAX_SCAN_BYTES or (budget and budget[0] > MAX_SCAN_BYTES):
            raise ValueError(message_text('err.codebuddy_session_exceeds_the_32_mib_read_limit'))
        if digest is not None:
            update_digest(digest, raw)
        return object_value(json.loads(raw.decode("utf-8-sig")))

    def discover(self):
        for sid, path, format_name in self._candidates():
            error, conv = "", None
            st = self._stat(path)
            digest = None
            try:
                if format_name == "cli":
                    row = self._cached_summary(path, lambda path=path: self._peek(path), content_limit=MAX_SCAN_BYTES)
                    if row is not None:
                        row.native_id, row.id = row.id, sid
                        yield row
                    continue
                digest = hashlib.sha256()
                conv = self._parse_source(path, format_name, digest)
            except (ValueError, OSError, TypeError, AttributeError, KeyError, OverflowError, RecursionError) as exc:
                error = error_text(exc)
            yield SessionInfo(self.name, sid, (conv.title if conv else message_text('ui.codebuddy_session_title')) or message_text('ui.untitled_session'),
                              conv.cwd if conv else "", (conv.model or "") if conv else "",
                              safe_ms(conv.created_at) if conv else None,
                              safe_ms(conv.updated_at) if conv else st["updated_ms"], st["size"],
                              len(conv.turns) if conv else 0, path, not bool(error), error,
                              native_id=os.path.splitext(os.path.basename(path))[0] if format_name == "cli" else "",
                              dependency_digest=digest.hexdigest() if digest is not None else "")

    def read(self, sid):
        for identity, path, format_name in self._candidates():
            if identity == sid:
                return self._read_selected(identity, path, format_name)
        raise FileNotFoundError(message_text('err.codebuddy_session_not_found_sid', sid=sid))

    def _read_selected(self, identity, path, format_name, selection=None):
        digest = hashlib.sha256() if format_name == 'ide' else None
        if selection:
            selection.check_current()
        conv = self._parse_source(path, format_name, digest)
        if digest is not None:
            conv.source_digest = digest.hexdigest()
            if selection and conv.source_digest != selection.dependency_digest:
                raise ValueError(message_text('err.session_changed_during_scan'))
        if selection:
            selection.check_current()
        conv.id = identity
        return conv

    def _parse_source(self, path, format_name, digest=None):
        if format_name == "cli":
            if os.path.getsize(path) > MAX_SCAN_BYTES or archive.is_link(path):
                raise ValueError(message_text('err.codebuddy_session_exceeds_the_32_mib_read_limit'))
            conv = self._parse(path)
            conv.meta["source_format"] = "codebuddy-cli-jsonl"
            return conv
        budget = [0]
        manifest = self._json(path, budget, digest)
        refs = manifest.get("messages")
        if not isinstance(refs, list):
            raise ValueError(message_text('err.not_a_codebuddy_ide_session_manifest'))
        directory = os.path.dirname(path)
        conv = ir.Conversation(source=self.name, path=path, id=os.path.basename(directory),
                               meta={"source_format":"codebuddy-ide-manifest"})
        workspace_index = os.path.join(os.path.dirname(directory), "index.json")
        if os.path.isfile(workspace_index):
            workspace = self._json(workspace_index, budget, digest)
            for item in workspace.get("conversations", []):
                if item.get("id") == conv.id:
                    conv.title = item.get("name") or ""
                    conv.model = item.get("selectedModelId")
                    created = safe_ms(item.get("createdAt"))
                    conv.created_at = iso(created) if created is not None else None
                    break
        seen_results = set()
        for ref in refs:
            if not isinstance(ref, dict) or not isinstance(ref.get("id"), str):
                raise ValueError(message_text('err.invalid_codebuddy_message_reference'))
            msg_id = validate_session_id(ref["id"])
            message_path = os.path.join(directory, "messages", msg_id + ".json")
            if not os.path.isfile(message_path):
                raise ValueError(message_text('err.incomplete_codebuddy_session_a_referenced_message_file_is_missing'))
            env = self._json(message_path, budget, digest)
            inner = object_value(env.get("message") or {})
            extra = object_value(env.get("extra") or {})
            role = env.get("role") or inner.get("role")
            if role in ('current-context', 'user-context', 'additional-data'):
                continue
            if role not in (ir.USER, ir.ASSISTANT, 'tool'):
                role = ir.SYSTEM
            parsed = blocks(inner.get("content"))
            created = safe_ms(env.get("createdAt"))
            ts = iso(created) if created is not None else None
            model = extra.get("modelId") or extra.get("modelName")
            if model:
                conv.model = model
            if ts:
                conv.created_at = conv.created_at or ts
                conv.updated_at = ts
            statuses = (extra.get("toolStatus") or {}) if role == "tool" else {}
            if role == "tool":
                # IDE builds also store tool replies as a string or text
                # blocks. Never promote that text to an assistant answer.
                call_id = (inner.get("toolCallId") or env.get("toolCallId") or
                           (next(iter(statuses)) if len(statuses) == 1 else ""))
                results = [b for b in parsed if b.kind == ir.TOOL_RESULT]
                for result in results:
                    result.call_id = result.call_id or call_id
                if not results:
                    output = "\n".join(b.text for b in parsed if b.kind == ir.TEXT)
                    if output:
                        results.append(ir.Block.tool_result(call_id, output, bool(inner.get("isError"))))
                parsed = results
            elif role == "user":
                text = "\n".join(b.text for b in parsed if b.kind == ir.TEXT)
                cwd = re.search(r"Workspace Folder:\s*([^\r\n<]+)", text)
                if cwd and not conv.cwd:
                    conv.cwd = cwd.group(1).strip().replace("\\", "/")
                source_blocks = extra.get("sourceContentBlocks")
                if source_blocks:
                    parts = [b["text"] for b in source_blocks if isinstance(b, dict)
                             and b.get("type", "text") in ("text", "input_text") and isinstance(b.get("text"), str)]
                    if self.clean:
                        parts = [strip_scaffolding("\n".join(parts))]
                    parsed = [ir.Block.text_block(part) for part in parts if part]
                elif self.clean:
                    body = strip_scaffolding(text, extract_query=True)
                    parsed = [ir.Block.text_block(body)] if body else []
            for block in parsed:
                if block.kind == ir.TOOL_RESULT:
                    seen_results.add(block.call_id)
            if parsed:
                conv.turns.append(ir.Turn(ir.ASSISTANT if role == "tool" else role or ir.SYSTEM,
                                  parsed, ts=ts, model=model, source_type="codebuddy-ide-message"))
            for call_id, status in statuses.items():
                if call_id not in seen_results and "result" in status:
                    seen_results.add(call_id)
                    conv.turns.append(ir.Turn(ir.ASSISTANT, [ir.Block.tool_result(call_id,
                                      json_text(status["result"]))], ts=ts, source_type="codebuddy-ide-tool-status"))
        if not conv.title:
            conv.use_display_title(conv.first_user_text(60))
        return ir.filter_tool_payloads(conv)
