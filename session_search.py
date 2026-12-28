"""Search the existing message FTS and keep one result per session."""
from collections import Counter, defaultdict, namedtuple
from contextlib import closing
from difflib import get_close_matches
from math import log1p
from pathlib import Path
import json
import re
import sqlite3
import unicodedata
import lexicon
import minilm
import personal_vocab

HAN = r'[\u3400-\u9fff]'
DECIDES = re.compile(r'导出|输出|保存|提交|交付|投稿|生成|转成|转为|改成|改为|换成|只要|需要|必须|不要|取消|格式|交(?!互|叉|通|换|流|易|集)'
                     r'|\b(?:export|save|deliver|submit|convert|only|must|format)\b',re.I)
SCOPE = ('exclude','frameworks','groups','cwd','sessions','since','until')
# groups: concepts a result should cover. loose: character pairs that only add weight. topics: what the question leaves
# open as (slot, label, concepts that a value of the topic can stand for). special: concept -> (index words, strength of a
# spelling that was not typed) where the lexicon has to confirm a hit. unknown: names that may match in part.
# find: concept or label -> its places in a text.
Query = namedtuple('Query','groups loose topics special unknown literal find scoped', defaults=(None,))
Found = namedtuple('Found','scores evidence matched covered worth asked title_scores title_terms weights '
                  'original alias', defaults=(None, None))
_ALIAS_CACHE = None


def load_aliases():
    global _ALIAS_CACHE
    path = minilm.store() / 'aliases.json'
    try:
        stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        _ALIAS_CACHE = (str(path), None, (), {}, ())
        return (), {}, ()
    except OSError as exc:
        raise ValueError(f'无法读取个人词表文件：{path}（{exc}）') from exc
    if _ALIAS_CACHE and _ALIAS_CACHE[:2] == (str(path), stamp):
        return _ALIAS_CACHE[2:]
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(payload, dict):
            raise TypeError('顶层必须是对象')
        groups = payload.get('groups', [])
        one_way = payload.get('one_way', {})
        stopwords = payload.get('stopwords', [])
        if not isinstance(groups, list) or any(not isinstance(group, list) or
                any(not isinstance(word, str) for word in group) for group in groups):
            raise TypeError('groups 必须是字符串数组组成的数组')
        if not isinstance(one_way, dict) or any(not isinstance(key, str) or
                not isinstance(words, list) or any(not isinstance(word, str) for word in words)
                for key, words in one_way.items()):
            raise TypeError('one_way 必须是字符串键到字符串数组的对象')
        if not isinstance(stopwords, list) or any(not isinstance(word, str) for word in stopwords):
            raise TypeError('stopwords 必须是字符串数组')
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f'个人词表格式无效：{path}（{exc}）') from exc
    _ALIAS_CACHE = (str(path), stamp, groups, one_way, stopwords)
    return groups, one_way, stopwords


def personal_words():
    alias_groups, one_way, _ = load_aliases()
    words = {}
    for group in alias_groups:
        for word in group:
            words.setdefault(word, []).extend(group)
    for word, more in one_way.items():
        words.setdefault(word, []).extend(more)
    return {word:tuple(dict.fromkeys(more)) for word,more in words.items()}


def personal_aliases(db, rows, since=None, until=None, enabled=None):
    """Confirmed personal aliases usable inside the already filtered scope rows."""
    if not rows:
        return {}
    return personal_vocab.search_aliases(db, rows, manual=load_aliases(), since=since, until=until, enabled=enabled)


def split_query(db, query, rows=None, personal_aliases=None):
    groups = {}
    loose = {}
    dictionary = Path(__file__).with_name('dictionary.sqlite')
    aliases = personal_words()
    aliases_personal = personal_aliases or {}
    with closing(sqlite3.connect(dictionary.as_uri()+'?mode=ro&immutable=1',uri=True)) as lex:
        def expand(word):
            if word in aliases:
                return aliases[word]
            if word in aliases_personal:
                return aliases_personal[word]['targets']
            return [r[0] for r in lex.execute('SELECT translation FROM lex WHERE term=? ORDER BY length(translation),translation LIMIT 8',(word,))]

        def ignored(word):
            return word in lexicon.QUESTION_WORDS and word not in aliases and word not in aliases_personal

        def present(word):
            hits=db.execute('SELECT m.path FROM idx JOIN messages m ON m.id=idx.rowid WHERE idx MATCH ?',('"'+word+'"',))
            return any(rows is None or path in rows for (path,) in hits)

        def unknown(run,follow=''):
            # A name that the dictionary does not know counts as one concept, a part of it as a partial match. A pair with
            # a particle, or one that reaches into the next word, may be no word at all: it is never required.
            for part in re.findall('[^'+''.join(lexicon.PARTICLES)+']{2,}',run):groups.setdefault(part,(part,))
            for pair in (run[i:i+2] for i in range(len(run)-1)):
                if lexicon.PARTICLES.intersection(pair) and not lexicon.SEPARATORS.intersection(pair):loose.setdefault(pair,(pair,))
            if run and follow and run[-1] not in lexicon.PARTICLES:
                loose.setdefault(run[-1]+follow,(run[-1]+follow,))

        text = unicodedata.normalize('NFKC',query).casefold()
        words = re.findall(HAN+'+|[a-z0-9_]+',text)
        if len(text)==1 and words:
            groups[text]=(text,)
        while words and len(groups)<24:
            word = words.pop(0)
            if re.fullmatch(HAN+'+',word):
                run,pos='',0
                while pos<len(word) and len(groups)<24:
                    for size in range(min(8,len(word)-pos),1,-1):
                        key = word[pos:pos+size]
                        translations = expand(key)
                        if translations or ignored(key):
                            break
                    else:
                        run+=word[pos]
                        pos+=1
                        continue
                    pos+=size
                    if ignored(key):
                        unknown(run)
                    else:
                        unknown(run,key[0])
                        groups.setdefault(key,tuple(dict.fromkeys([key,*translations])))
                    run=''
                unknown(run)
            elif not ignored(word):
                for size in range(min(2,len(words)),0,-1):
                    phrase=' '.join([word,*words[:size]])
                    if expand(phrase):
                        word=phrase
                        del words[:size]
                        break
                translated=expand(word)
                if not translated and len(word)>=4 and word.isalpha() and not present(word):
                    db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS temp.search_vocab USING fts5vocab(main,idx,row)')
                    prefix=word[:2]
                    vocab=[r[0] for r in db.execute('SELECT term FROM search_vocab WHERE term>=? AND term<? AND length(term) BETWEEN ? AND ? ORDER BY doc DESC,term LIMIT 1000',(prefix,prefix+'{',len(word)-2,len(word)+2))]
                    # The vocabulary covers every project. Correct to a word that the allowed sessions contain.
                    for corrected in get_close_matches(word,[*aliases,*vocab],n=5,cutoff=.78):
                        if corrected in aliases or present(corrected):
                            translated=[corrected,*expand(corrected)]
                            break
                groups.setdefault(word,tuple(dict.fromkeys([word,*translated])))
    # In conversational Chinese, an untranslated pair can straddle two words.
    known={k for k,v in groups.items() if len(v)>1 or k.isascii()}
    if len(groups)>6 and len(known)>=3:
        for key in [k for k in groups if k not in known and len(k)==2]:loose[key]=groups.pop(key)
    return groups,loose


