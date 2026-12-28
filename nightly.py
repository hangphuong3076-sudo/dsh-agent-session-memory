"""Offline daily reports. All day boundaries use UTC+8."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing

import tfidf
import index_store
from session_search import load_aliases

BEIJING=timezone(timedelta(hours=8))
VERSION='extract-v1/tfidf-lsa-v1'
HAN=r'[\u3400-\u9fff]'
WORD=r'[a-z][a-z0-9_+.-]*'
TOP_STOPWORDS=frozenset("""
这个 一下 可以 我们 你 我 的 了 一个 什么 怎么 现在 然后 如果 因为 所以 还是 就是 没有
不是 这样 那个 这些 那些 自己 时候 需要 进行 已经 还有 比较 可能 应该 这里 那里 而且 并且
但是 一些 很多 非常 是否 其中 以及 使用 用来 今天 目前 之后 之前 谢谢
好的 对了 这种 那种 每个 有些 一直 只是
the and for to of in is it this that you i we be with on as are can a an
""".split())


@lru_cache(maxsize=1)
def dictionary_terms():
    path=Path(__file__).with_name('dictionary.sqlite')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as lex:
        return frozenset(word for (word,) in lex.execute(
            "SELECT DISTINCT term FROM lex WHERE length(term) BETWEEN 2 AND 8 AND term NOT GLOB '*[^\u3400-\u9fff]*'"))


def report_top_terms(db,day):
    start=datetime.combine(date.fromisoformat(day),datetime.min.time(),BEIJING)
    bounds=(int(start.timestamp()*1000),int((start+timedelta(days=1)).timestamp()*1000))
    # Text typed by the user can follow a long injected block, so the cut is far above the 2000 characters counted below.
    rows=db.execute("""SELECT s.sid,substr(m.body,1,100000) FROM messages m JOIN catalog_v5 s ON s.path=m.path
        WHERE m.occurred>=? AND m.occurred<? AND m.role='user'""",bounds)
    alias_groups,_,local_stopwords=load_aliases()
    vocabulary=set(dictionary_terms())
    vocabulary.update(word for group in alias_groups for word in group
                      if isinstance(word,str) and re.fullmatch(HAN+r'{2,8}',word))
    stopwords=TOP_STOPWORDS|{word.casefold() for word in local_stopwords}
    bodies={}
    for sid,body in rows:
        body=re.sub(r'<system-reminder\b[^>]*>.*?(?:</system-reminder\s*>|$)', '', body,
                    flags=re.I|re.S)
        body=re.sub(r'<automation_system_reminder\b[^>]*>.*?(?:</automation_system_reminder\s*>|$)', '', body,
                    flags=re.I|re.S)
        body=re.sub(r'</?[a-z][a-z0-9_-]*(\s[^<>]*)?>', '', body, flags=re.I)
        normalized=' '.join(body.split())
        bodies.setdefault(normalized,[body,set()])[1].add(sid)
    counts={}
    sessions={}
    for body,sids in bodies.values():
        text=body
        prose=[]
        fenced=False
        for line in text.splitlines():
            if line.lstrip().startswith(('```','~~~')):
                fenced=not fenced
            elif not fenced:
                prose.append(line)
        text='\n'.join(prose)[:2000].casefold()
        found=set()
        for match in re.finditer(HAN+'+|'+WORD,text):
            token=match.group()
            if token[0].isascii():
                if len(token)>=2 and token not in stopwords:
                    found.add(token)
                continue
            offset=0
            while offset<len(token):
                word=next((token[offset:offset+size] for size in range(min(8,len(token)-offset),1,-1)
                           if token[offset:offset+size] in vocabulary),None)
                if word:
                    if word not in stopwords:
                        found.add(word)
                    offset+=len(word)
                else:
                    offset+=1
        for word in found:
            counts[word]=counts.get(word,0)+1
            sessions.setdefault(word,set()).update(sids)
    return [dict(term=word,count=count,sessions=len(sessions[word]))
            for word,count in sorted(counts.items(),key=lambda item:(-item[1],item[0]))[:10]]


def ensure_schema(db):
    if 'occurred' not in {col[1] for col in db.execute('PRAGMA table_info(messages)')}:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if 'occurred' not in {col[1] for col in db.execute('PRAGMA table_info(messages)')}:
                db.execute('ALTER TABLE messages ADD COLUMN occurred INTEGER')
                # Re-read available sources once, keeping prior quotes until their replacement succeeds.
                db.execute("UPDATE sources SET stamp='legacy:'||stamp")
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='chatgpt_files'").fetchone():
                    db.execute("UPDATE chatgpt_files SET stamp='legacy:'||stamp")
    db.executescript("""
        CREATE INDEX IF NOT EXISTS msgs_by_date ON messages(occurred) WHERE occurred IS NOT NULL;
        CREATE TABLE IF NOT EXISTS daily_runs(day TEXT PRIMARY KEY, signature TEXT, built TEXT,
            closed INTEGER, partial INTEGER, coverage TEXT, projects INTEGER, messages INTEGER, vectors INTEGER);
        CREATE TABLE IF NOT EXISTS daily_content(day TEXT PRIMARY KEY, reports TEXT, entries TEXT, matrix BLOB);
        CREATE TABLE IF NOT EXISTS daily_dirty(day TEXT PRIMARY KEY);
        CREATE TRIGGER IF NOT EXISTS daily_insert AFTER INSERT ON messages WHEN NEW.occurred IS NOT NULL BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs
            WHERE day=date(NEW.occurred/1000,'unixepoch','+8 hours'); END;
        CREATE TRIGGER IF NOT EXISTS daily_delete AFTER DELETE ON messages WHEN OLD.occurred IS NOT NULL BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs
            WHERE day=date(OLD.occurred/1000,'unixepoch','+8 hours'); END;
        CREATE TRIGGER IF NOT EXISTS daily_relabel AFTER INSERT ON categories BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT DISTINCT d.day FROM catalog_v5 s
            JOIN messages m ON m.path=s.path JOIN daily_runs d ON d.day=date(m.occurred/1000,'unixepoch','+8 hours')
            WHERE s.framework=NEW.framework AND s.project_key=NEW.project_key; END;
        -- BEFORE, because INSERT OR REPLACE takes the previous title and folder away. Unchanged messages may stay in place.
        CREATE TRIGGER IF NOT EXISTS daily_rename BEFORE INSERT ON sources BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT DISTINCT d.day FROM sources s
            JOIN messages m ON m.path=s.path JOIN daily_runs d ON d.day=date(m.occurred/1000,'unixepoch','+8 hours')
            WHERE s.path=NEW.path AND (s.title IS NOT NEW.title OR s.cwd IS NOT NEW.cwd); END;
    """)


def group_for(row,infer):
    if row['label']:
        return 'label:'+row['label'], row['label']
    if row['cwd'] and row['label'] is None:
        cwd=row['cwd']
        prefix=chr(92)*2+'?'+chr(92)
        if cwd.startswith(prefix) and re.match(r'^[a-zA-Z]:',cwd[len(prefix):]):cwd=cwd[len(prefix):]
        folder=infer(cwd) or Path(cwd)
        return 'path:'+index_store.path_key(str(folder)), str(folder)
    return 'session:'+row['sid'], '项目待确认 · '+(row['title'] or row['sid'])


def salient(body,role):
    if role=='document':
        body=body.lstrip('# \n')
    best={}
    # Only prose enters a digest. Code remains available through the citation and vector index.
    fenced=False
    for line in body.splitlines():
        if line.lstrip().startswith(('```','~~~')):
            fenced=not fenced
            continue
        if fenced:continue
        for part in re.findall(r'[^。！？!?]+[。！？!?]*',line):
            text=part.strip()
            if len(text)<4:continue
            kind='讨论摘录';score=0
            if role=='document':
                kind='导出文件更新'
            elif re.search(r'待办|下一步|尚未|仍需|阻塞|卡在|待验证|失败|未解决|TODO|blocked',text,re.I):
                kind='待处理与问题';score=3
            elif role=='user':
                kind='用户要求与反馈'
                score=3 if re.search(r'决定|确认|需要|保留|采用|改为|必须|希望|同意|不要|只要',text) else 1
            elif re.search(r'验证|通过|实现|完成|修复|结果|测试|采用|已更新|passed|fixed',text,re.I):
                kind='助手报告的进展';score=3
            elif re.search(r'建议|可以|方案|推荐|考虑',text):
                kind='助手建议';score=2
            rank=(score, min(len(text),90), -max(0,len(text)-220))
            if kind not in best or rank>best[kind][0]:
                best[kind]=(rank,kind,text[:220])
    return best.values()


def compose(rows,infer):
    groups={}
    entries=[];texts=[]
    for row in rows:
        key,title=group_for(row,infer)
        group=groups.setdefault(key,dict(project=title,sources=set(),sessions=set(),messages=0,candidates=[]))
        group['sources'].add(row['framework']);group['sessions'].add(row['sid']);group['messages']+=1
        base=dict(project=title,session=row['sid'],title=row['title'],reference=row['ref'],
                  framework=row['framework'],role=row['role'],time=row['occurred'])
        body=row['body']
        for rank,kind,quote in salient(body,row['role']):
            group['candidates'].append((rank,dict(**base,kind=kind,quote=quote,offset=body.find(quote))))
        for start in range(0,len(body),600):
            chunk=body[start:start+680]
            texts.append(chunk)
            entries.append(dict(**base,kind='原文片段',quote=chunk[:180],offset=start))
            if start+680>=len(body):break
    reports=[]
    for g in groups.values():
        candidates=sorted(g.pop('candidates'),key=lambda c:(c[0],c[1]['time']),reverse=True)
        chosen=[];seen=set();buckets=defaultdict(int)
        for limit in (1,2,8):
            for _,item in candidates:
                bucket=(item['kind'],item['framework'])
                if item['quote'] in seen or buckets[bucket]>=limit:continue
                chosen.append(item);seen.add(item['quote']);buckets[bucket]+=1
                if len(chosen)>=8:break
            if len(chosen)>=8:break
        g.update(sources=sorted(g['sources']),sessions=len(g['sessions']),findings=chosen)
        for item in chosen:
            texts.append(item['quote'])
            entries.append(dict(item,kind='日报摘录'))
        reports.append(g)
    return sorted(reports,key=lambda g:-g['messages']),entries,texts


def day_data(db,day):
    start=datetime.combine(date.fromisoformat(day),datetime.min.time(),BEIJING)
    bounds=(int(start.timestamp()*1000),int((start+timedelta(days=1)).timestamp()*1000))
    return db.execute("""SELECT s.sid,s.title,s.framework,s.cwd,c.label,m.ref,m.role,m.body,m.occurred
        FROM messages m JOIN catalog_v5 s ON s.path=m.path
        LEFT JOIN categories c ON c.framework=s.framework AND c.project_key=s.project_key
        WHERE m.occurred>=? AND m.occurred<? AND m.role!='metadata'
        ORDER BY m.occurred,s.sid,m.id""",bounds).fetchall()


def day_signature(rows,infer):
    digest=sha256(VERSION.encode())
    for row in rows:
        digest.update(json.dumps([row['framework'],row['sid'],row['role'],row['ref'],row['occurred'],row['title'],group_for(row,infer)],ensure_ascii=False).encode())
    return digest.hexdigest()


def build_day(db,day,now,coverage,partial,infer,tokenize):
    closed=day<now.date().isoformat()
    encoded_coverage=json.dumps(coverage,ensure_ascii=False)
    for _ in range(3):
        rows=day_data(db,day)
        signature=day_signature(rows,infer)
        old=db.execute('SELECT signature FROM daily_runs WHERE day=?',(day,)).fetchone()
        changed=not old or old[0]!=signature
        if changed:
            reports,entries,texts=compose(rows,infer)
            matrix=tfidf.encode(texts,tokenize) if texts else b''
        with db:
            # Encoding runs outside the write lock. Store its result only if the day still has the same content.
            db.execute('BEGIN IMMEDIATE')
            if day_signature(day_data(db,day),infer)!=signature:continue
            if changed:
                db.execute('INSERT OR REPLACE INTO daily_content VALUES(?,?,?,?)',(day,json.dumps(reports,ensure_ascii=False),
                           json.dumps(entries,ensure_ascii=False),matrix))
                db.execute('INSERT OR REPLACE INTO daily_runs VALUES(?,?,?,?,?,?,?,?,?)',(day,signature,now.isoformat(),
                           closed,partial,encoded_coverage,len(reports),len(rows),len(entries)))
            else:
                db.execute('UPDATE daily_runs SET closed=?,partial=?,coverage=?,built=? WHERE day=?',
                           (closed,partial,encoded_coverage,now.isoformat(),day))
            db.execute('DELETE FROM daily_dirty WHERE day=?',(day,))
        return
    raise RuntimeError('整理期间会话仍在变化，稍后会重试')


def current_partial(db):
    """A source that is still partial makes every summary and report incomplete, not only today's."""
    return bool(index_store.index_state(db)['failed'])


