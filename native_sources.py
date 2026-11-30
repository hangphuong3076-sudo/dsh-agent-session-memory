"""Incrementally index the local transcripts of supported desktop agents."""
from extra_sources import DETECTED, chatgpt, chatlab, evoscientist
from contextlib import closing
from datetime import datetime
import io
import json
import os
from pathlib import Path
import sqlite3

import zstandard


NAMES = {'codex':'Codex', 'kimi':'Kimi Code', 'workbuddy':'WorkBuddy', 'claude':'Claude Code',
         'bohrium':'玻尔 Bohrium', 'pi':'Pi', 'openclaw':'OpenClaw', 'chatlab':'ChatLab', 'evoscientist':'EvoScientist'}

# Each glob targets the main transcript and omits tool artifacts and delegated logs.
LAYOUTS = {
    'codex':('.codex',('sessions/*/*/*/rollout-*.jsonl*','archived_sessions/rollout-*.jsonl*')),
    'kimi':('.kimi-code/sessions',('*/*/agents/main/wire.jsonl',)),
    'workbuddy':('.workbuddy/projects',('*/*.jsonl',)),
    'claude':('.claude/projects',('*/*.jsonl',)),
    'pi':('.pi/agent/sessions',('*/*.jsonl',)),
    'openclaw':('.openclaw/agents',('*/sessions/*.jsonl',)),
}


def plain(content):
    if isinstance(content,str):
        return content
    return '\n'.join(p['text'] for p in content or [] if isinstance(p,dict)
                     and str(p.get('type','')).lower() in ('text','input_text','output_text') and isinstance(p.get('text'),str))


def metadata(path, sql):
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        return {r['id']:dict(r) for r in db.execute(sql)}


def timestamp(value):
    if isinstance(value,(int,float)):
        return int(value if value>1e11 else value*1000)
    if value:
        try:
            return int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1000)
        except ValueError:
            pass
    return 0


def tool_operation(tool,args,when=None,reported_error=None,join_command=False):
    if not isinstance(tool,str) or not tool or tool.startswith('memory_'):
        return None
    if isinstance(args,str):
        try:
            args=json.loads(args)
        except ValueError:
            args={'command':args}
    if isinstance(args,list) and join_command:
        args={'command':args}
    target=''
    if isinstance(args,dict):
        for key in ('path','file_path','filePath','command'):
            value=args.get(key)
            if isinstance(value,str):
                target=value
                break
            if key=='command' and join_command and isinstance(value,list):
                target=' '.join(str(part) for part in value)
                break
    return dict(tool=tool,target=target[:240],time=timestamp(when),
                reported_error=reported_error if isinstance(reported_error,bool) else None)


def operation_status(status):
    if status in ('completed','success','succeeded'):
        return False
    if status in ('error','failed','failure'):
        return True
    return None


def lines(path):
    with path.open('rb') as raw:
        stream=zstandard.ZstdDecompressor().stream_reader(raw) if path.suffix=='.zst' else raw
        with io.TextIOWrapper(stream,encoding='utf-8') as reader:
            for i,line in enumerate(reader,1):
                if not line.strip():
                    continue
                yield i,line


