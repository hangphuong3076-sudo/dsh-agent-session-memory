"""Personal professional vocabulary built deterministically from authorized sessions.

Everything lives in the main SQLite database in ``personal_vocab_*`` tables.  The manual
``aliases.json`` is only read (never written); its groups, one_way rules and stopwords win over
anything learned here.  The module does not import ``memory`` or ``session_search`` at import
time: it only depends on the catalog tables (sources/messages/categories/project_roots) and on
``index_store.group_id`` so that projects have exactly the same identity as in search.
"""
from collections import Counter, defaultdict
from contextlib import nullcontext
from functools import lru_cache
import hashlib
import json
import re
import time
import unicodedata

SCHEMA_VERSION = '2'
ROLE_ORDER = {'user': 0, 'metadata': 1, 'assistant': 2, 'document': 3}
CATEGORY_PRIORITY = {'project': 4, 'file': 3, 'abbrev': 2, 'term': 1}
DIRECTIONS = ('short_to_long', 'long_to_short', 'both')

STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS personal_vocab_state(key TEXT PRIMARY KEY,value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS personal_vocab_files(path TEXT PRIMARY KEY,stamp TEXT NOT NULL,"
    "sig TEXT NOT NULL,sid TEXT NOT NULL,framework TEXT NOT NULL,cwd TEXT NOT NULL,group_id TEXT NOT NULL,"
    "title TEXT NOT NULL,updated INTEGER,scanned INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS personal_vocab_contrib(path TEXT NOT NULL,norm TEXT NOT NULL,sid TEXT NOT NULL,"
    "framework TEXT NOT NULL,cwd TEXT NOT NULL,group_id TEXT NOT NULL,category TEXT NOT NULL,"
    "title_count INTEGER NOT NULL DEFAULT 0,user_count INTEGER NOT NULL DEFAULT 0,"
    "assistant_count INTEGER NOT NULL DEFAULT 0,document_count INTEGER NOT NULL DEFAULT 0,"
    "raw_occurrences INTEGER NOT NULL DEFAULT 0,definitions INTEGER NOT NULL DEFAULT 0,"
    "forms TEXT NOT NULL DEFAULT '{}',digests TEXT NOT NULL DEFAULT '[]',first_time INTEGER,last_time INTEGER,"
    "PRIMARY KEY(path,norm))",
    "CREATE TABLE IF NOT EXISTS personal_vocab_evidence(id INTEGER PRIMARY KEY AUTOINCREMENT,path TEXT NOT NULL,"
    "norm TEXT NOT NULL,sid TEXT NOT NULL,framework TEXT NOT NULL,cwd TEXT NOT NULL,group_id TEXT NOT NULL,"
    "field TEXT NOT NULL,role TEXT NOT NULL,reference TEXT NOT NULL DEFAULT '',start INTEGER NOT NULL,"
    "quote TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'mention',time INTEGER,rel_id TEXT NOT NULL DEFAULT '',"
    "short_norm TEXT NOT NULL DEFAULT '',long_norm TEXT NOT NULL DEFAULT '',"
    "short_surface TEXT NOT NULL DEFAULT '',long_surface TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS personal_vocab_evidence_norm ON personal_vocab_evidence(norm)",
    "CREATE INDEX IF NOT EXISTS personal_vocab_evidence_path ON personal_vocab_evidence(path)",
    "CREATE INDEX IF NOT EXISTS personal_vocab_evidence_rel ON personal_vocab_evidence(rel_id)",
    "CREATE TABLE IF NOT EXISTS personal_vocab_relations(id TEXT PRIMARY KEY,short_norm TEXT NOT NULL,"
    "long_norm TEXT NOT NULL,short_surface TEXT NOT NULL,long_surface TEXT NOT NULL,group_id TEXT NOT NULL,"
    "framework TEXT NOT NULL,cwd TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS personal_vocab_choices(choice_key TEXT PRIMARY KEY,kind TEXT NOT NULL,"
    "status TEXT NOT NULL,surface TEXT,short_surface TEXT,long_surface TEXT,direction TEXT,updated INTEGER NOT NULL)",
)


def _now():
    return int(time.time() * 1000)


_WS_RE = re.compile(r'\s+')
_HAN_ONLY = re.compile(r'^[\u3400-\u9fff]+\Z')


@lru_cache(maxsize=131072)
def _normalize_other(text):
    folded = unicodedata.normalize('NFKC', text).casefold()
    return _WS_RE.sub(' ', folded).strip() if _WS_RE.search(folded) else folded.strip()


def normalize(text):
    """Case and full/half width insensitive key. Surface spellings are kept separately."""
    value = text if type(text) is str else str(text)
    # CJK unified ideographs (U+3400..U+9FFF) have no NFKC mapping, no case and no whitespace.
    if value and _HAN_ONLY.match(value):
        return value
    return _normalize_other(value)


def _has(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def ensure_schema(db):
    if (_has(db, 'personal_vocab_choices') and _has(db, 'personal_vocab_state')
            and _state(db, 'schema') == SCHEMA_VERSION):
        return
    with db:
        for statement in STATEMENTS:
            db.execute(statement)
        # v2: (path,norm) already indexes deletes and writes; the separate norm index only slowed
        # writes and grew the database (measured ~0.28 MB per 1000 sessions). Old databases drop it in place.
        db.execute('DROP INDEX IF EXISTS personal_vocab_contrib_norm')
        _set_state(db, 'schema', SCHEMA_VERSION)


def _state(db, key, default=None):
    row = db.execute('SELECT value FROM personal_vocab_state WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def _set_state(db, key, value):
    db.execute('INSERT INTO personal_vocab_state(key,value) VALUES(?,?) '
               'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))


def settings(db):
    if not _has(db, 'personal_vocab_state'):
        return {'accumulate': True, 'enhance': True}
    accumulate, enhance = _state(db, 'accumulate'), _state(db, 'enhance')
    return {'accumulate': accumulate is None or accumulate == '1',
            'enhance': enhance is None or enhance == '1'}


def enhance_enabled(db):
    return settings(db)['enhance']


def _record_error(db, error):
    try:
        if _has(db, 'personal_vocab_state'):
            with db:
                _set_state(db, 'last_error', str(error)[:300])
    except Exception:
        pass


# ---------------------------------------------------------------- sensitive / noise filters

EN_COMMON = frozenset('''
the a an and or of to in on at for with from by as is are was were be been being am do does did have has had will
would can could should may might must this that these those it its he she they them we us you your i me my our their
his her not no yes if then else when where which who whom whose what why how all any each every some more most other
another such only own same so than too very just also into over under about after before between out up down off again
further once here there hi hello ok okay please thanks thank todo note warning error info true false null none one two
three first second third new old use using used get set make made let see look like need needs want wants try test
tests file files line lines code data item items list value values text name names type types time date case cases way
day days part parts lot bit end start etc eg ie vs via per ll ve don doesn didn can cannot shouldn wouldn couldn isn
aren wasn weren hasn haven hadn ain'''.split())

SENSITIVE = (
    re.compile(r'(?i)\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}'),
    re.compile(r'(?i)\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}'),
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
    re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}'),
    re.compile(r'(?i)\b(?:api[_-]?key|access[_-]?key|secret[_-]?key|token|password|passwd|pwd|authorization)\b'
               r'\s*[:=：]\s*\S{4,}'),
    re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._-]{10,}'),
    re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+'),
    re.compile(r'(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)'),
    re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)'),
    re.compile(r'(?:密码|口令|密钥|令牌|验证码|身份证号?|银行卡)\s*(?:是|为|[:：=])\s*\S{3,}'),
    re.compile(r'(?i)(?:[a-z]:\\users\\[^\\\s]+|/home/[^/\s]+/|~/\.(?:ssh|aws|gnupg|dsh)|\.ssh[\\/]|\.aws[\\/]'
               r'|id_rsa|id_ed25519|\.env\b|credentials|secrets?\.(?:json|ya?ml|txt)|appdata[\\/]roaming)'),
    re.compile(r'\b[0-9a-fA-F]{32,}\b'),
)


def sensitive(text):
    return any(pattern.search(text or '') for pattern in SENSITIVE)


# ---------------------------------------------------------------- extraction helpers

ABBR_RE = re.compile(r'(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]*(?![A-Za-z0-9_])')
EXT = ('py', 'pyc', 'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'json', 'jsonl', 'csv', 'tsv', 'xlsx', 'xlsm',
       'xls', 'docx', 'doc', 'pdf', 'png', 'jpg', 'jpeg', 'svg', 'tif', 'tiff', 'md', 'txt', 'yaml', 'yml',
       'toml', 'ini', 'cfg', 'conf', 'log', 'zip', 'tar', 'gz', 'tgz', 'sqlite', 'db', 'html', 'htm', 'css',
       'sh', 'ps1', 'bat', 'cmd', 'ipynb', 'onnx', 'pt', 'pth', 'ckpt', 'bib', 'tex', 'xml', 'sql', 'env',
       'lock')
FILE_RE = re.compile(r'(?<![\w./\\-])([A-Za-z0-9_\u3400-\u9fff][A-Za-z0-9_\u3400-\u9fff.\-]*\.(?:'
                     + '|'.join(EXT) + r'))(?![\w])', re.I)
HAN_RUN = re.compile(r'[\u3400-\u9fff]{2,}')
MAX_BODY = 12000

HAN_EDGE = set('的了着呢吗吧啊呀哦哈啦嘛么是在和与及或而但也都就还又很太更最不没无非要会能可把被将给让使'
               '请帮我你他她它们这那哪个些每各该此其之所得着过向从到对以并且若如虽因然则指是叫说看想等跟同做用有'
               '中时后前上下的地得')
STOP_PHRASES = ('怎么', '如何', '什么', '为什么', '哪些', '哪个', '是否', '可以', '需要', '应该', '我们', '你们',
                '他们', '咱们', '这个', '那个', '一个', '一下', '时候', '因为', '所以', '但是', '然后', '如果',
                '已经', '还是', '就是', '不是', '没有', '可能', '觉得', '知道', '认为', '希望', '帮我', '请问',
                '谢谢', '好的', '收到', '明白', '今天', '明天', '昨天', '现在', '目前', '这里', '那里', '这些',
                '那些', '一些', '一种', '一直', '一起', '一样', '一般', '其实', '当然', '确实', '尤其', '特别',
                '主要', '重要', '进行', '通过', '使用', '采用', '实现', '完成', '处理', '支持', '提供', '包括',
                '包含', '对应', '属于', '作为', '成为', '存在', '出现', '发生', '开始', '结束', '继续', '保持',
                '确保', '避免', '防止', '减少', '增加', '提高', '降低', '优化', '改进', '调整', '修改', '更新',
                '删除', '添加', '创建', '生成', '获取', '查看', '显示', '打开', '关闭', '保存', '提交', '导出',
                '输出', '输入', '选择', '设置', '配置', '安装', '运行', '测试', '检查', '验证', '确认', '建议',
                '尝试', '考虑', '注意', '记得', '告诉', '说明', '解释', '描述', '介绍', '讨论', '分析', '研究',
                '学习', '理解', '认识', '发现', '看到', '听到', '想到', '感到', '喜欢', '想要', '打算', '准备',
                '决定', '安排', '负责', '参与', '组织', '管理', '控制', '操作', '执行', '请求', '返回', '结果',
                '内容', '方式', '方法', '问题', '情况', '时间', '部分', '地方', '东西', '事情', '工作', '用户',
                '助手', '系统', '文件', '数据', '模板')
STOP_RE = re.compile('|'.join(re.escape(phrase) for phrase in sorted(STOP_PHRASES, key=len, reverse=True)))
GENERIC_DIRS = frozenset({'src', 'docs', 'doc', 'work', 'workspace', 'tmp', 'temp', 'app', 'web', 'project',
                          'projects', 'code', 'repo', 'repos', 'home', 'users', 'user', 'desktop', 'documents',
                          'downloads', 'test', 'tests', 'agent', 'session', 'sessions', 'memory', 'dsh', 'data',
                          'files', 'build', 'dist', 'lib', 'bin', 'scripts', 'config', 'public'})


def _sentences(text):
    """(start, sentence) pairs; leading/trailing whitespace removed, punctuation kept."""
    for match in re.finditer(r'[^。！？!?；;\n]+[。！？!?；;]?', text):
        raw = match.group()
        left = len(raw) - len(raw.lstrip())
        sentence = raw.strip()
        if sentence:
            yield match.start() + left, sentence


def _looks_abbrev(token):
    if not (2 <= len(token) <= 12):
        return False
    if token.casefold() in EN_COMMON:
        return False
    letters = [c for c in token if c.isalpha()]
    if len(letters) < 2:
        return bool(re.fullmatch(r'[A-Z][0-9]+[A-Za-z0-9]*', token))
    if all(c.isupper() or not c.isalpha() for c in token):
        return True
    if any(c.isupper() for c in token[1:]) and any(c.islower() for c in token):
        return True
    return bool(re.search(r'\d', token)) and token[0].isupper()


def _valid_short(token):
    token = token.strip().strip('“”"「」『』\'')
    if not (2 <= len(token) <= 10) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9]{1,9}', token):
        return False
    if token.casefold() in EN_COMMON:
        return False
    letters = [c for c in token if c.isalpha()]
    if len(letters) < 2:
        return bool(re.search(r'\d', token))
    return token.isupper() or any(c.isupper() for c in token[1:]) or bool(re.search(r'\d', token)) \
        or (token.islower() and len(token) <= 5)


