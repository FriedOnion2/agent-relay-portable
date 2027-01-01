"""适配器注册表与迁移编排。"""

from __future__ import annotations

from .messages import text as message_text, join_text, error_text

from collections import Counter
from dataclasses import replace
from functools import partial
import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from . import ir
from .adapters.claude import ClaudeAdapter
from .adapters.claude_sdk import ClaudeSdkAdapter
from .adapters.codex import CodexAdapter
from .adapters.dsh import DshAdapter
from .adapters.dsh_sqlite import DshSqliteAdapter
from .adapters.workbuddy import WorkBuddyAdapter
from .adapters.workbuddy_ai import WorkBuddyAIAdapter
from .adapters.codebuddy import CodeBuddyAdapter
from .adapters.yuanbao import YuanbaoAdapter
from .adapters.google import AntigravityAdapter, GeminiAdapter, GeminiAppsAdapter
from .adapters.grok import GrokAdapter
from .adapters.context import ContextSource
from .adapters.markdown import render as render_markdown
from .adapters.base import BaseAdapter
from .windows import WindowsSource, selected_profile
from .ubuntu import UbuntuSource, selected_profile as selected_ubuntu

_ADAPTERS = {"workbuddy": WorkBuddyAdapter, "workbuddy_ai": WorkBuddyAIAdapter, "dsh": DshAdapter,
             "codebuddy": CodeBuddyAdapter, "claude": ClaudeAdapter,
             "claude_sdk": ClaudeSdkAdapter, "codex": CodexAdapter, "yuanbao": YuanbaoAdapter,
             "gemini": GeminiAdapter, "antigravity": AntigravityAdapter, "gemini_apps": GeminiAppsAdapter,
             "grok": GrokAdapter, "dsh_sqlite": DshSqliteAdapter}

_CACHE: Dict[str, BaseAdapter] = {}


def get(source: str, **kw) -> BaseAdapter:
    if not isinstance(source, str) or not source.strip():
        raise ValueError(message_text('err.missing_agent_name'))
    key = source.lower()
    from . import device, plugins
    if key in plugins.entries:
        if kw:
            raise ValueError(message_text('err.community_plugin_directories_are_managed_by_the_plugins_themselves'))
        return plugins.PluginAdapter(key)
    if 'home' not in kw and key in device.blocked_homes:
        raise ValueError(device.blocked_homes[key])
    if key.startswith(("windows_", "ubuntu_")):
        ubuntu = key.startswith("ubuntu_")
        native = key.split("_", 1)[1]
        profile = selected_ubuntu() if ubuntu else selected_profile()
        if native not in cross_system_keys() or not profile:
            raise KeyError(message_text('err.cross_system_source_is_not_configured_run_windows_use_ubuntu_use_first'))
        if kw.keys() - {"clean"}:
            raise ValueError(message_text('err.cross_system_source_roots_are_set_by_windows_user_home_ubuntu_user_home'))
        cached = _CACHE.get(key)
        account_home = os.environ.get('RELAY_' + key.upper() + '_HOME', '').strip() if native == 'workbuddy_ai' else ''
        if not kw and cached and cached.profile == profile and cached.account_home == account_home:
            return cached
        a = (UbuntuSource if ubuntu else WindowsSource)(native, _ADAPTERS[native], profile, **kw)
        if not kw:
            _CACHE[key] = a
        return a
    if key not in _ADAPTERS:
        raise KeyError(message_text('err.unknown_agent_source_available_value', source=source, value=', '.join(_ADAPTERS)))
    if not kw and key in _CACHE:
        return _CACHE[key]
    a = _ADAPTERS[key](**kw)
    if not kw:
        _CACHE[key] = a
    return a


def cross_system_keys() -> List[str]:
    return [key for key, cls in _ADAPTERS.items() if getattr(cls, 'cross_system', True)]


def all_keys() -> List[str]:
    from . import plugins
    keys = list(_ADAPTERS)
    return (keys + list(plugins.entries) + (["windows_" + key for key in cross_system_keys()] if selected_profile() else [])
            + (["ubuntu_" + key for key in cross_system_keys()] if selected_ubuntu() else []))