def parse_file(source,path,info):
    rows=[]
    operations=[]
    calls={}
    title=info.get('title') or ''
    cwd=info.get('cwd') or ''
    updated=0
    for i,line in lines(path):
        # Skip large Codex tool responses before JSON decoding.
        if source=='codex':
            head=line[:220]
            call_line='"response_item"' in head and any(
                marker in head for marker in ('"function_call"','"custom_tool_call"','"local_shell_call"'))
            if not any(key in head for key in ('"session_meta"','"event_msg"')) and not call_line:
                continue
        o=json.loads(line)
        t=o.get('type')
        role=None
        body=''
        ident=o.get('uuid') or o.get('id') or str(i)
        if source=='codex':
            m=o.get('payload') or {}
            if t=='session_meta':
                if isinstance(m.get('source'),dict) and 'subagent' in m['source']:
                    return [],cwd,title,0
                cwd=cwd or m.get('cwd','')
            if t=='event_msg':
                role={'user_message':'user','agent_message':'assistant'}.get(m.get('type'))
                body=m.get('message')
                if m.get('type')=='item_completed':
                    item=m.get('item') or {}
                    role={'UserMessage':'user','AgentMessage':'assistant'}.get(item.get('type'))
                    if role:
                        ident=item.get('id') or ident
                        body=plain(item.get('content'))
            elif t=='response_item' and m.get('type') in ('function_call','custom_tool_call','local_shell_call'):
                args=m.get('arguments',m.get('input',m.get('command')))
                op=tool_operation(m.get('name') or ('local_shell' if m.get('type')=='local_shell_call' else None),
                                  args,o.get('timestamp'),join_command=True)
                if op:
                    operations.append(op)
        elif source=='kimi':
            if t=='agent.message.appended':
                entry=o.get('message') or {}
                m=entry.get('message') or {}
                role=m.get('role')
                meta=entry.get('meta') or {}
                for call in m.get('toolCalls') or []:
                    if not isinstance(call,dict):continue
                    op=tool_operation(call.get('name'),call.get('arguments'),o.get('timestamp'))
                    if op:operations.append(op)
                if role=='user' and meta.get('source')!='input':
                    continue
                body=plain(m.get('content'))
        elif source=='workbuddy':
            cwd=cwd or o.get('cwd','')
            if t=='ai-title' and not info.get('title'):
                title=o.get('aiTitle') or title
            if t=='message':
                role=o.get('role')
                body=plain(o.get('content'))
            elif t=='function_call':
                calls[o.get('callId')]=(o.get('name'),o.get('arguments'))
            elif t=='function_call_result':
                name,args=calls.pop(o.get('callId'),(o.get('name'),{}))
                op=tool_operation(name,args,o.get('timestamp'),operation_status(o.get('status')))
                if op:
                    operations.append(op)
        else:
            if o.get('isSidechain') or o.get('isMeta'):
                continue
            cwd=cwd or o.get('cwd','')
            if source=='claude':
                msg=o.get('message') or {}
                for block in msg.get('content') or []:
                    if not isinstance(block,dict):
                        continue
                    if block.get('type')=='tool_use':
                        calls[block.get('id')]=(block.get('name'),block.get('input'))
                    elif block.get('type')=='tool_result':
                        name,args=calls.pop(block.get('tool_use_id'),(None,{}))
                        error=block.get('is_error') if isinstance(block.get('is_error'),bool) else None
                        op=tool_operation(name,args,o.get('timestamp'),error)
                        if op:
                            operations.append(op)
            elif source in ('openclaw','pi'):
                msg=o.get('message') or {}
                if msg.get('role')=='assistant':
                    for block in msg.get('content') or []:
                        if isinstance(block,dict) and block.get('type')=='toolCall':
                            op=tool_operation(block.get('name'),block.get('arguments'),o.get('timestamp'))
                            if op:operations.append(op)
            if t=='session_info':
                title=o.get('name') or title
            if t in ('message','user','assistant'):
                m=o.get('message') or {}
                role=m.get('role')
                body=plain(m.get('content'))
        if role in ('user','assistant') and isinstance(body,str) and body.strip():
            occurred=timestamp(o.get('timestamp') or o.get('time'))
            rows.append((ident,role,body,occurred))
            updated=max(updated,occurred)
    return rows,cwd,title,updated,operations


def file_index(source,home,db,store,remove):
    folder,patterns=LAYOUTS[source]
    root=home/folder
    if not root.is_dir():
        return '未发现会话目录'
    index={}
    if source=='codex':
        index=metadata(home/'.codex/state_5.sqlite','SELECT id,cwd,title,source FROM threads')
    elif source=='workbuddy':
        index=metadata(home/'.workbuddy/workbuddy.db','SELECT id,cwd,coalesce(nullif(custom_title,\'\'),title) AS title,deleted_at FROM sessions')
    known=dict(db.execute('SELECT path,stamp FROM sources WHERE path LIKE ?',(source+'://%',)))
    operation_stamps=dict(db.execute('SELECT path,stamp FROM operation_sources WHERE path LIKE ?',(source+'://%',)))
    live=set()
    failed=0
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.suffix not in ('.zst','.jsonl'):continue
            ident=path.stem
            side=None
            if source=='codex':
                ident=path.name.split('.jsonl')[0][-36:]
            elif source=='kimi':
                side=path.parents[2]/'state.json'
                ident=path.parents[2].name.removeprefix('session_')
            elif source=='pi':
                ident=path.stem.rsplit('_',1)[-1]
            info=index.get(ident,{})
            if info.get('deleted_at') is not None or 'subagent' in str(info.get('source','')):
                continue
            key=source+'://'+ident
            live.add(key)
            try:
                stat=path.stat()
                stamp=f"2:{stat.st_mtime_ns}:{stat.st_size}:{info.get('title','')}"
                if side is not None and side.is_file():
                    stamp+=':'+str(side.stat().st_mtime_ns)
                changed=known.get(key)!=stamp
                operations_changed=operation_stamps.get(key)!=stamp
                if not changed and not operations_changed:continue
                if side is not None and side.is_file():
                    info=json.loads(side.read_text(encoding='utf-8-sig'))
                rows,cwd,title,updated,operations=parse_file(source,path,info)
                title=title or next((b[:100] for _,r,b,_ in rows if r=='user'),'未命名会话')
                if changed:
                    store(db,key,stamp,source+':'+ident,cwd or '',title,updated or int(stat.st_mtime*1000),rows,operations)
                else:
                    from memory import store_operations
                    with db:
                        store_operations(db,key,stamp,operations)
            except (OSError,UnicodeError,ValueError,zstandard.ZstdError):
                failed+=1
    with db:
        for key in known.keys()-live:
            remove(db,key)
    return f'已扫描；{failed} 个文件读取失败' if failed else '已扫描本地会话'


