"""Regression tests for explicit choices, withdrawals and attributed measurements."""
import test_handoff as fx


class FollowupChoices(fx.Handoff):
    def seed(self, *messages):
        self.talk('codex:revision',fx.MINE,'排版讨论',
                  [('user' if i%2==0 else 'assistant',body) for i,body in enumerate(messages)],fx.T0)

    def view(self, query='', mode='brief'):
        return self.draft(sessions=['codex:revision'],query=query,mode=mode)['sections']

    def test_reply_rejects_advice_not_the_user_choice(self):
        question='图宽到底设成 120 mm 还是 160 mm？图要 PNG 还是 SVG？'
        answer='不用建议，就按 160 mm，SVG。'
        self.seed(question,'要编辑的话建议 SVG。图宽可以选 120 mm。',answer)
        for mode in ('brief','full'):
            for topic in ('','图宽 SVG','格式','图宽','PNG'):
                with self.subTest(topic=topic,mode=mode):
                    sections=self.view(topic,mode)
                    wanted={'图宽按 160 mm','SVG'}
                    if topic in ('格式','PNG'): wanted.remove('图宽按 160 mm')
                    if topic=='图宽': wanted.remove('SVG')
                    self.assertEqual({i['text'] for i in sections['current']},wanted)
                    self.assertFalse(sections['pending'])
                    self.assertEqual(len(sections['next']),len(wanted))
                    for i in sections['current']:
                        for e in i['evidence']:
                            self.assertTrue(any(t.startswith(e['quote'],e['offset']) for t in (question,answer)))
                            self.assertEqual(e['role'],'user')

    def test_different_format_closes_only_intervening_offer(self):
        self.seed('图宽到底设成 93 mm 还是 186 mm？图要 PDF 还是 SVG？',
                  '要编辑的话建议 SVG，宽度可以选 93 mm。','就按 186 mm，PDF。')
        for q in ('','图宽','格式','SVG','图宽 PDF'):
            parts=self.view(q)
            self.assertFalse(parts['pending'],q)
            self.assertFalse(any('SVG' in i['text'] for i in parts['next']))

    def test_keep_an_unrelated_offer(self):
        self.seed('图宽到底设成 93 mm 还是 186 mm？图要 PDF 还是 SVG？',
                  '附录建议导出 PNG。','就按 186 mm，PDF。','建议再做 SVG。')
        pending=self.view()['pending']
        self.assertTrue(any('PNG' in i['text'] for i in pending))
        self.assertTrue(any('SVG' in i['text'] for i in pending))

    def test_unassigned_numbers_show_source(self):
        hint='一个用 92 mm，另一个用 138 mm。'
        self.seed('图宽、图高各填多少？',hint,'先记下。')
        for topic in ('','图宽 PDF'):
            parts=self.view(topic)
            self.assertFalse(parts['current']+parts['next'])
            item,=parts['unclassified']
            self.assertFalse(item['checked'])
            self.assertIn(('assistant',hint),[(e['role'],e['quote']) for e in item['evidence']])
            for txt in ('92 mm','138 mm','待确认','助手'): self.assertIn(txt,item['note'])

    def test_casual_dimensions(self):
        self.seed('图宽就设成 177 mm 吧，图高用 66mm 就行。')
        parts=self.view()
        self.assertEqual(len(parts['current']),2)
        for key in ('current','next'):
            self.assertTrue(any('图宽' in i['text'] and '177 mm' in i['text'] for i in parts[key]))

    def test_negative_is_the_old_size(self):
        text='嗯……图注的字号还是用 11 pt 吧，不要再写 8 pt 了。'
        self.seed(text)
        for query in ('','字号'):
            parts=self.view(query)
            for key in ('current','next'):
                entry,=parts[key]
                self.assertRegex(entry['text'],r'图注.*字号.*11 pt')
                self.assertNotIn('8 pt',entry['text'])
            self.assertTrue(all(text.startswith(e['quote'],e['offset']) for e in parts['current'][0]['evidence']))

    def test_choice_replaces_earlier_value_without_hiding_other_target(self):
        self.seed('图注字号设为 9 pt，图例字号设为 9 pt。','好的。',
                  '图注字号还是用 12 pt 吧，别再用 9 pt 了。')
        parts=self.view()
        self.assertEqual(len(parts['current']),2)
        self.assertFalse(parts['pending'])
        for word,n in [('图注','12 pt'),('图例','9 pt')]:
            self.assertTrue(any(word in i['text'] and n in i['text'] for i in parts['current']))

    def test_not_an_order(self):
        self.seed('如果图宽就设成 111 mm 呢？','我先看一下。','同事建议图注的字号还是用 9 pt 吧。')
        self.assertFalse(self.view()['current'])

    def test_view_file_step(self):
        self.seed('请查看输入文件 raw_421.csv，核对 520.7 峰。')
        self.assertEqual({i['text'] for i in self.view()['next']},{'请查看输入文件 raw_421.csv','核对 520.7 峰'})

    def test_same_format_another_document_keeps_its_offer(self):
        self.seed('图宽到底设成 93 mm 还是 186 mm？图要 PDF 还是 SVG？',
                  '封面建议导出 SVG。','就按 186 mm，PDF。')
        pending=self.view()['pending']
        self.assertTrue(any('封面' in i['text'] and 'SVG' in i['text'] for i in pending))

    def test_ellipsis_spacing_and_comma_before_dimension(self):
        self.seed('嗯，标题的字号还是用 14 pt 吧，别再写成 10 pt 了。')
        parts=self.view()
        for key in ('current','next'):
            entry,=parts[key]
            self.assertRegex(entry['text'],r'标题.*字号.*14 pt')
            self.assertNotIn('10 pt',entry['text'])

    def test_old_size_on_different_object_is_not_silently_removed(self):
        self.seed('标题的字号就用 14 pt 吧，图例不要用 10 pt。')
        parts=self.view()
        self.assertTrue(any('14 pt' in i['text'] for i in parts['current']))
        self.assertTrue(any('图例' in i['text'] for name in ('current','pending','unclassified') for i in parts[name]))

    def test_short_joint_command(self):
        self.seed('图高设成 35 mm 还是 57 mm？图要 PDF 还是 SVG？',
                  '建议 PDF。','按 57 mm，SVG。')
        for q in ('','图高','格式','图高 SVG'):
            sections=self.view(q)
            want={'图高按 57 mm','SVG'}
            if q=='图高': want.remove('SVG')
            if q=='格式': want.remove('图高按 57 mm')
            self.assertEqual({i['text'] for i in sections['current']},want)
            self.assertFalse(sections['pending'])

    def test_short_joint_command_with_select(self):
        self.seed('图宽设成 106 mm 还是 162 mm？图要 SVG 还是 PDF？',
                  '建议 SVG。','选 106 mm，PDF。')
        sections=self.view()
        self.assertEqual({i['text'] for i in sections['current']},{'图宽按 106 mm','PDF'})
        self.assertFalse(sections['pending'])

    def test_bare_choice_never_invents_a_question(self):
        self.seed('外部参数仍在核对。','建议用 75 mm。','按 75 mm，SVG。')
        self.assertFalse(any('图宽' in i['text'] or '图高' in i['text'] for i in self.view()['current']))

    def test_keep_distinct_parts_of_the_artwork(self):
        self.seed('图宽选 92 mm 还是 116 mm？图要 SVG 还是 PDF？',
                  '建议将图例另存成 SVG。','按 116 mm，PDF。')
        pending=self.view()['pending']
        self.assertTrue(any('图例' in i['text'] and 'SVG' in i['text'] and not i['checked'] for i in pending))

    def test_report_metadata_is_not_an_order(self):
        self.seed('报告中的样品编号为 C333，报告原来的批次号是 ZA40。')
        sections=self.view()
        self.assertFalse(sections['current']+sections['next'])
        self.assertEqual(len(sections['unclassified']),2)

    def test_explicit_report_number_remains_an_order(self):
        self.seed('请报告原来的批次号。请记录样品编号 LK-26。')
        sections=self.view()
        self.assertEqual(len(sections['current']),2)
