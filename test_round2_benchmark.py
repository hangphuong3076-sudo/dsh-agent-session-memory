"""Small checks for the R2 benchmark's own non-trivial rules (no model or heavy dependency needed)."""
import math
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'benchmarks'))
import compare_versions  # noqa: E402
import r2_dataset  # noqa: E402
import r2_quality  # noqa: E402
import r2_timing  # noqa: E402


class TokenEstimate(unittest.TestCase):
    def test_matches_handoff_formula_and_rounds_up(self):
        self.assertEqual(r2_dataset.estimate_tokens('中文'), 2)  # ceil(0.6 * 2)
        self.assertEqual(r2_dataset.estimate_tokens('abcd'), 2)  # ceil(0.3 * 4)
        text = '导出一个 SVG 文件，共 2 页。'
        han = sum('\u3400' <= c <= '\u9fff' for c in text)
        want = math.ceil(round(.6 * han + .3 * (len(text) - han), 6))
        self.assertEqual(r2_dataset.estimate_tokens(text), want)


class DatasetInvariants(unittest.TestCase):
    def test_answers_and_projects_are_in_the_synthetic_corpus(self):
        sessions = {sid: (cwd, turns) for sid, cwd, _title, _day, turns in r2_dataset.SESSIONS}
        self.assertEqual(len(sessions), len(r2_dataset.SESSIONS))
        self.assertEqual(len({q['id'] for q in r2_dataset.QUESTIONS}), len(r2_dataset.QUESTIONS))
        for q in r2_dataset.QUESTIONS:
            self.assertTrue(q['query'])
            if q['expected'] is None:
                self.assertIsNone(q['answer'])
                self.assertEqual(q['kind'], 'absent')
                continue
            self.assertIn(q['expected'], sessions)
            text = ''.join(turn[1:] for turn in sessions[q['expected']][1])
            self.assertIn(q['answer'], text, f"answer not stored for {q['id']} {q['query']}")
            if sessions[q['expected']][0]:
                self.assertTrue(q['project'], f"project context missing for {q['id']}")
            else:
                self.assertIsNone(q['project'], f"no-cwd chat should stay unscoped for {q['id']}")
        self.assertEqual(sum(1 for q in r2_dataset.QUESTIONS if q['cross_project']), 3)
        self.assertGreaterEqual(sum(1 for q in r2_dataset.QUESTIONS if 'scope_benefit' in q['tags']), 14)

    def test_continuation_expected_values_exist_in_their_chats(self):
        for task in r2_dataset.CONTINUATION:
            text = ''.join(turn[1:] for _sid, _day, turns in task['chats'] for turn in turns)
            for mode in ('brief', 'full'):
                for values in task['expected'][mode].values():
                    for value in values:
                        self.assertIn(value, text, f"{task['name']} {mode} expects {value} not in chats")

    def test_recovery_cases_are_tagged(self):
        tagged = [c['name'] for c in r2_dataset.CHANGES if 'recovery' in c['tags']]
        self.assertGreaterEqual(len(tagged), 10)
        for name in ('weak_tool_dry_run', 'delivery_push_dry_run', 'delivery_release_draft',
                     'recovery_failed_then_success', 'recovery_partial_two_formats'):
            self.assertIn(name, tagged)


class ChangeScoring(unittest.TestCase):
    def test_omitted_pending_vs_false_done_are_counted_separately(self):
        got = dict(current=['SVG'], superseded=[], pending=[], done=['SVG'], conflicts=[])
        expected = dict(current=['SVG'], pending=['SVG'])
        result = r2_quality._evaluate_change(got, expected)
        self.assertFalse(result['ok'])
        self.assertEqual(result['omitted'], {'current': [], 'pending': ['SVG']})
        self.assertEqual(result['missing_everywhere'], [])
        self.assertEqual(result['old_as_current'], [])
        self.assertEqual(result['misplaced'][0]['value'], 'SVG')
        self.assertEqual(result['misplaced'][0]['found_in'], ['current', 'done'])
        self.assertEqual(result['current_missing'], [])

    def test_extra_pending_does_not_hide_missing_done(self):
        got = dict(current=['SVG'], pending=['TODO'], done=[])
        result = r2_quality._evaluate_change(got, dict(current=['SVG'], pending=[], done=['PDF']))
        self.assertFalse(result['ok'])
        self.assertEqual(result['omitted'], {'current': [], 'done': ['PDF']})
        self.assertEqual(result['missing_everywhere'], ['PDF'])


class CoverageRule(unittest.TestCase):
    def test_vectors_are_deduplicated_but_every_passage_must_be_linked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'history-v1.sqlite'
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE catalog_v5(path TEXT); CREATE TABLE sources(path TEXT,stamp TEXT);
                CREATE TABLE full_sources(path TEXT,stamp TEXT,segments INTEGER);
                CREATE TABLE full_vectors(id INTEGER PRIMARY KEY,quote TEXT,vector BLOB);
                CREATE TABLE full_passages(path TEXT,vid INTEGER);
                CREATE TABLE messages(role TEXT);
            """)
            db.executemany('INSERT INTO catalog_v5 VALUES(?)', [('a',), ('b',)])
            db.executemany('INSERT INTO sources VALUES(?,?)', [('a', '1'), ('b', '1')])
            db.executemany('INSERT INTO full_sources VALUES(?,?,?)', [('a', '1', 1), ('b', '1', 2)])
            # Two unique quotes cover three passages: vectors < passages, yet coverage is complete.
            db.executemany('INSERT INTO full_vectors VALUES(?,?,?)', [(1, 'q1', b'x'), (2, 'q2', b'y')])
            db.executemany('INSERT INTO full_passages VALUES(?,?)', [('a', 1), ('b', 2), ('b', 2)])
            db.commit()
            db.close()
            stats = r2_timing.read_db_stats(path)
            self.assertEqual((stats['full_vectors'], stats['full_passages'], stats['distinct_passage_vectors']), (2, 3, 2))
            self.assertTrue(stats['coverage_complete'])
            db = sqlite3.connect(path)
            db.execute('INSERT INTO full_passages VALUES(?,?)', ('b', 99))
            db.commit()
            db.close()
            stats = r2_timing.read_db_stats(path)
            self.assertEqual(stats['unlinked_passages'], 1)
            self.assertFalse(stats['coverage_complete'])


class ModelFiles(unittest.TestCase):
    def test_fetch_files_are_the_pinned_hashes(self):
        files = compare_versions.load_fetch_files(ROOT)
        self.assertEqual(set(files), {'onnx/model_quantized.onnx', 'tokenizer.json'})
        self.assertEqual(files['onnx/model_quantized.onnx'], '66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc')
        self.assertEqual(files['tokenizer.json'], 'b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441')


if __name__ == '__main__':
    unittest.main()
