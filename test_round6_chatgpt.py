"""ChatGPT exports extracted one folder below Downloads are found, and native files report progress."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing
import zipfile
import zlib

import memory
from test_catalog import chat_export


class ChatGptDiscovery(unittest.TestCase):
    def test_nested_export_with_browser_suffix_is_read_and_reports_file_progress(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            nested = home / 'Downloads' / 'chatgpt-export-2026-12-24'
            nested.mkdir(parents=True)
            payload = json.dumps([chat_export()], ensure_ascii=False)
            (nested / 'conversations (1).json').write_text(payload, encoding='utf-8')
            seen = []
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions', progress=seen.append)
                rows = db.execute("SELECT path FROM sources WHERE path LIKE 'chatgpt://%'").fetchall()
                self.assertEqual(len(rows), 1)
                found = memory.dispatch({'op': 'search', 'query': '红松', 'chat': 'receiver'}, db, home / '.dsh' / 'sessions')
                self.assertIn('chatgpt:demo', json.dumps(found, ensure_ascii=False))
            chat = [(event.get('done'), event.get('total')) for event in seen
                    if event.get('phase') == 'scan' and event.get('source') == 'chatgpt']
            self.assertIn((0, 1), chat)
            self.assertIn((1, 1), chat)

    def test_unrelated_subfolder_json_is_not_imported_as_chatgpt(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            nested = home / 'Downloads' / 'another-app'
            nested.mkdir(parents=True)
            (nested / 'conversations.json').write_text(json.dumps([chat_export()]), encoding='utf-8')
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions')
                self.assertEqual(db.execute("SELECT count(*) FROM sources WHERE path LIKE 'chatgpt://%'").fetchone()[0], 0)

    def test_chatgpt_export_zip_inside_downloads_is_read_and_reports_conversation_progress(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            downloads = home / 'Downloads'
            downloads.mkdir()
            payload = []
            for index in range(3):
                item = chat_export()
                item['id'] = f'demo-{index}'
                item['title'] = f'ChatGPT ZIP 示例 {index}'
                item['mapping']['start']['message']['content']['parts'] = [f'红松 ZIP 原话 {index}']
                payload.append(item)
            archive = downloads / 'chatgpt-export-2026-12-24.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('conversations (1).json', json.dumps(payload, ensure_ascii=False))
                z.writestr('user.json', '{}')
            seen = []
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions', progress=seen.append)
                rows = db.execute("SELECT path FROM sources WHERE path LIKE 'chatgpt://%'").fetchall()
                self.assertEqual(len(rows), 3)
                found = memory.dispatch({'op': 'search', 'query': '红松', 'chat': 'receiver'}, db, home / '.dsh' / 'sessions')
                self.assertIn('chatgpt:demo-1', json.dumps(found, ensure_ascii=False))
            chat = [(event.get('done'), event.get('total'), event.get('unit')) for event in seen
                    if event.get('phase') == 'scan' and event.get('source') == 'chatgpt']
            self.assertIn((0, 3, 'conversation'), chat)
            self.assertIn((3, 3, 'conversation'), chat)

    def test_dated_subfolder_under_chatgpt_folder_is_scanned(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            nested = home / 'Downloads' / 'ChatGPT' / '2025-12'
            nested.mkdir(parents=True)
            (nested / 'conversations.json').write_text(json.dumps([chat_export()], ensure_ascii=False), encoding='utf-8')
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions')
                self.assertEqual(db.execute("SELECT count(*) FROM sources WHERE path LIKE 'chatgpt://%'").fetchone()[0], 1)

    def test_broken_chatgpt_zip_is_reported_without_aborting_the_refresh(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            downloads = home / 'Downloads'
            downloads.mkdir()
            (downloads / 'chatgpt-export-broken.zip').write_bytes(b'not a zip file')
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions')
                self.assertEqual(db.execute("SELECT count(*) FROM sources WHERE path LIKE 'chatgpt://%'").fetchone()[0], 0)

    def test_corrupt_deflate_zip_member_is_a_per_file_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            downloads = home / 'Downloads'
            downloads.mkdir()
            payload = json.dumps([chat_export()], ensure_ascii=False)
            with zipfile.ZipFile(downloads / 'chatgpt-export-good.zip', 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr('conversations.json', payload)
            archive = downloads / 'chatgpt-export-corrupt-deflate.zip'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr('conversations.json', payload)
            raw_zip = bytearray(archive.read_bytes())
            name_length = int.from_bytes(raw_zip[26:28], 'little')
            extra_length = int.from_bytes(raw_zip[28:30], 'little')
            start = 30 + name_length + extra_length
            raw_zip[start + 2] ^= 0xFF
            archive.write_bytes(raw_zip)
            with zipfile.ZipFile(archive) as z:
                with self.assertRaises((zlib.error, zipfile.BadZipFile)):
                    z.read('conversations.json')
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions')
                rows = db.execute("SELECT path FROM sources WHERE path LIKE 'chatgpt://%'").fetchall()
                self.assertEqual(len(rows), 1, 'the good ZIP still imports after the corrupt deflate member fails')

    def test_oversized_zip_member_and_member_count_are_per_file_failures(self):
        import extra_sources
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            downloads = home / 'Downloads'
            downloads.mkdir()
            payload = json.dumps([chat_export()], ensure_ascii=False)
            with zipfile.ZipFile(downloads / 'chatgpt-export-good.zip', 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr('conversations.json', payload)
            with zipfile.ZipFile(downloads / 'chatgpt-export-many.zip', 'w', zipfile.ZIP_DEFLATED) as z:
                for i in range(5):
                    z.writestr(f'file_{i}.txt', 'x')
                many = chat_export()
                many['id'] = 'many'
                z.writestr('conversations.json', json.dumps([many], ensure_ascii=False))
            with zipfile.ZipFile(downloads / 'chatgpt-export-huge.zip', 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr('conversations.json', ' ' * 4096 + payload)
            with zipfile.ZipFile(downloads / 'chatgpt-export-too-many-conversations.zip', 'w', zipfile.ZIP_DEFLATED) as z:
                for i in range(4):
                    item = chat_export()
                    item['id'] = f'too-many-{i}'
                    z.writestr(f'conversations ({i+1}).json', json.dumps([item], ensure_ascii=False))
            env = {'AGENT_MEMORY_USER_DIR': str(home), 'AGENT_MEMORY_ZCODE_DB': str(home / 'absent.sqlite'),
                   'AGENT_MEMORY_CHATGPT_EXPORTS': str(home / 'empty-exports')}
            with patch.dict(os.environ, env), \
                 patch.object(extra_sources, 'MAX_ZIP_MEMBERS', 3), \
                 patch.object(extra_sources, 'MAX_ZIP_MEMBER_BYTES', len(payload.encode('utf-8')) + 100), \
                 closing(memory.connect(home / 'index.db')) as db:
                memory.refresh(db, home / '.dsh' / 'sessions')
                rows = db.execute("SELECT path FROM sources WHERE path LIKE 'chatgpt://%'").fetchall()
                self.assertEqual({row[0] for row in rows}, {'chatgpt://demo', 'chatgpt://many'},
                                 'non-conversation members do not count against the limit')
                files = {row[0] for row in db.execute('SELECT path FROM chatgpt_files')}
                self.assertTrue(any(path.startswith(str(downloads/'chatgpt-export-many.zip')+'::') for path in files))
                self.assertFalse(any(path.startswith(str(downloads/'chatgpt-export-too-many-conversations.zip')+'::')
                                     for path in files))


if __name__ == '__main__':
    unittest.main()
