"""Round 4 vocabulary performance rules: defer during a scan, batch sync, maximal-term pruning.

Synthetic sessions only; every database lives in a temporary directory.
"""
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import index_store
import memory
import personal_vocab

T0 = 1796000000000


class Round4Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': temp.name,
                                      'AGENT_MEMORY_MODEL_DIR': str(self.home / 'none')})
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home / 'history-v1.sqlite')
        self.addCleanup(self.db.close)
        self.root = self.home / 'sessions'

    def store(self, sid, text, title='会话', cwd='E:/work/defer'):
        memory.store_external(self.db, sid.replace(':', '://', 1), 'stamp-' + sid, sid, cwd, title, T0,
                              [('0', 'user', text, T0)])

    def op(self, operation, **args):
        return memory.dispatch(dict(op=operation, **args), self.db, self.root)

    def contrib(self, path):
        return self.db.execute('SELECT count(*) FROM personal_vocab_contrib WHERE path=?', (path,)).fetchone()[0]


class DeferAndBatch(Round4Case):
    def test_locked_scan_defers_vocabulary_and_final_sync_catches_up(self):
        self.assertFalse(index_store.run_active(self.db))
        self.store('kimi:direct', 'AP 指年度计划。AP 直接写入。')
        self.assertGreater(self.contrib('kimi://direct'), 0)   # standalone store updates at once

        with index_store.sync_lock(self.db) as acquired:
            self.assertTrue(acquired)
            self.assertTrue(index_store.run_active(self.db))
            self.store('kimi:deferred', 'AP 指年度计划。AP 需要复盘。')
            # The keyword index is already searchable while the vocabulary waits for sync().
            self.assertEqual(self.contrib('kimi://deferred'), 0)
            found = self.op('pair_search', query='年度计划', scope={'cwd': ['E:/work/defer']}, semantic=False)
            self.assertIn('kimi:deferred', {c['session'] for c in found['candidates']})
        self.assertFalse(index_store.run_active(self.db))

        listed = self.op('vocab', status='all', limit=500)
        self.assertGreater(self.contrib('kimi://deferred'), 0)
        self.assertTrue(any(t['norm'] == 'ap' for t in listed['terms']))
        relation = next(r for r in listed['relations'] if r['short'] == 'AP' and r['long'] == '年度计划')
        self.assertEqual(relation['status'], 'pending')
        self.assertTrue(relation['evidence'])
        self.assertEqual(self.op('vocab', status='all', limit=500)['stats']['sessions'], 2)

        # The confirmed alias still works after the deferred session is caught up.
        self.op('vocab_decide', kind='relation', id=relation['id'], action='confirm', direction='both')
        hits = self.op('pair_search', query='年度计划', scope={'cwd': ['E:/work/defer']}, semantic=False)
        by = {c['session']: c for c in hits['candidates']}
        self.assertIn('alias', by['kimi:deferred']['reasons'])

    def test_ingest_is_not_deferred(self):
        self.assertFalse(index_store.run_active(self.db))
        event = {'type': 'user/message', 'seq': 0, 'time': T0,
                 'data': {'source': {'kind': 'user'},
                          'message': {'content': [{'type': 'text', 'text': 'AP 指年度计划。AP 需要评审。'}]}}}
        packet = {'sessions': [{'id': 'in1', 'updated': T0, 'workspace': 'E:/work/ingest', 'last_seq': 0,
                                'events': [[0, 'user/message', event]]}],
                  'live': ['in1'], 'complete': True}
        result = self.op('ingest', packet=packet)
        self.assertFalse(result.get('missing'))
        self.assertGreater(self.contrib('bohrium://in1'), 0)
        listed = self.op('vocab', status='all', limit=500)
        self.assertTrue(any(r['short'] == 'AP' and r['long'] == '年度计划' for r in listed['relations']))

    def test_refresh_with_registered_archive_defers_then_completes_vocabulary(self):
        folder = self.home / '导出 目录'
        folder.mkdir(parents=True)
        (folder / '术语.md').write_text('# 导出\n\nAP 指年度计划。AP 需要评审。\n', encoding='utf-8')
        self.op('register_archive', name='合成导出', folder=str(folder))
        synced = self.op('sync', kind='manual', folders=[str(folder)])
        self.assertFalse(synced.get('busy'))
        self.assertFalse(index_store.run_active(self.db))
        listed = self.op('vocab', status='all', limit=500)
        self.assertTrue(listed['terms'])
        self.assertTrue(any(t['norm'] in ('ap', '年度计划') for t in listed['terms']))
        self.assertTrue(any(t['evidence'] for t in listed['terms']))
        paths = [r[0] for r in self.db.execute('SELECT path FROM personal_vocab_contrib')]
        self.assertTrue(any('+md://' in path for path in paths), paths)

    def test_batch_sync_changes_removes_and_rolls_back_one_bad_session(self):
        with index_store.sync_lock(self.db) as acquired:
            self.assertTrue(acquired)
            self.store('kimi:good1', '年度计划 需要复核。', title='好一')
            self.store('kimi:bad', 'AP 指年度计划。', title='坏会话')
            self.store('kimi:good2', '年度计划 已更新。', title='好二')
        original = personal_vocab._extract_session

        def flaky(title, *args, **kwargs):
            if title == '坏会话':
                raise RuntimeError('boom')
            return original(title, *args, **kwargs)

        with patch.object(personal_vocab, '_extract_session', flaky):
            first = personal_vocab.sync(self.db)
        self.assertEqual((first['changed'], first['errors']), (2, 1))
        self.assertEqual({r[0] for r in self.db.execute('SELECT path FROM personal_vocab_files')},
                         {'kimi://good1', 'kimi://good2'})
        self.assertIn('boom', personal_vocab._state(self.db, 'last_error'))
        self.assertGreater(self.contrib('kimi://good1'), 0)
        self.assertGreater(self.contrib('kimi://good2'), 0)
        self.assertEqual(self.contrib('kimi://bad'), 0)

        second = personal_vocab.sync(self.db)
        self.assertEqual((second['changed'], second['errors']), (1, 0))
        self.assertEqual({r[0] for r in self.db.execute('SELECT path FROM personal_vocab_files')},
                         {'kimi://good1', 'kimi://bad', 'kimi://good2'})
        self.assertEqual(personal_vocab._state(self.db, 'last_error'), '')

        index_store.remove_source(self.db, 'kimi://good1')
        third = personal_vocab.sync(self.db)
        self.assertEqual(third['removed'], 1)
        self.assertEqual(self.contrib('kimi://good1'), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM personal_vocab_evidence WHERE path='kimi://good1'")
                         .fetchone()[0], 0)


