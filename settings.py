"""What still holds of the things a user set, changed, confirmed or withdrew in one chat.

People do not repeat themselves: 'make it 82 mm', 'the old one no longer counts', 'that one stays'. Alone such a sentence says
nothing. It is tied here to the requirement it speaks of: by what both name, by the kind of value and by how recent they are.
What cannot be tied with certainty is marked for the reader. It is neither guessed nor dropped.
"""
from collections import defaultdict, namedtuple
from functools import cached_property, lru_cache
from itertools import groupby, islice
import re

from statements import before, classify, content, fold, not_own, proposed, wording

# ---- Vocabulary. A name on the left, its spellings on the right. A spelling may name an object and an attribute at once.
_OBJECTS = '''
图: 图片 图像 图形 整图 整张图 整幅图 成图 成品图 主图 画布 画面 全图 本图 figure plot 图
图注: 图注 图说 caption
图例标题: 图例标题 legend_title
图题: 图题 图标题 图名
图例: 图例 legend
标题: 标题 主标题 大标题 title
副标题: 副标题 小标题
轴标题: 轴标题 坐标标题 坐标轴标题 轴名 轴标签 坐标轴标签 坐标轴名称 axis_title axis_label
正文: 正文 论文 稿件 手稿
摘要: 摘要 abstract
表格: 表格 三线表
表头: 表头
封面: 封面图 封面
坐标轴: 坐标轴 轴线 轴 axes
横轴: 横坐标轴 横坐标 横轴 x_轴 x_axis
纵轴: 纵坐标轴 纵坐标 纵轴 y_轴 y_axis
右轴: 右轴 右纵轴
刻度: 坐标刻度 刻度标签 刻度数字 刻度文字 刻度字 刻度值 刻度线 刻度 tick_label ticks
误差棒: 误差棒 误差线 误差条 error_bars error_bar
帽: 误差棒帽 误差线帽 误差帽 误差线端帽 误差棒端帽 端帽 线端 线头 帽
误差带: 误差带 误差阴影 置信带 置信区间
曲线: 主曲线 数据曲线 数据线 样品曲线 曲线 折线 谱线 主线 线条
辅助线: 辅助线
参考线: 参考线 基准线
拟合线: 拟合线 趋势线
标注线: 标注线 引线
网格: 网格线 网格 格线 grid
边框: 图框线 边框线 边框 外框 图框 框线 框边 边线 描边 轮廓 外圈 边缘 边界 边沿 frame outline
比例尺: 比例尺 标尺 scale_bar
色条: 颜色条 色条 色标 色带 颜色带 颜色标尺 color_bar
数据点: 数据点 散点 点标记 标记点 峰标记 峰值标记 曲线节点 圆点 marker
柱: 柱子 柱体
背景: 背景色 背景 底色 衬底 background
留白: 留白 空白距离 内边距
边距: 页边距 边距 margin
插图: 内插图 内嵌图 插图 小窗 放大窗 inset
放大图: 局部放大图 放大图
附图: 附图 副图
补充图: 补充图
缩略图: 缩略图
子图: 子图
页面: 整页 页面 版面 page
版心: 版心
注释: 注释 标注文字 说明文字
峰标签: 峰标签 峰标注
数据标签: 数据标签 数值标签 数字标注 数值标注 data_label
面板标签: 面板字母 面板编号 面板标签 面板标记 子图编号 panel_字母 panel_标签 panel_标记 panel_标号 panel_编号 字母 标号 panel_label panel_letter
基线: 基线 baseline
拟合: 拟合曲线 拟合 fit
箭头: 箭头 arrow
断轴: 断轴 轴断 axis_break
单栏: 单栏
双栏: 双栏
会议: 会议 周会 例会 组会 晨会 早会 班会 研讨会 讨论会 评审会 碰头会
左: 左边 左侧 左图 左栏 左面板 左半 左窗 左区 左列
右: 右边 右侧 右图 右栏 右面板 右半 右窗 右区 右列
上: 上排 上图 上栏 上面板 上半
下: 下排 下图 下栏 下面板 下半
'''
_ATTRIBUTES = '''
宽: 成品宽度 成品宽 总宽度 总宽 宽度 幅宽 width
高: 总高度 总高 高度 height
长: 长度
厚: 厚度
直径: 直径
外径: 外径
内径: 内径
半径: 半径
字号: 字体大小 文字大小 字的大小 字大小 字号 字高 font_size
字体: 字体家族 字体 字型 字形 字族 font
线宽: 线条粗细 线宽 线粗 粗细 linewidth line_width
颜色: 颜色方案 颜色 配色 色彩 colour color
透明度: 不透明度 透明度
行距: 行距
间距: 间距 间隔 距离
步长: 步长 刻度间隔 每格 每隔
范围: 上下限 范围 区间 窗口 量程 range
上限: 上限 最大值 终点 右端 高端 顶端 末端
下限: 下限 最小值 起点 左端 低端 底端
单位: 单位
位置: 位置
线型: 线条样式 线型 线形
比例: 长宽比 宽高比 纵横比 比例
角度: 旋转角度 倾斜角度 旋转角 倾斜角 扭转角 转角 倾角 夹角 偏角 角度 方向 朝向
顺序: 顺序 次序 排序
分辨率: 分辨率 resolution
份数: 份数
小数位: 小数位数 小数位 有效数字 精度
对比度: 对比度
亮度: 亮度
数量: 列数 行数 个数 条数 数量
大小: 大小 尺寸 size
温度: 温度 temperature
时间: 时间 时长 日子 日期 会期 截止时间 截止日期 截止日 期限
'''
_BOTH = {'图宽': ('图', '宽'), '图高': ('图', '高'), '图长': ('图', '长'), '帽宽': ('帽', '宽'), '帽长': ('帽', '长'), '栏宽': ('栏', '宽'),
         '柱宽': ('柱', '宽'), '线长': ('线', '长'), '背景色': ('背景', '颜色'), '底色': ('背景', '颜色'), '线色': ('曲线', '颜色'), '线条颜色': ('曲线', '颜色'), **{w: (None, '颜色') for w in ('字色', '填色', '上色', '涂色', '着色')}, **{a+b: (a, '范围') for a in ('拟合', '精修') for b in ('窗口', '区间', '范围', '区', '段', '窗')}, '辅助线宽': ('辅助线', '线宽'),
         '字': (None, '字号'), '线': (None, '线宽'), '文字': (None, None), '字样': (None, None), '2θ': ('2θ', None), '2theta': ('2θ', None)}
# Points measure a line here and letters elsewhere.
_LINES = {'误差棒', '帽', '箭头', '曲线', '辅助线', '参考线', '拟合线', '标注线', '网格', '边框', '坐标轴', '线', '柱'}
_LETTERS = {'图注', '图题', '图例', '标题', '副标题', '轴标题', '正文', '摘要', '表格', '表头', '刻度', '注释', '峰标签', '数据标签', '面板标签'}
# A size or a style of these is a decision even without a verb. '温度 24 ℃' in a lab note is an observation.
_PAGE = {'宽', '高', '长', '字号', '字体', '线宽', '颜色', '透明度', '行距', '间距', '线型', '范围', '上限', '下限', '比例', '角度', '分辨率', '份数', '小数位'}
_UNITS = {
    'len': {'mm': 1, '毫米': 1, 'cm': 10, '厘米': 10, '公分': 10, 'inch': 25.4, 'in': 25.4, '英寸': 25.4, '寸': 25.4, 'm': 1000, '米': 1000},
    'fine': {'nm': 1, '纳米': 1, 'μm': 1000, 'µm': 1000, 'um': 1000, '微米': 1000},
    'pt': {'pt': 1, '磅': 1, 'point': 1, 'points': 1}, 'px': {'px': 1, '像素': 1, 'pixel': 1}, '%': {'%': 1, 'percent': 1},
    'wave': {'cm⁻¹': 1, 'cm-1': 1, 'cm^-1': 1, 'cm−1': 1, 'm⁻¹': .01, '波数': 1},
    'temp': {'℃': 1, '°c': 1, '摄氏度': 1, '℉': 1, '°f': 1, 'k': 1}, 'angle': {'°': 1, '度': 1, 'rad': 57.29578},
    'time': {'ns': 1e-9, '纳秒': 1e-9, 'μs': 1e-6, 'us': 1e-6, '微秒': 1e-6, 'ms': .001, '毫秒': .001, 's': 1, '秒': 1, 'min': 60, '分钟': 60, 'h': 3600, '小时': 3600, '天': 86400, 'd': 86400}, 'ratio': {'倍': 1, '×': 1},
    'dpi': {'dpi': 1, 'ppi': 1}, 'freq': {'hz': 1, 'khz': 1000, 'mhz': 1e6, 'ghz': 1e9}, 'press': {'pa': 1, 'kpa': 1000, 'mpa': 1e6, 'gpa': 1e9, 'mbar': 100, 'bar': 1e5, 'atm': 101325},
    'data': {'kb': 1, 'mb': 1024, 'gb': 1048576}, 'arb': {'a.u.': 1, 'a.u': 1, '任意单位': 1}, 'density': {'ma cm⁻²': 1, 'ma/cm²': 1, 'ma/cm2': 1, 'ma·cm⁻²': 1}, 'conc': {'mg/ml': 1, 'g/l': 1, 'μg/ml': .001}, 'scan': {'mv/s': 1, 'mv s⁻¹': 1, 'v/s': 1000},
    'volt': {'mv': 1, 'v': 1000, 'kv': 1e6}, 'energy': {'ev': 1, 'kev': 1000}, 'amp': {'ma': 1, 'a': 1000, 'μa': .001},
    'speed': {'rpm': 1}, 'mass': {'mg': 1, 'g': 1000, 'kg': 1e6}, 'money': {'元': 1, '万元': 10000}, 'volume': {'ml': 1, 'l': 1000, 'μl': .001}}
_UNIT = {spelling: (group, factor) for group, units in _UNITS.items() for spelling, factor in units.items()}
_FONTS = ('times new roman|courier new|microsoft yahei|comic sans(?: ms)?|computer modern|arial|helvetica|calibri|cambria|georgia|verdana|courier|palatino|garamond|tahoma'
          '|simsun|simhei|roboto|futura|optima|univers|sans[- ]serif|serif')
_HUES = '红|橙|黄|绿|青|蓝|紫|灰|黑|白|棕|褐|粉|金|银|彩色'
_TINT = r'[^\W\d_a-z用改换成为是选设取到的了要把给都还先再也更最偏很太带有无和与或发变调画标色线底呈涂上下字空扣留补增减加除去表坦告明主配单双同各着染填]'


def _spelled(table):
    return {word.replace('_', ' '): name for line in table.split('\n') if line for name, words in [line.split(': ')] for word in words.split()}


_OBJECT, _ATTRIBUTE = _spelled(_OBJECTS), _spelled(_ATTRIBUTES)
_WORD_OF = {a: '|'.join(sorted((w for w, b in _ATTRIBUTE.items() if b == a), key=len, reverse=True)) for a in {*_ATTRIBUTE.values()}}
_NAMES = {**{w: (o, None) for w, o in _OBJECT.items()}, **{w: (None, a) for w, a in _ATTRIBUTE.items()}, **_BOTH}


def _words(names):
    return '|'.join((r'(?<![a-z])' if w[0].isascii() else '')+re.escape(w).replace(r'\ ', ' ?')+(r's?(?![a-z])' if w[-1].isascii() and w[-1].isalpha() else '')
                    for w in sorted(names, key=lambda w: (-len(w), w)))


_NUM = r'\d+(?:\.\d+)?'
_SIGNED = r'(?:(?<![\d.])[-−+])?'+_NUM
_LATIN = '|'.join(re.escape(u) for u in sorted((u for u in _UNIT if u[0].isascii() or u[0] in 'μµ°'), key=len, reverse=True) if u != '%')
_HAN = '|'.join(re.escape(u) for u in sorted((u for u in _UNIT if not (u[0].isascii() or u[0] in 'μµ°')), key=len, reverse=True))
_U = rf'(?:(?:{_LATIN})(?![a-z⁻^])|{_HAN}|%)'
_HANNUM = r'[零〇一二两三四五六七八九十百]+(?:点[零〇一二三四五六七八九]+)?'
_TO = r'\s*(?:[-–—~～−]|到|至)\s*'
_END = r'(?=\s*(?:$|[,.;!?、)\]了吧啊呀哦嘛呢好就即也]|和|与|的\s*(?:$|[,.;!?])))'
_KEPT = _END[:-1]+'|\\s*(?:采用|接受|可以|行|保留|不变|不动|不改|并|再|改|换|变|转|裁切|标记|描边|提示|样式|形状|撤|去掉|取消|删|不要|不用|作废|别用|才))'
_DAY_KEPT = _KEPT[:-1]+'|\\s*(?:出发|动身|返回|回来|回去|回程|到(?=$|[,.;])|送|取|开始|结束|开|去|交|上机|见|之?前|以前|截止))'
_SHAPES = ('(?:[上下左右正倒]?三角形?|正?方块|[正长]?方形|菱形|钻石|环形|[五四]角星|星形|圆形|椭圆形?|圆环|小圆点?|叉号|十字|[五六]边形|[五六]角形|[平圆方尖斜]头|矩形|弧线|直角折线|短横[杠线]?|点列'
           '|(?:^|(?<=[用成为选换做画是放按]))\\s*(?:圆点|圆圈|空心圆|实心圆|折线|直线))')
