"""Bohrium adapter isolation and package checks. Synthetic data and temporary directories only."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from zipfile import ZipFile

import index_store
import memory

ROOT = Path(__file__).resolve().parent
ZIP_STAMP = (2026, 1, 1, 0, 0, 0)


def local_brain_database(path, marker):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as source:
        source.executescript('CREATE TABLE sessions(id TEXT,updated_at INTEGER,workspace_path TEXT,parent_session_id TEXT);'
                             'CREATE TABLE events(session_id TEXT,seq INTEGER,type TEXT,data TEXT);')
        source.execute('INSERT INTO sessions VALUES(?,?,?,NULL)', ('decoy', 1796112000000, 'E:/decoy'))
        event = {'type':'user/message', 'seq':0, 'time':1796112000000,
                 'data':{'source':{'kind':'user'},'message':{'content':[{'type':'text','text':marker}]}}}
        source.execute('INSERT INTO events VALUES(?,?,?,?)', ('decoy', 0, 'user/message', json.dumps(event)))
        source.commit()


class BohriumIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = patch.dict(os.environ, {
            'AGENT_MEMORY_HOST':'bohrium', 'AGENT_MEMORY_DIR':str(self.home/'store'),
            'AGENT_MEMORY_USER_DIR':str(self.home/'user'), 'AGENT_MEMORY_MODEL_DIR':str(self.home/'no-model'),
            'AGENT_MEMORY_ZCODE_DB':str(self.home/'no-zcode.sqlite'),
            'AGENT_MEMORY_CHATGPT_EXPORTS':str(self.home/'no-exports'), 'DSH_HOME':str(self.home/'dsh-home'),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = memory.connect(self.home/'store/history-v1.sqlite')
        self.addCleanup(self.db.close)
        self.root = self.home/'dsh-home/sessions'

    def op(self, op, **args):
        return memory.dispatch(dict(op=op, **args), self.db, self.root)

    def ingest(self, packet):
        return self.op('ingest', packet=packet)

    def test_host_managed_ingest_survives_refresh_without_local_bohrium_scan(self):
        local_brain_database(self.home/'user/.bohrium/brain.db', '本地诱饵 LOCALBOHRIUM42')
        event = {'type':'user/message', 'seq':0, 'time':1796112000000,
                 'data':{'source':{'kind':'user'},'message':{'content':[{'type':'text','text':'授权原话 AUTH42'}]}}}
        self.ingest({'sessions':[{'id':'auth-1', 'updated':1796112000000, 'workspace':'E:/allowed',
                                  'last_seq':0, 'events':[[0, 'user/message', event]]}],
                     'live':['auth-1'], 'complete':True})
        result = self.op('sync', kind='startup')
        self.assertNotIn('error', result)
        self.assertEqual(self.db.execute("SELECT state FROM source_state WHERE source='bohrium'").fetchone()[0], 'ok')
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE role!='metadata' AND body LIKE '%AUTH42%'").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE role!='metadata' AND body LIKE '%LOCALBOHRIUM42%'").fetchone()[0], 0)
        self.assertEqual({s['source'] for s in self.op('sources')['sources'] if s['enabled']}, {'bohrium'})
        self.assertEqual(index_store.source_enabled(self.db, 'bohrium'), True)
        self.assertEqual(index_store.source_enabled(self.db, 'claude'), False)

    def test_incomplete_ingest_keeps_previous_content_and_reports_partial(self):
        event = {'type':'user/message', 'seq':0, 'time':1796112000000,
                 'data':{'source':{'kind':'user'},'message':{'content':[{'type':'text','text':'保留的原话 KEEP42'}]}}}
        self.ingest({'sessions':[{'id':'auth-2', 'updated':1796112000000, 'workspace':'E:/allowed',
                                  'last_seq':0, 'events':[[0, 'user/message', event]]}],
                     'live':['auth-2'], 'complete':True})
        note = self.ingest({'sessions':[], 'live':[], 'complete':False, 'note':'未获得当前会话授权，保留上次内容'})
        state, saved = self.db.execute("SELECT state,note FROM source_state WHERE source='bohrium'").fetchone()
        self.assertEqual(state, 'partial')
        self.assertIn('未获得当前会话授权', saved)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE role!='metadata' AND body LIKE '%KEEP42%'").fetchone()[0], 1)
        self.op('sync', kind='startup')
        state, saved = self.db.execute("SELECT state,note FROM source_state WHERE source='bohrium'").fetchone()
        self.assertEqual(state, 'partial')
        self.assertIn('未获得当前会话授权', saved)
        self.assertEqual(self.ingest({'sessions':[], 'live':['auth-2'], 'complete':True})['changed'], 0)


class BohriumPackage(unittest.TestCase):
    def build(self, output):
        done = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(ROOT/'bohrium/build.py'), '--output', str(output)],
                              cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout.strip())

    def test_manifest_contents_timestamps_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first, second = self.build(Path(one)), self.build(Path(two))
            self.assertEqual((first['sha256'], first['size']), (second['sha256'], second['size']))
            archive = Path(one)/first['archive']
            with ZipFile(archive) as package:
                names = set(package.namelist())
                self.assertTrue({'package.json', 'bohrium/host.js', 'bohrium/client.js', 'bohrium/runtime.js',
                                 'bohrium/shell.js', 'host-core.js', 'tool-render.js', 'search-worker.js',
                                 'night-schedule.js', 'memory.py', 'index_store.py', 'extra_sources.py',
                                 'native_sources.py', 'ui/panel.js', 'dictionary.sqlite', 'DICTIONARY-LICENSE.txt',
                                 'README.md', 'bohrium/README.md', 'cordis.patch.yml', 'skills/session-brief/SKILL.md'} <= names)
                self.assertFalse(any(set(Path(name).parts) & {'tests', 'benchmarks', 'private', 'store', '__pycache__', '.git'}
                                     for name in names))
                self.assertFalse(any(Path(name).name.startswith('test_') or name.endswith('.test.mjs') for name in names))
                self.assertTrue(all(info.date_time == ZIP_STAMP for info in package.infolist()))
                manifest = json.loads(package.read('package.json'))
                base = json.loads((ROOT/'package.json').read_text(encoding='utf-8'))
                self.assertEqual(manifest['name'], 'scix-agent-session-memory')
                self.assertEqual(manifest['version'], base['version'])
                self.assertEqual(manifest['type'], 'module')
                self.assertEqual(manifest['exports']['.'], './bohrium/host.js')
                self.assertEqual(manifest['exports']['./client'], './bohrium/client.js')
                self.assertEqual(manifest['dsh']['bundle']['patch'], './cordis.patch.yml')
                self.assertEqual(manifest['dsh']['client']['platform'], 'web')
                self.assertIn('@deepseek-ai/dsh-tools', manifest['peerDependencies'])
                self.assertIn('scix-agent-session-memory', package.read('cordis.patch.yml').decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
