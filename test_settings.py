"""What settings.py makes of a chat, one behaviour per test. Whole dialogues are in test_dialogs.py. Synthetic data only."""
import gc
from time import perf_counter
from unittest.mock import patch

import handoff
import memory
import settings
from test_p0_core import Core, T0


class Settings(Core):
    def say(self, *turns, sid='one', at=T0):
        """User and assistant take turns."""
        rows = [(str(i), 'assistant' if i % 2 else 'user', text, at+i*20_000) for i, text in enumerate(turns)]
        memory.store_external(self.db, 'codex://'+sid, 'v1', 'codex:'+sid, 'E:/合成/图稿', '合成', rows[-1][3], rows)

    def draft(self, *sids, **args):
        return self.op('handoff', sessions=['codex:'+s for s in sids or ('one',)], query='', mode='full', **args)

    def items(self, section, *sids, **args):
        return self.draft(*sids, **args)['sections'][section]

    def texts(self, section, *sids, **args):
        return [i['text'] for i in self.items(section, *sids, **args)]

    def test_remarks_are_quoted_with_the_item_they_belong_to(self):
        self.say('图宽先定 16 cm。', '好的。', '塞进窄栏后不合适，改为 11 cm；旧宽度作废。')
        self.assertEqual(self.texts('current'), ['图宽按 11 cm'])
        old, = self.items('superseded')
        self.assertIn('旧宽度作废。', [e['quote'] for e in old['replaced_by']])

    def test_a_later_remark_does_not_change_the_id(self):
        self.say('图宽设成 120 mm。', '好的。')
        before, = self.items('current')
        self.say('图宽设成 120 mm。', '好的。', '其他不变。')
        after, = self.items('current')
        self.assertEqual((before['id'], after['id'], after['evidence'][-1]['quote']), (before['id'], before['id'], '其他不变。'))

    def test_a_pause_is_a_question_for_the_next_chat_until_it_is_lifted(self):
        self.say('图宽设成 120 mm。', '好的。', '先停下，我要核对单位。')
        pause, = self.items('pending')
        self.assertTrue(pause['checked'] and pause['alternatives'])
        self.assertIn('先停下', self.texts('next')[0])
        self.assertNotIn('先停下', ''.join(self.texts('current')))
        self.say('图宽设成 120 mm。', '好的。', '先停下，我要核对单位。', '好。', '继续吧。')
        self.assertEqual((self.texts('pending'), self.texts('superseded')), ([], ['先停下']))

    def test_a_missing_unit_is_asked_for_and_filled_in(self):
        self.say('色块之间留 0.2，单位是毫米还是厘米？', '一般是毫米，请你确认。')
        self.assertEqual(self.texts('current'), [])
        self.assertIn('0.2', self.texts('unclassified')[0])
        self.say('色块之间留 0.2，单位是毫米还是厘米？', '一般是毫米，请你确认。', '对，mm。')
        self.assertEqual(self.texts('current'), ['色块之间留 0.2 mm'])

    def test_a_correction_replaces_the_word_and_keeps_the_sentence(self):
        self.say('提醒里写周四讨论《小岛》。', '好的。', '不是《小岛》，我记混了，是《北边的房间》。')
        self.assertEqual(self.texts('current'), ['提醒里写周四讨论《北边的房间》'])

    def test_a_return_to_something_unknown_still_ends_the_value(self):
        self.say('定位圈放大到 13 px。', '好的。', '看起来浮夸，回到刚才那种大小。')
        self.assertFalse([t for t in self.texts('current') if '13' in t])
        self.assertEqual(self.texts('superseded'), ['定位圈放大到 13 px'])

    def test_one_part_of_a_proposal(self):
        self.say('右侧的说明被点云挡住了。', '建议把说明移到图的下方，或者加白底。', '放下面可以，白底别加。')
        self.assertTrue(any('移到图的下方' in t for t in self.texts('current')))
        self.assertFalse(any('或者加白底' in t for t in self.texts('current')+self.texts('pending')))

    def test_a_proposal_nobody_answered_waits_unticked(self):
        self.say('图注字号 7 pt。', '我建议图例字号用 11 pt。', '还是按 7 pt。')
        proposal, = self.items('pending')
        self.assertFalse(proposal['checked'])
        self.assertEqual((self.texts('current'), self.texts('next')), (['图注字号 7 pt'], ['交付并留下可核对的结果：图注字号 7 pt']))
        self.assertIn('图例字号用 11 pt', self.texts('current', decisions={proposal['id']: 'confirm'}))

    def test_the_figure_of_a_confirmed_proposal_is_named(self):
        self.say('图宽 130 mm，图要 PDF。', '另外建议把附图导出 PNG。', '就这样，PDF。')
        proposal, = self.items('pending')
        self.assertEqual(sorted(self.texts('current', decisions={proposal['id']: 'confirm'})), sorted(['图要 PDF', '图宽 130 mm', '把附图导出 PNG']))

    def test_an_unclear_withdrawal_asks_instead_of_keeping_the_old_value(self):
        self.say('样区的斜线填充换成红褐色。', '好的。', '撤回这次处理。')
        self.assertEqual(self.texts('current'), [])
        self.assertIn('撤回这次处理', self.items('pending')[0]['note'])

    def test_what_somebody_else_wrote_waits_until_the_user_takes_it_over(self):
        for name in ('审稿人的意见如下', 'AI 上次给出的方案', '你刚才的建议'):
            with self.subTest(name=name):
                self.say(f'{name}：\n1. 图宽改成 90 mm\n2. 只交 PNG，因为期刊要求\n\n图注用宋体。')
                self.assertEqual(self.texts('current'), ['图注用宋体'])
                waiting = [i for i in self.items('unclassified') if '转述' in i['note']]
                self.assertEqual([(i['text'], i['checked']) for i in waiting], [('图宽改成 90 mm', False), ('只交 PNG，因为期刊要求', False)])
                self.say(f'{name}：\n1. 图宽改成 90 mm\n2. 只交 PNG，因为期刊要求\n\n按这个改。')
                self.assertTrue({'图宽改成 90 mm'} <= set(self.texts('current')) and any('PNG' in t for t in self.texts('current')))
        self.say('我的要求如下：\n图宽 90 mm\n图注用宋体')
        self.assertEqual(sorted(self.texts('current')), ['图宽 90 mm', '图注用宋体'])

    def test_nothing_the_user_decided_or_passed_on_disappears(self):
        self.say('要不要把 `tag` 列丢了？我只是在问。', '保留便于追溯。', '先留着，我还没核完。')
        self.assertIn('先留着', self.texts('current'))
        self.say('有个草案建议先加热再混合，我不确定是否合适。', '要看成分。')
        waiting, = self.items('unclassified')
        self.assertEqual((waiting['text'], waiting['checked']), ('有个草案建议先加热再混合，我不确定是否合适', False))

    def test_the_draft_says_how_many_sentences_it_left_out(self):
        self.say('图宽设成 120 mm。', '好的。', '后面那个再往上移 3。')
        self.assertIn('另有 1 句用户原话没有归类', self.draft()['markdown'])
        self.say('图宽设成 120 mm。')
        self.assertNotIn('没有归类', self.draft()['markdown'])

    def test_what_the_assistant_took_as_background_is_no_requirement(self):
        self.say('坐标原点来自模拟数据，容器放在暗处。', '收到，数据来源只作背景；容器会避光，放在暗处。')
        self.assertEqual(self.texts('current'), ['容器放在暗处'])

    def test_a_change_in_another_session(self):
        self.say('图宽设成 128 mm。', '好的。', sid='one')
        self.say('图宽改成 156 mm。', '好的。', sid='two', at=T0+3_600_000)
        only, = self.items('current')
        self.assertIn('128', only['text'])
        self.assertIn('图宽改成 156 mm', only['note'])                    # another figure perhaps, so nothing is replaced
        self.assertEqual(self.texts('related'), ['图宽改成 156 mm'])
        self.assertEqual((self.texts('current', 'one', 'two'), self.texts('superseded', 'one', 'two')), (['图宽改成 156 mm'], ['图宽设成 128 mm']))

    def test_a_tick_does_not_read_the_chat_again_and_a_new_message_does(self):
        talk = ['图宽设成 120 mm，图注用宋体。', '建议把附图导出 PNG。', '图例放右上角。', '好的。']
        self.say(*talk)
        first = self.draft()
        width, png = first['sections']['current'][-1]['id'], first['sections']['pending'][0]['id']
        with patch.object(handoff, 'collect', side_effect=AssertionError('read again')):
            self.assertEqual(self.draft(), first)
            without = self.draft(exclude=[width], include=[png])
            self.assertEqual(self.draft(), first)                      # nothing of the tick is left behind
        self.assertIn('附图导出 PNG', without['markdown'].split('## 下一步')[1])
        self.assertEqual([i['id'] for i in without['sections']['current'] if not i['checked']], [width])
        self.assertNotIn(png, [i['id'] for i in self.items('pending', decisions={png: 'reject'})])
        self.say(*talk, '图宽改成 90 mm。')
        self.assertIn('图宽改成 90 mm', self.texts('current'))
        self.assertEqual(self.texts('superseded'), ['图宽设成 120 mm'])

    def test_the_same_words_in_two_sessions_are_one_item_that_quotes_the_selected_one(self):
        self.say('图注用宋体。请把结论写在第一段。', '好的。')
        alone = self.draft()
        self.say('请把结论写在第一段。', '好的。', sid='two', at=T0+86_400_000)
        both = self.draft()
        self.assertEqual([(i['id'], i['text']) for i in both['sections']['current']], [(i['id'], i['text']) for i in alone['sections']['current']])
        self.assertEqual({e['session'] for i in both['sections']['current'] for e in i['evidence']}, {'codex:one'})
        self.assertEqual(self.texts('related'), [])
        self.assertEqual(self.texts('current', 'one', 'two').count('请把结论写在第一段'), 1)

    def test_a_long_text_elsewhere_does_not_end_what_was_asked_for_here(self):
        self.say('每天汇总实验记录，不要写结论。', '好的。')
        filler = '这一段介绍数据的来源和整理办法，内容与别处无关。'*130
        self.say(filler+'\n不要写实验记录的结论。\n图例字号改成 9 pt。', '好的。', sid='two', at=T0+86_400_000)
        self.assertIn('不要写结论', self.texts('current'))
        self.assertEqual((self.texts('superseded'), self.texts('pending')), ([], []))

    def test_only_neighbours_refer_to_each_other_in_a_long_text(self):
        filler = '\n这一节说明仪器和样品，写法照常。'*60
        text = '图宽设成 120 mm。'+filler+'\n单个数字：45 mm。'+filler+'\n图例放右上角，不对，图例放左下角。'+filler
        self.say(text+filler, '好的。')
        current = ' '.join(self.texts('current'))
        self.assertIn('图宽设成 120 mm', current)
        self.assertIn('图例放左下角', current)
        self.assertNotIn('图例放右上角', current)
        self.say(text+filler, '好的。', '图宽改成 90 mm。')                 # what the text said can still be changed later
        self.assertNotIn('120', ' '.join(self.texts('current')))
        self.assertIn('图宽设成 120 mm', self.texts('superseded'))

    def test_a_large_project_is_read_quickly_and_not_kept(self):
        template = '\n'.join(f'第 {i} 步：先核对第 {i} 组数据，不要改动原始文件，结果写进 step_{i}.csv。' for i in range(60))
        for n in range(12):                                            # the host repeats its instructions with every turn
            self.say(*[x for i in range(40) for x in (template, '好的。', f'第 {n} 天第 {i} 次运行，图宽改成 {80+i} mm。', '收到。')], sid=f'run{n}', at=T0+(n+1)*86_400_000)
        self.say('图宽设成 120 mm。', '好的。')
        start = perf_counter()
        self.assertIn('图宽设成 120 mm', self.texts('current'))
        self.assertLess(perf_counter()-start, 8)
        self.assertLess(sum(isinstance(o, settings.Entry) for o in gc.get_objects()), 50)

    def test_a_ban_said_again_stays_a_ban(self):
        for first, again in (('不要输出表格。', '不要输出表格。'), ('网格线不要了。', '不要网格线。'), ('图例不要边框。', '图例的边框去掉。'), ('标题不要加粗。', '标题别加粗。')):
            with self.subTest(again=again):
                self.say(first, '好的。', again)
                self.assertEqual((self.texts('current'), self.texts('superseded')), ([first[:-1]], []))
                self.say(first, '好的。')
                self.say(again, '好的。', sid='two', at=T0+86_400_000)
                current = self.texts('current')
                self.assertTrue(current and set(current) <= {first[:-1], again[:-1]}, current)
                self.say('无关。', '好的。', sid='two', at=T0+86_400_000)
        self.say('别用红色。', '好的。', '也别用绿色。')
        self.assertEqual(self.texts('current'), ['也别用绿色', '别用红色'])
        self.say('网格线不要了。', '好的。', '还是加上网格线。')
        self.assertEqual((self.texts('current'), self.texts('superseded')), (['还是加上网格线'], ['网格线不要了']))
        self.say('图例不要边框。', '好的。', '图例加上边框。', '好的。', '图例不要边框。')
        self.assertEqual(self.texts('current'), ['图例不要边框'])
        self.say('图例不要边框。', '好的。', '加上图例。')
        self.assertEqual(self.texts('current'), ['加上图例', '图例不要边框'])

    def test_a_sentence_about_something_else_changes_nothing(self):
        """The first sentence stands word for word, and no item is put together from both."""
        for first, then in (('散点外圈加到 1 px。', '那道横向参考线从画面上拿掉，留白即可。'), ('横轴上限 2400，折线粗细 1 pt。', '先按 785 nm 做波长校正，再扣背景。'),
                            ('把轴断点放在 0.37，断口形状用双斜杠。', '下周讨论先约在周二下午，15 分钟就行。'), ('主图纵轴到 40，小窗看 34–38。', '18 px 维持住；标题不要斜体。'),
                            ('外圈离指南针边缘留 0.8 mm，别把等值线截开。', '先用空白谱扣背景，接着峰高归一。'), ('把右边那枚空心方框加上。', '标记条的上限先圈出来，精确数等核完那组离群点再定。'),
                            ('样片定位扣放在底部。', 'panel 标记挪到框里；基线换成灰绿。'), ('线头用圆形。', 'ref 标记撤掉，不要补别的缩写。'), ('副标题 10 pt。', '`sync_cache` 以前用 64 条一批；我现在想试 128。'),
                            ('取比例 0.28。', '下次碰头预留 35 分钟。'), ('基线提到 0.16。', '右端改到 24。'), ('热图色条字体先用 8 pt。', '刚把色标的拐点改到 0.84，太靠上，再拨回 0.61。'),
                            ('温度先放 22°C。', '嗯……像是 0.043 吧，可能我记反了。'), ('seed 用 903。', '再加 10 分钟。'), ('讨论 15 分钟就行。', '外圈不填色。'), ('标题用衬线体 9 pt。', '文字先撤掉。')):
            with self.subTest(first=first, then=then):
                self.say(first, '好的。')
                alone = self.texts('current')
                self.say(then, '好的。')
                other = self.texts('current')
                self.say(first, '好的。', then, '好的。')
                both = self.texts('current')
                self.assertTrue(alone and set(alone) <= set(both), (alone, both))
                self.assertFalse([t for t in both if t not in alone+other and '0.61' not in t and '128' not in t], both)

    def test_the_old_value_tells_what_is_changed(self):
        for first, then, current, old in (('曲线用虚线，边框用实线。', '虚线改成点线。', ['曲线用点线', '边框用实线'], ['曲线用虚线']), ('图宽 80 mm，图高 60 mm。', '60 改成 70。', ['图高按 70 mm', '图宽 80 mm'], ['图高 60 mm']),
                                          ('曲线用深红色。', '把红色改成蓝色。', ['曲线用蓝色'], ['曲线用深红色']), ('标题用黑体。', '虚线改成点线。', ['虚线改成点线', '标题用黑体'], []),
                                          ('加一条虚线。', '那条虚线去掉。', [], ['加一条虚线']), ('虚线改成点线。', '点线改成实线。', ['点线改成实线'], ['虚线改成点线']), ('误差带先 20%。', '透明度改成 30%。', ['透明度改成 30%'], ['误差带先 20%'])):
            with self.subTest(then=then):
                self.say(first, '好的。', then)
                self.assertEqual((self.texts('current'), self.texts('superseded')), (current, old))

    def test_one_of_two_things_is_taken_back_and_it_is_not_said_which(self):
        self.say('误差帽长 5 mm，标题字号也用 5 pt。', '好的。', '这项去掉。')
        self.assertEqual((self.texts('current'), len(self.texts('pending'))), ([], 2))
        self.say('误差帽长 5 mm。', '好的。', '这项去掉。')
        self.assertEqual((self.texts('current'), self.texts('superseded')), ([], ['误差帽长 5 mm']))

    def test_a_word_for_a_failure_can_be_the_name_of_something(self):
        for order in ('有问题的行标红，别删。', '异常值用红色标出。', '异常点去掉。', '缺少的数据留空。', '报错信息用中文。', '超时改成 40 秒。', '失败的样品不要画。', '有问题的行单独列出，别删。'):
            with self.subTest(order=order):
                self.say(order, '好的。')
                self.assertIn(order.split('，')[0].strip('。'), self.texts('current'))
                self.assertEqual('别删' in ' '.join(self.texts('current')), '别删' in order)
        for report in ('导出失败了。', '图片打不开。', '数据异常。', '图错位了。'):
            with self.subTest(report=report):
                self.say(report, '抱歉，我看一下。')
                self.assertEqual(self.texts('current'), [])

    def test_a_list_of_settings_whose_names_nobody_taught_us(self):
        self.say('重试次数：3；请求超时：20 秒；快照——只读；命名：fig_01。', '好的。', '请求超时改成 40 秒，快照改成可编辑。')
        current = ' '.join(self.texts('current'))
        for part in ('重试次数：3', '请求超时按 40 秒', '快照改成可编辑', '命名：fig_01'):
            self.assertIn(part, current)
        self.assertEqual(set(self.texts('superseded')), {'请求超时：20 秒', '快照——只读'})
        for remark in ('备注：明天下雨。', '样品：A-12；温度：24 ℃；湿度：40%。'):      # one alone, or what was observed
            self.say(remark, '好的。')
            self.assertEqual(self.texts('current'), [])
        self.say('1. 摘要 200 字以内\n2. 关键词 5 个\n3. 参考文献用 APA', '好的。')
        self.assertEqual(self.texts('current'), ['摘要 200 字以内', '关键词 5 个', '参考文献用 APA'])

    def test_which_of_two_was_right_after_all(self):
        for turns, current in ((('图注 8 pt。', '图注改成 9 pt。', '8 pt 才对。'), ['图注按 8 pt']), (('外沿先做折角。', '外沿应该圆滑一些。', '还是折角。'), ['外沿先做折角']),
                               (('旋转角先按 0.44°。', '应该是 68.5°。', '不，68.5 是批号，旋转角回到 0.44°。'), ['旋转角回到 0.44°'])):
            with self.subTest(last=turns[-1]):
                self.say(*[x for t in turns for x in (t, '好的。')])
                self.assertEqual(self.texts('current'), current)

    def test_a_question_about_something_else_is_no_name_for_the_next_value(self):
        self.say('会议室预定先填周三下午。', '好的。', '车库出口的闸机几点停止放行？', '不清楚。', '我把日期说岔了，改作周二下午。')
        self.assertFalse([t for t in self.texts('current') if '闸机' in t or '周三' in t])

    def turns(self, *said):
        self.say(*[x for t in said for x in (t, '好的。')])
        return ' | '.join(self.texts('current'))

    def test_the_short_names_people_type(self):
        current = self.turns('宽 83 mm，字 8.7 pt，线 1.65 pt，图例靠右下。', '线看着有点细，提到 2.15 pt，其余别动。')
        for part in ('83 mm', '字 8.7 pt', '2.15 pt', '图例靠右下'):
            self.assertIn(part, current)
        self.assertNotIn('1.65', current)
        self.assertEqual(self.turns('横轴 12.9 到 72.5。', '上限我看错了，改成 68.2。'), '横轴按 12.9 到 68.2')
        self.assertIn('23.4', self.turns('timeout 设 19.7 秒。', 'timeout 再放宽到 23.4 秒。'))
        self.assertNotIn('19.7', ' '.join(self.texts('current')))

    def test_a_return_to_values_that_stood_before(self):
        current = self.turns('图例右上，线宽 1.38 pt。', '图例挪左下，线宽给 2.45 pt。', '算了，恢复到右上、1.38 pt 那版。')
        self.assertTrue('右上' in current and '1.38' in current and '左下' not in current and '2.45' not in current, current)
        self.assertEqual(self.turns('y 轴范围先用 38.6 到 88.4。', '下限挪到 43.9。', '还是用 38.6 吧。'), 'y 轴范围先用 38.6 到 88.4')
        current = self.turns('两个系列用海军蓝和橘红区分。', '橘红换成墨绿看看。', '我还是喜欢原来的橘红，换回去。')
        self.assertTrue('橘红' in current and '墨绿' not in current, current)
        self.assertNotIn('238', self.turns('摘要别超过 214 字。', '先放宽到 238 字吧。', '想想还是 214 字。'))
        current = self.turns('车票先按周二出发，回程留到周五。', '我把出发日改成周三吧。', '还是周二比较合适。')
        self.assertTrue('周二' in current and '周五' in current and '周三' not in current, current)
        self.assertEqual(self.texts('conflicts'), [])

    def test_what_belongs_to_a_thing_goes_with_it(self):
        self.assertEqual(self.turns('给报告加一个术语对照表，放在附录前。', '术语表这条完全撤回。'), '')
        self.assertEqual(self.turns('柱子上给我画误差棒，帽长 0.36 mm，图例用两列。', '误差棒这个要求撤回吧。'), '图例用两列')
        self.assertIn('`key` 那列也撤掉', self.turns('`key` 先不要动。', '`key` 那列也撤掉。'))

    def test_a_step_that_is_done_slowly_is_still_a_step(self):
        self.assertIn('再慢慢兑入液体 Q', self.turns('先写加液顺序：液体 P 进杯，再慢慢兑入液体 Q。'))

    def test_what_is_only_told_is_no_requirement(self):
        for told in ('我只是想知道 20 cm 放在整页图里大概是什么感觉。', '记录本上冷藏柜温度写着 4 °C。', '这批记录的条件写在本子上：缓冲液 0.6 M；培养箱温度 17 °C；静置 2 min。', '我刚开始还以为字体丢了。',
                     '当前截图上图例在最上面，右边那块留白比左边宽不少。', '图里左侧是银灰色密集点，右侧有一圈月白区域。', '构建结束后只留了一行提示。', '温度记录从 14 °C 慢慢升到 15 °C。', '原段落讲的是统计方法。',
                     '`tag` 变成了 object 类型，程序没停，只是打印了个提示。', '图例颜色是月白和靛青，看上去挺清爽。', '新买的文件袋摸起来比照片厚。', '打包时日志里出现 `Error: no module named x`。'):
            with self.subTest(told=told):
                self.assertEqual(self.turns(told), '')

    def test_a_sentence_said_twice_is_listed_once(self):
        self.say('天气真好啊。', '是的。', '天气真好啊。')
        self.assertEqual(self.texts('unclassified').count('天气真好啊'), 1)

    def test_pasted_material_takes_no_time(self):
        for text in ('一'*3000, '{"a":1,"b":[1,2,3]}'*1500, '，'.join(['图宽改成 90 mm']*2000), '— '*4000, '嗯'*9000+'x', '图宽 '*4000):
            with self.subTest(text=text[:12]):
                self.say('图宽 80 mm。', '好的。', text)
                start = perf_counter()
                self.draft()
                self.assertLess(perf_counter()-start, 8)
