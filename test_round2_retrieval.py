"""Round 2 retrieval reliability: low-confidence abstention and the independent question set.

The fixed-vector tests control the semantic lane exactly (selection logic only); the real-model
test runs the independent set under the deployed MiniLM and skips with the concrete missing piece
when that optional environment is not installed. Synthetic data only.
"""
from importlib.util import find_spec
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import memory
import minilm
import session_search

T0 = 1797200000000
HERE = Path(__file__).resolve().parent


def unit(score):
    import numpy as np
    vector = np.zeros(384, '<f4')
    vector[0], vector[1] = score, (1 - score * score) ** .5
    return vector


class Gate(unittest.TestCase):
    """Fixed vectors isolate the low-confidence decision from tokenizer/model noise."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        model = self.home / 'model'
        model.mkdir()
        (model / 'model_quantized.onnx').write_bytes(b'placeholder')
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': str(self.home / 'store'), 'AGENT_MEMORY_MODEL_DIR': str(model)})
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home / 'store/history-v1.sqlite')
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO index_meta(key,value) VALUES('last_full_success','1')")
            self.db.execute("INSERT OR REPLACE INTO source_state(source,state,note,documents,failed,attempted,succeeded) VALUES('kimi','ok','',2,0,0,1)")
        minilm.schema(self.db)
        import numpy as np
        query = np.zeros((1, 384), '<f4')
        query[0, 0] = 1
        embed = patch.object(minilm, 'embed', lambda texts: query)
        embed.start()
        self.addCleanup(embed.stop)

    def seed(self, framework, ident, text, cwd='E:/项目', title=''):
        path, sid = framework + '://' + ident, framework + ':' + ident
        memory.store_external(self.db, path, 'v1', sid, cwd, title, T0, [('1', 'user', text, T0)])
        ref = self.db.execute("SELECT ref FROM messages WHERE path=? AND role!='metadata'", (path,)).fetchone()[0]
        return path, sid, ref

    def vector(self, framework, ident, score, text, cwd='E:/项目', title=''):
        path, sid, ref = self.seed(framework, ident, text, cwd, title)
        with self.db:
            vid = self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', (text, unit(score).tobytes())).lastrowid
            self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, 0, ref, 'user', 1, 0, vid))
            self.db.execute('INSERT INTO full_sources VALUES(?,?,?)', (path, 'v1', 1))
        return sid

    def search(self, query, **args):
        return memory.dispatch(dict(op='pair_search', query=query, **args), self.db, self.home / 'none')

    def test_weak_semantic_only_query_abstains_with_compatible_result_shape(self):
        self.vector('kimi', 'weak-a', .50, '甲段文字')
        self.vector('kimi', 'weak-b', .49, '乙段文字')
        found = self.search('zebra crossing')
        self.assertEqual((found['status'], found['candidates'], found['total'], found['semantic_error']), ('no_matches', [], 0, ''))
        self.assertIs(found['abstained'], True)
        self.assertIs(found['low_confidence'], True)
        self.assertEqual((found['confidence'], found['rejected']), (0.0, 2))
        signals = found['confidence_signals']
        self.assertEqual((signals['mode'], signals['reason'], signals['lexical'], signals['semantic_score'], signals['semantic_margin']),
                         ('none', 'weak_semantic', 0.0, .5, .01))

    def test_clear_semantic_winner_answers_without_keywords_and_round_trips(self):
        target = self.vector('kimi', 'strong-a', .72, '丙段文字')
        self.vector('kimi', 'strong-b', .40, '丁段文字')
        found = self.search('zebra crossing')
        first = found['candidates'][0]
        self.assertEqual((first['session'], found['status'], found['total']), (target, 'choose', 1))
        self.assertEqual((found['abstained'], found['low_confidence'], found['rejected'], found['confidence']), (False, False, 0, .72))
        signals = found['confidence_signals']
        self.assertEqual((signals['mode'], signals['reason'], signals['lexical'], signals['semantic_score'], signals['semantic_margin']),
                         ('semantic', 'ok', 0.0, .72, None))
        hit = first['semantic']
        self.assertEqual(hit['quote'], '丙段文字')
        evidence = memory.dispatch(dict(op='evidence', session=target, reference=hit['reference'], offset=hit['offset'], quote=hit['quote']),
                                   self.db, self.home / 'none')
        self.assertTrue(evidence['text'].startswith(hit['quote'], hit['offset']))

    def test_lexical_evidence_is_not_vetoed_by_a_different_semantic_winner(self):
        target = self.vector('kimi', 'lexical-a', .40, 'zebra crossing notes')
        self.vector('kimi', 'semantic-b', .80, 'unrelated sentence')
        found = self.search('zebra crossing')
        self.assertEqual(found['candidates'][0]['session'], target)
        self.assertEqual((found['abstained'], found['rejected']), (False, 0))
        self.assertEqual(found['confidence_signals']['mode'], 'keyword')
        self.assertEqual(found['confidence_signals']['lexical'], 1.0)

    def test_the_chat_that_contains_the_typed_phrase_comes_first(self):
        said = self.seed('kimi', 'said', '开头还有别的话。把退火温度改成八百度再跑一遍，其余不变。')[1]
        told = self.seed('kimi', 'told', '把退火温度的问题说一说')
        with self.db:
            self.db.execute("UPDATE messages SET role='assistant' WHERE path=?", (told[0],))
        memory.store_external(self.db, told[0], 'v2', told[1], 'E:/项目', '', T0+9, [('1', 'assistant', '你可以把退火温度改成八百度再跑一遍。', T0+9)])
        near = self.seed('kimi', 'near', '再跑一遍：温度，退火，八百度，改成别的，把结果给我')[1]
        # Vectors that favour the wrong chat must not outvote the words of the user.
        with self.db:
            for path, sid, score in (('kimi://near', near, .95), (told[0], told[1], .9)):
                vid = self.db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)', (sid, unit(score).tobytes())).lastrowid
                self.db.execute('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)', (path, 0, '1', 'user', 1, 0, vid))
                self.db.execute('INSERT INTO full_sources VALUES(?,(SELECT stamp FROM sources WHERE path=?),1)', (path, path))
        for query in ('把退火温度改成八百度再跑一遍', '退火温度改成八百度再'):       # the last word may be unfinished
            for semantic in (False, True):
                with self.subTest(query=query, semantic=semantic):
                    found = memory.dispatch({'op': 'pair_search', 'query': query, 'semantic': semantic}, self.db, self.home)['candidates']
                    self.assertEqual([c['session'] for c in found[:2]], [said, told[1]])
                    self.assertIn('改成八百度', found[0]['hit']['quote'])
        order = memory.dispatch({'op': 'pair_search', 'query': '把退火温度改成八百度再跑一遍', 'sort': 'newest'}, self.db, self.home)['candidates']
        self.assertEqual(order[0]['session'], told[1], 'a chosen order stays as it was chosen')

    def test_scoped_search_with_competition_still_abstains_when_semantics_are_weak(self):
        self.vector('kimi', 'scope-a', .50, '甲段文字')
        self.vector('kimi', 'scope-b', .49, '乙段文字')
        found = self.search('zebra crossing', scope={'cwd': ['E:/项目']})
        self.assertEqual((found['status'], found['candidates'], found['total']), ('no_matches', [], 0))
        self.assertEqual((found['abstained'], found['rejected']), (True, 2))
        self.assertEqual(found['confidence_signals']['reason'], 'weak_semantic')

    def test_keyword_only_absent_query_abstains_without_a_semantic_score(self):
        self.seed('kimi', 'plain', 'unrelated sentence')
        found = self.search('zebra crossing', semantic=False)
        self.assertEqual((found['status'], found['candidates'], found['total'], found['semantic_error']), ('no_matches', [], 0, ''))
        self.assertEqual((found['abstained'], found['low_confidence'], found['confidence'], found['rejected']), (True, True, 0.0, 0))
        signals = found['confidence_signals']
        self.assertEqual((signals['mode'], signals['reason'], signals['semantic_score']), ('none', 'no_evidence', None))

    def test_keyword_only_match_keeps_working_and_reports_lexical_confidence(self):
        self.seed('kimi', 'plain', 'zebra crossing notes')
        found = self.search('zebra', semantic=False)
        self.assertEqual(found['candidates'][0]['session'], 'kimi:plain')
        self.assertEqual((found['abstained'], found['confidence'], found['confidence_signals']['mode']), (False, 1.0, 'keyword'))
        self.assertEqual(found['confidence_signals']['reason'], 'ok')


class SemanticEvidence(unittest.TestCase):
    def test_margin_surface_and_single_session_floor(self):
        rows = {'a': dict(title=''), 'b': dict(title='')}
        quote = lambda text: dict(score=.65, quote=text)
        # A near tie needs the best quote to share query words; a clear margin does not.
        self.assertFalse(session_search.semantic_evidence({'a': quote('nothing'), 'b': quote('other')}, 'zebra crossing', rows)['accepted'])
        self.assertTrue(session_search.semantic_evidence({'a': quote('zebra crossing'), 'b': quote('other')}, 'zebra crossing', rows)['accepted'])
        self.assertTrue(session_search.semantic_evidence({'a': quote('nothing'), 'b': dict(score=.50, quote='other')}, 'zebra crossing', rows)['accepted'])
        # Without a duplicate session to beat, only the lower scoped floor applies.
        weak = {'a': dict(score=.50, quote='nothing')}
        self.assertFalse(session_search.semantic_evidence(weak, 'zebra crossing', rows)['accepted'])
        self.assertTrue(session_search.semantic_evidence(weak, 'zebra crossing', rows, single=True)['accepted'])
        self.assertEqual(session_search.surface_overlap('甲乙丙丁', '甲在乙旁边'), .5)
        self.assertEqual(session_search.surface_overlap('zebra crossing', 'zebra crossing notes'), 1.0)


class IndependentSet(unittest.TestCase):
    def test_labels_resolve_and_the_set_does_not_reuse_the_old_benchmark(self):
        sys.path.insert(0, str(HERE / 'benchmarks'))
        import dataset
        import retrieval_sets
        sessions = {sid for sid, *_ in retrieval_sets.SESSIONS}
        text = {sid: '\n'.join(turn[1:] for turn in turns) for sid, _, _, _, turns in retrieval_sets.SESSIONS}
        questions = retrieval_sets.QUESTIONS
        positives = [q for q in questions if q['expected']]
        negatives = [q for q in questions if not q['expected']]
        self.assertGreaterEqual(len(positives), 20)
        self.assertGreaterEqual(len(negatives), 12)
        self.assertEqual(len({q['id'] for q in questions}), len(questions))
        self.assertFalse({q['query'] for q in questions} & {q[1] for q in dataset.QUESTIONS})
        for item in questions:
            if item['expected']:
                self.assertIn(item['expected'], sessions)
                self.assertIn(item['answer'], text[item['expected']], item['id'])
                self.assertFalse(item['kind'].endswith('absent'))
            else:
                self.assertIsNone(item['answer'])
                self.assertTrue(item['kind'].endswith('absent'), item['id'])
        self.assertTrue({'zh_short', 'en', 'identifier', 'same_name', 'paraphrase', 'adjacent_absent'} <= {q['kind'] for q in questions})


class RealModel(unittest.TestCase):
    def setUp(self):
        missing = [name for name in ('onnxruntime', 'tokenizers') if not minilm.minilm_engine.available(name)]
        if missing:
            self.skipTest(f'未安装语义检索依赖 {", ".join(missing)}（find_spec 返回 None）')
        try:
            minilm.minilm_engine.probe('onnxruntime')
            minilm.minilm_engine.probe('tokenizers')
        except Exception as exc:  # installed but a DLL or binary cannot load
            self.skipTest(f'语义检索依赖导入失败：{type(exc).__name__}: {exc}')
        self.folder = minilm.model_folder()
        if not self.folder.is_dir():
            self.skipTest(f'本地模型目录不存在：{self.folder}')
        absent = [name for name in ('model_quantized.onnx', 'tokenizer.json') if not (self.folder / name).is_file()]
        if absent:
            self.skipTest(f'本地模型文件缺失：{", ".join(absent)}（目录 {self.folder}）')

    def test_independent_set_keeps_recall_and_abstains_on_weak_questions(self):
        sys.path.insert(0, str(HERE / 'benchmarks'))
        import retrieval_eval
        result = retrieval_eval.evaluate(str(HERE), 'model')
        metrics = result['metrics']
        self.assertEqual(metrics['first_correct'], metrics['positives'], 'a positive changed its first result')
        self.assertLessEqual(metrics['false_positive'], 2, 'only the two lexical-overlap negatives may remain')
        rows = {row['id']: row for row in result['rows']}
        for ident in ('P26', 'P27', 'P28'):
            self.assertTrue(rows[ident]['first_correct'], ident)


if __name__ == '__main__':
    unittest.main()