_COUNTED = r'个字|个词|位小数|个刻度|个月|[列行级档层次条张页轮遍份组管瓶段节句字词步章篇幅帧人个年周根支片块位格圈颗粒滴阶排]'
# The first alternative that fits at a place wins, so the order is part of the grammar.
_TOKENS = [
    ('quoted', r'“[^“”]*”|"[^"]*"|《[^《》]*》'),
    ('name', r'(?<![\w.])(?:[a-z_][\w-]*\.[a-z]\w{1,4}|(?=[a-z\d-]*\d)(?=[a-z\d-]*[a-z])[a-z][a-z\d]*-?[a-z\d-]*\d[a-z\d-]*|\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?|\d{1,2}:\d\d)(?![\w.]*[⁻¹])'),
    ('when', r'(?:(?:下下?|本|这|上)?个?(?:周|星期|礼拜)[一二三四五六日天末]|(?:今|明|后|大后)天|\d{1,2} ?月 ?\d{1,2} ?[日号])(?:的?(?:早上|早晨|上午|午前|中午|午后|下午|傍晚|晚上|夜里))?(?: ?\d{1,2}:\d{2}|的?同一?时间)?'+_DAY_KEPT
             +r'|(?:早上|早晨|上午|午前|中午|午后|下午|傍晚|晚上|夜里) ?(?:\d{1,2}:\d{2}|\d{1,2} ?点半?)?'+_DAY_KEPT),
    ('object', r'(?:(?:图|表|fig(?:ure)?\.?|第) ?(?:\d+|[一二三四五六七八九十]+(?![起般样共定直致并律些下旦]))(?![\d.]|\s*(?:mm|cm|pt|个|条|份|页))(?:张图?|幅图?|版|稿|组|行|列|栏|段|句|节|章|步|项|部分|个?子图|[a-z](?![a-z]))?'
               r'|panel ?[a-z](?![a-z])|(?:面板|子图|图) ?[a-z](?![a-z])|(?<![a-z])[a-z](?= ?(?:面板|图|栏|的|仍|还|继续|只|横轴|纵轴|[宽高]))(?! ?轴))'),
    ('ratio', rf'(?<![\d:]){_NUM}\s*:\s*\d(?![\d:])'),
    ('pair', rf'{_NUM}\s*(?:{_U})?\s*[x×*]\s*{_NUM}\s*(?:{_U})?'),
    ('range', rf'从\s*(?:{_SIGNED}\s*(?:{_U})?|零)\s*(?:起|开始)|(?:从\s*)?{_SIGNED}\s*(?:{_U})?{_TO}{_SIGNED}\s*(?:{_U})?(?!\d|\.\d)'),
    ('measure', rf'(?:[顺逆]时针(?:旋?转)?\s*)?(?<![\d.]){_SIGNED}(?:/\d+)?\s*{_U}|{_HANNUM}\s*(?:{_HAN})|(?<![\d.]){_NUM}\s*(?:{_COUNTED})|{_HANNUM}\s*(?:{_COUNTED})'),
    ('size', r'(?:(?<![\d第])[1-9一二三四五六七八九]|[小初][初一二三四五六])\s*号半?字?'+_END+r'|小[初一二三四五六]'+_END),
    ('undecided', r'(?:以后|之后|回头|到时候?|晚点|完稿后)?再(?:说|定|决定|选|挑|看|商量|考虑|议|拍板|敲定)|再想想|(?<!等)待定|待确认|未定|(?:还|都|也)?(?:没|没有|未)(?:最终|完全|全)?(?:定|决定|确定|想好|选|填|写|标|选好|定好|定下来)|没想好|挂起|搁置|搁着|搁一下|放着不|搁一搁|放一放|缓一缓|(?:先|暂时|暂)不排|留 ?open|还在问|(?:还)?要?看(?:情况|空间|效果|版面|结果)(?:再?(?:定|说))?|拿不准'
                  r'|别当定稿|(?:先|都|也)?(?:别|不|不要)(?:急着)?(?:锁(?:定|死)?|定死|敲定)|需要定|漏填|忘填|(?<![先部侧边角格处区间旁方头尾])(?<!其他)空着(?!更|就|好)|(?<![^,.;\s])先空着(?=\s*(?:$|[,.;]))|(?:先|再)?想(?:一下|一想)(?!怎|什|哪)|(?:先|都)?(?:别|不)(?:急着)?(?:定|做选择|决定)(?!位|义)|(?:还)?不(?:能)?确定(?!性|度)|(?:还)?不好说'),
    ('unsure', r'没(?:有)?(?:上下文)?(?:说明|写明?|说|标|记|提|给|带)(?:明|清楚?)?(?:是)?(?:具体)?(?:哪|对象|单位)|没有上下文|不详|未知|忘(?:了|记)?单位|可能(?![^,.;]{0,6}的)|也许|或许|好像|似乎|像是|(?<!你)准备(?=[改换调])|打算|估计(?=[要是得会能有]|\s*\d)|只记得|不记得|记不[清得]|记得(?=是|好像|大概)|忘了|不清楚|不知道|考虑|备选|占个位|单位(?:暂时?|目前|还)?(?:缺|漏|没|不明|不详|未|待|忘)[\u3400-\u9fff]{0,3}'),
    ('adopt', r'照办|照做|(?:就?(?:按照?|照|听|用)(?:你|您|助手|这个|上面|上述|这)?(?:的)?(?:说的|建议的?|推荐的?|意见|方案)|听你的)(?:来|做|办|改|定)?|采纳|接受|同意|就这么(?:办|定|做|改|来)|就按(?:这|那|上面)[\u3400-\u9fff]{0,3}'),
    ('refuse', r'(?:不用|不要|不采纳|不接受|不听|不按|不照|先不用|不同意)(?:你|您|助手|这个|上面|上述)?的?(?:建议|推荐|意见|方案)'),
    ('bound', r'(?:不(?:要|能|可以?|得|应|宜|许)?|别|勿)(?:再)?(?:超过|超出|大于|小于|低于|高于|少于|多于)|至少|至多|最多|最少|最大(?!值)|最小(?!值)|以内|以下|以上|之内|[≤≥<>]=?|\b(?:at (?:most|least)|no more than|up to)\b'),
    ('delta', rf'(?:再|又|各|[往向][上下左右里外回内])?(?:(?<=[左右上下里外])|加|增|减|延长|缩短|推迟|提前|追加|缩|放|调|扩|降|提|升|挪|移|拉|压)(?:加|大|小|少|宽|窄|高|低|矮|长|短|粗|细|去|动|收)?了?\s*(?=(?:{_NUM}|{_HANNUM})\s*(?:{_U}|号|档|级))'),
    ('norep', r'(?:也)?(?:不|别|不要|不用|不需要|无需|不必)(?:再|自动|需要|要)?(?:用|被)?(?:换|改|替换|替代|补|加|标|写|画|添)(?:成|为|掉|上)?(?:别的?|其他|其它|另外的?|任何|新的?|(?=箭头|样式|别))[\u3400-\u9fff]{0,6}|(?:不|不需要|不用|无需|不要)替代[\u3400-\u9fff]{0,3}'),
    ('keep', r'\b(?:keep|leave|still|unchanged)\b|保持(?:不变|原样|现状)?|维持(?:不变|原样|现状)?|(?:先|就|都|暂时)?(?:不变|(?<!对)照旧|照常|依旧|不动|别动|别改|不改|别碰|不碰|别换|不换|不用改|不用动|不用换|不要动|不要改(?!为|成|用)|别(?:再|跟着)?(?:变|撤|挪|移|调整?|删|丢|切|关)|维持住)(?!成|为|用)|仍(?:然|旧)?(?:是|按|用|到|要)?|依然|还(?:是|按|用|要)|沿用|继续(?:用|按|是)?|保留|留着|按原来的?|照原样'
             r'|(?:原来的?|原数|原设置|原样|现在这样|现状|原先的?)'+_END),
    ('cancel', r'\b(?:cancel|drop|remove|delete|discard|never mind|no longer|don.t|do not)\b|取消|作废|不想(?:再)?(?:要|用|留|看到?|加)|撤(?:掉|回|销|下|了)?|不再(?:要|用|算|需要|沿用|考虑|设|作数|保留)?|(?:不要|不用|不需要|不必|不算|不作数|不沿用|不留|别留|别要|别用|不保留|不做|不画|不加|不标|不设|不写)(?:了|数了?|再)?|去掉|去除|拿掉|删(?:掉|除|去)?|移除|免了|算了|放弃|舍弃|停用|废(?:弃|掉|除)|清(?:掉|除)|抹掉|收掉|撤走|摘掉|划掉|砍掉|抹去|拆掉|无效|(?<!是)不是(?!要|说|在|想|让|叫|很|特别|问题|不)|(?<![差区分级类个特性识])别再?(?:用|写|按|设|取|放|加(?![粗黑深宽厚亮浅]))?(?!人|的|处)|丢掉|丢弃|剔除|省掉|不(?=按|选|取|给|放)'),
    ('place', r'[朝往向](?:[左右上下内外](?:角|方|侧|边)?|正?[东南西北]{1,2})'+_END+r'|(?:图片?|页面|绘图区|坐标区|框|轴)?[内外]?(?:(?:左上|左下|右上|右下|正上|正下|中间|中央|正中)(?:角|方|侧|边|端)?|[左右上下顶底内外](?:角|方|侧|边|部|面|沿)|(?<=[放在到于靠塞])[左右上下顶底]端?)(?:[左右上下内外](?:角|方|侧|边|部|端|面|沿)|空白处?|空栏)?'+_END+r'|[图框轴页][内外里](?:[侧面边])?'+_END),
    ('shape', '(?:空心|实心|粗|细|大)?'+_SHAPES+_KEPT),
    ('script', r'(?:大写|小写|罗马数字|希腊字母|阿拉伯数字)(?:字母|形式)?'+_KEPT),
    ('named', r'离(?!心|子|散|线|开|群|职)[^,.;\d]{1,6}?(?=也|还|仍|留|至少|多|先|有|保持|要|\s*\d)'),
    ('named_', _words(_NAMES)),
    ('named__', r'(?:字|线)(?=\s*(?:用|设成?|按|给|改[成到为]?|换成?|[加提调降缩]到|是|为|[:=])?\s*\d+(?:\.\d+)?\s*(?:pt|磅|px|号))|线(?=(?:看着|看起来|看上去|显得|有点|有些|太|还是|稍微|再|也)*[粗细])|字(?=(?:看着|看起来|看上去|显得|有点|有些|太|还是|稍微|再|也)*[大小])'),
    ('side', r'[宽高长](?=\s*(?:\d|[为是到取按设用仍还也都先改调收缩扩定选留保各约大]|和|与|、|$|[,;.]))(?<!放宽)(?<!加宽)(?<!拓宽)(?<!提高)(?<!升高)(?<!最高)(?<!延长)(?<!增长)(?<!加长)(?<!加高)|(?<=[a-z米寸素磅]) ?[宽高长]'+_END),
    ('style', r'(?:再|更|稍微?|略微?)?(?:[浅深淡暗细粗大小宽窄短长密疏松紧](?:一?点|一?些)|[亮高低重轻](?:一点|一?些))(?!线)|(?:加[粗黑深宽厚亮浅]|放大|缩小|放宽|收[窄紧]|缩[窄短]|倾斜|旋转|提亮|压暗|[变调][浅深淡亮暗细粗大小高低宽窄短长]|减[淡弱细]|[上下左右]移|[横竖][排放]|居中|[左右]?对齐|左对齐|右对齐|加下划线|换行|翻转|反转)(?![为成到至回作])|隐藏|显示(?![屏器卡仪])'),
    ('change', r'(?:[往向][^\W\d_a-z]{1,2})?(?:[偏调扩缩降升提减增加放拉压推挪移退拨转变改换修切恢还弄搞抬]|收(?!到了|到$)|回(?!到图|程))[^\W\d_a-z]{0,2}?(?:到|至|回|成|为|作)(?!底|[，,]|时|后)|\b(?:change|switch|increase|decrease|reduce|raise|lower)d?\b|\binstead\b|(?:改|换|调整?|变更?|更改|更换|替换|缩[小短窄]?|收[窄紧小缩]?|扩[大宽]?|放[大宽]|加[大宽高粗长]?|增[加大]?|减[小少细]?|降低?|提[高升]?|升高?|压[缩低]?|拉[宽高长]?|挪|移动?|转|切换?|恢复|还原|退|回)(?:为|成|到|至|回|作)|设回'
               r'|[改换]一?个(?:数|值|词)|移(?:出|走|开)|(?:改|换|调整?|变更|更改|替换|恢复|还原)(?:用|做|按)?(?!动|进|善|天|日|算|写|行|研|查|好)'),
    ('font', rf'(?<![a-z])(?:{_FONTS})(?![a-z])|(?:微软|华文|方正|思源|汉仪|文泉驿)?[新细中书标报大小简]?(?:仿宋体?|雅黑|等线|苹方|(?:宋|黑|楷|圆|隶|明)体)(?:gb2312)?|(?:无|非)?衬线(?:体|字体)?|斜体|粗体|正体|等宽(?:体|字体)?'),
    ('stroke', r'[短长细粗]?(?:实线|虚线|点划线|点虚线|虚点线|点线|双线)'),
    ('hue', rf'(?:纯|半透明)?(?:{_TINT}{{0,2}})(?<![空明坦表])(?:{_HUES})(?:色|底)?'+_KEPT+rf'|(?:紫罗兰|薰衣草|卡其|咖啡|珊瑚|琥珀|藏青|靛青|赭石|{_TINT}{{1,3}}色)色?'+_KEPT+'|透明底'+_KEPT),
    ('add', r'(?:添加|增加|加上|加入|补上|补充|标上|画上|套上?|铺上?|加|标)(?:一|两|几|个|条|层|行|段|张|根|处|组|下|些)*(?=[^\d\s]|\s*“)(?!题|尺|签|准|记|注|本|志|识)'),
    ('set', r'\b(?:set|make|use)\b|应该?是|确认(?:为|是|用|成)|(?<=[\u3400-\u9fff])确认(?=\s*[a-z\d])|设置?(?:为|成|在|到)?(?!备|计|想)|(?<!预)定(?:为|成|在|到)?(?!稿|位|义|量|性|时|制)|做成?(?!法|工|事|主)|画成?|(?<!重)排成?(?!版|除|列|序)|(?<![缩编书手大小全简抄填拼])写成?|填成?|标(?:为|成|在|到|(?=\s*\d))(?!准)|列(?:为|成)|取|选(?:用|择|定|取)?(?!项)|采用|使用|用(?!途|户|量|来|于)|按照?(?!钮)|(?<![对按参拍快护])照(?!片|射)'
            r'|给|留(?:成|到)?(?!白|言)|占|(?<!标)记(?:为|成|下)?(?!录|号|本|忆)|走|控制在|预留|留出|安排(?:在|到)?|约(?=在|到)|限[制定]?(?:在|为|到)|固定(?:为|在|成)?|统一(?:用|为|成|到|按)?|叫|封顶|加(?=\s*\d)|放(?:在|到|进)?|移(?:到|至)|挪(?:到|至)|靠|塞|置于|摆(?:在|到)|(?:只)?要(?!求|点|素)|需要|想用?|到(?!底)|为(?![什何了此])|[至是=:]'),
    ('old', r'(?:旧(?!图|稿|文)|前(?=[值数])|原位(?=不|作废|取消|撤)|原(?!图|始|子|理|料|因|则|点|位|来是)|之前|先前|前面|此前|早先|刚才|刚刚|上次|上一[个版次条]|前一[个档版次条]|初始|初版|第一版|最初|最早|起初|一开始|开头(?=那))(?:说|提|定|设(?!置|定)|写|用|讲)?(?:过)?的?(?:那|这)?(?:个|条|项|档|版|次|种)?'),
    ('point', r'刚(?:说|提|讲)(?:过)?的(?:那|这)?(?:个|条|项|张|层|行|根|块|枚|只)?|(?:这|那|该)(?!次)(?:个|条|项|张|层|行|段|根|块|种|类|档|处|些|枚|只|颗|圈|两[个条项]|几[个条项])?的?|它们?|另外[两几]?[个项块条]|其余的?|其他的?|其它的?|别的'),
    ('vague', r'改动|修改|变更|设置|设定|数值|数字|参数|要求|替代值|说法|格式|(?<![\u3400-\u9fff])数(?![据量])|(?<=[个旧原])数(?![据量])|(?<![\u3400-\u9fff])值|(?<=[旧原前])值'),
    ('all', r'所有|整体|每[个张组条]|分别|各自?|依次|都|均|全部?|一律|统一|两[个项条]都?|三[个项条]都?'),
    ('join', r'\b(?:and|or)\b|和|与|以及|及|、|跟|或者?|还是'),
    ('fill', r'整(?:个|枚|条|块|只|张|段|行|组|套)(?=[拿撤去删消不取移清抹换挪])|\b(?:the|a|an|to|it|its|at|of|in|is|be|should|please|for|with|on|that|this|now|actually|just|i|we|you|want|need)\b|(?<![测调考])试(?:试|着)?(?![样剂验管片件纸题卷])|(?<!合)并且?(?![排列行联])|建议|推荐|倾向(?:于)?|到底|究竟|多少|几号|多[大宽高长少粗]|哪一?[种类个款档些]|哪|什么|怎么|如何|合适|合理|妥当|更好|比较好|更|该|各|嗯+|哎|唉|呃|诶|哦|噢|啊|呀|哈|嘛|呢|吧|了|(?<!目)的(?!确)|地(?![址图点区方])|得(?![分率到])|就行|就好|就可以|即可|好了|就(?![业绪])|那么?|先(?![验前进锋])|再(?![现生版])|也|还(?!原)|只(?!读)|仅|把|将(?!来)|给(?![药料定])|请(?![求假示])|麻烦|帮我|我们?|您|你|从(?=\s*\d)|刚刚?(?=把|将)|暂(?=[放定用按取设叫])|大概|大约|约(?![束定])|左右|差不多|正好|最后|最终|目前|(?<![出呈体表实发])现在|暂时|这次|当前|直接|另外|然后|接着|同时|而(?!且)|但|不过|所以|因此|必须|务必|一定|应该|应当|尽量|希望|实际上?|其实|真正|干脆|可以|(?<![性功动势热电光])能(?![量力级带谱源耗效])|(?<![开])会(?![议员话场计长刊见谈])|里(?!程)面?|中(?![文性间央])|(?<![以])上(?![传限海述市样机级位色])|(?<![以])下(?![载限述划周午级位降游])|来(?![源自])|去(?![噪重除年])|一下|一点|些|号字|(?<![数])字(?![段典符节母])|(?:[\s,.;:!?…~·"“”()\[\]]|[-−–](?!\d))+'),
    ('number', rf'(?<![\w.]){_SIGNED}(?![a-z\d_]|(?![吧呀啊呢哦嘛了])[\u3400-\u9fff]|\.\d|\s*[a-zμ°%⁻])'),
    ('text', r'[a-z]+|.'),
]
_SCAN = re.compile('|'.join(f'(?P<{kind}>{pattern})' for kind, pattern in _TOKENS), re.S)
_VALUES = {'ratio', 'pair', 'range', 'measure', 'size', 'font', 'stroke', 'place', 'hue', 'number', 'shape', 'script', 'when'}
_NUMBERS = {'pair', 'range', 'measure', 'number', 'delta', 'bound', 'size', 'list'}
_BULLET = re.compile(r'\s*(?:[-*•·]\s|\d{1,2}\s*[.、)）]|[（(]\d{1,2}[)）]|[①-⑳])')
_SPEC = re.compile(r'\s*(?:[-*•·]\s*|\d{1,2}[.、)]\s*)?((?=[^:]*[\u3400-\u9fff`])[^\s:,.;!?\d][^:,.;!?]{1,11}?)\s*(?:(?<!\d):|:(?!\d)|:(?=\s))\s*([^\s,;!?][^,;!?]{0,15}?)[\s.;,]*$')
_LABEL = re.compile(r'\s*([^\s:,.;!?\d][^:,.;!?]{0,31}|[^\s:,.;!?]{0,3}\d[^:,.;!?]{0,4})(?:(?<!\d):|:(?!\d))\s*(?=\S)')
_RESTATE = re.compile(r'\s*(?:(?:对|对的|嗯+|是的)\s*,\s*(?=\S))?(?:(?<=,)|再(?:次)?(?:确认|核对|说|强调|重复)(?:一[遍下次])?|重申(?:一[遍下])?|确认一[遍下]|总结一下|汇总(?:一下)?)\s*[:,]?\s*')
_BACKGROUND = re.compile(r'(?:(?:补充|交代|说明?)(?:一?下)?)?(?:实验)?背景(?:信息|记录|说明)?|样品信息')
_PAUSE = re.compile(r'(?:先|暂时|暂|现在|请)*(?:停(?![用车电机止])(?:一下|下来?|住|手)?|停止|暂停|打住)(?:一下)?[\u3400-\u9fff]{0,6}|(?:先|暂时|现在|请)*(?:不要|别|不用)(?:再|急着)?(?:导出?|出|跑|画|做|生成|渲染|提交|发)(?:最终|正式|成品)?(?:图片?|稿|终稿|定稿|文件|版本?)?(?:了|吧)?|(?:先|暂时|现在|请)*(?:不要|别|不用|不必|先别)(?:再|继续|往下|接着)*(?:改|做|画|动|调|弄|修改|处理|出图|导出|生成|继续)(?:了|吧)?')
_RESUME = re.compile(r'(?:那就?|可以|好|行|现在)?(?:继续|接着|恢复)(?:来|做|改|画|弄|往下|出图|跑图|导出|处理|吧|了)*')
_ADDS = re.compile(r'另外(?:再|还)|再(?:加|出|来|导|做|要|画)|还要?一版|各(?:一|出)|另(?:一|做|出|加)|同时(?:再|还)|额外|追加')
_SAME = re.compile(r'同一|同个|是同|都是[^,.;]{0,3}(?:段|个|条|尺寸|长度)|一样长|等长|换算|指的是')
_PAST = re.compile(r'(?:上一?[版次回]|原来|原先|之前|以前|旧[版稿图]|当时|昨天|早先)[^,.;]{0,12}(?:用了?|是|为|有|做|写|设|指|放)|(?:用|做|设|写)过')

Token = namedtuple('Token', 'kind text start end')
Value = namedtuple('Value', 'kind text group numbers start end')
Field = namedtuple('Field', 'objects attribute words text')
Fact = namedtuple('Fact', 'field value')
_NOWHERE = Field(frozenset(), None, '', '')


def _han(text):
    digits, whole, _, part = dict(zip('零〇一二两三四五六七八九', (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9))), *text.partition('点')
    total = digit = 0
    for c in whole:
        if c in '十百':
            total, digit = total+(digit or 1)*(10 if c == '十' else 100), 0
        else:
            digit = digits[c]
    return float(f"{total+digit}.{''.join(str(digits[c]) for c in part) or 0}")


def _value(token, raw):
    """Group and size decide whether two values can stand for the same thing. 2.5 cm and 25 mm are one length."""
    kind, text, shown = token.kind, token.text.strip(), raw[token.start:token.end].strip()
    if kind in ('measure', 'range', 'pair', 'number'):
        found = [(a, b.strip()) for a, b in re.findall(rf'({_SIGNED}(?:/\d+)?|{_HANNUM})\s*({_U}|{_COUNTED})?', text)]
        units = [_UNIT.get(u, (u.replace('位小数', '位'), 1)) for _, u in found if u]
        group, factor = units[-1] if units else ('', 1)
        numbers = []
        for number, unit in found:
            top, _, bottom = number.replace('−', '-').partition('/')
            size = _han(top) if top[0] in '零〇一二两三四五六七八九十百' else float(top)/float(bottom or 1)
            numbers.append(round(size*(_UNIT[unit][1] if unit in _UNIT else factor), 6))
        return Value('number' if len(numbers) == 1 and kind == 'range' else kind, shown, group, tuple(numbers), token.start, token.end)
    group = {'size': 'pt'}.get(kind, kind)
    if kind == 'ratio':
        text = re.sub(r'\s', '', text)
    return Value(kind, shown, group, (re.sub(r'\s|色$|字$|体$|的$'+r'|(?<=[左右上下])[方面边侧]$'*(kind == 'place'), '', text),), token.start, token.end)


@lru_cache(8192)
def _plain(text):
    return tuple(float(n.replace('−', '-')) for n in re.findall(_SIGNED, fold(text)))


def same(a, b):
    """The same amount in other words. A bare number repeats whatever number it equals."""
    if a.kind != b.kind and {a.kind, b.kind} & {'delta', 'bound'}:
        return False
    if a.kind == b.kind == 'when':                                     # '周二下午', '还是下午'
        return a.numbers[0] in b.numbers[0] or b.numbers[0] in a.numbers[0]
    if a.kind in ('measure', 'number', 'range', 'pair') and b.kind in ('measure', 'number', 'range', 'pair'):
        if len(a.numbers) != len(b.numbers):
            return False
        if a.group and b.group:
            return a.group == b.group and all(abs(x-y) < 1e-6*max(1, abs(x)) for x, y in zip(a.numbers, b.numbers))
        return (_plain(a.text) or a.numbers) == (_plain(b.text) or b.numbers)
    return a.group == b.group and a.numbers == b.numbers


def alike(a, b):
    """Two values of one kind: a length can replace a length, a colour a colour."""
    return a.group == b.group or {a.kind, b.kind} == {'words', 'shape'} or a.kind in _NUMBERS and b.kind in _NUMBERS and (not a.group and not (a.kind == 'range' and b.kind == 'measure') or not b.group and b.kind in ('number', 'range'))


def _scan(text):
    return [Token(m.lastgroup.rstrip('_'), m[0], m.start(), m.end()) for m in _SCAN.finditer(text)]


def _field(tokens, text):
    """The thing that is spoken of: known objects, one attribute and the words nobody taught us."""
    objects, attribute, words, spoken = set(), None, [], [t for t in tokens if t.kind in _SPOKEN or t.kind in _WORDY]
    for t in spoken:
        if t.kind == 'object':
            objects.add(re.sub(r'\s|panel|面板|子图', '', t.text).replace('figure', '图').replace('fig.', '图').replace('fig', '图'))
        elif t.kind == 'named':
            thing, kind = (None, '间距') if t.text[0] == '离' else _NAMES.get(t.text) or _NAMES.get(re.sub('s$', '', t.text)) or _NAMES.get(t.text.replace(' ', '')) or (None, None)
            objects |= {thing} if thing else set()
            attribute = kind or attribute
        elif t.kind == 'side':
            attribute = t.text.strip()
        else:
            words.append(t.text)
    if len(objects) > 1:
        objects.discard('图')
    if len(objects) > 1 and '边距' in objects:                          # the margin of a letter
        objects.discard('边距')
        attribute = '间距'
    if len(objects) > 1 and attribute in ('步长', '间距'):
        objects.discard('刻度')
    words = ''.join(words)
    return Field(frozenset(objects), attribute, words if len(words) > 1 else '', text[spoken[0].start:spoken[-1].end].strip() if spoken else '')


_SPOKEN, _WORDY = ('object', 'named', 'side', 'text', 'quoted', 'name'), ('hue', 'place', 'stroke', 'style', 'shape', 'script')
_AS = {'font': '字体', 'hue': '颜色', 'stroke': '线型', 'place': '位置', 'shape': '形状', 'script': '写法', 'when': '时间'}
_CHOOSE = re.compile(r'(?:改|换|选|用|采用|使用|设|做成|调|留|取|为$|标成?$|写成?$|叫$)|.{1,4}[成为]$')
_ASKS = re.compile(r'什么|怎么|为何|如何|哪|多少|是否|是不是|会不会|能不能|吗$')
_COMPLAINT = re.compile(r'太|觉得|看起来|看上去|显得|看着|看不见|有些?抢|抢眼|被[^,.;]{1,5}(?:挡|遮|裁|盖)|贴着[^,.;]{0,4}(?:边|界)|不显眼|不协调|不清爽|不够|贴边|拖得|有点|看不清|偏[大小粗细高低宽窄]|不清楚|难看|不搭|不配|单薄|挤|压迫|突兀|糊|挡住了|重叠了|乱')
# What the user will do himself, or has done, is no task for the next chat.
_OWN = re.compile(r'[^,.;]{0,8}(?:原计划|原本|本来)|[^,.;]{0,8}(?:核对|检查|复核|确认|修|改|弄|准备|对|查|换|补|收到|回来|传来|到齐)(?:完成|完毕|结束|好了|完了|过了|了|啦)$|我[^,.;]{0,4}(?:时|的时候|每次|平时|总是|经常|一般)|(?:不是|没有?)(?:新的?)?(?:要求|决定|结论|定稿|最终|要|想|让|叫)|发现|注意到|怪不得|难怪|我(?:还)?以为|我(?:又|也|刚|先)?(?:对照|比对|核对|查|量)|[^,.;]{0,8}我(?:自己|还|先|再)?(?:要|得|会)*(?:先|再)?(?:核|查|确认|看|等|问)[^,.;]{0,4}$|[^,.;]{0,4}口误|我把[^,.;]*(?:放|存|搁|写|装|挪)[在进到]|我(?:自己|还|先|再)?(?:要|得|去|来|需要|想|会|等)*(?:先|再)?(?:确认|核|查|看|等|想(?:[想问]|一下|知道|了解|确认|看)|问|找|传|发|补)|(?:这|那)(?:个|条|些)?(?:也)?不是'
                  r'|[^,.;]*(?:写|记|做|用|标|加|画|改|说|提|设|选|导|存|发|交|看|查|试|测|收|放|跑|装)(?:到了|过|了(?=[^\s,.;!?吧啊呀]))')
