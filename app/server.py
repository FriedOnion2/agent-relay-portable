#!/usr/bin/env python3
"""AgentRelay 本地服务 —— 给 Web 界面提供 REST API。

只用标准库，无需安装任何依赖。默认只监听 127.0.0.1。
"""

from __future__ import annotations

from relay.messages import text as message_text, annotate, error_text, normalize_lang, lang_text

import errno
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
if not os.path.isdir(WEB_DIR):                      # pip / pipx 安装：网页文件随 relay_web 包安装
    try:
        import relay_web
        WEB_DIR = os.path.abspath(list(relay_web.__path__)[0])
    except ImportError:
        pass
sys.path.insert(0, BASE_DIR)

from relay import registry  # noqa: E402

MAX_BODY = 4 * 1024 * 1024


class RelayServer(ThreadingHTTPServer):
    # Preserve in-flight writes when the user stops the service.
    daemon_threads = False
    # Windows SO_REUSEADDR permits a second live listener on the same port.
    allow_reuse_address = sys.platform != "win32"
    allow_reuse_port = False

    def __init__(self, *args, **kwargs):
        from relay.jobs import Jobs
        self.jobs = Jobs()
        super().__init__(*args, **kwargs)

    def server_close(self):
        self.jobs.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentRelay/0.1"

    # ---------------- 基础 ----------------

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _local_request(self):
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host", "").lower() not in allowed:
            self._error(message_text('msg.local_access_only'), 403)
            return False
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in {"http://" + host for host in allowed}:
            self._error(message_text('msg.cross_site_requests_are_not_allowed'), 403)
            return False
        return True

    def log_request(self, code="-", size="-"):
        # Never put queries, session IDs, paths or download tokens in logs.
        path = getattr(self, "path", "").partition("?")[0]
        self.log_message("%s %s %s %s", self.command, path, code, size)

    def log_message(self, fmt, *args):
        if "--quiet" not in sys.argv:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(annotate(obj), ensure_ascii=False, default=str).encode("utf-8"))

    def _error(self, msg, code: int = 400):
        self._json({"ok": False, "error": error_text(msg)}, code)

    def _static(self, rel: str):
        rel = unquote(rel).lstrip("/") or "index.html"
        root = os.path.realpath(WEB_DIR)
        path = os.path.realpath(os.path.join(root, rel))
        try:
            contained = os.path.commonpath([root, path]) == root
        except ValueError:
            contained = False
        if not contained:
            return self._error("forbidden", 403)
        if not os.path.isfile(path):
            return self._error("not found", 404)
        ext = os.path.splitext(path)[1]
        ctype = {".html": "text/html; charset=utf-8",
                 ".js": "application/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8",
                 ".json": "application/json; charset=utf-8",
                 ".svg": "image/svg+xml"}.get(ext, "application/octet-stream")
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    # ---------------- 路由 ----------------

    def do_GET(self):
        if not self._local_request():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path
        try:
            if path == '/api/backup-download':
                from relay import backup
                import shutil
                package = backup.download_path((q.get('id') or [''])[0])
                with package.open('rb') as stream:
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/zip')
                    self.send_header('Content-Length', str(os.fstat(stream.fileno()).st_size))
                    self.send_header('Content-Disposition', 'attachment; filename="AgentRelay-backup.zip"')
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    shutil.copyfileobj(stream, self.wfile)
                return
            if path == "/" or path.startswith("/index"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/sources":
                return self._json({"ok": True, "sources": registry.sources_info()})
            if path in ('/api/corpus', '/api/search', '/api/document'):
                from relay.corpus import Corpus
                store = Corpus()
                if path == '/api/corpus':
                    return self._json(store.status())
                if path == '/api/document':
                    return self._json(dict(ok=True, **store.document((q.get('key') or [''])[0],
                                                (q.get('include_thinking') or ['false'])[0] == 'true',
                                                query=(q.get('q') or [''])[0])))
                options = {name:(q.get(name) or [''])[0] for name in ('source','project','tool','after','before')}
                return self._json(store.search((q.get('q') or [''])[0], **options,
                                  include_thinking=(q.get('include_thinking') or ['false'])[0] == 'true',
                                  limit=int((q.get('limit') or ['50'])[0]), offset=int((q.get('offset') or ['0'])[0])))
            if path == '/api/job':
                return self._json(self.server.jobs.status((q.get('id') or [None])[0]))
            if path == '/api/operations':
                from relay import oplog
                limit = int((q.get('limit') or ['100'])[0])
                return self._json({'ok':True, 'log':str(oplog.log_path()), 'operations':oplog.list_operations(limit)})
            if path == '/api/environment':
                from relay import device, plugins
                return self._json({'ok':True, **device.environment(),
                                   'plugins':list(plugins.entries), 'plugin_errors':plugins.errors})
            if path == '/api/health':
                from relay import health
                result = health.report()
                return self._json(dict(result, healthy=result['ok'], ok=True))
            if path == "/api/stored-sessions":
                from relay.archive import list_packages, storage_root
                from relay.session_store import KIND
                root = (q.get("storage") or [None])[0]
                return self._json({"ok":True, "root":str(storage_root(root)),
                       "packages":list_packages(KIND, (q.get("agent") or [None])[0], root)})
            if path == "/api/skills":
                from relay.skill_store import discover_skills
                return self._json(discover_skills((q.get("agent") or [""])[0], (q.get("skills_dir") or [None])[0]))
            if path == "/api/stored-skills":
                from relay.archive import list_packages, storage_root
                from relay.skill_store import KIND
                root = (q.get("storage") or [None])[0]
                return self._json({"ok":True, "root":str(storage_root(root)),
                                  "packages":list_packages(KIND, (q.get("agent") or [None])[0], root)})
            if path == "/api/backup-list":
                from relay import backup
                return self._json({"ok": True, "backups": backup.list_backups()})
            if path == '/api/gemini-desktop':
                from relay import gemini_desktop
                return self._json(gemini_desktop.recent())
            if path == "/api/sessions":
                agent = (q.get("agent") or [""])[0]
                if not agent:
                    return self._error(message_text('msg.missing_agent_parameter'))
                offset = max(0, int((q.get("offset") or ["0"])[0]))
                page = registry.session_page(agent, keyword=(q.get("q") or [""])[0], offset=offset,
                                             page_token=(q.get("page_token") or [""])[0],
                                             unreadable_only=(q.get("unreadable") or [""])[0] == "1")
                return self._json({"ok": True, "agent": agent, **page})
            if path == "/api/session":
                agent = (q.get("agent") or [""])[0]
                sid = (q.get("id") or [""])[0]
                conv = registry.read_conversation(agent, sid)
                return self._json({
                    "ok": True,
                    "info": {
                        "source": conv.source, "id": conv.id, "title": conv.title,
                        "cwd": conv.cwd, "model": conv.model,
                        "created_at": conv.created_at, "updated_at": conv.updated_at,
                        "path": conv.path, "truncated": conv.truncated,
                        "stats": conv.stats(),
                        "notes": conv.meta.get("notes", []),
                    },
                    "turns": [
                        {
                            "role": t.role, "ts": t.ts, "model": t.model,
                            "text": t.text(),
                            "blocks": [b.__dict__ for b in t.blocks],
                        }
                        for t in conv.turns
                    ],
                })
            if path == "/api/preview-md":
                return self._json({"ok": True, "markdown": registry.export_markdown(
                    (q.get("agent") or [""])[0], (q.get("id") or [""])[0],
                    lang=normalize_lang((q.get("lang") or [""])[0]))})
            return self._error("unknown endpoint", 404)
        except FileNotFoundError as e:
            return self._error(e, 404)
        except (ValueError, KeyError) as e:
            return self._error(e, 400)
        except Exception as e:
            if os.environ.get("RELAY_DEBUG"):
                import traceback
                traceback.print_exc()
            return self._error(e, 500)

    def _convert_history(self, url, selected=None):
        """Keep file bytes in this request. A download re-reads its original input."""
        import hashlib
        from relay import archive, conversion, preview
        try:
            query = parse_qs(url.query, keep_blank_values=True)
            if (set(query) - {'target', 'number', 'redact', 'thinking', 'lang'}
                    or any(len(values) != 1 for values in query.values())):
                raise ValueError(message_text('err.convert_format'))
            flags = {k: v[0] for k, v in query.items()}
            if any(flags.get(key, '0') not in ('0', '1') for key in ('redact', 'thinking')):
                raise ValueError(message_text('err.convert_format'))
            number = flags.get('number')
            if number is not None and (not number.isdecimal() or len(number) > 4):
                raise ValueError(message_text('err.convert_selection'))
            options = (flags.get('target', 'markdown'), flags.get('thinking') == '1', flags.get('redact') == '1')
            if selected is None:
                size = int(self.headers.get('Content-Length') or 0)
                if size > archive.MAX_FILE:
                    return self._error(message_text('err.convert_limit'), 413)
                if size <= 0:
                    raise ValueError(message_text('err.convert_format'))
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError(message_text('err.convert_format'))
                identity = hashlib.sha256(raw).hexdigest()
                items = conversion.parse(raw)
                del raw
            else:
                if not selected.get('source') or not selected.get('id'):
                    raise ValueError(message_text('err.missing_source_session_id'))
                conv = registry.read_conversation(selected['source'], selected['id'])
                identity = preview.fingerprint([selected['source'], selected['id'], conv.to_dict()])
                items = [conv]
            language = normalize_lang(flags.get('lang'))
            token = preview.fingerprint([url.path, identity, options, number, language])
            chosen = int(number) if number else None
            confirmation = self.headers.get('X-Relay-Preview')
            if confirmation is None:
                try:
                    report = conversion.preview(items, *options, number=chosen, lang=language)
                except ValueError as exc:
                    if len(items) > 1 and error_text(exc).code in ('err.convert_one', 'err.convert_empty', 'err.convert_limit'):
                        return self._json({'ok': False, 'error': error_text(exc), 'items': conversion.choices(items)}, 400)
                    raise
                return self._json(dict(report, token=token))
            if confirmation != token:
                raise ValueError(message_text('err.convert_changed'))
            content = conversion.render_bytes(conversion.select(items, chosen), *options, lang=language)
            return self._send(200, content, 'text/plain; charset=utf-8')
        except (KeyError, OSError, ValueError, TypeError, RecursionError) as exc:
            return self._error(error_text(exc))

    def do_POST(self):
        if not self._local_request():
            return
        u = urlparse(self.path)
        if u.path == '/api/backup-upload':
            if self.headers.get_content_type() != 'application/zip':
                return self._error(message_text('msg.backup_zip_required'), 415)
            try:
                from relay import backup
                return self._json(backup.receive(self.rfile, int(self.headers.get('Content-Length') or 0)))
            except (OSError, ValueError, KeyError) as exc:
                return self._error(error_text(exc))
        if self.headers.get_content_type() != "application/json":
            return self._error(message_text('msg.the_request_must_use_application_json'), 415)
        if u.path == '/api/convert-file':
            return self._convert_history(u)
        if u.path == '/api/import-gemini-apps':
            try:
                from relay import gemini_apps
                return self._json(gemini_apps.receive(self.rfile, int(self.headers.get('Content-Length') or 0)))
            except (OSError, ValueError, KeyError) as exc:
                return self._error(error_text(exc))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                return self._error(message_text('msg.content_length_cannot_be_negative'))
            if n > MAX_BODY:
                return self._error(message_text('msg.request_body_too_large'), 413)
            raw = self.rfile.read(n) if n else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(body, dict):
                return self._error(message_text('msg.the_request_body_must_be_a_json_object'))
            for key in ("source", "id", "target", "cwd", "session_id", "title", "dsh_compression", "project_path", "storage", "package", "agent", "path", "skills_dir", "name", 'mode', 'preview_token', 'home', 'markdown', 'directory'):
                if key in body and body[key] is not None and not isinstance(body[key], str):
                    return self._error(message_text('err.key_must_be_a_string', key=key))
            for key in ("remap_tools", "include_thinking", "include_tools", 'packages', 'confirmed', 'redact_secrets'):
                if key in body and type(body[key]) is not bool:
                    return self._error(message_text('err.key_must_be_true_or_false', key=key))
        except Exception as e:
            return self._error(message_text('err.failed_to_parse_request_body_e', e=e))

        try:
            if u.path == '/api/convert-session':
                return self._convert_history(u, body)
            if u.path == '/api/import-gemini-desktop':
                from relay import gemini_desktop
                return self._json(gemini_desktop.import_open(body.get('id')))
            if u.path in ('/api/backup-export', '/api/backup-inspect', '/api/backup-preview', '/api/backup-import'):
                from relay import backup
                if u.path == '/api/backup-export':
                    return self._json(self.server.jobs.start('backup-export', lambda progress, cancel: backup.export(
                        body.get('mode', 'all'), body.get('agents'), body.get('include_thinking', True),
                        progress, cancel, normalize_lang(body.get('lang')), project=body.get('project', ''),
                        since=body.get('since', ''), baseline=body.get('baseline', ''),
                        redact_secrets=bool(body.get('redact_secrets', False)))))
                if not body.get('package'):
                    return self._error(message_text('msg.backup_invalid_package'))
                if u.path == '/api/backup-inspect':
                    return self._json(backup.inspect(body['package']))
                if u.path == '/api/backup-preview':
                    return self._json(backup.plan(body['package'], body.get('options')))
                return self._json(self.server.jobs.start('backup-import', lambda progress, cancel: backup.restore(
                    body['package'], body.get('options'), body.get('preview_token'), progress, cancel)))
            if u.path == '/api/index':
                from relay.corpus import Corpus
                sources = body.get('sources')
                if sources is not None and (not isinstance(sources, list) or any(not isinstance(s,str) or s not in registry.all_keys() for s in sources)):
                    return self._error(message_text('msg.sources_must_be_a_list_of_valid_source_names'))
                return self._json(self.server.jobs.start('index', lambda progress,cancel:Corpus().update(
                    sources=sources, include_thinking=body.get('include_thinking',False),
                    packages=body.get('packages',True), progress=progress, cancel=cancel)))
            if u.path == '/api/import-yuanbao':
                from relay import yuanbao
                return self._json(yuanbao.import_file(body.get('path')))
            if u.path == '/api/extract':
                from relay.extraction import extract
                return self._json(self.server.jobs.start('extract', lambda progress,cancel:extract(progress=progress,cancel=cancel,lang=normalize_lang(body.get('lang')))))
            if u.path == '/api/undo':
                from relay import oplog
                if not isinstance(body.get('id'), str) or not body['id']:
                    return self._error(message_text('err.missing_operation_id'))
                return self._json(oplog.undo(body['id'], force=body.get('force') is True))
            if u.path == '/api/job-cancel':
                return self._json(self.server.jobs.cancel(body.get('id')))
            if u.path == '/api/export-draft':
                from relay.extraction import export_draft
                return self._json(export_draft(body.get('markdown'),body.get('directory'),body.get('confirmed',False)))
            if u.path == '/api/device-home':
                if self.server.jobs.status()['status'] == 'running':
                    return self._error(message_text('msg.finish_the_index_distill_job_before_changing_the_directory'))
                from relay import device
                import bootstrap
                saved = device.set_home(body.get('agent'), body.get('home') or '')
                bootstrap.apply_config(bootstrap.load_config())
                registry._CACHE.clear()
                return self._json({'ok':True, 'path':saved, **device.environment()})
            if u.path == '/api/preview':
                from relay import preview
                mode = body.get('mode') or 'convert'
                if mode == 'restore-session':
                    if not body.get('package'):
                        return self._error(message_text('msg.missing_session_package_path'))
                    return self._json(preview.package(body.get('package'), body.get('cwd'),
                               body.get('session_id') or None, body.get('dsh_compression') or 'zstd'))
                if mode in ('import-windows', 'import-ubuntu', 'export-windows'):
                    if not body.get('source') or not body.get('id') or not body.get('cwd'):
                        return self._error(message_text('msg.missing_source_session_id_target_project_directory'))
                    return self._json(preview.native(body.get('source'), body.get('id'), mode, body.get('cwd'),
                           body.get('session_id') or None, body.get('project_path'), body.get('dsh_compression') or 'zstd'))
                if mode != 'convert':
                    return self._error(message_text('msg.unknown_preview_mode'))
                if not body.get('source') or not body.get('id') or not body.get('target'):
                    return self._error(message_text('msg.missing_source_session_id_target'))
                return self._json(preview.conversion(body.get('source'), body.get('id'), body.get('target'),
                           body.get('cwd') or None, body.get('session_id') or None,
                           body.get('remap_tools', True), body.get('include_thinking', True), body.get('title') or None,
                           bool(body.get('redact_secrets', False))))
            if u.path == "/api/shutdown":
                self._json({"ok": True})
                # shutdown must run outside the serve_forever thread.
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if u.path == "/api/store-skill":
                from relay.skill_store import store_skill
                if not body.get("agent") or not body.get("path"):
                    return self._error(message_text('msg.missing_agent_skill_directory'))
                return self._json(store_skill(body["agent"], body["path"], body.get("storage")))
            if u.path == "/api/preview-skill":
                from relay.skill_store import preview_restore
                if not body.get("package"):
                    return self._error(message_text('msg.missing_skill_package_path'))
                return self._json(preview_restore(body["package"], body.get("agent") or None,
                                                  body.get("skills_dir") or None, body.get("name") or None))
            if u.path == "/api/restore-skill":
                from relay.skill_store import restore_skill
                if not body.get("package"):
                    return self._error(message_text('msg.missing_skill_package_path'))
                return self._json(restore_skill(body["package"], body.get("agent") or None,
                                                body.get("skills_dir") or None, body.get("name") or None))
            if u.path == "/api/store-session":
                from relay.session_store import store_session
                if not body.get("source") or not body.get("id"):
                    return self._error(message_text('msg.missing_agent_session_id'))
                return self._json(store_session(body["source"], body["id"], body.get("storage")))
            if u.path == "/api/restore-session":
                from relay.session_store import restore_session
                if not body.get("package"):
                    return self._error(message_text('msg.missing_session_package_path'))
                return self._json(restore_session(body["package"], body.get("cwd"), body.get("session_id") or None,
                                                  body.get("dsh_compression") or "zstd", body.get('preview_token')))
            if u.path in ("/api/import-ubuntu", "/api/export-windows"):
                from relay.native_import import import_ubuntu, export_windows
                if not (body.get("source") and body.get("id") and body.get("cwd")):
                    return self._error(message_text('msg.missing_source_session_id_windows_project_path'))
                options = dict(session_id=body.get("session_id") or None,
                               dsh_compression=body.get("dsh_compression") or "zstd", preview_token=body.get('preview_token'))
                if u.path == "/api/export-windows":
                    options["project_path"] = body.get("project_path")
                importer = export_windows if u.path == "/api/export-windows" else import_ubuntu
                return self._json(importer(body["source"], body["id"], body["cwd"], **options))
            if u.path == "/api/import-windows":
                from relay.native_import import import_windows
                if not (body.get("source") and body.get("id") and body.get("cwd")):
                    return self._error(message_text('msg.missing_windows_source_session_id_ubuntu_project_directory'))
                return self._json(import_windows(body["source"], body["id"], body["cwd"],
                                  session_id=body.get("session_id") or None,
                                  dsh_compression=body.get("dsh_compression") or "zstd", preview_token=body.get('preview_token')))

            if u.path == "/api/diff":
                from relay import diff
                for key in ("source", "id", "source2", "id2"):
                    if not isinstance(body.get(key), str) or not body.get(key):
                        return self._error(message_text('err.missing_source_id_source2_id2'))
                return self._json(diff.compare(registry.read_conversation(body["source"], body["id"]),
                                               registry.read_conversation(body["source2"], body["id2"])))

            if u.path == "/api/batch":
                from relay import batch
                if not (body.get("source") and body.get("target")):
                    return self._error(message_text('err.missing_source_target'))
                ids = body.get("ids") or []
                if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids):
                    return self._error(message_text('err.ids_must_be_an_array_of_strings'))
                try:
                    limit = int(body.get("limit") or 100)
                except (TypeError, ValueError):
                    return self._error(message_text('err.limit_must_be_an_integer'))
                return self._json(batch.run(
                    body["source"], body["target"], ids=ids, keyword=str(body.get("keyword") or ""), limit=limit,
                    cwd=body.get("cwd") or None, on_conflict=body.get("on_conflict") or "skip",
                    redact_secrets=bool(body.get("redact_secrets", False)),
                    remap_tools=bool(body.get("remap_tools", True)), include_thinking=bool(body.get("include_thinking", True)),
                    dry_run=body.get("dry_run", True) is not False, stop_on_error=bool(body.get("stop_on_error", False))))
            if u.path == "/api/transfer":
                source = body.get("source")
                sid = body.get("id")
                target = body.get("target")
                if not (source and sid and target):
                    return self._error(message_text('msg.missing_source_id_target'))
                res = registry.transfer(
                    source, sid, target,
                    cwd=body.get("cwd") or None,
                    session_id=body.get("session_id") or None,
                    remap_tools=bool(body.get("remap_tools", True)),
                    include_thinking=bool(body.get("include_thinking", True)),
                    new_title=body.get("title") or None,
                    preview_token=body.get('preview_token'),
                    redact_secrets=bool(body.get('redact_secrets', False)),
                )
                return self._json(res)
            if u.path == "/api/gemini-session":
                return self._json({"ok": True, "session": registry.export_gemini_session(body.get("source"), body.get("id"))})
            if u.path == "/api/chat-handoff":
                return self._json({"ok": True, "text": registry.export_chat_handoff(
                    body.get("source"), body.get("id"), normalize_lang(body.get("lang")), 'msg.chat_handoff_prompt')})
            if u.path == "/api/gemini-handoff":
                return self._json({"ok": True, "text": registry.export_chat_handoff(
                    body.get("source"), body.get("id"), normalize_lang(body.get("lang")), 'msg.gemini_handoff_prompt')})
            if u.path == "/api/claude-handoff":
                return self._json({"ok": True, "text": registry.export_claude_handoff(
                    body.get("source"), body.get("id"), normalize_lang(body.get("lang")))})
            if u.path == "/api/export-md":
                md = registry.export_markdown(
                    body.get("source"), body.get("id"),
                    include_thinking=bool(body.get("include_thinking", True)),
                    include_tools=bool(body.get("include_tools", True)),
                    redact_secrets=bool(body.get("redact_secrets", False)),
                    lang=normalize_lang(body.get("lang")),
                )
                return self._json({"ok": True, "markdown": md})
            if u.path == "/api/scan":
                from relay import sensitive
                if not body.get("source") or not body.get("id"):
                    return self._error(message_text('err.missing_source_session_id'))
                return self._json(dict(ok=True, **sensitive.scan_conversation(registry.read_conversation(body["source"], body["id"]))))
            return self._error("unknown endpoint", 404)
        except FileExistsError as e:
            return self._error(e, 409)
        except FileNotFoundError as e:
            return self._error(e, 404)
        except (ValueError, KeyError) as e:
            return self._error(e, 400)
        except Exception as e:
            if os.environ.get("RELAY_DEBUG"):
                import traceback
                traceback.print_exc()
            return self._error(e, 500)


def create_server(host: str, port: int):
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError(message_text('err.the_server_only_supports_local_addresses_127_0_0_1_or_localhost'))
    if not 0 <= port <= 65535:
        raise ValueError(message_text('err.port_must_be_between_0_and_65535'))
    for candidate in range(port, min(port + 6, 65536)):
        try:
            return RelayServer((host, candidate), Handler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) != 10048:
                raise
    raise OSError(errno.EADDRINUSE, message_text('err.ports_occupied', port=port))


def run(host: str = "127.0.0.1", port: int = 8745, open_browser: bool = True, lang: str = "zh"):
    def say(code, **params):
        print(lang_text(lang, "msg.cli_s_" + code, **params))

    srv = create_server(host, port)
    if port and srv.server_address[1] != port:
        say("port", port=port, actual=srv.server_address[1])
    url = f"http://{host}:{srv.server_address[1]}/"
    say("started", url=url)
    say("stop_hint")
    if open_browser:
        timer = threading.Timer(0.6, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        say("stopped")
    finally:
        srv.server_close()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8745)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    run(a.host, a.port, not a.no_browser)
