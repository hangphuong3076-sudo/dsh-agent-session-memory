"""Read-only ZCode desktop database and local ChatGPT export ingestion."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from extra_sources import Scan, readonly
from native_sources import NAMES, operation_status, timestamp, tool_operation

FRAMEWORKS = {**NAMES, 'dsh': 'DeepSeek Harness', 'zcode': 'ZCode', 'chatgpt': 'ChatGPT'}


def zcode_path():
    return Path(os.environ.get('AGENT_MEMORY_ZCODE_DB') or Path.home()/'.zcode/cli/db/db.sqlite')


def sync_zcode(db, store, remove, report=None, enabled=None):
    if enabled and not enabled('zcode'):
        if report:
            report('zcode', 'disabled', '未启用', 0, 0)
        return '未启用'
    scan = Scan('zcode', db, store, remove, report)
    path = zcode_path()
    if not path.is_file():
        return scan.absent('未发现本地数据库')
    # One damaged JSON value must not end the query for all others.
    field = lambda column, name: f"CASE WHEN json_valid({column}) THEN json_extract({column},'$.{name}') END"
    try:
        with readonly(path) as src:
            sessions = src.execute("""SELECT id,title,directory,time_updated FROM session
                WHERE parent_id IS NULL AND time_deleted IS NULL ORDER BY time_updated DESC,id""").fetchall()
            # WAL-backed databases can change without changing the main file's mtime.
            stamps = dict(src.execute("""SELECT session_id, printf('%d:%d:%d',count(*),max(time_updated),
                max(rowid)) FROM part GROUP BY session_id"""))
            for session in sessions:
                sid = session['id']
                key = f'zcode://{sid}'
                if scan.outside(key,timestamp(session['time_updated'])):
                    continue
                stamp = str(session['time_updated'])+':'+str(stamps.get(sid))
                if not scan.stale(key,stamp):
                    continue
                try:
                    operations=[]
                    for part in src.execute(f"""SELECT sequence,time_created,data FROM part
                        WHERE session_id=? AND {field('data','type')}='tool'
                        ORDER BY sequence,time_created,id""",(sid,)):
                        data=json.loads(part['data'])
                        state=data.get('state') or {}
                        when=(state.get('time') or {}).get('end') or part['time_created']
                        op=tool_operation(data.get('tool'),state.get('input'),when,
                                          operation_status(state.get('status')))
                        if op:
                            operations.append(op)
                    parts = src.execute(f"""SELECT p.id, {field('m.data','role')} AS role,
                        {field('p.data','text')} AS body, p.time_created AS time
                        FROM message m JOIN part p ON p.message_id=m.id AND p.session_id=m.session_id
                        WHERE m.session_id=? AND {field('p.data','type')}='text'
                        AND coalesce({field('p.data','synthetic')},0)=0
                        AND coalesce({field('p.data','ignored')},0)=0
                        ORDER BY m.sequence,m.time_created,m.id,p.sequence,p.time_created,p.id""",(sid,))
                    rows = [(p['id'],p['role'],p['body'],timestamp(p['time'])) for p in parts
                            if p['role'] in ('user','assistant') and isinstance(p['body'],str) and p['body'].strip()]
                    damaged = src.execute("""SELECT (SELECT count(*) FROM part WHERE session_id=?1 AND NOT json_valid(data))+
                        (SELECT count(*) FROM message WHERE session_id=?1 AND NOT json_valid(data))""",(sid,)).fetchone()[0]
                except (sqlite3.Error,TypeError,ValueError,AttributeError) as exc:
                    scan.fail(exc)
                    continue
                scan.skipped+=damaged
                scan.save(key,stamp,f'zcode:{sid}',session['directory'],session['title'] or '',session['time_updated'] or 0,rows,operations)
    except (sqlite3.Error,OSError) as exc:
        return scan.broken(exc)
    return scan.finish('已连接')


def import_chatgpt(db, payload, store, skipped=None, progress=None, outside=None):
    if isinstance(payload,dict) and 'mapping' in payload:
        payload=[payload]
    if not isinstance(payload,list) or not payload:
        raise ValueError('请选择含会话列表的 conversations.json 或分卷 JSON')
    updated=unchanged=0
    def add(item):
        if not isinstance(item,dict) or not isinstance(item.get('mapping'),dict):
            raise ValueError('文件缺少 ChatGPT mapping 会话结构')
        ident=item.get('conversation_id') or item.get('id')
        if not isinstance(ident,str) or not ident:
            raise ValueError('ChatGPT 会话缺少 ID')
        key='chatgpt://'+ident
        title=item.get('title') or '未命名会话'
        ts=timestamp(item.get('update_time') or item.get('create_time'))
        if outside and outside(key,ts):
            return None
        mapping=item['mapping']
        node=item.get('current_node')
        if mapping and node not in mapping:
            leaves=[k for k,v in mapping.items() if not v.get('children')]
            if len(leaves)!=1:
                raise ValueError('无法确定当前会话分支，请使用含 current_node 的导出')
            node=leaves[0]
        chain=[]
        seen=set()
        while node:
            if node not in mapping or node in seen:
                raise ValueError('ChatGPT 消息链不完整')
            seen.add(node)
            data=mapping[node]
            msg=data.get('message') or {}
            role=(msg.get('author') or {}).get('role')
            content=msg.get('content') or {}
            text='\n'.join(p for p in content.get('parts',[]) if isinstance(p,str))
            if role in ('user','assistant') and text.strip() and not (msg.get('metadata') or {}).get('is_visually_hidden_from_conversation'):
                chain.append((node,role,text,timestamp(msg.get('create_time'))))
            node=data.get('parent')
        rows=list(reversed(chain))
        stamp=hashlib.sha256(json.dumps([title,ts,rows],ensure_ascii=False).encode()).hexdigest()
        previous=db.execute('SELECT stamp FROM sources WHERE path=?',(key,)).fetchone()
        if previous and previous[0]==stamp:
            operation_stamp=db.execute('SELECT stamp FROM operation_sources WHERE path=?',(key,)).fetchone()
            if not operation_stamp or operation_stamp[0]!=stamp:
                from memory import store_operations
                with db:
                    store_operations(db,key,stamp,[])
            return False
        store(db,key,stamp,'chatgpt:'+ident,'',title,ts,rows,[])
        return True
    total=len(payload);older=0
    for number,item in enumerate(payload,1):
        if progress:progress(number-1,total)
        try:
            changed=add(item)
        except (ValueError,TypeError,AttributeError):
            # An import by hand reports the damaged chat. Automatic discovery goes on with the others.
            if skipped is None:
                raise
            skipped.append(item)
            continue
        if changed is None:
            older+=1
            continue
        updated+=changed
        unchanged+=not changed
    if progress:progress(total,total)
    if skipped and not updated+unchanged+older:
        raise ValueError('文件中没有可读取的 ChatGPT 会话')
    return dict(updated=updated,unchanged=unchanged,older=older)
