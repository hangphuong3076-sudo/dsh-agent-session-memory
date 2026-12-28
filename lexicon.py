"""Topics people ask about and the concrete values that answer them. Shared by search and statement rules."""
from collections import namedtuple
from functools import lru_cache
import re

HAN = '\u3400-\u9fff'
_YES_NO = ('是否', '能否', '可否', '能不能', '可不可以', '要不要', '需不需要', '用不用')
_ONLINE = ('联网', '连网', '上网', '外网', '连外网', '访问外网')
# Going without it, and the character that would turn the phrase into a question: 能不能联网.
_WITHOUT = {'不': '', '不能': '能', '不可以': '可', '不要': '要', '不需要': '需', '不用': '用', '不得': '', '不准': '', '不许': '', '不允许': '', '禁止': '', '无需': '',
            '无法': '', '不让': ''}

# ask:    words that name the topic without deciding anything
# values: canonical value -> spellings. With number=True the spellings are units and the value is '<number> <unit>'
# probe:  index tokens that every message with a value contains ('*' = prefix), where they differ from the spellings
TOPICS = {
    'format': dict(label='输出格式', kind='set',
        ask=('格式', '文件类型', '扩展名', '后缀', '什么文件', '哪种文件', '哪类文件', '交什么', 'format', 'file format', 'file type', 'file extension'),
        values={'SVG': ('svg',), 'PNG': ('png',), 'PDF': ('pdf',), 'TIFF': ('tiff', 'tif'), 'EPS': ('eps',), 'JPG': ('jpg', 'jpeg'),
                'WEBP': ('webp',), 'GIF': ('gif',), 'BMP': ('bmp',), 'EMF': ('emf',), 'CSV': ('csv',), 'TSV': ('tsv',),
                'XLSX': ('xlsx', 'xls', 'excel'), 'DOCX': ('docx', '.doc', 'word', 'word document', 'word file'),
                'PPTX': ('pptx', 'ppt', 'powerpoint'), 'JSON': ('json',), 'JSONL': ('jsonl', 'ndjson'), 'YAML': ('yaml', 'yml'),
                'XML': ('xml',), 'TXT': ('txt', '纯文本'), 'MARKDOWN': ('markdown', '.md', 'md'), 'HTML': ('html', 'htm'),
                'LATEX': ('latex', '.tex', 'tex'), 'ZIP': ('zip', '压缩包'), 'MP4': ('mp4',)}),
    'network': dict(label='联网与部署', kind='single',
        ask=('联网方式', '联网要求', '联网权限', '联网条件', '网络要求', '网络环境', '网络权限', '网络条件', '部署方式', '部署环境', '部署要求',
             '部署在哪', '部署到哪', '怎么部署', '如何部署', '运行环境', 'network access', 'internet access', 'deployment',
             *(a+b for a in _YES_NO for b in (*_ONLINE, '离线', '上云')),
             *(a+b+'吗' for a in ('需要', '可以', '能', '要') for b in (*_ONLINE, '离线', '上云'))),
        values={'离线': ('离线', '脱机', '断网', '单机', '本地', '无网络', '没有网络', 'offline', 'on-device', 'on-premise', 'air-gapped',
                        *(a+b for a in _WITHOUT for b in _ONLINE)),
                '云端': ('云端', '云服务', '云模型', '云平台', '云主机', '云计算', '公有云', '上云', '在线', '远程服务', 'cloud', 'online', 'saas', *_ONLINE)},
        probe=('离线', '脱机', '断网', '单机', '本地', '无网络', '没有网络', 'offline', 'on-device', 'on-premise', 'air-gapped', '云端', '云服务', '云模型',
               '云平台', '云主机', '云计算', '公有云', '上云', '在线', '远程服务', 'cloud', 'online', 'saas', '联网', '连网', '上网', '外网')),
    'budget': dict(label='预算与成本', kind='single', number=True,
        ask=('预算', '经费', '成本', '费用', '花费', '开销', '开支', '价格', '价位', '报价', '多少钱', '花多少', 'budget', 'cost', 'price', 'expense',
             'funding', 'how much money', 'how much can we spend'),
        values={'元': ('元', '块钱', '人民币', 'rmb', 'cny'), '万元': ('万元', '万块', '万人民币'), '美元': ('美元', '美金', 'usd')},
        probe=('元*', '块*', '万元', '百元', '千元', '十元', '万块', '百块', '千块', '块钱', '人民币', '美元', '美金', 'rmb', 'cny', 'usd', '预算', '经费', '成本', '费用', '报价')),
    'dpi': dict(label='分辨率', kind='single', number=True,
        ask=('分辨率', '清晰度', 'dpi', 'ppi', 'resolution'),
        values={'DPI': ('dpi', 'ppi')},
        # '300dpi' is a single index token.
        probe=('dpi', 'ppi', *(f'{n}dpi' for n in (72, 96, 100, 120, 144, 150, 200, 220, 240, 250, 300, 350, 400, 450, 500, 600, 720,
                                                   800, 900, 1000, 1200, 1440, 2400, 4800)))),
    'deadline': dict(label='截止时间', kind='single',
        ask=('截止', '截止日期', '截止时间', '期限', '截稿', '交稿', '死线', '到期', '最晚什么时候', '最迟什么时候', '交付时间', '提交时间', 'deadline',
             'due date', 'ddl', *(a+b for a in ('什么时候', '何时', '几号', '哪天') for b in ('交', '提交', '要', '给', '发', '投稿', '上线', '完成', '截止'))),
        values={},
        probe=('截止', '截稿', '交稿', '期限', '最晚', '最迟', '不晚', '不迟', '赶在', '前', '前交', '前提', '死线', 'deadline', 'ddl', 'due',
               *(a+b for a in '一二三四五六日天末底初号晚上午点半周月' for b in '前之以交提投'),
               'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul',
               'aug', 'sep', 'oct', 'nov', 'dec', 'january', 'february', 'march', 'april', 'june', 'july', 'august', 'september', 'october',
               'november', 'december')),
    'length': dict(label='篇幅', kind='single', number=True,
        ask=('字数', '页数', '篇幅', '多少字', '几个字', '几千字', '几百字', '多少页', '几页', '多少词', '多长', 'word count', 'word limit',
             'page count', 'page limit', 'how many words', 'how many pages'),
        values={'字': ('字', '个字', '汉字'), '词': ('词', '个词', '单词', '个单词', 'words'), '页': ('页', 'page', 'pages')},
        probe=('字*', '个字', '汉字', '百字', '千字', '万字', '词*', '个词', '单词', '页*', *(n+'页' for n in '二两三四五六七八九十'), 'words', 'page', 'pages')),
    'language': dict(label='语言', kind='single',
        ask=('语言', '语种', 'language'),
        values={'中文': ('中文', '汉语', '简体中文', 'chinese'), '英文': ('英文', '英语', 'english'), '日文': ('日文', '日语', 'japanese'),
                '双语': ('双语', '中英双语', '中英文', '中英对照', 'bilingual')}),
    'delivery': dict(label='交付与推送', kind='set',
        ask=('交付方式', '交付渠道', '提交方式', '提交渠道', '投稿渠道', '发布渠道', '发布方式', '怎么交', '如何交', '交给谁', '发给谁', '发到哪',
             '交到哪', '传到哪', '放到哪', '提交到哪', '推送到哪', '发布到哪', '上传到哪'),
        values={'推送': ('推送', 'git push', 'push'), '发布': ('发布', '发版', '上架', 'publish', 'release'),
                '交付': ('交付', '递交', 'deliver', 'hand in'), '上传': ('上传', 'upload'), '邮件': ('邮件', '邮箱', 'email', 'e-mail')}),
    'meeting': dict(label='会议时间', kind='single',
        ask=('开会时间', '会议时间', '开会安排', '会议安排', '哪天开会', '哪一天开会', '什么时候开会', '几点开会', '会期', '开会', '会议',
             'meeting time', 'when is the meeting', 'when to meet', 'meeting schedule'),
        values={'周一': ('周一', '星期一', '礼拜一'), '周二': ('周二', '星期二', '礼拜二'), '周三': ('周三', '星期三', '礼拜三'),
                '周四': ('周四', '星期四', '礼拜四'), '周五': ('周五', '星期五', '礼拜五'), '周六': ('周六', '星期六', '礼拜六'),
                '周日': ('周日', '周天', '星期日', '星期天', '礼拜日', '礼拜天'),
                '下周一': ('下周一', '下星期一', '下礼拜一', '下个周一', '下个星期一'), '下周二': ('下周二', '下星期二', '下礼拜二', '下个周二', '下个星期二'),
                '下周三': ('下周三', '下星期三', '下礼拜三', '下个周三', '下个星期三'), '下周四': ('下周四', '下星期四', '下礼拜四', '下个周四', '下个星期四'),
                '下周五': ('下周五', '下星期五', '下礼拜五', '下个周五', '下个星期五'), '下周六': ('下周六', '下星期六', '下礼拜六', '下个周六', '下个星期六'),
                '下周日': ('下周日', '下周天', '下星期日', '下星期天', '下礼拜日', '下礼拜天', '下个周日', '下个周天'),
                '上午': ('上午', '早上', '早晨', '清晨', '午前'), '下午': ('下午', '午后'), '晚上': ('晚上', '晚间', '夜里', '夜晚'),
                '中午': ('中午', '正午', '晌午'), '凌晨': ('凌晨', '半夜')},
        probe=('开会', '会议', '会期', '周一', '周二', '周三', '周四', '周五', '周六', '周日', '上午', '下午', '晚上', '中午', '凌晨')),
}

