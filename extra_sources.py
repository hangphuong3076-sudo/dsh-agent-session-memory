"""Local exports, small desktop stores, and source coverage."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote
import zipfile
import zlib


def why(exc):
    """The reason in plain words. Technical text stays only for what nobody expected."""
    text=str(exc)
    if isinstance(exc,sqlite3.Error):
        if 'no such' in text:return f'会话库结构不受支持（{text}）'
        if 'locked' in text or 'busy' in text:return '会话库正被占用'
        return f'会话库无法打开或已损坏（{text}）'
    if isinstance(exc,UnicodeError):return '编码不完整，文件可能仍在写入'
    if isinstance(exc,PermissionError):return '文件正被占用或没有读取权限'
    if isinstance(exc,(FileNotFoundError,NotADirectoryError)):return '文件或目录不可用'
    if isinstance(exc,ImportError):return f'缺少组件 {exc.name or text}'
    if isinstance(exc,json.JSONDecodeError):return '内容不是完整的 JSON'
    return text or type(exc).__name__


def settled(path,stat):
    """Text of a file that did not change while it was read."""
    data=Path(path).read_bytes()
    after=os.stat(path)
    if (after.st_size,after.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns) or len(data)!=stat.st_size:raise OSError('文件正在写入')
    return io.TextIOWrapper(io.BytesIO(data),encoding='utf-8-sig').read()


def identity(source,file):
    """Id and document key of a Markdown export. A ChatGPT export keeps its key, whether it was discovered or lies in a registered folder."""
    ident=hashlib.sha256(file.casefold().encode()).hexdigest()[:24]
    return ident,'chatgpt://md-'+ident if source=='chatgpt' else source+'+md://'+ident


@contextmanager
def readonly(path,timeout=5):
    """The database of another application, opened for reading only."""
    place=Path(unprefixed(path)).absolute().as_posix()
    uri='file://'+quote(('/','')[place.startswith('/')]+place,safe='/:')+'?mode=ro'
    db=sqlite3.connect(uri,uri=True,timeout=timeout)
    try:
        try:db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
        except sqlite3.OperationalError as exc:
            wal=Path(str(path)+'-wal')
            # Without its -shm file a WAL database may refuse a read-only connection. The main file is complete only while no log waits.
            if exc.sqlite_errorcode&255 not in (sqlite3.SQLITE_CANTOPEN,sqlite3.SQLITE_READONLY) or wal.is_file() and wal.stat().st_size:raise
            db.close()
            db=sqlite3.connect(uri+'&immutable=1',uri=True,timeout=timeout)
        db.row_factory=sqlite3.Row
        yield db
    finally:db.close()


@contextmanager
def writing():
    """A failure of our own index is not the fault of the client being read. It ends the whole pass."""
    try:yield
    except sqlite3.Error as exc:raise RuntimeError(f'索引写入失败：{exc}') from exc


class Scan:
    """One pass over a source. What was indexed before disappears only after a pass that saw everything."""

    def __init__(self,source,db,store,remove,report=None,guard=None):
        from index_admin import index_since
        self.source,self.db,self.store,self.remove,self.report=source,db,store,remove,report
        self.guard=guard
        self.since=index_since(db);self.older=0;self.older_keys=set()
        self.known=dict(db.execute('SELECT path,stamp FROM sources WHERE path LIKE ?',(source+'://%',)))
        self.operations=dict(db.execute('SELECT path,stamp FROM operation_sources WHERE path LIKE ?',(source+'://%',)))
        self.live=set();self.indexed=set(self.known)
        self.failed=self.skipped=self.changed=0
        self.reasons={}
        self.gaps=[];self.missing=[]    # why the list of sessions may be incomplete, and which contents are awaited

    def outside(self,key,updated_ms):
        if not self.since or key in self.known or not updated_ms or updated_ms>=self.since:
            return False
        if key not in self.older_keys:
            self.older_keys.add(key);self.older+=1
        return True

    def fail(self,exc):
        # A locked database would make every further session wait again.
        if isinstance(exc,sqlite3.OperationalError) and 'locked' in str(exc):raise exc
        self.failed+=1
        self.reasons[why(exc)]=1

    def reason(self):
        return '、'.join([*self.reasons][:3])

    def stale(self,key,stamp,operation_stamp=None):
        """Mark a session as present and tell whether it has to be read."""
        self.live.add(key)
        return self.known.get(key)!=stamp or self.operations.get(key)!=(operation_stamp or stamp)

    def references(self,key):
        with writing():return {r[0] for r in self.db.execute("SELECT ref FROM messages WHERE path=? AND role!='metadata'",(key,))}

    def emptied(self,key,stamp):
        """A log that suddenly holds no message is believed when the next pass finds it unchanged."""
        if self.operations.get(key)=='empty:'+stamp or not self.references(key):return False
        with writing(),self.db:self.db.execute('INSERT OR REPLACE INTO operation_sources VALUES(?,?)',(key,'empty:'+stamp))
        return True

    def save(self,key,stamp,sid,cwd,title,updated,rows,operations,operation_stamp=None,again=False):
        if self.guard:self.guard()
        if self.known.get(key)==stamp and not again:
            from memory import store_operations
            with writing(),self.db:store_operations(self.db,key,operation_stamp or stamp,operations)
            return
        with writing():self.store(self.db,key,stamp,sid,cwd or '',title,updated,rows,operations,*([operation_stamp] if operation_stamp else []))
        self.indexed.add(key)
        self.changed+=1

    def absent(self,note):
        """The client is not there. After it was indexed once, that is a failure and nothing is removed."""
        if self.known:return self.close('failed',note.replace('未发现','未找到')+'，读取失败；保留上次内容')
        return self.close('absent',note)

    def broken(self,exc):
        return self.close('failed','读取失败：'+why(exc)+('；保留上次内容' if self.known else ''))

    def finish(self,note):
        if self.guard:self.guard()
        gone=[] if self.gaps else sorted(self.known.keys()-self.live)
        if gone:
            with writing(),self.db:
                for key in gone:self.remove(self.db,key)
            self.indexed.difference_update(gone)
            self.changed+=len(gone)
        problems=[f'{self.failed} 个会话读取失败（{self.reason()}），保留上次内容'] if self.failed else []
        if self.skipped:problems.append(f'{self.skipped} 条记录解析失败，已跳过')
        problems+=[gap+'，未清理旧会话' for gap in self.gaps]
        return self.close('partial' if problems else 'ok','；'.join([note,*problems]))

    def close(self,state,note):
        if self.older:
            from index_admin import index_days
            note+=f'；另有 {self.older} 个早于 {index_days(self.db)} 天的会话未索引'
        if self.report:
            args=(self.source,state,note,len(self.indexed),self.failed+self.skipped)
            self.report(*args,self.older) if self.older else self.report(*args)
        return note


def shell_folders(home):
    usual=[home/'Downloads',home/'Documents',home/'Desktop']
    if os.getenv('AGENT_MEMORY_USER_DIR') or os.name!='nt' or Path(home)!=Path.home():return usual
    import winreg
    folders=[]
    for name,fallback in zip(('{374DE290-123F-4565-9164-39C4925E467B}','Personal','Desktop'),usual):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                folder=Path(os.path.expandvars(winreg.QueryValueEx(key,name)[0]))
        except (OSError,TypeError,ValueError):folder=fallback
        folders.append(folder if folder.is_absolute() else fallback)
    return folders


MAX_ZIP_MEMBERS=2000
MAX_ZIP_MEMBER_BYTES=200*1024*1024
MAX_ZIP_TOTAL_BYTES=500*1024*1024


def _read_zip_member_bounded(z,member,limit):
    chunks=[];total=0
    with z.open(member) as stream:
        while True:
            chunk=stream.read(1024*1024)
            if not chunk:break
            total+=len(chunk)
            if total>limit:raise OSError('ZIP 解压内容超过安全上限')
            chunks.append(chunk)
    return b''.join(chunks)


def chatgpt(home,db,store,remove,report=None,progress=None):
    from origins import import_chatgpt
    scan=Scan('chatgpt',db,store,remove,report)
    files={}
    zips=set()
    roots=set(shell_folders(home))
    extra=os.environ.get('AGENT_MEMORY_CHATGPT_EXPORTS')
    if extra:roots.add(Path(extra))
    export_name=re.compile(r'chatgpt-export.*\.md|conversations(?:[\s_-]*\(?\d+\)?)?\.json',re.I|re.S)
    zip_name=re.compile(r'(?:chatgpt|export|conversations).*\.zip',re.I|re.S)
    export_dir=re.compile(r'chatgpt|export',re.I)
    dirs=set()
    def add_tree(folder,depth):
        if depth<=0:return
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_dir() and not entry.name.startswith('.'):
                        child=Path(entry.path);dirs.add(child);add_tree(child,depth-1)
        except (FileNotFoundError,NotADirectoryError):
            return
        except OSError as exc:
            scan.fail(exc)
    def collect(folder):
        found=[]
        try:
            with os.scandir(folder) as entries:
                for f in entries:
                    if not f.is_file():continue
                    if export_name.fullmatch(f.name):
                        found.append((f.path,'file',None))
                    elif f.name.lower().endswith('.zip') and (zip_name.fullmatch(f.name) or export_dir.search(folder.name)):
                        try:st=os.stat(f.path)
                        except OSError as exc:scan.fail(exc);continue
                        zips.add(f.path)
                        try:
                            with zipfile.ZipFile(f.path) as z:
                                infos=z.infolist()
                                matching=[info for info in infos if not info.is_dir() and info.filename.lower().endswith('.json')
                                          and export_name.fullmatch(info.filename.rsplit('/',1)[-1])]
                                if len(matching)>MAX_ZIP_MEMBERS:
                                    scan.fail(OSError(f'ZIP 对话 JSON 成员数超过上限（{len(matching)} > {MAX_ZIP_MEMBERS}）'))
                                    continue
                                for info in matching:
                                    if info.file_size>MAX_ZIP_MEMBER_BYTES:
                                        scan.fail(OSError(f'ZIP 内导出文件过大（超过 {MAX_ZIP_MEMBER_BYTES//(1024*1024)} MB 上限）'))
                                        continue
                                    found.append((f'{f.path}::{info.filename}','zip',{'path':f.path,'stat':st,'member':info.filename,'size':info.file_size,'crc':info.CRC}))
                        except (OSError,zipfile.BadZipFile) as exc:scan.fail(exc)
        except (FileNotFoundError,NotADirectoryError):
            return []
        except OSError as exc:
            scan.fail(exc)
            return []
        return found
    for base in roots:
        dirs.add(base);dirs.add(base/'ChatGPT')
        try:
            with os.scandir(base) as entries:
                # Browser exports extracted by Explorer usually live one folder below Downloads.
                for entry in entries:
                    if entry.is_dir() and export_dir.search(entry.name):
                        child=Path(entry.path);dirs.add(child);add_tree(child,2)
        except (FileNotFoundError,NotADirectoryError):
            pass
        except OSError as exc:
            scan.fail(exc)
        add_tree(base/'ChatGPT',2)
    for folder in dict.fromkeys(dirs):
        for name,kind,meta in collect(folder):
            if kind=='file':
                try:files[name]={'kind':'file','path':name,'stat':os.stat(name)}
                except OSError as exc:scan.fail(exc)
            else:files[name]={'kind':'zip',**meta}
    db.execute('CREATE TABLE IF NOT EXISTS chatgpt_files(path TEXT PRIMARY KEY, stamp TEXT)')
    known=dict(db.execute('SELECT path,stamp FROM chatgpt_files'))
    # The oldest export comes first: when two exports hold the same conversation, the newer file wins.
    ordered=sorted(files.items(),key=lambda f:(f[1]['stat'].st_mtime_ns,f[0]))
    single_json=len(ordered)==1 and (ordered[0][1]['kind']=='zip' or Path(ordered[0][0]).suffix.lower()!='.md')
    zip_bytes_read={}
    def on_conversation(done,total):
        if progress:progress(dict(phase='scan',source='chatgpt',done=done,total=total,unit='conversation'))
    for number,(path,entry) in enumerate(ordered,1):
        if progress and not single_json:progress(dict(phase='scan',source='chatgpt',done=number-1,total=len(ordered)))
        markdown=entry['kind']=='file' and Path(path).suffix.lower()=='.md'
        stamp=(f"zip:{entry['size']}:{entry['crc']}:{entry['stat'].st_size}:{entry['stat'].st_mtime_ns}"
               if entry['kind']=='zip' else f"{entry['stat'].st_size}:{entry['stat'].st_mtime_ns}")
        previous=known.get(path,'').split(';')
        unchanged=previous[0]==stamp
        try:was_days,was_older=int(previous[1]),int(previous[2])
        except (IndexError,ValueError):was_days=was_older=None
        from index_admin import index_days
        days=index_days(db)
        not_wider=was_days is not None and (was_days==0 or days!=0 and days<=was_days)
        ident,key=identity('chatgpt',path)
        if unchanged and not_wider:
            scan.older+=was_older or 0
            if progress and not single_json:progress(dict(phase='scan',source='chatgpt',done=number,total=len(ordered)))
            continue
        if unchanged and not was_older:
            if progress and not single_json:progress(dict(phase='scan',source='chatgpt',done=number,total=len(ordered)))
            continue
        sid='md-'+ident
        try:
            file_older=0
            if markdown and scan.outside(key,entry['stat'].st_mtime_ns//1_000_000):
                file_older=1
            else:
                if entry['kind']=='zip':
                    used=zip_bytes_read.get(entry['path'],0)
                    remaining=MAX_ZIP_TOTAL_BYTES-used
                    if remaining<=0:raise OSError('ZIP 解压总大小超过安全上限')
                    try:
                        with zipfile.ZipFile(entry['path']) as z:raw=_read_zip_member_bounded(z,entry['member'],min(MAX_ZIP_MEMBER_BYTES,remaining))
                    except OSError as exc:
                        if '安全上限' in str(exc):raise
                        raise OSError('ZIP 文件无法读取或已损坏') from exc
                    except (zipfile.BadZipFile,RuntimeError,NotImplementedError,zlib.error) as exc:raise OSError('ZIP 文件无法读取或已损坏') from exc
                    zip_bytes_read[entry['path']]=used+len(raw)
                    after=os.stat(entry['path'])
                    if (after.st_size,after.st_mtime_ns)!=(entry['stat'].st_size,entry['stat'].st_mtime_ns):raise OSError('文件正在写入')
                    txt=io.TextIOWrapper(io.BytesIO(raw),encoding='utf-8-sig').read()
                else:txt=settled(path,entry['stat'])
                if markdown:
                    # The exporter uses blockquotes both for prompts and quoted material inside replies.
                    if not txt.strip() and scan.emptied(key,stamp):raise ValueError('文件突然变为空')
                    heading=next((line[2:].strip() for line in txt.splitlines()[:4] if line.startswith('# ')),Path(path).stem)
                    store(db,key,stamp,'chatgpt:'+sid,'',heading,int(entry['stat'].st_mtime*1000),[('file','document',txt)] if txt.strip() else [],[])
                    scan.indexed.add(key)
                else:
                    skipped=[]
                    result=import_chatgpt(db,json.loads(txt),store,skipped,
                                          progress=on_conversation if single_json else None,outside=scan.outside)
                    file_older=result['older']
                    scan.skipped+=len(skipped)
            with db:db.execute('INSERT OR REPLACE INTO chatgpt_files VALUES(?,?)',
                               (path,f'{stamp};{days};{file_older}'))
        except (OSError,ValueError,TypeError,AttributeError,zipfile.BadZipFile,RuntimeError,NotImplementedError,EOFError,zlib.error) as exc:scan.fail(exc)
        if progress and not single_json:progress(dict(phase='scan',source='chatgpt',done=number,total=len(ordered)))
    from memory import store_operations
    for key,stamp in db.execute("""SELECT s.path,s.stamp FROM sources s LEFT JOIN operation_sources o ON o.path=s.path
            WHERE s.path LIKE 'chatgpt://%' AND o.stamp IS NOT s.stamp AND coalesce(o.stamp,'') NOT LIKE 'empty:%'""").fetchall():
        with db:store_operations(db,key,stamp,[])
    note=f'本机发现 {len(files)} 份导出；支持从侧栏补充导入 JSON'
    zip_members=sum(1 for entry in files.values() if entry['kind']=='zip')
    if zip_members:note+=f'（含 ZIP 内 {zip_members} 份）'
    elif zips:note+=f'；发现 {len(zips)} 份 ZIP 但未找到可读取的 conversations JSON'
    def gone(path):
        if '::' in path:
            return not os.path.lexists(path.partition('::')[0])
        return path not in files and not os.path.lexists(path) and (path[-3:].lower()!='.md' or identity('chatgpt',path)[1] in scan.indexed)
    moved=sum(path not in files and gone(path) for path in known)
    if moved:note+=f'；{moved} 份来源文件已移走，内容作为历史快照保留'
    if scan.failed:note+=f'；{scan.failed} 份读取失败（{scan.reason()}），保留上次内容'
    if scan.skipped:note+=f'；{scan.skipped} 个会话解析失败，已跳过'
    # An export stays searchable after its file was moved, so nothing is removed here.
    return scan.close('partial' if scan.failed or scan.skipped else 'ok' if files or scan.indexed else 'absent',note)


def chatlab(home,db,store,remove,report=None):
    from native_sources import operation_status, timestamp, tool_operation
    scan=Scan('chatlab',db,store,remove,report)
    path=home/'.chatlab/ai/conversations.db'
    if not path.is_file():return scan.absent('未发现本地会话库')
    try:
        with readonly(path) as src:
            for sid,title,updated in src.execute('SELECT id,title,updated_at FROM ai_conversation ORDER BY updated_at DESC,id').fetchall():
                key='chatlab://'+str(sid)
                if scan.outside(key,timestamp(updated)):continue
                try:
                    rows=[];block_rows=[];operation_digest=hashlib.sha256()
                    for i,role,body,when,raw_blocks in src.execute(
                            "SELECT id,role,content,timestamp,content_blocks FROM ai_message WHERE conversation_id=? ORDER BY timestamp,id",(sid,)):
                        if role in ('user','assistant') and isinstance(body,str) and body.strip():
                            rows.append((str(i),role,body,timestamp(when)))
                        block_rows.append((raw_blocks,when))
                        operation_digest.update(json.dumps([i,when,raw_blocks],ensure_ascii=False).encode())
                    stamp=hashlib.sha256(json.dumps([title,updated,rows],ensure_ascii=False).encode()).hexdigest()
                    operation_stamp=operation_digest.hexdigest()
                    if not scan.stale(key,stamp,operation_stamp):continue
                    operations=[]
                    for raw_blocks,when in block_rows:
                        if not raw_blocks:continue
                        try:blocks=json.loads(raw_blocks)
                        except (TypeError,ValueError):blocks=[]
                        for block in blocks if isinstance(blocks,list) else []:
                            if not isinstance(block,dict) or block.get('type')!='tool':continue
                            tool=block.get('tool')
                            if not isinstance(tool,dict):continue
                            op=tool_operation(tool.get('name'),tool.get('params'),when,
                                              operation_status(tool.get('status')))
                            if op:operations.append(op)
                except (sqlite3.Error,TypeError,ValueError,AttributeError) as exc:
                    scan.fail(exc)
                    continue
                scan.save(key,stamp,'chatlab:'+str(sid),'',title or '未命名会话',timestamp(updated),rows,operations,operation_stamp)
    except (sqlite3.Error,OSError) as exc:return scan.broken(exc)
    return scan.finish('已扫描本地会话库')


def evoscientist(home,db,store,remove,report=None):
    scan=Scan('evoscientist',db,store,remove,report)
    path=home/'.config/evoscientist/sessions.db'
    if not path.is_file():return scan.absent('未发现本地会话库')
    try:import msgpack
    except ImportError as exc:return scan.broken(exc)
    # Decode only message data. Never instantiate serialized Python classes.
    def extension(code,data):
        if code not in (2,5):return None
        value=msgpack.unpackb(data,raw=False,ext_hook=extension,strict_map_key=False)
        if isinstance(value,list) and len(value)>=3 and isinstance(value[2],dict) and value[1] in ('AIMessage','HumanMessage','ToolMessage'):
            return {**value[2],'role':{'AIMessage':'assistant','HumanMessage':'user','ToolMessage':'tool'}[value[1]]}
        return None
    from native_sources import operation_status, plain, tool_operation, uuid6_timestamp
    try:
        with readonly(path) as src:
            for sid,count,last,last_checkpoint in src.execute("""SELECT thread_id,count(*),max(rowid),max(checkpoint_id) FROM writes
                    WHERE channel='messages' AND checkpoint_ns='' GROUP BY thread_id ORDER BY max(rowid) DESC""").fetchall():
                key=f'evoscientist://{sid}'
                if scan.outside(key,uuid6_timestamp(last_checkpoint)):continue
                stamp=f'{count}:{last}:{last_checkpoint}'
                if not scan.stale(key,stamp):continue
                rows=[];seen=set();updated=0
                operations=[];calls={};broken=0
                for row,blob,checkpoint in src.execute("""SELECT rowid,value,checkpoint_id FROM writes WHERE thread_id=?
                      AND channel='messages' AND type='msgpack' AND checkpoint_ns='' ORDER BY rowid""",(sid,)).fetchall():
                    try:
                        unpacked=msgpack.unpackb(blob,raw=False,ext_hook=extension,strict_map_key=False)
                        when=uuid6_timestamp(checkpoint)
                        updated=max(updated,when)
                        for n,m in enumerate(unpacked if isinstance(unpacked,list) else [unpacked]):
                            if not isinstance(m,dict):continue
                            if m.get('role')=='assistant':
                                for call in m.get('tool_calls') or []:
                                    if isinstance(call,dict):
                                        calls[call.get('id')]=(call.get('name'),call.get('args'))
                            elif m.get('role')=='tool':
                                name,args=calls.pop(m.get('tool_call_id'),(m.get('name'),{}))
                                op=tool_operation(name,args,when,operation_status(m.get('status')))
                                if op:operations.append(op)
                            if m.get('role') not in ('user','assistant'):continue
                            body=plain(m.get('content'));ident=m.get('id') or f'{row}.{n}'
                            if body.strip() and ident not in seen:
                                seen.add(ident);rows.append((ident,m['role'],body,when))
                    except (msgpack.UnpackException,ValueError,TypeError,AttributeError):broken+=1
                scan.skipped+=broken
                if broken and not rows:
                    scan.fail(ValueError('没有可读取的消息'))
                    continue
                scan.save(key,stamp,f'evoscientist:{sid}','',next((b[:100] for _,r,b,_ in rows if r=='user'),'未命名会话'),updated,rows,operations)
    except (sqlite3.Error,OSError) as exc:return scan.broken(exc)
    return scan.finish('已扫描本地会话库')


def unprefixed(path):
    """Windows also writes E:\\x as \\\\?\\E:\\x. SQLite addresses do not accept that form."""
    path=str(path)
    for prefix,plain in (('\\\\?\\UNC\\','\\\\'),('\\\\?\\','')):
        if path.startswith(prefix):return plain+path[len(prefix):]
    return path


def bohrium_database(home):
    """The live session store. After the user moved the storage, the old file stays behind and only looks usable."""
    chosen=os.environ.get('AGENT_MEMORY_BOHRIUM_DB')
    if chosen:return Path(chosen)
    base=Path(home)/'.bohrium'
    try:root=json.loads((base/'.scix-storage-moved.json').read_text(encoding='utf-8-sig'))['next']['root']
    except (OSError,ValueError,TypeError,KeyError):root=None
    if isinstance(root,str) and root.strip():
        root=Path(unprefixed(root));folder=root/'data/brain-db'
        def written(path):
            # New sessions reach the -wal file first.
            return max(os.stat(f).st_mtime_ns for f in (path,f'{path}-wal') if os.path.exists(f))
        stores=sorted((path for path in folder.glob('*/brain.db') if path.is_file()),key=lambda path:(written(path),str(path)))
        if stores:return stores[-1]
        # An unplugged drive must not bring the outdated store back.
        if folder.is_dir() or not root.is_dir():return folder/'prod/brain.db'
    path=base/'brain.db'
    return path if path.is_file() else None


def bohrium_rows(events,broken=None):
    """Title, messages and tool operations of one session. Each event comes as (seq, type, event)."""
    from native_sources import plain, timestamp, tool_operation
    title='';rows=[];operations=[];calls={}
    for seq,kind,event in events:
        try:
            data=event.get('data') or {}
            if kind=='session/title':
                title=data.get('title') or title
            elif kind=='tool/call':
                calls[data.get('callId')]=(data.get('name'),data.get('arguments'))
            elif kind=='tool/result':
                msg=data.get('message') or {}
                name,args=calls.pop(msg.get('toolCallId') or (msg.get('source') or {}).get('callId'),(None,{}))
                error=msg.get('isError') if isinstance(msg.get('isError'),bool) else None
                if error is None and data.get('error'):
                    error=True
                op=tool_operation(name,args,event.get('time'),error)
                if op:
                    operations.append(op)
            elif kind in ('user/message','assistant/message'):
                role=kind.split('/')[0]
                if role=='user' and (data.get('source') or {}).get('kind')!='user':continue
                body=plain((data.get('message') or data).get('content'))
                if body.strip():rows.append((str(seq),role,body,timestamp(event.get('time'))))
        except (TypeError,ValueError,AttributeError):
            if broken:broken()
    return title if isinstance(title,str) else '',rows,operations


def bohrium_sessions(scan,sessions,read):
    """Index the given sessions, the newest first. `read` returns the events of one session, or None when they are known."""
    from native_sources import timestamp
    def broken():scan.skipped+=1
    for s in sorted(sessions,key=lambda s:(-timestamp(s['updated']),s['id'])):
        key='bohrium://'+s['id']
        stamp=f"{s['updated']}:{s['last_seq']}"
        stale=scan.stale(key,stamp)
        # A fork starts with a copy of its origin. The copy is indexed only when the origin itself is gone.
        cut=s['fork_boundary'] if s['fork'] and isinstance(s['fork_boundary'],int) else None
        origin='bohrium://'+str(s['fork'])
        original=origin in scan.live or bool(scan.gaps) and origin in scan.known
        again=cut is not None and key in scan.known and original==bool(scan.db.execute(
            "SELECT 1 FROM messages WHERE path=? AND role!='metadata' AND CAST(ref AS INTEGER)<=? LIMIT 1",(key,cut)).fetchone())
        if not stale and not again:continue
        try:events=read(s)
        except sqlite3.Error as exc:
            scan.fail(exc)
            continue
        if events is None:
            scan.missing.append(s['id'])
            continue
        if cut is not None and original:events=(e for e in events if e[0]>cut+1 or e[1]=='session/title')
        title,rows,operations=bohrium_rows(events,broken)
        if again and not stale and {r[0] for r in rows}=={r.split('.')[0] for r in scan.references(key)}:continue
        scan.save(key,stamp,'bohrium:'+s['id'],s['workspace'],title or next((r[2][:100] for r in rows if r[1]=='user'),'未命名会话'),
                  timestamp(s['updated']),rows,operations,again=again)


def bohrium(home,db,store,remove,report=None,allow=None,path=None):
    from native_sources import timestamp
    scan=Scan('bohrium',db,store,remove,report)
    try:
        path=Path(path) if path else bohrium_database(home)
        if path is None or not path.is_file():return scan.absent('未发现本地会话库'+(f'（{path}）' if path else ''))
        with readonly(path) as src:
            columns,parts=({row[1] for row in src.execute(f'PRAGMA table_info({table})')} for table in ('sessions','events'))
            lacking=[*({'id','updated_at','workspace_path','parent_session_id'}-columns),*({'session_id','seq','type','data'}-parts)]
            if lacking:return scan.broken(sqlite3.OperationalError('no such column: '+'、'.join(sorted(lacking))))
            # Kind and fork columns came later. An older store has neither maintenance runs nor forks.
            extra=','.join(name if name in columns else 'NULL AS '+name for name in ('kind','fork_session_id','fork_boundary'))
            found=src.execute(f"""SELECT id,updated_at,workspace_path,(SELECT max(seq) FROM events WHERE session_id=s.id) AS last_seq,{extra}
                FROM sessions s WHERE parent_session_id IS NULL"""+('' if allow is None else ' AND id IN (SELECT value FROM json_each(?))'),
                () if allow is None else (json.dumps(sorted(allow)),)).fetchall()
            sessions=[dict(id=s['id'],updated=s['updated_at'],workspace=s['workspace_path'],last_seq=s['last_seq'],fork=s['fork_session_id'],
                           fork_boundary=s['fork_boundary']) for s in found if s['kind']!='maintenance' and isinstance(s['id'],str)
                      and not scan.outside('bohrium://'+s['id'],timestamp(s['updated_at']))]
            scan.live={'bohrium://'+s['id'] for s in sessions}
            def read(s):
                events=[]
                for seq,kind,data in src.execute("""SELECT seq,type,CAST(data AS BLOB) FROM events WHERE session_id=? AND type IN
                        ('user/message','assistant/message','session/title','tool/call','tool/result') ORDER BY seq""",(s['id'],)):
                    try:events.append((seq,kind,json.loads(data)))
                    except (TypeError,ValueError):scan.skipped+=1
                return events
            bohrium_sessions(scan,sessions,read)
    except (sqlite3.Error,OSError) as exc:return scan.broken(exc)
    return scan.finish('已扫描本地会话库')


def ingest_bohrium(db,packet,store,remove,report=None,authority=None):
    """Sessions handed over by the running application. Stamps equal those of the database, so both ways can alternate."""
    from index_store import check_authority
    check_authority(db,authority)
    given,live=packet.get('sessions') or [],packet.get('live') or []
    if not isinstance(given,list) or not isinstance(live,list):raise ValueError('玻尔会话数据格式无效')
    def guarded(*args,**kwargs):
        # Every write of this ingest belongs to the authorization scope it started in.
        check_authority(db,authority)
        return store(*args,authority=authority,**kwargs)
    scan=Scan('bohrium',db,guarded,remove,report,guard=lambda:check_authority(db,authority))
    scan.older=packet.get('older') if type(packet.get('older')) is int and packet['older']>0 else 0
    sessions=[];hidden=set()
    for s in given:
        if not isinstance(s,dict) or not isinstance(s.get('id'),str) or not s['id']:scan.skipped+=1
        elif s.get('kind')=='maintenance' or s.get('parent'):hidden.add(s['id'])
        else:sessions.append({**dict.fromkeys(('updated','workspace','last_seq','fork','fork_boundary','events')),**s})
    scan.live={'bohrium://'+str(sid) for sid in {*live,*(s['id'] for s in sessions)}-hidden}
    def read(s):
        if s['events'] is None:return None
        events=[]
        for e in s['events']:
            if isinstance(e,(list,tuple)) and len(e)==3 and isinstance(e[0],int):events.append(e)
            else:scan.skipped+=1
        return sorted(events,key=lambda e:e[0])
    if not packet.get('complete'):scan.gaps.append('会话列表尚未收齐')
    bohrium_sessions(scan,sessions,read)
    check_authority(db,authority)
    # The host believes that these are indexed already. It has to send them once more.
    if scan.missing:scan.fail(ValueError('等待宿主重新提供'))
    check_authority(db,authority)
    note=packet.get('note')
    scan.finish('已接收玻尔会话'+('；'+note[:200] if isinstance(note,str) and note.strip() else ''))
    return dict(changed=scan.changed,**({'missing':scan.missing} if scan.missing else {}))


# These directories identify installed clients. They do not establish that chat text is available.
DETECTED={
 'trae':('Trae CN','AppData/Roaming/Trae CN/ModularData','已发现客户端；当前未接入其会话数据库'),
 'kimi-desktop':('Kimi 桌面版','AppData/Roaming/kimi-desktop','已发现独立客户端；未接入其云端会话'),
 'chatbox':('Chatbox','AppData/Roaming/xyz.chatboxapp.app','已发现客户端；当前未接入其聊天存储'),
 'antigravity':('Antigravity','.gemini/antigravity','已发现客户端；当前未接入其会话存储'),
 'alma':('Alma','AppData/Roaming/alma','已发现客户端；当前未接入其聊天存储'),
 'hive':('Hive','AppData/Roaming/hive','已发现协作运行库；工作者间消息单独保存在 Hive'),
 'doubao':('豆包','AppData/Roaming/Doubao','已发现客户端；未接入账号聊天历史'),
 'devin':('Devin','AppData/Roaming/Devin','已发现客户端；当前未接入其聊天存储'),
 'mira':('Mira Science','AppData/Roaming/mirascience','已发现客户端；未发现可确认的本地全文入口'),
 'multica':('Multica','AppData/Roaming/Multica','已发现客户端；当前未接入其聊天存储'),
 'cline':('Cline','.cline/data','已发现客户端；当前未接入其聊天存储'),
 'gemini':('Gemini','.gemini','已发现配置；当前未接入其会话存储'),
 'qwen':('Qwen Code','.qwen','已发现配置；当前未接入其会话存储'),
 'stepfun':('阶跃桌面版','AppData/Roaming/stepfun-desktop','已发现客户端；当前未接入其聊天存储'),
}
