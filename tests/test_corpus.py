"""Portable search/extraction behavior using synthetic native stores only."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from contextlib import closing

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'app'))
from relay import corpus, device, extraction, ir, registry, session_store
from relay.jobs import Jobs


def workflow(prompt='核对项目发布流程 portable release', error=False, result='verified output'):
    return ir.Conversation(title='发布流程优化', cwd='/fixture/project', updated_at='2026-10-08T10:00:00Z', turns=[
        ir.Turn(ir.USER,[ir.Block.text_block(prompt)]),
        ir.Turn(ir.ASSISTANT,[ir.Block.thinking_block('保密思考 hiddenreason'),
            ir.Block.tool_call('a','Read',json.dumps({'file_path':'/private/secret-config','token':'SECRET_TOKEN'}))]),
        ir.Turn(ir.ASSISTANT,[ir.Block.tool_result('a',result,error)]),
        ir.Turn(ir.ASSISTANT,[ir.Block.tool_call('b','Bash',json.dumps({'command':'echo SECRET_TOKEN; rm dangerous','cwd':'/private'}))]),
        ir.Turn(ir.ASSISTANT,[ir.Block.tool_result('b',result,error)]),
        ir.Turn(ir.ASSISTANT,[ir.Block.text_block('release发布流程 ready')],ts='2026-10-08T10:00:00Z')])


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        values={'RELAY_'+s.upper()+'_HOME':str(self.root/s) for s in registry._ADAPTERS}
        values['RELAY_STORAGE_HOME']=str(self.root/'storage')
        self.env=patch.dict(os.environ,values);self.env.start();self.addCleanup(self.env.stop)
        blocked=patch.dict(device.blocked_homes,{},clear=True);blocked.start();self.addCleanup(blocked.stop)
        self.store=corpus.Corpus(self.root)
        self.source=registry.get('workbuddy',clean=True)
        self.source.write(workflow(),session_id='one')

    def update(self,**kw):
        return self.store.update(sources=['workbuddy'],packages=False,**kw)

    def test_readonly_queries_never_create_an_index(self):
        self.assertFalse(self.store.status()['exists'])
        self.assertEqual(self.store.search('发布')['results'],[])
        self.assertFalse((self.root/'index').exists())

    def trace_update(self, **kwargs):
        statements = []
        connect = self.store._connect

        def traced(write=False):
            db = connect(write=write)
            db.set_trace_callback(statements.append)
            return db

        with patch.object(self.store, '_connect', side_effect=traced):
            result = self.store.update(sources=['workbuddy'], **kwargs)
        self.assertTrue(result['ok'], result['errors'])
        return result, statements

    def test_unchanged_local_and_package_scans_have_no_per_document_writes(self):
        for sid in ('two', 'three', 'four'):
            self.source.write(workflow(), session_id=sid)
        with patch.dict(registry._CACHE, {'workbuddy': self.source}, clear=True):
            session_store.store_session('workbuddy', 'one', self.root / 'storage')
        self.assertEqual(self.store.update(sources=['workbuddy'])['indexed'], 5)
        stamp = self.store.path.stat().st_mtime_ns
        result, sql = self.trace_update()
        self.assertEqual(result['unchanged'], 5)
        self.assertEqual([s for s in sql if s.startswith(('UPDATE ', 'INSERT ', 'DELETE ', 'COMMIT'))], [])
        self.assertEqual(self.store.path.stat().st_mtime_ns, stamp)

    def test_one_discovery_pass_and_no_fts_scan_for_every_insert(self):
        for i in range(8):
            self.source.write(workflow(), session_id='row-%d' % i)
        with patch.object(registry, 'get', return_value=self.source), \
                patch.object(self.source, 'discover', wraps=self.source.discover) as scans:
            result, sql = self.trace_update(packages=False)
        self.assertEqual(result['indexed'], 9)
        self.assertEqual(scans.call_count, 1)
        self.assertFalse(any(s.startswith('DELETE FROM search_fts WHERE key=') for s in sql))

    def test_duplicate_ids_are_never_silently_bound_to_a_path(self):
        self.update()
        row = next(self.source.discover())
        other = Path(self.source.home) / 'other' / 'one.jsonl'
        other.parent.mkdir()
        shutil.copyfile(row.path, other)
        result = self.update()
        self.assertFalse(result['ok'])
        self.assertEqual(result['indexed'], 0)
        self.assertTrue(self.store.search()['results'][0]['offline'])

    def test_failed_source_keeps_undiscovered_records_until_next_clean_scan(self):
        self.source.write(workflow(), session_id='two')
        self.update()
        paths = {row.id: Path(row.path) for row in self.source.discover()}
        paths['one'].unlink()
        with paths['two'].open('a', encoding='utf-8') as handle:
            handle.write('\n')
        with patch.object(registry, 'get', return_value=self.source), \
                patch.object(self.source, '_parse', side_effect=PermissionError('busy')):
            self.assertFalse(self.update()['ok'])
        rows = self.store.search()['results']
        self.assertEqual({row['sid'] for row in rows}, {'one', 'two'})
        self.assertTrue(all(row['offline'] for row in rows))
        self.assertTrue(self.update()['ok'])
        self.assertEqual([row['sid'] for row in self.store.search()['results']], ['two'])
        self.assertFalse(self.store.search()['results'][0]['offline'])

    def test_canceled_scan_never_purges_even_when_canceled_after_last_row(self):
        self.source.write(workflow(), session_id='two')
        self.update()
        Path(next(row.path for row in self.source.discover() if row.id == 'two')).unlink()
        cancel = threading.Event()
        result = self.update(cancel=cancel, progress=lambda state: cancel.set() if state['processed'] else None)
        self.assertTrue(result['canceled'])
        self.assertEqual(self.store.status()['documents'], 2)
        self.assertEqual({r['sid']: r['offline'] for r in self.store.search()['results']},
                         {'one': False, 'two': True})

    def test_misaligned_v1_fts_rowids_survive_replacement_purge_and_cleanup(self):
        self.source.write(workflow(prompt='secondmarker'), session_id='two')
        self.update(include_thinking=True)
        with closing(self.store._connect(write=True)) as db, db:
            db.execute('UPDATE search_fts SET rowid=rowid+100')
        paths = {row.id: Path(row.path) for row in self.source.discover()}
        paths['one'].write_text(paths['one'].read_text(encoding='utf-8').replace('portable', 'newmarker'),
                                encoding='utf-8')
        changed, sql = self.trace_update(packages=False, include_thinking=True)
        self.assertEqual(changed['indexed'], 1)
        self.assertEqual([r['sid'] for r in self.store.search('newmarker')['results']], ['one'])
        self.assertFalse(any(s.startswith('DELETE FROM search_fts WHERE key=') for s in sql))
        paths['one'].unlink()
        self.assertTrue(self.update()['ok'])
        self.assertEqual([r['sid'] for r in self.store.search('secondmarker')['results']], ['two'])
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM search_fts').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT thinking FROM search_fts').fetchone()[0], '')

    def test_codex_rewind_removes_the_old_document_even_with_an_unreadable_neighbor(self):
        agent = registry.get('codex', clean=True)
        root = Path(agent.home)
        root.mkdir(parents=True, exist_ok=True)
        log = root / 'rollout-rewind.jsonl'
        log.write_text('{"type":"session_meta","payload":{"id":"rewind"}}\n'
                       '{"type":"response_item","payload":{"type":"message","role":"user","content":"removedmarker"}}\n',
                       encoding='utf-8')
        self.store.update(sources=['codex'], packages=False)
        self.assertEqual(len(self.store.search('removedmarker')['results']), 1)
        with log.open('a', encoding='utf-8') as output:
            output.write('{"type":"event_msg","payload":{"type":"thread_rolled_back","num_turns":1}}\n')
        (root / 'rollout-broken.jsonl.zst').write_bytes(b'invalid')
        self.assertTrue(self.store.update(sources=['codex'], packages=False)['errors'])
        self.assertFalse(self.store.search('removedmarker')['results'])

    def test_cancellation_stops_codex_discovery_before_parsing_the_next_file(self):
        agent = registry.get('codex', clean=True)
        for _ in range(4):
            agent.write(workflow(), session_id=str(uuid.uuid4()))
        cancel = threading.Event()
        peek = agent._peek
        def stop_after_first(*args):
            cancel.set()
            return peek(*args)
        with patch.object(registry, 'get', return_value=agent), \
                patch.object(agent, '_peek', side_effect=stop_after_first) as reads:
            result = self.store.update(sources=['codex'], packages=False, cancel=cancel)
        self.assertTrue(result['canceled'])
        self.assertEqual(reads.call_count, 1)

    def test_codex_only_reindexes_the_renamed_thread(self):
        agent = registry.get('codex', clean=True)
        ids = [str(uuid.uuid4()) for _ in range(3)]
        for sid in ids:
            agent.write(workflow(), session_id=sid)
        self.store.update(sources=['codex'], packages=False)
        with Path(agent.index_path).open('a', encoding='utf-8') as titles:
            titles.write(json.dumps({'id': ids[0], 'thread_name': 'renamedmarker'}) + '\n')
        result = self.store.update(sources=['codex'], packages=False)
        self.assertEqual((result['indexed'], result['unchanged']), (1, 2))
        self.assertEqual([r['sid'] for r in self.store.search('renamedmarker')['results']], ids[:1])

    def test_tool_payloads_only_index_ordinary_arguments_and_enabled_readable_thoughts(self):
        doc = workflow()
        doc.turns[1].blocks[-1].arguments = json.dumps({
            'normal': 'publicmarker', 'nested': json.dumps({
                'media': {'type': 'document', 'source': {'data': 'attachmentmarker'}},
                'reasoning_content': 'privatemarker',
                'cipher': {'type': 'redacted_thinking', 'data': 'encryptedmarker'},
            })
        })
        doc.turns[2].blocks[0].output = json.dumps({'type': 'image', 'data': 'picturemarker'})
        self.source.write(doc, session_id='payloads')
        for enable in (False, True, False):
            self.assertTrue(self.update(include_thinking=enable)['ok'])
            self.assertTrue(self.store.search('publicmarker')['results'])
            self.assertEqual(bool(self.store.search('privatemarker', include_thinking=True)['results']), enable)
            for word in ('attachmentmarker', 'encryptedmarker', 'picturemarker'):
                self.assertFalse(self.store.search(word, include_thinking=True)['results'])

    def test_codex_reads_one_title_snapshot_and_rejects_mid_scan_edits(self):
        agent = registry.get('codex', clean=True)
        for _ in range(4):
            agent.write(workflow(), session_id=str(uuid.uuid4()))
        with patch.object(registry, 'get', return_value=agent), \
                patch.object(agent, '_name_index', wraps=agent._name_index) as titles:
            first = self.store.update(sources=['codex'], packages=False)
            self.assertEqual((first['indexed'], titles.call_count), (4, 1))

        def touch_index(state):
            if state['processed'] == 1:
                with Path(agent.index_path).open('a', encoding='utf-8') as handle:
                    handle.write('{}\n')

        hot = self.store.update(sources=['codex'], packages=False, progress=touch_index)
        self.assertFalse(hot['ok'])
        self.assertEqual(hot['unchanged'], 4)
        changed = self.store.update(sources=['codex'], packages=False, include_thinking=True, progress=touch_index)
        self.assertFalse(changed['ok'])
        self.assertEqual(changed['indexed'], 1)
        self.assertEqual(self.store.status()['documents'], 4)

    def test_missing_package_root_is_offline_not_empty(self):
        storage = self.root / 'storage'
        with patch.dict(registry._CACHE, {'workbuddy': self.source}, clear=True):
            session_store.store_session('workbuddy', 'one', storage)
        self.assertEqual(self.store.update(sources=[])['indexed'], 1)
        (storage / 'conversations').rename(storage / 'removed')
        result = self.store.update(sources=[])
        self.assertTrue(result['warnings'])
        self.assertTrue(self.store.search()['results'][0]['offline'])
        (storage / 'removed').rename(storage / 'conversations')
        self.assertEqual(self.store.update(sources=[])['unchanged'], 1)
        self.assertFalse(self.store.search()['results'][0]['offline'])

    def test_package_enumeration_error_preserves_cache_and_reports_failure(self):
        storage = self.root / 'storage'
        with patch.dict(registry._CACHE, {'workbuddy': self.source}, clear=True):
            session_store.store_session('workbuddy', 'one', storage)
        self.store.update(sources=[])
        with patch('os.scandir', side_effect=PermissionError('unreadable storage')):
            result = self.store.update(sources=[])
        self.assertFalse(result['ok'])
        self.assertIn('unreadable storage', str(result['errors']))
        self.assertTrue(self.store.search()['results'][0]['offline'])

    def test_other_writer_moving_fts_rows_between_commits_does_not_mix_documents(self):
        self.source.write(workflow(prompt='beforetwo'), session_id='two')
        self.update()
        for row in self.source.discover():
            path = Path(row.path)
            path.write_text(path.read_text(encoding='utf-8').replace('ready', 'updated' + row.id), encoding='utf-8')

        def move_after_first_commit(state):
            if state['processed'] == 1:
                with closing(self.store._connect(write=True)) as db, db:
                    db.execute('UPDATE search_fts SET rowid=rowid+1000')

        result = self.update(progress=move_after_first_commit)
        self.assertEqual(result['indexed'], 2)
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM search_fts').fetchone()[0], 2)
        for sid in ('one', 'two'):
            self.assertEqual([r['sid'] for r in self.store.search('updated' + sid)['results']], [sid])

    def test_title_metadata_survives_index_restart_without_guessing_user_titles(self):
        from relay.messages import text, annotate
        conv = workflow()
        conv.title = text('ui.untitled_session')
        db = self.store._connect(write=True)
        with closing(db):
            self.store._put(db, 'placeholder', '', 'workbuddy', 'placeholder', 'package', '', '', '', conv, False)
            conv.title = 'DSH 会话'
            self.store._put(db, 'custom', '', 'workbuddy', 'custom', 'package', '', '', '', conv, False)
            # Legacy records carry no descriptor; their literal title is retained.
            payload = json.loads(db.execute("SELECT payload FROM docs WHERE key='placeholder'").fetchone()[0])
            payload.pop('title_message')
            with db:
                db.execute("UPDATE docs SET payload=? WHERE key='placeholder'", (json.dumps(payload),))
            conv.title = text('ui.untitled_session')
            self.store._put(db, 'structured', '', 'workbuddy', 'structured', 'package', '', '', '', conv, False)
        reopened = corpus.Corpus(self.root)
        for key in ('placeholder', 'custom'):
            self.assertNotIn('title_message', reopened.document(key))
        result = reopened.document('structured')
        self.assertEqual(result['title_message']['code'], 'ui.untitled_session')
        self.assertEqual(result['conversation']['title_message']['code'], 'ui.untitled_session')
        self.assertEqual(annotate(result)['title'], '未命名会话')
        rows = reopened.search('portable')['results']
        self.assertEqual(len(rows), 3)
        indexed = next(row for row in rows if row['key'] == 'structured')
        self.assertEqual(indexed['title_message']['code'], 'ui.untitled_session')
        self.assertTrue(all('title_message' not in row for row in rows if row['key'] != 'structured'))

    def test_status_reports_index_file_time_without_modifying_it(self):
        self.update()
        stamp = self.store.path.stat().st_mtime_ns
        first = self.store.status()
        second = self.store.status()
        self.assertRegex(first['file_updated_at'], r'^\d{4}-\d{2}-\d{2}T')
        self.assertEqual(first['file_updated_at'], second['file_updated_at'])
        self.assertEqual(self.store.path.stat().st_mtime_ns, stamp)

    def test_chinese_short_words_mixed_filters_and_literal_verification(self):
        self.assertTrue(self.update()['ok'])
        for query in ('发','发布','发布流程','release发布','portable 发布','ready'):
            self.assertEqual(len(self.store.search(query)['results']),1,query)
        self.assertEqual(self.store.search('布发')['results'],[])
        self.assertEqual(self.store.search('发布',source='codex')['results'],[])
        self.assertEqual(len(self.store.search('发布',project='fixture',tool='Read',after='2026-10-08',before='2026-10-08')['results']),1)
        self.assertEqual(self.store.search('发布',after='2026-10-09')['results'],[])
        self.assertEqual(self.store.search('" OR NOT * ; DROP TABLE docs')['results'],[])
        with self.assertRaises(ValueError):self.store.search('发布',before='bad date')

    def test_date_filters_recover_missing_local_timestamps_without_reindexing_payloads(self):
        folder = Path(self.source.home) / 'atlas'
        folder.mkdir(exist_ok=True)
        for day in (1, 2, 3):
            path = folder / ('day%d.jsonl' % day)
            row = {'type': 'message', 'role': 'user', 'cwd': '/atlas',
                   'content': [{'type': 'input_text', 'text': 'untimed %d' % day}]}
            path.write_bytes((json.dumps(row) + '\n').encode())
            seconds = corpus.parse_iso('2026-01-0%dT12:00:00Z' % day) // 1000
            os.utime(path, (seconds, seconds))
        self.assertEqual(self.update()['indexed'], 4)
        def matches(**filters):
            return [hit['sid'] for hit in self.store.search('untimed', **filters)['results']]
        self.assertEqual(matches(after='2026-01-02'), ['day3', 'day2'])
        self.assertEqual(matches(before='2026-01-02'), ['day2', 'day1'])
        with closing(self.store._connect(write=True)) as db, db:
            db.execute("UPDATE docs SET updated_ms=NULL WHERE sid='day2'")
        result, statements = self.trace_update(packages=False)
        self.assertEqual(result['unchanged'], 4)
        self.assertFalse(any('INSERT OR REPLACE' in sql for sql in statements))
        self.assertEqual(matches(after='2026-01-02', before='2026-01-02'), ['day2'])
        _, statements = self.trace_update(packages=False)
        self.assertFalse(any(sql.startswith('UPDATE docs') for sql in statements))

    def test_blank_query_pages_canonical_results_in_original_priority(self):
        conv = workflow()
        conv.id = "shared"
        with closing(self.store._connect(write=True)) as db:
            self.store._put(db, 'a-local', '', 'workbuddy', 'local', 'local',
                            self.store.owner, '', '', conv, True)
            self.store._put(db, 'z-package', '', 'workbuddy', 'package', 'package',
                            '', '', '', conv, True)
            conv.id = "other"
            self.store._put(db, 'b-online', '', 'workbuddy', 'other', 'local',
                            self.store.owner, '', '', conv, True)
            conv.id = "third"
            self.store._put(db, 'a-offline', '', 'workbuddy', 'third', 'local',
                            self.store.owner, '', '', conv, True)
            with db:
                db.execute("UPDATE docs SET offline=1 WHERE key='a-offline'")
        options = dict(source='workbuddy', project='/fixture', after='2026-10-08', tool='Read')
        expected = ['z-package', 'b-online', 'a-offline']
        for offset in range(4):
            page = self.store.search('...', limit=1, offset=offset, **options)
            self.assertEqual([row['key'] for row in page['results']], expected[offset:offset + 1])
            self.assertEqual(page['more'], offset < 2)
        result = self.store.search(**options)['results'][0]
        self.assertTrue(result['snippet'].startswith('发布流程优化'))
        self.assertEqual(self.store.search(source='codex')['results'], [])

    def test_blank_query_reads_page_keys_and_rows_in_one_snapshot(self):
        self.update()
        with closing(self.store._connect(write=True)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
        connect = self.store._connect
        writes = []

        def connect_with_writer():
            reader = connect()
            def change_between_queries(sql):
                if sql.startswith('SELECT * FROM docs WHERE key IN'):
                    with closing(connect(write=True)) as writer, writer:
                        writes.append(writer.execute('DELETE FROM docs').rowcount)
            reader.set_trace_callback(change_between_queries)
            return reader

        with patch.object(self.store, '_connect', side_effect=connect_with_writer):
            self.assertEqual([r['sid'] for r in self.store.search()['results']], ['one'])
        self.assertEqual(writes, [1])
        self.assertEqual(self.store.search()['results'], [])

    def test_search_snippet_preserves_original_case_and_unicode_offsets(self):
        prefix = "ßİ" * 200
        body = prefix + " 混合 TARGETtoken deployHTTP " + ("LOG line " * 40)
        self.source.write(workflow(prompt=body), session_id='mixed-case')
        self.update()
        for query, spelling in (("targetTOKEN", "TARGETtoken"), ("混合", "混合")):
            expected = body[body.index(spelling) - 80:body.index(spelling) + 220]
            rows = self.store.search(query)['results']
            self.assertEqual([row['sid'] for row in rows], ['mixed-case'])
            self.assertEqual(rows[0]['snippet'], expected)

    def test_search_snippet_does_not_expose_opt_out_thinking(self):
        self.update(include_thinking=True)
        row = self.store.search('portable')['results'][0]
        self.assertNotIn('hiddenreason', row['snippet'])
        row = self.store.search('hiddenreason', include_thinking=True)['results'][0]
        self.assertIn('hiddenreason', row['snippet'])

    def test_query_pages_sort_keys_and_verify_contiguous_phrases_before_paging(self):
        with closing(self.store._connect(write=True)) as db:
            for key, text in [('a', '甲乙 乙丙'), ('b', '甲乙丙'), ('c', '甲乙丙')]:
                conv = workflow(text)
                conv.id = key
                self.store._put(db, key, '', 'workbuddy', key, 'local', '', '', '', conv, False)
        statements = []
        reader = self.store._connect()
        reader.set_trace_callback(statements.append)
        with patch.object(self.store, '_connect', return_value=reader):
            result = self.store.search('甲乙丙', offset=1, limit=1)
        self.assertEqual([r['key'] for r in result['results']], ['c'])
        self.assertFalse(result['more'])
        self.assertTrue(any(s.startswith('SELECT key,canonical ') for s in statements))
        self.assertFalse(any(s.startswith('SELECT *') and 'ORDER BY' in s for s in statements))

    def test_highlight_and_document_use_original_offsets_and_whole_words(self):
        prompt = 'redeployment ' + 'x ' * 200 + '🙂 ß Straße deploy发布'
        self.source.write(workflow(prompt), session_id='offset')
        self.update(include_thinking=True)
        row = self.store.search('deploy')['results'][0]
        self.assertIn('deploy发布', row['snippet'])
        self.assertEqual([row['snippet'][a:b] for a,b in row['highlights']], ['deploy'])
        doc = self.store.document(row['key'], query='STRASSE deploy Read hiddenreason')
        hits = doc['matches']
        self.assertNotIn('hiddenreason', json.dumps(doc))
        self.assertEqual([h['field'] for h in hits], ['text', 'text', 'name'])
        for h, word in zip(hits, ['Straße', 'deploy', 'Read']):
            block = doc['conversation']['turns'][h['turn']]['blocks'][h['block']]
            self.assertEqual(block[h['field']][h['start']:h['end']], word)
        self.assertEqual(self.store.document(row['key'], True, 'hiddenreason')['matches'][0]['field'], 'text')
        self.assertEqual(self.store.document(row['key'], query='fixture')['matches'][0]['field'], 'cwd')
        with self.assertRaises(ValueError):
            self.store.document(row['key'], query='a' * 257)

    def test_document_matches_are_bounded(self):
        self.source.write(workflow('中' * 10000), session_id='dense')
        self.update()
        row = self.store.search('中')['results'][0]
        doc = self.store.document(row['key'], query='中')
        self.assertTrue(doc['more_matches'])
        self.assertLessEqual(len(doc['matches']), 500)

    def test_long_identifier_does_not_make_one_character_search_quadratic(self):
        from relay.search import matcher, spans
        text = 'a' * 199950 + ' ready'
        found = list(spans(text, matcher(['a'])))
        self.assertEqual(found, [])

    def test_thinking_is_excluded_and_switch_really_purges_cached_content(self):
        self.update()
        self.assertEqual(self.store.search('hiddenreason',include_thinking=True)['results'],[])
        self.update(include_thinking=True)
        self.assertEqual(self.store.search('hiddenreason')['results'],[])
        hit=self.store.search('hiddenreason',include_thinking=True)['results'][0]
        self.assertNotIn('hiddenreason',json.dumps(self.store.document(hit['key'])))
        self.assertIn('hiddenreason',json.dumps(self.store.document(hit['key'],True)))
        shutil.move(self.source.root,self.root/'offline')
        self.update()
        self.assertEqual(self.store.search('hiddenreason',include_thinking=True)['results'],[])
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertNotIn('hiddenreason',db.execute('SELECT payload FROM docs').fetchone()[0])

    def test_incremental_deletion_offline_and_limits(self):
        self.update()
        result=self.update();self.assertEqual(result['unchanged'],1)
        self.source.write(workflow(),session_id='two')
        self.source.write(workflow(), session_id='three')
        result = self.update(max_documents=1)
        self.assertTrue(result['limited'])
        self.assertEqual(result['indexed'], 1)
        resumed = self.update(max_documents=1)
        self.assertEqual(resumed['indexed'], 1)
        self.assertEqual(resumed['unchanged'], 2)
        self.assertFalse(resumed['limited'])
        self.assertEqual(self.store.status()['documents'], 3)
        Path(next(r.path for r in self.source.discover() if r.id == 'three')).unlink()
        self.update()
        self.assertEqual(self.store.status()['documents'],2)
        shutil.move(self.source.root,self.root/'offline')
        self.update()
        self.assertTrue(all(r['offline'] for r in self.store.search()['results']))
        shutil.move(self.root/'offline',self.source.root)
        Path(next(r.path for r in self.source.discover() if r.id=='one')).unlink()
        self.update();self.assertEqual(self.store.status()['documents'],1)
        event=threading.Event();event.set()
        self.assertTrue(self.update(cancel=event)['canceled'])
        self.assertEqual(self.store.status()['documents'],1)

    def test_changed_record_reindexes_and_old_scope_is_not_a_local_entry(self):
        self.update();hit=self.store.search()['results'][0]
        self.assertTrue(self.store.document(hit['key'])['can_open'])
        row=next(self.source.discover());path=Path(row.path)
        path.write_text(path.read_text(encoding='utf-8').replace('ready','changedmarker'),encoding='utf-8')
        self.assertEqual(self.update()['indexed'],1)
        self.assertEqual(len(self.store.search('changedmarker')['results']),1)
        other=self.root/'new-home';other.mkdir()
        with patch.dict(os.environ,{'RELAY_WORKBUDDY_HOME':str(other)}):
            self.assertFalse(self.store.document(hit['key'])['can_open'])
            self.update()
            self.assertTrue(self.store.search()['results'][0]['offline'])

    def test_schema_unknown_preserved_backed_up_and_delete_journal(self):
        self.update()
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'delete')
            db.execute('PRAGMA user_version=99')
            db.commit()
        before=self.store.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'版本'):self.update()
        self.assertEqual(before,self.store.path.read_bytes())
        self.assertEqual(len(list(self.store.path.parent.glob('corpus-schema-99-*.sqlite3'))),1)
        with self.assertRaises(ValueError):self.store.search()

    def test_unreadable_subtree_never_deletes_existing_cache(self):
        self.update()
        def unreadable(root,onerror=None):
            onerror(PermissionError('fixture unreadable directory'))
            return iter(())
        with patch('relay.adapters.base.os.walk',side_effect=unreadable):
            result=self.update()
        self.assertFalse(result['ok']);self.assertEqual(self.store.status()['documents'],1)
        self.assertTrue(self.store.search()['results'][0]['offline'])

    def test_moved_index_prefers_current_device_before_deduplication(self):
        self.store.owner = 'previous'
        self.assertTrue(self.update()['ok'])
        old = self.store.search('portable')['results'][0]
        # Simulate a faster clock on the previous computer. Its row still
        # says online in SQLite, but that status belongs to its owner.
        with closing(self.store._connect(write=True)) as db, db:
            db.execute("UPDATE docs SET updated_ms=updated_ms+3600000 WHERE device='previous'")
        self.store.owner = 'current'
        self.assertTrue(self.store.search()['results'][0]['offline'])
        self.assertEqual(self.update()['indexed'], 1)
        self.assertEqual(self.store.status()['documents'], 2)
        for query in ('', 'portable', '发布流程'):
            page = self.store.search(query, source='workbuddy', limit=1)
            self.assertFalse(page['more'])
            hit, = page['results']
            self.assertFalse(hit['offline'])
            self.assertNotEqual(hit['key'], old['key'])
            self.assertTrue(self.store.document(hit['key'])['can_open'])
        evidence, = self.store.evidence()
        self.assertEqual(evidence['key'], hit['key'])
        self.assertFalse(evidence['offline'])
        self.assertTrue(self.store.document(old['key'])['offline'])
        self.store.owner = 'previous'
        self.assertEqual(self.store.search('portable')['results'][0]['key'], old['key'])
        self.assertFalse(self.store.evidence()[0]['offline'])

    def test_package_and_database_relocation_deduplicate_evidence(self):
        with patch.dict(registry._CACHE,{'workbuddy':self.source},clear=True):
            session_store.store_session('workbuddy','one',self.root/'storage')
        self.assertTrue(self.store.update(sources=['workbuddy'])['ok'])
        self.assertEqual(self.store.status()['documents'],2)
        self.assertEqual(len(self.store.search('发布')['results']),1)
        self.assertEqual(len(self.store.evidence()),1)
        other=self.root/'device-b';other.mkdir()
        shutil.copytree(self.root/'index',other/'index');shutil.copytree(self.root/'storage',other/'storage')
        with patch.object(device,'identity',return_value='different-device'),patch.dict(os.environ,{'RELAY_STORAGE_HOME':str(other/'storage')}):
            moved=corpus.Corpus(other)
            for doc in moved.evidence():self.assertFalse(doc['can_open'])
            with closing(sqlite3.connect(moved.path)) as db:
                key=db.execute("SELECT key FROM docs WHERE origin='local'").fetchone()[0]
                self.assertTrue(moved.document(key)['offline'])
            self.assertTrue(moved.update(sources=[],packages=True)['ok'])
            self.assertEqual(moved.status()['documents'],2)
            self.assertTrue(any(d['origin']=='package' for d in moved.evidence()))

    def test_shared_claude_sdk_sessions_do_not_multiply_evidence(self):
        root=self.root/'claude'
        agent=registry.get('claude',home=str(root))
        agent.write(workflow(),session_id=str(uuid.uuid4()))
        with patch.dict(os.environ,{'RELAY_CLAUDE_SDK_HOME':str(root)}):
            self.assertTrue(self.store.update(sources=['claude','claude_sdk'],packages=False)['ok'])
        self.assertEqual(self.store.status()['documents'],2)
        self.assertEqual(len(self.store.evidence()),1)

    def test_codex_title_index_changes_refresh_without_main_log_change(self):
        agent=registry.get('codex',clean=True);sid=str(uuid.uuid4())
        path=Path(agent.write(workflow(),session_id=sid))
        self.store.update(sources=['codex'],packages=False)
        before=path.read_bytes()
        Path(agent.index_path).write_text(json.dumps({'id':sid,'thread_name':'全新标题标记'})+'\n',encoding='utf-8')
        self.assertEqual(self.store.update(sources=['codex'],packages=False)['indexed'],1)
        self.assertEqual(len(self.store.search('标题标记')['results']),1)
        self.assertEqual(before,path.read_bytes())

    def test_codebuddy_reference_files_and_workspace_index_invalidate(self):
        from test_sources import CodeBuddyTests
        home=self.root/'codebuddy';home.mkdir()
        path=CodeBuddyTests().fixture(str(home))
        self.assertTrue(self.store.update(sources=['codebuddy'],packages=False)['ok'])
        message=next((path/'messages').glob('*.json'))
        message.write_text(message.read_text(encoding='utf-8').replace('fixture','referencechange'),encoding='utf-8')
        self.assertEqual(self.store.update(sources=['codebuddy'],packages=False)['indexed'],1)
        index=path.parent/'index.json';value=json.loads(index.read_text(encoding='utf-8'))
        value['conversations'][0]['title']='工作区标题标记';index.write_text(json.dumps(value),encoding='utf-8')
        self.assertEqual(self.store.update(sources=['codebuddy'],packages=False)['indexed'],1)

    def test_equal_size_rewrites_invalidate_index_even_with_unchanged_file_times(self):
        from test_grok import GrokTests
        from test_sources import CodeBuddyTests, log, write_log

        def fixture(agent):
            name = agent.name
            home = Path(agent.home)
            if name == 'dsh':
                return write_log(self.root / name, log()), b'answer'
            if name == 'codebuddy':
                folder = CodeBuddyTests().fixture(str(home))
                return folder / 'messages' / 't.json', b'output'
            if name == 'grok':
                return GrokTests().write_session(home) / 'chat_history.jsonl', b'ready'
            if name == 'gemini':
                path = home / 'project' / 'chats' / 'session-input.jsonl'
                rows = [{'sessionId': 's', 'projectHash': 'p'},
                        {'type': 'user', 'id': 'u', 'content': 'question'},
                        {'type': 'gemini', 'id': 'a', 'content': 'removedmarker'}]
                path.parent.mkdir(parents=True)
                path.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
                return path, b'removedmarker'
            if name == 'yuanbao':
                path = home / 'client.json'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({'source': 'yuanbao', 'id': 'fixture', 'messages': [
                    {'role': 'user', 'content': 'question', 'thinking': 'privatemarker'},
                    {'role': 'assistant', 'content': 'removedmarker'}]}), encoding='utf-8')
                return path, b'removedmarker'
            agent.write(workflow(result='removedmarker'), session_id=str(uuid.uuid4()))
            return Path(next(agent.discover()).path), b'removedmarker'

        for name in ('gemini', 'grok', 'codex', 'claude', 'claude_sdk', 'codebuddy', 'dsh', 'yuanbao'):
            with self.subTest(source=name):
                agent = registry.get(name, clean=True)
                path, token = fixture(agent)
                path.write_bytes(path.read_bytes().replace(token, b'removedmarker'))
                before = path.stat()
                store = corpus.Corpus(self.root / ('index-' + name))
                # Windows creation time can survive an in-place edit. Simulate the same
                # metadata on platforms where ctime changes with every rewrite.
                with patch.object(registry, 'get', return_value=agent), patch.object(corpus, '_stamp', return_value='same'):
                    self.assertEqual(store.update(sources=[name], packages=False)['indexed'], 1)
                    self.assertTrue(store.search('removedmarker')['results'])
                    self.assertFalse(store.search('privatemarker')['results'])
                    self.assertEqual(store.update(sources=[name], packages=False)['unchanged'], 1)
                    row, read = next(registry.session_readers(agent, indexing=True))
                    self.assertNotIn('dependency_digest', row.to_dict())
                    self.assertNotIn('file_stamp', row.to_dict())
                    path.write_bytes(path.read_bytes().replace(b'removedmarker', b'updatedmarker'))
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                    self.assertEqual(path.stat().st_size, before.st_size)
                    if name == 'codebuddy':
                        with self.assertRaises(ValueError):
                            read()
                    changed = store.update(sources=[name], packages=False)
                    self.assertEqual(changed['indexed'], 1, changed)
                    self.assertFalse(store.search('removedmarker')['results'])
                    self.assertTrue(store.search('updatedmarker')['results'])

    def test_partial_claude_session_tracks_content_only_in_the_readable_prefix(self):
        agent = registry.get('claude', clean=True)
        path = Path(agent.home) / 'fixture' / 'a.jsonl'
        path.parent.mkdir(parents=True)
        body = b'{"type":"user","message":{"content":"question"}}\n' \
               b'{"type":"assistant","message":{"content":"removedmarker"}}\n'
        path.write_bytes(body + b' ' * 30)
        with patch('relay.adapters.claude.MAX_SCAN_BYTES', len(body)), \
                patch.object(corpus, '_stamp', return_value='stable'):
            self.assertEqual(self.store.update(sources=['claude'], packages=False)['indexed'], 1)
            self.assertTrue(self.store.search('removedmarker')['results'][0]['partial'])
            path.write_bytes(body.replace(b'removedmarker', b'updatedmarker') + b' ' * 30)
            self.assertEqual(self.store.update(sources=['claude'], packages=False)['indexed'], 1)
            self.assertFalse(self.store.search('removedmarker')['results'])
            self.assertTrue(self.store.search('updatedmarker')['results'])

    def test_replaced_package_manifest_invalidates_unchanged_file_metadata(self):
        from relay import archive
        with patch.dict(registry._CACHE, {'workbuddy': self.source}, clear=True):
            path, manifest, files = session_store.collect_session('workbuddy', 'one', self.root / 'storage')
        with patch.object(corpus, '_stamp', return_value='same'):
            archive.write_package(path, manifest, files)
            self.assertEqual(self.store.update(sources=[])['indexed'], 1)
            self.assertTrue(self.store.search('portable')['results'])
            with patch.object(session_store.SessionPackage, 'read', side_effect=AssertionError('unneeded full read')):
                self.assertEqual(self.store.update(sources=[])['unchanged'], 1)
            path.unlink()
            files = {key: (data.replace(b'portable', b'upgraded'), mode) for key, (data, mode) in files.items()}
            archive.write_package(path, manifest, files)
            self.assertEqual(self.store.update(sources=[])['indexed'], 1)
            self.assertFalse(self.store.search('portable')['results'])
            self.assertTrue(self.store.search('upgraded')['results'])

    def test_dsh_new_unknown_generation_keeps_old_cache_offline(self):
        from test_sources import write_log, log
        home=self.root/'dsh';write_log(home,log())
        self.store.update(sources=['dsh'],packages=False)
        write_log(home,log(5),5)
        result=self.store.update(sources=['dsh'],packages=False)
        self.assertFalse(result['ok'])
        self.assertTrue(self.store.search()['results'][0]['offline'])

    def test_repeated_workflow_drafts_are_abstract_and_require_three_sessions(self):
        self.source.write(workflow(),session_id='two');self.update()
        self.assertEqual(extraction.extract(self.store)['candidates'],[])
        self.source.write(workflow(),session_id='three');self.update()
        with patch.object(registry,'get',side_effect=AssertionError('extraction must only read the cache')):
            result=extraction.extract(self.store)
        self.assertEqual(len(result['candidates']),1)
        draft=result['candidates'][0]
        self.assertEqual(draft['evidence_count'],3);self.assertFalse(draft['selected'])
        self.assertNotIn('SECRET_TOKEN',draft['markdown']);self.assertNotIn('/private',draft['markdown'])
        english=extraction.extract(self.store,lang='en')
        self.assertIn('Workflow draft awaiting review',english['candidates'][0]['markdown'])
        self.assertNotRegex(english['candidates'][0]['markdown']+english['score_note']+english['candidates'][0]['description'],r'[\u4e00-\u9fff]')
        self.assertRegex(result['score_note'],r'[\u4e00-\u9fff]')
        self.assertNotIn('rm dangerous',draft['markdown'])
        self.assertEqual(draft['outcomes']['nonempty'],6)
        self.source.write(workflow(),session_id='four');self.update()
        bounded=extraction.extract(self.store,max_documents=3)
        self.assertTrue(bounded['limited']);self.assertEqual(bounded['candidates'][0]['evidence_count'],3)
        with self.assertRaises(ValueError):extraction.export_draft(draft['markdown'],str(self.root))
        path=extraction.export_draft(draft['markdown'],str(self.root),True)['path']
        before=Path(path).read_bytes()
        with self.assertRaises(FileExistsError):extraction.export_draft(draft['markdown'],str(self.root),True)
        self.assertEqual(Path(path).read_bytes(),before)

    def test_noise_failure_empty_unknown_readonly_and_partial(self):
        # Same generic tools with unrelated requests are not sufficient.
        self.source.write(workflow('绘制科学图表'),session_id='two')
        self.source.write(workflow('检查数据库连接'),session_id='three');self.update()
        self.assertEqual(extraction.extract(self.store)['candidates'],[])
        for sid in ('one','two','three'):
            path=next(r.path for r in self.source.discover() if r.id==sid);Path(path).unlink()
            self.source.write(workflow(error=True),session_id=sid)
        self.update();self.assertEqual(extraction.extract(self.store)['candidates'],[])
        # Read-only workflows and empty tool returns still yield cautious drafts.
        for sid in ('one','two','three'):
            Path(next(r.path for r in self.source.discover() if r.id==sid)).unlink()
            conv=workflow(result='');conv.turns[3].blocks[0].name='Grep'
            self.source.write(conv,session_id=sid)
        self.update();draft=extraction.extract(self.store)['candidates'][0]
        self.assertEqual(draft['outcomes']['empty'],6)
        event=threading.Event();event.set()
        self.assertTrue(extraction.extract(self.store,cancel=event)['canceled'])
        self.assertEqual(extraction.extract(self.store,cancel=event)['candidates'],[])
        self.assertTrue(extraction.extract(self.store,max_documents=2)['limited'])
        with patch.object(corpus,'MAX_TEXT',5):self.update(include_thinking=True)
        self.assertEqual(extraction.extract(self.store)['candidates'],[])

    def test_export_frontmatter_and_paths_are_validated_before_writing(self):
        for md in ('no header','---\nname: ../bad\ndescription: x\n---\nbody',
                   '---\nname: con\ndescription: x\n---\nbody',
                   '---\nname: safe\ndescription: \"\"\n---\nbody',
                   '---\nname: safe\nname: twice\ndescription: x\n---\nbody'):
            with self.assertRaises(ValueError):extraction.export_draft(md,str(self.root),True)
        self.assertFalse((self.root/'safe').exists())
        path=extraction.export_draft('---\nname: null\ndescription: true\n---\nbody',str(self.root),True)['path']
        self.assertIn('name: "null"',Path(path).read_text(encoding='utf-8'))
        self.assertIn('description: "true"',Path(path).read_text(encoding='utf-8'))

    def test_job_results_remain_available_by_id_after_another_job_starts(self):
        manager = Jobs()
        self.addCleanup(manager.close)
        previous = manager.start('backup-export', lambda *_: {'processed': 3})
        manager.thread.join(2)
        current = manager.start('index', lambda *_: {'indexed': 1})
        self.assertEqual(manager.status()['id'], current['id'])
        self.assertEqual(manager.status(previous['id'])['result'], {'processed': 3})
        with self.assertRaises(ValueError):
            manager.cancel(previous['id'])

    def test_job_cancel_and_close_leave_no_writer(self):
        manager=Jobs();entered=threading.Event()
        def work(progress,cancel):
            entered.set();cancel.wait(3)
            return dict(ok=True,canceled=cancel.is_set())
        job=manager.start('fixture',work);self.assertTrue(entered.wait(2))
        with self.assertRaises(ValueError):manager.start('another',work)
        with self.assertRaises(ValueError):manager.cancel('outdated')
        manager.cancel(job['id']);manager.close()
        self.assertFalse(manager.thread.is_alive());self.assertEqual(manager.status()['status'],'canceled')