# Inside these longer words the spelling means something else: (not before, not after).
_OTHER = {
    '格式': ('', '化|塔'), 'format': ('', 'ion|ive'), '后缀': ('', '树|数组|表达式|词'), '交什么': ('提', ''), '怎么交': ('', '叉|流|换|互|通|易'), '如何交': ('', '叉|流|换|互|通|易'),
    '成本': ('计算', '函数|地|机|人|次|周|月|文|科|校'), '开销': ('计算|内存|时间|性能|通信|系统|额外', ''), 'cost': ('', r'\s*function'),
    '分辨率': ('能量|空间|时间|角度|光谱|质量|动量|温度|深度', ''), 'resolution': ('energy |spatial |time |temporal |angular |spectral |mass ', ''),
    '截止': ('', '频率|电压|波长|角|能|区|阀'), '多长': ('', '时间'),
    '语言': ('编程|程序|自然|大|脚本|标记|机器|汇编|查询|建模|高级', '模型|处理|学|特性|服务|包'),
    'language': ('programming |natural |large |query |markup ', r'\s+(?:model|processing)'),
    '本地': ('到|至|回', '仓库|分支|时间|文件|路径|目录|存储|磁盘|硬盘|盘|变量|缓存|端口|地址|化(?!部署)|人|区|方|提交|修改|改动|副本|备份|代码|环境'
                       '|测试|调试|预览|开发|编译|构建|安装|服务器|主机'),
    '在线': ('', '性|段|圈|路'), **{b: ('互|物|车|关|马|国', '络|站|页|格|点|友|民|图') for b in _ONLINE},
    **{a+b: (guard, '络|站|页|格|点|友|民|图') for a, guard in _WITHOUT.items() for b in _ONLINE},
    '元': ('', '素|件|组|年|旦|宵|数据|胞|神|函数|方程|回归|材料|化合物|合金|体系|气|音|朝'), '页': ('', '码|面|脚|眉|边|签'),
    **{n+'字': ('', '段|符|节|典|体|幕|母|号|面|串|元|长|库|形|根') for n in ('', '个')}, **{n+'词': ('', '典|条|汇|频|组|性|根|元|云|向量|表|法') for n in ('', '个')},
    '发布': ('', '会|者|人'), 'release': ('', r'\s+notes?'),
}
# A bare weekday inside a deadline or next-week phrase belongs to the date, not to a meeting.
for _day in '一二三四五六日天':
    for _alias in ('周' + _day, '星期' + _day, '礼拜' + _day):
        _OTHER.setdefault(_alias, ('下|上|本|这|个|最晚|最迟|不晚于|不迟于|赶在|截止|期限|到期|死线|截止到|截止于|期限到|期限至|到期日|截止日', ''))
