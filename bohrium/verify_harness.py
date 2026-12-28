"""Install a Bohrium ZIP in the real SciX 0.11.13 harness and check authorization, panel routes and tools.

Run through scripts/isolated.py. Only synthetic sessions in the harness's temporary home are used.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_HARNESS = ROOT.parent / 'brain-probe'      # an unpacked SciX Brain, or BOHRIUM_HARNESS
ROUTE = '/api/session-memory.overview'
DECOY = '仅本地诱饵标记甲乙'


def norm(path):
    return os.path.normcase(os.path.normpath(str(path)))


def make_decoy():
    """A local profile database that an adapter scanning ~/.bohrium would wrongly index."""
    folder = Path.home() / '.bohrium'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'brain.db'
    connection = sqlite3.connect(path)
    try:
        connection.executescript('''
            CREATE TABLE IF NOT EXISTS sessions(id TEXT,updated_at INTEGER,workspace_path TEXT,parent_session_id TEXT);
            CREATE TABLE IF NOT EXISTS events(session_id TEXT,seq INTEGER,type TEXT,data TEXT);
        ''')
        connection.execute('DELETE FROM sessions WHERE id=?', ('decoy-local',))
        connection.execute('DELETE FROM events WHERE session_id=?', ('decoy-local',))
        connection.execute('INSERT INTO sessions VALUES(?,?,?,NULL)', ('decoy-local', 1796112000000, str(folder)))
        data = {'type':'user/message', 'seq':0, 'time':1796112000000,
                'data':{'source':{'kind':'user'},'message':{'content':[{'type':'text','text':DECOY}]}}}
        connection.execute('INSERT INTO events VALUES(?,?,?,?)', ('decoy-local', 0, 'user/message', json.dumps(data)))
        connection.commit()
    finally:
        connection.close()
    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zip', type=Path, required=True)
    parser.add_argument('--python', default=os.environ.get('BOHRIUM_PYTHON') or 'bundled')
    parser.add_argument('--harness', type=Path, default=Path(os.environ.get('BOHRIUM_HARNESS') or DEFAULT_HARNESS))
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.harness))
    from harness import Brain

    report = dict(zip=str(args.zip.resolve()), sha256=hashlib.sha256(args.zip.read_bytes()).hexdigest(),
                  python=args.python, checks=[], failures=[], requests=[])
    brain, exit_code, leftovers, external, store = None, None, None, None, None

    def check(name, condition, detail=''):
        report['checks'].append(dict(check=name, ok=bool(condition), detail=str(detail)[:1200]))
        if not condition:
            raise AssertionError(name + (': ' + str(detail) if detail else ''))

    def post(session_id, body, timeout=120):
        reply = brain.plugin('POST', ROUTE, json_body={'sessionId':session_id, **body}, timeout=timeout)
        report['requests'].append(dict(method='POST', op=body.get('op'), session=session_id[:8], status=reply.status,
                                       seconds=reply.seconds, error=(reply.json().get('error') if reply.status >= 400 else '')))
        return reply

    def search(session_id, query, **extra):
        reply = post(session_id, {'op':'pair_search', 'query':query, **extra})
        if reply.status != 200:
            raise AssertionError(f"pair_search {query!r} -> {reply.status} {reply.text[:300]}")
        return reply.json()

    def docs():
        connection = sqlite3.connect(store.as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            return connection.execute('SELECT count(*) FROM catalog_v5').fetchone()[0]
        finally:
            connection.close()

    def wait_docs(expected=None, timeout=45):
        end = time.monotonic() + timeout
        value, last = None, ''
        while time.monotonic() < end:
            try:
                value = docs()
                if (expected is None and value > 0) or (expected is not None and value == expected):
                    return value
            except sqlite3.Error as error:
                last = str(error)
            time.sleep(0.25)
        raise AssertionError(f'等待索引 {expected} 条超时，当前={value} {last}')

    def status(session_id):
        reply = post(session_id, {'op':'status'})
        if reply.status != 200:
            raise AssertionError(f'status -> {reply.status} {reply.text[:300]}')
        return reply.json()

    def find_store():
        paths = list(brain.data.rglob('history-v1.sqlite')) + list(Path.home().rglob('history-v1.sqlite'))
        return next((p for p in paths if p.is_file()), None)

    try:
        decoy = make_decoy()
        report['decoy'] = decoy
        brain = Brain(python=args.python, env={'HTTP_PROXY':'http://127.0.0.1:9','HTTPS_PROXY':'http://127.0.0.1:9'})
        report['installed'] = brain.install(args.zip.resolve())
        seeded = brain.seed()
        ids = {key:value['id'] for key, value in seeded.items()}
        sid = lambda key: 'bohrium:' + ids[key]
        connection=sqlite3.connect(brain.data/'brain.db')
        try:
            columns={row[1] for row in connection.execute('PRAGMA table_info(sessions)')}
            check('宿主会话库有更新时间字段','updated_at' in columns,sorted(columns))
            with connection:
                connection.execute('UPDATE sessions SET updated_at=? WHERE id=?',
                                   (int(time.time()*1000)-90*86400000,ids['toolfail']))
        finally:
            connection.close()
        report['sessions'] = ids
        brain.start()
        state = brain.plugins()
        report['activation_errors'] = state['activationErrors']
        check('激活无错误', not state['activationErrors'], state['activationErrors'])
        client = next((row for row in state['clients'] if row['name'] == 'scix-agent-session-memory'), None)
        check('插件返回 ./client', client is not None, state.get('clients'))
        served = brain.client(client['name'], client['digest'])
        report['client'] = dict(status=served.status, bytes=len(served.body))
        check('./client 返回 200', served.status == 200 and len(served.body) > 10000, report['client'])
        check('./client 为玻尔外壳', b"window.__ModuleLoader__.load" in served.body and b"sidebarRightTabs" in served.body)
        check('注册 exact 路由', any(row['kind'] == 'exact' and row['path'] == ROUTE for row in state['routes']), state['routes'])

        end = time.monotonic() + 45
        while store is None and time.monotonic() < end:
            store = find_store()
            if store is None:
                time.sleep(0.25)
        check('生成独立索引文件', store is not None)
        report['store'] = str(store)
        check('索引在玻尔专属目录', any(part in str(store) for part in ('agent-session-memory-bohrium', 'BohriumAgentSessionMemory')), store)
        check('不复用 DSH 索引目录', 'AgentSessionMemory' not in str(store).replace('BohriumAgentSessionMemory', ''), store)
        wait_docs(4)
        report['startup_documents'] = docs()
        check('默认范围只索引最近会话', report['startup_documents'] == 4, report['startup_documents'])

        health = brain.plugin('GET', ROUTE)
        report['health'] = dict(status=health.status, body=health.text[:500])
        check('GET 路由健康检查', health.status == 200 and health.json().get('host') == 'bohrium', health.text[:300])
        context = brain.plugin('GET', ROUTE + '?sessionId=' + quote(ids['calib']))
        report['context'] = dict(status=context.status, body=context.text[:800])
        check('读取当前会话项目 cwd', context.status == 200 and norm(context.json().get('project', {}).get('cwd', '')) == norm(brain.workspaces['A']['rootPath']), context.text[:500])

        state_data = status(ids['calib'])
        report['status'] = state_data
        check('默认范围为最近 30 天且记录 1 个较早会话',
              state_data['index']['range']=={'days':30,'older':1},state_data['index'].get('range'))
        old_default = search(ids['untitled'],'fit.py')
        check('默认范围外会话不可见',old_default.get('total')==0,old_default.get('total'))

        with ThreadPoolExecutor(max_workers=2) as executor:
            first_sent=threading.Event()
            def first_refresh():
                first_sent.set()
                return post(ids['calib'],{'op':'manual_refresh'},timeout=35)
            first_refresh_job=executor.submit(first_refresh)
            check('先发出的手动刷新尚未返回',first_sent.wait(5) and not first_refresh_job.done())
            all_range=post(ids['calib'],{'op':'index_manage','action':'set_index_days','days':0})
            check('可将索引范围切换为全部',all_range.status==200 and all_range.json().get('index_days')==0,all_range.text[:300])
            second_refresh_job=executor.submit(post,ids['calib'],{'op':'manual_refresh'},timeout=35)
            first_refresh=first_refresh_job.result(timeout=40)
            second_refresh=second_refresh_job.result(timeout=40)
        wait_docs(5)
        all_status=status(ids['calib'])
        check('并发刷新期间扩展范围后旧会话可见且 older 归零',
              first_refresh.status==200 and second_refresh.status==200
              and all_status['index']['range']=={'days':0,'older':0} and docs()==5,all_status['index'].get('range'))
        old_all=search(ids['untitled'],'fit.py')
        check('全部范围可搜索到较早会话',any(row.get('session')==sid('toolfail') for row in old_all.get('candidates',[])),
              old_all.get('candidates',[])[:3])
        report['range_refresh']=dict(first_seconds=first_refresh.seconds,second_seconds=second_refresh.seconds,documents=docs())

        rebuilt=post(ids['calib'],{'op':'index_manage','action':'rebuild','mode':'all','confirm':True})
        check('可重建全部索引',rebuilt.status==200 and rebuilt.json().get('rebuild')=='all',rebuilt.text[:300])
        wait_docs(0)
        rebuild_refresh=post(ids['calib'],{'op':'manual_refresh'},timeout=35)
        wait_docs(5)
        old_rebuilt=search(ids['untitled'],'fit.py')
        check('全部重建后手动刷新重新 ingest 旧会话',
              any(row.get('session')==sid('toolfail') for row in old_rebuilt.get('candidates',[])),
              old_rebuilt.get('candidates',[])[:3])
        report['rebuild_refresh']=dict(seconds=rebuild_refresh.seconds,documents=docs())

        # Legacy calls and agent searches exclude the receiver. Interactive panel searches opt in.
        found = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        report['search_method'] = dict(total=found.get('total'), candidates=[row.get('session') for row in found.get('candidates', [])][:12])
        check('当前项目命中 calib 原话', any(row.get('session') == sid('calib') for row in found.get('candidates', [])), found.get('candidates', [])[:2])
        self_search = search(ids['calib'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('默认搜索排除当前会话', all(row.get('session') != sid('calib') for row in self_search.get('candidates', [])),
              [row.get('session') for row in self_search.get('candidates', [])])
        check('本项目查询不混入 B 项目', all(row.get('session') not in {sid('buffer'), sid('toolfail')} for row in found.get('candidates', [])), [row.get('session') for row in found.get('candidates', [])])

        report['panel_matches'] = {}
        for query, key in [('硅片','calib'), ('拉曼','calib'), ('calib.csv','calib'), ('520','calib'),
                           ('520.7','calib'), ('300.7','fork'), ('7.4','untitled')]:
            result = search(ids['calib'], query, include_current=True, grouped=True,
                            scope={'cwd':[brain.workspaces['A']['rootPath']]})
            matched = [item['session'] for item in result['candidates']]
            report['panel_matches'][query] = matched
            check(f'面板精确定位 {query}', matched == [sid(key)], matched)

        isolated = search(ids['untitled'], '同名文件夹', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('同名项目按 cwd 隔离（A 不命中 B 的记录）', isolated.get('total') == 0, isolated.get('total'))
        other = search(ids['untitled'], '同名文件夹', scope={'cwd':[brain.workspaces['B']['rootPath']]})
        check('B 项目仍可显式查询', any(row.get('session') == sid('buffer') for row in other.get('candidates', [])), other.get('total'))
        decoy = search(ids['untitled'], DECOY)
        check('未扫描本地 ~/.bohrium 数据库', decoy.get('total') == 0, decoy.get('total'))

        off = post(ids['calib'], {'op':'set_source', 'source':'bohrium', 'enabled':False})
        check('可关闭 bohrium 来源', off.status == 200 and off.json().get('saved') is True, off.text[:200])
        wait_docs(0)
        after_off = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('关闭来源后索引已清空', after_off.get('total') == 0, after_off.get('total'))
        on = post(ids['calib'], {'op':'set_source', 'source':'bohrium', 'enabled':True})
        check('可重新启用 bohrium 来源', on.status == 200 and on.json().get('saved') is True, on.text[:200])
        status(ids['calib'])
        wait_docs(5)
        after_on = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('重新启用后按授权重建索引', any(row.get('session') == sid('calib') for row in after_on.get('candidates', [])), after_on.get('total'))

        # Revoke one session without switching account; its document must be removed, then restored after reauthorization.
        brain.shell.denied[ids['calib']] = 'LOCAL_SESSION_FORBIDDEN'
        status(ids['untitled'])
        wait_docs(4)
        removed = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        revoked_sessions = [row.get('session') for row in removed.get('candidates', [])]
        report['revoked_search'] = dict(total=removed.get('total'), documents=docs(), candidates=revoked_sessions)
        check('授权撤销后不返回 calib', all(row.get('session') != sid('calib') for row in removed.get('candidates', [])),
              revoked_sessions)
        brain.shell.denied.pop(ids['calib'], None)
        status(ids['calib'])
        wait_docs(5)
        restored = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('重新授权后恢复 calib', any(row.get('session') == sid('calib') for row in restored.get('candidates', [])), restored.get('total'))

        # Switch account. The old account's records must not be reachable; switching back must rebuild them.
        brain.shell.sign_in('synthetic-user-B')
        denied_context = brain.plugin('GET', ROUTE + '?sessionId=' + quote(ids['calib']))
        report['cross_account_context'] = dict(status=denied_context.status, body=denied_context.text[:300])
        check('切换账号后拒绝旧账号会话', denied_context.status == 403, denied_context.text[:300])
        denied_status = post(ids['calib'], {'op':'status'})
        check('切换账号后旧 panel POST 不返回数据', denied_status.status == 403 and 'error' in denied_status.json(), denied_status.text[:300])
        b_turn = brain.turn('仅属于 B 的会话标记 B-TANGO-73', ['收到。'], cwd=brain.workspaces['B']['rootPath'])
        b_id = b_turn['sessionId']
        report['b_session'] = b_id
        status(b_id)
        wait_docs(1)
        across = search(b_id, '方法说明')
        report['b_search_old'] = dict(total=across.get('total'), documents=docs())
        check('B 账号看不到 A 的记录', across.get('total') == 0, across.get('total'))
        brain.shell.sign_in('synthetic-user-A')
        status(ids['calib'])
        wait_docs(5)
        back = search(ids['untitled'], '方法说明', scope={'cwd':[brain.workspaces['A']['rootPath']]})
        check('切回 A 后重建 A 的记录', any(row.get('session') == sid('calib') for row in back.get('candidates', [])), back.get('total'))

        # A real agent turn calls the registered tool; tool output is read back from the real session store.
        tool_turn = brain.turn('请用工具找回之前硅片校准的原话，只要当前项目。',
            [{'tool':'memory_find_sessions', 'arguments':{'query':'520.7', 'project_only':True}}, '已找到。'],
            cwd=brain.workspaces['A']['rootPath'])
        report['tool_session'] = tool_turn['sessionId']
        wait_docs(6)
        connection = sqlite3.connect((brain.data / 'brain.db').as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            rows = [json.loads(data) for (data,) in connection.execute(
                "SELECT data FROM events WHERE session_id=? AND type='tool/result'", (tool_turn['sessionId'],))]
        finally:
            connection.close()
        text = json.dumps(rows, ensure_ascii=False)
        report['tool_results'] = dict(count=len(rows), sample=text[:1200])
        check('工具 memory_find_sessions 被真实 agent 调用', len(rows) >= 1, len(rows))
        check('工具返回可读的原话候选且没有报错', '拉曼' in text and '"isError": true' not in text and sid('calib') in text, text[:500])
        current_refresh=post(tool_turn['sessionId'],{'op':'manual_refresh'},timeout=35)
        report['current_session_refresh']=dict(seconds=current_refresh.seconds,status=current_refresh.status)
        check('当天会话手动刷新在 30 秒内完成',
              current_refresh.status==200 and current_refresh.seconds<30,report['current_session_refresh'])

        download=post(ids['calib'],{'op':'bohrium_download_model'})
        check('用户点击后开始模型下载',download.status==200 and download.json().get('started') is True,download.text[:300])
        def install_status():
            value=post(ids['calib'],{'op':'index_manage','action':'status'}).json().get('model',{}).get('install',{})
            return value if value.get('state')=='failed' else None
        end=time.monotonic()+45
        failure=None
        while time.monotonic()<end and failure is None:
            failure=install_status()
            if failure is None:time.sleep(0.25)
        report['model_download_failure']=failure
        check('断网下载失败状态包含连接原因',bool(failure and failure.get('message')),failure)
        retry=None
        end=time.monotonic()+15
        while time.monotonic()<end:
            retry=post(ids['calib'],{'op':'bohrium_download_model'})
            if retry.status==200 and retry.json().get('started') is True:break
            time.sleep(0.25)
        check('模型下载失败后可重试',retry is not None and retry.status==200 and retry.json().get('started') is True,
              retry.text[:300] if retry else '没有收到重试响应')
        end=time.monotonic()+45
        retry_failure=None
        while time.monotonic()<end and retry_failure is None:
            retry_failure=install_status()
            if retry_failure is None:time.sleep(0.25)
        report['model_download_retry']=retry_failure
        check('重试后 Brain 仍在运行且状态再次失败',
              brain.process is not None and brain.process.poll() is None and bool(retry_failure and retry_failure.get('message')),
              retry_failure)
    except Exception as error:
        report['failures'].append(f'{type(error).__name__}: {error}')
        if brain is not None:
            try:
                report['tail'] = brain.tail(30)
            except Exception:
                pass
    finally:
        if brain is not None:
            try:
                if brain.process:
                    exit_code = brain.stop('eof')
                leftovers = brain.leftovers()
            except Exception as error:
                report['failures'].append(f'stop: {type(error).__name__}: {error}')
            try:
                brain.close()
            except Exception as error:
                report['failures'].append(f'close: {type(error).__name__}: {error}')
            external = getattr(brain, 'external', None)
    report.update(exit_code=exit_code, leftovers=leftovers, external_connections=external)
    if exit_code is not None and exit_code != 0:
        report['failures'].append(f'exit code {exit_code}')
    if leftovers:
        report['failures'].append(f'停止后残留进程：{leftovers}')
    if external:
        report['failures'].append(f'外部连接：{external}')
    report['ok'] = not report['failures']
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + '\n', encoding='utf-8', newline='\n')
    print(text)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