def as_typed(query):
    # Nothing but question words: the user is looking for exactly these.
    return {word:(word,) for word in re.findall(HAN+'+|[a-z0-9_]+',unicodedata.normalize('NFKC',query).casefold())}


def concepts(db, query, tokenize):
    return split_query(db,query)[0] or as_typed(query)


def analyse(db,query,rows=None,uncertain=False,personal_aliases=None):
    aliases_personal = personal_aliases or {}
    def places(variants,scoped=None):
        default=word_pattern(variants)
        grouped={}
        if scoped:
            all_groups=set()
            for entry in scoped.values():all_groups.update(entry['groups'])
            for group in all_groups:
                allowed=[word for word in variants
                         if word.casefold() not in scoped or group in scoped[word.casefold()]['groups']]
                if len(allowed)!=len(variants):grouped[group]=word_pattern(allowed)
        def find(text,group=None):
            pattern=grouped.get(group,default) if group is not None else default
            return [m.span() for m in pattern.finditer(text)]
        return find
    def scoped_of(key,variants):
        info=aliases_personal.get(key)
        if not info:return None
        scopes={}
        for word in variants[1:]:
            entry=info['scope'].get(word)
            if entry:scopes[word.casefold()]=entry
        return scopes or None
    # The full-text index drops punctuation. Verify the original span of a
    # measurement or file name before ranking and use it for highlighting too.
    decimal = re.fullmatch(r'[+-]?[0-9]+\.[0-9]+', query)
    if decimal or re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.[a-zA-Z][a-zA-Z0-9]{0,9}', query):
        left, right = (r'(?<![0-9.])', r'(?![0-9]|\.[0-9])') if decimal else (
            r'(?<![a-z0-9_-])', r'(?![a-z0-9_-]|\.[a-z0-9])')
        pattern = re.compile(left + re.escape(query) + right, re.I)
        def exact(body, group=None):
            return [match.span() for match in pattern.finditer(body)]
        return Query({query:(query,)},{},[],{},(),query,{query:exact})
    # Numbered task names and mixed-script identifiers are matched whole; splitting their halves mixes sessions.
    if re.fullmatch(HAN+r'+[0-9]+',query) or re.fullmatch(r'[A-Za-z0-9_-]+'+HAN+r'+',query):
        return Query({query:(query,)},{},[],{},(),query,{query:places((query,))})
    groups,loose=split_query(db,query,rows,personal_aliases)
    text=unicodedata.normalize('NFKC',query).casefold()
    personal=personal_words()
    personal_keys=set(personal) | set(aliases_personal)
    topics,special,find=[],{},{}
    def parts_of(spans):
        return [key for key in groups if any(a<m.end() and m.start()<b for m in re.finditer(re.escape(key),text) for a,b in spans)]
    def replace(old,keys,exact=()):
        kept={k:(k,) if k in exact else v for k,v in groups.items() if k in keys or k not in old}
        groups.clear()
        groups.update(kept)
        for key in keys:groups.setdefault(key,(key,))
    opened=lexicon.open_topics(text)
    for v in lexicon.values_in(text):
        # The same value in another spelling is the same answer: tif and TIFF, 断网 and 离线.
        words,typed,inside=lexicon.spellings(v.slot,v.value),text[v.start:v.end],parts_of([(v.start,v.end)])
        if len(words)>1 and v.slot not in opened and not personal_keys & {typed,*inside}:
            replace(inside,[typed],[typed])
            special[typed]=(words,.8)
            find[typed]=lambda text,group=None,v=v:[(w.start,w.end) for w in lexicon.values_in(text,(v.slot,)) if w.value==v.value]
    for slot,spans in opened.items():
        inside=parts_of(spans)
        # 'Which type of file' asks one thing. Its everyday parts would let any message about files pass as an answer.
        keys=[key for key in inside if key in personal_keys or key not in lexicon.EVERYDAY and (text.find(key),text.find(key)+len(key)) not in spans]
        if not keys:
            start,end=spans[0]
            keys=[next((key for key in inside if (text.find(key),text.find(key)+len(key)) in spans),text[start:end])]
            # A lone keyword is looked up as it is, also inside longer words such as 格式化.
            if keys[0]!=text.strip():
                special[keys[0]]=(lexicon.names(slot),.5)
                find[keys[0]]=lambda text,group=None,slot=slot:[(a,b) for _,a,b in lexicon.asks_in(text,(slot,))]
        # The dictionary would turn 联网 into 'network', and any neural network into an answer.
        replace(inside,keys,[key for key in keys if key not in personal_keys and key!=text.strip()])
        if slot=='format':
            # 'In which format do we export it' is answered by 'SVG only' as well.
            for key in [k for k in groups if k not in keys and DECIDES.fullmatch(k)]:loose[key]=groups.pop(key)
        label=lexicon.TOPICS[slot]['label']
        topics.append((slot,label,keys))
        find[label]=lambda text,group=None,slot=slot:[(v.start,v.end) for v in lexicon.values_in(text,(slot,))]
    if uncertain or not groups:groups,loose=loose or as_typed(query),{}
    unknown={key for key,variants in groups.items() if variants==(key,) and key not in special and re.fullmatch(HAN+'{3,}',key)}
    scoped_map={}
    for key,variants in groups.items():
        parts=[key[a:b] for a in range(len(key)-1) for b in range(a+2,len(key)+1)] if key in unknown else variants
        scoped=scoped_of(key,variants)
        if scoped:scoped_map[key]=scoped
        find.setdefault(key,places(parts,scoped))
    return Query(groups,loose,topics,special,unknown,'',find,scoped_map)


