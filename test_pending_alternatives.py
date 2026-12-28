"""Synthetic regressions for a question with multiple possible answers."""
import re

import test_handoff as fx


QUESTION = '图要 SVG 还是 PDF？'
ANSWER = '建议导出 PDF。'


class PendingAlternatives(fx.Handoff):
    def test_one_question_with_one_suggestion(self):
        self.talk('kimi:old', fx.MINE, '选格式', [('user', QUESTION), ('assistant', ANSWER)], fx.T0)
        result = self.draft(sessions=['kimi:old'])
        self.assertEqual(self.values(result, 'current'), [])
        pending, = result['sections']['pending']
        self.assertEqual(pending['text'], QUESTION)
        self.assertCountEqual(pending['values'], ['SVG', 'PDF'])
        self.assertEqual(self.quotes(result, 'pending'), [QUESTION, ANSWER])
        self.assertEqual(pending['evidence'][1]['kind'], '助手建议')
        self.assertEqual([i['text'] for i in result['sections']['next']], ['先向用户确认：' + QUESTION])
        for section in ('待确认事项', '下一步'):
            body = result['markdown'].split('## ' + section)[1].split('## ')[0]
            # Source quotations also contain the original question.
            numbered = re.findall(r'^\d+\. (.*)$', body, re.M)
            self.assertEqual(len(numbered), 1)
            self.assertIn(QUESTION, numbered[0])
        confirmed = self.draft(sessions=['kimi:old'], decisions={pending['id']: 'confirm'})
        self.assertEqual(confirmed['sections']['current'], [])
        self.assertEqual(self.quotes(confirmed, 'pending'), [QUESTION, ANSWER])
        rejected = self.draft(sessions=['kimi:old'], decisions={pending['id']: 'reject'})
        self.assertEqual(rejected['sections']['pending'], [])
        self.assertEqual(rejected['sections']['current'], [])

    def test_confirm_without_selection_does_not_pick_both(self):
        self.talk('kimi:old', fx.MINE, '选格式', [('user', QUESTION)], fx.T0)
        pending, = self.draft(sessions=['kimi:old'])['sections']['pending']
        after = self.draft(sessions=['kimi:old'], decisions={pending['id']: 'confirm'})
        self.assertEqual(after['sections']['current'], [])
        self.assertEqual([i['id'] for i in after['sections']['pending']], [pending['id']])
        self.assertTrue(pending['alternatives'])

    def test_same_words_in_different_sessions_stay_separate(self):
        for sid, answer in [('kimi:old', ANSWER), ('codex:new', '建议导出 SVG。')]:
            self.talk(sid, fx.MINE, '选格式', [('user', QUESTION), ('assistant', answer)], fx.T0)
        pending = self.draft()['sections']['pending']
        self.assertEqual(len({i['id'] for i in pending}), 2)
        for item in pending:
            self.assertEqual(len(item['evidence']), 2)
            self.assertEqual(len({e['session'] for e in item['evidence']}), 1)

    def test_unrelated_suggestion_remains_actionable(self):
        self.talk('kimi:old', fx.MINE, '选格式', [('user', QUESTION)], fx.T0)
        self.talk('codex:new', fx.MINE, '另一个建议', [('assistant', ANSWER)], fx.T0)
        pending = self.draft()['sections']['pending']
        self.assertEqual(len(pending), 2)
        suggestion, = [i for i in pending if not i.get('alternatives')]
        self.assertEqual(suggestion['values'], ['PDF'])
        self.assertEqual([e['quote'] for e in suggestion['evidence']], [ANSWER])
        chosen = self.draft(decisions={suggestion['id']: 'confirm'})
        self.assertEqual(self.values(chosen, 'current'), [['PDF']])

    def test_explicit_choice_still_settles_question(self):
        self.talk('kimi:old', fx.MINE, '选格式', [
            ('user', QUESTION), ('assistant', ANSWER), ('user', '只交 SVG。')], fx.T0)
        draft = self.draft(sessions=['kimi:old'])
        self.assertEqual(self.values(draft, 'current'), [['SVG']])
        self.assertEqual(draft['sections']['pending'], [])
