"""Local conversation file conversion with a shared, explicit export policy."""
from __future__ import annotations

import json
import math
import uuid
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import List

from . import archive, history_files, ir
from .adapters.markdown import render_lines
from .history_files import invalid
from .messages import Message, lang_text, text
from .paths import atomic_write, now_ms, parse_iso
from .sensitive import redact_text, redacted_call_ids

MAX_CONVERSATIONS = 4096
MAX_MESSAGES = 100000
MAX_DEPTH = 64
_CHUNK = 64 * 1024
_encode_scalar = json.JSONEncoder(ensure_ascii=False).encode
SOURCES = ('auto', 'chatgpt', 'claude', 'grok', 'opencode', 'gemini', 'agentrelay', 'messages', 'jsonl')
TARGETS = ('markdown', 'txt', 'messages-json', 'messages-jsonl', 'agentrelay-json', 'gemini-session', 'opencode-session')
SUFFIX = dict(zip(TARGETS, ('md', 'txt', 'json', 'jsonl', 'json', 'json', 'json')))
SESSION_TARGETS = ('gemini-session', 'opencode-session')


def _limit():
    return ValueError(text('err.convert_limit'))


def _chunks(value):
    for start in range(0, len(value), _CHUNK):
        yield value[start:start + _CHUNK]


def _bounded(value, depth=0):
    if depth > MAX_DEPTH:
        raise _limit()
    if isinstance(value, str):
        # ASCII is always valid. Reject unpaired surrogate escapes in other strings.
        if not value.isascii():
            for chunk in _chunks(value):
                chunk.encode('utf-8')
    elif isinstance(value, (list, dict)):
        if isinstance(value, dict):
            for key in value:
                key.encode('utf-8')
        for child in value.values() if isinstance(value, dict) else value:
            _bounded(child, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise invalid()


def _decode(raw, source_format):
    content = raw.decode('utf-8-sig')
    if source_format != 'jsonl':
        try:
            return json.loads(content), False
        except json.JSONDecodeError:
            if source_format not in ('auto', 'messages', 'gemini'):
                raise
    lines = []
    for line in content.split('\n'):
        if line.strip():
            if len(lines) >= MAX_MESSAGES:
                raise _limit()
            lines.append(json.loads(line))
    return lines, True


def _groups(rows):
    groups = []
    for row in rows:
        group = row.get('conversation_index', 1)
        if type(group) is not int or group < 1 or group > len(groups) + 1 or group < len(groups):
            raise invalid()
        if group > len(groups):
            if group > MAX_CONVERSATIONS:
                raise _limit()
            groups.append({'title': row.get('conversation_title', ''), 'messages': []})
        groups[-1]['messages'].append(row)
    return groups


def _parse(raw, source_format):
    data, lines = _decode(raw, source_format)
    _bounded(data)
    if isinstance(data, dict) and 'conversations' in data:
        data = data['conversations']
        if not isinstance(data, list):
            raise invalid()
    records = data if isinstance(data, list) else [data]
    if not records or not all(isinstance(d, dict) for d in records):
        raise invalid()
    if (('$set' in records[0] or (lines and 'sessionId' in records[0]))
            and not all('messages' in d and 'sessionId' in d for d in records)):
        from .adapters.google import gemini_conversation
        if source_format not in ('auto', 'jsonl', 'gemini'):
            raise invalid()
        embedded = 0
        sessions = set()
        for row in records:
            values = row.get('$set', row)
            if 'sessionId' in values:
                sessions.add(values['sessionId'])
            embedded += len(values.get('messages', [])) + int('type' in row)
            if len(sessions) > 1:
                raise invalid()
            if embedded > MAX_MESSAGES:
                raise _limit()
        conv = gemini_conversation(raw, 'session.jsonl', 'gemini-export')
        if not conv.turns:
            raise ValueError(text('err.convert_empty'))
        return [conv]
    if 'role' in records[0]:
        if len(records) > MAX_MESSAGES:
            raise _limit()
        records = _groups(records)
    if len(records) > MAX_CONVERSATIONS:
        raise _limit()
    count = 0
    items = []
    for record in records:
        kind, field = history_files.identify(record)
        if source_format not in ('auto', 'jsonl', kind):
            raise invalid()
        count += len(record[field])
        if count > MAX_MESSAGES:
            raise _limit()
        conv = history_files.decode(record, kind)
        items.append(conv)
    if not any(item.turns for item in items):
        raise ValueError(text('err.convert_empty'))
    return items


def parse(raw: bytes, source_format='auto') -> List[ir.Conversation]:
    if len(raw) > archive.MAX_FILE:
        raise _limit()
    if source_format not in SOURCES:
        raise invalid()
    try:
        return _parse(raw, source_format)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError) as exc:
        if exc.args and isinstance(exc.args[0], Message):
            raise
        raise invalid() from None


