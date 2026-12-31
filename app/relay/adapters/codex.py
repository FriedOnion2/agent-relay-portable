"""OpenAI Codex (CLI / Desktop) 会话适配器。

存储结构：
    ~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl[.zst]
    ~/.codex/session_index.jsonl          （thread_name 索引）

每条记录是统一的信封：
    {"timestamp":..., "ordinal":N, "type":..., "payload":{...}}
type ∈ { session_meta, turn_context, response_item, event_msg, token_usage_record, ... }
"""

from __future__ import annotations

from ..messages import text as message_text

import io
import json
import os
import hashlib
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional

from .. import ir
from ..clean import strip_scaffolding, looks_like_system_prompt
from ..paths import ensure_directory, iso, parse_jsonl_lines, read_jsonl, safe_ms, atomic_write, uuid7, now_ms, validate_session_id
from .base import BaseAdapter, SessionInfo, ToolNameMap
from .codex_history import History, RolloutLookup

NAME_CACHE_BYTES = 2 * 1024 * 1024
MAX_INDEX_BYTES = 32 * 1024 * 1024
MAX_SCAN_BYTES = 128 * 1024 * 1024
# Codex 只认识配置里存在的 provider；写入未知值会让 thread/resume 直接报错。
DEFAULT_MODEL_PROVIDER = "openai"


def _content_to_text(items: Any) -> str:
    """codex 的 content 可能是 str、块列表、或 [{'type':'input_text',...}]。"""
    if isinstance(items, str):
        return items
    if isinstance(items, list):
        parts = []
        for b in items:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict):
                bt = b.get("type")
                if bt in ("input_text", "output_text", "text", "summary_text"):
                    parts.append(b.get("text") or b.get("summary") or "")
                elif bt == "encrypted_content":
                    parts.append("[加密内容]")
        return "\n".join(p for p in parts if p)
    if isinstance(items, dict):
        return items.get("text") or json.dumps(items, ensure_ascii=False)
    return ""


_CONTEXT_MARKERS = (
    ("# AGENTS.md instructions", "</INSTRUCTIONS>"),
    ("<hook_prompt ", "</hook_prompt>"),
    ("<codex_internal_context", "</codex_internal_context>"),
    *((f"<{tag}>", f"</{tag}>") for tag in (
        "environment_context", "skill", "user_shell_command", "turn_aborted",
        "subagent_notification", "recommended_plugins", "goal_context")),
)


def _context_text(value):
    value = value.strip()
    if value.startswith(("Another language model started to solve this problem and produced a summary of its thinking process.",
                         "Warning: The maximum number of unified exec processes you can keep open is",
                         "Warning: Your account was flagged for potentially high-risk cyber activity")):
        return True
    if value.startswith("Warning: apply_patch was requested via ") and value.endswith(
            "Use the apply_patch tool instead of exec_command."):
        return True
    if value.startswith("<external_"):
        tag, sep, _ = value.partition(">")
        return bool(sep and value.endswith("</" + tag[1:] + ">"))
    return any(value.startswith(start) and value.endswith(end) for start, end in _CONTEXT_MARKERS)


def _instruction(record, payload):
    """Cold-resume boundary for historical thread_rolled_back events."""
    if (record.get("metadata") or {}).get("realtime_session_end_input") is True:
        return False
    if payload.get("type") == "agent_message":
        return True
    if payload.get("type") != "message":
        return False
    content = payload.get("content")
    if payload.get("role") == ir.USER:
        if isinstance(content, str):
            return not _context_text(content)
        return not any(_context_text(p.get("text", "")) for p in content or []
                       if isinstance(p, dict) and p.get("type") == "input_text")
    # Some client versions persisted inter-agent instructions as JSON text.
    if payload.get("role") != ir.ASSISTANT or not isinstance(content, list) or len(content) != 1:
        return False
    part = content[0]
    if not isinstance(part, dict) or part.get("type") not in ("input_text", "output_text"):
        return False
    raw = part.get("text") or ""
    if not raw.lstrip().startswith("{") or '"trigger_turn"' not in raw:
        return False
    try:
        item = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    return (isinstance(item, dict) and type(item.get("trigger_turn")) is bool
            and all(isinstance(item.get(key), str) for key in ("author", "recipient", "content")))


