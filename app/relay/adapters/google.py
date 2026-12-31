"""Gemini CLI recordings and readable Antigravity artifacts."""
import json
import os
from pathlib import Path

from .. import ir
from ..messages import text
from ..paths import is_windows_path
from .. import archive
from .context import ContextSource, _invalid, _string


def _records(raw, suffix):
    data = raw.decode('utf-8-sig')
    if suffix == '.json':
        document = json.loads(data)
        if not isinstance(document, dict) or not isinstance(document.get('messages'), list):
            raise _invalid()
        return document, document['messages'], False
    metadata, messages = {}, {}
    cleared = False

    def add(record):
        if not isinstance(record, dict) or not _string(record.get('id')) or 'type' not in record:
            raise _invalid()
        messages[record['id']] = record

    def patch(update):
        if not isinstance(update, dict):
            raise _invalid()
        current = messages.get(_string(update.get('id')))
        if current is None:
            return
        if 'content' in update:
            current['content'] = update['content']
        tool_map = {t['id']: t for t in current.get('toolCalls', []) if isinstance(t, dict) and _string(t.get('id'))}
        for tool in update.get('toolCalls', []):
            if isinstance(tool, dict) and _string(tool.get('id')) in tool_map and 'result' in tool:
                tool_map[tool['id']]['result'] = tool['result']

    for line in data.split('\n'):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise _invalid()
        if '$rewindTo' in record:
            target = record['$rewindTo']
            if not isinstance(target, str):
                raise _invalid()
            if messages:
                metadata.pop('summary', None)
                cleared = True
            found = False
            for key in list(messages):
                found |= key == target
                if found:
                    del messages[key]
            if not found:
                messages.clear()
        elif '$patch' in record:
            changes = record['$patch']
            if not isinstance(changes, dict) or any(not isinstance(changes.get(k, []), list)
                                                    for k in ('updates', 'removeIds', 'orderIds')):
                raise _invalid()
            patch(changes)
            for update in changes.get('updates', []):
                patch(update)
            for key in changes.get('removeIds', []):
                if messages.pop(key, None) is not None:
                    metadata.pop('summary', None)
                    cleared = True
            for key in changes.get('orderIds', []):
                if key in messages:
                    messages[key] = messages.pop(key)
        elif '$set' in record or ('sessionId' in record and 'projectHash' in record):
            fields = record.get('$set', record)
            if not isinstance(fields, dict):
                raise _invalid()
            if 'messages' in fields:
                if not isinstance(fields['messages'], list):
                    raise _invalid()
                if '$set' in record:
                    metadata.pop('summary', None)
                    cleared = True
                    messages.clear()
                for msg in fields['messages']:
                    add(msg)
            metadata.update((key, value) for key, value in fields.items() if key != 'messages')
        else:
            add(record)
    return metadata, list(messages.values()), cleared and not messages


def _parts(content, thinking=False):
    if isinstance(content, str):
        yield ir.Block.thinking_block(content) if thinking else ir.Block.text_block(content)
    elif isinstance(content, list):
        for part in content:
            yield from _parts(part, thinking)
    elif isinstance(content, dict):
        if ir.hidden(content) or content.get('type') == 'redacted_thinking':
            return
        value = _string(content.get('text'))
        if value:
            yield ir.Block.thinking_block(value) if thinking or ir.is_thought(content) else ir.Block.text_block(value)
        for field in ('inlineData', 'fileData'):
            if isinstance(content.get(field), dict):
                yield ir.Block(ir.IMAGE, media_type=_string(content[field].get('mimeType')))


