"""Incrementally index the local transcripts of supported desktop agents."""
from extra_sources import (DETECTED, Scan, bohrium, bohrium_database, bohrium_rows, chatgpt, chatlab, evoscientist,
                           ingest_bohrium, readonly, why)
from datetime import datetime
from fnmatch import fnmatch
from functools import partial
import json
import os
from pathlib import Path
import re
import sqlite3

from index_store import short_stamp
from redact import summarize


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
    with readonly(path) as db:
        return {r['id']:dict(r) for r in db.execute(sql)}


def timestamp(value):
    try:
        if isinstance(value,(int,float)):
            return int(value if value>1e11 else value*1000)
        if value:
            return int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1000)
    except (ValueError,OverflowError,AttributeError,OSError):
        pass
    return 0


def uuid6_timestamp(value):
    from uuid import UUID
    try:
        value = UUID(str(value))
        timestamp = (value.time_low << 28) | (value.time_mid << 12) | (value.time_hi_version & 0xfff)
        return (timestamp - 0x01b21dd213814000) // 10000 if value.version == 6 else 0
    except (ValueError,TypeError,AttributeError):
        return 0


def tool_operation(tool,args,when=None,reported_error=None,join_command=False):
    if not isinstance(tool,str) or not tool or tool.startswith('memory_'):
        return None
    return dict(tool=tool,target=summarize(tool,args,join_command),time=timestamp(when),
                reported_error=reported_error if isinstance(reported_error,bool) else None)


def operation_status(status):
    if status in ('completed','success','succeeded'):
        return False
    if status in ('error','failed','failure'):
        return True
    return None


def decoder():
    """Starts the decoder of one zstd frame, or None when this Python has none. Both libraries work alike here."""
    try:
        from compression import zstd
        return zstd.ZstdDecompressor
    except ImportError:
        pass
    try:
        import zstandard
    except ImportError:
        return None
    return lambda:zstandard.ZstdDecompressor().decompressobj()


def lines(path,issues):
    """Numbered lines of a log as bytes. A compressed log may end inside a frame, then `issues` says so."""
    with path.open('rb') as raw:
        if path.suffix not in ('.zst','.zstd'):
            yield from enumerate(raw,1)
            return
        start=decoder()
        if start is None:
            raise ValueError('读取压缩会话需要 zstandard，请运行：python -m pip install zstandard')
        number=0;rest=[];frame=None
        while block:=raw.read(65536):
            while block:
                frame=frame or start()
                try:
                    text=frame.decompress(block)
                except Exception as exc:
                    raise ValueError('压缩日志已损坏') from exc
                block,frame=(frame.unused_data,None) if frame.eof else (b'',frame)
                *full,last=text.split(b'\n')
                for line in full:
                    number+=1
                    yield number,b''.join((*rest,line,b'\n'))
                    rest=[]
                rest.append(last)
        if any(rest):
            yield number+1,b''.join(rest)
        issues['cut']=frame is not None


class Delegated(Exception):
    """The log belongs to a subagent. Its parent session already tells the story."""


# Codex puts these in front of what the user typed.
CONTEXT=re.compile(r'\s*(?:<(?:environment_context|user_instructions|permissions|instructions|turn_aborted|skill|INSTRUCTIONS)\b|# AGENTS\.md instructions)')


def parse_file(source,path,info,issues=None):
    """What was said and done in one log. A Codex log without event messages is read again for the same words in its response items."""
    before=dict(issues or {})
    result=_parse(source,path,info,issues)
    missing={'user','assistant'}-{r[1] for r in result[0]} if source=='codex' else set()
    if missing:
        if issues is not None:issues.clear();issues.update(before)
        result=_parse(source,path,info,issues,missing)
    return result


