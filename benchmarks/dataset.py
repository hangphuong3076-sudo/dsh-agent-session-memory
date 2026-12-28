"""Invented chats with labelled questions. Nothing here comes from a real conversation.

SESSIONS   chats used for retrieval questions, stored directly in the index
QUESTIONS  one search attempt each; `answer` is the sentence the first result has to lead to
CHANGES    requirement histories with the state a careful human reader would report
write_logs raw log files of several clients for the timing runs
"""
import hashlib
import json
from pathlib import Path
import random

DAY = 86400000
START = 1795000000000  # 2026-11-18, Beijing time

FIGURE, FIGURE2 = 'E:/课题/钙钛矿成图', 'F:/别人的/钙钛矿成图'
BATTERY, SITE, LEDGER = 'E:/课题/电池循环数据', 'D:/work/实验室网站', 'D:/work/样品台账'
REVIEW, REVIEW2 = 'E:/论文/综述初稿', 'G:/备份/综述初稿'
SPECTRA, SPECTRA2 = 'C:/code/spectra-tools', 'C:/code/legacy/spectra-tools'
MICRO = 'E:/课题/显微图像'

# sid, folder, title, day, turns (u user, a assistant)
SESSIONS = [
    ('kimi:figure-1', FIGURE, '成图初版', 1, ['u先导出 PNG。', 'a好的。建议再加一个 PDF，方便投稿系统预览。']),
    ('codex:figure-2', FIGURE, '成图修订', 9, ['u改为只交可编辑 SVG，取消 PNG。', 'a明白，后续只导出可编辑 SVG。', 'u要不要也交 PDF？']),
    ('claude:figure-3', FIGURE2, '成图初版', 12, ['u必须交 PNG，格式只要 PNG。', 'a已按 PNG 导出三张图。']),
    ('codex:battery-1', BATTERY, '循环数据清洗', 2, ['u第 37 圈的库仑效率突然超过 100%，先把这一圈剔除再算均值。', 'a可能是电流量程切换造成的，我会保留原始行并另存剔除后的表。']),
    ('claude:battery-2', BATTERY, '容量衰减拟合', 6, ['u容量保持率用第 3 圈作基准，不要用首圈。', 'a已改为以第 3 圈归一化，500 圈后保持率为 81.2%。']),
    ('kimi:battery-3', BATTERY, '倍率性能图', 8, ['u倍率图横轴写成 C-rate，纵轴单位是 mAh/g。', 'a坐标轴标题已更新。']),
    ('codex:site-1', SITE, '站点部署', 3, ['u网站部署在校内服务器，禁止使用云端服务。', 'a那就用 Nginx 加静态页面，不依赖外部接口。']),
    ('kimi:site-2', SITE, '访问统计', 5, ['u成员页面每次都要手动改 YAML，太麻烦了，改成从表格生成。', 'a可以写一个脚本读取成员名单并生成页面。']),
    ('claude:ledger-1', LEDGER, '台账字段', 4, ['u每个样品必须记录烧结温度和保温时间。', 'a我会在表头加入这两列，并校验是否为空。']),
    ('workbuddy:ledger-2', LEDGER, '采购预算', 7, ['u这批坩埚的费用控制在 1200 元以内。', 'a按单价 58 元估算，可以买 20 个。']),
    ('codex:review-1', REVIEW, '综述提纲', 2, ['u综述正文不超过 8000 字，参考文献另算。', 'a提纲按 7500 字分配，留出修改余量。']),
    ('claude:review-2', REVIEW, '投稿安排', 10, ['u一月十五日之前必须把稿子发给导师。', 'a倒排下来，本周要完成第三节。']),
    ('kimi:review-3', REVIEW2, '综述提纲', 11, ['u综述正文不超过 12000 字，一月二十日交稿。', 'a已按 12000 字重新分配。']),
    ('codex:spectra-1', SPECTRA, 'baseline correction', 3, ['uThe baseline drifts below 400 cm-1, please switch to an asymmetric least squares fit.', 'aImplemented ALS with lambda 1e5, the residual is flat now.']),
    ('claude:spectra-2', SPECTRA, 'fix failing test on Windows', 6, ['utest_peak_width fails on Windows because of path separators in the fixture loader.', 'aReplaced string concatenation with pathlib, all 48 tests pass.']),
    ('codex:spectra-3', SPECTRA2, 'baseline correction', 9, ['uKeep the polynomial baseline of degree 3 in this old package, do not change the algorithm.', 'aUnderstood, only the documentation was updated.']),
    ('kimi:micro-1', MICRO, '标尺与分辨率', 4, ['u电镜图统一加 2 µm 标尺，分辨率至少 600 DPI。', 'a标尺放在右下角，线宽 1.5 pt。']),
    ('claude:micro-2', MICRO, '颗粒统计', 7, ['u粒径统计时把粘连的颗粒先做分水岭分割。', 'a已用距离变换生成种子点，共识别 412 个颗粒。']),
    ('chatgpt:trip', '', '开会行程', 5, ['u下周去合肥开会，住得离会场近一点，走路十分钟以内。', 'a可以选会场东门附近的酒店。']),
    ('pi:kitchen', '', '周末菜单', 6, ['u南瓜汤里不要放奶油，家里有人乳糖不耐受。', 'a可以用椰浆代替。']),
    ('zcode:piano', 'E:/生活/钢琴', '调音预约', 8, ['u钢琴有两个琴键音高偏低，请约调音师下周三上门。', 'a已记录，周三下午两点。']),
    ('codex:garden', 'E:/生活/阳台', '阳台绿萝', 9, ['u绿萝叶子发黄，可能是浇水太勤，改成一周一次。', 'a同时检查盆底是否积水。']),
    ('claude:model', 'E:/课题/势函数训练', '训练中断恢复', 10, ['u训练到第 180 轮断电了，从最近的检查点继续，不要重头来。', 'a找到 epoch_176 的检查点，已恢复优化器状态。']),
    ('kimi:model-2', 'E:/课题/势函数训练', '显存不足', 11, ['u显存只有 24 GB，批大小降到 4，再打开梯度累积。', 'a等效批大小仍为 16。']),
]