class MaximalTerms(unittest.TestCase):
    @staticmethod
    def reference(counts, defined):
        """The old O(n^2) wording, kept here only as the equivalence oracle."""
        candidates = [norm for norm, count in counts.items() if count >= 2 or norm in defined]
        keep = []
        for norm in candidates:
            if any(other != norm and norm in other and counts.get(other, 0) >= counts.get(norm, 0)
                   for other in candidates):
                continue
            keep.append(norm)
        keep.sort(key=lambda value: (-counts[value], -len(value), value))
        return set(keep[:20])

    def test_fast_pruning_matches_the_old_definition(self):
        pieces = ['年度', '计划', '规划', '目标', '项目', '度计', '划表', '年度计划', '年度计划表', '计划表',
                  '度计划', '度计划表', '计划目标', '年度目标', '计划目标表', '标', '表']
        rng = random.Random(4)
        for _ in range(300):
            chosen = rng.sample(pieces, rng.randint(1, 12))
            counts = {text: rng.randint(1, 6) for text in chosen}
            defined = {text for text in chosen if rng.random() < .25}
            self.assertEqual(personal_vocab._maximal_terms(dict(counts), defined),
                             self.reference(counts, defined), (counts, defined))
        # A longer, less frequent or equal-frequency container; a defined single occurrence; >20 seeds.
        cases = [
            ({'年度计划': 2, '年度计划表': 2}, set()),
            ({'年度计划': 3, '年度计划表': 2}, set()),
            ({'年度计划': 1}, {'年度计划'}),
            ({'年' + str(i) + '度计划': 2 for i in range(30)}, set()),
            ({'计划': 4, '年度计划': 3, '度计划': 2, '年度计划表': 3}, set()),
        ]
        for counts, defined in cases:
            with self.subTest(counts=list(counts)[:4]):
                self.assertEqual(personal_vocab._maximal_terms(dict(counts), defined),
                                 self.reference(counts, defined))

    def test_pruning_keeps_the_repeated_term_over_its_substrings(self):
        counts = {'年度计划': 3, '年度计划表': 2, '度计划': 2}
        keep = personal_vocab._maximal_terms(counts, set())
        self.assertEqual(keep, {'年度计划', '年度计划表'})


if __name__ == '__main__':
    unittest.main()
