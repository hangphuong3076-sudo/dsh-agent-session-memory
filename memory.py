"""Local DeepSeek Harness desktop session retrieval. Payload and replies are UTF-8 JSON."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from datetime import datetime, timedelta
_vendor=Path(__file__).resolve().parent/'vendor'
_common=_vendor/'common'
if _common.is_dir() and str(_common) not in sys.path:
    sys.path.append(str(_common))
if sys.platform=='win32' and sys.version_info[:2]==(3,12) and 'AMD64' in sys.version:
    folder=_vendor/'cp312-win_amd64'
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.append(str(folder))

import index_store
import personal_vocab
from evidence import read_evidence
from index_store import terms, ref, connect, store_operations


def names(db):
    result = {
        'dsh': 'DeepSeek Harness', 'codex': 'Codex', 'kimi': 'Kimi Code',
        'workbuddy': 'WorkBuddy', 'claude': 'Claude Code', 'bohrium': '玻尔 Bohrium',
        'pi': 'Pi', 'openclaw': 'OpenClaw', 'chatlab': 'ChatLab',
        'evoscientist': 'EvoScientist', 'zcode': 'ZCode', 'chatgpt': 'ChatGPT',
        'trae': 'Trae CN', 'kimi-desktop': 'Kimi 桌面版', 'chatbox': 'Chatbox',
        'antigravity': 'Antigravity', 'alma': 'Alma', 'hive': 'Hive',
        'doubao': '豆包', 'devin': 'Devin', 'mira': 'Mira Science',
        'multica': 'Multica', 'cline': 'Cline', 'gemini': 'Gemini',
        'qwen': 'Qwen Code', 'stepfun': '阶跃桌面版',
    }
    result.update(dict(db.execute('SELECT source,label FROM archive_folders')))
    return result


def short(text, size, offset=0):
    start = max(0, min(offset - size // 4, len(text) - size))
    return text[start:start + size]


def blocks(content):
    if isinstance(content, str):
        return [(0, content)]
    return [(i, part["text"]) for i, part in enumerate(content or [])
            if isinstance(part, dict) and part.get("type") == "text" and part.get("text")]


def read_session(path):
    meta, rows, operations = {}, [], []
    calls = {}
    with contextlib.ExitStack() as stack:
        if path.suffix in (".zstd", ".zst"):
            from native_sources import lines as decoded_lines
            lines = (line.decode("utf-8") for _, line in decoded_lines(path, {}))
        else:
            binary = stack.enter_context(path.open("rb"))
            reader = stack.enter_context(io.TextIOWrapper(binary, encoding="utf-8"))
            lines = iter(reader.readline, '')
        line_no = 0
        for line in lines:
            line_no += 1
            if not line.strip():
                continue
            # DSH runtime and reasoning events can be very large.
            if not any(f'"{typ}"' in line[:240] for typ in
                       ("session", "session/title", "user/message", "assistant/message",
                        "tool/call", "tool/result")):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                if not line.endswith(('\n', '\r')):
                    break
                raise
            kind, data = event.get("type"), event.get("data") or {}
            seq, when = event.get("seq", line_no), event.get("time", 0)
            if kind == "session":
                meta = {**data, **{k: v for k, v in event.items() if k != "data"}}
                if meta.get("delegationDepth", 0) > 0:
                    return {}, [], []
            elif kind == "session/title":
                meta["title"] = data.get("title") or ""
            elif kind in ("user/message", "assistant/message"):
                role = kind.split("/")[0]
                if role == "user" and (data.get("source") or {}).get("kind") != "user":
                    continue
                content = data.get("content") if role == "user" else (data.get("message") or {}).get("content")
                for idx, value in blocks(content):
                    rows.append(dict(reference=ref(seq, idx, value), role=role, text=value, time=when))
            elif kind == "tool/call":
                args = data.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                target = next((args.get(k) for k in ("path", "file_path", "filePath", "command")
                               if isinstance(args, dict) and isinstance(args.get(k), str)), "")
                calls[data.get("callId")] = (data.get("name"), target[:240])
            elif kind == "tool/result":
                msg = data.get("message") or {}
                tool, target = calls.get(msg.get("toolCallId") or data.get("callId"), (None, ""))
                if tool and not tool.startswith("memory_"):
                    error=msg.get("isError")
                    if not isinstance(error,bool):
                        error=data.get("error")
                    if not isinstance(error,bool):
                        error=True if data.get("error") else None
                    operations.append(dict(tool=tool,target=target,time=when,reported_error=error))
    return meta, rows, operations


def files(root):
    selected = {}
    for path in root.glob("*/*/session*.jsonl*"):
        match = re.fullmatch(r"session(?:\.v(\d+))?\.jsonl(\.zstd)?", path.name)
        if match:
            rank = (int(match[1] or 0), bool(match[2]))
            prev = selected.get(path.parent)
            if not prev or rank > prev[0]:
                selected[path.parent] = (rank, path)
    return {str(path) for _, path in selected.values()}


def source_operations(db,sid,offset=0):
    if type(offset) is not int or offset<0:
        raise ValueError('无效的分页位置')
    source=db.execute('SELECT path FROM catalog_v5 WHERE sid=?',(sid,)).fetchone()
    if not source:
        raise ValueError('会话已移出索引，请刷新后重试')
    total=db.execute('SELECT count(*) FROM operations WHERE path=?',(source['path'],)).fetchone()[0]
    rows=db.execute('SELECT time,tool,target,reported_error FROM operations WHERE path=? ORDER BY seq DESC LIMIT 21 OFFSET ?',
                    (source['path'],offset)).fetchall()
    return dict(operations=[dict(time=r['time'] or None,tool=r['tool'],target=r['target'],
                                 reported_error=None if r['reported_error'] is None else bool(r['reported_error']))
                            for r in rows[:20]],total=total,more=len(rows)>20)


def project_root_finder():
    # Cache shared parent directories for this overview. Re-evaluate markers on refresh.
    from functools import lru_cache
    @lru_cache(None)
    def find(folder):
        if folder.parent==folder or str(folder).startswith('\\\\'):
            return ''
        if any((folder/m).exists() for m in ('.git','pyproject.toml','package.json','Cargo.toml')):
            return folder
        return find(folder.parent)
    return lambda cwd: find(Path(cwd)) if cwd and Path(cwd).is_absolute() else ''


def overview(db, coverage, find_roots=True):
    from origins import FRAMEWORKS
    from extra_sources import DETECTED
    rows=db.execute("""SELECT framework, project_key, cwd, substr(max(title),1,200) AS title, count(*) AS sessions,
        max(updated) AS updated FROM catalog_v5 GROUP BY framework,project_key ORDER BY updated DESC,project_key""")
    projects=[]
    labels={(r[0],r[1]):r[2] for r in db.execute("SELECT framework,project_key,label FROM categories")}
    infer=project_root_finder()
    for row in rows:
        project=dict(row)
        key=(row['framework'],row['project_key'])
        label=labels.get(key)
        project['method']='手动归类' if label else '目录归类'
        if label is None:
            repo=infer(row['cwd']) if find_roots else None
            label=repo.name if repo else ''
            if not label and row['cwd'] and index_store.is_absolute_path(row['cwd']):
                label=index_store.path_name(row['cwd'])
                project['method']='工作目录归类'
        project['category']=label
        if not label:
            project['method']='未归类'
        projects.append(project)
    return dict(projects=projects,sessions=sum(p['sessions'] for p in projects),coverage=coverage,
                frameworks={**FRAMEWORKS,**dict(db.execute('SELECT source,label FROM archive_folders'))}, detected={key:name for key,(name,_,_) in DETECTED.items() if key in coverage})


def project_sessions(db, project, offset, framework='dsh'):
    if type(offset) is not int or offset<0:
        raise ValueError("无效的分页位置")
    rows=db.execute("""SELECT sid,substr(title,1,200) AS title,updated,
        (SELECT substr(body,1,360) FROM messages WHERE path=s.path AND role='user' ORDER BY id DESC LIMIT 1) AS request,
        (SELECT substr(body,1,360) FROM messages WHERE path=s.path AND role='assistant' ORDER BY id DESC LIMIT 1) AS reply
        FROM catalog_v5 s WHERE project_key=? AND framework=?
        ORDER BY updated DESC,sid LIMIT 13 OFFSET ?""",(project,framework,offset))
    sessions=[dict(row) for row in rows]
    return dict(sessions=sessions[:12],more=len(sessions)>12)


def set_category(db,args):
    key=(args['framework'],args['project'])
    if not db.execute("SELECT 1 FROM catalog_v5 WHERE framework=? AND project_key=? LIMIT 1",key).fetchone():
        raise ValueError('项目不存在，请刷新')
    label=args['label']
    if not isinstance(label,str) or len(label.strip())>80:
        raise ValueError('请使用 80 字以内的分类名称')
    with db:
        db.execute("INSERT OR REPLACE INTO categories VALUES(?,?,?)",(*key,label.strip()))
        row=db.execute('SELECT payload FROM summary_snapshot WHERE id=1').fetchone()
        if row:
            snapshot=json.loads(row[0])
            for p in snapshot['projects']:
                if (p['framework'],p['project_key'])==key:
                    p.update(category=label.strip(),method='手动归类' if label.strip() else '未归类')
            db.execute('UPDATE summary_snapshot SET payload=? WHERE id=1',(json.dumps(snapshot,ensure_ascii=False),))
    return {'saved':True}


def cached_overview(db):
    row=db.execute('SELECT payload FROM summary_snapshot WHERE id=1').fetchone()
    index=index_store.index_state(db)
    partial=bool(index['failed']) or bool(db.execute('SELECT 1 FROM daily_runs WHERE partial=1 LIMIT 1').fetchone())
    if row:
        snapshot=json.loads(row[0])
        # A snapshot describes one revision. Authorization changes and new ingests must show the
        # current catalog at once, not wait for the next manual or nightly summary.
        if snapshot.get('revision') == index['revision']:
            snapshot['partial']=partial
            return snapshot
    result=overview(db,{},False)
    result['partial']=partial
    return result


_CALL_SIGNATURES = {}


def _call_compatible(function, *args, **kwargs):
    # merged with the sources branch
    import inspect
    key = id(function)
    signature = _CALL_SIGNATURES.get(key)
    if signature is None:
        parameters = inspect.signature(function).parameters
        signature = (set(parameters), any(p.kind == p.VAR_KEYWORD for p in parameters.values()))
        _CALL_SIGNATURES[key] = signature
    names, accepts_kwargs = signature
    if not accepts_kwargs:
        kwargs = {key: value for key, value in kwargs.items() if key in names}
    return function(*args, **kwargs)


def _scan_dsh(db, root, cancelled=None, progress=None, report=None):
    root = Path(root)
    import index_admin
    since = index_admin.index_since(db)
    older = 0
    known = dict(db.execute("SELECT path,stamp FROM sources WHERE path NOT LIKE '%://%'"))
    operation_stamps = dict(db.execute("SELECT path,stamp FROM operation_sources WHERE path NOT LIKE '%://%'"))
    if not root.is_dir():
        failed = bool(known)
        note = '会话目录不可用，保留已索引内容' if failed else '未发现会话目录'
        if report:report('dsh','failed' if failed else 'absent',note,len(known),int(failed))
        else:index_store.record_source(db, 'dsh', 'failed' if failed else 'absent', note, len(known), int(failed))
        return dict(files=0, unreadable_files=int(failed), dsh=note)
    selected, errors = {}, []

    def onerror(exc):
        errors.append(exc)

    for folder, dirs, filenames in os.walk(root, onerror=onerror):
        if cancelled and cancelled():
            raise RuntimeError('检索已取消')
        dirs.sort()
        for filename in filenames:
            match = re.fullmatch(r"session(?:\.v(\d+))?\.jsonl(\.zstd)?", filename)
            if not match:
                continue
            path = Path(folder) / filename
            rank = (int(match[1] or 0), bool(match[2]), filename)
            previous = selected.get(path.parent)
            if not previous or rank > previous[0]:
                selected[path.parent] = (rank, path)
    paths = {str(path) for _, path in selected.values()}
    failed = len(errors)
    file_failures = 0
    file_errors = []
    ordered = sorted(paths, key=lambda value: (_mtime(value), value), reverse=True)
    for number, name in enumerate(ordered, 1):
        if cancelled and cancelled():
            raise RuntimeError('检索已取消')
        path = Path(name)
        try:
            before = path.stat()
            if name not in known and since and before.st_mtime_ns // 1_000_000 < since:
                older += 1
                continue
            stamp = f'{before.st_mtime_ns}:{before.st_size}'
            if known.get(name) == stamp and operation_stamps.get(name) == stamp:
                continue
            meta, messages, operations = read_session(path)
            after = path.stat()
            if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
                raise OSError('文件在读取时发生变化')
            if not meta.get('id'):
                if messages:
                    raise ValueError('缺少会话标识')
                continue
            title = meta.get('title') or next((r['text'][:100] for r in messages if r['role'] == 'user'), '')
            cwd = str(meta.get('cwd') or '')
            updated = max((r['time'] for r in messages if r.get('time') is not None), default=None)
            rows = [(('ref', r['reference']), r['role'], r['text'], r.get('time')) for r in messages]
            store_external(db, name, stamp, meta['id'],
                           cwd, title, updated, rows, operations, stamp)
        except Exception as exc:
            failed += 1
            file_failures += 1
            if 'zstandard' in str(exc).casefold() and not file_errors:
                file_errors.append(str(exc))
        if progress:
            progress(dict(phase='scan', source='dsh', done=number, total=len(paths)))
    if not errors:
        for name in known.keys() - paths:
            index_store.remove_source(db, name)
    note = ('读取失败，保留未确认来源' + ('：' + file_errors[0] if file_errors else '')) if failed else '已完成'
    if older:
        note += f'；另有 {older} 个早于 {index_admin.index_days(db)} 天的会话未索引'
    if report:
        report('dsh','partial' if failed else 'ok',note,max(0,len(paths)-file_failures-older),failed,older)
    else:
        index_store.record_source(db, 'dsh', 'partial' if failed else 'ok', note,
                                  max(0, len(paths) - file_failures - older), failed, older)
    return dict(files=len(paths), unreadable_files=failed, dsh=note)


def _mtime(path):
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return 0


def _refresh_project_roots(db):
    infer = project_root_finder()
    rows = [(cwd, str(root) if (root := infer(cwd)) else '')
            for (cwd,) in db.execute("SELECT DISTINCT cwd FROM sources WHERE cwd IS NOT NULL AND cwd!=''")]
    with db:
        db.executemany('INSERT OR REPLACE INTO project_roots(cwd,root) VALUES(?,?)', rows)


def refresh(db, root, folders=None, cancelled=None, progress=None, authority=None, manual=False):
    index_store.check_authority(db, authority)
    import index_admin
    if not manual and index_admin.paused(db):
        return {'paused': True}
    if folders is not None:
        folders = [str(Path(folder).expanduser().resolve()) for folder in folders]
    coverage = {}
    reported_sources = set()
    try:
        older_by_source=json.loads(index_store._meta(db,'index_older','{}') or '{}')
    except (TypeError,json.JSONDecodeError):
        older_by_source={}
    folder_counts={}
    folder_sources={}
    for folder,source in db.execute('SELECT folder,source FROM archive_folders'):
        value=older_by_source.get('folder:'+folder,0)
        folder_counts[folder]=value if type(value) is int and value>0 else 0
        folder_sources[folder]=source
    older_base={}
    for source in set(folder_sources.values())|set(older_by_source):
        if source.startswith('folder:'):continue
        previous=older_by_source.get(source,0)
        previous=previous if type(previous) is int and previous>0 else 0
        older_base[source]=max(0,previous-sum(count for folder,count in folder_counts.items()
                                              if folder_sources.get(folder)==source))
    base_seen=set();folder_seen=set()
    enabled = lambda source: index_store.source_enabled(db, source)

    def folder_total(source):
        return sum(count for folder,count in folder_counts.items() if folder_sources.get(folder)==source)

    def report(source, state, note='', documents=0, failed=0, older=0):
        reported_sources.add(source)
        if source.startswith('folder:'):
            row=db.execute('SELECT source FROM archive_folders WHERE folder=?',(source[7:],)).fetchone()
            if row:
                folder_counts[source[7:]]=older
                folder_seen.add(row[0])
        else:
            if source not in base_seen and source not in folder_seen:
                older_base[source]=older
            base_seen.add(source)
            older=older_base.get(source,0)+folder_total(source)
        index_store.record_source(db, source, state, note, documents, failed, older)

    with db:
        index_store._set_meta(db, 'last_attempt', int(time.time() * 1000))
    if folders is None:
        if enabled('dsh'):
            coverage.update(_scan_dsh(db, root, cancelled, progress, report))
        else:
            coverage['dsh'] = '未启用'
            report('dsh', 'disabled', '未启用', 0, 0)
        from origins import sync_zcode
        from native_sources import sync_native, DETECTED

        note = _call_compatible(sync_zcode, db, store_external, index_store.remove_source,
                                enabled=enabled, report=report)
        coverage['zcode'] = str(note or '')
        if 'zcode' not in reported_sources:
            state = 'absent' if '未发现' in str(note) else 'partial' if '失败' in str(note) else 'ok'
            report('zcode', state, note)
        native = _call_compatible(sync_native, db, store_external, index_store.remove_source,
                                  enabled=enabled, report=report, progress=progress)
        if isinstance(native, dict):
            coverage.update(native)
            for source, value in native.items():
                # Detection alone is never an indexed source. Registered folders report their own state.
                if source in ('files', 'unreadable_files') or source in DETECTED:
                    continue
                if source not in reported_sources:
                    text = str(value)
                    state = 'absent' if '未发现' in text else 'partial' if '失败' in text else 'ok'
                    report(source, state, text)
    from archives import sync_folders
    folder_result = _call_compatible(sync_folders, db, coverage, store_external,
                                     remove=index_store.remove_source, enabled=enabled,
                                     report=report, folders=folders)
    if isinstance(folder_result, dict):
        coverage.update(folder_result)
    for folder, source, label in db.execute('SELECT folder,source,label FROM archive_folders').fetchall():
        key = 'folder:' + folder
        if key in reported_sources or folders is not None and folder not in folders:
            continue
        note = str(coverage.get(source, ''))
        failed = int('失败' in note)
        documents = db.execute('SELECT count(*) FROM catalog_v5 WHERE framework=?', (source,)).fetchone()[0]
        report(key, 'partial' if failed else 'ok', note, documents, failed)
    # Host-managed Bohrium is ingested before the shared scan, so its partial state is not in the
    # native coverage dictionary. Carry every enabled failed source through to the summary/nightly.
    partial_sources = sorted(row['source'] for row in db.execute('SELECT source,state FROM source_state')
                             if row['state'] in ('partial', 'failed')
                             and index_store.source_enabled(db, row['source']))
    if partial_sources:
        coverage['partial_sources'] = partial_sources
    _refresh_project_roots(db)
    if folders is None:
        if not index_store.index_state(db)['failed']:
            index_store.mark_full_success(db)
    index_store.finish_sync(db, index_store._meta(db, 'revision_pending', '0') == '1')
    try:
        personal_vocab.sync(db)
    except Exception as exc:  # vocabulary failure never breaks scanning or search
        personal_vocab._record_error(db, exc)
    index_store.check_authority(db, authority)
    return coverage


def summarize(db, root, hour, manual=False, cancelled=None, progress=None, authority=None):
    from nightly import BEIJING, run_due
    index_store.check_authority(db, authority)
    import index_admin
    if not manual and index_admin.paused(db):
        return {'paused': True, 'days': 0, 'partial': False, 'failed': []}
    started = datetime.now(BEIJING)
    period = (started.date() if started.hour >= hour else started.date() - timedelta(days=1)).isoformat()
    previous = db.execute('SELECT night FROM summary_snapshot WHERE id=1').fetchone()
    if not manual and previous and previous[0] == period:
        return dict(skipped=True)
    coverage = refresh(db, root, cancelled=cancelled, progress=progress, authority=authority, manual=manual)
    if coverage.get('paused'):
        return {'paused': True, 'days': 0, 'partial': False, 'failed': []}
    result = run_due(db, root, lambda *_: coverage, project_root_finder(), terms, started,
                     hour=0 if manual else hour, authority=authority)
    snapshot = overview(db, coverage)
    snapshot['cutoff'] = started.isoformat()
    snapshot['partial'] = result['partial']
    snapshot['revision'] = index_store.index_state(db)['revision']
    snapshot['undated'] = db.execute(
        "SELECT count(*) FROM messages WHERE occurred IS NULL AND role!='metadata'").fetchone()[0]
    night = period if not manual and not result['partial'] else previous[0] if previous else None
    with db:
        db.execute('INSERT OR REPLACE INTO summary_snapshot VALUES(1,?,?)',
                   (json.dumps(snapshot, ensure_ascii=False), night))
    if index_admin.paused(db):
        result['auto_paused'] = True
    return result


def _indexed_session(db, sid):
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError('请提供会话编号')
    source = db.execute('SELECT * FROM catalog_v5 WHERE sid=? ORDER BY path LIMIT 1', (sid,)).fetchone()
    if not source:
        raise ValueError('会话已移除或不可见，请返回列表刷新')
    return source


def session_page(db, args, cancelled=None):
    """Keep the reader's turn numbers. Only materialize bodies for the requested page."""
    page, who = args.get('page', 1), args.get('who', 'all')
    if type(page) is not int or page < 1:
        raise ValueError('页码从 1 开始，请输入整数')
    if who not in ('all', 'user'):
        raise ValueError('发言范围请选择全部（all）或仅用户（user）')
    sid = args.get('session')
    source = _indexed_session(db, sid)
    budget = 8000
    pages, used, count, chosen = 1, 0, 0, {}
    rows = db.execute("""SELECT id,role,length(body) AS size FROM messages WHERE path=?
        AND role IN ('assistant','user','document') ORDER BY id""", (source['path'],))
    for number, row in enumerate(rows, 1):
        if cancelled and cancelled():
            raise RuntimeError('读取已取消')
        if who == 'user' and row['role'] != 'user':
            continue
        size = min(row['size'], budget)
        if count >= 20 or used + size > budget:
            pages, used, count = pages + 1, 0, 0
        if page == pages:
            chosen[row['id']] = number
        used += size
        count += 1
    if page > pages:
        raise ValueError(f'页码超出范围，当前共 {pages} 页')
    turns = []
    if chosen:
        marks = ','.join('?' for _ in chosen)
        for row in db.execute(f"""SELECT id,role,ref,occurred,body FROM messages WHERE path=?
                AND id IN ({marks}) ORDER BY id""", (source['path'], *chosen)):
            body = row['body']
            turns.append(dict(number=chosen[row['id']], role=row['role'], time=row['occurred'],
                              reference=row['ref'], text=_quote_window(body, 0, budget, args),
                              truncated=len(body) > budget, end_offset=min(len(body), budget),
                              total_chars=len(body)))
    return dict(session=sid, title=source['title'], project=source['cwd'],
                framework=names(db).get(source['framework'], source['framework']),
                page=page, pages=pages, who=who, turns=turns)


