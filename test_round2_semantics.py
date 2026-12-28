"""Round-2 semantic counterexamples: cancelled plans, conditional changes, proof, scoped extras and CSV->XLSX."""
import unittest

from test_handoff import Handoff, MINE, T0, DAY, QUESTION


def draft_case(turns, operations=(), query=QUESTION, mode='brief', **args):
    h = Handoff('runTest')
    h.setUp()
    try:
        turns = [(t if isinstance(t, tuple) else ('user', t)) for t in turns]
        h.talk('codex:s1', MINE, '独立合成测试', turns, T0, list(operations))
        return h.draft(sessions=args.pop('sessions', ('codex:s1',)), query=query, mode=mode, **args)
    finally:
        h.doCleanups()


def compare_case(sessions, a, b, query=''):
    h = Handoff('runTest')
    h.setUp()
    try:
        for sid, title, turns, when in sessions:
            h.talk(sid, MINE, title, turns, when, [])
        return h.op('pair_compare', a=a, b=b, query=query)
    finally:
        h.doCleanups()


class CancelledNextSteps(unittest.TestCase):
    def test_cancelled_publish_is_not_a_next_step(self):
        for mode in ('brief', 'full'):
            with self.subTest(mode=mode):
                result = draft_case(['下一步发布到 GitHub。', '取消发布。'], query='', mode=mode)
                texts = [item['text'] for item in result['sections']['next']]
                self.assertFalse(any('发布到 GitHub' in text for text in texts), texts)
                self.assertIn('取消发布', [item['text'] for item in result['sections']['current']])

    def test_cancelled_format_is_not_a_next_step(self):
        for first in ('下一步导出 PNG。', '先导出 PNG。'):
            for mode in ('brief', 'full'):
                with self.subTest(first=first, mode=mode):
                    result = draft_case([first, '改为只交 SVG，取消 PNG。'], mode=mode)
                    self.assertEqual([v for item in result['sections']['current'] for v in item['values']], ['SVG'])
                    texts = [item['text'] for item in result['sections']['next']]
                    self.assertFalse(any('PNG' in text for text in texts), texts)


class ConditionalChanges(unittest.TestCase):
    def test_conditional_change_waits_and_keeps_png(self):
        for text in ('仅当我确认后再把 PNG 改成 SVG。', '等我确认后再改为只交 SVG。', '确认后再改为只交 SVG。',
                     '只有当我确认后，才把 PNG 改成 SVG。', '如果投稿系统不收 PNG，就改为 SVG。'):
            with self.subTest(text=text):
                result = draft_case(['先导出 PNG。', text])
                current = [v for item in result['sections']['current'] for v in item['values']]
                pending = result['sections']['pending']
                next_texts = [item['text'] for item in result['sections']['next']]
                self.assertEqual(current, ['PNG'])
                self.assertEqual(result['sections']['superseded'], [])
                self.assertTrue(pending)
                self.assertTrue(any('SVG' in v for item in pending for v in item['values']), pending)
                self.assertFalse(any('PNG' in v for item in pending for v in item['values']), pending)
                self.assertTrue(any('条件是否成立待确认' in item['note'] or '待确认' in item['note'] for item in pending), pending)
                self.assertTrue(any('先向用户确认' in text_ for text_ in next_texts), next_texts)
                self.assertFalse(any(text_.startswith('交付') and 'SVG' in text_ for text_ in next_texts), next_texts)


