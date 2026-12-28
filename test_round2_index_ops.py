"""Host-visible index management operations and their interactions with index_admin."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import index_admin
import memory


class IndexManageOps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.env = patch.dict(os.environ, {
            'AGENT_MEMORY_DIR': str(self.home/'store'), 'AGENT_MEMORY_USER_DIR': str(self.home),
            'AGENT_MEMORY_MODEL_DIR': str(self.home/'no-model'), 'AGENT_MEMORY_HOST': 'dsh',
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = memory.connect(self.home/'store/history-v1.sqlite')
        self.addCleanup(self.db.close)
        memory.store_external(self.db, 'kimi://a', 'v1', 'kimi:a', 'E:/甲', '项目甲', 1000,
                              [('1', 'user', 'AP 指年度计划。', 1000), ('2', 'assistant', '收到。', 1001)])
        self.root = self.home/'none'

    def op(self, name, **args):
        return memory.dispatch(dict(op=name, **args), self.db, self.root)

    def test_status_reports_four_resources_and_model_reason(self):
        state = self.op('index_manage', action='status')
        self.assertIn('keyword', state)
        self.assertIn('vectors', state)
        self.assertIn('vocab', state)
        self.assertIn('model', state)
        self.assertFalse(state['model']['ready'])
        self.assertIn('未部署本地模型', state['model']['reason'])
        self.assertEqual(state['keyword']['sessions'], 1)
        self.assertEqual(state['model_mode'], 'auto')
        self.assertFalse(state['paused'])
        self.assertIn('index_bytes', state['disk'])
        self.assertIsNotNone(state['vocab'])
        self.assertIn('stats', state['vocab'])

    def test_pause_blocks_automatic_updates_and_vectors_not_manual_reads(self):
        self.assertEqual(self.op('index_manage', action='pause')['paused'], True)
        self.assertEqual(self.op('sync', kind='startup')['coverage'], {'paused': True})
        self.assertNotIn('paused', self.op('sync', kind='manual')['coverage'])
        self.assertEqual(self.op('index_manage', action='status')['paused'], True)
        paused = self.op('minilm_index')
        self.assertEqual(paused.get('paused'), True)
        self.assertTrue(paused.get('skipped'))
        self.assertEqual(self.op('index_manage', action='resume')['paused'], False)
        self.assertFalse(self.op('index_manage', action='status')['paused'])

    def test_keyword_mode_skips_vectors_and_forces_keyword_search(self):
        self.assertEqual(self.op('index_manage', action='set_model_mode', mode='keyword')['model_mode'], 'keyword')
        skipped = self.op('minilm_index')
        self.assertTrue(skipped.get('skipped'))
        self.assertIn('仅关键词', skipped.get('reason', ''))
        import session_search
        seen = {}
        real = session_search.ranked
        def fake(*args, **kwargs):
            seen.update(kwargs)
            return {'candidates': [], 'total': 0}
        with patch.object(session_search, 'ranked', fake):
            self.op('pair_search', query='年度计划')
        self.assertIs(seen.get('semantic'), False)
        self.assertEqual(self.op('index_manage', action='set_model_mode', mode='auto')['model_mode'], 'auto')

    def test_rebuild_and_clear_need_confirmation_and_keep_keyword_or_original_data(self):
        with self.assertRaises(ValueError):
            self.op('index_manage', action='rebuild')
        with self.assertRaises(ValueError):
            self.op('index_manage', action='clear')
        with self.assertRaises(ValueError):
            self.op('index_manage', action='set_model_mode', mode='other')
        before = self.db.execute('SELECT count(*) FROM messages').fetchone()[0]
        rebuilt = self.op('index_manage', action='rebuild', mode='vectors', confirm=True)
        self.assertEqual(rebuilt['rebuild'], 'vectors')
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], before)
        cleared = self.op('index_manage', action='clear', confirm=True)
        self.assertTrue(cleared['cleared'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
        # The original chat file and manual aliases (outside the DB) were not part of the operation.
        self.assertTrue(index_admin.model_info()['folder'].startswith(str(self.home)))


if __name__ == '__main__':
    unittest.main()
