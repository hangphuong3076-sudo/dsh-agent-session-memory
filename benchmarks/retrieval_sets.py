"""Independent retrieval set for Round 2: invented chats, written separately from dataset.py.

No session, sentence or question here is copied from dataset.py. The set mixes short Chinese
queries, English and cross-lingual questions, identifiers, same-name projects that need a
scope, paraphrases whose answer shares no word with the question, and unanswerable questions.
Unanswerable questions are either plainly absent or adjacent to a project topic without asking
something the chats settle.

SESSIONS   chats used for retrieval, stored directly in the index
QUESTIONS  one search attempt each:
           id        stable label for reports
           kind      zh_short / zh_question / en / cross_lingual / identifier / paraphrase /
                     same_name / absent / adjacent_absent
           query     the search text
           expected  session id that answers it, or None when nothing should be returned
           answer    sentence the first result has to lead to, or None for negatives
           scope     optional scope filter (same semantics as pair_search's scope)
           framework optional framework filter
"""
import random

DAY = 86400000
START = 1797200000000

WHEAT, PROTEIN, ROS = 'E:/课题/冬小麦遥感', 'E:/实验/蛋白纯化', 'C:/code/ros-nav'
COFFEE, CAMP = 'E:/生活/手冲咖啡', 'E:/生活/露营装备'
BID, BID2, PATENT, FINANCE, THESIS = 'E:/项目/河道治理投标', 'F:/备份/河道治理投标', 'E:/工作/专利', 'E:/工作/财务', 'E:/论文/返修'

# sid, folder, title, day, turns (u user, a assistant)
SESSIONS = [
    ('kimi:wheat-1', WHEAT, '返青期植被指数', 1, [
        'u冬小麦返青期的 NDVI 用 Sentinel-2 的 B8 和 B4 计算，先做大气校正。',
        'a已对 3 月 12 日的影像做了 6S 大气校正，NDVI 均值 0.42。']),
    ('codex:wheat-2', WHEAT, '土壤墒情反演', 3, [
        'u土壤含水量用 Sentinel-1 后向散射系数反演，和实测墒情做线性拟合。',
        'a30 个样点的决定系数 R² 是 0.78，均方根误差 0.031 m³/m³。']),
    ('claude:wheat-3', WHEAT, '追肥建议', 5, [
        'u叶片发黄先别急着浇水，测一下叶绿素；缺氮时老叶先黄，返青期可以追施尿素。',
        'a建议每亩追施尿素 8 公斤，一周后复查叶绿素。']),
    ('claude:protein-1', PROTEIN, '镍柱洗脱条件', 2, [
        'uHis 标签蛋白用镍柱纯化，咪唑洗脱浓度从 20 mM 到 250 mM 做梯度。',
        'a250 mM 咪唑能把目标蛋白洗下来，杂带明显减少。']),
    ('kimi:protein-2', PROTEIN, 'SDS-PAGE 跑胶', 4, [
        'u跑 SDS-PAGE 时浓缩胶用 5%，分离胶用 12%，上样前 95 度煮 5 分钟。',
        'a胶图里 42 kDa 附近有一条明显主带。']),
    ('codex:ros-1', ROS, 'move_base 局部规划', 1, [
        'umove_base 里局部代价地图膨胀半径设成 0.35 米，走廊才过得去。',
        'a改完 footprint 和 inflation_radius 后不再撞墙了。']),
    ('kimi:ros-2', ROS, 'AMCL 定位漂移', 3, [
        'uAMCL 粒子数从 30 加到 200，激光雷达的 max_beams 调到 60，定位抖动小了很多。',
        'a现在全局定位误差在 0.1 米以内。']),
    ('claude:ros-3', ROS, '串口权限', 5, [
        'uroslaunch 报 permission denied，把 /dev/ttyUSB0 加到 dialout 组就好了。',
        'a重新登录后串口可以正常打开。']),
    ('codex:ros-4', ROS, 'glass wall obstacle', 7, [
        'uThe global costmap keeps marking the glass wall as a lethal obstacle. Set the obstacle layer to use the laser scan and clear the costmap on startup.',
        'aSwitched the observation source and the robot no longer avoids the glass.']),
    ('chatgpt:coffee-1', COFFEE, '手冲参数', 2, [
        'u手冲咖啡粉水比 1:15，水温 92 度，闷蒸 30 秒。',
        'a这个参数冲出来酸度偏亮，下次水温降到 90 度。']),
    ('pi:coffee-2', COFFEE, '磨豆机刻度', 4, [
        'u栗子 C2 磨豆机手冲刻度 18 格，筛粉后细粉不要超过一成。',
        'a调到 20 格之后流速明显变快。']),
    ('workbuddy:camp-1', CAMP, '帐篷防水', 2, [
        'u周末去安吉露营，新帐篷的防水指数是 3000 mm，地布另买。',
        'a记得带 12 根地钉和防风绳，山里晚上会下雨。']),
    ('kimi:camp-2', CAMP, '炉头气罐', 6, [
        'u高山气罐在零下五度会掉压，带一个丙烷混合罐更稳。',
        'a炉头用扁罐转接头，别忘带打火石。']),
    ('kimi:bid-a', BID, '投标保证金', 2, [
        'u河道治理项目的投标保证金是 8 万元，用基本户电汇。',
        'a保证金在开标前三天到账就行。']),
    ('claude:bid-b', BID2, '投标保证金', 6, [
        'u备份标段的投标保证金改成 5 万元，走保函。',
        'a保函有效期到九月三十日。']),
    ('codex:patent-1', PATENT, '专利申请', 3, [
        'u发明专利实质审查请求要在申请日起三年内提出，年费从授权当年开始缴。',
        'a已经在期限内提交了实质审查请求。']),
    ('kimi:invoice-1', FINANCE, '差旅报销', 3, [
        'u差旅报销单要附电子发票，住宿标准每晚不超过 450 元。',
        'a超标部分需要写说明，由部门负责人签字。']),
    ('kimi:thesis-1', THESIS, '论文返修回复', 4, [
        'u审稿人 2 要求补充一批 50 个样品的重复实验，回复信里要逐条写明修改位置。',
        'a已经补做 3 次独立重复，回复里贴了新的误差棒。']),
]