def _parse(source,path,info,issues=None,replies=frozenset()):
    issues={} if issues is None else issues
    rows=[]
    operations=[]
    calls={}
    title=info.get('title') or ''
    cwd=info.get('cwd') or ''
    updated=0
    def event(i,o):
        nonlocal title,cwd,updated
        t=o.get('type')
        role=None
        body=''
        ident=o.get('uuid') or o.get('id') or str(i)
        if source=='codex':
            m=o.get('payload') or {}
            if t=='session_meta':
                if isinstance(m.get('source'),dict) and 'subagent' in m['source']:
                    raise Delegated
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
            elif t=='response_item' and m.get('type')=='message' and m.get('role') in replies:
                role=m['role'];ident=m.get('id') or ident
                body=plain(m.get('content'))
                if role=='user' and CONTEXT.match(body or ''):return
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
                    return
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
                return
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
    for i,line in lines(path,issues):
        if not line.strip():
            continue
        # Skip large Codex tool responses before JSON decoding.
        if source=='codex':
            head=line[:900].decode('utf-8','ignore')[:220]
            call_line='"response_item"' in head and any(
                marker in head for marker in ('"function_call"','"custom_tool_call"','"local_shell_call"'))
            if not any(key in head for key in ('"session_meta"','"event_msg"')) and not call_line and not (replies and '"response_item"' in head and '"message"' in head):
                continue
        try:
            event(i,json.loads(line.decode('utf-8-sig')))
        except Delegated:
            return [],cwd,title,0,[]
        except (ValueError,TypeError,AttributeError,KeyError):
            # The last line may still be in the middle of being written.
            if line.endswith(b'\n'):
                issues['skipped']=issues.get('skipped',0)+1
    return rows,cwd,title,updated,operations


def listing(root,patterns):
    """Paths like those of Path.glob, together with every folder that could not be read. Path.glob hides them."""
    found=[];errors=[];opened=missing=0
    for pattern in patterns:
        level=[root];parts=pattern.split('/')
        for n,part in enumerate(parts):
            if '*' not in part:
                level=[folder/part for folder in level]
                continue
            following=[];named=n and '*' not in parts[n-1]
            for folder in level:
                try:
                    with os.scandir(folder) as entries:
                        following+=[folder/e.name for e in entries if fnmatch(e.name,part) and (n==len(parts)-1 or e.is_dir())]
                    opened+=bool(named)
                except OSError as exc:
                    if isinstance(exc,FileNotFoundError) and not os.path.lexists(folder):missing+=bool(named)
                    else:errors.append(exc)
            level=following
        found+=level
    # The third value: the client is installed, but no folder that could hold sessions exists.
    return found,errors,missing and not opened


