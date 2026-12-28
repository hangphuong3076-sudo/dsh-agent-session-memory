"""Bohrium panel search, synthetic authorized sessions including the active parent."""
from test_round2_scope import ScopeCase, session


class PanelLookup(ScopeCase):
    def setUp(self):
        super().setUp()
        folder=self.home/'same'
        self.project={'cwd':[str(folder)]}
        parent=session('calib','用硅片 520.7 峰校准，先看 calib.csv。偏移 0.4 cm-1。',workspace=folder)
        parent['events'].append([1,'session/title',{'data':{'title':'拉曼光谱仪校准'}}])
        parent['last_seq']=1
        fork=session('fork','分叉后改用锗片 300.7 cm-1。',workspace=folder,fork='calib',fork_boundary=0)
        fork['events'][0][0]=2
        fork['events']=[parent['events'][0],[1,'session/title',{'data':{'title':'校准（分叉）'}}],*fork['events']]
        fork['last_seq']=2
        self.ingest(parent, fork,
            session('buffer','没有标题的会话：缓冲液 pH 7.4 怎么配？',workspace=folder),
            session('other','另一个课题 520.7 calib.csv。',workspace=self.home/'B'))

    def matches(self,query,**overrides):
        params=dict(chat='calib',host='bohrium',include_current=True,
                    query=query,scope=self.project,grouped=True)
        data=self.op('pair_search',**(params|overrides))
        return [c['session'] for c in data['candidates']]

    def test_active_parent_visible_in_current_project(self):
        self.assertEqual(self.op('recent',scope=self.project,preview=True)['total'],3)
        for query in ['硅片','拉曼','520','520.7','calib.csv','0.4']:
            with self.subTest(query=query):
                self.assertEqual(self.matches(query),['bohrium:calib'])
        self.assertEqual(self.matches('300.7'),['bohrium:fork'])
        self.assertEqual(self.matches('7.4'),['bohrium:buffer'])

    def test_default_tool_and_scope_exclusions_remain_in_force(self):
        self.assertEqual(self.matches('硅片',include_current=False),[])
        self.assertEqual(self.matches('硅片',include_current='true'),[])
        self.assertEqual(self.matches('硅片',scope={'exclude':['bohrium:calib']}),[])
        self.assertEqual(self.matches('硅片',scope={'sessions':['bohrium:fork']}),[])
        self.assertEqual(self.op('search',chat='calib',host='bohrium',query='硅片',scope=self.project)['total'],0)
        self.assertEqual(self.matches('硅片',chat='fork'),['bohrium:calib'])

    def test_fraction_or_suffix_does_not_substitute_for_a_full_token(self):
        folder=self.home/'same'
        self.ingest(session('a','520 7，520.71，520.7，CALIB.CSV。',workspace=folder),
                    session('b','7.4，520 7，520.70，1520.7，calib xlsx，noise.csv。',workspace=folder),
                    session('c','520，7，calib csv，calib-csv，calib.csvx。',workspace=folder))
        for q in ('520.7','calib.csv'):
            with self.subTest(q=q):
                self.assertEqual(self.matches(q,chat='b'),['bohrium:a'])
                self.assertEqual(self.op('locations',session='bohrium:b',query=q)['total'],0)
                hits=self.op('locations',session='bohrium:a',query=q)['hits']
                self.assertTrue(hits)
                self.assertTrue(all(item['quote'].casefold()==q for item in hits))
