"""Common read-only sources and portable IR packages restored to AgentRelay."""
import hashlib
import json
from pathlib import Path

from .. import archive, ir
from ..locations import resolve_home
from ..messages import error_text, text
from ..paths import safe_ms, validate_session_id
from ..runtime import project_root
from .base import ReadOnlyAdapter, SessionInfo

PORTABLE_FORMAT = 'relay-google-context-v1'
CONTEXT_FORMAT = 'agentrelay-context-v1'


def context_format(agent):
    # Preserve the original manifest format for existing Google packages.
    return PORTABLE_FORMAT if agent in ('gemini', 'gemini_apps', 'antigravity') else CONTEXT_FORMAT


BLOCK_FIELDS = {'kind', 'text', 'call_id', 'name', 'arguments', 'output', 'is_error', 'media_type'}
BLOCK_KINDS = {ir.TEXT, ir.THINKING, ir.TOOL_CALL, ir.TOOL_RESULT, ir.IMAGE}


def _invalid():
    return ValueError(text('err.google_context_format'))


def _string(value):
    return value if isinstance(value, str) else ''


def portable_home(agent):
    return project_root() / 'imports' / agent


def encode_context(conv):
    if conv.truncated:
        raise ValueError(text('err.source_session_is_incomplete_cannot_save_a_native_storage_package'))
    doc = {key: value for key, value in conv.to_dict().items() if key not in ('meta', 'truncated')}
    doc['format'] = context_format(conv.source)
    if conv.meta.get('display_title_only') or conv.title == conv.id:
        doc['display_title_only'] = True
    turns = []
    for turn in doc['turns']:
        turn['blocks'] = [{key: value for key, value in block.items() if key in BLOCK_FIELDS}
                          for block in turn['blocks'] if block['kind'] in BLOCK_KINDS]
        if turn['blocks']:
            turns.append(turn)
    doc['turns'] = turns
    if not turns:
        raise _invalid()
    return json.dumps(doc, ensure_ascii=False, sort_keys=True).encode('utf-8')


def decode_context(raw, agent, path=''):
    doc = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(doc, dict) or doc.get('format') != context_format(agent) or doc.get('source') != agent:
        raise _invalid()
    keys = ('id', 'title', 'cwd', 'model', 'created_at', 'updated_at')
    validate_session_id(doc.get('id'))
    if (any(not isinstance(doc.get(key), (str, type(None))) for key in keys) or
            not isinstance(doc.get('turns'), list) or not doc['turns']):
        raise _invalid()
    conv = ir.Conversation(source=agent, path=path, **{key: _string(doc.get(key)) for key in keys})
    if doc.get('display_title_only') is True:
        conv.meta['display_title_only'] = True
    for turn in doc['turns']:
        if (not isinstance(turn, dict) or turn.get('role') not in (ir.USER, ir.ASSISTANT, ir.SYSTEM) or
                not isinstance(turn.get('blocks'), list) or not turn['blocks']):
            raise _invalid()
        blocks = []
        for block in turn['blocks']:
            if (not isinstance(block, dict) or set(block) - BLOCK_FIELDS or _string(block.get('kind')) not in BLOCK_KINDS or
                    any(type(value) is not (bool if key == 'is_error' else str) for key, value in block.items())):
                raise _invalid()
            blocks.append(ir.Block(**block))
        conv.turns.append(ir.Turn(turn['role'], blocks, ts=_string(turn.get('ts')), model=_string(turn.get('model'))))
    return ir.filter_tool_payloads(conv)


class ContextSource(ReadOnlyAdapter):
    cross_system = False
    portable_context = True
    managed_context = False

    def __init__(self, home=None, clean=True, restored_home=None):
        self.home = self.root = resolve_home(self.name, home)
        self.native_roots = [] if self.managed_context else [self.home]
        if restored_home is not None:
            self.restored_home = restored_home
        else:
            self.restored_home = Path(self.home) if self.managed_context else portable_home(self.name)
        self.roots = [*self.native_roots, str(self.restored_home)]
        self._paths = {}

    def available(self):
        return any(Path(root).is_dir() for root in self.roots)

    def info(self):
        return dict(super().info(), capabilities=['read', 'export', 'native_store', 'export_restore'],
                    read_note=text('msg.' + self.name + '_read_note'))

    def _candidates(self):
        if self.restored_home.is_dir():
            for path in self.restored_home.glob('*.json'):
                yield path, self.restored_home, True
        for root in self.native_roots:
            for path in self.native_files(Path(root)):
                yield Path(path), Path(root), False

    def native_files(self, root):
        return ()

    def project_for(self, path):
        return ''

    def identity_path(self, path, root):
        return path.relative_to(root).as_posix()

    def _read_file(self, path, root, restored):
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError:
            raise _invalid() from None
        raw = archive.read_file(path)
        if restored:
            conv = decode_context(raw, self.name, str(path))
            if path.stem != conv.id:
                raise _invalid()
            return conv
        relative = self.identity_path(path, root)
        identity = 'file-' + hashlib.sha256(relative.encode('utf-8')).hexdigest()
        return self.parse_native(raw, path, identity)

    def _read(self, path, root, restored):
        try:
            return self._read_file(path, root, restored)
        except (ValueError, UnicodeError, TypeError, KeyError, RecursionError, AttributeError, OverflowError):
            raise _invalid() from None

    def discover(self):
        seen = set()
        for path, root, restored in self._candidates():
            stamp = self._stat(str(path))
            def summary(path=path, root=root, restored=restored, stamp=stamp):
                conv = self._read(path, root, restored)
                return SessionInfo(self.name, conv.id, conv.title, conv.cwd, conv.model or '',
                                   safe_ms(conv.created_at), safe_ms(conv.updated_at) or stamp['updated_ms'],
                                   stamp['size'], len(conv.turns), str(path), native_id=conv.id)
            try:
                path.resolve().relative_to(root.resolve())
                row = self._cached_summary(str(path), summary, content_limit=archive.MAX_FILE)
                if not restored and not row.cwd:
                    row.cwd = self.project_for(path)
                if row.id in seen:
                    continue
                seen.add(row.id)
                self._paths[row.id] = (path, root, restored)
                yield row
            except (OSError, ValueError, OverflowError) as exc:
                yield SessionInfo(self.name, 'unreadable:' + path.name, path.name, '', '', None, stamp['updated_ms'],
                                  stamp['size'], 0, str(path), False, error=error_text(exc))

    def reserved_id(self, sid):
        return ((self.restored_home / (validate_session_id(sid) + '.json')).exists()
                or any(row.id == sid for row in self.discover()))

    def read(self, sid):
        validate_session_id(sid)
        candidate = self._paths.get(sid)
        if candidate is None or not candidate[0].is_file():
            if next((row for row in self.discover() if row.id == sid and row.readable), None) is None:
                raise _invalid()
            candidate = self._paths[sid]
        path, root, restored = candidate
        conv = self._read(path, root, restored)
        if not restored:
            conv.cwd = conv.cwd or self.project_for(path)
        if conv.id != sid:
            raise _invalid()
        return conv