def load(path, source_format='auto'):
    return parse(archive.read_file(Path(path).expanduser()), source_format)


def select(items, number=None):
    if number is None:
        return items
    if type(number) is not int or not 1 <= number <= len(items):
        raise ValueError(text('err.convert_selection'))
    return [items[number - 1]]


def _project(conv, target, thinking, redact):
    if conv.truncated:
        raise ValueError(text('msg.the_source_session_is_incomplete_and_cannot_be_migrated'))
    text_only = target in SESSION_TARGETS
    aliases = redacted_call_ids(conv) if redact and not text_only else {}

    def safe(value):
        if not isinstance(value, str):
            return ''
        return redact_text(value) if redact or text_only else value

    out = ir.Conversation(source=safe(conv.source), title=safe(conv.export_title), model=safe(conv.model),
                          created_at=safe(conv.created_at), updated_at=safe(conv.updated_at))
    dropped = Counter()
    encrypted = conv.meta.get('encrypted_reasoning')
    if type(encrypted) is int and encrypted > 0:
        dropped[ir.THINKING] += encrypted

    def tool_text(value, blocks):
        # Some native adapters carry a structured tool response as a JSON
        # string. Leave ordinary text and unmodified JSON byte-for-byte.
        if isinstance(value, str) and value.lstrip().startswith(('{', '[')):
            try:
                obj = json.loads(value)
            except (ValueError, RecursionError):
                return safe(value)
            _bounded(obj)
            removed = []
            clean = ir.tool_payload(obj, removed, redact=redact_text if redact else None)
            if clean != obj:
                value = json.dumps(clean, ensure_ascii=False)
            for part in removed:
                if part.kind == ir.THINKING and thinking and part.text:
                    blocks.append(ir.Block.thinking_block(safe(part.text)))
                else:
                    dropped[part.kind] += 1
        return safe(value)

    for turn in conv.turns:
        blocks = []
        for b in turn.blocks:
            if b.kind in (ir.TOOL_CALL, ir.TOOL_RESULT) and not isinstance(b.call_id, str) and not text_only:
                raise invalid()
            if text_only and (turn.role not in (ir.USER, ir.ASSISTANT) or b.kind != ir.TEXT):
                dropped['system' if turn.role == ir.SYSTEM else b.kind] += 1
            elif b.kind == ir.TEXT or (b.kind == ir.THINKING and thinking):
                if b.text and (not text_only or b.text.strip()):
                    blocks.append(ir.Block(b.kind, text=safe(b.text)))
                elif b.kind == ir.THINKING:
                    dropped[ir.THINKING] += 1
            elif b.kind == ir.TOOL_CALL:
                blocks.append(ir.Block.tool_call(aliases.get(b.call_id, b.call_id), safe(b.name).strip() or 'unknown',
                                                 tool_text(b.arguments, blocks)))
            elif b.kind == ir.TOOL_RESULT:
                blocks.append(ir.Block.tool_result(aliases.get(b.call_id, b.call_id), tool_text(b.output, blocks), bool(b.is_error)))
            elif b.kind == ir.IMAGE:
                blocks.append(ir.Block(ir.IMAGE))
                dropped['image'] += 1
            else:
                dropped[b.kind if b.kind == ir.THINKING else ir.RAW] += 1
        if blocks:
            out.turns.append(ir.Turn(turn.role, blocks, ts=safe(turn.ts), model=safe(turn.model)))
    return out, dropped


def _prepare(items, target, include_thinking, redact_secrets):
    if target not in TARGETS or type(include_thinking) is not bool or type(redact_secrets) is not bool:
        raise invalid()
    if not items:
        raise ValueError(text('err.convert_empty'))
    if target in SESSION_TARGETS and len(items) != 1:
        raise ValueError(text('err.convert_one'))
    omitted = Counter()
    projected, included = [], []
    for index, conv in enumerate(items, 1):
        out, losses = _project(conv, target, include_thinking, redact_secrets)
        if out.turns:
            projected.append(out)
            included.append(index)
        omitted.update(losses)
    if not projected:
        raise ValueError(text('err.convert_empty'))
    return projected, omitted, included


