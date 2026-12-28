"""Synthetic regression for user orders and mixed-topic drafts."""
from test_handoff import Handoff, MINE, SAME_NAME, T0, DAY


class LabDraft(Handoff):
    def put(self, *messages, sid='codex:lab', cwd=MINE, when=T0):
        self.talk(sid, cwd, '测试', [(('user', 'assistant')[i % 2], text)
                                    for i, text in enumerate(messages)], when)

    def preview(self, query='', mode='brief', **kwargs):
        return self.draft(('codex:lab',), query, mode=mode, **kwargs)

    def assert_orders(self, messages, fields):
        self.put(*messages)
        for mode in ('brief','full'):
            result = self.preview(mode=mode)
            rows = result['sections']['current']
            steps = result['sections']['next']
            self.assertEqual(len(rows), len(fields), rows)
            self.assertEqual(len(steps), len(fields), steps)
            for parts in fields:
                for items in (rows, steps):
                    self.assertEqual(sum(item['checked'] and all(w in item['text'] for w in parts)
                                         for item in items), 1, (parts, items))
            for row in rows:
                e = row['evidence'][0]
                self.assertTrue(messages[0].startswith(e['quote'], e['offset']))
            self.assertFalse(result['sections']['unclassified'])

    def test_ranges(self):
        self.assert_orders(['区间复核：横轴只留 20–50；图宽设为 89–183 mm；温度取 25–37 °C。'],
                           [('横轴','20–50'),('图宽','89–183'),('温度','25–37')])

    def test_axis_with_export(self):
        self.assert_orders(['实验室墙报：请把图例改为英文，横轴范围设成 25–85，并导出 PDF。'],
                           [('图例','英文'),('横轴','25–85'),('PDF',)])

    def test_refinement(self):
        self.assert_orders(['扣背景复核：XRD 数据请先扣背景，再在 2θ 10–80° 范围内精修，图注写明 n=3，字体用宋体，报告不超过 2 页。'],
                           [('扣背景',),('2θ','10–80°','精修'),('图注','n=3'),('字体','宋体'),('2','页')])

    def test_move_and_limit(self):
        self.assert_orders(['图例复核：请把图例挪到上方，别挡住 520 cm⁻¹ 的峰。'],
                           [('图例','挪到上方'),('别挡住','520')])

    def test_signed_values_and_different_verbs(self):
        self.assert_orders(['纵轴范围设成 -1.5 至 2.0，图例移至左下角。温度只取 −15 到 0 ℃。'],
                           [('纵轴','-1.5 至 2.0'),('图例','左下角'),('温度','−15 到 0')])

    def test_background_and_questions_are_not_actions(self):
        for num,text in enumerate(('温度取 25–37 °C 合适吗？','图例挪到右侧会更好吗？',
                                   '上次横轴只留 20–50。','这两组实验的温度分别是 20–25 °C 和 25–30 °C。',
                                   '他建议图例移至左下角。','如果温度取 25–37 °C，结果会怎样？')):
            sid = 'codex:b'+str(num)
            self.put(text,sid=sid)
            self.assertFalse(self.draft((sid,),query='')['sections']['current'],text)

    def test_builtin_plus_dimension_preserves_evidence_and_scope(self):
        q, a = '图注案例寅：图宽到底应该设成 89 mm 还是 183 mm？', '图注案例寅：那就按 183 mm。'
        self.put(q,'双栏用 183 mm。',a,'好。','图注用宋体。')
        self.put('图宽设为 42 mm。',sid='codex:b',when=T0+DAY)
        self.put('请导出 PDF。图宽设为 22 mm。',sid='codex:c',cwd=SAME_NAME)
        for query in ('图宽 PDF','图宽 格式','图宽',''):
            for mode in ('brief','full'):
                r = self.preview(query,mode)
                if query:
                    self.assertEqual([i['text'] for i in r['sections']['current']],['图宽按 183 mm'])
                item = next(i for i in r['sections']['current'] if '183' in i['text'])
                self.assertEqual([e['quote'] for e in item['evidence']],[a,q])
                self.assertNotIn('22 mm',r['markdown'])
        for query in ('PDF','图高 PDF','格式'):
            self.assertFalse(self.preview(query)['sections']['current'])
        self.assertFalse(self.preview('图宽 PDF',scope={'since':T0+2000})['sections']['current'])

    def test_format_and_width_do_not_pull_in_unrelated_clauses(self):
        self.put('图宽设为 80 mm，图注用宋体，并导出 PDF。')
        result=self.preview('图宽 PDF')
        current=[item['text'] for item in result['sections']['current']]
        self.assertEqual(len(current),2,current)
        self.assertFalse(any('宋体' in item for item in current))
        self.assertTrue(any('80 mm' in item for item in current))
        self.assertTrue(any('PDF' in item for item in current))

    def test_optional_followup_is_not_an_answer(self):
        self.put('跨会话甲复核：图宽到底应该设成 89 mm 还是 183 mm？','双栏建议用 183 mm。')
        self.put('跨会话乙复核：图宽按 183 mm。',sid='codex:b',when=T0+1200000)
        result=self.preview()
        self.assertFalse(result['sections']['current'])
        rows=result['sections']['related']
        self.assertEqual(len(rows),1)
        self.assertFalse(rows[0]['checked'])
        self.assertIn('图宽按 183 mm',rows[0]['text'])
        self.assertNotIn('183 mm',result['markdown'])
        self.assertFalse(self.preview('图宽 PDF')['sections']['current'])

    def test_ambiguous_answer_is_actionable_but_unchecked(self):
        self.put('图宽和图高各是多少？','请给出尺寸。','那就按 10 cm。')
        for topic in ('','图宽 PDF'):
            result=self.preview(topic)
            self.assertFalse(result['markdown'])
            rows=result['sections']['unclassified']
            self.assertEqual(len(rows),1)
            self.assertIn('待确认',rows[0]['note'])
            self.assertFalse(rows[0]['checked'])

    def test_builtin_does_not_restore_withdrawn_value(self):
        self.put('图宽先按 183 mm。','好的。','不要 183 mm 了，还是按 89 mm。')
        for query in ('图宽 PDF','图宽'):
            rows=self.preview(query)['sections']
            self.assertEqual([i['text'] for i in rows['current']],['图宽按 89 mm'])
            self.assertEqual(len(rows['next']),1)
            self.assertIn('89 mm',rows['next'][0]['text'])

    def test_font_filter_respects_revisions(self):
        self.put('请把字体设为宋体，图例靠右。','好的。','宋体不用了，改用黑体；图例取消吧。')
        for query in ('字体 PDF','字体'):
            rows=self.preview(query)['sections']
            self.assertEqual(len(rows['current']),1,rows['current'])
            self.assertIn('黑体',rows['current'][0]['text'])
            self.assertNotIn('宋体',rows['current'][0]['text'])

    def test_two_quantities_with_topic(self):
        self.put('请导出 2 份 PDF，另请只导出 1 份 PDF。')
        for query in ('PDF','格式','图宽 PDF'):
            rows=self.preview(query)['sections']
            self.assertEqual(len(rows['current']),1)
            item=rows['current'][0]
            self.assertIn('1 份',item['text'])
            self.assertNotIn('2 份',str(item['evidence']))
