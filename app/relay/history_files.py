"""Import selected fields from exported chat files. Never resolve attachment paths."""
from __future__ import annotations

import json

from . import ir
from .adapters.context import _string
from .messages import text
from .paths import iso, safe_ms


def invalid():
    return ValueError(text('err.convert_format'))


def _stamp(value):
    if isinstance(value, dict):
        value = value.get('$date')
        if isinstance(value, dict):
            value = int(value['$numberLong'])
    ms = safe_ms(value)
    return iso(ms) if ms is not None else None


def _timestamp(row, *names):
    return _stamp(next((row[k] for k in names if row.get(k) not in (None, '')), None))


def _error_flag(row):
    value = row.get('is_error', False)
    if type(value) is not bool:
        raise invalid()
    return value


def _json(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)


def _list(value):
    if not isinstance(value, list):
        raise invalid()
    return value


def _result(value):
    # Flatten typed text parts. Preserve ordinary structured results (including
    # false and zero) as JSON after tool_payload has removed provider fields.
    if isinstance(value, list):
        if all(isinstance(p, str) or (isinstance(p, dict) and
               (not p or p.get('type') in ('text', 'output_text', 'input_text') or set(p) == {'text'})) for p in value):
            return '\n'.join(_result(p) for p in value if p)
        return _json(value)
    if isinstance(value, dict):
        if not value:
            return ''
        if value.get('type') in ('text', 'output_text', 'input_text') or set(value) in ({'text'}, {'message'}):
            return _string(value.get('text') or value.get('message'))
        if 'type' in value and 'text' in value:
            return _string(value['text'])
    return '' if value is None else _json(value)


def _blocks(content):
    if content is None:
        return
    for part in content if isinstance(content, list) else [content]:
        if isinstance(part, str):
            if part:
                yield ir.Block.text_block(part)
            continue
        if not isinstance(part, dict):
            raise invalid()
        kind = part.get('type') or part.get('content_type') or 'text'
        if ir.hidden(part):
            continue
        if ir.is_thought(part):
            value = _string(part.get('thinking') or part.get('text'))
            if value:
                yield ir.Block.thinking_block(value)
        elif kind in ('text', 'input_text', 'output_text'):
            value = part.get('text', part.get('content'))
            if not isinstance(value, str):
                raise invalid()
            if value:
                yield ir.Block.text_block(value)
        elif kind in ('tool_use', 'function', 'function_call', 'tool_call', 'tool'):
            fn = part.get('function') or part
            state = part.get('state') or {}
            if ir.hidden(fn) or ir.is_thought(fn) or ir.hidden(state) or ir.is_thought(state):
                continue
            cid = _string(part.get('callID') or part.get('call_id') or part.get('id'))
            name = _string(fn.get('name') or fn.get('tool'))
            if not name:
                raise invalid()
            args = fn.get('arguments', fn.get('input', state.get('input', {})))
            omitted = []
            yield ir.Block.tool_call(cid, name, _json(ir.tool_payload(args, omitted)))
            if state.get('status') in ('completed', 'error'):
                result = state.get('content', state.get('output', state.get('error')))
                yield ir.Block.tool_result(cid, _result(ir.tool_payload(result, omitted)), state.get('status') == 'error')
            yield from omitted
        elif kind in ('tool_result', 'function_call_output'):
            cid = _string(part.get('tool_use_id') or part.get('tool_call_id') or part.get('call_id'))
            omitted = []
            result = ir.tool_payload(part.get('content', part.get('output')), omitted)
            yield ir.Block.tool_result(cid, _result(result), _error_flag(part))
            yield from omitted
        elif kind in ir.MEDIA_KINDS:
            yield ir.Block(ir.IMAGE)
        else:
            # Count unrecognized content in previews, never expose its payload.
            yield ir.Block(ir.RAW)


