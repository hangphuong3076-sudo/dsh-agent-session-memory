"""One place that decides what a secret looks like. Tool calls pass through here before they are stored."""
from functools import lru_cache
import json
import re

MARK='‹已脱敏›'
LIMIT=160
A,I=re.A,re.A|re.I

# The last word of a name decides: ACCESS_TOKEN holds a secret, token_count and max_tokens do not.
NAMES=frozenset('password passwd passphrase passcode passkey pass pwd psw pswd secret token credential credentials jwt authorization'.split())
KEYS=frozenset('api access secret private account auth encryption signing master subscription app service admin storage shared webhook'.split())
MAYBE=frozenset('key sig signature sign auth cookie cookies'.split())
# Tokens of a language model or of a pager are no credentials.
COUNTED=frozenset('next page continuation cursor pad eos bos unk sep cls mask special stop end start image audio video first last cancellation cancel max min num per extra'.split())
FILTERS=frozenset('low high band all single two multi first second'.split())
JOINED=re.compile(r'(.*?)(password|passwd|passphrase|secret|token|pwd|(?:api|access|secret|private|account|auth)key'
                  r'|(?:db|user|smtp|ftp|mail|root|admin|my|store|key|sudo|login|proxy|mysql|redis)pass)')
HUMAN=re.compile(r'pass|pwd|psw|pswd|密码|口令',re.I)

# A reference to a secret, a placeholder or an expression is not the secret itself.
REFERENCE=re.compile(r'\$|\$[{(].*|\$env:.*|\$(?:[A-Z_][A-Z0-9_]*|[a-z_][A-Za-z_]*)(?:[.\[:].*)?|%(?:\w+%|[sdr]|\(.*)|!\w+!|\{.*\}|\[.*\]|<.*>|\(.*\)|[{(]["?].*|\\.*|:\w+|id=.*'
                     r'|x+|[\W_]+|@\S*[./\\]\S*|(?i:your|insert|enter|example|placeholder|replace|change)[\sA-Za-z_-]*',A|re.S)
PLAIN=frozenset('''none null nil undefined true false yes no on off ok string str int integer number float bool boolean object array any text bytes char varchar
    required optional empty missing invalid expired hidden unknown incorrect wrong changed reset default auto prompt stdin env enabled disabled valid correct
    bearer basic digest password passwd passphrase pass pwd secret token key apikey api_key api-key credential username user await async new this self not
    to for and or with is as in from when if via the a an flag option parameter argument'''.split())
PLACE=re.compile(r'(?:[a-z]:[\\/]|\\\\|\.{1,2}[\\/]|~[\\/]|/[\w.-]+/|[a-z][\w+.-]*://).*|/?[\w.@-]+(?:[\\/][\w.@ -]+)*'
                 r'\.(?:txt|json|ya?ml|env|pem|key|crt|cer|pub|p12|pfx|ini|cfg|conf|toml|py|js|ts|md|csv|log|sh|ps1|sqlite|db|xml|html?)',I|re.S)
ALGORITHM=re.compile(r'(?:sha[-_]?(?:1|2|3|224|256|384|512)|md[245]|aes(?:[-_]?(?:128|192|256))?|rsa(?:[-_]?\d{3,4})?|e?c?dsa|ecc|ed(?:25519|448)|x(?:25519|509)'
                     r'|base(?:16|32|58|62|64|85)|utf[-_]?(?:8|16|32)|hmac|pbkdf2?|argon2(?:id?|d)?|b?crypt|scrypt|3?des|rc4|sm[2349]|chacha20|blake[23][bs]?|jwt|oauth2?|tls|ssl'
                     r'|uuid[1-8]?|gpt|v\d{1,3})(?:[-_/.]\w{1,12})*',I)
CODE=re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|[a-z]+(?:[A-Z][a-z]+)+',A)
LABEL=re.compile(r"[A-Z][A-Za-z'’]*(?: [A-Za-z'’(),-]+)+[.?!:…]*")


