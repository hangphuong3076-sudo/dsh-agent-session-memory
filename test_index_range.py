import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch

import msgpack

import archives
import extra_sources
import index_admin
import index_store
import memory
import native_sources
import origins

os.environ.setdefault('AGENT_MEMORY_INDEX_DAYS','0')


DAY = 86_400_000


def file(path, text, age_days):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    stamp = time.time() - age_days * 86_400
    os.utime(path, (stamp, stamp))
    return path


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace('+00:00', 'Z')


def messages(identifier, updated, title):
    user = {'id':'u', 'parent':None, 'children':['a'], 'message':{
        'id':'u', 'author':{'role':'user'}, 'content':{'content_type':'text','parts':['range fixture '+identifier]},
        'create_time':updated / 1000, 'metadata':{}}}
    assistant = {'id':'a', 'parent':'u', 'children':[], 'message':{
        'id':'a', 'author':{'role':'assistant'}, 'content':{'content_type':'text','parts':['reply']},
        'create_time':updated / 1000, 'metadata':{}}}
    return {'id':identifier,'title':title,'create_time':updated/1000,'update_time':updated/1000,
            'mapping':{'u':user,'a':assistant},'current_node':'a'}


def write_rows(path, rows):
    return file(path, ''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows), 0)


def uuid6_for(ms):
    stamp = ms * 10_000 + 0x01b21dd213814000
    high, middle, low = stamp >> 28, (stamp >> 12) & 0xffff, stamp & 0xfff
    return str(uuid.UUID(fields=(high, middle, 0x6000|low, 0x80, 0x01, 0x123456789abc)))