def _clean_long(raw):
    value = raw.strip().strip('“”"「」『』\'')
    value = re.sub(r'\s+', ' ', value)
    value = re.sub(r'(?:的)?(?:简称|缩写|简写|全称|别称)$', '', value).strip()
    if '的' in value:
        value = value.split('的')[0].strip()
    value = value.strip('，,。；;：: ')
    if not (2 <= len(value) <= 24):
        return ''
    if not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 ·\-_/]*', value):
        return ''
    if re.search(r'(?:可能|也许|大概|或许|应该|是否|什么|怎么|如何|为什么|哪些|哪个|吗|呢)', value):
        return ''
    if '\u3400' <= value[0] <= '\u9fff' and value[0] in HAN_EDGE:
        return ''
    return value


_LONG = r'(?:[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·\-]{1,19}|[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z][A-Za-z0-9-]*){0,4})'
_SHORT = r'[A-Za-z][A-Za-z0-9]{1,9}'
DEFINITIONS = (
    re.compile(r'(?<![A-Za-z0-9])(?P<short>' + _SHORT + r')\s*(?:的)?\s*'
               r'(?:是指|指|即|表示|代表|全称(?:是|为|：|:)?|是)\s*[“"「『\']?(?P<long>' + _LONG + r')[”"」』\']?'),
    re.compile(r'(?P<long>[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9·\- ]{1,29}?)\s*[（(]\s*'
               r'(?:以下简称|简称为|简称|缩写为|缩写是|缩写|即|或称|又称|also\s+|aka\s+)?\s*'
               r'[“"「『\']?(?P<short>' + _SHORT + r')[”"」』\']?\s*[)）]'),
    re.compile(r'(?P<long>[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·\-]{1,19})\s*[，,]?\s*'
               r'(?:以下简称|简称为|简称|缩写为|缩写是|缩写|别称|又称|或称)\s*(?:为|是|作)?\s*'
               r'[“"「『\']?(?P<short>' + _SHORT + r')[”"」』\']?'),
    re.compile(r'(?<![A-Za-z0-9])(?P<short>' + _SHORT + r')\s*(?:[：:]|[—–-]{2,}|——)\s*'
               r'(?P<long>' + _LONG + r')'),
    re.compile(r'(?<![A-Za-z0-9])(?P<short>' + _SHORT + r')\s+(?:stands for|is short for|means|refers to|'
               r'abbreviates)\s+(?P<long>[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z][A-Za-z0-9-]*){0,4})'),
    re.compile(r'(?<![A-Za-z0-9])(?P<short>' + _SHORT + r')\s*[（(]\s*(?P<long>' + _LONG + r')\s*[)）]'),
)
DEF_SKIP = re.compile(r'[？?]|可能|也许|大概|或许|应该|猜测|估计|是不是|是否')
DEF_SKIP_START = re.compile(r'^(?:如果|假如|假设|要是|比如|例如|譬如|举例)')


def definitions(sentence):
    """Explicit 'full form / abbreviation' pairs in one sentence. No co-occurrence guessing."""
    if DEF_SKIP.search(sentence) or DEF_SKIP_START.match(sentence):
        return []
    found = []
    for pattern in DEFINITIONS:
        for match in pattern.finditer(sentence):
            short, long_form = match.group('short'), _clean_long(match.group('long'))
            if not short or not long_form:
                continue
            short = short.strip('“”"「」『』\'')
            if not _valid_short(short):
                continue
            if normalize(short) == normalize(long_form):
                continue
            if sensitive(short) or sensitive(long_form):
                continue
            found.append((short, long_form, match.start(), match.end()))
    return found