def gemini_conversation(raw, path, identity, *, allow_empty=False):
    doc, messages, cleared = _records(raw, Path(path).suffix)
    if not _string(doc.get('sessionId')) or not _string(doc.get('projectHash')):
        raise _invalid()
    conv = ir.Conversation(source='gemini', id=identity, path=str(path),
                           title=_string(doc.get('summary')), cwd=_string(doc.get('cwd')),
                           created_at=_string(doc.get('startTime')), updated_at=_string(doc.get('lastUpdated')))
    for message in messages:
        if not isinstance(message, dict):
            raise _invalid()
        if ir.hidden(message):
            continue
        thinking = ir.is_thought(message)
        role = {'user': ir.USER, 'gemini': ir.ASSISTANT, 'info': ir.SYSTEM,
                'warning': ir.SYSTEM, 'error': ir.SYSTEM}.get(_string(message.get('type')))
        if role is None:
            raise _invalid()
        # Empty display content is intentional. Falling back on a falsy
        # display value would expose the expanded model prompt.
        content = message.get('displayContent')
        if content is None:
            content = message.get('content')
        blocks = [b for b in _parts(content, thinking) if b.kind != ir.TEXT or b.text]
        for thought in message.get('thoughts') or []:
            if isinstance(thought, dict) and not ir.hidden(thought):
                summary = '\n'.join(filter(None, map(_string, (thought.get('subject'), thought.get('description')))))
                if summary:
                    blocks.append(ir.Block.thinking_block(summary))
        for tool in message.get('toolCalls') or []:
            if thinking or (isinstance(tool, dict) and (ir.hidden(tool) or ir.is_thought(tool))):
                continue
            if not isinstance(tool, dict) or not _string(tool.get('id')) or not _string(tool.get('name')):
                raise _invalid()
            args = ir.tool_payload(tool.get('args', {}), blocks)
            blocks.append(ir.Block.tool_call(tool['id'], tool['name'], json.dumps(args, ensure_ascii=False)))
            if tool.get('result') is not None:
                output = json.dumps(ir.tool_payload(tool['result'], blocks), ensure_ascii=False)
                blocks.append(ir.Block.tool_result(tool['id'], output, tool.get('status') in ('error', 'cancelled')))
        if blocks:
            model = _string(message.get('model'))
            conv.turns.append(ir.Turn(role, blocks, ts=_string(message.get('timestamp')), model=model))
            conv.model = model or conv.model
    if not conv.title or conv.title == doc['sessionId']:
        conv.use_display_title(conv.first_user_text() or str(doc['sessionId']))
    if cleared or (not conv.turns and messages and all(ir.hidden(m) or m.get('displayContent') in ([], '')
                                                      for m in messages)):
        conv.meta['history_cleared'] = True
        conv.use_display_title(str(doc['sessionId']))
    elif not conv.turns and not allow_empty:
        raise _invalid()
    return conv


class GeminiAdapter(ContextSource):
    name = 'gemini'
    label = 'Gemini CLI'

    def native_files(self, root):
        for path in self._iter_files(str(root), 'session-*'):
            candidate = Path(path)
            if 'chats' in candidate.relative_to(root).parts[:-1] and candidate.suffix in ('.json', '.jsonl'):
                yield path

    def project_for(self, path):
        parents = path.relative_to(self.home).parts[:-1]
        marker = Path(self.home).joinpath(*parents[:parents.index('chats')], '.project_root')
        try:
            marker.resolve().relative_to(Path(self.home).resolve())
            if marker.stat().st_size > 8192:
                return ''
            cwd = archive.read_file(marker).decode('utf-8-sig').strip()
            if '\x00' not in cwd and (Path(cwd).is_absolute() or is_windows_path(cwd)):
                return cwd
        except (OSError, ValueError):
            pass
        return ''

    parse_native = staticmethod(gemini_conversation)