def ensure_day(db,day,now=None,coverage=None):
    """Rebuild one cached day after messages under it changed; reads never serve a stale digest."""
    if not isinstance(day,str):
        return False
    try:
        date.fromisoformat(day)
    except ValueError:
        return False
    row=db.execute('SELECT coverage FROM daily_runs WHERE day=?',(day,)).fetchone()
    dirty=db.execute('SELECT 1 FROM daily_dirty WHERE day=?',(day,)).fetchone()
    if row and not dirty:
        return False
    if not row:
        start=datetime.combine(date.fromisoformat(day),datetime.min.time(),BEIJING)
        bounds=(int(start.timestamp()*1000),int((start+timedelta(days=1)).timestamp()*1000))
        if not db.execute("""SELECT 1 FROM messages m JOIN catalog_v5 s ON s.path=m.path
                WHERE m.occurred>=? AND m.occurred<? AND m.role!='metadata' LIMIT 1""",bounds).fetchone():
            return False
    if coverage is None:
        try:
            coverage=json.loads(row['coverage']) if row and row['coverage'] else {}
        except (TypeError,json.JSONDecodeError):
            coverage={}
    from memory import project_root_finder, terms
    build_day(db,day,now or datetime.now(BEIJING),coverage,current_partial(db),project_root_finder(),terms)
    return True