def choices(items):
    # Even when the entire export would be too large, a valid single
    # conversation can be selected without sending any transcript to the UI.
    return [{'title': redact_text(c.export_title)[:180], 'source': redact_text(c.source)[:48],
             'turns': len(c.turns)} for c in items]


def preview(items, target='markdown', include_thinking=False, redact_secrets=False, number=None, lang='zh'):
    """Summary only. Do not return raw content, thought snippets or private paths."""
    chosen = select(items, number)
    projected, omitted, included = _prepare(chosen, target, include_thinking, redact_secrets)
    _validate_output(projected, target, lang)
    stats = Counter()
    for conv in projected:
        stats.update(conv.stats())
    return {'ok': True, 'count': len(projected), 'skipped': len(chosen) - len(projected),
            'stats': dict(stats), 'omitted': dict(omitted), 'included': [number] if number else included,
            'redacted': redact_secrets or target in SESSION_TARGETS,
            'items': choices(items)}


def _messages(conv, lang):
    # Emit regular string content for plain messages. Use typed parts only
    # when a turn has tool or thinking data that would otherwise be lost.
    for turn in conv.turns:
        content = []
        for b in turn.blocks:
            if b.kind == ir.THINKING:
                content.append({'type': 'thinking', 'thinking': b.text})
            elif b.kind == ir.TOOL_CALL:
                content.append({'type': 'tool_call', 'id': b.call_id, 'name': b.name, 'arguments': b.arguments})
            elif b.kind == ir.TOOL_RESULT:
                content.append({'type': 'tool_result', 'tool_call_id': b.call_id, 'content': b.output,
                                'is_error': b.is_error})
            else:
                value = b.text if b.kind == ir.TEXT else lang_text(lang, 'msg.convert_omitted')
                content.append({'type': 'text', 'text': value})
        row = {'role': turn.role, 'content': content}
        if len(content) == 1 and content[0]['type'] == 'text':
            row['content'] = content[0]['text']
        if turn.ts:
            row['timestamp'] = turn.ts
        if turn.model:
            row['model'] = turn.model
        yield row


def _plain(conv, lang):
    yield conv.title or lang_text(lang, 'msg.md_untitled_session')
    for turn in conv.turns:
        yield '\n' + lang_text(lang, 'msg.md_role_' + turn.role)
        for b in turn.blocks:
            if b.kind in (ir.TEXT, ir.THINKING):
                yield ('[thinking] ' if b.kind == ir.THINKING else '') + b.text
            elif b.kind == ir.TOOL_CALL:
                yield '[%s] %s' % (b.name, b.arguments)
            elif b.kind == ir.TOOL_RESULT:
                yield '[%s] %s' % (b.call_id, b.output)
            else:
                yield lang_text(lang, 'msg.convert_omitted')


def _structured(conv):
    doc = conv.to_dict()
    for field in ('meta', 'truncated', 'cwd', 'id'):
        del doc[field]
    for turn in doc['turns']:
        del turn['source_type']
    doc['format'] = 'agentrelay-conversation-v1'
    return doc


def _opencode_session(conv):
    """OpenCode 2 SessionTransfer.Data. Import resolves the destination project."""
    # No source project, model credentials, native metadata, or pending tool
    # requests. Unique IDs let two exports coexist when imported side by side.
    identity = uuid.uuid4().hex
    messages = []
    previous = parse_iso(conv.created_at)
    if previous is None:
        previous = next((t for turn in conv.turns if (t := parse_iso(turn.ts)) is not None), now_ms())
    for index, turn in enumerate(conv.turns):
        at = parse_iso(turn.ts)
        if at is None:
            at = previous
        previous = at
        row = {'id': f'msg_{identity}{index:06d}', 'type': turn.role, 'time': {'created': at}}
        if turn.role == ir.USER:
            row['text'] = '\n'.join(block.text for block in turn.blocks)
        else:
            row.update(agent='build', model={'id': 'imported', 'providerID': 'agentrelay'},
                       content=[{'type': 'text', 'text': block.text} for block in turn.blocks])
            row['time']['completed'] = at
        messages.append(row)
    info = {'id': 'ses_' + identity, 'title': conv.title or 'AgentRelay', 'projectID': 'global',
            'location': {'directory': '/'}, 'cost': 0,
            'tokens': {'input': 0, 'output': 0, 'reasoning': 0, 'cache': {'read': 0, 'write': 0}},
            'time': {'created': messages[0]['time']['created'], 'updated': previous}}
    return {'info': info, 'messages': messages}


