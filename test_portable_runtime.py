"""Windows portable CPU inference and platform fallback coverage."""
from pathlib import Path
import importlib.util, os, unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
import index_admin
import minilm_engine as engine

spec=importlib.util.spec_from_file_location('instportable',Path(__file__).with_name('install-minilm.py'))
setup=importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class Portable(unittest.TestCase):
    @patch.object(engine,'BUNDLED',True)
    def test_only_model_fetch_and_verification_even_after_stale_install(self):
        with TemporaryDirectory() as raw:
            base=Path(raw)
            folder,prev=base/'models',base/'env'
            prev.mkdir()
            old=prev/'marker'
            old.write_bytes(b'old')
            for exit_code in (1,0):
                stages,calls=[],[]
                def command(args, capture=False, **opts):
                    calls.append(args)
                    return (0,'') if capture else exit_code
                def event(dest,phase,message):
                    stages.append(phase)
                with patch.object(setup,'run',command),patch.object(setup,'state',event):
                    code=setup.main(['--folder',str(folder),'--runtime',str(prev)])
                self.assertEqual(code,exit_code)
                self.assertEqual(stages,['downloading','verifying','failed' if exit_code else 'done'])
                self.assertEqual([Path(c[-2]).name for c in calls],['fetch_minilm.py','minilm_engine.py'])
                self.assertNotIn('pip',sum(calls,[]))
                self.assertEqual(list(prev.iterdir()),[old])
                self.assertEqual(old.read_bytes(),b'old')
                self.assertFalse((folder/'.auto-install.lock').exists())

    @patch.object(engine,'BUNDLED',True)
    def test_no_silent_switch_to_global_packages(self):
        with TemporaryDirectory() as raw:
            for name in ('onnxruntime','tokenizers'):
                with patch.dict(engine.NATIVE,{name:Path(raw)/'absent'}),patch.dict(os.environ,{'AGENT_MEMORY_MODEL_DIR':raw}):
                    info=index_admin.model_info()
                    self.assertFalse(info['ready'])
                    self.assertFalse(info['modules'][name])
                    self.assertTrue(info['bundled'])

    @unittest.skipUnless(engine.BUNDLED, 'Windows x64')
    def test_keyword_only_does_not_load_model(self):
        from scripts.vendor_minilm import verify
        verify()
        with TemporaryDirectory() as raw,patch.dict(os.environ,{'AGENT_MEMORY_MODEL_DIR':raw}),\
             patch.object(engine,'probe',side_effect=AssertionError('unneeded load')):
            info=index_admin.model_info()
            self.assertFalse(info['ready'])
            self.assertTrue(info['modules']['onnxruntime'] and info['modules']['tokenizers'])

    @unittest.skipUnless(engine.BUNDLED, 'Windows x64')
    def test_incorrect_dll_is_refused_before_load(self):
        import ort_minilm
        with TemporaryDirectory() as raw:
            bad=Path(raw)/'onnxruntime.dll'
            bad.write_bytes(b'broken')
            with patch('ctypes.WinDLL',side_effect=AssertionError('unsafe load')):
                with self.assertRaises(ValueError):
                    ort_minilm.runtime(bad)

    def test_extended_windows_paths(self):
        from ort_minilm import _windows_path as native
        tail='a\\'*140+'cpu.dll'
        self.assertEqual(native('C:\\short.dll'),'C:\\short.dll')
        for path,extended in [('C:\\'+tail,'\\\\?\\C:\\'+tail),('\\\\share\\folder\\'+tail,'\\\\?\\UNC\\share\\folder\\'+tail)]:
            self.assertEqual(native(path),extended)
            self.assertEqual(native(extended),extended)
