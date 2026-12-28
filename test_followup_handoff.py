from test_handoff import Handoff,T0,MINE

class Followup(Handoff):
    def seed(self,*msgs):
        self.talk('codex:one',MINE,'问答',[('assistant' if i%2 else 'user',q) for i,q in enumerate(msgs)],T0)

    def view(self,query='',mode='brief',**args):
        return self.draft(sessions=['codex:one'],query=query,mode=mode,**args)

    def test_metadata(self):
        self.seed('空白组的编号是 BL-072，记录上的批次号是 K53。')
        d=self.view()
        self.assertFalse(d['sections']['current']+d['sections']['next'])
        self.assertTrue(any('K53' in i['text'] and not i['checked'] for i in d['sections']['unclassified']))

    def test_record(self):
        self.seed('请记录批次号 K53。')
        self.assertTrue(any('K53' in i['text'] for i in self.view()['sections']['current']))

    def test_suggestion(self):
        self.seed('这个谱图用什么格式便于后续排版？','建议导出 PDF，图宽设成 166 mm。')
        d=self.view()
        item,=d['sections']['pending']
        self.assertFalse(item['checked'])
        self.assertNotIn('建议导出 PDF',d['markdown'])
        explicit=self.view(include=[item['id']])
        self.assertIn('先向用户确认',explicit['markdown'])
        self.assertFalse(explicit['sections']['current'])
        self.assertIn(['PDF'],self.values(self.view(decisions={item['id']:'confirm'}),'current'))
        self.assertFalse(self.view(decisions={item['id']:'reject'})['sections']['pending'])

    def test_claim(self):
        self.seed('完成复核：请把图注改成宋体，并导出 PDF。','已完成：图注已改成宋体，PDF 已导出。')
        d=self.view()
        self.assertFalse(d['sections']['done'])
        item,=d['sections']['pending']
        self.assertFalse(item['checked'])
        self.assertNotIn('助手称',d['markdown'])
        self.assertTrue(self.view(decisions={item['id']:'confirm'})['sections']['done'])
        self.assertFalse(self.view(decisions={item['id']:'reject'})['sections']['done'])

    def test_label(self):
        self.seed('确认复核：请把图注改成宋体，并导出 PDF。','好的。','请确认是否完成。','已完成，图注已改好，PDF 已导出。')
        d=self.view()
        self.assertEqual(len(d['sections']['current']),2)
        self.assertFalse(d['sections']['done'])
        self.assertFalse(any(i['checked'] for i in d['sections']['pending']))

    def test_input(self):
        self.seed('请查看输入文件 raw_421.csv，核对 520.7 峰。')
        d=self.view()
        self.assertEqual(len(d['sections']['current']),2)
        self.assertFalse(any(i['text'].startswith('交付') for i in d['sections']['next']))

    def test_double_question(self):
        q='图宽到底设成 89 mm 还是 183 mm？图要 PDF 还是 SVG？'
        ans='就按 183 mm，PDF。'
        self.seed(q,'双栏用 183 mm，输出 PDF。',ans)
        for mode in ('brief','full'):
            for query in ('','图宽 PDF','图宽 格式','格式','PDF','图宽'):
                d=self.view(query,mode)
                current=d['sections']['current']
                txt=[i['text'] for i in current]
                self.assertFalse(d['sections']['pending'],(query,txt))
                self.assertEqual(sum('PDF' in x for x in txt),int(query!='图宽'),(query,txt))
                self.assertEqual(sum('183' in x and '图宽' in x for x in txt),int(query not in ('PDF','格式')),(query,txt))
                self.assertEqual(len(txt),2 if query in ('','图宽 PDF','图宽 格式') else 1,(query,txt))
                for i in current:
                    for e in i['evidence']:
                        self.assertTrue(any(t.startswith(e['quote'],e['offset']) for t in (q,ans)))
                if query in ('PDF','格式'):self.assertNotIn('183',d['markdown'])
                self.assertEqual(len(d['sections']['next']),len(txt))