def _same_user_event(content, event):
    """Only an adjacent matching event describes the same user instruction."""
    if isinstance(content, str):
        content = [{"type": "input_text", "text": content}]
    parts, images, file_ids, order, audio = [], [], [], [], []
    for part in content or ():
        if not isinstance(part, dict):
            return False
        kind = part.get("type")
        if kind == "input_text":
            parts.append(part.get("text", ""))
        elif kind == "input_image" and "image_url" in part:
            images.append(part["image_url"])
            order.append("inline")
        elif kind == "input_image" and "file_id" in part:
            file_ids.append(part["file_id"])
            order.append("file")
        elif kind == "input_audio" and ("audio_url" in part or "file_id" in part):
            key = "audio_url" if "audio_url" in part else "file_id"
            audio.append({key: part[key]})
        else:
            return False
    if (event.get("local_images") or event.get("local_audio") or "".join(parts) != event.get("message")
            or images != (event.get("images") or []) or file_ids != (event.get("file_ids") or [])):
        return False
    recorded = event.get("image_order") or []
    if len(recorded) == len(order) and order != recorded:
        return False
    inline, refs = event.get("audio") or [], event.get("audio_references")
    kinds = event.get("audio_order") or []
    if kinds and len(kinds) == len(inline) + len(refs or []):
        urls, files = iter(inline), iter(refs or [])
        expected = [{"audio_url": next(urls, None)} if k == "inline" else next(files, None) for k in kinds]
    else:
        expected = refs if refs is not None else [{"audio_url": url} for url in inline]
    return audio == expected


class _Replay:
    """Store small instruction checkpoints. Listing does not retain whole transcripts."""

    def __init__(self, conv=None):
        self.conv = conv
        self.count = self.encrypted = 0
        self.last_role = None
        self.first_user = ""
        self.checkpoints = []
        self.rewound = False
        self.pending_user = None
        self.pending_delivery = False

    def rollback(self, count):
        if type(count) is not int or not 0 <= count <= 0xffffffff:
            raise ValueError(message_text('err.codex_rollback'))
        if not count or not self.checkpoints:
            return
        cut = max(0, len(self.checkpoints) - count)
        self.count, self.last_role, self.first_user, self.encrypted, block_count = self.checkpoints[cut]
        del self.checkpoints[cut:]
        self.rewound = True
        if self.conv is not None:
            del self.conv.turns[self.count:]
            if self.count:
                del self.conv.turns[-1].blocks[block_count:]

    def _checkpoint(self):
        last = len(self.conv.turns[-1].blocks) if self.conv is not None and self.count else 0
        self.checkpoints.append((self.count, self.last_role, self.first_user, self.encrypted, last))

    def observe(self, record, payload, ts, response_blocks):
        kind, event = record.get("type"), payload.get("type")
        user, delivery = self.pending_user, self.pending_delivery
        self.pending_user, self.pending_delivery = None, False
        if kind == "event_msg":
            if event == "thread_rolled_back":
                self.rollback(payload.get("num_turns"))
            elif event == "user_message" and (user is None or not _same_user_event(user, payload)):
                self._checkpoint()
                value = payload.get("message")
                if isinstance(value, str) and value:
                    role, blocks = response_blocks({"role": "user", "type": "message", "content": value})
                    self.append(payload, role, blocks, ts)
        elif kind in ("inter_agent_communication", "inter_agent_communication_metadata"):
            self._checkpoint()
            self.pending_delivery = kind == "inter_agent_communication_metadata"
        elif kind == "response_item":
            if not (delivery and event == "agent_message") and _instruction(record, payload):
                self._checkpoint()
                if event == "message" and payload.get("role") == ir.USER:
                    self.pending_user = payload.get("content")
            role, blocks = response_blocks(payload)
            self.append(payload, role, blocks, ts)

    def append(self, payload, role, blocks, ts):
        if not blocks:
            if payload.get("type") == "reasoning" and payload.get("encrypted_content"):
                self.encrypted += 1
            return
        if role == ir.USER or self.last_role != ir.ASSISTANT:
            self.count += 1
            if self.conv is not None:
                self.conv.turns.append(ir.Turn(role=role, ts=iso(ts) if ts is not None else None,
                    source_type="response_item/message" if role == ir.USER else "codex-turn"))
        if self.conv is not None:
            self.conv.turns[-1].blocks.extend(blocks)
        if role == ir.USER and not self.first_user:
            self.first_user = ir.summarize_line(blocks[0].text, 60)
        self.last_role = role