class CompletionEvidence(unittest.TestCase):
    def test_write_to_another_path_is_not_done(self):
        result = draft_case(['请导出到 E:/A/figure.svg。', ('assistant', '已导出 E:/A/figure.svg。')],
                            [dict(tool='Write', target='E:/B/figure.svg', time=T0+1500, reported_error=False)])
        self.assertEqual(result['sections']['done'], [])
        pending = result['sections']['pending']
        self.assertTrue(pending)
        self.assertIn('待核实', pending[0]['note'])
        self.assertTrue(any(e['kind'] == '工具记录' and 'E:/B/figure.svg' in e['quote'] for e in pending[0]['evidence']))
        self.assertEqual([v for item in result['sections']['current'] for v in item['values']], ['SVG'])

    def test_write_to_the_same_path_is_done_after_normalizing(self):
        result = draft_case(['请导出到 E:/A/figure.svg。', ('assistant', '已导出 E:/A/figure.svg。')],
                            [dict(tool='Write', target='e:\\A\\.\\figure.svg', time=T0+1500, reported_error=False)])
        done = result['sections']['done']
        self.assertEqual([v for item in done for v in item['values']], ['SVG'])
        self.assertEqual(done[0]['basis'], 'tool')

    def test_weak_deeds_are_not_done(self):
        for action, command in (('推送', 'git push --dry-run origin main'), ('推送', 'git push -n origin main'),
                                ('发布', 'gh release create v0.1.0 --draft'), ('发布', 'gh release upload v0.1.0 demo.zip'),
                                ('发布', 'npm publish --dry-run')):
            with self.subTest(command=command):
                result = draft_case(['请'+action+'。', ('assistant', '已完成'+action+'。')], query='',
                                    operations=[dict(tool='Bash', target=command, time=T0+1500, reported_error=False)])
                pending = result['sections']['pending']
                self.assertEqual(result['sections']['done'], [])
                self.assertTrue(pending)
                self.assertIn('待核实', pending[0]['note'])
                self.assertTrue(any(e['kind'] == '工具记录' for e in pending[0]['evidence']))
                self.assertIn('没有可证明已完成的事项', result['markdown'])

    def test_weak_tool_record_waits_for_verification_without_a_claim(self):
        result = draft_case(['请导出到 E:/A/figure.svg。'],
                            [dict(tool='Write', target='E:/B/figure.svg', time=T0+1500, reported_error=False)])
        self.assertEqual(result['sections']['done'], [])
        pending = result['sections']['pending']
        self.assertTrue(pending)
        self.assertIn('待核实', pending[0]['note'])
        self.assertTrue(any(e['kind'] == '工具记录' and 'E:/B/figure.svg' in e['quote'] for e in pending[0]['evidence']))

    def test_dry_run_export_is_not_done_but_a_real_convert_is(self):
        for command, expected_done in (
                ('convert --dry-run --out E:/out/figure.svg', []),
                ('magick figure.png --dry-run E:/out/figure.svg', []),
                ('convert --out E:/out/figure.svg figure.png', ['SVG'])):
            with self.subTest(command=command):
                result = draft_case(['请导出 SVG。', ('assistant', '已经导出 SVG。')],
                                    [dict(tool='Bash', target=command, time=T0+1500, reported_error=False)])
                done = [v for item in result['sections']['done'] for v in item['values']]
                self.assertEqual(done, expected_done)
                if not expected_done:
                    self.assertTrue(result['sections']['pending'])
                    self.assertTrue(any('SVG' in v for item in result['sections']['pending'] for v in item['values']))

    def test_quoted_wrapped_and_short_dry_runs_are_not_done(self):
        for action, command in (
                ('发布', 'sh -c "npm publish --dry-run"'), ('推送', 'sh -c "git push --dry-run"'),
                ('推送', "sh -c 'git push --dry-run'"), ('发布', '(cd dist && npm publish --dry-run)'),
                ('推送', '(git push origin main --dry-run)'), ('发布', 'sh -c "gh release create v1 --draft"'),
                ('发布', '(gh release create v1 --draft)'), ('上传', 'rsync -avn a.txt user@host:/tmp/'),
                ('上传', 'rsync -an a.txt user@host:/tmp/')):
            with self.subTest(command=command):
                result = draft_case(['请' + action + '。', ('assistant', '已完成' + action + '。')], query='',
                                    operations=[dict(tool='Bash', target=command, time=T0+1500, reported_error=False)])
                self.assertEqual([v for item in result['sections']['done'] for v in item['values']], [])
                self.assertTrue(any(action in v for item in result['sections']['pending'] for v in item['values']))

    def test_real_export_with_dry_run_text_or_a_mixed_segment_is_still_done(self):
        for command in ('convert --out E:/out/figure.svg --comment "preview --dry-run mode"',
                        'convert --out E:/out/figure.svg --title "test --dry-run handling"',
                        'convert --dry-run --out E:/tmp/x.svg && cp template.svg E:/out/figure.svg'):
            with self.subTest(command=command):
                result = draft_case(['请导出到 E:/out/figure.svg。', ('assistant', '已导出 SVG。')], query='',
                                    operations=[dict(tool='Bash', target=command, time=T0+1500, reported_error=False)])
                self.assertEqual([v for item in result['sections']['done'] for v in item['values']], ['SVG'])
                self.assertEqual(result['sections']['pending'], [])

    def test_real_write_with_spaces_parentheses_or_cjk_punctuation_is_done(self):
        for target in ('E:/out/图 1.svg', 'E:/out/结果(最终).svg', 'E:/out/结果[最终].svg',
                       'E:/out/图、1.svg', 'E:/out/结果（最终）.svg'):
            with self.subTest(target=target):
                result = draft_case(['请导出到 ' + target + '。', ('assistant', '已导出 SVG。')], query='',
                                    operations=[dict(tool='Write', target=target, time=T0+1500, reported_error=False)])
                self.assertEqual([v for item in result['sections']['done'] for v in item['values']], ['SVG'])
                self.assertEqual(result['sections']['pending'], [])

    def test_real_deeds_still_prove_completion(self):
        for action, command in (('推送', 'git push origin main'), ('推送', 'cd repo && git push -u origin feat/x'),
                                ('发布', 'gh release create v1.0.0'), ('发布', 'npm publish'), ('发布', 'twine upload dist/*'),
                                ('上传', 'scp dist/a.zip user@host:/tmp/')):
            with self.subTest(command=command):
                result = draft_case(['请'+action+'。', ('assistant', '已完成'+action+'。')], query='',
                                    operations=[dict(tool='Bash', target=command, time=T0+1500, reported_error=False)])
                done = result['sections']['done']
                self.assertEqual([v for item in done for v in item['values']], [action])
                self.assertEqual(done[0]['basis'], 'tool')