for _day in '一二三四五六日天':
    for _alias in ('下个周' + _day, '下个星期' + _day, '下个礼拜' + _day, '下周' + _day, '下星期' + _day, '下礼拜' + _day):
        _OTHER.setdefault(_alias, ('最晚|最迟|不晚于|不迟于|赶在|截止|期限|到期|死线', ''))
# Everyday English words count only next to Chinese text, 'md' (molecular dynamics) only as a file.
_NEEDS = {'word': rf'(?:(?<=[{HAN}]word)|(?<=[{HAN}] word)|(?=\s?[{HAN}]))', 'md': r'(?=\s?(?:格式|文件|文档|版))'}

# Parts of an asked phrase such as 'which type of file' that say nothing alone.
EVERYDAY = frozenset('文件 类型 时间 日期 方式 要求 权限 条件 环境 渠道 file type access date count limit'.split())
# Words of a question or a conversation that carry no search concept of their own.
QUESTION_WORDS = frozenset('''
什么 什么样 什么时候 为什么 为啥 为何 哪个 哪些 哪种 哪类 哪份 哪版 哪里 哪儿 哪天 哪家 哪一个 哪一版 怎么 怎样 怎么样 怎么办 如何
多少 多大 多长 多久 几个 几种 几次 几份 几号 几点 何时 何处 还是
是否 是不是 要不要 能不能 可不可以 可否 能否 会不会 该不该 需不需要 有没有 用不用 行不行 好不好 对不对
最后 最终 最新 最近 一共 总共 大约 到底 究竟 现在 目前 当前 如今 眼下 后来 之前 以前 之后 以后 当时 那时 那时候 刚才 刚刚 上次 上回 这次 那次 已经 曾经
应该 应当 需要 可以 能够 想要 可能 大概 也许
来着 一下 一些 一点 有点 请问 帮我 帮忙 麻烦 看看 告诉 告诉我 记得 说过 说的 提过 提到 讲过 聊过 谈过 讨论过
有关 关于 相关 进行 要求 那个 这个 那些 这些 那份 这份 那边 这边 那里 这里 我们 你们 他们 咱们 自己
其实 就是 然后 所以 因为 但是 如果 或者 以及 还有
what which who whom whose when where why how is are was were be been do does did can could should would will shall may might must have has had
i we you they he she it its my our your their this that these those there here the a an of for in on at to from by with and or but if then so as
not no about into please tell me us them last latest final finally currently now again ever use used using need needs want many much
'''.split())
# A pair of characters that contains one of these is rarely a word, with one of the separators it never is.
SEPARATORS = frozenset('的了吗呢吧啊呀嘛么哦我你您他她它们这那')
PARTICLES = SEPARATORS | frozenset('地得着过哪谁是就也都还再把被和与及或请要想会能可在有没不让给跟用对从到向为')


