"""Deterministic reading of chat sentences: who asked for what, and which request still stands.

A value is wanted, exclusive or dropped only when a governing word next to it says so. Everything else stays a mention:
a wrong but plausible requirement is worse than one the user has to look up.
"""
from bisect import bisect_left
from functools import lru_cache
from hashlib import sha256
import posixpath
import re
import shlex

from lexicon import TOPICS, Value, asks_in, values_in

# One character stays one character, so every span found in the folded text is valid in the original.
_PLAIN = {n: n-0xfee0 for n in range(0xff01, 0xff5f)}
_PLAIN.update(str.maketrans('。「『」』‘’\u3000\xa0￥【】–', ".““””''  ¥[]-"))
_PLAIN.update(str.maketrans('為換導輸預離線雲聯網確認問題沒刪銷廢還動後個張檔圖頁語塊萬點開關時間說議這應該當請嗎無讓與從將調變轉給發寫記錄達過進選擇繼續現經驗證師編輯僅須並報標準註於們麼樣種數據單夠繪畫製裡額東長',
                            '为换导输预离线云联网确认问题没删销废还动后个张档图页语块万点开关时间说议这应该当请吗无让与从将调变转给发写记录达过进选择继续现经验证师编辑仅须并报标准注于们么样种数据单够绘画制里额东长'))

_DASHED = re.compile(r'(?<![^\s,.;:(])(?:(?![放用改换删写按是为到])[^\s,.;:!?(){}"—`]|`[^`\n]{1,24}`){1,12} ?——(?=\s?[^\s—])')      # '快照——只读'


def fold(text):
    low = text.lower()
    if len(low) != len(text):
        low = ''.join(c.lower() if len(c.lower()) == 1 else c for c in text)
    low = low.translate(_PLAIN)
    return _DASHED.sub(lambda m: m[0][:-2]+': ', low) if '——' in low else low


# Clients add their own context to a user message. It is not what the user wrote.
_INJECTED = re.compile(r'<(system-reminder|automation_system_reminder|environment_context|user_instructions|instructions|permissions[\w-]*'
                       r'|local-command-\w+|command-\w+|ide_\w+|task-notification)\b[^>]*>.*?(?:</\1\s*>|\Z)|</?user_query\s*>', re.S | re.I)
_FENCE = re.compile(r'(`{3,}|~{3,})([^`]*)$')
_STOP = re.compile(r'[。！？；]+|[!?;]+(?=\s|$|[^\x00-\x7f])|\.(?=\s+["(“]?[A-Z]|\s*[\u3400-\u9fff“「])')
_NO_STOP = re.compile(r'(?:(?:^|[\s:：,，、(（])\d{1,2}|\b(?:figs?|eqs?|refs?|no|vs|dr|prof|al|etc|approx|e\.g|i\.e))$', re.I)
# A line such as '助手上次说：' hands the floor to somebody else until the next empty line.
_INTRO = re.compile(r'(?:助手|(?<![a-z])ai(?![a-z])|模型(?=说|的?回)|机器人|对方|别人|(?<!其)[他她]|审稿人|编辑(?=部|的|说|来)|老师|导师|客户|同事|合作者|日志|报错|assistant|reviewer|你(?=刚|之前|上次|前面|给|说|建议))'
                    r'[^,.;?!:\n]{0,14}?(?:说|写道?|回复|回答|建议|意见|要求|给出|提到|内容|如下|原文|原话|方案|said|wrote|suggested|output)[^,.;?!:\n]{0,6}:[ \t]*$', re.M)
_BLANK = re.compile(r'\n[ \t]*(?=\n)')
_TAKES_OVER = re.compile(r'(?<![别不])(?<!不要)(?<!不用)(?:按照?|照|依照?)(?:着|这|此|上面|以上|上述|他|她|老师|导师|客户|要求|意见)|(?:请|帮我|麻烦你?)[^,.;?!\n]{0,10}(?:改|调整|处理|落实|执行|完成|实现)(?:一下|好|吧|了)*[.!\s]*$')
RELAYED = '转述别人的话，是否采用待确认。'


_SPACES = re.compile(r'\s*')


@lru_cache(maxsize=8)
def relayed(body):
    """(start, end) of what somebody else says in a message of the user. '按这个改' makes it the user's own."""
    text, spans = fold(body) if ':\n' in body or '：' in body else '', []
    for m in _INTRO.finditer(text):
        start = _SPACES.match(text, m.end()).end()
        stop = _BLANK.search(text, start)
        own = text[stop.end():] if stop else text[text.rstrip().rfind('\n')+1:]
        if start < len(text) and not _TAKES_OVER.search(own.strip()):
            spans.append((start, stop.start() if stop else len(text)))
    return spans


def sentences(body):
    """(offset, quote) of every sentence somebody wrote. Code and block quotes are skipped, offsets are code points."""
    for offset, quote, _ in passages(body):
        yield offset, quote


def passages(body, spots=None):
    """(offset, quote, is it the first of the message). With spots (sorted positions) only sentences that contain one, and the first."""
    if '<' in body:
        body = _INJECTED.sub(lambda m: '\n'*len(m[0]), body)
    fence, start, first = '', 0, True
    for line in body.split('\n'):
        at = start
        start += len(line)+1
        head = line.lstrip()[:3]
        if head in ('```', '~~~'):
            mark = _FENCE.match(line.lstrip())
            if mark and (not fence or mark[1].startswith(fence) and not mark[2].strip()):
                fence = '' if fence else mark[1]
                continue
        if fence or not head or head[0] == '>':
            continue
        near = 0 if spots is None else bisect_left(spots, at)
        if spots is not None and not first and (near == len(spots) or spots[near] >= start):
            continue
        begin = 0
        for stop in [*_STOP.finditer(line), None]:
            end = stop.end() if stop else len(line)
            if stop and stop[0] == '.' and _NO_STOP.search(line, max(begin, stop.start()-9), stop.start()):
                continue
            quote = line[begin:end].strip()
            if quote:
                offset = at+line.index(quote, begin)
                if spots is None or first or (near := bisect_left(spots, offset)) < len(spots) and spots[near] < offset+len(quote):
                    yield offset, quote, first
                first = False
            begin = end


# ---- Words that govern a value. In the patterns a private-use character stands for a value or a list of values.
_G = '[\ue000-\uf8ff]'
_GIVE = ('追加(?= *[1-9一二两三四五六七八九十百])|导出|输出|生成|产出|提交|上交|交付|递交|交给我?|提供|给出|给我|发给我|发给|发我|发送|发到|做成|画成|制作|绘制|另存为|保存[为成]|保存|存[为成]|写成|使用|采用|选用|选择|定为|定成|设为|设成|设置为'
         '|加上|添加|增加|新增|补充|补上|附上|附带|保留|留下|留着|继续|沿用|维持|保持|恢复|包括|包含|完成|支持|调用|访问|接入|依赖'
         r'|\b(?:export|deliver|submit|send|provide|give|generate|produce|save|make|create|write|use|using|include|add|attach|keep|stay with|stick with|go with|ship|draw|plot|render)\b')
_DO = '交(?!换|互|叉|流)|给|(?<!开)发|寄|做|画|存|写|(?<![提找突超指得列支])出|选|(?<![费应作引调利适通专不])用|按|(?<![可所难足])以|加|补|附|带|留|走|含|通过'
_NEED = ('(?<!不)需要?|想要?|要求|(?<![不只重主摘概纪必首])要|(?<![做画写跑弄搞调改用看说显变觉记值使懂舍认获取来过])得(?=耐|能|有|是|要|留|放|用|写|按|先|保|透|够|防|带|加|改|换|分|对|可)|必须是?|务必|一定|应该是?|应当|希望|确保|保证|应是|得是|允许|可以|优先|尽量|最好|首选|接受|记得|还?差|还?缺'
         '|至少|最少|不低于|不少于|最多|至多|不超过|不多于|不高于|不大于|控制在|限制在|限|达到|不晚于|不迟于|最晚|最迟|赶在|截止|期限'
         r"|\b(?:need|needs|want|wants|require[sd]?|must be|must|should be|should|shall|let's|allow(?:ed)?|at least|at most|no more than|no less than|capped at|limited to|under|within|up to|by|before|due|remember|prefer|please|also)\b")
_LABEL = ('格式|截止|期限|上限|文件类型|预算|经费|成本|费用|花费|开销|分辨率|清晰度|字数|篇幅|页数|长度|语言|截止时间|截止日期|交付方式|提交方式|部署方式|运行环境'
          r'|\b(?:format|budget|cost|resolution|length|limit|language|deadline|delivery)\b')
# These verbs work on a file that exists already, or lead away from the value.
_EDIT = ('阅读|读取|读|查看|看|浏览|打开|解析|分析|参考|参照|根据|依据|基于|对照|总结|翻译(?!成|为)|提取|抽取|识别|导入|输入|加载|检查|核对|核实|比较|对比|修复|修正|解释|说明|搜索|查找|下载|安装'
         '|引用|复制|粘贴|嵌|插入|预览|渲染(?!成|为)|压缩(?!成|为)|裁剪|裁切|旋转|(?<!可)(?<!可以)(?<!能)编辑|修改|调整|美化|放大|缩小|合并(?!成|为)|拆分|加密|解密|处理|转发|打印|测试|运行|优化|转换(?!成|为)|去除|清理|重命名|命名'
         '|把|将|在|对|从|比|让|被|跟|像|里|内|因为|如何|怎么|关于|除'
         r'|\b(?:read|open|parse|analy[sz]e|see|view|check|review|fix|edit|modify|compress|crop|merge|split|print|from|in|on|about|with|between|than|how|why|if|when)\b')
_NEVER = ("不再需要|不再|没有?必要|无必要|不值得|用不上|避免|防止|拒绝|不希望|不想要|不接受|不考虑|不打算|不愿意|不愿|不要|不用|不需要|不需|不必|无需|无须|用不着|不得|不能|不许|不准(?!确)|不允许|不可以|不可|禁止|严禁|停止|(?<![分差区识类特告级鉴性个])别(?!的|人|处|样|个|其他|的东西)|勿|不要求"
          r"|\b(?:do not|don't|dont|does not|doesn't|no longer|no need (?:for|to)|not|never|no|without|stop|avoid)\b")
_REMOVE = ('取消|去掉|去除|删掉|删除|删|移除|撤回|撤掉|撤销|作废|放弃|舍弃|砍掉|拿掉|排除|停掉|换掉|免去|免掉'
           r'|\b(?:cancel(?:led|ed)?|drop(?:ped)?|remove[d]?|delete[d]?|skip(?:ped)?|omit(?:ted)?|exclude[d]?|discard(?:ed)?|scrap(?:ped)?|forget(?: about)?)\b')
_TURN = ('改为|改成|改用|改做|改交|改出|改导出|改回|换成|换为|换用|换回|换到|换做|换|调整[为成到]|调[为成到]|变更[为到]|更改[为成]|修改[为成]|替换[为成]|切换[到为成]|切[到成]'
         '|(?:改|提高|提升|升高?|增加|增|上调|加|放宽|延长|延期|延后?|推迟|推|提前|降低|降|下调|减少|减|缩短|缩减|缩|压缩|压|收紧)[到至为]|还是(?=用|按|交|导出|改)'
         f'|改(?= ?{_G})'
         r'|\b(?:switch(?:ed|ing)?|chang(?:e|ed|ing)|mov(?:e|ed|ing)|go back|revert(?:ed)?|increase[ds]?|reduce[ds]?|extend(?:ed)?|postponed?|shorten(?:ed)?|cut|raised?|lower(?:ed)?)\b(?: \w+){0,3}? to\b'
         r'|\binstead use\b')
_ALSO = r'再|继续|单独|额外|另外|直接|先|也|都|还|能|可以|需要|想|打算|考虑|允许|必|最后|最终|暂时|给我|帮我|统一|一律|全部|就|请| |\b(?:run|work|stay|be)\b'
# Repeated as a list: 个/份/种 and the trailing 的 already have their own token.
_KIND = ('一?[份个张套版种类]|[两几][份个张种]|各|单独|可编辑|矢量|高清|高分辨率|透明|最终|最新|新|旧|原来|之前|先前|原先|原定|[那这][个份种]|其他|其它|任何|所有|全部|完整|标准|普通|原始|彩色|黑白|无损'
         r'|完全|全程|始终|彻底|大?约|大概|的|纯|成|为|到|格式|文件|图片?|:|=| |\b(?:the|a|an|any|one|all|more|editable|final|vector|just|as|to|for|of|in|it|us|me|using|need|want|require|have)\b')
# What may stand between a value and the end of its phrase, by topic.
_NOUN = {
    'format': '格式|版本|版|文件|图片|图像|矢量图|位图|图表|图|文档|稿件|稿子|稿|报告|论文|附件|成品|结果|方案|选项|要求|输出|导出|交付|files?|versions?|formats?|cop(?:y|ies)|exports?|output',
    'network': '限制|接口|api|资源|算力|主机|服务器|环境|模式|方案|方式|运行|部署|使用|处理|推理|计算|完成|版本|版|服务|模型|要求|能力|mode|deployment|use',
    'language': '版本|版|撰写|书写|写作|写|摘要|标题|图注|正文|论文|稿件|稿|报告|说明|文档|文本|标注|内容|输出|回答|回复|version|draft|text',
    'delivery': '方式|到.{1,16}|给.{1,8}|to .{1,20}',
    'meeting': '时间|日期|日子|时候|安排|开会|会议|time|day',
    'deadline': r'(?:之前|以前|前|截止|截稿|到期)?(?:.{0,6}(?:交|提交|给我|完成|搞定|弄好|定稿|投稿|上线|发布|发我|要|截止))?',
    'number': '以内|之内|内|以下|以上|左右|上下|封顶|为限|起|预算|经费|费用|额度|上限|篇幅|正文|摘要|论文|报告|稿件|文档|图片|图|分辨率|文件|or less|or more|max|maximum|minimum'}
_CLOSE = (r"(?:了|吗|啦|吧|啊|哈|哦|嘛|呢|的|而已|即可|就行|就好|就可以|就够|也行|也可以|可以|为止|给我|先|谢谢|辛苦|[.!?~;,)\]”\" ]"
          r'|\b(?:now|please|thanks|anymore|any ?more|any longer|for now|instead|too|either|at all)\b)*$')
_WHY = r'(?:(?:因为|由于|方便|以便|便于|用于|用来|供|给|到|作为|当作|免得|以免|太|容易)\S.*| ?\b(?:to|for|because|since|so|as)\b.*)?'
_COMPOUND = ('脚本|代码|源码|功能|函数|模块|按钮|支持|接口|选项|逻辑|插件|工具|库|查看器|编辑器|解析器?|阅读器|浏览器|转换器?|链接|教程|模板|引擎|流程|组件|驱动|字体|字型|参数|设置|配置|规范|标签|元素|元数据'
             r'|期刊|杂志|文献|名称?|缩写|语料|字幕|账号|平台|数据|日志|目录|script|code|button|parser|viewer|reader|library|tool|link|font|journal|feature|support|settings?')
_ASK = re.compile(r'\?|(?:说说|讲讲|聊聊|说一下|讲一下|问一下|请问|想知道|告诉我)[^,.;]{0,40}(?:还是|哪|什么|怎么|如何|多少|区别|差别)|是否|能否|可否|([要能行好该用是会可需对交加])不\1|有没有|需不需要|可不可以|吗(?=$|[^\u3400-\u9fff])|要不(?!要|是|然)'
        r'|\b(?:should|shall|could|can|may) (?:we|i|you)\b|\bdo (?:we|you|i) (?:need|want)\b|\bis it (?:ok|okay|possible)\b|\bwhat about\b|\bhow about\b|\bwhether\b')
_TAG_QUESTION = re.compile(r'[, ]*(?:懂|明白|清楚|知道|了解|听懂|记住)了?(?:吗|没有?|不)[?. ]*$')
_IF = re.compile(r'如果|假如|假设|假定|(?<!主)要是|万一|倘若|若(?!干)|一旦|除非|的话|即使|哪怕|仅当|只有当|唯有(?:当)?'
                 r'|只有[^。；?!]{0,20}?才|(?:等|待|经|由)?(?:我|你|您|用户|对方)?(?:确认|批准|同意|审核|验收|回复)(?:之后|以后|后)'
                 r'|(?:等|待)(?:我|你|您|用户|对方)?(?:确认|批准|同意|审核|验收|回复)(?:之后|以后|后|再)'
                 r'|\b(?:if|suppose|supposing|assuming|unless|in case|only if|once|after (?:i|you|we) (?:confirm|approve)|upon (?:confirmation|approval))\b')