def writable_keys() -> List[str]:
    return [key for key, cls in _ADAPTERS.items() if cls.can_write]


def sources_info() -> List[Dict[str, Any]]:
    out = []
    claude_stats: Dict[Tuple[Optional[str], bool], Dict[str, Any]] = {}
    for k in all_keys():
        try:
            a = get(k)
            info = a.info()
            if k in cross_system_keys() and selected_profile():
                info.update(native_export=True, native_export_target="windows_" + k)
            if info["available"]:
                # These two native views use the same parser. Reuse counts and
                # warnings only within this request, never their labeled rows.
                shared = ((a.home, a.clean) if type(a) in (ClaudeAdapter, ClaudeSdkAdapter) else None)
                stats = claude_stats.get(shared) if shared is not None else None
                if stats is None:
                    s = list(a.discover())
                    stats = {"session_count": len(s), "unreadable_count": sum(not row.readable for row in s)}
                    if k == 'codex':
                        stats['compressed_count'] = sum(row.path.endswith('.jsonl.zst') for row in s)
                    errors = list(dict.fromkeys(row.error for row in s if row.error))
                    if errors:
                        stats["error"] = join_text(errors[:3], "; ")
                    if shared is not None:
                        claude_stats[shared] = stats
                info.update(stats)
            else:
                info["session_count"] = 0
            out.append(info)
        except Exception as e:  # 单个 agent 出问题不能拖垮全局
            from . import plugins
            out.append({"name": k, "available": False, "error": error_text(e), "session_count": 0,
                        "community":k in plugins.entries, "can_write":k in writable_keys()})
    return out


def session_readers(adapter, stopped=lambda: False, *, indexing=False, codex_names=None):
    """Use the sessions selected by this scan, with bounded, source-specific readers."""
    if isinstance(adapter, WindowsSource) and codex_names is not None and isinstance(adapter.adapter, CodexAdapter):
        for row, read in session_readers(adapter.adapter, stopped, codex_names=codex_names):
            yield replace(row, source=adapter.name), partial(_read_mounted, adapter, read)
        return
    if isinstance(adapter, YuanbaoAdapter):
        yield from adapter.session_readers(stopped)
        return
    if isinstance(adapter, ContextSource):
        if isinstance(adapter, GrokAdapter):
            readers = adapter.index_rows(include_hidden=indexing)
        else:
            readers = ((row, partial(adapter.read, row.id)) for row in adapter.discover())
        for row, read in readers:
            if stopped():
                return
            yield row, partial(_read_context, row, read)
        return
    if isinstance(adapter, CodeBuddyAdapter):
        for row in adapter.discover():
            if stopped():
                return
            yield row, partial(adapter._read_selected, row.id, row.path, row.id.split(':', 1)[0], row)
        return
    if not isinstance(adapter, (WorkBuddyAdapter, ClaudeAdapter, CodexAdapter, DshAdapter)):
        for row in adapter.discover():
            yield row, partial(adapter.read, row.id)
        return

    # Calling read(id) for every file would enumerate and parse the directory
    # once per id. Only use paths produced by this scan, never cached locators.
    options = {}
    if isinstance(adapter, CodexAdapter):
        from .adapters.codex_history import RolloutLookup
        options = {'names': adapter._name_index() if codex_names is None else codex_names,
                   'lookup': RolloutLookup(adapter)}
    rows = []
    discovery = adapter.discover(stopped=stopped, **options) if isinstance(adapter, CodexAdapter) else adapter.discover()
    for row in discovery:
        if stopped():
            return
        rows.append(row)
    counts = Counter(row.id for row in rows)
    for row in rows:
        if counts[row.id] > 1:
            row = replace(row, readable=False, error=message_text(
                'msg.several_records_share_this_session_id_use_a_distinct_selection_id_from_the_list'))
        yield row, partial(_read_discovered, adapter, row, options)


def _read_mounted(source, read):
    return source.with_profile(read())


