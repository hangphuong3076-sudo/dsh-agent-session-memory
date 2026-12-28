"""First-load model provisioning: the install marker the UI reads and installer state transitions."""
from contextlib import closing
import hashlib
import io
import json
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr

import index_admin
import memory
import fetch_minilm
from fetch_minilm import TOTAL_BYTES

_spec = importlib.util.spec_from_file_location('install_minilm', Path(__file__).with_name('install-minilm.py'))
install_minilm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_minilm)


class InstallStateFile(unittest.TestCase):
    def test_model_info_exposes_progress_failure_and_ignores_bad_markers(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            with patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(folder)}):
                self.assertIsNone(index_admin.model_info()['install'])
                (folder / 'install-state.json').write_text(json.dumps(
                    {'state': 'downloading', 'message': '正在下载', 'updatedAt': 123}), encoding='utf-8')
                info = index_admin.model_info()
                self.assertEqual(info['install'], {'state': 'downloading', 'message': '正在下载', 'updatedAt': 123, 'percent': 0})
                self.assertFalse(info['ready'])
                (folder / 'install-state.json').write_text(json.dumps(
                    {'state': 'failed', 'message': '下载失败'}), encoding='utf-8')
                self.assertEqual(index_admin.model_info()['install'], {'state': 'failed', 'message': '下载失败', 'updatedAt': None})
                (folder / 'install-state.json').write_text('{broken', encoding='utf-8')
                self.assertIsNone(index_admin.model_info()['install'])

    def test_download_progress_counts_installed_and_part_bytes(self):
        with tempfile.TemporaryDirectory() as raw:
            folder=Path(raw)
            with (folder/'model_quantized.onnx').open('wb') as stream:
                stream.truncate(TOTAL_BYTES//2)
            with (folder/'tokenizer.part').open('wb') as stream:
                stream.truncate(1)
            (folder/'install-state.json').write_text(json.dumps(
                {'state':'downloading','message':'正在下载','updatedAt':123}),encoding='utf-8')
            state=index_admin.install_state(folder)
            self.assertEqual(state['percent'],int((TOTAL_BYTES//2+1)*100/TOTAL_BYTES))

    def test_download_prefers_modelscope_and_surfaces_the_last_mirror_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            calls=[]
            def offline(url,timeout):
                calls.append((url,timeout))
                raise TimeoutError('connection timed out')
            with patch.object(fetch_minilm,'urlopen',offline):
                with self.assertRaisesRegex(RuntimeError,'connection timed out'):
                    fetch_minilm.fetch(Path(raw))
            self.assertEqual([timeout for _,timeout in calls],[30,30])
            self.assertIn('modelscope.cn',calls[0][0])
            self.assertIn('huggingface.co',calls[1][0])

    def test_download_reports_checksum_mismatch_without_using_network(self):
        with tempfile.TemporaryDirectory() as raw, \
             patch.object(fetch_minilm,'urlopen',lambda *args,**kwargs:io.BytesIO(b'fixture')), \
             patch.object(fetch_minilm,'checksum',lambda path:'not-the-pinned-hash'):
            with self.assertRaisesRegex(RuntimeError,'SHA-256 mismatch'):
                fetch_minilm.fetch(Path(raw))
                (folder / 'install-state.json').write_text(json.dumps({'state': 'other', 'message': 'x'}), encoding='utf-8')
                self.assertIsNone(index_admin.model_info()['install'])

    @patch('minilm_engine.BUNDLED',False)  # fallback for platforms without the bundled CPU runtime
    def test_installer_records_each_stage_and_a_pip_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            folder, runtime = root / 'models', root / 'runtime'
            seen = []
            original = install_minilm.state

            def record(path, name, message):
                seen.append(name)
                original(path, name, message)

            def ok(command, capture=False, *, track=None):
                return (0,'') if capture else 0

            def pip_fails(command, capture=False, *, track=None):
                return (0,'') if capture else 1 if 'pip' in command else 0

            args = ['--folder', str(folder), '--runtime', str(runtime), '--python', sys.executable]
            with patch.object(install_minilm, 'state', record), patch.object(install_minilm, 'run', ok):
                self.assertEqual(install_minilm.main(args), 0)
            self.assertEqual(seen, ['downloading', 'installing', 'installing', 'verifying', 'done'])
            self.assertEqual(json.loads((folder / 'install-state.json').read_text(encoding='utf-8'))['state'], 'done')
            seen.clear()
            with patch.object(install_minilm, 'state', record), patch.object(install_minilm, 'run', pip_fails):
                self.assertEqual(install_minilm.main(args), 1)
            self.assertEqual(seen, ['downloading', 'installing', 'installing', 'failed'])
            failed = json.loads((folder / 'install-state.json').read_text(encoding='utf-8'))
            self.assertEqual(failed['state'], 'failed')
            self.assertIn('CPU 推理依赖安装失败', failed['message'])

    @patch('minilm_engine.BUNDLED',False)  # fallback for platforms without the bundled CPU runtime
    def test_installer_rebuilds_a_venv_whose_base_python_was_moved(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            folder, runtime = root/'models', root/'runtime'
            subprocess.run([sys.executable, '-m', 'venv', '--system-site-packages', str(runtime)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            exe = runtime/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            keep = runtime/'local.txt'
            keep.write_bytes(b'preserved')
            config = runtime/'pyvenv.cfg'
            lines = config.read_text(encoding='utf-8').splitlines()
            config.write_text('\n'.join(['home = '+str(root/'missing-python-home') if line.startswith('home = ') else line
                                         for line in lines])+'\n', encoding='utf-8')
            self.assertNotEqual(subprocess.run([str(exe), '-c', 'import sys'],
                                               stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 0)
            original = install_minilm.run
            calls = []

            def fake(command, capture=False, *, track=None):
                command = [str(part) for part in command]
                calls.append(command)
                if str(Path(install_minilm.HERE)/'fetch_minilm.py') in command:
                    return (0, '') if capture else 0
                if command[1:3] == ['-m', 'venv']:
                    return original(command, capture)
                if 'pip' in command or '-c' in command and 'import numpy,onnxruntime,tokenizers' in command[-1]:
                    return (0, '') if capture else 0
                return original(command, capture)

            args = ['--folder', str(folder), '--runtime', str(runtime), '--python', sys.executable]
            with patch.object(install_minilm, 'run', fake):
                self.assertEqual(install_minilm.main(args), 0)
            self.assertEqual(keep.read_bytes(), b'preserved')
            self.assertEqual([call for call in calls if call[1:3] == ['-m', 'venv']],
                             [[sys.executable, '-m', 'venv', '--system-site-packages', str(runtime)]])
            self.assertEqual(subprocess.run([str(exe), '-c', 'import sys'],
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 0)

    def test_installer_keeps_the_download_failure_reason_in_the_status_marker(self):
        with tempfile.TemporaryDirectory() as raw:
            folder=Path(raw)/'models'
            args=['--folder',str(folder),'--runtime',str(Path(raw)/'runtime'),'--python',sys.executable]
            def failed_download(command, capture=False, *, track=None):
                return (1,'Download attempt failed: connection refused\n') if capture else 1
            with patch.object(install_minilm,'run',failed_download):
                self.assertEqual(install_minilm.main(args),1)
            state=json.loads((folder/'install-state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['state'],'failed')
            self.assertIn('connection refused',state['message'])

    def test_live_lock_keeps_downloading_and_dead_lock_marks_it_interrupted(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw) / 'models'
            folder.mkdir()
            marker = folder / 'install-state.json'
            marker.write_text(json.dumps({'state': 'downloading', 'message': '正在下载', 'updatedAt': 123}), encoding='utf-8')
            with patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(folder)}):
                # No lock: this is how a manual install-minilm.py runs; keep the active stage.
                self.assertEqual(index_admin.model_info()['install']['state'], 'downloading')
                with closing(memory.connect(Path(raw) / 'index.db')) as db:
                    status = index_admin.status(db)
                self.assertEqual(status['vectors']['state'], 'building')
                self.assertEqual(status['vectors']['error'], '', 'an installing model must not be shown as a vector failure')
                (folder / '.auto-install.lock').write_text(json.dumps({'pid': os.getpid()}), encoding='utf-8')
                self.assertEqual(index_admin.model_info()['install']['state'], 'downloading')
                (folder / '.auto-install.lock').write_text(json.dumps({'pid': 2_000_000_000}), encoding='utf-8')
                info = index_admin.model_info()
                self.assertEqual(info['install']['state'], 'failed')
                self.assertIn('模型安装已中断', info['install']['message'])

    def test_a_ready_model_overrides_a_stale_failed_or_active_marker(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            (folder / 'model_quantized.onnx').write_bytes(b'm')
            (folder / 'tokenizer.json').write_bytes(b't')
            files = {'model_quantized.onnx': hashlib.sha256(b'm').hexdigest(),
                     'tokenizer.json': hashlib.sha256(b't').hexdigest()}
            (folder / 'install-state.json').write_text(json.dumps(
                {'state': 'failed', 'message': '模型安装已中断', 'updatedAt': 123}), encoding='utf-8')
            (folder / '.auto-install.lock').write_text(json.dumps({'pid': 2_000_000_000}), encoding='utf-8')
            with patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(folder)}), \
                    patch.object(index_admin.minilm, 'model_folder', return_value=folder), \
                    patch.object(index_admin, 'FILES', files), \
                    patch.object(index_admin, '_importable', lambda name: True), \
                    patch('importlib.util.find_spec', lambda name: object()):
                info = index_admin.model_info()
            self.assertTrue(info['ready'])
            self.assertEqual(info['install']['state'], 'done')
            self.assertEqual(info['install']['message'], '本地模型与 CPU 推理依赖已就绪')

    def test_missing_numpy_keeps_the_model_not_ready_and_does_not_turn_failed_into_done(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            (folder / 'model_quantized.onnx').write_bytes(b'm')
            (folder / 'tokenizer.json').write_bytes(b't')
            files = {'model_quantized.onnx': hashlib.sha256(b'm').hexdigest(),
                     'tokenizer.json': hashlib.sha256(b't').hexdigest()}
            marker = {'state': 'failed', 'message': 'CPU 推理依赖无法加载：numpy 缺失', 'updatedAt': 123}
            (folder / 'install-state.json').write_text(json.dumps(marker, ensure_ascii=False), encoding='utf-8')
            with patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(folder)}), \
                    patch.object(index_admin.minilm, 'model_folder', return_value=folder), \
                    patch.object(index_admin, 'FILES', files), \
                    patch('importlib.util.find_spec', lambda name: None if name == 'numpy' else object()):
                info = index_admin.model_info()
            self.assertFalse(info['ready'])
            self.assertEqual(info['modules'], {'onnxruntime': True, 'tokenizers': True, 'numpy': False})
            self.assertEqual(info['install']['state'], 'failed')
            self.assertIn('numpy', info['install']['message'])
            self.assertIn('numpy', info['reason'])

    def test_a_broken_runtime_import_does_not_turn_a_failed_marker_into_ready(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            (folder / 'model_quantized.onnx').write_bytes(b'm')
            (folder / 'tokenizer.json').write_bytes(b't')
            files = {'model_quantized.onnx': hashlib.sha256(b'm').hexdigest(),
                     'tokenizer.json': hashlib.sha256(b't').hexdigest()}
            marker = {'state': 'failed', 'message': 'CPU 推理依赖无法加载：DLL load failed', 'updatedAt': 123}
            (folder / 'install-state.json').write_text(json.dumps(marker, ensure_ascii=False), encoding='utf-8')
            with patch.dict(os.environ, {'AGENT_MEMORY_MODEL_DIR': str(folder)}), \
                    patch.object(index_admin.minilm, 'model_folder', return_value=folder), \
                    patch.object(index_admin, 'FILES', files), \
                    patch.object(index_admin, '_importable', lambda name: name != 'onnxruntime'), \
                    patch('importlib.util.find_spec', lambda name: object()):
                info = index_admin.model_info()
            self.assertFalse(info['ready'])
            self.assertEqual(info['modules'], {'onnxruntime': False, 'tokenizers': True, 'numpy': True})
            self.assertEqual(info['install']['state'], 'failed')
            self.assertIn('无法加载', info['reason'])
            self.assertIn('onnxruntime', info['reason'])
            self.assertIn('DLL load failed', info['install']['message'])

    def test_manual_installer_holds_the_shared_lock_and_refuses_a_second_installer(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            folder, runtime = root / 'models', root / 'runtime'
            args = ['--folder', str(folder), '--runtime', str(runtime), '--python', sys.executable]
            lock = folder / '.auto-install.lock'
            held = []

            def ok(command, capture=False, *, track=None):
                held.append(json.loads(lock.read_text(encoding='utf-8')))
                return (0,'') if capture else 0

            with patch.object(install_minilm, 'run', ok):
                self.assertEqual(install_minilm.main(args), 0)
            self.assertTrue(held and all(entry['pid'] == os.getpid() for entry in held))
            self.assertFalse(lock.exists(), 'a completed manual run releases the lock')

            marker = {'state': 'downloading', 'message': '另一个安装正在进行', 'updatedAt': 123}
            (folder / 'install-state.json').write_text(json.dumps(marker, ensure_ascii=False), encoding='utf-8')
            lock.write_text(json.dumps({'pid': os.getpid()}), encoding='utf-8')
            called = []

            def never(command, capture=False, *, track=None):
                called.append(command)
                return (0,'') if capture else 0

            with patch.object(install_minilm, 'run', never), redirect_stderr(io.StringIO()):
                self.assertEqual(install_minilm.main(args), 2)
            self.assertEqual(called, [], 'a second manual installer must not download or pip install')
            self.assertEqual(json.loads((folder / 'install-state.json').read_text(encoding='utf-8')), marker)
            self.assertTrue(lock.exists(), 'the busy installer does not remove the running owner lock')

            # The DSH controller owns the lock and starts this Python as its child; the child must leave
            # that lock in place, then the controller's close handler/stop releases it.
            with patch.dict(os.environ, {'AGENT_MEMORY_INSTALLER_LOCK_HELD': '1'}), patch.object(install_minilm, 'run', ok):
                self.assertEqual(install_minilm.main(args), 0)
            self.assertTrue(lock.exists(), 'the controller-owned lock is not released by its child')
            self.assertEqual(json.loads((folder / 'install-state.json').read_text(encoding='utf-8'))['state'], 'done')
            lock.unlink()


if __name__ == '__main__':
    unittest.main()
