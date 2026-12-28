import json
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import memory
import session_search


class SummarySearch(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        env=patch.dict('os.environ',{'AGENT_MEMORY_DIR':str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.db=memory.connect(self.root/'index.sqlite')
        self.addCleanup(self.db.close)

    def write_aliases(self,payload):
        path=self.root/'aliases.json'
        path.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
        return path

    def seed(self,key,title,body,updated):
        memory.store_external(self.db,'kimi://'+key,'1','kimi:'+key,'',title,updated,[(key,'user',body,updated)])

    def test_cache_first_and_persisted_night(self):
        with patch.object(memory,'refresh',return_value={}) as scan:
            self.seed('a','记录','一期课题',1)
            for op in ('reports','overview'):
                memory.dispatch({'op':op},self.db,self.root)
            scan.assert_not_called()
            self.assertFalse(memory.summarize(self.db,self.root,23)['partial'])
            self.assertTrue(memory.summarize(self.db,self.root,23).get('skipped'))
            self.assertEqual(scan.call_count,1)
            with closing(memory.connect(self.root/'index.sqlite')) as reopened:
                for op in ('reports','overview','pair_search'):
                    memory.dispatch(dict(op=op,query='课题'),reopened,self.root)
                self.assertTrue(memory.summarize(reopened,self.root,23).get('skipped'))
            self.assertEqual(scan.call_count,1)
            memory.summarize(self.db,self.root,23,manual=True)
            self.assertEqual(scan.call_count,2)
            self.assertTrue(memory.cached_overview(self.db)['cutoff'])

    def test_bilingual_fuzzy_sort_and_original(self):
        self.write_aliases({
            'groups':[
                ['玻尔','bohrium'],
                ['周赛','weekly challenge','weekly competition','weekly contest'],
                ['ppt','pptx','powerpoint','presentation','presentations','slide deck','slides','汇报','幻灯片','演示文稿'],
                ['skill','skills','技能'],
                ['优化','改进','提升','优化器','optimize','optimise','optimization','improve','improvement'],
            ],
            'one_way':{key:['周赛','weekly challenge']
                       for key in ('比赛','竞赛','比赛题','competition','contest')},
        })
        self.seed('topic','第三期','玻尔周赛需要改进幻灯片技能。另一个主题为望远镜。',200)
        for i in range(20):
            self.seed(str(i),'其他技能','skill setup guide',i+1)
        def find(q,order='relevance',offset=0):
            return memory.dispatch(dict(op='pair_search',query=q,sort=order,offset=offset),self.db,self.root)
        for query in ('Bohrium weekly competition optimize presentation skills','presntation','telescope','ppt 优化'):
            candidate=find(query)['candidates'][0]
            self.assertEqual(candidate['session'],'kimi:topic',query)
            hit=candidate['hit']
            evidence=memory.read_evidence(self.db,candidate['session'],hit['reference'])
            self.assertIn(hit['quote'],evidence['text'])
        self.seed('en','technical','Use a telescope for observations',201)
        self.assertIn('kimi:en',[c['session'] for c in find('望远镜')['candidates']])
        earliest=find('skill','oldest')
        self.assertEqual(earliest['total'],21)
        self.assertEqual(earliest['candidates'][0]['updated'],1)
        self.assertEqual(find('skill','oldest',15)['candidates'][-1]['updated'],200)
        self.assertEqual(find('skill','newest')['candidates'][0]['session'],'kimi:topic')

    def test_missing_alias_file_has_no_personal_expansions(self):
        self.assertEqual(session_search.load_aliases(),((),{},()))

    def test_overview_and_project_bound_persisted_titles(self):
        title='长标题'*101
        memory.store_external(self.db,'kimi://long-title','stamp','kimi:long-title','E:/project',
                              title,1,[('user','user','查询',1)])
        overview=memory.dispatch({'op':'overview'},self.db,self.root)
        project=next(row for row in overview['projects'] if row['framework']=='kimi')
        self.assertEqual(len(project['title']),200)
        sessions=memory.dispatch({'op':'project','project':project['project_key'],'framework':'kimi'},
                                 self.db,self.root)
        self.assertEqual(len(sessions['sessions'][0]['title']),200)

    def test_alias_groups_union_and_one_way_expansion(self):
        self.write_aliases({
            'groups':[['导出格式','svg'],['svg','矢量图']],
            'one_way':{'图标':['icon']},
        })
        variants=session_search.concepts(self.db,'svg',memory.terms)['svg']
        self.assertEqual(variants,('svg','导出格式','矢量图'))
        self.assertEqual(session_search.concepts(self.db,'图标',memory.terms)['图标'],('图标','icon'))

    def test_alias_file_reloads_when_mtime_changes(self):
        path=self.write_aliases({'groups':[['导出格式','svg']]})
        first=session_search.concepts(self.db,'svg',memory.terms)['svg']
        stat=path.stat()
        path.write_text(json.dumps({'groups':[['导出格式','vector']]},ensure_ascii=False),encoding='utf-8')
        os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns+1_000_000_000))
        second=session_search.concepts(self.db,'vector',memory.terms)['vector']
        self.assertEqual(first,('svg','导出格式'))
        self.assertEqual(second,('vector','导出格式'))

    def test_invalid_alias_file_names_path_in_chinese_error(self):
        path=self.root/'aliases.json'
        path.write_text('{',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'个人词表格式无效') as error:
            session_search.load_aliases()
        self.assertIn(str(path),str(error.exception))
        path.write_text(json.dumps({'groups':['错误类型']}),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'groups 必须'):
            session_search.load_aliases()

    def test_framework_filter_limits_candidates_and_total_before_paging(self):
        memory.store_external(self.db,'bohrium://first','1','bohrium:first','', 'Bohrium',1,
                              [('a','user','sharedfilter discussion',1)])
        memory.store_external(self.db,'kimi://second','1','kimi:second','', 'Kimi',2,
                              [('b','user','sharedfilter discussion',2)])
        all_sources=memory.dispatch({'op':'pair_search','query':'sharedfilter'},self.db,self.root)
        filtered=memory.dispatch({'op':'pair_search','query':'sharedfilter','framework':'bohrium','offset':0},self.db,self.root)
        empty_page=memory.dispatch({'op':'pair_search','query':'sharedfilter','framework':'bohrium','offset':1},self.db,self.root)
        self.assertEqual(all_sources['total'],2)
        self.assertEqual((filtered['total'],[c['framework'] for c in filtered['candidates']]),
                         (1,['玻尔 Bohrium']))
        self.assertEqual((empty_page['total'],empty_page['candidates']),(1,[]))


    def test_numbered_title_group_and_individual_locations(self):
        title='重复科研任务'*24
        for i in range(17):
            sid='s'+str(i)
            memory.store_external(self.db,'kimi://'+sid,'1','kimi:'+sid,'E:/project',title+sid,i+1,[
                ('1','user','写作02第一处。🙂第二次写作02。',i+1),
                ('2','assistant','记录\n'+('写作02 '*12),i+1)])
        self.seed('noise','其他记录','写作，参考 S002 或样本 02，另有写作020。',30)
        self.seed('separate','另一项目','写作02',25)
        result=memory.dispatch(dict(op='pair_search',query='写作02',grouped=True,sort='oldest'),self.db,self.root)
        self.assertEqual((result['total'],result['sessions']),(2,18))
        head=result['candidates'][0]
        self.assertEqual((head['session'],len(head['others'])),('kimi:s0',16))
        self.assertNotIn('kimi:noise',[c['session'] for c in result['candidates']])
        hits=[]
        for offset in (0,12):
            page=memory.dispatch(dict(op='locations',query='写作02',session=head['session'],offset=offset),self.db,self.root)
            self.assertEqual(page['total'],14)
            hits+=page['hits']
        self.assertEqual([(h['number'],h['line']) for h in hits[:3]],[(1,1),(1,1),(2,2)])
        self.assertEqual(len({(h['reference'],h['offset']) for h in hits}),14)
        for h in hits:
            text=memory.read_evidence(self.db,head['session'],h['reference'])['text']
            self.assertEqual(text[h['offset']:h['offset']+len(h['quote'])],'写作02')
        self.seed('metadata','写作02','与关键词无关的内容',9)
        self.assertEqual(memory.dispatch(dict(op='locations',query='写作02',session='kimi:metadata'),self.db,self.root)['hits'][0]['field'],'title')