def words(name):
    return [w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+',name)]


@lru_cache(4096)
def strength(name):
    """2: the value is a secret. 1: only when it looks generated. 0: an ordinary name."""
    if not name.isascii():return 2
    parts=words(name)
    while len(parts)>1 and (parts[-1].isdigit() or parts[-1] in ('value','string','plain') or parts[-3:]==['access','key','id']):parts.pop()
    if not parts:return 0
    last,before=parts[-1],parts[-2] if len(parts)>1 else ''
    if last=='key':return 2 if before in KEYS else 1
    if last=='pass' and before in FILTERS:return 0
    joined=JOINED.fullmatch(last)
    if last in NAMES or joined:
        return 0 if last.endswith('token') and (before in COUNTED or joined and joined[1] in COUNTED) else 2
    return 1 if last in MAYBE else 0


def generated(text,least=16):
    """Letters and digits without any word structure, as in issued keys. Hex stays: it names commits and checksums."""
    return any(len(run)<(3.6 if run.islower() or run.isupper() else 3.2)*len(re.findall('[A-Z]?[a-z]+|[A-Z]+|[0-9]+',run))
               and not re.search('[0-9a-f]{32}|[0-9A-F]{32}|^(?:0x)?(?:[0-9a-f]+|[0-9A-F]+)$',run)
               for run in re.findall('[A-Za-z0-9]{%d,}'%least,text))


def identifier(text,human):
    """A variable or setting that is named after a secret, such as db_password or token2. For a password, digits and single words count as the password."""
    return strength(text) and bool(re.fullmatch('[A-Za-z_-]+' if human else '[A-Za-z_-]+[0-9]?',text)) and (len(words(text))>1 or not human)


def mixed(text):
    return len(text)>3 and bool(re.search('[A-Za-z]',text) and re.search('[0-9]',text) or re.search(r'\w[!@#$%^&]+\w',text))


# How clearly the context says that the value is meant literally.
LITERAL,STRING,ASSIGNED,BARE=range(4)


def secret(value,name,kind,following=''):
    if not value or MARK in value or REFERENCE.fullmatch(value) or value.casefold() in PLAIN or PLACE.fullmatch(value) or value[0]=='/' and value[1:].isalnum() and not generated(value,12):
        return False
    human=bool(HUMAN.search(name))
    if kind in (ASSIGNED,BARE) and (name.isascii() and following[:1] in tuple('([{') or CODE.fullmatch(value) or identifier(value,human) or ALGORITHM.fullmatch(value) or len(value)<4):return False
    if strength(name)==1:return generated(value) or len(value)>15 and mixed(value) and 'sig' in name.casefold()
    if re.fullmatch(r'[\d.,:]+[A-Za-z%]{0,3}',value,A):
        return value.isdigit() and (human and len(value)>3 or kind==LITERAL and len(value)>5) and not re.match(r'\s*(?:位|个|字|次|天|bit|char)',following)
    if kind==LITERAL:return True
    if kind==STRING and (re.search('[\u3400-\u9fff]',value) or LABEL.fullmatch(value) or identifier(value,True)):return False
    if kind!=BARE:return len(value)>2 if human else mixed(value) or len(value)>7 and not (kind==ASSIGNED and re.fullmatch('[a-z]+(?:_[a-z]+)+',value))
    if name.casefold()=='pass':return False
    # A lower-case word is a password only when it stands alone. Otherwise it is part of a sentence.
    return mixed(value) or generated(value,12) or human and value.isalpha() and value.islower() and not re.match('[ \t]*[A-Za-z'+MARK[0]+']',following)


CLOSE={'“':'”','「':'」','『':'』'}
OPENING=re.compile(r'\\{0,3}["\'`]|[“「『]')
SCHEME=re.compile(r'(bearer|basic|token|apikey|api-key|negotiate|ntlm|(digest|hawk|aws4-hmac-sha256))[ \t]+(?=\S)',I)
WORD=re.compile(r'''(?:\\[^\n]|[^\s"'`;&|<>()\\，。；、！？（）「」“”])++''')
QUERY=re.compile(r'''[^\s"'`&#|<>(){}\[\]\\，。；、！？（）「」“”]++''')
VALUE=re.compile(r'''(?:(?![,;]["'\w.-]*\s*[:=])[^\s"'`&|<>(){}\[\]\x80-\U0010ffff])++''')
SPOKEN=re.compile(r'''[!#-&(-_a-~]++''')


def until(text,pos,stops):
    """End of the run that starts at pos and contains none of the characters in `stops`."""
    return re.compile('[^%s]*'%stops).match(text,pos).end()


def quoted(text,pos):
    """Bounds of the quoted text that opens at pos. An unclosed quote reaches to the end of the line."""
    opening=OPENING.match(text,pos)
    if not opening:return None
    close=CLOSE.get(opening[0],opening[0])
    body=r'(?:\\[^\n]|[^\\\n%s])*+'%close if len(close)==1 else r'(?:(?!%s)[^\n])*+'%re.escape(close)
    return opening.end(),re.compile(body).match(text,opening.end()).end()


def span(text,pos,name,kind,pattern=WORD):
    """Bounds of the secret that starts at pos, or None when the value there is not one."""
    inner=quoted(text,pos)
    start,end=inner or (pos,pos)
    if inner and kind!=LITERAL:
        # In expect("Password:") the quote after the colon closes a text instead of opening one.
        if text[start:start+1] in tuple(' \t,.;:)]}>\n') or start==len(text):return None
        kind=STRING
    scheme=SCHEME.match(text,start)
    if scheme and (not inner or scheme.end()<=end):start,kind=scheme.end(),LITERAL
    if scheme and scheme[2]:end=end if inner else until(text,start,'"\'\r\n')
    elif not inner:
        found=pattern.match(text,start)
        if not found:return None
        end=found.end()
        while end>start and (text[end-1] in ',.;:' or pattern is SPOKEN and text[end-1] in '()[]{}<>'):end-=1
        if pattern is WORD and re.search('[\u3400-\u9fff]',text[start:end]):return None
    return (start,end) if end>start and secret(text[start:end],name,kind,text[end:end+12]) else None


def rewrite(text,pattern,find,hidden=None):
    """Replace what `find` reports for each match. The search resumes behind it, so a rule never reads text twice."""
    parts=[];done=pos=0
    while match:=pattern.search(text,pos):
        pos=max(match.end(),pos+1)
        bounds=find(text,match)
        if bounds and bounds[0]<bounds[1] and MARK not in text[bounds[0]:bounds[1]]:
            if hidden is not None:
                hidden.add(text[bounds[0]:bounds[1]].casefold())
            parts+=(text[done:bounds[0]],MARK)
            done=bounds[1];pos=max(pos,done)
    return (''.join(parts)+text[done:] if parts else text),len(parts)//2


HINT=re.compile(r'pass|pwd|psw|pswd|secret|token|key|auth|credential|jwt|cookie|sig|bearer|IDENTIFIED|securestring|echo|printf|密码|口令|密钥|秘钥|令牌|私钥|授权码',I)
ASSIGN=re.compile(r'(?<![\w.-])(?=[\w.-])(?P<name>(?:(?:api|access|secret|private|auth|client|refresh|app) )?(?=[\w.-]{0,80}?(?:pass|pwd|psw|pswd|secret|token|key|auth|credential|jwt|cookie|sig))'
                  r'[\w.-]{1,80}+)(?P<close>\\{0,3}["\'`}\]]{0,2})(?P<gap>[ \t]{0,3})(?P<sep>:=|=>|={1,3}|[:：＝])(?P<space>[ \t]{0,3})',I)
VERB='(?:已|都|均|统一|现在|目前)?(?:是|为|用|设为|设成|设置为|改为|改成|更新为|重置为)'
SPEECH=re.compile(r'(?:(?<![\w.-])(?=[\w.-])(?P<name>(?:(?:api|access|secret|private|auth) )?[\w.-]{1,80}+)(?:[ \t]{0,3}'+VERB+r'|[ \t]{1,3}(?P<english>is|was)(?=[ \t]))'
                  r'|(?=[密口秘令私授])(?P<title>密码|口令|密钥|秘钥|令牌|私钥|授权码)(?:[（(][^（）()\n]{1,20}[）)])?(?P<verb>[ \t]{0,3}'+VERB+r'?[ \t]{0,3}[:：=＝]?))[ \t　]{0,3}(?=[!-~“「『])',I)
FLAG=re.compile(r'(?<![\w.!-])(?P<name>--?[A-Za-z][\w-]{1,60}+)[ \t]+(?=[^\s-])',A)
COOKIE=re.compile(r'(?<![\w-])(?:set-)?cookie\s{0,3}:\s{0,3}(?=[\w.-]{1,80}+=)([^"\'\r\n]*)',I)
BEARER=re.compile(r'(?<![\w-])bearer[ \t]+(?=\S)',I)
# Commands and calls that take the secret as their next argument.
LEAD=re.compile(r'''\bsetx\s+(?:/\w+\s+)*"?(?P<setx>[\w.-]{1,80}+)"?\s+(?=\S)
    |\bconfig(?:ure)?\s+(?:--?[\w-]++\s+)*(?:set\s+(?:--?[\w-]++\s+)*(?P<config>[\w./:@-]{1,120}+)|(?P<dotted>[\w-]+[.:][\w./:@-]{1,120}+))\s+(?=[^\s-])
    |\b(?:set|new)-item\s+(?:-path\s+)?env:\\?(?P<item>[\w.-]{1,80}+)\s+(?:-value\s+)?(?=\S)
    |\b(?:setenvironmentvariable|setenv|putenv|setdefault|setitem|setheader|setrequestheader|add_?header|header|append|set)\s*\(\s*(["'])(?P<call>[\w.-]{1,80}+)\5\s*,\s*(?=["'])
    |<(?P<tag>[a-z][\w.-]{0,60}+)>(?=[^<\s][^<\n]{0,300}</)
    |\b\w{0,20}auth\s*(?:=\s*\w{0,20})?\(\s*(["'])[^"'\n]{0,80}+\8\s*,\s*(?=["'])
    |\bconvertto-securestring\s+(?:-string\s+)?(?=["'\w])
    |\b(?:echo|printf|write-output)\s+(?:-n\s+)?(?=[^\s|][^|\n]{0,200}+\|\s*(?:sudo\s+(?:-\w+\s+)*-S|chpasswd|(?:docker|podman|gh|helm|az)\s[^|\n]{0,80}?--(?:password-stdin|with-token)))
    |\blogin\s+(?!and\b|or\b)[^\s:=]{1,80}+\s+password\s+(?=\S)
    |\b(?-i:IDENTIFIED\s+BY)\s+(?=["'])''',I|re.X)
# Programs whose short option or position carries a password.
PROGRAMS=(
    (r'mysql\w*|mariadb[\w-]*|mycli',r'(?<=\s)-p(?!ass|ort\b)(?=[^\s-])'),(r'sshpass',r'(?<=\s)-p(?!ass\b)\s*(?=\S)'),
    (r'docker|podman|nerdctl|helm|oras|skopeo|az',r'\blogin\b[^\n]*?\s-p[\s=]+(?=[^\s-])'),
    (r'mongo\w*|twine|cqlsh|beeline|psexec(?:64)?',r'(?<=\s)-p[\s=]+(?=[^\s-])'),
    (r'7za?|7zr|(?:un|win)?rar',r'(?<=\s)-h?p(?=[^\s-])'),(r'(?:un)?zip|sqlcmd|bcp|osql',r'(?<=\s)-P\s*(?=[^\s-])'),
    (r'redis-cli',r'(?<=\s)-a\s+(?=[^\s-])'),(r'plink|pscp|psftp|putty',r'(?<=\s)-pw\s+(?=[^\s-])'),(r'ldap\w+',r'(?<=\s)-w\s+(?=[^\s-])'),
    (r'curl',r'(?<=\s)(?:-[a-zA-Z]*[uU]\s*|--(?:proxy-)?user[\s=]+)(["\']?)[^\s:"\']*+:'),(r'openssl',r'\bpass:'),
    (r'net',r'\buse\s+(?:[^\s\\]\S*\s+)?\\\\\S+\s+(?=[^\s/])|\buser\s+[^\s/]\S*\s+(?=[^\s/*]\S*\s+/[A-Za-z]|[^\s/*]*\d\S*\s*$)'),
    (r'schtasks',r'(?i:\s/rp)\s+(?=[^\s/*])'),
    (r'htpasswd',r'(?<=\s)-\w*b\w*\s+(?:-\S+\s+)*[^\s-]\S*\s+\S+\s+'))
PROGRAM=re.compile(r'(?<![\w.-])(?=[a-z7])(?:%s)(?:\.exe|\.cmd)?["\']?(?=\s)'%'|'.join('(%s)'%name for name,_ in PROGRAMS),I)
OPTIONS=[re.compile(option,A) for _,option in PROGRAMS]
# cmd takes everything up to the next command as the value, blanks included.
CMD_SET=re.compile(r'(?:^|[&|(]|/c)[ \t"\']*set[ \t]+([\w.-]{1,80}+)=([^&|"\r\n]*)',I|re.M)
ADDRESS=re.compile(r'(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{1,30}+://[^\s/?#@:"\'<>]*+:(?!\d{1,5}(?:/|\s|$))([^\s"\'<>]{1,120}?)@(?=[\w.-]+(?::\d+)?(?:[/?#\s"\'`]|$)|\[)',I)
HOOK=re.compile(r'(?:hooks\.slack\.com/(?:services|workflows)/|/bot/v2/hook/|/webhook/send\?key=|discord(?:app)?\.com/api/webhooks/\d+/|api\.telegram\.org/bot)([\w:/-]{8,})',I)
PEM=re.compile(r'-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----(?:(?:(?!-----BEGIN)[\s\S])*?-----END [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----|(?:\\[rn]|\s|[A-Za-z0-9+/=]{16,})*+)')
SHAPE=re.compile(r'''(?<![A-Za-z0-9_-])(?:sk-[\w-]*?[A-Za-z0-9]{12}[\w-]*|[srp]k_(?:live|test)_\w{16,}|whsec_\w{16,}|gh[opusr]_\w{16,}|github_pat_\w{20,}|gl(?:pat|dt|rt|ptt|cbt|ft|soat)-[\w-]{16,}
    |(?:AKIA|ASIA|AROA|AIDA|AGPA|ANPA|ANVA|ABIA|ACCA)[A-Z0-9]{16}(?!\w)|LTAI\w{12,}|AKID\w{13,}|xox[abeoprs]-[\w-]{10,}|xapp-[\w-]{10,}|hf_[A-Za-z0-9]{16,}
    |AIza[\w-]{20,}|ya29\.[\w-]{20,}|GOCSPX-[\w-]{20,}|npm_\w{30,}|pypi-[\w-]{30,}|dckr_pat_[\w-]{20,}|SG\.[\w-]{16,}\.[\w-]{16,}|gsk_\w{20,}|xai-\w{20,}|tvly-[\w-]{16,}
    |r8_\w{20,}|nvapi-[\w-]{20,}|eyJ[\w-]{6,}\.[\w-]{6,}(?:\.[\w-]*){0,3})''',A|re.X)
RANDOM=re.compile(r'(?<![\w+/.\\-])[A-Za-z0-9+/_-]{32,}+={0,2}(?!\w|\.\w{1,5}\b)',A)
# The AWS secret has 40 base64 characters. Match the context before SHAPE hides the access ID.
AWS_SECRET=re.compile(r'(?<![\w-])(?:(?i:(?:aws[ _-]+)?secret[ _-]+access[ _-]+key)|(?:AKIA|ASIA)[A-Z0-9]{16})'
                      r'(?:\s*[,，:：=]\s*|\s+)([a-zA-Z0-9+/=]{40})(?![a-zA-Z0-9+/=])',A)


def assigned(text,m):
    name,sep,pos=m['name'],m['sep'],m.end()
    if not strength(name):return None
    before=text[m.start()-1:m.start()]
    tight=not m['gap'] and not m['space']
    if name.casefold().endswith('authorization') and not SCHEME.match(text,pos):
        # A scheme nobody listed: Authorization: Vendor-token abc123.
        scheme=re.compile(r'["\']?[\w-]{1,30}[ \t]+').match(text,pos)
        found=scheme and span(text,scheme.end(),name,BARE,VALUE)
        if found or scheme and MARK in text[scheme.end():scheme.end()+len(MARK)+4]:return found
    if name[0]=='-' or before=='/' and sep==':' and tight:return span(text,pos,name,LITERAL)
    if before in ('?','&'):return span(text,pos,name,LITERAL,QUERY)
    if before in ('"',"'",'`') and not m['close']:
        # The quotes enclose the whole pair: "X-Api-Key: value", "DB_PASSWORD=two words".
        end=until(text,pos,'\n'+before)
        if sep=='=':return (pos,end) if end>pos and secret(text[pos:end],name,LITERAL) else None
        found=VALUE.match(text,pos)
        if found and found.end()==end:return span(text,pos,name,LITERAL,VALUE)
    if re.search(r'\$\{?env:$',text[max(0,m.start()-6):m.start()],I) or name.isupper() and sep=='=' and tight:return span(text,pos,name,LITERAL)
    if sep[:2]=='==':
        found=quoted(text,pos)
        return found if found and found[1]>found[0] and secret(text[found[0]:found[1]],name,BARE) else None
    found=span(text,pos,name,ASSIGNED if sep=='=' and tight else BARE,VALUE)
    # 'password': callback — an unquoted word behind a quoted name is code.
    return found if found and (not re.search('["\']',m['close']) or found[0]>pos or not text[found[0]:found[1]].isalpha()) else None


def spoken(text,m):
    name=m['name'] or m['title']
    if strength(name)<2:return None
    found=span(text,m.end(),name,BARE,SPOKEN)
    # Without a verb or a colon only an unmistakable password counts: 密码 Abc@1234.
    sure=not m['english'] if m['name'] else m['verb'].strip()
    return found if found and (sure or found[1]-found[0]>5 and mixed(text[found[0]:found[1]])) else None


def argument(text,m):
    name=next((m[k] for k in ('setx','config','dotted','item','call','tag') if m[k]),'password')
    if strength(name)<2:return None
    if not m['tag']:return span(text,m.end(),name,LITERAL)
    end=until(text,m.end(),'<\n')
    return (m.end(),end) if secret(text[m.end():end],name,STRING) else None


def option(text,m,seen):
    line=text.find('\n',m.end(),m.end()+400)
    line=line if line>0 else m.end()+400
    # A page full of program names must not be searched again for each of them.
    found=OPTIONS[m.lastindex-1].search(text,max(m.end()-1,seen.get(m.lastindex,0)-40),line)
    if not found:
        seen[m.lastindex]=line
        return None
    if found.lastindex and found[1]:bounds=found.end(),until(text,found.end(),'\n'+found[1])
    else:bounds=span(text,found.end(),'password',LITERAL)
    return bounds if bounds and bounds[1]-bounds[0]>2 and secret(text[bounds[0]:bounds[1]],'password',LITERAL) else None


def bearer(text,m):
    found=VALUE.match(text,m.end())
    return (found.start(),found.end()) if found and secret(found[0],'token',BARE,text[found.end():found.end()+12]) else None


def issued(text,m):
    value=m[0]
    # A path, an embedded image or a checksum such as sha512-… may be long and irregular without being a secret.
    if value[0]=='/' or re.match(r'sha\d+-',value) or text[max(0,m.start()-8):m.start()]==';base64,' or any(len(part)>2 and part.isalpha() and part.islower() for part in value.split('/')):
        return None
    return m.span() if generated(value) else None


def mask(text,hidden=None):
    """Replace every secret in the text and count them. Everything else stays byte for byte."""
    if not isinstance(text,str) or not text:return text,0
    count=0
    def run(pattern,find):
        nonlocal text,count
        text,n=rewrite(text,pattern,find,hidden)
        count+=n
    if '-----BEGIN' in text:run(PEM,lambda t,m:m.span())
    if 'AKIA' in text or 'ASIA' in text or 'secret' in text.lower():
        run(AWS_SECRET,lambda t,m:m.span(1))
    seen={}
    run(PROGRAM,lambda t,m:option(t,m,seen))
    if HINT.search(text):
        run(LEAD,argument)
        run(COOKIE,lambda t,m:m.span(1))
        run(FLAG,lambda t,m:span(t,m.end(),m['name'],LITERAL) if strength(m['name'])==2 else None)
        run(CMD_SET,lambda t,m:m.span(2) if m[2] and strength(m[1])==2 and secret(m[2],m[1],LITERAL) else None)
        run(ASSIGN,assigned)
        run(SPEECH,spoken)
        run(BEARER,bearer)
    if '://' in text or '/webhook/' in text:
        run(ADDRESS,lambda t,m:m.span(1) if m[1] and secret(m[1],'password',LITERAL) else None)
        run(HOOK,lambda t,m:m.span(1))
    run(SHAPE,lambda t,m:m.span() if m[0][:3]!='sk-' or re.search('[0-9A-Z]',m[0][3:]) else None)
    run(RANDOM,issued)
    return text,count


def outbound(value):
    """Sanitize strings before serialization. Numeric character offsets and JSON shapes stay intact."""
    # Matching words and a CLI query can repeat a credential without its identifying label.
    # Keep the set local to this one result. Never cache source text across users or calls.
    hidden = set() if isinstance(value, dict) and 'candidates' in value else None
    def clean(part):
        if isinstance(part, str):
            return mask(part, hidden)[0]
        if isinstance(part, dict):
            return {key: clean(item) for key, item in part.items()}
        if isinstance(part, (tuple, list)):
            return [clean(item) for item in part]
        return part

    result = clean(value)
    if hidden:
        def term(text):
            word = text.casefold()
            return MARK if word in hidden or len(word) >= 7 and any(word in token for token in hidden) else text
        if 'query' in result:
            result['query'] = term(result['query'])
        for entry in result['candidates']:
            for item in (entry, *entry.get('others', [])):
                if 'matched' in item:
                    item['matched'] = [term(word) for word in item['matched']]
    return result


COMMENT=re.compile(r'\s*(?:$|#|//|::|rem\b)',I)
SETUP=re.compile(r'''\s*(?:@?echo\s+off|set\s+[-+]\w|\$\w*Preference\s*=|chcp\b|(?:cd|pushd|set-location)\s+(?:"[^"]*"|'[^']*'|[^\s;&|]+)\s*$
    |(?:export\s+|set\s+)?[a-z_]\w*=(?:"[^"]*"|'[^']*'|[^\s"']*)\s*$|\$env:\w+\s*=[^;]*$)''',I|re.X)
PIECE=re.compile(r'''(?:"(?:\\.|[^"\\])*+"?|'[^']*+'?|\\.|[^\s"'\\])++''',re.S)
SPEAKS=re.compile(r'python[\d.]*|pythonw|py|node|deno|bun|ruby|perl|php|rscript|osascript|lua')
INLINE=frozenset('-c -e -p -r -ne -pe -lne --eval --print'.split())
SENDS=frozenset('curl wget http https xh invoke-restmethod invoke-webrequest irm iwr'.split())
BODY=re.compile(r'(-d|-F|--data(?:-\w+)?|--json|--form(?:-string)?|--post-data|--body(?:-\w+)?|-Body)(=|$|(?=["\'{]))(.*)',A|re.S)


def readable(line):
    """Program, subcommand, files and flags. Inline code and request bodies can hide a secret that has no shape."""
    kept=[''];program='';fresh=True;code=body=False
    for word in PIECE.findall(line):
        bare=word.strip('"\'')
        if fresh and not re.match(r'\w+=',word) and bare not in ('sudo','env','time','exec','nohup','&'):
            program=re.split(r'[\\/]',bare)[-1].casefold().removesuffix('.exe')
            fresh,code=False,bool(SPEAKS.fullmatch(program))
        elif code is None:code,word=False,'…'
        elif body and not re.fullmatch(r'(?:[\w.-]+=)?@[^\s;]+',bare):word='…'
        elif code and word in INLINE and (word=='-c' or not program.startswith('py')):code=None
        elif code:code=word[0]=='-' and word!='-m' or kept[-1] in ('-X','-W')
        body=False
        sent=BODY.fullmatch(word) if program in SENDS else None
        if sent:
            body=not sent[3] and sent[2]!='='
            if sent[3]:word=sent[1]+sent[2]+'…'
        kept.append(word)
        fresh=word in ('|','||','&&',';','&') or word[-1]==';'
    return ' '.join(kept[1:])


def fit(text,more=False):
    """At most LIMIT characters. A cut never leaves half a mark behind."""
    if len(text)+2*more>LIMIT:
        text,more=text[:LIMIT-2],True
        if text.rfind(MARK[0])>text.rfind(MARK[-1]):text=text[:text.rfind(MARK[0])]
    return text.rstrip()+' …' if more else text


SHELL=re.compile(r'(?:.*[\\/])?(?:(?:ba|z|da|k)?sh|cmd|powershell|pwsh)(?:\.exe)?',I|re.S)
RUNS=re.compile(r'-\w*c|/c|-command',I)
WRAPPED=re.compile(r'\s*(\S+)\s+(?:-\w+\s+)*?(-\w*c|/c|-command)\s+(["\'])(.*)\3\s*',I|re.S)


def command(text):
    if len(text)>20000:text=text[:20000].rsplit(None,1)[0]
    # A wrapper such as bash -lc says nothing. The script it runs does.
    wrapped=WRAPPED.fullmatch(text)
    if wrapped and SHELL.fullmatch(wrapped[1]) and wrapped[3] not in wrapped[4].replace('\\'+wrapped[3],''):text=wrapped[4]
    text=re.sub(r'(?:\\|`|\^)[ \t]*\r?\n[ \t]*',' ',text)
    files=re.findall(r'^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$',text,re.M)
    if files:return fit(mask(files[0])[0],len(files)>1)
    lines=[line for line in text.splitlines() if not COMMENT.match(line)]
    if not lines:return ''
    line=next((line for line in lines if not SETUP.match(line)),lines[0])
    short=mask(fit(readable(mask(line)[0]),len(lines)>1))[0]
    return short if len(short)<=LIMIT else fit(short)


def summarize(tool,args,join_command=False):
    """Short target of a tool call: a path, or the program with its harmless arguments."""
    if isinstance(args,str):
        try:args=json.loads(args)
        except (ValueError,RecursionError):pass
    if isinstance(args,str) or isinstance(args,list) and join_command:args={'command':args}
    if not isinstance(args,dict):return ''
    for key in ('path','file_path','filePath'):
        if isinstance(args.get(key),str):
            path=mask(re.sub(r'\s*[\r\n\t]+\s*',' ',args[key]).strip())[0]
            return path if len(path)<=LIMIT else path[:60]+'…'+path[61-LIMIT:]
    value=args.get('command')
    if isinstance(value,list) and join_command:
        parts=[str(part) for part in value]
        if len(parts)>2 and SHELL.fullmatch(parts[0]) and RUNS.fullmatch(parts[-2]):value=parts[-1]
        else:value=' '.join('"%s"'%part if not part or re.search(r'\s',part) else part for part in parts)
    return command(value) if isinstance(value,str) else ''