Value = namedtuple('Value', 'slot value start end')
_FULL_WIDTH = re.compile('[\uff10-\uff19\uff21-\uff3a\uff41-\uff5a]')

# Every pattern starts with a literal or a character class and checks the left side afterwards, so that a search can
# skip to the first possible character. This is about ten times faster on long messages.
_NUMBER = r'\d(?:\d{0,2}(?:,\d{3})+|\d*)(?:\.\d+)?'
_HAN_NUMBER = r'[一二两三四五六七八九十百千](?<!第.)[一二两三四五六七八九十百千万零〇]*'
_FIRST = _NUMBER.replace(r'\d', r'\d(?<![\da-z_.]\d)(?<!第\d)(?<!第 \d)', 1)
_MONTH, _DAY = '(?:1[0-2]|0?[1-9])', r'(?:3[01]|[12]\d|0?[1-9])'
_NUMERIC_DATE = (rf'\d(?<![\d.]\d)(?:(?<=\d)\d{{3}}\s*[-/.年]\s*{_MONTH}\s*[-/.月]\s*{_DAY}(?!\d)\s*[日号]?'
                 rf'|(?:(?<=1)[0-2]|(?<=0)[1-9]|(?<=[1-9]))(?:\s*月\s*{_DAY}(?!\d)\s*[日号]?|[-/]{_DAY}(?![\d/-]))'
                 r'|(?:(?<=[12])\d|(?<=3)[01]|(?<=0)[1-9]|(?<=[1-9]))\s*[日号])')
_NAMED_DATE = ('这个?(?:周[一二三四五六日天末]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|月[底初末])|本(?:周[一二三四五六日天末]|月[底初末])'
               '|下个?(?:周[一二三四五六日天末]?|星期[一二三四五六日天]|礼拜[一二三四五六日天]|月[底初末]?)|周[一二三四五六日天末]'
               '|星期[一二三四五六日天]|礼拜[一二三四五六日天]|今[天晚]|明[天晚]|后天|月[底初末]|年[底末]')