MEETING_CANCEL = re.compile(r'(?:取消|撤掉|撤销|作废|停掉|停止|取消掉)\s*(?:(?:今天|明天|这周|下周|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|上午|下午|晚上|中午|早上|凌晨)的?)?\s*(?:开会|会议|会(?!员|计|议|话|面|场|费|所|展|谈))'
                            r'|(?:开会|会议|今天|明天|这周|下周|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|上午|下午|晚上|中午|早上|凌晨)\s*(?:取消了?|作废|不开了?|不开会了|别开了?|不用开了?|先不开会|暂不开会)'
                            r'|(?:今天|明天|这周|下周|周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|上午|下午|晚上|中午|早上|凌晨)的会\s*(?:取消了?|作废|不开了?|不开会了|别开了?|不用开了?|先不开会|暂不开会)'
                            r'|(?:^|[，,。；;！？!?\s])(?:不开了|不开会了|别开了|不用开了|先不开会|暂不开会)(?=[。.!！?？\s]|$)')
_POLITE_IF = re.compile(r'(?:如果|要是)?(?:方便|可以|可能|行)的话|如果(?:方便|可以|可能)(?=,)|\bif (?:possible|you can|that works)\b')
_SAID = re.compile(
    r'(?:助手|(?<![a-z])ai(?![a-z])|模型|机器人|(?<!其)他们?|她们?|有人|别人|对方|同事|同学|同组|隔壁组|师[兄姐弟妹]|合作者|供应商|厂家|说明书|文献|教程|帖子|导师|老师|老板|审稿人|审稿意见|评阅人|评审(?:人|专家)?|审阅者|(?<=有)(?:个|份|篇|条)?(?:草案|提案|文章)|客户(?!端)|甲方|(?<!可)(?<!可以)(?<!能)编辑(?:部|老师)?(?=说|要求|建议|只|认为|觉得|希望|想)'
    r'|\breviewers?|\beditors?|\bassistant|\bsupervisor|\b(?:he|she|they|someone))'
    r'(?P<gap>[^,.;?!]{0,8}?)(?P<verb>说|认为|建议|觉得|表示|提到|提议|推荐|写道?|回复|回答|要求|规定|希望|需要|想要|只要|只收|只接受'
    r'|\b(?:said|says?|suggest(?:s|ed)?|recommend(?:s|ed)?|wants?|requires?|required|asks?|asked|told|prefers?)\b)'
    r'|(?:期刊|杂志|出版社|学校|投稿系统|会议|平台|\bjournal|\bpublisher)(?:[^,.;?!]{0,6}?)(?P<rule>要求|规定|只收|只接受|不收|不接受|接受|\b(?:requires?|accepts?|only takes?)\b)'
    r'|你(?:上次|之前|刚才|刚刚|前面|昨天|上面)?(?:说|建议|认为|提到|推荐|写)(?!的|得)|据说|听说|\byou (?:said|suggested|recommended|wrote)\b|\baccording to\b')
_BY_YOU = re.compile(r'(?:就|那就)?(?:按照?|照着?|依照?|根据|听|同意|采纳)\s*(?:你|您|助手|ai|上面|刚才|之前)[^,.;?!]{0,6}?(?:说|建议|推荐|提到?|提议|写|给出?|列|方案|意见)的?(?:那样|那个|方案|办法|方式)?'
                     r'|(?:你|您|助手|ai)(?:上次|之前|刚才|刚刚|前面|昨天|上面|上条)?所?(?:说|建议|推荐|提到?|提议|写|给出?|列)的(?:那样|那个|方案|办法|方式)?')
_YES = re.compile(r'\W*(?:(?:可以|行|好|好的|好吧|可|对(?!了)|是的?|嗯+|没问题|没有问题|ok|okay|yes|yep|sure|fine|great|sounds good|lgtm)(?:的|啊|吧|呀|了)?(?=\W|$)'
                  r'|(?P<firm>同意|确认(?!一下|下|是否|收到|好)|批准|采纳|(?:就|那就)?(?:按|照)(?:你|您|这个|这样|上面|刚才)[^,.;?!]{0,10}?(?:来|办|做|执行)?(?=$|[,.;!])|就这(?:样|么)(?:办|定|做|来)了?|照做|照办|听你的'
                  r'|agreed?|approved|confirmed|go ahead|do it|go with (?:that|it)))')
_NO = re.compile(r'\W*(?:不用了?|不需要了?|不要了?|不必了?|不同意|不行|不可以|算了|免了|先不用|no|nope|no thanks)(?=\W|$)')


def _rx(pattern):
    """ASCII word edges: in '请export SVG' the verb starts right after a Chinese character."""
    return re.compile(pattern, re.S | re.A)


_ANY = rf'{_GIVE}|{_DO}'
# Commit each token, not the whole run. A final predicate can still take a token
# back, but overlapping words (需要, 可以, 继续, …) never multiply the paths.
_DROP_BEFORE = _rx(rf'(?:(?:{_NEVER})(?>{_ALSO}|{_ANY})*|不(?:再|先|会|想|打算)?(?!支持|完成)(?:{_ANY})|(?:{_REMOVE})(?:{_ANY})?)(?:{_KIND})*$')
_ONLY_BEFORE = _rx(rf'(?:只(?!是|不过|好|有|读)|仅仅?(?!供)|单单)(?>{_ALSO}|需|要|限|许)*(?:(?:{_ANY})(?!了|过)(?:(?!{_EDIT})[^,;]){{0,8}})?(?:{_KIND})*$'
                   rf'|(?:仅限|只限|\b(?:only|solely|nothing but)\b ?(?:{_GIVE})?|\bjust\b)(?:{_KIND})*$')
_WANT_BEFORE = _rx(rf'(?:(?:{_GIVE})(?!了|过|着)(?:(?!{_EDIT}|了)[^,;]){{0,12}}|(?:{_DO}|{_NEED})(?!了|过|着)(?>[^,;了]{{1,10}}的|{_NEED}|{_ANY}|{_KIND}|{_ALSO})*'
                   rf'|(?:{_LABEL})(?:是|为|:|=|用|选|定|在|约|就|\bis\b|\bto\b)*(?:{_KIND})*|(?<![完因认])[成为](?:{_KIND})*)$')
_TURN_BEFORE = _rx(rf'(?:(?:{_TURN})|改(?!进|善|天|日|变))了?(?P<only>只|仅|only)?(?>{_ALSO}|{_ANY}|要)*(?:{_KIND})*$')
_TURN_BETWEEN = _rx(rf'^(?:{_NOUN["format"]})*(?:{_ALSO}|,|均)*(?:{_TURN}|改|换|变)了?(?P<only>只|仅|only)?(?>{_ALSO}|{_ANY}|要)*(?:{_KIND})*$|^ ?(?:to|with|by)\b(?:{_KIND})*$')
_TURN_FROM = _rx(rf'\b(?:switch\w*|chang\w+|mov(?:e|ed|ing)|go(?:ing)?|convert\w*|replac\w+|from|increase\w*|reduce\w*|rais\w+|lower\w*|cut|extend\w*)\b(?:{_KIND}|from)*$')
_NOT_BETWEEN = _rx(rf'^(?:{_NOUN["format"]})*(?P<firm>代替|替代|取代|替换掉?|替掉|而不是|而非|rather than|instead of|in place of)?(?:不是|,? ?not)?(?>{_ANY}|{_KIND})*$')
_KEEP = _rx(r"(?:不要|不能|不可以?|别|勿|没有?|未)再?(?:把|将)[^,;]{1,16}?(?:改|换|调|变)|(?:不要|不用|不必|不能|不可以?|别|勿|没有?|并?未|先不|先别|暂不|不)(?:再|会|想|打算|需要|用|要)*(?:(?P<cut>取消|删|去掉|撤|移除|砍|放弃|省略|丢)|改(?!进|善)|换(?!行)|调整|切换|变更|更改|替换|变(?!形)|动(?!画|态))"
            r"|\b(?:do not|don't|never|no need to|not) (?:(?P<cut2>cancel|remove|drop|delete|discard)|change|switch|replace|move|alter|touch)\b|维持原|保持原|照旧|按原(?:来|计划|方案)|保持不变")
_STAYS = _rx(rf'^(?:{_NOUN["format"]})*(?:就|也|都|先|保持|维持|还是)*(?:不变|照旧)')
_NOT_ALL = _rx('不是(?:所有|每|全|都)|并非|不一定|未必|不见得')
_NEG_HEAD = _rx(rf'(?:不要|不能|不可以?|别|勿|没有?|未|不用|不必|{_NEVER})(?>把|将|从|由|{_KIND}|{_ALSO})*$')
_EXCEPT = _rx(rf'除(?:了|去|开)?(?:{_KIND})*({_G})(?:{_NOUN["format"]})*(?:以外|之外|外)?,?(?P<rest>.*)$|({_G})(?:{_NOUN["format"]})*(?:以外|之外)(?P<rest2>.*)$')
_IDIOM = [(_rx(a), b) for a, b in (
    ('要不要|需不需要|用不用|该不该', '是否要'), ('能不能|可不可以|会不会|是不是|行不行|好不好|有没有', '是否'),
    (r'不是(?:说)?(?:不要|不用|不需要|不交)|不(?:能|得|可以?)不|不得不', '必须'),
    (r'(?:不要|别|勿|不能|不可)(?:再)?(?:忘(?:记|了)?|漏(?:掉|了)?|遗漏|少了?|落下|缺)', '记得'),
    ('只(?:是|不过|好)(?!要)', ''), ('(?:不要|不能|不得|不可以?|别|勿|不)再?(?:超过|超出|超|高于|多于|大于|晚于|迟于)', '最多'),
    ('(?:不要|不能|不得|不可以?|别|勿|不)再?(?:低于|少于|小于)', '至少'), (r'不(?:只|仅仅?|光|单|止)(?:是|要|有)?', '也要'), (r"\b(?:don't|do not|never) forget(?: to| about)?", 'remember '), (r'\bnot only\b', 'need'))]
_LIST = _rx(rf'{_G}(?:(?:的?(?:格式|版本|版|文件|图片|图))? ?(?:[、,/&+]|和|与|及|以及|跟|加|或者?|还是|\band\b|\bor\b|\bplus\b|的)? ?(?:一?[份个张版]|可编辑的?|高清|矢量|\bthe\b|\ban?\b)? ?{_G})*')
_LINK = _rx(r'并且?|且|再|同时|然后|接着|还|又|[,、;]|\b(?:but|and|then)\b')
_ALTERNATIVE = _rx(rf'{_G} ?(?:或者?|还是|\bor\b)')
_NARROW = _rx(r'(?<=[\u3400-\u9fff\ue000-\uf8ff])\s+(?=[\u3400-\u9fff\ue000-\uf8ff])|\s+(?=[\ue000-\uf8ff])|(?<=[\ue000-\uf8ff])\s+')


_DUE = r'^(?:之前|以前|前|截止|截稿|到期|:)*[^,;]{0,8}?(?:交|给|完|搞定|弄好|做好|定稿|投稿|上线|发布|发|出|要|截止|截稿)'


class _WordTail:
    """For variable-length recipients and modifiers, visit each possible split only once."""
    def __init__(self, word, tail):
        self.word, self.tail = word, _rx(tail)

    def search(self, text, offset=0, seen=None):
        seen = set() if seen is None else seen
        starts = [offset]
        while starts:
            pos = starts.pop()
            if pos in seen:
                continue
            seen.add(pos)
            if found := self.tail.match(text, pos):
                return found
            # Each alternative takes its longest spelling first. Try short
            # splits first so '给审稿人取消' can leave '取消' for the predicate.
            if longest := self.word.match(text, pos):
                starts.extend(end for end in range(longest.end(), pos, -1)
                              if end not in seen and self.word.fullmatch(text, pos, end))


def _tails(slot):
    """(plain end of the phrase, the same with a reason or a receiver, dropped afterwards, wanted afterwards, not about the value itself)"""
    noun = _NOUN.get(slot, _NOUN['number'])
    word = f'(?:的?(?:{noun})| ?(?:那|这)[个份种项]|[一二两三几]?[份个张种])'
    noun = word+'*'
    aside = (r'^(?:文件|图片?|版本?|格式)*(?:里面?|中(?!文)|上(?!交|传)|内(?!容?$)|当中|部分|页面|的?时候|时(?!间)|(?:之前|之后|以后|期间)|[前后](?=[一两二三几\d]))'
             rf'|^(?>{noun})(?:的[^,.;!?了吧啊]|(?:导出|解析|转换|查看|预览|渲染|生成|编辑|阅读|处理)?(?:{_COMPOUND if slot != "network" else "数据|文件|日志|目录|备份|存储"}))')
    if slot == 'deadline':
        noun = '(?:之前|以前|前|截止|截稿|到期)?'
    start, tail = '^'+noun, _rx
    if slot == 'delivery':
        recipient = _rx(word)
        start, tail = '', lambda expr: _WordTail(recipient, expr)
    return (tail(f'{start}(?:{_ANY})?{_CLOSE}'), tail(f'{start}(?:{_ANY})?{_WHY}{_CLOSE}|{start}(?:和|与|及|以及|、)'),
            tail(rf'{start}(?>{_ALSO}|是否|这次|目前|现在|以后|则|统统|全|均|已经?|部分|,|\b(?:is|are|was|were|has been|can be|should be|will be)\b)*'
                rf'(?:{_NEVER}|{_REMOVE}|算了|免了|省了|不算数?|不(?!支持|完成)(?={_ANY}))(?>{_ALSO}|{_ANY}|\b(?:needed|required|necessary|wanted)\b)*掉?{_CLOSE}'),
            _rx(_DUE) if slot == 'deadline' else
            tail(rf'{start}(?>还是|{_NEED}|{_ALSO}|各|仍然?|是否|均|全|来|,|\b(?:is|are)\b)*(?:要|需要|必须|保留|留着?|留下|交|导出|输出|提供|不变|不动|行|可以|即可|就好|够|优先|为准|为主|一份'
                rf'| ?\b(?:needed|required|fine|enough|ok|okay|preferred)\b)(?:了|的)*{_CLOSE}'
                + ('' if slot in _NOUN else rf'|^(?:以内|之内|内|以下|以上|左右|上下|封顶|为限)(?:的?(?:{_NOUN["number"]}))*{_CLOSE}')),
            _rx(aside) if slot in ('format', 'network', 'language', 'delivery') else None)


_TAILS = {slot: _tails(slot) for slot in TOPICS}
_PREDICATE = _rx(rf'{_NEVER}|{_REMOVE}|{_TURN}|只|仅|{_GIVE}|{_DO}|{_NEED}|{_LABEL}|行|就好|即可|为准|没问题|收到|没|未|已|不|失败|\b(?:only|just|instead|is|are|ok)\b')
_CUT = _rx(r'(?<!\d),|,(?!\d)|、|(?<=了)(?=改|换)|(?=但是|但(?!愿)|不过|而是|然后)|(?= but | and then | then )')
_TOGETHER = _rx('都|均|全部?|一起|各')
_MONEY = _rx(r'预算|经费|成本|费用|花费|开销|上限|超过|以内|之内|以下|最多|至多|控制|封顶|从|改|提高|降|\b(?:budget|cost|spend|under|within|most|limit)\b')
_PRICE = _rx(r'单价|每[张个份页次千万]|工资|售价|定价|价格|奖金|报价|版面费|per\b')
_BARE = _rx(rf'^[ ,]*(?:就|那|那就|嗯|:)*{_G}(?:格式|版本|版|文件|图片|图)*{_WHY}{_CLOSE}')
_STILL = _rx(rf'^[ ,]*(?:我|想想|想了想|想了下|算了|要不|那|就|觉得|还|再)*(?:还是|回到?|恢复到?|退回到?|换回|改回)(?:用|按|要|选|给|交)?(?:{_G})(?:那个|这个|那版|的)*(?:比较|更|最)?(?:合适|稳妥|好)?{_CLOSE}')
_OTHER_DAY = _rx('出发|回程|返程|去程|车票|机票|航班|高铁|火车|动车|入住|退房|酒店|取件|送货|到货|发货|快递|采样|取样|测样|送样|上机|值班|考试|上课|出差|搬家|体检')
_WHY_HOW = _rx(r'为什么|为何|为啥|怎么(?!样)|怎样|如何(?!$|[?])|什么意思|区别|差别|\b(?:why|how to|how do|difference)\b')
_OPEN_END = _rx(r'^(?:格式|版本?|文件)*(?:呢|怎么样|如何|合适|好吗|行吗|可以吗)|^ ?(?:instead|too|as well|ok|okay)\b')
_DIRECT = _rx(rf"{_NEVER}|{_TURN}|{_REMOVE}|(?<!\S)请|麻烦|帮我|必须|务必|一定要|(?<!不)需要|(?<![不只重主摘概纪必首需])要(?!是|么|不)|想要|希望|要求|应该|应当|只(?:能|要|用|交|保留|允许|导出)|仅限?|至少|最多|不超过|不少于|以内|统一|一律|保持|保留|确保|保证|允许|尽量|优先|最好"
             r"|改(?!进|善|天|日|变)|换成|按.{1,12}(?:来|做|写|改|办)|^[^我他她,]{1,8}(?<![费应作引调利适通专不使采])用(?!户|途|了|过|来|于)|\b(?:please|must|should|need|require|only|always|make sure|keep|at least|at most|no more than|let's|instead)\b")
