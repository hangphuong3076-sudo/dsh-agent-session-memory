"""Cross-platform lock/path and log-encoding regressions for 0.10.4.

The cross-process lock test runs the same code on Windows (msvcrt) and POSIX (fcntl) CI.
The normalizer accepts PowerShell 5 Tee-Object UTF-16 output plus UTF-8/BOM inputs.
"""
import codecs
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

import index_store
import logs as log_compat


class CrossProcessLock(unittest.TestCase):
    def test_a_second_process_cannot_acquire_the_same_store_lock(self):
        folder = Path(tempfile.mkdtemp(prefix='asm 跨平台 锁 '))
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        ready, release = folder / 'ready.txt', folder / 'release.txt'
        code = (
            'import pathlib,sys,time,index_store\n'
            'folder=pathlib.Path(sys.argv[1]); ready=pathlib.Path(sys.argv[2]); release=pathlib.Path(sys.argv[3])\n'
            'with index_store.sync_lock(folder) as got:\n'
            "    if not got: raise SystemExit(3)\n"
            "    ready.write_text('1', encoding='utf-8')\n"
            '    while not release.exists(): time.sleep(.02)\n'
        )
        child = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-c', code, str(folder), str(ready), str(release)],
                                 cwd=str(ROOT), env={**os.environ, 'PYTHONUTF8': '1'})
        try:
            deadline = time.time() + 15
            while not ready.exists():
                if child.poll() is not None:
                    self.fail(f'锁子进程提前退出：{child.returncode}')
                if time.time() > deadline:
                    self.fail('等待锁子进程超时')
                time.sleep(.02)
            db = sqlite3.connect(folder / 'history.sqlite')
            db.close()
            db = sqlite3.connect(folder / 'history.sqlite')
            try:
                self.assertTrue(index_store.run_active(db))
                with index_store.sync_lock(folder) as acquired:
                    self.assertFalse(acquired, '另一个进程持锁时本进程不应拿到锁')
            finally:
                db.close()
        finally:
            release.write_text('1', encoding='utf-8')
            child.wait(timeout=15)
            if child.poll() is None:
                child.kill()
        self.assertEqual(child.returncode, 0)
        with index_store.sync_lock(folder) as acquired:
            self.assertTrue(acquired, '释放后应重新可拿锁')

    def test_same_process_nested_lock_is_not_reentrant(self):
        folder = Path(tempfile.mkdtemp(prefix='asm 跨平台 重入 '))
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        with index_store.sync_lock(folder) as outer:
            self.assertTrue(outer)
            with index_store.sync_lock(folder) as inner:
                self.assertFalse(inner)
        with index_store.sync_lock(folder) as again:
            self.assertTrue(again)


class LogCompatibility(unittest.TestCase):
    def test_normalize_utf16_powershell_and_utf8_bom_to_utf8_lf(self):
        text = '{"schema":"asm.log.v1","message":"日志一"}\r\n{"schema":"asm.log.v1","message":"二"}\r\n'
        for data in (codecs.BOM_UTF16_LE + text.encode('utf-16-le'), codecs.BOM_UTF16_BE + text.encode('utf-16-be'),
                     codecs.BOM_UTF8 + text.encode('utf-8'), text.encode('utf-8')):
            output = log_compat.normalize_bytes(data, jsonl=True)
            self.assertFalse(output.startswith(codecs.BOM_UTF8))
            self.assertNotIn(b'\r', output)
            self.assertEqual(output.decode('utf-8'), text.replace('\r\n', '\n'))
            self.assertEqual(log_compat.validate_jsonl(output.decode('utf-8')), [])

    def test_jsonl_check_rejects_mixed_text_and_cli_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / '混合.log'
            src.write_bytes(codecs.BOM_UTF16_LE + 'not json\r\n第二行\r\n'.encode('utf-16-le'))
            out = Path(folder) / '归一.log'
            result = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(ROOT / 'scripts' / 'logs.py'),
                                     'normalize', str(src), str(out), '--jsonl'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('line 1', result.stderr)
            self.assertFalse(out.exists())
            ok = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(ROOT / 'scripts' / 'logs.py'),
                                 'normalize', str(src), str(out)], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(out.read_text(encoding='utf-8'), 'not json\n第二行\n')

    def test_log_records_have_one_line_and_utf8_bytes(self):
        record = json.dumps({'schema': 'asm.log.v1', 'level': 'warn', 'message': '第一行\n第二行'}, ensure_ascii=False)
        data = log_compat.normalize_bytes(record.encode('utf-8') + b'\r\n', jsonl=True)
        self.assertEqual(len(data.decode('utf-8').splitlines()), 1)
        self.assertEqual(json.loads(data)['message'], '第一行\n第二行')


if __name__ == '__main__':
    unittest.main()