def endings(word):
    # A prefix search would turn the translation 'form' into 'formation' and 'formula'.
    if len(word)<3 or not word.isalpha():return (word,)
    more=(word+'d',word[:-1]+'ing') if word[-1]=='e' else (word[:-1]+'ies',word[:-1]+'ied') if word[-1]=='y' else ()
    if re.search('[aeiou][bdgklmnprt]$',word):more=(word+word[-1]+'ed',word+word[-1]+'ing')
    return (word,word+'s',word+'es',word+'ed',word+'ing',*more)


def fts_expression(variants,tokenize,typed=True):
    atoms=[]
    for n,v in enumerate(variants):
        parts=tokenize(v)
        if (n or not typed) and len(parts)==1 and v.isascii():
            atoms.extend('"'+form+'"' for form in endings(parts[0]))
        elif parts:
            prefix=len(parts)==1 and v.isascii() and len(v)>=4
            atoms.append('"'+ ' '.join(parts)+'"' + ('*' if prefix else ''))
    return ' OR '.join(dict.fromkeys(atoms))


def word_pattern(variants):
    """Where a concept occurs in the original text: the typed word first, then its translations and aliases."""
    patterns=[]
    for n,word in sorted(enumerate(variants),key=lambda v:(-len(v[1]),v[1])):
        if word.isascii():
            parts=re.findall(r'[a-z0-9]+',word,re.I)
            if not parts:continue
            pattern=r'[\W_]+'.join(map(re.escape,parts))
            tail=r'(?![a-z0-9])'
            if len(parts)==1 and n:
                pattern='(?:'+'|'.join(sorted(endings(parts[0]),key=len,reverse=True))+')'
            elif len(parts)==1 and len(word)>=4:
                tail=r'[a-z0-9]*'
            patterns.append(r'(?<![a-z0-9])'+pattern+tail)
        else:
            patterns.append(re.escape(word)+(r'(?![0-9])' if word[-1].isdigit() else ''))
    return re.compile('|'.join(patterns) or '(?!)',re.I)


def marks(body,wanted,group=None):
    """Matches in reading order as (start, end, concept). Where they overlap, the first and longest one counts."""
    result=[]
    for mark in sorted(((*span,key) for key,find in wanted.find.items() for span in find(body,group)),key=lambda m:(m[0],-m[1])):
        if not result or mark[0]>=result[-1][1]:result.append(mark)
    return result


def locations(db,sid,query,offset,tokenize):
    if type(offset) is not int or offset<0 or not query.strip():
        raise ValueError('请输入关键词和有效的分页位置')
    source=db.execute('SELECT path,title,cwd FROM catalog_v5 WHERE sid=? ORDER BY updated DESC,path',(sid,)).fetchone()
    if not source:raise ValueError('该会话已移出索引，请重新搜索')
    allowed=scope_rows(db,{'sessions':[sid]})
    row=allowed.get(source['path'])
    if not row:raise ValueError('该会话已移出索引，请重新搜索')
    rows=db.execute("SELECT ref,role,body,occurred FROM messages WHERE path=? AND role IN ('assistant','user','document') ORDER BY id",(source['path'],)).fetchall()
    pa=personal_aliases(db,allowed)
    hits=[]
    total=0
    def collect(body,**where):
        nonlocal total
        previous,line=0,1
        for start,end,_ in marks(body,wanted,row['group']):
            line+=body.count('\n',previous,start)
            previous=start
            if offset<=total<offset+12:
                hits.append(dict(**where,line=line,offset=start,quote=body[start:end],before=body[max(0,start-45):start],after=body[end:end+65]))
            total+=1
    for uncertain in (False,True):
        wanted=analyse(db,query.strip(),allowed,uncertain,personal_aliases=pa)
        for number,message in enumerate(rows,1):
            collect(message['body'],field='message',number=number,role=message['role'],time=message['occurred'] or None,reference=message['ref'])
        for field in ('title','cwd'):
            collect(source[field] or '',field=field,time=None,reference='')
        if total or not wanted.loose or wanted.topics:break
    return dict(hits=hits,total=total)


