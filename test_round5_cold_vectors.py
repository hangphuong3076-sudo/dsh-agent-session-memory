"""Daily-report vector search is a retrieval entry too: a cold store reports not_built + index state."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import memory


class ColdVectorEntry(unittest.TestCase):
    def test_daily_vector_search_exposes_index_state_for_host_cold_start(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            with patch.dict(os.environ, {'AGENT_MEMORY_DIR': str(home / 'store'),
                                         'AGENT_MEMORY_MODEL_DIR': str(home / 'no-model')}):
                db = memory.connect(home / 'store' / 'history-v1.sqlite')
                try:
                    result = memory.dispatch({'op': 'vectors', 'query': '尚未建库的关键词'}, db, home / 'sessions')
                    self.assertEqual(result['hits'], [])
                    self.assertEqual(result['status'], 'not_built')
                    self.assertEqual(result['index']['state'], 'not_built')
                    self.assertIn('running', result['index'])
                finally:
                    db.close()


if __name__ == '__main__':
    unittest.main()
