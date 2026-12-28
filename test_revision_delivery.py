"""Regression coverage of new project dialogues, on synthetic data only."""
from test_handoff import Handoff, MINE, T0


class Edits(Handoff):
    def check_draft(self, questions, want, ban=()):
        turns = [('assistant' if i%2 else 'user', q) for i,q in enumerate(questions)]
        self.talk('codex:a', MINE, '交付要求', turns, T0)
        for mode in ('brief','full'):
            d = self.draft(sessions=['codex:a'],query='',mode=mode)['sections']
            for part in ['current','next']:
                actual = [i['text'] for i in d[part] if i['checked']]
                self.assertEqual(len(actual),len(want),actual)
                for value in want:self.assertTrue(any(value in s for s in actual),actual)
                for value in ban:self.assertFalse(any(value in s for s in actual),actual)
        return d

    def test_independent_lettered_figures(self):
        self.check_draft(['图 A 导出 3 份 PDF。图 B 导出 4 份 PDF。'],['图 A 导出 3 份 PDF','图 B 导出 4 份 PDF'])

    def test_additional_count(self):
        self.check_draft(['请导出 4 份 PDF。','明白。','再追加 2 份 PDF。'],['4 份 PDF','2 份 PDF'])

    def test_font_order_removed(self):
        self.check_draft(['图例放在下方，字体设成黑体。','知道了。','图例取消吧。黑体不用了，换成楷体。'],['楷体'],['图例','黑体'])

    def test_concise_font_selection(self):
        d=self.check_draft(['图注字体用仿宋还是楷体？','两种都能显示。','选仿宋。'],['图注字体用仿宋'])
        self.assertEqual(len(d['current'][0]['evidence']),2)

    def test_height_with_suffix_withdrawal(self):
        d=self.check_draft(['把图高设为 107 mm。','明白。','107 mm 不用了，改为 73 mm。'],['图高按 73 mm'],['107 mm'])
        self.assertTrue(any('107 mm' in i['text'] for i in d['superseded']))

    def test_still_contextual(self):
        self.check_draft(['请把图宽设为 85 mm。','好。','另请把图高设为 115 mm。'],['85 mm','115 mm'])

    def test_new_font_revision_takes_precedence(self):
        self.check_draft(['请把图注字体设为黑体。','已经记下。','图注字体改成宋体。'],['宋体'],['黑体'])

    def test_english_font_revision_takes_precedence(self):
        self.check_draft(['先把字体设为 Cambria。','好的。','字体改成 Georgia。'],['Georgia'],['Cambria'])