def checked_scope(scope):
    if scope is None:return {}
    if not isinstance(scope,dict):raise ValueError('检索范围格式无效')
    extra=[str(key) for key in scope if key not in SCOPE]
    if extra:raise ValueError('检索范围包含不支持的条件：'+'、'.join(sorted(extra)))
    for key in SCOPE[:5]:
        if key in scope and (not isinstance(scope[key],(list,tuple,set,frozenset)) or any(not isinstance(v,str) for v in scope[key])):
            raise ValueError(f'检索范围 {key} 必须是文字列表')
    since,until=scope.get('since'),scope.get('until')
    if any(t is not None and type(t) is not int for t in (since,until)):
        raise ValueError('检索范围的起止时间必须是毫秒整数')
    if since is not None and until is not None and since>until:
        raise ValueError('检索范围的开始时间晚于结束时间')
    return scope


def time_check(scope):
    """Test for message times, None without a time limit. An unknown time lies in no period."""
    since,until=scope.get('since'),scope.get('until')
    if since is None and until is None:return None
    return lambda t:bool(t) and (since is None or t>=since) and (until is None or t<=until)


def scope_rows(db,scope=None):
    """Sessions a search may see as {path: row}. Every lane takes its documents from here before it ranks anything."""
    from index_store import group_id, source_enabled
    scope=checked_scope(scope)
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name IN ('project_roots','source_policy')")}
    exclude,frameworks,groups,folders,sessions=(None if scope.get(key) is None else set(scope[key]) for key in SCOPE[:5])
    # A folder has one id however it is spelled, so its repository root is looked up by that id too.
    roots={group_id(None,cwd,'',None):root for cwd,root in db.execute('SELECT cwd,root FROM project_roots')} if 'project_roots' in tables else {}
    def folder_of(cwd):
        root=roots.get(group_id(None,cwd,'',None)) or None
        return root,group_id(None,cwd,'',root)
    if folders is not None:folders={folder_of(cwd)[1] for cwd in folders if cwd.strip()}
    enabled,known,rows={},{},{}
    for path,sid,cwd,title,updated,framework,label in db.execute("""SELECT s.path,s.sid,s.cwd,s.title,s.updated,s.framework,c.label
            FROM catalog_v5 s LEFT JOIN categories c ON c.framework=s.framework AND c.project_key=s.project_key"""):
        if framework not in enabled:
            enabled[framework]='source_policy' not in tables or source_enabled(db,framework)
        if (not enabled[framework] or exclude and sid in exclude or frameworks is not None and framework not in frameworks
                or sessions is not None and sid not in sessions):continue
        if cwd not in known:known[cwd]=folder_of(cwd) if cwd else (None,None)
        root,folder=known[cwd]
        if folders is not None and folder not in folders:continue
        group=folder if folder and label is None else group_id(label,cwd,sid,root)
        if groups is not None and group not in groups:continue
        rows[path]=dict(path=path,sid=sid,cwd=cwd,title=title,updated=updated,framework=framework,label=label,root=root,group=group)
    inside=time_check(scope)
    if inside and rows:
        bounds=(max(1,scope.get('since') or 1),scope.get('until') or 2**62)
        dated={r[0] for r in db.execute("SELECT DISTINCT path FROM messages WHERE occurred BETWEEN ? AND ? AND role!='metadata'",bounds)}
        for path in [p for p in rows if p not in dated]:
            if not inside(rows[path]['updated']) or not db.execute("""SELECT 1 FROM messages WHERE path=? AND role!='metadata'
                    AND (occurred IS NULL OR occurred=0) LIMIT 1""",(path,)).fetchone():del rows[path]
    return rows


def allowed_hits(db,expression,rows,inside,literal='',verify=None):
    """Full-text hits in the allowed sessions and period as (id, path, role)."""
    fields=('m.occurred' if inside else 'NULL')+(',m.body' if verify else ',NULL')
    sql='SELECT m.id,m.path,m.role,'+fields+' FROM idx JOIN messages m ON m.id=idx.rowid WHERE idx MATCH ?'
    args=[expression]
    if literal:
        sql+=' AND (m.body GLOB ? OR m.body GLOB ?)'
        args.extend(('*'+literal+'[^0-9]*','*'+literal))
    for mid,path,role,occurred,body in db.execute(sql,args) if expression else ():
        if path in rows and (not inside or inside(occurred or rows[path]['updated'])) and (not verify or verify(body)):
            yield mid,path,role