def _turn(row):
    role = row.get('role', row.get('sender'))
    role = {'human': ir.USER, 'grok': ir.ASSISTANT, 'model': ir.ASSISTANT}.get(role, role)
    legacy_result = role == 'function'
    if legacy_result:
        role = 'tool'
    if role not in (ir.USER, ir.ASSISTANT, ir.SYSTEM, 'tool'):
        raise invalid()
    content = row.get('content')
    if not content and isinstance(row.get('text'), str):
        content = row['text']
    blocks = []
    if ir.is_thought(row):
        # A whole analysis message can contain tool details. Only its text
        # can be included, under the explicit thinking option.
        for part in content if isinstance(content, list) else [content]:
            if isinstance(part, str):
                blocks.append(ir.Block.thinking_block(part))
            elif isinstance(part, dict) and not ir.hidden(part):
                value = _string(part.get('thinking') or part.get('text'))
                if value:
                    blocks.append(ir.Block.thinking_block(value))
        if role == 'tool':
            role = ir.ASSISTANT
    elif role == 'tool':
        role = ir.ASSISTANT
        result = _result(ir.tool_payload(content, blocks))
        blocks.append(ir.Block.tool_result(_string(row.get('name' if legacy_result else 'tool_call_id')), result, _error_flag(row)))
    else:
        thought = _string(row.get('thinking') or row.get('reasoning_content'))
        if thought:
            blocks.append(ir.Block.thinking_block(thought))
        blocks.extend(_blocks(content))
        if row.get('function_call') is not None:
            call = row['function_call']
            blocks.extend(_blocks({'type': 'function_call', 'id': call.get('name'), 'function': call}))
        for call in _list(row.get('tool_calls') or []):
            if not isinstance(call, dict):
                raise invalid()
            if ir.hidden(call) or ir.is_thought(call):
                continue
            blocks.extend(_blocks(dict(call, type='function')))
    for field in ('attachments', 'files'):
        for _ in _list(row.get(field) or []):
            blocks.append(ir.Block(ir.IMAGE))
    model = row.get('model')
    if isinstance(model, dict):
        model = model.get('modelID') or model.get('id')
    ts = _timestamp(row, 'timestamp', 'created_at', 'create_time')
    return ir.Turn(role, blocks, ts=ts, model=_string(model))


def messages(data, source='messages-json'):
    rows = _list(data['messages'])
    conv = ir.Conversation(source=source, id=_string(data.get('id') or data.get('uuid')),
                           title=_string(data.get('title') or data.get('name')), model=_string(data.get('model')),
                           created_at=_timestamp(data, 'created_at', 'create_time'),
                           updated_at=_timestamp(data, 'updated_at', 'update_time', 'modify_time'))
    for row in rows:
        if ir.hidden(row):
            continue
        turn = _turn(row)
        if turn.blocks:
            conv.turns.append(turn)
    return conv


def _branch(data):
    mapping = data['mapping']
    if not isinstance(mapping, dict):
        raise invalid()
    node_id = data.get('current_node')
    if not mapping and node_id is None:
        return iter(())
    if node_id is None:
        # A missing cursor is recoverable only for a single unambiguous chain.
        parents = {n.get('parent') for n in mapping.values()}
        leaves = set(mapping) - parents
        if len(leaves) != 1:
            raise ValueError(text('err.convert_branch'))
        node_id = leaves.pop()
    visited, chain = set(), []
    while node_id is not None:
        if not isinstance(node_id, str) or node_id not in mapping or node_id in visited:
            raise ValueError(text('err.convert_branch'))
        visited.add(node_id)
        node = mapping[node_id]
        if not ir.hidden(node):
            msg = node.get('message')
            if msg is not None and ir.is_thought(node):
                msg = dict(msg, is_thinking=True)
            chain.append(msg)
        node_id = node.get('parent')
    if data.get('current_node') is None and len(visited) != len(mapping):
        raise ValueError(text('err.convert_branch'))
    return reversed(chain)


def _chatgpt(data):
    rows = []
    for msg in _branch(data):
        if msg is None:
            continue
        role = msg['author']['role']
        meta = msg.get('metadata') or {}
        if (role not in (ir.USER, ir.ASSISTANT) or ir.hidden(msg)
                or msg.get('recipient', 'all') != 'all'):
            continue
        content = msg['content']
        if ir.hidden(content):
            continue
        kind = content.get('content_type', 'text')
        if kind in ('text', 'multimodal_text', 'code'):
            parts = content.get('parts', content.get('text', ''))
            if ir.is_thought(msg) or ir.is_thought(content):
                parts = [{'type': 'thinking', 'text': b.text} for b in _blocks(parts) if b.kind == ir.TEXT]
        elif kind in ('thoughts', 'reasoning_recap'):
            parts = [{'type': 'thinking', 'text': content.get('content', '')}]
            for thought in content.get('thoughts') or []:
                if ir.hidden(thought):
                    continue
                parts.append({'type': 'thinking', 'text': '\n'.join(filter(None, (
                    _string(thought.get('summary')), _string(thought.get('content')))))})
        else:
            parts = [{'type': 'omitted'}]
        rows.append({'role': role, 'content': parts, 'timestamp': msg.get('create_time'),
                     'model': meta.get('model_slug'), 'attachments': meta.get('attachments')})
    return messages(dict(data, messages=rows, id=data.get('conversation_id') or data.get('id')), 'chatgpt-export')


