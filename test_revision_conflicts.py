"""Extra count checks using synthetic project peers and source filenames."""
from test_handoff import Handoff, MINE, T0


class ProjectCopies(Handoff):
    def subject(self, other, delta=0):
        self.talk('codex:q', MINE, '稿件', [('user', '请导出 2 份 PDF。另请只导出 1 份 PDF。')], T0)
        self.talk('codex:b', MINE, '光谱', [('user', other)], T0 + delta)

    def test_viewing_input_is_not_exporting_it(self):
        self.subject('用硅片 520.7 峰校准，先看 calib.csv。')
        for mode in ('brief','full'):
            d = self.draft(sessions=['codex:q'], query='', mode=mode)['sections']
            self.assertFalse(d['conflicts'])
            self.assertEqual([x['text'] for x in d['current']], ['另请只导出 1 份 PDF'])
            self.assertIn('1 份 PDF',d['next'][0]['text'])
            own = self.draft(sessions=['codex:b'], query='', mode=mode)['sections']
            self.assertTrue(any('校准' in x['text'] for x in own['current']), own)
            self.assertFalse(any('CSV' in x['values'] for x in own['current']))

    def test_input_in_later_session_and_output_named_file(self):
        self.subject('用内标峰校准，先查看 原谱.csv。', 60000)
        d = self.draft(sessions=['codex:q'], query='')['sections']
        self.assertEqual([x['text'] for x in d['current']], ['另请只导出 1 份 PDF'])
        self.talk('codex:c', MINE, '成图', [('user','请导出 final.svg。')], T0+120000)
        out=self.draft(sessions=['codex:c'],query='')['sections']
        self.assertTrue(any('SVG' in x['values'] for x in out['current']))

    def test_unsettled_format_conflict_shows_only_the_valid_count(self):
        self.subject('请导出 CSV。',60000)
        for mode in ('brief','full'):
            d = self.draft(sessions=['codex:q'], query='',mode=mode)['sections']
            self.assertFalse(d['current'])
            self.assertEqual(len(d['conflicts']),1)
            for name in ('next','conflicts'):
                item=d[name][0]
                self.assertIn('1 份 PDF',item['text'])
                self.assertIn('CSV',item['text'])
                self.assertNotIn('2 份',item['text'])
            self.assertEqual(len(d['superseded']),1)
            self.assertIn('2 份 PDF',d['superseded'][0]['text'])
            for side in d['conflicts'][0]['sides']:
                self.assertFalse(any('2 份' in e['quote'] for e in side['evidence']))
