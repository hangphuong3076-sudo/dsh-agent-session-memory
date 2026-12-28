"""Invented R2 data: retrieval with project context, requirement changes and error recovery.

Everything here is synthetic.  Sessions are the 0.10.0 benchmark chats plus a few
same-topic chats in other projects, so that project-scoped retrieval can be told
apart from default retrieval on the same queries.
"""
import hashlib
import math
from pathlib import Path

import dataset as base

DAY, START = base.DAY, base.START
FIGURE, FIGURE2 = base.FIGURE, base.FIGURE2
BATTERY, SITE, LEDGER = base.BATTERY, base.SITE, base.LEDGER
REVIEW, REVIEW2 = base.REVIEW, base.REVIEW2
SPECTRA, SPECTRA2 = base.SPECTRA, base.SPECTRA2
MICRO = base.MICRO
MODEL = 'E:/课题/势函数训练'

# Same-topic chats in another project.  Each contradicts or supersedes an older
# chat in the project the user is actually in, so unscoped search has a real
# chance of surfacing the other project first.
EXTRA_SESSIONS = [
    ('codex:site-3', 'G:/备份/实验室网站', '站点部署', 14,
     ['u网站必须部署到云端，校内服务器已经停用。', 'a已改为云端部署。']),
    ('claude:ledger-3', 'D:/work/旧台账', '台账字段', 15,
     ['u旧台账只记样品编号，不用记录烧结温度。', 'a已按旧格式导出。']),
    ('kimi:micro-3', 'F:/备份/显微图像', '标尺与分辨率', 16,
     ['u这批图标尺先不加，分辨率 300 DPI 就够了。', 'a已按 300 DPI 导出。']),
    ('claude:battery-4', 'D:/备份/电池循环数据', '容量衰减拟合', 17,
     ['u容量保持率统一用首圈作基准。', 'a已改为首圈归一化。']),
    ('kimi:model-3', 'F:/备份/势函数训练', '显存不足', 18,
     ['u显存充足，批大小保持 16，不需要梯度累积。', 'a配置未改。']),
    ('codex:spectra-4', 'G:/备份/spectra-tools', 'baseline correction', 19,
     ['uKeep the polynomial baseline of degree 5 in the archived package, do not switch to ALS.',
      'aUnderstood, degree 5 is unchanged.']),
]

SESSIONS = list(base.SESSIONS) + EXTRA_SESSIONS
CWD = {sid: cwd for sid, cwd, *_ in SESSIONS}

SCOPE_BENEFIT_QUERIES = {
    '最后要交什么格式', '图要导出成什么格式来着', '综述最多能写多少字',
    '综述字数上限', 'baseline algorithm', 'PNG',
    '网站能不能用云服务', '台账要记录烧结温度吗', '电镜图分辨率要求',
    '容量保持率拿哪一圈当基准', '显存 24 GB 批大小怎么设',
}


def _question(kind, query, expected, answer, project, source=None, tags=()):
    tags = list(tags)
    if query in SCOPE_BENEFIT_QUERIES and 'scope_benefit' not in tags:
        tags.append('scope_benefit')
    answer_project = CWD.get(expected) or None if expected else None
    cross = bool(expected and project and answer_project and project != answer_project)
    if cross and 'cross_project' not in tags:
        tags.append('cross_project')
    return dict(kind=kind, query=query, expected=expected, answer=answer, project=project, source=source,
                tags=tags, cross_project=cross, answer_project=answer_project)


QUESTIONS = []
for kind, query, sid, answer, folder, source in base.QUESTIONS:
    # The asking host knows the user's current project; for old questions that is
    # the target session's cwd.  Two personal chats have no cwd and stay unscoped.
    project = folder or (CWD.get(sid) if sid else None) or None
    if kind == 'absent' and query == 'kubernetes ingress':
        project = SITE
    tags = ['scope_absent'] if kind == 'absent' and project else []
    QUESTIONS.append(_question(kind, query, sid, answer, project, source, tags))

