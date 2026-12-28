"""What a search may see is decided before anything is ranked. Synthetic data, keyword lane only."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import index_store
import memory
import minilm
import session_search

DAY = 86400000
T0 = 1796000000000
LABELS = {'kimi': 'Kimi Code', 'codex': 'Codex', 'bohrium': '玻尔 Bohrium'}


class Scope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': tmp.name, 'AGENT_MEMORY_MODEL_DIR': str(self.home/'none')})
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home/'history-v1.sqlite')
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS project_roots(cwd TEXT PRIMARY KEY,root TEXT)')
            self.db.execute('CREATE TABLE IF NOT EXISTS source_policy(source TEXT PRIMARY KEY,enabled INTEGER NOT NULL)')

    def seed(self, sid, *turns, cwd='E:/课题/甲', title='会话', updated=None):
        """turns: text, or (role, text, time). The time defaults to one second per message."""
        rows = [(str(i), *(t[:2] if isinstance(t, tuple) else ('user', t)), t[2] if isinstance(t, tuple) else T0+i*1000) for i, t in enumerate(turns)]
        memory.store_external(self.db, sid.replace(':', '://', 1), '1', sid, cwd, title,
                              max((r[3] or 0 for r in rows), default=0) if updated is None else updated, rows)

    def search(self, query, scope=None, chat='', limit=15, **args):
        return session_search.ranked(self.db, chat, query, limit, LABELS, memory.terms, scope=scope, **args)

    def found(self, query, **scope):
        return sorted(c['session'] for c in self.search(query, scope)['candidates'])

    def body(self, sid, reference):
        return self.db.execute('SELECT m.body FROM messages m JOIN sources s ON s.path=m.path WHERE s.sid=? AND m.ref=?', (sid, reference)).fetchone()[0]


class Allowed(Scope):
    def test_a_folder_is_the_same_however_it_is_written(self):
        self.seed('kimi:a', '蓝鲸', cwd='E:/Study/Whale')
        self.seed('codex:b', '蓝鲸', cwd='//?/E:/Study/Whale'.replace('/', chr(92)))
        self.seed('codex:c', '蓝鲸', cwd='F:/other/Whale')
        self.seed('codex:d', '蓝鲸', cwd='')
        spellings = ['E:/Study/Whale', *(c.replace('/', chr(92)) for c in ('E:/Study/Whale/', '//?/E:/Study/Whale')), 'e:/study/x/../WHALE/']
        for cwd in spellings if os.name == 'nt' else spellings[:1]:
            with self.subTest(cwd=cwd):
                self.assertEqual(self.found('蓝鲸', cwd=[cwd]), ['codex:b', 'kimi:a'])
        self.assertEqual([self.found('蓝鲸', cwd=cwd) for cwd in ([''], ['E:/Study'], [])], [[], [], []])
        groups = {c['session']: c['group'] for c in self.search('蓝鲸')['candidates']}
        self.assertEqual(len(set(groups.values())), 3)
        self.assertEqual(self.found('蓝鲸', groups=[groups['kimi:a']]), ['codex:b', 'kimi:a'])
        self.assertEqual(self.found('蓝鲸', groups=[groups['codex:d']]), ['codex:d'])

    def test_repository_root_and_manual_category_define_the_project(self):
        self.seed('kimi:a', '蓝鲸', cwd='E:/repo/docs')
        self.seed('kimi:b', '蓝鲸', cwd='E:/repo/src')
        self.seed('kimi:c', '蓝鲸', cwd='D:/别处')
        with self.db:
            self.db.executemany('INSERT INTO project_roots VALUES(?,?)', [('E:/repo/docs', 'E:/repo'), ('E:/repo/src', 'E:/repo'), ('D:/别处', '')])
            self.db.execute("INSERT INTO categories VALUES('kimi','D:/别处','鲸类')")
            self.db.execute("INSERT INTO categories VALUES('kimi','E:/repo/src','鲸类')")
        rows = {r['sid']: r for r in session_search.scope_rows(self.db).values()}
        self.assertEqual(set(rows['kimi:a']), {'path', 'sid', 'cwd', 'title', 'updated', 'framework', 'label', 'root', 'group'})
        self.assertEqual(rows['kimi:a']['group'], index_store.group_id(None, 'E:/repo/docs', 'kimi:a', 'E:/repo'))
        self.assertEqual(self.found('蓝鲸', groups=['label:鲸类']), ['kimi:b', 'kimi:c'])
        # The folder condition asks for the folder, whatever category the user gave it.
        self.assertEqual(self.found('蓝鲸', cwd=['E:/repo/docs']), ['kimi:a', 'kimi:b'])

    def test_conditions_combine_and_unknown_ones_are_refused(self):
        self.seed('kimi:a', '蓝鲸')
        self.seed('codex:b', '蓝鲸')
        self.seed('codex:c', '蓝鲸')
        self.assertEqual(self.found('蓝鲸', frameworks=['codex'], exclude=['codex:b']), ['codex:c'])
        self.assertEqual(self.found('蓝鲸', sessions=['kimi:a', 'codex:b'], frameworks=['codex']), ['codex:b'])
        self.assertEqual((self.found('蓝鲸', frameworks=[]), self.found('蓝鲸', sessions=[])), ([], []))
        self.assertEqual([c['session'] for c in self.search('蓝鲸', {'frameworks': ['codex']}, framework='kimi')['candidates']], [])
        self.assertEqual([c['session'] for c in self.search('蓝鲸', {'frameworks': ['codex', 'kimi']}, chat='codex:b', framework='codex')['candidates']], ['codex:c'])
        for wrong in ({'project': ['x']}, {'groups': 'label:x'}, {'groups': None}, {'sessions': [1]}, {'since': '2026'}, {'since': True},
                      {'until': 1.5}, {'since': 2, 'until': 1}, ['codex'], 'codex'):
            with self.subTest(scope=wrong), self.assertRaisesRegex(ValueError, '检索范围'):
                self.search('蓝鲸', wrong)

    def test_disabled_source_is_never_visible(self):
        self.seed('kimi:a', '蓝鲸')
        self.seed('codex:b', '蓝鲸')
        with self.db:
            self.db.execute("INSERT INTO source_policy VALUES('codex',0)")
        self.assertEqual((self.found('蓝鲸'), self.found('蓝鲸', frameworks=['codex']), self.found('')), (['kimi:a'], [], ['kimi:a']))

    def test_total_and_pages_count_allowed_sessions_only(self):
        for i in range(30):
            self.seed(f'codex:{i:02}', '蓝鲸 观测')
        for i in range(7):
            self.seed(f'kimi:{i:02}', '蓝鲸')
        pages = [self.search('蓝鲸', {'frameworks': ['kimi']}, limit=3, offset=offset) for offset in (0, 3, 6, 9)]
        self.assertEqual([p['total'] for p in pages], [7]*4)
        self.assertEqual(sorted(c['session'] for p in pages for c in p['candidates']), [f'kimi:{i:02}' for i in range(7)])


class Period(Scope):
    def setUp(self):
        super().setUp()
        self.seed('kimi:long', ('user', '蓝鲸 初稿', T0), ('assistant', '蓝鲸 初稿 第一版 已写', T0+10), ('user', '红松 初稿', T0+DAY), ('user', '蓝鲸 定稿', T0+2*DAY), title='蓝鲸 总结')
        self.seed('kimi:late', ('user', '蓝鲸 新想法', T0+2*DAY), title='其他')

    def test_hits_snippets_and_matched_words_come_from_the_period(self):
        first = self.search('蓝鲸 红松 定稿', {'until': T0+100})
        self.assertEqual([c['session'] for c in first['candidates']], ['kimi:long'])
        hit = first['candidates'][0]['hit']
        self.assertEqual((first['candidates'][0]['matched'], hit['quote'], hit['time'], hit['role']), (['蓝鲸'], '蓝鲸 初稿', T0, 'user'))
        second = self.search('蓝鲸 红松 定稿', {'since': T0+DAY, 'until': T0+DAY})['candidates']
        self.assertEqual([(c['session'], c['matched'], c['hit']['quote']) for c in second], [('kimi:long', ['红松'], '红松 初稿')])
        self.assertEqual(self.found('蓝鲸', since=T0+2*DAY), ['kimi:late', 'kimi:long'])
        self.assertEqual(self.found('蓝鲸', since=T0+3*DAY), [])
        # Both ends belong to the period. A title is as old as its session.
        self.assertEqual(self.found('初稿', since=T0+10, until=T0+10), ['kimi:long'])
        self.assertEqual(self.found('总结', until=T0+100), [])
        self.assertEqual(self.found('总结', since=T0+DAY), ['kimi:long'])

    def test_message_without_time_uses_the_time_of_its_session(self):
        self.seed('codex:none', ('user', '蓝鲸 无时间', None), updated=T0+5*DAY)
        self.seed('codex:never', ('user', '蓝鲸 无时间', None), updated=0)
        self.assertEqual(self.found('无时间', since=T0+5*DAY, until=T0+5*DAY), ['codex:none'])
        self.assertEqual(self.found('无时间', until=T0+9*DAY), ['codex:none'])
        self.assertEqual(self.found('无时间', since=0), ['codex:none'])
        both = {c['session']: c for c in self.search('无时间')['candidates']}
        self.assertEqual({k: (c['updated'], c['hit']['time']) for k, c in both.items()}, {'codex:none': (T0+5*DAY, None), 'codex:never': (None, None)})


class Hits(Scope):
    def check(self, candidate):
        hit = candidate['hit']
        if hit['field'] == 'message':
            text = self.body(candidate['session'], hit['reference'])
            self.assertEqual(set(hit), {'field', 'role', 'quote', 'reference', 'offset', 'time'})
        else:
            text = self.db.execute(f"SELECT {hit['field']} FROM sources WHERE sid=?", (candidate['session'],)).fetchone()[0]
            self.assertEqual(set(hit), {'field', 'quote', 'offset', 'reference'})
        self.assertEqual(text[hit['offset']:hit['offset']+len(hit['quote'])], hit['quote'])
        self.assertLessEqual(len(hit['quote']), 170)
        return hit

    def test_title_and_folder_hits_point_to_the_exact_place(self):
        self.seed('kimi:t', '无关正文', title='🙂'*90+'实验记录 蓝鲸迁徙 '+'尾'*150, cwd='E:/资料/红松林')
        hit = self.check(self.search('蓝鲸迁徙')['candidates'][0])
        self.assertEqual((hit['field'], '蓝鲸迁徙' in hit['quote'], hit['reference']), ('title', True, ''))
        hit = self.check(self.search('红松林')['candidates'][0])
        self.assertEqual((hit['field'], hit['quote']), ('cwd', 'E:/资料/红松林'))
        self.seed('kimi:t', '正文也有蓝鲸迁徙', title='蓝鲸迁徙')
        self.assertEqual(self.check(self.search('蓝鲸迁徙')['candidates'][0])['field'], 'message')
        for query, field in (('蓝鲸迁徙', 'message'), ('红松', 'title')):
            self.seed('kimi:t', '正文也有蓝鲸迁徙', title='红松')
            for located in session_search.locations(self.db, 'kimi:t', query, 0, memory.terms)['hits']:
                self.assertEqual((located['field'], located['time'], bool(located['reference'])), (field, T0 if field == 'message' else None, field == 'message'))

    def test_quote_is_centred_on_the_densest_match(self):
        body = '🙂先说蓝鲸。'+'无关内容，'*80+'这里决定：蓝鲸和红松都要观测。'+'其他事项。'*80
        self.seed('kimi:long', body)
        hit = self.check(self.search('蓝鲸 红松')['candidates'][0])
        self.assertIn('蓝鲸和红松都要观测', hit['quote'])
        middle = body.index('蓝鲸和红松')+2.5-hit['offset']
        self.assertTrue(75 <= middle <= 95, middle)

    def test_the_user_is_quoted_rather_than_the_echo(self):
        self.seed('kimi:a', '最终采用蓝鲸方案。', ('assistant', '好的，蓝鲸方案，蓝鲸方案已记录。', T0+1), ('assistant', '蓝鲸方案总结', T0+2))
        self.assertEqual(self.check(self.search('蓝鲸方案')['candidates'][0])['role'], 'user')
        self.seed('kimi:b', '红松再说', ('assistant', '云杉、银杏、红松三种都适合。', T0+1))
        self.assertEqual(self.check(self.search('云杉 银杏 红松')['candidates'][0])['role'], 'assistant')

    def test_a_passage_found_by_both_lanes_is_shown_once(self):
        self.seed('kimi:a', '采用蓝鲸方案。', '另外一条完全不同的消息。')
        refs = [r[0] for r in self.db.execute("SELECT ref FROM messages WHERE role!='metadata' ORDER BY id")]
        for ref, role, quote, same in ((refs[0], 'user', '采用蓝鲸方案。', True), (refs[1], 'user', '另外一条完全不同的消息。', False), ('', 'title', '会话', True)):
            passage = dict(score=.8, reference=ref, role=role, turn=1, slot=0, offset=0, quote=quote)
            with self.subTest(quote=quote), patch.object(minilm, 'retrieve', lambda *a, **k: ({'kimi://a': passage}, '')):
                found = self.search('蓝鲸方案')['candidates'][0]
                self.assertEqual(found['semantic'], dict(score=.8, same=True) if same else passage)
                self.assertEqual(json.dumps(found, ensure_ascii=False).count('采用蓝鲸方案。'), 1)


class OneAnswer(Scope):
    def test_a_commit_during_the_search_does_not_mix_two_states(self):
        self.seed('kimi:a', '蓝鲸 第一版')
        self.seed('kimi:b', '蓝鲸 第一版')
        calls = []

        def meanwhile():
            # Another process replaces one session and removes the other between two steps of the search.
            if not calls:
                with closing(memory.connect(self.home/'history-v1.sqlite')) as other:
                    memory.store_external(other, 'kimi://a', '2', 'kimi:a', 'E:/课题/甲', '会话', T0, [('0', 'user', '改写后没有那个词', T0)])
                    with other:
                        memory.clear_source(other, 'kimi://b')
            calls.append(1)
        found = self.search('蓝鲸', cancelled=meanwhile)
        self.assertEqual([c['hit']['quote'] for c in found['candidates']], ['蓝鲸 第一版']*2)
        self.assertEqual(self.search('蓝鲸')['total'], 0)
        self.assertFalse(self.db.in_transaction)

    def test_cancel_and_keyword_only(self):
        self.seed('kimi:a', '蓝鲸')
        with self.assertRaisesRegex(InterruptedError, '检索已取消'):
            self.search('蓝鲸', cancelled=lambda: True)
        with patch.object(minilm, 'retrieve', side_effect=AssertionError('vector lane was used')):
            self.assertEqual(self.search('蓝鲸', semantic=False)['total'], 1)

    def test_result_does_not_depend_on_the_hash_seed(self):
        for i in range(12):
            self.seed(f'kimi:{i}', '蓝鲸观测方案，最后交 SVG。', ('assistant', '蓝鲸方案已导出 PDF。', T0+1), cwd=f'E:/{i % 3}')
        code = ("import sys,json,memory,session_search\nfrom pathlib import Path\ndb=memory.connect(Path(sys.argv[1]))\n"
                "print(json.dumps([session_search.ranked(db,'',q,15,{},memory.terms,scope={'exclude':['kimi:1','kimi:2']}) for q in ('蓝鲸 方案 观测','最后要交什么格式')]))")
        out = [subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code, str(self.home/'history-v1.sqlite')], capture_output=True, text=True, encoding='utf-8',
                              env={**os.environ, 'PYTHONHASHSEED': seed, 'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)}, cwd=Path(memory.__file__).parent)
               for seed in ('1', '2')]
        self.assertEqual(out[0].stdout, out[1].stdout)
        self.assertEqual([r['total'] for r in json.loads(out[0].stdout or '[]')], [10, 10], out[0].stderr)

    def test_selected_evidence_does_not_depend_on_the_hash_seed(self):
        self.seed('kimi:det', 'alpha '+'x'*800+' beta')
        code = ("import sys,json,memory\nfrom pathlib import Path\ndb=memory.connect(Path(sys.argv[1]))\n"
                "memory.search(db,'receiver','alpha beta')\n"
                "print(json.dumps(memory.dispatch({'op':'select','chat':'receiver','number':1},db,Path(sys.argv[2])),ensure_ascii=False,sort_keys=True))\n")
        out = [subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code, str(self.home/'history-v1.sqlite'), str(self.home/'sessions')],
                              capture_output=True, text=True, encoding='utf-8',
                              env={**os.environ, 'PYTHONHASHSEED': seed, 'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)},
                              cwd=Path(memory.__file__).parent)
               for seed in ('1', '2', '3')]
        self.assertEqual([run.stderr for run in out], ['', '', ''])
        self.assertTrue(out[0].stdout)
        self.assertEqual(len({run.stdout for run in out}), 1)
        picked = json.loads(out[0].stdout)
        self.assertTrue(any(row['quote'].startswith('alpha ') for row in picked['evidence']), picked['evidence'][:2])

    def test_a_typo_is_corrected_to_a_word_of_the_allowed_sessions(self):
        self.seed('kimi:a', 'The presentation is ready.')
        self.seed('codex:b', 'I like presentatoin mistakes and representation.', 'presentatoin')
        self.assertEqual(self.found('presentatoin', frameworks=['kimi']), ['kimi:a'])

    def test_locations_read_the_question_like_the_search(self):
        self.seed('kimi:a', '先导出 PNG。\n🙂格式再说', ('assistant', '好的', T0+1), ('user', '改为只交 SVG', None), title='成图')
        hits = session_search.locations(self.db, 'kimi:a', '最后要交什么格式', 0, memory.terms)
        self.assertEqual((hits['total'], [(h['quote'], h['number'], h['line'], h['offset'], h['time']) for h in hits['hits']]),
                         (3, [('PNG', 1, 1, 4, T0), ('格式', 1, 2, 10, T0), ('SVG', 3, 1, 5, None)]))
        with self.assertRaises(ValueError):
            session_search.locations(self.db, 'kimi:none', '格式', 0, memory.terms)


if __name__ == '__main__':
    unittest.main()
