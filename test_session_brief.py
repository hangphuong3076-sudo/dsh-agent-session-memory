"""Synthetic session excerpts only. An AI reading a summary may not disturb a prior selection."""
import json
from pathlib import Path

import index_store
import memory
from test_scope import Scope, T0
from test_round2_scope import ScopeCase, session


class Brief(Scope):
    def tool(self, op='read_session', **kw):
        return memory.dispatch(dict(op=op, chat='consumer', outbound=True, **kw), self.db, self.home)

    def test_page_limits_and_user_message_numbers(self):
        self.seed('codex:one', '甲' * 5000, ('assistant', '乙' * 3000, T0+1), '丙' * 2000, title='退火')
        first = self.tool(session='codex:one')
        self.assertEqual((first['title'],first['framework'],first['project']), ('退火','Codex','E:/课题/甲'))
        self.assertEqual((first['page'], first['pages'], first['who']), (1,2,'all'))
        self.assertEqual(sum(len(t['text']) for t in first['turns']),8000)
        self.assertNotIn('html', first['turns'][0])
        last = self.tool(session='codex:one',page=2)
        users = self.tool(session='codex:one', who='user')
        self.assertEqual([t['number'] for t in users['turns']],[1,3])
        self.assertEqual(users['pages'],1)
        self.assertEqual(last['turns'][0],users['turns'][1])
        self.assertEqual(users['turns'][1]['time'],T0+2000)
        self.seed('codex:two', *['轮次'+str(i) for i in range(21)])
        self.assertEqual(self.tool(session='codex:two',page=2)['turns'][0]['number'],21)

    def test_cut_secret_and_resume_without_replacing_selection(self):
        fake='sk-test-1234567890abcdefABCDEF123456'
        self.seed('codex:old','保留这句 样品蓝鲸')
        self.seed('codex:new','甲'*7988+' '+fake+' 末尾',title='实验 '+fake)
        self.tool('search', query='蓝鲸', semantic=False)
        selected=self.tool('select', number=1)
        before=index_store.load_receiver(self.db,'dsh:consumer')
        self.assertEqual(selected['session'],'codex:old')
        read=self.tool(session='codex:new')
        turn=read['turns'][0]
        self.assertTrue(turn['truncated'])
        self.assertEqual(turn['end_offset'],8000)
        tail=self.tool('quote',session='codex:new',reference=turn['reference'],offset=turn['end_offset'])
        self.assertIn('末尾',tail['quote'])
        combined=json.dumps([read,tail],ensure_ascii=False)
        for piece in ('sk-test-', 'abcdefABCDEF123456'):
            self.assertNotIn(piece,combined)
        self.assertEqual(before,index_store.load_receiver(self.db,'dsh:consumer'))
        self.assertIn('样品蓝鲸',self.tool('quote',reference=selected['evidence'][0]['reference'])['quote'])

    def test_bad_or_missing_input(self):
        self.seed('codex:doc', ('document','无逐条角色',T0))
        self.assertEqual(self.tool(session='codex:doc', who='user')['turns'],[])
        self.assertEqual(self.tool(session='codex:doc')['turns'][0]['role'],'document')
        for bad in ({'session':'unknown'},{'session':None},{'page':True},{'page':0},{'page':2},{'who':'assistant'}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.tool(**{'session':'codex:doc',**bad})

    def test_skill_registered_on_both_hosts(self):
        root=Path(memory.__file__).parent
        self.assertIn('skills',json.loads((root/'package.json').read_bytes())['files'])
        for path,prefix in [('cordis.patch.yml','dsh'),('bohrium/cordis.patch.yml','scix')]:
            patch=(root/path).read_text('utf8')
            self.assertIn(prefix+'-agent-session-memory/package.json',patch)
            self.assertIn('providerName: agent-session-memory',patch)
            self.assertIn('watch: false',patch)
        skill=(root/'skills/session-brief/SKILL.md').read_text('utf8')
        self.assertLessEqual(len(skill.splitlines()),120)
        for word in ('name: session-brief','memory_read_session','memory_read_quote','asm show','会话小结'):
            self.assertIn(word,skill)


class ScopedBrief(ScopeCase):
    def test_removed_account_cannot_read_old_page_or_its_quotes(self):
        self.op('authorize',authority='first',allowed=['mine'],identity='one')
        self.ingest(session('mine','本次有权读'),authority='first')
        kwargs=dict(session='bohrium:mine',host='bohrium',chat='live',outbound=True)
        record=self.op('read_session',authority='first',**kwargs)['turns'][0]
        self.assertEqual(record['text'],'本次有权读')
        self.op('authorize',authority='second',allowed=[],identity='two')
        with self.assertRaises(index_store.ScopeChanged):
            self.op('read_session',authority='first',**kwargs)
        with self.assertRaises(ValueError):
            self.op('read_session',authority='second',**kwargs)
        with self.assertRaises(ValueError):
            self.op('quote',authority='second',reference=record['reference'],**kwargs)