# kind, query, expected sid, sentence that must be readable, optional folder/source filter, None = nothing to find
QUESTIONS = [
    ('exact', '库仑效率', 'codex:battery-1', '第 37 圈的库仑效率突然超过 100%，先把这一圈剔除再算均值。', None, None),
    ('exact', '分水岭分割', 'claude:micro-2', '粒径统计时把粘连的颗粒先做分水岭分割。', None, None),
    ('exact', '乳糖不耐受', 'pi:kitchen', '南瓜汤里不要放奶油，家里有人乳糖不耐受。', None, None),
    ('exact', '烧结温度', 'claude:ledger-1', '每个样品必须记录烧结温度和保温时间。', None, None),
    ('exact', '梯度累积', 'kimi:model-2', '显存只有 24 GB，批大小降到 4，再打开梯度累积。', None, None),
    ('exact', 'asymmetric least squares', 'codex:spectra-1', 'The baseline drifts below 400 cm-1, please switch to an asymmetric least squares fit.', None, None),
    ('identifier', 'test_peak_width', 'claude:spectra-2', 'test_peak_width fails on Windows because of path separators in the fixture loader.', None, None),
    ('identifier', 'epoch_176', 'claude:model', '找到 epoch_176 的检查点，已恢复优化器状态。', None, None),
    ('question', '最后要交什么格式', 'codex:figure-2', '改为只交可编辑 SVG，取消 PNG。', FIGURE, None),
    ('question', '图要导出成什么格式来着', 'codex:figure-2', '改为只交可编辑 SVG，取消 PNG。', FIGURE, 'codex'),
    ('question', '买坩埚的预算是多少', 'workbuddy:ledger-2', '这批坩埚的费用控制在 1200 元以内。', None, None),
    ('question', '稿子什么时候要交给导师', 'claude:review-2', '一月十五日之前必须把稿子发给导师。', REVIEW, None),
    ('question', '综述最多能写多少字', 'codex:review-1', '综述正文不超过 8000 字，参考文献另算。', REVIEW, None),
    ('question', '电镜图分辨率要求', 'kimi:micro-1', '电镜图统一加 2 µm 标尺，分辨率至少 600 DPI。', None, None),
    ('question', '网站能不能用云服务', 'codex:site-1', '网站部署在校内服务器，禁止使用云端服务。', None, None),
    ('question', '容量保持率拿哪一圈当基准', 'claude:battery-2', '容量保持率用第 3 圈作基准，不要用首圈。', None, None),
    ('question', '训练断电之后怎么接着跑', 'claude:model', '训练到第 180 轮断电了，从最近的检查点继续，不要重头来。', None, None),
    ('question', '成员页面怎么自动生成', 'kimi:site-2', '成员页面每次都要手动改 YAML，太麻烦了，改成从表格生成。', None, None),
    ('language', 'piano tuning appointment', 'zcode:piano', '钢琴有两个琴键音高偏低，请约调音师下周三上门。', None, None),
    ('language', 'crucible budget', 'workbuddy:ledger-2', '这批坩埚的费用控制在 1200 元以内。', None, None),
    ('language', 'watering the pothos less often', 'codex:garden', '绿萝叶子发黄，可能是浇水太勤，改成一周一次。', None, None),
    ('language', 'resume training from a checkpoint after a power failure', 'claude:model', '训练到第 180 轮断电了，从最近的检查点继续，不要重头来。', None, None),
    ('language', '基线校正 非对称最小二乘', 'codex:spectra-1', 'The baseline drifts below 400 cm-1, please switch to an asymmetric least squares fit.', None, None),
    ('language', 'hotel near the conference venue', 'chatgpt:trip', '下周去合肥开会，住得离会场近一点，走路十分钟以内。', None, None),
    ('typo', 'asymetric least sqares', 'codex:spectra-1', 'The baseline drifts below 400 cm-1, please switch to an asymmetric least squares fit.', None, None),
    ('typo', 'Windws path separators', 'claude:spectra-2', 'test_peak_width fails on Windows because of path separators in the fixture loader.', None, None),
    ('title', '倍率性能图', 'kimi:battery-3', '倍率图横轴写成 C-rate，纵轴单位是 mAh/g。', None, None),
    ('title', '周末菜单', 'pi:kitchen', '南瓜汤里不要放奶油，家里有人乳糖不耐受。', None, None),
    ('same_name', '综述字数上限', 'kimi:review-3', '综述正文不超过 12000 字，一月二十日交稿。', REVIEW2, None),
    ('same_name', '综述字数上限', 'codex:review-1', '综述正文不超过 8000 字，参考文献另算。', REVIEW, None),
    ('same_name', 'baseline algorithm', 'codex:spectra-3', 'Keep the polynomial baseline of degree 3 in this old package, do not change the algorithm.', SPECTRA2, None),
    ('same_name', 'baseline algorithm', 'codex:spectra-1', 'The baseline drifts below 400 cm-1, please switch to an asymmetric least squares fit.', SPECTRA, None),
    ('same_name', 'PNG', 'claude:figure-3', '必须交 PNG，格式只要 PNG。', FIGURE2, None),
    ('same_name', 'PNG', 'codex:figure-2', '改为只交可编辑 SVG，取消 PNG。', FIGURE, None),
    ('absent', '同步辐射机时申请', None, None, None, None),
    ('absent', 'kubernetes ingress', None, None, None, None),
    ('absent', '猫粮品牌', None, None, None, None),
    ('absent', '气相色谱柱温', None, None, BATTERY, None),
]