def _choose_surface(forms):
    """Most frequent NFKC spelling; on a tie prefer one with capitals (AP over ap)."""
    best = {}
    for form, count in forms.items():
        display = unicodedata.normalize('NFKC', form).strip()
        if not display:
            continue
        slot = best.setdefault(display, [0, 0])
        slot[0] += count
    if not best:
        return ''
    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], not any(c.isupper() for c in kv[0]), kv[0]))
    return ranked[0][0]


def _window(text, position, width=200):
    if len(text) <= width:
        return 0, text
    start = max(0, min(position - width // 3, len(text) - width))
    return start, text[start:start + width]


def _framework(path):
    if '+md://' in path:
        return path.split('+md://', 1)[0]
    if '://' in path:
        return path.split('://', 1)[0]
    return 'dsh'


def _project_tokens(cwd):
    value = (cwd or '').replace('\\', '/').rstrip('/')
    base = value.rsplit('/', 1)[-1] if value else ''
    if not base:
        return []
    tokens = []
    for token in re.split(r'[^A-Za-z0-9_\u3400-\u9fff]+', base):
        if len(token) < 2 or token.casefold() in GENERIC_DIRS or len(token) > 30:
            continue
        tokens.append(token)
    return tokens


def _most_common(values):
    counts = Counter(values)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def relation_id(short_norm, long_norm, group):
    raw = (short_norm + '\x1f' + long_norm + '\x1f' + group).encode('utf-8')
    return 'rel-' + hashlib.sha1(raw).hexdigest()[:16]


def _maximal_terms(ngram_counts, defined_longs):
    """Keep the maximal repeated terms (plus defined full forms), at most 20 seeds.

    Same result as dropping `norm` when some other candidate contains it with a count >= its
    own and then taking the first 20 by (-count, -length, text): processing in that same order
    means every possible container is already decided, so checking only the kept set is enough.
    """
    candidates = [norm for norm, count in ngram_counts.items() if count >= 2 or norm in defined_longs]
    candidates.sort(key=lambda value: (-ngram_counts[value], -len(value), value))
    keep = []
    for norm in candidates:
        if any(norm in other for other in keep):
            continue
        keep.append(norm)
        if len(keep) >= 20:
            break
    return set(keep)


# ---------------------------------------------------------------- extraction from one session

def _extract_session(title, messages, row, updated):
    """Return (contribs, term evidence, relation (definition) evidence) for one session."""
    group, framework, cwd, sid = row['group'], row['framework'], row['cwd'], row['sid']
    items = []
    for message in messages:
        body = message['body'] or ''
        if not body.strip() or message['role'] not in ('user', 'assistant', 'document'):
            continue
        work = unicodedata.normalize('NFKC', body)
        if len(work) != len(body):
            work = body
        digest = hashlib.sha1(re.sub(r'\s+', ' ', body).strip().encode('utf-8')).hexdigest()[:16]
        items.append(dict(role=message['role'], body=body[:MAX_BODY], work=work[:MAX_BODY],
                          ref=message['ref'], occurred=message['occurred'], digest=digest, is_title=False,
                          raw=body if len(work) == len(body) else work))
    title = title or ''
    if title.strip():
        work = unicodedata.normalize('NFKC', title)
        if len(work) != len(title):
            work = title
        digest = hashlib.sha1(('title:' + re.sub(r'\s+', ' ', title).strip()).encode('utf-8')).hexdigest()[:16]
        items.append(dict(role='metadata', body=title[:MAX_BODY], work=work[:MAX_BODY], ref='',
                          occurred=updated, digest=digest, is_title=True,
                          raw=title if len(work) == len(title) else work))

    stats = {}

    def stat(norm, category):
        slot = stats.get(norm)
        if slot is None:
            slot = stats[norm] = {'category': category, 'forms': Counter(), 'raw': 0,
                                  'digests': {'user': set(), 'assistant': set(), 'document': set(), 'title': set()},
                                  'definitions': 0, 'first': None, 'last': None, 'evidence': []}
        elif CATEGORY_PRIORITY.get(category, 0) > CATEGORY_PRIORITY.get(slot['category'], 0):
            slot['category'] = category
        return slot

    role_key = {'user': 'user', 'assistant': 'assistant', 'document': 'document', 'metadata': 'title'}

    def touch(norm, category, form, role, digest, when, raw=1, definition=False):
        slot = stat(norm, category)
        slot['forms'][form] += 1
        slot['raw'] += raw
        slot['digests'][role_key[role]].add(digest)
        if when is not None:
            if slot['first'] is None or when < slot['first']:
                slot['first'] = when
            if slot['last'] is None or when > slot['last']:
                slot['last'] = when
        if definition:
            slot['definitions'] += 1
        return slot

    def remember(slot, evidence, limit=1):
        if len(slot['evidence']) < limit:
            slot['evidence'].append(evidence)

    # Qualified abbreviations in this session (any case/width spelling later counts).
    abbrev_norms = set()
    for item in items:
        for match in ABBR_RE.finditer(item['work']):
            if _looks_abbrev(match.group()):
                abbrev_norms.add(normalize(match.group()))

    ngram_counts = Counter()
    defined_longs = set()
    definitions_found = []
    for item in items:
        role = item['role']
        if not item['is_title'] and role not in ('user', 'assistant', 'document'):
            continue
        work, raw, is_title = item['work'], item['raw'], item['is_title']
        when = updated if is_title else item['occurred']
        for start, sentence in _sentences(work):
            if sensitive(sentence):
                continue
            if is_title or role == 'user':
                for short, long_form, a, b in definitions(sentence):
                    sn, ln = normalize(short), normalize(long_form)
                    if not sn or not ln or sn == ln:
                        continue
                    defined_longs.add(ln)
                    rid = relation_id(sn, ln, group)
                    local = max(0, a)
                    qs, quote = _window(sentence, local, 280)
                    qs = start + qs
                    raw_quote = raw[qs:qs + len(quote)] if len(raw) >= qs + len(quote) else quote
                    rel_ev = dict(path=row['path'], sid=sid, framework=framework, cwd=cwd, group_id=group,
                                  field='title' if is_title else 'message', role=role,
                                  reference='' if is_title else item['ref'], offset=qs, quote=raw_quote,
                                  kind='definition', time=when, rel_id=rid, short_norm=sn, long_norm=ln,
                                  short_surface=short, long_surface=long_form)
                    definitions_found.append(rel_ev)
                    short_slot = touch(sn, 'abbrev', short, role, item['digest'], when, definition=True)
                    remember(short_slot, dict(rel_ev, rel_id='', norm=sn), 1)
                    long_slot = touch(ln, 'term', long_form, role, item['digest'], when, definition=True)
                    remember(long_slot, dict(rel_ev, rel_id='', norm=ln), 1)

            # file names
            for match in FILE_RE.finditer(sentence):
                token = match.group(1)
                norm = normalize(token)
                if not (2 <= len(norm) <= 80) or sensitive(token) or sensitive(norm):
                    continue
                local = match.start(1)
                qs, quote = _window(sentence, local)
                qs = start + qs
                form = raw[start + local:start + local + len(token)] or token
                slot = touch(norm, 'file', form, role, item['digest'], when)
                remember(slot, dict(
                    path=row['path'], sid=sid, framework=framework, cwd=cwd, group_id=group,
                    field='title' if is_title else 'message', role=role,
                    reference='' if is_title else item['ref'], offset=qs,
                    quote=raw[qs:qs + len(quote)] if len(raw) >= qs + len(quote) else quote,
                    kind='mention', time=when, rel_id='', short_norm='', long_norm='',
                    short_surface='', long_surface='', norm=norm))

            # abbreviations
            for match in ABBR_RE.finditer(sentence):
                token = match.group()
                norm = normalize(token)
                if norm not in abbrev_norms or sensitive(token) or not (2 <= len(norm) <= 12):
                    continue
                local = match.start()
                qs, quote = _window(sentence, local)
                qs = start + qs
                form = raw[start + local:start + local + len(token)] or token
                slot = touch(norm, 'abbrev', form, role, item['digest'], when)
                remember(slot, dict(
                    path=row['path'], sid=sid, framework=framework, cwd=cwd, group_id=group,
                    field='title' if is_title else 'message', role=role,
                    reference='' if is_title else item['ref'], offset=qs,
                    quote=raw[qs:qs + len(quote)] if len(raw) >= qs + len(quote) else quote,
                    kind='mention', time=when, rel_id='', short_norm='', long_norm='',
                    short_surface='', long_surface='', norm=norm))

            # Chinese n-grams only from the user's own words and the title.
            if is_title or role == 'user':
                for run in HAN_RUN.finditer(sentence):
                    text_run = run.group()
                    for size in range(2, min(6, len(text_run)) + 1):
                        for offset in range(0, len(text_run) - size + 1):
                            ngram = text_run[offset:offset + size]
                            if ngram[0] in HAN_EDGE or ngram[-1] in HAN_EDGE:
                                continue
                            if STOP_RE.search(ngram):
                                continue
                            ngram_counts[normalize(ngram)] += 1

    # Keep the maximal, repeated Chinese terms of this session (plus defined full forms).
    keep = _maximal_terms(ngram_counts, defined_longs)

    for item in items:
        role = item['role']
        if not (item['is_title'] or role == 'user') or not keep:
            continue
        work, raw, is_title = item['work'], item['raw'], item['is_title']
        when = updated if is_title else item['occurred']
        for start, sentence in _sentences(work):
            if sensitive(sentence):
                continue
            for run in HAN_RUN.finditer(sentence):
                text_run = run.group()
                for norm in keep:
                    position = text_run.find(norm)
                    while position >= 0:
                        absolute = start + run.start() + position
                        window_start, quote = _window(sentence, run.start() + position)
                        window_start = start + window_start
                        form = raw[absolute:absolute + len(norm)] or norm
                        slot = touch(norm, 'term', form, role, item['digest'], when)
                        if len(slot['evidence']) < 1:
                            slot['evidence'].append(dict(
                                path=row['path'], sid=sid, framework=framework, cwd=cwd, group_id=group,
                                field='title' if is_title else 'message', role=role,
                                reference='' if is_title else item['ref'], offset=window_start,
                                quote=raw[window_start:window_start + len(quote)]
                                if len(raw) >= window_start + len(quote) else quote,
                                kind='mention', time=when, rel_id='', short_norm='', long_norm='',
                                short_surface='', long_surface='', norm=norm))
                        position = text_run.find(norm, position + 1)

    # Project names from the working directory.
    for token in _project_tokens(cwd):
        if sensitive(cwd) or sensitive(token):
            continue
        norm = normalize(token)
        slot = stat(norm, 'project')
        slot['forms'][token] += 1
        if updated is not None:
            slot['first'] = updated if slot['first'] is None else min(slot['first'], updated)
            slot['last'] = updated if slot['last'] is None else max(slot['last'], updated)
        at = cwd.find(token)
        remember(slot, dict(
            path=row['path'], sid=sid, framework=framework, cwd=cwd, group_id=group,
            field='cwd', role='metadata', reference='', offset=max(0, at), quote=token,
            kind='mention', time=updated, rel_id='', short_norm='', long_norm='',
                        short_surface='', long_surface='', norm=norm), 1)

    contribs = []
    evidence = []
    for norm, slot in stats.items():
        if not norm or sensitive(norm):
            continue
        title_count = len(slot['digests']['title'])
        user_count = len(slot['digests']['user'])
        assistant_count = len(slot['digests']['assistant'])
        document_count = len(slot['digests']['document'])
        if not (title_count or user_count or assistant_count or document_count or slot['definitions']
                or slot['category'] == 'project'):
            continue
        digests = sorted(set().union(*slot['digests'].values()))
        contribs.append(dict(
            path=row['path'], norm=norm, sid=sid, framework=framework, cwd=cwd, group_id=group,
            category=slot['category'], title_count=title_count, user_count=user_count,
            assistant_count=assistant_count, document_count=document_count,
            raw_occurrences=slot['raw'], definitions=slot['definitions'],
            forms=json.dumps(dict(slot['forms']), ensure_ascii=False, sort_keys=True),
            digests=json.dumps(digests), first_time=slot['first'], last_time=slot['last']))
        seen = set()
        for ev in slot['evidence']:
            fingerprint = (ev['field'], ev['reference'], ev['offset'], ev['quote'])
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            evidence.append(ev)
    return contribs, evidence, definitions_found


# ---------------------------------------------------------------- catalog rows and storage

def _row_for(db, path):
    from index_store import group_id, source_enabled
    source = db.execute(
        "SELECT s.path,s.sid,s.cwd,s.title,s.updated,s.stamp FROM sources s WHERE s.path=? AND s.sid IS NOT NULL "
        "AND EXISTS(SELECT 1 FROM messages m WHERE m.path=s.path AND m.role!='metadata')", (path,)).fetchone()
    if not source:
        return None
    framework = _framework(path)
    if not source_enabled(db, framework):
        return None
    cwd = source['cwd'] or ''
    sid = source['sid']
    root = None
    if cwd and _has(db, 'project_roots'):
        key = group_id(None, cwd, '', None)
        for row_cwd, row_root in db.execute('SELECT cwd,root FROM project_roots'):
            if group_id(None, row_cwd, '', None) == key:
                root = row_root or None
                break
    folder = group_id(None, cwd, '', root) if cwd else None
    label = None
    if _has(db, 'categories'):
        row = db.execute('SELECT label FROM categories WHERE framework=? AND project_key=?',
                         (framework, cwd if cwd else sid)).fetchone()
        label = row[0] if row else None
    group = folder if folder and label is None else group_id(label, cwd, sid, root)
    return dict(path=path, sid=sid, cwd=cwd, title=source['title'] or '', updated=source['updated'],
                stamp=source['stamp'], framework=framework, group=group)


def _authorized(db):
    """All enabled catalog sessions with the same project identity as scope_rows()."""
    from index_store import group_id, source_enabled
    roots = {}
    if _has(db, 'project_roots'):
        for cwd, root in db.execute('SELECT cwd,root FROM project_roots'):
            roots[group_id(None, cwd, '', None)] = root or None
    labels = {}
    if _has(db, 'categories'):
        for framework, key, label in db.execute('SELECT framework,project_key,label FROM categories'):
            labels[(framework, key)] = label
    enabled = {}
    rows = {}
    for (path, sid, cwd, title, updated, stamp) in db.execute(
            "SELECT s.path,s.sid,s.cwd,s.title,s.updated,s.stamp FROM sources s WHERE s.sid IS NOT NULL "
            "AND EXISTS(SELECT 1 FROM messages m WHERE m.path=s.path AND m.role!='metadata')"):
        framework = _framework(path)
        if framework not in enabled:
            enabled[framework] = source_enabled(db, framework)
        if not enabled[framework]:
            continue
        cwd = cwd or ''
        sgid = group_id(None, cwd, '', None) if cwd else None
        root = roots.get(sgid) if cwd else None
        folder = group_id(None, cwd, '', root) if cwd else None
        label = labels.get((framework, cwd if cwd else sid))
        group = folder if folder and label is None else group_id(label, cwd, sid, root)
        rows[path] = dict(path=path, sid=sid, cwd=cwd, title=title or '', updated=updated,
                          stamp=stamp, framework=framework, group=group)
    return rows


def _refresh_relations(db, rel_ids, commit=True):
    rel_ids = {rid for rid in rel_ids if rid}
    if not rel_ids:
        return
    with db if commit else nullcontext():
        for rid in sorted(rel_ids):
            rows = db.execute("SELECT * FROM personal_vocab_evidence WHERE kind='definition' AND rel_id=? "
                              'ORDER BY id', (rid,)).fetchall()
            if not rows:
                db.execute('DELETE FROM personal_vocab_relations WHERE id=?', (rid,))
                continue
            short_norm, long_norm = rows[0]['short_norm'], rows[0]['long_norm']
            short_surface = _most_common([row['short_surface'] for row in rows])
            long_surface = _most_common([row['long_surface'] for row in rows])
            group = _most_common([row['group_id'] for row in rows])
            chosen = next((row for row in rows if row['group_id'] == group), rows[0])
            db.execute('INSERT OR REPLACE INTO personal_vocab_relations'
                       '(id,short_norm,long_norm,short_surface,long_surface,group_id,framework,cwd) '
                       'VALUES(?,?,?,?,?,?,?,?)',
                       (rid, short_norm, long_norm, short_surface, long_surface, group,
                        chosen['framework'], chosen['cwd']))


def forget_path(db, path, commit=True):
    if not _has(db, 'personal_vocab_files'):
        return False
    old_rels = {row[0] for row in db.execute(
        "SELECT DISTINCT rel_id FROM personal_vocab_evidence WHERE path=? AND rel_id!=''", (path,))}
    with db if commit else nullcontext():
        db.execute('DELETE FROM personal_vocab_files WHERE path=?', (path,))
        db.execute('DELETE FROM personal_vocab_contrib WHERE path=?', (path,))
        db.execute('DELETE FROM personal_vocab_evidence WHERE path=?', (path,))
    _refresh_relations(db, old_rels, commit=commit)
    return True


def _refresh_path(db, row, force=False, commit=True):
    path = row['path']
    messages = db.execute("SELECT ref,role,body,occurred FROM messages WHERE path=? AND role!='metadata' "
                          'ORDER BY id', (path,)).fetchall()
    digest = hashlib.sha256()
    digest.update('\x1f'.join([row['sid'], row['framework'], row['cwd'], row['title'] or '',
                               row['group']]).encode('utf-8'))
    for message in messages:
        digest.update(('\x1f%s\x1f%s\x1f%s\x1f%s' % (message['ref'], message['role'], message['body'],
                                                      '' if message['occurred'] is None else message['occurred'])
                       ).encode('utf-8'))
    signature = digest.hexdigest()
    previous = db.execute('SELECT * FROM personal_vocab_files WHERE path=?', (path,)).fetchone()
    same = bool(previous and previous['sig'] == signature and previous['sid'] == row['sid']
                and previous['framework'] == row['framework'] and previous['cwd'] == row['cwd']
                and previous['group_id'] == row['group'] and previous['title'] == (row['title'] or '')
                and previous['updated'] == row['updated'])
    if same and not force:
        with db if commit else nullcontext():
            db.execute('UPDATE personal_vocab_files SET stamp=?, scanned=? WHERE path=?',
                       (row['stamp'], _now(), path))
        return 'unchanged'
    if not settings(db)['accumulate'] and not force:
        forget_path(db, path, commit=commit)
        return 'paused'
    contribs, evidence, relation_evidence = _extract_session(row['title'], messages, row, row['updated'])
    old_rels = {value[0] for value in db.execute(
        "SELECT DISTINCT rel_id FROM personal_vocab_evidence WHERE path=? AND rel_id!=''", (path,))}
    new_rels = {ev['rel_id'] for ev in relation_evidence}
    evidence_values = [
        (ev['path'], ev.get('norm') or ev.get('short_norm', ''), ev['sid'], ev['framework'],
         ev['cwd'], ev['group_id'], ev['field'], ev['role'], ev['reference'], ev['offset'], ev['quote'],
         ev['kind'], ev['time'], ev['rel_id'], ev.get('short_norm', ''), ev.get('long_norm', ''),
         ev.get('short_surface', ''), ev.get('long_surface', ''))
        for ev in [*evidence, *relation_evidence]
    ]
    contrib_values = [
        (c['path'], c['norm'], c['sid'], c['framework'], c['cwd'], c['group_id'], c['category'],
         c['title_count'], c['user_count'], c['assistant_count'], c['document_count'],
         c['raw_occurrences'], c['definitions'], c['forms'], c['digests'], c['first_time'],
         c['last_time'])
        for c in contribs
    ]
    with db if commit else nullcontext():
        db.execute('DELETE FROM personal_vocab_contrib WHERE path=?', (path,))
        db.execute('DELETE FROM personal_vocab_evidence WHERE path=?', (path,))
        db.execute('DELETE FROM personal_vocab_files WHERE path=?', (path,))
        db.executemany(
            'INSERT INTO personal_vocab_contrib(path,norm,sid,framework,cwd,group_id,category,'
            'title_count,user_count,assistant_count,document_count,raw_occurrences,definitions,'
            'forms,digests,first_time,last_time) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            contrib_values)
        db.executemany(
            'INSERT INTO personal_vocab_evidence(path,norm,sid,framework,cwd,group_id,field,role,'
            'reference,start,quote,kind,time,rel_id,short_norm,long_norm,short_surface,long_surface) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            evidence_values)
        db.execute('INSERT INTO personal_vocab_files(path,stamp,sig,sid,framework,cwd,group_id,title,updated,'
                   'scanned) VALUES(?,?,?,?,?,?,?,?,?,?)',
                   (path, row['stamp'], signature, row['sid'], row['framework'], row['cwd'], row['group'],
                    row['title'] or '', row['updated'], _now()))
        _set_state(db, 'updated', _now())
    _refresh_relations(db, old_rels | new_rels, commit=commit)
    return 'updated'


def update_path(db, path, changed=True):
    """Incremental update after one session was stored. Called by memory.store_external().

    While a scan/refresh holds the store sync lock the per-session vocabulary update is deferred:
    the keyword index becomes searchable immediately and the scan's final sync() catches up in
    one batch. Ingest and standalone stores (no lock held) still update immediately.
    """
    if not changed:
        return 'unchanged'
    from index_store import run_active
    if run_active(db):
        return 'deferred'
    if not _has(db, 'personal_vocab_files'):
        ensure_schema(db)
    try:
        row = _row_for(db, path)
        if row is None:
            return 'forgotten' if forget_path(db, path) else 'skipped'
        return _refresh_path(db, row)
    except Exception as exc:
        _record_error(db, exc)
        raise


def sync(db, force=False):
    """Incremental pass over the currently authorized catalog.

    Repeated passes do not add frequency: a session is re-read only when its stamp/metadata
    changed, and then its old contribution is replaced, not appended.  While accumulation is
    paused nothing new is read; revoked sessions are still forgotten.
    """
    ensure_schema(db)
    authorized = _authorized(db)
    known = {row['path']: row for row in db.execute('SELECT * FROM personal_vocab_files')}
    removed = sorted(set(known) - set(authorized))
    paused = not settings(db)['accumulate'] and not force
    refreshes = []
    if not paused:
        for path in sorted(authorized):
            row = authorized[path]
            previous = known.get(path)
            if previous and not force and previous['stamp'] == row['stamp'] and previous['sid'] == row['sid'] \
                    and previous['framework'] == row['framework'] and previous['cwd'] == row['cwd'] \
                    and previous['group_id'] == row['group'] and previous['title'] == (row['title'] or '') \
                    and previous['updated'] == row['updated']:
                continue
            refreshes.append(row)
    operations = [('remove', path) for path in removed] + [('refresh', row) for row in refreshes]
    changed = 0
    errors = 0
    first_error = None
    # Batch commits: removed + changed sessions share a transaction per ~200 mutations; each
    # session is its own savepoint so one bad session cannot roll back its neighbours.
    for start in range(0, len(operations), 200):
        chunk = operations[start:start + 200]
        with db:
            for action, item in chunk:
                db.execute('SAVEPOINT vocab_sync')
                try:
                    if action == 'remove':
                        forget_path(db, item, commit=False)
                    elif _refresh_path(db, item, force=force, commit=False) == 'updated':
                        changed += 1
                    db.execute('RELEASE SAVEPOINT vocab_sync')
                except Exception as exc:
                    db.execute('ROLLBACK TO SAVEPOINT vocab_sync')
                    db.execute('RELEASE SAVEPOINT vocab_sync')
                    errors += 1
                    if first_error is None:
                        first_error = exc
            _set_state(db, 'updated', _now())
            if not errors and _state(db, 'last_error'):
                _set_state(db, 'last_error', '')
    if not operations:
        with db:
            _set_state(db, 'updated', _now())
            if _state(db, 'last_error'):
                _set_state(db, 'last_error', '')
    if first_error is not None:
        _record_error(db, first_error)
    return dict(sessions=len(authorized), changed=changed, removed=len(removed), paused=paused, errors=errors)


def rebuild(db):
    """Drop auto-accumulated data (choices/settings stay) and scan the current catalog again."""
    ensure_schema(db)
    with db:
        for table in ('personal_vocab_relations', 'personal_vocab_evidence', 'personal_vocab_contrib',
                      'personal_vocab_files'):
            db.execute('DELETE FROM ' + table)
        _set_state(db, 'updated', _now())
        _set_state(db, 'last_error', '')
    result = sync(db, force=True)
    result['ok'] = True
    return result


def clear(db):
    """Clear the auto vocabulary but keep explicit user choices and settings."""
    ensure_schema(db)
    counts = {table: db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
              for table in ('personal_vocab_contrib', 'personal_vocab_evidence', 'personal_vocab_relations')}
    counts['sessions_kept'] = db.execute('SELECT count(*) FROM personal_vocab_files').fetchone()[0]
    with db:
        # Scan fingerprints are kept so unchanged sessions do not immediately repopulate the cleared
        # vocabulary; new or changed sessions accumulate again, and rebuild rescans everything.
        for table in ('personal_vocab_relations', 'personal_vocab_evidence', 'personal_vocab_contrib'):
            db.execute('DELETE FROM ' + table)
        _set_state(db, 'updated', _now())
        _set_state(db, 'last_error', '')
    return dict(ok=True, cleared=counts)


# ---------------------------------------------------------------- manual aliases priority

def _manual_sets(groups=(), one_way=None, stopwords=()):
    sources, stop = set(), set()
    for group in groups or ():
        for word in group:
            if isinstance(word, str) and normalize(word):
                sources.add(normalize(word))
    for key in (one_way or {}):
        if isinstance(key, str) and normalize(key):
            sources.add(normalize(key))
    for word in stopwords or ():
        if isinstance(word, str) and normalize(word):
            stop.add(normalize(word))
    return sources, stop


def _load_manual():
    try:
        from session_search import load_aliases
        groups, one_way, stopwords = load_aliases()
    except Exception:
        groups, one_way, stopwords = (), {}, ()
    return _manual_sets(groups, one_way, stopwords)


# ---------------------------------------------------------------- views for management and search

def _evidence_dict(ev):
    return {'session': ev['sid'], 'reference': ev['reference'], 'offset': ev['start'], 'quote': ev['quote'],
            'field': ev['field'], 'role': ev['role'], 'kind': ev['kind'], 'time': ev['time'],
            'cwd': ev['cwd'], 'framework': ev['framework']}


def _choice_map(db):
    return {row['choice_key']: dict(row) for row in db.execute('SELECT * FROM personal_vocab_choices')}


def _term_surfaces(choices):
    return {key[5:]: choice['surface'] for key, choice in choices.items()
            if choice['kind'] == 'term' and choice.get('surface')}


def _aggregate_terms(db, stop=(), allowed_paths=None, inside=None, rows=None):
    if allowed_paths is not None and not allowed_paths:
        return []
    sql = ('SELECT path,norm,sid,framework,cwd,group_id,category,title_count,user_count,assistant_count,'
           'document_count,raw_occurrences,definitions,forms,digests,first_time,last_time '
           'FROM personal_vocab_contrib')
    params = []
    if allowed_paths is not None:
        sql += ' WHERE path IN (%s)' % ','.join('?' for _ in allowed_paths)
        params = list(allowed_paths)
    by_norm = defaultdict(list)
    for contrib in db.execute(sql, params):
        by_norm[contrib['norm']].append(contrib)
    choices = _choice_map(db)
    result = []
    for norm, items in by_norm.items():
        if norm in stop or sensitive(norm):
            continue
        choice = choices.get('term:' + norm)
        status = choice['status'] if choice else 'candidate'
        if status == 'deleted':
            continue
        category = max((c['category'] for c in items), key=lambda cat: CATEGORY_PRIORITY.get(cat, 0))
        forms = Counter()
        digests = set()
        user = assistant = document = title = raw = definitions = 0
        first = last = None
        projects = {}
        for c in items:
            try:
                forms.update(json.loads(c['forms'] or '{}'))
            except (TypeError, ValueError):
                pass
            if len(items) >= 2:
                try:
                    digests.update(json.loads(c['digests'] or '[]'))
                except (TypeError, ValueError):
                    pass
            user += c['user_count']
            assistant += c['assistant_count']
            document += c['document_count']
            title += c['title_count']
            raw += c['raw_occurrences']
            definitions += c['definitions']
            if c['first_time'] is not None and (first is None or c['first_time'] < first):
                first = c['first_time']
            if c['last_time'] is not None and (last is None or c['last_time'] > last):
                last = c['last_time']
            key = (c['group_id'], c['framework'], c['cwd'])
            project = projects.setdefault(key, {'group': c['group_id'], 'framework': c['framework'],
                                                'cwd': c['cwd'], 'sessions': 0, 'count': 0})
            project['sessions'] += 1
            project['count'] += c['user_count'] + c['assistant_count'] + c['document_count'] + c['title_count']
        sessions = len(items)
        frequency = user + assistant + document + title
        if status == 'candidate':
            if category == 'project':
                pass
            elif definitions or title:
                pass
            elif raw >= 2 or sessions >= 2 or (user >= 1 and category in ('abbrev', 'file')):
                pass
            else:
                continue
            if category != 'project' and sessions >= 2 and len(digests) <= max(1, sessions // 3):
                continue  # the same pasted block or template in several sessions
        surface = (choice or {}).get('surface') or _choose_surface(forms)
        if not surface:
            continue
        project_list = sorted(projects.values(), key=lambda p: (-p['sessions'], -p['count'], p['group']))
        score = round(definitions * 10 + sessions * 4 + user * 1.2 + title * 2.0 + assistant * 0.3
                      + min(len(project_list), 5) * 0.8 + min(frequency, 20) * 0.1, 3)
        result.append({
            'id': norm, 'term': surface, 'surface': surface, 'norm': norm, 'category': category,
            'status': status,
            'forms': [form for form, _ in sorted(forms.items(), key=lambda kv: (-kv[1], kv[0]))],
            'sessions': sessions,
            'frequency': {'total': frequency, 'user': user, 'assistant': assistant,
                          'document': document, 'title': title},
            'user_count': user, 'assistant_count': assistant, 'document_count': document,
            'title_count': title, 'occurrences': raw, 'definitions': definitions,
            'first_seen': first, 'last_seen': last, 'projects': project_list, 'score': score,
        })
    return result


def _relation_view(db, stop=(), allowed_paths=None, inside=None, rows=None):
    choices = _choice_map(db)
    term_surface = _term_surfaces(choices)
    evidence = defaultdict(list)
    for ev in db.execute("SELECT * FROM personal_vocab_evidence WHERE kind='definition' AND rel_id!='' "
                         'ORDER BY id'):
        if allowed_paths is not None and ev['path'] not in allowed_paths:
            continue
        if inside is not None:
            when = ev['time'] if ev['time'] is not None else (
                rows.get(ev['path'], {}).get('updated') if rows else None)
            if not inside(when):
                continue
        evidence[ev['rel_id']].append(ev)
    result = []
    for rel in db.execute('SELECT * FROM personal_vocab_relations ORDER BY id'):
        rid = rel['id']
        entries = evidence.get(rid)
        if not entries:
            continue
        choice = choices.get('rel:' + rid)
        status = choice['status'] if choice else 'pending'
        if status == 'deleted':
            continue
        short_surface = term_surface.get(rel['short_norm']) or rel['short_surface']
        long_surface = term_surface.get(rel['long_norm']) or rel['long_surface']
        if choice:
            short_surface = choice.get('short_surface') or short_surface
            long_surface = choice.get('long_surface') or long_surface
        short_norm, long_norm = normalize(short_surface), normalize(long_surface)
        if not short_norm or not long_norm or short_norm == long_norm:
            continue
        if short_norm in stop or long_norm in stop:
            continue
        if status == 'pending':
            direction = None
        else:
            direction = (choice or {}).get('direction') or ('both' if status == 'confirmed' else None)
        projects = {}
        for ev in entries:
            key = (ev['group_id'], ev['framework'], ev['cwd'])
            project = projects.setdefault(key, {'group': ev['group_id'], 'framework': ev['framework'],
                                                'cwd': ev['cwd'], 'sessions': set()})
            project['sessions'].add(ev['sid'])
        project_list = [{'group': p['group'], 'framework': p['framework'], 'cwd': p['cwd'],
                         'sessions': len(p['sessions'])}
                        for p in sorted(projects.values(), key=lambda p: (-len(p['sessions']), p['cwd']))]
        result.append({
            'id': rid, 'short': short_surface, 'long': long_surface, 'short_norm': short_norm,
            'long_norm': long_norm, 'status': status, 'direction': direction, 'group': rel['group_id'],
            'framework': rel['framework'], 'cwd': rel['cwd'], 'sessions': len({ev['sid'] for ev in entries}),
            'projects': project_list,
            'evidence': [_evidence_dict(ev) for ev in entries],
        })
    return result


def _evidence_for_norms(db, norms, allowed_paths=None, inside=None, rows=None):
    if not norms:
        return {}
    marks = ','.join('?' for _ in norms)
    evidence = defaultdict(list)
    for ev in db.execute('SELECT * FROM personal_vocab_evidence WHERE norm IN (%s) ORDER BY id' % marks,
                         list(norms)):
        if allowed_paths is not None and ev['path'] not in allowed_paths:
            continue
        if inside is not None:
            when = ev['time'] if ev['time'] is not None else (
                rows.get(ev['path'], {}).get('updated') if rows else None)
            if not inside(when):
                continue
        evidence[ev['norm']].append(ev)
    result = {}
    for norm, entries in evidence.items():
        entries.sort(key=lambda ev: (0 if ev['kind'] == 'definition' else 1,
                                     ROLE_ORDER.get(ev['role'], 9), ev['id']))
        result[norm] = [_evidence_dict(ev) for ev in entries[:3]]
    return result


def search_aliases(db, rows, manual=None, since=None, until=None, enabled=None):
    """Confirmed personal aliases usable inside the already scope-filtered sessions.

    Returns {source_norm: {'source', 'targets', 'scope': {target: {...}}}}.  A source mapping to
    more than one distinct target meaning among the visible projects is not expanded at all.
    Manual aliases own their source words and stopwords always win.
    """
    if enabled is False:
        return {}
    if enabled is None and not enhance_enabled(db):
        return {}
    if not rows:
        return {}
    if not all(_has(db, name) for name in ('personal_vocab_relations', 'personal_vocab_choices',
                                           'personal_vocab_evidence', 'personal_vocab_state')):
        return {}
    if manual is None:
        sources, stop = _load_manual()
    else:
        try:
            sources, stop = _manual_sets(*manual)
        except TypeError:
            sources, stop = _load_manual()
    inside = None
    if since is not None or until is not None:
        def inside(value):
            return value is not None and (since is None or value >= since) and (until is None or value <= until)
    allowed_groups = {row.get('group') for row in rows.values()}
    choices = _choice_map(db)
    term_surface = _term_surfaces(choices)
    # A project alias belongs to its visible project: any allowed session of that project may use it,
    # while definition evidence of a deleted session or a revoked source never counts.
    known_paths = {row[0] for row in db.execute('SELECT path FROM sources WHERE sid IS NOT NULL')}
    visible = {}
    for ev in db.execute("SELECT rel_id,path,sid,group_id,time FROM personal_vocab_evidence "
                         "WHERE kind='definition' AND rel_id!=''"):
        if ev['path'] not in known_paths:
            continue
        if inside is not None:
            when = ev['time']
            if when is None:
                when = (rows.get(ev['path']) or {}).get('updated')
            if not inside(when):
                continue
        visible.setdefault(ev['rel_id'], set()).add(ev['group_id'])
    if not visible:
        return {}
    candidates = defaultdict(dict)
    for rel in db.execute('SELECT * FROM personal_vocab_relations ORDER BY id'):
        rid = rel['id']
        groups = visible.get(rid)
        if not groups or rel['group_id'] not in allowed_groups:
            continue
        choice = choices.get('rel:' + rid)
        if not choice or choice.get('status') != 'confirmed':
            continue
        short_surface = term_surface.get(rel['short_norm']) or rel['short_surface']
        long_surface = term_surface.get(rel['long_norm']) or rel['long_surface']
        short_surface = choice.get('short_surface') or short_surface
        long_surface = choice.get('long_surface') or long_surface
        short_norm, long_norm = normalize(short_surface), normalize(long_surface)
        if not short_norm or not long_norm or short_norm == long_norm:
            continue
        if short_norm in stop or long_norm in stop:
            continue
        direction = choice.get('direction') or 'both'
        if direction not in DIRECTIONS:
            direction = 'both'
        pairs = []
        if direction in ('short_to_long', 'both'):
            pairs.append((short_norm, short_surface, long_norm, long_surface))
        if direction in ('long_to_short', 'both'):
            pairs.append((long_norm, long_surface, short_norm, short_surface))
        for source_norm, source_surface, target_norm, target_surface in pairs:
            if source_norm in sources or source_norm in stop or target_norm in stop:
                continue
            entry = candidates[source_norm].setdefault(target_norm, {
                'source': source_surface, 'target': target_surface, 'groups': set(), 'relations': set(),
                'direction': direction})
            entry['groups'].update(group for group in groups if group in allowed_groups)
            entry['relations'].add(rid)
    result = {}
    for source_norm, targets in candidates.items():
        if len(targets) != 1:
            continue  # two different meanings in the visible scope: never pick one
        target_norm, entry = next(iter(targets.items()))
        if not entry['groups']:
            continue
        target_surface = entry['target']
        relations = sorted(entry['relations'])
        result[source_norm] = {
            'source': entry['source'], 'targets': [target_surface],
            'scope': {target_surface: {'groups': frozenset(entry['groups']), 'from': entry['source'],
                                       'to': target_surface, 'relation': relations[0],
                                       'relations': relations, 'direction': entry['direction']}},
        }
    return result


# ---------------------------------------------------------------- user decisions and settings

def _save_choice(db, key, kind, status, existing=None, **fields):
    base = {name: (existing or {}).get(name) for name in
            ('surface', 'short_surface', 'long_surface', 'direction')}
    base.update(fields)
    db.execute('INSERT OR REPLACE INTO personal_vocab_choices'
               '(choice_key,kind,status,surface,short_surface,long_surface,direction,updated) '
               'VALUES(?,?,?,?,?,?,?,?)',
               (key, kind, status, base.get('surface'), base.get('short_surface'), base.get('long_surface'),
                base.get('direction'), _now()))


def _surface_arg(value, name, low=1, high=60):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + '需要新的写法')
    value = unicodedata.normalize('NFKC', value).strip()
    if not (low <= len(value) <= high) or sensitive(value):
        raise ValueError(name + '写法无效')
    return value


def decide(db, args):
    ensure_schema(db)
    kind, ident, action = args.get('kind'), args.get('id'), args.get('action')
    if kind not in ('term', 'relation'):
        raise ValueError('词表条目类型无效')
    if not isinstance(ident, str) or not ident.strip():
        raise ValueError('缺少词表条目 id')
    if action not in ('confirm', 'reject', 'rename', 'delete', 'reset'):
        raise ValueError('词表操作无效')
    ident = ident.strip()
    key = ('term:' if kind == 'term' else 'rel:') + ident
    existing = db.execute('SELECT * FROM personal_vocab_choices WHERE choice_key=?', (key,)).fetchone()
    choice = dict(existing) if existing else None

    if kind == 'term':
        has_term = db.execute('SELECT 1 FROM personal_vocab_contrib WHERE norm=? LIMIT 1',
                              (ident,)).fetchone() is not None
        if not has_term and not choice:
            raise ValueError('未找到该词条')
        if action == 'reset':
            if choice:
                with db:
                    db.execute('DELETE FROM personal_vocab_choices WHERE choice_key=?', (key,))
            return {'ok': True, 'kind': kind, 'id': ident, 'status': 'candidate' if has_term else None,
                    'direction': None, 'surface': None}
        if action == 'rename':
            surface = _surface_arg(args.get('surface'), '改名', 1, 80)
            status, fields = 'confirmed', {'surface': surface}
        elif action == 'confirm':
            status, fields = 'confirmed', {}
        elif action == 'reject':
            status, fields = 'rejected', {}
        else:  # delete
            affected = {row[0] for row in db.execute(
                "SELECT DISTINCT rel_id FROM personal_vocab_evidence WHERE norm=? AND rel_id!=''", (ident,))}
            with db:
                db.execute('DELETE FROM personal_vocab_evidence WHERE norm=?', (ident,))
                _save_choice(db, key, 'term', 'deleted', choice)
            _refresh_relations(db, affected)
            return {'ok': True, 'kind': kind, 'id': ident, 'status': 'deleted', 'direction': None,
                    'surface': (choice or {}).get('surface')}
        with db:
            _save_choice(db, key, 'term', status, choice, **fields)
        surface = fields.get('surface') or (choice or {}).get('surface')
        return {'ok': True, 'kind': kind, 'id': ident, 'status': status, 'direction': None,
                'surface': surface}

    rel = db.execute('SELECT * FROM personal_vocab_relations WHERE id=?', (ident,)).fetchone()
    if rel is None:
        if action == 'reset' and choice:
            with db:
                db.execute('DELETE FROM personal_vocab_choices WHERE choice_key=?', (key,))
            return {'ok': True, 'kind': kind, 'id': ident, 'status': None, 'direction': None,
                    'short': None, 'long': None}
        if action == 'delete' and choice:
            with db:
                _save_choice(db, key, 'relation', 'deleted', choice)
            return {'ok': True, 'kind': kind, 'id': ident, 'status': 'deleted',
                    'direction': choice.get('direction'), 'short': None, 'long': None}
        raise ValueError('未找到该别名关系')
    terms = {row['choice_key'][5:]: dict(row) for row in
             db.execute("SELECT * FROM personal_vocab_choices WHERE kind='term'")}
    short = (choice or {}).get('short_surface') or (terms.get(rel['short_norm']) or {}).get('surface') \
        or rel['short_surface']
    long_surface = (choice or {}).get('long_surface') or (terms.get(rel['long_norm']) or {}).get('surface') \
        or rel['long_surface']
    if action == 'reset':
        if choice:
            with db:
                db.execute('DELETE FROM personal_vocab_choices WHERE choice_key=?', (key,))
        return {'ok': True, 'kind': kind, 'id': ident, 'status': 'pending', 'direction': None,
                'short': short, 'long': long_surface}
    if action == 'confirm':
        direction = args.get('direction')
        if direction is None:
            direction = (choice or {}).get('direction') or 'both'
        if direction not in DIRECTIONS:
            raise ValueError('别名方向无效，可用 short_to_long、long_to_short、both')
        status, fields = 'confirmed', {'direction': direction}
    elif action == 'reject':
        status, fields = 'rejected', {}
    elif action == 'rename':
        fields = {}
        if args.get('short') is not None:
            short = _surface_arg(args.get('short'), '简称', 2, 40)
            fields['short_surface'] = short
        if args.get('long') is not None:
            long_surface = _surface_arg(args.get('long'), '全称', 2, 80)
            fields['long_surface'] = long_surface
        if not fields:
            raise ValueError('改名需要 short 或 long')
        direction = args.get('direction') or (choice or {}).get('direction') or 'both'
        if direction not in DIRECTIONS:
            raise ValueError('别名方向无效，可用 short_to_long、long_to_short、both')
        fields['direction'] = direction
        status = 'confirmed'
    else:  # delete
        affected = {ident}
        with db:
            db.execute("DELETE FROM personal_vocab_evidence WHERE rel_id=? OR "
                       "(kind='definition' AND norm IN (?,?))", (ident, rel['short_norm'], rel['long_norm']))
            _save_choice(db, key, 'relation', 'deleted', choice)
        _refresh_relations(db, affected)
        return {'ok': True, 'kind': kind, 'id': ident, 'status': 'deleted',
                'direction': (choice or {}).get('direction'), 'short': short, 'long': long_surface}
    with db:
        _save_choice(db, key, 'relation', status, choice, **fields)
    final_direction = fields.get('direction') or (choice or {}).get('direction')
    return {'ok': True, 'kind': kind, 'id': ident, 'status': status,
            'direction': final_direction if status == 'confirmed' else ((choice or {}).get('direction')
                                                                         if status == 'rejected' else None),
            'short': short, 'long': long_surface}


def set_settings(db, args, pause=False):
    ensure_schema(db)
    updates = {}
    if pause:
        if 'paused' in args:
            if not isinstance(args['paused'], bool):
                raise ValueError('暂停设置无效')
            updates['accumulate'] = not args['paused']
        elif 'accumulate' in args:
            if not isinstance(args['accumulate'], bool):
                raise ValueError('暂停设置无效')
            updates['accumulate'] = args['accumulate']
        else:
            raise ValueError('缺少暂停设置')
        for name in ('enhance',):
            if name in args:
                if not isinstance(args[name], bool):
                    raise ValueError('增强设置无效')
                updates[name] = args[name]
    else:
        for name in ('accumulate', 'enhance'):
            if name in args:
                if not isinstance(args[name], bool):
                    raise ValueError('词表设置无效')
                updates[name] = args[name]
        if not updates:
            raise ValueError('缺少词表设置')
    with db:
        for name, value in updates.items():
            _set_state(db, name, '1' if value else '0')
        _set_state(db, 'updated', _now())
    current = settings(db)
    return {'ok': True, 'settings': current, 'paused': not current['accumulate'], 'enhance': current['enhance']}


def _summary_stats(db, terms, relations):
    term_counts = Counter(term['status'] for term in terms)
    relation_counts = Counter(relation['status'] for relation in relations)
    deleted_terms = db.execute("SELECT count(*) FROM personal_vocab_choices WHERE kind='term' "
                               "AND status='deleted'").fetchone()[0]
    deleted_relations = db.execute("SELECT count(*) FROM personal_vocab_choices WHERE kind='relation' "
                                   "AND status='deleted'").fetchone()[0]
    return {
        'candidate_terms': term_counts.get('candidate', 0),
        'confirmed_terms': term_counts.get('confirmed', 0),
        'rejected_terms': term_counts.get('rejected', 0),
        'pending_relations': relation_counts.get('pending', 0),
        'confirmed_relations': relation_counts.get('confirmed', 0),
        'rejected_relations': relation_counts.get('rejected', 0),
        'deleted_terms': deleted_terms,
        'deleted_relations': deleted_relations,
        'sessions': db.execute('SELECT count(*) FROM personal_vocab_files').fetchone()[0],
        'projects': db.execute('SELECT count(DISTINCT group_id) FROM personal_vocab_files').fetchone()[0],
        'choices': db.execute('SELECT count(*) FROM personal_vocab_choices').fetchone()[0],
        'updated': int(_state(db, 'updated', '0') or 0) or None,
        'last_error': _state(db, 'last_error', '') or '',
    }


def manage(db, args=None):
    args = args or {}
    ensure_schema(db)
    sync_result = sync(db)
    stop = _load_manual()[1]
    scope = args.get('scope')
    allowed_paths = rows = inside = None
    if scope is not None:
        from session_search import checked_scope, scope_rows, time_check
        checked = checked_scope(scope)
        rows = scope_rows(db, checked)
        allowed_paths = set(rows)
        inside = time_check(checked)
    all_terms = _aggregate_terms(db, stop, allowed_paths, inside, rows)
    all_relations = _relation_view(db, stop, allowed_paths, inside, rows)
    term_order = {'candidate': 0, 'confirmed': 1, 'rejected': 2}
    relation_order = {'pending': 0, 'confirmed': 1, 'rejected': 2}
    all_terms.sort(key=lambda t: (-t['score'], -(t['last_seen'] or 0), t['norm']))
    all_relations.sort(key=lambda r: (relation_order.get(r['status'], 9), r['short'], r['long'], r['group']))

    status = args.get('status')
    if status is not None and status not in ('all', 'candidate', 'pending', 'confirmed', 'rejected'):
        raise ValueError('词表状态筛选无效')
    kind = args.get('kind', 'both')
    if kind not in ('both', 'terms', 'relations'):
        raise ValueError('词表条目类型筛选无效')
    want_term, want_relation = args.get('term'), args.get('relation')
    if want_term is not None and not isinstance(want_term, str):
        raise ValueError('词条筛选无效')
    if want_relation is not None and not isinstance(want_relation, str):
        raise ValueError('别名筛选无效')
    limit = args.get('limit', 50)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('分页数量无效')
    offset = args.get('offset', 0)
    if type(offset) is not int or offset < 0:
        raise ValueError('分页位置无效')

    if want_term is not None:
        key = normalize(want_term)
        terms = [t for t in all_terms if t['norm'] == key or t['term'] == want_term]
    else:
        if status is None:
            wanted = {'candidate', 'confirmed'}
        elif status == 'all':
            wanted = {'candidate', 'confirmed', 'rejected'}
        else:
            wanted = {'candidate'} if status == 'pending' else {status}
        terms = [t for t in all_terms if t['status'] in wanted]
    category = args.get('category')
    if category is not None:
        if not isinstance(category, str):
            raise ValueError('类别筛选无效')
        terms = [t for t in terms if t['category'] == category]

    if want_relation is not None:
        relations = [r for r in all_relations if r['id'] == want_relation]
    else:
        if status is None:
            wanted = {'pending', 'confirmed'}
        elif status == 'all':
            wanted = {'pending', 'confirmed', 'rejected'}
        else:
            wanted = {'pending'} if status == 'candidate' else {status}
        relations = [r for r in all_relations if r['status'] in wanted]

    if kind == 'terms':
        relations = []
    elif kind == 'relations':
        terms = []
    counted_terms, counted_relations = len(terms), len(relations)
    if want_term is not None:
        page_terms = terms
    else:
        page_terms = terms[offset:offset + limit]
    if want_relation is not None:
        page_relations = relations
    else:
        page_relations = relations[offset:offset + limit]
    evidence = _evidence_for_norms(db, [t['norm'] for t in page_terms], allowed_paths, inside, rows)
    for term in page_terms:
        term['evidence'] = evidence.get(term['norm'], [])
    stats = _summary_stats(db, all_terms, all_relations)
    current = settings(db)
    return {
        'ok': True, 'settings': current, 'paused': not current['accumulate'], 'enhance': current['enhance'],
        'stats': stats, 'terms': page_terms, 'relations': page_relations,
        'scope': scope or {},
        'counts': {'terms_total': counted_terms, 'terms_returned': len(page_terms),
                   'relations_total': counted_relations, 'relations_returned': len(page_relations)},
        'more': bool(len(terms) > len(page_terms) or len(relations) > len(page_relations)),
        'sync': sync_result,
    }


def status(db):
    if not _has(db, 'personal_vocab_choices'):
        current = {'accumulate': True, 'enhance': True}
        return {'settings': current, 'paused': False, 'enhance': True,
                'stats': {'candidate_terms': 0, 'confirmed_terms': 0, 'rejected_terms': 0,
                          'pending_relations': 0, 'confirmed_relations': 0, 'rejected_relations': 0,
                          'deleted_terms': 0, 'deleted_relations': 0, 'sessions': 0, 'projects': 0,
                          'choices': 0, 'updated': None, 'last_error': ''}}
    result = manage(db, {'limit': 1})
    return {'settings': result['settings'], 'paused': result['paused'], 'enhance': result['enhance'],
            'stats': result['stats']}
