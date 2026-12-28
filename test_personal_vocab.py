"""Personal vocabulary and personalized retrieval on synthetic sessions and a temporary database.

The vocabulary is built from the authorized catalog only. Manual aliases.json stays untouched and
takes precedence. Nothing here reads a real profile, chat, index or dictionary alias file.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import memory

DAY = 86400000
T0 = 1796000000000
A = 'E:/work/alpha'
B = 'E:/work/beta'
C = 'E:/work/gamma'


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': tmp.name,
                                      'AGENT_MEMORY_MODEL_DIR': str(self.home / 'none')})
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home / 'history-v1.sqlite')
        self.addCleanup(self.db.close)
        self.root = self.home / 'sessions'

    def seed(self, sid, *turns, cwd=A, title='会话', updated=None, stamp=None):
        """turns: text (user), or (role, text, time). One second per message by default."""
        rows = []
        for i, turn in enumerate(turns):
            if isinstance(turn, tuple):
                role, text = turn[0], turn[1]
                when = turn[2] if len(turn) > 2 else T0 + i * 1000
            else:
                role, text, when = 'user', turn, T0 + i * 1000
            rows.append((str(i), role, text, when))
        stamp = stamp or 'stamp-%s-%d-%s' % (sid, len(rows), rows[-1][3] if rows else '')
        memory.store_external(self.db, sid.replace(':', '://', 1), stamp, sid, cwd, title,
                              max((r[3] or 0 for r in rows), default=0) if updated is None else updated, rows)

    def op(self, op, **args):
        return memory.dispatch({'op': op, **args}, self.db, self.root)

    def search(self, query, scope=None, **kw):
        return self.op('pair_search', query=query, scope=scope, semantic=False, **kw)

    def found(self, query, scope=None, **kw):
        return sorted(c['session'] for c in self.search(query, scope, **kw)['candidates'])

    def vocab(self, **kw):
        return self.op('vocab', **kw)

    def relations(self, **kw):
        args = {'status': 'all', 'limit': 500}
        args.update(kw)
        return self.vocab(**args)['relations']

    def relation(self, short, long, cwd=None):
        found = [r for r in self.relations() if r['short'] == short and r['long'] == long
                 and (cwd is None or r.get('cwd') == cwd)]
        self.assertEqual(len(found), 1, found)
        return found[0]

    def terms(self, **kw):
        args = {'status': 'all', 'limit': 500}
        args.update(kw)
        return {t['norm']: t for t in self.vocab(**args)['terms']}

    def decide(self, kind, ident, action, **kw):
        return self.op('vocab_decide', kind=kind, id=ident, action=action, **kw)


class Definitions(Base):
    def test_explicit_definition_sentences_make_pending_suggestions(self):
        cases = [
            ('kimi:p1', 'AP 指年度计划。', A, 'AP', '年度计划'),
            ('kimi:p2', '年度计划（AP）需要评审。', 'E:/work/p2', 'AP', '年度计划'),
            ('kimi:p3', '接入点，简称 AP。', 'E:/work/p3', 'AP', '接入点'),
            ('kimi:p4', 'AP：接入点', 'E:/work/p4', 'AP', '接入点'),
            ('kimi:p5', 'AP 是接入点。', 'E:/work/p5', 'AP', '接入点'),
            ('kimi:p6', 'Annual Plan (AP) starts next week.', 'E:/work/p6', 'AP', 'Annual Plan'),
        ]
        for sid, text, cwd, short, long in cases:
            self.seed(sid, text, cwd=cwd)
        self.seed('kimi:title', '正文与缩写无关。', cwd='E:/work/p7', title='年度计划，以下简称 AP')
        observed = {(r['short'], r['long'], r['cwd']) for r in self.relations()}
        for sid, text, cwd, short, long in cases:
            with self.subTest(text=text):
                self.assertIn((short, long, cwd), observed)
        self.assertIn(('AP', '年度计划', 'E:/work/p7'), observed)
        for relation in self.relations():
            with self.subTest(relation=relation['short'] + '=' + relation['long']):
                self.assertEqual(relation['status'], 'pending')
                self.assertIsNone(relation['direction'])
                self.assertGreaterEqual(relation['sessions'], 1)
                self.assertTrue(relation['evidence'])
                evidence = relation['evidence'][0]
                self.assertEqual(set(evidence) & {'session', 'reference', 'offset', 'quote', 'role'},
                                 {'session', 'reference', 'offset', 'quote', 'role'})
                self.assertEqual(evidence['kind'], 'definition')
                source = self.db.execute('SELECT body FROM messages WHERE ref=? AND role!=?',
                                         (evidence['reference'], 'metadata')).fetchone()
                if evidence['field'] == 'message':
                    self.assertTrue(source)
                    body = source[0]
                    self.assertEqual(body[evidence['offset']:evidence['offset'] + len(evidence['quote'])],
                                     evidence['quote'])

    def test_cooccurrence_inference_and_hedges_do_not_make_relations(self):
        self.seed('kimi:c1', 'AP 和年度计划都要提交。', cwd='E:/work/c1')
        self.seed('kimi:c2', 'AP 已完成。', ('assistant', 'AP 应该是指年度计划吧，我猜。', T0 + 5), cwd='E:/work/c2')
        self.seed('kimi:c3', 'AP 可能指年度计划。', cwd='E:/work/c3')
        self.seed('kimi:c4', 'AP 是不是接入点？', cwd='E:/work/c4')
        self.seed('kimi:c5', 'AP 与 API 很像。', cwd='E:/work/c5')
        self.seed('kimi:c6', '我见过一次 AP。', cwd='E:/work/c6')
        self.seed('kimi:c7', 'AP 是接入点。', cwd='E:/work/c7')
        pairs = {(r['short'], r['long']) for r in self.relations()}
        self.assertEqual(pairs, {('AP', '接入点')})
        self.assertEqual({r['cwd'] for r in self.relations()}, {'E:/work/c7'})
        # Assistant text never becomes definition evidence.
        c2 = self.relations(cwd=None)
        self.assertFalse(any(r['cwd'] == 'E:/work/c2' for r in c2))


class ProjectScoped(Base):
    def setUp(self):
        super().setUp()
        self.seed('kimi:a1', 'AP 指年度计划。请把 AP 的里程碑发我。', cwd=A, title='年度计划启动')
        self.seed('kimi:a2', 'AP 的里程碑下周确认。', cwd=A, title='里程碑')
        self.seed('kimi:a3', '年度计划 已批准。', cwd=A, title='批准')
        self.seed('kimi:b1', 'AP 是接入点。AP 需要网关。', cwd=B, title='接入点说明')
        self.seed('kimi:b2', 'AP 的心跳检查。', cwd=B, title='心跳')
        self.seed('kimi:b3', '接入点 已批准。', cwd=B, title='批准')
        self.seed('kimi:c1', '年度计划 已归档。', cwd=C, title='归档')

    def test_confirmed_alias_expands_only_inside_its_project(self):
        rel = self.relation('AP', '年度计划', A)
        self.assertNotIn('kimi:a2', self.found('年度计划', {'cwd': [A]}))
        answer = self.decide('relation', rel['id'], 'confirm')
        self.assertTrue(answer['ok'])
        self.assertEqual((answer['status'], answer['direction']), ('confirmed', 'both'))

        scoped = self.search('年度计划', {'cwd': [A]})
        by = {c['session']: c for c in scoped['candidates']}
        self.assertIn('kimi:a2', by)
        message = by['kimi:a2']
        self.assertIn('alias', message['reasons'])
        self.assertNotIn('original', message['reasons'])
        self.assertEqual({(a['from'], a['to']) for a in message['aliases']}, {('年度计划', 'AP')})
        hit = message['hit']
        self.assertEqual(hit['field'], 'message')
        self.assertIn('AP', hit['quote'])
        # The alias hit can be read back at the exact place.
        read = self.op('evidence', session='kimi:a2', reference=hit['reference'], offset=hit['offset'],
                       quote=hit['quote'])
        self.assertEqual(read['position']['state'], 'exact')
        self.assertEqual(read['text'][hit['offset']:hit['offset'] + len(hit['quote'])], hit['quote'])
        self.assertIn('AP', read['text'])
        located = self.op('locations', session='kimi:a2', query='年度计划', offset=0)
        self.assertGreaterEqual(located['total'], 1)
        self.assertTrue(any('AP' in row['quote'] for row in located['hits']))
        # Same alias is not applied to another project.
        self.assertEqual(self.found('年度计划', {'cwd': [B]}), [])
        everywhere = self.found('年度计划')
        self.assertIn('kimi:a2', everywhere)
        self.assertIn('kimi:a3', everywhere)
        self.assertIn('kimi:c1', everywhere)
        self.assertFalse({'kimi:b1', 'kimi:b2', 'kimi:b3'} & set(everywhere))
        applied = scoped['personalization']
        self.assertTrue(applied['enabled'])
        self.assertEqual({(a['from'], a['to']) for a in applied['aliases']}, {('年度计划', 'AP')})

    def test_ambiguous_abbreviation_without_a_project_does_not_pick_one_meaning(self):
        alpha = self.relation('AP', '年度计划', A)
        beta = self.relation('AP', '接入点', B)
        self.decide('relation', alpha['id'], 'confirm')
        self.decide('relation', beta['id'], 'confirm')
        # No project: AP has two confirmed meanings, so no expansion may choose one of them.
        mixed = self.search('AP')
        self.assertEqual(mixed['personalization']['aliases'], [])
        self.assertFalse(any('alias' in c['reasons'] for c in mixed['candidates']))
        self.assertEqual(sorted(c['session'] for c in mixed['candidates']),
                         ['kimi:a1', 'kimi:a2', 'kimi:b1', 'kimi:b2'])
        self.assertNotIn('kimi:a3', {c['session'] for c in mixed['candidates']})
        self.assertNotIn('kimi:b3', {c['session'] for c in mixed['candidates']})
        # Once a project is chosen, only that project's confirmed meaning is used.
        only_a = self.search('AP', {'cwd': [A]})
        self.assertEqual(sorted(c['session'] for c in only_a['candidates']), ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        applied = {(a['from'], a['to']) for a in only_a['personalization']['aliases']}
        self.assertEqual(applied, {('AP', '年度计划')})
        self.assertIn('alias', next(c for c in only_a['candidates'] if c['session'] == 'kimi:a3')['reasons'])
        only_b = self.search('AP', {'cwd': [B]})
        self.assertEqual(sorted(c['session'] for c in only_b['candidates']), ['kimi:b1', 'kimi:b2', 'kimi:b3'])
        self.assertEqual({(a['from'], a['to']) for a in only_b['personalization']['aliases']},
                         {('AP', '接入点')})
        # The full forms stay separate without a chosen project as well.
        self.assertEqual(self.found('年度计划'), ['kimi:a1', 'kimi:a2', 'kimi:a3', 'kimi:c1'])
        self.assertEqual(self.found('接入点'), ['kimi:b1', 'kimi:b2', 'kimi:b3'])

    def test_one_way_and_two_way_directions(self):
        rel = self.relation('AP', '年度计划', A)
        self.decide('relation', rel['id'], 'confirm', direction='short_to_long')
        self.assertEqual(self.found('AP', {'cwd': [A]}), ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        # short -> long only: asking by the full form does not bring in AP-only messages.
        self.assertEqual(self.found('年度计划', {'cwd': [A]}), ['kimi:a1', 'kimi:a3'])
        self.decide('relation', rel['id'], 'confirm', direction='long_to_short')
        self.assertEqual(self.found('年度计划', {'cwd': [A]}), ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        self.assertEqual(self.found('AP', {'cwd': [A]}), ['kimi:a1', 'kimi:a2'])
        self.decide('relation', rel['id'], 'confirm', direction='both')
        self.assertEqual(self.found('年度计划', {'cwd': [A]}), ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        self.assertEqual(self.found('AP', {'cwd': [A]}), ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        with self.assertRaisesRegex(ValueError, '方向'):
            self.decide('relation', rel['id'], 'confirm', direction='sideways')
        # Rejection hides the expansion again; an explicit reset restores the pending suggestion.
        self.decide('relation', rel['id'], 'reject')
        self.assertEqual(self.found('年度计划', {'cwd': [A]}), ['kimi:a1', 'kimi:a3'])
        self.decide('relation', rel['id'], 'reset')
        self.assertEqual(self.relation('AP', '年度计划', A)['status'], 'pending')
        self.assertEqual(self.found('年度计划', {'cwd': [A]}), ['kimi:a1', 'kimi:a3'])

    def test_evidence_outside_a_time_range_is_not_used(self):
        # The definition is in a1 at T0, but a1 also has a later message so the session stays in scope.
        self.seed('kimi:d1', 'AP 指年度计划。', ('user', '后来补充的无关内容。', T0 + 20 * DAY), cwd='E:/work/time')
        self.seed('kimi:d2', 'AP 需要复盘。', cwd='E:/work/time', updated=T0 + 20 * DAY)
        rel = self.relation('AP', '年度计划', 'E:/work/time')
        self.decide('relation', rel['id'], 'confirm', direction='long_to_short')
        self.assertIn('kimi:d2', self.found('年度计划', {'cwd': ['E:/work/time']}))
        # Only the late period is visible: its alias basis (the early definition) is not.
        late = self.found('年度计划', {'cwd': ['E:/work/time'], 'since': T0 + 10 * DAY})
        self.assertNotIn('kimi:d2', late)


class Management(Base):
    def setUp(self):
        super().setUp()
        self.seed('kimi:m1', 'AP 指年度计划。', cwd='E:/work/mgmt')
        self.seed('kimi:m2', 'AP 需要评审。', cwd='E:/work/mgmt')
        self.seed('kimi:m3', '年度计划 已完成。', cwd='E:/work/mgmt')

    def test_reject_rename_and_delete_choices_survive_rebuild(self):
        rel = self.relation('AP', '年度计划', 'E:/work/mgmt')
        ident = rel['id']
        self.decide('relation', ident, 'reject')
        self.assertEqual(self.found('年度计划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])
        self.assertNotIn(ident, {r['id'] for r in self.vocab()['relations']})
        rejected = self.vocab(status='rejected')
        self.assertIn(ident, {r['id'] for r in rejected['relations']})
        self.assertIn('status', next(r for r in rejected['relations'] if r['id'] == ident))
        self.op('vocab_rebuild')
        self.assertEqual(self.found('年度计划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])
        self.assertNotIn(ident, {r['id'] for r in self.vocab()['relations']})
        self.assertEqual(next(r for r in self.relations() if r['id'] == ident)['status'], 'rejected')

        # Confirming again revives it; renaming the long form changes the query key.
        self.decide('relation', ident, 'confirm', direction='both')
        self.assertEqual(self.found('年度计划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m2', 'kimi:m3'])
        renamed = self.decide('relation', ident, 'rename', long='年度规划')
        self.assertTrue(renamed['ok'])
        self.op('vocab_rebuild')
        item = next(r for r in self.relations() if r['id'] == ident)
        self.assertEqual((item['long'], item['status']), ('年度规划', 'confirmed'))
        self.assertEqual(self.found('年度规划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m2'])
        self.assertEqual(self.found('年度计划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])

        # Deleting the relation removes its evidence and suppresses it after a rebuild.
        deleted = self.decide('relation', ident, 'delete')
        self.assertEqual(deleted['status'], 'deleted')
        # '年度' still matches literally; the AP-only session must no longer be reached by alias.
        self.assertEqual(self.found('年度规划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])
        self.assertNotIn(ident, {r['id'] for r in self.vocab(status='all')['relations']})
        self.assertEqual(self.db.execute('SELECT count(*) FROM personal_vocab_evidence WHERE rel_id=?',
                                         (ident,)).fetchone()[0], 0)
        self.op('vocab_rebuild')
        self.assertNotIn(ident, {r['id'] for r in self.vocab(status='all')['relations']})
        self.assertEqual(self.found('年度规划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])

    def test_term_rename_persists_and_feeds_the_alias(self):
        rel = self.relation('AP', '年度计划', 'E:/work/mgmt')
        self.decide('relation', rel['id'], 'confirm', direction='both')
        answer = self.decide('term', '年度计划', 'rename', surface='年度规划书')
        self.assertTrue(answer['ok'])
        self.assertEqual(answer['surface'], '年度规划书')
        self.op('vocab_rebuild')
        terms = self.terms()
        self.assertEqual(terms['年度计划']['term'], '年度规划书')
        self.assertEqual(terms['年度计划']['status'], 'confirmed')
        self.assertEqual(self.found('年度规划书', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m2'])
        self.assertEqual(self.found('年度计划', {'cwd': ['E:/work/mgmt']}), ['kimi:m1', 'kimi:m3'])


class Deletion(Base):
    def test_deleting_the_only_evidence_removes_the_relation(self):
        self.seed('kimi:d1', 'AP 指年度计划。', cwd='E:/work/only')
        self.seed('kimi:d2', 'AP 需要提交。', cwd='E:/work/only')
        rel = self.relation('AP', '年度计划', 'E:/work/only')
        self.decide('relation', rel['id'], 'confirm', direction='both')
        self.assertIn('kimi:d2', self.found('年度计划', {'cwd': ['E:/work/only']}))
        memory.clear_source(self.db, 'kimi://d1')
        # Immediately after the unique evidence session is gone: no expansion and no basis.
        self.assertNotIn('kimi:d2', self.found('年度计划', {'cwd': ['E:/work/only']}))
        listed = self.vocab(status='all')
        self.assertEqual(listed['relations'], [])
        self.assertNotIn('kimi:d1', json.dumps(listed, ensure_ascii=False))
        self.assertEqual(self.db.execute('SELECT count(*) FROM personal_vocab_evidence WHERE path=?',
                                         ('kimi://d1',)).fetchone()[0], 0)
        self.op('vocab_rebuild')
        self.assertEqual(self.vocab(status='all')['relations'], [])
        self.assertNotIn('kimi:d2', self.found('年度计划', {'cwd': ['E:/work/only']}))

    def test_clear_and_rebuild_restore_terms_and_choices(self):
        self.seed('kimi:e1', 'AP 指年度计划。AP 很重要。', cwd='E:/work/restore')
        self.seed('kimi:e2', 'AP 需要复盘。', cwd='E:/work/restore')
        rel = self.relation('AP', '年度计划', 'E:/work/restore')
        self.decide('relation', rel['id'], 'confirm', direction='both')
        self.assertIn('kimi:e2', self.found('年度计划', {'cwd': ['E:/work/restore']}))
        before = self.vocab(status='all')
        self.assertTrue(before['terms'])

        cleared = self.op('vocab_clear')
        self.assertTrue(cleared['ok'])
        self.assertEqual(self.vocab(status='all')['terms'], [])
        self.assertEqual(self.vocab(status='all')['relations'], [])
        self.assertNotIn('kimi:e2', self.found('年度计划', {'cwd': ['E:/work/restore']}))

        rebuilt = self.op('vocab_rebuild')
        self.assertTrue(rebuilt['ok'])
        after = self.vocab(status='all')
        self.assertTrue(after['terms'])
        restored = next(r for r in after['relations'] if r['id'] == rel['id'])
        self.assertEqual((restored['status'], restored['direction']), ('confirmed', 'both'))
        self.assertIn('kimi:e2', self.found('年度计划', {'cwd': ['E:/work/restore']}))


class SettingsAndNoise(Base):
    def test_pause_stops_accumulation_but_not_confirmed_enhancement(self):
        self.seed('kimi:a1', 'AP 指年度计划。', cwd=A)
        self.seed('kimi:a2', 'AP 需要复盘。', cwd=A)
        self.seed('kimi:a3', '年度计划 已批准。', cwd=A)
        baseline = self.search('年度计划', {'cwd': [A]})
        rel = self.relation('AP', '年度计划', A)
        self.decide('relation', rel['id'], 'confirm', direction='both')
        enhanced = self.found('年度计划', {'cwd': [A]})
        self.assertEqual(enhanced, ['kimi:a1', 'kimi:a2', 'kimi:a3'])
        self.assertIn('kimi:a2', enhanced)

        paused = self.op('vocab_pause', paused=True)
        self.assertTrue(paused['ok'])
        self.assertFalse(paused['settings']['accumulate'])
        self.assertTrue(paused['settings']['enhance'])
        self.assertTrue(paused['paused'])
        self.seed('kimi:new', 'QE 指量子纠缠。QE 实验。', cwd='E:/work/new-proj')
        listed = self.vocab(status='all')
        self.assertFalse(any('量子纠缠' in (t['term'] or '') for t in listed['terms']))
        self.assertFalse(any('量子纠缠' in (r['long'] or '') for r in listed['relations']))
        # Pausing accumulation leaves already confirmed enhancement working.
        self.assertIn('kimi:a2', self.found('年度计划', {'cwd': [A]}))

        resumed = self.op('vocab_pause', paused=False)
        self.assertTrue(resumed['settings']['accumulate'])
        listed = self.vocab(status='all')
        self.assertTrue(any(r['long'] == '量子纠缠' for r in listed['relations']))

        # Enhancement toggle: off reproduces the original query exactly.
        off = self.op('vocab_settings', enhance=False)
        self.assertFalse(off['settings']['enhance'])
        self.assertTrue(off['settings']['accumulate'])
        restored = self.search('年度计划', {'cwd': [A]})
        self.assertEqual([(c['session'], c.get('hit')) for c in restored['candidates']],
                         [(c['session'], c.get('hit')) for c in baseline['candidates']])
        self.assertFalse(restored['personalization']['enabled'])
        self.assertEqual(restored['personalization']['aliases'], [])
        self.assertFalse(any('kimi:a2' == c['session'] for c in restored['candidates']))
        # A per-query switch can opt out even when the setting is on, and back in when it is off.
        on = self.op('vocab_settings', enhance=True)
        self.assertTrue(on['settings']['enhance'])
        muted = self.search('年度计划', {'cwd': [A]}, enhance=False)
        self.assertFalse(muted['personalization']['enabled'])
        self.assertNotIn('kimi:a2', {c['session'] for c in muted['candidates']})
        self.op('vocab_settings', enhance=False)
        forced = self.search('年度计划', {'cwd': [A]}, enhance=True)
        self.assertTrue(forced['personalization']['enabled'])
        self.assertIn('kimi:a2', {c['session'] for c in forced['candidates']})
        self.op('vocab_settings', enhance=True)
        with self.assertRaisesRegex(ValueError, '设置'):
            self.op('vocab_settings', enhance='no')

    def test_sensitive_content_and_template_noise_are_not_collected(self):
        self.seed('kimi:s1', '请把 api_key=sk-abcdefghijklmnopqrstuvwx 保存，联系 alice@example.com 或 13800138000。',
                  cwd='E:/work/sec')
        self.seed('kimi:s2', '配置路径 C:\\Users\\Alice\\.ssh\\id_rsa 不要提交。', cwd='E:/work/sec')
        self.seed('kimi:s3', '我的令牌是 ZXCV9876token 请保密。', cwd='E:/work/sec')
        for i in range(6):
            self.seed('kimi:tpl%d' % i,
                      '请根据以下模板完成：请用中文回答，保持简洁。\n统一模板占位词 出现两次：统一模板占位词。',
                      cwd='E:/work/tpl')
        self.seed('kimi:dup', '蓝鲸评审 需要复核。', '蓝鲸评审 需要复核。', '蓝鲸评审 需要复核。', cwd='E:/work/dup')
        listed = self.vocab(status='all')
        blob = json.dumps(listed, ensure_ascii=False)
        for secret in ('sk-abcdefghijklmnopqrstuvwx', 'alice@example.com', '13800138000', 'id_rsa',
                       'C:\\\\Users\\\\Alice', 'ZXCV9876'):
            self.assertNotIn(secret, blob)
        self.assertFalse(any('模板' in t['term'] or '占位' in t['term'] for t in listed['terms']))
        for evidence in (e for t in listed['terms'] for e in t['evidence']):
            for secret in ('sk-abcdefghijklmnopqrstuvwx', 'alice@example.com', '13800138000'):
                self.assertNotIn(secret, evidence['quote'])
        # A repeated paste counts once, not once per copy.
        terms = self.terms()
        self.assertIn('蓝鲸评审', terms)
        self.assertEqual(terms['蓝鲸评审']['frequency']['total'], 1)
        self.assertEqual(terms['蓝鲸评审']['sessions'], 1)

    def test_repeated_sync_and_rebuild_keep_frequency_and_manual_file_hash(self):
        aliases = self.home / 'aliases.json'
        aliases.write_text(json.dumps({'groups': [['出图', 'svg']], 'one_way': {}, 'stopwords': []},
                                      ensure_ascii=False), encoding='utf-8')
        before_hash = hashlib.sha256(aliases.read_bytes()).hexdigest()
        self.seed('kimi:r1', 'AP 指年度计划。请更新 AP 里程碑。', cwd='E:/work/stable', title='年度计划 周报')
        self.seed('kimi:r2', 'AP 需要评审。年度计划 已完成。', cwd='E:/work/stable', title='评审')
        first = self.vocab(status='all')
        term = next(t for t in first['terms'] if t['norm'] == 'ap')
        snapshot = (term['frequency'], term['sessions'], term['forms'], len(term['evidence']))
        for _ in range(3):
            again = self.vocab(status='all')
            current = next(t for t in again['terms'] if t['norm'] == 'ap')
            self.assertEqual((current['frequency'], current['sessions'], current['forms'],
                              len(current['evidence'])), snapshot)
        for _ in range(2):
            self.op('vocab_rebuild')
            rebuilt = self.vocab(status='all')
            current = next(t for t in rebuilt['terms'] if t['norm'] == 'ap')
            self.assertEqual((current['frequency'], current['sessions'], current['forms'],
                              len(current['evidence'])), snapshot)
        self.assertEqual(hashlib.sha256(aliases.read_bytes()).hexdigest(), before_hash)


class ManualPriority(Base):
    def test_manual_groups_and_stopwords_take_priority(self):
        aliases = self.home / 'aliases.json'
        aliases.write_text(json.dumps({'groups': [['年度计划', '年度目标']], 'one_way': {},
                                      'stopwords': ['接入点']}, ensure_ascii=False), encoding='utf-8')
        before_hash = hashlib.sha256(aliases.read_bytes()).hexdigest()
        self.seed('kimi:a1', 'AP 指年度计划。', cwd=A)
        self.seed('kimi:a2', 'AP 的里程碑。', cwd=A)
        self.seed('kimi:a3', '年度目标 已确认。', cwd=A)
        self.seed('kimi:a4', '年度计划 已归档。', cwd=A)
        self.seed('kimi:b1', 'AP 是接入点。', cwd=B)
        self.seed('kimi:b2', 'AP 的心跳。', cwd=B)
        alpha = self.relation('AP', '年度计划', A)
        self.decide('relation', alpha['id'], 'confirm', direction='both')
        # Manual group owns 年度计划: it expands to 年度目标, never to the personal AP alias.
        result = self.search('年度计划', {'cwd': [A]})
        self.assertEqual(sorted(c['session'] for c in result['candidates']), ['kimi:a1', 'kimi:a3', 'kimi:a4'])
        self.assertNotIn('kimi:a2', {c['session'] for c in result['candidates']})
        self.assertEqual(result['personalization']['aliases'], [])
        # Stopword 接入点: the suggestion is hidden and confirming the underlying relation does not expand.
        self.assertFalse(any(r['long'] == '接入点' for r in self.relations()))
        hidden = self.db.execute("SELECT id FROM personal_vocab_relations WHERE long_norm='接入点'").fetchone()
        self.assertTrue(hidden)
        self.decide('relation', hidden[0], 'confirm', direction='both')
        self.assertEqual(self.found('接入点', {'cwd': [B]}), ['kimi:b1'])
        self.assertEqual(hashlib.sha256(aliases.read_bytes()).hexdigest(), before_hash)


class Categories(Base):
    def test_categories_forms_and_evidence_read_back(self):
        cwd = 'E:/work/星图计划'
        self.seed('kimi:cat', '请更新 季度报告.xlsx 和 API 接口；星图计划 下周评审。\nＡＰ 指年度计划。\n另见 ap 指标。',
                  cwd=cwd, title='星图计划 周报')
        terms = self.terms()
        self.assertEqual(terms['星图计划']['category'], 'project')
        self.assertEqual(terms['季度报告.xlsx']['category'], 'file')
        self.assertEqual(terms['api']['category'], 'abbrev')
        self.assertEqual(terms['ap']['category'], 'abbrev')
        self.assertEqual(terms['年度计划']['category'], 'term')
        # Case and full-width variants share one normalized key while raw spellings survive.
        self.assertIn('ＡＰ', terms['ap']['forms'])
        self.assertIn('ap', terms['ap']['forms'])
        self.assertEqual(terms['ap']['term'], 'AP')
        self.assertEqual(terms['ap']['surface'], 'AP')
        for norm, term in terms.items():
            with self.subTest(term=norm):
                self.assertTrue(term['evidence'])
                for evidence in term['evidence']:
                    self.assertTrue({'session', 'reference', 'offset', 'quote', 'field', 'role'} <= set(evidence))
                    if evidence['field'] == 'message':
                        row = self.db.execute("SELECT body FROM messages WHERE path=? AND ref=? AND role!='metadata'",
                                              ('kimi://cat', evidence['reference'])).fetchone()
                        self.assertTrue(row)
                        self.assertEqual(row[0][evidence['offset']:evidence['offset'] + len(evidence['quote'])],
                                         evidence['quote'])
                        read = self.op('evidence', session=evidence['session'], reference=evidence['reference'],
                                       offset=evidence['offset'], quote=evidence['quote'])
                        self.assertEqual(read['position']['state'], 'exact')
                    elif evidence['field'] == 'title':
                        title = self.db.execute("SELECT title FROM sources WHERE path='kimi://cat'").fetchone()[0]
                        self.assertEqual(title[evidence['offset']:evidence['offset'] + len(evidence['quote'])],
                                         evidence['quote'])
                    elif evidence['field'] == 'cwd':
                        self.assertEqual(cwd[evidence['offset']:evidence['offset'] + len(evidence['quote'])],
                                         evidence['quote'])


class Isolation(Base):
    def test_source_disable_and_scope_filters_purge_candidates_evidence_and_aliases(self):
        self.seed('kimi:a1', 'AP 指年度计划。', cwd=A)
        self.seed('kimi:a2', 'AP 需要复盘。', cwd=A)
        self.seed('codex:b1', 'AP 是接入点。', cwd=B)
        self.seed('codex:b2', 'AP 的心跳。', cwd=B)
        alpha = self.relation('AP', '年度计划', A)
        beta = self.relation('AP', '接入点', B)
        self.decide('relation', alpha['id'], 'confirm', direction='both')
        self.decide('relation', beta['id'], 'confirm', direction='both')
        self.assertIn('codex:b2', self.found('接入点', {'cwd': [B]}))

        # Scope filter on the vocabulary listing hides other projects' terms, relations and evidence.
        scoped = self.vocab(status='all', scope={'cwd': [A]})
        blob = json.dumps(scoped, ensure_ascii=False)
        self.assertIn('年度计划', blob)
        self.assertNotIn('接入点', blob)
        self.assertNotIn('codex:b', blob)
        self.assertEqual({r['id'] for r in scoped['relations']}, {alpha['id']})
        self.assertFalse(any(t['norm'] == '接入点' for t in scoped['terms']))
        future = self.vocab(status='all', scope={'cwd': [A], 'since': T0 + 100 * DAY})
        self.assertEqual(future['terms'], [])
        self.assertEqual(future['relations'], [])

        # Disabling the source removes its candidates, frequencies, evidence and aliases at once.
        self.op('set_source', source='codex', enabled=False)
        listed = self.vocab(status='all')
        blob = json.dumps(listed, ensure_ascii=False)
        self.assertNotIn('接入点', blob)
        self.assertNotIn('codex:b', blob)
        self.assertEqual({r['id'] for r in listed['relations']}, {alpha['id']})
        self.assertEqual(self.found('接入点'), [])
        self.assertIn('kimi:a2', self.found('年度计划'))
        self.assertNotIn('codex:b2', self.found('AP'))
        self.assertEqual(self.db.execute("SELECT count(*) FROM personal_vocab_evidence WHERE path LIKE 'codex:%'")
                         .fetchone()[0], 0)

        # Re-enabling lets fresh authorized content accumulate; the old content is not resurrected.
        self.op('set_source', source='codex', enabled=True)
        self.seed('codex:n1', 'QP 指接入点。', cwd='E:/work/new-account')
        listed = self.vocab(status='all')
        self.assertTrue(any(r['long'] == '接入点' and r['short'] == 'QP' for r in listed['relations']))
        self.assertFalse(any(r['short'] == 'AP' and r['long'] == '接入点' for r in listed['relations']))

    def test_account_switch_drops_old_evidence_and_old_confirmed_choice_does_not_leak(self):
        self.seed('kimi:old1', 'AP 指年度计划。', cwd='E:/work/账户甲')
        self.seed('kimi:old2', 'AP 需要提交。', cwd='E:/work/账户甲')
        rel = self.relation('AP', '年度计划', 'E:/work/账户甲')
        self.decide('relation', rel['id'], 'confirm', direction='both')
        self.assertIn('kimi:old2', self.found('年度计划', {'cwd': ['E:/work/账户甲']}))
        for sid in ('kimi:old1', 'kimi:old2'):
            memory.clear_source(self.db, sid.replace(':', '://', 1))
        self.seed('kimi:new1', 'AP 是接入点。', cwd='E:/work/账户甲')
        self.seed('kimi:new2', 'AP 的步骤。', cwd='E:/work/账户甲')
        listed = self.vocab(status='all')
        blob = json.dumps(listed, ensure_ascii=False)
        self.assertNotIn('年度计划', blob)
        self.assertNotIn('old1', blob)
        pending = [r for r in listed['relations'] if r['short'] == 'AP' and r['long'] == '接入点']
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['status'], 'pending')
        # The old confirmed choice belongs to the old meaning and does not expand the new account's data.
        self.assertNotIn('kimi:new2', self.found('年度计划', {'cwd': ['E:/work/账户甲']}))
        self.assertNotIn('kimi:new2', self.found('接入点', {'cwd': ['E:/work/账户甲']}))
        self.decide('relation', pending[0]['id'], 'confirm', direction='both')
        self.assertEqual(self.found('接入点', {'cwd': ['E:/work/账户甲']}), ['kimi:new1', 'kimi:new2'])


class Authority(Base):
    """Vocabulary lives inside the host authority fence and is purged on an account switch."""

    def auth(self, op, authority=None, **args):
        payload = {'op': op, **args}
        if authority is not None:
            payload['authority'] = authority
        return memory.dispatch(payload, self.db, self.root)

    def seed_bohrium(self, sid, text, cwd, authority, title='会话'):
        memory.store_external(self.db, 'bohrium://' + sid, 'stamp-' + sid, 'bohrium:' + sid, cwd, title,
                              T0, [('0', 'user', text, T0)], authority=authority)

    def test_authority_fence_purges_vocabulary_on_scope_change(self):
        self.auth('authorize', 'AUTH-A', identity='ID-A', allowed=['a1', 'a2'])
        self.seed_bohrium('a1', 'AP 指年度计划。', 'E:/work/alpha', 'AUTH-A')
        self.seed_bohrium('a2', 'AP 需要复盘。', 'E:/work/alpha', 'AUTH-A')
        listed = self.auth('vocab', 'AUTH-A', status='all')
        rel = next(r for r in listed['relations'] if r['short'] == 'AP' and r['long'] == '年度计划')
        answer = self.auth('vocab_decide', 'AUTH-A', kind='relation', id=rel['id'], action='confirm')
        self.assertEqual(answer['status'], 'confirmed')
        hits = self.auth('pair_search', 'AUTH-A', query='年度计划', scope={'cwd': ['E:/work/alpha']},
                         semantic=False)
        self.assertIn('bohrium:a2', {c['session'] for c in hits['candidates']})
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.auth('vocab', 'AUTH-OLD')

        # The host verified account B: old candidates, evidence and aliases disappear immediately.
        self.auth('authorize', 'AUTH-B', identity='ID-B', allowed=['b1'])
        listed = self.auth('vocab', 'AUTH-B', status='all')
        self.assertEqual(listed['terms'], [])
        self.assertEqual(listed['relations'], [])
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM personal_vocab_evidence WHERE path LIKE 'bohrium://%'").fetchone()[0], 0)
        self.assertFalse(self.auth('pair_search', 'AUTH-B', query='年度计划', semantic=False)['candidates'])
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.auth('vocab', 'AUTH-A')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.auth('vocab_decide', 'AUTH-A', kind='relation', id=rel['id'], action='reject')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.auth('vocab_rebuild', 'AUTH-A')

        # The new account accumulates only its own vocabulary inside its authority.
        self.seed_bohrium('b1', 'AP 是接入点。', 'E:/work/beta', 'AUTH-B')
        listed = self.auth('vocab', 'AUTH-B', status='all')
        self.assertTrue(any(r['short'] == 'AP' and r['long'] == '接入点' for r in listed['relations']))
        self.assertNotIn('年度计划', json.dumps(listed, ensure_ascii=False))
        self.assertNotIn('bohrium:a1', json.dumps(listed, ensure_ascii=False))
        self.assertTrue(self.auth('vocab_rebuild', 'AUTH-B')['ok'])
        listed = self.auth('vocab', 'AUTH-B', status='all')
        self.assertNotIn('年度计划', json.dumps(listed, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
