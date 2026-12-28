"""Offline MiniLM retrieval; model assets are provisioned separately."""
from collections import namedtuple
from contextlib import contextmanager
from functools import lru_cache
from itertools import islice
import json
import os
from pathlib import Path
import re
import threading

from fetch_minilm import FILES, checksum

WIDTH = 384
MODEL = 'onnx/model_quantized.onnx'
_LOADING = threading.Lock()


def store():
    return Path(os.getenv('AGENT_MEMORY_DIR') or Path(os.environ.get('LOCALAPPDATA',Path.home()))/'AgentSessionMemory')


def model_folder():
    return Path(os.getenv('AGENT_MEMORY_MODEL_DIR') or Path.home()/'.dsh/storages/agent-session-memory/models/minilm-l12-q8')


@contextmanager
def snapshot(db):
    """Read one state of the index even while another process commits a scan."""
    if db.in_transaction:
        yield
        return
    db.execute('BEGIN')
    try:
        yield
    finally:
        db.rollback()


def stop_if(cancelled):
    if cancelled and cancelled():raise InterruptedError('检索已取消')


def encoder(folder):
    # Concurrent first searches must not load the model twice.
    with _LOADING:return load_encoder(folder)


def install_hint():
    return '请在面板点「下载语义模型」' if os.environ.get('AGENT_MEMORY_HOST') == 'bohrium' else '请重新运行 install-minilm.ps1'


@lru_cache(maxsize=1)
def load_encoder(folder):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    for name,expected in FILES.items():
        if checksum(folder/Path(name).name)!=expected:
            raise ValueError('模型文件校验失败，'+install_hint())
    tokenizer=Tokenizer.from_file(str(folder/'tokenizer.json'))
    tokenizer.enable_truncation(max_length=128)
    padding=tokenizer.padding or {}
    pad=padding.get('pad_token') or ('[PAD]' if tokenizer.token_to_id('[PAD]') is not None else '<pad>')
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id(pad),pad_token=pad)
    options=ort.SessionOptions()
    options.intra_op_num_threads=min(4,os.cpu_count() or 1)
    options.inter_op_num_threads=1
    session=ort.InferenceSession(str(folder/'model_quantized.onnx'),options,providers=['CPUExecutionProvider'])
    return tokenizer,session


def embed(texts):
    import numpy as np
    tokenizer,session=encoder(model_folder())
    tokens=tokenizer.encode_batch(texts)
    mask=np.asarray([t.attention_mask for t in tokens],dtype=np.int64)
    inputs={'input_ids':np.asarray([t.ids for t in tokens],dtype=np.int64),'attention_mask':mask}
    if any(i.name=='token_type_ids' for i in session.get_inputs()):
        inputs['token_type_ids']=np.asarray([t.type_ids for t in tokens],dtype=np.int64)
    hidden=session.run(None,inputs)[0]
    pooled=(hidden*mask[:,:,None].astype('float32')).sum(axis=1)/mask.sum(axis=1)[:,None]
    normal=pooled/np.maximum(np.linalg.norm(pooled,axis=1,keepdims=True),1e-12)
    if normal.shape!=(len(texts),384) or not np.isfinite(normal).all():
        raise ValueError('MiniLM 输出维度或数值异常')
    return normal.astype('<f4')


@lru_cache(maxsize=64)
def query_vector(encode,folder,query):
    # The encoder is part of the key: a replaced one never answers from old results.
    return encode([query])[0].copy()


@lru_cache(maxsize=1)
def splitter(folder):
    from tokenizers import Tokenizer
    path=folder/'tokenizer.json'
    if checksum(path)!=FILES['tokenizer.json']:
        raise ValueError('分词器文件校验失败，'+install_hint())
    tokenizer=Tokenizer.from_file(str(path))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