def checked_hits(db,words,rows,inside,tokenize,strength):
    """Hits of index words that only hint at a match: {path: [(id, role, strength)]}.

    strength(text) decides. Each session is read from its latest message back, the user first, until one is clear."""
    atoms=('"'+' '.join(tokenize(word.rstrip('*')))+'"'+'*'*word.endswith('*') for word in words)
    reading=('user','assistant','document')
    waiting,hits=defaultdict(list),{}
    for mid,path,role in allowed_hits(db,' OR '.join(atoms),rows,inside):
        if role in reading:waiting[path].append((reading.index(role),-mid))
        elif value:=strength((rows[path]['title'] or '')[:120],path):hits[path]=[(mid,role,value)]
    for queue in waiting.values():queue.sort()
    for start in range(0,32,4):
        batch={-mid:(path,reading[n]) for path,queue in waiting.items() for n,mid in queue[start:start+4]}
        if not batch:break
        for mid,body in db.execute('SELECT m.id,substr(m.body,1,20000) FROM json_each(?) j CROSS JOIN messages m ON m.id=j.value',(json.dumps(list(batch)),)):
            path,role=batch[mid]
            if value:=strength(body,path):
                hits.setdefault(path,[]).append((mid,role,value))
                if value>=1 or start:waiting.pop(path,None)
    return hits


def phrase_hits(db,query,wanted,rows,inside,tokenize):
    """Messages that contain the whole query: {path: [(id, role)]}. The last word may still be incomplete. Two words are no
    phrase, and a question wants its answer."""
    words=tokenize(query)
    found=defaultdict(list)
    if len(words)>2 and not wanted.topics and not wanted.literal:
        for mid,path,role in allowed_hits(db,'"'+' '.join(words)+'" *',rows,inside):
            if role!='metadata':found[path].append((mid,role))
    return found


def part_hits(db,key,rows,inside,tokenize):
    """Hits of a name the dictionary does not know, by the share of its character pairs, and the longest part per session."""
    pairs=defaultdict(set)
    for i in range(len(key)-1):
        for hit in allowed_hits(db,fts_expression((key[i:i+2],),tokenize),rows,inside):pairs[hit].add(i)
    docs,pieces=defaultdict(list),defaultdict(str)
    for (mid,path,role),found in pairs.items():
        docs[path].append((mid,role,round(len(found)/(len(key)-1),4)))
        piece=''
        for i in range(len(key)-1):
            piece=(piece or key[i])+key[i+1] if i in found else ''
            pieces[path]=max(pieces[path],piece,key=len)
    return docs,pieces


def value_strength(slot,text):
    """How clearly the text settles a topic: a decision more than a question, an export format more than a file name."""
    best=0
    values=lexicon.values_in(text,(slot,))
    for v in values:
        before=re.split(r'[。！？!?；;\n]',text[max(0,v.start-60):v.start])[-1]
        after=re.match(r'[^。！？!?；;\n]{0,40}[？?]?',text[v.end:])[0]
        value=1 if slot!='format' or DECIDES.search(before+after) else .4 if '.' in text[max(0,v.start-1):v.start+1] else .8
        best=max(best,min(value,.8) if re.search('[？?吗]$',after) else value)
    return best and best+.1*min(3,len({v.value for v in values})-1)*(best==1)