def run_due(db,root,refresh,infer,tokenize,now=None,hour=23,authority=None):
    index_store.check_authority(db,authority)
    now=(now or datetime.now(BEIJING)).astimezone(BEIJING)
    today=now.date();yesterday=today-timedelta(days=1)
    last=db.execute('SELECT max(day) FROM daily_runs WHERE closed=1').fetchone()[0]
    day=min(date.fromisoformat(last)+timedelta(days=1),yesterday) if last else yesterday
    days={r[0] for r in db.execute('SELECT day FROM daily_dirty UNION SELECT day FROM daily_runs WHERE partial=1 OR closed=0')}
    while day<=yesterday:
        days.add(day.isoformat());day+=timedelta(days=1)
    if now.hour>=hour:days.add(today.isoformat())
    coverage=refresh(db,root)
    days.update(r[0] for r in db.execute('SELECT day FROM daily_dirty'))
    partial=bool(coverage.get('unreadable_files') or coverage.get('partial_sources')
                or any('失败' in str(v) for v in coverage.values() if not isinstance(v,(list,dict)))
                or current_partial(db))
    if partial:
        # The index as a whole is incomplete: keep every stored day marked and let the next pass
        # rebuild it. This is also what makes a later recovery clear the mark everywhere.
        days.update(r[0] for r in db.execute('SELECT day FROM daily_runs'))
    failed=[]
    for key in sorted(days):
        if key>today.isoformat():continue
        try:
            index_store.check_authority(db,authority)
            build_day(db,key,now,coverage,partial,infer,tokenize)
        except Exception as exc:
            if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT:raise
            if isinstance(exc,index_store.ScopeChanged):raise
            # Without this mark a later finished day would move the starting point past the failed one.
            with db:
                db.execute('INSERT OR IGNORE INTO daily_dirty VALUES(?)',(key,))
                db.execute('UPDATE daily_runs SET partial=1 WHERE day=?',(key,))
            failed.append(dict(day=key,error=f'{type(exc).__name__}: {exc}'[:200]))
    return dict(days=len(days),partial=partial or bool(failed),failed=failed)


