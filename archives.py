"""User-selected local Markdown export folders. Each file represents one exported chat."""
import hashlib
import json
import os
from pathlib import Path

from extra_sources import DETECTED, identity, settled, why
from origins import FRAMEWORKS


def names(db):
    labels={key:v[0] for key,v in DETECTED.items()}
    labels.update(FRAMEWORKS)
    labels.update(db.execute("SELECT source,label FROM archive_folders"))
    return labels


def has(db,table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()


def claims(db):
    # Which registered folder has seen which document. Only this tells whether a missing file was deleted.
    db.execute('CREATE TABLE IF NOT EXISTS archive_files(folder TEXT,key TEXT,file TEXT,stamp TEXT,PRIMARY KEY(folder,key))')


def register(db,args):
    label=args.get('name','').strip()
    value=args.get('folder','').strip()
    folder=Path(value).expanduser()
    if not label or len(label)>60:raise ValueError('请输入 1–60 字的客户端名称')
    if not folder.is_absolute() or str(folder).startswith('\\\\') or not folder.is_dir():
        raise ValueError('请输入本机已有的导出目录的绝对路径')
    folder=folder.resolve()
    source=next((k for k,n in names(db).items() if n.casefold()==label.casefold() or k==label.casefold()),None)
    if source is None:source='local-'+hashlib.sha256(label.casefold().encode()).hexdigest()[:16]
    else:label=names(db)[source]
    existing=db.execute('SELECT source,folder FROM archive_folders WHERE folder=?',(str(folder),)).fetchone()
    if existing and existing[0]!=source:raise ValueError('此目录已经关联到其他来源')
    # The first spelling stays, because claims and states refer to it.
    folder=existing[1] if existing else str(folder)
    with db:
        db.execute('INSERT OR REPLACE INTO archive_folders VALUES(?,?,?)',(folder,source,label))
        # Choosing the folder again is newer than switching its source off. Logs of a known client stay off.
        if source not in FRAMEWORKS and has(db,'source_policy'):db.execute('DELETE FROM source_policy WHERE source=? AND enabled=0',(source,))
    return {'source':source,'folder':folder}


def family(source):
    return 'chatgpt://md-%' if source=='chatgpt' else source+'+md://%'


def inside(folder):
    """Comparable prefix of everything below a folder."""
    return os.path.join(os.path.normcase(folder),'')


def listing(folder):
    """Every Markdown file below the folder with its real path, and every subfolder that could not be read."""
    found=[];errors=[];seen=set();queue=[folder]
    while queue:
        current=queue.pop()
        real=os.path.realpath(current)
        # A junction may lead back to one of its parents.
        if os.path.normcase(real) in seen:continue
        seen.add(os.path.normcase(real))
        try:
            with os.scandir(current) as entries:
                for f in entries:
                    if f.is_dir(follow_symlinks=False):queue.append(f.path)
                    elif f.name.lower().endswith('.md') and f.is_file():
                        found.append((f.path,os.path.realpath(f.path) if f.is_symlink() else os.path.join(real,f.name)))
        except OSError as exc:errors.append((current,exc))
    return found,errors


def withdraw(db,folder,keys,remove):
    """Give up claims. A document goes only when no registered folder claims it any more."""
    removed=0
    for key in keys:
        db.execute('DELETE FROM archive_files WHERE folder=? AND key=?',(folder,key))
        if not db.execute('SELECT 1 FROM archive_folders f JOIN archive_files a ON a.folder=f.folder AND a.key=? LIMIT 1',(key,)).fetchone():
            remove(db,key)
            removed+=1
    return removed


def unclaimed(db,source,folders):
    """Documents that no folder claims. Version 0.9.0 kept them for files that were deleted long ago."""
    keys=[r[0] for r in db.execute('SELECT path FROM sources WHERE path LIKE ? AND path NOT IN (SELECT key FROM archive_files)',(family(source),))]
    if source!='chatgpt' or not keys or not has(db,'chatgpt_files'):return keys
    # Automatic discovery keeps what it found as a snapshot, unless the file lay in a registered folder.
    own=tuple(inside(folder) for folder in folders)
    automatic={identity(source,path)[1] for (path,) in db.execute('SELECT path FROM chatgpt_files') if not os.path.normcase(path).startswith(own)}
    return [key for key in keys if key not in automatic]


def scan(db,raw,source,registered,store,remove):
    """Read one folder and return its state, note, number of documents, failures and whether the listing was complete."""
    from index_admin import index_days, index_since
    claimed=dict(db.execute('SELECT key,stamp FROM archive_files WHERE folder=?',(raw,)))
    known=dict(db.execute('SELECT path,stamp FROM sources WHERE path LIKE ?',(family(source),)))
    operations=dict(db.execute('SELECT path,stamp FROM operation_sources WHERE path LIKE ?',(family(source),)))
    found,errors=listing(raw)
    if errors and errors[0][0]==raw:
        return 'failed','读取失败：'+why(errors[0][1])+('；保留上次内容' if claimed or known else ''),len(claimed),1,False,0
    seen=set();files=[];claim={};failed=0;reason='';older=0;older_keys=set();since=index_since(db)
    def miss(path,exc):
        nonlocal failed,reason
        failed+=1
        reason=reason or f'{os.path.basename(path)}：{why(exc)}'
    for path,real in found:
        owner=next((s for prefix,s,_ in registered if os.path.normcase(real).startswith(prefix)),source)
        ident,key=identity(source,real)
        if owner!=source:
            # The deeper folder belongs to another client. The old document stays until that one has read the file.
            if not db.execute('SELECT 1 FROM sources WHERE path=?',(identity(owner,real)[1],)).fetchone():seen.add(key)
            continue
        seen.add(key)
        claim[key]=path,claimed.get(key) or known.get(key)
        try:files.append((os.stat(path),path,key,ident))
        except OSError as exc:miss(path,exc)
    for stat,path,key,ident in sorted(files,key=lambda f:(-f[0].st_mtime_ns,f[1])):
        stamp=f'{stat.st_size}:{stat.st_mtime_ns}'
        if key not in known and key not in claimed and since and stat.st_mtime_ns//1_000_000<since:
            if key not in older_keys:
                older_keys.add(key);older+=1
            continue
        if known.get(key)==stamp:
            if operations.get(key)!=stamp:
                from memory import store_operations
                with db:store_operations(db,key,stamp,[])
        else:
            try:
                body=settled(path,stat)
                # An editor may empty a file before it writes the new text. The second scan believes it.
                if not body.strip() and claimed.get(key)!='empty:'+stamp and db.execute("SELECT 1 FROM messages WHERE path=? AND role!='metadata' LIMIT 1",(key,)).fetchone():
                    claim[key]=path,'empty:'+stamp
                    raise ValueError('文件突然变为空')
                title=next((l[2:].strip() for l in body.splitlines()[:4] if l.startswith('# ')),Path(path).stem)
                store(db,key,stamp,source+':md-'+ident,'',title,int(stat.st_mtime*1000),[('file','document',body)] if body.strip() else [],[])
            except (OSError,ValueError) as exc:
                miss(path,exc)
                continue
            known[key]=stamp
        claim[key]=path,stamp
    with db:
        db.executemany('INSERT OR REPLACE INTO archive_files VALUES(?,?,?,?)',
                       [(raw,key,path,stamp) for key,(path,stamp) in claim.items() if key in known and claimed.get(key)!=stamp])
        if remove:
            if not errors:withdraw(db,raw,sorted(claimed.keys()-seen),remove)
            for prefix,other,outer in registered:
                if other!=source and inside(raw).startswith(prefix):
                    twice=[r[0] for r in db.execute('SELECT key FROM archive_files WHERE folder=? AND file IN (SELECT file FROM archive_files WHERE folder=?)',(outer,raw))]
                    withdraw(db,outer,twice,remove)
    note=f'{len(claim)} 份 Markdown'
    if older:note+=f'；另有 {older} 份早于 {index_days(db)} 天未读取'
    if failed:note+=f'；{failed} 份读取失败，保留上次内容（{reason}）'
    if errors:note+=f'；{len(errors)} 个子目录读取失败（{why(errors[0][1])}），未清理旧内容'
    return 'partial' if failed or errors else 'ok',note,sum(key in known for key in claim),failed+len(errors),not errors,older


def sync_folders(db,coverage,store,remove=None,report=None,folders=None):
    rows=[tuple(r) for r in db.execute('SELECT folder,source FROM archive_folders').fetchall()]
    if not rows:return coverage
    claims(db)
    chosen=None if folders is None else {os.path.normcase(form) for f in folders for form in (str(f),os.path.realpath(f))}
    registered=sorted(((inside(raw),source,raw) for raw,source in rows),key=lambda r:(-len(r[0]),r[0]))
    off={r[0] for r in db.execute('SELECT source FROM source_policy WHERE enabled=0')} if has(db,'source_policy') else ()
    results={}
    for raw,source in rows:
        if chosen is not None and os.path.normcase(raw) not in chosen:continue
        result=('disabled','未启用',0,0,False,0) if source in off else scan(db,raw,source,registered,store,remove)
        results.setdefault(source,{})[raw]=result
        text=result[1] if source in off else f'{raw} · {result[1]}'
        if coverage.get(source)!=text:coverage[source]='；'.join(filter(None,[coverage.get(source),text]))
        if report:
            report('folder:'+raw,*result[:4],result[5]) if result[5] else report('folder:'+raw,*result[:4])
    for source,parts in results.items():
        own=[raw for raw,s in rows if s==source]
        if remove and all(parts.get(raw,(0,)*5)[4] for raw in own):
            with db:withdraw(db,'',unclaimed(db,source,own),remove)
        if report:summarize(db,source,own,parts,coverage[source],folders is None,report)
    return coverage


def summarize(db,source,own,parts,note,everything,report):
    """One state for a client: all of its folders, and its own logs when there is a reader for them."""
    def stored(name):
        row=db.execute('SELECT state,failed FROM source_state WHERE source=?',(name,)).fetchone() if has(db,'source_state') else None
        return tuple(row) if row else ('never',0)
    states=[(parts[raw][0],parts[raw][3]) if raw in parts else stored('folder:'+raw) for raw in own]
    if source in FRAMEWORKS and has(db,'source_state'):
        native=stored(source)
        # Outside of a full scan the stored state may already blame a folder. Only the next full scan can clear it.
        if not everything and native[0] in ('partial','failed'):return
        if native[0]=='never':note+='；本机会话尚未扫描'
        if native[0] not in ('absent','disabled'):states.append(native)
    kinds={state for state,_ in states}
    state=next(iter(kinds)) if len(kinds)==1 and kinds!={'never'} else 'ok' if kinds<={'ok','absent','disabled'} else 'partial'
    count=db.execute('SELECT count(*) FROM sources WHERE path LIKE ? OR path LIKE ?',(source+'://%',source+'+md://%')).fetchone()[0]
    older=sum(parts[raw][5] for raw in own if raw in parts)
    args=(source,state,note,count,sum(failed or 0 for _,failed in states))
    report(*args,older) if older else report(*args)


def unregister(db,args,remove):
    value=str(args.get('folder') or '').strip()
    rows=[tuple(r) for r in db.execute('SELECT folder,source FROM archive_folders').fetchall()]
    forms={os.path.normcase(value),os.path.normcase(os.path.realpath(value))} if value else ()
    raw,source=next((row for row in rows if os.path.normcase(row[0]) in forms),(None,None))
    if raw is None:raise ValueError('这个目录没有登记过')
    claims(db)
    keys=[r[0] for r in db.execute('SELECT key FROM archive_files WHERE folder=?',(raw,))]
    others=[folder for folder,s in rows if s==source and folder!=raw]
    # Before its first scan by this version the documents of a folder carry no claim.
    loose=unclaimed(db,source,[raw,*others])
    if loose and others:
        rest=tuple(map(inside,others))
        mine={identity(source,real)[1] for _,real in listing(raw)[0] if not os.path.normcase(real).startswith(rest)}
        loose=[key for key in loose if key in mine]
    with db:
        db.execute('DELETE FROM archive_folders WHERE folder=?',(raw,))
        removed=withdraw(db,raw,[*keys,*loose],remove)
        row=db.execute("SELECT value FROM index_meta WHERE key='index_older'").fetchone()
        try:older_by_source=json.loads(row[0]) if row else {}
        except (TypeError,ValueError):older_by_source={}
        folder_older=older_by_source.pop('folder:'+raw,0)
        try:remaining=max(0,int(older_by_source.get(source,0) or 0)-int(folder_older or 0))
        except (TypeError,ValueError):remaining=0
        if remaining:older_by_source[source]=remaining
        else:older_by_source.pop(source,None)
        db.execute("INSERT OR REPLACE INTO index_meta(key,value) VALUES('index_older',?)",
                   (json.dumps(older_by_source,ensure_ascii=False),))
        if has(db,'source_state'):
            db.execute('DELETE FROM source_state WHERE source=?',('folder:'+raw,))
            if not others and source not in FRAMEWORKS:db.execute('DELETE FROM source_state WHERE source=?',(source,))
    return {'removed':removed}
