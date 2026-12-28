"""Acceptance tests for the reported defects. Synthetic data only."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import importlib.util

import index_store
import memory
import minilm

DAY = 86400000
T0 = 1796000000000


def dsh_log(root, ident, text, when=T0, title='合成会话'):
    folder = Path(root)/'demo'/ident
    folder.mkdir(parents=True, exist_ok=True)
    events = [
        dict(type='session', id=ident, cwd='E:/项目'),
        dict(type='session/title', data=dict(title=title)),
        dict(type='user/message', seq=1, time=when, data=dict(
            source=dict(kind='user'), content=[dict(type='text', text=text)])),
    ]
    (folder/'session.jsonl').write_text(''.join(json.dumps(e, ensure_ascii=False)+'\n' for e in events), encoding='utf-8')


class Core(unittest.TestCase):
    host = 'dsh'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': str(self.home/'store'), 'AGENT_MEMORY_USER_DIR': str(self.home/'user'),
                                      'AGENT_MEMORY_ZCODE_DB': str(self.home/'absent.sqlite'), 'AGENT_MEMORY_MODEL_DIR': str(self.home/'absent-model'),
                                      'AGENT_MEMORY_CHATGPT_EXPORTS': str(self.home/'absent-exports'), 'AGENT_MEMORY_HOST': self.host})
        env.start()
        self.addCleanup(env.stop)
        (self.home/'user').mkdir()
        self.root = self.home/'user/.dsh/sessions'
        self.db = memory.connect(self.home/'store/history-v1.sqlite')
        self.addCleanup(self.db.close)

    def test_connect_uses_normal_synchronous_mode(self):
        with closing(index_store.connect(self.home/'normal-sync.sqlite')) as db:
            self.assertEqual(db.execute('PRAGMA synchronous').fetchone()[0], 1)

    def op(self, op, **args):
        return memory.dispatch(dict(op=op, **args), self.db, self.root)

    def seed(self, path, sid, text, cwd='E:/项目', title='会话', when=T0, role='user'):
        memory.store_external(self.db, path, 'v1', sid, cwd, title, when, [('1', role, text, when)])
        return self.db.execute("SELECT ref FROM messages WHERE path=? AND role!='metadata'", (path,)).fetchone()[0]

    def folder(self, name='导出 目录'):
        folder = self.home/name
        folder.mkdir(parents=True, exist_ok=True)
        return folder


class SearchWorkerStartup(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('numpy'),'没有可用的 NumPy')
    def test_first_numpy_using_request_gets_a_reply_without_another_stdin_write(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            store=home/'store/history-v1.sqlite'
            model=home/'model'
            model.mkdir()
            (model/'model_quantized.onnx').write_bytes(b'invalid model fixture')
            env={**os.environ,'AGENT_MEMORY_DIR':str(store.parent),'AGENT_MEMORY_MODEL_DIR':str(model),
                 'AGENT_MEMORY_USER_DIR':str(home/'user'),'AGENT_MEMORY_ZCODE_DB':str(home/'no-zcode.sqlite'),
                 'AGENT_MEMORY_CHATGPT_EXPORTS':str(home/'no-exports'),'AGENT_MEMORY_INDEX_DAYS':'0',
                 'AGENT_MEMORY_HOST':'dsh','DSH_HOME':str(home/'.dsh')}
            with patch.dict(os.environ,env,clear=True),closing(memory.connect(store)) as db:
                path='codex://worker'
                memory.store_external(db,path,'fixture','codex:worker','E:/fixture','worker title',
                                      T0,[('r1','user','numpy startup probe',T0)])
                minilm.schema(db)
                with db:
                    db.execute("INSERT INTO index_meta(key,value) VALUES('vector_model',?)",
                               (minilm.FILES[minilm.MODEL],))
                    db.execute('INSERT INTO full_sources VALUES(?,?,?)',(path,'fixture',1))
                    db.execute('INSERT INTO full_vectors VALUES(?,?,?)',(1,'probe quote',bytes(384*4)))
                    db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)',
                               (path,0,'r1','user',1,0,1))
            process=subprocess.Popen([sys.executable,str(Path(memory.__file__).resolve()),'--search-worker'],
                cwd=Path(memory.__file__).parent,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,text=True,encoding='utf-8')
            try:
                process.stdin.write(json.dumps({'id':1,'args':{'op':'segments','session':'codex:worker',
                    'query':'trigger numpy'}})+'\n')
                process.stdin.flush()
                reply=[]
                reader=threading.Thread(target=lambda:reply.append(process.stdout.readline()),daemon=True)
                reader.start()
                reader.join(10)
                self.assertFalse(reader.is_alive(),'search-worker did not answer within 10 seconds')
                packet=json.loads(reply[0])
                self.assertEqual(packet['id'],1)
                self.assertEqual(packet['result']['total'],1)
            finally:
                process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
                for stream in (process.stdin,process.stdout,process.stderr):
                    if stream:stream.close()

    def test_status_request_leaves_numpy_unloaded(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            store=home/'store/history-v1.sqlite'
            profile=home/'profile'
            profile.mkdir()
            env={**os.environ,'AGENT_MEMORY_DIR':str(store.parent),'AGENT_MEMORY_MODEL_DIR':str(home/'absent-model'),
                 'HOME':str(profile),'USERPROFILE':str(profile),'LOCALAPPDATA':str(home/'local'),
                 'AGENT_MEMORY_USER_DIR':str(profile/'user'),'AGENT_MEMORY_ZCODE_DB':str(home/'no-zcode.sqlite'),
                 'AGENT_MEMORY_CHATGPT_EXPORTS':str(home/'no-exports'),'AGENT_MEMORY_INDEX_DAYS':'0',
                 'AGENT_MEMORY_HOST':'dsh','DSH_HOME':str(home/'.dsh')}
            probe=(
                'import sys,memory\n'
                'original=memory.dispatch\n'
                'def inspect(args,db,root,**kwargs):\n'
                ' result=original(args,db,root,**kwargs)\n'
                ' if args.get("op")=="status": result["numpy_loaded"]="numpy" in sys.modules\n'
                ' return result\n'
                'memory.dispatch=inspect\n'
                'memory._worker_main(sys.argv[1],sys.argv[2])\n')
            process=subprocess.Popen([sys.executable,'-B','-X','utf8','-c',probe,str(store),str(home/'sessions')],
                cwd=Path(memory.__file__).parent,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,text=True,encoding='utf-8')
            try:
                process.stdin.write(json.dumps({'id':1,'args':{'op':'status'}})+'\n')
                process.stdin.flush()
                reply=[]
                reader=threading.Thread(target=lambda:reply.append(process.stdout.readline()),daemon=True)
                reader.start()
                reader.join(10)
                self.assertFalse(reader.is_alive(),'status did not answer within 10 seconds')
                self.assertFalse(json.loads(reply[0])['result']['numpy_loaded'])
            finally:
                process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
                for stream in (process.stdin,process.stdout,process.stderr):
                    if stream:stream.close()


class DshHomeSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = self.root/'profile'
        self.profile.mkdir()
        self.default_sessions = self.profile/'.dsh/sessions'
        dsh_log(self.default_sessions, 'default', 'DSH_DEFAULT_HOME')
        self.plugin_home = self.root/'plugin-home'
        dsh_log(self.plugin_home/'sessions', 'decoy', 'DSH_PLUGIN_HOME')

    def _env(self, host, dsh_home, store):
        return {**os.environ, 'HOME':str(self.profile), 'USERPROFILE':str(self.profile),
                'LOCALAPPDATA':str(self.root/'local'), 'AGENT_MEMORY_HOST':host,
                'AGENT_MEMORY_DIR':str(store), 'AGENT_MEMORY_USER_DIR':str(self.profile/'user'),
                'AGENT_MEMORY_MODEL_DIR':str(self.root/'model'),
                'AGENT_MEMORY_ZCODE_DB':str(self.root/'no-zcode.sqlite'),
                'AGENT_MEMORY_CHATGPT_EXPORTS':str(self.root/'no-exports'),
                'AGENT_MEMORY_INDEX_DAYS':'0', 'DSH_HOME':str(dsh_home)}

    def _run(self, env, packet):
        completed = subprocess.run([sys.executable, str(Path(memory.__file__).resolve())],
            input=json.dumps(packet, ensure_ascii=False), cwd=Path(memory.__file__).parent, env=env,
            capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertNotIn('error', result, result)
        return result

    def _paths(self, store):
        with closing(index_store.connect(store/'history-v1.sqlite')) as db:
            return {row[0] for row in db.execute("SELECT path FROM sources WHERE path NOT LIKE '%://%'")}

    def test_bohrium_uses_process_home_only_after_dsh_source_is_enabled(self):
        store = self.root/'bohrium-store'
        env = self._env('bohrium', self.plugin_home, store)
        self._run(env, {'op':'index'})
        self.assertEqual(self._paths(store), set())

        self._run(env, {'op':'set_source', 'source':'dsh', 'enabled':True})
        self._run(env, {'op':'index'})
        paths = self._paths(store)
        self.assertIn(str(self.default_sessions/'demo'/'default'/'session.jsonl'), paths)
        self.assertNotIn(str(self.plugin_home/'sessions'/'demo'/'decoy'/'session.jsonl'), paths)

    def test_dsh_custom_home_without_sessions_does_not_fall_back(self):
        store = self.root/'dsh-store'
        custom = self.root/'custom-dsh'
        custom.mkdir()
        self._run(self._env('dsh', custom, store), {'op':'index'})
        self.assertEqual(self._paths(store), set())


class IndexState(Core):
    def test_empty_index_and_registered_folder_are_not_reported_as_no_result(self):
        self.assertEqual(self.op('pair_search', query='QX7731')['status'], 'not_built')
        folder = self.folder()
        (folder/'one.md').write_text('# 光栅记录\n唯一标识 QX7731 的原话。', encoding='utf-8')
        source = self.op('register_archive', name='测试端', folder=str(folder))['source']
        waiting = self.op('pair_search', query='QX7731')
        self.assertEqual((waiting['status'], waiting['total']), ('not_built', 0))
        self.assertIn('测试端', [p['label'] for p in waiting['index']['pending']])
        before = waiting['index']['revision']
        self.op('sync', kind='register', folders=[str(folder)])
        found = self.op('pair_search', query='QX7731')
        self.assertEqual((found['status'], found['total']), ('choose', 1))
        self.assertGreater(found['index']['revision'], before)
        self.assertTrue(found['index']['last_success'])
        hit = found['candidates'][0]['hit']
        self.assertIn('QX7731', self.op('evidence', session=found['candidates'][0]['session'], reference=hit['reference'])['text'])
        # Only this folder was read so far. The rest of the index is still unknown.
        self.assertEqual(self.op('pair_search', query='查无此词甲乙', framework=source)['status'], 'no_matches')
        self.assertEqual(self.op('pair_search', query='查无此词甲乙')['status'], 'partial')
        self.op('manual_refresh')
        self.assertEqual(self.op('pair_search', query='查无此词甲乙')['status'], 'no_matches')

    def test_running_scan_is_visible_and_stale_marker_is_ignored(self):
        entered, release = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            entered.set()
            release.wait(10)
            return {}
        outcome = []

        def work():
            with closing(memory.connect(self.home/'store/history-v1.sqlite')) as db:
                outcome.append(memory.dispatch({'op': 'manual_refresh'}, db, self.root))
        with patch.object(memory, 'refresh', side_effect=slow):
            thread = threading.Thread(target=work)
            thread.start()
            try:
                self.assertTrue(entered.wait(10))
                state = self.op('pair_search', query='任意词语')
                self.assertEqual((state['status'], state['index']['running']['kind']), ('updating', 'manual'))
                self.assertTrue(self.op('manual_refresh').get('busy'))
            finally:
                release.set()
                thread.join(20)
        self.assertFalse(outcome[0].get('busy'))
        self.assertIsNone(self.op('status')['index']['running'])
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO index_meta VALUES('run',?)", (json.dumps({'kind': 'manual', 'phase': 'scan', 'started': 1}),))
        self.assertIsNone(self.op('status')['index']['running'])

    def test_failed_source_is_partial_and_keeps_last_success(self):
        folder = self.folder()
        (folder/'one.md').write_text('保留内容 KEEP001', encoding='utf-8')
        self.op('register_archive', name='测试端', folder=str(folder))
        self.op('manual_refresh')
        good = self.op('status')['index']['last_success']
        folder.rename(self.home/'掉线')
        self.op('manual_refresh')
        state = self.op('pair_search', query='查无此词甲乙')
        self.assertEqual(state['status'], 'partial')
        failed = [f for f in state['index']['failed'] if f['label'] == '测试端']
        self.assertEqual(len(failed), 1)
        self.assertGreaterEqual(failed[0]['last_success'], good-5000)
        self.assertEqual(self.op('pair_search', query='KEEP001')['status'], 'choose')


class ArchiveOwnership(Core):
    def register(self, folder, name='测试端'):
        return self.op('register_archive', name=name, folder=str(folder))['source']

    def total(self, query):
        return self.op('pair_search', query=query)['total']

    def test_deleted_file_disappears_everywhere(self):
        folder = self.folder()
        (folder/'gone.md').write_text('# 即将删除\n决定采用 GONE77 方案。', encoding='utf-8')
        (folder/'kept.md').write_text('# 保留\n决定采用 KEPT88 方案。', encoding='utf-8')
        self.register(folder)
        self.op('manual_refresh')
        found = self.op('search', chat='reader', query='GONE77')
        sid = found['candidates'][0]['session']
        other = self.op('pair_search', query='KEPT88')['candidates'][0]['session']
        ref = found['candidates'][0]['hit']['reference']
        path = self.db.execute('SELECT path FROM sources WHERE sid=?', (sid,)).fetchone()[0]
        minilm.schema(self.db)
        with self.db:
            vid = self.db.execute("INSERT INTO full_vectors(quote,vector) VALUES('决定采用 GONE77 方案。',?)", (b'\0'*1536,)).lastrowid
            self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, 0, ref, 'document', 1, 0, vid))
            self.db.execute('INSERT INTO full_sources SELECT path,stamp,1 FROM sources WHERE path=?', (path,))
        (folder/'gone.md').unlink()
        self.op('manual_refresh')
        self.assertEqual((self.total('GONE77'), self.total('KEPT88')), (0, 1))
        missing = self.op('evidence', session=sid, reference=ref)
        self.assertEqual((missing['missing'], missing['reason']), (True, 'session_removed'))
        with self.assertRaises(ValueError):
            self.op('select', chat='reader', number=1)
        with self.assertRaises(ValueError):
            self.op('pair_compare', a=sid, b=other)
        # No plain text of the deleted file may stay behind, even without a model.
        for table, column in (('full_passages', 'path'), ('full_sources', 'path'), ('archive_files', 'key')):
            self.assertEqual(self.db.execute(f'SELECT count(*) FROM {table} WHERE {column}=?', (path,)).fetchone()[0], 0, table)
        self.assertEqual(self.db.execute("SELECT count(*) FROM full_vectors WHERE quote LIKE '%GONE77%'").fetchone()[0], 0)
        for day in self.op('reports')['days']:
            self.assertNotIn('GONE77', json.dumps(self.op('report', day=day['day']), ensure_ascii=False))
        self.assertFalse([h for h in self.op('vectors', query='GONE77 方案')['hits'] if 'GONE77' in h['quote']])

    def test_quick_folder_sync_never_leaves_a_live_looking_daily_quote(self):
        folder = self.folder()
        (folder/'gone.md').write_text('决定采用 GONE77 方案。', encoding='utf-8')
        self.register(folder)
        self.op('manual_refresh')
        (folder/'gone.md').unlink()
        self.op('sync', kind='register', folders=[str(folder)])
        for day in self.op('reports')['days']:
            for project in self.op('report', day=day['day'])['reports']:
                for finding in project['findings']:
                    if 'GONE77' in finding['quote']:
                        self.assertTrue(finding.get('snapshot'), finding)
        self.assertFalse([h for h in self.op('vectors', query='GONE77 方案')['hits'] if 'GONE77' in h['quote'] and not h.get('snapshot')])

    def test_offline_folder_keeps_data_and_reconnects_without_duplicates(self):
        folder = self.folder()
        for name in ('甲', '乙'):
            (folder/(name+'.md')).write_text(f'离线保留 HOLD{name}', encoding='utf-8')
        source = self.register(folder)
        self.op('manual_refresh')
        ids = {r[0] for r in self.db.execute('SELECT id FROM messages')}
        away = self.home/'拔出的盘'
        folder.rename(away)
        self.assertIn('失败', self.op('index')[source])
        self.assertEqual((self.total('HOLD甲'), self.total('HOLD乙')), (1, 1))
        away.rename(folder)
        (folder/'乙.md').unlink()
        self.op('manual_refresh')
        self.assertEqual((self.total('HOLD甲'), self.total('HOLD乙')), (1, 0))
        self.assertTrue({r[0] for r in self.db.execute('SELECT id FROM messages')} < ids)

    def test_overlapping_folders_share_ownership(self):
        outer, inner = self.folder('归档'), self.folder('归档/子目录')
        (inner/'shared.md').write_text('重叠归属 SHARE55', encoding='utf-8')
        self.register(outer)
        self.register(inner)
        self.op('manual_refresh')
        self.assertEqual(self.total('SHARE55'), 1)
        key = self.db.execute("SELECT path FROM catalog_v5 WHERE framework LIKE 'local-%'").fetchone()[0]
        self.assertEqual(self.db.execute('SELECT count(*) FROM archive_files WHERE key=?', (key,)).fetchone()[0], 2)
        (inner/'shared.md').unlink()
        # Only one of the two owners has confirmed the removal.
        self.op('sync', kind='register', folders=[str(inner)])
        self.assertEqual(self.total('SHARE55'), 1)
        self.op('sync', kind='register', folders=[str(outer)])
        self.assertEqual(self.total('SHARE55'), 0)

    def test_unreadable_subfolder_blocks_cleanup(self):
        folder = self.folder()
        for part, mark in (('可读', 'PERM01'), ('拒绝', 'PERM02')):
            (folder/part).mkdir()
            (folder/part/'a.md').write_text('权限测试 '+mark, encoding='utf-8')
        source = self.register(folder)
        self.op('manual_refresh')
        (folder/'可读/a.md').unlink()
        real = os.scandir

        def denied(path='.'):
            if str(path).rstrip('\\/').endswith('拒绝'):
                raise PermissionError(13, 'denied', str(path))
            return real(path)
        with patch('os.scandir', denied):
            self.assertIn('失败', self.op('index')[source])
        self.assertEqual((self.total('PERM01'), self.total('PERM02')), (1, 1))
        self.op('index')
        self.assertEqual((self.total('PERM01'), self.total('PERM02')), (0, 1))

    def test_file_being_written_keeps_previous_text(self):
        folder = self.folder()
        file = folder/'写入中.md'
        file.write_text('稳定版本 STABLE9', encoding='utf-8')
        source = self.register(folder)
        self.op('manual_refresh')
        file.write_bytes('稳定版本 STABLE9 追加一半的汉'.encode()[:-1])
        self.assertIn('失败', self.op('index')[source])
        self.assertEqual(self.total('STABLE9'), 1)
        file.write_bytes(b'')
        self.op('index')
        self.assertEqual(self.total('STABLE9'), 1)
        self.op('index')
        self.assertEqual(self.total('STABLE9'), 0)
        file.write_text('写完了 DONE10', encoding='utf-8')
        self.op('index')
        self.assertEqual(self.total('DONE10'), 1)

    def test_unregister_removes_only_unclaimed_documents(self):
        outer, inner = self.folder('归档'), self.folder('归档/子目录')
        (outer/'o.md').write_text('外层 OUTER1', encoding='utf-8')
        (inner/'i.md').write_text('内层 INNER1', encoding='utf-8')
        self.register(outer)
        self.register(inner)
        self.op('manual_refresh')
        self.op('unregister_archive', folder=str(outer))
        self.assertEqual((self.total('OUTER1'), self.total('INNER1')), (0, 1))


def unit(score):
    import numpy as np
    vector = np.zeros(384, '<f4')
    vector[0], vector[1] = score, (1-score*score)**.5
    return vector


class ScopeBeforeLimits(Core):
    """Fixed vectors check the selection logic only; the real model is measured elsewhere."""

    def setUp(self):
        super().setUp()
        minilm.schema(self.db)
        self.home.joinpath('model_quantized.onnx').write_bytes(b'placeholder')
        import numpy as np
        query = np.zeros((1, 384), '<f4')
        query[0, 0] = 1
        for item in (patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(self.home)}), patch.object(minilm, 'embed', lambda texts: query)):
            item.start()
            self.addCleanup(item.stop)

    def vector(self, framework, ident, score, text, cwd='E:/项目', when=T0):
        path, sid = framework+'://'+ident, framework+':'+ident
        ref = self.seed(path, sid, text, cwd=cwd, when=when)
        with self.db:
            vid = self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', (text, unit(score).tobytes())).lastrowid
            self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, 0, ref, 'user', 1, 0, vid))
            self.db.execute('INSERT INTO full_sources VALUES(?,?,?)', (path, 'v1', 1))
        return sid

    def first(self, **args):
        return self.op('pair_search', query='zebra crossing', **args)

    def check(self, result, sid, quote):
        self.assertEqual(result['candidates'][0]['session'], sid)
        hit = result['candidates'][0]['semantic']
        evidence = self.op('evidence', session=sid, reference=hit['reference'], offset=hit['offset'], quote=hit['quote'])
        self.assertEqual((evidence['text'], evidence['position']['state']), (quote, 'exact'))

    def test_source_filter_is_applied_before_floor_and_top_60(self):
        target = self.vector('bohrium', 'target', .85, '玻尔目标原句')
        have = 0
        for noise in (0, 60, 100):
            for have in range(have, noise):
                self.vector('codex', str(have), .90, f'干扰句 {have}')
            have = noise
            with self.subTest(noise=noise):
                self.assertEqual(self.db.execute("SELECT count(*) FROM sources WHERE path LIKE 'codex://%'").fetchone()[0], noise)
                self.check(self.first(framework='bohrium'), target, '玻尔目标原句')
                self.check(self.first(scope={'frameworks': ['bohrium']}), target, '玻尔目标原句')

    def test_out_of_scope_score_does_not_raise_the_floor(self):
        target = self.vector('bohrium', 'target', .50, '较低相似度的目标')
        self.vector('codex', 'loud', .99, '高分干扰')
        self.check(self.first(framework='bohrium'), target, '较低相似度的目标')

    def test_project_time_and_current_session_are_also_applied_first(self):
        target = self.vector('kimi', 'target', .60, '甲项目目标', cwd='E:/课题甲/成图', when=T0)
        for i in range(70):
            self.vector('kimi', f'same-name-{i}', .95, f'同名项目干扰 {i}', cwd='F:/别人/成图', when=T0+DAY)
        group = index_store.group_id(None, 'E:/课题甲/成图', target, None)
        self.check(self.first(scope={'groups': [group]}), target, '甲项目目标')
        self.check(self.first(scope={'cwd': ['E:\\课题甲\\成图\\']}), target, '甲项目目标')
        self.check(self.first(scope={'until': T0+1000}), target, '甲项目目标')
        self.check(self.first(scope={'exclude': [f'kimi:same-name-{i}' for i in range(70)]}), target, '甲项目目标')
        with self.assertRaises(ValueError):
            self.first(scope={'unknown': 1})


class ReceiverIdentity(Core):
    def test_same_id_in_two_hosts(self):
        self.seed('bohrium://same', 'bohrium:same', '蓝鲸观测方案 玻尔')
        self.seed('C:/logs/session.v4.jsonl', 'same', '蓝鲸观测方案 本地')
        found = {host: [c['session'] for c in self.op('search', chat='same', host=host, query='蓝鲸')['candidates']] for host in ('bohrium', 'dsh')}
        self.assertEqual(found, {'bohrium': ['same'], 'dsh': ['bohrium:same']})

    def test_receivers_with_equal_ids_do_not_share_state(self):
        self.seed('kimi://a', 'kimi:a', '红松 方案')
        self.seed('kimi://b', 'kimi:b', '白桦 方案')
        self.op('search', chat='same', host='bohrium', query='红松')
        self.op('search', chat='same', host='dsh', query='白桦')
        self.assertEqual(self.op('select', chat='same', host='bohrium', number=1)['session'], 'kimi:a')
        self.assertEqual(self.op('select', chat='same', host='dsh', number=1)['session'], 'kimi:b')

    def test_two_windows_alternate(self):
        for name, word in (('a', '红松'), ('b', '红松'), ('c', '白桦'), ('d', '白桦')):
            self.seed('kimi://'+name, 'kimi:'+name, word+' 方案说明 '+name)
        self.op('search', chat='win1', query='红松')
        self.op('search', chat='win2', query='白桦')
        self.assertEqual({self.op('select', chat='win1', number=n)['session'] for n in (1, 2)}, {'kimi:a', 'kimi:b'})
        self.op('compare_choices', chat='win1', first=1, second=2)
        self.op('compare_choices', chat='win2', first=1, second=2)
        one, two = self.op('latest_pair', chat='win1'), self.op('latest_pair', chat='win2')
        self.assertEqual(({one['a'], one['b']}, {two['a'], two['b']}), ({'kimi:a', 'kimi:b'}, {'kimi:c', 'kimi:d'}))
        self.assertEqual(self.op('latest_pair')['chat'], 'win2')
        self.assertEqual(self.op('latest_pair', chat='win3'), {})

    def test_late_answer_does_not_replace_a_newer_one(self):
        self.seed('kimi://old', 'kimi:old', '旧请求 红松')
        self.seed('kimi://new', 'kimi:new', '新请求 白桦')
        self.op('search', chat='win', seq=2, query='白桦')
        self.op('search', chat='win', seq=1, query='红松')
        self.assertEqual(self.op('select', chat='win', number=1)['session'], 'kimi:new')


class EvidencePosition(Core):
    def test_exact_moved_changed_and_removed(self):
        text = '🙂开头。'+'重复短语。'*3+'唯一句子🚀在这里。'+'尾部'*4000+'重复短语。'
        ref = self.seed('kimi://long', 'kimi:long', text)
        second = text.index('重复短语。', text.index('重复短语。')+1)
        last = text.rindex('重复短语。')
        for state, offset, quote, expected in (('exact', second, '重复短语。', second), ('exact', last, '重复短语。', last),
                                               ('moved', 0, '唯一句子🚀在这里。', text.index('唯一句子')),
                                               ('changed', 0, '重复短语。', None), ('changed', 3, '从未出现', None)):
            with self.subTest(state=state, offset=offset):
                got = self.op('evidence', session='kimi:long', reference=ref, offset=offset, quote=quote)['position']
                self.assertEqual(got['state'], state)
                if expected is not None:
                    self.assertEqual((got['offset'], got['length']), (expected, len(quote)))
                    self.assertEqual(text[got['offset']:got['offset']+got['length']], quote)
        self.assertEqual(self.op('evidence', session='kimi:long', reference=ref)['position']['state'], 'whole')
        self.seed('kimi://long', 'kimi:long', '改写后的内容')
        self.assertEqual(self.op('evidence', session='kimi:long', reference=ref, offset=0, quote='🙂')['reason'], 'message_changed')

    def test_title_and_folder_hits_have_no_fake_reference(self):
        self.seed('kimi://meta', 'kimi:meta', '正文与查询无关', title='蓝铜光谱 归档', cwd='E:/特殊目录QZ')
        for query, field in (('蓝铜光谱', 'title'), ('特殊目录QZ', 'cwd')):
            hit = self.op('pair_search', query=query)['candidates'][0]['hit']
            self.assertEqual((hit['field'], hit['reference']), (field, ''))
            located = self.op('locations', session='kimi:meta', query=query)['hits'][0]
            self.assertEqual(located['field'], field)
            self.assertFalse(located.get('reference'))


FAKE = ['sk-FAKEfakeFAKEfake1234567890abcd', 'ghp_FAKEfake0123456789FAKEfake0123456789', 'AKIAFAKEFAKE12345678',
        'hunter2-FakePassw0rd', 'eyJhbGciOiJIUzI1NiJ9.eyJmYWtlIjoxfQ.c2lnbmF0dXJlLWZha2U']
COMMANDS = ['curl -H "Authorization: Bearer '+FAKE[0]+'" https://api.example.com/v1/data',
            'git clone https://user:'+FAKE[1]+'@example.com/repo.git', 'export AWS_ACCESS_KEY_ID='+FAKE[2]+' && python upload.py',
            'mysql --password '+FAKE[3]+' -e "select 1"', '$env:TOKEN = "'+FAKE[4]+'"; npm publish']


class SecretsNeverPersist(Core):
    def test_operations_store_a_redacted_summary(self):
        import native_sources
        operations = [native_sources.tool_operation('Bash', {'command': c}, T0, False) for c in COMMANDS]
        operations.append(native_sources.tool_operation('Write', {'file_path': 'E:/项目/figure.svg'}, T0, False))
        memory.store_external(self.db, 'codex://k', 'v1', 'codex:k', 'E:/项目', '密钥测试', T0, [('1', 'user', '普通内容', T0)], operations)
        shown = self.op('operations', session='codex:k')['operations']
        self.assertEqual(shown[0]['target'], 'E:/项目/figure.svg')
        self.assertTrue(any('curl' in o['target'] for o in shown))
        self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        blob = b''.join(p.read_bytes() for p in (self.home/'store').rglob('*') if p.is_file())+json.dumps(shown, ensure_ascii=False).encode()
        for secret in FAKE:
            self.assertNotIn(secret.encode(), blob)

    def test_upgrade_redacts_rows_written_by_0_9(self):
        path = self.home/'old/history-v1.sqlite'
        with closing(memory.connect(path)) as db:
            memory.store_external(db, 'codex://k', 'v1', 'codex:k', 'E:/项目', '旧库', T0, [('1', 'user', '普通内容', T0)])
        with closing(sqlite3.connect(path)) as raw, raw:
            raw.execute("INSERT INTO operations VALUES('codex://k',0,'Bash',?,?,0)", (COMMANDS[0], T0))
            raw.execute('DROP TABLE index_meta')
        with closing(memory.connect(path)) as db:
            self.assertIn('curl', db.execute('SELECT target FROM operations').fetchone()[0])
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertNotIn(FAKE[0].encode(), b''.join(p.read_bytes() for p in path.parent.iterdir()))

    def test_masked_handoff_quote_opens_the_original_span(self):
        text = '导出 SVG 时密钥用 '+FAKE[0]+'。'
        memory.store_external(self.db, 'kimi://masked', 'v1', 'kimi:masked', 'E:/项目', '格式', T0,
                              [('1', 'user', text, T0)])
        result = self.op('handoff', query='最后要交什么格式', sessions=['kimi:masked'], mode='full')
        item = next(i for i in result['sections']['current'] if i['values'] == ['SVG'])
        evidence = item['evidence'][0]
        self.assertNotIn(FAKE[0], result['markdown'])
        self.assertNotIn(FAKE[0], evidence['quote'])
        opened = self.op('evidence', session=evidence['session'], reference=evidence['reference'],
                         offset=evidence['offset'], quote=evidence['quote'])
        self.assertEqual((opened['position']['state'], opened['text']), ('exact', text))
        at = opened['position']
        self.assertEqual(opened['text'][at['offset']:at['offset']+at['length']], text)


class BohriumDefaults(Core):
    host = 'bohrium'

    def test_only_bohrium_is_read_until_the_user_opts_in(self):
        log = self.home/'user/.claude/projects/p/one.jsonl'
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({'type': 'user', 'uuid': 'u1', 'cwd': 'E:/x', 'timestamp': '2026-12-20T10:00:00Z',
                                   'message': {'role': 'user', 'content': '其他来源 OPTIN42'}}, ensure_ascii=False)+'\n', encoding='utf-8')
        self.op('manual_refresh')
        self.op('nightly', hour=0)
        self.assertEqual(self.op('pair_search', query='OPTIN42')['total'], 0)
        self.assertEqual({s['source'] for s in self.op('sources')['sources'] if s['enabled']}, {'bohrium'})
        self.op('set_source', source='claude', enabled=True)
        self.op('manual_refresh')
        self.assertEqual(self.op('pair_search', query='OPTIN42')['total'], 1)
        self.op('set_source', source='claude', enabled=False)
        self.assertEqual(self.op('pair_search', query='OPTIN42')['total'], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE body LIKE '%OPTIN42%'").fetchone()[0], 0)

    def test_default_never_reads_dsh_or_zcode(self):
        dsh_log(self.root, 'hidden', '本地会话不应被读取 DSHHIDE42')
        with patch('origins.zcode_path', side_effect=AssertionError('zcode must not be read')):
            self.op('manual_refresh')
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
        state = self.op('status')['index']
        self.assertEqual((state['state'], state['documents']), ('not_built', 0))
        self.assertEqual(self.op('pair_search', query='DSHHIDE42')['total'], 0)
        dsh = next(s for s in self.op('sources')['sources'] if s['source'] == 'dsh')
        self.assertFalse(dsh['enabled'])
        self.assertEqual(dsh['documents'], 0)


class DisabledReaders(Core):
    def test_disabled_dsh_and_zcode_are_not_scanned_on_refresh(self):
        dsh_log(self.root, 'local', '禁用后不应回读 DSHDISABLED7')
        self.op('manual_refresh')
        self.assertEqual(self.op('pair_search', query='DSHDISABLED7')['total'], 1)
        self.op('set_source', source='dsh', enabled=False)
        self.op('set_source', source='zcode', enabled=False)
        with patch.object(memory, '_scan_dsh', side_effect=AssertionError('dsh was read')), \
                patch('origins.zcode_path', side_effect=AssertionError('zcode was read')):
            self.op('manual_refresh')
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE body LIKE '%DSHDISABLED7%'").fetchone()[0], 0)
        state = self.op('status')['index']
        self.assertEqual((state['state'], state['documents'], state['last_success']), ('not_built', 0, None))
        sources = {s['source']: s for s in self.op('sources')['sources']}
        self.assertEqual((sources['dsh']['enabled'], sources['dsh']['documents'], sources['dsh']['state']),
                         (False, 0, 'disabled'))
        self.op('set_source', source='dsh', enabled=True)
        self.op('manual_refresh')
        self.assertEqual(self.op('pair_search', query='DSHDISABLED7')['total'], 1)


class SemanticFallback(Core):
    def test_explicit_keyword_retry_never_calls_the_vector_lane(self):
        self.seed('kimi://det', 'kimi:det', '雪松观测方案说明')
        with patch.object(minilm, 'retrieve', side_effect=AssertionError('vector lane was used')):
            self.assertEqual(self.op('pair_search', query='雪松', semantic=False)['total'], 1)
            self.assertEqual(self.op('search', chat='reader', query='雪松', semantic=False)['total'], 1)
        with patch.object(minilm, 'segments', return_value=dict(total=0, hits=[], encoded=False)) as segments:
            self.op('segments', session='kimi:det', query='雪松', semantic=False)
            self.assertIs(segments.call_args.kwargs.get('semantic'), False)


class NothingToDo(Core):
    def test_unchanged_refresh_writes_and_encodes_nothing(self):
        folder = self.folder()
        (folder/'one.md').write_text('稳定内容 SAME11', encoding='utf-8')
        self.op('register_archive', name='测试端', folder=str(folder))
        self.op('manual_refresh')
        rows = [tuple(r) for r in self.db.execute('SELECT id,path,ref FROM messages ORDER BY id')]
        revision = self.op('status')['index']['revision']
        self.op('manual_refresh')
        self.assertEqual(rows, [tuple(r) for r in self.db.execute('SELECT id,path,ref FROM messages ORDER BY id')])
        self.assertEqual(self.op('status')['index']['revision'], revision)

    def test_appended_messages_keep_existing_rows(self):
        rows = [(str(i), 'user', f'第 {i} 条内容', T0+i) for i in range(5)]
        store = lambda stamp, data: memory.store_external(self.db, 'kimi://grow', stamp, 'kimi:grow', 'E:/项目', '增长会话', T0, data)
        ids = lambda: {r['ref']: r['id'] for r in self.db.execute("SELECT id,ref FROM messages WHERE path='kimi://grow' AND role='user'")}
        store('v1', rows)
        before = ids()
        store('v2', rows+[('9', 'user', '新增内容 GROW1', T0+9)])
        self.assertEqual({k: ids()[k] for k in before}, before)
        self.assertEqual(self.op('pair_search', query='GROW1')['total'], 1)
        changed = [('0', 'user', '改写了第一条', T0)]+rows[1:]
        store('v3', changed)
        self.assertEqual(self.op('pair_search', query='GROW1')['total'], 0)
        self.assertEqual([t['markdown'] for t in self.op('transcript', session='kimi:grow')['turns']], [r[2] for r in changed])


if __name__ == '__main__':
    unittest.main()