_ENGLISH_DATE = r'(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}'
_CLOCK = r'(?:\s*(?:上午|下午|晚上|中午|早上|凌晨)?\s*(?:(?:\d{1,2}|[一二两三四五六七八九十]{1,3})\s*(?:[:：]\d{2}|点半?))?)'
_UNTIL = _CLOCK+r'\s*(?:之前|以前|前|截止|截稿|到期|(?:交稿?|提交|投稿)(?!了|过|叉|流))'
_DEADLINE = (rf'(?P<v>{_NUMERIC_DATE}){_UNTIL}', rf'(?P<v>{_NAMED_DATE}){_UNTIL}',
             r'(?:截止|期限|最晚|最迟|不晚于|不迟于|赶在|死线|deadline|ddl)(?:日期|时间)?\s*(?:还|仍)?'
             rf'(?:是|为|到|至|在|改到|改为|改成|延到|推迟到|提前到|[:：])?\s*(?P<v>{_NUMERIC_DATE}|{_NAMED_DATE})',
             rf'(?:by|before|due(?:\s+(?:on|by))?|no later than|clos(?:es|ing)\s+on|deadline(?:\s+is)?:?)\s+(?:next\s+|this\s+)?(?P<v>{_ENGLISH_DATE})\b')
_AMOUNT = (rf'[¥￥]\s*(?P<v>(?P<n>{_NUMBER})(?:\s*(?P<u>万))?)',
           # '3 块' can be pieces and '5 万' anything: they are money next to a word for costs or for a limit.
           *(rf'(?:{near})[^。！？!?\n\d]{{0,8}}?(?P<v>(?P<n>{_NUMBER}|{_HAN_NUMBER})\s*(?P<u>{unit}))(?=$|[\s，。；！？、,.;!?)）]|以|之内|左右|上下|封顶|内(?!容)|的|就|够|吧)'
             for near, unit in (('预算|经费|成本|费用|报价|花', '万|块'), ('超过|控制在|限制在|最多|至多|顶多|不到|低于', '块'))))
_DPI = (r'(?:dpi|ppi)\s*(?:=|＝|:|：|为|是|设为|设成|设置为|调到|改为|改成|至少|不低于)?\s*(?P<v>(?P<n>\d{2,4})(?P<u>))(?!\d)',)


def _fold(text):
    """Lower case and half width without moving any position."""
    low = text.lower()
    if len(low) != len(text):
        low = ''.join(c if len(c.lower()) > 1 else c.lower() for c in text)
    return _FULL_WIDTH.sub(lambda m: chr(ord(m[0])-0xfee0), low)


def _spelled(words, edges=('[a-z0-9_]', '[a-z0-9]-', r'\.')):
    """One alternation for all spellings, the longest first. Latin words need free edges: neither svg2pdf nor json.loads."""
    parts = []
    for word in sorted(set(words), key=lambda w: (-len(w), w)):
        before, after = _OTHER.get(word, ('', ''))
        text = re.escape(word)
        latin = word[0].isascii() and word[0].isalnum()
        text += ''.join(f'(?<!{b}{re.escape(word)})' for b in (*before.split('|'), *(edges if latin else ())) if b)
        if word[-1].isascii():
            text += r's?(?![a-z0-9_])(?![.-][a-z0-9])'
        parts.append(text+(f'(?!{after})' if after else '')+_NEEDS.get(word, ''))
    return '|'.join(parts)


@lru_cache(maxsize=None)
def _ask(slot):
    # Looking ahead finds overlapping names as well: 'which file' and 'file type' in 'which file type'.
    return re.compile(f"(?=({_spelled(TOPICS[slot]['ask'])}))")


@lru_cache(maxsize=None)
def _patterns(slot):
    topic = TOPICS[slot]
    names = {w: value for value, words in topic['values'].items() for w in words}
    if slot == 'deadline':
        sources = _DEADLINE
    elif topic.get('number'):
        # In '80-100 元' the unit belongs to both numbers. A unit may follow its number directly.
        units = _spelled(names, ())
        sources = (rf'(?P<v>(?P<n>{_FIRST}(?:\s*(?:[-~～–—]|至|到)\s*{_NUMBER})?)\s*(?P<u>{units}))',
                   rf'(?P<v>(?P<n>{_HAN_NUMBER})\s*(?P<u>{units}))',
                   *{'budget': _AMOUNT, 'dpi': _DPI}.get(slot, ()))
    else:
        # A format may be a file extension.
        edges = ('[a-z0-9_]', '[a-z0-9]-') if slot == 'format' else ('[a-z0-9_]', '[a-z0-9]-', r'\.')
        sources = (f'(?P<v>{_spelled(names, edges)})',)
    return names, [re.compile(s) for s in sources]