def file_index(source,home,db,store,remove,report=None,progress=None):
    folder,patterns=LAYOUTS[source]
    root=home/folder
    scan=Scan(source,db,store,remove,report)
    if not root.is_dir():
        return scan.absent('未发现会话目录')
    index={}
    try:
        if source=='codex':
            index=metadata(home/'.codex/state_5.sqlite','SELECT id,cwd,title,source FROM threads')
        elif source=='workbuddy':
            index=metadata(home/'.workbuddy/workbuddy.db','SELECT id,cwd,coalesce(nullif(custom_title,\'\'),title) AS title,deleted_at FROM sessions')
    except (sqlite3.Error,OSError) as exc:
        index=None
        scan.gaps.append(f'会话标题库读取失败（{why(exc)}）')
    paths,errors,hollow=listing(root,patterns)
    if errors:
        scan.gaps.append(f'{len(errors)} 个目录读取失败（{why(errors[0])}）')
    if hollow and scan.known:
        scan.gaps.append('未找到会话目录，读取失败')
    logs=[];lost={}
    # Earlier versions read nothing from some Codex logs. They are read once more although the file is the same.
    silent={r[0] for r in db.execute("SELECT path FROM sources s WHERE path LIKE 'codex://%' AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.path=s.path)")} if source=='codex' else ()
    for path in paths:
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
        info=(index or {}).get(ident,{})
        if info.get('deleted_at') is not None or 'subagent' in str(info.get('source','')):
            continue
        key=source+'://'+ident
        try:
            logs.append((path.stat(),path,key,ident,info,side))
        except OSError as exc:
            # Kimi creates the folder of a session before its log.
            if not (source=='kimi' and isinstance(exc,FileNotFoundError)):lost[key]=exc
    # New chats become searchable first. Of two logs with the same id the newer one counts.
    ordered=sorted(logs,key=lambda log:(-log[0].st_mtime_ns,str(log[1])))
    for number,(stat,path,key,ident,info,side) in enumerate(ordered,1):
        if progress:progress(dict(phase='scan',source=source,done=number-1,total=len(ordered)))
        if key in scan.live:continue
        if scan.outside(key,stat.st_mtime_ns//1_000_000):continue
        stamp=f"{'2r' if key in silent else 2}:{stat.st_mtime_ns}:{stat.st_size}:"
        if index is None:
            # Without the title store an unchanged log keeps its title, and an unknown WorkBuddy log may be a deleted chat.
            scan.live.add(key)
            if (scan.known.get(key) or '').startswith(stamp) or source=='workbuddy' and key not in scan.known:continue
        stamp+=info.get('title') or ''
        if side is not None:
            try:stamp+=':'+str(side.stat().st_mtime_ns)
            except OSError:side=None
        stamp=short_stamp(stamp)
        if not scan.stale(key,stamp):continue
        issues={}
        try:
            if side is not None:
                try:
                    info=json.loads(side.read_text(encoding='utf-8-sig'))
                    if not isinstance(info,dict):raise ValueError
                except ValueError:
                    known=db.execute('SELECT title,cwd FROM sources WHERE path=?',(key,)).fetchone()
                    info=dict(title=known[0],cwd=known[1]) if known else {}
                    issues['skipped']=1
            rows,cwd,title,updated,operations=parse_file(source,path,info,issues)
            if path.stat().st_size<stat.st_size:raise ValueError('日志在读取时被改写')
            if not rows and issues.get('skipped'):raise ValueError('没有可读取的记录')
            if issues.get('cut'):
                from memory import ref
                if not scan.references(key)<={ref(r[0],0,r[2]) for r in rows}:raise ValueError('压缩日志不完整')
            if not rows and scan.emptied(key,stamp):raise ValueError('日志突然变为空')
        except (OSError,ValueError,TypeError,AttributeError,KeyError) as exc:
            scan.fail(exc)
            continue
        scan.skipped+=issues.get('skipped',0)+bool(issues.get('cut'))
        title=title or next((b[:100] for _,r,b,_ in rows if r=='user'),'未命名会话')
        scan.save(key,stamp,source+':'+ident,cwd,title[:200],updated or int(stat.st_mtime*1000),rows,operations)
    if progress and ordered:progress(dict(phase='scan',source=source,done=len(ordered),total=len(ordered)))
    for key in sorted(lost.keys()-scan.live):
        scan.live.add(key)
        scan.fail(lost[key])
    return scan.finish('已扫描本地会话')


def host_managed():
    """The Bohrium host supplies only its currently authorized sessions through ingest."""
    return os.environ.get('AGENT_MEMORY_HOST','dsh') == 'bohrium'


def sync_native(db,store,remove,enabled=None,report=None,progress=None):
    home=Path(os.environ.get('AGENT_MEMORY_USER_DIR') or Path.home())
    coverage={}
    readers={'bohrium':bohrium,'chatlab':chatlab,'evoscientist':evoscientist,'chatgpt':chatgpt}
    for source in [*NAMES,'chatgpt']:
        if enabled and not enabled(source):
            coverage[source]='未启用'
            if report:report(source,'disabled')
            continue
        if source=='bohrium' and host_managed():
            # Ingest already recorded this source's state from the authorized packet; an unconditional
            # "ok" here would overwrite a partial or failed authorization result. Carry that state
            # into the coverage dictionary so summaries and nightly runs keep reporting it.
            row=db.execute("SELECT state,note,documents,failed FROM source_state WHERE source='bohrium'").fetchone()
            state=row['state'] if row and row['state'] in ('ok','partial','failed','never','disabled') else 'never'
            note=(row['note'] if row else '') or ''
            if state in ('partial','failed'):
                coverage[source]=note or '读取失败'
            elif state=='ok':
                coverage[source]=note or '已接收玻尔会话'
            else:
                coverage[source]='等待授权会话'
            older_row=db.execute("SELECT value FROM index_meta WHERE key='index_older'").fetchone()
            try:older=json.loads(older_row[0] or '{}').get(source,0) if older_row else 0
            except (TypeError,json.JSONDecodeError,AttributeError):older=0
            if type(older) is not int or older<1:older=0
            if report:
                values=(source,state,note,(row['documents'] or 0) if row else 0,(row['failed'] or 0) if row else 0)
                report(*values,older) if older else report(*values)
            continue
        try:
            read=readers.get(source) or partial(file_index,source)
            if source in ('bohrium','chatlab','evoscientist'):
                if progress:progress(dict(phase='scan',source=source,done=0,total=1))
                coverage[source]=read(home,db,store,remove,report)
                if progress:progress(dict(phase='scan',source=source,done=1,total=1))
            else:
                coverage[source]=read(home,db,store,remove,report,progress=progress)
        except (OSError,ValueError,ImportError,TypeError,AttributeError,KeyError) as exc:
            # Database errors of a client were handled by its reader. What is left concerns our own index and stops the scan.
            coverage[source]='读取失败：'+why(exc)
            if report:report(source,'failed',coverage[source],0,1)
    for source,(_,folder,note) in DETECTED.items():
        if (home/folder).is_dir():
            coverage[source]=note
    return coverage