def list_reports(db):
    days=[dict(r) for r in db.execute('SELECT day,built,closed,partial,projects,messages,vectors FROM daily_runs ORDER BY day DESC')]
    partial=current_partial(db)
    for day in days:
        day['partial']=bool(day['partial'] or partial)
    row=db.execute("SELECT json_extract(payload,'$.undated') FROM summary_snapshot WHERE id=1").fetchone()
    undated=row[0] if row else None
    return dict(days=days,undated=undated,partial=partial or any(day['partial'] for day in days))


def existing(db,items):
    """The (session, reference) pairs of these items that are still in the index."""
    pairs=json.dumps([*{(i['session'],i['reference']) for i in items}])
    return {tuple(r) for r in db.execute("""SELECT s.sid,m.ref FROM json_each(?) p
        CROSS JOIN sources s ON s.sid=json_extract(p.value,'$[0]')
        CROSS JOIN messages m ON m.path=s.path AND m.ref=json_extract(p.value,'$[1]') WHERE m.role!='metadata'""",(pairs,))}


def read_report(db,day):
    ensure_day(db,day)
    r=db.execute('SELECT reports,coverage,partial FROM daily_content JOIN daily_runs USING(day) WHERE day=?',(day,)).fetchone()
    if not r:raise ValueError('该日期的日报尚未生成')
    result=dict(reports=json.loads(r[0]),coverage=json.loads(r[1]),partial=bool(r[2]) or current_partial(db))
    findings=[f for group in result['reports'] for f in group['findings']]
    alive=existing(db,findings)
    if len(alive)!=len({(f['session'],f['reference']) for f in findings}):
        # The cache held a finding whose message has left the current catalog. Drop it and the
        # project it described; counts are recomputed from the same live rows the index can read.
        from memory import project_root_finder
        infer=project_root_finder()
        stats={}
        for row in day_data(db,day):
            key,title=group_for(row,infer)
            item=stats.setdefault(title,dict(sources=set(),sessions=set(),messages=0))
            item['sources'].add(row['framework']);item['sessions'].add(row['sid']);item['messages']+=1
        kept=[]
        for group in result['reports']:
            stat=stats.get(group['project'])
            if not stat:continue
            live=[f for f in group['findings'] if (f['session'],f['reference']) in alive]
            kept.append(dict(group,findings=live,sources=sorted(stat['sources']),
                             sessions=len(stat['sessions']),messages=stat['messages']))
        result['reports']=kept
    try:result['top_terms']=report_top_terms(db,day)
    except ValueError as exc:result.update(top_terms=[],top_terms_error=str(exc))
    return result