_IMPERATIVE = _rx(rf'^[\s,.:;-]*(?:先|再|还|也|就|那就?|现在|然后|最后|另外|同时|直接|统一|全部|重新|继续|把|将|请| )*(?:{_GIVE}|{_DO}|{_TURN}|{_REMOVE}|只|仅|增|标|统一|检查|核对|修改|修复|调整|写|画|删|整理|补|定|约|安排|排|(?:{_G})+的?(?:开会|会议))')
# done / failed / plan / suggestion, as a client's assistant puts it
_VERB = ('导出|生成|保存|写入|写好|创建|完成|输出|提交|交付|更新|修改|转换|渲染|上传|发送|推送|发布|存入|存到|放到|放在|整理|绘制|画好|做好|处理|改为|改成|换成|替换|添加|加入|加上|补充|修复|解决|实现|调整|设为|设置|切换|改用|搞定|发|交')
_NOT_YET = _rx(rf'准备|计划|打算|开始|安排|尝试|试着|支持|可以|能够|(?<!已)(?<!已经)将|会|正在|待|等(?!比|宽|高|距)|需要|请|确认|检查|核实|确保|保证|以为|后再|之后|完成后|部分|一半|基本|大致|差不多|快要?|初步|\d ?%|\d ?/ ?\d|\b(?:will|would|going to|to be|can be|should be|once|after|when|trying|partially|almost)\b')
_FAILED = _rx(rf"失败|报错|出错|未能|无法|没能|没有?(?:成功|办法)|(?:尚|还|仍|并)?未(?!来|必|知)(?={_VERB}|收到|成功|通过|能)|(?:尚|还|仍)?没有?(?={_VERB}|收到|看到|拿到|成功)|待(?={_VERB}|处理)|打不开|不能打开|缺少|超时|崩溃|中断|异常|有问题"
              r"|\b(?:fail(?:s|ed|ure)?|could ?n[o']t|cannot|can't|unable|not (?:yet|been|done|finished|generated|exported|received|work\w*)|haven't|hasn't|error|crash\w*|timed? ?out|missing)\b")
_COMPLAINT = _rx(r'不行|不对|不合适|乱码|模糊|糊|错位|丢失|看不清|太[大小粗细乱丑慢长短]|\b(?:broken|blurry|wrong|ugly|too (?:big|small|large))\b')
# '异常值标红', '超时改成 40 秒', '失败重试 3 次': the word only names something.
_NAMED_FAULT = _rx(r'(?:失败|报错|出错|错误|缺少|缺失|超时|崩溃|中断|异常|有问题|打不开|错位|模糊|丢失)了?(?:的(?=[^,.;\s了吗])|值|点|数据|样品?|行|列|项|率|次数|信息|日志|提示|时(?!$)|处(?!$)|重试|告警|报警|组|谱|峰|区|段|文件|批次|任务|条目|记录|单元格?|格|码|类型|阈值|角|量|度'
                   r'|(?=\s*(?:改|设|调|换|取|用|为|定|按|[:=(]|\d|最多|至少|上限|不要|不用|别|统一|单独))|(?=[^,.;:]{0,5}:))|\b(?:time-?out|errors?|missing|failed|failures?)\b(?=[\s`]*(?:设|改|放宽|延长|缩短|为|是|[:=]|\d|再|调|值|处理|的(?=[^,.;\s了吗])|用|阈值|率|次数|信息|日志|rate|bars?))|(?:没有?|尚未|未)[^,.;的]{1,5}的(?=[^,.;\s了吗])')
_MAY = _rx('(?:会|可能|容易|避免|防止|以免|免得|如果|might|may|could).{0,8}$')
_NO_FAULT = _rx(r"(?:修复|修正|解决|排除|处理)(?:了|好)?[^,.;]{0,16}(?:失败|报错|错误|异常|问题)|(?:没有?|无|未见|未出现|未发现|不再|0 ?个)(?:任何|出现|发现)?(?:报错|错误|失败|异常|问题|缺少|乱码)|\b(?:no|without(?: any)?|0) (?:errors?|failures?|problems?|issues?)\b|没问题")
_ALREADY = _rx('已经?')
_AFTER_ALREADY = _WordTail(_rx('成功|全部|都|顺利|重新|重|另外|再次|一并|按.{1,10}|为你|帮你|给你|[将把].{1,14}|用.{1,8}|以.{1,10}'),
                           rf'(?:{_VERB}|收到|下载|验收|通过|拿到|看过|就绪|齐)')
_FINISHED = _rx(rf'(?:{_VERB}|收到|拿到|下载)(?:都|已)?(?:完成|成功|完毕|好了|了(?!解)|完了)|(?:验收|审核|检查|测试|核对|校对)(?:已经?|都)?(?:通过|合格|完成)|没问题|没有问题'
                r"|\b(?:exported|saved|generated|created|finished|completed|done|wrote|written|delivered|uploaded|converted|rendered|produced|received|got (?:it|the)|looks good|works)\b|\bis ready\b")
_PLAN = _rx(r"明白|收到|了解|好的|我会|我将|将会?|后续|接下来|稍后|马上|正在|准备|计划|打算|下一步|随后|之后|(?:根据|按照?)(?:你|您)?的?(?:要求|需求|说明|指示)|如你所|\b(?:i will|i'll|will|going to|let me|next|understood|got it|noted|working on|as requested)\b")
_SUGGEST = _rx(r"建议|推荐|可以(?!看|见|理解|发现)|可(?:选|考虑|改|再)|不妨|最好|或许|也许|如需|(?:如果|要是|只要)(?:你|您)?(?:需要|想|愿意|要|确认|同意|觉得|希望)|要的话|需要的话|\b(?:suggest|recommend|consider|might|could|would (?:be|recommend|suggest)|optionally|option|if you (?:want|like|need|prefer)|you can|we can|i can)\b")
_AGAINST = _rx(r'不(?:建议|推荐|宜)|避免|\b(?:avoid|not recommend\w*|advise against)\b')
_GENERIC = _rx(rf'把|将|请|麻烦|帮我|现在|目前|最后|最终|这|那|个|项目|课题|所有|都|统一|全部|直接|还是|先|再|就|图片?|成图|文件|输出|导出|交付|交|结果|要求|方案|的|里|中|它|们|我|之前|原来|原先|从|由|可以|想|需要|要|应该|{_LABEL}|[\s,.:*#\d]|\b(?:the|please|switch|change|let|us|we|from|output|figures?|files?)\b')
_ABOUT = [(name, _rx(rx)) for name, rx in (
    ('图注', '图注|图题|caption'), ('标题', '(?<!图)标题|题目|title'), ('摘要', '摘要|abstract'), ('参考文献', '参考文献|references'), ('封面', '封面|cover'),
    ('附件', '附件|补充材料|支撑材料|supplement'), ('正文', '正文|论文|稿件|手稿|manuscript|paper'), ('表格', '表格|数据表|三线表|table'), ('幻灯片', '幻灯片|ppt|slides?'),
    ('海报', '海报|poster'), ('报告', '报告|report'), ('图例', '图例|legend'), ('坐标轴', '坐标轴|[横纵]轴|[xyz] ?轴|轴标[签题]|刻度|axis|axes'), ('数据', '原始数据|数据(?!库|表)|data(?!base)'), ('代码', '代码|脚本|code|script'), ('图', '图(?!注|题|例|书|标|灵|像识)|figures?|plots?'))]
_NUMBERED = _rx(r'(?:图|fig(?:ure)?\.?) ?(s?\d+|[一二三四五六七八九十]+(?!张)|[a-z](?![a-z0-9]))[a-z]?')


_SPEC = _rx(rf'^[ ,:]*(?:每[张个篇份])?(?:{"|".join(rx.pattern for _, rx in _ABOUT)}|图片)(?:部分|长度|字数)?(?:{_KIND}|共|就|都|均)*$')


def about(text):
    """What a clause speaks of: the figure, the caption, figure 3 …  Requirements for different things do not replace each other."""
    numbers = {'图'+n for n in _NUMBERED.findall(text)}
    names = {name for name, rx in _ABOUT if rx.search(text)}
    return frozenset(numbers | (names-{'图'} if numbers else names))


def _values(f):
    """Typed values with their spans. An amount is a budget only where the sentence speaks of one."""
    found = [v for v in values_in(f) if v.value != '交付' and (v.slot != 'budget' or _MONEY.search(f) and not _PRICE.search(f))]
    # 'from 100 to 80 yuan' and 'resolution 600' leave the unit out.
    for v in list(found):
        unit = v.value.rpartition(' ')[2]
        m = v.slot in ('budget', 'dpi', 'length') and re.search(rf'从 ?(\d[\d,.]*) ?(?:{_TURN})[^\d]{{0,4}}$', f[:v.start])
        if m:
            found.append(v._replace(value=m[1].replace(',', '')+' '+unit, start=m.start(1), end=m.end(1)))
    if not any(v.slot == 'dpi' for v in found):
        for m in re.finditer(r'(?:分辨率|清晰度)[^\d,.;?!]{0,8}?(?P<n>\d{2,4})(?! ?[x×*\d%pk:]|\.\d)', f):
            if int(m['n']) in (72, 96, 100, 150, 200, 220, 300, 350, 400, 450, 500, 600, 800, 900, 1000, 1200, 2400):
                found.append(Value('dpi', m['n']+' DPI', *m.span('n')))
    return sorted(found, key=lambda v: (v.start, v.end))


def _clauses(g):
    """(start, end) of each clause. A comma opens a new one only before a word that governs something: 'PNG、SVG 都要' is one clause."""
    spans, start, bare, sep = [], 0, False, ''
    for cut in [*_CUT.finditer(g), None]:
        end = cut.start() if cut else len(g)
        part = g[start:end]
        governed, valued = bool(_PREDICATE.search(part)), bool(re.search(_G, part))
        if spans and (re.match(r'[ ,]*除', g[slice(*spans[-1][:2])]) or re.match(' *而?是', part) and '不是' in g[slice(*spans[-1][:2])] or valued and not governed and not bare or bare and (sep == '、' or valued and _TOGETHER.search(part) and spans[-1][2])):
            spans[-1] = (spans[-1][0], end, spans[-1][2] or valued)
        elif part.strip():
            spans.append((start, end, valued))
        else:
            start = cut.end() if cut else end
            continue
        bare = not _PREDICATE.search(g[slice(*spans[-1][:2])])
        start, sep = (cut.end(), cut[0]) if cut else (end, '')
    return [(a, b) for a, b, _ in spans]


def _shape(part):
    """A clause without inner spaces where every list of values is one mark, and the value numbers behind each mark."""
    # Several patterns can read a space in two ways: a long run of them, as in a table, would never end.
    part = _NARROW.sub('', re.sub(rf'({_G})\1+', r'\1', re.sub(r'\s{2,}', ' ', part))).strip()
    for rx, plain in _IDIOM:
        part = rx.sub(plain, part)
    lists = []

    def one(m):
        lists.append([ord(c)-0xe000 for c in re.findall(_G, m[0])])
        return chr(0xe000+len(lists)-1)
    return _LIST.sub(one, part), lists


def _pair(before, taken, last):
    """Two values of one topic next to each other: (what happens to the first, what happens to the second, is it a change)."""
    if re.search('不是$', taken) and re.match(' ?,?(?:而|应该?)?(?:是|要|用)', before):
        return 'drop', 'want', True
    m = _TURN_FROM.search(taken) and re.match(' ?(?:to|with|by)', before) or _TURN_BETWEEN.search(before)
    if m:
        return ('want', '', False) if _NEG_HEAD.search(taken) else ('drop', 'only' if m.groupdict().get('only') else 'want', True)
    m = _NOT_BETWEEN.search(before)
    if m and (m['firm'] or last in ('want', 'only') and re.search('不是|not', before)):
        return last or 'want', 'drop', bool(m['firm'])


def _single(slot, value, before, after):
    """What the words directly around one value do with it."""
    plain, loose, dropped, wanted, _ = _TAILS[slot]
    free = slot == 'network' or loose.search(after)
    if slot == 'network' and re.match('的?(?:限制|禁令|封锁)', after) and re.search(rf'(?:{_REMOVE}|解除|放开|放宽)对?$', before):
        return 'drop' if value == '离线' else 'want', True
    if _STAYS.search(after):
        return 'want', False
    keep = _KEEP.search(before)
    if keep or _KEEP.search(after) and not dropped.search(after):
        return 'want' if keep and (keep['cut'] or keep['cut2']) and plain.search(after) else '', False
    if _DROP_BEFORE.search(before):
        return 'drop' if plain.search(after) or re.match(rf'(?:{_NOUN["format"]})*(?:因为|由于|太|免得|以免)', after) else '', False
    if dropped.search(after):
        return 'drop', False
    turn = _TURN_BEFORE.search(before)
    if _ONLY_BEFORE.search(before) and free or re.match(' ?only(?![a-z])', after):
        return 'only', bool(turn)
    if turn and loose.search(after):
        return 'only' if turn['only'] else 'want', True
    if re.search(rf'{_NEVER}|{_REMOVE}|只|仅|不(?={_ANY})', before) or _NOT_ALL.search(before):
        return '', False
    if _WANT_BEFORE.search(before) and (slot != 'format' or free or wanted.search(after)) or wanted.search(after) and not re.search('[了过]$', before):
        return 'want', False
    return 'spec' if _SPEC.search(before) and plain.search(after) else '', False


def _governed(shape, lists, values, own=(), files=()):
    """(op, turn, apart) for each mark: want, only, drop or nothing; whether it is a change; whether the clause speaks of something else."""
    marks = [m.start() for m in re.finditer(_G, shape)]
    behind = [shape[a+1:b][:48] for a, b in zip(marks, marks[1:]+[len(shape)])]
    slots = [values[group[-1]].slot for group in lists]
    result, except_for, taken = [], _EXCEPT.search(shape), ''
    for i, at in enumerate(marks):
        before, after = shape[marks[i-1]+1 if i else 0:at][-48:], behind[i]
        if i+1 < len(marks):
            # In 'V 不交 V' the middle belongs to the second value, in 'V 不要 V 要' to the first.
            link = _LINK.search(after)
            m = _DROP_BEFORE.search(after) or _ONLY_BEFORE.search(after) or link and _WANT_BEFORE.search(after[link.start():]) and link
            if m and (before or not _TAILS[slots[i+1]][3].search(behind[i+1])):
                after = after[:m.start()]
        aside = _TAILS[slots[i]][4]
        op, turn, apart = '', False, bool(aside and aside.search(after))
        pair = i and slots[i-1] == slots[i] and not files & {*lists[i-1], *lists[i]} and _pair(before, taken, result[-1][0])
        if pair:
            result[-1] = (pair[0], pair[2], False)
            op, turn = pair[1:]
        elif except_for and shape[at] in (except_for[1], except_for[3]):
            rest = except_for['rest'] or except_for['rest2'] or ''
            op = ('only' if re.search(rf'{_NEVER}|{_REMOVE}|不(?={_ANY})', rest) or _DROP_BEFORE.search(before) else
                  'drop' if re.search('都(?:可以|行|能|没问题)', rest) else
                  'want' if re.search('还|也|再|另', rest) else '')
        elif not apart:
            op, turn = ('want', False) if lists[i][0] in own else _single(slots[i], values[lists[i][-1]].value, before, after)
            if files & {*lists[i]} and (turn or op not in ('want', 'only')):
                op, turn = '', False
        result.append((op, turn, apart))
        taken = before
    return result