def _read_context(row, read):
    conv = read()
    row.check_current()
    if conv.id != row.id or (conv.cwd or '') != (row.cwd or ''):
        raise ValueError(message_text('err.session_changed_during_scan'))
    return conv


def _read_discovered(adapter, row, options):
    from pathlib import Path
    from . import archive

    if not row.readable:
        raise ValueError(row.error or message_text('msg.session_unreadable'))
    row.check_current()
    path = Path(row.path)
    path.resolve().relative_to(Path(adapter.root).resolve())
    if archive.is_link(path):
        raise ValueError(message_text('err.only_regular_files_can_be_packaged_symbolic_links_are_excluded'))
    conv = adapter._parse(row.path, **options)
    row.check_current()
    if isinstance(adapter, DshAdapter):
        conv.id = row.id
    elif not conv.truncated and conv.id != (row.native_id or row.id):
        raise ValueError(message_text('err.session_changed_during_scan'))
    if isinstance(adapter, WorkBuddyAdapter):
        adapter._with_project(conv, row)
    return conv


def _matching_sessions(source: str, keyword: str, *, unreadable_only: bool = False):
    a = get(source)
    rows = []
    needle = keyword.lower()
    for s in a.discover():
        if unreadable_only and s.readable:
            continue
        if needle:
            hay = f"{s.title} {s.cwd} {s.id}".lower()
            if needle not in hay:
                continue
        rows.append(s)
    rows.sort(key=lambda r: (r.updated_ms or 0, r.id), reverse=True)
    return rows


def list_sessions(source: str, keyword: str = "", limit: int = 500, offset: int = 0) -> List[Dict[str, Any]]:
    rows = _matching_sessions(source, keyword)
    return [row.to_dict() for row in rows[offset:offset + limit]]


def session_page(source: str, keyword: str, offset: int, page_token: str = "", *,
                 unreadable_only: bool = False) -> Dict[str, Any]:
    rows = _matching_sessions(source, keyword, unreadable_only=unreadable_only)
    has_more = len(rows) > offset + 500
    token = ""
    if page_token or has_more:
        # Offset is safe only against the same ordered IDs; metadata-only edits need not restart.
        ordered_keys = json.dumps([source, keyword, unreadable_only, [row.id for row in rows]], separators=(",", ":"))
        token = hashlib.sha256(ordered_keys.encode("ascii")).hexdigest()
        if page_token and token != page_token:
            return {"sessions": [], "has_more": False, "restart_required": True}
    page = {"sessions": [row.to_dict() for row in rows[offset:offset + 500]], "has_more": has_more}
    if has_more:
        page["page_token"] = token
    return page


def read_conversation(source: str, sid: str) -> ir.Conversation:
    return get(source).read(sid)


def _write_roots(adapter) -> List[str]:
    """写入会落在哪些目录里（用于操作记录）。"""
    roots = getattr(adapter, "roots", None) or [getattr(adapter, "root", None) or getattr(adapter, "home", None)]
    return [str(root) for root in roots if root]


