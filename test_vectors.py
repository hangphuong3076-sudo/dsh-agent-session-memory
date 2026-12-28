"""Vector lane with fixed vectors: scope, cache, incremental encoding and passages. Synthetic data, no model needed."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import memory
import minilm
import session_search

T0 = 1796000000000


def fake(text):
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], 'little')
    vector = np.random.default_rng(seed).standard_normal(384).astype('<f4')
    return vector/np.linalg.norm(vector)


def sentences(text):
    return ((m.start(), m[0]) for m in re.finditer('[^。]+。?', text))


class Vectors(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home/'model_quantized.onnx').write_bytes(b'placeholder')
        self.encoded = []

        def embed(texts):
            self.encoded.append(list(texts))
            return np.stack([fake(t) for t in texts])
        self.use(patch.dict(os.environ, {'AGENT_MEMORY_DIR': tmp.name, 'AGENT_MEMORY_MODEL_DIR': tmp.name}))
        self.real_embed = minilm.embed
        self.use(patch.object(minilm, 'embed', embed))
        self.use(patch.object(minilm, 'chunks', sentences))
        self.db = memory.connect(self.home/'history-v1.sqlite')
        self.addCleanup(self.db.close)

    def use(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def seed(self, name, *texts, stamp='1', framework='kimi', when=T0, title=''):
        memory.store_external(self.db, f'{framework}://{name}', stamp, f'{framework}:{name}', 'E:/a', title, when,
                              [(str(i), 'user' if i % 2 == 0 else 'assistant', t, when+i) for i, t in enumerate(texts)])

    def random_index(self, sessions=40, each=30):
        """Vectors close enough to the query to compete, with exact ties and passages shared by several sessions."""
        minilm.schema(self.db)
        rng, query = np.random.default_rng(5), fake('zebra crossing')
        with self.db:
            for s in range(sessions):
                path = f'{("codex", "kimi", "bohrium")[s % 3]}://s{s:02}'
                self.db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?)', (path, 'v1', path.replace('://', ':'), f'E:/p{s % 4}', f'会话 {s}', T0+s))
                for m in range(each):
                    text = f'第 {s if m else s % 5} 组第 {m} 段。'
                    ref = f'{m}.0.{hashlib.sha256(text.encode()).hexdigest()[:16]}'
                    self.db.execute('INSERT INTO messages(path,ref,role,body,occurred) VALUES(?,?,?,?,?)', (path, ref, 'user', text, T0+s*1000+m))
                    row = self.db.execute('SELECT id FROM full_vectors WHERE quote=?', (text,)).fetchone()
                    if not row:
                        # Steps of .05 give many equal scores.
                        near, noise = round(rng.uniform(0, .95)*20)/20, rng.standard_normal(384)
                        noise -= query*float(noise @ query)
                        vector = (near*query+(1-near*near)**.5*noise/np.linalg.norm(noise)).astype('<f4')
                        row = (self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', (text, vector.tobytes())).lastrowid,)
                    self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, m, ref, 'user', m+1, 0, row[0]))
                self.db.execute('INSERT INTO full_sources VALUES(?,?,?)', (path, 'v1', each))

    def expected(self, allowed, since=None, until=None):
        """The definition of the result, without any shortcut."""
        query, rows = fake('zebra crossing'), []
        for p in self.db.execute("""SELECT p.*,v.quote,v.vector,m.occurred FROM full_passages p JOIN full_vectors v ON v.id=p.vid
                JOIN messages m ON m.path=p.path AND m.ref=p.ref"""):
            score = float(np.einsum('ij,j->i', np.frombuffer(p['vector'], '<f4').reshape(1, -1), query)[0])
            if p['path'] in allowed and score >= .35 and (since or 0) <= p['occurred'] <= (until or 2**62):
                rows.append((-score, p['vid'], p['slot'], p['path'], p))
        best, floor = {}, .35
        for minus, _, _, path, p in sorted(rows, key=lambda r: r[:4]):
            if -minus < floor or len(best) == 60:
                break
            if path not in best:
                best[path] = dict(score=round(-minus, 4), reference=p['ref'], role=p['role'], turn=p['turn'], slot=p['slot'], offset=p['pos'], quote=p['quote'])
                floor = max(floor, -minus-.16)
        return json.dumps(best, ensure_ascii=False)

    def found(self, paths=None, budget='', **limits):
        with patch.dict(os.environ, {'AGENT_MEMORY_VECTOR_CACHE_MB': budget}):
            best, reason = minilm.retrieve(self.db, 'zebra crossing', '', paths, **limits)
        self.assertEqual(reason, '')
        return json.dumps(best, ensure_ascii=False)


class Retrieve(Vectors):
    def setUp(self):
        super().setUp()
        self.random_index()
        self.paths = [r[0] for r in self.db.execute('SELECT path FROM sources ORDER BY path')]

    def test_every_path_gives_exactly_the_defined_result(self):
        scopes = {'all': self.paths, 'one': self.paths[:1], 'source': [p for p in self.paths if p.startswith('bohrium')], 'most': self.paths[3:]}
        for name, paths in scopes.items():
            for limits in ({}, dict(since=T0+3000, until=T0+25000), dict(since=T0+20000)):
                with self.subTest(scope=name, **limits):
                    wanted = self.expected(paths, **limits)
                    # Streaming, first and second search with a cache, and a cache that is too small for the index.
                    self.assertEqual([self.found(paths, budget, **limits) for budget in ('0', '', '', '0.05')], [wanted]*4)
        self.assertEqual(self.found(None), self.expected(self.paths))

    def test_cache_follows_every_kind_of_change(self):
        def same():
            self.assertEqual(self.found(), self.found(budget='0'))
            self.assertEqual(self.found(), self.expected(self.paths))
        same()
        query = fake('zebra crossing')
        first = minilm._matrix

        def add(text, score, path='kimi://s01', slot=100):
            vector = np.zeros(384, '<f4')
            vector += score*query
            with self.db:
                vid = self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', (text, vector.tobytes())).lastrowid
                ref = self.db.execute('SELECT ref FROM messages WHERE path=? LIMIT 1', (path,)).fetchone()[0]
                self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, slot, ref, 'user', 1, 0, vid))
            return vid
        vid = add('新增一段', .97)
        same()
        self.assertIs(minilm._matrix.rows, first.rows, 'an added vector must not reload the whole matrix')
        self.assertIn('新增一段', self.found())
        with self.db:
            self.db.execute('DELETE FROM full_passages WHERE vid=?', (vid,))
            self.db.execute('DELETE FROM full_vectors WHERE id=?', (vid,))
        same()
        # SQLite gives the id to the next row: same newest id, same number of rows, other content.
        self.assertEqual(add('占用旧编号', .40), vid)
        same()
        self.assertNotIn('新增一段', self.found())
        # What 0.9.0 runs at the end of every index update.
        with self.db:
            self.db.execute("DELETE FROM full_passages WHERE path='kimi://s01'")
            self.db.execute('DELETE FROM full_vectors WHERE NOT EXISTS (SELECT 1 FROM full_passages WHERE vid=full_vectors.id)')
        same()

    def test_a_score_from_memory_is_never_further_off_than_promised(self):
        self.found()
        query = fake('zebra crossing')
        _, scores, error = minilm.scored(self.db, {p: 9999 for p in self.paths}, True, query)
        exact = np.concatenate([rows @ query for _, rows in minilm.read_vectors(self.db, 'SELECT id,vector FROM full_vectors ORDER BY id')])
        self.assertTrue((np.abs(scores-exact) <= error).all())
        self.assertGreater(np.abs(scores-exact).max(), 0, 'the memory copy is rounded')
        self.assertLess(minilm._matrix.rows.nbytes/len(minilm._matrix.ids), 400)

    def test_index_of_0_9_is_searched_without_cache_until_it_is_upgraded(self):
        with self.db:
            self.db.execute('DROP TRIGGER full_vector_removed')
        with patch.object(minilm, '_matrix', None):
            self.assertEqual(self.found(), self.expected(self.paths))
            self.assertIsNone(minilm._matrix)
        minilm.schema(self.db)
        self.assertEqual(self.found(), self.expected(self.paths))
        self.assertIsNotNone(minilm._matrix)

    def test_two_index_files_never_share_vectors(self):
        self.found()
        with closing(memory.connect(self.home/'second/history-v1.sqlite')) as other, patch.object(self, 'db', other):
            minilm.schema(other)
            self.seed('x', '只有这里有的句子。')
            minilm.build(other)
            best, _ = minilm.retrieve(other, '只有这里有的句子。', '')
            self.assertEqual([h['quote'] for h in best.values()], ['只有这里有的句子。'])
        self.assertEqual(self.found(), self.expected(self.paths))

    def test_cancel_stops_the_search_and_is_not_reported_as_a_broken_model(self):
        for budget in ('0', ''):
            with patch.dict(os.environ, {'AGENT_MEMORY_VECTOR_CACHE_MB': budget}), patch.object(minilm, '_matrix', None):
                with self.assertRaisesRegex(InterruptedError, '检索已取消'):
                    minilm.optional(minilm.retrieve, self.db, 'zebra crossing', '', None, cancelled=lambda: True)
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.found(), self.expected(self.paths))

    def test_query_is_encoded_once_and_only_when_it_can_help(self):
        for _ in range(3):
            self.found()
        self.assertEqual(self.encoded, [['zebra crossing']])
        self.encoded.clear()

        def search(query, **scope):
            return session_search.ranked(self.db, '', query, 15, {}, memory.terms, scope=scope)
        for query, scope in (('写作02', {}), ('S-1024', {}), ('figure.svg', {}), ('猫', {'sessions': ['none']})):
            self.assertEqual(search(query, **scope)['semantic_error'], '')
        self.seed('plain', '还没有编码的会话')
        self.assertIn('已编码', search('猫', sessions=['kimi:plain'])['semantic_error'])
        self.assertEqual(self.encoded, [])


class Build(Vectors):
    def state(self):
        return [tuple(r) for t in ('full_sources', 'full_passages', 'full_vectors') for r in self.db.execute(f'SELECT * FROM {t} ORDER BY 1,2')]

    def orphans(self):
        return self.db.execute('SELECT count(*) FROM full_vectors WHERE id NOT IN (SELECT vid FROM full_passages)').fetchone()[0]

    def test_unchanged_index_loads_and_writes_nothing(self):
        self.seed('a', '第一句。第二句。')
        self.assertEqual({k: v for k, v in minilm.build(self.db).items() if k in ('updated', 'encoded', 'error')}, {'updated': 1, 'encoded': 2})
        with closing(sqlite3.connect(self.home/'history-v1.sqlite')) as watch:
            version = watch.execute('PRAGMA data_version').fetchone()
            changes, steps = self.db.total_changes, []
            broken = patch.object(minilm, 'chunks', side_effect=AssertionError('the tokenizer was loaded'))
            with broken, patch.object(minilm, 'embed', side_effect=AssertionError('the model was loaded')):
                result = minilm.build(self.db, progress=lambda *a: steps.append(a))
            self.assertEqual((result['updated'], result['encoded'], steps), (0, 0, []))
            self.assertNotIn('error', result)
            self.assertEqual((self.db.total_changes, watch.execute('PRAGMA data_version').fetchone()), (changes, version))

    def test_interrupted_document_continues_where_it_stopped(self):
        self.seed('small', '小会话。', when=T0+9)
        self.seed('large', *(f'第 {i} 条消息的内容。' for i in range(60)))
        calls, steps = [], []

        def stop():
            calls.append(1)
            return len(self.encoded) >= 3
        with self.assertRaises(InterruptedError):
            minilm.build(self.db, progress=lambda *a: steps.append(a), cancelled=stop)
        done = {t for batch in self.encoded for t in batch}
        self.assertEqual((len(done), steps), (33, [(0, 2), (1, 2)]))
        self.assertEqual((minilm.coverage(self.db)['indexed'], self.orphans()), (1, 0))
        self.assertNotIn('kimi://large', minilm.retrieve(self.db, '第 1 条消息的内容。')[0])
        self.encoded.clear()
        result = minilm.build(self.db)
        again = [t for batch in self.encoded for t in batch]
        self.assertEqual((result['updated'], result['encoded'], len(again), done & set(again)), (1, 28, 28, set()))
        resumed = [tuple(r)[:6] for r in self.db.execute('SELECT * FROM full_passages ORDER BY path,slot')]
        with closing(memory.connect(self.home/'fresh/history-v1.sqlite')) as fresh, patch.object(self, 'db', fresh):
            self.seed('small', '小会话。', when=T0+9)
            self.seed('large', *(f'第 {i} 条消息的内容。' for i in range(60)))
            minilm.build(fresh)
            self.assertEqual(resumed, [tuple(r)[:6] for r in fresh.execute('SELECT * FROM full_passages ORDER BY path,slot')])

    def test_one_bad_document_does_not_block_the_others_but_a_broken_model_stops(self):
        for i in range(6):
            self.seed(f'd{i}', f'正常内容 {i}。' if i != 4 else '坏掉的内容。', when=T0+i)
        embed = minilm.embed

        def picky(texts):
            if any('坏掉' in t for t in texts):
                raise RuntimeError('invalid tensor')
            return embed(texts)
        with patch.object(minilm, 'embed', picky):
            result = minilm.build(self.db)
        self.assertEqual((result['updated'], result['indexed']), (5, 5))
        self.assertIn('invalid tensor', result['error'])
        for i in range(6):
            self.seed(f'd{i}', f'全部改写 {i}。', stamp='2', when=T0+i)
        with patch.object(minilm, 'embed', side_effect=RuntimeError('session failed')) as broken:
            result = minilm.build(self.db)
        self.assertEqual((result['updated'], broken.call_count), (0, 3))
        self.assertIn('session failed', result['error'])
        with patch.object(minilm, 'embed', side_effect=RuntimeError('session failed')):
            found = session_search.ranked(self.db, '', '全部改写', 15, {}, memory.terms)
        self.assertEqual((found['total'], 'session failed' in found['semantic_error'] or '已编码' in found['semantic_error']), (6, True))

    def test_damaged_or_missing_model_is_an_error_message(self):
        self.seed('a', '需要编码的内容。')
        real = patch.object(minilm, 'embed', self.real_embed)
        with real:
            self.assertTrue(minilm.build(self.db)['error'])
        with real, patch('minilm_engine.BUNDLED',False), patch.dict(sys.modules, {'tokenizers': None, 'onnxruntime': None}):
            self.assertIn('缺少语义检索组件', minilm.build(self.db)['error'])
        (self.home/'model_quantized.onnx').unlink()
        self.assertEqual(minilm.build(self.db), {'error': '未部署本地模型'})
        self.assertEqual(session_search.ranked(self.db, '', '编码', 15, {}, memory.terms)['total'], 1)

    def test_vectors_of_another_model_are_replaced_and_never_compared(self):
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS index_meta(key TEXT PRIMARY KEY,value TEXT)')
        self.seed('a', '第一句。')
        self.seed('b', '第二句。')
        minilm.build(self.db)
        stamp = lambda: (self.db.execute("SELECT value FROM index_meta WHERE key='vector_model'").fetchone() or [None])[0]
        self.assertEqual(stamp(), minilm.FILES[minilm.MODEL])
        # An index of 0.9.0 has no such entry. It was made with the pinned model and stays as it is.
        with self.db:
            self.db.execute("DELETE FROM index_meta WHERE key='vector_model'")
        self.assertEqual(minilm.build(self.db)['encoded'], 0)
        self.assertTrue(minilm.retrieve(self.db, '第一句。')[0])
        with self.db:
            self.db.execute("INSERT INTO index_meta VALUES('vector_model','an older model')")
        self.encoded.clear()
        best, reason = minilm.retrieve(self.db, '第一句。')
        self.assertEqual((best, self.encoded, minilm.coverage(self.db)['indexed']), ({}, [], 0))
        self.assertIn('模型已更换', reason)
        before = self.state()
        with patch.object(minilm, 'encoder', side_effect=ValueError('模型文件校验失败')):
            self.assertIn('校验失败', minilm.build(self.db)['error'])
        self.assertEqual(self.state(), before, 'old vectors go only after the new model has been loaded')
        with patch.object(minilm, 'encoder', lambda folder: None):
            self.assertEqual(minilm.build(self.db)['encoded'], 2)
        self.assertEqual((stamp(), list(minilm.retrieve(self.db, '第一句。')[0])), (minilm.FILES[minilm.MODEL], ['kimi://a']))

    def test_only_unused_text_is_deleted(self):
        self.seed('a', '共用的句子。', '只属于甲。')
        self.seed('b', '共用的句子。', '只属于乙。')
        minilm.build(self.db)
        with self.db:
            memory.clear_source(self.db, 'kimi://a')
            # Left behind when 0.9.0 is stopped while it encodes.
            self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', ('中断留下的。', fake('x').tobytes()))
        self.seed('b', '共用的句子。', '乙改写了。', stamp='2')
        minilm.build(self.db)
        self.assertEqual({r[0] for r in self.db.execute('SELECT quote FROM full_vectors')}, {'共用的句子。', '乙改写了。'})
        self.assertEqual([r[0] for r in self.db.execute('SELECT path FROM full_sources')], ['kimi://b'])


class Segments(Vectors):
    def pages(self, query=''):
        first = minilm.segments(self.db, 'kimi:a', 0, query)
        hits = [h for offset in range(0, first['total'], 12) for h in minilm.segments(self.db, 'kimi:a', offset, query)['hits']]
        self.assertEqual(minilm.segments(self.db, 'kimi:a', first['total'], query)['hits'], [])
        self.assertEqual(len(hits), first['total'])
        return first, hits

    def test_original_passages_without_model_numpy_or_tokenizer(self):
        long = '开头没有句号'*90+'。'+'🙂这一句很短。'*80+'\n\n'+'word '*300+'结尾'
        texts = ['第一条，很短', long, '   ', '最后一条！']
        self.seed('a', *texts, title='标题')
        first, hits = self.pages()
        self.assertFalse(first['encoded'])
        self.assertEqual([h['slot'] for h in hits], list(range(len(hits))))
        self.assertEqual((hits[0]['role'], hits[0]['reference'], hits[0]['quote'], hits[0]['time']), ('title', '', '标题', None))
        covered = ''
        for h in hits[1:]:
            text = texts[h['turn']-1]
            self.assertEqual(text[h['offset']:h['offset']+len(h['quote'])], h['quote'])
            self.assertTrue(0 < len(h['quote']) <= 400)
            self.assertEqual((h['time'], h['role']), (T0+h['turn']-1, 'user' if h['turn'] % 2 else 'assistant'))
            self.assertEqual(memory.read_evidence(self.db, 'kimi:a', h['reference'])['text'], text)
            covered += h['quote']
        self.assertEqual(re.sub(r'\s', '', covered), re.sub(r'\s', '', ''.join(texts)), 'nothing lost, nothing twice')
        inside = [h['quote'] for h in hits if '🙂' in h['quote']]
        self.assertTrue(all(q.endswith('。') for q in inside), 'long texts are cut at the end of a sentence')
        code = ("import sys,json,sqlite3\nfor name in ('numpy','tokenizers','onnxruntime'): sys.modules[name]=None\nimport minilm\n"
                "db=sqlite3.connect(sys.argv[1]);db.row_factory=sqlite3.Row\nprint(json.dumps(minilm.segments(db,'kimi:a',0)))")
        result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code, str(self.home/'history-v1.sqlite')],
                                cwd=Path(minilm.__file__).parent, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(json.loads(result.stdout or '{}'), first, result.stderr)

    def test_keyword_only_segments_do_not_call_the_model(self):
        self.seed('a', '第一件事。第二件事。')
        minilm.build(self.db)
        with patch.object(minilm, 'query_vector', side_effect=AssertionError('model was used')):
            page = minilm.segments(self.db, 'kimi:a', 0, '第二', semantic=False)
        self.assertEqual([hit['slot'] for hit in page['hits']], list(range(page['total'])))
        self.assertEqual(page['error'], '')

    def test_dispatch_minilm_index_reports_progress_and_encodes(self):
        self.seed('a', '第一件事。第二件事。')
        events = []
        first = memory.dispatch(dict(op='minilm_index'), self.db, self.home, progress=events.append)
        self.assertGreater(first.get('encoded', 0), 0)
        self.assertTrue(events)
        self.assertEqual(events[-1].get('phase'), 'vectors')
        second = memory.dispatch(dict(op='minilm_index'), self.db, self.home, progress=events.append)
        self.assertEqual(second.get('encoded'), 0)

    def test_encoded_passages_have_a_time_and_rank_by_the_question(self):
        self.seed('a', *(f'第 {i} 件事。第 {i} 件事的说明。' for i in range(12)), title='标题')
        minilm.build(self.db)
        first, hits = self.pages()
        self.assertEqual((first['total'], first['encoded'], first['error']), (25, True, ''))
        self.assertEqual([h['slot'] for h in hits], list(range(25)))
        self.assertEqual([h['time'] for h in hits], [None]+[T0+i for i in range(12) for _ in range(2)])
        first, ranked = self.pages('第 7 件事的说明。')
        self.assertEqual((ranked[0]['quote'], ranked[0]['time']), ('第 7 件事的说明。', T0+7))
        self.assertEqual(sorted(h['slot'] for h in ranked), list(range(25)))
        with patch.object(minilm, 'embed', side_effect=RuntimeError('broken')):
            first, plain = self.pages('没有编码过的问题')
        self.assertIn('按原文顺序', first['error'])
        self.assertEqual(plain, hits)
        for offset in (-1, '0', None, True):
            with self.assertRaises(ValueError):
                minilm.segments(self.db, 'kimi:a', offset)

    def test_changed_session_waits_for_the_model_but_not_without_one(self):
        self.seed('a', '第一版。')
        minilm.build(self.db)
        self.seed('a', '第二版。', stamp='2')
        self.assertEqual(minilm.segments(self.db, 'kimi:a', 0), dict(total=0, hits=[], encoded=False))
        (self.home/'model_quantized.onnx').unlink()
        self.assertEqual([h['quote'] for h in self.pages()[1]], ['第二版。'])


if __name__ == '__main__':
    unittest.main()