def _json_parts(value, *, pretty=True, depth=0):
    # JSONEncoder.iterencode still escapes a whole string at once. Our exports
    # contain only lists, dictionaries with fixed string keys, and JSON scalars.
    # Keep the stdlib's escaping, splitting long values before it allocates.
    if isinstance(value, str) and len(value) > _CHUNK:
        yield '"'
        for chunk in _chunks(value):
            yield _encode_scalar(chunk)[1:-1]
        yield '"'
    elif isinstance(value, (dict, list)) and value:
        mapping = isinstance(value, dict)
        yield '{' if mapping else '['
        newline = '\n' + '  ' * (depth + 1) if pretty else ''
        for i, key in enumerate(value if mapping else range(len(value))):
            if i:
                yield ',' if pretty else ', '
            if pretty:
                yield newline
            if mapping:
                yield _encode_scalar(key) + ': '
            yield from _json_parts(value[key], pretty=pretty, depth=depth + 1)
        if pretty:
            yield '\n' + '  ' * depth
        yield '}' if mapping else ']'
    else:
        yield _encode_scalar(value)


def _parts(items, target, lang):
    if target in ('markdown', 'txt'):
        for index, conv in enumerate(items):
            if index:
                yield '\n\n'
            lines = render_lines(conv, lang=lang) if target == 'markdown' else _plain(conv, lang)
            for n, line in enumerate(lines):
                if n:
                    yield '\n'
                if len(line) > _CHUNK:
                    yield from _chunks(line)
                else:
                    yield line
        return
    if target == 'messages-jsonl':
        for index, conv in enumerate(items, 1):
            for n, row in enumerate(_messages(conv, lang)):
                if len(items) > 1:
                    row['conversation_index'] = index
                if not n and conv.title:
                    row['conversation_title'] = conv.title
                yield from _json_parts(row, pretty=False)
                yield '\n'
        return
    if target == 'gemini-session':
        from .registry import gemini_recording
        data = gemini_recording(items[0])
    elif target == 'opencode-session':
        data = _opencode_session(items[0])
    else:
        docs = [_structured(conv) if target == 'agentrelay-json' else
                {'title': conv.title, 'messages': list(_messages(conv, lang))} for conv in items]
        data = docs[0] if len(docs) == 1 else {'conversations': docs}
    yield from _json_parts(data)


def _encoded(items, target, lang):
    """Bound UTF-8 output, preserving interior newlines and exactly one final LF."""
    remaining = archive.MAX_FILE - 1
    pending = 0
    for part in _parts(items, target, lang):
        body = part.rstrip('\n')
        if body:
            remaining -= pending
            if len(body) > remaining:
                raise _limit()
            data = body.encode('utf-8')
            remaining -= len(data)
            if remaining < 0:
                raise _limit()
            while pending:
                count = min(pending, _CHUNK)
                yield b'\n' * count
                pending -= count
            yield data
        pending += len(part) - len(body)
    if remaining < 0:
        raise _limit()
    yield b'\n'


def _validate_output(items, target, lang):
    """Apply the download byte limit without retaining the rendered transcript."""
    for _ in _encoded(items, target, lang):
        pass


def render_bytes(conversations, target_format='markdown', include_thinking=False, redact_secrets=False, lang='zh'):
    items, _, _ = _prepare(list(conversations), target_format, include_thinking, redact_secrets)
    output = BytesIO()
    output.writelines(_encoded(items, target_format, lang))
    return output.getvalue()


def render(conversations, target_format='markdown', include_thinking=False, redact_secrets=False, lang='zh'):
    return render_bytes(conversations, target_format, include_thinking, redact_secrets, lang).decode('utf-8')


def dump(conversations, path, target_format='markdown', include_thinking=False, redact_secrets=False, lang='zh'):
    items, _, _ = _prepare(list(conversations), target_format, include_thinking, redact_secrets)
    # Avoid creating an empty directory tree for rejected exports. For existing
    # directories the atomic writer removes its own temporary file on failure.
    if not Path(path).parent.exists():
        _validate_output(items, target_format, lang)
    try:
        atomic_write(str(path), _encoded(items, target_format, lang), encoding=None, overwrite=False, journal=False)
    except FileExistsError:
        raise FileExistsError(text('err.convert_exists')) from None
    return len(items)