class CodexAdapter(BaseAdapter):
    name = "codex"
    label = "OpenAI Codex"
    # Discovery scans every rollout for each page. The default 512-row cap
    # causes a sequential rescan just over that size to evict every warm row.
    _summary_cache_limit = 4096

    def __init__(self, home: str | None = None, clean: bool = True):
        root = (home
                or os.environ.get("RELAY_CODEX_HOME")
                or os.environ.get("CODEX_HOME")
                or os.path.expanduser(os.path.join("~", ".codex")))
        self.root = root
        self.home = os.path.join(root, "sessions")
        self.index_path = os.path.join(root, "session_index.jsonl")
        self.clean = clean
        self._name_cache: Optional[tuple[bytes, Dict[str, Dict[str, str]]]] = None

    # ---------------- 发现 ----------------

    def _name_index(self) -> Dict[str, Dict[str, str]]:
        """thread_id -> {name, updated_at}"""
        if not os.path.isfile(self.index_path):
            self._name_cache = None
            return {}
        # Compare a bounded byte snapshot, not timestamps: external clients can
        # rewrite equal-length titles without a distinguishable mtime.
        with open(self.index_path, "rb") as handle:
            snapshot = (handle.read(NAME_CACHE_BYTES + 1)
                        if os.fstat(handle.fileno()).st_size <= NAME_CACHE_BYTES else None)
        if snapshot is not None and len(snapshot) <= NAME_CACHE_BYTES:
            cached = self._name_cache
            if cached is not None and cached[0] == snapshot:
                return cached[1]
            records = parse_jsonl_lines(io.BytesIO(snapshot))
        else:
            self._name_cache = None
            snapshot = None
            records = read_jsonl(self.index_path)
        out: Dict[str, Dict[str, str]] = {}
        for rec, _ in records:
            tid = rec.get("id") or rec.get("thread_id")
            if tid:
                out[str(tid)] = {
                    "name": rec.get("thread_name") or "",
                    "updated_at": rec.get("updated_at") or "",
                }
        if snapshot is not None:
            self._name_cache = (snapshot, out)
        return out

    def discover(self, *, names=None, lookup=None, stopped=None) -> Iterable[SessionInfo]:
        rows = []
        for row in self._rollouts(names, lookup):
            if stopped and stopped():
                return
            rows.append(row)
        counts = Counter(row.id for row in rows)
        for row in rows:
            row.native_id = row.id
            row.variant_count = counts[row.id]
            if row.variant_count > 1:
                row.id = self._selector(row)
            yield row

    def _rollouts(self, names=None, lookup=None) -> Iterable[SessionInfo]:
        lookup = lookup or RolloutLookup(self)
        if names is None:
            names = self._name_index()
        for path in self._iter_files(self.home, "rollout-*.jsonl*"):
            if path.endswith(".jsonl.zst"):
                # Codex prefers the plain sibling while materializing a rollout.
                if os.path.isfile(path[:-4]):
                    continue
            elif not path.endswith(".jsonl"):
                continue
            try:
                info = self._cached_summary(path, lambda path=path: self._peek(path, lookup),
                                            content_limit=MAX_SCAN_BYTES)
            except (ValueError, AttributeError, TypeError, OSError, OverflowError, RecursionError) as exc:
                stem = os.path.basename(path).rsplit(".jsonl", 1)[0]
                sid = stem[-36:] if len(stem) >= 36 else stem
                stat = self._stat(path)
                info = SessionInfo(self.name, sid, stem, "", "", None, stat["updated_ms"],
                                   stat["size"], 0, path, readable=False, error=str(exc))
            if info:
                # The title index can change independently of the rollout.
                info.title = names.get(info.id, {}).get("name") or info.title
                yield info

    def _selector(self, row: SessionInfo) -> str:
        # Root-relative identity survives a mounted home or a moved native ZIP.
        plain = row.path[:-4] if row.path.endswith(".zst") else row.path
        relative = os.path.relpath(plain, self.root).replace("\\", "/")
        suffix = hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16]
        return (row.native_id or row.id) + "@" + suffix

    def find_path(self, sid: str) -> Optional[str]:
        if isinstance(sid, str) and "@" in sid:
            # Keep a previously selected rollout addressable even when its
            # sibling disappears; resolve only enumerated files, never a path
            # supplied by a caller. Hash collisions are rejected, not guessed.
            matches = [row.path for row in self._rollouts() if self._selector(row) == sid]
            if len(matches) > 1:
                raise ValueError(message_text('msg.the_selection_id_matches_several_records_reading_was_stopped'))
            return matches[0] if matches else None
        return super().find_path(sid)

    def _peek(self, path: str, lookup=None) -> Optional[SessionInfo]:
        st = self._stat(path)
        sid = None
        cwd = ""
        model = ""
        created_ms = None
        updated_ms = None
        replay = _Replay()
        history = History(lookup or RolloutLookup(self), MAX_SCAN_BYTES)
        for rec in history.records(path):
            rt = rec.get("type")
            pl = rec.get("payload") or {}
            ts = safe_ms(rec.get("timestamp"))
            if rt == "session_meta":
                sid = pl.get("id") or pl.get("session_id")
                cwd = pl.get("cwd") or ""
                model = pl.get("model") or pl.get("model_provider") or ""
            elif rt == "turn_context":
                cwd = cwd or pl.get("cwd") or ""
            replay.observe(rec, pl, ts, self._response_blocks)
            if ts is not None:
                created_ms = ts if created_ms is None else min(created_ms, ts)
                updated_ms = ts if updated_ms is None else max(updated_ms, ts)

        if st['size'] > MAX_SCAN_BYTES:
            raise ValueError(message_text('err.codex_too_large'))
        if path.endswith('.zst') and not sid:
            raise ValueError(message_text('err.invalid_codex_session_metadata'))
        if not sid:
            sid = os.path.splitext(os.path.basename(path))[0]
        return SessionInfo(
            source=self.name, id=str(sid), title=replay.first_user or message_text('ui.untitled_session'),
            cwd=cwd.replace("\\", "/"), model=model,
            created_ms=created_ms, updated_ms=updated_ms or st["updated_ms"],
            size=st["size"], turns=replay.count, path=path, dependencies=tuple(history.dependencies),
            dependency_digest=history.parent_digest.hexdigest() if history.dependencies else "",
        )

    # ---------------- 读取 ----------------

    def _response_blocks(self, payload):
        """Use the same retained-content rules for discovery and reading."""
        kind = payload.get("type")
        role = ir.ASSISTANT

        def message_text(value):
            result = _content_to_text(value)
            return strip_scaffolding(result) if self.clean else result

        if kind == "message":
            if payload.get("role") in (ir.SYSTEM, "developer"):
                return role, []
            value = message_text(payload.get("content"))
            if payload.get("role") == ir.USER:
                role = ir.USER
                if looks_like_system_prompt(value):
                    value = ""
            return role, [ir.Block.text_block(value)] if value else []
        if kind == "agent_message":
            value = message_text(payload.get("content"))
            author, recipient = payload.get("author") or "", payload.get("recipient") or ""
            return role, [ir.Block.text_block(f"[{author} → {recipient}] {value}")] if value else []
        if kind == "reasoning":
            value = message_text(payload.get("summary") or payload.get("content") or [])
            return role, [ir.Block.thinking_block(value)] if value else []
        if kind in ("function_call", "custom_tool_call"):
            args = (payload.get("arguments") or "{}") if kind == "function_call" else (payload.get("input") or "")
            return role, [ir.Block.tool_call(payload.get("call_id") or payload.get("id") or "",
                                             payload.get("name") or "unknown", args)]
        if kind in ("function_call_output", "custom_tool_call_output"):
            # Relay's lossless error annotation is separate from Codex's native
            # text output. Do not infer failure from arbitrary output strings.
            parts = []
            output = ir.tool_payload(payload.get("output"), parts)
            parts.append(ir.Block.tool_result(payload.get("call_id") or "", message_text(output) or "",
                                              payload.get("relay_is_error") is True))
            return role, parts
        if kind == "web_search_call":
            return role, [ir.Block.tool_call(payload.get("call_id") or payload.get("id") or "", "WebSearch",
                                             json.dumps(payload.get("action") or {}, ensure_ascii=False))]
        return role, []

    def read(self, sid: str) -> ir.Conversation:
        path = self.find_path(sid)
        if not path:
            raise FileNotFoundError(message_text('err.codex_session_not_found_sid', sid=sid))
        return self._parse(path)

    def _parse(self, path: str, *, names=None, lookup=None) -> ir.Conversation:
        if names is None:
            names = self._name_index()
        conv = ir.Conversation(source=self.name, path=path,
                               truncated=os.path.getsize(path) > MAX_SCAN_BYTES)
        if conv.truncated:
            # A partial replay could include content later removed by a rollback.
            return conv
        replay = _Replay(conv)
        history = History(lookup or RolloutLookup(self), MAX_SCAN_BYTES)
        for rec in history.records(path):
            rt = rec.get("type")
            pl = rec.get("payload") or {}
            ts = safe_ms(rec.get("timestamp"))

            if rt == "session_meta":
                conv.id = str(pl.get("id") or pl.get("session_id") or conv.id)
                conv.cwd = (pl.get("cwd") or "").replace("\\", "/")
                conv.created_at = conv.created_at or (iso(ts) if ts is not None else None)
                conv.meta.update({
                    "originator": pl.get("originator"),
                    "cli_version": pl.get("cli_version"),
                    "source": pl.get("source"),
                    "model_provider": pl.get("model_provider"),
                })
                nm = names.get(conv.id, {}).get("name")
                if nm:
                    conv.title = nm

            elif rt == "turn_context":
                conv.cwd = conv.cwd or (pl.get("cwd") or "").replace("\\", "/")
                conv.meta.setdefault("turn_timezone", pl.get("timezone"))
                if not conv.model and pl.get("model"):
                    conv.model = pl["model"]

            replay.observe(rec, pl, ts, self._response_blocks)

            if ts is not None:
                conv.updated_at = iso(ts)

        if history.has_parent or history.has_hidden_prefix:
            conv.meta["native_blocker"] = message_text('err.codex_dependent_native')
            if not conv.turns:
                conv.meta["history_cleared"] = True
        if history.external_images:
            conv.meta.setdefault("notes", []).append(message_text('msg.codex_external_images'))
        if replay.encrypted:
            conv.meta["encrypted_reasoning"] = replay.encrypted
        if replay.rewound and not conv.turns:
            conv.meta["history_cleared"] = True
        if not conv.id:
            conv.id = os.path.splitext(os.path.basename(path))[0]
        if not conv.title:
            conv.use_display_title(conv.first_user_text(60))
        return ir.filter_tool_payloads(conv)

    # ---------------- 写入 ----------------

    def write(self, conv: ir.Conversation, cwd: str | None = None,
              session_id: str | None = None, remap_tools: bool = True,
              include_thinking: bool = True) -> str:
        import datetime as dt

        target_cwd = (cwd or conv.cwd or os.getcwd()).replace("\\", "/")
        sid = validate_session_id(session_id if session_id is not None else uuid7())
        if session_id is not None and self.find_path(sid):
            raise FileExistsError(message_text('err.target_session_already_exists_sid', sid=sid))
        now = dt.datetime.now(dt.timezone.utc)
        out_path = os.path.join(
            self.home,
            f"{now.year:04d}", f"{now.month:02d}", f"{now.day:02d}",
            f"rollout-{now.strftime('%Y-%m-%dT%H-%M-%S')}-{sid}.jsonl",
        )

        base = now_ms()
        ordinal = 0
        lines: List[str] = []

        # session_meta（普通 dict，先手写，避免被 emit 的 type 推断污染）
        lines.append(json.dumps({
            "timestamp": iso(base),
            "ordinal": ordinal,
            "type": "session_meta",
            "payload": {
                "session_id": sid,
                "id": sid,
                "timestamp": iso(base),
                "cwd": target_cwd,
                "originator": "agent_relay",
                "cli_version": "imported",
                "source": "external-import",
                "thread_source": "user",
                # 与 Codex 自己写出的会话一致；缺少它时 thread/resume 重建出的 turn 没有 items
                "history_mode": "paginated",
                "model_provider": conv.meta.get("model_provider") or DEFAULT_MODEL_PROVIDER,
            },
        }, ensure_ascii=False))
        ordinal += 1

        def emit(ts_ms: int, kind: str, payload: Dict[str, Any]) -> None:
            nonlocal ordinal
            lines.append(json.dumps({"timestamp": iso(ts_ms), "ordinal": ordinal,
                                     "type": kind, "payload": payload}, ensure_ascii=False))
            ordinal += 1

        # Codex 按 task_started / item_completed / task_complete 重建对话轮次；
        # 只有 response_item 时 thread/read 读不到任何 turn。
        current_turn: Optional[str] = None
        last_ts = base
        turn_items: List[Any] = []
        pending_tools: Dict[str, List[Dict[str, Any]]] = {}

        def open_turn(ts_ms: int) -> str:
            tid = uuid7(ts_ms)
            emit(ts_ms, "event_msg", {"type": "task_started", "turn_id": tid, "root_turn_id": tid,
                                      "started_at": ts_ms // 1000, "collaboration_mode_kind": "default"})
            emit(ts_ms, "turn_context", {
                "turn_id": tid,
                "root_turn_id": tid,
                "cwd": target_cwd,
                "workspace_roots": [target_cwd],
                "current_date": now.strftime("%Y-%m-%d"),
                "timezone": conv.meta.get("turn_timezone") or "UTC",
                "approval_policy": {"granular": {"sandbox_approval": False, "rules": False}},
                "approvals_reviewer": "user",
                "sandbox_policy": {"type": "workspace-write"},
                "model": conv.model or "unknown",
            })
            return tid

        def close_turn(ts_ms: int, last_message: Optional[str]) -> None:
            nonlocal current_turn
            if current_turn:
                # Completed history items retain call order even if their results
                # arrive later. They are display records, never live tool requests.
                for item_ts, item in turn_items:
                    emit(item_ts, "event_msg", {"type": "item_completed", "thread_id": sid,
                                                "turn_id": current_turn, "item": item,
                                                "started_at_ms": item_ts, "completed_at_ms": ts_ms})
                emit(ts_ms, "event_msg", {"type": "task_complete", "turn_id": current_turn,
                                          "last_agent_message": last_message,
                                          "started_at": ts_ms // 1000, "completed_at": ts_ms // 1000})
                current_turn = None
                turn_items.clear()
                pending_tools.clear()

        def item_completed(ts_ms: int, item: Dict[str, Any]) -> None:
            turn_items.append((ts_ms, item))

        def tool_history(ts_ms, name, arguments):
            # Generic imported history avoids claiming a foreign tool is a
            # native Codex command, file edit or installed executable tool.
            try:
                arguments = json.loads(arguments)
            except (ValueError, TypeError):
                pass
            item = {"type": "DynamicToolCall", "id": uuid7(ts_ms), "namespace": "agent_relay_import",
                    "tool": name, "arguments": arguments, "status": "completed",
                    "content_items": None, "success": None}
            item_completed(ts_ms, item)
            return item

        last_assistant_text: Optional[str] = None

        for turn in conv.turns:
            ts = safe_ms(turn.ts) or (base + ordinal)

            if turn.role == ir.USER:
                texts = [b.text for b in turn.blocks if b.kind in (ir.TEXT, ir.IMAGE) and b.text]
                if not texts:
                    continue
                close_turn(last_ts, last_assistant_text)
                last_assistant_text = None
                last_ts = ts
                current_turn = open_turn(ts)
                user_text = "\n".join(texts)
                emit(ts, "response_item", {
                    "type": "message", "id": f"msg_{uuid7(ts)}", "role": ir.USER,
                    "content": [{"type": "input_text", "text": user_text}],
                })
                item_completed(ts, {"type": "UserMessage", "id": uuid7(ts),
                                    "content": [{"type": "text", "text": user_text, "text_elements": []}]})
                continue

            if turn.role != ir.ASSISTANT:
                continue
            if current_turn is None:
                last_ts = ts
                current_turn = open_turn(ts)

            for b in turn.blocks:
                ts_b = ts + (ordinal % 1000)
                last_ts = max(last_ts, ts_b)
                if b.kind == ir.THINKING and include_thinking:
                    lines.append(json.dumps({
                        "timestamp": iso(ts_b), "ordinal": ordinal, "type": "response_item",
                        "payload": {"type": "reasoning",
                                    "summary": [{"type": "summary_text", "text": b.text}],
                                    "encrypted_content": None},
                    }, ensure_ascii=False))
                    ordinal += 1
                    item_completed(ts_b, {"type": "Reasoning", "id": uuid7(ts_b),
                                          "summary_text": [b.text], "raw_content": []})
                elif b.kind == ir.TEXT:
                    lines.append(json.dumps({
                        "timestamp": iso(ts_b), "ordinal": ordinal, "type": "response_item",
                        "payload": {"type": "message", "id": f"msg_{uuid7(ts_b)}",
                                    "role": ir.ASSISTANT,
                                    "content": [{"type": "output_text", "text": b.text}]},
                    }, ensure_ascii=False))
                    ordinal += 1
                    item_completed(ts_b, {"type": "AgentMessage", "id": uuid7(ts_b),
                                          "content": [{"type": "Text", "text": b.text}],
                                          "phase": "final_answer"})
                    last_assistant_text = b.text
                elif b.kind == ir.TOOL_CALL:
                    name = ToolNameMap.convert(b.name, "codex", remap_tools)
                    lines.append(json.dumps({
                        "timestamp": iso(ts_b), "ordinal": ordinal, "type": "response_item",
                        "payload": {"type": "function_call",
                                    "id": f"fc_{uuid7(ts_b)}",
                                    "name": name,
                                    "arguments": b.arguments or "{}",
                                    "call_id": b.call_id or f"call_{uuid7(ts_b)}"},
                    }, ensure_ascii=False))
                    ordinal += 1
                    item = tool_history(ts_b, name, b.arguments or "{}")
                    if b.call_id:
                        pending_tools.setdefault(b.call_id, []).append(item)
                elif b.kind == ir.TOOL_RESULT:
                    lines.append(json.dumps({
                        "timestamp": iso(ts_b), "ordinal": ordinal, "type": "response_item",
                        "payload": {"type": "function_call_output",
                                    "id": f"fco_{uuid7(ts_b)}",
                                    "call_id": b.call_id, "output": b.output or "",
                                    "relay_is_error": b.is_error},
                    }, ensure_ascii=False))
                    ordinal += 1
                    waiting = pending_tools.get(b.call_id)
                    item = waiting.pop(0) if waiting else tool_history(
                        ts_b, "unpaired_result", json.dumps({"call_id": b.call_id}))
                    item.update(status="failed" if b.is_error else "completed", success=not b.is_error,
                                content_items=[{"type": "inputText", "text": b.output or ""}])

        close_turn(last_ts, last_assistant_text)
        self._publish(out_path, lines, sid, conv.title, base)
        return out_path

    def _publish(self, out_path, lines, sid, title, timestamp):
        if not title:
            atomic_write(out_path, lines, overwrite=False)
            return
        # Use the native-import publication lock too: Relay imports must not
        # race with one another while updating the shared title index.
        ensure_directory(self.root)
        lock = os.path.join(self.root, ".relay-import.publish-lock")
        with open(lock, "x"):
            pass
        try:
            original = b""
            if os.path.exists(self.index_path):
                with open(self.index_path, "rb") as handle:
                    original = handle.read(MAX_INDEX_BYTES + 1)
                if len(original) > MAX_INDEX_BYTES:
                    raise ValueError(message_text('err.target_codex_title_index_is_too_large_migration_stopped'))
            entry = json.dumps({"id": sid, "thread_name": title, "updated_at": iso(timestamp)},
                               ensure_ascii=False).encode("utf-8") + b"\n"
            separator = b"\n" if original and not original.endswith(b"\n") else b""
            atomic_write(out_path, lines, overwrite=False)
            try:
                # External Codex processes do not take Relay's lock.
                current = b""
                if os.path.exists(self.index_path):
                    with open(self.index_path, "rb") as handle:
                        current = handle.read(MAX_INDEX_BYTES + 1)
                if current != original:
                    raise ValueError(message_text('err.codex_title_index_is_changing_close_the_app_and_retry'))
                atomic_write(self.index_path, [original, separator, entry], encoding=None, append_to=original)
            except BaseException:
                os.unlink(out_path)
                raise
        finally:
            os.unlink(lock)