# name, chats [(sid, day or None, turns)], topic query, expected values. `tool` marks a successful tool record on that file.
CHANGES = [
    ('explicit_replace', [('kimi:a', 1, ['u导出 TIFF。']), ('codex:b', 5, ['u把 TIFF 换成 EPS。'])], '交付格式', dict(current=['EPS'], superseded=['TIFF'])),
    ('cancel_only', [('kimi:a', 1, ['uSVG 和 PDF 都要。']), ('codex:b', 5, ['uPDF 不需要了。'])], '交付格式', dict(current=['SVG'], superseded=['PDF'])),
    ('only', [('kimi:a', 1, ['u导出 CSV。']), ('codex:b', 5, ['u最终只保留 XLSX。'])], '导出格式', dict(current=['XLSX'], superseded=['CSV'])),
    ('additive', [('kimi:a', 1, ['u导出 SVG。']), ('codex:b', 5, ['u另外再给一份 PDF。'])], '导出格式', dict(current=['PDF', 'SVG'])),
    ('later_not_explicit', [('kimi:a', 1, ['u导出 CSV。']), ('codex:b', 5, ['u导出 XLSX。'])], '导出格式', dict(conflicts=['CSV', 'XLSX'])),
    ('no_time', [('kimi:a', None, ['u导出 CSV。']), ('codex:b', 5, ['u改为只要 XLSX。'])], '导出格式', dict(conflicts=['CSV', 'XLSX'])),
    ('suggestion', [('kimi:a', 1, ['u导出 SVG。', 'a建议改用 PDF，兼容性更好。'])], '导出格式', dict(current=['SVG'], pending=['PDF'])),
    ('question', [('kimi:a', 1, ['u导出 SVG。', 'u能不能顺便给 EPS？'])], '导出格式', dict(current=['SVG'], pending=['EPS'])),
    ('confirmed', [('kimi:a', 1, ['a建议加一份 PDF。', 'u同意，加 PDF。'])], '导出格式', dict(current=['PDF'])),
    ('weak_ok', [('kimi:a', 1, ['a建议加一份 PDF。', 'u嗯。'])], '导出格式', dict(pending=['PDF'])),
    ('restored', [('kimi:a', 1, ['u导出 PNG。', 'u不要 PNG 了，改为 SVG。', 'u还是恢复 PNG，SVG 也保留。'])], '导出格式', dict(current=['PNG', 'SVG'])),
    ('hypothetical', [('kimi:a', 1, ['u导出 SVG。', 'u如果换成 PNG，会不会糊？'])], '导出格式', dict(current=['SVG'])),
    ('quoted', [('kimi:a', 1, ['u导出 SVG。', 'u导师说“改为 PNG 也行”，我还没定。'])], '导出格式', dict(current=['SVG'])),
    ('budget', [('kimi:a', 1, ['u预算上限 3000 元。']), ('codex:b', 5, ['u预算从 3000 元调整为 2400 元。'])], '预算多少', dict(current=['2400 元'], superseded=['3000 元'])),
    ('network', [('kimi:a', 1, ['u允许使用云端模型。']), ('codex:b', 5, ['u改为完全离线，不再使用云端。'])], '能不能联网', dict(current=['离线'], superseded=['云端'])),
    ('dpi', [('kimi:a', 1, ['u分辨率 300 DPI。']), ('codex:b', 5, ['u分辨率改成 600 DPI。'])], '分辨率要求', dict(current=['600 DPI'], superseded=['300 DPI'])),
    ('english', [('kimi:a', 1, ['uExport PNG first.']), ('codex:b', 5, ['uSwitch to SVG only, drop the PNG.'])], 'output format', dict(current=['SVG'], superseded=['PNG'])),
    ('assistant_rewrites', [('kimi:a', 1, ['u导出 SVG。', 'a我已改为只交 PNG。'])], '导出格式', dict(current=['SVG'])),
    ('claimed_done', [('kimi:a', 1, ['u导出 SVG。', 'a已经导出 SVG。'])], '导出格式', dict(current=['SVG'], done=[])),
    ('proved_done', [('kimi:a', 1, ['u导出 SVG。', 'a已经导出 SVG。', 'tE:/out/图1.svg'])], '导出格式', dict(current=['SVG'], done=['SVG'])),
    ('same_name_project', [('kimi:a', 1, ['u只交 SVG。']), ('codex:other', 5, ['u取消 SVG，只交 PNG。'])], '导出格式', dict(current=['SVG'])),
    ('no_change', [('kimi:a', 1, ['u只交 SVG。']), ('codex:b', 5, ['u不要改成 PNG。'])], '导出格式', dict(current=['SVG'])),
]