def _grok_responses(data, info):
    """A flat export has file order. A linked export must identify one active chain."""
    entries = _list(data['responses'])
    leaf = info.get('leaf_response_id') or data.get('leaf_response_id')
    owner = info.get('id') or info.get('conversation_id')
    linked = bool(leaf)
    for entry in entries:
        row = entry.get('response', entry)
        chat = row.get('conversation_id')
        if chat:
            if owner and chat != owner:
                raise invalid()
            owner = chat
        linked |= bool(row.get('parent_response_id'))
    if not linked:
        return entries
    mapping = {}
    for entry in entries:
        row = entry.get('response', entry)
        key = _string(row.get('_id') or row.get('id'))
        if not key or key in mapping:
            raise ValueError(text('err.convert_branch'))
        mapping[key] = {'message': entry, 'parent': row.get('parent_response_id') or None}
    return _branch({'mapping': mapping, 'current_node': leaf or None})


def _opencode_ignored(part):
    return isinstance(part, dict) and (part.get('synthetic') or part.get('ignored') or ir.hidden(part))


def _opencode(data):
    rows = []
    entries = _list(data['messages'])
    revert = data['info'].get('revert')
    if revert is not None:
        # Export files may retain staged, still-undoable history after the
        # visible transcript. Both v1 and v2 identify its first hidden row.
        target = _string(revert.get('messageID'))
        cuts = [i for i, row in enumerate(entries) if row.get('info', row).get('id') == target]
        if not target or len(cuts) != 1:
            raise ValueError(text('err.convert_branch'))
        entries = entries[:cuts[0]]
    for entry in entries:
        info = entry.get('info', entry)
        if _opencode_ignored(entry) or _opencode_ignored(info):
            continue
        thinking = ir.is_thought(entry) or ir.is_thought(info)
        role = info.get('role') or info.get('type')
        if role == 'shell' and not thinking:
            # OpenCode 2 represents user-run shell commands as standalone
            # events. Preserve the relationship without executing anything.
            cid = _string(info.get('shellID') or info.get('id'))
            command = _string(info.get('command'))
            if not cid or not command:
                raise invalid()
            parts = [{'type': 'tool_call', 'id': cid, 'name': 'shell', 'arguments': {'command': command}}]
            output = info.get('output')
            if _opencode_ignored(output) or (isinstance(output, dict) and ir.is_thought(output)):
                parts.append({'type': 'omitted'})
            elif output is not None or info.get('status') in ('exited', 'timeout', 'killed'):
                result = output.get('output') if isinstance(output, dict) else output
                failed = info.get('status') in ('timeout', 'killed') or bool(info.get('exit'))
                parts.append({'type': 'tool_result', 'tool_call_id': cid, 'content': _string(result), 'is_error': failed})
                if isinstance(output, dict) and output.get('truncated'):
                    parts.append({'type': 'omitted'})
            rows.append({'role': ir.USER, 'content': parts, 'timestamp': (info.get('time') or {}).get('created')})
            continue
        if role not in (ir.USER, ir.ASSISTANT):
            continue  # agent switches, compactions, snapshots and system metadata
        content = entry.get('parts', entry.get('content', entry.get('text')))
        if isinstance(content, dict):
            content = [content]
        if isinstance(content, list):
            content = [p for p in content if not _opencode_ignored(p)]
        if role == ir.USER and entry.get('files'):
            content = (content if isinstance(content, list) else [content or '']) + [
                {'type': 'file'} for _ in _list(entry['files'])]
        rows.append({'role': role, 'content': content, 'is_thinking': thinking,
                     'timestamp': (info.get('time') or {}).get('created'),
                     'model': info.get('model') or info.get('modelID')})
    info = data['info']
    times = info.get('time') or {}
    return messages(dict(info, messages=rows, created_at=times.get('created'), updated_at=times.get('updated')), 'opencode')