def transfer(source: str, sid: str, target: str, cwd: str | None = None,
             session_id: str | None = None, remap_tools: bool = True,
             include_thinking: bool = True, new_title: str | None = None,
             preview_token: str | None = None, redact_secrets: bool = False, *, _read=None) -> Dict[str, Any]:
    """把 source 的一个会话迁移到 target，返回会话信息与新文件路径。"""
    src = get(source)
    dst = get(target)
    if not dst.can_write:
        raise ValueError(message_text('err.label_does_not_support_migration_writes_yet', label=dst.label))
    if isinstance(src, WindowsSource):
        if not cwd or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            raise ValueError(message_text('err.migration_from_a_cross_system_source_requires_an_existing_local_project_directory_cwd'))
    conv = _read() if _read is not None else src.read(sid)
    if conv.truncated:
        raise ValueError(message_text('err.source_session_exceeds_the_read_limit_migration_stopped_you_can_export_the_portion_already'))
    if not conv.turns:
        raise ValueError(message_text('err.source_session_has_no_migratable_content_empty_or_unparseable_file_migration_stopped'))
    from . import preview
    options = dict(cwd=cwd, session_id=session_id, remap_tools=remap_tools, include_thinking=include_thinking, new_title=new_title)
    if redact_secrets:
        options['redact_secrets'] = True
    plan = preview.report(conv, target, options, dst.home)
    preview.check_token(preview_token, plan['token'])
    if plan['blockers']:
        raise ValueError(plan['blockers'][0])
    conv = preview.prepare(conv, target, options)
    from . import oplog
    with oplog.track("transfer", _write_roots(dst), source=source, target=target, session=sid,
                     title=conv.title) as record:
        path = dst.write(conv, cwd=cwd, session_id=session_id,
                         remap_tools=remap_tools, include_thinking=include_thinking)
        record["path"] = str(path)
    return {
        "ok": True,
        "from": {"source": source, "id": sid, "path": conv.path, "title": conv.title},
        "to": {"source": target, "path": path, "cwd": cwd or conv.cwd},
        "stats": conv.stats(),
        "truncated": conv.truncated,
        "preview": plan,
    }


def export_markdown(source: str, sid: str, include_thinking: bool = True,
                    include_tools: bool = True, max_text: int = 0, redact_secrets: bool = False,
                    lang: str = 'zh') -> str:
    conv = get(source).read(sid)
    if redact_secrets:
        from . import sensitive
        conv = sensitive.redact_conversation(conv)
    body = render_markdown(conv, include_thinking=include_thinking,
                           include_tools=include_tools, max_text=max_text, lang=lang)
    return sensitive.redact_text(body) if redact_secrets else body



def export_claude_handoff(source, sid, lang='zh'):
    return export_chat_handoff(source, sid, lang, "msg.claude_handoff_prompt")


def export_gemini_session(source, sid):
    """Make a text-only recording for Gemini CLI's official --session-file importer."""
    return gemini_recording(read_conversation(source, sid))


def gemini_recording(conv):
    from .paths import iso, uuid7
    from . import sensitive
    if conv.truncated:
        raise ValueError(message_text('msg.the_source_session_is_incomplete_and_cannot_be_migrated'))
    conv = sensitive.redact_conversation(replace(conv, title=conv.export_title))
    started = conv.created_at or iso()
    messages = []
    for turn in conv.turns:
        if turn.role not in (ir.USER, ir.ASSISTANT):
            continue
        parts = [{'text': b.text} for b in turn.blocks if b.kind == ir.TEXT and b.text]
        if parts:
            messages.append({'id': uuid7(), 'timestamp': turn.ts or started,
                             'type': 'user' if turn.role == ir.USER else 'gemini', 'content': parts})
    if not messages:
        raise ValueError(message_text('err.source_session_has_no_migratable_content_empty_or_unparseable_file_migration_stopped'))
    return {'sessionId': uuid7(), 'projectHash': 'agent-relay-import', 'startTime': started,
            'lastUpdated': conv.updated_at or messages[-1]['timestamp'], 'summary': sensitive.redact_text(conv.title or ''),
            'messages': messages}


def export_chat_handoff(source, sid, lang, prompt):
    """Export user and assistant text for continuation in another chat."""
    from dataclasses import replace
    from . import sensitive
    from .messages import lang_text

    conv = read_conversation(source, sid)
    turns = []
    for turn in conv.turns:
        if turn.role in (ir.USER, ir.ASSISTANT):
            blocks = [block for block in turn.blocks if block.kind == ir.TEXT]
            if blocks:
                turns.append(replace(turn, blocks=blocks))
    if not turns:
        raise ValueError(message_text('err.source_session_has_no_migratable_content_empty_or_unparseable_file_migration_stopped'))
    context = sensitive.redact_conversation(replace(conv, turns=turns, cwd='', meta={}))
    history = render_markdown(context, include_thinking=False, include_tools=False, lang=lang)
    return lang_text(lang, prompt) + "\n\n---\n\n" + history