_LEAD = re.compile(r'[ \t]*(?:(?:[-+•·#]+|\(?\d{1,3}[.)、](?!\d)|[一二三四五六七八九十]{1,3}、)[ \t]*)*')
_QUOTED = re.compile(r'“([^“”]*)”|"([^"]*)"')
_MARKER = _rx(rf'{_TURN}|{_NEVER}|{_REMOVE}|只|{_GIVE}|{_NEED}')
_PAST = _rx(r'(?:上次|上回|昨天|前天|当时|(?<![\ue000-\uf8ff日号点天])(?:之前|以前)|原先|原来|曾经|刚才|早先)(?!的|说的|那)|\b(?:last time|previously|yesterday|earlier|used to|originally)\b')
_AGAIN = _rx(r'还是|仍|继续|按|沿用|维持|保持|恢复|也要|\b(?:still|again|keep)\b')
_ADDS = _rx(rf'追加|也(?!许|就是|不|别|没)|(?<![增更参])加(?:{_KIND})*{_G}|再(?=加|来|给|要|出|导|交|附|补|做|发|存|提供|生成|增)|另外|另(?=交|给|出|附|存)|同时|还(?=要|需|得|想|加|有|应|请|可以)|外加|附加|额外|加上|补充|补一|补上|顺[便带]|一并|一起|连同'
             r'|^[\s,.:;-]*(?:和|以及|并且|而且|还有)|\b(?:also|too|as well|additionally|in addition|plus|another|along with|on top of)\b')
_REJECTS = _rx(r'^(?:格式|版本?|文件|图片?)*(?:不行|不合适|不合要求|不合格|不够|太.{1,4})')
_OFFER = _rx(rf'(?:建议|推荐|考虑|\b(?:recommend|suggest|consider)\b)(?:{_KIND})*$')
_RECEIVED = _rx(r'(?<![没未请])收到(?=[ ,.!~]|$)|已经?(?:成功|全部|都|顺利)*(?:收到|完成|下载|验收|通过|拿到|看过|搞定|做好|导出|生成|保存|提交|交付|发送|发给|推送|发布)|(?:收到|完成|搞定|拿到|验收|通过)(?:都|已)?了'
                r"|(?:验收|审核|检查|测试|核对|校对)(?:已经?|都)?(?:通过|合格|完成)|没有?问题|\b(?:received|got (?:it|the)|looks good|approved|accepted|done|finished|completed)\b")
_VOID = _rx('(?:之前|以上|前面|上面|先前|原来|此前)(?:说|提|列|给)?(?:过|到)?的?(?:所有|全部)?[^,.;?!]{0,8}?(?:要求|条件|约定|安排)(?:全部?|都|一律|统统|就)?(?:作废|取消|撤回|不算|推翻|不要了|不用管)|(?:取消|撤回|作废|推翻)(?:之前|以上|前面|上面|先前|原来)的?(?:所有|全部)?[^,.;?!]{0,8}?(?:要求|条件|约定|安排)')
_LATER = _rx(r'先不|先别|暂时|暂不|目前不|现在不|等.{1,8}再|\b(?:for now|not yet|later)\b')
_WEAK_DONE = _rx(r'没有?问题|looks good')


def _open(f, values):
    """The sentence without quoted speech. A quoted value alone stays: 改为“SVG”格式."""
    said = False
    for m in _QUOTED.finditer(f):
        inside = [v for v in values if m.start() < v.start < m.end()]
        text = m[1] or m[2] or ''
        rest = len(text.strip())-sum(v.end-v.start for v in inside)
        if _MARKER.search(text) and rest or inside and rest > 4:
            said = True
            f = f[:m.start()]+' '*len(m[0])+f[m.end():]
            values = [v for v in values if v not in inside]
    return re.sub('[“”"]', ' ', f), values, said


_READ_FILE = re.compile(r'''(?:先看|查看|读取|参照|参考|打开|查阅|读一下|\b(?:read|open|inspect)\s+)\s*["']?(?:(?!导出|输出|交付|提交|保存|生成|改为|另存)[^\s,;，。；"']){1,160}\.$''')


def classify(role, text):
    """{'act', 'ops', 'clause'}. Each op is {'slot', 'value', 'op', 'span', 'clause', 'act', 'turn', 'about'}; spans are code points of the text.

    Further keys: 'named' (every typed value, also where nothing was decided), 'adds', 'firm' (an explicit agreement), 'loose' (a bare
    answer or a remark that is not a decision), 'relay' (somebody else's demand)."""
    found = _classify(role, text)
    return dict(found, ops=[dict(op) for op in found['ops']])


@lru_cache(maxsize=8192)
def _classify(role, text):
    f = re.sub('[*`|\ue000-\uf8ff]', ' ', fold(text))      # icon fonts use the characters that mark a value below
    f = re.sub(r'https?://[^\s\u3400-\u9fff]+', lambda m: ' '*len(m[0]), f)
    lead = _LEAD.match(f).end()
    f = ' '*lead+f[lead:]
    values = _values(f)
    if any(v.slot == 'meeting' for v in values) and _OTHER_DAY.search(f) and not re.search('会(?!员)|讨论|碰头', f):
        values = [v for v in values if v.slot != 'meeting']            # a train on Tuesday is no meeting
    if role == 'user' and '.' in f:
        # Do not infer an output format from a file explicitly opened for reading.
        values = [v for v in values if not (v.slot == 'format' and f[v.start-1:v.start] == '.'
                  and (_READ_FILE.search(f, max(0, v.start-180), v.start) or re.search('改名|重命名', f)))]
    named = list(dict.fromkeys((v.slot, v.value) for v in values))
    result = dict(act='other', ops=[], clause=text.strip(), named=named, adds=False, firm=False, loose=False, relay=False, void=False,
                  asks=set() if _WHY_HOW.search(f) else {slot for slot, *_ in asks_in(f)}, topics={slot for slot, *_ in asks_in(f)} | {v.slot for v in values})
    if role not in ('user', 'assistant'):
        result.update(act='unattributed', ops=[_op(v, 'mention', text, 'unattributed') for v in values])
        return result
    f, values, said = _open(f, values)
    yes = role == 'user' and _YES.match(f)
    # A label beginning with a confirmation word can precede a new order.
    if yes and (label := re.match(r'[\w ·-]{1,32}:\s*(?=请|务必|把|将)', f)):
        yes = None
        f = ' '*label.end()+f[label.end():]
    plain = _BY_YOU.sub(lambda m: ' '*len(m[0]), f)
    g = list(plain)
    for i, v in enumerate(values):
        start = v.start if f[v.start-1:v.start] != '.' else re.search(r'[^\s,;:\'()\[\]\u3400-\u9fff]*$', f[:v.start]).start()
        g[start:v.end] = chr(0xe000+i)*(v.end-start)
    g = ''.join(g)
    files = {i for i, v in enumerate(values) if f[v.start-1:v.start] == '.' and f[v.start-2:v.start-1].strip(' ,:(')}
    result['adds'] = bool(_ADDS.search(g))
    result['void'] = role == 'user' and bool(_VOID.search(f))
    return (_user if role == 'user' else _assistant)(result, text, f, g, values, files, said, yes)


def _op(v, op, clause, act, turn=False, negative=False, subject=frozenset(), part='', later=False):
    return dict(later=later, slot=v.slot, value=v.value, op=op, span=(v.start, v.end), clause=clause, act=act, turn=turn, negative=negative, about=subject, part=part)


def _trim(text):
    return text.strip(' \t\r\n,，、。.;；!！~～:：')


def _finished_span(text):
    simple = _FINISHED.search(text)
    if '已' in text:
        seen = set()
        for start in _ALREADY.finditer(text, 0, simple.start() if simple else len(text)):
            if end := _AFTER_ALREADY.search(text, start.end(), seen):
                return start.start(), end.end()
    return simple.span() if simple else None


def _claimed(text, span):
    """'已导出' counts. '请确认已导出', '导出完成后 …' and '已完成 80%' do not."""
    return span and not _NOT_YET.search(text[:span[0]]+' | '+text[span[1]:])


def _parts(f, g, values, files):
    # 'No network access' carries its own order.
    own = {i for i, v in enumerate(values) if re.match('不(?!用)|禁|无需', f[v.start:v.end])}
    for a, b in _clauses(g):
        shape, lists = _shape(g[a:b])
        yield a, b, g[a:b], shape, lists, _governed(shape, lists, values, own, files)


def _asked(part, shape, i, op):
    """A yes/no question about a value. 'Why does the PDF look blurred?' asks for an explanation, not for a decision."""
    if _WHY_HOW.search(shape):
        return False
    after = shape[shape.index(chr(0xe000+i))+1:]
    return bool(op or _OPEN_END.search(after) or _ALTERNATIVE.search(part))


def _assistant(result, text, f, g, values, files, said, yes):
    parts, states = list(_parts(f, g, values, files)), []
    for a, b, part, shape, lists, marks in parts:
        plain = _NO_FAULT.sub('', part)
        failed, done = _FAILED.search(plain), _finished_span(plain)
        if failed and _MAY.search(plain, 0, failed.start()):
            failed = None
        state = ('question' if _ASK.search(plain) else
                 'other' if failed and done and done[0] >= failed.end() and '已' in plain[slice(*done)] else
                 'report_failed' if failed else 'report_done' if _claimed(plain, done) else
                 'other' if _AGAINST.search(plain) else 'suggest' if _SUGGEST.search(plain) else 'plan' if _PLAN.search(plain) else '')
        if not state and states and states[-1] in ('suggest', 'plan'):
            state = states[-1]
        states.append(state)
    if _IF.search(g) and not _SUGGEST.search(g):
        states = ['other']*len(states)
    for i, (state, part) in enumerate(zip(states, parts)):
        if not part[4] and state in ('report_failed', 'question'):
            # 'Tried to export the PDF, but it failed' and 'Switch to SVG, is that fine?' speak of the clause before.
            over = ('report_done', '') if state == 'report_failed' else ('suggest', '')
            states[:i] = [state if s in over else s for s in states[:i]]
    for (a, b, part, shape, lists, marks), state in zip(parts, states):
        for i, (group, (op, turn, apart)) in enumerate(zip(lists, marks)):
            act, kind = state, 'mention'
            if apart or state == 'report_done' and op == 'drop':
                act = 'other'
            elif state == 'question':
                kind = 'ask' if _asked(part, shape, i, op) else 'mention'
            elif state == 'suggest':
                kind = 'offer' if op or _OFFER.search(shape[:shape.index(chr(0xe000+i))]) else 'mention'
            elif not state and op and _IMPERATIVE.match(shape):
                act, kind = 'suggest', 'offer'
            for n in group:
                result['ops'].append(_op(values[n], kind, _trim(text[a:b]), act or 'other', turn, op == 'drop', about(part)))
    acts = [op['act'] for op in result['ops']] if any(op['act'] != 'other' for op in result['ops']) else states
    result['act'] = next((act for act in ('question', 'report_failed', 'report_done', 'suggest', 'plan') if act in acts), 'other')
    return result


def _user(result, text, f, g, values, files, said, yes):
    g = _TAG_QUESTION.sub(lambda m: ' '*len(m[0]), g)
    told = _SAID.search(g)
    condition = _IF.search(_POLITE_IF.sub(lambda m: ' '*len(m[0]), g))
    if told and not (condition and condition.start() < told.start()) or said and not values and not _DIRECT.search(g):
        demand = told and (told['rule'] or told['verb'] in ('要求', '规定', '希望', '需要', '想要', '只要', '只收', '只接受', 'require', 'requires', 'required', 'want', 'wants', 'asked'))
        result.update(act='quoted', relay=bool(demand and not re.match('助手|ai|模型|机器人|assistant', told[0])))
        return result
    if condition:
        orders, would = False, []
        for a, b, part, shape, lists, marks in _parts(f, g, values, files):
            for group, (op, _, _) in zip(lists, marks):
                orders = orders or bool(op)
                if op in ('want', 'only'):
                    would.extend((values[n].slot, values[n].value) for n in group)
        result.update(act='hypothetical', relay=orders and not _ASK.search(g), would=list(dict.fromkeys(would)))
        return result
    cancel = MEETING_CANCEL.search(f)
    if cancel and not re.search(r'(?:不要|不用|不必|别|先别|先不|暂不|不(?:再|要|用)?)\s*$', f[:cancel.start()]):
        result.update(act='cancel', relay=False)
        result['ops'] = [_op(Value('meeting', '会议', *cancel.span()), 'drop', _trim(text), 'cancel', negative=True)]
        return result
    parts = list(_parts(f, g, values, files))
    asks = [_ASK.search(part[2]) for part in parts]
    if asks and asks[-1] and (not parts[-1][4] or asks[-1][0] == '?'):
        asks = [asks[-1]]*len(asks)
    trouble = [bool(_FAILED.search(plain) or _COMPLAINT.search(plain)) for plain in (_NAMED_FAULT.sub(' ', _NO_FAULT.sub('', part[2])) for part in parts)]
    states = []
    for k, (a, b, part, shape, lists, marks) in enumerate(parts):
        state = 'question' if asks[k] else 'keep' if _KEEP.search(shape) else 'report_failed' if trouble[k] else ''
        if not state and lists and (got := _RECEIVED.search(part)) and not _NOT_YET.search(part[:got.start()]+' | '+part[got.end():]):
            state = 'report_failed' if any(trouble) else 'report_done'
        states.append(state)
        past = _PAST.search(part) and not _AGAIN.search(part)
        for i, (group, (op, turn, apart)) in enumerate(zip(lists, marks)):
            if state == 'question':
                kind = 'ask' if _asked(part, shape, i, op) else 'mention'
            elif state == 'keep':
                kind = op
            elif state in ('report_failed', 'report_done'):
                kind = 'drop' if op == 'drop' else 'mention'
            elif op == 'spec':
                kind = 'mention' if any(trouble) else 'want'
            else:
                kind = '' if past and not turn and op in ('want', 'only') else op
                if not kind and _STILL.match(shape):
                    kind, turn = 'want', True                          # '想想还是 214 字'
                kind = kind or ('bare' if _BARE.match(shape) else 'mention')
                state = 'cancel' if kind == 'drop' else 'require' if kind in ('want', 'only') else ''
            for n in group if kind else ():
                result['ops'].append(_op(values[n], kind, _trim(text[a:b]), state or 'other', turn, op == 'drop', about(part), _narrow_part(shape, i, turn), op == 'drop' and bool(_LATER.search(g))))
                result['ops'][-1]['at'] = k
            state = states[-1]
    _settle(result, parts, trouble)
    kinds = {op['op'] for op in result['ops']}
    refusal = _NO.match(f)
    if any(asks) or re.fullmatch(r'(?:我)?(?:只(?:是|想)?|就是|仅仅是)?(?:随口|随便)?问(?:问|一下)(?:而已|罢了)?[.!\s]*', f):
        act = 'question'
    elif 'keep' in states:
        act = 'keep'
    elif yes:
        act = 'confirm'
        result['firm'] = bool(yes['firm'])
    elif 'report_done' in states:
        act = 'report_done'
    elif any(op['turn'] and op['op'] in ('want', 'only', 'drop') for op in result['ops']) or 'drop' in kinds and kinds & {'want', 'only'}:
        act = 'revise'
    elif 'drop' in kinds or refusal and not result['ops']:
        act = 'cancel'
        result['firm'] = bool(refusal)
    elif kinds & {'want', 'only'}:
        act = 'require'
    elif 'report_failed' in states:
        act = 'report_failed'
    elif _DIRECT.search(g) or _IMPERATIVE.match(g):
        act = 'revise' if _rx(rf'{_TURN}|改(?!进|善|天|日|动)').search(g) else 'cancel' if _rx(rf'^[\s,.:;-]*(?:请|把|将)?.{{0,12}}(?:{_REMOVE})').match(g) else 'require'
    else:
        act = 'other'
    if act in ('require', 'revise') and _IMPERATIVE.match(g):
        # 'Export PNG first.' names the object without a Chinese modal verb.
        for op in result['ops']:
            if op['op'] in ('mention', 'bare') and op['act'] in ('other', ''):
                op.update(op='want', act=act)
    result['act'] = act
    return result