def bohrium(home,db,store,remove):
    path=home/'.bohrium/brain.db'
    if not path.is_file():return '未发现本地会话库'
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as src:
        src.row_factory=sqlite3.Row
        src.execute('BEGIN')
        known=dict(db.execute("SELECT path,stamp FROM sources WHERE path LIKE 'bohrium://%'"))
        operation_stamps=dict(db.execute("SELECT path,stamp FROM operation_sources WHERE path LIKE 'bohrium://%'"))
        live=set()
        for s in src.execute("""SELECT s.id,s.updated_at,s.workspace_path,(SELECT max(seq) FROM events WHERE session_id=s.id) last_seq
                              FROM sessions s WHERE s.parent_session_id IS NULL"""):
            key='bohrium://'+s['id']
            live.add(key)
            stamp=f"{s['updated_at']}:{s['last_seq']}"
            changed=known.get(key)!=stamp
            operations_changed=operation_stamps.get(key)!=stamp
            if not changed and not operations_changed:continue
            rows=[];title=''
            operations=[];calls={}
            for e in src.execute("""SELECT seq,type,data FROM events WHERE session_id=? AND type IN
                       ('user/message','assistant/message','session/title','tool/call','tool/result') ORDER BY seq""",(s['id'],)):
                event=json.loads(e['data'])
                data=event.get('data') or {}
                if e['type']=='tool/call':
                    calls[data.get('callId')]=(data.get('name'),data.get('arguments'))
                    continue
                if e['type']=='tool/result':
                    msg=data.get('message') or {}
                    name,args=calls.pop(msg.get('toolCallId') or (msg.get('source') or {}).get('callId'),(None,{}))
                    error=msg.get('isError') if isinstance(msg.get('isError'),bool) else None
                    if error is None and data.get('error'):
                        error=True
                    op=tool_operation(name,args,event.get('time'),error)
                    if op:
                        operations.append(op)
                    continue
                if not changed:
                    continue
                if e['type']=='session/title':
                    title=data.get('title') or title
                    continue
                role=e['type'].split('/')[0]
                if role=='user' and (data.get('source') or {}).get('kind')!='user':continue
                body=plain((data.get('message') or data).get('content'))
                if body.strip():rows.append((str(e['seq']),role,body,timestamp(event.get('time'))))
            if changed:
                store(db,key,stamp,'bohrium:'+s['id'],s['workspace_path'] or '',
                      title or next((r[2][:100] for r in rows if r[1]=='user'),'未命名会话'),
                      timestamp(s['updated_at']),rows,operations)
            else:
                from memory import store_operations
                with db:
                    store_operations(db,key,stamp,operations)
        with db:
            for key in known.keys()-live:remove(db,key)
    return '已扫描本地会话库'


def sync_native(db,store,remove):
    home=Path(os.environ.get('AGENT_MEMORY_USER_DIR') or Path.home())
    coverage={}
    readers={'bohrium':bohrium,'chatlab':chatlab,'evoscientist':evoscientist,'chatgpt':chatgpt}
    for source in [*NAMES,'chatgpt']:
        try:
            if source in readers:
                coverage[source]=readers[source](home,db,store,remove)
            else:
                coverage[source]=file_index(source,home,db,store,remove)
        except (sqlite3.Error,OSError,ValueError,ImportError) as exc:
            coverage[source]='读取失败：'+str(exc)
    for source,(_,folder,note) in DETECTED.items():
        if (home/folder).is_dir():
            coverage[source]=note
    return coverage