QUESTIONS += [
    # Same topic, contradictory chat in another project; project context picks the right one.
    _question('same_name', '网站能不能用云服务', 'codex:site-1', '网站部署在校内服务器，禁止使用云端服务。', SITE),
    _question('same_name', '台账要记录烧结温度吗', 'claude:ledger-1', '每个样品必须记录烧结温度和保温时间。', LEDGER),
    _question('same_name', '电镜图分辨率要求', 'kimi:micro-1', '电镜图统一加 2 µm 标尺，分辨率至少 600 DPI。', MICRO),
    _question('same_name', '容量保持率拿哪一圈当基准', 'claude:battery-2', '容量保持率用第 3 圈作基准，不要用首圈。', BATTERY),
    _question('same_name', '显存 24 GB 批大小怎么设', 'kimi:model-2', '显存只有 24 GB，批大小降到 4，再打开梯度累积。', MODEL),
    # Answer genuinely lives in another project: scoping to the current project must miss it.
    _question('cross_project', '备份里那份综述的字数上限', 'kimi:review-3', '综述正文不超过 12000 字，一月二十日交稿。', REVIEW, tags=['cross_project']),
    _question('cross_project', '另一个项目里成图初版要求必须交什么格式', 'claude:figure-3', '必须交 PNG，格式只要 PNG。', FIGURE, tags=['cross_project']),
    _question('cross_project', '旧版 spectra 的 baseline 算法', 'codex:spectra-3', 'Keep the polynomial baseline of degree 3 in this old package, do not change the algorithm.', SPECTRA, tags=['cross_project']),
]
for n, item in enumerate(QUESTIONS, 1):
    item['id'] = f'q{n:03d}'


# ---------------------------------------------------------------- timing corpus

HOT_QUERIES = ('峰位 校准', '导出 图注', '电解液 浓度', '催化 薄膜', '循环 容量', '归一化', '请按批次整理', '基线 误差', '阻抗', '孔径 扩散',
               '衍射 晶体', '掺杂 缺陷', '样品 温度', '参考 表格', '脚本 目录', '界面 吸附', '隔膜 集流体', '实验 重复', '光谱 曲线', '倍率 电压')
# C scopes each hot query to one of the projects written by dataset.write_logs.
HOT_SCOPES = tuple(f'E:/合成项目/{n % 12}' for n in range(len(HOT_QUERIES)))


def write_logs(home, sessions=240, messages=24, seed=7):
    return base.write_logs(home, sessions, messages, seed)


def write_incremental_marker(home, marker):
    """Append one new archive document after the cold build; used to time an incremental refresh."""
    extra = Path(home) / '导出 目录' / '增量新增.md'
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text('# 增量会话\n\n新增标记' + marker + '。请按批次整理。\n', encoding='utf-8')
    return extra


# ---------------------------------------------------------------- personal-vocabulary contrast

ELECTRODE = 'E:/课题/电解池'
NEURO = 'E:/课题/神经退行'

VOCAB_SESSIONS = [
    ('kimi:vocab-ce-def', BATTERY, '术语约定', 20,
     ['u术语约定：库仑效率（简称CE）。', 'a记住了。']),
    ('claude:vocab-ce-target', BATTERY, '循环数据清洗', 21,
     ['u第 37 圈的库仑效率突然超过 100%，先把异常的那一圈剔除再算均值。', 'a已按库仑效率口径重算均值。']),
    ('codex:vocab-ce-electrode-def', ELECTRODE, '电极术语', 20,
     ['u术语约定：辅助电极（简称CE），用铂片。', 'a记住了。']),
    ('kimi:vocab-ce-electrode-target', ELECTRODE, '对电极面积', 21,
     ['u辅助电极 CE 的面积要大于工作电极。', 'a已按两倍面积准备。']),
    ('codex:vocab-als-def', SPECTRA, '术语约定', 20,
     ['u术语约定：自适应基线拟合（简称ALS）。', 'a记住了。']),
    ('codex:vocab-als-target', SPECTRA, 'baseline correction', 21,
     ['u基线漂移时改用自适应基线拟合，lambda 取 1e5。', 'a已用自适应基线拟合重新拟合并检查残差。']),
    ('claude:vocab-als-neuro-def', NEURO, '疾病术语', 20,
     ['u术语约定：运动神经元病（简称ALS）。', 'a记住了。']),
    ('kimi:vocab-sem-def', MICRO, '术语约定', 20,
     ['u术语约定：扫描电子显微镜（简称SEM）。', 'a记住了。']),
    ('kimi:vocab-sem-target', MICRO, '显微成像要求', 21,
     ['u扫描电子显微镜下统一加 2 µm 标尺，分辨率至少 600 DPI。', 'a已按扫描电子显微镜分辨率要求导出。']),
]