class ScopedExtras(Handoff):
    def setUp(self):
        super().setUp()
        self.scenario()
        self.ref = self.db.execute("SELECT ref FROM messages WHERE path='kimi://old' AND role='user'").fetchone()[0]
        self.other_ref = self.db.execute("SELECT ref FROM messages WHERE path='claude://noise' AND role='user'").fetchone()[0]
        self.group = next(c['group'] for c in self.op('pair_search', query='SVG')['candidates'] if c['session'] == 'codex:new')

    def ticked(self, scope=None, session='kimi:old', reference=None, quote='先导出 PNG。', **args):
        return self.draft(sessions=('codex:new',), query=QUESTION, scope=scope or {},
                          extra=[dict(session=session, reference=reference or self.ref, offset=0, quote=quote)], **args)

    def assert_extra_dropped(self, result, absent=('kimi:old',), quote='先导出 PNG。', only=('codex:new',)):
        self.assertEqual(result['sections']['extra'], [])
        for name in absent:
            self.assertNotIn(name, repr(result['sources']))
            self.assertNotIn(name, result['markdown'])
        self.assertNotIn(quote, result['markdown'])
        self.assertLessEqual({s['session'] for s in result['sources']}, set(only))

    def test_scope_rejections_never_leak(self):
        for name, scope in (('frameworks', {'frameworks': ['codex']}), ('since', {'since': T0+DAY}),
                            ('sessions', {'sessions': ['codex:new']}), ('exclude', {'exclude': ['kimi:old']})):
            with self.subTest(scope=name):
                self.assert_extra_dropped(self.ticked(scope))

    def test_until_scope_drops_later_extra(self):
        h = Handoff('runTest')
        h.setUp()
        try:
            h.talk('codex:new', MINE, '成图修订', [('user', '只交 SVG。')], T0, [])
            h.talk('kimi:old', MINE, '成图初版', [('user', '先导出 PNG。')], T0+DAY, [])
            ref = h.db.execute("SELECT ref FROM messages WHERE path='kimi://old' AND role='user'").fetchone()[0]
            result = h.draft(sessions=('codex:new',), query=QUESTION, scope={'until': T0+DAY-1},
                             extra=[dict(session='kimi:old', reference=ref, offset=0, quote='先导出 PNG。')])
            self.assertEqual(result['sections']['extra'], [])
            self.assertNotIn('kimi:old', repr(result['sources']))
            self.assertNotIn('先导出 PNG', result['markdown'])
        finally:
            h.doCleanups()

    def test_groups_and_cwd_do_not_readmit_another_project(self):
        for scope in ({'groups': [self.group]}, {'cwd': [MINE]}):
            with self.subTest(scope=scope):
                result = self.ticked(scope, session='claude:noise', reference=self.other_ref, quote='必须交 PNG，格式只要 PNG。')
                self.assert_extra_dropped(result, absent=('claude:noise',), quote='必须交 PNG', only=('codex:new', 'kimi:old'))

    def test_in_scope_extra_is_kept(self):
        result = self.ticked({'frameworks': ['kimi', 'codex'], 'since': T0})
        self.assertEqual([e['quote'] for item in result['sections']['extra'] for e in item['evidence']], ['先导出 PNG。'])
        self.assertIn('kimi:old', [s['session'] for s in result['sources']])