def transcript(db, sid, offset=0, reference=None):
    if type(offset) is not int or offset < 0:
        raise ValueError('无效页码')
    source = db.execute('SELECT * FROM catalog_v5 WHERE sid=? ORDER BY path LIMIT 1', (sid,)).fetchone()
    if not source:
        raise ValueError('会话已移除，请返回列表刷新')
    focus_position = None
    if reference:
        hit = db.execute("""SELECT count(*) FROM messages WHERE path=? AND ref=? AND role!='metadata'""",
                         (source['path'], reference)).fetchone()[0]
        if hit:
            position = db.execute("""SELECT count(*) FROM messages WHERE path=? AND role IN ('assistant','user','document')
                AND id < (SELECT id FROM messages WHERE path=? AND ref=? AND role!='metadata' ORDER BY id LIMIT 1)""",
                                  (source['path'], source['path'], reference)).fetchone()[0]
            offset = (position // 20) * 20
            focus_position = position
    rows = db.execute("""SELECT role,body,ref,occurred FROM messages WHERE path=?
        AND role IN ('assistant','user','document') ORDER BY id LIMIT 21 OFFSET ?""",
                      (source['path'], offset)).fetchall()
    try:
        from markdown_it import MarkdownIt
        renderer = MarkdownIt('commonmark', {'html': False, 'linkify': False}).enable('table').disable('image')
        render = renderer.render
    except ImportError:
        import html
        render = lambda text: '<pre>' + html.escape(text) + '</pre>'
    turns = [dict(role=row['role'], markdown=row['body'], reference=row['ref'],
                  time=row['occurred'], html=render(row['body'])) for row in rows[:20]]
    result = dict(title=source['title'], framework=source['framework'], cwd=source['cwd'],
                  offset=offset, more=len(rows) > 20, turns=turns)
    if focus_position is not None:
        result['focus'] = dict(reference=reference, offset=focus_position)
    return result


def _search(db, query, chat='', host='dsh', scope=None, limit=15, sort='relevance', offset=0,
            grouped=False, framework=None, cancelled=None, semantic=True, personal=None):
    from session_search import ranked
    if semantic is None:
        semantic = True
    import index_admin
    if index_admin.model_mode(db) == 'keyword':
        semantic = False
    if not isinstance(query, str):
        raise ValueError('检索词无效')
    allowed_scope = {'exclude', 'frameworks', 'groups', 'cwd', 'sessions', 'since', 'until'}
    if scope is not None and (not isinstance(scope, dict) or set(scope) - allowed_scope):
        raise ValueError('检索范围无效')
    if cancelled and cancelled():
        raise RuntimeError('检索已取消')
    query = query.strip()
    if query and not terms(query):
        raise ValueError('请输入可检索的关键词')
    labels = names(db)
    options = dict(scope=scope, cancelled=cancelled, semantic=semantic, personal=personal)
    result = _call_compatible(
        ranked, db, index_store.own_session(host, chat) if chat else '', query, limit, labels, terms,
        sort, offset, grouped, framework, **options)
    if cancelled and cancelled():
        raise RuntimeError('检索已取消')
    index = index_store.index_state(db, framework or (scope or {}).get('frameworks'))
    result['index'] = index
    result['scope'] = scope or {}
    result['status'] = 'choose' if result.get('candidates') else (
        'updating' if index['state'] == 'updating' else
        'not_built' if index['state'] == 'not_built' else
        'partial' if index['state'] == 'partial' else 'no_matches')
    for candidate in result.get('candidates', []):
        _decorate_candidate(db, candidate, query)
        for other in candidate.get('others', []):
            _decorate_candidate(db, other, query)
    return result


def recent(db, limit=20, scope=None, preview=False):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('会话数量须为 1 到 1000')
    from session_search import scope_rows
    rows=scope_rows(db,scope)
    index=index_store.index_state(db,(scope or {}).get('frameworks'))
    if index['state']=='not_built':
        return dict(status='not_built',sessions=[],total=0,index=index)
    latest={}
    for row in rows.values():
        current=latest.get(row['sid'])
        if current is None or (row['updated'] or 0)>(current['updated'] or 0):
            latest[row['sid']]=row
    labels=names(db)
    sessions=[]
    for row in sorted(latest.values(),key=lambda item:(-(item['updated'] or 0),item['sid']))[:limit]:
        session=dict(session=row['sid'],source=row['framework'],framework=labels.get(row['framework'],row['framework']),
                     title=(row['title'] or '')[:200],project=row['cwd'],updated=row['updated'] or None)
        if preview is True:
            request=db.execute("""SELECT (SELECT substr(body,1,200) FROM messages
                WHERE path=s.path AND role='user' ORDER BY id DESC LIMIT 1)
                FROM catalog_v5 s WHERE s.path=?""",(row['path'],)).fetchone()
            session['request']=request[0] if request else None
        sessions.append(session)
    status='choose' if sessions else (
        'updating' if index['state']=='updating' else 'partial' if index['state']=='partial' else 'no_matches')
    return dict(status=status,sessions=sessions,total=len(latest),index=index)


def _decorate_candidate(db, candidate, query):
    source = db.execute("""SELECT s.path,s.sid,s.cwd,s.title,s.updated,s.framework,c.label,p.root
        FROM catalog_v5 s LEFT JOIN categories c ON c.framework=s.framework AND c.project_key=s.project_key
        LEFT JOIN project_roots p ON p.cwd=s.cwd WHERE s.sid=? ORDER BY s.path LIMIT 1""",
                        (candidate['session'],)).fetchone()
    if not source:
        return
    candidate['source'] = source['framework']
    candidate['group'] = index_store.group_id(source['label'], source['cwd'], source['sid'],
                                               source['root'] or source['cwd'])
    hit = candidate.get('hit')
    if hit and hit.get('reference'):
        message = db.execute("""SELECT occurred FROM messages WHERE path=? AND ref=? AND role!='metadata'
            ORDER BY id LIMIT 1""", (source['path'], hit['reference'])).fetchone()
        hit['field'] = 'message'
        hit['time'] = message['occurred'] if message else None
    elif query:
        for field, value in (('title', source['title'] or ''), ('cwd', source['cwd'] or '')):
            match = re.search(re.escape(query), value, re.I)
            if not match:
                match = next((m for word in terms(query)
                              if (m := re.search(re.escape(word), value, re.I))), None)
            if match:
                candidate['hit'] = dict(field=field, quote=value[match.start():match.start() + 170],
                                        offset=match.start(), reference='', time=None)
                break


def ranked_sessions(db, chat, q, limit=5, sort='relevance', offset=0, host='dsh', scope=None, semantic=True,
                    personal=None):
    return _search(db, q, chat, host, scope, limit, sort, offset, semantic=semantic, personal=personal)


def search(db, chat, q, limit=5, sort='relevance', host='dsh', seq=None, scope=None, framework=None,
           cancelled=None, semantic=True, authority=None, personal=None):
    result = _search(db, q, chat, host, scope, limit, sort, 0, False, framework, cancelled, semantic, personal)
    ids = [candidate['session'] for candidate in result['candidates']]
    hits = {candidate['session']: candidate['semantic'] for candidate in result['candidates']
            if candidate.get('semantic')}
    index_store.save_receiver(db, index_store.receiver_id(host, chat), seq, q, ids, hits, authority)
    return result


def _receiver_state(db, chat, host='dsh'):
    receiver = index_store.receiver_id(host, chat)
    state = index_store.load_receiver(db, receiver)
    if state or host != 'dsh':
        return state
    legacy = db.execute('SELECT ids,selected,query FROM choices WHERE chat=?', (chat,)).fetchone()
    if not legacy:
        return None
    saved = db.execute('SELECT hits FROM minilm_choices WHERE chat=?', (chat,)).fetchone()
    ids = json.loads(legacy['ids'] or '[]')
    hits = json.loads(saved[0] or '{}') if saved else {}
    index_store.save_receiver(db, receiver, None, legacy['query'] or '', ids, hits)
    with db:
        db.execute('UPDATE receiver_state SET selected=? WHERE receiver=?', (legacy['selected'], receiver))
    return index_store.load_receiver(db, receiver)


def _save_selected(db, state, sid, args):
    seq = args.get('seq')
    if type(seq) is not int:
        seq = state['seq'] + 1
    if seq < state['seq']:
        return
    with db:
        db.execute('UPDATE receiver_state SET selected=?,seq=?,updated=? WHERE receiver=? AND seq<=?',
                   (sid, seq, int(time.time() * 1000), state['receiver'], seq))


def selection(db, chat, args, host='dsh'):
    explicit = args['op'] == 'quote' and 'session' in args
    state = None if explicit else _receiver_state(db, chat, host)
    if explicit:
        sid = args['session']
    elif not state:
        raise ValueError('请先搜索并从候选中选择会话')
    elif args['op'] == 'select':
        number = args.get('number')
        if type(number) is not int or not 1 <= number <= len(state['ids']):
            raise ValueError('请选择本次结果中的有效序号')
        sid = state['ids'][number - 1]
        _save_selected(db, state, sid, args)
    else:
        sid = state['selected']
        if not sid:
            raise ValueError('请先选择一个会话')
    source = _indexed_session(db, sid)
    rows = [dict(reference=row['ref'], role=row['role'], text=row['body'], time=row['occurred'])
            for row in db.execute("SELECT ref,role,body,occurred FROM messages WHERE path=? AND role!='metadata' ORDER BY id",
                                  (source['path'],))]
    if args['op'] == 'quote':
        target = next((row for row in rows if row['reference'] == args.get('reference')), None)
        if not target:
            raise ValueError('未在选中会话找到一致的原话；原消息可能已变更。')
        offset = args.get('offset', 0)
        if type(offset) is not int or not 0 <= offset <= len(target['text']):
            raise ValueError('原文偏移无效。')
        index = rows.index(target)
        snippet = _quote_window(target['text'], offset, 3000, args)
        return dict(session=sid, framework=names(db).get(source['framework'], source['framework']),
                    project=source['cwd'], role=target['role'], reference=target['reference'],
                    quote=snippet, offset=offset, total_chars=len(target['text']), end_offset=min(offset+3000, len(target['text'])),
                    nearby=[dict(role=row['role'], reference=row['reference'], quote=_quote_window(row['text'], 0, 350, args))
                            for row in rows[max(0, index - 1):index] + rows[index + 1:index + 2]])
    operation_count = db.execute('SELECT count(*) FROM operations WHERE path=?', (source['path'],)).fetchone()[0]
    operations = [dict(tool=row['tool'], target=row['target'], time=row['time'] or None,
                       reported_error=None if row['reported_error'] is None else bool(row['reported_error']))
                  for row in db.execute("""SELECT tool,target,time,reported_error FROM operations
                      WHERE path=? ORDER BY seq DESC LIMIT 8""", (source['path'],))]
    operations.reverse()
    ordered = list(dict.fromkeys(terms(state['query'])))
    words = set(ordered)
    matched = sorted(range(len(rows)), key=lambda i: len(words.intersection(terms(rows[i]['text']))),
                     reverse=True)[:3]
    keep = sorted(set(matched + list(range(max(0, len(rows) - 5), len(rows))) + ([0] if rows else [])))
    evidence_rows = []
    for i in keep:
        row = rows[i]
        pos = min((at for word in ordered if (at := row['text'].casefold().find(word)) >= 0), default=0)
        start = max(0, min(pos - 650 // 4, len(row['text']) - 650))
        evidence_rows.append(dict(role=row['role'], reference=row['reference'],
                                  quote=_quote_window(row['text'], start, 650, args), time=row['time']))
    semantic = state['hits'].get(sid)
    if semantic and any(row['reference'] == semantic.get('reference') and
                        row['text'].startswith(semantic.get('quote', ''), semantic.get('offset', 0))
                        for row in rows):
        evidence_rows.insert(0, dict(semantic, kind='语义相关原段'))
    return dict(session=sid, framework=names(db).get(source['framework'], source['framework']),
                project=source['cwd'], title=source['title'], evidence=evidence_rows,
                recent_operations=operations, operation_count=operation_count,
                guidance=('在选中项目下核对现有文件与未完成事项，然后按用户要求继续开发。'
                          if source['cwd'] else '来源未提供工作目录。继续开发前请用户指定项目路径。'))


def compare_choices(db, chat, first, second, host='dsh', seq=None, authority=None):
    state = _receiver_state(db, chat, host)
    if not state:
        raise ValueError('请先搜索并选择会话')
    ids = state['ids']
    if any(type(number) is not int or not 1 <= number <= len(ids) for number in (first, second)) or first == second:
        raise ValueError('请选择本次候选中的两个不同序号')
    a, b = ids[first - 1], ids[second - 1]
    from comparison import compare
    result = compare(db, a, b, state['query'], terms, project_root_finder())
    receiver = index_store.receiver_id(host, chat)
    _store_comparison(db, receiver, seq, a, b, state['query'], authority)
    return result


def _next_comparison_time(db):
    latest = db.execute('SELECT max(created) FROM comparisons').fetchone()[0] or 0
    return max(int(time.time() * 1000), latest + 1)


def _store_comparison(db, receiver, seq, a, b, query, authority=None):
    if type(seq) is not int:
        seq = None
    with db:
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        index_store.check_authority(db, authority)
        current = db.execute('SELECT seq FROM comparisons WHERE receiver=?', (receiver,)).fetchone()
        if seq is None:
            seq = current[0] + 1 if current else 1
        if current and seq < current[0]:
            return False
        db.execute('INSERT OR REPLACE INTO comparisons VALUES(?,?,?,?,?,?)',
                   (receiver, seq, a, b, query, _next_comparison_time(db)))
    return True


def _latest_pair(db, host, chat=None):
    rows = db.execute('SELECT * FROM comparisons WHERE receiver LIKE ? ORDER BY created DESC,receiver',
                      (host + ':%',)).fetchall()
    def present(item):
        return all(db.execute('SELECT 1 FROM catalog_v5 WHERE sid=? LIMIT 1', (item[side],)).fetchone()
                   for side in ('a', 'b'))
    # Defense in depth: a comparison whose sessions left the catalog (another identity, revoked
    # scope, disabled source, removed file) must not be shown or linked from "recent".
    rows = [item for item in rows if present(item)]
    if chat:
        receiver = index_store.receiver_id(host, chat)
        row = next((item for item in rows if item['receiver'] == receiver), None)
        if not row:
            return {}
        chat_id = chat
    else:
        if not rows:
            return {}
        row = rows[0]
        chat_id = row['receiver'].split(':', 1)[1]
    recent = []
    for item in rows[:5]:
        titles = {}
        for side, sid in (('a', item['a']), ('b', item['b'])):
            title = db.execute('SELECT title FROM catalog_v5 WHERE sid=? ORDER BY path LIMIT 1', (sid,)).fetchone()
            titles[side] = title[0] if title else ''
        recent.append(dict(a=item['a'], b=item['b'], query=item['query'],
                           chat=item['receiver'].split(':', 1)[1], created=item['created'], titles=titles))
    available = {'a': True, 'b': True}
    return dict(a=row['a'], b=row['b'], query=row['query'], chat=chat_id, created=row['created'],
                available=available, recent=recent)


def _run_locked(db, kind, operation, cancelled=None, progress=None, authority=None):
    index_store.check_authority(db, authority)
    with index_store.sync_lock(db) as acquired:
        if not acquired:
            return dict(busy=True, index=index_store.index_state(db))
        started = int(time.time() * 1000)
        index_store.set_run(db, dict(kind=kind, phase='scan', source='', done=0, total=0, started=started))
        with db:
            index_store._set_meta(db, 'last_attempt', started)
        try:
            if cancelled and cancelled():
                raise RuntimeError('检索已取消')

            def report(event):
                index_store.check_authority(db, authority)
                if cancelled and cancelled():
                    raise RuntimeError('检索已取消')
                if progress:
                    index_store.set_run(db, dict(kind=kind, phase=event.get('phase', 'scan'),
                                                 source=event.get('source', ''), done=event.get('done', 0),
                                                 total=event.get('total', 0), unit=event.get('unit', ''), started=started))
                    progress(event)

            result = operation(report)
            index_store.check_authority(db, authority)
            if cancelled and cancelled():
                raise RuntimeError('检索已取消')
            return result
        finally:
            index_store.finish_sync(db)
            index_store.set_run(db, None)


def clear_source(db, path):
    result = index_store.clear_source(db, path)
    try:
        personal_vocab.forget_path(db, path)
    except Exception as exc:
        personal_vocab._record_error(db, exc)
    return result


def store_external(db, path, stamp, sid, cwd, title, updated, rows, operations=None, operation_stamp=None,
                   authority=None):
    changed = index_store.store_external(db, path, stamp, sid, cwd, title, updated, rows,
                                         operations, operation_stamp, authority)
    try:
        personal_vocab.update_path(db, path, changed)
    except Exception as exc:  # a vocabulary failure must never lose the stored session
        personal_vocab._record_error(db, exc)
    return changed


def _quote_window(text, start, size, args):
    # A page can start in the middle of a password or end just after its first characters.
    if (start or len(text) > size) and (args.get('outbound') or os.getenv('AGENT_MEMORY_CLI')):
        from handoff import Mask
        return Mask().part(text, start, start + size)
    return text[start:start + size]


def dispatch(args, db, root, cancelled=None, progress=None):
    """Every host request passes one authorization fence before and after doing its work."""
    if not isinstance(args, dict):
        raise ValueError('请求格式无效')
    if args.get('op') == 'authorize':
        result = index_store.apply_scope(db, args.get('authority'), args.get('allowed'), args.get('identity'))
        # A verified account/scope switch immediately drops vocabulary learned from purged sessions.
        try:
            personal_vocab.sync(db)
        except Exception as exc:
            personal_vocab._record_error(db, exc)
        return result
    authority = args.get('authority')
    index_store.check_authority(db, authority)
    result = _dispatch(args, db, root, cancelled, progress)
    index_store.check_authority(db, authority)
    if args.get('outbound') or os.getenv('AGENT_MEMORY_CLI'):
        from redact import outbound
        if args.get('op') == 'pair_search' and args.get('echo_query') and os.getenv('AGENT_MEMORY_CLI'):
            result = dict(result, query=args['query'])
        return outbound(result)
    return result


def _dispatch(args, db, root, cancelled=None, progress=None):
    op = args.get('op')
    host = args.get('host') or os.getenv('AGENT_MEMORY_HOST', 'dsh')
    chat = args.get('chat')
    scope = args.get('scope')
    authority = args.get('authority')
    if op == 'redact':
        from redact import mask
        return dict(text=mask(args['text'])[0])
    if op == 'index_manage':
        import index_admin
        action = args.get('action') or 'status'
        if action == 'status':
            return index_admin.status(db)
        if action == 'pause':
            return index_admin.set_paused(db, True)
        if action == 'resume':
            return index_admin.set_paused(db, False)
        if action == 'set_model_mode':
            return index_admin.set_model_mode(db, args.get('mode'))
        if action == 'set_index_days':
            return index_admin.set_index_days(db, args.get('days'))
        if action == 'rebuild':
            if args.get('confirm') is not True:
                raise ValueError('重建个人索引需要确认')
            return index_admin.rebuild(db, args.get('mode') or 'vectors')
        if action == 'clear':
            if args.get('confirm') is not True:
                raise ValueError('清除个人索引需要确认')
            return index_admin.clear(db)
        raise ValueError('未知的索引管理操作。')
    if op == 'status':
        return dict(index=index_store.index_state(db, args.get('frameworks')))
    if op == 'ingest_state':
        import index_admin
        since = index_admin.index_since(db)
        stamps = {}
        for row in db.execute("""SELECT s.sid,s.stamp,o.stamp FROM sources s
                LEFT JOIN operation_sources o ON o.path=s.path WHERE s.path LIKE 'bohrium://%'"""):
            ident = row['sid'].split(':', 1)[-1]
            stamps[ident] = row['stamp'] if row['stamp'] == row[2] else ''
        return dict(since=since, stamps=stamps)
    if op == 'sources':
        import index_admin
        from native_sources import DETECTED, LAYOUTS
        home = Path(os.environ.get('AGENT_MEMORY_USER_DIR') or Path.home())
        registered = {r[0] for r in db.execute('SELECT source FROM archive_folders')}
        state = {row['source']: dict(row) for row in db.execute('SELECT * FROM source_state')}
        labels = names(db)
        sources = []
        for source in sorted((set(state) | set(labels)) - {key for key in state if key.startswith('folder:')}):
            if source in DETECTED and source not in registered:
                label, folder, note = DETECTED[source]
                if (home / folder).is_dir():
                    sources.append(dict(source=source, label=label, enabled=False, supported=False,
                                        state='unsupported', note=note, documents=0, last_success=None, kind='framework'))
                continue
            row = state.get(source, {})
            if row.get('state') == 'disabled':
                enabled = False
            else:
                enabled = index_store.source_enabled(db, source)
            count = db.execute('SELECT count(*) FROM catalog_v5 WHERE framework=?', (source,)).fetchone()[0]
            status, note = row.get('state', 'never'), row.get('note', '')
            if enabled and not count and status in ('ok', 'absent'):
                status = 'absent'
                if source == 'chatgpt' and row.get('state') == 'absent':
                    note = '没有找到 ChatGPT 的导出文件。请在 ChatGPT 设置里导出数据，下载后解压，再点「导入 ChatGPT 会话」。'
                elif '早于' not in note:
                    location = home / LAYOUTS[source][0] if source in LAYOUTS else root if source == 'dsh' else None
                    if location and not row.get('documents'):
                        note = '没有找到会话文件，找过的位置：' + str(location)
                    elif row.get('state') == 'ok':
                        note = '没有找到可收录的会话。' + note
            sources.append(dict(source=source, label=labels.get(source, source), enabled=enabled, supported=True,
                                state=status, note=note, documents=count,
                                last_success=row.get('succeeded'), kind='framework'))
        folders = []
        for folder, source, label in db.execute('SELECT folder,source,label FROM archive_folders ORDER BY folder'):
            row = state.get('folder:' + folder, state.get(source, {}))
            count = db.execute('SELECT count(*) FROM archive_files WHERE folder=?', (folder,)).fetchone()[0]
            folders.append(dict(folder=folder, source=source, label=label,
                                state=row.get('state', 'never'), note=row.get('note', ''),
                                documents=count, last_success=row.get('succeeded')))
        return dict(sources=sources, folders=folders, paused=index_admin.paused(db))
    if op == 'set_source':
        index_store.set_source(db, args.get('source'), args.get('enabled'))
        try:
            personal_vocab.sync(db)
        except Exception as exc:
            personal_vocab._record_error(db, exc)
        return dict(saved=True)
    if op == 'pair_search':
        query = args.get('query', '')
        if not isinstance(query, str) or not terms(query.strip()):
            raise ValueError('请输入可检索的关键词')
        # Explicit panel searches may include the active chat. Tools still exclude it.
        include_current = host == 'bohrium' and args.get('include_current') is True
        return _search(db, query, chat='' if include_current else chat or '', host=host or 'dsh', scope=scope, limit=15,
                       sort=args.get('sort', 'relevance'), offset=args.get('offset', 0),
                       grouped=args.get('grouped') is True, framework=args.get('framework'),
                       cancelled=cancelled, semantic=args.get('semantic') is not False,
                       personal=args.get('enhance'))
    if op == 'recent':
        return recent(db,args.get('limit',20),scope,args.get('preview') is True)
    if op == 'search':
        if not chat:
            raise ValueError('当前宿主未传入会话标识。')
        return search(db, chat, args.get('query', '').strip(), sort=args.get('sort', 'relevance'),
                      host=host, seq=args.get('seq'), scope=scope, framework=args.get('framework'),
                      cancelled=cancelled, semantic=args.get('semantic') is not False,
                      authority=authority, personal=args.get('enhance'))
    if op == 'read_session':
        if not chat or not args.get('outbound'):
            raise ValueError('请在当前会话中使用读取工具')
        return session_page(db, args, cancelled)
    if op in ('select', 'quote'):
        if not chat:
            raise ValueError('当前宿主未传入会话标识。')
        return selection(db, chat, args, host)
    if op == 'compare_choices':
        if not chat:
            raise ValueError('当前宿主未传入会话标识。')
        return compare_choices(db, chat, args.get('first'), args.get('second'), host, args.get('seq'),
                               authority=authority)
    if op == 'latest_pair':
        return _latest_pair(db, host, chat)
    if op == 'evidence':
        item = read_evidence(db, args['session'], args['reference'], args.get('offset'), args.get('quote'))
        if args.get('outbound') and not item.get('missing'):
            # Tool offsets are code points in the unmasked source, never in the shortened result.
            body = item['text']
            offset = min(len(body), args.get('offset', 0))
            item.update(text=_quote_window(body, offset, 3000, args), offset=offset, total_chars=len(body), end_offset=min(offset+3000, len(body)))
        return item
    if op == 'handoff':
        from handoff import build
        return build(db, args, terms, project_root_finder())
    if op == 'register_archive':
        from archives import register
        result = register(db, args)
        result.setdefault('folder', args.get('folder'))
        return result
    if op == 'unregister_archive':
        from archives import unregister
        removed = []

        def remove(db, path):
            changed = index_store.remove_source(db, path)
            removed.append(changed)
            return changed

        result = _call_compatible(unregister, db, args, remove)
        if any(removed):
            index_store.finish_sync(db, True)
        try:
            personal_vocab.sync(db)
        except Exception as exc:
            personal_vocab._record_error(db, exc)
        return result
    if op == 'sync':
        kind = args.get('kind', 'manual')
        def sync(report):
            before = index_store.index_state(db)['revision']
            coverage = refresh(db, root, args.get('folders'), cancelled, report, authority,
                               manual=kind in ('manual', 'register'))
            index = index_store.index_state(db)
            return dict(changed=index['revision'] > before, coverage=coverage, auto_paused=index['paused'],
                        partial=bool(index['pending'] or index['failed']), revision=index['revision'])
        return _run_locked(db, kind, sync, cancelled, progress, authority)
    if op in ('manual_refresh', 'nightly'):
        return _run_locked(db, 'manual' if op == 'manual_refresh' else 'nightly',
                           lambda report: summarize(db, root, args.get('hour', 23),
                                                    op == 'manual_refresh', cancelled, report, authority),
                           cancelled, progress, authority)
    if op == 'index':
        return _run_locked(db, 'startup',
                           lambda report: refresh(db, root, args.get('folders'), cancelled, report, authority),
                           cancelled, progress, authority)
    if op == 'minilm_index':
        import minilm
        import index_admin
        if index_admin.paused(db):
            return dict(skipped=True, paused=True, reason='索引任务已暂停')
        if index_admin.model_mode(db) == 'keyword':
            return dict(skipped=True, reason='仅关键词模式')
        if not db.execute('SELECT count(*) FROM catalog_v5').fetchone()[0]:
            return dict(skipped=True, reason='没有会话', indexed=0, segments=0, total=0)
        def build(report):
            def tick(done, total):
                report(dict(phase='vectors', source='minilm', done=done, total=total))
            before = db.execute('SELECT count(*) FROM full_vectors').fetchone()[0] if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='full_vectors'").fetchone() else 0
            result = _call_compatible(minilm.build, db, progress=tick, cancelled=cancelled)
            after = db.execute('SELECT count(*) FROM full_vectors').fetchone()[0] if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='full_vectors'").fetchone() else before
            if after > before:
                with db:
                    index_store.bump_revision(db, True)
            return result
        return _run_locked(db, 'manual', build, cancelled, progress, authority)
    if op == 'pair_compare':
        from comparison import compare
        result = compare(db, args['a'], args['b'], args.get('query', ''), terms, project_root_finder())
        if chat:
            receiver = index_store.receiver_id(host, chat)
            _store_comparison(db, receiver, args.get('seq'), args['a'], args['b'], args.get('query', ''),
                              authority)
        return result
    if op == 'segments':
        import minilm
        return minilm.segments(db, args['session'], args.get('offset', 0), args.get('query', ''),
                               semantic=args.get('semantic') is not False)
    if op == 'locations':
        from session_search import locations
        return locations(db, args['session'], args['query'], args.get('offset', 0), terms)
    if op == 'operations':
        return source_operations(db, args['session'], args.get('offset', 0))
    if op == 'transcript':
        return transcript(db, args['session'], args.get('offset', 0), args.get('reference'))
    if op == 'classify':
        return set_category(db, args)
    if op == 'overview':
        return cached_overview(db)
    if op == 'project':
        return project_sessions(db, args['project'], args.get('offset', 0), args.get('framework', 'dsh'))
    if op == 'import_chatgpt':
        from origins import import_chatgpt
        result = import_chatgpt(db, args['payload'], store_external)
        try:
            personal_vocab.sync(db)
        except Exception as exc:
            personal_vocab._record_error(db, exc)
        return result
    if op == 'ingest':
        from extra_sources import ingest_bohrium

        def report(source, state, note='', documents=0, failed=0, older=0):
            index_store.check_authority(db, authority)
            return index_store.record_source(db, source, state, note, documents, failed, older)

        result = _call_compatible(ingest_bohrium, db, args.get('packet', args), store_external,
                                  index_store.remove_source, report=report, authority=authority)
        try:
            personal_vocab.sync(db)
        except Exception as exc:
            personal_vocab._record_error(db, exc)
        return result
    if op == 'vocab':
        return personal_vocab.manage(db, args)
    if op == 'vocab_decide':
        return personal_vocab.decide(db, args)
    if op == 'vocab_pause':
        return personal_vocab.set_settings(db, args, pause=True)
    if op == 'vocab_settings':
        return personal_vocab.set_settings(db, args, pause=False)
    if op == 'vocab_clear':
        return personal_vocab.clear(db)
    if op == 'vocab_rebuild':
        return personal_vocab.rebuild(db)
    if op in ('reports', 'report', 'vectors'):
        import nightly
        if op == 'reports':
            import minilm
            return dict(nightly.list_reports(db), frameworks=names(db), minilm=minilm.coverage(db))
        if op == 'report':
            return nightly.read_report(db, args['day'])
        from session_search import concepts
        import minilm
        result = nightly.vector_search(db, args['query'], terms, args.get('day'),
                                       concepts(db, args['query'], terms), args.get('sort', 'relevance'))
        index = index_store.index_state(db)
        result['index'] = index
        result['status'] = 'choose' if result.get('hits') else (
            'updating' if index['state'] == 'updating' else
            'not_built' if index['state'] == 'not_built' else
            'partial' if index['state'] == 'partial' else 'no_matches')
        return result
    raise ValueError('未知操作。')


def _safe_error(exc):
    message = str(exc)
    try:
        from redact import mask
    except ImportError:
        return message
    try:
        return mask(message)[0]
    except Exception:
        return '请求失败'


def _worker_main(location, root):
    import concurrent.futures
    import os
    import threading

    protocol = sys.stdout
    sys.stdout = sys.stderr
    # Windows: a DLL that is being loaded (NumPy, ONNX Runtime) asks for the type of the standard input and waits as long
    # as another thread reads from it. Requests are read from a private copy, so any thread can load what it needs.
    requests, nothing = os.dup(0), os.open(os.devnull, os.O_RDONLY)
    os.set_inheritable(requests, False)
    os.dup2(nothing, 0)
    os.close(nothing)
    output_lock = threading.Lock()
    active_lock = threading.Lock()
    active = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    futures = []

    def send(packet):
        with output_lock:
            protocol.write(json.dumps(packet, ensure_ascii=False) + '\n')
            protocol.flush()

    def run(request_id, args, event):
        db = None
        with active_lock:
            active[request_id] = (event, None)
        try:
            db = connect(location)
            with active_lock:
                active[request_id] = (event, db)

            last_progress = [0.0]

            def report(info):
                now = time.monotonic()
                if now - last_progress[0] >= .25:
                    last_progress[0] = now
                    send(dict(event='progress', id=request_id, **info))

            if event.is_set():
                raise RuntimeError('检索已取消')
            result = dispatch(args, db, root, cancelled=event.is_set, progress=report)
            if event.is_set():
                raise RuntimeError('检索已取消')
            send(dict(id=request_id, result=result))
        except BaseException as exc:
            send(dict(id=request_id, error='检索已取消' if event.is_set() else _safe_error(exc)))
        finally:
            if db:
                db.close()
            with active_lock:
                active.pop(request_id, None)

    try:
        with open(requests, encoding='utf-8') as lines:
            for line in lines:
                try:
                    packet = json.loads(line)
                except (TypeError, json.JSONDecodeError):
                    send(dict(id=None, error='请求格式无效'))
                    continue
                if not isinstance(packet, dict):
                    send(dict(id=None, error='请求格式无效'))
                    continue
                if 'cancel' in packet:
                    with active_lock:
                        item = active.get(packet['cancel'])
                    if item:
                        item[0].set()
                        if item[1]:
                            item[1].interrupt()
                    continue
                request_id = packet.get('id')
                args = packet.get('args')
                if type(request_id) is not int or not isinstance(args, dict):
                    send(dict(id=request_id, error='请求参数无效'))
                    continue
                event = threading.Event()
                with active_lock:
                    active[request_id] = (event, None)
                futures.append(pool.submit(run, request_id, args, event))
    finally:
        with active_lock:
            tasks = list(active.values())
        for event, db in tasks:
            event.set()
            if db:
                with contextlib.suppress(sqlite3.ProgrammingError):
                    db.interrupt()
        _, pending = concurrent.futures.wait(futures, timeout=.35)
        if pending:
            os._exit(0)
        pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    if os.environ.get('AGENT_MEMORY_HOST') == 'bohrium':
        home = Path.home() / '.dsh'
    else:
        home = Path(os.getenv('DSH_HOME') or Path.home() / '.dsh')
    location = Path(os.getenv('AGENT_MEMORY_DIR') or
                    Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'AgentSessionMemory')
    database = location / 'history-v1.sqlite'
    root = home / 'sessions'
    if '--search-worker' in sys.argv:
        _worker_main(database, root)
    else:
        protocol = sys.stdout
        sys.stdout = sys.stderr
        try:
            args = json.load(sys.stdin)
            with contextlib.closing(connect(database)) as db:
                # A single call has no host that reads new conversations for it.
                if args.get('op') in ('search', 'pair_search', 'recent'):
                    dispatch(dict(op='sync', kind='startup'), db, root)
                reply = dispatch(args, db, root)
        except BaseException as exc:
            reply = dict(error=_safe_error(exc))
        finally:
            sys.stdout = protocol
        from redact import outbound
        print(json.dumps(outbound(reply), ensure_ascii=False))
