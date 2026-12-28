"""Pause is an opt-out of automatic work. Only synthetic logs below the test home are used."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import memory
import index_store
from extra_sources import DETECTED


class ManualSources(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.enterContext(patch.dict(os.environ, {
            'AGENT_MEMORY_HOST':'bohrium', 'AGENT_MEMORY_DIR':str(self.home/'store'),
            'AGENT_MEMORY_USER_DIR':str(self.home), 'AGENT_MEMORY_CHATGPT_EXPORTS':str(self.home/'exports'),
            'AGENT_MEMORY_MODEL_DIR':str(self.home/'no-model'), 'AGENT_MEMORY_INDEX_DAYS':'0',
        }))
        self.db = memory.connect(self.home/'store/history-v1.sqlite')
        self.addCleanup(self.db.close)
        self.op('index_manage', action='pause')

    def op(self, op, **kw):
        return memory.dispatch(dict(op=op, **kw), self.db, self.home/'empty')

    def sources(self):
        return {s['source']:s for s in self.op('sources')['sources']}

    def codex(self, number):
        folder = self.home/'.codex/sessions/2026/12/28'
        folder.mkdir(parents=True, exist_ok=True)
        sid = f'aaaaaaaa-0000-4000-8000-{number:012}'
        rows = [dict(type='session_meta', payload=dict(id=sid, cwd='D:/synthetic')),
                dict(type='event_msg', timestamp='2026-12-28T01:00:00Z',
                     payload=dict(type='user_message', message=f'合成测试 SAMPLE{number}'))]
        (folder/f'rollout-x-{sid}.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8')

    def test_manual_reads_during_pause_then_resume(self):
        self.codex(1001)
        self.op('set_source', source='codex', enabled=True)
        for name in ('index', 'nightly'):
            self.assertTrue(self.op(name)['paused'])
        self.assertTrue(self.op('sync', kind='startup')['coverage']['paused'])
        self.assertEqual(self.op('pair_search', query='SAMPLE1001')['total'], 0)
        start = time.monotonic()
        self.op('manual_refresh')
        row = self.sources()['codex']
        self.assertEqual((row['state'],row['documents']), ('ok',1))
        self.assertEqual(self.op('pair_search', query='SAMPLE1001')['total'], 1)
        self.assertLess(time.monotonic()-start, 10)
        self.assertTrue(self.op('status')['index']['paused'])
        self.assertTrue(self.op('minilm_index')['skipped'])
        self.codex(1002)
        self.op('nightly')
        self.assertEqual(self.sources()['codex']['documents'], 1)
        self.op('index_manage', action='resume')
        self.op('sync', kind='startup')
        self.assertEqual(self.sources()['codex']['documents'], 2)

    def test_only_installed_unreadable_clients_are_listed_even_with_old_enabled_rows(self):
        self.assertTrue(DETECTED.keys().isdisjoint(self.sources()))
        for key, (_, folder, _) in DETECTED.items():
            (self.home/folder).mkdir(parents=True, exist_ok=True)
            index_store.set_source(self.db, key, True)
            index_store.record_source(self.db, key, 'ok')
        self.op('manual_refresh')
        sources = self.sources()
        self.assertEqual(len(DETECTED),14)
        self.assertEqual({key for key,s in sources.items() if not s.get('supported', True)},set(DETECTED))
        for key in DETECTED:
            self.assertFalse(index_store.source_enabled(self.db, key))
            self.assertFalse(sources[key]['enabled'])
            self.assertNotEqual(sources[key]['state'],'ok')
            self.assertTrue(sources[key]['note'])
            self.assertEqual(self.db.execute('SELECT enabled FROM source_policy WHERE source=?',(key,)).fetchone()[0],1)

    def test_paused_directory_registration_upgrades_only_the_chosen_client(self):
        (self.home/DETECTED['trae'][1]).mkdir(parents=True)
        self.assertEqual(set(DETECTED) & self.sources().keys(),{'trae'})
        exports = self.home/'synthetic'
        exports.mkdir()
        (exports/'demo.md').write_text('# 归档\nEXPORTED777', encoding='utf-8')
        self.op('register_archive', name='Trae CN', folder=str(exports))
        self.op('sync', kind='register', folders=[str(exports)])
        row = self.sources()['trae']
        self.assertTrue(row['supported'] and row['enabled'])
        self.assertEqual(row['documents'],1)
        self.assertTrue(self.op('sources')['paused'])
        self.op('unregister_archive', folder=str(exports))
        self.assertFalse(self.sources()['trae']['supported'])

    def test_missing_chatgpt_export_and_empty_codex_give_next_step(self):
        (self.home/'.codex').mkdir()
        for key in ('chatgpt','codex'):
            self.op('set_source',source=key,enabled=True)
        self.op('manual_refresh')
        rows = self.sources()
        self.assertIn('导入 ChatGPT 会话',rows['chatgpt']['note'])
        self.assertIn(str(self.home/'.codex'), rows['codex']['note'])
        self.assertEqual(rows['codex']['state'],'absent')

    def test_manual_refresh_reports_moving_source_progress_while_paused(self):
        for i in range(40):
            self.codex(i)
        self.op('set_source', source='codex', enabled=True)
        progress = []
        memory.dispatch(dict(op='manual_refresh'), self.db, self.home/'empty',progress=progress.append)
        done = [p['done'] for p in progress if p['source']=='codex' and p['total']==40]
        self.assertEqual(done, list(range(41)))
        self.assertEqual(self.sources()['codex']['documents'], 40)