class FormatChanges(unittest.TestCase):
    def test_handoff_reports_csv_replaced_by_xlsx(self):
        for later in ('最终只保留 XLSX。', '只保留 XLSX。'):
            with self.subTest(later=later):
                result = draft_case(['导出 CSV。', later], query='', mode='full')
                self.assertEqual([v for item in result['sections']['current'] for v in item['values']], ['XLSX'])
                item = next(i for i in result['sections']['superseded'] if i['values'] == ['CSV'])
                self.assertEqual([e['quote'] for e in item['evidence']], ['导出 CSV。'])
                self.assertEqual([e['quote'] for e in item['replaced_by']], [later])
                self.assertIn('导出 CSV。', result['markdown'])
                self.assertIn(later, result['markdown'])

    def test_compare_reports_csv_to_xlsx_change_with_both_quotes(self):
        for later in ('最终只保留 XLSX。', '只保留 XLSX。'):
            for label, sessions, a, b, query in (
                    ('same', [('kimi:other', '无关', [('user', '天气不错。')], T0),
                              ('codex:one', '同会话', [('user', '导出 CSV。'), ('user', later)], T0+DAY)], 'kimi:other', 'codex:one', ''),
                    ('cross', [('kimi:csv', '甲', [('user', '导出 CSV。')], T0),
                               ('codex:xlsx', '乙', [('user', later)], T0+DAY)], 'kimi:csv', 'codex:xlsx', QUESTION)):
                with self.subTest(later=later, case=label):
                    report = compare_case(sessions, a, b, query)
                    change = next((c for c in report['changes'] if c['before'] and c['after']['quote'] == later), None)
                    self.assertIsNotNone(change, report['changes'])
                    self.assertEqual(change['before']['quote'], '导出 CSV。')
                    self.assertTrue(any('XLSX' in value for value in change['values']), change['values'])
                    ledger = report['ledger']
                    self.assertIn(['XLSX'], [i['values'] for i in ledger['current']])
                    old = next(i for i in ledger['superseded'] if i['values'] == ['CSV'])
                    self.assertEqual([e['quote'] for e in old['evidence']], ['导出 CSV。'])
                    self.assertEqual([e['quote'] for e in old['replaced_by']], [later])


class MeetingSchedule(unittest.TestCase):
    QUERIES = ('开会时间', '会议时间', '')

    def assert_waits(self, result, first, later):
        current, pending = result['sections']['current'], result['sections']['pending']
        self.assertTrue(any(first in v for item in current for v in item['values']), current)
        self.assertTrue(any('开会' in item['text'] or first in item['text'] for item in current), current)
        self.assertEqual(result['sections']['superseded'], [])
        self.assertTrue(pending)
        self.assertTrue(any(later in v for item in pending for v in item['values']), pending)
        self.assertFalse(any(later in v for item in current for v in item['values']), current)
        next_texts = [item['text'] for item in result['sections']['next']]
        for text in next_texts:
            if later in text:
                self.assertTrue(text.startswith('先向用户确认：'), next_texts)
        self.assertFalse(any(('交付' in text or '按此执行' in text) and later in text for text in next_texts), next_texts)

    def test_conditional_schedule_keeps_old_time_and_waits_for_confirmation(self):
        for first, later in (('周五', '周一'), ('周三', '周四'), ('上午', '下午')):
            for phrase in (f'等我确认再改{later}。', f'确认后再把{first}改{later}。'):
                for query in self.QUERIES:
                    with self.subTest(first=first, later=later, phrase=phrase, query=query):
                        self.assert_waits(draft_case([f'先定{first}开会。', phrase], query=query), first, later)

    def test_bare_weekday_or_time_with_meeting_is_a_requirement(self):
        for text, values in (('周五开会。', ['周五']), ('周三下午开会。', ['周三', '下午']), ('上午开会。', ['上午'])):
            with self.subTest(text=text):
                result = draft_case([text], query='开会时间')
                self.assertEqual([v for item in result['sections']['current'] for v in item['values']], values)

    def test_explicit_cancellation_closes_meeting_and_pending_change(self):
        for first, later in (('周五', '周一'), ('周三', '周四'), ('上午', '下午')):
            for cancel in ('取消开会。', '不开了。', '取消会议。', '会议取消了。'):
                for query in self.QUERIES:
                    with self.subTest(first=first, later=later, cancel=cancel, query=query):
                        turns = [f'先定{first}开会。', f'等我确认再改{later}。', cancel]
                        result = draft_case(turns, query=query)
                        self.assertEqual(result['sections']['pending'], [])
                        self.assertEqual(result['sections']['next'], [])
                        self.assertEqual([v for item in result['sections']['current'] for v in item['values']], [])
                        self.assertTrue(any('取消' in item['text'] or '不开了' in item['text'] for item in result['sections']['current']))


if __name__ == '__main__':
    unittest.main()