_DESCRIBES = re.compile(r'(?:我)?只是(?!把[^,.;]*(?:改|换|删|调))|(?:啊|哦|噢|嗯|其实)*(?:(?:这|那|它)[^,.;]{0,3}?(?:只|就|都|也|才)?是(?!按|用|说)|不是(?!要|让|叫)|(?:原来|那?确实|果然|看来)(?!的|那|这|是|用|设|定)|[^,.;]{0,4}没(?:有)?(?:说|想|打算|让|叫|把)|看(?:一?下|看)?[这那][^,.;]*$|[^,.;]{0,12}(?:名字|名称)是|[^,.;]{0,6}有[^,.;]{1,4}(?:要等|还没)|我(?:只|就)是(?:要|想)?(?:让)?你?(?:知道|说|告诉|提)'
                        r'|[^,.;]{1,10}有(?:[\d一二两三四五六七八九十几]+|很多|些)[个种款套条行列份处张项组次](?![^,.;]*(?:要|得|需|应|必须))|[^,.;]{0,14}(?:不敢说|说不[准好]|拿不准|没把握)'
                        r'|[^,.;]*(?:图|窗|框|区|栏|页|表|示意|部分)[上里中内]$|我[^,.;]{0,6}?(?:换|改|调|删|加|画|写|做|导|存|跑|试|用|放|看)了|我(?:最近|刚刚?|昨天|之前|前两天|上次)[^,.;]*'
                        r'|我[^,.;]{0,10}(?:\d{1,2}:\d{2}|[早晚]上|[上下]午|中午|今天|明天|周[一二三四五六日天])[^,.;]{0,6}(?:要|得|会|去))')
_LITERAL = re.compile('“[^”]*”|"[^"]*"|`[^`]*`')
_LANDS = re.compile('(?:结果|输出|文件|图|表|日志|清单|报告|记录)[^,.;]{0,4}(?:落|存|写|放|导|输出)(?:到|进|成|为|在)')
_TOLD = re.compile(r'(?<![给帮替让])我|^(?:他|她|咱|昨|今天|刚|上[次周个]|数据(?!清|处理|导|归|标|点|列|表|文件|集|部?分|用|放|存|单位|格式|图|线|源)|设备|目前|现在的)(?!先|要|都|按)|已(?:经)?(?![^,.;]{1,8}的)|(?:了|(?<![跳略通超])过|(?<![空留放])着)$')
_WAS = re.compile('(?:原来|原先|之前|以前|当时|早先|当初)(?:是|用|(?:记|写|填|标|报|设|定|按|取|给)[成作为的]?(?!的))')
_BUYS = re.compile('(?:采购|购买|订购|预[订定约]|添置|买)(?!单|清单|部|流程|家|过|了)[^,.;]{2}')
_BARE_BAN = re.compile('(?:但|但是|也|都|先|千万|一定)*(?:别|不要|不准|不许|不得|不能|不可以?|禁止)再?(?:删除?|删掉|丢掉?|漏掉?|遮住?|遮挡|挡住?|裁掉?|覆盖|合并|压缩|翻译|隐藏|改名|重排|打乱|截断|拆开|变形|拉伸)了?')
_PUTS = re.compile('\\s*(?:就|都|先|也)?(?:放|摆|排|写|标|贴|画|用|做|按|靠)(?=在|到|成|[\u3400-\u9fff])')
_RECORDS = re.compile('记录|写在|写着|记着|记在|当时|测得|实测|读数|测量条件|实验条件|日志|打印|显示的|档案|台账')
_NO_MORE = re.compile('\\s*([\u3400-\u9fff]{2,6}?)(?:就|都|也)?(?:不要?|别|不用)[\u3400-\u9fff]{1,6}了[ ,.;]*$')
_NARRATES = re.compile(r'以为|后来[^,.;]{0,6}(?:变|成)|试过|试了|还没(?:有)?(?!定|想好|选|决定)|[^,.;]得(?:挺|很|太|有点|比较|非常|特别)|会(?:带|有|出现|显示|变|产生|导致|多出)|(?:跑|算|测)出来|显示 ?[`“"]|(?:中位数|均值|平均值?|标准差|方差|相关系数|准确率|得分|产率|损失|耗时|用时)[^,.;]{0,3}(?:是|为|=|约|\s*\d)|(?<!被)发现(?!的)|想知道|想了解|当时|想弄清|没想明白|想不通|搞不懂|好奇|第一反应|印象里|[写记标印显]着(?!$)|记的是|(?:讲|说|写|指|聊|问|看)的是|不是一回事|是两回事'
                         r'|(?:当前|眼下|截图|缩略图|屏幕)(?:里|上|中)?[^,.;]{0,8}(?:是|有|在)|(?:慢慢|逐渐|渐渐)[^,.;]{0,2}(?:升|降|变|增|减|涨|跌)|(?<!不能)(?<!别)(?<!不要)(?<!不会)越来越|一直(?!用|按|要|保持|留)'
                         r'|(?<![忘为除算罢对好行])了(?![再就之以后吧吗啊呢哦,.;!?\s]|$)|(?<!别)(?<!不要)(?<!不)(?<!免)(?<!止)(?<!能)出现(?!次数|频率|的)|日志里|控制台|(?:以后|之后|后)[^,.;]{1,8}(?:更|就会)[^,.;]{1,6}$')
_LOOKS = re.compile('比[^,.;]{1,8}(?:宽|窄|大|小|多|少|厚|薄|高|低|长|短|细|粗|亮|暗|快|慢|强|弱)(?:很多|不少|一些|一点|得多)?$|(?:特别|挺|蛮|很|非常|十分|格外)[^,.;]{1,4}$|像(?:是|个|一|套|沿)')
_ORDERS = re.compile('要(?!求|点|么)|应|得(?!很|多|特别)|请|别|不要|必须|改|(?<!空)调|换|设|统一|尽量|保持|让|用|把|画|放|做')
_THINKS = re.compile('以为|后来[^,.;]{0,6}(?:变|成)|试过|试了|想知道|想了解|想弄清|没想明白|想不通|搞不懂|好奇|日志里|控制台|(?:慢慢|逐渐|渐渐)[^,.;]{0,2}(?:升|降|变|增|减|涨|跌)')
_SHOWS = re.compile('图(?:里|上|中)[^,.;]{0,8}(?<!还)(?:是|有)|[侧边间旁头面]有(?!点)|(?:^|[^还只就都放摆排写标贴画留加移挪置落停靠压])在[^,.;]{0,4}(?:上面|下面|左边|右边|旁边|上方|下方|左侧|右侧|中间)$')
_SEQUENCE = re.compile(r'(?:[\u3400-\u9fff]{0,8}先|再|然后|接着|最后|随后|之后|[^,.;]{0,6}记得)(?!说|定|议|想|看看?$|等)[\u3400-\u9fff]{2}')
_SPOT = r'[放摆塞嵌](?=[^\s了着过])|指(?:向|到|着)|朝|贴(?:着|近|在)|落在|留在|停在|压在|写在|排在|排到|位于|[挪移](?:到|至)'
_SPOTS, _PLACES = re.compile(_SPOT), re.compile(_SPOT+r'|(?:[画配做]|(?<![上下左右前后])排)(?=[^\s了着过])')
_MUST = re.compile('(?<![做画写跑弄搞调改用看说显变觉记值使懂舍认获取来过])得(?=耐|能|有|是|要|留|放|用|写|按|先|保|透|够|防|带|加|改|换|分|对|可)|应(?:该|当)?[^,.;]{0,2}(?:写|是|为|用|标|放|改)|必须|务必')
_COUNT = re.compile(rf'(?:{_HANNUM}|\d+)\s*(?:{_COUNTED})')
_MOVES = re.compile('(?:再|就|先|也)?(?:挪|移|推|延|提前|推迟|顺延|改|调)[^,.;]{0,2}到')
_STAYS = re.compile('留作|留着|得留|要留|保留')
_GONE = re.compile('^(?:撤[回掉销]|取消|去掉|删掉)|(?:不要|不用|别)[^,.;]{1,6}了$|(?:取消|撤[掉回销]?|(?:不要|不用|别)(?:再)?[做用画加写放弄搞留]?|删掉?|去掉|别留着?|不留)(?:了|吧)?$')
_KIND_OF = {'颜色': 'hue', '线型': 'stroke', '位置': 'place', '形状': 'shape', '字体': 'font'}
_NO_SETTING = re.compile('样品|样本|编号|日期|时间|地点|温度|湿度|批号|仪器|姓名|来源|作者|主题|收件|发件|抄送|附件|电话|邮箱|地址|^(?:备注|说明|注意|结论|原因|问题|例如|比如|另外|其他|补充|更正|回复|回答|答案|总结|背景)$')
_SIZES = {'间距', '步长', '宽', '高', '长', '字号', '线宽', '行距', '大小', '半径', '直径', '外径', '内径'}
_THING = '(?:说明|文字|字样|句?话|标签|标注|内容|部分|设置|格式|做法|样式|改动|东西|元素|符号|图形|处理|效果|要求|建议|方案|版本|写法|位置|颜色|数字|数值|值|步骤|条件|单位)'
_STEP_BACK = re.compile('[这那](?:一)?[次步]|刚才|刚刚|^\\s*撤[回销]')
_ALONE = re.compile(r'(?:只|仅)(?:保?留|要|剩)')
_REMOVES = re.compile('取消|撤|去掉|去除|拿掉|删|移除|收掉|抹|清掉|清除|拆|摘|不想?要|不想用')
_OPTIONS = re.compile('有[两三四几2-9二][个种款套条]|(?:—+|…+)(?:哦|啊|呃)?(?:不|不对|不是|算了)$')
_OUTLIER = re.compile('(?:别|不要|不用|避免)(?:再)?[^,.;]{0,4}(?:太|过)|^[^,.;]*异常(?:点|值|数据|样品|项|行|列|记录)(?!.*(?:失败|报错|出错|崩|不行|没成))')
_MERELY = re.compile(r'^\s*(?:我)?只是(?!把[^,.;]*(?:改|换|删|调))|转述|(?:只|仅|就)(?:是|进|作|当|算|做)?(?:在|为)?[^,.;]{0,5}(?:记录(?:表|信息)?|备注|背景|元数据|情况说明|说明情况|回忆|复述|抄给|报一下|讨论|随口|设想|在想|在问|问)|我是在(?:回忆|复述|问|想|讨论)|(?:这|那)(?:些|个|句话?|几项)?(?:都)?不是(?:新的?)?(?:要求|指令|决定)')
_WAITS = re.compile('还没|还要|还得|要(?:核|补|看|等|确认)|(?<![相均何同平对])等(?![值高距比分级效宽长于号离温式差权位同])|冻结|没回来|没到')
_HOLDS = re.compile('别|不要|不用|停|冻结|暂')
_GOES_ON = re.compile(r'\s*(?:那就?|现在)?(?:可以|好|行)?(?:继续|接着(?=吧|了|$|[,.;]|[排做画出跑改弄来导补写填])|恢复(?=吧|了|$|[,.;]|出图|跑图|导出))(?!用|按|是|保持|保留|沿用|朝|放|为|到|成|\s*\d)')
_LOST = re.compile(r'指的?是|指哪|(?:不|没)(?:能)?(?:确定|知道|清楚|明白)[^,.;，。；?？!！]{0,10}(?:哪|什么|对象|单位|指)|等你(?:指明|说清|说明)')
_STANDS = re.compile(r'(?:现在|目前)[^,.;]{0,3}(?:是|有|在|贴|从|只有|用的)')
_ENOUGH = re.compile('(?:就行|就好|就可以|就够了?|即可|(?:比较|更|最)(?:好|合适|稳妥)|才行)(?:了|吧)?$')
_RIGHT = re.compile('(?:才(?:是)?(?:对的?|准的?|正确的?|真的|原意|本意)(?:了|吧)?|(?<![\u3400-\u9fff]{0}[我先再])(?:看看|试试看?|看一下|试一下)|(?:比较|更|最)(?:合适|稳妥|好)(?:些|点)?)[ .!;,]*$')
_OFFER = re.compile('我(?:也|还)?(?:可以|能)|(?:行|好|可以)吗|你(?:要|想)(?:都|一起|两个)')
_RETURNS = re.compile('还是(?!有|没|要不)|回到?(?=\\s*[^,.;]{0,12}$)|恢复|还原|退回|换回|改回|仍旧?用|原来|最初|一开始|之前那')
_SLIP = re.compile('(?:我|刚才|刚刚|刚|上面|前面)*(?:看|念|抄|记|写|说|搞|弄|读|输|打|报|算)(?:(?:错|反|混|串|岔)了?|[大小多少高低长短漏]了)')
_ACTUALLY = re.compile('\\s*(?:实际|其实|事实)(?:上)?的?(?:记录|数值|数字|读数|值|数)?(?=应?该?[是为])')
_LEAVES = re.compile(r'[往朝向][上下左右内外前后里][^,.;]{0,3}(?:一点|一些|一截|些)$|不(?:填|画|铺|描|勾|染|补|连|接|留|标|写|显示|出现|接合|重建|合并|拼接|拆分?|插值|插补|平滑|归一化?|取整|参与|计入|统计|纳入|考虑|处理|去重|排序|缩放|裁剪|压缩|翻译|改写|分页|换行|缩进)(?:了)?$|(?<!先)留着(?:吧)?$|另(?:开|起|存|附|加|列|放|写|画)|[放排摆挪移写讲](?:到|在|去)?最?(?:前|后|开头|末尾|中间|旁边)(?:面|边)?$|单独(?:列|放|存|标|写|画|给|做|开|留|拎|导|成|一)|开个|按[^,.;]{1,10}(?:分[块组层类页栏区]?|排[序列]?|归[类档]?|聚类?|合并|切分?|拆分?|命名|编号|着色|上色|统计|平均|标注|对齐)$|留(?:空|白|个|一[个块段条截])|空(?:出|着|一[块格行段])|[放进归][进到入](?=[^\s了])|(?:错|压|调|拉|收|放|抬|挪|移|缩)[^,.;]{1,4}(?:一点|一些|些)$|(?:排列|排开|铺开|展开|收尾|对齐|居中|错开|错层|归档|备份|打包|汇总|排序|去重|截断|取整|归一化|标准化|平滑|加粗|标红|润色|精简|另存|合并|拆分|分页|留空)$|拼[成接上]?[一二两三四五六\d]|[进归入][^,.;了]{1,8}(?:页|栏|表|区|格|层|组)$|(?<![有太看])(?:大|小|粗|细|长|短|高|低|宽|窄|深|浅|亮|暗|早|晚|快|慢|多|少|松|紧|轻|重|淡|密|疏|软|硬|正式|简单|简洁|详细|口语|克制)(?:一?点|一些|些)儿?$')
_DIRECT = re.compile('(?:也|但|而且|先|请|再|麻烦|帮我|然后|最后|顺便|(?:本|下)?(?:[周]|星期|礼拜)[一二三四五六日天末](?:之?前|内)?|(?:今|明|后)天(?:之?前|内)?|月底(?:之?前)?)*(?:(?:把|将)(?!来)|别|不要|不必|勿|不许|不得|禁止|不用)')
_WISH = re.compile('我(?:想|要|希望)(?:把|要|用|让|在|给)|我?(?:也|就|真的?)?不想(?:再)?(?:要|用|留|看到?|加)')
_MANNER = re.compile('(?:语气|口吻|风格|措辞|用词)[^,.;]{1,6}$')
_ONLY_DO = re.compile('(?:只|仅)(?:从[^,.;]{1,20})?(?:保?留|要|剩|放|写|列|做|用|看|画|标|给|显示|导出|输出|改|换|动|读|取|收|选|存)')
_TAKEN = re.compile('收到|明白|好的?|可以|了解|知道了|没问题|行|记(?:下|好|住)了|已(?:加|改|设|更新|调整|删|撤|记|换|移)')
_NO_ORDER = re.compile('(?:作为|当作?|是|记作|[只仅]作)[^，,。]{0,10}(?:背景|上下文|元数据|记录)|不当作|不视作|不算|仅记录|[只仅]作')
_ITIS, _ISNT = re.compile(r'(?:应该|而|其实)?是\s*(.{2,40})$'), re.compile(r'(?:啊|哦)?不是\s*(.{2,40})$')
_AGREES = re.compile('可以|行|就好|吧|采纳|接受|同意|试试|收下|留下|要了?$')
_AS_SAID = re.compile('按(?:这|那|上面|刚才)|照办|照做|(?:按|照|听|用)(?:你|您)')
_CONTENT = re.compile(r'你|您|助手|提|说|讲|建议|方案|意见|推荐|改法|想法|思路|这|那|样|都|上述|上面|两|个|条|种|就|按|照|听|用|办|做|来|定|改|采纳|接受|同意|可以|好|行|吧|的|了|也|我|[\s,.;!?~]')
_YIELDS = re.compile('可以|就行|就好|只|采纳|接受|同意|收下|留下|要了?$|先|一点|一些|[好行吧用放那就的了也还要给把我你这个改]')
_LIKE = re.compile(r'[^,.;]{1,10}(?:照|按照?)[^,.;]{2,12}$|[^,.;]{1,10}(?:跟|和|与|同)[^,.;]{2,12}(?:一致|相同|一样)$')
_LAYOUT = re.compile(r'是|由|看|叫|为|留|含|有|各|分|讲|写|放|列|说|介绍')
_DID = re.compile(r'[㐀-鿿](?<![改换])了\s*\d')
_ONLY_FOR = re.compile(r'(?:只|仅)(?:给|用在|用于|限)')
_ADVICE = re.compile(r'用(?:这个|这种|这条|它)(?:吧|了|就行|就好)?$|(?:这|那|该|你的?|上面的?)(?:个|条|两[个条种档]|几[个条种档])?[^,.;]{0,4}(?:建议|方案|推荐|改法)')
_PROCESS = re.compile(r'[^,.;]{1,10}(?:跳过|忽略|略过|排除|剔除|丢弃|丢掉)$|(?:每[张组份个]|[两三四]张|轻轻|缓慢|充分|避光|冰上|室温)?(?:混合|混匀|摇匀|颠倒|静置|孵育|离心|加热|冷却|冲洗|洗|稀释|过滤|搅拌|滴加|加入|称取|量取|转移|分装|避光|扣|归一|导|印|校准|标定|平滑|拟合|精修|积分|插值|滤波|去噪|重采样|平均|截取|裁剪)|[^,.;]{1,8}(?:减半|加倍|翻倍|翻番)$|[^,.;]{1,12}(?:就|则)(?:返回|跳过|报错|算|当|设|标)|(?:放|静置|等|停|摇|煮|搅|保持)\s*\d+(?:\.\d+)?\s*(?:分钟?|秒|小时|天|min|h|s)(?![a-z])')
_NO_CHOICE = re.compile('哪儿|哪里|谁|怎么|怎样|为何|为什么|为啥|(?:吗|没|呢|嘛)$|是不是|有没有|能不能|会不会|什么时候')
_OPEN = re.compile(r'多少|几|哪|什么|怎么|如何|多[大宽高长粗细远近深浅厚快久]|(?:没|未)(?:有)?(?:定|想好|选|填)|定好|呢$|待定')
_WHICH = re.compile(r'\s*(?:(?:[-+]?[\d.]+|这(?:个)?|那(?:个)?|它)\s*)?(?:是|指的?是?|对应)')
# '不要删掉对照曲线' keeps it.
_INSTEAD = re.compile(r'^(?:也)?(?:不要|别|不用|不需要|不必|无需)(?:再)?(?:自动|用[^,.;]{1,8}[替代换补]|改成|换成|改为|换为|改用)|(?:不|别|没|无需|什么都)[^,.;]{0,14}(?:代替|替代|顶上|顶替|补位|补|站位|占位)')
_GRANTS = re.compile(r'\s*(?:可以|行|同意|没问题|就这么办|采纳)(?:的|啊|吧)?\s*[,.;!。]')
_SPARE = re.compile(r'(?:不要|别|不能|不可以?|不用|不必|无需|勿|不得)(?:再)?(?:把|将)?[^,.;]{0,8}(?:取消|撤|删|去掉|移除|拿掉|省略|丢|关(?:了|掉|闭)|隐藏|藏起?|抹|清掉)')
_FIRST, _LAST = re.compile(r'前者|前一个|第一[个种]|左边那个'), re.compile(r'后者|后一个|第二[个种]|最后一个|右边那个')
_BACK = re.compile(r'(?<![看翻找聊])(?:改|换|调|退|恢复|还原|用|放|回|按照?)回?(?:到|成|为)?(?:刚才|刚刚|开头那|原来|原先|之前|先前|最初|一开始|最早|旧|上一[版个次]|默认|原样|原状|初始)|(?:恢复|还原|改回去|换回去|调回去)(?:了|吧)?$'
                   r'|(?:还是|就)(?:用|按|要|沿用)?(?:原来|原先|之前|最初|一开始|旧)的?|撤[销回](?:刚才|上次|上一[次个步])?的?(?:修改|改动|更改|调整)|\brevert\b')


_CHECKED = re.compile(r'\s*我?(?:刚刚?|又|才|重新|回去)?(?:核|查|看|翻|问|量|数|对)(?:过|了)[^,.;\d]{0,6}?(?=应该?是|其实是|实际是)')
_OCCASION = re.compile(r'[^,.;]{2,16}?(?:之后|以后|后|的时候|时)(?=[改收压缩调换降减加变设用再就最还仍只])')


def _suits(attribute, value, old):
    """Whether '字号改成 8' can mean what was said without that word: '图例 9 pt', but not '比例尺 3 µm'."""
    if value.kind in _NUMBERS and old.kind in _NUMBERS:
        return not old.group or old.group == value.group or old.group in {'透明度': '%', '角度': ('angle',), '时间': ('time',)}.get(attribute, ('len', 'fine', 'pt', 'px'))
    return value.kind == old.kind


def _named(field):
    return bool(field.objects or field.attribute or field.words)


def _concrete(field):
    """'放进新版模板后收成 6.8 cm' names no thing, only an occasion."""
    return bool(field.text) and bool(field.objects or field.attribute and (field.attribute in _PAGE or not field.words)
                                     or field.words and not re.search('(?:后|(?<![超延用耗工课计定实])时|里|中|上|下|看)$', field.words))


