"""Synthetic laboratory edits. Check visible actions, provenance and next steps."""
import test_handoff as fixtures


class LabEdits(fixtures.Handoff):
    def put(self, first, update=None, sid='codex:lab'):
        turns = [('user', first), ('assistant', '好的。')]
        if update:
            turns.extend([('user', update), ('assistant', '好的。')])
        self.talk(sid, fixtures.MINE, '合成实验', turns, fixtures.T0)

    def check(self, wanted, replaced=(), query=''):
        for mode in ('brief', 'full'):
            rows = self.draft(('codex:lab',), query=query, mode=mode)['sections']
            for group in ('current', 'next'):
                texts = [item['text'] for item in rows[group] if item['checked']]
                self.assertEqual(len(texts), len(wanted), (group, texts))
                for parts in wanted:
                    self.assertEqual(sum(all(token in text for token in parts) for text in texts),
                                     1, (parts, texts))
            for word in replaced:
                self.assertTrue(any(word in item['text'] for item in rows['superseded']), word)
                for group in ('current', 'next', 'pending', 'unclassified'):
                    self.assertFalse(any(word in item['text'] for item in rows[group]), (group, word))
            self.assertFalse(rows['unclassified'], [x['text'] for x in rows['unclassified']])
            self.assertFalse(rows['pending'])
        return rows

    def test_legend_also_revoked(self):
        self.put('请把坐标轴字体设为宋体，图例放右下角。', '宋体不用了，改用黑体；图例也不要了。')
        self.check([('黑体',)], ['宋体', '图例放右下角'])

    def test_named_width_and_height_withdrawal(self):
        answer = '图宽不要 183 mm 了，改成 89 mm；图高取消。'
        self.put('请把图宽设为 183 mm，图高设为 60 mm。', answer)
        rows = self.check([('图宽','89 mm')], ['183 mm', '60 mm'])
        for e in rows['current'][0]['evidence']:
            self.assertTrue(answer.startswith(e['quote'], e['offset']))
        self.check([('图宽','89 mm')], ['183 mm'], '图宽 PDF')

    def test_refine_with_units_on_each_bound(self):
        self.put('先在 2θ 12° 到 58° 范围内精修，然后再扣背景。')
        rows = self.check([('2θ','12°','58°','精修'), ('扣背景',)])
        self.assertIn('精修', rows['next'][0]['text'])

    def test_temperature_and_axis_units(self):
        self.put('温度只取 4 ℃ 到 8 ℃；横轴只留 300 nm 到 700 nm。')
        self.check([('温度','4 ℃','8 ℃'), ('横轴','300 nm','700 nm')])

    def test_two_distinct_ranges_changed(self):
        answer = '横轴不要 20–50 了，改为 30–60；2θ 精修范围收紧到 15–55°。'
        self.put('横轴只留 20–50；2θ 精修范围取 10–80°。', answer)
        rows=self.check([('横轴','30–60'), ('2θ','15–55°')], ['20–50','10–80°'])
        for row in rows['current']:
            self.assertTrue(any(answer.startswith(e['quote'], e['offset'])
                                for e in row['evidence']))
        self.check([('横轴','30–60')], ['20–50'], '横轴 PDF')

    def test_only_cancel_the_identified_dimension(self):
        self.put('图宽设为 80 mm，图高设为 80 mm。','图高也取消吧。')
        self.check([('图宽','80 mm')], ['图高设为 80 mm'])

    def test_signed_interval_with_explicit_units(self):
        self.put('温度范围只取 −5.5 °C 至 2 °C。')
        self.check([('温度','−5.5 °C','2 °C')])

    def test_observation_and_question_do_not_become_orders(self):
        self.put('之前的温度只取 4 ℃ 到 8 ℃。先在 2θ 12° 到 58° 范围内精修吗？')
        self.assertFalse(self.draft(('codex:lab',), query='')['sections']['current'])

    def test_correction_without_visible_original(self):
        self.put('图宽不要 180 mm 了，改为 87 mm。')
        self.check([('图宽','87 mm')])

    def test_correction_with_different_dash(self):
        self.put('横轴只留 10–40。','横轴不要 10-40 了，改为 20–30。')
        self.check([('横轴','20–30')], ['10–40'])

    def test_cancel_provisional_dimension(self):
        self.put('图宽先按 80 mm。','图宽取消。')
        self.check([], ['图宽先按 80 mm'])

    def test_independent_figure_labels(self):
        self.put('图1：图宽设为 80 mm。图2：图宽设为 98 mm。','图2：图宽改成 90 mm。')
        self.check([('图1','80 mm'), ('图2','90 mm')], ['98 mm'])
