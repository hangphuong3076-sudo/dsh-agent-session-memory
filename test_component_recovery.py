"""Regression tests for a stalled local MiniLM runtime. No external packages or downloads."""
import os,json,sys,time,subprocess,tempfile,unittest,importlib.util
from pathlib import Path
from unittest.mock import patch
import index_admin,fetch_minilm
spec=importlib.util.spec_from_file_location('mini',Path(index_admin.__file__).with_name('install-minilm.py'))
mini=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mini)


class SimulatedPip:
    """Drive the installer's real polling loop and file checks without sleeping."""
    args = ['pip', 'install']

    def __init__(self, tick, finish=700):
        self.now = 0
        self.tick = tick
        self.finish = finish

    def communicate(self, timeout):
        if timeout <= 0:
            raise AssertionError('Polling must advance the clock')
        self.now = min(self.now + timeout, self.finish)
        if self.now == self.finish:
            return 'complete', ''
        self.tick(self.now)
        raise subprocess.TimeoutExpired(self.args, timeout)

    def wait(self, scratch, folder):
        with patch.object(mini.time, 'monotonic', lambda: self.now):
            return mini._pip_wait(self, scratch, folder)


class ComponentRecovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.scratch = self.root/'current'
        self.folder = self.root/'model'
        self.wheel = self.scratch/'pip-unpack-example'/'example.whl'
        self.wheel.parent.mkdir(parents=True)

    def test_idle_180_seconds_ignores_old_install_and_log_growth(self):
        old = self.root/'old'/'pip-unpack-other'/'old.whl'
        old.parent.mkdir(parents=True)
        def tick(now):
            old.write_bytes(b'x' * int(now))
            self.wheel.with_suffix('.log').write_bytes(b'x' * int(now))
        child = SimulatedPip(tick)
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            child.wait(self.scratch, self.folder)
        self.assertEqual(child.now, 180)
        self.assertEqual(caught.exception.timeout, 180)
        self.assertIn('未观察到组件文件下载', caught.exception.progress)

    def test_wheel_progress_can_finish_after_220_seconds(self):
        def tick(now):
            if now % 60 == 0:
                self.wheel.write_bytes(b'x' * int(now))
        child = SimulatedPip(tick, finish=220)
        self.assertEqual(child.wait(self.scratch, self.folder), ('complete', ''))
        self.assertEqual(child.now, 220)
        status = json.loads((self.folder/'install-state.json').read_text(encoding='utf-8'))
        self.assertEqual(status['state'], 'installing')
        self.assertIn('已接收', status['message'])

    def test_ongoing_progress_cannot_exceed_600_seconds(self):
        child = SimulatedPip(lambda now: self.wheel.write_bytes(b'x' * int(now)))
        with patch.object(mini, 'state'), self.assertRaises(subprocess.TimeoutExpired) as caught:
            child.wait(self.scratch, self.folder)
        self.assertEqual(child.now, 600)
        self.assertEqual(caught.exception.timeout, 600)
        self.assertIn('已接收', caught.exception.progress)

    def test_same_size_or_recovering_previous_size_is_not_progress(self):
        def tick(now):
            if now >= 30:
                self.wheel.write_bytes(b'x' * (10 if 90 <= now < 120 else 20))
        child = SimulatedPip(tick)
        with patch.object(mini, 'state') as state, self.assertRaises(subprocess.TimeoutExpired):
            child.wait(self.scratch, self.folder)
        self.assertEqual(child.now, 30 + 180)
        state.assert_called_once()

    @patch('minilm_engine.BUNDLED',False)  # fallback for platforms without the bundled CPU runtime
    def test_timeout_unlocks_and_reuses_verified_assets(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);folder=root/'model';folder.mkdir()
            data=b'fixture'
            import hashlib
            (folder/'tokenizer.json').write_bytes(data)
            calls=[]
            def stub(cmd,capture=False, *, track=None):
                calls.append(cmd)
                if capture:
                    fetch_minilm.fetch(folder)
                    return 0,''
                if 'pip' in cmd:raise subprocess.TimeoutExpired(cmd,180)
                return 0
            with patch.object(fetch_minilm,'FILES',{'tokenizer.json':hashlib.sha256(data).hexdigest()}),\
                 patch.object(fetch_minilm,'urlopen',side_effect=AssertionError('cached file requested')),patch.object(mini,'run',stub):
                for _ in range(2):
                    self.assertEqual(mini.main(['--folder',str(folder),'--runtime',str(root/'venv')]),1)
                    self.assertFalse((folder/'.auto-install.lock').exists())
                    status=index_admin.install_state(folder)
                    self.assertEqual(status['state'],'failed')
                    self.assertIn('推理组件安装超时',status['message'])
                    self.assertEqual((folder/'tokenizer.json').read_bytes(),data)
            self.assertEqual(sum('--no-input' in c and '--timeout' in c and '--retries' in c for c in calls),2)

    def test_malformed_old_lock_is_retryable(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            mini.state(root,'installing','阶段')
            lock=root/'.auto-install.lock'
            for contents in ('{}','[]','{','{"childPid":2000000000}'):
                with self.subTest(contents=contents):
                    lock.write_text(contents,encoding='utf-8')
                    if 'childPid' not in contents:
                        self.assertEqual(index_admin.install_state(root)['state'],'installing')
                    os.utime(lock,(10,10))
                    self.assertEqual(index_admin.install_state(root)['state'],'failed')

    def test_real_sleeping_child_gets_stopped(self):
        with patch.dict(mini.TIMEOUTS,pip=0.3):
            t=time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                mini.run([sys.executable,'-c','import time; time.sleep(12)','pip'], track=self.folder)
            self.assertIn('未观察到组件文件下载', caught.exception.progress)
            self.assertLess(time.monotonic()-t,7)

    def test_pip_error_does_not_expose_proxy(self):
        with self.assertRaisesRegex(RuntimeError,'代理') as caught:
            mini.run([sys.executable,'-c','import sys; sys.exit("proxy https://fake:supersecret@example.invalid")','pip'])
        self.assertNotIn('supersecret',str(caught.exception))

    def test_interrupted_without_lock_retains_live_owner_when_app_exits(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            mini.state(root,'installing','阶段')
            p=root/'install-state.json';os.utime(p,(10,10))
            self.assertEqual(index_admin.install_state(root)['state'],'failed')
            (root/'.auto-install.lock').write_text(json.dumps(dict(pid=2000000000,childPid=os.getpid())))
            self.assertEqual(index_admin.install_state(root)['state'],'installing')

if __name__=='__main__':unittest.main()