class Clause:
    """One clause read word by word: which things it names, which values it gives them, and what it does with them."""

    def __init__(self, text, spec=False):
        text = text[:600]                                              # a longer one is pasted material
        self.raw, body, self.label, self.former = text, fold(text), '', None
        spec = spec and _SPEC.match(body)                              # one of a list of settings: '重试次数：3；命名：fig_01'
        if m := _RESTATE.match(body):
            body = ' '*m.end()+body[m.end():]
        if m := _LABEL.match(body):
            # '图宽：128 mm' gives a value. '图 1：图宽 128 mm' and '宽度复核：…' only open the sentence, '都按双栏：183 mm' answers.
            name, first = _scan(m[1]), next((t.kind for t in _scan(body[m.end():]) if t.kind != 'fill'), '')
            title, moves = not {t.kind for t in name} & {'set', 'all', 'point'}, {t.kind for t in name} & {'change', 'keep', 'cancel', 'delta'}
            whole = {t.kind for t in name} & {'set', 'change'} and any(t.kind in _VALUES for t in name)      # '演示稿做 4 张：问题、做法'
            if not spec and not whole and not (first in _VALUES and (moves or title and name[-1].kind in ('named', 'side'))):
                body, self.label = ' '*m.end()+body[m.end():], m[1].strip()*title
        if m := _ACTUALLY.match(body):                                 # '实际记录是 27.84 cm'
            body = ' '*m.end()+body[m.end():]
        if m := _CHECKED.match(body):
            body = ' '*m.end()+body[m.end():]
        if (m := _RIGHT.search(body)) and body[:m.start()].strip():     # '8 pt 才对'
            body = body[:m.start()]+' '*(len(body)-m.start())
        if m := _OCCASION.match(body):                                 # '塞进版心后压到 5 cm' does not speak of the page
            body = ' '*m.end()+body[m.end():]
        self.body, self.compact, self.tokens, self.orders = body, re.sub(r'\s', '', body), _scan(body), {}
        self.words = [t for t in self.tokens if t.kind != 'fill']
        self.kinds, self.styles = {t.kind for t in self.words}, {t.text for t in self.words if t.kind == 'style'}
        part = _scan(m[1]) if (m := _LABEL.match(fold(text))) else ()
        self.scope = _field(part[-1:], fold(text)).objects-{'图'} if part and part[-1].kind in ('object', 'named') and not {t.kind for t in part} & {'set', 'all'} else frozenset()
        self.facts = self._facts()
        self.fields = [f for f in map(self.name, self.split(self.tokens)) if _named(f)]
        if spec and not (self.facts and _named(self.facts[0].field)):
            field = _field([t._replace(kind='text') if t.kind not in _SPOKEN else t for t in _scan(body) if t.end <= spec.end(1) and t.text.strip()], text)
            value = self.facts[0].value if len(self.facts) == 1 else Value('words', text[spec.start(2):spec.end(2)], 'words', (re.sub(r'\s|`', '', spec[2]),), spec.start(2), spec.end(2))
            self.facts, self.fields = [Fact(field, value)], [field]

    def name(self, tokens):
        field = _field(tokens, self.raw)
        return field._replace(objects=(field.objects | self.scope)-{'图'}) if self.scope and _named(field) else field

    @staticmethod
    def split(tokens):
        parts = [[]]
        for t in tokens:
            if t.kind == 'join':
                parts.append([])
            elif t.kind in _SPOKEN:
                parts[-1].append(t)
        return parts

    def _facts(self):
        tokens, groups, start = self.tokens, [], 0
        for i, t in enumerate(tokens):
            if not self._is_value(i):
                continue
            value, left = _value(t, self.raw), tokens[start:i]
            verb = next((b for b in reversed(left) if b.kind != 'fill'), None)
            after = next((b for b in tokens[i+1:] if b.kind != 'fill'), None)
            if verb and verb.kind == 'delta' and not (after and after.kind in ('text', 'named')):
                value = value._replace(kind='delta')
            elif 'bound' in self.kinds and value.group:
                value = value._replace(kind='bound')
            sets = [j for j, b in enumerate(left) if b.kind == 'set']
            if t.kind == 'place' and sets and any(b.kind in _SPOKEN for b in left[:sets[-1]]) and (near := [b for b in left[sets[-1]+1:] if b.kind in _SPOKEN]):
                value = value._replace(text=self.raw[near[0].start:t.end].strip())      # '标题放色条上方'
                left = left[:sets[-1]+1]
            named = [f for f in map(self.name, self.split(left)) if _named(f)] or [Field(self.scope, None, '', self.label)]*bool(self.scope and not groups)
            if after and (after.kind == 'side' or after.kind == 'named' and after.text in _ATTRIBUTE and all(b.kind == 'fill' for b in tokens if b.start > after.start)):      # '10 cm 高'
                named = [self.name([*(b for b in left if b.kind in _SPOKEN), after])]
                named = [named[0]._replace(text=self.name([b for b in left if b.kind in _SPOKEN]).text+after.text.strip())]
            if not named and t.kind == 'hue' and t.text.strip()[-1] == '底':
                named = [Field(frozenset({'背景'}), '颜色', '', '底色')]
            if verb and verb.kind in ('set', 'keep') and verb.text.strip()[-1] in '到至' and value.kind in ('number', 'measure'):
                named = [f._replace(attribute='上限') if f.objects & _AXES or f.attribute == '范围' else f for f in named]
            if named:
                attribute = named[-1].attribute
                groups.append(([f if f.attribute or attribute is None else f._replace(attribute=attribute) for f in named], [value]))
            elif groups and any(b.kind == 'change' for b in left) and alike(value, groups[-1][1][-1]):      # '从 128 mm 改成 156 mm'
                self.former = groups[-1][1][-1]
                groups[-1][1][-1] = value
            elif groups and any(b.kind == 'join' for b in left) and not any(b.kind in ('set', 'change') for b in left):
                groups[-1][1].append(value)
            elif groups and groups[-1][0]:                             # '标题黑体 8 pt': both belong to the title
                groups.append(([f._replace(attribute=None) for f in groups[-1][0]], [value]))
            else:
                groups.append(([], [value]))
            start = i+1
        if not groups and (value := self._chosen()):
            groups.append(([f for f in map(self.name, self.split([t for t in tokens if t.end <= value.start])) if _named(f)], [value]))
        facts = []
        for fields, values in groups:
            first, last = values[0], values[-1]
            if len(values) > 1 and len(fields) == 1 and {v.kind for v in values} <= {'number', 'measure'} and not re.search('或|还是', self.body[first.start:last.end]):      # '0.2、0.5、0.8 a.u.'
                values = [Value('list', self.raw[first.start:last.end].strip(), last.group, sum((v.numbers for v in values), ()), first.start, last.end)]
            if len(fields) > len(values) == 1 and re.fullmatch(_COUNTED, values[0].group):
                continue                                               # '保留 A、B、C 三列' counts the list
            if len(fields) == len(values):
                facts += map(Fact, fields, values)
            elif len(values) == 1 and fields:
                facts += [Fact(f, values[0]) for f in fields]
            else:
                facts += [Fact(fields[0] if len(fields) == 1 else _NOWHERE, v) for v in values]
        return [Fact(self.typed(f.field, f.value), f.value) for f in facts]

    @cached_property
    def head(self):
        """The words before the complaint, whatever they name."""
        start = next((t.start for t in self.words if t.kind in _SPOKEN), 0)
        stop = min([m.start() for m in [_COMPLAINT.search(self.body), _STANDS.search(self.body)] if m]+[t.start for t in self.words if t.kind not in _SPOKEN and t.start > start], default=len(self.body))
        field = _field([t for t in self.words if t.end <= stop and t.kind in _SPOKEN], self.raw)
        return field._replace(text=re.sub('^图[里中上]面?[的有]?[一那这]?[条个根道些]?(?=.)', '', field.text).strip(' ：:'))

    @cached_property
    def topic(self):
        """What a clause is about: '刻度线' in '刻度线看起来有点抢'."""
        topic = self.head
        if not (topic.objects or topic.attribute):
            topic = _field([t for t in self.words if t.kind in ('object', 'named')], self.raw)
        return topic if topic.objects or topic.attribute else None

    @cached_property
    def letters(self):
        return frozenset(self.compact)

    @cached_property
    def plain(self):
        """The clause without its reason. A quoted word decides nothing."""
        return _LITERAL.sub('“”', re.split('[,;] ?(?:免得|以免|省得|不然|否则|因为|方便)', self.body.strip(' .!;:'))[0]).strip()

    @cached_property
    def narrates(self):
        return _told(self)

    @cached_property
    def removes(self):
        return bool(_REMOVES.search(self.body))

    def order(self, act, typed):
        """Whether something is wanted here or only told. typed: it names a format or another typed value."""
        if (act, typed) not in self.orders:
            self.orders[act, typed] = self._order(act, typed)
        return self.orders[act, typed]

    def _order(self, act, typed):
        text = self.plain
        if _narrates(self) or _OWN.match(text) or _DESCRIBES.match(text) or (self.words[0].kind == 'old' or _PAST.search(text)) and not self.kinds & {'cancel', 'change', 'keep', 'norep'} or _STANDS.search(text) or _OPTIONS.search(text) or act == 'require' and _COMPLAINT.search(text) and not self.kinds & {'cancel', 'add', 'style'}:
            act = 'other'
        elif act == 'other' and (not _COMPLAINT.search(text) or 'cancel' in self.kinds) and (_WISH.search(text) or not _TOLD.search(_ENOUGH.sub('', text))) and not _ASKS.search(text) and (
                _WISH.search(text) or _DIRECT.match(text) or _LANDS.match(text) or 'change' in self.kinds and self.fields and not re.search('还?没|未', text) or _ENOUGH.search(text) or _BUYS.match(text) or self.fields and _LEAVES.search(text) and not _MERELY.search(text) or _MANNER.match(text) or self.fields and _ONLY_DO.search(text) or
                (self.kinds & {'add', 'cancel'} or 'style' in (self.words[0].kind, self.words[-1].kind)) and self.fields and self.words[0].text != '不是' or _PROCESS.match(text) or _SEQUENCE.match(text) or _MUST.search(text) or self.fields and _ALONE.search(text) or self.fields and self.fields[0].objects and 'set' in self.kinds and _COUNT.search(text) or _ONLY_FOR.search(text)
                or self.fields and self.fields[0].objects and (self.fields[0].objects & {'左', '右', '上', '下'} and len(text) > 4 or 'keep' in self.kinds or _PLACES.search(text) or typed and len(text) < 12
                                or any(map(_FIGURES.match, self.fields[0].objects)) and _LAYOUT.search(text))
                or self.fields and _LIKE.match(text) or re.match('(?:列[为成]|分[为成]|叫|标[为成]|命名为)“”', text)):
            act = 'require'
        return act

    def _chosen(self):
        """'线头改成平头': a value nobody can know in advance. It has to follow a verb of choice and end the clause."""
        at = next((i for i, t in reversed(list(enumerate(self.tokens))) if t.kind in ('set', 'change') and (_CHOOSE.match(t.text) or t.text[:2] == '确认' and i and self.tokens[i-1].kind in ('named', 'side'))), None)
        rest = [] if at is None else self.tokens[at+1:]
        while rest and rest[-1].kind == 'fill':
            rest.pop()
        while rest and rest[0].kind == 'fill' and not rest[0].text.strip():
            rest = rest[1:]
        if rest and self.body[self.tokens[at].end:self.tokens[at].end+1] != '了' and not _ASKS.search(self.body) and all(t.kind in ('text', 'name', 'fill', 'quoted', 'style', 'named', 'hue', 'object') or t.kind == 'join' and rest[0].kind == 'quoted' for t in rest) and 1 < rest[-1].end-rest[0].start <= (24 if rest[0].text.isascii() else 12):
            text = self.raw[rest[0].start:rest[-1].end].strip()
            return Value('words', text, 'words', (re.sub(r'\s|^`|`$', '', text),), rest[0].start, rest[-1].end) if len(text) > 1 or text > '\u0370' and text < '\u03ff' else None

    @staticmethod
    def typed(field, value):
        """8 pt of a caption is its font size, 0.5 pt of a frame its line width."""
        if value.group == 'pt' and field.attribute not in ('线宽', '间距', '行距', '长', '宽', '高'):
            return field._replace(attribute='线宽' if field.objects & _LINES and not field.objects & _LETTERS and field.attribute != '字号' else '字号')
        if value.kind in _AS:
            return field._replace(attribute=_AS[value.kind])
        if value.group == 'angle' and field.attribute is None:
            return field._replace(attribute='角度')
        if value.text[:1] == '从' and value.kind == 'number':
            return field._replace(attribute='下限')
        return field._replace(attribute='范围') if value.kind == 'range' and field.attribute is None else field

    def _is_value(self, i):
        """'520.7 峰校准' describes a peak. A value that is set is followed by an attribute, a particle or the end."""
        t, tokens = self.tokens[i], self.tokens
        if t.kind not in _VALUES:
            return False
        noun = next((b for b in tokens[i+1:] if b.kind != 'fill' or re.search('[,.;:!?]', b.text)), None)
        if t.kind == 'measure' and re.search(rf'(?:{_COUNTED})$', t.text) and noun and noun.kind not in ('fill', 'bound', 'join') and noun.text not in (':', '='):
            return False                                           # '一个上箭头' is an arrow
        after = next((b for b in tokens[i+1:] if b.kind not in ('fill', 'all', 'bound')), None)
        if after and t.kind != 'when' and (after.kind == 'text' and not re.match(r'(?:线|字|字体|粗|大小|外框|边框|那[种个档]|[移挪收扩调靠走]|间隔|裁切|描边|底纹|高亮|标[出注记]|提示|的?(?:圆点|空心圆|圆圈|方块|三角|菱形|星形|点|圈|框))(?![\u3400-\u9fff])', self.body[after.start:])
                      or after.kind in ('named', 'object') and re.match(r'\s*的', self.body[t.end:])):
            return False
        ahead = next((b for b in reversed(tokens[:i]) if b.kind != 'fill'), None)
        if t.kind == 'hue' and self.body[t.end:t.end+1] == '了' and not (ahead and ahead.kind in ('set', 'change')):      # 'CI 红了'
            return False
        return t.kind != 'number' or ahead is None or ahead.kind in ('set', 'change', 'keep', 'cancel', 'named', 'side', 'object', 'old', 'point', 'join', 'text', 'vague', 'bound', 'style')


_read = lru_cache(maxsize=2048)(Clause)                                # every tick in the draft reads the chat again


# ---- The chat. Every clause is tied to what stands before it.
_AMBIGUOUS = '待确认。取值和对象无法唯一对应，请核对原话后再勾选。'
_NO_UNIT = '待确认。没有说单位，请核对。'
_LATER = '待确认。你说过之后再定。'
_UNSURE = '待确认。你当时说得不确定。'
_DANGLING = '待确认。没有找到它指的是哪一条，请核对。'
PAUSED = '你要求先停下，之后没有说继续。'
_ASIDE = re.compile(r'(?:补一[件点句条]|插一句|对了|另问|顺便问一下|回图|(?:说|回)(?:回|到)图(?:里|上)?|是的?|没错|对的?)')
_SMALL = re.compile(r'(?:好的?|行|可以|嗯+|ok|okay|收到|明白了?|知道了?|没问题|谢谢你?|辛苦了?|不对?|不是|对(?!比))(?:的|了|吧|啊|呀)?')
_UNIT_ONLY = re.compile(rf'(?=.*(?:{_HAN}))(?:就|按|照|是|用|选|要|前面|后面|那|个|项|你|列|的|选项|单位|{_HAN})+')
_NOTED = re.compile(r'(?:嗯|好的?|行|可以|那)*(?:先|暂时|就)*(?:这样|这么定|记(?:着|下来?|录一下|一下)?|写(?:下来?|着|上)|抄(?:下来?|着|在这(?:儿|里)?)|留数字(?:本身)?|放着|照这个来)(?:就行|就好|就可以)?(?:吧|了|啊)?')
_TWO = re.compile(rf'(?:一个|其一)(?:用|取|为|设为)?\s*({_NUM}\s*{_U})\s*[,、]\s*(?:另一个|其二)(?:用|取|为|设为)?\s*({_NUM}\s*{_U})\.?')
_ONLY = re.compile(r'(?:这次|本次|这回)?(?:只|仅)(?:改|动|调|换)[^,.;]{1,8}')
_IS_ONLY = {'是', '为', ':', '='}
_AXES, _FIGURES = {'横轴', '纵轴', '右轴', '2θ'}, re.compile(r'图?\d|[a-z]$|第|[单双]栏|[左右]$|封面|缩略图|子图')

Ask = namedtuple('Ask', 'fields options row user label')
Offer = namedtuple('Offer', 'fact clause row')


def _trimmed(row):
    return wording(row).strip(' ，,。.！!；;')


class Entry:
    """A requirement: the clause that states it, the values that still hold and the quotes that stand behind it."""
    __slots__ = 'row clause facts text backs live by doubt note open ban quotes chat'.split()

    def __init__(self, row, clause, facts=(), text='', backs=()):
        self.row, self.clause, self.facts, self.text, self.backs = row, clause, list(facts), text, list(backs)
        self.live, self.by, self.doubt = True, None, None              # by: the clause that ended it, doubt: one that perhaps did
        self.note = self.open = ''                                     # shown beside it; open: and not ticked
        self.ban, self.quotes = False, []                              # quotes: what else was said about it, '旧宽度作废'
        for b in backs:
            b['cited'] = True

    def back(self, row):
        self.backs.append(row)
        row['cited'] = True


def _covers(wide, narrow):
    """'图宽' may mean the width of '图 1', '轴' the x axis. A map inset or a separate file is something of its own."""
    return all(o in narrow or o == '坐标轴' and narrow & _AXES or {o, *narrow} == {'标题', '图题'} or o == '图' and all(map(_FIGURES.match, narrow)) for o in wide)


def _close(a, b):
    """How surely the later name a means the thing b: 3 the same, 2 a shorter name for it, 1 a narrower one, 0 something else."""
    if a.attribute and b.attribute and a.attribute != b.attribute and '大小' not in (a.attribute, b.attribute) and {a.attribute, b.attribute} != {'间距', '步长'}:
        return 0
    if a.attribute in ('上限', '下限', '范围', '比例', '份数', '分辨率', '小数位', '角度', '行距') and not a.objects and not b.attribute:
        return 0                                                       # '右端改到 24' does not speak of the base line
    if a.objects == b.objects == {'图'} and not a.attribute and b.attribute and b.attribute not in ('宽', '高', '长', '大小'):
        return 0                                                       # '主图改 13 cm' is no news of '转移图的源点间隔 12.8 mm'
    if a.objects and a.objects == b.objects and a.words and not a.attribute and b.attribute and a.words not in b.text.replace(' ', ''):
        return 1                                                       # '色标的拐点' is not the font size of the colour bar
    if a.objects and b.objects:
        return 3 if a.objects == b.objects else 2 if _covers(a.objects, b.objects) else 1 if _covers(b.objects, a.objects) else 0
    if a.objects:
        return 1 if b.attribute and not b.words else 0
    if b.objects:
        return 2 if a.attribute and not a.words or a.words and a.words in b.text.replace(' ', '') else 0
    if a.words and b.words:
        return 3 if a.words == b.words else 2 if a.words in b.words or b.words in a.words else 0
    return 0 if a.words or not a.attribute or a.attribute != b.attribute else 2 if b.words else 3


def _say(fact):
    """The requirement in full, when the user only said '改成 82 mm'."""
    (_, _, _, name), value = fact
    if value.kind == 'font':
        return re.sub(r'(?:[里中上]?的)?(?:字体|文字|字型|字形|字)?$', '', name)+'字体用'+value.text
    how = '' if value.text[:1] in '朝往向' else {'hue': '用', 'stroke': '用', 'words': '用', 'shape': '用', 'script': '用', 'place': '放'}.get(value.kind, '按')
    return name+how+' '*(how == '按' and value.text[:1] < '\u3000')+value.text