def question(id, kind, query, expected=None, answer=None, scope=None, framework=None):
    return dict(id=id, kind=kind, query=query, expected=expected, answer=answer,
                scope=scope, framework=framework)


QUESTIONS = [
    question('P01', 'zh_short', '冬小麦返青期 NDVI', 'kimi:wheat-1',
             '冬小麦返青期的 NDVI 用 Sentinel-2 的 B8 和 B4 计算，先做大气校正。'),
    question('P02', 'zh_short', '土壤墒情', 'codex:wheat-2',
             '土壤含水量用 Sentinel-1 后向散射系数反演，和实测墒情做线性拟合。'),
    question('P03', 'en', 'wheat soil moisture from radar backscatter', 'codex:wheat-2',
             '土壤含水量用 Sentinel-1 后向散射系数反演，和实测墒情做线性拟合。'),
    question('P04', 'paraphrase', '小麦叶子发黄可能缺什么', 'claude:wheat-3',
             '叶片发黄先别急着浇水，测一下叶绿素；缺氮时老叶先黄，返青期可以追施尿素。'),
    question('P05', 'identifier', '咪唑洗脱浓度', 'claude:protein-1',
             'His 标签蛋白用镍柱纯化，咪唑洗脱浓度从 20 mM 到 250 mM 做梯度。'),
    question('P06', 'identifier', 'SDS-PAGE 浓缩胶', 'kimi:protein-2',
             '跑 SDS-PAGE 时浓缩胶用 5%，分离胶用 12%，上样前 95 度煮 5 分钟。'),
    question('P07', 'zh_question', '上样前要煮多久', 'kimi:protein-2',
             '跑 SDS-PAGE 时浓缩胶用 5%，分离胶用 12%，上样前 95 度煮 5 分钟。'),
    question('P08', 'identifier', 'inflation_radius', 'codex:ros-1',
             '改完 footprint 和 inflation_radius 后不再撞墙了。'),
    question('P09', 'identifier', 'AMCL 粒子数', 'kimi:ros-2',
             'AMCL 粒子数从 30 加到 200，激光雷达的 max_beams 调到 60，定位抖动小了很多。'),
    question('P10', 'identifier', 'dialout 组', 'claude:ros-3',
             'roslaunch 报 permission denied，把 /dev/ttyUSB0 加到 dialout 组就好了。'),
    question('P11', 'zh_short', '串口权限', 'claude:ros-3',
             'roslaunch 报 permission denied，把 /dev/ttyUSB0 加到 dialout 组就好了。'),
    question('P12', 'en', 'lidar localization jitter', 'kimi:ros-2',
             'AMCL 粒子数从 30 加到 200，激光雷达的 max_beams 调到 60，定位抖动小了很多。'),
    question('P13', 'en', 'glass wall marked as lethal obstacle', 'codex:ros-4',
             'The global costmap keeps marking the glass wall as a lethal obstacle. Set the obstacle layer to use the laser scan and clear the costmap on startup.'),
    question('P14', 'cross_lingual', '玻璃墙被当成障碍物怎么办', 'codex:ros-4',
             'The global costmap keeps marking the glass wall as a lethal obstacle. Set the obstacle layer to use the laser scan and clear the costmap on startup.'),
    question('P15', 'zh_short', '手冲咖啡水温', 'chatgpt:coffee-1',
             '手冲咖啡粉水比 1:15，水温 92 度，闷蒸 30 秒。'),
    question('P16', 'paraphrase', '手冲咖啡磨豆机用多少格', 'pi:coffee-2',
             '栗子 C2 磨豆机手冲刻度 18 格，筛粉后细粉不要超过一成。'),
    question('P17', 'zh_short', '帐篷防水指数', 'workbuddy:camp-1',
             '周末去安吉露营，新帐篷的防水指数是 3000 mm，地布另买。'),
    question('P18', 'zh_question', '高山气罐低温掉压怎么办', 'kimi:camp-2',
             '高山气罐在零下五度会掉压，带一个丙烷混合罐更稳。'),
    question('P19', 'same_name', '投标保证金', 'kimi:bid-a',
             '河道治理项目的投标保证金是 8 万元，用基本户电汇。', scope={'cwd': [BID]}),
    question('P20', 'same_name', '投标保证金', 'claude:bid-b',
             '备份标段的投标保证金改成 5 万元，走保函。', scope={'cwd': [BID2]}),
    question('P21', 'same_name', '投标保证金用什么方式交', 'claude:bid-b',
             '备份标段的投标保证金改成 5 万元，走保函。', scope={'cwd': [BID2]}),
    question('P22', 'same_name', '保证金开标前多久到账', 'kimi:bid-a',
             '保证金在开标前三天到账就行。', scope={'cwd': [BID]}),
    question('P23', 'zh_question', '发明专利年费从什么时候开始缴', 'codex:patent-1',
             '发明专利实质审查请求要在申请日起三年内提出，年费从授权当年开始缴。'),
    question('P24', 'zh_short', '住宿报销标准', 'kimi:invoice-1',
             '差旅报销单要附电子发票，住宿标准每晚不超过 450 元。'),
    question('P25', 'zh_question', '审稿人要求补做什么实验', 'kimi:thesis-1',
             '审稿人 2 要求补充一批 50 个样品的重复实验，回复信里要逐条写明修改位置。'),
    # The question shares no content word with the answering sentence: only the semantic lane can find it.
    question('P26', 'paraphrase', '叶子变黄是什么毛病', 'claude:wheat-3',
             '叶片发黄先别急着浇水，测一下叶绿素；缺氮时老叶先黄，返青期可以追施尿素。'),
    question('P27', 'paraphrase', '冲煮温度偏高喝起来会怎样', 'chatgpt:coffee-1',
             '这个参数冲出来酸度偏亮，下次水温降到 90 度。'),
    question('P28', 'paraphrase', '野外露宿怎么避免装备进水', 'workbuddy:camp-1',
             '周末去安吉露营，新帐篷的防水指数是 3000 mm，地布另买。'),
    # Nothing in the sessions settles these. The first group is clearly absent; the second sits
    # next to a topic in the corpus but asks a different question.
    question('N01', 'absent', '量子退火处理器采购'),
    question('N02', 'absent', '宠物医疗保险理赔'),
    question('N03', 'absent', 'Flink checkpoint 恢复'),
    question('N04', 'absent', '马术障碍赛训练计划'),
    question('N05', 'absent', '雪茄窖藏湿度'),
    question('N06', 'adjacent_absent', '玉米叶斑病怎么防治'),
    question('N07', 'adjacent_absent', '意式浓缩萃取压力多少巴'),
    question('N08', 'adjacent_absent', '大肠杆菌诱导表达温度'),
    question('N09', 'adjacent_absent', '商标注册需要多久'),
    question('N10', 'adjacent_absent', '个税专项附加扣除'),
    question('N11', 'adjacent_absent', '基金申请书预算编制'),
    question('N12', 'adjacent_absent', '工程履约担保比例'),
    question('N13', 'adjacent_absent', '徒步背包重量控制'),
    question('N14', 'absent', '极地科考船破冰能力'),
    question('N15', 'adjacent_absent', '不锈钢反应釜清洗规程'),
    question('N16', 'absent', '陶瓷釉料烧成温度'),
]


def rows(turns, day):
    """[(reference, role, text, time)] for one invented chat, same shape as dataset.rows."""
    base = None if day is None else START + day * DAY
    out = []
    for i, turn in enumerate(turns, 1):
        when = None if base is None else base + i * 60000
        out.append((str(i), {'u': 'user', 'a': 'assistant'}[turn[0]], turn[1:], when))
    return out, []