def vector_search(db,query,tokenize,day=None,groups=None,sort="relevance"):
    import numpy as np
    if not query.strip():return {'hits':[]}
    if sort not in ('relevance','newest','oldest'):raise ValueError('无效的排序')
    if day is not None:
        ensure_day(db,day)
    else:
        for (dirty,) in db.execute('SELECT day FROM daily_dirty').fetchall():
            ensure_day(db,dirty)
    expanded=" ".join(word for group in (groups or {}).values() for word in group)
    wanted=tfidf.query_values(query+" "+query+" "+expanded,tokenize)
    def best(hits):
        def order(h):
            when=h['time'] if sort=='oldest' else -h['time']
            first,then=(-h['score'],when) if sort=='relevance' else (when,-h['score'])
            return first,then,h['session'],h['reference'],h['offset']
        return sorted(hits,key=order)[:10]
    live=[]
    for r in db.execute("""SELECT day,entries,matrix,day IN (SELECT day FROM daily_dirty) FROM daily_content
            WHERE length(matrix)>0 AND (? IS NULL OR day=?)""",(day,day)):
        scores=tfidf.scores(wanted,r[2])
        ranking=np.argsort(-scores,kind='stable')[:np.count_nonzero(scores>=0.075)]
        if not len(ranking):continue
        entries=json.loads(r[1])
        # Only a day that changed since it was built can hold passages whose message is gone.
        alive=existing(db,[entries[i] for i in ranking]) if r[3] else None
        found={}
        for i in ranking:
            if sort=='relevance' and len(found)>=10:break
            hit=dict(entries[i],day=r[0],score=round(float(scores[i]),4))
            key=(hit['session'],hit['reference'])
            if alive is None or key in alive:found.setdefault(key,hit)
        live=best([*live,*found.values()])
    return dict(hits=live[:10])


def read_evidence(db,sid,reference):
    row=db.execute("""SELECT m.id,m.body,m.role,m.occurred,s.path,s.framework,s.title FROM messages m
        JOIN catalog_v5 s ON s.path=m.path WHERE s.sid=? AND m.ref=? AND m.role!='metadata'""",(sid,reference)).fetchone()
    if not row:return {'missing':True}
    def neighbor(previous):
        op,order=('<','DESC') if previous else ('>','ASC')
        r=db.execute(f"SELECT role,body FROM messages WHERE path=? AND role!='metadata' AND id{op}? ORDER BY id {order} LIMIT 1",
                     (row['path'],row['id'])).fetchone()
        return dict(role=r[0],text=r[1][:450]) if r else None
    return dict(text=row['body'],role=row['role'],time=row['occurred'],framework=row['framework'],title=row['title'],
                previous=neighbor(True),following=neighbor(False))