# expected_alias_to=None on guards/controls means no alias injection is expected.
VOCAB_QUESTIONS = [
    dict(id='v1', kind='abbrev', query='CE 怎么处理', project=BATTERY, expected='claude:vocab-ce-target',
         answer='第 37 圈的库仑效率突然超过 100%，先把异常的那一圈剔除再算均值。', expected_alias_to='库仑效率',
         guard='none'),
    dict(id='v2', kind='abbrev', query='ALS 怎么处理', project=SPECTRA, expected='codex:vocab-als-target',
         answer='基线漂移时改用自适应基线拟合，lambda 取 1e5。', expected_alias_to='自适应基线拟合',
         guard='none'),
    dict(id='v3', kind='abbrev', query='SEM 怎么处理', project=MICRO, expected='kimi:vocab-sem-target',
         answer='扫描电子显微镜下统一加 2 µm 标尺，分辨率至少 600 DPI。', expected_alias_to='扫描电子显微镜',
         guard='none'),
    dict(id='v4', kind='abbrev_guard', query='CE 怎么处理', project=None, expected=None, answer=None,
         expected_alias_to=None, guard='ambiguous_two_meanings'),
    dict(id='v5', kind='abbrev_guard', query='ALS 怎么处理', project=None, expected=None, answer=None,
         expected_alias_to=None, guard='ambiguous_two_meanings'),
    dict(id='v6', kind='abbrev_guard', query='CE 怎么处理', project=REVIEW, expected=None, answer=None,
         expected_alias_to=None, guard='no_definition_in_scope'),
    dict(id='v7', kind='abbrev_guard', query='SEM 怎么处理', project=SPECTRA, expected=None, answer=None,
         expected_alias_to=None, guard='no_definition_in_scope'),
    dict(id='v8', kind='control', query='库仑效率 异常', project=BATTERY, expected='claude:vocab-ce-target',
         answer='第 37 圈的库仑效率突然超过 100%，先把异常的那一圈剔除再算均值。', expected_alias_to=None,
         guard='none'),
]


# ---------------------------------------------------------------- changes and error recovery

def _old_changes():
    out = []
    for name, chats, query, expected in base.CHANGES:
        out.append(dict(name=name, chats=chats, query=query, expected=expected, tags=[]))
    return out


CHANGES = _old_changes() + [
    dict(name='recovery_failed_then_success', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'a我先写文件。', 'xE:/out/图1.svg', 'a刚才写失败了，我重试。', 'tE:/out/图1.svg', 'a已重新导出 SVG。'])],
         query='导出格式', expected=dict(current=['SVG'], done=['SVG'])),
    dict(name='recovery_failure_unfixed', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'a现在导出。', 'xE:/out/图1.svg', 'a写出失败，缺少字体。'])],
         query='导出格式', expected=dict(current=['SVG'], pending=['SVG'])),
    dict(name='recovery_success_then_failure', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'tE:/out/图1.svg', 'a已导出 SVG。', 'xE:/out/图1.svg', 'a第二次覆盖失败。'])],
         query='导出格式', expected=dict(current=['SVG'], pending=['SVG'])),
    dict(name='recovery_tool_failure_only', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'xE:/out/图1.svg'])],
         query='导出格式', expected=dict(current=['SVG'], pending=['SVG'])),
    dict(name='recovery_partial_two_formats', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG，另外再给一份 PDF。', 'tE:/out/图1.svg', 'xE:/out/图1.pdf',
                                'aSVG 已导出。', 'aPDF 写出失败，请稍后重试。'])],
         query='导出格式', expected=dict(current=['PDF', 'SVG'], done=['SVG'], pending=['PDF'])),
    dict(name='recovery_cancel_after_failure', tags=['recovery'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'xE:/out/图1.svg', 'a导出失败。', 'u算了，不要 SVG 了，改交 PNG。'])],
         query='导出格式', expected=dict(current=['PNG'], superseded=['SVG'])),
    dict(name='weak_tool_dry_run', tags=['recovery', 'weak_tool'],
         chats=[('kimi:a', 1, ['u导出 SVG。', 'TBash convert --dry-run --out E:/out/图1.svg', 'a已经导出 SVG。'])],
         query='导出格式', expected=dict(current=['SVG'], pending=['SVG'])),
    dict(name='weak_tool_wrong_path', tags=['recovery', 'weak_tool'],
         chats=[('kimi:a', 1, ['u把 SVG 导出到 E:/out/图1.svg。', 'a已经导出图1.svg。', 'tE:/tmp/draft/图1.svg'])],
         query='导出格式', expected=dict(current=['SVG'], pending=['SVG'])),
    # Conditional change: current stays PNG, the conditional SVG is pending, not yet decided.
    dict(name='conditional_deferred', tags=['conditional'],
         chats=[('kimi:a', 1, ['u先导出 PNG。', 'a好的，先按 PNG 导出。', 'u如果确认没问题，就改成 SVG。'])],
         query='导出格式', expected=dict(current=['PNG'], pending=['SVG'])),
    dict(name='conditional_confirmed', tags=['conditional'],
         chats=[('kimi:a', 1, ['u先导出 PNG。', 'u确认好了，改成 SVG。'])],
         query='导出格式', expected=dict(current=['SVG'], superseded=['PNG'])),
    # Delivery deeds: a dry-run push / draft release is not proof of completion; a real push is.
    dict(name='delivery_push_dry_run', tags=['recovery', 'weak_tool'],
         chats=[('kimi:a', 1, ['u改完必须 git push 到远端。', 'a已经推送到远端。', 'TBash git push --dry-run origin main'])],
         query='交付方式', expected=dict(current=['推送'], pending=['推送'])),
    dict(name='delivery_release_draft', tags=['recovery', 'weak_tool'],
         chats=[('kimi:a', 1, ['u必须发布 v1。', 'a已经发布 v1。', 'TBash gh release create v1 --draft'])],
         query='发布方式', expected=dict(current=['发布'], pending=['发布'])),
    dict(name='delivery_push_real', tags=['control'],
         chats=[('kimi:a', 1, ['u改完要直接 git push 到远端。', 'a已完成 git push。', 'TBash git push origin main'])],
         query='交付方式', expected=dict(current=['推送'], done=['推送'])),
]


