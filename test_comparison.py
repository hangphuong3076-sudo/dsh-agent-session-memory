from pathlib import Path
import tempfile
import unittest

import memory


def sample(db,cwd):
    def store(sid,title,rows):
        source,ident=sid.split(':')
        memory.store_external(db,source+'://'+ident,'fixture',sid,str(cwd),title,rows[-1][3],rows)
    store('codex:plan','红杉甲方案',[
        ('1','user','红杉项目第一版允许使用云端，预算最多 100 元。',1000),
        ('2','assistant','建议采用云端索引方案。因为远程服务实测耗时 2 秒。',2000)])
    store('kimi:plan','红杉乙方案',[
        ('1','user','红杉项目现在改为完全离线。',3000),
        ('2','assistant','建议采用 SQLite 本地索引方案。因为本地实测耗时 1 秒。',4000),
        ('3','assistant','是否改为联网？',5000),
        ('4','user','如果改为联网，会怎么样？',6000)])


class ComparePlans(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=memory.connect(self.root/'cache.sqlite');self.addCleanup(self.db.close)
        sample(self.db,self.root)

    def dispatch(self,op,**args):
        return memory.dispatch(dict(op=op,chat='acceptance',**args),self.db,self.root)

    def test_two_choices_differences_and_every_quote(self):
        items=memory.search(self.db,'acceptance','红杉')['candidates']
        numbers={i['session']:i['number'] for i in items}
        self.assertEqual(len(numbers),2)
        self.assertEqual(len(self.dispatch('pair_search',query='红杉')['candidates']),2)
        report=self.dispatch('compare_choices',first=numbers['kimi:plan'],second=numbers['codex:plan'])
        self.assertEqual(self.dispatch('latest_pair')['a'],'kimi:plan')
        changes=report['changes']
        self.assertEqual(len(changes),1)
        self.assertEqual((changes[0]['before']['side'],changes[0]['after']['side']),('B','A'))
        self.assertEqual(changes[0]['status'],'用户提出调整')
        cites=[changes[0]['before'],changes[0]['after']]
        for section in report['sections']:
            for row in section['rows']:
                cites.extend(row[k] for k in ('a','b') if k in row)
        reasons=next(s for s in report['sections'] if s['name']=='理由与验证记录')
        self.assertTrue(any('1 秒' in r['status'] and '2 秒' in r['status'] for r in reasons['rows']))
        for c in cites:
            e=self.dispatch('evidence',session=c['session'],reference=c['reference'])
            self.assertEqual(c['quote'],e['text'][c['offset']:c['offset']+len(c['quote'])])
        for a,b in [(1,1),(0,2),(True,2)]:
            with self.assertRaises(ValueError):self.dispatch('compare_choices',first=a,second=b)
        with self.assertRaises(ValueError):self.dispatch('pair_compare',a='removed',b='kimi:plan')

    def test_chronology_unknown_separate_project_and_role(self):
        key='kimi://plan'
        self.db.execute("UPDATE sources SET cwd=? WHERE path=?",(str(self.root.parent/'different-project'),key))
        self.db.commit()
        def run():return self.dispatch('pair_compare',a='codex:plan',b='kimi:plan',query='红杉')
        self.assertIsNone(run()['changes'][0]['before'])
        self.db.execute("UPDATE sources SET cwd=? WHERE path=?",(str(self.root),key))
        self.db.execute("UPDATE messages SET occurred=NULL WHERE path=?",(key,));self.db.commit()
        self.assertIsNone(run()['changes'][0]['before'])
        memory.store_external(self.db,key,'other','kimi:plan',str(self.root),'导出记录',3000,[
            ('1','document','我决定改为完全离线。',3000)])
        report=run()
        self.assertEqual(report['changes'],[])
        self.assertTrue(next(s['rows'] for s in report['sections'] if s['name']=='未标注角色的材料'))

    def test_negative_and_implied_change(self):
        memory.store_external(self.db,'kimi://plan','updated','kimi:plan',str(self.root),'方案',4000,[
            ('1','user','红杉项目必须完全离线。',3000),('2','user','红杉项目只允许本地运行。',3500),
            ('3','user','不要改为联网。',4000)])
        report=self.dispatch('pair_compare',a='codex:plan',b='kimi:plan',query='红杉')
        self.assertEqual(len(report['changes']),1)
        self.assertIn('待核对',report['changes'][0]['status'])


    def test_budget_revision_in_one_chat_without_times(self):
        memory.store_external(self.db,'kimi://plan','budget','kimi:plan',str(self.root),'预算',0,[
            ('1','user','第一版预算最多 100 元。',None),('2','user','预算从 100 元改为 80 元。',None)])
        report=self.dispatch('pair_compare',a='kimi:plan',b='codex:plan',query='预算')
        self.assertEqual(len(report['changes']),1)
        change=report['changes'][0]
        self.assertEqual(change['before']['session'],'kimi:plan')
        self.assertIn('80 元',change['values'][0])