class IndexRange(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root/'user'
        self.dsh = self.home/'.dsh/sessions'
        self.exports = self.home/'exports'
        self.exports.mkdir(parents=True)
        self.archive = self.root/'registered archive'
        self.archive.mkdir()
        self.now = int(time.time()*1000)
        self.old = self.now-90*DAY
        self.db = memory.connect(self.root/'index.db')
        self.addCleanup(self.db.close)
        self.env = {
            'AGENT_MEMORY_USER_DIR':str(self.home),
            'AGENT_MEMORY_ZCODE_DB':str(self.home/'zcode.sqlite'),
            'AGENT_MEMORY_CHATGPT_EXPORTS':str(self.exports),
            'AGENT_MEMORY_BOHRIUM_DB':str(self.home/'.bohrium'/'brain.db'),
            'AGENT_MEMORY_INDEX_DAYS':'30',
            'AGENT_MEMORY_HOST':'dsh',
        }

    def _dsh(self):
        keys=[]
        for label,age,updated in (('new',1,self.now),('old',90,self.old)):
            path=self.dsh/'agent'/label/'session.v1.jsonl'
            write_rows(path,[
                {'type':'session','id':'dsh-'+label,'cwd':'E:/range','delegationDepth':0},
                {'type':'session/title','data':{'title':'DSH '+label}},
                {'type':'user/message','seq':1,'time':updated,
                 'data':{'source':{'kind':'user'},'content':[{'type':'text','text':'dsh '+label}]}},
            ])
            stamp=time.time()-age*86_400
            os.utime(path,(stamp,stamp))
            keys.append(str(path))
        return ('dsh',*keys)

    def _native(self, source, identifier, age, timestamp):
        when=iso(timestamp)
        if source=='codex':
            identifier=str(uuid.uuid5(uuid.NAMESPACE_URL,'range:'+identifier))
            path=self.home/'.codex/sessions/2026/12/20'/f'rollout-{identifier}.jsonl'
            events=[{'type':'session_meta','payload':{'id':identifier,'cwd':'E:/range'}},
                    {'type':'event_msg','timestamp':when,'payload':{'type':'user_message','message':f'{source} {identifier}'}}]
        elif source=='claude':
            path=self.home/'.claude/projects/E--range'/f'{identifier}.jsonl'
            events=[{'type':'user','timestamp':when,'cwd':'E:/range',
                     'message':{'role':'user','content':[{'type':'text','text':f'{source} {identifier}'}]}}]
        elif source=='kimi':
            folder=self.home/'.kimi-code/sessions/project'/f'session_{identifier}'
            path=folder/'agents/main/wire.jsonl'
            (folder/'state.json').parent.mkdir(parents=True,exist_ok=True)
            (folder/'state.json').write_text(json.dumps({'cwd':'E:/range','title':identifier}),encoding='utf-8')
            events=[{'type':'agent.message.appended','timestamp':when,'message':{'message':{
                'role':'user','content':[{'type':'text','text':f'{source} {identifier}'}]},'meta':{'source':'input'}}}]
        elif source=='workbuddy':
            path=self.home/'.workbuddy/projects/E--range'/f'{identifier}.jsonl'
            events=[{'type':'ai-title','aiTitle':('W'*300)},
                    {'type':'message','timestamp':when,'cwd':'E:/range','role':'user','content':f'{source} {identifier}'}]
        elif source=='pi':
            path=self.home/'.pi/agent/sessions'/f'group_{identifier}'/f'session_{identifier}.jsonl'
            events=[{'type':'message','timestamp':when,'cwd':'E:/range','message':{'role':'user','content':[
                {'type':'text','text':f'{source} {identifier}'}]}}]
        else:
            path=self.home/'.openclaw/agents/main/sessions'/f'{identifier}.jsonl'
            events=[{'type':'message','timestamp':when,'cwd':'E:/range','message':{'role':'user','content':[
                {'type':'text','text':f'{source} {identifier}'}]}}]
        write_rows(path,events)
        stamp=time.time()-age*86_400
        os.utime(path,(stamp,stamp))
        return f'{source}://{identifier}'

    def _databases(self):
        pairs=[]
        self.assertEqual(native_sources.uuid6_timestamp(uuid6_for(self.now)),self.now)
        zcode=self.home/'zcode.sqlite'
        with closing(sqlite3.connect(zcode)) as src:
            src.executescript('''
                CREATE TABLE session(id TEXT,title TEXT,directory TEXT,time_updated INTEGER,parent_id TEXT,time_deleted INTEGER);
                CREATE TABLE message(id TEXT,session_id TEXT,data TEXT,sequence INTEGER,time_created INTEGER);
                CREATE TABLE part(id INTEGER PRIMARY KEY,message_id TEXT,session_id TEXT,time_created INTEGER,time_updated INTEGER,data TEXT,sequence INTEGER);
            ''')
            for suffix,updated in (('new',self.now),('old',self.old)):
                sid='z-'+suffix
                src.execute('INSERT INTO session VALUES(?,?,?,?,NULL,NULL)',(sid,'ZCode '+suffix,'E:/range',updated))
                src.execute('INSERT INTO message VALUES(?,?,?,?,?)',('m-'+sid,sid,json.dumps({'role':'user'}),1,updated))
                src.execute('INSERT INTO part VALUES(?,?,?,?,?,?,?)',(None,'m-'+sid,sid,updated,updated,
                    json.dumps({'type':'text','text':'zcode '+suffix}),1))
            src.commit()
        pairs.extend([('zcode','zcode://z-new','zcode://z-old')])

        chatlab=self.home/'.chatlab/ai/conversations.db'
        chatlab.parent.mkdir(parents=True)
        with closing(sqlite3.connect(chatlab)) as src:
            src.executescript('''
                CREATE TABLE ai_conversation(id TEXT,title TEXT,updated_at INTEGER);
                CREATE TABLE ai_message(id TEXT,conversation_id TEXT,role TEXT,content TEXT,timestamp INTEGER,content_blocks TEXT);
            ''')
            for suffix,updated in (('new',self.now),('old',self.old)):
                sid='c-'+suffix
                src.execute('INSERT INTO ai_conversation VALUES(?,?,?)',(sid,'ChatLab '+suffix,updated))
                src.execute('INSERT INTO ai_message VALUES(?,?,?,?,?,?)',('m-'+sid,sid,'user','chatlab '+suffix,updated,'[]'))
            src.commit()
        pairs.append(('chatlab','chatlab://c-new','chatlab://c-old'))

        evo=self.home/'.config/evoscientist/sessions.db'
        evo.parent.mkdir(parents=True)
        with closing(sqlite3.connect(evo)) as src:
            src.execute('CREATE TABLE writes(thread_id TEXT,checkpoint_ns TEXT,channel TEXT,type TEXT,value BLOB,checkpoint_id TEXT)')
            for suffix,updated in (('new',self.now),('old',self.old)):
                sid='e-'+suffix
                checkpoint=uuid6_for(updated)
                payload=msgpack.packb(msgpack.ExtType(2,msgpack.packb(
                    [None,'HumanMessage',{'id':'m-'+sid,'content':'evoscientist '+suffix}],use_bin_type=True)),use_bin_type=True)
                src.execute('INSERT INTO writes VALUES(?,?,?,?,?,?)',(sid,'','messages','msgpack',payload,checkpoint))
            src.commit()
        pairs.append(('evoscientist','evoscientist://e-new','evoscientist://e-old'))

        brain=self.home/'.bohrium/brain.db'
        brain.parent.mkdir(parents=True)
        with closing(sqlite3.connect(brain)) as src:
            src.executescript('CREATE TABLE sessions(id TEXT,updated_at INTEGER,workspace_path TEXT,parent_session_id TEXT);'
                              'CREATE TABLE events(session_id TEXT,seq INTEGER,type TEXT,data TEXT);')
            for suffix,updated in (('new',self.now),('old',self.old)):
                sid='b-'+suffix
                src.execute('INSERT INTO sessions VALUES(?,?,?,NULL)',(sid,updated,'E:/range'))
                event={'type':'user/message','time':updated,'data':{'source':{'kind':'user'},
                    'message':{'content':[{'type':'text','text':'bohrium '+suffix}]}}}
                src.execute('INSERT INTO events VALUES(?,?,?,?)',(sid,1,event['type'],json.dumps(event)))
            src.commit()
        pairs.append(('bohrium','bohrium://b-new','bohrium://b-old'))
        return pairs

    def _exports(self):
        pairs=[]
        file(self.exports/'conversations.json',
             json.dumps([messages('json-new',self.now,'JSON new'),messages('json-old',self.old,'JSON old')],ensure_ascii=False),0)
        pairs.append(('chatgpt','chatgpt://json-new','chatgpt://json-old'))
        zip_path=self.exports/'chatgpt-export-range.zip'
        with zipfile.ZipFile(zip_path,'w') as archive:
            archive.writestr('conversations (1).json',json.dumps([
                messages('zip-new',self.now,'ZIP new'),messages('zip-old',self.old,'ZIP old')],ensure_ascii=False))
        pairs.append(('chatgpt','chatgpt://zip-new','chatgpt://zip-old'))
        for suffix,age in (('new',1),('old',90)):
            path=file(self.exports/f'chatgpt-export-{suffix}.md',f'# ChatGPT Markdown {suffix}\ncontent',age)
            key=extra_sources.identity('chatgpt',str(path))[1]
            pairs.append(('chatgpt',key if suffix=='new' else '',key if suffix=='old' else ''))
        return pairs

    def _all_sources(self):
        pairs=[self._dsh()]
        for source in ('codex','claude','kimi','workbuddy','pi','openclaw'):
            new=self._native(source,source+'-new',1,self.now)
            old=self._native(source,source+'-old',90,self.old)
            pairs.append((source,new,old))
        pairs.extend(self._databases())
        pairs.extend(self._exports())
        archive_source=archives.register(self.db,{'name':'Range Folder','folder':str(self.archive)})['source']
        archive_keys={}
        for suffix,age in (('new',1),('old',90)):
            path=file(self.archive/f'{suffix}.md',f'# Registered {suffix}\nregistered content',age)
            archive_keys[suffix]=extra_sources.identity(archive_source,os.path.realpath(path))[1]
        pairs.append((archive_source,archive_keys['new'],archive_keys['old']))
        return pairs

    def test_every_source_respects_expanding_and_shrinking_the_range(self):
        pairs=self._all_sources()
        expected_older=sum(1 for _,_,old in pairs if old)
        expected_keys={key for _,new,old in pairs for key in (new,old) if key}
        new_keys={new for _,new,_ in pairs if new}
        with patch.dict(os.environ,self.env,clear=False):
            self.assertEqual(index_admin.index_days(self.db),30)
            memory.refresh(self.db,self.dsh)
            indexed={row[0] for row in self.db.execute('SELECT path FROM sources')}
            missing=sorted(new_keys-indexed)
            self.assertFalse(missing,{'missing':missing,'sources':[dict(row) for row in
                self.db.execute('SELECT source,state,note FROM source_state ORDER BY source')]})
            self.assertFalse({old for _,_,old in pairs if old}&indexed)
            self.assertEqual(index_store.index_state(self.db)['range'],{'days':30,'older':expected_older})
            title=self.db.execute("SELECT title FROM sources WHERE path='workbuddy://workbuddy-new'").fetchone()[0]
            self.assertEqual(len(title),200)

            index_store.set_source(self.db,'codex',False)
            self.assertEqual(index_store.index_state(self.db)['range']['older'],expected_older-1)
            index_store.set_source(self.db,'codex',True)
            memory.refresh(self.db,self.dsh)
            self.assertEqual(index_store.index_state(self.db)['range']['older'],expected_older)

            index_admin.set_index_days(self.db,0)
            memory.refresh(self.db,self.dsh)
            indexed={row[0] for row in self.db.execute('SELECT path FROM sources')}
            self.assertTrue(expected_keys<=indexed)
            self.assertEqual(index_store.index_state(self.db)['range'],{'days':0,'older':0})

            index_admin.set_index_days(self.db,30)
            memory.refresh(self.db,self.dsh)
            self.assertTrue(expected_keys<={row[0] for row in self.db.execute('SELECT path FROM sources')})
            self.assertEqual(index_store.index_state(self.db)['range'],{'days':30,'older':0})

            index_store.set_source(self.db,'chatgpt',False)
            self.assertEqual(self.db.execute('SELECT count(*) FROM chatgpt_files').fetchone()[0],0)
            index_store.set_source(self.db,'chatgpt',True)
            index_admin.set_index_days(self.db,0)
            memory.refresh(self.db,self.dsh)
            self.assertTrue(expected_keys<={row[0] for row in self.db.execute('SELECT path FROM sources')})
            index_admin.set_index_days(self.db,30)
            memory.refresh(self.db,self.dsh)

            with patch.object(memory,'read_session',side_effect=AssertionError('read unchanged DSH')), \
                 patch.object(native_sources,'parse_file',side_effect=AssertionError('read unchanged native log')), \
                 patch.object(extra_sources,'settled',side_effect=AssertionError('read unchanged Markdown')), \
                 patch.object(archives,'settled',side_effect=AssertionError('read unchanged registered Markdown')), \
                 patch.object(extra_sources,'_read_zip_member_bounded',side_effect=AssertionError('read unchanged ZIP')), \
                 patch.object(origins,'import_chatgpt',side_effect=AssertionError('read unchanged JSON')):
                memory.refresh(self.db,self.dsh)

    def test_settings_priority_validation_and_manual_chatgpt_import(self):
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(index_admin.index_days(self.db),30)
        with patch.dict(os.environ,{'AGENT_MEMORY_INDEX_DAYS':'90'},clear=False):
            self.assertEqual(index_admin.index_days(self.db),90)
            index_admin.set_index_days(self.db,14)
            self.assertEqual(index_admin.index_days(self.db),14)
            index_admin.set_index_days(self.db,0)
            self.assertEqual(index_admin.index_days(self.db),0)
        index_admin.set_index_days(self.db,14)
        with patch.dict(os.environ,{'AGENT_MEMORY_INDEX_DAYS':'nonsense'},clear=False):
            with closing(memory.connect(self.root/'invalid.db')) as invalid_db:
                self.assertEqual(index_admin.index_days(invalid_db),30)
        for bad in (-1,3651,True,'all'):
            with self.assertRaises(ValueError):
                index_admin.set_index_days(self.db,bad)
        imported=origins.import_chatgpt(self.db,[messages('manual-old',self.old,'Manual old')],
                                        memory.store_external,[])
        self.assertEqual(imported['updated'],1)
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM sources WHERE path='chatgpt://manual-old'").fetchone())
        self.assertEqual(index_admin.index_since(self.db)>0,True)

    def test_rebuild_all_forgets_chatgpt_file_stamps(self):
        file(self.exports/'conversations.json',json.dumps([messages('rebuild-chat',self.now,'Rebuild')]),0)
        with patch.dict(os.environ,self.env,clear=False):
            memory.refresh(self.db,self.dsh)
            self.assertEqual(self.db.execute("SELECT count(*) FROM sources WHERE path='chatgpt://rebuild-chat'").fetchone()[0],1)
            self.assertEqual(self.db.execute('SELECT count(*) FROM chatgpt_files').fetchone()[0],1)
            index_admin.rebuild(self.db,'all')
            self.assertEqual(self.db.execute('SELECT count(*) FROM chatgpt_files').fetchone()[0],0)
            memory.refresh(self.db,self.dsh)
            self.assertEqual(self.db.execute("SELECT count(*) FROM sources WHERE path='chatgpt://rebuild-chat'").fetchone()[0],1)

    def test_enable_chatgpt_clears_legacy_file_stamp(self):
        path=file(self.exports/'conversations.json',
                  json.dumps([messages('legacy-enable',self.now,'Legacy enable')]),0)
        stat=path.stat()
        with patch.dict(os.environ,self.env,clear=False):
            index_store.set_source(self.db,'chatgpt',False)
            with self.db:
                self.db.execute('CREATE TABLE IF NOT EXISTS chatgpt_files(path TEXT PRIMARY KEY,stamp TEXT)')
                self.db.execute('INSERT OR REPLACE INTO chatgpt_files VALUES(?,?)',
                                (str(path),f'{stat.st_size}:{stat.st_mtime_ns}'))
            index_store.set_source(self.db,'chatgpt',True)
            self.assertEqual(self.db.execute('SELECT count(*) FROM chatgpt_files').fetchone()[0],0)
            memory.refresh(self.db,self.dsh)
            self.assertIsNotNone(self.db.execute(
                "SELECT 1 FROM sources WHERE path='chatgpt://legacy-enable'").fetchone())

    def test_bohrium_ingest_records_and_clears_out_of_range_counts(self):
        with patch.dict(os.environ,self.env|{'AGENT_MEMORY_HOST':'bohrium'},clear=False):
            packet={'sessions':[],'live':[],'complete':True,'older':2}
            memory.dispatch({'op':'ingest','packet':packet},self.db,self.home)
            self.assertEqual(index_store.index_state(self.db)['range']['older'],2)
            memory.refresh(self.db,self.dsh)
            self.assertEqual(index_store.index_state(self.db)['range']['older'],2)
            packet['older']=0
            memory.dispatch({'op':'ingest','packet':packet},self.db,self.home)
            self.assertEqual(index_store.index_state(self.db)['range']['older'],0)


if __name__=='__main__':
    unittest.main()
