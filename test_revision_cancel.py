"""Counted exports and withdrawal of a named setting, with synthesized conversations only."""
from test_handoff import Handoff, MINE, T0


class Revisions(Handoff):
    def turns(self, *texts, sid='codex:one'):
        self.talk(sid, MINE, '合成试验', [('user', text) if i%2==0 else ('assistant', text)
                                       for i,text in enumerate(texts)], T0)

    def sections(self, **kw):
        return self.draft(sessions=['codex:one'], query='', **kw)['sections']

    def test_revoked_font_and_legend_cannot_become_actions(self):
        self.turns('撤回复核：请把字体设为宋体，图例靠右。','好的。','宋体不用了，改用黑体；图例取消吧。')
        for mode in ('brief','full'):
            result=self.sections(mode=mode)
            for name in ('current','next'):
                rows=result[name]
                self.assertEqual(len(rows),1,rows)
                self.assertIn('黑体',rows[0]['text'])
                self.assertNotRegex(rows[0]['text'],'图例|宋体')
                self.assertTrue(rows[0]['checked'])
            self.assertFalse(result['unclassified'])
            self.assertEqual({s['replaced_by'][0]['quote'] for s in result['superseded']},
                             {'宋体不用了','图例取消吧。'})

    def test_retract_only_matching_property(self):
        self.turns('图注用黑体，标题用宋体，图例放在左侧。','好的。','黑体不需要了，取消图例。')
        result=self.sections()
        self.assertEqual([r['text'] for r in result['current']],['标题用宋体'])
        self.assertFalse(result['unclassified'])

    def test_retract_named_addition_after_location(self):
        self.turns('图中请加一条参考线，图中请加一条拟合线。','好的。','参考线不用加了。')
        result=self.sections()
        self.assertEqual([r['text'] for r in result['current']],['图中请加一条拟合线'])
        self.assertFalse(result['unclassified'])

    def test_conditional_or_quoted_withdrawal_does_not_cancel(self):
        for n,reply in enumerate(('如果不适合，宋体不用了。','宋体不用了吗？','老师说宋体不用了。')):
            sid=f'codex:{n}'
            self.turns('标题用宋体。','好的。',reply,sid=sid)
            result=self.draft(sessions=[sid],query='')['sections']
            self.assertIn('标题用宋体',[r['text'] for r in result['current']])

    def test_same_message_latest_quantity_owns_only_its_evidence(self):
        for n,sep in enumerate(('。','；','，')):
            sid=f'codex:{n}'
            text='数量矛盾复核：请导出 2 份 PDF'+sep+'另请只导出 1 份 PDF。'
            self.turns(text,sid=sid)
            for mode in ('brief','full'):
                result=self.draft(sessions=[sid],query='',mode=mode)['sections']
                for name in ('current','next'):
                    rows=result[name]
                    self.assertEqual(len(rows),1,rows)
                    self.assertIn('1 份 PDF',rows[0]['text'])
                    self.assertNotIn('2 份',rows[0]['text'])
                    self.assertEqual([e['quote'] for e in rows[0]['evidence']],['另请只导出 1 份 PDF。'])
                    self.assertEqual(rows[0]['evidence'][0]['offset'],text.index('另请'))
                self.assertFalse(result['unclassified'])
                self.assertEqual(len(result['superseded']),1)
                self.assertIn('2 份 PDF',result['superseded'][0]['text'])

    def test_later_turn_quantity_supersedes_previous_count(self):
        self.turns('数量复核：请导出 2 份 PDF。','好的。','改成只要 1 份 PDF。')
        r=self.sections()
        self.assertEqual([i['text'] for i in r['current']],['只要 1 份 PDF'])
        self.assertEqual([e['quote'] for i in r['current'] for e in i['evidence']],['改成只要 1 份 PDF。'])

    def test_different_deliverables_and_additions_survive(self):
        for n,text in enumerate(('图1请导出 2 份 PDF。图2请导出 1 份 PDF。',
                                 '请导出 2 份 PDF。再导出 1 份 PDF。')):
            sid=f'codex:{n}'
            self.turns(text,sid=sid)
            r=self.draft(sessions=[sid],query='')['sections']
            self.assertEqual(len(r['current']),2,r['current'])
            self.assertEqual(len(r['next']),2)
            self.assertFalse(r['superseded'])

    def test_sole_count_replaces_previous_base_and_addition(self):
        self.turns('请导出 2 份 PDF。再导出 1 份 PDF。','好。','只导出 4 份 PDF。')
        for query in ('','PDF'):
            r=self.draft(sessions=['codex:one'],query=query)['sections']
            self.assertEqual([i['text'] for i in r['current']],['只导出 4 份 PDF'])
            self.assertEqual(len(r['superseded']),2)
            self.assertFalse(r['unclassified'])

    def test_explicit_format_topic_obeys_new_count(self):
        self.turns('数量矛盾复核：请导出 2 份 PDF。另请只导出 1 份 PDF。','好。')
        for mode in ('brief','full'):
            r=self.draft(sessions=['codex:one'],query='PDF',mode=mode)['sections']
            self.assertEqual([i['text'] for i in r['current']],['另请只导出 1 份 PDF'])
            self.assertEqual(len(r['current'][0]['evidence']),1)
            self.assertFalse(r['unclassified'])