def chunks(text):
    # Use original character offsets, not decoded tokens: punctuation, emoji and repeated quotes must round-trip.
    tokenizer=splitter(model_folder())
    tokens=tokenizer.encode(text,add_special_tokens=False).offsets
    if not tokens:
        if text.strip():yield 0,text
        return
    i=0
    while i<len(tokens):
        end=min(i+120,len(tokens))
        if end<len(tokens):
            for j in range(end,i+72,-1):
                if re.search(r'[。！？.!?;；\n]',text[tokens[j-1][0]:tokens[j][0]]):
                    end=j
                    break
        start=tokens[i][0] if i else 0
        stop=tokens[end][0] if end<len(tokens) else len(text)
        quote=text[start:stop]
        # Starting mid-word can change tokenization. Ensure each independently encoded slice fits.
        while len(tokenizer.encode(quote,add_special_tokens=False).ids)>126:
            end-=1
            stop=tokens[end][0]
            quote=text[start:stop]
        if quote.strip():yield start,quote
        if end==len(tokens):break
        i=max(i+1,end-16)


def passages(db,source):
    title=(source['title'] or '').strip()[:180]
    if title:
        for pos,quote in chunks(title):yield '', 'title',0,pos,quote
    rows=db.execute("SELECT ref,role,body FROM messages WHERE path=? AND role IN ('user','assistant','document') ORDER BY id",(source['path'],))
    for turn,(ref,role,body) in enumerate(rows,1):
        if body and body.strip():
            for pos,quote in chunks(body):yield ref,role,turn,pos,quote


