"""Topic words, typed values and natural questions. Synthetic data, keyword lane only."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import lexicon
import memory
import session_search

DAY = 86400000
T0 = 1796000000000


class Values(unittest.TestCase):
    def check(self, text, *expected):
        found = lexicon.values_in(text)
        self.assertEqual([(v.slot, v.value) for v in found], list(expected), text)
        for v in found:
            self.assertTrue(text[v.start:v.end].strip() == text[v.start:v.end] != '', text)
        return found

    def test_format_names_need_free_edges(self):
        for text, values in {
                '先导出 PNG。': 'PNG', '改为只交可编辑 SVG，取消 PNG。': 'SVG PNG', '已导出 figure.svg。': 'SVG', '给我PDF版': 'PDF', 'SVG/PDF/tif 都行': 'SVG PDF TIFF',
                'export the PDFs': 'PDF', '导出成 Word': 'DOCX', 'Word 版': 'DOCX', '导出成 md 文件': 'MARKDOWN', '看 README.md': 'MARKDOWN', 'ＰＤＦ': 'PDF', 'data.jsonl': 'JSONL',
                'svg2pdf 和 PDFium 都装好了吗？': '', 'json.loads(x)': '', 'r = resp.json()': '', '安装 python-docx 和 pdf-lib': '', 'save_svg()': '',
                'in other words, the word is new': '', '跑一次 MD 模拟': ''}.items():
            self.check(text, *(('format', v) for v in values.split()))

    def test_numbers_dates_and_units(self):
        for text, slot, values in (
                ('预算从 100 元改为 80 元。', 'budget', ['100 元', '80 元']), ('控制在 1,200.50元以内', 'budget', ['1200.50 元']), ('预算 5 万以内', 'budget', ['5 万元']),
                ('一共两万五千元', 'budget', ['25000 元']), ('80-100 元', 'budget', ['80-100 元']), ('￥100 就行', 'budget', ['100 元']),
                ('分辨率至少 300 DPI。', 'dpi', ['300 DPI']), ('savefig(dpi=600)', 'dpi', ['600 DPI']), ('３００ｄｐｉ', 'dpi', ['300 DPI']),
                ('正文 6000 字，摘要三百字', 'length', ['6000 字', '300 字']), ('不超过 8 页', 'length', ['8 页']), ('about 3000 words', 'length', ['3000 词']),
                ('初稿请在 12 月 25 日前给我', 'deadline', ['12月25日']), ('截止日期是 2026/3/5', 'deadline', ['2026-03-05']), ('最晚下星期三', 'deadline', ['下周三']),
                ('due by Friday', 'deadline', ['Friday']), ('月底前提交', 'deadline', ['月底'])):
            self.check(text, *((slot, v) for v in values))
        for text in ('200 元素样本', '3 元组', '一元二次方程', '第 3 页的图', '下一页', '3 个字段', '十字路口', '3 天前', '版本 0.9 之前', '12 月 25 日提交了代码', '截止频率取 20 Hz'):
            self.check(text)

    def test_network_language_and_delivery(self):
        for text, expected in (('这个项目必须完全离线。', ('network', '离线')), ('现在允许使用云端。', ('network', '云端')), ('节点不能连外网', ('network', '离线')), ('在本地跑就行', ('network', '离线')),
                               ('要不要联网？', ('network', '云端')), ('正文用英文写', ('language', '英文')), ('中英文都要', ('language', '双语')), ('先不要推送', ('delivery', '推送')),
                               ('git push 到远程', ('delivery', '推送'))):
            self.check(text, expected)
        for text in ('下载到本地', '在线性区内测量', '互联网公司', '国外网站', '新品发布会', 'arr.push(1)'):
            self.check(text)

    def test_spans_are_code_points_of_the_original_text(self):
        text = '🙂🙂 İ 导出 ＳＶＧ，预算１００元'
        self.assertEqual([(v.value, text[v.start:v.end]) for v in lexicon.values_in(text)], [('SVG', 'ＳＶＧ'), ('100 元', '１００元')])

    def test_questions_name_a_topic_without_a_value(self):
        for text, slots in {'最后要交什么格式': 'format', '图片用哪种文件类型': 'format', '现在到底交什么': 'format', '一共能花多少钱': 'budget', '这个工具能不能联网': 'network',
                            '什么时候交初稿': 'deadline', '综述要写多长': 'length', '分辨率要求是多少': 'dpi', '用什么语言写': 'language', '发布到哪里': 'delivery',
                            'what format do we need': 'format', '格式用 SVG': '', '离线还是云端': '', '把代码格式化': '', '编程语言': '', '能量分辨率': '', '截止频率': '', '改成本地模型': '',
                            'SVG 的分辨率要多少': 'dpi'}.items():
            self.assertEqual(' '.join(lexicon.open_topics(text)), slots, text)
        self.assertEqual(lexicon.topics_in('SVG 的预算'), ['format', 'budget'])

    def test_vocabulary_is_well_formed(self):
        self.assertTrue({'format', 'network', 'budget', 'dpi', 'deadline', 'length', 'language', 'delivery'} <= set(lexicon.TOPICS))
        for slot, topic in lexicon.TOPICS.items():
            self.assertTrue({'label', 'kind', 'ask', 'values'} <= set(topic))
            self.assertIn(topic['kind'], ('set', 'single'))
            for value, words in topic['values'].items():
                for word in () if topic.get('number') else words:
                    # Ambiguous words such as 'word' count only in context.
                    text = f'用 {word.replace(".", "a.")} 格式' if slot == 'format' else word
                    self.assertEqual([v.value for v in lexicon.values_in(text, (slot,))], [value], word)


class Index(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {'AGENT_MEMORY_DIR': tmp.name, 'AGENT_MEMORY_MODEL_DIR': str(self.home/'none')})
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home/'history-v1.sqlite')
        self.addCleanup(self.db.close)

    def load(self, sessions):
        for sid, (cwd, title, day, turns) in sessions.items():
            rows = [(str(i), role, text, T0+day*DAY+i*1000) for i, (role, text) in enumerate(turns)]
            memory.store_external(self.db, sid.replace(':', '://', 1), '1', sid, cwd, title, rows[-1][3], rows)

    def say(self, *texts, **sessions):
        self.load({'kimi:'+name: ('E:/a', '会话', day, [('user', t) for t in ([text] if isinstance(text, str) else text)])
                   for day, (name, text) in enumerate([*((f'n{i}', t) for i, t in enumerate(texts)), *sessions.items()])})

    def search(self, query, **scope):
        return session_search.ranked(self.db, '', query, 15, {}, memory.terms, scope=scope)

    def order(self, query, **scope):
        return [c['session'].removeprefix('kimi:') for c in self.search(query, **scope)['candidates']]


class Questions(Index):
    def test_question_words_are_no_concepts_unless_nothing_else_is_asked(self):
        read = lambda query: list(session_search.concepts(self.db, query, memory.terms))
        self.assertEqual(read('最后要交什么格式'), ['格式'])
        self.assertEqual(read('请问我们之前的存储方案到底是怎么定的'), ['存储', '方案'])
        self.assertEqual(read('what is the final output format'), ['output', 'format'])
        self.assertEqual((read('最后'), read('怎么样'), read('which')), (['最后'], ['怎么样'], ['which']))
        # A name the dictionary does not know stays in one piece.
        self.assertEqual(read('那个钙钛矿的成图方案'), ['钙钛矿', '成图', '方案'])
        self.say('最后再说', '方案待定')
        self.assertEqual((self.order('最后'), self.order('最后怎么定方案')), (['n0'], ['n1']))

    def test_values_answer_a_question_below_the_asked_word(self):
        self.say('天气不错', '把代码格式化', '看一下 README.md', word='格式再确认一次。', old='先导出 PNG。', new='改为只交可编辑 SVG，取消 PNG。', ask='要不要也交 PDF？')
        found = self.search('最后要交什么格式')
        self.assertEqual([(c['session'], c['matched']) for c in found['candidates']],
                         [('kimi:word', ['格式']), ('kimi:new', ['输出格式']), ('kimi:old', ['输出格式']), ('kimi:ask', ['输出格式'])])
        self.assertEqual(found['candidates'][1]['hit']['quote'], '改为只交可编辑 SVG，取消 PNG。')
        # A concrete value is a word like any other.
        self.assertEqual((self.order('SVG'), sorted(self.order('PNG'))), (['new'], ['new', 'old']))
        self.assertEqual(self.search('SVG')['candidates'][0]['matched'], ['svg'])
        self.assertEqual(self.order('交 SVG 格式')[0], 'new')
        self.assertNotIn('kimi:old', self.order('TIFF 格式'))
        # A single keyword is found inside longer words as well, before any value.
        self.assertEqual(set(self.order('格式')[:2]), {'word', 'n1'})

    def test_the_same_value_in_another_spelling_is_a_match(self):
        self.say('统一导出 TIFF。', '节点已经断网。', '给导师一份 docx', '其他内容', '必须离线运行。', '允许联网。')
        self.assertEqual((self.order('导出 tif'), self.order('Word 版本')), (['n0'], ['n2']))
        # What was typed comes first, the opposite value never.
        self.assertEqual(self.order('离线'), ['n4', 'n1'])
        self.assertEqual(self.search('断网')['candidates'][1]['hit']['quote'], '必须离线运行。')

    def test_the_subject_weighs_more_than_a_value_from_another_project(self):
        self.say(*['图片再改一下。']*8, '传感器先买两个。', '导出 PDF。', '整套不超过 3000 元。', '随便聊聊')
        self.assertEqual(self.order('传感器的预算'), ['n8', 'n10'])
        self.assertEqual(self.order('图片用什么格式')[0], 'n9')

    def test_uncertain_words_are_used_when_nothing_else_is_known(self):
        self.say('考核 80 分及格，补考一次。', '周五要交作业。', '导出 PNG。')
        self.assertEqual((self.order('多少分算及格'), self.order('最后要交什么格式')), (['n0'], ['n2']))
        self.assertEqual([h['quote'] for h in session_search.locations(self.db, 'kimi:n0', '多少分算及格', 0, memory.terms)['hits']], ['及格'])

    def test_file_names_count_only_without_a_clear_statement(self):
        self.say('把 figure.svg 的字号调大', '随便聊聊')
        self.assertEqual(self.order('图是什么格式'), ['n0'])
        self.say('把 figure.svg 的字号调大', '随便聊聊', '只要 PDF。')
        self.assertEqual(self.order('图是什么格式'), ['n2'])

    def test_the_latest_statement_of_a_session_is_quoted(self):
        self.say(a=['先导出 PNG。', '图例放右边。', '最后只交 SVG。', '好的', 'PDF 的字体对吗？'])
        self.assertEqual(self.search('最后要交什么格式')['candidates'][0]['hit']['quote'], '最后只交 SVG。')

    def test_asking_about_something_unknown_finds_nothing(self):
        self.say('服务器和显卡控制在 8000 元以内。', '导出 SVG。', '方案先这样。', '材料下周寄出。', '蓝牙先不做。')
        for query in ('公司年会的预算是多少', '报销单用什么格式', '区块链钱包', 'quantum annealer', '查无此词甲乙', '电子显微镜的操作手册在哪'):
            self.assertEqual(self.order(query), [], query)
        # The chosen project answers for the missing words.
        group = self.search('显卡')['candidates'][0]['group']
        self.assertEqual(self.order('整机配件一共能花多少钱', groups=[group]), ['n0'])

    def test_personal_aliases_stay_in_force(self):
        (self.home/'aliases.json').write_text(json.dumps({'groups': [['格式', '排版'], ['最后', '终版']], 'one_way': {'出图': ['svg']}}, ensure_ascii=False), encoding='utf-8')
        self.say('排版要改', '终版已发', '导出 SVG')
        self.assertEqual(self.order('用什么格式'), ['n0', 'n2'])
        self.assertEqual((self.order('最后'), self.order('出图')), (['n1'], ['n2']))
        self.assertEqual(session_search.concepts(self.db, '最后', memory.terms), {'最后': ('最后', '终版')})

# ---- Labelled questions ----------------------------------------------------------------------------------------------
# Invented projects: sid -> (folder, title, day, messages). The noise shares words with the questions but answers none.
MINE, OTHER = 'E:/课题/钙钛矿成图', 'F:/别人的课题/钙钛矿成图'
FIRST = {
 'kimi:draw1': (MINE, '成图初版', 1, [('user', '先导出 PNG。'), ('assistant', '好的。建议再加一个 PDF，方便投稿系统预览。')]),
 'codex:draw2': (MINE, '成图修订', 2, [('user', '改为只交可编辑 SVG，取消 PNG。'), ('assistant', '明白，后续只导出可编辑 SVG。'), ('user', '要不要也交 PDF？')]),
 'claude:legend': (MINE, '图注与配色', 3, [('user', '图注统一用宋体，配色换成色盲友好的方案。'), ('assistant', '已把图例移到右上角。')]),
 'claude:other': (OTHER, '成图初版', 4, [('user', '必须交 PNG，格式只要 PNG。')]),
 'codex:offline': ('D:/code/literature-tool', '文献工具部署', 5, [('user', '这个工具必须完全离线，数据不能出本机。'), ('assistant', '收到，模型改成本地推理。')]),
 'kimi:parser': ('D:/code/literature-tool', '解析器重构', 6, [('user', '把 json.loads 换成 orjson，解析要快一些。'), ('assistant', '已替换 json.loads，测试通过。')]),
 'gpu': ('D:/code/literature-tool', '硬件选型', 7, [('user', '服务器和显卡加起来控制在 8000 元以内。'), ('assistant', '可以选二手显卡，留一点余量。')]),
 'chatgpt:outline': ('E:/写作/拓扑综述', '综述提纲', 8, [('user', '综述正文不超过 6000 字，摘要 200 字。'), ('assistant', '提纲分五节。')]),
 'claude:plan': ('E:/写作/拓扑综述', '投稿安排', 9, [('user', '初稿请在 12 月 25 日前发给导师。'), ('assistant', '时间表已经排好。')]),
 'claude:polish': ('E:/写作/拓扑综述', '语言润色', 10, [('user', '正文用英文写，图注也要英文。'), ('assistant', '好的，我会保持术语一致。')]),
 'kimi:moon': ('E:/观测/月球', '夜间观测', 11, [('user', '用望远镜拍摄月面环形山，曝光 1/200 秒。'), ('assistant', '建议先校准赤道仪。')]),
 'codex:fit': ('E:/data/pl', 'PL fitting', 12, [('user', 'Fit the perovskite emission peaks with two Voigt profiles.'), ('assistant', 'The formation energy looks reasonable.')]),
 'bohrium:archive': ('E:/旧资料', '蓝铜光谱 归档', 13, [('user', '按上次的步骤继续。'), ('assistant', '好的。')]),
 'codex:journal': ('E:/课题/期刊配图', '期刊配图', 14, [('user', '期刊要求图片至少 600DPI。'), ('assistant', '已在 savefig 里改好。')]),
 'kimi:site': ('D:/code/报名网站', '报名网站上线', 15, [('user', '把网站发布到学院服务器，先不要推送到 GitHub。'), ('assistant', '发布脚本已写好。')]),
 'kimi:essay1': ('E:/作业/写作01', '写作01 读后感', 16, [('user', '写作01 写一篇读后感，参考样本 02。')]),
 'kimi:essay2': ('E:/作业/写作02', '写作02 议论文', 17, [('user', '写作02 写一篇议论文，题目是人工智能。')]),
 'kimi:essay3': ('E:/作业/写作03', '写作03 说明文', 18, [('user', '写作03 写一篇说明文，介绍桥梁。')]),
}
FIRST_NOISE = ['把代码格式化一下，再跑一遍测试。', '神经网络的学习率调小一点。', 'README.md 里补充安装步骤。', 'package.json 的版本号改一下。', '第 3 页的图放大。',
 '这周先把元素分析的数据整理好。', 'The formation energy is listed in table 2.', '数据下载到本地再解压。', '截止频率取 20 Hz。', '图 5 的能量分辨率不够。',
 '先提交到远程仓库。', '共 200 元素样本，按批次编号。', '最后一步怎么做？', '现在应该做什么？', '这个方案最后要不要改？', '请检查文件有没有遗漏。', '图片加载太慢，加个缓存。',
 '服务器日志里有报错。', '会议安排在下午。', '摘要里的语句再顺一下。', '这段说明写得太长了。', '网站首页的图片换一张。', '编程语言的选择先不管。', '计算成本主要在推理。']
# question, sessions with the answer, worst acceptable rank of the first of them, kind
FIRST_QUESTIONS = [  # query, expected sessions, best acceptable rank, kind
 ('色盲友好', ['claude:legend'], 1, '原词'),
 ('赤道仪', ['kimi:moon'], 1, '原词'),
 ('取消 PNG', ['codex:draw2'], 1, '原词'),
 ('二手显卡', ['gpu'], 1, '原词'),
 ('最后要交什么格式', ['codex:draw2'], 3, '格式'),
 ('图片最终用哪种文件类型', ['codex:draw2'], 3, '格式'),
 ('现在到底要交什么', ['codex:draw2'], 3, '格式'),
 ('what file format should we deliver', ['codex:draw2'], 3, '格式'),
 ('硬件预算大概是多少', ['gpu'], 1, '预算'),
 ('一共能花多少钱', ['gpu'], 1, '预算'),
 ('这个工具能不能联网', ['codex:offline'], 1, '网络'),
 ('是离线还是云端', ['codex:offline'], 1, '网络'),
 ('什么时候交初稿', ['claude:plan'], 1, '截止'),
 ('deadline of the first draft', ['claude:plan'], 1, '截止'),
 ('综述要写多长', ['chatgpt:outline'], 1, '篇幅'),
 ('图片分辨率要求是多少', ['codex:journal'], 1, '分辨率'),
 ('用什么语言写正文', ['claude:polish'], 1, '语言'),
 ('网站最后发布到哪里', ['kimi:site'], 1, '交付'),
 ('telescope', ['kimi:moon'], 1, '英译中'),
 ('color blind friendly palette', ['claude:legend'], 3, '英译中'),
 ('曝光', ['kimi:moon'], 1, '原词'),
 ('perovksite emission', ['codex:fit'], 1, '拼写'),
 ('voight profile', ['codex:fit'], 1, '拼写'),
 ('写作02', ['kimi:essay2'], 1, '编号'),
 ('蓝铜光谱', ['bohrium:archive'], 1, '标题'),
 ('报名网站', ['kimi:site'], 1, '标题'),
 ('成图初版', ['kimi:draw1'], 2, '标题'),
 ('拓扑综述', ['chatgpt:outline', 'claude:plan', 'claude:polish'], 3, '目录'),
 ('图注用什么字体', ['claude:legend'], 1, '改述'),
 ('观测月面用的什么设备', ['kimi:moon'], 1, '改述'),
]
SECOND = {
 'codex:seq1': ('E:/lab/测序', '新会话', 1, [('user', '样本一共 48 个，测序深度至少 30X。'), ('assistant', '收到，我先写质控脚本。')]),
 'kimi:seq2': ('E:/lab/测序', '继续', 3, [('user', '结果表直接给我 CSV，别用 Excel。'), ('assistant', '好的，已经改好了。')]),
 'claude:seq3': ('E:/lab/测序', '集群', 4, [('user', '流程跑在学校集群上，节点不能连外网。'), ('assistant', '那依赖要提前打包。')]),
 'codex:course1': ('D:/teach/课程网站', '调整', 2, [('user', '第三次作业的截止时间改到下周五晚上。'), ('assistant', '页面上的日期已更新。')]),
 'kimi:course2': ('D:/teach/课程网站', '讲义', 5, [('user', '讲义每周更新一次，PDF 就行。'), ('assistant', '明白。')]),
 'claude:trip': ('E:/生活/旅行', '行程', 6, [('user', '两个人往返控制在 6000 块钱以内。'), ('assistant', '建议早点订机票。'), ('user', '机票订 3 月 14 日上午的。')]),
 'codex:rev1': ('E:/paper/返修', '第二轮', 7, [('user', '审稿人说图 2 不清楚，至少 600 dpi。'), ('assistant', '我重新导出。')]),
 'kimi:rev2': ('E:/paper/返修', '回复信', 8, [('user', '回复信控制在两页以内，语气客气一点。'), ('assistant', '好的。')]),
 'claude:rev3': ('E:/paper/返修', '图表', 9, [('user', '所有图统一换成 TIFF，编辑部不收 PNG。'), ('assistant', '已批量转换。')]),
 'codex:app1': ('D:/code/小程序', '登录', 10, [('user', '登录改用手机号，不要微信授权。'), ('assistant', '接口已经调整。')]),
 'kimi:app2': ('D:/code/小程序', '新会话', 11, [('user', '先别上架，等审核意见回来再说。'), ('assistant', '好的，先保留在测试环境。')]),
 'claude:hosp': ('E:/clinic', 'patient data', 12, [('user', 'Keep everything offline, the records must not leave the lab.'), ('assistant', 'Understood, the model runs on this machine.')]),
 'codex:poster': ('E:/conf', 'conference', 13, [('user', 'The poster is due Friday. Please send the figures as EPS, not PNG.'), ('assistant', 'Noted.')]),
 'kimi:gpu': ('E:/llm', '本地模型', 14, [('user', '用 7B 的就行，显存只有 24G。'), ('assistant', '可以做 4bit 量化。')]),
 'codex:film': ('E:/films/溅射', '工艺', 15, [('user', '磁控溅射功率先用 80 W，靶材换成氧化锌。'), ('assistant', '厚度可以用台阶仪确认。')]),
}
SECOND_NOISE = ['把这段代码格式化。', '网络层改成三层。', '更新 README.md。', 'config.json 里加一个字段。', '看一下第 5 页的公式。', '元素映射图重新画。', '下载到本地看看。', '截止电压设成 4.2 V。',
 '空间分辨率大约 2 nm。', '提交到主分支。', '3 元组改成列表。', '最后再检查一遍。', '应该怎么改？', '方案先这样。', '文件太大了，拆一下。', '图片压缩一下。', '日志里有很多警告。', '今天先到这里。',
 '这一段写得太长。', '首页换个颜色。', '编程语言无所谓。', '计算成本太高了。', '发布会推迟了。', '数据再核对一次。', 'Please format the code.', 'The network has three layers.', 'See page 5.', 'Run it on the server.']
SECOND_QUESTIONS = [
 ('测序深度', ['codex:seq1'], 1, '原词'), ('微信授权', ['codex:app1'], 1, '原词'), ('磁控溅射', ['codex:film'], 1, '原词'), ('台阶仪', ['codex:film'], 1, '原词'),
 ('结果表用什么格式', ['kimi:seq2'], 1, '格式'), ('讲义发什么格式', ['kimi:course2'], 1, '格式'), ('返修的图要导出成什么格式', ['claude:rev3'], 3, '格式'),
 ('what format for the figures', ['codex:poster'], 3, '格式'), ('流程能不能上网', ['claude:seq3'], 1, '网络'), ('can the records be uploaded', ['claude:hosp'], 1, '网络'),
 ('作业什么时候截止', ['codex:course1'], 1, '截止'), ('when is the poster due', ['codex:poster'], 1, '截止'), ('海报什么时候要', ['codex:poster'], 1, '截止'),
 ('旅行一共准备花多少钱', ['claude:trip'], 1, '预算'), ('往返的预算是多少', ['claude:trip'], 1, '预算'), ('哪天的机票', ['claude:trip'], 1, '改述'),
 ('审稿人对分辨率有什么要求', ['codex:rev1'], 1, '分辨率'), ('回复信最多几页', ['kimi:rev2'], 1, '篇幅'), ('登录方式最后改成什么了', ['codex:app1'], 1, '改述'),
 ('小程序什么时候上架', ['kimi:app2'], 1, '交付'), ('显存多大', ['kimi:gpu'], 1, '改述'), ('sputtering', ['codex:film'], 1, '英译中'), ('zinc oxide target', ['codex:film'], 1, '英译中'),
 ('靶材用的什么', ['codex:film'], 1, '改述'), ('confernce poster', ['codex:poster'], 1, '拼写'),
]


def with_noise(sessions, noise, count, folders):
    return {**sessions, **{f'{("codex", "kimi", "claude")[i % 3]}:noise{i}': (f'E:/其他/{i % folders}', ('新会话', '继续', '修改', '日常记录')[i % 4], 20+i % 7,
            [('user', noise[i % len(noise)]), ('assistant', noise[(i*7+5) % len(noise)]), ('user', noise[(i*5+11) % len(noise)])]) for i in range(count)}}


class Labelled(Index):
    def ranks(self, questions, **scope):
        for question, expected, worst, kind in questions:
            found = [c['session'] for c in self.search(question, **scope)['candidates']]
            rank = next((n for n, sid in enumerate(found, 1) if sid in expected), 99)
            with self.subTest(kind=kind, question=question, found=found[:4]):
                self.assertLessEqual(rank, worst)
            yield rank

    def nothing(self, *questions):
        for question in questions:
            self.assertEqual(self.search(question)['total'], 0, question)

    def test_first_set(self):
        self.load(with_noise(FIRST, FIRST_NOISE, 48, 12))
        ranks = list(self.ranks(FIRST_QUESTIONS))
        self.assertGreaterEqual((sum(r == 1 for r in ranks), sum(r <= 3 for r in ranks)), (27, 30))
        self.nothing('量子退火机', 'Kubernetes', '蓝牙耳机降噪', '查无此词甲乙', 'zebra crossing', '怎么申请签证', '公司年会的预算是多少')

    def test_projects_with_the_same_name_stay_apart(self):
        self.load(with_noise(FIRST, FIRST_NOISE, 48, 12))
        mine = next(c['group'] for c in self.search('可编辑 SVG')['candidates'] if c['session'] == 'codex:draw2')
        for question in ('最后要交什么格式', '图片最终用哪种文件类型', '论文插图最后定的什么格式', 'which format do we submit'):
            found = self.search(question, groups=[mine])['candidates']
            self.assertEqual([c['session'] for c in found][:2], ['codex:draw2', 'kimi:draw1'], question)
            self.assertEqual(found[0]['hit']['quote'], '改为只交可编辑 SVG，取消 PNG。')
            self.assertEqual({c['group'] for c in found}, {mine})
        self.assertEqual({c['session'] for c in self.search('成图初版')['candidates']}, {'kimi:draw1', 'claude:other'})
        self.assertEqual([c['session'] for c in self.search('成图初版', cwd=[OTHER])['candidates']], ['claude:other'])

    def test_second_set(self):
        self.load(with_noise(SECOND, SECOND_NOISE, 56, 14))
        ranks = list(self.ranks(SECOND_QUESTIONS))
        self.assertGreaterEqual((sum(r == 1 for r in ranks), sum(r <= 3 for r in ranks)), (23, 25))
        self.nothing('核磁共振', '量子计算机', '海外仓库存', 'blockchain wallet', '宠物疫苗接种', '钢琴调音师', '电动车续航里程是多少')


if __name__ == '__main__':
    unittest.main()