def _date(text):
    if text[0].isascii() and text[0].isalpha():
        return re.sub(r'\s+', ' ', text).title()
    text = re.sub(r'\s', '', text).replace('号', '日')
    text = re.sub('星期|礼拜', '周', text).replace('周天', '周日')
    numbers = [int(n) for n in re.findall(r'\d+', text)]
    if len(numbers) == 3:
        return '{:04}-{:02}-{:02}'.format(*numbers)
    return '{}月{}日'.format(*numbers) if len(numbers) == 2 else text


def _arabic(text):
    total = section = digit = 0
    for c in text:
        if c == '万':
            total, section, digit = (section+digit)*10000, 0, 0
        elif c in '十百千':
            section, digit = section+(digit or 1)*10**('十百千'.index(c)+1), 0
        else:
            digit = '零一二三四五六七八九'.find(c.replace('两', '二').replace('〇', '零'))
    return total+section+digit


def _canonical(slot, names, match):
    if slot == 'deadline':
        return _date(match['v'])
    if not TOPICS[slot].get('number'):
        return names.get(match['v']) or names[match['v'].removesuffix('s')]
    unit = match['u'] or ''
    unit = {'万': '万元', '块': '元', '': '元' if slot == 'budget' else 'DPI'}.get(unit) or names.get(unit) or names[unit.removesuffix('s')]
    numbers = [n.replace(',', '') for n in re.findall(_NUMBER, match['n'])]
    if not numbers:
        count = _arabic(match['n'])
        # 'next page', 'crossroads' and 'in one word' are not lengths.
        if count < (50 if unit in ('字', '词') else 2) and unit != '万元':
            return None
        if unit == '元' and count % 10000 == 0:
            count, unit = count//10000, '万元'
        numbers = [str(count)]
    if len(numbers) == 2 and float(numbers[0]) >= float(numbers[1]):
        numbers = numbers[1:]
    return '-'.join(numbers)+' '+unit


def values_in(text, slots=None):
    """Concrete values in reading order as (slot, value, start, end); start and end are code point offsets."""
    text = _fold(text)
    found = []
    for slot in slots or TOPICS:
        names, patterns = _patterns(slot)
        taken = []
        for pattern in patterns:
            earlier = tuple(taken)      # matches of one pattern never overlap each other
            for match in pattern.finditer(text):
                start, end = match.span('v')
                # response.json() is a call, not a file extension.
                if text[start-1:start] == '.' and text[end:end+1] == '(' or any(a < end and start < b for a, b in earlier):
                    continue
                value = _canonical(slot, names, match)
                if value:
                    taken.append((start, end))
                    found.append(Value(slot, value, start, end))
    return sorted(found, key=lambda v: (v.start, v.end))


def asks_in(text, slots=None):
    """Places where a topic is named without a value: (slot, start, end)."""
    text = _fold(text)
    return [(slot, *match.span(1)) for slot in slots or TOPICS for match in _ask(slot).finditer(text)]


def topics_in(text):
    """Topics that are named or have a value in the text, in the order of TOPICS."""
    found = {slot for slot, *_ in asks_in(text)} | {v.slot for v in values_in(text)}
    return [slot for slot in TOPICS if slot in found]


def open_topics(text):
    """Topics the text asks for without giving a value: {slot: [(start, end) of each ask word]}."""
    asked = {}
    for slot, start, end in asks_in(text):
        asked.setdefault(slot, []).append((start, end))
    for v in values_in(text, tuple(asked)) if asked else ():
        # 'Can it go online?' names a value only as part of the question.
        if not any(a <= v.start and v.end <= b for a, b in asked.get(v.slot, ())):
            asked.pop(v.slot, None)
    return asked


def _with_plural(words):
    return tuple(dict.fromkeys([*words, *(w+'s' for w in words if w.isascii() and w.isalnum())]))


def names(slot):
    """Index words to look up before asks_in checks a message."""
    return _with_plural(TOPICS[slot]['ask'])


def probes(slot):
    """Index words to look up before values_in checks a message."""
    topic = TOPICS[slot]
    return topic.get('probe') or _with_plural([w.lstrip('.') for spellings in topic['values'].values() for w in spellings])


def spellings(slot, value):
    """All ways to write one value: a question about TIFF is answered by .tif as well."""
    return () if TOPICS[slot].get('number') else _with_plural([w.lstrip('.') for w in TOPICS[slot]['values'].get(value, ())])