def excerpt(body,found,weights,size=170):
    """Quote centred on the place where the most important concepts stand together."""
    best=None
    for i,(start,_,_) in enumerate(found):
        near=[m for m in found[i:i+40] if m[1]<=start+size] or [found[i]]
        value=round(sum(weights.get(key,0) for key in {m[2] for m in near}),6)
        if not best or value>best[0]:best=(value,start,near[-1][1])
    _,start,end=best
    pos=max(0,min(start-max(0,size-(end-start))//2,len(body)-size))
    return pos,body[pos:pos+size]


def repeats(item):
    """True if the passage found by its meaning shows text that the candidate already contains."""
    near,hit=item['semantic'],item.get('hit') or {}
    if near['role']=='title':return near['quote'] in item['title']
    if hit.get('reference')!=near['reference']:return False
    shared=min(hit['offset']+len(hit['quote']),near['offset']+len(near['quote']))-max(hit['offset'],near['offset'])
    return 2*shared>=min(len(hit['quote']),len(near['quote']))


# Low-confidence gate for the semantic lane. With no covered keyword concept, a best passage is accepted
# only when cosine is high and the next session is clearly behind; a near tie additionally needs the best
# quote (or title) to share query words. Thresholds are MiniLM cosine values, measured on invented chats.
SEMANTIC_FLOOR = .58
# A scope that leaves one session has no rival to beat, so a somewhat lower absolute cosine is enough.
SEMANTIC_FLOOR_SCOPED = .48
SEMANTIC_MARGIN = .10
SEMANTIC_STRONG = .62
SEMANTIC_SURFACE = .20


def surface_overlap(query,*texts):
    """Share of query characters (CJK) or words (ASCII) that occur in the best passage or title."""
    text=unicodedata.normalize('NFKC',query).casefold()
    units=set(re.findall(r'[a-z][a-z0-9_]{2,}',text)) | set(re.findall(HAN,text))
    if not units:return 0.0
    body=unicodedata.normalize('NFKC',' '.join(t for t in texts if t)).casefold()
    return round(sum(unit in body for unit in units)/len(units),4)


def semantic_evidence(dense,query,rows,single=False):
    """How clear the semantic winner is, before any low-confidence decision."""
    ordered=sorted(dense.items(),key=lambda item:-item[1]['score'])
    path,top=ordered[0]
    second=ordered[1][1]['score'] if len(ordered)>1 else None
    margin=None if second is None else round(top['score']-second,4)
    surface=surface_overlap(query,top.get('quote') or '',(rows.get(path) or {}).get('title') or '')
    clear=margin is None or margin>=SEMANTIC_MARGIN
    floor=SEMANTIC_FLOOR_SCOPED if single else SEMANTIC_FLOOR
    accepted=top['score']>=floor and (clear or top['score']>=SEMANTIC_STRONG and surface>=SEMANTIC_SURFACE)
    return dict(score=top['score'],margin=margin,surface=surface,accepted=accepted)


def ranked(db,chat,query,limit,labels,tokenize,sort='relevance',offset=0,grouped=False,framework=None,scope=None,semantic=True,cancelled=None,personal=None):
    if sort not in ('relevance','newest','oldest') or type(offset) is not int or offset<0:
        raise ValueError('排序或分页位置无效')
    if framework is not None and not isinstance(framework, str):
        raise ValueError('来源框架无效')
    scope=dict(checked_scope(scope))
    if framework is not None:
        scope['frameworks']=[f for f in scope.get('frameworks',[framework]) if f==framework]
    if chat:
        scope['exclude']=[*scope.get('exclude',()),chat]
    # One state of the index for all lanes, even while a scan commits.
    with minilm.snapshot(db):
        return rank(db,query,limit,labels,tokenize,sort,offset,grouped,scope,semantic,cancelled,personal)


def rank(db,query,limit,labels,tokenize,sort,offset,grouped,scope,semantic,cancelled,personal=None):
    def check():
        if cancelled and cancelled():raise InterruptedError('检索已取消')
    rows=scope_rows(db,scope)
    inside=time_check(scope)
    # Confirmed personal aliases are resolved only after scope/authorization narrowed the rows to
    # allowed sessions. Disabling the enhancement reproduces the original query exactly.
    use_personal=personal_vocab.enhance_enabled(db) if personal is None else bool(personal)
    personal_map=personal_aliases(db,rows,scope.get('since'),scope.get('until'),use_personal) if query else {}
    wanted=analyse(db,query,rows,personal_aliases=personal_map) if query else Query({},{},[],{},(),'',{})
    found=keyword_lane(db,wanted,rows,inside,tokenize,check)
    if wanted.loose and not found.covered and not wanted.topics:
        # No session knows a word of the query: 'what score is a pass' may hide its only word among the uncertain pairs.
        wanted=analyse(db,query,rows,True,personal_aliases=personal_map)
        found=keyword_lane(db,wanted,rows,inside,tokenize,check)
    scores,evidence,matched,covered,worth,asked,title_scores,title_terms,weights,original,alias_hits=found
    def order(path):
        row=rows[path]
        if not query or sort!='relevance':
            t=row['updated'] or 0
            return (not t,t if sort=='oldest' else -t,-scores[path],row['sid'])
        title=(row['title'] or '').casefold()
        same_message=max(evidence[path].values(),default=0)
        return (-round(worth[path],6),-asked[path],-(scores[path]+.6*same_message+2*(query.casefold() in title)), -(row['updated'] or 0),row['sid'])
    if query:
        # Multi-topic requests should not return thousands of chats mentioning just one generic word. Nor is a chat an
        # answer if it shares only an everyday word with a question whose own words occur nowhere.
        minimum=min((len(wanted.groups)+1)//2,max(map(len,covered.values()),default=0))
        total=sum(weights[key] for key in wanted.groups)
        def enough(keys):
            return len(keys)>=minimum and sum(weights[key]*part for key,part in keys.items())>=total*(.16 if max(keys.values())>.5 else .26)
        # Inside a chosen project a statement about the asked topic is an answer, whatever else the question mentions.
        chosen=any(key in scope for key in ('groups','cwd','sessions'))
        eligible=[path for path,keys in covered.items() if enough(keys) or chosen and asked[path]]
    else:
        eligible=rows
    most=max(worth.values(),default=0)
    titled=any(title_terms[p]>=2 and worth[p]>=.6*most for p in title_scores)
    dense={}
    reason=''
    if query and semantic and not wanted.literal and not re.fullmatch(r'(?:[A-Za-z_-]*\d+[\w.-]*|[\w-]+\.[A-Za-z0-9]{1,8})',query):
        check()
        dense,reason=minilm.optional(minilm.retrieve,db,query,'',rows,scope.get('since'),scope.get('until'),cancelled)
        check()
    semantic_lane=None
    rejected=0
    if dense:
        semantic_lane=semantic_evidence(dense,query,rows,single=len(rows)==1)
        # No covered word and no title evidence: the semantic lane is the only witness, so it has to be clear.
        if query and not eligible and not titled and not semantic_lane['accepted']:
            rejected=len({(rows[p]['framework'],rows[p]['sid']) for p in dense if p in rows})
            dense={}
    if dense and sort=='relevance':
        # Fuse ranks rather than compare cosine and lexical scores on incompatible scales.
        lexical=sorted(eligible,key=order)
        fusion=Counter({p:1/(12+n) for n,p in enumerate(lexical,1)})
        for n,path in enumerate(dense,1):fusion[path]+=1/(12+n)
        # Titles often name the actual task while long prompts share the same boilerplate. A title with one word of the
        # question does not outweigh a chat that answers all of it.
        named=sorted((p for p in title_scores if (p in fusion or title_terms[p]>=2) and worth[p]>=.6*most),key=lambda p:(-title_scores[p],order(p)))
        for n,path in enumerate(named,1):fusion[path]+=1.25/(12+n)
        available=sorted(fusion,key=lambda p:(-fusion[p],order(p)))
    else:
        named=[p for p in title_scores if title_terms[p]>=2] if dense else []
        available=sorted(dict.fromkeys([*eligible,*dense,*named]),key=order)
    said=phrase_hits(db,query,wanted,rows,inside,tokenize) if query and sort=='relevance' else {}
    if said:
        # Whoever types a whole phrase is looking for the chat that contains it, the own words before those of an assistant.
        for path,hits in said.items():
            original.add(path)
            for hit in hits:evidence[path][hit]+=1000
        available=sorted(dict.fromkeys([*available,*sorted(said.keys()-set(available),key=order)]),
                         key=lambda p:all(role!='user' for _,role in said[p]) if p in said else 2)
    buckets={}
    seen=set()
    for path in available:
        row=rows[path]
        identity=(row['framework'],row['sid'])
        if identity in seen:continue
        seen.add(identity)
        key=identity
        if grouped and row['cwd'] and row['title']:
            key=(row['framework'],row['cwd'],row['title'][:120])
        buckets.setdefault(key,[]).append(path)

    def candidate(path):
        r=rows[path]
        result=dict(session=r['sid'],framework=labels.get(r['framework'],r['framework']),source=r['framework'],project=r['cwd'],group=r['group'],
                    title=(r['title'] or '')[:120],updated=r['updated'] or None,matched=matched[path])
        if path in dense:result['semantic']=dense[path]
        reasons=[]
        if path in original:reasons.append('original')
        if path in alias_hits:reasons.append('alias')
        if path in dense:reasons.append('semantic')
        result['reasons']=reasons or (['semantic'] if path in dense else ['original'])
        if path in alias_hits:
            result['aliases']=sorted(alias_hits[path].values(),key=lambda a:(a['from'],a['to'],a['relation']))
        return result

    def coverage_share(path):
        keys=covered.get(path,{})
        return sum(weights[key]*part for key,part in keys.items())/total if query and total else 0.0
    page=list(buckets.values())[offset:offset+limit]
    result=[]
    for i,members in enumerate(page,offset+1):
        path=members[0]
        entry=dict(candidate(path),number=i)
        if grouped:
            entry['others']=[candidate(p) for p in members[1:]]
        hit=message_hit(db,wanted,evidence[path],weights,rows[path]['group']) or (name_hit(rows[path],wanted,weights) if matched[path] else None)
        if hit:
            entry['hit']=hit
        for item in [entry,*entry.get('others',())]:
            if 'semantic' in item and repeats(item):
                item['semantic']=dict(score=item['semantic']['score'],same=True)
        result.append(entry)
    first_path=page[0][0] if page else None
    lexical=0.0
    mode='none'
    confidence=0.0
    if first_path is not None:
        lexical_supported=first_path in eligible or (title_terms.get(first_path,0)>=2 and worth.get(first_path,0)>=.6*most)
        lexical=round(coverage_share(first_path),4) if lexical_supported else 0.0
        semantic_score=dense[first_path]['score'] if first_path in dense else None
        mode=('keyword' if first_path not in dense else 'hybrid') if lexical_supported else 'semantic'
        confidence=round(max(lexical,semantic_score if semantic_score is not None else 0.0),4)
    if not query:
        code='no_query'
    elif not rows:
        code='empty_scope'
    elif not buckets:
        code='weak_semantic' if rejected else 'no_evidence'
    elif not page:
        code='paged'
    else:
        code='ok'
    abstained=bool(query and rows and not buckets)
    signals=dict(mode=mode,lexical=lexical,reason=code,
                 semantic_score=semantic_lane['score'] if semantic_lane else None,
                 semantic_margin=semantic_lane['margin'] if semantic_lane else None,
                 semantic_surface=semantic_lane['surface'] if semantic_lane else None)
    applied=[];seen_alias=set()
    for key,variants in [*wanted.groups.items(),*wanted.loose.items()]:
        info=personal_map.get(key)
        if not info:continue
        for word in variants[1:]:
            entry=info['scope'].get(word)
            if not entry:continue
            identity=(entry['from'],entry['to'],entry['relation'])
            if identity in seen_alias:continue
            seen_alias.add(identity)
            applied.append(dict({'from':entry['from'],'to':entry['to'],'relation':entry['relation'],
                                 'direction':entry['direction'],'groups':sorted(entry['groups'])}))
    return dict(status='choose' if result else 'no_matches',candidates=result,semantic_error=reason,total=len(buckets),sessions=len(seen),
                order=sort if query else 'recent',confidence=confidence,abstained=abstained,low_confidence=abstained,
                rejected=rejected,confidence_signals=signals,
                personalization=dict(enabled=bool(use_personal),aliases=applied))


def keyword_lane(db,wanted,rows,inside,tokenize,check):
    """Score the allowed sessions by the words of the query. covered: {path: {concept: 1, or .5 if only a hint}}."""
    found=Found(Counter(),defaultdict(Counter),defaultdict(list),defaultdict(dict),Counter(),Counter(),Counter(),Counter(),{},set(),defaultdict(dict))
    def rarity(count):
        return 1+log1p(len(rows)/(1+count))
    def add(path,hits,weight,titled):
        roles=Counter(role for _,role,_ in hits)
        focus=min(3,roles['user'])+.25*min(4,roles['assistant']+roles['document'])
        top=max(strength for _,_,strength in hits)
        if titled:
            found.title_scores[path]+=weight*top
            found.title_terms[path]+=1
        found.scores[path]+=weight*top*(1+1.2*titled+.2*log1p(focus)+.3*bool(roles['metadata']))
        for mid,role,strength in hits:
            if role!='metadata':
                found.evidence[path][mid,role]+=weight*strength*(1.15 if role=='user' else 1)
        return top
    def note(path,label):
        if label not in found.matched[path]:found.matched[path].append(label)
    labels={key:label for _,label,keys in wanted.topics for key in keys}
    topical=set(labels)
    for key,variants in [*wanted.groups.items(),*wanted.loose.items()]:
        check()
        pieces={}
        if '.' in wanted.literal:
            docs=defaultdict(list)
            expr=fts_expression((key,),tokenize)
            if key[-1].isdigit():
                expr+='*'  # Also find measurements with an adjoining unit.
            for mid,path,role in allowed_hits(db,expr,rows,inside,verify=wanted.find[key]):
                docs[path].append((mid,role,1))
            found.original.update(docs)
        elif key in wanted.special:
            words,other=wanted.special[key]
            docs=checked_hits(db,(key,),rows,inside,tokenize,lambda text,path=None:int(any(key in text[a:b].casefold() for a,b in wanted.find[key](text, rows[path]['group'] if path else None))))
            rest={path:row for path,row in rows.items() if path not in docs}
            docs.update(checked_hits(db,words,rest,inside,tokenize,lambda text,path=None:other*bool(wanted.find[key](text, rows[path]['group'] if path else None))))
            found.original.update(docs)
        elif key in wanted.unknown:
            docs,pieces=part_hits(db,key,rows,inside,tokenize)
            found.original.update(docs)
        else:
            collected=defaultdict(dict)
            scoped=(wanted.scoped or {}).get(key,{})
            docs=defaultdict(list)
            # What was typed counts more than what the dictionary made of it.
            for strength,words in ((1,variants[:1]),(.8,variants[1:])):
                for word in words:
                    allowed=scoped.get(word.casefold())
                    subset=rows
                    if allowed is not None:
                        groups=allowed['groups']
                        subset={path:row for path,row in rows.items() if row['group'] in groups}
                        if not subset:continue
                    for mid,path,role in allowed_hits(db,fts_expression((word,),tokenize,strength==1),subset,inside,wanted.literal):
                        target=collected[path]
                        previous=target.get((mid,role))
                        if previous is None or strength>previous:target[mid,role]=strength
                        if allowed is not None:
                            alias=found.alias[path].setdefault(allowed['relation'],{'from':allowed['from'],'to':allowed['to'],
                                'relation':allowed['relation'],'direction':allowed['direction']})
                            alias['groups']=sorted(allowed['groups'])
                        else:
                            found.original.add(path)
            for path,target in collected.items():
                docs[path]=[(mid,role,strength) for (mid,role),strength in target.items()]
        required=key in wanted.groups
        weight=rarity(len(docs))
        found.weights[key]=weight if required else .5*weight
        for path,hits in docs.items():
            titled=required and any(role=='metadata' for _,role,_ in hits) and wanted.find[key]((rows[path]['title'] or '')[:120],rows[path]['group'])
            top=add(path,hits,found.weights[key],bool(titled))
            if not required or top>=.5:found.worth[path]+=weight*top
            if required and top>=.5:
                note(path,labels.get(key,key) if top==.5 and key in wanted.special else pieces.get(path,key))
                found.covered[path][key]=top
            if key in topical:found.asked[path]+=top
    for slot,label,keys in wanted.topics:
        check()
        docs=checked_hits(db,lexicon.probes(slot),rows,inside,tokenize,lambda text,path=None:value_strength(slot,text))
        # A weak hint counts only where nobody is clearer. A value answers the question but may belong to another one:
        # it is worth at most half of the word that was asked.
        clear=max((strength for hits in docs.values() for _,_,strength in hits),default=0)
        docs={path:hits for path,hits in docs.items() if 2*max(strength for _,_,strength in hits)>=min(1,clear)}
        found.original.update(docs)
        found.weights[label]=weight=.5*min(rarity(len(docs)),max(found.weights[key] for key in keys))
        # What was said later is more likely still true.
        for age,path in enumerate(sorted(docs,key=lambda p:(rows[p]['updated'] or 0,rows[p]['sid'])),1):
            top=add(path,docs[path],weight,any(role=='metadata' for _,role,_ in docs[path]))
            found.scores[path]+=.5*weight*age/len(docs)
            note(path,label)
            found.asked[path]+=min(1,top)
            for key in keys:
                if key not in found.covered[path]:
                    # In the order of results a value is worth a word that every tenth session contains: less than the
                    # name of the thing that was asked about, more than an everyday word of the question.
                    found.covered[path][key]=.5
                    found.worth[path]+=min(3.4,.65*found.weights[key])
    return found


def message_hit(db,wanted,evidence,weights,group=None):
    if not evidence:return None
    # An assistant often repeats what the user decided. Quote the user when both are about equally good. For a question
    # about a topic the latest of several equal statements counts, otherwise the first.
    top=max(evidence.values())
    close=[k for k,v in evidence.items() if v>=top*(.8 if k[1]=='user' else 1)]
    mid,role=min(close,key=lambda k:(k[1]!='user',-round(evidence[k],6),-k[0] if wanted.topics else k[0]))
    body,ref,occurred=db.execute('SELECT body,ref,occurred FROM messages WHERE id=?',(mid,)).fetchone()
    found=marks(body,wanted,group)
    if not found:return None
    pos,quote=excerpt(body,found,weights)
    return dict(field='message',role=role,quote=quote,reference=ref,offset=pos,time=occurred or None)


def name_hit(row,wanted,weights):
    for field in ('title','cwd'):
        value=row[field] or ''
        found=marks(value,wanted,row.get('group'))
        if found:
            pos,quote=excerpt(value,found,weights)
            return dict(field=field,quote=quote,offset=pos,reference='')
