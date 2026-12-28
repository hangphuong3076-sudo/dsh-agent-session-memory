import json
import sqlite3
from contextlib import closing
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import memory
from test_memory import fixture


def zcode_fixture(path, cwd):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE session(id,title,directory,time_updated,parent_id,time_deleted);
            CREATE TABLE message(id,session_id,data,sequence,time_created);
            CREATE TABLE part(id,message_id,session_id,data,sequence,time_created,time_updated);
        """)
        for sid,parent,deleted in [('root',None,None),('delegated','root',None),('deleted',None,123)]:
            db.execute('INSERT INTO session VALUES(?,?,?,?,?,?)',(sid,'ZCode 样例',cwd,1800,parent,deleted))
            db.execute('INSERT INTO message VALUES(?,?,?,?,?)',('m-'+sid,sid,'{"role":"user"}',1,100))
            for seq,body in enumerate([{'type':'text','text':'ZCode 红松讨论'},{'type':'text','text':'跳过','synthetic':True}]):
                db.execute('INSERT INTO part VALUES(?,?,?,?,?,?,?)',(sid+str(seq),'m-'+sid,sid,json.dumps(body),seq,100,120))


def chat_export():
    def node(parent,role,text):
        return dict(parent=parent,message=dict(author=dict(role=role),content=dict(parts=[text])))
    return dict(id='demo',title='ChatGPT 示例',update_time=123,current_node='answer',mapping={
        'start':node(None,'user','红松项目原话'),
        'discard':node('start','assistant','旧分支'),
        'answer':node('start','assistant','**保留证据**\n\n```python\nprint(42)\n```\n\n<script>alert(1)</script>\n\n'+'尾部原话'*160)})


class ProjectCatalog(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work=Path(temp.name)
        self.root=self.work/'sessions'
        self.db=memory.connect(self.work/'index.sqlite')
        self.addCleanup(self.db.close)
        self.zpath=self.work/'zcode.sqlite'
        override=patch.dict('os.environ',{'AGENT_MEMORY_ZCODE_DB':str(self.zpath),'AGENT_MEMORY_USER_DIR':str(self.work)})
        override.start()
        self.addCleanup(override.stop)

    def run_op(self,op,**args):
        return memory.dispatch(dict(op=op,chat='receiver',**args),self.db,self.root)

    def test_source_identity_markdown_branches_and_manual_groups(self):
        fixture(self.root,'dsh-fixture','同名目录','Harness 示例','红松项目')
        zcode_fixture(self.zpath,'E:/同名目录')
        export=chat_export()
        self.assertEqual(self.run_op('import_chatgpt',payload=export)['updated'],1)
        self.assertEqual(self.run_op('import_chatgpt',payload=[export])['unchanged'],1)
        self.run_op('manual_refresh')
        overview=self.run_op('overview')
        self.assertEqual(overview['sessions'],3)
        self.assertEqual(overview['coverage']['zcode'],'已连接')
        projects={p['framework']:p for p in overview['projects']}
        self.assertEqual(set(projects),{'dsh','zcode','chatgpt'})
        for source,project in projects.items():
            result=self.run_op('project',project=project['project_key'],framework=source)
            self.assertEqual(len(result['sessions']),1)
        self.run_op('classify',project='E:/同名目录',framework='zcode',label='研究')
        self.run_op('classify',project='chatgpt:demo',framework='chatgpt',label='研究')
        export['title']='新标题'
        self.run_op('import_chatgpt',payload=[export])
        by_source={p['framework']:p for p in self.run_op('overview')['projects']}
        self.assertEqual(by_source['chatgpt']['category'],'研究')
        self.assertEqual(by_source['zcode']['method'],'手动归类')
        self.assertEqual(by_source['dsh']['category'],'同名目录')
        self.run_op('classify',project='chatgpt:demo',framework='chatgpt',label='')
        self.assertEqual(next(p['method'] for p in self.run_op('overview')['projects'] if p['framework']=='chatgpt'),'未归类')
        read=self.run_op('transcript',session='chatgpt:demo')
        self.assertEqual([r['role'] for r in read['turns']],['user','assistant'])
        last=read['turns'][1]
        self.assertIn('<strong>保留证据</strong>',last['html'])
        self.assertIn('<pre>',last['html'])
        self.assertNotIn('<script>',last['html'])
        self.assertTrue(last['markdown'].endswith('尾部原话'*160))
        found=self.run_op('search',query='红松')
        self.assertEqual({c['framework'] for c in found['candidates']},{'ChatGPT','ZCode','DeepSeek Harness'})
        for candidate in found['candidates']:
            self.run_op('select',number=candidate['number'])
            quote=self.run_op('quote',reference=candidate['hit']['reference'])
            self.assertIn('红松',quote['quote'])

    def test_zcode_refresh_and_auto_category_override(self):
        project=self.work/'项目仓库'
        (project/'任务').mkdir(parents=True)
        (project/'package.json').write_text('{}')
        cwd=str(project/'任务')
        zcode_fixture(self.zpath,cwd)
        self.run_op('manual_refresh')
        self.assertEqual(self.run_op('overview')['projects'][0]['category'],project.name)
        self.run_op('classify',project=cwd,framework='zcode',label='')
        self.assertEqual(self.run_op('overview')['projects'][0]['method'],'未归类')
        with closing(sqlite3.connect(self.zpath)) as db, db:
            db.execute("UPDATE part SET data=?,time_updated=130 WHERE id='root0'",(json.dumps(dict(type='text',text='更新原话')),))
        self.run_op('index')
        self.assertEqual([r['markdown'] for r in self.run_op('transcript',session='zcode:root')['turns']],['更新原话'])
        with closing(sqlite3.connect(self.zpath)) as db, db:
            db.execute("UPDATE session SET time_deleted=999 WHERE id='root'")
        self.run_op('manual_refresh')
        self.assertFalse(self.run_op('overview')['projects'])


