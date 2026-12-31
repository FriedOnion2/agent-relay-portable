"""Claude Code 会话适配器。

存储结构：
    ~/.claude/projects/<cwd-slug>/<sessionId>.jsonl

记录是一条"扁平 + 链式 parentUuid"的结构：
    {"type":"user"|"assistant"|"summary", "uuid":..., "parentUuid":...,
     "sessionId":..., "cwd":..., "timestamp":..., "message":{...}, ...}
"""

from __future__ import annotations

from ..messages import text as message_text, error_text

import json
import os
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

from .. import ir
from ..clean import strip_scaffolding
from ..paths import iso, read_jsonl, safe_ms, atomic_write, uuid7, now_ms, validate_session_id
from .base import BaseAdapter, SessionInfo, ToolNameMap

MAX_SCAN_BYTES = 32 * 1024 * 1024
TITLE_TYPES = ("summary", "custom-title", "ai-title")


def _visible(entry):
    return not any(entry.get(k) for k in ("isSidechain", "isMeta", "teamName"))


def _response_key(entry):
    message = entry.get("message") or {}
    mid = message.get("id") if isinstance(message, dict) else None
    if entry.get("type") == "assistant" and isinstance(mid, str) and mid and _visible(entry):
        return (entry.get("agentId"), mid)
    return None


def _call_ids(entry, kind, key):
    msg = entry.get("message")
    if isinstance(msg, dict):
        for block in _iter_content(msg):
            value = block.get(key)
            if block.get("type") == kind and isinstance(value, str) and value:
                yield value


def _parallel_tools(entries, chain, visited):
    """Attach calls from the same response when tool results fork parentUuid."""
    anchors = {key: r["uuid"] for r in chain if (key := _response_key(r))}
    if not anchors:
        return chain
    owners, siblings, results = {}, {}, {}
    for entry in entries:
        key = _response_key(entry)
        if not key:
            continue
        calls = list(_call_ids(entry, "tool_use", "id"))
        for cid in calls:
            if owners.setdefault(cid, key) != key:
                owners[cid] = None  # an ambiguous call never joins two branches
        if key in anchors and entry["uuid"] not in visited and calls:
            siblings.setdefault(key, []).append(entry)

    answered = {cid for r in chain for cid in _call_ids(r, "tool_result", "tool_use_id")}
    groups = {entry["uuid"]: _response_key(entry) for entry in entries}
    # Direct children of the tool-producing response take precedence over
    # out-of-order recovery rows that only carry a matching tool ID.
    for entry in sorted(entries, key=lambda row: groups.get(row.get("parentUuid")) not in anchors):
        if (entry["uuid"] in visited or not _visible(entry) or entry.get("type") != "user"
                or not entry.get("parentUuid")):
            continue
        ids = list(_call_ids(entry, "tool_result", "tool_use_id"))
        if not ids or any(cid in answered for cid in ids):
            continue
        owner = owners.get(ids[0])
        if not owner or owner not in anchors or owner[0] != entry.get("agentId"):
            continue
        parent = groups.get(entry.get("parentUuid"))
        if parent and parent != owner:
            continue
        if any(owners.get(cid) != owner for cid in ids):
            continue
        # A mixed message on a different branch must never resurrect its
        # user text. Only recover the correlated tool result blocks.
        content = [b for b in _iter_content(entry["message"]) if b.get("type") == "tool_result"
                   and b.get("tool_use_id") in ids]
        results.setdefault(owner, []).append(dict(entry, message=dict(entry["message"], content=content)))
        answered.update(ids)

    if not siblings and not results:
        return chain
    merged = []
    for entry in chain:
        merged.append(entry)
        key = _response_key(entry)
        if key and anchors[key] == entry["uuid"]:
            for group in (siblings, results):
                merged.extend(sorted(group.get(key, ()), key=lambda row: str(row.get("timestamp") or "")))
    return merged