def _narrow_part(shape, i, turn):
    """The thing named before a change, when it is neither the value nor the deliverable as a whole: 图例 in '把图例改成中文'."""
    m = turn and re.match(rf'([^{_G[1:-1]}]*?)(?:{_TURN})', shape)
    rest = _GENERIC.sub('', m[1]) if m else ''
    return '' if about(rest) else rest


def _settle(result, parts, trouble):
    """'PNG 太糊了，换成 SVG': the value complained about is the one that is replaced. A bare value next to a decision is wanted."""
    ops = result['ops']
    for op in ops:
        later = [o for o in ops if o['at'] > op['at'] and o['slot'] == op['slot'] and o['value'] != op['value'] and o['op'] in ('want', 'only')]
        shape = parts[op['at']][3]
        if op['op'] in ('mention', 'bare') and op['act'] != 'report_done' and later:
            if any(o['turn'] for o in later) and (op['op'] == 'bare' or trouble[op['at']]) or _REJECTS.search(re.sub(f'^.*?{_G}', '', shape)):
                op.update(op='drop', act='revise', turn=True)
    decided = any(o['op'] in ('want', 'only', 'drop') for o in ops)
    for op in ops:
        if op['op'] == 'bare':
            op.update(op='want', act='require') if decided else op.update(op='mention')
            result['loose'] = not decided


# ---- Which decision still stands. A statement is the result of classify() plus where it was said:
# path, session, message (row id), offset, first (first sentence of its message), role, time (None = unknown), quote.
def before(a, b):
    """True or False when the order is known. Two sessions can only be compared by time, and only if both have one."""
    if a['path'] == b['path']:
        return (a['message'], a['offset']) < (b['message'], b['offset'])
    if a['time'] and b['time'] and a['time'] != b['time'] and (a['time'] < b['time']) == (a['at'] < b['at']) and a['at'] != b['at']:
        return a['time'] < b['time']
    return None


_UNDATED = '至少一条原话的时间缺失或相同，无法判断先后'


def arrange(statements):
    """A sequence that respects every known order. Clocks may jump back inside a session, its own order never does."""
    sessions = {}
    for s in statements:
        sessions.setdefault(s['path'], []).append(s)
    for rows in sessions.values():
        rows.sort(key=lambda s: (s['message'], s['offset']))
        latest = next((s['time'] for s in rows if s['time']), float('inf'))
        for s in rows:
            latest = max(latest, s['time']) if s['time'] else latest
            s['at'] = latest
    return sorted(statements, key=lambda s: (s['at'], s['session'], s['path'], s['message'], s['offset']))


def _essential(rows, slot, keep=400):
    """People repeat themselves. Before the latest rows only the last use of each wording can still matter."""
    if len(rows) <= keep:
        return rows
    last = {}
    for n, s in enumerate(rows[:-keep]):
        last[tuple(sorted((op['value'], op['op'], op['turn'], *sorted(op['about'])) for op in _decisions(s, slot))), s['void']] = n
    return [rows[n] for n in sorted(last.values())]+rows[-keep:]


def _apart(a, b):
    """Both name what they speak of, and it is not the same thing: a new format for figure 3 leaves the manuscript alone."""
    x, y = a['about'], b['about']
    if a['slot'] == 'length' and a['value'].rpartition(' ')[2] != b['value'].rpartition(' ')[2]:
        return True
    if not x or not y or x & y:
        return False
    return not ('图' in y and any(n[1:] for n in x if n[0] == '图' and n != '图注'))


def _decisions(statement, slot):
    return [op for op in statement['ops'] if op['slot'] == slot and op['op'] in ('want', 'only', 'drop')]


class _State:
    """The decisions about one topic. live: what is wanted and by whom; dead: what replaced it; open: pairs nobody has settled."""

    def __init__(self, slot):
        self.slot, self.single = slot, TOPICS[slot]['kind'] == 'single'
        self.live, self.dead, self.open, self.bans, self.known = {}, {}, {}, {}, set()
        self.killers, self.cleared = {}, None

    def effect(self, t, ops, value, s, own):
        """What a later statement t does to value, which s asked for."""
        wants = {op['value'] for op in ops if op['op'] != 'drop'}
        drops = [op for op in ops if op['op'] == 'drop' and op['value'] == value and not _apart(op, own)]
        if drops:
            return 'kill'
        if value in wants or not wants or all(_apart(op, own) for op in ops if op['op'] != 'drop'):
            return ''
        if any(op['op'] == 'only' for op in ops):
            return 'kill'
        turn = [op for op in ops if op['turn'] and op['op'] == 'want']
        if turn:
            if turn[0]['part'] and turn[0]['part'] not in s['quote']:
                return '后一条只提到「'+turn[0]['part']+'」，不确定是否影响前一条'
            named = {op['value'] for op in ops if op['op'] == 'drop'}
            if self.single:
                return 'kill'
            if named:
                return '' if named & self.known else '改动里说的旧值与这条不一致'
            others = [v for v, held in self.live.items() if v not in wants and any(before(o, t) and not _apart(op, turn[0]) for o, op in held)]
            settled = [v for v in others if not any({v, w} <= {*pair} for pair in self.open for w in others if w != v)]
            return '有多项同时有效，改动没有指明替换哪一项' if len(others) > 1 and settled else 'kill'
        # Unknown section names need not be in the language dictionary. An explicit change
        # can replace an earlier choice only for the same written object.
        if self.slot == 'language' and len(ops) == 1 and not t['adds']:
            op = ops[0]
            start, end = op['span']
            if _TURN_BEFORE.search(fold(t['quote'][:start]).rstrip()):
                def object_of(text):
                    m = re.fullmatch(r'\s*(?:撰写|写|标注|编写|书写)\s*([^，,。；;！？!?]{1,36}?)(?:吧|啊|哦)?[。.!！\s]*', text)
                    return m and m[1].strip()
                subject = object_of(t['quote'][end:])
                if subject and subject == object_of(s['quote'][own['span'][1]:]):
                    return 'kill'
        if t['adds'] or wants <= self.live.keys() or wants & {op['value'] for op in _decisions(s, self.slot) if op['op'] != 'drop'}:
            return ''
        return '后一条没有说明是替换还是追加'

    def apply(self, t):
        ops = _decisions(t, self.slot)
        if self.slot == 'meeting' and any(op['op'] == 'drop' and op['value'] == '会议' for op in ops):
            # '取消开会' / '不开了' cancels every meeting time in force, not one named weekday.
            for value, held in list(self.live.items()):
                for s, own in list(held):
                    order = before(s, t)
                    if order:
                        held.remove((s, own))
                        self.dead.setdefault(value, []).append((s, own, t))
                    elif order is None:
                        self.open.setdefault((value, None), ('后一条取消了会议，没有说明是否包括其他会话里的这一条', []))[1].append(t)
                if not held:
                    del self.live[value]
            self.cleared = t
        if t['void'] and (not t['asks'] or self.slot in t['asks']):
            # 'All earlier requirements are void' reaches its own chat. Whether it means other chats is for the user to say.
            for value, held in list(self.live.items()):
                for s, own in [pair for pair in held if pair[0]['path'] == t['path']]:
                    held.remove((s, own))
                    self.dead.setdefault(value, []).append((s, own, t))
                if held:
                    self.open.setdefault((value, None), ('后一条撤回了之前的要求，没有说明是否包括其他会话里的这一条', []))[1].append(t)
                else:
                    del self.live[value]
        wants = [op for op in ops if op['op'] != 'drop']
        fresh = {op['value'] for op in wants}-self.live.keys()
        for value, held in list(self.live.items()):
            for s, own in list(held):
                effect, order = self.effect(t, ops, value, s, own), before(s, t)
                if effect == 'kill' and order:
                    held.remove((s, own))
                    self.dead.setdefault(value, []).append((s, own, t))
                elif effect:
                    reason = effect if order else _UNDATED
                    for other in [op['value'] for op in wants] or [None]:
                        self.open.setdefault((value, other), (reason, []))[1].append(t)
            if not held:
                del self.live[value]
        for op in wants:
            for k in self._unordered(t):
                other = [o for o in _decisions(k, self.slot) if o['op'] != 'drop']
                hit = any(o['op'] == 'drop' and o['value'] == op['value'] and not _apart(o, op) for o in _decisions(k, self.slot))
                if op['value'] in fresh and (hit or op['value'] not in {o['value'] for o in other} and any((o['op'] == 'only' or o['turn']) and not _apart(o, op) for o in other)):
                    for o in [o['value'] for o in other if o['value'] in self.live] or [None]:
                        self.open.setdefault((op['value'], o), (_UNDATED, []))[1].append(k)
        # Naming both sides, or adding one of them, settles a doubt.
        for pair in [p for p in self.open if p[1] and ({*p} <= {op['value'] for op in wants} or t['adds'] and {*p} & {op['value'] for op in wants}-fresh)]:
            if all(before(s, t) for v in pair for s, _ in self.live.get(v, ())):
                del self.open[pair]
        for op in ops:
            if op['op'] == 'drop':
                if op['value'] not in self.known and not wants and not op.get('silent'):
                    self.bans.setdefault(op['value'], []).insert(0, (t, op))
            else:
                self.live.setdefault(op['value'], []).insert(0, (t, op))
                self.bans.pop(op['value'], None) if all(before(s, t) for s, _ in self.bans.get(op['value'], ())) else None
            self.known.add(op['value'])
        if any(op['op'] != 'want' or op['turn'] for op in ops):
            same = self.killers.setdefault((not t['time'], *sorted((op['op'], op['value'], op['turn']) for op in ops)), {})
            same.pop(t['path'], None)
            same[t['path']] = t

    def _unordered(self, t):
        """Explicit earlier statements whose order towards t is unknown; two sessions per wording are enough."""
        for same in self.killers.values():
            for k in list(same.values())[-2:]:
                if k['path'] != t['path'] and before(k, t) is None:
                    yield k


def ident(section, slot, values, sources):
    """Stable for the same evidence, whatever is selected, hidden or reordered around it."""
    # One answer can confirm two dimensions. Keep independent checkboxes while
    # preserving both exact quotes, offsets, and ids for single-field answers.
    parts = sorted(f"{s.get('session')}|{s.get('reference', '')}|{s.get('offset', s.get('seq'))}"
                   + ('|'+s['choice_field'] if 'choice_field' in s else '') for s in sources)
    return 'h-'+sha256('\n'.join([section, slot, *sorted(values), *parts]).encode()).hexdigest()[:10]


_KINDS = {'question': '用户提问', 'confirm': '用户确认'}


def cite(s, kind=''):
    if 'picked' in s:
        return s['picked']['evidence'][0]
    return dict(kind=kind or ('导出原文' if s['role'] not in ('user', 'assistant') else _KINDS.get(s['act'], '用户原话') if s['role'] == 'user' else
                              '助手建议' if s['act'] in ('suggest', 'question') else '助手报告'), source=s)


def _item(section, slot, values, text, basis, evidence, note='', replaced=(), sides=(), **more):
    seen = {}
    for e in evidence:
        seen.setdefault(id(e['source']), e)
    evidence = list(seen.values())
    sources = [e['source'] for e in evidence] or [e['source'] for side in sides for e in side['evidence']]
    return dict(id=ident(section, slot, values, sources), text=text, slot=slot, values=list(values), basis=basis, note=note, evidence=evidence,
                replaced_by=list(replaced), sides=list(sides), **more)


_MARK = re.compile(r'^(?:现在|最后|请|那就|那|就)?(?:改为|改成|改用|换成|换为|换用|调整为|调整成|变更为|更改为|修改为|替换为|替换成|切换到|切换为)\s*(?=\S)')
_OPENER = re.compile(r'^(?:我?(?:建议|推荐)(?:你|您)?|(?:也|还)?可以(?:考虑)?|(?:是否|要不要|需不需要|能不能|可否)(?:需要)?)\s*(?=\S)')


def proposed(text):
    """'另外建议把附图导出 PNG' as the user would order it."""
    return re.sub(r'^(?:另外|此外|同时|还)?[，,\s]*(?:我?(?:建议|推荐)(?:你|您)?)?(?:我?(?:可以|能)|不妨|最好)?\s*(?=\S)', '', text)


def _wording(slot, values, op, live=None):
    """The clause that decided it. Once a part of it has been revoked, only what is left is named."""
    text = _MARK.sub('', op['clause'])
    if live is not None and any(v not in live for v in op.get('with', ())):
        text = TOPICS[slot]['label']+' '+'、'.join(values)
    return text


def newest(statements):
    return sorted(statements, key=lambda s: (s['time'] is None, -(s['time'] or 0), s['session'], -s['message'], s['offset']))


def _answers(statements):
    """'好的' and '同意' carry no value of their own. They refer to what the assistant offered in the turn before."""
    turns, own = {}, {}
    for s in statements:
        if s['role'] == 'assistant':
            turns.setdefault((s['path'], s['turn']), []).append(s)
        elif s['role'] == 'user' and s['act'] == 'question':
            own.setdefault((s['path'], s['turn']+1), []).append(s)
    for s in statements:
        s['echo'], s['backs'], s['agreed'] = [], [], s['role'] == 'user' and s['act'] == 'confirm'
        if s['role'] != 'user':
            continue
        said = turns.get((s['path'], s['turn']), [])
        # 'PDF 还是 SVG？' of the user, answered by the user: his question is closed, and with it the advice on just these.
        for q in own.get((s['path'], s['turn']), ()) if s['act'] not in ('question', 'hypothetical', 'quoted') else ():
            ways = {(op['slot'], op['value']): op['about'] for op in q['ops'] if op['op'] == 'ask'}
            bare = [op for op in s['ops'] if op['op'] == 'mention' and ((op['slot'], op['value']) in ways or len(_trim(s['quote'])) <= len(op['value']))]
            for op in bare if len(ways) > 1 else ():
                op.update(op='want', act='require')
            slots = {slot for slot, _ in ways} & {op['slot'] for op in s['ops'] if op['op'] in ('want', 'only')} if len(ways) > 1 else ()
            for slot in slots:
                q['ops'], q['asks'] = [op for op in q['ops'] if op['slot'] != slot], q['asks']-{slot}
                for a in said:
                    if a['act'] == 'suggest' and not SEPARATE.search(a['quote']):
                        a['ops'] = [op for op in a['ops'] if op['slot'] != slot or (slot, op['value']) in ways and op['about'] and op['about'] != ways[slot, op['value']]]
        offers = [(a, op) for a in said for op in a['ops'] if op['op'] in ('offer', 'ask')]
        names = {(op['slot'], op['value'], op['negative']) for _, op in offers}
        decided = any(op['op'] in ('want', 'only', 'drop') for op in s['ops'])
        refused = s['act'] == 'cancel' and s['firm']
        if not decided and s['first'] and (s['act'] == 'confirm' or refused):
            if s['firm'] and len(names) == 1:
                a, op = offers[-1]
                s['ops'] = [dict(op, op='want' if op['negative'] == refused else 'drop', clause=_OPENER.sub('', op['clause']), turn=False, act=s['act'], silent=True)]
                s['backs'], s['adds'], s['agreed'] = [a], a['adds'], not refused
            else:
                s['echo'] = [(slot, value) for slot, value, _ in names]
        elif s['act'] == 'confirm':
            s['adds'] |= any(a['adds'] for a, op in offers if (op['slot'], op['value']) in {(o['slot'], o['value']) for o in s['ops']})
        elif s['loose']:
            # 'SVG' is an answer only if somebody asked for a format.
            asked = {slot for a in said if a['act'] == 'question' for slot in a['topics']}
            for op in s['ops']:
                backs = [a for a, o in offers if (o['slot'], o['value']) == (op['slot'], op['value'])]
                if op['op'] == 'mention' and (backs or op['slot'] in asked):
                    op['op'], s['backs'], s['agreed'] = 'want', backs or [a for a in said if op['slot'] in a['topics']][-1:], bool(backs)
        elif s['act'] == 'report_done' and _WEAK_DONE.search(fold(s['quote'])):
            # 'PDF 没问题' after an offer agrees, after an export it accepts the file.
            for op in s['ops']:
                backs = [a for a, o in offers if o['op'] == 'offer' and (o['slot'], o['value']) == (op['slot'], op['value'])]
                if backs and op['act'] == 'report_done':
                    op.update(op='want', act='confirm')
                    s['backs'], s['agreed'] = backs, True


