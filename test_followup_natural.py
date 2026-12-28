"""Natural dialogue regressions on synthetic sources only."""
import test_handoff as fx


class Natural(fx.Handoff):
    def seed(self,*messages):
        self.talk('codex:natural',fx.MINE,'排版讨论',
                  [('user' if i%2==0 else 'assistant',body) for i,body in enumerate(messages)],fx.T0)
        self.messages=messages

    def verify(self,expected,topic=''):
        for mode in ('brief','full'):
            parts=self.draft(sessions=['codex:natural'],mode=mode,query=topic)['sections']
            now=parts['current']
            self.assertCountEqual([item['text'] for item in now],expected)
            self.assertEqual(sum(bool(i['checked']) for i in parts['next']),len(expected))
            for item in now:
                for e in item['evidence']:
                    self.assertTrue(any(t.startswith(e['quote'],e['offset']) for t in self.messages[::2]))
                    self.assertEqual(e['role'],'user')
        return parts

    def ambiguous(self):
        item,=self.verify([])['unclassified']
        self.assertFalse(item['checked'])
        return item

    def test_tentative(self):
        self.seed('图宽和图高各留多少？','都能调。','暂时先用 73 mm 吧。')
        self.ambiguous()

    def test_pause(self):
        self.seed('图宽和图高还没定吧？','是的。','嗯，那就先按 96 mm 来吧。')
        self.ambiguous()

    def test_ack(self):
        hint='一个 61 mm，另一个 134 mm。'
        self.seed('图宽和图高各留多少？',hint,'嗯……先这样吧。')
        self.assertIn(('assistant',hint),[(e['role'],e['quote']) for e in self.ambiguous()['evidence']])

    def test_change(self):
        self.seed('图宽先按 120 mm 吧。','好的。','嗯……还是改成 150 mm 吧。')
        for topic in ('','图宽'):
            parts=self.verify(['图宽按 150 mm'],topic)
            self.assertTrue(any('120' in i['text'] for i in parts['superseded']))
            self.assertEqual(len(parts['current'][0]['evidence']),2)

    def test_bare_answer(self):
        self.seed('图宽到底设成 90 mm 还是 180 mm？','双栏用 90 mm。','180。')
        for topic in ('','图宽'):
            self.assertEqual(len(self.verify(['图宽按 180 mm'],topic)['current'][0]['evidence']),2)

    def test_no_field_guess(self):
        self.seed('图高 66 mm，图宽 130 mm。','好的。','嗯……改成 95 mm 吧。')
        parts=self.verify(['图高 66 mm','图宽 130 mm'])
        self.assertFalse(parts['unclassified'][0]['checked'])

    def test_reaffirm_size(self):
        self.seed('图注字号 7 pt。','我建议图例字号用 11 pt。','还是按 7 pt。')
        for query in ('','字号'):
            self.verify(['图注字号 7 pt'],query)

    def test_reaffirm_distinct(self):
        self.seed('图高用 39 mm。','建议图宽 128 mm。','嗯，那还是用 39 mm 吧。')
        self.verify(['图高用 39 mm'])

    def test_reaffirm_multi_target_needs_review(self):
        self.seed('图高 55 mm，图宽 55 mm。','可以。','还是按 55 mm。')
        parts=self.verify(['图高 55 mm','图宽 55 mm'])
        self.assertTrue(any('还是按' in i['text'] and not i['checked'] for i in parts['unclassified']))

    def test_no_unique_unit(self):
        self.seed('图宽用 15 mm 还是 15 cm？','建议 15 mm。','15。')
        self.verify([])

    def test_no_number_from_advice(self):
        self.seed('图宽用 90 mm 还是 180 mm？','建议 105 mm。','105。')
        self.verify([])

    def test_no_unsafe_change(self):
        self.seed('图宽用 120 mm。','好的。','嗯……改成 9 pt 吧。')
        self.verify(['图宽用 120 mm'])

    def test_joint(self):
        self.seed('图宽到底设成 90 mm 还是 180 mm？图要 TIFF 还是 PNG？',
                  '建议用 PNG，宽度 90 mm 更稳妥。','不合适，选 180 mm，PNG。')
        self.joint('图宽按 180 mm','PNG')

    def test_joint_bare(self):
        self.seed('图高到底用 55 mm 还是 77 mm？图要 SVG 还是 PDF？','双栏可选用 77 mm。','77 mm，PDF。')
        self.joint('图高按 77 mm','PDF')

    def joint(self,value,fmt):
        for topic,items in [('',[value,fmt]),(value[:2],[value]),('格式',[fmt])]:
            self.assertFalse(self.verify(items,topic)['pending'])

    def test_joint_answer_outside_the_offered_choices(self):
        self.seed('图高用 55 mm 还是 77 mm？图要 SVG 还是 PDF？','我建议 PNG。','77 mm，PNG。')
        for mode in ('brief','full'):
            parts=self.draft(sessions=['codex:natural'],mode=mode,query='')['sections']
            self.assertCountEqual([i['text'] for i in parts['current']],['图高按 77 mm','PNG'])
            self.assertFalse(parts['pending'])

    def test_measurement_in_lab_notes(self):
        self.seed('温度 24 ℃。')
        self.verify([])

    def test_unrelated_number(self):
        self.seed('图宽用 85 mm 还是 170 mm？','好的。','请核对表头。','好的。','170。')
        self.verify(['请核对表头'])

    def test_no_inferred_background(self):
        self.seed('上一版图高 50 mm。','好的。','要是图宽设成 128 mm，排版会不会太挤？')
        self.verify([])

    def test_labeled_dimensions(self):
        self.seed('图宽 130 mm，图要 PDF。','另外建议把附图导出 PNG。','就这样，PDF。')
        parts=self.verify(['图宽 130 mm','图要 PDF'])
        self.assertTrue(any('PNG' in i['text'] and not i['checked'] for i in parts['pending']))
        self.assertFalse(any('PNG' in i['text'] for i in parts['next']))
        extra,=[i for i in parts['pending'] if 'PNG' in i['text']]
        again=self.draft(sessions=['codex:natural'],mode='brief',query='',include=[extra['id']])
        self.assertTrue(any(i['checked'] and 'PNG' in i['text'] and '确认' in i['text']
                            for i in again['sections']['next']))
        self.assertFalse(any('PNG' in i['text'] for i in again['sections']['current']))

    def test_discourse(self):
        self.seed('嗯……那图宽就按 126 mm 吧，图高用 62mm 就行。')
        self.verify(['嗯……那图宽就按 126 mm 吧','图高用 62mm 就行'])

    def test_retract(self):
        self.seed('图宽 140 mm，图高 70 mm。','好的。','图高取消吧，图宽还是 140 mm。')
        self.verify(['图宽还是 140 mm'])

    def test_equal_sizes(self):
        self.seed('图注字号 10 pt，图例字号 10 pt。','好的。','图注字号改成 12 pt 吧。')
        self.verify(['图注字号改成 12 pt 吧','图例字号 10 pt'])