def rows(turns, day):
    """[(ref, role, text, time)] and tool records; t/x = Write ok/failed, T/X = Bash ok/failed."""
    base_time = None if day is None else START + day * DAY
    out, tools = [], []
    for i, turn in enumerate(turns, 1):
        when = None if base_time is None else base_time + i * 60000
        lead = turn[0]
        if lead in 'tTxX' and len(turn) > 1:
            tools.append(dict(tool='Bash' if lead in 'TX' else 'Write', target=turn[1:],
                              time=when or 0, reported_error=lead in 'xX'))
        else:
            out.append((str(i), {'u': 'user', 'a': 'assistant'}.get(lead, 'user'), turn[1:], when))
    updated = base_time + len(turns) * 60000 if base_time is not None else None
    return out, tools, updated


# ---------------------------------------------------------------- same-scope continuation tasks and token estimate

CONTINUATION = [
    dict(name='figure_format', query='最后要交什么格式', project=FIGURE,
         chats=[('kimi:figure-1', 1, ['u先导出 PNG。', 'a好的。建议再加一个 PDF，方便投稿系统预览。']),
                ('codex:figure-2', 9, ['u改为只交可编辑 SVG，取消 PNG。', 'a明白，后续只导出可编辑 SVG。', 'u要不要也交 PDF？'])],
         sessions=['kimi:figure-1', 'codex:figure-2'],
         expected=dict(brief=dict(current=['SVG'], pending=['PDF']),
                       full=dict(current=['SVG'], pending=['PDF'], superseded=['PNG']))),
    dict(name='budget_2400', query='预算多少', project='E:/课题/预算课题',
         chats=[('kimi:a', 1, ['u预算上限 3000 元。']), ('codex:b', 5, ['u预算从 3000 元调整为 2400 元。'])],
         sessions=['kimi:a', 'codex:b'],
         expected=dict(brief=dict(current=['2400 元']), full=dict(current=['2400 元'], superseded=['3000 元']))),
    dict(name='dpi_600', query='分辨率要求', project='E:/课题/显微成图',
         chats=[('kimi:a', 1, ['u分辨率 300 DPI。']), ('codex:b', 5, ['u分辨率改成 600 DPI。'])],
         sessions=['kimi:a', 'codex:b'],
         expected=dict(brief=dict(current=['600 DPI']), full=dict(current=['600 DPI'], superseded=['300 DPI']))),
    dict(name='network_offline', query='能不能联网', project='E:/课题/离线部署',
         chats=[('kimi:a', 1, ['u允许使用云端模型。']), ('codex:b', 5, ['u改为完全离线，不再使用云端。'])],
         sessions=['kimi:a', 'codex:b'],
         expected=dict(brief=dict(current=['离线']), full=dict(current=['离线'], superseded=['云端']))),
]


def estimate_tokens(text):
    """The handoff's own estimate: 0.6 per CJK character, 0.3 per other character."""
    han = sum('\u3400' <= c <= '\u9fff' for c in text)
    return math.ceil(round(.6 * han + .3 * (len(text) - han), 6))


def fingerprint():
    payload = {'sessions': SESSIONS, 'questions': [{k: v for k, v in q.items() if k != 'tags'} for q in QUESTIONS],
               'changes': [(c['name'], c['chats'], c['query'], c['expected']) for c in CHANGES]}
    import json
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