def active_chain(records):
    """Select visible main-chain messages, following parentUuid (not logicalParentUuid)."""
    kinds = {"user", "assistant", "progress", "system", "attachment"}
    entries = [r for r in records if r.get("type") in kinds and isinstance(r.get("uuid"), str)]
    if not entries or not any("parentUuid" in r for r in entries):
        return records, []
    indexed = {r["uuid"]:r for r in entries}
    positions = {r["uuid"]:i for i, r in enumerate(entries)}
    entries = list(indexed.values())
    parents = {r.get("parentUuid") for r in entries if r.get("parentUuid")}
    leaves = []
    for terminal in entries:
        if terminal["uuid"] in parents:
            continue
        current, visited = terminal, set()
        while current and current["uuid"] not in visited:
            visited.add(current["uuid"])
            if current.get("type") in ("user", "assistant") and not current.get("isMeta"):
                leaves.append(current)
                break
            current = indexed.get(current.get("parentUuid"))
    main_leaves = [r for r in leaves if _visible(r)]
    if not leaves:
        # A cycle is corrupt, not an empty conversation.
        if any(r.get("type") in ("user", "assistant") and _visible(r) for r in entries):
            raise ValueError(message_text('err.claude_parentuuid_chain_contains_a_cycle_cannot_determine_the_valid_session'))
        return [r for r in records if r.get("type") in TITLE_TYPES], []
    current = max(main_leaves or leaves, key=lambda r:positions[r["uuid"]])
    chain, visited = [], set()
    while current:
        uid = current["uuid"]
        if uid in visited:
            raise ValueError(message_text('err.claude_parentuuid_chain_contains_a_cycle'))
        visited.add(uid)
        chain.append(current)
        parent = current.get("parentUuid")
        if parent and parent not in indexed:
            raise ValueError(message_text('err.claude_parentuuid_chain_has_missing_records_complete_migration_is_not_possible'))
        current = indexed.get(parent)
    chain.reverse()
    chain = _parallel_tools(entries, chain, visited)
    result = [r for r in records if r.get("type") in TITLE_TYPES]
    result.extend(r for r in chain if _visible(r))
    omitted = len(entries) - len(chain)
    notes = [message_text('msg.claude_branch_omitted', omitted=omitted)] if omitted else []
    return result, notes


def _iter_content(msg: Dict[str, Any]) -> List[Dict[str, Any]]:
    c = msg.get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    if isinstance(c, list):
        return [x for x in c if isinstance(x, dict)]
    return []


def _stringify_tool_result(x: Any) -> str:
    """tool_result 的 content 可能是字符串或块数组，统一成字符串。"""
    if isinstance(x, str):
        return x
    if isinstance(x, list):
        parts = []
        for b in x:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text") or "")
                else:
                    parts.append(json.dumps(b, ensure_ascii=False))
        return "\n".join(p for p in parts if p)
    if x is None:
        return ""
    return json.dumps(x, ensure_ascii=False)