class Chat:
    """What stands after each message of one session. chats: the sessions of the project by path, this one included; chosen: the draft is about it."""

    def __init__(self, replies, chats, chosen):
        self.replies, self.chats, self.chosen, self.said, self.history = replies, chats, chosen, [], []
        self.loose, self.others = [], None
        self.entries, self.live, self.valued = [], [], []              # all, those that hold, and of these the ones with a value
        self.names = set()                                             # everything this session has spoken of
        self.unbound = self.paused = self.lifted = None                # a value without a name; a request to stop and what ended it
        self.waited, self.held = [], []                                # orders that wait for something: '先别合并，我还要补一张图'
        self.declined = set()                                          # turns in which the user wanted nothing of what was proposed

    # -- what stood before. It is read only where a clause needs it.
    @property
    def asked(self):
        if self._asked is None:
            topic, own = self.topic, [a for row, _ in self.said if row['act'] == 'question' for a in asks(row, True)]
            theirs = [a for row in self.replies.get(self.turn, asking=True) for a in asks(row, False)]
            self._asked = [a._replace(fields=[_joined(topic, f) for f in a.fields] or [topic]) if topic else a for a in theirs]+own
        return self._asked

    def _offers(self, value=None):
        """The values in the last reply; with a number only those that name it."""
        if self._heard is None:
            self._heard = [(row, part, []) for row in self.replies.get(self.turn) if row['act'] != 'question' for part in re.split('[，,；;]', row['quote']) if 1 < len(part) < 100]
        number = value and re.search(_NUM, fold(value.text))
        found = []
        for row, part, clause in self._heard:
            if not number or number[0] in part:
                clause += [] if clause else [_read(part)]
                found += [Offer(f, clause[0], row) for f in clause[0].facts]
        return found

    @property
    def topic(self):
        """What the last clause of the message before was about: '坐标刻度看着大。' '定多少？' '七号。'"""
        return next((topic for _, c in reversed(self.said) if (topic := c.topic)), None)

    def _subject(self, row):
        """The thing that the clauses before it in the same sentence speak of: '比例尺放下边，标 6 µm'."""
        for r, c in reversed(self.now):
            if r['sentence'] is not row['sentence']:
                break
            if r is not row and (m := _NO_MORE.match(c.body)) and not c.facts:
                return Field(frozenset(), None, m[1], m[1])            # '开头不讲题了，改成讲今天的目标'
            topic = (c.topic or c.head) if r is not row and r['act'] not in ('question', 'hypothetical', 'quoted') else None
            if topic and (topic.objects or topic.words and not topic.attribute and (c.facts or c.styles)) and topic.objects != {'图'}:
                name = topic.text if topic.attribute is None else re.sub(rf'(?:的)?(?:{_WORD_OF[topic.attribute]})$', '', topic.text)
                return topic._replace(attribute=None, text=name)
        return None

    def _matches(self, field, value, entries=None):
        """The facts that a name fits best. A limit only meets limits, a set value also what was added to it."""
        found = [(level, e, f) for e in (self.valued if entries is None else entries) if e.facts and not e.ban for f in e.facts
                 if (value.kind == 'bound') == (f.value.kind == 'bound') and (alike(value, f.value) or value.kind == 'words' and field.attribute and field.attribute == f.field.attribute)
                 and (level := _close(field, f.field)) > 1 and (level > 2 and field.words == f.field.words or f.value.group or not value.group or value.kind not in _NUMBERS or f.field.attribute in _SIZES)
                 and (level > 2 or not field.attribute or f.field.attribute or _suits(field.attribute, value, f.value))]
        if re.fullmatch('.数', field.words):                           # '格数缩为 7' speaks of '9 格'
            found += [(2, e, f) for e in (self.valued if entries is None else entries) for f in e.facts if f.value.group == field.words[0]]
        best = max((level for level, _, _ in found), default=0)
        if best < 2 and field.words and not field.objects:             # '裁切改成椭圆' after 'inset 用圆形裁切'
            best, found = 2, [(2, e, f) for e in (self.valued if entries is None else entries) for f in e.facts if alike(value, f.value) and field.words in e.clause.compact]
        return (best, [(e, f) for level, e, f in found if level == best]) if best > 1 and found else (0, [])

    def _elsewhere(self, row, fields):
        """An explicit change also reaches a setting of another session, unless this session has one of its own."""
        if len(self.chats) < 2 or any(_close(g, f) > 1 for g in fields for f in self.names):
            return []
        if self.others is None:                                        # the same for every clause of a message
            self.others = [e for chat in self.chats.values() if chat is not self for e in chat.live if before(e.row, row)]
        return self.others

    def _recent(self, value):
        """The facts of the last message that has any of this kind. Without a name nothing else can be meant."""
        fits = [(e, f) for e in self.valued for f in e.facts if alike(value, f.value) and all((value.kind == k) == (f.value.kind == k) for k in ('bound', 'range'))]
        fits = [(e, f) for e, f in fits if value.group and value.group in f.field.text] or [(e, f) for e, f in fits if f.value.group == value.group] or fits      # '2 次' is a '次数'
        last = max((e.row['message'] for e, _ in fits), default=None)
        return [(e, f) for e, f in fits if e.row['message'] == last]

    def _kill(self, entry, row, fact=None):
        lost = [fact] if fact else entry.facts
        self.history += [(f, entry, row) for f in lost]
        entry.facts = [f for f in entry.facts if not any(f is x for x in lost)]
        self.changed.append((entry, row, lost or entry.clause.facts))
        if fact and entry.facts:
            entry.text = '，'.join(map(_say, entry.facts))
        else:
            entry.live, entry.by, entry.facts = False, row, lost
            for held in (entry.chat.live, entry.chat.valued, self.others or ()):
                if entry in held:
                    held.remove(entry)

    def _keep(self, row, clause, facts=(), text='', backs=()):
        row['settled'] = entry = self._enter(Entry(row, clause, facts, text, backs))
        return entry

    def _enter(self, entry):
        entry.chat = self
        self.entries.append(entry)
        self.live.append(entry)
        if entry.facts:
            self.valued.append(entry)
        return entry

    def _each(self, row, c, found):
        """[(fact, text, quotes behind it)]: one answer can settle several things. Each becomes an item of its own."""
        also = [self._keep(row if len(found) == 1 else dict(row, choice_field=fact.field.text), c, [fact], text or (_say(fact) if fact.field.text else _trimmed(row)), backs) for fact, text, backs in found]
        row['settled'] = also[-1]
        if len(also) > 1:
            row['also'] = also

    def _forget(self, row):
        """A clause that only prepared for a later one."""
        for e in entries(row):
            e.live = False
            for held in (self.entries, self.live, self.valued):
                if e in held:
                    held.remove(e)
        row.pop('entry', None)
        self._part(row)

    def _part(self, row, quiet=False):
        row['settled'] = 'part'                                        # it is said by another item
        if not quiet:
            self.loose.append(row)
        return True

    def _tie(self, read):
        """What repeats, explains or ends something is quoted with the item it belongs to. Nothing the user said gets lost."""
        made, lost = [e for r, _ in read for e in entries(r) if e.live and _firm(e)], [e for e, _, _ in self.changed if not e.live]
        for row in self.loose:
            if row.get('settled') != 'part' or row.get('cited') or any(row is e.by for e in lost):
                continue
            near = _read(wording(row)).kinds & {'cancel', 'old'} and lost or made or lost or [e for e in self.live[-40:] if _firm(e)][-1:]
            if near:
                min(near, key=lambda e: (e.row['message'] != row['message'], abs(e.row['offset']-row['offset']))).quotes.append(row)
            else:
                del row['settled']                                     # nothing holds it, so it is listed with the rest
        self.loose = []

    def _open(self, row, note):
        row['settled'], row['context'] = note, [a.row for a in self.asked]
        return True

    def _replace(self, row, fact):
        level, old = self._matches(fact.field, fact.value)
        for e, f in old if level == 3 else ():
            self._kill(e, row, f)

    # -- one message
    def pore(self, rows):
        """A long text. Only neighbouring sentences refer to each other there: '0.5 pt' is no new value for what stands a page before."""
        message, aside = rows[0]['message'], []
        for i, (_, part) in enumerate(groupby(rows, key=lambda s: s['sentence']['offset']//600)):
            self.hear(list(part), i > 0)
            aside += [e for e in self.live if e.row['message'] == message]
            self.live, self.valued = ([e for e in held if e.row['message'] != message] for held in (self.live, self.valued))
        self.live += [e for e in aside if e.live]
        self.valued += [e for e in aside if e.live and e.facts and not e.ban]

    def hear(self, rows, more=False):
        self.turn, self.changed, self.cancelled, self._asked, self._heard = rows[0]['turn'], [], False, None, None
        if more:                                                       # the rest of a long text answers nothing
            self.said, self._asked, self._heard = [], [], []
        else:
            self.others = None
        listed, self.told = _listed(rows), None
        self.now = self.whole = read = [(row, _read(wording(row), True) if id(row) in listed else _read(wording(row))) for row in rows]
        for row in rows:
            row['listed'] = id(row) in listed
        background, mere = None, next((i for i, (r, c) in reversed(list(enumerate(read))) if _MERELY.search(c.body)), -1)
        if not more:
            self._unclear()
            self._granted(rows)
            self._resumed(read)
        for i, (row, clause) in enumerate(read):
            self.now = read[:i]
            if _BACKGROUND.fullmatch(clause.label):
                background = row['sentence']['offset']
            if not_own(clause.label):                                  # '导师：那就按 7 mm'
                row['act'] = 'quoted'
            elif background == row['sentence']['offset'] or i < mere and row['act'] != 'question' and not clause.kinds & {'cancel', 'norep'}:
                row['act'], row['mere'] = 'other', True                # '采集温度记 296 K；这些只是记录信息'
            else:
                self._step(row, clause)
        if self.paused and self.paused['message'] == rows[0]['message']:
            for r, c in read:                                          # '先停，我得核一下小标题': why, not what
                if 'settled' not in r and not c.facts:
                    r['act'] = 'other'
        if self.changed or any(isinstance(r.get('settled'), Entry) for r, _ in read):
            for i, (r, c) in enumerate(read):                          # '放进去还是挤，改成 82 mm': the reason belongs to the change
                if 'settled' not in r and not c.facts and 'cancel' not in c.kinds and _COMPLAINT.search(c.body) and any(entries(x) and x['sentence'] is r['sentence'] for x, d in read[i+1:]):
                    self._part(r)
        self._alongside(read)
        self._heard_as(read)
        self._tie(read)
        if any(_WAITS.search(c.body) for _, c in read) and (held := [r for r, c in read if _HOLDS.search(c.body) and not c.facts and r['act'] != 'other']):
            self.held, self.waited = held, [c.compact for _, c in read]
        self.said, self.valued = read, [e for e in self.valued if not e.ban]
        for _, c in read:
            self.names.update(f.field for f in c.facts)
            self.names.update(c.fields)

    def _step(self, row, c):
        """The first reading that fits. The order goes from what stands for itself to what only the context explains."""
        if row['act'] in ('report_failed', 'confirm') and wording(row) != row['quote']:
            row['act'] = classify('user', wording(row))['act']
        if row['act'] == 'report_failed' and _OUTLIER.search(c.body):
            row['act'] = 'other'
        bare, has = re.sub(r'[\s,.;!~…]+', '', c.body), c.kinds.intersection
        if row['act'] not in ('question', 'hypothetical', 'quoted') and (_SPARE.search(c.body) or _STAYS.search(c.body)):
            self._spared(row, c)
        part = _read(re.split('[，,；;]', row['quote'])[0]) if row['act'] == 'question' and '单位' in row['quote'] else None
        if part and part.facts and part.facts[0].value.kind == 'number' and not _ASKS.search(part.body):
            entry = self._keep(row, part, part.facts, part.raw.strip())
            entry.open = _NO_UNIT                                      # '间隔留 0.2，单位是毫米吗？'
        elif (unit := re.fullmatch(rf'(?:对|是|嗯|那就?|用|就)*,?({_U})(?:吧)?', bare)) and (bare_ := next((e for e in reversed(self.valued) if e.open == _NO_UNIT and e.facts[0].value.kind == 'number'), None)):
            f = bare_.facts[0]
            shown = f.value.text+' '+c.raw[c.words[-1].start:c.words[-1].end]
            bare_.text, bare_.open = (bare_.text or _trimmed(bare_.row)).replace(f.value.text, shown, 1), ''
            bare_.facts = [Fact(f.field, _value(_scan(fold(shown))[0], shown))]
            bare_.back(row)
            self._part(row)
        elif row['act'] == 'question' and c.facts and not c.fields and c.facts[0].value.kind in ('number', 'measure') and not _ASKS.search(c.body):
            self._open(row, _UNSURE)                                   # '呃……18.6？' asks nothing
        elif row['void']:
            for e in [e for e in self.live if (e.row['message'], e.row['offset']) < (row['message'], row['offset'])]:
                self._kill(e, row)
        elif row['act'] in ('question', 'hypothetical', 'quoted', 'report_done', 'report_failed'):
            return
        elif _ASIDE.fullmatch(bare):
            self._part(row, True)
        elif _PAUSE.fullmatch(bare):
            self.paused = row
            self.declined.add(self.turn)
            self._open(row, PAUSED)
        elif row is self.lifted and _RESUME.fullmatch(bare):
            self._part(row, True)
        elif _NOTED.fullmatch(bare):
            self._noted(row)
        elif self.changed and _ONLY.fullmatch(bare) and any(_close(g, f.field) for g in c.fields for f in self.changed[-1][2]) and all(f.value.kind == 'words' for f in c.facts):
            self._part(row)                                            # '改到 7 pt，这次只改字号'
        elif has({'refuse'}):
            self._heard = []
            self.declined.add(self.turn)
            self._part(row)
        elif _BARE_BAN.fullmatch(bare) and self.now and self.now[-1][0]['sentence'] is row['sentence']:
            subject = self._subject(row)                               # '有问题的行单独列出，别删'
            self._keep(row, c, (), (subject.text.strip(' ：:')+'：' if subject and subject.text else '')+_trimmed(row))
        elif has({'norep'}) and not c.facts or self.cancelled and _INSTEAD.search(bare):
            if self.cancelled or self.changed:
                self._part(row)
        elif _SAME.search(c.body) and not has({'cancel'}) and self.entries and (all(re.fullmatch(_COUNTED, f.value.group) for f in c.facts) or any(same(f.value, g.value) for f in c.facts for e in self.valued for g in e.facts)):
            self._part(row)
        elif row['ops'] and all(op['slot'] == 'meeting' for op in row['ops']) and self._returned(row, c):
            row['ops'] = []
        elif any(op['op'] in ('want', 'only', 'drop') for op in row['ops']):
            self._beside(row, c)
        elif (has({'adopt'}) and (not any(f.objects or f.attribute for f in c.fields) and self._took(row, c) or self._adopt(row, c)) or _ADVICE.search(c.body) and self._advised(row, c)
              or has({'undecided', 'unsure'}) and self._doubt(row, c)
              or not c.facts and _BACK.search(c.body) and (self._restore(row, c) or any(op['turn'] for r, _ in self.now for op in r['ops']) and self._part(row))
              or has({'cancel'}) and not _SPARE.search(c.body) and self._cancel(row, c)):
            return
        elif has({'cancel'}) and not has({'keep', 'change', 'bound'}):
            self._order(row, c)
        elif self.now and self.now[-1][0]['sentence'] is row['sentence'] and entries(self.now[-1][0]) and _UNIT_ONLY.fullmatch(bare):
            self._part(row)                                            # '3.5，按毫米那个'
        elif self._picked(row, c) or self._corrected(row, c) or self._slip(row, c) or self._returned(row, c):
            return
        elif c.facts:
            self._set(row, c)
        elif not (has({'keep'}) and (self._back_to(row, c) or self._stay(row, c)) or self._answer_words(row, c) or self._named_later(row, c, bare) or self._took(row, c)):
            self._order(row, c)

    def _alongside(self, read):
        """'齿根圆角 0.66 mm，逆向样本靠里，空心区不铺阴影': in a list of orders the parts whose verb nobody taught us are orders, too."""
        firm = [(r, c) for r, c in read if r['act'] in ('require', 'revise', 'cancel', 'keep') or isinstance(r.get('settled'), Entry)]
        for r, c in firm if all(_SHOWS.search(c.plain) for _, c in firm) else ():
            if isinstance(r.get('settled'), Entry):
                r['entry'] = r.pop('settled')
            r['act'] = 'other'
        lists, last = [], None
        for r, c in read:
            if last is None or r['sentence'] is not last and last['quote'].rstrip()[-1:] not in ('；', ';') and not (_BULLET.match(r['sentence']['quote']) and _BULLET.match(lists[-1][0][0]['sentence']['quote'])):
                lists.append([])
            lists[-1].append((r, c))
            last = r['sentence']
        for part in lists:
            firm = sum(r['act'] in ('require', 'revise', 'cancel', 'keep') or isinstance(r.get('settled'), Entry) for r, _ in part)
            told = any(_tells(c) and not _DESCRIBES.match(c.plain) for _, c in part)
            for r, c in part if firm and len(part) > 1 and not self._recorded(*part[0]) else ():
                value = any(f.value.kind in _NUMBERS and _named(f.field) for f in c.facts)
                if r.get('settled') == _AMBIGUOUS and c.facts and _BULLET.match(r['sentence']['quote']) and all(f.value.kind == 'hue' for f in c.facts):
                    del r['settled']                                   # '- 焦茶色和芥末黄' in a list of settings
                if (r['act'] == 'other' and not r.get('mere') and 'settled' not in r and not (r.get('entry') and not r['entry'].live) and (c.fields or c.facts) and len(c.compact) > 3
                        and (firm > 1 and (firm*2 >= len(part) or not told) or value and not told) and not _tells(c)):
                    r['act'] = 'require'
                    if 'entry' not in r:
                        r['entry'] = self._enter(Entry(r, c, c.facts))

    def _heard_as(self, read):
        """'收到，加入温度和避光容器' after '容器用琥珀瓶': what the assistant took as an order is one, what it took as background is none."""
        open_ = [(r, c) for r, c in read if 'settled' not in r and not r.get('mere') and r['act'] in ('other', 'require') and not (r.get('entry') and not r['entry'].live)]
        reply = self.replies.opening(self.turn+1) if open_ else ()
        if not reply or not _TAKEN.match(fold(reply[0]['quote'])) or all(r['act'] == 'require' for r, _ in open_) and not any(_NO_ORDER.search(r['quote']) for r in reply):
            return
        parts = [(part, content(part)) for r in reply for part in re.split('[，,。；;]', r['quote']) if not re.match('(?:也|并|且)*(?:不|没)', part.strip())]
        if not parts:
            return
        for r, c in open_:
            text, words = _ENOUGH.sub('', re.split('[,;] ?(?:免得|以免|省得|不然|否则|因为|方便)', c.body.strip(' .!;:'))[0]), content(wording(r))
            most = max(len(theirs & words) for _, theirs in parts)
            heard = [part for part, theirs in parts if most and len(theirs & words) == most]
            verbs = {t.text.strip() for t in c.tokens if t.kind in ('set', 'change', 'keep', 'add', 'delta', 'cancel', 'style')}
            if not heard or {t.kind for t in c.words} <= _VALUES or _DESCRIBES.match(text) or verbs and verbs <= _IS_ONLY:
                continue
            if any(map(_NO_ORDER.search, heard)):
                if not c.kinds & {'change', 'cancel', 'keep'} and not _DIRECT.match(text):
                    r['act'] = 'other'
            elif r['act'] == 'other' and not _tells(c):
                r['act'] = 'require'
                if 'entry' not in r and (c.fields or c.styles):
                    r['entry'] = self._enter(Entry(r, c, c.facts))

    def _resumed(self, read):
        """'局部图补好了，接着排' ends '先别合并，我还要补一张'."""
        row = next((r for r, c in read if _GOES_ON.match(c.body)), None)
        if row:
            news = ''.join(c.compact for r, c in read if r is not row and r['offset'] < row['offset'])
            if self.held and len(news) > 3 and '接着' in wording(row)[:5] and not _shared(news[:24], ''.join(self.waited)) > 1:
                return                                                 # '局部图补好了，接着排' is not what '我还没确认事实' waits for
            for held in self.held:
                for e in [e for e in entries(held) if e.live]:
                    self._kill(e, row)
                if not entries(held):
                    self._part(held)
            self.held, self.changed = [], []
            if self.paused:
                self._lift(row)

    def _lift(self, row):
        """'先停最终导出' ends with '继续吧'."""
        self.paused['settled'] = entry = Entry(self.paused, _read(wording(self.paused)))
        entry.live, entry.by, self.paused, self.lifted = False, row, None, row

    def close(self):
        """The last reply can also say that the assistant did not know what was meant."""
        if self.said:
            self.turn, self._heard = self.turn+1, None
            self._unclear()

    def _unclear(self):
        """'2.4 是页面高、面板高还是 y 轴值？' The assistant could not tell what the number belongs to, so it stays open."""
        bare = [(r, f.value) for r, _ in self.said for e in entries(r) if e.live for f in e.facts if f.value.kind == 'number']
        for q in self.replies.get(self.turn) if bare else ():
            m = re.match(rf'\s*({_SIGNED})\s*(?:是|指|对应)', fold(q['quote']))
            for r, value in bare:
                if _LOST.search(q['quote']) or m and same(value, Value('number', m[1], '', (float(m[1].replace('−', '-')),), 0, 0)):
                    for e in entries(r):
                        e.open = _AMBIGUOUS
                    self.unbound = value, r

    def _granted(self, rows):
        """'可以，其他点继续原样' takes up a proposal without a value, such as '只给低浓度组加空心圆'."""
        said = fold(rows[0]['sentence']['quote'])
        if not _GRANTS.match(said):
            return
        rest = [g for row in rows for g in _read(wording(row)).fields if g.objects or g.words]
        for row in [s for s in self.replies.get(self.turn) if s['act'] == 'suggest' and not s['ops']][:1]:
            clause = _read(row['quote'])
            if not clause.facts and not any(_close(g, f) or _close(f, g) for g in rest for f in clause.fields):
                self.granted = self._enter(Entry(dict(rows[0], choice_field=''), clause, (), proposed(row['quote'].strip(' ，,。.！!；;')), [row]))
                rows[0].setdefault('extra', []).append(self.granted)

    def _picked(self, row, c):
        """'图片下边' after '放图片下边还是右侧空栏？': the choice, although it seems to name a figure."""
        if any(f.value.kind in _NUMBERS for f in c.facts):
            return False
        text = re.sub(r'^(?:那就?|就|选|用|放|改|这[张份个]|[,.!~])+|[,.!~吧]+$', '', c.compact)
        asked = next((a for a in self._questions(c) if len(a.fields) == 1 and any(fold(o.text).replace(' ', '') == text for o in a.options)), None) if 1 < len(text) < 13 else None
        if not asked:
            return False
        option = next(o for o in asked.options if fold(o.text).replace(' ', '') == text)
        fact = Fact(asked.fields[0], option)
        self._answered(asked.fields[0])
        self._replace(row, fact)
        self._each(row, c, [(fact, '', [asked.row])])
        return True

    def _slip(self, row, c):
        """'空隙数我看错了，改读 0.024', '三角窗方向我看反了，它转 96.8° 才对': the number belongs to what was misread."""
        said, m = next(((d, m) for _, d in self.now[:-7:-1] if (m := _SLIP.search(d.body))), (None, None))
        value = c.facts[0].value if c.facts else next((_value(t, c.raw) for t in c.tokens if t.kind in ('measure', 'number')), None)
        name = re.sub(r'^(?:刚才|刚刚|刚|是|我|把|那个|这个)+|(?:刚才|刚刚|刚|是|我|那[个栏格项]|[栏格项])+$', '', re.sub(r'\s', '', said.body[:m.start()])) if said else ''
        if len(name) < 2 or not value or value.kind not in _NUMBERS or any(_concrete(f.field) for f in c.facts):
            return False
        if (limit := _field(_scan(name), name)).attribute in ('上限', '下限') and (moved := self._moved(row, Fact(limit, value))):
            return bool(self._keep(row, c, [moved], _say(moved)))
        found = [(e, f) for e in self.valued if e.row['message'] != row['message'] for f in e.facts if alike(value, f.value) and _shared(name, e.clause.compact) > 1]
        if not found and any(name in e.clause.compact for e in self.live if e.row['message'] != row['message']):
            for e in [e for e in self.live if e.row['message'] != row['message'] and name in e.clause.compact]:
                e.doubt = row                                          # it is somewhere in a longer sentence
            return bool(self._keep(row, c, [Fact(Field(frozenset(), None, name, name), value)], name+'：'+_trimmed(row)))
        if len(found) != 1:
            return False
        (e, f), = found
        self._kill(e, row, f)
        fact = Fact(f.field, value)
        return bool(self._keep(row, c, [fact], _say(fact)))

    def _returned(self, row, c):
        """'恢复到右上、1.38 pt 那版', '还是用 38.6 吧', '我还是喜欢原来的橘红': values that stood before."""
        named = any(f.field.objects or f.field.words and any(_close(f.field, g.field) for e in self.valued for g in e.facts) for f in c.facts)
        if not c.facts or named or not _RETURNS.search(c.body):
            return False
        found = []
        for v in (f.value for f in c.facts):
            was = lambda old: same(v, old) or v.numbers == old.numbers and v.kind in _NUMBERS and old.kind in _NUMBERS and (not v.group or not old.group or v.group == old.group) or old.kind == 'range' and len(v.numbers) == 1 and v.numbers[0] in old.numbers and v.group in ('', old.group)
            swap = next((e for e in reversed(self.live[-40:]) if e.clause.former and e.row['message'] != row['message'] and same(v, e.clause.former)), None)
            if swap:                                                   # '橘红换成墨绿看看'
                self._kill(swap, row)
                return self._part(row)
            found.append(next(((f, e, by) for f, e, by in reversed(self.history) if e.row['message'] != row['message'] and was(f.value)), None))
        if not all(found):
            return False
        for f, _, by in found:
            self._replace(row, f)
            for e, g in [(e, g) for e in entries(by) if e.live for g in e.facts if alike(g.value, f.value)]:
                self._kill(e, row, g)                                  # what had taken its place, by whatever name
        self._each(row, c, [(f, (e.text or _trimmed(e.row)) if len(e.clause.facts) == 1 else '', [e.row]) for f, e, _ in found])
        return True

    def _took(self, row, c):
        """'放下面可以' after '建议把文字移到 inset 下方，或者加白底': one part of a proposal in other words. Both are shown."""
        if c.facts and _concrete(c.facts[0].field) or c.kinds & {'cancel', 'keep', 'norep', 'undecided'} or len(c.compact) > 12 or row['act'] in ('question', 'hypothetical') or row['ops']:
            return False
        offered = [s for s in self.replies.get(self.turn) if s['act'] == 'suggest' or _OFFER.search(s['quote'])]
        if not offered:
            return False
        letters = lambda text: set(re.findall(r'[a-z]{2,}|[㐀-鿿]', text))
        said = letters(_YIELDS.sub('', c.compact))
        parts = [(len(said & letters(fold(part))) if _AGREES.search(c.compact) or said <= letters(fold(part)) else 0, part, s) for s in offered for part in re.split('[，,；;、。]|或者?|并且?|再|同时', s['quote'])]
        best = max((n for n, _, _ in parts), default=0)
        found = [(part, s) for n, part, s in parts if n == best]
        if not best or len(found) > 1:
            style = c.styles and not c.fields and parts and self.topic
            return bool(style) and bool(self._keep(row, c, [], self.topic.text.strip(' ：:')+'：'+_trimmed(row), [parts[0][2]]))
        part, source = found[0]
        self.declined.add(self.turn)
        for r, d in self.said:
            if 'settled' not in r and not d.facts and _COMPLAINT.search(d.body):
                self._part(r)
        topic, about = next((h for _, d in reversed(self.said) if _named(h := d.head)), None) or self.topic, _read(part).topic
        named = about and about.objects or any(f.objects or len(f.words) > 2 for f in (*c.fields, *_read(part).fields))
        name = topic.text+'：' if topic and topic.text and not named else ''
        self._keep(row, c, [], name+wording(row).strip(' ，,。.！!；;')+'（助手的建议：'+proposed(part.strip(' ，,。.')).strip()+'）', [source])
        return True

    def _corrected(self, row, c):
        """'不是《小岛纪事》，是《北边的房间》': the earlier sentence with the right word."""
        new = _ITIS.match(c.raw.strip(' ，,。.！!；;'))
        old = new and next((m for r, d in reversed(self.now) if r['sentence'] is row['sentence'] and (m := _ISNT.match(d.raw.strip(' ，,。.！!；;')))), None)
        if not old:
            return False
        spots = [e for e in [e for e, _, _ in self.changed]+self.live[-40:] if e.row['message'] != row['message'] and old[1] in (e.text or e.clause.raw)]
        earlier = next((r for r, _ in self.said if old[1] in r['quote'] and not entries(r)), None)
        if earlier:                                                    # it was read as a format or a day
            earlier['ops'], earlier['settled'] = [], Entry(earlier, _read(wording(earlier)))
            earlier['settled'].live, earlier['settled'].by = False, row
            spots = [earlier['settled']]
        if not spots:
            return False
        entry = spots[-1]
        if entry.live:
            self._kill(entry, row)
        self._keep(row, c, (), (entry.text or _trimmed(entry.row)).replace(old[1], new[1]), [entry.row])
        return True

    # -- values
    def _noted(self, row):
        """'先记下' after two numbers of the assistant that nobody has assigned."""
        said = self.replies.get(self.turn)
        two = len(said) == 1 and len(said[0]['quote']) < 96 and _TWO.fullmatch(fold(said[0]['quote']).strip())
        if two:
            row['hint'] = [said[0]['quote'][a:b].strip() for a, b in (two.span(1), two.span(2))], said[0]
        self._open(row, _AMBIGUOUS if two else 'part')

    def _named_later(self, row, c, bare):
        """'先记 7 磅。' '是图注的字号。'"""
        if not self.unbound or not c.fields or self.unbound[0].kind not in _NUMBERS and c.words[0].text.strip() not in ('是', '指', '指的是') or c.fields[0].words or len(bare) > 8 or c.kinds & {'change', 'keep', 'cancel', 'add', 'style'} or 'text' in c.kinds and c.words[0].text.strip() not in ('是', '指', '就是', '指的是'):
            return False
        (value, source), self.unbound = self.unbound, None
        fact = Fact(c.typed(c.fields[0], value), value)
        self._keep(row, c, [fact], _say(fact), [source])
        return self._part(source)

    def _beside(self, row, c):
        """A format is settled elsewhere. A size in the same clause counts here."""
        for fact in c.facts:
            for e, f in self._matches(fact.field, fact.value)[1] if _concrete(fact.field) and fact.value.kind != 'words' else ():
                if same(fact.value, f.value):
                    e.back(row)
                else:
                    self._kill(e, row, f)

    def _set(self, row, c):
        facts, text = list(c.facts), ''
        if re.search(rf'{_NUM}[^,.;]{{0,6}}还是[^,.;\d]{{0,6}}{_NUM}', c.body):
            return self._open(row, _UNSURE)                            # '我报的是 0.61 还是 0.67'
        numbers = any(f.value.kind in _NUMBERS for f in facts)
        if _DID.search(c.body) or not numbers and _OWN.match(c.body.strip()) or not numbers and _COMPLAINT.search(c.body) and not c.kinds & {'change', 'delta', 'cancel', 'keep'}:
            row['act'] = 'other'                                       # '跑了 200 轮', '觉得太靠上'
            return
        if (_FIRST.search(c.body) or _LAST.search(c.body)) and self._answer_words(row, c):
            return
        if c.kinds & {'point'} and '它' in c.body and not any(_concrete(f.field) for f in facts) and (subject := max((f for _, d in self.now for f in d.fields[:1]), key=lambda f: bool(f.objects or f.attribute), default=None)):
            facts = [Fact(c.typed(subject, f.value), f.value) for f in facts]
            text = '，'.join(map(_say, facts))                          # '编号现在从 1 开始，我想让它从 0 起'
        if not any(_concrete(f.field) for f in facts):
            return self._order(row, c) if _PROCESS.match(c.body.strip()) else self._short(row, c)
        if _STANDS.search(c.body) or ('change' not in c.kinds or _THINKS.search(c.plain)) and _narrates(c) or not row['listed'] and self._recorded(row, c):      # '编号现在从 1 开始' tells how it is, and it can be changed
            row['act'], row['entry'] = 'other', self._enter(Entry(row, c, facts))
            return
        name = [t.kind for t in c.words if t.end <= facts[0].value.start and t.kind not in ('set', 'change', 'keep')]
        if not text and name[-1:] in (['point'], ['vague']) and all(f.value.kind == 'number' and not (f.field.objects or f.field.attribute) for f in facts):
            self.unbound = facts[0].value, row                         # '把圈起来那项调到 0.8'
            return self._open(row, _AMBIGUOUS)
        if (c.words[0].kind == 'old' or _WAS.search(c.body)) and not c.kinds & {'change', 'keep'} or _PAST.match(c.body.strip()):
            row['act'] = 'other'                                       # '上一版图宽 115 mm' tells how it was
            return
        verbs = {t.text.strip() for t in c.tokens if t.kind in ('set', 'change', 'keep', 'add', 'delta')}
        if not verbs-_IS_ONLY and not row['listed'] and facts[0].value.text[:1] not in '朝往向' and '先' not in c.body and not _ENOUGH.search(c.compact.strip('.!;,')) and not any(f.field.objects or f.field.attribute in _PAGE for f in facts):
            row['entry'] = self._enter(Entry(row, c, facts))           # '会议约 35 分钟' may be a mere remark, but it can be changed
            return
        here = [(e, f) for e in self.valued if e.row['message'] == row['message'] for f in e.facts]
        twin = next((e for e, f in here for g in facts if g.value.group == 'len' and same(f.value, g.value) and f.value.text != g.value.text
                     and not _close(g.field, f.field)), None) if verbs & {'写', '按', '记', '换成', '写成'} else None
        if twin:                                                       # '图注里写 2.5 cm 就行': the same length once more
            twin.back(row)
            return self._part(row)
        restated, met = [], len(self.changed)
        for at, fact in enumerate(facts):
            if _ADDS.search(c.body) or 'add' in c.kinds or fact.value.kind == 'delta':
                continue
            level, found = self._matches(fact.field, fact.value)
            if not found and (moved := self._moved(row, fact)):
                facts[at], text = moved, _say(moved)
                continue
            if not found and 'change' in c.kinds:
                level, found = self._matches(fact.field, fact.value, self._elsewhere(row, [fact.field]))
                if not self.chosen:                                    # perhaps another figure of the same project
                    for e, f in found if level == 3 else ():
                        if not same(fact.value, f.value):
                            e.note = '同项目的另一个会话后来写了「'+wording(row).strip(' ，,。.！!；;')[:60]+'」，请核对'
                    continue
            equal = [(e, f, fact) for e, f in found if same(fact.value, f.value)]
            if len(equal) == 1 and fact.value.group and not equal[0][1].value.group and fact.value.kind == 'measure':
                self._kill(equal[0][0], row, equal[0][1])              # '网格间距写 14', then '网格是 14 µm'
                continue
            if equal:
                restated += equal
                continue
            if c.former and (old := [(e, f) for e, f in found if same(c.former, f.value)]):
                level, found = 3, old
            if not found and 'change' in c.kinds and fact.field.words and not fact.field.objects:
                kin = [(e, f) for e in self.valued for f in e.facts if e.row['message'] != row['message'] and f.value.kind == fact.value.kind and _shared(fact.field.words, e.clause.compact) > 1]
                level, found = (3, kin) if len(kin) == 1 else (level, found)
            back = 'keep' in c.kinds and any(same(fact.value, f.value) and _close(fact.field, f.field) > 1 for f, _, _ in self.history)      # '边缘仍用 0.4 pt'
            several = len({f.value.numbers for _, f in found if f.value.kind != 'delta'}) > 1 and 'all' not in c.kinds
            if several and 'change' in c.kinds:
                return self._open(row, _AMBIGUOUS)
            if level == 3 and (fact.value.kind != 'words' or fact.field.attribute or 'change' in c.kinds) or (
                    level == 2 and not several and ('change' in c.kinds or back or fact.field.attribute in ('宽', '高') and not fact.field.objects)):
                for e, f in found:
                    if f.value.kind == 'pair' != fact.value.kind:      # '120 × 90 mm' and later '高度 80 mm': which of them is it?
                        e.doubt = row
                    else:
                        self._kill(e, row, f)
        if restated and len({id(g) for _, _, g in restated}) == len(facts):
            return self._again(row, c, restated)
        for e, f, _ in restated:
            self._kill(e, row, f)
        if c.former:                                                   # the old value is history, not part of the requirement
            text = '，'.join(map(_say, facts))
        elif not text and len(facts) == 1 and facts[0].field.attribute is None and self.changed and self.changed[-1][1] is row:
            was = next((f.field for f in self.changed[-1][2] if _close(facts[0].field, f.field)), None)
            if was and was.attribute and len(was.text) > len(facts[0].field.text):      # '左栏缩到 7.6 cm': its width
                text = _say(Fact(was, facts[0].value))
        for e in [e for e in self.live if not e.facts and 'change' in e.clause.kinds and any(_close(fact.field, g) == 3 and g.attribute for fact in facts for g in e.clause.fields)]:
            self._kill(e, row)                                         # '换一下箭头的颜色', then '箭头用青色'
        for fact in facts:
            if fact.field.attribute == '位置' and fact.value.kind == 'place' and fact.field.objects:
                self._displace(row, fact.field.objects)
        if 'change' in c.kinds and len(self.changed) == met and len(facts) == 1:
            near = [(e, f) for e, f in self._recent(facts[0].value) if e.row['message'] != row['message'] and f.value.group == facts[0].value.group
                    and facts[0].field.attribute in (None, f.field.attribute)]
            plain = facts[0].field.attribute and facts[0].value.kind in _NUMBERS and not (near and near[0][1].field.objects and facts[0].field.objects) or not facts[0].field.objects and re.fullmatch('(?:(?:这个|那个|新|旧)?(?:方法|方式|做法|算法|格式|数值|值|参数|选项|口径|样式|颜色|位置|写法))?', facts[0].field.words)
            if len(near) == 1 and plain and near[0][0].row['turn'] == self.turn-1:
                near[0][0].doubt = row                                 # '归一化用 min-max', then '方法改回 z-score'
        row['unmet'] = 'change' in c.kinds and len(self.changed) == met and facts[0].field.attribute is None      # the wording has to tell what it changes
        self._keep(row, c, facts, text)

    def _again(self, row, c, restated):
        """Nothing new. Said once more in full, the newest wording is shown."""
        full = lambda field: any(word in field.text for word in (*_ATTRIBUTE, *_BOTH, '宽', '高', '长'))
        e, f, g = restated[0]
        if len(restated) == len(c.facts) == len(e.facts) == 1 and _close(g.field, f.field) == 3 and len(g.field.words) >= len(f.field.words) and (full(g.field) or not full(f.field)):
            self._part(e.row)
            e.back(e.row)
            e.row, e.clause, e.text, row['settled'] = row, c, '', e
        else:
            for e, _, _ in restated:
                e.back(row)
            self._part(row)

    def _telling(self):
        """The first two clauses of each sentence that tell how something is or looks."""
        if self.told is None:
            self.told = defaultdict(list)
            for r, d in self.whole:
                if len(self.told[id(r['sentence'])]) < 2 and (_narrates(d) or _COMPLAINT.search(d.body)):
                    self.told[id(r['sentence'])].append(id(r))
        return self.told

    def _recorded(self, row, c):
        """'这批记录的条件写在本子上：缓冲液 0.627 M；培养箱温度 17.29°C', '图例颜色是月白和靛青，看上去挺清爽'."""
        start = max(c.raw.find('：'), c.raw.find(':'))
        verbs = {t.text.strip() for t in c.tokens if t.start >= start and t.kind in ('set', 'change', 'keep', 'add', 'delta', 'cancel', 'bound')}
        if verbs-_IS_ONLY:
            return False
        head = next((r['sentence']['quote'] for r, _ in self.whole), '')
        figure = any(f.field.objects or f.field.attribute in _SIZES for _, d in self.whole for f in d.facts)      # the size of a figure is no measurement
        return bool(not figure and re.search('[：:]', head) and _RECORDS.search(fold(re.split('[：:]', head)[0]))) or bool(verbs) and any(told != id(row) for told in self._telling()[id(row['sentence'])])

    def _moved(self, row, fact):
        """'横轴 400–1800' with '上限改成 2000': one end of the range moves."""
        side = {'下限': 0, '上限': 1}.get(fact.field.attribute)
        if side is None or fact.value.kind not in ('number', 'measure'):
            return None
        spans = [(e, f) for e, f in self._matches(fact.field._replace(attribute='范围'), fact.value)[1] if f.value.kind == 'range' and len(f.value.numbers) == 2]
        if len(spans) != 1 or min(spans[0][1].value.numbers+fact.value.numbers) < 0:
            return None
        (e, f), spot = spans[0], list(re.finditer(_NUM, fold(spans[0][1].value.text)))[side]
        numbers, new = list(f.value.numbers), re.search(_NUM, fold(fact.value.text))[0]
        numbers[side] = fact.value.numbers[0]
        self._kill(e, row, f)
        return Fact(f.field, f.value._replace(text=f.value.text[:spot.start()]+new+f.value.text[spot.end():], numbers=tuple(numbers)))

    def _short(self, row, c):
        """A value without a name: the answer to a question, or a change of what was said last."""
        values = [f.value for f in c.facts]
        found, note = self._answer(c, values)
        value = values[0] if len(values) == 1 and not note else None
        stop = m.start() if (m := _ENOUGH.search(c.body.rstrip(' .!;,'))) else len(c.body)      # '周三下午才是原意'
        own = value and value.kind not in _NUMBERS and any(t.kind == 'name' and len(t.text.strip()) > 1 and t.end <= value.start for t in c.words) or value and sum(len(t.text.strip()) for t in c.words if value.end <= t.start < stop and t.kind in ('text', 'object', 'named', 'style')) > 1      # '先按 785 nm 做波长校正'
        near = value and not own and ([(e, f) for e, _, lost in self.changed[-1:] for f in lost if alike(value, f.value)] or self._recent(value)) or []
        if c.former:                                                   # '虚线改成点线' changes what was dashed and nothing else
            near = [(e, f) for e in self.valued for f in e.facts if same(c.former, f.value) or c.former.kind == f.value.kind not in _NUMBERS and (c.former.text in f.value.text or f.value.text in c.former.text)]
        if value and value.group:                                      # '15 分钟' is no '0.37'
            near = [(e, f) for e, f in near if f.value.group or f.field.attribute in _SIZES and value.group in ('len', 'fine', 'pt', 'px')]
        if len(near) > 1 and not c.fields:
            told = [h._replace(words='') for _, d in self.now for h in d.fields if h.objects or h.attribute]
            near = [(e, f) for e, f in near if any(_close(h, f.field) > 1 for h in told)] or near
        before = self.now[-1] if self.now and self.now[-1][0]['sentence'] is row['sentence'] else None
        stated = before and (before[1].kinds & {'set', 'add', 'change'} or before[0]['act'] != 'other') and not _COMPLAINT.search(before[1].body)
        named = [g for g in c.fields if g.objects or len(g.words) > 1]
        if named and near:                                             # '主图收成 70 mm' is no news of the ruler
            near = [(e, f) for e, f in near if f.value.group and f.value.group == value.group or any(_close(g, f.field) for g in named)]
        if value and near and (value.kind in _WORDY or stated) and not any(e.row['message'] == row['message'] for e, _ in near) and (subject := self._subject(row)) and not any(_close(subject, f.field) for _, f in near):
            near = []                                                  # '左边缘被挡了，移到图外' speaks of the edge, '标尺单位设成 nm，数字取 640' of the bar
        here = value and next((f for r, d in reversed(self.now) if r['act'] == 'other' and 'settled' not in r and not entries(r) for f in d.facts if _named(f.field) and f.value.kind not in _WORDY and alike(value, f.value)), None)
        if here and not found and not note and not any(e.row['message'] == row['message'] for e, _ in near):      # '刚把拐点改到 0.84，太靠上，再拨回 0.61'
            fact = Fact(c.typed(here.field, value), value)
            self._replace(row, fact)
            return self._keep(row, c, [fact], _say(fact))
        told = self.now and self.now[-1][1]
        if value and not found and not note and told and _PAST.search(told.body) and re.search('现在|改|换|试', c.body) and _named(told.head):
            return self._keep(row, c, [Fact(c.typed(told.head, value), value)], re.sub('(?:以前|之前|原来|原先)$', '', told.head.text)+'：'+_trimmed(row))
        equal = [e for e, f in near if same(value, f.value)]
        if own and not found and not note:
            return self._order(row, c)
        if not found and not note:                                     # what the assistant only repeated is no offer
            topic = self.topic or next((f for a in self.asked if a.user for f in a.fields), None)      # '外径留多大？'
            offers = [o for o in self._offers(value) if same(value, o.fact.value) and (_named(o.fact.field) or topic and not c.label)] if value else []
            theirs = [Fact(o.fact.field if _named(o.fact.field) else c.typed(topic, value), value if value.group else o.fact.value) for o in offers]
            if len({f.field.text for f in theirs}) == 1 and not (equal and any(_close(theirs[0].field, f.field) or _close(f.field, theirs[0].field) for _, f in near)):
                found = [(theirs[0], offers[0].row)]
        if found:
            self._answered(*(fact.field for fact, _ in found))
            for fact, _ in found:
                self._replace(row, fact)
            return self._each(row, c, [(fact, '', [source]) for fact, source in found])
        if values[0].kind == 'words' or not near and values[0].kind not in _NUMBERS and (not note or sum(len(a.fields) for a in self._questions(c) if a.options) == 1) and self._answer_words(row, c):
            return row.get('settled') or self._answer_words(row, c) or self._took(row, c) or self._order(row, c)
        back = [(e, f) for r, _ in self.now for e in entries(r) if e.live for f in e.facts if _close(f.field, near[0][1].field)] if equal and 'change' in c.kinds and not any(x.live for x in equal) else []
        for e, f in back:                                              # '其实抬到 68；不行还是回到 52'
            self._kill(e, row, f)
        if back:
            return self._each(row, c, [(near[0][1], '', [equal[0].row])])
        if equal and len({f.value.numbers for _, f in near}) == 1:     # '还是按 7 pt'
            if len(equal) > 1 and 'all' not in c.kinds:
                return self._open(row, _AMBIGUOUS)
            made = [e for r, _ in self.now for e in entries(r) if e.live]
            for e in equal:
                (e if e.live or not made else made[-1]).back(row)
            return self._part(row)
        counts = value and re.fullmatch(_COUNTED, value.group)         # '两份', '3 段' alone say what to do, not which number changes
        if value and not note and (value.kind == 'delta' and not near and not self._subject(row) or counts and 'change' not in c.kinds):
            return self._order(row, c)
        if near and (len(near) == 1 or c.kinds >= {'all', 'change'}) and (value.group or 'change' in c.kinds or near[0][1].value.group):
            result = []
            for e, f in near:
                new = value
                if not value.group and f.value.group and value.kind == 'number':
                    new = value._replace(text=value.text+re.sub(r'^[-−+\d./\s]+', ' ', f.value.text), group=f.value.group)
                # '图宽不要 180 mm 了，改成 89 mm': the name is in this message
                named = e.by if not e.live and e.by['message'] == row['message'] and _read(wording(e.by)).fields else e.row
                result.append((Fact(f.field, new), f.field.text+wording(row).strip(' ，,。.！!') if value.kind == 'delta' else f.field.text+'：'+wording(row).strip(' ，,。.！!') if value.kind == 'when' else '', [named]))
                if e.live and value.kind != 'delta':
                    self._kill(e, row, f)
            return self._each(row, c, result)
        if len(values) > 1 and not near and 'change' not in c.kinds and any(v.kind == 'font' for v in values) and not self._questions(c):
            return self._keep(row, c, c.facts)                         # '黑体 9 pt' for all the text
        before = next((d for r, d in reversed(self.now) if r['sentence'] is row['sentence'] and r['act'] != 'other' or d.styles), None)
        alone = value and before and (all(t.kind in _VALUES for t in c.words) or re.match('(?:差不多|大约|大概|约)', c.compact) and len(c.compact) < 12)      # '放大一点，差不多 5.7 px'
        if value and not note and (c.kinds & {'set', 'change', 'add', 'delta'} or alone) and not c.kinds & {'point', 'keep', 'cancel'} and (subject := self._subject(row)):
            fact = Fact(c.typed(subject, value), value)                # '比例尺放下边，标 6 µm'
            self._replace(row, fact)
            if re.search('[挪移放]', c.body):
                self._displace(row, subject.objects or frozenset({subject.words}))
            return self._keep(row, c, [fact], subject.text.strip(' ：:')+'：'+_trimmed(row))
        if 'point' in c.kinds and 'change' in c.kinds and not note and value and value.kind not in _NUMBERS and not c.words[0].kind == 'point':
            return self._keep(row, c, c.facts)                         # '靠里那条换成虚点线'
        for e, _ in near if 'change' in c.kinds else ():
            e.note = '后来有一句改动没有说明是哪一项，请先核对'
        self.unbound = (value, row) if value else None
        verbs = c.kinds & {'set', 'change', 'keep', 'all', 'point', 'join'}
        if _ENOUGH.search(c.compact.strip('.!;,')) and not note and value and value.group:
            return self._order(row, c)                                 # '准星往下 0.7 mm 就够了'
        if note or verbs or not value or value.group or row['act'] in ('require', 'revise') or self.replies.get(self.turn, asking=True):      # not a cell of a pasted table
            from_ = [t for t in c.words if value and t.kind == value.kind and t.end <= value.start]
            if not note and (from_ and 'change' in c.kinds or 'add' in c.kinds and value and value.kind not in _NUMBERS):      # '虚线改成点线' and '加一条虚线' name what they are about
                return self._keep(row, c, c.facts, _trimmed(row))
            self._open(row, note or _AMBIGUOUS)

    def _questions(self, c):
        return [a for a in self.asked if not a.label or not c.label or a.label == c.label]

    def _answer(self, c, values):
        """-> [(fact, source)] or a note why it cannot be told; (None, None) when nobody asked."""
        for user in (False, True):
            if user and 'change' in c.kinds and len(values) == 1 and self._recent(values[0]):
                continue
            asked = [a for a in self._questions(c) if a.user is user and not (any(v.kind in _NUMBERS for v in values) and any(f.attribute == '单位' for f in a.fields)) and (not a.options or any(alike(v, o) for v in values for o in a.options))]
            fields = [(f, a) for a in asked for f in a.fields]
            if not asked:
                continue
            if len(values) == 1:
                value = values[0]
                hits = [(a, o) for a in asked for o in a.options if same(value, o)]
                if hits:
                    ask, option = hits[0]
                    if not ask.fields and len(hits) == 1 and len({r['message'] for r, _ in self.said}) == 1 == len(self.said) and _named(topic := self.said[-1][1].head):
                        return [(Fact(c.typed(topic, option), value if value.group or not option.group else option), ask.row)], None
                    if len({f.text for a, _ in hits for f in a.fields}) != 1 or len({(o.group, o.numbers) for _, o in hits}) > 1:
                        return None, _AMBIGUOUS
                    return [(Fact(ask.fields[0], value if value.group or not option.group else option), ask.row)], None
                if fields and not any(a.options for a in asked) and (len(fields) == 1 or 'all' in c.kinds):
                    if not value.group and value.kind == 'number':
                        offer = next((o.fact.value for o in self._offers(value) if same(value, o.fact.value) and o.fact.value.group), None)
                        unit = re.search(rf'多少个?\s*({_U})', fold(fields[0][1].row['quote']))
                        if offer:
                            value = offer
                        elif unit:
                            value = value._replace(text=value.text+' '+unit[1], group=_UNIT[unit[1]][0])
                        elif fields[0][0].attribute not in ('字号', '行距'):
                            return None, _NO_UNIT
                    return [(Fact(c.typed(f, value), value), a.row) for f, a in fields], None
                if user or any(a.options for a in asked):
                    return None, _AMBIGUOUS
            elif len(values) == 2:
                if len(fields) == 2:
                    ((f, a), (g, b)), (one, two) = fields, values
                    fits = lambda v, ask: not ask.options or any(same(v, o) for o in ask.options)
                    ways = [w for w in (((f, one, a), (g, two, b)), ((f, two, a), (g, one, b))) if fits(w[0][1], a) and fits(w[1][1], b)]
                    if len(ways) == 1 or ways and not a.options and not b.options:
                        return [(Fact(field, value), ask.row) for field, value, ask in ways[0]], None
                return None, _AMBIGUOUS
        return None, None

    def _answered(self, *fields):
        """'字号还没填', '标题字族要补上' and '轴名拖得太长' led to the question. The answer closes them."""
        self._asked = []
        for r, c in self.said:
            named = any(_close(g, f) > 1 or _close(f, g) > 1 for g in c.fields for f in fields)
            empty = all(f.value.kind == 'words' and re.search('空|补|填|定$', f.value.text) for f in c.facts)
            if r.get('settled') == _LATER or 'settled' not in r and empty and r['act'] != 'question' and (_COMPLAINT.search(c.body) or named):
                self._part(r)
            elif named and len(entries(r)) == 1 and not entries(r)[0].backs and empty and r['act'] != 'question':
                self._forget(r)                                        # '给拟合窗口留个空'

    def _answer_words(self, row, c):
        """'这张选方头' after '端帽做方形还是圆形？'. The thing comes from the question, the words stay those of the user."""
        text = c.body.strip(' .!,')
        if not text or len(text) > 24 or row['ops'] or _narrates(c) or _SMALL.fullmatch(text) or re.fullmatch('(?:是|对|嗯|好|哦|噢|也是|确实)(?:啊|呀|的|吧|哦)*', text) or c.fields and c.facts and _concrete(c.facts[0].field):
            return False
        questions = self._questions(c)
        questions = [a for a in questions if not any(f.attribute == '单位' for f in a.fields) or re.search(rf'(?:{_HAN})|(?<![a-z])(?:{_U})(?![a-z])', text)]
        asked = next((a for a in questions if len(a.options) > 1), None) or next((a for a in questions if not a.user and a.fields), None)
        first, last = _FIRST.search(text), _LAST.search(text)
        if not asked and (first or last) and len(offered := self._offers()) > 1:      # '可以用 120 mm 或 150 mm。' '后者。'
            field = next((f for a in questions for f in a.fields), self.topic)
            asked = Ask([field] if field else [], [o.fact.value for o in offered], offered[0].row, False, '')
        quoted = [q for r in self.replies.get(self.turn) if r['act'] != 'question' for q in re.findall('[「“"]([^「」“”"]{1,20})[」”"]', r['quote'])] if not asked and (first or last) else []
        if len(quoted) == 2:                                           # '可以译为「遗留事项」，也可说「结转项」。' '用后一个。'
            self._keep(row, c, (), _trimmed(row)+'：'+quoted[0 if first else -1], self.replies.get(self.turn)[:1])
            return True
        if not asked:
            return False
        overlap = sum(bool(set(text) & set(fold(o.text))) for o in asked.options)
        if not (first or last) and any(g.objects for g in c.fields) and not any(g.objects & f.objects for g in c.fields for f in asked.fields) and not any(set(text) >= set(fold(o.text)) for o in asked.options):
            return False                                               # '只改小窗边框' after '标尺单位要不要写成 µm？'
        if not (first or last or overlap) and any(g.words for g in c.fields) and not any(_shared(g.words, fold(asked.row['quote'])) > 1 for g in c.fields):
            return False                                               # '`run_id` 要留下' speaks of something else
        choice = asked.options and (first and asked.options[0] or last and asked.options[-1])
        if choice and asked.fields:
            self._each(row, c, [(Fact(asked.fields[0], choice), '', [asked.row])])
        elif c.kinds & {'set', 'keep', 'change', 'style'} or any(text in o.text or o.text in text for o in asked.options) or overlap == 1:
            name = asked.fields[0].text+'：' if asked.fields else ''
            self._keep(row, c, [], name+row['quote'].strip(' ，,。.！!'), [asked.row])
        else:
            return False
        self._answered(*asked.fields[:1])
        return True

    # -- agreement, doubt, return, withdrawal
    def _adopt(self, row, c):
        about, said = [f for f in c.fields if f.objects or f.attribute], {}
        for o in self._offers():
            if not about or any(_close(f, o.fact.field) for f in about):
                said.setdefault(id(o.clause), []).append(o)
        if not said and not c.facts and not c.kinds-{'adopt', 'text', 'fill', 'named', 'object', 'point', 'vague'}:
            row['act'] = 'other'                                       # '你提的标注组我大致同意' and nothing was proposed
            return True
        if not about and _CONTENT.sub('', c.compact) and not _AS_SAID.search(c.compact):      # '空的 owner 可以接受' takes up nothing
            return False
        if not said or any(_close(f.field, o.fact.field) and not same(f.value, o.fact.value) for f in c.facts for part in said.values() for o in part):
            return False
        result = []
        for part in said.values():
            facts = [o.fact for o in part]
            if self.topic and not any(f.field.words for f in facts):
                facts = [Fact(c.typed(_joined(self.topic, f.field if f.field.text else _NOWHERE), f.value), f.value) for f in facts]
            if not any(_named(f.field) for f in facts):
                fields = [f for a in self.asked for f in a.fields]
                if len(fields) != 1 or len(facts) != 1:
                    return not c.fields and 'text' not in c.kinds and self._open(row, _AMBIGUOUS)      # '只接受三组大类' speaks for itself
                facts = [Fact(c.typed(fields[0], facts[0].value), facts[0].value)]
            for fact in facts:
                self._replace(row, fact)
            result.append((facts, part[0].row))
        also = [self._keep(dict(row, choice_field=facts[0].field.text), c, facts, '，'.join(map(_say, facts)), [source]) for facts, source in result]
        row['settled'], row['also'], self._heard = also[-1], also, []
        return True

    def _advised(self, row, c):
        """'这建议只给右面板' says nothing without the advice."""
        advice = [r for r in self.replies.get(self.turn) if r['act'] == 'suggest']
        if advice:
            self._keep(row, c, [], wording(row).strip(' ，,。.！!；;')+'（助手的建议：'+advice[0]['quote'].strip(' 。.')+'）', advice[:1])
        return bool(advice)

    def _doubt(self, row, c):
        note = _LATER if 'undecided' in c.kinds else _UNSURE
        here = not c.fields and '单位' not in c.body and [e for e in self.live if e.row['message'] == row['message']]
        if next((t.kind for t in c.words if t.kind not in ('fill', 'cancel', 'set', 'change')), '') == 'point' and not c.facts and '单位' not in c.body and not any(f.objects for f in c.fields) and len(last := [e for e in self.live[-9:] if e.row['turn'] == self.turn-1]) == 1:
            if any(r.get('settled') == 'part' or isinstance(e, Entry) for r, _ in self.now for e in (r.get('settled'), r.get('entry'))):
                return self._part(row)                                 # '影响区里不许放辅助线，那片空着'
            last[0].open = note                                        # '先把这个术语搁着'
        elif c.fields and not c.facts and '单位' not in c.body:
            named = [g for g in c.fields if g.objects != {'图'} or g.attribute]
            for e in [e for e in self.valued if any(_close(g, f.field) > 1 for g in named for f in e.facts)] + [
                    e for e in self.live[-40:] if not e.facts and e.row['act'] != 'other' and any(g.objects and g.objects <= f.objects for g in named for f in e.clause.fields)]:
                e.open = note
        elif '单位' in c.body or not c.fields and here:
            own = any(f.value.kind in _NUMBERS for _, d in self.whole for f in d.facts)
            bare = [e for e in self.valued if (not own or e.row['message'] == row['message']) and any(f.value.kind == 'number' for f in e.facts)]
            if '单位' in c.body and bare:
                bare[-1].open = _NO_UNIT
            elif '单位' in c.body or not here:
                pass
            elif 'undecided' in c.kinds:
                here[-1].note = '你说过之后再定'
        elif any(_concrete(f.field) for f in c.facts):
            self._keep(row, c, c.facts).open = note
            return True
        elif c.facts:
            self.unbound = c.facts[0].value, row
        return self._open(row, note)

    def _restore(self, row, c):
        """'还是用原来的吧': the value before the last change."""
        if re.search('格式|文件类型', c.body):                          # a file format is settled elsewhere
            return any(op['turn'] or op['op'] == 'want' for r, _ in self.whole for op in r['ops']) and self._part(row)
        past = [(f, e, by) for f, e, by in self.history if not e.live and (not c.fields or any(_close(g, f.field) > 1 for g in c.fields))]
        last = [(f, e) for f, e, by in past if by is past[-1][2]]
        if not c.fields and not c.facts:
            if self.changed and self.changed[-1][1]['message'] == row['message']:
                return self._part(row)                                 # '我还是喜欢原来的橘红，换回去'
            swap = next((e for e in reversed(self.live[-40:]) if e.clause.former and e.row['turn'] == self.turn-1), None)
            if swap and not past:
                self._kill(swap, row)
                return self._part(row)
        if not past and not c.facts:
            about = [g for g in c.fields if g.objects or g.attribute]
            spot = re.search('[左右上下边角]|位置|地方', c.body)
            near = [e for e in self.valued if e.row['turn'] == self.turn-1 and (not spot or any(f.value.kind == 'place' or f.field.attribute == '位置' for f in e.facts)) and (not about or any(_close(g, f.field) or g.attribute and not g.objects and not f.field.attribute for g in about for f in e.facts))]
            if spot and not near and not any(re.search('[左右上下边角]|位置|地方', d.body) for _, d in self.said):
                return False
            topic = near[0].facts[0].field if len(near) == 1 else self.topic or next((h for _, d in reversed(self.said) if _named(h := d.head)), None)
            for e in near if len(near) == 1 else ():
                self._kill(e, row)                                     # '看起来浮夸，回到刚才那种大小'
            if topic and topic.text and not any(f.objects or f.attribute for f in c.fields) and re.search('回|恢复|还原|退|改|换', c.compact):
                self._keep(row, c, (), topic.text+'：'+_trimmed(row))
                return True
            return False
        if not last or len(last) > 1 and 'all' not in c.kinds:
            return False
        for f, _ in last:
            self._replace(row, f)
        self._each(row, c, [(f, '', [e.row]) for f, e in last])
        return True

    def _cancel(self, row, c):
        """'边框撤掉', '旧的 86 不再算', '前面那个作废'. A ban such as '不要挡住峰' names no earlier requirement and stays one."""
        at = next(i for i, t in enumerate(c.words) if t.kind == 'cancel')
        after = {t.kind for t in c.words[at+1:]}
        if 'text' in after and any(t.kind in _SPOKEN for t in c.words[:at]) or after & {'change', 'delta'} and not c.facts or any(t.kind == 'point' and t.text[0] in '别其' for t in c.words[at+1:]):      # '先不要移动它', '别添别的文字'
            return False
        if 'text' in after and not c.fields and 'text' not in {t.kind for t in c.words[:at]} and c.compact.strip('.!;,')[-1:] != '了':
            return False                                               # '其余都不要挪'
        if {'point', 'add'} <= after and not any('add' in e.clause.kinds for e in self.live[-9:]):
            return False                                               # '正中央留缝', then '别把它补上'
        if re.search('继续|什么[也都]', c.body):                         # '这一列继续删', '什么也别放' withdraw nothing
            return False
        lost, values = [f for _, _, facts in self.changed for f in facts], [f.value for f in c.facts]
        if c.fields and all(g.objects == {'图'} and not g.attribute and len(g.words) < 2 for g in c.fields) and 'text' in {t.kind for t in c.words[at+1:]}:
            return False                                               # '别转图'
        if not values and (c.words[at].text == '不是' and (c.fields or 'point' in c.kinds) or not c.fields and not c.kinds & {'old', 'vague', 'point', 'all'} and c.words[-1].kind in ('set', 'change', 'add') and c.compact.strip('.!;,')[-1:] != '了'):
            return False                                               # '那不是图上的时标', '别选'
        if values:
            repeats = any(same(v, f.value) for v in values for f in lost)
            if repeats and not c.fields:                               # '图注用 12 pt，别再用 9 pt 了' leaves the 9 pt of the legend alone
                return self._gone(row)
            fits = lambda e, f: any(same(v, f.value) for v in values) and (not c.fields or any(_close(g, f.field) for g in c.fields) or e.row['message'] == row['message'])
            targets = [(e, f) for e in self.valued for f in e.facts if fits(e, f)]
            if not targets and c.fields:
                targets = [(e, f) for e in self._elsewhere(row, c.fields) for f in e.facts if fits(e, f)]
            if not c.fields:
                last = max((e.row['message'] for e, _ in targets), default=None)
                targets = [t for t in targets if t[0].row['message'] == last]
            for e, f in targets:
                self._kill(e, row, f)
            if targets or repeats:
                return self._gone(row)
            if c.words[at].text == '不是':                              # '用下三角，不是上三角'
                return self._part(row)
            if not c.fields and values[0].kind not in ('words', *_NUMBERS) and not re.search('再|了$|[旧原]', c.compact.strip('.!;,')):
                return False                                           # '别用红色'
            if not c.fields and values[0].kind != 'words':             # '用 8.5 磅，别再用 6 磅了': the second half repeats the first
                fresh = any(alike(v, f.value) for v in values for e in self.valued if e.row['message'] == row['message'] for f in e.facts)
                return self._part(row) if fresh else self._open(row, _DANGLING)
            row['entry'] = self._enter(Entry(row, c, c.facts))         # '图宽不要 180 mm 了，改为 87 mm': it lends its name
            row['entry'].ban = True
            return True
        generic = not c.fields and not c.styles and not c.kinds & {'text', 'quoted', 'hue', 'place', 'stroke', 'font'} and not re.search('(?:最后|第)[一二两三四五六七八九十]', c.body) and not any(t.kind == 'name' and len(t.text.strip()) > 1 and not re.fullmatch(_THING, t.text.strip()) for t in c.words) and not re.match('(?:文字|字样)', c.body.strip())
        if (generic and 'all' not in c.kinds or 'old' in c.kinds) and (self.cancelled or self.changed and (generic or any(_close(g, f.field) for g in c.fields for f in lost))):
            return self._gone(row)
        recent = self.live[-400:]
        own = [e for e in recent if e.row['message'] == row['message'] and _firm(e) and e.clause.kinds & {'set', 'change', 'add'} and not e.clause.kinds & {'cancel', 'keep'}]
        if own and 'old' in c.kinds:
            return self._gone(row)                                     # '标尺改标 2 µm，原来的数字别留下'
        newest = max((e.row['message'] for e in recent if e.row['message'] != row['message']), default=None)
        last = own or [e for e in recent if e.row['message'] == newest]
        last = [e for e in last if _firm(e)] or last
        together = len({e.row['sentence']['offset'] for e in last}) == 1 and all(map(_firm, last))
        if not generic:
            loose = 'text' not in after or c.compact.strip('.!;,')[-1:] == '了'                               # '阴影效果取消' speaks of the shadow, '先不要建文件夹' only forbids
            targets = self._about(c, recent, loose) or self._about(c, self._elsewhere(row, c.fields), loose)
            if not targets and re.match('文字|字样', c.body.strip()):     # what was written: '旁边写 n.s.'
                targets = [e for e in last if re.search('写|注明|标[上注成为出]|[“"`]', e.clause.body)]
            if not targets and len(last) == 1 and c.words[0].kind == 'point' and (sure := _hints(c, last[0])) is not None:
                if not sure:
                    last[0].doubt = row                                # '那行文字拿掉'
                    return self._gone(row)
                targets = last
            if re.search('别加|不(?:要|用)?加', c.compact):
                targets = [e for e in targets if not e.facts or 'add' in e.clause.kinds or any(g.words and g.words in e.clause.compact for g in c.fields)]
            bans = [e for e in targets if not e.facts and _firm(e) and 'cancel' in e.clause.kinds]
            targets = [e for e in targets if e not in bans]
            if bans and not targets and bans[-1].chat is self:         # '网格线不要了', '不要网格线': said again, not taken back
                bans[-1].back(row)
                return self._part(row)
            lists = [e for e in targets if not e.facts and len(e.clause.fields) > 1]
            targets = [e for e in targets if e not in lists]
            for e in lists:                                            # '保留 A、B、C 三列' and 'C 也不用了'
                e.note = '后来又说「'+_trimmed(row)[:60]+'」'
            if not targets and any(map(_firm, lists)):
                return self._gone(row)
            counts = lambda k: {(float(n) if n[0].isdigit() else _han(n), unit) for n, unit in re.findall(rf'({_NUM}|{_HANNUM})\s*({_COUNTED})', k.body)}
            if counts(c):                                              # '一条趋势线不用加了' leaves '请加两条趋势线' open
                targets = [e for e in targets if not counts(e.clause) or counts(c) & counts(e.clause)]
        elif not c.kinds & {'old', 'point', 'vague', 'all'} and (not together or c.words[at].text == '算了' or self.replies.get(self.turn, asking=True) or any(r['act'] == 'suggest' for r in self.replies.get(self.turn))):
            # '算了', '不用了': no, thank you
            row['settled'] = 'part' if self._offers() or self.asked else _DANGLING
            self._heard = []
            self.declined.add(self.turn)
            return True
        elif c.words[at].text == '不是':
            for e in last if together else ():
                e.doubt = row                                          # '啊不是，先把整张清单搁着'
            return bool(last and together) and self._part(row)
        elif together and len(last) > 1 and 'point' in c.kinds and 'all' not in c.kinds and not re.search('两|几|些|们|都|全', c.body):
            for e in last:                                             # '这项不要了' after two things: which one?
                e.doubt = row
            return self._gone(row)
        elif len(last) == 1 or together or last and ('all' in c.kinds or re.search('两|几|些|们', c.body)):
            targets = last
        else:
            return self._open(row, _DANGLING)
        for e in targets:
            for f in [f for f in e.facts if any(g.attribute and _close(g, f.field) for g in c.fields)] or [None]:
                self._kill(e, row, f)
        for e in targets:
            self._with_it(e, row)
        if targets and not generic and all(not e.facts and 'keep' in e.clause.kinds for e in targets):
            return bool(self._keep(row, c, (), _trimmed(row)))         # what was only to be left alone is to go
        if any(b.by is e.row and 'cancel' in b.clause.kinds for e in targets if not e.facts for b in self.entries):
            return bool(self._keep(row, c, (), _trimmed(row)))         # '图例不要边框', '图例加上边框', and once more '图例不要边框'
        if not targets and 'old' in c.kinds and all(not f.objects and re.fullmatch('(?:.{0,2}(?:值|数|数字|读法|写法|说法|位置|设置))?', f.words) for f in c.fields) and (self.changed or any(entries(r) or d.former for r, d in self.now)):
            return self._gone(row)                                     # '改 108 mm，之前的宽度不再用'
        if not targets and self._about(c, [e for e, _, _ in self.changed], True):
            return self._gone(row)                                     # '文字先撤掉，括号也不要了'
        if any(_shared(g.words, fold(r['quote'])) > 1 for g in c.fields if not targets for r in self.replies.get(self.turn)):
            return False                                               # '括号方案不用' declines what the assistant proposed
        if not targets and (c.fields or 'text' in c.kinds) and not c.facts and _STEP_BACK.search(c.body) and _GONE.search(c.compact.strip('.!;,')) and not any(f.objects or f.attribute for f in c.fields):
            near = [e for e in self.live[-9:] if e.row['turn'] == self.turn-1 and e.row['act'] != 'other' and not e.note]
            if len(near) == 1:                                         # '撤回这次上色' after '斜线填充换成红褐色'
                near[0].doubt = row
                return self._part(row)
            for e in near:
                e.note = '后来又说「'+_trimmed(row)[:60]+'」，请核对是不是指这一条'
        return bool(targets) and self._gone(row)

    def _gone(self, row):
        self.cancelled = True
        return self._part(row)

    @staticmethod
    def _about(c, entries, loose=False):
        """The entries about the things a clause names. '图例取消' ends its place and its font size alike."""
        if c.styles:
            entries = [e for e in entries if c.styles & e.clause.styles]
        if not c.fields:
            return entries if c.styles else []
        hits = set()
        for g in c.fields:
            rest = entries
            if g.attribute:
                hits.update(id(e) for e in entries if e.facts and any(_close(g, f.field) > 1 and (f.field.attribute or f.value.kind in (_KIND_OF.get(g.attribute, f.value.kind), 'words')) for f in e.facts))
                rest = [e for e in entries if not e.facts]
            if g.objects:
                hits.update(id(e) for e in rest if (g.objects != {'图'} or len(g.words) != 1) and any(g.objects <= f.objects and (not g.words or g.words in f.text) for f in [f.field for f in e.facts] or e.clause.fields))
            elif len(g.words) > 1:                                     # the whole name, or half of it
                need = max(2, -(-len(g.words)//(1+loose)))
                for piece in {g.words[i:i+need] for i in range(len(g.words)-need+1)}:
                    hits.update(id(e) for e in rest if piece in e.clause.compact)
                if loose:
                    hits.update(id(e) for e in rest if set(g.words) <= e.clause.letters)
        return [e for e in entries if id(e) in hits]

    def _back_to(self, row, c):
        """'外沿先做折角', '外沿应该圆滑一些' and then '还是折角'. The words tell which one is meant."""
        m = re.fullmatch('(?:那|那就|就)?(?:还是|依旧|依然|仍然?)(?:用|做|要|按|选)?([\u3400-\u9fff]{2,8})', c.compact.strip('.!;,'))
        old = m and next((e for e in reversed(self.entries) if m[1] in e.clause.compact and _firm(e) and e.row['message'] != row['message']), None)
        said = [e for e in self.live if old and e is not old and e.row['message'] > old.row['message'] and _firm(e) and any(len(f.words) > 1 and f.words in old.clause.compact or f.objects and any(f.objects == g.objects for g in old.clause.fields) for f in e.clause.fields)]
        said += [e for e in self.live if old and e is not old and e.row['message'] > old.row['message'] and e not in said and _firm(e) and any(_shared(f.words, old.clause.compact) > 1 for f in e.clause.fields)]
        if len(said) != 1:
            return False
        self._kill(said[0], row)
        if old.live:
            old.back(row)
            return self._part(row)
        return bool(self._keep(row, c, old.facts, old.text or _trimmed(old.row), [old.row]))

    def _with_it(self, gone, row):
        """'画误差棒，帽长 0.36 mm', '加一个对照表，放在附录前': what only says how goes together with the thing."""
        same_ = [e for e in self.live if e.row['message'] == gone.row['message'] and e.row['sentence'] is gone.row['sentence'] and e.row['offset'] > gone.row['offset']]
        whole = frozenset().union(*(f.objects for f in gone.clause.fields))
        for e in sorted(same_, key=lambda e: e.row['offset']):
            objects = frozenset().union(*(f.objects for f in e.clause.fields))
            first = next((t.kind for t in e.clause.words), '')
            if not (objects == {'帽'} and '误差棒' in whole or not objects and (first in ('set', 'place', 'side') or _PUTS.match(e.clause.body))):
                break
            self._kill(e, row)

    def _stay(self, row, c):
        """'图高不变', '另外两项别动': no new requirement, but a confirmation of those that stand."""
        if c.words[-1].kind != 'keep' and (c.words[0].kind != 'keep' or c.styles):
            return False
        known = False
        if not c.fields:
            answers = not c.kinds & {'point', 'all'} and (self.replies.get(self.turn, asking=True) or any(r['act'] == 'question' for r, _ in self.said))
            return 'text' not in c.kinds and not answers and any(e.facts or e.row['act'] != 'other' for e in self.live) and self._part(row)
        for g in c.fields:
            targets = [e for e in self.valued if any(_close(g, f.field) > 1 for f in e.facts)] or [e for e in self._about(c, self.live[-400:]) if e.row['act'] != 'other' and not e.clause.removes]
            if not targets and g.attribute:                            # '那个毫米间距别改', '单位标签照旧'
                targets = [e for e in self.valued if any(f.field.attribute == g.attribute and _close(g._replace(words=''), f.field) > 1 for f in e.facts)]
            gone = [e for e in targets if g.words and not g.objects and (verb := next((t for t in e.clause.tokens if t.kind == 'change'), None))
                    and g.words in e.clause.body[:verb.start] and g.words not in e.clause.body[verb.end:]]
            for e in gone:                                             # '圆头还是留着' after '圆头改成尖角'
                self._kill(e, row)
            if gone:
                return bool(self._keep(row, c, (), _trimmed(row)))
            known |= bool(targets)
            for e in targets:
                if e.row['message'] < row['message'] and not any(b is row for b in e.backs):
                    e.back(row)
        return known and self._part(row)

    def _order(self, row, c):
        """Anything else that is wanted. It is kept so that a later '那条线撤掉' finds it."""
        text = c.plain
        if not c.words:
            return
        row['act'] = c.order(row['act'], bool(row['ops'])) if row['sentence']['quote'].rstrip()[-1:] not in (':', '：') else 'other'
        twin = next((e for e in reversed(self.live[-400:]) if not e.facts and e.clause.compact == c.compact and e.row['act'] != 'other'), None) if row['act'] != 'other' else None
        if twin:                                                       # word for word what was said before
            twin.back(row)
            self._part(row)
        elif row['act'] in ('require', 'revise', 'keep', 'cancel', 'other') and (c.fields or c.styles):
            things = frozenset().union(*(f.objects for f in c.fields))
            if row['act'] != 'other' and 'cancel' not in c.kinds and ('add' in c.kinds or c.styles):
                for e in [e for e in self.live[-400:] if not e.facts and 'cancel' in e.clause.kinds and e.row['message'] != row['message'] and _firm(e)]:
                    if c.styles == e.clause.styles and [f[:3] for f in c.fields] == [f[:3] for f in e.clause.fields]:
                        self._kill(e, row)                             # '还是加上网格线' after '网格线不要了'
            if row['act'] != 'other' and (_SPOTS.search(text) or _ALONE.search(text)):
                self._displace(row, _placed(c) or things)
            subject = self._subject(row) if 'change' in c.kinds and row['act'] != 'other' and not things else None
            if not subject and not c.facts and _MOVES.match(text) and (last := [e for e in self.live[-40:] if e.row['message'] != row['message']]):
                for e in last:
                    if e.row['message'] == last[-1].row['message'] and not e.note:
                        e.note = '后来有一句改动没有说明是哪一项，请先核对'
                self._open(row, _AMBIGUOUS)                            # '挪到下一轮'
            elif subject:
                self._displace(row, subject.objects or frozenset({subject.words}))
                for e in [e for e in self.live[-40:] if e.row['message'] != row['message'] and not e.facts and _firm(e) and not subject.objects and _shared(subject.words, e.clause.compact) > 1]:
                    e.doubt = row
                self._keep(row, c, (), subject.text.strip(' ：:')+'：'+_trimmed(row))
            else:
                row['entry'] = self._enter(Entry(row, c))
                for e in [e for e in self.live[-40:] if e.row['message'] != row['message'] and not e.facts and _firm(e)] if re.match('[^,.;]{1,8}还是(?!用|按|原|照|不)', text) else ():
                    if any(g.objects and g.objects == f.objects for g in c.fields[:1] for f in e.clause.fields[:1]):
                        e.doubt = row
        if row['act'] in ('require', 'cancel') and 'settled' not in row and not c.fields and not c.styles and _DIRECT.match(text):
            self._keep(row, c, (), _trimmed(row))                      # '别帮我删' names nothing, but it is an order
        self.cancelled |= row['act'] != 'other' and bool(_REMOVES.search(text)) and not _ASKS.search(text)

    def _spared(self, row, c):
        """'旧提醒删掉', then '旧提醒先别删'."""
        for e in [e for e in self.live[-400:] if e.row['message'] != row['message'] and e.clause.removes and not e.facts]:
            if any(f.words and _shared(f.words, e.clause.compact)*2 >= len(f.words) or f.objects & g.objects for f in c.fields for g in e.clause.fields or [_NOWHERE]):
                if len(e.clause.fields) < 2:
                    self._kill(e, row)
                else:
                    e.note = '后来又说「'+_trimmed(row)[:60]+'」'

    def _displace(self, row, things):
        """'箭头指向颗粒中心', then '箭头停在边缘'. '断口两侧各放一个箭头', then '箭头只保留右侧那只'."""
        for e in [e for e in self.live if not e.facts and e.row['message'] != row['message'] and e.row['act'] not in ('other', 'cancel') and _SPOTS.search(e.clause.body)]:
            if (placed := _placed(e.clause)) and placed <= things and not things-placed-{'左', '右', '上', '下'}:
                self._kill(e, row)

    def proposals(self):
        """What the assistant proposed and nobody took up: '图例字号用 11 pt' when the answer was '图注还是 7 pt'."""
        entries, decided, seen = sorted(self.entries, key=lambda e: e.row['turn']), set(), set()
        for turn, row in self.replies.proposals():                     # the newest first
            while entries and entries[-1].row['turn'] >= turn:
                e = entries.pop()
                decided.update(f.field for f in (*e.facts, *e.clause.facts))
            if turn in self.declined or row['quote'] in seen:
                continue
            facts = [f for part in re.split('[，,；;]', row['quote']) for f in _read(part).facts if _concrete(f.field) and f.value.kind != 'words']
            if any(all(_close(d, f.field) < 2 and _close(f.field, d) < 2 for d in decided) for f in facts):
                seen.add(row['quote'])
                yield row


def _placed(c):
    """What is put somewhere: the arrow in '箭头停在边缘'."""
    m, things = _SPOTS.search(c.body), frozenset()
    for part in ([t for t in c.words if t.end <= m.start()], c.words) if m else ():
        things = things or _field([t for t in part if t.kind in _SPOKEN], c.raw).objects
    words = _field([t for t in c.words if m and t.end <= m.start() and t.kind in _SPOKEN], c.raw).words
    return things or frozenset({words} if len(words) > 1 else ())


def _shared(name, text):
    """The longest piece of the name that the text has: 'ref 标记' and '标一个 ref'."""
    return next((n for n in range(len(name), 1, -1) if any(name[i:i+n] in text for i in range(len(name)-n+1))), 0)


def _joined(topic, field):
    """'刻度字形还没选。' '想用哪一类字体？' asks for the font of the ticks."""
    if topic.attribute == '位置' and field.attribute == '间距':          # '箭头位置还没写。' '离折点多远？'
        return Field(topic.objects, '间距', '', re.sub('的?位置.*$', '', topic.text)+field.text)
    if field.objects or not topic.objects or topic.attribute and field.attribute and topic.attribute != field.attribute:
        return field
    name = topic.text if topic.attribute or field.text in topic.text else re.sub('字$', '', topic.text)+field.text
    return Field(topic.objects, field.attribute or topic.attribute, topic.words, name)


def asks(row, user):
    """The things a question is about and the choices it offers."""
    found = []
    for m in re.finditer('[^,;?]+', re.sub('[,;](?=\\s*(?:还是|或者?(?!许)))', ' ', fold(row['quote'][:600]))):
        part = row['quote'][m.start():m.end()]
        ways = [_read(way) for way in re.split(r'还是|或者?(?!许)|\bor\b', part)]
        first, options, at = ways[0], [f.value for f in ways[0].facts], 0
        if _WHICH.match(m[0]) or any(c.fields and c.fields[-1].attribute and not c.facts for c in ways[1:]):
            continue                                                   # '是字号、线宽还是透明度？' asks for the name of a number
        fields = list({f.field.text: f.field for f in first.facts if _named(f.field)}.values())
        if not fields:                                                 # '端帽做方形', '主标题需要多少磅': the thing stands before the verb
            verbs, names = [[t for t in first.tokens if t.kind in kinds] for kinds in (('set', 'change'), ('object', 'named', 'side'))]
            if not names and verbs and re.search('多[大宽高长粗细少]|多少|几', m[0]):
                names = [t for t in first.tokens if t.kind == 'text' and t.end <= verbs[-1].start]
            at = verbs[-1].start if verbs and any(t.end <= verbs[-1].start for t in names) else names[-1].end if names else 0
            fields = [f for f in map(first.name, first.split([t for t in first.tokens if t.end <= at])) if _named(f)]
        for c in ways[bool(options):]:
            words = [t for t in c.words if t.start >= (at if c is first else 0) and t.kind not in ('set', 'change', 'keep')]
            text = c.raw[words[0].start:words[-1].end].strip() if words else ''
            options += [f.value for f in c.facts] or ([Value('words', text, 'words', (re.sub(r'\s', '', fold(text)),), 0, 0)] if text else [])
        options = options if len(ways) > 1 or len(options) > 1 else []
        if user and len(ways) == 1 and _NO_CHOICE.search(m[0]):         # '临时门卡下午去哪儿领？' asks for no value
            continue
        if options or (fields or not user) and _OPEN.search(m[0]):
            found.append(Ask(fields, options, row, user, first.label))
    return found


def _listed(rows):
    """The settings in a list of them. One '备注：明天下雨' alone, or what was observed in an experiment, is none."""
    found = [r for r in rows if (m := _SPEC.match(fold(wording(r)))) and not r.get('pasted') and not _NO_SETTING.search(m[1]) and not re.search('[我你他她]|了$', m[2]) and not re.fullmatch(r'\s*(?:[-*•·]\s*)?`[^`]*`[\s.;,]*', fold(wording(r)))]
    return {id(r) for r in found} if len(found) > 1 else set()


def mentions(rows):
    """The things these clauses speak of, in all the words we know for them."""
    fields = {f for row in rows for f in _read(wording(row)).fields}
    things = {x for f in fields for x in (*f.objects, f.attribute) if x}
    return things | {w for w, known in _NAMES.items() if things.intersection(known)} | {w for f in fields if len(f.words) > 1 for w in (f.words, f.words[-2:])}


def _narrates(c):
    return c.narrates


def _told(c):
    return bool(_NARRATES.search(c.plain) or _THINKS.search(fold(c.raw)) or _LOOKS.search(c.plain) and not _ORDERS.search(c.plain)) and not re.match('(?:别|不要|请|先把)', c.plain)


def _tells(c):
    """It reports, complains, asks or leaves something open."""
    text = _ENOUGH.sub('', c.plain)
    return bool(any(p.search(text) for p in (_COMPLAINT, _TOLD, _PAST, _STANDS, _OPTIONS, _ASKS, _DID, _MERELY)) or _narrates(c) or _OWN.match(text) or _DESCRIBES.match(text) or c.kinds & {'undecided', 'unsure'} or 'old' in c.kinds and 'keep' not in c.kinds)


def _hints(c, entry):
    """'那圈去掉' may mean what was said last, '那道横向参考线去掉' only if that has something to do with a line."""
    if not c.fields and any(t.kind == 'name' and len(t.text.strip()) > 1 for t in c.words):
        return False
    if any(f.attribute for f in c.fields) and not any(f.objects or f.words for f in c.fields):      # '这项格式去掉'
        return any(f.attribute == g.field.attribute for f in c.fields for g in entry.facts)
    if all(len(f.words) < 2 and not f.objects for f in c.fields) or any(_shared(f.words, entry.clause.compact) or f.objects & g.objects for f in c.fields for g in entry.clause.fields or [_NOWHERE]):
        return True
    return False if all(re.search(_THING+'$', f.words) and not f.objects for f in c.fields) else None


def _firm(entry):
    """It is shown as a requirement, not only listed as something that was said."""
    return isinstance(entry.row.get('settled'), Entry) or entry.row['act'] != 'other'


def entries(row):
    """The requirements that a clause states."""
    found = [*(row.get('also') or [row.get('settled') or row.get('entry')]), *row.get('extra', ())]
    return [e for e in found if isinstance(e, Entry)]


def read(rows, replies, chosen):
    """Settle the clauses of the sessions of one project, in their order. replies: path -> what the assistant said there; chosen: the paths a draft is about.

    Each row gets 'settled': an Entry, 'part' (said by another item) or a note why it stays open. 'also' lists the entries when one answer
    settles several things; 'entry' is an order as it was written. -> the proposals of the assistant that are still open"""
    chats = {}
    for path in replies:
        chats[path] = Chat(replies[path], chats, path in chosen)
    for (path, _), said in groupby(rows, key=lambda s: (s['path'], s['message'])):
        said = list(said)
        (chats[path].pore if said[0].get('pasted') else chats[path].hear)(said)
    for path in chosen:
        chats[path].close()
    offered = [row for path in chosen for row in islice(chats[path].proposals(), 5)]
    for chat in chats.values():                                        # an item must not keep the whole project in memory
        for e in chat.entries:
            e.chat = None
    chats.clear()
    return offered
