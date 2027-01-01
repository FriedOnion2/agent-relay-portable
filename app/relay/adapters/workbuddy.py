"""WorkBuddy 会话适配器，与 DeepSeek Harness / CodeBuddy 独立。

存储结构：
    ~/.workbuddy/projects/<cwd-slug>/<sessionId>.jsonl
    ~/.workbuddy/sessions/<pid>.json          （进程元数据，可选）

记录类型：session-meta / ai-title / message / reasoning /
          function_call / function_call_result / file-history-snapshot
"""

from __future__ import annotations

from ..messages import text as message_text, error_text

import json
import os
from typing import Dict, Iterable, List, Optional

from .. import archive, ir
from . import codebuddy_history
from ..clean import strip_scaffolding
from ..locations import resolve_home
from ..paths import iso, read_jsonl, safe_ms, atomic_write, uuid7, now_ms, native_path, validate_session_id
from .base import BaseAdapter, SessionInfo, ToolNameMap

MAX_SCAN_BYTES = 32 * 1024 * 1024


class WorkBuddyAdapter(BaseAdapter):
    name = "workbuddy"
    label = "WorkBuddy"

    def __init__(self, home: str | None = None, clean: bool = True):
        root = resolve_home(self.name, home)
        self.root = root
        self.home = os.path.join(root, "projects")
        self.sessions_meta_dir = os.path.join(root, "sessions")
        self.clean = clean

    # ---------------- 发现 ----------------

    def discover(self) -> Iterable[SessionInfo]:
        cwd_map = self._cwd_from_sessions_meta()
        for path in self._iter_files(self.home, "*.jsonl"):
            if 'subagents' in os.path.relpath(path, self.home).replace('\\', '/').split('/')[1:-1]:
                continue
            try:
                info = self._cached_summary(path, lambda path=path: self._peek(path), content_limit=MAX_SCAN_BYTES)
            except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
                st = self._stat(path)
                sid = os.path.splitext(os.path.basename(path))[0]
                info = SessionInfo(self.name, sid, sid, '', '', None, st['updated_ms'], st['size'], 0, path,
                                   False, error_text(exc))
            if info:
                info.cwd = info.cwd or cwd_map.get(info.id, '').replace('\\', '/')
                yield info

    def _cwd_from_sessions_meta(self) -> Dict[str, str]:
        """<pid>.json 里记录了 sessionId -> cwd，用来补全 projects 目录缺失的信息。"""
        out: Dict[str, str] = {}
        for p in self._iter_files(self.sessions_meta_dir, "*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if (isinstance(d.get("sessionId"), str) and isinstance(d.get("cwd"), str)
                        and d["sessionId"] and d["cwd"]):
                    out[d["sessionId"]] = d["cwd"]
            except Exception:
                continue
        return out

    def _peek(self, path: str) -> Optional[SessionInfo]:
        st = self._stat(path)
        conv = self._parse(path)
        if conv.truncated:
            raise ValueError(message_text('err.source_session_is_incomplete_cannot_save_a_native_storage_package'))
        if not conv.turns and not conv.title and not conv.meta.get('history_cleared'):
            return None
        return SessionInfo(
            self.name, conv.id, conv.title or message_text('ui.untitled_session'), conv.cwd, conv.model or '',
            safe_ms(conv.created_at), safe_ms(conv.updated_at, st['updated_ms']), st['size'], len(conv.turns), path,
        )

    # ---------------- 读取 ----------------

    def read(self, sid: str) -> ir.Conversation:
        path = self.find_path(sid)
        if not path:
            raise FileNotFoundError(message_text('err.workbuddy_session_not_found_sid', sid=sid))
        return self._with_project(self._parse(path))

    def _with_project(self, conv, selection=None):
        if not conv.cwd:
            conv.cwd = self._cwd_from_sessions_meta().get(conv.id, '').replace('\\', '/')
            if selection and selection.cwd != conv.cwd:
                raise ValueError(message_text('err.session_changed_during_scan'))
        return conv

    def _parse(self, path: str) -> ir.Conversation:
        if archive.is_link(path):
            raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
        if os.path.getsize(path) > MAX_SCAN_BYTES:
            return ir.Conversation(source=self.name, path=path, truncated=True)
        records = [row for row, _ in read_jsonl(path, MAX_SCAN_BYTES, strict=True)]
        rows, title, cleared = codebuddy_history.replay(records)
        conv = self._parse_records(path, rows)
        if title:
            conv.title = title
        else:
            conv.use_display_title(codebuddy_history.fallback_title(conv))
        if cleared:
            conv.meta['history_cleared'] = True
        return ir.filter_tool_payloads(conv)

    def _parse_records(self, path, records) -> ir.Conversation:
        conv = ir.Conversation(
            source=self.name,
            id=os.path.splitext(os.path.basename(path))[0],
            path=path,
            truncated=os.path.getsize(path) > MAX_SCAN_BYTES,
        )
        pending_assistant: Optional[ir.Turn] = None   # 累积同一个 assistant 回合
        call_names: Dict[str, str] = {}              # callId -> tool name

        def flush():
            nonlocal pending_assistant
            if pending_assistant and pending_assistant.blocks:
                conv.turns.append(pending_assistant)
            pending_assistant = None

        def ensure_assistant(ts_ms):
            nonlocal pending_assistant
            if pending_assistant is None:
                pending_assistant = ir.Turn(role=ir.ASSISTANT, ts=iso(ts_ms) if ts_ms is not None else None,
                                            source_type=f"{self.name}-turn")

        for rec in records:
            rt = rec.get("type")
            ts = safe_ms(rec.get("timestamp"))

            if not conv.created_at and ts is not None:
                conv.created_at = iso(ts)
            if rt == "session-meta":
                conv.meta.update(rec.get("meta") or {})

            elif rt == "message":
                role = codebuddy_history.role(rec) or ir.USER
                if role not in (ir.USER, ir.ASSISTANT):
                    role = ir.SYSTEM
                cwd = rec.get("cwd")
                if cwd and not conv.cwd:
                    conv.cwd = cwd.replace("\\", "/")
                model = (rec.get("providerData") or {}).get("model")
                if model and not conv.model:
                    conv.model = model

                content = rec.get("content") or (rec.get("message") or {}).get("content") or []
                if isinstance(content, str):
                    content = [{"type": "text", "text": content}]
                parts = [b["text"] for b in content if isinstance(b, dict) and b.get("text") and
                         (b.get("type") in ("input_text", "output_text", "text") or set(b) == {"text"})]
                # A reminder can start in one block and end in another. Strip
                # the complete envelope before deriving the title or indexing.
                if self.clean and any("<" in part for part in parts):
                    parts = [strip_scaffolding("\n".join(parts))]
                elif self.clean:
                    parts = [part.strip() for part in parts]
                blocks = [ir.Block.text_block(part) for part in parts if part]

                if not blocks:
                    continue

                if role != ir.ASSISTANT:
                    flush()
                    conv.turns.append(ir.Turn(role=role, blocks=blocks, ts=iso(ts) if ts is not None else None,
                                              source_type="message"))
                else:
                    ensure_assistant(ts)
                    for blk in blocks:
                        pending_assistant.blocks.append(blk)
                    if model:
                        pending_assistant.model = model

            elif rt == "reasoning":
                raw = rec.get("rawContent") or []
                text = ""
                if isinstance(raw, list):
                    text = "\n\n".join(
                        (x.get("text") or "") for x in raw
                        if isinstance(x, dict) and x.get("type") == "reasoning_text"
                    )
                if not text:
                    text = "\n".join(x.get("text", "") for x in (rec.get("content") or []) if isinstance(x, dict))
                if not text:
                    text = rec.get("text") or ""
                if self.clean:
                    text = strip_scaffolding(text)
                if text:
                    ensure_assistant(ts)
                    pending_assistant.blocks.append(ir.Block.thinking_block(text))

            elif rt == "function_call":
                flush()
                cid = rec.get("callId") or rec.get("id") or ""
                name = rec.get("name") or "unknown"
                args = rec.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args or {}, ensure_ascii=False)
                call_names[cid] = name
                ensure_assistant(ts)
                pending_assistant.blocks.append(ir.Block.tool_call(cid, name, args))

            elif rt == "function_call_result":
                cid = rec.get("callId") or ""
                ensure_assistant(ts)
                out = rec.get("output")
                if isinstance(out, dict):
                    out = ir.tool_payload(out, pending_assistant.blocks)
                    out = out["text"] if isinstance(out.get("text"), str) else json.dumps(out, ensure_ascii=False)
                elif out is None:
                    out = ""
                elif not isinstance(out, str):
                    out = json.dumps(out, ensure_ascii=False)
                pending_assistant.blocks.append(
                    ir.Block.tool_result(cid, out or "", is_error=str(rec.get("status")) == "error")
                )
                call_names.pop(cid, None)

            # file-history-snapshot 等直接忽略

            if ts is not None:
                conv.updated_at = iso(ts)

        flush()

        # Storage directory is not the project's working directory.
        return conv

    # ---------------- 写入 ----------------

    def write(self, conv: ir.Conversation, cwd: str | None = None,
              session_id: str | None = None, remap_tools: bool = True,
              include_thinking: bool = True) -> str:
        target_cwd = (cwd or conv.cwd or os.getcwd()).replace("\\", "/")
        sid = validate_session_id(session_id if session_id is not None else uuid7())
        slug = self.project_dir_for(target_cwd)
        out_path = os.path.join(self.home, slug, f"{sid}.jsonl")
        win_cwd = native_path(target_cwd)

        lines: List[str] = []
        base = now_ms()

        def rid(i: int) -> str:
            return uuid7(base + i)

        # 会话元信息
        lines.append(json.dumps({
            "type": "session-meta", "id": rid(0), "sessionId": sid,
            "timestamp": base, "meta": {"relay.imported-from": conv.source or "unknown"},
        }, ensure_ascii=False))

        if conv.title:
            lines.append(json.dumps({
                "type": "ai-title", "id": rid(1), "timestamp": base + 1,
                "aiTitle": conv.title, "sessionId": sid, "cwd": win_cwd,
            }, ensure_ascii=False))

        seq = 2 if conv.title else 1
        previous = None

        def emit(record):
            nonlocal previous, seq
            if previous is not None:
                record['parentId'] = previous
            previous = record['id']
            lines.append(json.dumps(record, ensure_ascii=False))
            seq += 1

        for turn in conv.turns:
            ts = safe_ms(turn.ts) or (base + seq)
            if turn.role == ir.USER:
                texts = [b.text for b in turn.blocks if b.kind in (ir.TEXT, ir.IMAGE) and (b.text or b.media_type)]
                if not texts:
                    continue
                content = [{"type": "input_text" if b.kind != ir.IMAGE else "input_image",
                            "text": b.text} for b in turn.blocks
                           if b.kind in (ir.TEXT, ir.IMAGE) and b.text]
                if not content:
                    continue
                emit({
                    "id": rid(seq), "timestamp": ts, "type": "message", "role": ir.USER,
                    "content": content, "sessionId": sid, "cwd": win_cwd,
                })
                continue

            if turn.role != ir.ASSISTANT:
                continue

            for b in turn.blocks:
                ts_b = ts + (seq % 1000)
                if b.kind == ir.THINKING and include_thinking:
                    emit({
                        "id": rid(seq), "timestamp": ts_b, "type": "reasoning",
                        "providerData": {"relay.source": conv.source},
                        "content": [], "rawContent": [{"type": "reasoning_text", "text": b.text}],
                        "sessionId": sid, "cwd": win_cwd,
                    })
                elif b.kind == ir.TEXT:
                    emit({
                        "id": rid(seq), "timestamp": ts_b, "type": "message", "role": ir.ASSISTANT,
                        "content": [{"type": "output_text", "text": b.text}],
                        "sessionId": sid, "cwd": win_cwd,
                    })
                elif b.kind == ir.TOOL_CALL:
                    name = ToolNameMap.convert(b.name, self.name, remap_tools)
                    cid = b.call_id or f"call-{rid(seq)}"
                    emit({
                        "id": rid(seq), "timestamp": ts_b, "type": "function_call",
                        "callId": cid, "name": name, "arguments": b.arguments or "{}",
                        "sessionId": sid, "cwd": win_cwd,
                    })
                elif b.kind == ir.TOOL_RESULT:
                    emit({
                        "id": rid(seq), "timestamp": ts_b, "type": "function_call_result",
                        "name": b.meta.get("name", ""), "callId": b.call_id,
                        "status": "error" if b.is_error else "completed",
                        "output": {"type": "text", "text": b.output or ""},
                        "sessionId": sid, "cwd": win_cwd,
                    })

        atomic_write(out_path, lines, overwrite=False)
        return out_path