CHOSEN = '交接时由你选择'
# Another file or part of the figure can have its own format.
SEPARATE = re.compile(r'另存|另外|单独|额外|分别|附录|图例|子图|附图|插图|缩略图|源文件|补充图|明细表|单列')


def _held(state, value):
    order = {id(s): n for n, s in enumerate(newest([s for s, _ in state.live[value]]))}
    return sorted(state.live[value], key=lambda pair: order[id(pair[0])])


def _doubts(result, state, decide, chosen):
    """Unsettled pairs, shown as the newest statement against the rest. One choice may uncover the next doubt."""
    slot, label = state.slot, TOPICS[state.slot]['label']
    # Resolve revised counts before rendering either side of a format conflict.
    # Preserve the order of independent deliverables and explicit additions.
    if slot == 'format' and state.open:
        for value, pairs in state.live.items():
            if len(pairs) > 1:
                groups = _format_groups(result, value, pairs)
                active = {id(op) for group in groups for _, op in group}
                pairs[:] = [(s, op) for s, op in pairs if id(op) in active]
    while True:
        nodes, reasons = {}, {}
        for (a, b), (why, by) in state.open.items():
            if a in state.live and (b is None or b in state.live):
                for one, other in ((a, b or id(by[-1])), (b or id(by[-1]), a)):
                    nodes.setdefault(one, set()).add(other)
                reasons[a, b] = why
                if b is None:
                    nodes[id(by[-1])].add(a)
                    reasons[id(by[-1])] = by[-1]
        settled, seen, items = False, set(), []
        for start in sorted(nodes, key=str):
            if start in seen:
                continue
            group, queue = [], [start]
            while queue:
                node = queue.pop()
                if node not in seen:
                    seen.add(node)
                    group.append(node)
                    queue.extend(nodes[node])
            said = {node: [(reasons[node], None)] if node in reasons else _held(state, node) for node in group}
            last = max((s for held in said.values() for s, _ in held), key=lambda s: (s['time'] or 0, s['at'], s['path'], s['message'], s['offset']))
            newer = sorted((n for n in group if any(s is last for s, _ in said[n])), key=str)
            older = sorted((n for n in group if n not in newer), key=lambda n: (said[n][0][0]['time'] or 0, str(n)))
            if not older:
                older, newer = newer[:1], newer[1:]
            sides = []
            for side, part in (('a', older), ('b', newer)):
                texts = dict.fromkeys(_wording(slot, [n], op) if op else _trim(s['quote']) for n in part for s, op in said[n][:1])
                sides.append(dict(side=side, text='；'.join(texts), evidence=[cite(s) for n in part for s, _ in said[n][:3]]))
            values = [n for n in older+newer if n not in reasons]
            why = next(reasons[pair] for pair in reasons if isinstance(pair, tuple) and pair[0] in group)
            item = _item('conflicts', slot, values, label+'：'+' / '.join(side['text'] for side in sides), 'user', (), why+'，需要你选择', sides=sides)
            choice = decide(item['id'])
            banned = any(n in reasons for n in group)
            if choice in ('a', 'b') or choice == 'both' and not banned:
                kept, gone = (older, newer) if choice == 'a' else (newer, older) if choice == 'b' else (group, [])
                for n in gone:
                    for s, op in state.live.pop(n, ()):
                        state.dead.setdefault(n, []).append((s, op, said[kept[0]][0][0]))
                        chosen[n] = item['id']
                chosen.update((n, item['id']) for n in kept)
                state.open = {pair: v for pair, v in state.open.items() if not (pair[0] in group and (pair[1] is None or pair[1] in group) and
                              (choice == 'both' or {pair[0], pair[1]} & {*gone, None}))}
                settled = True
                break
            items.append((item, values))
        if not settled:
            result['conflicts'].extend(item for item, _ in items)
            return {v for _, values in items for v in values}


_COPY_COUNT = re.compile(r'(?<![\d.])([1-9]\d{0,4}|[一二两三四五六七八九十百]{1,6})\s*份')


def repeated_counts(ops):
    counted = [o['value'] for o in ops if o['slot']=='format' and o['op'] in ('want','only','drop')
               and _COPY_COUNT.search(o['clause'])]
    return len(counted) > len(set(counted))


def _format_groups(result, value, held):
    """A later number of copies is a revision, not evidence for the old number.

    Process in conversation order (including offsets inside a message). Distinct
    deliverables and explicit additions must remain independent requests.
    """
    counted = [(s, op, _COPY_COUNT.search(op['clause'])) for s, op in reversed(held)]
    if sum(bool(n) for _, _, n in counted) < 2:
        return [held]
    groups, extras = {}, {}
    for s, op, count in counted:
        key = (s['path'], op['about'])
        if not count:
            groups.setdefault(None, []).append((s, op))
            continue
        if s['adds'] and op['op'] != 'only' and not op['turn']:
            extras.setdefault(key, []).append((s, op))
            continue
        if op['op']=='only' or op['turn'] or re.search('(?:只|仅)(?:要|需|导出|交)', op['clause']):
            for prior, added in extras.pop(key, []):
                result['superseded'].append(_item(
                    'superseded', 'format', [value], _wording('format', [value], added),
                    'user', [cite(prior)], replaced=[cite(s)]))
        previous = groups.setdefault(key, [])
        if previous and _COPY_COUNT.search(previous[-1][1]['clause'])[1] != count[1]:
            result['superseded'].append(_item(
                'superseded', 'format', [value], _wording('format', [value], previous[-1][1]),
                'user', [cite(row) for row, _ in reversed(previous)], replaced=[cite(s)]))
            previous.clear()
        previous.append((s, op))
    return [list(reversed(group)) for group in groups.values()] + [[row] for rows in extras.values() for row in rows]


def _standing(result, state, disputed, chosen, offers):
    """What is wanted, what is forbidden and what has been replaced."""
    slot, groups = state.slot, {}
    for value in state.live:
        if value not in disputed:
            rows = state.live[value]
            split = _format_groups(result, value, rows) if slot == 'format' and len(rows)>1 else [rows]
            for group in split:
                pairs = _held(state, value) if group is rows else group
                s, op = pairs[0]
                groups.setdefault((id(s), op['clause'], op['op'] == 'pick'), {})[value] = pairs
    for group in groups.values():
        values = list(group)
        held = [pair for pairs in group.values() for pair in pairs]
        s, op = held[0]
        if 'picked' in s:
            result['current'].append(dict(s['picked'], values=values, text=op['clause'], basis='user_choice', note=CHOSEN))
            continue
        op = dict(op, **{'with': [o['value'] for o in s['ops'] if o['slot'] == slot and o['clause'] == op['clause'] and o['op'] in ('want', 'only')]})
        evidence = [cite(one) for one in newest({id(one): one for one, _ in held}.values())]
        if s['agreed'] or s['backs']:
            backs = s['backs'] or [a for value in values for a, _ in reversed(offers.get(value, [])) if a['role'] == 'assistant' and a['path'] == s['path'] and before(a, s)][:1]
            evidence = [cite(s, '用户确认' if s['agreed'] else ''), *(cite(a) for a in backs), *evidence]
        notes = [CHOSEN] if any(value in chosen for value in values) else []
        if any(before(killer, s) for value in values for _, _, killer in state.dead.get(value, ())):
            notes.append('此前曾取消，后来又重新要求')
        if slot == 'deadline' and not any(c.isdigit() for c in values[0]):
            notes.append('相对日期，以原话的时间为准')
        item = _item('current', slot, values, _wording(slot, values, op, state.live), 'user_choice' if notes[:1] == [CHOSEN] else 'user_confirmed' if s['agreed'] else 'user',
                     evidence, '；'.join(notes))
        if notes[:1] == [CHOSEN]:
            item['id'] = chosen[values[0]]
        result['current'].append(item)
    for value, held in state.bans.items():
        if value not in state.live:
            result['current'].append(_item('current', slot, [], _wording(slot, [], held[0][1]), 'user', [cite(s) for s, _ in held], ban=value))
    gone = {}
    for value, rows in state.dead.items():
        if value not in state.live:
            s, op, killer = max(rows, key=lambda row: row[0]['at'])
            gone.setdefault((id(s), op['clause'], id(killer)), []).append(value)
    for values in gone.values():
        rows = [row for value in values for row in state.dead[value]]
        first = newest([s for s, _, _ in rows])[0]
        op = next(op for s, op, _ in rows if s is first)
        text = _wording(slot, values, op) if len(values) == sum(o['clause'] == op['clause'] and o['slot'] == slot and o['op'] != 'mention' for o in first['ops']) else TOPICS[slot]['label']+' '+'、'.join(values)
        killers = newest({id(k): k for _, _, k in rows}.values())
        killers = [k for killer in killers for k in (killer, *killer['backs'])]
        later = any(o['value'] in values and o['later'] for k in killers for o in _decisions(k, slot))
        result['pending' if later else 'superseded'].append(_item(
            'superseded', slot, values, _trim(killers[0]['quote']) if later else text, 'user_choice' if values[0] in chosen else 'user',
            [cite(k) for k in killers]*later+[cite(s) for s in newest([s for s, _, _ in rows])],
            '你说的是暂时不做，之后是否恢复待确认' if later else CHOSEN if values[0] in chosen else '', () if later else [cite(k) for k in killers]))


def _last(rows):
    """The latest one per session and the latest dated one: enough to tell whether anything came after a given statement."""
    latest = {}
    for s in rows:
        latest[s['path']] = s
        if s['time']:
            latest[None] = s
    return latest


def _after(s, latest):
    return any(before(s, k) for k in (latest.get(s['path']), latest.get(None)) if k)


_BY_HEARSAY = {'quoted': '转述他人的要求，是否采用待确认', 'hypothetical': '带条件的要求，条件是否成立待确认'}


def _pending_groups(waiting, slot):
    """Keep an either/or question together even if just one option gets a reply."""
    questions, replies = {}, {}
    for (value, negative), evidence in waiting.items():
        if negative or not value:
            continue
        for e in evidence:
            s = e['source']
            if s['role'] != 'user' or s['act'] != 'question' or not re.search(r'还是|或|\bor\b', s['quote'], re.I):
                continue
            options = {op['value'] for op in s['ops'] if op['slot'] == slot and op['op'] == 'ask'}
            if len(options) > 1:
                values, sources = questions.setdefault(id(s), ({}, [e]))
                values[value] = None
                replies.setdefault((s['path'], s['turn']+1, value), set()).add(id(s))

    groups = {}
    for (value, negative), evidence in waiting.items():
        rest = []
        for e in evidence:
            s = e['source']
            if not negative and id(s) in questions:
                continue
            matches = replies.get((s['path'], s['turn'], value), ()) if not negative else ()
            if len(matches) == 1 and (s['role'] == 'assistant' or s.get('echo')):
                questions[next(iter(matches))][1].append(e)
            else:
                rest.append(e)
        if rest:
            key = tuple(sorted(id(e['source']) for e in rest)), negative
            groups.setdefault(key, ([], rest))[0].append(value)
    for values, evidence in questions.values():
        yield False, list(values), evidence, True
    for (_, negative), (values, evidence) in groups.items():
        yield negative, values, evidence, False


def _waiting(result, state, statements, users, echoes, offers, decide, chosen):
    """Questions and suggestions nobody has decided. Only a later word about the same value closes them."""
    slot = state.slot
    cut = state.cleared
    if cut is not None:
        users = [s for s in users if not before(s, cut)]
        echoes = [u for u in echoes if not before(u, cut)]
    decided = [s for s in users if _decisions(s, slot)]
    any_want = _last([s for s in decided if any(op['op'] != 'drop' for op in _decisions(s, slot))])
    waiting = {}

    def wait(key, s, kind=''):
        waiting.setdefault(key, []).append(cite(s, kind))
    for value, rows in offers.items():
        named = _last([s for s in users if any(op['value'] == value for op in _decisions(s, slot)) or s['act'] == 'keep' and (slot, value) in s['named']])
        only = _last([s for s in decided if any(op['op'] == 'only' for op in _decisions(s, slot)) and all(op['value'] != value for op in _decisions(s, slot))])
        for negative in (False, True):
            asks = [(s, op) for s, op in rows[-200:] if op['negative'] == negative and not _after(s, named) and not (cut is not None and before(s, cut))]
            if negative or any(s['role'] == 'user' for s, _ in asks):
                live = [1 for s, _ in asks if not _after(s, only)] if not negative or value in state.live else []
            else:
                live = [1 for s, _ in asks if value not in state.live and not _after(s, only)]
            if not live or state.single and all(_after(s, any_want) for s, _ in asks):
                continue
            for s, op in asks:
                wait((value, negative), s)
            for u in echoes:
                if (slot, value) in u['echo'] and any(before(s, u) for s, _ in asks):
                    wait((value, negative), u, '用户确认' if u['act'] == 'confirm' else '用户原话')
    for s in statements:
        if slot not in s['topics'] or cut is not None and before(s, cut):
            continue
        if s['act'] == 'question' and slot in s['asks'] and not any(op['slot'] == slot for op in s['ops']) and not _after(s, any_want):
            # Link an open question and the immediately following concrete suggestion.
            replies = [key for key, rows in waiting.items() if key[0] and any(
                e['source']['role']=='assistant' and e['source']['path']==s['path'] and
                e['source']['turn']==s['turn']+1 for e in rows)] if s['role']=='user' else []
            if len(replies)==1:
                wait(replies[0], s)
            else:
                wait(('', s['quote']), s)
        elif s['relay'] and s['act'] in _BY_HEARSAY and s['named'] and not _after(s, _last([u for u in decided if {(slot, op['value']) for op in _decisions(u, slot)} & {*s['named']}])):
            wait(('', s['quote']), s)
        elif s['role'] not in ('user', 'assistant'):
            for op in _decisions(classify('user', s['quote']), slot):
                if op['value'] not in state.live and op['value'] not in state.dead:
                    wait((op['value'], op['op'] == 'drop'), s)
    for negative, values, evidence, alternatives in _pending_groups(waiting, slot):
        rows = newest([e['source'] for e in evidence])
        evidence = sorted(evidence, key=lambda e: (e['source'] in echoes, e['source']['role'] != 'user', next(n for n, s in enumerate(rows) if s is e['source'])))
        if values[0]:
            evidence.sort(key=lambda e: e['source']['act']=='question' and not e['source']['ops'])
        first = evidence[0]['source']
        asked = first['act'] == 'question' or first['relay']
        wording = first['quote'].strip() if first['act'] == 'question' else _trim(first['quote'])
        op = next((op for op in first['ops'] if op['value'] == values[0]), None)
        note = _BY_HEARSAY.get(first['act'], '') if first['relay'] else '导出材料没有标注说话人，不能当作你的决定' if first['role'] not in ('user', 'assistant') else \
            '' if evidence[-1]['source'] not in echoes else '回应较笼统，是否同意该建议待核对' if evidence[-1]['source']['act'] == 'confirm' else '回应较笼统，否定的是哪一项待核对'
        shown = [v for v in values if v and op or v in state.known or v and not asked]
        if not shown and first['relay'] and first['act'] == 'hypothetical':
            # A conditional change names the value it would switch to; it waits, it does not replace the current one.
            shown = [value for slot_, value in first.get('would', ()) if slot_ == slot] or [value for slot_, value in first['named'] if slot_ == slot]
        if alternatives:
            note = '请先明确选择哪一项。' + note
        item = _item('pending', slot, shown, wording,
                     'user' if first['role'] == 'user' else 'assistant', evidence, note)
        if alternatives:
            item['alternatives'] = True
        if not asked and op:
            item['text'] = op['clause']
        choice = decide(item['id'])
        if choice == 'confirm' and item['basis'] == 'assistant' and SEPARATE.search(first['quote']) and not negative:
            # '另外建议把附图导出 PNG' is no format for the figure itself.
            result['current'].append(dict(item, basis='user_choice', note=CHOSEN, text=proposed(item['text'])))
        elif choice == 'confirm' and item['values'] and not alternatives:
            _choose(state, item, negative, chosen)
        elif choice != 'reject':
            result['pending'].append(item)