class AntigravityAdapter(ContextSource):
    name = 'antigravity'
    label = 'Google Antigravity'
    def __init__(self, home=None, clean=True, restored_home=None):
        super().__init__(home, clean, restored_home)
        if not any(str(value or '').strip() for value in
                (home, os.environ.get('RELAY_ANTIGRAVITY_HOME'), os.environ.get('ANTIGRAVITY_HISTORY_HOME'))):
            parent = Path(self.home).parent
            self.native_roots.extend(str(parent / name) for name in ('antigravity-ide', 'antigravity-cli'))
            self.roots = [*self.native_roots, str(self.restored_home)]

    def identity_path(self, path, root):
        relative = super().identity_path(path, root)
        if path.suffix == '.jsonl':
            relative = path.with_name('transcript.jsonl').relative_to(root).as_posix()
        if root.name in ('antigravity-cli', 'antigravity-ide'):
            relative = root.name + '/' + relative
        return relative

    ARTIFACTS = {'task.md', 'implementation_plan.md', 'walkthrough.md'}

    def native_files(self, root):
        for logs in sorted((root / 'brain').glob('*/.system_generated/logs')):
            for name in ('transcript_full.jsonl', 'transcript.jsonl'):
                path = logs / name
                if path.is_file():
                    yield str(path)
                    break
        # Files users explicitly put at the configured root or in exports.
        if root.is_dir():
            for path in sorted(root.iterdir()):
                if path.is_file() and path.suffix.lower() in ('.md', '.txt'):
                    yield str(path)
        for path in self._iter_files(str(root / 'exports'), '*'):
            if Path(path).suffix.lower() in ('.md', '.txt'):
                yield path
        for path in self._iter_files(str(root / 'brain'), '*.md'):
            if Path(path).name in self.ARTIFACTS:
                yield path

    @staticmethod
    def parse_native(raw, path, identity):
        if path.suffix == '.jsonl':
            # The full and compact journals describe the same session.
            conv = ir.Conversation(source='antigravity', id=identity, path=str(path),
                meta={'notes': [text('msg.antigravity_transcript_note')]})
            roles = {'USER_INPUT': ir.USER, 'PLANNER_RESPONSE': ir.ASSISTANT}
            for line in raw.decode('utf-8-sig').split('\n'):
                if not line.strip():
                    continue
                step = json.loads(line)
                if not isinstance(step, dict) or not isinstance(step.get('type'), str):
                    raise _invalid()
                role = roles.get(step['type'])
                body = _string(step.get('content'))
                if not role:
                    continue
                if step.get('truncated_fields') and 'content' in step['truncated_fields']:
                    conv.truncated = True
                if role == ir.USER and body.startswith('<USER_REQUEST>'):
                    request, closing, metadata = body[len('<USER_REQUEST>'):].rpartition('</USER_REQUEST>')
                    if closing and (not metadata.strip() or metadata.lstrip().startswith('<ADDITIONAL_METADATA>')):
                        body = request.strip()
                if body:
                    stamp = _string(step.get('created_at'))
                    conv.turns.append(ir.Turn(role, [ir.Block.text_block(body)], ts=stamp))
                    conv.created_at = conv.created_at or stamp
                    conv.updated_at = stamp or conv.updated_at
            if not conv.turns:
                raise _invalid()
            conv.use_display_title(conv.first_user_text() or path.parents[2].name)
            return conv
        content = raw.decode('utf-8-sig')
        if not content.strip() or '\x00' in content:
            raise _invalid()
        first = next(line.strip() for line in content.splitlines() if line.strip())
        title = first.lstrip('# ').strip() if first.startswith('#') else path.stem
        if path.name in AntigravityAdapter.ARTIFACTS and path.parent.parent.name == 'brain':
            title = f'{title} ({path.parent.name[:12]})'
        return ir.Conversation(source='antigravity', id=identity, path=str(path), title=ir.summarize_line(title),
                               meta={'display_title_only': True},
                               turns=[ir.Turn(ir.ASSISTANT, [ir.Block.text_block(content)])])



class GeminiAppsAdapter(ContextSource):
    name = 'gemini_apps'
    label = 'Gemini Apps (Desktop / Web)'
    managed_context = True

    def native_files(self, root):
        return ()
