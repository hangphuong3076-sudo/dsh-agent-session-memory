"""Synthetic cases for resolving explicit choices against a user's preceding turn."""
from test_handoff import Handoff, MINE, T0


class Choice(Handoff):
    def dialog(self, first, answer, suggestion='收到。', sid='codex:one'):
        self.talk(sid, MINE, '合成对话', [('user', first), ('assistant', suggestion), ('user', answer)], T0)

    def view(self, sid='codex:one', **opts):
        return self.draft(sessions=(sid,), query='', **opts)['sections']

    def test_font_is_the_users_choice(self):
        q = '字体复核：图注里的字体该用宋体还是黑体？'
        a = '那就宋体。'
        self.dialog(q, a, '用黑体。')
        for mode in ('brief', 'full'):
            rows = self.view(mode=mode)
            self.assertEqual([x['text'] for x in rows['current']], ['图注字体用宋体'])
            self.assertEqual([e['quote'] for e in rows['current'][0]['evidence']], [a, q])
            self.assertIn('图注字体用宋体', rows['next'][0]['text'])
            self.assertFalse(rows['unclassified'])

    def test_choice_cannot_be_a_substring_or_a_third_partys_reply(self):
        for n, reply in enumerate(('那就宋体。', '导师说：那就黑体。', '那就黑体吗？', '好的。')):
            sid = 'codex:f'+str(n)
            self.dialog('标题字体用华文宋体还是黑体？', reply, '建议黑体。', sid)
            self.assertFalse(self.view(sid)['current'])

    def test_font_names_and_implicit_font_subject(self):
        for n, (q, a, expected) in enumerate([
            ('图例该用宋体还是黑体？', '那就按黑体吧。', '图例字体用黑体'),
            ('标题字体用 Times New Roman 还是 Arial？', '那就用 Times New Roman。', '标题字体用Times New Roman'),
        ]):
            sid = 'codex:name'+str(n)
            self.dialog(q,a,sid=sid)
            rows = self.view(sid)
            self.assertEqual([x['text'] for x in rows['current']],[expected])

    def test_dual_choice_ids_quotes_and_selection(self):
        q = '宽高复核：图宽到底设成 89 mm 还是 183 mm，图高到底设成 50 mm 还是 70 mm？'
        a = '都按双栏：183 mm 和 70 mm。'
        self.dialog(q, a, '双栏用 183 mm 和 70 mm。')
        for mode in ('brief', 'full'):
            rows = self.view(mode=mode)
            items = {x['text']:x for x in rows['current']}
            self.assertEqual(set(items), {'图宽按 183 mm', '图高按 70 mm'})
            self.assertEqual(len({x['id'] for x in rows['current']}), 2)
            for x in items.values():
                self.assertTrue(x['checked'])
                self.assertEqual([e['quote'] for e in x['evidence']], [a, q])
                for e in x['evidence']:
                    state = self.op('evidence', session=e['session'], reference=e['reference'],
                                    offset=e['offset'], quote=e['quote'])['position']['state']
                    self.assertEqual(state, 'exact')
            hidden = self.view(mode=mode, exclude=[items['图宽按 183 mm']['id']])
            self.assertEqual([x['text'] for x in hidden['current'] if x['checked']], ['图高按 70 mm'])
            steps = [x['text'] for x in hidden['next'] if x['checked']]
            self.assertEqual(len(steps), 1)
            self.assertIn('图高按 70 mm', steps[0])

    def test_dual_choice_uses_unique_values_not_position(self):
        self.dialog('图宽要 80 mm 还是 90 mm，图高要 40 mm 还是 50 mm？', '就用 50mm 和 80mm。')
        self.assertCountEqual([x['text'] for x in self.view()['current']], ['图宽按 80mm','图高按 50mm'])

    def test_unresolved_choices_are_not_selected(self):
        for i, (q, a) in enumerate([
            ('图宽设成 89 mm 还是 183 mm，图高设成 89 mm 还是 183 mm？', '那就按 89 mm 和 183 mm。'),
            ('图宽设成 89 mm 还是 183 mm，图高设成 50 mm 还是 70 mm？', '都按双栏：183 mm 和 60 mm。'),
            ('图例字体和标题字体都用黑体还是宋体？', '那就黑体。'),
        ]):
            sid = 'codex:u'+str(i)
            self.dialog(q,a,sid=sid)
            rows = self.view(sid)
            self.assertFalse(rows['current'])
            self.assertFalse(rows['next'])
            self.assertEqual(len(rows['unclassified']),1)
            self.assertFalse(rows['unclassified'][0]['checked'])
            self.assertIn('待确认', rows['unclassified'][0]['note'])

    def test_old_measurement_is_replaced_and_subject_survives(self):
        self.dialog('宽度撤回复核：图宽先按 183 mm。','不要 183 mm 了，还是按 89 mm。')
        rows = self.view()
        self.assertEqual([x['text'] for x in rows['current']], ['图宽按 89 mm'])
        self.assertEqual(len(rows['superseded']),1)
        self.assertIn('183 mm', rows['superseded'][0]['text'])
        self.assertEqual(len(rows['next']),1)
        self.assertIn('图宽按 89 mm',rows['next'][0]['text'])

    def test_unambiguous_dimension_order_only(self):
        for n, line in enumerate(('图宽按 183 mm。','跨会话乙复核：图宽按 183 mm。','导师说：图宽按 183 mm。','原来图宽按 183 mm。')):
            sid='codex:d'+str(n)
            self.talk(sid, MINE, '尺寸', [('user',line)], T0)
            self.assertEqual(bool(self.view(sid)['current']),n<2)