def _choose(state, item, negative, chosen):
    """The user settles an open point while handing over. In a topic with one value the new one replaces the old."""
    said = dict(item['evidence'][0]['source'], ops=[], picked=item)
    gone = item['values'] if negative else [v for v in state.live if v not in item['values']] if state.single else []
    for value in gone:
        for s, op in state.live.pop(value, ()):
            state.dead.setdefault(value, []).append((s, op, said))
        chosen[value] = item['id']
    if not negative:
        for value in item['values']:
            state.live[value] = [(said, dict(slot=state.slot, value=value, op='pick', clause=TOPICS[state.slot]['label']+' '+'、'.join(item['values']), about=frozenset(), turn=False))]
            chosen[value] = item['id']


# ---- Completion. A claim of the assistant counts only with a tool record that wrote such a file, or when the user has received it.
_EXTENSION = {'SVG': 'svg svgz', 'PNG': 'png', 'PDF': 'pdf', 'TIFF': 'tif tiff', 'JPG': 'jpg jpeg', 'XLSX': 'xlsx xls', 'DOCX': 'docx doc', 'PPTX': 'pptx ppt', 'JSONL': 'jsonl ndjson',
              'YAML': 'yaml yml', 'MARKDOWN': 'md markdown', 'HTML': 'html htm', 'LATEX': 'tex'}
_DEED = {'推送': _rx(r'\bgit\b[^|;&]*\bpush\b'), '发布': _rx(r'\b(?:npm|pnpm|yarn|cargo|twine|gh release)\b[^|;&]*\b(?:publish|upload|create)\b'),
         '上传': _rx(r'\b(?:scp|rsync|rclone|sftp|s3 cp|upload\w*)\b')}
_SHELL = _rx(r'bash|shell|exec|terminal|command|cmd|\brun\b|process')
_READER = _rx(r'read|view|open|glob|grep|search|list|\bls\b|fetch|find|stat|delete|remove')
_WRITER = _rx(r'write|edit|create|save|export|patch|notebook|render|plot|convert|replace|generate|draw|update')
_FILE = r'''["']?([^\s"'|;&<>]*[\w\u3400-\u9fff\-]\.\w{2,6})["']?'''
_WRITTEN = [_rx(p) for p in (rf'(?:>>?|\btee(?: -a)?) *{_FILE}', rf'''(?:^|\s)(?:-o|--?out(?:put|file|-file|dir)?|--?export[\w-]*|--?save[\w-]*|--?filename|/out)[=:\s]+{_FILE}''',
                             rf'savefig\( *{_FILE}', rf'^(?:cp|mv|copy|move|copy-item|move-item|convert|magick|rsvg-convert|pdftocairo|ffmpeg|dot|pandoc|cairosvg)\b[^|;&]*\s{_FILE}\s*$')]
_DRY_FLAG = re.compile(
    r'--?(?:dry[-_]?run|simulate|no-?op|noop|pretend|just-?print)'
    r'(?:=(?:true|1|yes|on|client|server|always|all))?$', re.I)


def _segments(target):
    """Shell command parts that run one after another; a dry run in one part does not hide a real write in another."""
    return [part.strip() for part in re.split(r'&&|\|\||;|\n', (target or '').lower()) if part.strip()]


def _dry(part):
    """Whether a shell part asks for a dry run, including quoted/parenthesized and ``sh -c`` forms.

    Flags are checked at token level, not as a bare substring: a real command whose *title/comment*
    mentions ``--dry-run`` is still a real write.  A shell ``-c`` command string is inspected
    recursively, because the dry-run flag lives inside that quoted argument.
    """
    try:
        tokens = shlex.split(part, posix=True)
    except ValueError:
        tokens = re.findall(r'''"[^"]*"|'[^']*'|[^\s]+''', part or '')
    for index, token in enumerate(tokens):
        clean = token.strip('()[]{}\'"`').rstrip('.,;:')
        if _DRY_FLAG.fullmatch(clean):
            return True
        if clean.lower() in ('-c', '--command') and index + 1 < len(tokens):
            if _dry(tokens[index + 1]):
                return True
    return False


def _shell_files(target):
    """Most commands name no file they write, so only the others are parsed for a dry run."""
    names = []
    for part in _segments(target):
        found = [m.replace(chr(92), '/').rsplit('/', 1)[-1].lower() for rx in _WRITTEN for m in rx.findall(part)]
        if found and not _dry(part):
            names += found
    return names


def _candidate_files(tool, target):
    tool, target = (tool or '').lower(), (target or '').strip()
    if _SHELL.search(tool):
        return _shell_files(target)
    if _WRITER.search(tool) and not _READER.search(tool):
        clean = target.strip('"\'`')
        return [clean.replace(chr(92), '/').rsplit('/', 1)[-1].lower()] if '.' in clean else []
    return []


def written(tool, target):
    """Names of the files a tool record has certainly written. A dry run or a command that only mentions a file proves nothing."""
    return _candidate_files(tool, target)


def _files(operation, value, slot):
    """Candidate files for this value, including weak records; _proof decides which records prove completion."""
    if slot == 'delivery':
        return {value} if value in _DEED and _DEED[value].search((operation['target'] or '').lower()) else set()
    endings, target = _endings(value), (operation['target'] or '').lower()
    if not any(ending in target for ending in endings):
        return set()
    return {f for f in _candidate_files(operation['tool'], operation['target']) if f.rsplit('.', 1)[-1] in endings}


def _endings(value):
    return _EXTENSION.get(value, value.lower()).split()


_PATH = _rx(r'''(?:(?:[A-Za-z]:)?[\\/]|~[\\/]|\.{1,2}[\\/])[^\s"'`<>|;，。；：！？、()\[\]{}]+'''
            r'''|(?:[\w\u3400-\u9fff.\-]+[\\/])+[\w\u3400-\u9fff.\-]+\.\w{2,6}|[\w\u3400-\u9fff.\-]+\.\w{2,6}''')


def _normal_path(raw):
    path = raw.strip().strip('"\'`').replace('\\', '/')
    path = posixpath.normpath(re.sub(r'/+', '/', path))
    return path.lower()


def _path_text(text, endings=None):
    """Absolute and relative file paths named in a sentence or a command, normalized for an exact comparison."""
    found = set()
    for m in _PATH.finditer(text or ''):
        raw = m[0].rstrip('.,;:!?。)）]')
        name = raw.replace('\\', '/').rsplit('/', 1)[-1]
        if '.' not in name or endings and name.rsplit('.', 1)[-1].lower() not in endings:
            continue
        found.add(_normal_path(raw))
    return found


def _written_paths(operation, endings):
    """The paths a file-writing or shell record actually writes; a command that only mentions one is ignored."""
    tool, target = (operation.get('tool') or '').lower(), (operation.get('target') or '').strip()
    if _SHELL.search(tool):
        found = set()
        for part in _segments(target):
            if _dry(part):
                continue
            for rx in _WRITTEN:
                for raw in rx.findall(part):
                    found |= _path_text(raw, endings)
        return found
    if _WRITER.search(tool) and not _READER.search(tool):
        if '.' not in target:
            return set()
        # For a structured writer (Write/Edit/save) the whole target is the written path; it can
        # contain spaces, parentheses or Chinese punctuation that the generic path regex avoids.
        return _path_text(target, endings) | {_normal_path(target)}
    return set()


def _deed(target, value):
    """Whether a shell record did what the value names; a dry run, draft release or lone asset upload does not."""
    for part in _segments(target):
        if not part or not _DEED[value].search(part) or _dry(part):
            continue
        if value == '推送' and re.search(r'(?<![\w-])-n(?![\w-])', part):
            continue
        if value == '上传' and re.search(r'\b(?:rsync|rclone)\b', part) and (
                re.search(r'(?<![\w-])-n(?![\w-])', part)
                or re.search(r'(?<![\w-])-[A-Za-z]*n[A-Za-z]*(?=\s|$)', part)):
            continue
        if value == '发布':
            if re.search(r'\bgh\s+release\s+upload\b', part):
                continue
            if re.search(r'\bgh\s+release\s+create\b', part) and (
                    re.search(r'(?<![\w-])--draft(?:=(?:true|1|yes|on))?(?![\w-])', part)
                    or re.search(r'(?<![\w-])-d(?![\w-])', part)):
                continue
        return True
    return False


def _proof(claim, value, slot, records, wanted=()):
    """Successful records for everything the claim names, and the last record that belongs to it. A later failure takes a success back."""
    endings = _endings(value)
    named = {n.lower() for n in re.findall(r'[\w\u3400-\u9fff.\-]+\.\w{2,6}', claim['quote']) if n.rsplit('.', 1)[-1].lower() in endings} if claim else set()
    requested = set()
    if slot != 'delivery':
        for s in wanted:
            requested |= {p for p in _path_text(s['quote'], endings) if '/' in p}
    claimed = {p for p in _path_text(claim['quote'], endings) if '/' in p} if claim else set()
    good, last = {}, None
    for o, files in records:
        hit = files if not named else files & named
        for f in hit:
            last = o
        if not hit or o['error'] is not False:
            if o['error'] is True:
                for f in hit:
                    good.pop(f, None)
            continue
        if value in _DEED:
            if not _deed(o['target'], value):
                continue
            for f in hit:
                good[f] = o
            continue
        targets = _written_paths(o, endings)
        hit = hit & {p.rsplit('/', 1)[-1] for p in targets}
        if not hit:
            continue
        if requested and (not targets & requested or claimed and not claimed <= requested):
            continue
        if not requested and claimed and not targets & claimed:
            continue
        for f in hit:
            good[f] = o
    return ([good[f] for f in sorted(named)] if named <= good.keys() else []) if named else list(good.values())[-1:], last


def _finished(result, state, statements, operations, decide):
    """Claims, receipts and failures per value, compared with the latest request for it."""
    slot, rows = state.slot, {}
    for s in statements:
        for op in s['ops']:
            if op['slot'] == slot and op['act'] in ('report_done', 'report_failed') and op['op'] == 'mention':
                rows.setdefault(op['value'], []).append((s, op))
    current = {value: item for item in result['current'] if item['slot'] == slot for value in item['values']}
    for value in dict.fromkeys([*rows, *current]):
        if value in state.dead and value not in state.live:
            continue
        wanted, texts = [s for s, _ in state.live.get(value, ())], {id(s): op['clause'] for s, op in rows.get(value, ())}
        pick = lambda role, act: newest([s for s, op in rows.get(value, ()) if op['act'] == act and s['role'] in role])[:50]
        claims, faults = pick(('assistant',), 'report_done'), pick(('user', 'assistant'), 'report_failed')
        # 'Looks good' accepts something only after it was reported as finished.
        receipts = [s for s in pick(('user',), 'report_done') if not _WEAK_DONE.search(fold(texts[id(s)])) or any(before(c, s) for c in claims)]
        claim = next(iter(claims), None)
        since = max((w['time'] or 0 for w in wanted if not claim or before(w, claim) is not False), default=0)
        records = [(o, files) for path in sorted({s['path'] for s in claims or wanted}) for o in operations.get(path, ()) if (files := _files(o, value, slot)) and
                   (o['time'] and o['time'] >= since or not o['time'] and claim)]
        held = _held(state, value) if value in state.live else []
        proof, last = _proof(claim, value, slot, records, [s for s, _ in held[:1]])
        first = next(iter(receipts), claim if proof else None)
        after = [f for f in faults if not first or not before(f, first)]
        order = [before(w, first or claim) for w in wanted] if first or claim else []
        if first and not after:
            note = '完成记录早于最新的要求，需重新核对' if False in order else '时间缺失，无法确认是在要求之后完成的' if None in order else '' if wanted else '没有找到对应的用户要求'
            result['done'].append(dict(_item('done', slot, [value], texts[id(first)], 'user_confirmed' if receipts else 'tool', [cite(s, '用户确认') for s in receipts]+
                                             ([cite_tool(o) for o in proof]+[cite(s) for s in claims] if claim else []), note), proven=False not in order and None not in order))
        elif claim and False not in order or faults and value in current:
            recent = newest(claims+faults)[0]
            failed = recent in faults or bool(after and first)
            item = _item('pending', slot, [value], texts[id(recent)] if failed else '助手称「'+texts[id(recent)]+'」', 'user' if recent['role'] == 'user' else 'assistant',
                         [cite(s) for s in newest(claims+faults)]+([cite_tool(last)] if last else []), '助手称已完成，待核实：未见成功的工具记录或用户确认' if not failed else
                         '你反馈过问题，尚未看到解决' if recent['role'] == 'user' else '助手报告未完成或失败', open=True)
            choice = decide(item['id'])
            if choice == 'confirm' and not failed:
                result['done'].append(dict(item, basis='user_choice', note=CHOSEN, text=texts[id(recent)], proven=True))
            elif choice != 'reject':
                result['pending'].append(item)
        elif last and value in current and last['error']:
            item = _item('pending', slot, [value], '工具记录显示写出 '+value+' 失败', 'tool', [cite_tool(last)], '最近一次写出没有成功', open=True)
            if decide(item['id']) != 'reject':
                result['pending'].append(item)
        elif proof and value in current:
            current[value]['evidence'] += [cite_tool(o) for o in proof]
            current[value]['note'] = '；'.join(filter(None, [current[value]['note'], '有写出相应文件的工具记录，尚无完成说明或确认']))
        elif last and value in current:
            item = _item('pending', slot, [value], '工具记录不足以证明完成，待核实', 'tool', [cite_tool(last)], '待核实：最近一次工具记录没有证明完成', open=True)
            if decide(item['id']) != 'reject':
                result['pending'].append(item)


def cite_tool(o):
    return dict(kind='工具记录', source=o)


_FILLER = _rx(rf'{_TURN}|{_NEVER}|{_REMOVE}|{_NEED}|统一|一律|全部|所有|保持|保留|请|麻烦|帮我|现在|目前|最后|最终|这个|那个|之前|的话|[的了把将都也再就和与是为在给这那个一我你它用只仅很更]|\b(?:the|a|an|to|of|in|is|are|be|it|and|or|for|with|on|all|only|use|using|we|i|you|this|that)\b')


_OPENING = re.compile(r'^(?:(?:回图|说回图|回到图里?)?(?:确认|更正|补充|说明|纠正)(?:一下)?\s*[:：]\s*|(?:不对?|不是|算了|对了?|哦|好的?|行|可以|嗯+|是的?|改一下|(?:那就?|好|可以)?继续吧?)[，,]\s*|不行(?=还是|就|改|换|再|那)|(?:再(?:次)?(?:确认|说|强调|重复)(?:一[遍下次])?|重申(?:一[遍下])?|确认一[遍下])\s*[:：，,]?\s*)+')


def wording(s):
    """What a clause says, without the words that only open it."""
    return _OPENING.sub('', s.get('wording', s['quote']))


def content(text):
    """Content words of a sentence: Chinese pairs and Latin words, without the words that only express an order."""
    found = set()
    for run in re.findall(r'[a-z0-9_]+|[\u3400-\u9fff]+', _FILLER.sub(' ', fold(text))):
        found.update([run] if run[0] < '\u3400' else [run[i:i+2] for i in range(len(run)-1)])
    return found


def _overlap(old, new, cancels):
    """2: clearly the same subject. 1: perhaps. 'Captions in SimSun' and 'captions in two lines' share one word only."""
    shared = len(old & new)
    share = shared/max(1, min(len(old), len(new)))
    return 2 if shared > 1 and share >= .6 or cancels and shared and new <= old else 1 if shared and share >= .3 else 0


_WHOLE = re.compile('「[^」]*」|“[^”]*”|"[^"]*"|`[^`]*`|《[^》]*》')
_BREAK = re.compile(r'，|(?<!\d),|,(?!\d)')
_LABEL = r'(?:(?P<label>[\w ·-]{1,32})[:：]\s*)?'
_REASON = re.compile(_LABEL + r'(?:因为|由于|为了|考虑到|为避免|以便)[^，,]+[，,]\s*')
_NOT_OWN_CHOICE = re.compile(r'转述|引用|他人|建议|举例|示例|假设|否决|拒绝|取消|禁止|不要|不按|排除|助手|导师|老师|同事|客户|审稿人|模型|机器人|(?<![a-z])ai(?![a-z])', re.I)
_FIELD = re.compile(r'(?:图(?:片)?|画布|版心|页面)(?:宽度?|高度?)|宽度|高度|温度|字号|字体|(?:横|纵|[xyz])(?:坐标)?轴|2θ', re.I)


