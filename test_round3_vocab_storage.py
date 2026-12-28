"""Round 3 storage/performance rules: fast normalize, schema v2 migration and one mention evidence."""
import tempfile
import unittest
from pathlib import Path

import memory
import personal_vocab


class VocabStorageRound3(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.db = memory.connect(self.home / 'history-v1.sqlite')
        self.addCleanup(self.db.close)
        personal_vocab.ensure_schema(self.db)

    def test_han_fast_path_matches_old_normalize_for_trailing_newlines_and_other_text(self):
        self.assertEqual(personal_vocab.normalize('年度计划'), '年度计划')
        self.assertEqual(personal_vocab.normalize('年度计划\n'), '年度计划')
        self.assertEqual(personal_vocab.normalize('年度计划\r\n'), '年度计划')
        self.assertEqual(personal_vocab.normalize('ＡＰ 指 年度计划\n'), 'ap 指 年度计划')
        self.assertEqual(personal_vocab.normalize('figure 1.SVG\n'), 'figure 1.svg')

    def test_v1_schema_migrates_in_place_and_drops_only_the_redundant_index(self):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO personal_vocab_state(key,value) VALUES('schema','1')")
            self.db.execute('CREATE INDEX IF NOT EXISTS personal_vocab_contrib_norm ON personal_vocab_contrib(norm)')
            self.db.execute("INSERT OR REPLACE INTO personal_vocab_choices"
                            "(choice_key,kind,status,surface,updated) VALUES('term:ap','term','confirmed','AP',1)")
        before = {t: self.db.execute('SELECT count(*) FROM ' + t).fetchone()[0] for t in
                  ('personal_vocab_files', 'personal_vocab_contrib', 'personal_vocab_evidence',
                   'personal_vocab_relations', 'personal_vocab_choices')}
        self.assertIn('personal_vocab_contrib_norm', self.indexes())
        personal_vocab.ensure_schema(self.db)
        self.assertEqual(personal_vocab._state(self.db, 'schema'), '2')
        self.assertNotIn('personal_vocab_contrib_norm', self.indexes())
        self.assertEqual(before, {t: self.db.execute('SELECT count(*) FROM ' + t).fetchone()[0] for t in before})
        personal_vocab.ensure_schema(self.db)
        self.assertEqual(personal_vocab._state(self.db, 'schema'), '2')
        self.assertEqual(self.db.execute("SELECT status FROM personal_vocab_choices WHERE choice_key='term:ap'").fetchone()[0],
                         'confirmed')

    def indexes(self):
        return {row[1] for row in self.db.execute('PRAGMA index_list(personal_vocab_contrib)')}

    def test_a_mention_keeps_one_readable_evidence_per_session_and_definition_relations_keep_theirs(self):
        memory.store_external(self.db, 'kimi://r3', 'v1', 'kimi:r3', 'E:/work/r3', 'R3 术语',
                              1796000000000,
                              [('1', 'user', '年度计划评审。年度计划复核。AP 指年度计划。', 1796000000000),
                               ('2', 'assistant', '已按年度计划执行。', 1796000000001)])
        counts = dict(self.db.execute(
            "SELECT norm,count(*) FROM personal_vocab_evidence WHERE path='kimi://r3' AND rel_id='' "
            "GROUP BY norm").fetchall())
        self.assertTrue(counts)
        self.assertLessEqual(max(counts.values()), 1)
        term = next(t for t in personal_vocab.manage(self.db, dict(status='all', kind='terms', limit=50))['terms']
                    if t['norm'] == '年度计划')
        self.assertEqual(len(term['evidence']), 1)
        ev = term['evidence'][0]
        self.assertTrue({'session', 'reference', 'offset', 'quote'} <= set(ev))
        rels = personal_vocab.manage(self.db, dict(status='pending', kind='relations', limit=50))['relations']
        self.assertTrue(any(r['short'] == 'AP' and r['evidence'] for r in rels))


if __name__ == '__main__':
    unittest.main()