class ClaudeAdapter(BaseAdapter):
    name = "claude"
    label = "Claude Code"
    # Full source counts scan every transcript; keep common multi-page stores
    # warm without sharing cached rows between the CLI and SDK source views.
    _summary_cache_limit = 4096

    def __init__(self, home: str | None = None, clean: bool = True):
        root = (home
                or os.environ.get("RELAY_CLAUDE_HOME")
                or os.environ.get("CLAUDE_CONFIG_DIR")
                or os.path.expanduser(os.path.join("~", ".claude")))
        self.root = root
        self.home = os.path.join(root, "projects")
        self.clean = clean

    # ---------------- 发现 ----------------

    def project_dir_for(self, cwd):
        # Both the CLI and SDK list sessions by the same canonical project key.
        from ..native_import import _project_key
        if os.path.isdir(cwd):
            cwd = os.path.realpath(cwd)
        return _project_key(unicodedata.normalize('NFC', cwd))

    def discover(self) -> Iterable[SessionInfo]:
        for path in self._iter_files(self.home, "*.jsonl"):
            try:
                info = self._cached_summary(path, lambda path=path: self._peek(path),
                                            content_limit=MAX_SCAN_BYTES, prefix=True)
            except (OSError, ValueError) as exc:
                st = self._stat(path)
                info = SessionInfo(self.name, os.path.splitext(os.path.basename(path))[0],
                                   message_text('ui.claude_read_restricted'), "", "", None, st["updated_ms"], st["size"], 0,
                                   path, False, error_text(exc))
            if info:
                yield info

    def _peek(self, path: str) -> Optional[SessionInfo]:
        st = self._stat(path)
        conv = self._parse(path)
        if conv.truncated and not conv.turns:
            return SessionInfo(self.name, conv.id, message_text('ui.claude_read_restricted'), conv.cwd, conv.model or "",
                               None, st["updated_ms"], st["size"], 0, path, False,
                               message_text('err.claude_first_message_oversized'))
        if not conv.turns and not conv.title and not conv.meta.get("history_cleared"):
            return None
        return SessionInfo(
            source=self.name, id=conv.id, title=conv.title or conv.first_user_text(60) or message_text('ui.untitled_session'),
            cwd=conv.cwd, model=conv.model or "", created_ms=safe_ms(conv.created_at),
            updated_ms=safe_ms(conv.updated_at) or st["updated_ms"], size=st["size"],
            turns=len(conv.turns), path=path,
        )

    # ---------------- 读取 ----------------

    def read(self, sid: str) -> ir.Conversation:
        path = self.find_path(sid)
        if not path:
            raise FileNotFoundError(message_text('err.claude_session_not_found_sid', sid=sid))
        return self._parse(path)

    def _parse(self, path: str) -> ir.Conversation:
        conv = ir.Conversation(
            source=self.name,
            id=os.path.splitext(os.path.basename(path))[0],
            path=path,
            truncated=os.path.getsize(path) > MAX_SCAN_BYTES,
        )
        loaded = list(read_jsonl(path, MAX_SCAN_BYTES, strict=True))
        if any(r.get("session_id") and "sessionId" not in r for r, _ in loaded):
            raise ValueError(message_text('err.this_is_sdk_cli_stream_output_not_a_resumable_native_claude_transcript'))
        timestamps = [safe_ms(r.get("timestamp")) for r, _ in loaded]
        timestamps = [ts for ts in timestamps if ts is not None]
        if timestamps:
            conv.created_at = iso(min(timestamps))
            conv.updated_at = iso(max(timestamps))
        selected, notes = active_chain([rec for rec, _ in loaded])
        if notes:
            conv.meta["notes"] = notes
        conv.meta["read_mode"] = "active-parent-chain"
        for field in ("customTitle", "aiTitle", "summary"):
            conv.title = next((r[field] for r in reversed(selected) if r.get("type") in TITLE_TYPES
                               and not ir.hidden(r) and not ir.is_thought(r)
                               and isinstance(r.get(field), str) and r[field].strip()), "")
            if conv.title:
                break
        for rec in selected:
            rt = rec.get("type")
            ts = safe_ms(rec.get("timestamp"))
            if not conv.cwd and rec.get("cwd"):
                conv.cwd = rec["cwd"].replace("\\", "/")
            if rt not in ("user", "assistant"):
                continue
            if not _visible(rec):
                continue

            msg = rec.get("message") or {}
            if ir.hidden(rec) or ir.hidden(msg):
                continue
            analysis = ir.is_thought(rec) or ir.is_thought(msg)
            role = msg.get("role") or rt
            model = msg.get("model")
            if model and not conv.model:
                conv.model = model

            blocks: List[ir.Block] = []
            for b in _iter_content(msg):
                bt = b.get("type")
                if ir.redacted_thought(b):
                    conv.meta["encrypted_reasoning"] = conv.meta.get("encrypted_reasoning", 0) + 1
                elif ir.hidden(b):
                    continue
                elif analysis or ir.is_thought(b):
                    text = b.get("thinking") or b.get("text") or ""
                    if self.clean:
                        text = strip_scaffolding(text)
                    if text:
                        blocks.append(ir.Block.thinking_block(text))
                elif bt == "text":
                    text = b.get("text") or ""
                    if self.clean:
                        text = strip_scaffolding(text)
                    if text:
                        blocks.append(ir.Block.text_block(text))
                elif bt == "tool_use":
                    cid = b.get("id") or ""
                    args = ir.tool_payload(b.get("input"), blocks)
                    if not isinstance(args, str):
                        args = json.dumps(args or {}, ensure_ascii=False)
                    blocks.append(ir.Block.tool_call(cid, b.get("name") or "unknown", args))
                elif bt == "tool_result":
                    out = _stringify_tool_result(ir.tool_payload(b.get("content"), blocks))
                    if self.clean:
                        out = strip_scaffolding(out)
                    blk = ir.Block.tool_result(b.get("tool_use_id") or "", out,
                                               is_error=bool(b.get("is_error")))
                    blocks.append(blk)
                elif bt in ir.MEDIA_KINDS:
                    # Native packages copy the file directly. Never treat base64
                    # data or an attachment locator as a user-authored message.
                    blocks.append(ir.Block(ir.IMAGE))
                else:
                    cleaned = ir.tool_payload(b, blocks)
                    if cleaned:
                        blocks.append(ir.Block(kind=ir.RAW, meta={"source_block":cleaned}))

            if not blocks:
                continue
            # 工具结果在 Claude 中存为 user；在 IR 中属于助手动作。
            # 混合消息按连续角色分组，保留工具结果和真实用户文字的顺序。
            default_role = role if role in (ir.USER, ir.ASSISTANT, ir.SYSTEM) else ir.USER
            grouped: list = []
            for block in blocks:
                block_role = ir.ASSISTANT if block.kind == ir.TOOL_RESULT else default_role
                if grouped and grouped[-1].role == block_role:
                    grouped[-1].blocks.append(block)
                else:
                    grouped.append(ir.Turn(role=block_role, blocks=[block], ts=iso(ts) if ts is not None else None,
                                           model=model, source_type=rt,
                                           meta={k:rec[k] for k in ("uuid", "parentUuid", "isCompactSummary") if k in rec}))
            conv.turns.extend(grouped)
        if not conv.turns and conv.meta.get("encrypted_reasoning"):
            conv.meta["history_cleared"] = True
        return conv

    # ---------------- 写入 ----------------

    def write(self, conv: ir.Conversation, cwd: str | None = None,
              session_id: str | None = None, remap_tools: bool = True,
              include_thinking: bool = True) -> str:
        target_cwd = (cwd or conv.cwd or os.getcwd()).replace("\\", "/")
        sid = validate_session_id(session_id if session_id is not None else uuid7())
        slug = self.project_dir_for(target_cwd)
        out_path = os.path.join(self.home, slug, f"{sid}.jsonl")

        base = now_ms()
        seq = 0

        def rid() -> str:
            nonlocal seq
            seq += 1
            return uuid7(base + seq)

        def base_record(uuid: str, parent: Optional[str], ts_ms: int) -> Dict[str, Any]:
            return {
                "parentUuid": parent,
                "isSidechain": False,
                "userType": "external",
                "cwd": target_cwd,
                "sessionId": sid,
                "version": "1.0.62",
                "type": "user",
                "uuid": uuid,
                "timestamp": iso(ts_ms),
            }

        lines: List[str] = []
        parent: Optional[str] = None

        if conv.title or conv.meta.get("summary"):
            lines.append(json.dumps({
                "type": "summary",
                "summary": conv.title or conv.meta.get("summary"),
                "leafUuid": "",
            }, ensure_ascii=False))

        for turn in conv.turns:
            ts = safe_ms(turn.ts) or base + seq
            uid = rid()
            if turn.role == ir.USER:
                content = [{"type": "text", "text": b.text} for b in turn.blocks
                           if b.kind in (ir.TEXT, ir.IMAGE) and b.text]
                if not content:
                    continue
                rec = base_record(uid, parent, ts)
                rec["message"] = {"role": ir.USER, "content": content}
                lines.append(json.dumps(rec, ensure_ascii=False))
                parent = uid
                continue

            if turn.role != ir.ASSISTANT:
                continue

            content: List[Dict[str, Any]] = []

            def flush_content():
                nonlocal parent, content
                if not content:
                    return
                assistant_id = rid()
                rec = base_record(assistant_id, parent, ts)  # noqa: B023 - called within the same loop iteration
                rec["type"] = "assistant"
                rec["message"] = {
                    "role": ir.ASSISTANT,
                    "model": turn.model or conv.model or "unknown",  # noqa: B023
                    "id": f"msg_{assistant_id}", "type": "message", "content": content,
                    "stop_reason": "tool_use" if content[-1]["type"] == "tool_use" else "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                }
                lines.append(json.dumps(rec, ensure_ascii=False))
                parent = assistant_id
                content = []

            for b in turn.blocks:
                if b.kind == ir.THINKING and include_thinking:
                    content.append({"type": "thinking", "thinking": b.text, "signature": ""})
                elif b.kind == ir.TEXT:
                    if content and content[-1].get("type") == "text":
                        content[-1]["text"] += "\n\n" + b.text
                    else:
                        content.append({"type": "text", "text": b.text})
                elif b.kind == ir.TOOL_CALL:
                    name = ToolNameMap.convert(b.name, "claude", remap_tools)
                    try:
                        inp = json.loads(b.arguments) if b.arguments else {}
                    except Exception:
                        inp = {"_raw": b.arguments}
                    content.append({"type": "tool_use", "id": b.call_id or f"toolu_{uid}",
                                    "name": name, "input": inp})
                elif b.kind == ir.TOOL_RESULT:
                    # 先写前面的助手块，工具结果即使独占一轮也必须写入。
                    flush_content()
                    rid_res = rid()
                    rec2 = base_record(rid_res, parent, ts)
                    rec2["message"] = {"role": ir.USER, "content": [
                        {"type": "tool_result", "tool_use_id": b.call_id,
                         "content": b.output or "", "is_error": bool(b.is_error)}
                    ]}
                    rec2["toolUseResult"] = {"stdout": b.output or "", "stderr": "",
                                             "interrupted": False, "isImage": False}
                    lines.append(json.dumps(rec2, ensure_ascii=False))
                    parent = rid_res
            flush_content()

        atomic_write(out_path, lines, overwrite=False)
        return out_path
