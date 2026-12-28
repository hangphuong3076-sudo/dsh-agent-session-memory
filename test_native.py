import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import memory
import zstandard
import extra_sources
import native_sources
import origins


def write_log(path,events):
    path.parent.mkdir(parents=True,exist_ok=True)
    binary=''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events).encode()
    path.write_bytes(zstandard.ZstdCompressor().compress(binary) if path.suffix=='.zst' else binary)


def codex_fixture(home,answer='**红杉答案**'):
    sid='12345678-1234-1234-1234-123456789012'
    path=home/'.codex/sessions/2026/11/20'/('rollout-2026-11-20T20-00-00-'+sid+'.jsonl.zst')
    events=[dict(type='session_meta',payload={'id':sid,'cwd':'E:/虚构项目'})]
    for t,b in [('UserMessage','红杉问题'),('AgentMessage',answer)]:
        item=dict(type=t,id=t,content=[dict(type='Text',text=b)])
        events.append(dict(type='event_msg',payload=dict(type='item_completed',item=item)))
    events.append(dict(type='response_item',payload=dict(type='message',role='user',content=[dict(type='input_text',text='自动注入')])) )
    write_log(path,events)
    return sid


class LocalSources(unittest.TestCase):
    def test_compressed_sessions_explain_how_to_install_zstandard(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'session.jsonl.zst'
            path.write_bytes(b'compressed')
            with patch.object(native_sources,'decoder',return_value=None):
                with self.assertRaisesRegex(ValueError,'python -m pip install zstandard'):
                    list(native_sources.lines(path,{}))

    def test_codex_zst_transcript_renders_markdown(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            markdown="# 标题\n\n- 中文列表\n- English item\n\n```python\nprint('ready')\n```"
            sid=codex_fixture(home,markdown)
            with closing(memory.connect(home/'cache.db')) as db:
                native_sources.file_index('codex',home,db,memory.store_external,memory.clear_source)
                transcript=memory.dispatch({'op':'transcript','session':'codex:'+sid},db,home)
                turn=next(turn for turn in transcript['turns'] if turn['markdown']==markdown)
                self.assertIn('<ul>',turn['html'])
                self.assertIn('<pre><code class="language-python">',turn['html'])
                self.assertNotIn('&lt;pre&gt;',turn['html'])

    def test_codex_log_with_response_items_only(self):
        """Some Codex logs hold the conversation only as response items. What Codex put in front of it is not the user's."""
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'rollout-2026-12-28T01-00-00-12345678-1234-1234-1234-123456789012.jsonl'
            said=lambda role,text:dict(type='response_item',timestamp='2026-12-28T01:00:00Z',payload=dict(type='message',role=role,content=[dict(type='input_text',text=text)]))
            write_log(path,[dict(type='session_meta',payload=dict(id='x',cwd='E:/虚构项目')),said('developer','内部说明'),said('user','<environment_context>路径</environment_context>'),
                            said('user','石英舟先用王水泡过夜。'),said('assistant','明白。')])
            rows,cwd,title,updated,operations=native_sources.parse_file('codex',path,{})
            self.assertEqual([(r[1],r[2]) for r in rows],[('user','石英舟先用王水泡过夜。'),('assistant','明白。')])
            self.assertEqual(cwd,'E:/虚构项目')
            message=lambda kind,text:dict(type='event_msg',timestamp='2026-12-28T01:00:00Z',payload=dict(type=kind,message=text))
            write_log(path,[message('user_message','石英舟先用王水泡过夜。'),said('user','自动注入'),message('agent_message','明白。'),said('assistant','明白。')])
            self.assertEqual([r[2] for r in native_sources.parse_file('codex',path,{})[0]],['石英舟先用王水泡过夜。','明白。'])

    def test_codex_claude_and_workbuddy_tool_records(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            codex=home/'codex.jsonl'
            write_log(codex,[
                {'type':'session_meta','payload':{'id':'codex-sample','cwd':'E:/project'}},
                {'type':'response_item','timestamp':'2026-11-30T10:00:00Z','payload':{
                    'type':'function_call','name':'Read','call_id':'read-1',
                    'arguments':json.dumps({'file_path':'E:/docs/guide.md'})}},
                {'type':'response_item','timestamp':'2026-11-30T10:00:01Z','payload':{
                    'type':'custom_tool_call','name':'exec','call_id':'exec-1',
                    'input':json.dumps({'command':['git','status']})}},
                {'type':'response_item','timestamp':'2026-11-30T10:00:02Z','payload':{
                    'type':'local_shell_call','call_id':'shell-1','command':['python','-V']}},
                {'type':'response_item','payload':{'type':'function_call_output','call_id':'read-1','output':'x'*400000}},
            ])
            codex_ops=native_sources.parse_file('codex',codex,{})[4]
            self.assertEqual([(o['tool'],o['target'],o['reported_error']) for o in codex_ops],[
                ('Read','E:/docs/guide.md',None),('exec','git status',None),('local_shell','python -V',None)])

            claude=home/'claude.jsonl'
            write_log(claude,[
                {'type':'assistant','timestamp':'2026-11-30T10:01:00Z','message':{'role':'assistant','content':[
                    {'type':'tool_use','id':'claude-1','name':'Read','input':{'file_path':'E:/docs/readme.md'}}]}},
                {'type':'user','timestamp':'2026-11-30T10:01:01Z','message':{'role':'user','content':[
                    {'type':'tool_result','tool_use_id':'claude-1','is_error':True,'content':'failed'}]}},
            ])
            claude_ops=native_sources.parse_file('claude',claude,{})[4]
            self.assertEqual([(o['tool'],o['target'],o['reported_error']) for o in claude_ops],
                             [('Read','E:/docs/readme.md',True)])

            workbuddy=home/'workbuddy.jsonl'
            write_log(workbuddy,[
                {'type':'function_call','timestamp':1796002486959,'callId':'wb-1','name':'Bash',
                 'arguments':json.dumps({'command':'pytest -q'})},
                {'type':'function_call_result','timestamp':1796002486967,'callId':'wb-1','name':'Bash','status':'failed'},
            ])
            workbuddy_ops=native_sources.parse_file('workbuddy',workbuddy,{})[4]
            self.assertEqual([(o['tool'],o['target'],o['reported_error']) for o in workbuddy_ops],
                             [('Bash','pytest -q',True)])

    def test_kimi_tool_catalog_is_not_mistaken_for_tool_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'wire.jsonl'
            write_log(path,[
                {'type':'tool_select.initialized','tools':[{'name':'Read'}]},
                {'type':'tools.update_store','key':'todos','value':[{'title':'Inspect','status':'done'}]},
                {'type':'agent.message.appended','message':{'message':{'role':'user','content':'hello'},
                 'meta':{'source':'input'}}},
            ])
            self.assertEqual(native_sources.parse_file('kimi',path,{})[4],[])

    def test_kimi_tool_calls_are_kept_on_assistant_and_tool_events(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'wire.jsonl'
            write_log(path,[
                {'type':'agent.message.appended','timestamp':'2026-11-30T10:03:00Z','message':{
                    'message':{'role':'assistant','toolCalls':[{'type':'function','id':'k-1','name':'Read',
                        'arguments':json.dumps({'file_path':'E:/kimi/a.md'})}]},'meta':{}}},
                {'type':'agent.message.appended','timestamp':'2026-11-30T10:03:01Z','message':{
                    'message':{'role':'tool','toolCallId':'k-1','content':'ok'},'meta':{'source':'tool'}}},
            ])
            operations=native_sources.parse_file('kimi',path,{})[4]
            self.assertEqual([(op['tool'],op['target'],op['reported_error']) for op in operations],
                             [('Read','E:/kimi/a.md',None)])

    def test_pi_tool_call_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'pi.jsonl'
            write_log(path,[{'type':'message','timestamp':'2026-11-30T10:04:00Z','message':{
                'role':'assistant','content':[{'type':'toolCall','id':'p-1','name':'read',
                    'arguments':{'path':'E:/pi/a.md'}}]}}])
            operations=native_sources.parse_file('pi',path,{})[4]
            self.assertEqual([(op['tool'],op['target'],op['reported_error']) for op in operations],
                             [('read','E:/pi/a.md',None)])

    def test_openclaw_tool_call_and_result_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'openclaw.jsonl'
            write_log(path,[
                {'type':'message','timestamp':'2026-11-30T10:02:00Z','message':{'role':'assistant','content':[
                    {'type':'toolCall','id':'oc-1','name':'read','arguments':{'path':'E:/project/a.md'}}]}},
                {'type':'message','timestamp':'2026-11-30T10:02:01Z','message':{
                    'role':'tool','toolCallId':'oc-1','toolName':'read','isError':False,'content':[{'type':'text','text':'ok'}]}},
            ])
            operations=native_sources.parse_file('openclaw',path,{})[4]
            self.assertEqual([(op['tool'],op['target'],op['reported_error']) for op in operations],
                             [('read','E:/project/a.md',None)])

    def test_bohrium_and_zcode_tool_records(self):
        with tempfile.TemporaryDirectory() as folder, closing(memory.connect(Path(folder)/'cache.db')) as db:
            home=Path(folder)
            brain=home/'.bohrium/brain.db'
            brain.parent.mkdir(parents=True)
            with closing(sqlite3.connect(brain)) as source:
                source.executescript('CREATE TABLE sessions(id TEXT,updated_at INTEGER,workspace_path TEXT,parent_session_id TEXT);'
                                     'CREATE TABLE events(session_id TEXT,seq INTEGER,type TEXT,data TEXT);')
                source.execute('INSERT INTO sessions VALUES(?,?,?,NULL)',('brain-1',1796002486000,'E:/brain'))
                events=[
                    {'type':'user/message','time':1796002486000,'data':{'source':{'kind':'user'},'message':{'content':'Bohrium prompt'}}},
                    {'type':'tool/call','time':1796002486010,'data':{'callId':'b-1','name':'Read','arguments':json.dumps({'path':'E:/brain/data.csv'})}},
                    {'type':'tool/result','time':1796002486020,'data':{'message':{'toolCallId':'b-1','isError':True}}},
                ]
                for seq,event in enumerate(events,1):
                    source.execute('INSERT INTO events VALUES(?,?,?,?)',('brain-1',seq,event['type'],json.dumps(event)))
                source.commit()
            self.assertEqual(native_sources.bohrium(home,db,memory.store_external,memory.clear_source),'已扫描本地会话库')
            op=db.execute("SELECT tool,target,reported_error FROM operations WHERE path='bohrium://brain-1'").fetchone()
            self.assertEqual((op['tool'],op['target'],op['reported_error']),('Read','E:/brain/data.csv',1))

            zcode=home/'zcode.sqlite'
            with closing(sqlite3.connect(zcode)) as source:
                source.executescript('''
                    CREATE TABLE session(id TEXT,title TEXT,directory TEXT,time_updated INTEGER,parent_id TEXT,time_deleted INTEGER);
                    CREATE TABLE message(id TEXT,session_id TEXT,data TEXT,sequence INTEGER,time_created INTEGER);
                    CREATE TABLE part(id INTEGER PRIMARY KEY,message_id TEXT,session_id TEXT,time_created INTEGER,time_updated INTEGER,data TEXT,sequence INTEGER);
                ''')
                source.execute('INSERT INTO session VALUES(?,?,?,?,NULL,NULL)',('z-1','ZCode','E:/zcode',1796002486000))
                source.execute('INSERT INTO message VALUES(?,?,?,?,?)',
                               ('m-1','z-1',json.dumps({'role':'assistant'}),1,1796002486000))
                source.execute('INSERT INTO part VALUES(?,?,?,?,?,?,?)',(1,'m-1','z-1',1796002486000,1796002486000,
                               json.dumps({'type':'text','text':'ZCode prompt'}),1))
                source.execute('INSERT INTO part VALUES(?,?,?,?,?,?,?)',(2,'m-1','z-1',1796002486010,1796002486020,
                               json.dumps({'type':'tool','tool':'Read','state':{'status':'error','input':{'file_path':'E:/zcode/a.txt'},'time':{'end':1796002486020}}}),2))
                source.commit()
            with patch.dict(os.environ,{'AGENT_MEMORY_ZCODE_DB':str(zcode)}):
                self.assertEqual(origins.sync_zcode(db,memory.store_external,memory.clear_source),'已连接')
            op=db.execute("SELECT tool,target,reported_error FROM operations WHERE path='zcode://z-1'").fetchone()
            self.assertEqual((op['tool'],op['target'],op['reported_error']),('Read','E:/zcode/a.txt',1))

    def test_chatlab_and_evoscientist_tool_records(self):
        import msgpack
        with tempfile.TemporaryDirectory() as folder, closing(memory.connect(Path(folder)/'cache.db')) as db:
            home=Path(folder)
            chatlab=home/'.chatlab/ai/conversations.db'
            chatlab.parent.mkdir(parents=True)
            with closing(sqlite3.connect(chatlab)) as source:
                source.executescript('''
                    CREATE TABLE ai_conversation(id TEXT,title TEXT,updated_at INTEGER);
                    CREATE TABLE ai_message(id TEXT,conversation_id TEXT,role TEXT,content TEXT,timestamp INTEGER,content_blocks TEXT);
                ''')
                source.execute('INSERT INTO ai_conversation VALUES(?,?,?)',('c1','ChatLab',1796002486000))
                blocks=[{'type':'tool','tool':{'name':'Read','params':{'file_path':'E:/chatlab/a.md'},'status':'error'}}]
                source.execute('INSERT INTO ai_message VALUES(?,?,?,?,?,?)',
                               ('m1','c1','assistant','visible reply',1796002486000,json.dumps(blocks)))
                source.commit()
            self.assertEqual(extra_sources.chatlab(home,db,memory.store_external,memory.clear_source),'已扫描本地会话库')
            op=db.execute("SELECT tool,target,reported_error FROM operations WHERE path='chatlab://c1'").fetchone()
            self.assertEqual((op['tool'],op['target'],op['reported_error']),('Read','E:/chatlab/a.md',1))

            evo=home/'.config/evoscientist/sessions.db'
            evo.parent.mkdir(parents=True)
            with closing(sqlite3.connect(evo)) as source:
                source.execute('CREATE TABLE writes(thread_id TEXT,checkpoint_ns TEXT,channel TEXT,type TEXT,value BLOB,checkpoint_id TEXT)')
                def serialized(kind,payload):
                    return msgpack.packb(msgpack.ExtType(2,msgpack.packb(
                        [None,kind,payload],use_bin_type=True)),use_bin_type=True)
                ai={'id':'ai1','content':'visible reply','tool_calls':[
                    {'name':'Read','args':{'path':'E:/evo/data.csv'},'id':'evo-call','type':'tool_call'}]}
                tool={'id':'tool1','content':'failed','name':'Read','tool_call_id':'evo-call','status':'error'}
                for payload in (ai,tool):
                    kind='AIMessage' if payload is ai else 'ToolMessage'
                    source.execute('INSERT INTO writes VALUES(?,?,?,?,?,?)',
                                   ('t1','','messages','msgpack',serialized(kind,payload),'invalid-checkpoint'))
                source.commit()
            self.assertEqual(extra_sources.evoscientist(home,db,memory.store_external,memory.clear_source),'已扫描本地会话库')
            op=db.execute("SELECT tool,target,reported_error FROM operations WHERE path='evoscientist://t1'").fetchone()
            self.assertEqual((op['tool'],op['target'],op['reported_error']),('Read','E:/evo/data.csv',1))

    def test_operation_pagination(self):
        with tempfile.TemporaryDirectory() as folder, closing(memory.connect(Path(folder)/'cache.db')) as db:
            entries=[dict(tool='tool-'+str(i),target='target-'+str(i),time=i,reported_error=None) for i in range(22)]
            memory.store_external(db,'codex://page','stamp','codex:page','E:/project','paged',100,
                                  [('m','user','pagination fixture',100)],entries)
            first=memory.dispatch({'op':'operations','session':'codex:page'},db,Path(folder))
            second=memory.dispatch({'op':'operations','session':'codex:page','offset':20},db,Path(folder))
            self.assertEqual((first['total'],len(first['operations']),first['more']),(22,20,True))
            self.assertEqual((second['total'],len(second['operations']),second['more']), (22,2,False))
            self.assertEqual((first['operations'][0]['tool'],second['operations'][-1]['tool']),('tool-21','tool-0'))
            db.execute('INSERT INTO choices VALUES(?,?,NULL,?)',('reader','["codex:page"]','fixture'))
            selected=memory.dispatch({'op':'select','chat':'reader','number':1},db,Path(folder))
            self.assertEqual(selected['operation_count'],22)
            self.assertEqual([op['tool'] for op in selected['recent_operations']],
                             ['tool-'+str(i) for i in range(14,22)])

    def test_an_index_with_whole_prompts_as_titles_is_slimmed_once_and_not_read_again(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            sid=codex_fixture(home)
            long='红杉项目的完整要求。'*3000
            with closing(sqlite3.connect(home/'.codex/state_5.sqlite')) as state, state:
                state.execute('CREATE TABLE threads(id TEXT,cwd TEXT,title TEXT,source TEXT)')
                state.execute('INSERT INTO threads VALUES(?,?,?,?)',(sid,'E:/虚构项目',long,'cli'))
            path='codex://'+sid
            index=lambda db:native_sources.file_index('codex',home,db,memory.store_external,memory.clear_source)
            with closing(memory.connect(home/'cache.db')) as db:
                index(db)
                fresh={table:[tuple(r) for r in db.execute('SELECT * FROM '+table)] for table in ('sources','operation_sources','messages','idx')}
                self.assertEqual(len(fresh['sources'][0][4]),200)
                self.assertLess(len(fresh['sources'][0][1]),200)
                # What 0.12 left behind.
                stat=next((home/'.codex/sessions').rglob('*.zst')).stat()
                stamp=f'2:{stat.st_mtime_ns}:{stat.st_size}:'+long
                with db:
                    db.execute('UPDATE sources SET stamp=?,title=?',(stamp,long))
                    db.execute('UPDATE operation_sources SET stamp=?',(stamp,))
                    mid=db.execute("SELECT id FROM messages WHERE role='metadata'").fetchone()[0]
                    db.execute('UPDATE messages SET body=? WHERE id=?',(long+' E:/虚构项目',mid))
                    db.execute('UPDATE idx SET words=? WHERE rowid=?',(' '.join(memory.terms(long)),mid))
                    db.execute("UPDATE index_meta SET value='0.10.0' WHERE key='schema'")
                    db.execute('CREATE INDEX msg_path ON messages(path)')
            with closing(memory.connect(home/'cache.db')) as db:
                for table,rows in fresh.items():
                    self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM '+table)],rows,table)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='msg_path'").fetchone())
                with patch.object(native_sources,'parse_file',side_effect=AssertionError('an unchanged chat was read again')):
                    index(db)
                db.execute("INSERT INTO idx(idx) VALUES('integrity-check')")

    def test_operation_backfill_does_not_reinsert_unchanged_messages(self):
        with tempfile.TemporaryDirectory() as folder, closing(memory.connect(Path(folder)/'cache.db')) as db:
            home=Path(folder)
            sid='12345678-1234-1234-1234-123456789011'
            path=home/'.codex/sessions/2026/11/30'/('rollout-2026-11-30T10-00-00-'+sid+'.jsonl')
            write_log(path,[
                {'type':'session_meta','payload':{'id':sid,'cwd':'E:/project'}},
                {'type':'event_msg','timestamp':'2026-11-30T10:00:00Z','payload':{
                    'type':'item_completed','item':{'type':'UserMessage','id':'user-1','content':[{'type':'Text','text':'original message'}]}}},
                {'type':'response_item','timestamp':'2026-11-30T10:00:01Z','payload':{
                    'type':'function_call','name':'Read','call_id':'call-1','arguments':json.dumps({'path':'E:/project/file.txt'})}},
            ])
            stat=path.stat()
            stamp=f"2:{stat.st_mtime_ns}:{stat.st_size}:"
            db.execute("INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?,?)",
                       ('2026-11-30','sig','built',1,0,'{}',0,0,0))
            memory.store_external(db,'codex://'+sid,stamp,'codex:'+sid,'E:/project','Existing title',100,
                                  [('old-ref','user','existing indexed message',1796002486000)])
            db.execute("DELETE FROM operations WHERE path=?",('codex://'+sid,))
            db.execute("DELETE FROM operation_sources WHERE path=?",('codex://'+sid,))
            db.execute("DELETE FROM daily_dirty")
            before_ids=[r[0] for r in db.execute('SELECT id FROM messages WHERE path=? ORDER BY id',('codex://'+sid,))]
            before_dirty=[r[0] for r in db.execute('SELECT day FROM daily_dirty ORDER BY day')]
            native_sources.file_index('codex',home,db,memory.store_external,memory.clear_source)
            after_ids=[r[0] for r in db.execute('SELECT id FROM messages WHERE path=? ORDER BY id',('codex://'+sid,))]
            after_dirty=[r[0] for r in db.execute('SELECT day FROM daily_dirty ORDER BY day')]
            self.assertEqual(after_ids,before_ids)
            self.assertEqual(after_dirty,before_dirty)
            self.assertEqual(db.execute('SELECT count(*) FROM operations WHERE path=?',('codex://'+sid,)).fetchone()[0],1)
    def test_categorize_read_and_search_distinct_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            with patch.dict(os.environ,{'AGENT_MEMORY_USER_DIR':folder,'AGENT_MEMORY_ZCODE_DB':str(home/'absent.sqlite'),'AGENT_MEMORY_CHATGPT_EXPORTS':str(home/'empty')}), closing(memory.connect(home/'index.db')) as db:
                sid=codex_fixture(home)
                exports=home/'Downloads';exports.mkdir()
                export='# 跨端验收\n\n> 红杉问题\n\n**红杉答案**'
                (exports/'chatgpt-export_验收.md').write_text(export,encoding='utf8')
                kimi=home/'.kimi-code/sessions/proj/session_123'
                (kimi/'agents/main').mkdir(parents=True)
                (kimi/'state.json').write_text(json.dumps(dict(id='123',cwd='E:/虚构项目',title='Kimi 样例')))
                events=[]
                for r,b,s in [('user','红杉问题','input'),('assistant','红杉结论','llm'),('user','系统私信','notify')]:
                    events.append(dict(type='agent.message.appended',message={'message':{'role':r,'content':[{'type':'text','text':b}]},'meta':{'source':s}}))
                write_log(kimi/'agents/main/wire.jsonl',events)
                archive=home/'archive';archive.mkdir()
                (archive/'conversation.md').write_text('# 自定义来源\n红杉讨论',encoding='utf8')
                def op(operation,**kw):
                    return memory.dispatch(dict(op=operation,chat='receiver',**kw),db,home/'.dsh/sessions')
                custom=op('register_archive',name='测试客户端',folder=str(archive))['source']
                op('manual_refresh')
                view=op('overview')
                self.assertEqual(view['sessions'],4)
                self.assertEqual(view['frameworks'][custom],'测试客户端')
                self.assertEqual([m['markdown'] for m in op('transcript',session='codex:'+sid)['turns']],['红杉问题','**红杉答案**'])
                self.assertEqual([m['role'] for m in op('transcript',session='kimi:123')['turns']],['user','assistant'])
                c=next(p for p in view['projects'] if p['framework']=='chatgpt')
                transcript=op('transcript',session=c['project_key'])['turns'][0]
                self.assertEqual((transcript['role'],transcript['markdown']),('document',export))
                found=op('search',query='红杉')
                self.assertEqual({c['framework'] for c in found['candidates']},{'Codex','Kimi Code','ChatGPT','测试客户端'})
                for c in found['candidates']:
                    op('select',number=c['number'])
                    self.assertIn('红杉',op('quote',reference=c['hit']['reference'])['quote'])
                self.assertEqual(op('overview')['sessions'],4)