def plain_passages(body,size=400):
    """Exact slices that end at a sentence where possible. Needs neither the model nor its tokenizer."""
    start=0
    while start<len(body):
        stop=min(start+size,len(body))
        if stop<len(body):
            for pattern in (r'[。！？!?；;…\n]+[”’」』）)]*|\.(?=\s)',r'[，、,\s]'):
                ends=[m.end() for m in re.finditer(pattern,body[start:stop]) if m.end()>=size//4]
                if ends:
                    stop=start+ends[-1]
                    break
        quote=body[start:stop]
        if quote.strip():yield start+len(quote)-len(quote.lstrip()),quote.strip()
        start=stop


def schema(db):
    # Row ids are reused after a deletion. The counter tells a vector cache that its copy no longer fits.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS full_sources(path TEXT PRIMARY KEY,stamp TEXT,segments INTEGER);
        CREATE TABLE IF NOT EXISTS full_passages(path TEXT,slot INTEGER,ref TEXT,role TEXT,turn INTEGER,pos INTEGER,vid INTEGER,PRIMARY KEY(path,slot));
        CREATE INDEX IF NOT EXISTS full_by_vector ON full_passages(vid);
        CREATE TABLE IF NOT EXISTS full_vectors(id INTEGER PRIMARY KEY,quote TEXT UNIQUE NOT NULL,vector BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS minilm_choices(chat TEXT PRIMARY KEY,hits TEXT);
        CREATE TABLE IF NOT EXISTS full_removed(id INTEGER PRIMARY KEY,vectors INTEGER);
        CREATE TRIGGER IF NOT EXISTS full_vector_removed AFTER DELETE ON full_vectors BEGIN
            INSERT INTO full_removed VALUES(1,1) ON CONFLICT(id) DO UPDATE SET vectors=vectors+1; END;
    """)


def indexed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='full_sources'").fetchone()


def saved_model(db):
    """Identity of the model that made the vectors. An index of 0.9.0 names none and used the pinned one."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='index_meta'").fetchone():return FILES[MODEL]
    row=db.execute("SELECT value FROM index_meta WHERE key='vector_model'").fetchone()
    return row and row[0] or FILES[MODEL]


def coverage(db):
    count,segments=db.execute('SELECT count(*),coalesce(sum(i.segments),0) FROM full_sources i JOIN sources s ON i.path=s.path AND i.stamp=s.stamp').fetchone() if indexed(db) and saved_model(db)==FILES[MODEL] else (0,0)
    return dict(indexed=count,segments=segments,total=db.execute('SELECT count(*) FROM catalog_v5').fetchone()[0])


def drop_unused(db,vids):
    db.executemany('DELETE FROM full_vectors WHERE id=?1 AND NOT EXISTS (SELECT 1 FROM full_passages WHERE vid=?1)',((v,) for v in sorted(vids)))


def build(db,progress=None,cancelled=None):
    """Encode what changed. Every commit leaves a usable index; a document that was interrupted keeps its finished passages."""
    if not (model_folder()/'model_quantized.onnx').is_file():
        return {'error':'未部署本地模型'}
    schema(db)
    if saved_model(db)!=FILES[MODEL]:
        try:encoder(model_folder())
        except Exception as exc:return dict(coverage(db),updated=0,encoded=0,error=explain(exc))
        with db:
            for table in ('full_passages','full_sources','full_vectors'):db.execute('DELETE FROM '+table)
            db.execute("INSERT OR REPLACE INTO index_meta(key,value) VALUES('vector_model',?)",(FILES[MODEL],))
    gone=[r[0] for r in db.execute('SELECT path FROM full_sources WHERE path NOT IN (SELECT path FROM sources)')]
    # Only an interrupted run of 0.9.0 leaves vectors behind that no passage uses.
    unused={r[0] for r in db.execute('SELECT id FROM full_vectors WHERE id>(SELECT coalesce(max(vid),0) FROM full_passages)')}
    if gone:
        with db:
            for path in gone:
                vids={r[0] for r in db.execute('SELECT vid FROM full_passages WHERE path=?',(path,))}
                db.execute('DELETE FROM full_passages WHERE path=?',(path,))
                db.execute('DELETE FROM full_sources WHERE path=?',(path,))
                drop_unused(db,vids)
    sources=db.execute("""SELECT s.path,s.title,s.stamp FROM catalog_v5 s LEFT JOIN full_sources i USING(path)
        WHERE i.stamp IS NOT s.stamp OR i.path IS NULL ORDER BY s.updated DESC,s.path""").fetchall()
    updated=encoded=failed=0
    error=''
    for done,source in enumerate(sources):
        stop_if(cancelled)
        if progress:progress(done,len(sources))
        try:
            encoded+=encode_source(db,source,cancelled)
            updated+=1
        except InterruptedError:raise
        except Exception as exc:
            # One odd document must not keep the others out. A broken model fails every time.
            error=explain(exc)
            failed+=1
            if failed==3:break
    if sources and progress:progress(len(sources),len(sources))
    if unused:
        with db:drop_unused(db,unused)
    return dict(coverage(db),updated=updated,encoded=encoded,**(dict(error=error) if error else {}))


def encode_source(db,source,cancelled=None):
    path=source['path']
    places={}
    for slot,(ref,role,turn,pos,quote) in enumerate(passages(db,source)):
        places.setdefault(quote,[]).append((path,slot,ref,role,turn,pos))
    known={}
    for quote in places:
        row=db.execute('SELECT id FROM full_vectors WHERE quote=?',(quote,)).fetchone()
        if row:known[quote]=row[0]
    fresh=[q for q in places if q not in known]
    total=sum(map(len,places.values()))
    def place(quote,vid):
        db.executemany('INSERT INTO full_passages VALUES(?,?,?,?,?,?,?)',((*row,vid) for row in places[quote]))
    for i in range(0,max(1,len(fresh)),16):
        stop_if(cancelled)
        batch=fresh[i:i+16]
        vectors=embed(batch) if batch else ()
        with db:
            if not i:
                old={r[0] for r in db.execute('SELECT vid FROM full_passages WHERE path=?',(path,))}
                db.execute('DELETE FROM full_passages WHERE path=?',(path,))
                for quote,vid in known.items():place(quote,vid)
                drop_unused(db,old.difference(known.values()))
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='index_meta'").fetchone():
                    db.execute("INSERT OR IGNORE INTO index_meta(key,value) VALUES('vector_model',?)",(FILES[MODEL],))
            for quote,vector in zip(batch,vectors):
                place(quote,db.execute('INSERT INTO full_vectors(quote,vector) VALUES(?,?)',(quote,vector.tobytes())).lastrowid)
            # Without a stamp the document counts as unfinished, also for 0.9.0.
            complete=i+16>=len(fresh)
            db.execute('INSERT OR REPLACE INTO full_sources VALUES(?,?,?)',(path,source['stamp'] if complete else None,total if complete else 0))
    return len(fresh)


def segments(db,sid,offset,query='',semantic=True):
    if type(offset) is not int or offset<0:raise ValueError('无效的分段位置')
    if not semantic: query=''
    sources=db.execute('SELECT path,title,stamp FROM catalog_v5 WHERE sid=? ORDER BY updated DESC,path',(sid,)).fetchall()
    if not sources:return dict(total=0,hits=[],encoded=False)
    known={}
    if indexed(db) and saved_model(db)==FILES[MODEL]:
        for s in sources:known[s['path']]=db.execute('SELECT stamp,segments FROM full_sources WHERE path=? AND stamp IS NOT NULL',(s['path'],)).fetchone()
    source=next((s for s in sources if known.get(s['path']) and known[s['path']][0]==s['stamp']),None)
    messages=db.execute("SELECT ref,role,body,occurred FROM messages WHERE path=? AND role IN ('user','assistant','document') ORDER BY id",((source or sources[0])['path'],)).fetchall()
    if not source:
        source=sources[0]
        # A changed session is encoded again by the same refresh that noticed the change, with new numbers for its passages.
        if known.get(source['path']) and (model_folder()/'model_quantized.onnx').is_file():return dict(total=0,hits=[],encoded=False)
        title=(source['title'] or '').strip()[:180]
        found=[dict(reference='',role='title',turn=0,offset=0,quote=title,time=None)] if title else []
        for turn,row in enumerate(messages,1):
            found.extend(dict(reference=row['ref'],role=row['role'],turn=turn,offset=pos,quote=quote,time=row['occurred'] or None)
                         for pos,quote in plain_passages(row['body'] or ''))
        return dict(total=len(found),hits=[dict(slot=slot,**hit) for slot,hit in enumerate(found)][offset:offset+12],encoded=False,
                    error='尚未建立语义索引，按原文顺序展示' if query else '')
    fields='p.slot,p.ref AS reference,p.role,p.turn,p.pos AS offset,v.quote'
    sql=f'SELECT {fields} FROM full_passages p JOIN full_vectors v ON v.id=p.vid WHERE p.path=?'
    error=''
    if query and semantic:
        try:
            import numpy as np
            vec=query_vector(embed,model_folder(),query)
            db.create_function('segment_score',1,lambda blob:float(np.dot(np.frombuffer(blob,dtype='<f4'),vec)))
        except Exception as exc:
            query=''
            error=f'模型不可用，按原文顺序展示：{explain(exc)}'
    sql+=' ORDER BY '+('segment_score(v.vector) DESC,' if query else '')+'p.slot LIMIT 12 OFFSET ?'
    hits=[dict(r) for r in db.execute(sql,(source['path'],offset))]
    for hit in hits:hit['time']=messages[hit['turn']-1]['occurred'] or None if hit['turn'] else None
    return dict(total=known[source['path']][1],hits=hits,encoded=True,error=error)


# Vectors of the last index this process searched, one byte per number. They decide which passages are worth an exact
# score, so the answers stay those of the stored vectors. The arrays can be longer than count, which leaves room to grow.
Matrix = namedtuple('Matrix','file removed last count ids rows scale')
_matrix = None
_too_big = None
_filling = threading.Lock()


def packed(rows):
    import numpy as np
    scale=np.maximum(np.abs(rows).max(axis=1),1e-12)/127
    return np.rint(rows/scale[:,None]).astype('i1'),scale


def remembered(db,cancelled=None,fill=True):
    """All vectors as (ids, rows, scale) from memory. None: over the budget, or another search is loading them right now."""
    global _matrix,_too_big
    import numpy as np
    try:limit=int(float(os.getenv('AGENT_MEMORY_VECTOR_CACHE_MB') or 256)*2**20)//(WIDTH+12)
    except ValueError:limit=256*2**20//(WIDTH+12)
    file=db.execute('PRAGMA database_list').fetchone()[2]
    if limit<=0 or not file or not db.execute("SELECT 1 FROM sqlite_master WHERE name='full_vector_removed'").fetchone():return None
    file=(os.path.normcase(file),os.stat(file).st_ino)
    removed=(db.execute('SELECT vectors FROM full_removed').fetchone() or (0,))[0]
    last=db.execute('SELECT max(id) FROM full_vectors').fetchone()[0] or 0
    old=_matrix
    if old and (old.file,old.removed)==(file,removed) and old.count<=limit:
        # Without deletions the ids only grow. The newest common row guards against a restored copy of the index.
        shared=min(last,old.last)
        n=int(np.searchsorted(old.ids[:old.count],shared))
        row=db.execute('SELECT vector FROM full_vectors WHERE id=?',(shared,)).fetchone()
        if n==old.count or old.ids[n]!=shared or not row or (packed(np.frombuffer(row[0],'<f4').reshape(1,-1))[0]!=old.rows[n]).any():old=None
        elif last<=old.last:return old.ids[:n+1],old.rows[:n+1],old.scale[:n+1]
    else:old=None
    if not fill or _too_big==(file,removed,last,limit):return None
    start,since=(old.count,old.last) if old else (0,0)
    size=start+last-since
    if size>limit:size=db.execute('SELECT count(*) FROM (SELECT DISTINCT vid FROM full_passages)').fetchone()[0]
    if size>limit:
        _too_big=(file,removed,last,limit)
        return None
    if not _filling.acquire(blocking=False):return None
    try:
        if old and size<=len(old.ids):ids,rows,scale=old.ids,old.rows,old.scale
        else:
            room=min(limit,size+size//8+1024)
            ids,rows,scale=np.empty(room,'<i8'),np.empty((room,WIDTH),'i1'),np.empty(room,'<f4')
            if old:ids[:start],rows[:start],scale[:start]=old.ids[:start],old.rows[:start],old.scale[:start]
        n=start
        for new,block in read_vectors(db,'SELECT id,vector FROM full_vectors WHERE id>? ORDER BY id',(since,),cancelled):
            if n+len(new)>len(ids):return None
            ids[n:n+len(new)]=new
            rows[n:n+len(new)],scale[n:n+len(new)]=packed(block)
            n+=len(new)
        if n:_matrix=Matrix(file,removed,last,n,ids,rows,scale)
        return ids[:n],rows[:n],scale[:n]
    finally:_filling.release()


def read_vectors(db,sql,args=(),cancelled=None):
    import numpy as np
    rows=db.execute(sql,args)
    while batch:=rows.fetchmany(256):
        stop_if(cancelled)
        yield np.array([r[0] for r in batch],'<i8'),np.frombuffer(b''.join(r[1] for r in batch),dtype='<f4').reshape(-1,WIDTH)


def vectors_in(db,vids,cancelled=None):
    return read_vectors(db,'SELECT v.id,v.vector FROM json_each(?) j CROSS JOIN full_vectors v ON v.id=j.value ORDER BY j.key',(json.dumps(vids),),cancelled)


def scored(db,encoded,everything,vector,cancelled=None):
    """(ids, scores, error) in id order for the encoded sessions. A small scope reads only its own vectors."""
    import numpy as np
    count=sum(encoded.values())
    def exact(blocks):
        found=[(ids,np.einsum('ij,j->i',rows,vector)) for ids,rows in blocks]
        ids,scores=map(np.concatenate,zip(*found)) if found else (np.empty(0,'<i8'),np.empty(0,'<f4'))
        return ids,scores,0
    if not everything and (count<=4096 or count*4<=db.execute('SELECT count(*) FROM full_passages').fetchone()[0] and not remembered(db,fill=False)):
        return exact(vectors_in(db,[r[0] for r in db.execute('SELECT DISTINCT p.vid FROM json_each(?) j CROSS JOIN full_passages p ON p.path=j.value ORDER BY p.vid',(json.dumps(list(encoded)),))],cancelled))
    ready=remembered(db,cancelled)
    if not ready:return exact(read_vectors(db,'SELECT id,vector FROM full_vectors ORDER BY id',(),cancelled))
    ids,rows,scale=ready
    scores=np.empty(len(ids),'<f4')
    for i in range(0,len(ids),256):                    # small enough to stay in the processor cache
        if not i%16384:stop_if(cancelled)
        np.einsum('ij,j->i',rows[i:i+256].astype('<f4'),vector,out=scores[i:i+256])
    # Rounding moves each of the 384 numbers by half a step at most, and the query has length 1 (Cauchy-Schwarz).
    return ids,scores*scale,scale*(.5*WIDTH**.5)+1e-5


def best_first(db,ids,scores,error,least,vector,cancelled=None):
    """(id, exact score) from the best to the worst down to `least`; equal scores in id order."""
    import numpy as np
    if type(error) is int:
        likely=np.flatnonzero(scores>=least)
        for n in likely[np.argsort(-scores[likely],kind='stable')]:yield int(ids[n]),float(scores[n])
        return
    high=scores+error
    likely=np.flatnonzero(high>=least)
    likely=likely[np.argsort(-high[likely],kind='stable')]
    waiting=[]
    for start in range(0,len(likely),512):
        vids=sorted(ids[likely[start:start+512]].tolist())
        for found,rows in vectors_in(db,vids,cancelled):
            waiting.extend((-score,vid) for vid,score in zip(found.tolist(),np.einsum('ij,j->i',rows,vector).tolist()) if score>=least)
        waiting.sort()
        # Nothing that has not been read can score higher than this.
        rest=float(high[likely[start+512]]) if start+512<len(likely) else -1
        ready=sum(-score>rest for score,_ in waiting)
        for score,vid in waiting[:ready]:yield vid,-score
        waiting=waiting[ready:]


def retrieve(db,query,chat='',paths=None,since=None,until=None,cancelled=None):
    """Best passage per allowed session. The relevance floor and the limit of 60 sessions never see any other session."""
    if not indexed(db):return {},'尚未建立全文分段索引'
    if not (model_folder()/'model_quantized.onnx').is_file():return {},'未找到本地模型'
    if saved_model(db)!=FILES[MODEL]:return {},'语义模型已更换，刷新后会重新建立索引'
    with snapshot(db):
        usable=dict(db.execute('''SELECT i.path,i.segments FROM full_sources i JOIN sources s ON s.path=i.path AND s.stamp=i.stamp
            WHERE i.segments>0 AND s.sid<>?''',(chat or '',)).fetchall())
        encoded=usable if paths is None else {path:usable[path] for path in paths if path in usable}
        if not encoded:return {},'尚无已编码片段' if paths is None or paths else ''
        vector=query_vector(embed,model_folder(),query)
        ids,scores,error=scored(db,encoded,len(encoded)==len(usable),vector,cancelled)
        if not len(ids):return {},'尚无已编码片段'
        likely=best_first(db,ids,scores,error,.35,vector,cancelled)
        sql="""SELECT p.vid,p.path,p.slot,p.ref,p.role,p.turn,p.pos,v.quote FROM json_each(?) j
            CROSS JOIN full_passages p ON p.vid=j.value JOIN full_vectors v ON v.id=p.vid"""
        args=()
        if since is not None or until is not None:
            args=(max(1,since or 1),2**62 if until is None else until)*2
            sql+=""" JOIN sources s ON s.path=p.path WHERE CASE WHEN p.ref='' THEN s.updated BETWEEN ? AND ? ELSE EXISTS(SELECT 1 FROM messages m
                WHERE m.path=p.path AND m.ref=p.ref AND coalesce(nullif(m.occurred,0),s.updated) BETWEEN ? AND ?) END"""
        sql+=" ORDER BY j.key,(p.ref=''),p.slot,p.path"
        best={}
        floor=.35
        while batch:=dict(islice(likely,256)):
            stop_if(cancelled)
            for vid,path,slot,ref,role,turn,pos,quote in db.execute(sql,(json.dumps(list(batch)),*args)):
                score=batch[vid]
                if score<floor:return best,''
                if path in encoded and path not in best:
                    best[path]=dict(score=round(score,4),reference=ref,role=role,turn=turn,slot=slot,offset=pos,quote=quote)
                    floor=max(floor,score-.16)
                    if len(best)>=60:return best,''
        return best,''


def explain(exc):
    if isinstance(exc,ImportError):
        hint='请在面板点「下载语义模型」' if os.environ.get('AGENT_MEMORY_HOST') == 'bohrium' else '请运行 install-minilm.ps1'
        return f'缺少语义检索组件 {exc.name or exc}，{hint}'
    return (str(exc) if isinstance(exc,ValueError) else f'{type(exc).__name__}: {exc}')[:200]


def optional(action,*args,**kwargs):
    try:return action(*args,**kwargs)
    except InterruptedError:raise
    except Exception as exc:
        # Embedding is optional; surface its failure without breaking keyword search or reports.
        reason=explain(exc)
        return ({},reason) if action is retrieve else {'error':reason}
