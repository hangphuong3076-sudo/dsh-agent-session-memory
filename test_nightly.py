import json
import os
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import memory
import nightly
from test_native import write_log


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=nightly.BEIJING)


def codex_log(home,cwd,messages):
    sid='12345678-1234-1234-1234-123456789099'
    path=home/'.codex/sessions/2026/11/20'/('rollout-'+sid+'.jsonl.zst')
    records=[dict(type='session_meta',payload=dict(id=sid,cwd=str(cwd)))]
    for i,(when,role,text) in enumerate(messages):
        records.append(dict(timestamp=at(when).isoformat(),type='event_msg',payload={
           'type':'item_completed','item':dict(type=role,id=str(i),content=[dict(type='Text',text=text)])}))
    write_log(path,records)
    return 'codex:'+sid


def harness_log(home,cwd,when):
    write_log(home/'.dsh/sessions/demo/second/session.jsonl',[
      dict(type='session',id='harness-2',cwd=str(cwd)),
      dict(type='user/message',time=int(at(when).timestamp()*1000),data=dict(source=dict(kind='user'),content='必须保留离线验收记录。'))])


class NightlyReports(unittest.TestCase):
    def test_workbuddy_injected_context_is_removed_but_user_query_counts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'AGENT_MEMORY_DIR':tmp}):
            root=Path(tmp)
            (root/'aliases.json').write_text(json.dumps({'groups':[['保留词']]},ensure_ascii=False),encoding='utf-8')
            with closing(memory.connect(root/'cache.db')) as db:
                when=int(at('2026-11-30T09:00').timestamp()*1000)
                body=('<system-reminder data-role="user-context">\n<user_info>injectword</user_info>\n'
                      '<identity_context>identitymarker</identity_context>\n</system-reminder>\n'
                      '<user_query>保留词</user_query>\n'
                      '<automation_system_reminder>automarker</automation_system_reminder>\n'
                      '<system-reminder data-role="user-context">尾部忽略词')
                memory.store_external(db,'workbuddy://wb1','1','workbuddy:wb1','E:/project','WB',when,
                                      [('u1','user',body,when)])
                terms=nightly.report_top_terms(db,'2026-11-30')
                self.assertEqual(terms,[{'term':'保留词','count':1,'sessions':1}])

    def test_report_top_terms_counts_user_messages_and_filters_code_and_stopwords(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'AGENT_MEMORY_DIR':tmp}):
            root=Path(tmp)
            aliases={
                'groups':[['自定义词','代码内词','助手专属词']],
                'stopwords':['自定义词'],
            }
            (root/'aliases.json').write_text(json.dumps(aliases,ensure_ascii=False),encoding='utf-8')
            with closing(memory.connect(root/'cache.db')) as db:
                when=int(at('2026-11-30T09:00').timestamp()*1000)
                memory.store_external(db,'codex://a','1','codex:a','E:/project','A',when,[
                    ('u1','user','人工智能 人工智能 机器学习 这个 我们 现在 可以\n```python\n代码内词\n``` 自定义词 the and for to of in is it this that you i we be with on as are can a an',when),
                    ('u2','user','人工智能',when+1),
                    ('a1','assistant','助手专属词',when+2),
                ])
                memory.store_external(db,'kimi://b','1','kimi:b','E:/project','B',when,[
                    ('u3','user','  人工智能  ',when+3),
                ])
                day='2026-11-30'
                db.execute('INSERT INTO daily_content VALUES(?,?,?,?)',(day,'[]','[]',b''))
                db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?,?)',
                           (day,'sig','built',1,0,'{}',0,0,0))
                result=nightly.read_report(db,day)['top_terms']
                terms={item['term']:item for item in result}
                self.assertEqual((terms['人工智能']['count'],terms['人工智能']['sessions']),(2,2))
                self.assertEqual((terms['机器学习']['count'],terms['机器学习']['sessions']),(1,1))
                self.assertTrue({'这个','我们','现在','可以','自定义词','代码内词','助手专属词',
                                 'the','and','for','to','of','in','is','it','this','that','you','i','we','be',
                                 'with','on','as','are','can','a','an'}.isdisjoint(terms))

                dictionary=nightly.dictionary_terms()
                self.assertTrue({'人工智能','人工'}.issubset(dictionary))
                memory.store_external(db,'pi://dictionary','1','pi:dictionary','E:/project','Dictionary',when,[
                    ('u4','user','人工智能',when),
                ])
                terms={item['term']:item for item in nightly.report_top_terms(db,day)}
                self.assertIn('人工智能',terms)
                self.assertNotIn('人工',terms)

    def test_cross_midnight_backfill_vector_and_citations(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'AGENT_MEMORY_USER_DIR':tmp,'AGENT_MEMORY_ZCODE_DB':tmp+'/absent'}):
            home=Path(tmp);project=home/'同一个项目';project.mkdir();(project/'package.json').write_text('{}')
            root=home/'.dsh/sessions'
            base=[('2026-11-19T22:25','UserMessage','我决定保留蓝铜光谱校准记录。'),
                  ('2026-11-19T22:30','AgentMessage','已完成蓝铜光谱拟合测试。')]
            sid=codex_log(home,project,base)
            harness_log(home,project,'2026-11-19T22:44')
            path=home/'cache.db'
            def run(db,when):
                return nightly.run_due(db,root,memory.refresh,memory.project_root_finder(),memory.terms,at(when))
            with closing(memory.connect(path)) as db:
                run(db,'2026-11-19T23:00')
                report=nightly.read_report(db,'2026-11-19')['reports']
                self.assertEqual(len(report),1)
                self.assertEqual((report[0]['messages'],report[0]['sessions'],report[0]['sources']),(3,2,['codex','dsh']))
                for item in report[0]['findings']:
                    self.assertIn(item['quote'],nightly.read_evidence(db,item['session'],item['reference'])['text'])
                hit=nightly.vector_search(db,'蓝铜光谱拟合',memory.terms)['hits'][0]
                self.assertEqual(hit['session'],sid)
                original=hit['reference']
                blob=db.execute("SELECT matrix FROM daily_content WHERE day='2026-11-19'").fetchone()[0]
                run(db,'2026-11-19T23:06')
                self.assertEqual(blob,db.execute("SELECT matrix FROM daily_content WHERE day='2026-11-19'").fetchone()[0])
            late=base+[('2026-11-19T23:55','AgentMessage','尚未完成第二轮验证。'),
                       ('2026-11-20T00:01','UserMessage','明天改用红外扫描方案。')]
            codex_log(home,project,late)
            with closing(memory.connect(path)) as db:
                run(db,'2026-11-20T08:00')
                old=nightly.read_report(db,'2026-11-19')['reports'][0]
                self.assertEqual(old['messages'],4)
                self.assertNotIn('红外',json.dumps(old,ensure_ascii=False))
                self.assertEqual(nightly.list_reports(db)['days'][0]['closed'],1)
                run(db,'2026-11-22T08:00')
                self.assertEqual(nightly.read_report(db,'2026-11-20')['reports'][0]['messages'],1)
                self.assertEqual(nightly.read_report(db,'2026-11-21')['reports'],[])
                codex_log(home,project,[late[-1]])
                run(db,'2026-11-22T09:00')
                self.assertTrue(nightly.read_evidence(db,sid,original)['missing'])
                self.assertEqual(nightly.read_report(db,'2026-11-19')['reports'][0]['sources'],['dsh'])
