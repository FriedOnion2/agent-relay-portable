"""User-facing prompts in Grok Build replays, after rewind selection."""
from __future__ import annotations

from .. import ir


_INTERNAL_ORIGINS = ('task-completed-', 'subagent-completed-', 'workflow-completed-',
                     'notifications-', 'goal-summary-', 'goal-classifier-nudge-')


def _tag(text, name, truncated=False):
    _, found, tail = text.partition('<' + name + '>')
    if not found:
        return ''
    value, closed, _ = tail.partition('</' + name + '>')
    return value.strip() if closed or truncated else ''


def skill_label(text):
    if '<command-name>' not in text:
        return ''
    command = _tag(text, 'command-message')
    name = _tag(text, 'command-name')
    if not command and not name:
        return ''
    args = _tag(text, 'command-args', truncated=True)
    return ((command or '/' + name) + ' ' + args).strip()


def prompts(content, meta, prompt_id):
    """Return display segments (None for ordinary chunks) and the legacy skill-body flag."""
    part = content if isinstance(content, dict) else {}
    if (meta.get('hideFromScrollback') is True or prompt_id.startswith(_INTERNAL_ORIGINS)
            or ir.hidden(part) or ir.is_thought(part)):
        return [], False
    info = part.get('_meta') or {}
    raw = part.get('text', content)
    if not isinstance(raw, str):
        return None, False
    combined = info.get('combinedDisplayTexts')
    if isinstance(combined, list):
        visible = [s for s in combined if isinstance(s, str) and s]
        if len(visible) >= 2:
            return visible, False
    for source in (info, part, meta):
        if 'displayText' in source:
            display = source['displayText']
            # In particular an empty override must not reveal the model input.
            skip_body = '<command-name>' in raw and meta.get('interjection') is not True
            return ([display] if isinstance(display, str) and display else []), skip_body
    label = skill_label(raw)
    if label:
        return [label], True
    if raw.startswith('# /'):
        command = raw[2:].split(None, 1)[0]
        args = raw.replace('\r\n', '\n').partition('## Input\n')[2].strip()
        return [(command + ' ' + args).strip()], False
    stripped = raw.lstrip()
    if stripped.startswith('<system-reminder>'):
        header, _, body = stripped.partition('</system-reminder>')
        if 'scheduled task execution' in header and body.strip():
            return [body.strip()], False
        return [], False
    first = stripped.partition('\n')[0]
    if (stripped.startswith('<monitor-event') or stripped.strip() == '---'
            or (first[:1].isdigit() and ' monitor events from ' in first and ' (use ' in first)):
        return [], False
    return None, False
