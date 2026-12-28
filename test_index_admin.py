"""Local index management: clear/rebuild never touches original chats or manual aliases."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import index_admin
import index_store
import memory
import minilm


class IndexAdmin(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.old = patch.dict(os.environ, {'AGENT_MEMORY_DIR': str(self.home/'store'),
                                           'AGENT_MEMORY_USER_DIR': str(self.home),
                                           'AGENT_MEMORY_MODEL_DIR': str(self.home/'no-model')})
        self.old.start()
        self.addCleanup(self.old.stop)
        self.db = memory.connect(self.home/'store/history-v1.sqlite')
        self.addCleanup(self.db.close)

    def seed(self):
        memory.store_external(self.db, 'kimi://a', 'v1', 'kimi:a', 'E:/甲', '项目甲', 1000,
                              [('1', 'user', 'AP 指年度计划。', 1000), ('2', 'assistant', '收到。', 1001)])
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO summary_snapshot VALUES(1,?,?)", ('{"projects":[]}', None))
            self.db.execute("INSERT OR REPLACE INTO daily_runs VALUES(?,?,?,?,?,?,?,?,?)",
                            ('2026-01-01', 'sig', '2026-01-01T00:00:00+08:00', 1, 0, '{}', 1, 2, 0))

    def test_clear_removes_derived_rows_but_keeps_original_chat_and_manual_aliases(self):
        self.seed()
        chat = self.home/'original-chat.jsonl'
        chat.write_text('{"type":"user/message","text":"原始聊天不能删除"}', encoding='utf-8')
        alias = minilm.store() / 'aliases.json'
        alias.parent.mkdir(parents=True, exist_ok=True)
        alias.write_text('{"groups":[["AP","年度计划"]]}', encoding='utf-8')
        alias_hash = hashlib.sha256(alias.read_bytes()).hexdigest()
        chat_hash = hashlib.sha256(chat.read_bytes()).hexdigest()
        result = index_admin.clear(self.db)
        self.assertTrue(result['cleared'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM sources').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM summary_snapshot').fetchone()[0], 0)
        self.assertEqual(hashlib.sha256(alias.read_bytes()).hexdigest(), alias_hash)
        self.assertEqual(hashlib.sha256(chat.read_bytes()).hexdigest(), chat_hash)
        self.assertEqual(alias.read_text(encoding='utf-8'), '{"groups":[["AP","年度计划"]]}')

    def test_pause_resume_and_vector_rebuild_keep_keyword_index(self):
        self.seed()
        self.assertFalse(index_admin.paused(self.db))
        self.assertEqual(index_admin.set_paused(self.db, True), {'paused': True})
        self.assertTrue(index_admin.paused(self.db))
        self.assertEqual(index_admin.set_paused(self.db, False), {'paused': False})
        with self.db:
            index_store.bump_revision(self.db, True)
        before = self.db.execute('SELECT count(*) FROM messages').fetchone()[0]
        result = index_admin.rebuild(self.db, 'vectors')
        self.assertEqual(result['rebuild'], 'vectors')
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], before)
        with self.assertRaises(ValueError):
            index_admin.rebuild(self.db, 'other')
        with self.assertRaises(ValueError):
            index_admin.set_paused(self.db, 1)

    def test_model_health_distinguishes_missing_and_corrupt_files(self):
        with patch.object(minilm, 'model_folder', return_value=self.home/'empty'):
            state = index_admin.model_info()
        self.assertFalse(state['ready'])
        self.assertIn('未部署本地模型', state['reason'])
        self.assertTrue(state['missing'])
        folder = self.home/'bad-model'
        folder.mkdir()
        for name in index_admin.FILES:
            (folder/Path(name).name).write_bytes(b'not-the-model')
        with patch.object(minilm, 'model_folder', return_value=folder):
            state = index_admin.model_info()
        self.assertFalse(state['ready'])
        self.assertIn('校验失败', state['reason'])
        self.assertTrue(state['invalid'])


if __name__ == '__main__':
    unittest.main()