def rows(turns, day):
    """[(ident, role, text, time)] and successful tool records of one invented chat."""
    base = None if day is None else START+day*DAY
    out, tools = [], []
    for i, turn in enumerate(turns, 1):
        when = None if base is None else base+i*60000
        if turn[0] == 't':
            tools.append(dict(tool='Write', target=turn[1:], time=when or 0, reported_error=False))
        else:
            out.append((str(i), {'u': 'user', 'a': 'assistant'}[turn[0]], turn[1:], when))
    return out, tools


WORDS = ('样品 电极 光谱 温度 曲线 数据 图注 误差 重复 实验 拟合 峰位 基线 校准 归一化 参考 表格 脚本 目录 导出 检查 修改 参数 批次 浓度 '
         '溶液 催化 薄膜 晶体 衍射 能带 吸附 扩散 界面 缺陷 掺杂 颗粒 孔径 电压 电流 容量 循环 倍率 阻抗 电解液 隔膜 集流体').split()


def sentence(rng):
    return ''.join(rng.sample(WORDS, rng.randint(5, 9)))+rng.choice(('需要复核。', '先保留原始记录。', '请按批次整理。', '结果已更新。'))


def write_logs(home, sessions=240, messages=24, seed=7):
    """Raw logs for Codex, Claude, Kimi and one Markdown folder. Returns the marker sentence of the newest chat."""
    rng = random.Random(seed)
    home = Path(home)
    marker = ''
    for n in range(sessions):
        ident = hashlib.md5(f'{seed}:{n}'.encode()).hexdigest()
        uuid = '-'.join((ident[:8], ident[8:12], ident[12:16], ident[16:20], ident[20:]))
        when = START+n*3600000
        texts = [sentence(rng) for _ in range(messages)]
        marker = f'独有标记{seed}{n:04d}'
        texts[messages//2] += marker+'。'
        stamp = lambda i: when+i*30000
        kind = n % 4
        if kind == 0:
            path = home/f'.codex/sessions/2026/12/{n % 28+1:02d}/rollout-2026-12-01T00-00-00-{uuid}.jsonl'
            events = [dict(type='session_meta', payload=dict(id=uuid, cwd=f'E:/合成项目/{n % 12}'))]
            events += [dict(type='event_msg', timestamp=stamp(i)/1000, payload=dict(type='item_completed', item=dict(
                type=('UserMessage', 'AgentMessage')[i % 2], id=f'{n}-{i}', content=[dict(type='Text', text=t)]))) for i, t in enumerate(texts)]
        elif kind == 1:
            path = home/f'.claude/projects/p{n % 12}/{uuid}.jsonl'
            events = [dict(type=('user', 'assistant')[i % 2], uuid=f'{n}-{i}', cwd=f'E:/合成项目/{n % 12}', timestamp=stamp(i)/1000,
                           message=dict(role=('user', 'assistant')[i % 2], content=t)) for i, t in enumerate(texts)]
        elif kind == 2:
            base = home/f'.kimi-code/sessions/p{n % 12}/session_{uuid}'
            (base/'agents/main').mkdir(parents=True, exist_ok=True)
            (base/'state.json').write_text(json.dumps(dict(id=uuid, cwd=f'E:/合成项目/{n % 12}', title='合成会话'), ensure_ascii=False), encoding='utf-8')
            path = base/'agents/main/wire.jsonl'
            events = [dict(type='agent.message.appended', timestamp=stamp(i)/1000, message=dict(meta=dict(source='input'),
                      message=dict(role=('user', 'assistant')[i % 2], content=[dict(type='text', text=t)]))) for i, t in enumerate(texts)]
        else:
            path = home/f'导出 目录/{n:04d}.md'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('# 合成导出\n\n'+'\n\n'.join(texts), encoding='utf-8')
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(e, ensure_ascii=False)+'\n' for e in events), encoding='utf-8')
    return marker