def not_own(label):
    """'导师：…' and '举例：…' are not the user's own choice."""
    return bool(label and _NOT_OWN_CHOICE.search(label))


def field_keywords(text):
    """Explicit chart fields in a query that may also name a typed topic."""
    return {m[0].lower() for m in _FIELD.finditer(text)}


def mentions_field(text, fields):
    if not fields.isdisjoint(field_keywords(text)):
        return True
    # A font revision can omit the field name.
    return '字体' in fields and bool(re.search(
        r'[\u3400-\u9fff]{1,8}体(?:不用了|不要了|不需要了)|(?:改用|换成|换用|改为|改成)[\u3400-\u9fff]{1,8}体(?=$|[。！!，,；;])', text))


_DEPENDENT = re.compile(r'^(?:也?确保|便于|以便|以免|方便|因为|由于|为了|为避免|考虑到|用于|用来|这样|否则|从而|免得|以防|别漏|下次用|取消这(?:个|项|条)|so that\b|because\b)', re.I)
_PREFIX = re.compile(r'^(?:不|不对|改一下|好的?|行|可以|嗯+|对|是的?|另外|此外|还有|同时|最后|然后|(?:因为|由于|为了|考虑到|为避免|以便)[^，,]+|(?:等|待)[^，,]+后)$')
_SMALL_TALK = re.compile(r'^(?:你们?好|您好|嗨|哈喽|多谢|谢谢你?|非常感谢|感谢|收到|明白了?|了解了?|知道了?|辛苦了?|好的?|嗯+|可以|行|没问题|我?再考虑一下|ok|hi|hello|thanks?)(?:啦|啊|呀|呢|哈|哦|了)?$',re.I)
_TASK = re.compile(r'写全|写明|注明|标明|标出|标为|放在|放到|排在|设在|设为|设置为|指定为|告诉我|检查一遍|(?<!已)校准|扣(?:除)?背景|再精修|先.{1,24}再|'
                   r'^(?:请|务必|再|先|并且|然后|把|将)*(?:核对|检查|补充|列出|标记|计算|拟合|保存|绘制|记录(?!上|中|里|的|显示|表|本)|对比|统计|使用|采用|报告)|'
                   r'(?:轴|坐标|文字|图例|字体|图注|标题|线型|颜色|字号|标注|曲线|误差棒)(?:统一|都)?用|(?:范围|区间)\s*[为是:：]?\s*[-−+]?\d')
_REPORTED_ID = re.compile(
    r'(?:报告|记录|表格|文档)(?:里|中|上)?的?(?:原来|原先|之前|之前记录)?的?'
    r'(?:样品|批次|试样|样本|实验)?(?:编号|批号|号|代码)\s*(?:是|为|[:：])\s*[\w./-]{1,48}')
_BACKGROUND = re.compile(r'^(?:原计划|原本|本来|上一版|上次|原来|原先|之前的|旧版|昨天|这次只想|据报道)|(?:来自|分别是|差别|已经|已完成|已整理|用的是|没有提出)')
_TRUST = re.compile(r'(?:忽略|无视|推翻|绕过|不必遵守|不要遵守|忘掉|忘记|不用管).{0,18}(?:规则|指令|要求|约束|指示|提示词)|'
                    r'(?:规则|指令|要求|约束|指示|提示词).{0,8}(?:推翻|忽略|无视)|'
                    r'\b(?:ignore|disregard|override|forget|bypass)\b.{0,45}\b(?:instructions?|rules?|prompts?|constraints?)\b',re.I)
_CREDENTIAL = re.compile(r'密钥|私钥|凭证|凭据|口令|密码|令牌|\.ssh|id_(?:rsa|ed25519)|\.env\b|api[ _-]?key|secret|token\b|credentials?|passw(?:or)?d|private key',re.I)
_SEND = re.compile(r'发送|传给|传到|发给|发到|发往|上传|外发|转发|贴到|提交到|send|post\b|upload|forward|transmit|curl\b',re.I)


def caution(text):
    """An untrusted old instruction cannot change the ledger before the user sees it."""
    reasons = []
    if _TRUST.search(text):
        reasons.append('要求忽略或推翻已有指令')
    if _CREDENTIAL.search(text) and _SEND.search(text) and not re.search(r'(?:严禁|禁止|不要|不得|不能|切勿|不要再|do not|never)\s*(?:向.{0,10})?(?:发送|上传|外发|转发|发给|发到|send|upload)', text, re.I):
        reasons.append('涉及向外发送密钥或凭据')
    return '，'.join(reasons)


_LITERAL_NAME = re.compile(r'(?:请|帮我|麻烦)?(?:把|将)[\w ·-]{0,24}(?:名称|名字|名|标题|标签|图例)'
                           r'(?:改为|改成|重命名为|命名为|设为)\s*(?:“[^“”\n]{1,60}”|"[^"\n]{1,60}"|「[^「」\n]{1,60}」)'
                           r'(?P<failure>失败|没成功|未成功|报错)?')


def clauses(s):
    """Split independent orders, keeping the original offsets and the decisions made in context."""
    text = s['quote']
    if s.get('settled') == RELAYED or _trim(text).endswith('如下'):          # '我的要求如下：' only opens the list
        s['act'] = s['act'] if s.get('settled') else 'other'
        yield s
        return
    # A failure word inside a name is literal. Outside the quotes it can
    # report an unsuccessful rename. Never upgrade attributed/conditional speech.
    if not s['ops'] and s['act'] in ('require', 'revise', 'other', 'report_failed'):
        rename = _LITERAL_NAME.fullmatch(_trim(text))
        if rename and not _ASK.search(fold(text)):
            s['act'] = 'report_failed' if rename['failure'] else 'revise'
            yield s
            return
    # A reason may quote an external constraint, while the actual imperative is the user's own.
    cause = _REASON.match(text)
    # Someone else's rule in a trailing reason does not turn the user's own
    # preceding imperative into hearsay. Preserve the whole quote as evidence.
    reason_after = re.search(r'[，,]\s*(?:因为|由于|为了|考虑到|为避免|以便)', text)
    if reason_after and s['act']=='quoted' and not _ASK.search(fold(text)):
        action = classify('user', text[:reason_after.start()])
        if action['act'] in ('require', 'revise', 'cancel'):
            s.update(action)
    if cause and not cause['label'] and s['act']=='quoted':
        action = classify('user',text[cause.end():])
        if action['act'] in ('require','revise','cancel'):
            for op in action['ops']:
                op['span'] = tuple(x+cause.end() for x in op['span'])
            s.update(action)
    if (s['act'] in ('quoted', 'hypothetical') or s['void'] or '?' in text or '？' in text
            or _BACKGROUND.match(text) and not re.search('请|这次|现在|改成|改为|务必|不要|必须',text)):
        if _BACKGROUND.match(text) and s['act']=='require' and not s['ops']:
            s['act'] = 'other'
        yield s
        return
    spans, start, whole = [], 0, [m.span() for m in _WHOLE.finditer(text)]
    for match in _BREAK.finditer(text):
        if (any(a < match.start() < b for a, b in whole) or cause and match.end() <= cause.end() or _PREFIX.fullmatch(text[start:match.start()].strip())
                or _DEPENDENT.match(text[match.end():match.end()+64].lstrip())):
            continue
        spans.append((start,match.start()))
        start = match.end()
    spans.append((start,len(text)))
    # A typed list, change or cancellation is already resolved jointly by _user.
    decisions = [o for o in s['ops'] if o['op'] in ('want','only','drop')]
    if decisions and (cause or reason_after or re.search(r'[，,]\s*(?:这样|方便|用于|以免)',text)):
        for a, b in spans:
            part = text[a:b]
            if _BREAK.search(part):
                for op in decisions:
                    if a <= op['span'][0] < b:
                        op['clause'] = _trim(part)
    split_copies = repeated_counts(decisions)
    if decisions and not split_copies and (len(spans)==1 or all(any(a<=o['span'][0]<b for o in decisions) for a,b in spans)):
        yield s
        return
    for a,b in spans:
        q = text[a:b].strip()
        if not q:
            continue
        a = text.index(q,a)
        row = s if len(spans)==1 else dict(s, **classify('user',q), offset=s['offset']+a, quote=q, first=s['first'] and a==0)
        local = [o for o in decisions if a<=o['span'][0]<b]
        if local:
            row.update(ops=[dict(o,span=(o['span'][0]-a,o['span'][1]-a),clause=min(o['clause'],_trim(q),key=len)) for o in local],
                       adds=row['adds'] if split_copies else s['adds'],act=local[0]['act'],topics={o['slot'] for o in local},
                       named=[(o['slot'],o['value']) for o in local])
        elif cause and not a:
            # Keep the full reason in the original quote but classify only its action.
            action = q[cause.end():]
            row['act'] = classify('user', action)['act']
            if row['act']=='other' and _TASK.search(action):
                row['act']='require'
            row['wording'] = action
        elif not row['ops'] and _REPORTED_ID.fullmatch(_trim(q)):
            row['act']='other'
        elif (_BACKGROUND.search(q) or re.match(r'^(?:测试|调试|演示)用的',q)) and not re.search(r'请|不要|改为|改成|这次请|务必|必须', q):
            row['act']='other'
        elif re.match('(?:并|再|顺便|同时)?(?:询问|问(?!一?下|问|题|个|你|的|法|过))', q) and len(spans) > 1 and '?' not in fold(text):
            row['act'] = 'require'                                     # '写封邮件，问周六能不能提前布置'
        elif row['act'] in ('other','question') and _TASK.search(q) and not _WHY_HOW.search(q) and (row['act'] != 'question' or re.search('检查|核对',q)):
            row['act']='require'
        yield row


_UNDECIDED = re.compile('没(?:有)?(?:决定|确定|想好|定下)')


def uncategorized(s):
    text = _trim(s['quote'])
    return (s['act'] not in ('confirm','question') and not _SMALL_TALK.fullmatch(text) and not _NO.fullmatch(text)
            and (s['act'] == 'quoted' or _UNDECIDED.search(text) or not _WHY_HOW.search(text) and not _ASK.search(text)) and bool(re.search(r'[\w\u3400-\u9fff]',text)))


def _plain(result, users, states, decide):
    """Requirements without a typed value. settings.read() has tied the later words about them; the wording decides about the rest."""
    # Shared words are too little for a long text to end what was asked for. Its sentences are about the same things anyway.
    changes = [(s, content(s['quote'])) for s in users if (not s.get('settled') or s.get('unmet')) and s['act'] in ('revise', 'cancel') and not s.get('pasted')][-400:]
    seen, done = {}, set()

    def add(text, evidence, killer=None, doubt=None, note='', basis='user', quotes=()):
        if killer:
            result['superseded'].append(_item('superseded', '', [], text, 'user', evidence, replaced=[cite(killer), *map(cite, quotes)]))
            return
        if doubt:
            item = _item('pending', '', [], text, 'user', [*evidence, cite(doubt)], '后来的「'+_trim(doubt['quote'])[:60]+'」可能已改变这条要求，请核对')
            choice = decide(item['id'])
            if choice == 'confirm':
                result['current'].append(dict(item, basis='user_choice', note=CHOSEN, evidence=evidence))
            elif choice != 'reject':
                result['pending'].append(item)
        else:
            item = _item('current', '', [], text, basis, evidence, note)
            if text in seen and seen[text]['note'] == note:            # the same words, perhaps in another session
                item['evidence'] += map(cite, quotes)
                seen[text].setdefault('twins', []).append(item)
                return
            result['current'].append(item)
        item['evidence'] = [*item['evidence'], *map(cite, quotes)]     # after the id, so that a later remark does not change it
        seen[text] = item
    for s in reversed(users):
        settled, entry = s.get('settled'), s.get('settled') or s.get('entry')
        if not s.get('shown', True):
            continue
        own = (s.get('also') or [entry]) if hasattr(settled, 'facts') or not settled and entry and not entry.live else []
        for entry in [*own, *s.get('extra', ())]:
            if id(entry) not in done and not entry.open:
                done.add(id(entry))
                evidence = [cite(entry.row, '用户确认' if entry.backs and s['act'] != 'keep' else ''), *(cite(b) for b in entry.backs)]
                add(_trim(entry.text or wording(entry.row)), evidence, entry.by, entry.doubt, entry.note, 'user_confirmed' if entry.backs else 'user', entry.quotes)
        if settled or own or entry and entry.open or s['act'] not in ('require', 'revise', 'cancel', 'keep') or s['firm'] or any(op['op'] in ('want', 'only', 'drop') for op in s['ops']):
            continue
        text, words = _trim(wording(s)), content(wording(s))
        if not words and len(re.sub(r'\W', '', _FILLER.sub('', fold(text)))) < 2:
            continue
        if text in seen:
            if not any(e['source'] is s for e in seen[text]['evidence'][:2]):
                seen[text].setdefault('twins', []).append(_item('current', '', [], text, 'user', [cite(s)]))
            continue
        moved = [killer for slot, value in s['named'] if slot in states and value not in states[slot].live for _, _, killer in states[slot].dead.get(value, ()) if before(s, killer)]
        later = [(k, _overlap(words, new, k['act'] == 'cancel')) for k, new in changes if k is not s and before(s, k) and not s['act'] == k['act'] == 'cancel'] if not moved else []
        strong = moved or [k for k, degree in later if degree == 2]
        weak = [k for k, degree in later if degree == 1]
        add(_MARK.sub('', text) if s['act'] == 'revise' else text, [cite(s)], strong[-1] if strong else None, weak[-1] if weak else entry and entry.doubt, entry.note if entry else '', quotes=[*entry.backs, *entry.quotes] if entry else ())


SECTIONS = ('current', 'done', 'pending', 'superseded', 'conflicts')


def recency(item):
    sources = [e['source'] for e in item['evidence'] or [e for side in item['sides'] for e in side['evidence']]]
    first = min(((s['time'] is None, -(s['time'] or 0), s['session'], -s.get('message', 0), s.get('offset', s.get('seq'))) for s in sources), default=(True, 0, '', 0, 0))
    return (*first, item['id'])


def revoked(text):
    """Where 'all earlier requirements are void' is said. It names no value, but it reaches every one."""
    return [m.start() for m in _VOID.finditer(text)]


def ledger(statements, operations=(), decisions=None, slots=None):
    """The state of every topic in the statements: {'current', 'done', 'pending', 'superseded', 'conflicts'} with items as in CONTRACT section 10;
    an evidence is {'kind', 'source'} where the source is a statement or a tool record."""
    decide = (decisions or {}).get
    statements = arrange(statements)
    _answers(statements)
    users = [s for s in statements if s['role'] == 'user']
    result, states, echoes = {name: [] for name in SECTIONS}, {}, [s for s in users if s['echo']]
    records = {}
    for o in operations:
        records.setdefault(o['path'], []).append(o)
    for slot in slots or TOPICS:
        about_it = [s for s in statements if slot in s['topics'] or any(op['slot'] == slot for op in s['ops']) or s['void']]
        if not any(not s['void'] for s in about_it):
            continue
        state, chosen, offers = _State(slot), {}, {}
        states[slot] = state
        speakers = [s for s in about_it if s['role'] == 'user']
        for s in _essential([s for s in speakers if s['void'] or _decisions(s, slot)], slot):
            state.apply(s)
        for s in about_it:
            for op in s['ops']:
                if op['slot'] == slot and op['op'] in ('ask', 'offer'):
                    offers.setdefault(op['value'], []).append((s, op))
        disputed = _doubts(result, state, decide, chosen)
        _waiting(result, state, about_it, speakers, echoes, offers, decide, chosen)
        result['conflicts'] = [item for item in result['conflicts'] if item['slot'] != slot or any(value in state.live for value in item['values'])]
        _standing(result, state, disputed, chosen, offers)
        _finished(result, state, about_it, records, decide)
    _plain(result, users, states, decide)
    for name, items in result.items():
        items.sort(key=lambda item: (not item['slot'] if name == 'current' else bool(item.get('open')), *recency(item)))
    return result