def _relay(data):
    # Only read fields meaningful to each type. In particular, do not pass
    # arbitrary **kwargs, opaque metadata or an image body into a Block.
    conv = ir.Conversation(source=_string(data.get('source')) or 'agentrelay', id=_string(data.get('id')),
                           title=_string(data.get('title')), model=_string(data.get('model')),
                           created_at=_stamp(data.get('created_at')), updated_at=_stamp(data.get('updated_at')))
    # Portable context files store this at the top level. Raw IR uses meta.
    meta = data.get('meta')
    if data.get('display_title_only') is True or (isinstance(meta, dict) and meta.get('display_title_only') is True):
        conv.use_display_title(conv.title)
    for row in _list(data['turns']):
        if ir.hidden(row):
            continue
        if row['role'] not in (ir.USER, ir.ASSISTANT, ir.SYSTEM):
            raise invalid()
        blocks = []
        for b in _list(row['blocks']):
            if ir.hidden(b):
                continue
            kind = b['kind']
            fields = {ir.TEXT: ('text',), ir.THINKING: ('text',), ir.TOOL_CALL: ('call_id', 'name', 'arguments'),
                      ir.TOOL_RESULT: ('call_id', 'output', 'is_error'), ir.IMAGE: (), ir.RAW: ()}
            if kind not in fields or any(type(b[k]) is not (bool if k == 'is_error' else str)
                                         for k in fields[kind] if k in b):
                raise invalid()
            if ir.is_thought(row) or ir.is_thought(b):
                if kind in (ir.TEXT, ir.THINKING) and b.get('text'):
                    blocks.append(ir.Block.thinking_block(b['text']))
                continue
            if kind == ir.TOOL_CALL and not b.get('name', '').strip():
                raise invalid()
            blocks.append(ir.Block(kind, **{k: b[k] for k in fields[kind] if k in b}))
        if blocks:
            conv.turns.append(ir.Turn(row['role'], blocks, ts=_stamp(row.get('ts')), model=_string(row.get('model'))))
    return conv


def identify(data):
    if not isinstance(data, dict) or data.get('truncated'):
        raise invalid()
    if 'mapping' in data:
        return 'chatgpt', 'mapping'
    if 'chat_messages' in data:
        return 'claude', 'chat_messages'
    if 'responses' in data:
        return 'grok', 'responses'
    if 'turns' in data:
        return 'agentrelay', 'turns'
    if 'messages' in data:
        if 'info' in data:
            # Generic message archives may also have an "info" object. OpenCode
            # uses nested info/parts (v1) or top-level event types (v2).
            rows = _list(data['messages'])
            if rows and all(isinstance(r, dict) and ('role' in r or 'sender' in r) for r in rows):
                if isinstance(data['info'], dict) and data['info'].get('revert') is not None:
                    raise invalid()  # ambiguous visibility boundary
                return 'messages', 'messages'
            return 'opencode', 'messages'
        if 'sessionId' in data and 'projectHash' in data:
            return 'gemini', 'messages'
        return 'messages', 'messages'
    raise invalid()


def decode(data, kind):
    if kind == 'chatgpt':
        return _chatgpt(data)
    if kind == 'claude':
        return messages(dict(data, messages=data['chat_messages']), 'claude-export')
    if kind == 'grok':
        info = data.get('conversation', data)
        rows = []
        for entry in _grok_responses(data, info):
            row = entry.get('response', entry)
            if ir.hidden(row) or ir.hidden(entry):
                continue
            sender = _string(row['sender']).strip().casefold()
            rows.append({'role': sender, 'content': row['message'], 'timestamp': row.get('create_time'),
                         'is_thinking': ir.is_thought(row) or ir.is_thought(entry),
                         'model': row.get('model'), 'attachments': row.get('file_attachments') or row.get('attachments')})
        return messages(dict(info, messages=rows), 'grok-export')
    if kind == 'opencode':
        return _opencode(data)
    if kind == 'gemini':
        from .adapters.google import gemini_conversation
        return gemini_conversation(_json(data).encode('utf-8'), 'session.json', _string(data.get('sessionId')),
                                   allow_empty=True)
    if kind == 'agentrelay':
        return _relay(data)
    return messages(data)
