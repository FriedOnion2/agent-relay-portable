"""Read Grok Build's replay log, or the derived chat cache if the log is absent.

The replay stream is authoritative, including for a rewind to an empty session.
Nothing in a transcript can name an external file to open.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from .. import archive, ir
from ..messages import error_text, text
from ..paths import iso, safe_ms, validate_session_id
from . import grok_display
from .base import SessionInfo, _file_stamp
from .context import ContextSource, _string

MAX_ITEMS = 100000
SUMMARY = 'summary.json'
UPDATES = 'updates.jsonl'
CHAT = 'chat_history.jsonl'


def invalid():
    return ValueError(text('err.grok_record'))


class _Hidden(ValueError):
    """Do not list background sessions, even as unreadable records."""


_CONTEXT_TAG = re.compile(r'<(/?)(fork-context|resume-context|skill_information|user_info)>')


def _visible_prompt(value, stack):
    # A wrapper may span more than one streamed chunk. Do this after joining.
    pieces, start = [], 0
    for match in _CONTEXT_TAG.finditer(value):
        closing, tag = match.groups()
        if not closing:
            if not stack:
                pieces.append(value[start:match.start()])
            stack.append(tag)
        elif stack and stack[-1] == tag:
            stack.pop()
            if not stack:
                start = match.end()
                while start < len(value) and value[start].isspace():
                    start += 1
    if not stack:
        pieces.append(value[start:])
    return ''.join(pieces)


def _json(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _blocks(content):
    if isinstance(content, str):
        return [ir.Block.text_block(content)] if content else []
    result = []
    for part in content if isinstance(content, list) else [content]:
        if not isinstance(part, dict):
            continue
        if ir.hidden(part) or ir.is_thought(part):
            continue
        if part.get('type') in ir.MEDIA_KINDS:
            result.append(ir.Block(ir.IMAGE, media_type=_string(part.get('mimeType')) or 'image'))
        elif part.get('type') == 'content':
            result.extend(_blocks(part.get('content')))
        elif _string(part.get('text')):
            result.append(ir.Block.text_block(part['text']))
    return result


def _items(raw):
    count = 0
    for line in raw.decode('utf-8-sig').split('\n'):
        if not line.strip():
            continue
        count += 1
        if count > MAX_ITEMS:
            raise invalid()
        item = json.loads(line)
        if not isinstance(item, dict):
            raise invalid()
        yield item


def _reasoning(item):
    """Read only the documented text fields, never encrypted or backend output."""
    parts = []
    for field in ('summary', 'content'):
        value = item.get(field)
        for part in value if isinstance(value, list) else [value]:
            if isinstance(part, str):
                parts.append(part)
            elif (isinstance(part, dict) and not ir.hidden(part)
                  and part.get('type') in ('summary_text', 'reasoning_text', 'text', None)):
                parts.append(_string(part.get('text')))
    return '\n'.join(filter(None, parts))


def _legacy_thoughts(item):
    raw = item.get('raw_output')
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict) and entry.get('type') == 'reasoning' and not ir.hidden(entry):
                yield _reasoning(entry)
    elif (item.get('type') == 'assistant' and isinstance(item.get('reasoning'), dict)
          and not ir.hidden(item['reasoning'])):
        yield _string(item['reasoning'].get('text'))
    elif item.get('role') == 'assistant':
        yield _string(item.get('reasoning_content'))


def _chat(items):
    first_user = True
    skip_skill_body = False
    for item in items:
        kind = item.get('type') or item.get('role')
        if ir.hidden(item):
            continue
        role = ir.ASSISTANT
        if kind == 'reasoning' or (kind == 'assistant' and ir.is_thought(item)):
            value = _reasoning(item)
            blocks = [ir.Block.thinking_block(value)] if value else []
        elif ir.is_thought(item):
            continue
        elif kind == 'user':
            if item.get('synthetic_reason', 'human') not in ('human', 'interjection', 'parent_human_message'):
                continue
            role = ir.USER
            # A cached user row can contain both the slash command and its
            # expanded skill as separate content parts. Filter them in order.
            blocks = []
            content = item.get('content')
            for part in content if isinstance(content, list) else [content]:
                if skip_skill_body:
                    skip_skill_body = False
                    continue
                visible, skip_skill_body = grok_display.prompts(part, item.get('_meta') or {}, '')
                if visible is None:
                    blocks.extend(_blocks(part))
                else:
                    blocks.extend(ir.Block.text_block(segment) for segment in visible)
            prefix = first_user and item.get('prompt_index') is None
            first_user = False
            # The cache may store model-facing context instead of display
            # text, including injected skill files and continuation prompts.
            if prefix and any(b.text.lstrip().startswith('<user_info>') for b in blocks):
                continue
            if any('<user_query>' in b.text for b in blocks):
                framed = _visible_prompt(''.join(b.text for b in blocks if b.kind == ir.TEXT), [])
                before, tag, rest = framed.partition('<user_query>')
                query, end, _ = rest.rpartition('</user_query>')
                if tag and end and (not before.strip() or item.get('synthetic_reason') == 'interjection'):
                    blocks = _blocks(query.strip())
                elif item.get('synthetic_reason') == 'interjection':
                    continue
        elif kind == 'assistant':
            blocks = [ir.Block.thinking_block(value) for value in _legacy_thoughts(item) if value]
            blocks.extend(_blocks(item.get('content')))
            for call in item.get('tool_calls') or []:
                function = call.get('function') or call
                if ir.hidden(call) or ir.is_thought(call) or ir.hidden(function) or ir.is_thought(function):
                    continue
                blocks.append(ir.Block.tool_call(_string(call.get('id')), _string(function.get('name')),
                                                 _json(function.get('arguments', ''))))
        elif kind in ('tool_result', 'tool'):
            blocks = [ir.Block.tool_result(_string(item.get('tool_call_id')), _json(item.get('content', '')))]
        elif kind in ('backend_tool_call', 'system', 'developer'):
            continue  # Avoid hidden context, private payloads and encrypted reasoning.
        else:
            raise invalid()
        if blocks:
            yield ir.Turn(role, blocks, model=_string(item.get('model_id')), source_type=kind)


def _live_updates(items):
    """Cut rewound branches before joining message chunks or pairing tool updates."""
    live, starts = [], []
    marked = in_user = False
    cleared = False
    last_index = None
    for item in items:
        params = item.get('params', item)
        update = params.get('update')
        if not isinstance(update, dict) or not isinstance(update.get('sessionUpdate'), str):
            raise invalid()
        tag = update['sessionUpdate']
        extension = item.get('method') == '_x.ai/session/update'
        meta = update.get('_meta') or {}
        if extension and tag == 'rewind_marker':
            target = update.get('target_prompt_index')
            if type(target) is not int or target < 0:
                raise invalid()
            if target < len(starts):
                cleared |= target == 0
                del live[starts[target]:]
                del starts[target:]
            in_user = False
            continue
        start = False
        if not extension and tag == 'user_message_chunk' and meta.get('hostTurn') is not True:
            index = meta.get('promptIndex')
            if index is not None and (type(index) is not int or index < 0):
                raise invalid()
            marked |= index is not None
            start = not in_user or last_index != index
            if start and (not marked or index is not None):
                starts.append(len(live))
            last_index = index
            in_user = True
        else:
            in_user = False
        if not extension and meta.get('hostTurn') is not True:
            # Count wire prompts before filtering so a rewind still targets
            # the same start, even if the entire prompt was hidden.
            wrappers = (item, params, update)
            if any(ir.hidden(part) for part in wrappers):
                cleared = True
                continue
            if any(ir.is_thought(part) for part in wrappers):
                if tag not in ('agent_message_chunk', 'agent_thought_chunk'):
                    continue
                update = dict(update, sessionUpdate='agent_thought_chunk')
            prompt_id = _string((params.get('_meta') or {}).get('promptId'))
            live.append((item.get('timestamp'), update, start, prompt_id))
    return live, cleared


def _replay(items):
    turns, pending, completed = [], {}, set()
    # Collect fragments in lists. Concatenating each delta into a growing
    # Python string is quadratic for long streamed answers.
    fragments = []
    last = None

    def flush():
        if fragments:
            turns[-1].blocks[-1].text = ''.join(fragments)
            fragments.clear()

    live, cleared = _live_updates(items)
    skip_skill_body = False
    for stamp, event, start, prompt_id in live:
        tag = event['sessionUpdate']
        ts = iso(safe_ms(stamp)) if type(stamp) in (float, int) else None
        if tag in ('user_message_chunk', 'agent_message_chunk', 'agent_thought_chunk'):
            role = ir.USER if tag == 'user_message_chunk' else ir.ASSISTANT
            content = event.get('content')
            meta = event.get('_meta') or {}
            interjection = role == ir.USER and meta.get('interjection') is True
            if role == ir.USER:
                if skip_skill_body:
                    skip_skill_body = False
                    continue
                visible, skip_skill_body = grok_display.prompts(content, meta, prompt_id)
                if visible is not None:
                    flush()
                    last = None
                    if len(visible) + len(turns) > MAX_ITEMS:
                        raise invalid()
                    cleared |= not visible
                    for segment in visible:
                        turns.append(ir.Turn(role, [ir.Block.text_block(segment)], ts=ts, source_type=tag))
                    continue
                start |= interjection
            blocks = _blocks(content)
            if not blocks:
                continue
            if start or last != (tag, interjection):
                flush()
                turns.append(ir.Turn(role, [], ts=ts, source_type=tag))
            for block in blocks:
                if block.kind == ir.IMAGE:
                    flush()
                    turns[-1].blocks.append(block)
                else:
                    if not fragments:
                        turns[-1].blocks.append(ir.Block(ir.THINKING if tag == 'agent_thought_chunk' else ir.TEXT))
                    fragments.append(block.text)
            last = (tag, interjection)
        elif tag in ('tool_call', 'tool_call_update', 'tool_result'):
            flush()
            last = None
            cid = _string(event.get('toolCallId'))
            if not cid:
                raise invalid()
            if cid in completed:
                continue
            if tag == 'tool_call' and cid not in pending:
                call = ir.Block.tool_call(cid, _string(event.get('title')) or _string(event.get('kind')) or 'tool')
                pending[cid] = (call, {})
                turns.append(ir.Turn(ir.ASSISTANT, [call], ts=ts, source_type=tag))
            status = event.get('status')
            done = status in ('completed', 'failed', 'error') or tag == 'tool_result'
            fields = event
            if cid in pending:
                call, fields = pending[cid]
                if event.get('rawInput') is not None and 'rawInput' not in fields:
                    call.arguments = _json(event['rawInput'])
                    fields['rawInput'] = event['rawInput']
                if tag == 'tool_call_update' and status is not None and not done:
                    continue
                fields.update((k, v) for k, v in event.items() if v is not None and k != 'rawInput')
                call.name = _string(fields.get('title')) or call.name
            if done:
                completed.add(cid)
                # Grok streams fragments of a single value, including JSON strings.
                output = ''.join(b.text for b in _blocks(fields.get('content')) if b.kind == ir.TEXT)
                # Do not replace filtered display parts with model-only data.
                if not output and not fields.get('content'):
                    output = fields.get('rawOutput', '')
                block = ir.Block.tool_result(cid, _json(output), status in ('failed', 'error'))
                turns.append(ir.Turn(ir.ASSISTANT, [block], ts=ts, source_type=tag))
                pending.pop(cid, None)
    flush()
    return turns, cleared


def read_log(raw, replay):
    try:
        turns, cleared = _replay(_items(raw)) if replay else (list(_chat(_items(raw))), False)
        for turn in turns:
            if turn.role == ir.USER:
                stack, cleaned = [], []
                for block in turn.blocks:
                    if block.kind == ir.TEXT:
                        block.text = _visible_prompt(block.text, stack)
                        if block.text.strip():
                            cleaned.append(block)
                    elif not stack:
                        cleaned.append(block)
                turn.blocks = cleaned
        turns = [t for t in turns if t.blocks]
        if not turns and not cleared:
            raise invalid()
        return turns
    except (AttributeError, KeyError, OverflowError, ValueError, TypeError, RecursionError, OSError):
        raise invalid() from None


def _metadata(path):
    doc = json.loads(archive.read_file(path.parent / SUMMARY).decode('utf-8-sig'))
    info = doc.get('info') if isinstance(doc, dict) else None
    if not isinstance(info, dict) or info.get('id', path.parent.name) != path.parent.name:
        raise invalid()
    hidden = doc.get('hidden')
    if hidden is not None and type(hidden) is not bool:
        raise invalid()
    if hidden or (hidden is None and _string(doc.get('session_kind')).startswith('subagent')):
        raise _Hidden(text('err.grok_record'))
    sid = validate_session_id(path.parent.name)
    if path.name == CHAT and doc.get('chat_format_version', 0) not in (0, 1):
        raise invalid()
    counts = [doc.get(key) for key in ('num_chat_messages', 'num_messages')]
    reported = next((n for n in counts if type(n) is int and n > 0), None)
    title = _string(doc.get('generated_title')) or _string(doc.get('session_summary')) or sid
    return ir.Conversation(source='grok', id=sid, path=str(path),
        title=grok_display.skill_label(title) or title,
        cwd=_string(info.get('cwd')), model=_string(doc.get('current_model_id') or info.get('current_model_id')),
        created_at=_string(doc.get('created_at')), updated_at=_string(doc.get('updated_at')),
        meta={'display_title_only': title == sid, 'source_format': 'grok-build-' + path.stem, 'notes': [text('msg.grok_read_note')],
              'reported_messages': reported})


class GrokAdapter(ContextSource):
    name = 'grok'
    label = 'Grok Build'

    def _logs(self, sid=None):
        root = Path(self.root) / 'sessions'
        if not root.is_dir() or archive.is_link(root):
            return
        for project in root.iterdir():
            if not project.is_dir() or archive.is_link(project):
                continue
            for folder in ((project / sid,) if sid else project.iterdir()):
                if not folder.is_dir() or archive.is_link(folder) or not (folder / SUMMARY).is_file():
                    continue
                yield folder / (UPDATES if (folder / UPDATES).is_file() else CHAT)

    def discover(self):
        for row, hidden in self._sessions():
            if not hidden:
                yield row

    def index_rows(self, *, include_hidden=True):
        """Reuse only paths from this scan. Explicit hides invalidate old hits."""
        from functools import partial
        for row, hidden in self._sessions():
            if hidden:
                if not include_hidden:
                    continue
                row.dependency_digest = 'hidden'
                yield row, partial(ir.Conversation, source=self.name, id=row.id, meta={'history_cleared': True})
            else:
                path = Path(row.path)
                restored = path.parent == self.restored_home
                root = self.restored_home if restored else Path(self.home)
                if row.readable and not restored:
                    try:
                        path.resolve().relative_to(root.resolve())
                        row.file_stamp = _file_stamp(path, archive.MAX_FILE)
                        row.dependency_digest = row.file_stamp[-1]
                    except (OSError, ValueError) as exc:
                        row.readable = False
                        row.error = error_text(exc)
                yield row, partial(self._read, path, root, restored)

    def _sessions(self):
        # A relocated session can leave a second directory. Never choose one
        # arbitrarily, even when it collides with a restored package.
        candidates = list(self._logs())
        restored = list(super().discover())
        counts = Counter(p.parent.name for p in candidates)
        counts.update(row.id for row in restored)
        for row in restored:
            if counts[row.id] == 1:
                yield row, False
        for path in candidates:
            sid = path.parent.name
            try:
                conv = _metadata(path)
                if counts[sid] > 1 or not path.is_file() or archive.is_link(path):
                    raise invalid()
                size = path.stat().st_size
                if not 0 < size <= archive.MAX_FILE:
                    raise invalid()
                yield SessionInfo(self.name, sid, conv.title, conv.cwd, conv.model or '',
                                  safe_ms(conv.created_at), safe_ms(conv.updated_at) or int(path.stat().st_mtime * 1000),
                                  size, conv.meta['reported_messages'], str(path), native_id=sid), False
            except _Hidden:
                yield SessionInfo(self.name, sid, '', '', '', None, None, 0, 0, str(path)), True
            except (OSError, ValueError, TypeError, RecursionError, OverflowError) as exc:
                yield SessionInfo(self.name, sid, sid, '', '', None, None, 0, 0, str(path), False,
                                  error=error_text(exc) if isinstance(exc, OSError) else text('err.grok_record')), False

    def reserved_id(self, sid):
        return (self.restored_home / (validate_session_id(sid) + '.json')).exists() or any(self._logs(sid))

    def read(self, sid):
        # A folder can be relocated after listing. Check the requested name
        # in each project without enumerating or reparsing other sessions.
        validate_session_id(sid)
        restored = self.restored_home / (sid + '.json')
        candidates = list(self._logs(sid))
        if len(candidates) + int(restored.is_file()) != 1:
            raise invalid()
        if not candidates:
            return self._read(restored, self.restored_home, True)
        return self._read(candidates[0], Path(self.home), False)

    def _read(self, path, root, restored):
        if restored:
            return super()._read(path, root, restored)
        path.resolve().relative_to(root.resolve())
        if any(archive.is_link(p) for p in (path.parent, path.parent.parent, path.parent.parent.parent)):
            raise invalid()
        if path.name == CHAT and (path.parent / UPDATES).is_file():
            path = path.parent / UPDATES
        conv = _metadata(path)
        conv.turns = read_log(archive.read_file(path), path.name == UPDATES)
        if not conv.turns:
            conv.meta['history_cleared'] = True
            conv.use_display_title(conv.id)
        return ir.filter_tool_payloads(conv)
