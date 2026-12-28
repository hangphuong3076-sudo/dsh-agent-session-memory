#!/usr/bin/env python3
"""Cross-platform MiniLM installer (the POSIX counterpart of install-minilm.ps1).

Downloads and verifies the fixed public model files. Windows x64 uses the embedded CPU runtime.
Other platforms retain the plugin-local virtual environment and requirements-optional.txt.
No model is bundled in the release archives. Usage:

  python install-minilm.py [--python PYTHON] [--folder MODEL_DIR] [--runtime VENV_DIR]
"""
import argparse
import minilm_engine
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
from contextlib import nullcontext

HERE = Path(__file__).resolve().parent


TIMEOUTS = {'download': 600, 'venv': 75, 'pip': 180, 'check': 40}


def _pip_transfer(folder):
    """Count only wheels written under this installer's temporary directory."""
    total = 0
    for item in folder.glob('pip-unpack-*/*.whl'):
        try:
            total += item.stat().st_size
        except OSError:
            pass
    return total


def _pip_wait(process, scratch, folder):
    # Connection retries and log messages alone are not progress. Only new wheel bytes buy time.
    start = last = time.monotonic()
    high = 0
    version = f'Python {sys.version_info.major}.{sys.version_info.minor}'
    while True:
        now = time.monotonic()
        remaining = min(start + 600, last + TIMEOUTS['pip']) - now
        if remaining <= 0:
            detail = (f'已接收约 {high/1048576:.1f} MB，之后未完成。' if high else
                      '未观察到组件文件下载，请检查 PyPI 连接、代理及软件源。')
            exc = subprocess.TimeoutExpired(process.args, int(now - start))
            exc.progress = f'{version}，' + detail
            raise exc
        try:
            return process.communicate(timeout=min(3, remaining))
        except subprocess.TimeoutExpired:
            current = _pip_transfer(scratch)
            if current > high:
                high, last = current, time.monotonic()
                state(folder, 'installing', f'正在安装推理组件 · {version}，已接收约 {high/1048576:.1f} MB')


def run(command, capture=False, *, track=None):
    stage = 'download' if capture else 'pip' if 'pip' in command else 'venv' if 'venv' in command else 'check'
    print('MiniLM:', stage, flush=True)
    temp = tempfile.TemporaryDirectory(prefix='asm-pip-', ignore_cleanup_errors=True) if track else nullcontext()
    with temp as scratch, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=dict(os.environ, TEMP=scratch, TMP=scratch, TMPDIR=scratch) if scratch else None,
            text=True, encoding='utf-8', errors='replace') as process:
        try:
            out, err = (_pip_wait(process, Path(scratch), track) if scratch
                        else process.communicate(timeout=TIMEOUTS[stage]))
        except subprocess.TimeoutExpired:
            # Windows venv python.exe can be a redirector. Stop its own children, too.
            if os.name == 'nt' and process.poll() is None:
                try:
                    subprocess.run([str(Path(os.environ['SYSTEMROOT'])/'System32/taskkill.exe'),
                                    '/PID', str(process.pid), '/T', '/F'], timeout=5,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                except (OSError, KeyError, subprocess.TimeoutExpired):
                    pass
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            raise
    if capture:
        return process.returncode, err
    if stage == 'pip' and process.returncode:
        # Never pass through URLs, credentials, filenames or arbitrary package output.
        detail = (out + err).lower()
        reason = ('网络连接或证书验证失败，请检查代理及软件源' if any(
                  word in detail for word in ('ssl', 'certificate', 'connect', 'proxy', 'timed out', 'timeout'))
                  else '磁盘空间不足，请清理空间' if 'no space left' in detail
                  else '软件源没有返回兼容的组件，请检查网络、软件源和 Python 版本' if 'no matching distribution' in detail
                  else '请检查网络及专用环境的写入权限')
        raise RuntimeError('CPU 推理依赖安装失败，' + reason + '后重试。已校验的模型会保留。')
    return process.returncode


def state(folder, name, message):
    """The UI reads this file; a failed/temporary write must never break the installer itself."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / 'install-state.json'
        part = folder / 'install-state.json.tmp'
        part.write_text(json.dumps({'schema': 'asm.model-install.v1', 'state': name, 'message': message,
                                    'updatedAt': int(time.time() * 1000)}, ensure_ascii=False) + '\n', encoding='utf-8')
        part.replace(path)
    except OSError:
        pass


def failed(folder, message, code=1):
    state(folder, 'failed', message)
    print(message, file=sys.stderr)
    return code


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == 259
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def acquire_lock(folder):
    """Manual runs own the same .auto-install.lock as the DSH controller; the controller's child sees
    AGENT_MEMORY_INSTALLER_LOCK_HELD=1 and leaves the already-owned lock alone."""
    if os.environ.get('AGENT_MEMORY_INSTALLER_LOCK_HELD') == '1':
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / '.auto-install.lock'
    for _ in range(3):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, json.dumps({'pid': os.getpid(), 'startedAt': int(time.time() * 1000)}).encode('utf-8'))
            finally:
                os.close(fd)
            return path
        except FileExistsError:
            try:
                held = json.loads(path.read_text(encoding='utf-8-sig'))
                pid = held.get('pid') if isinstance(held, dict) else None
                child_pid = held.get('childPid') if isinstance(held, dict) else None
            except (OSError, ValueError, TypeError):
                pid = None
                child_pid = None
            try:
                fresh = path.stat().st_mtime > time.time() - 5
            except OSError:
                fresh = False
            if (pid is not None and _pid_alive(pid)) or (child_pid is not None and _pid_alive(child_pid)):
                return False
            if pid is None and child_pid is None and fresh:
                return False
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                return False
        except OSError:
            return False
    return False


def release_lock(path):
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def main(argv=None):
    store = Path.home() / '.dsh/storages/agent-session-memory'
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--python', default=sys.executable, help='Python used to create the runtime venv')
    parser.add_argument('--folder', type=Path, default=Path(os.environ.get('AGENT_MEMORY_MODEL_DIR') or
                                                              store / 'models/minilm-l12-q8'),
                        help='Model destination (default: AGENT_MEMORY_MODEL_DIR or ~/.dsh/.../models/minilm-l12-q8)')
    parser.add_argument('--runtime', type=Path, default=store / 'minilm-runtime',
                        help='Plugin-local venv directory')
    args = parser.parse_args(argv)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'          # the base Python may belong to an installed application
    lock = acquire_lock(args.folder)
    if lock is False:
        print('已有另一个模型安装在进行；请等待它完成后重试。', file=sys.stderr)
        return 2
    try:
        state(args.folder, 'downloading', '正在下载公开的 MiniLM 模型（约 135 MB）')
        download,stderr=run([args.python, '-B', '-X', 'utf8', str(HERE / 'fetch_minilm.py'), str(args.folder)],
                            capture=True)
        if download != 0:
            attempts=[line.partition('Download attempt failed: ')[2] for line in stderr.splitlines()
                      if 'Download attempt failed: ' in line]
            reason=attempts[-1] if attempts else '请检查网络连接或模型文件'
            return failed(args.folder, '模型下载失败：'+reason)
        if minilm_engine.BUNDLED:
            state(args.folder, 'verifying', '正在用内置组件验证语义模型')
            if run([args.python, '-s', '-B', '-X', 'utf8', str(HERE / 'minilm_engine.py'), str(args.folder)]) != 0:
                return failed(args.folder, '内置组件验证失败。请检查完整插件、宿主 Python 和 Windows x64 运行库。已校验的模型会保留。')
            state(args.folder, 'done', '本地模型与内置推理组件已就绪')
            return 0
        state(args.folder, 'installing', '正在准备独立的运行环境')
        exe = args.runtime / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not exe.is_file() or run([str(exe), '-c', 'import sys, pip; assert sys.prefix != sys.base_prefix']) != 0:
            if args.runtime.exists() and not (args.runtime / 'pyvenv.cfg').is_file() and any(args.runtime.iterdir()):
                return failed(args.folder, '此目录不是插件专用环境，已保留原文件。请选择空目录后重试。')
            if run([args.python, '-m', 'venv', '--system-site-packages', str(args.runtime)]) != 0:
                return failed(args.folder, '无法创建插件专用的 Python 环境')
        state(args.folder, 'installing', f'正在安装推理组件 · Python {sys.version_info.major}.{sys.version_info.minor}，正在查找兼容组件')
        if run([str(exe), '-m', 'pip', '--disable-pip-version-check', '--no-input',
                '--timeout', '12', '--retries', '1', 'install', '--only-binary=:all:',
                '-r', str(HERE / 'requirements-optional.txt')], track=args.folder) != 0:
            return failed(args.folder, 'CPU 推理依赖安装失败；请检查网络或 pip 后重试')
        state(args.folder, 'verifying', '正在校验 CPU 推理依赖可以加载')
        if run([str(exe), '-c', 'import numpy,onnxruntime,tokenizers; '
                 'print("MiniLM CPU runtime:",onnxruntime.__version__,tokenizers.__version__)']) != 0:
            return failed(args.folder, 'CPU 推理依赖无法加载')
        state(args.folder, 'done', '本地模型与 CPU 推理依赖已就绪')
        return 0
    except subprocess.TimeoutExpired as exc:
        label = ('模型下载' if str(HERE / 'fetch_minilm.py') in exc.cmd else '推理组件安装' if 'pip' in exc.cmd
                 else '创建独立运行环境' if 'venv' in exc.cmd else '检查运行环境')
        detail = getattr(exc, 'progress', '请检查网络和磁盘空间后重试。')
        return failed(args.folder, label + '超时。' + detail + '已校验的文件会保留。')
    except RuntimeError as exc:
        return failed(args.folder, str(exc))
    except Exception as exc:
        return failed(args.folder, f'自动安装异常：{type(exc).__name__}: {exc}')
    finally:
        release_lock(lock)


def own_windows_job():
    # A venv redirector, pip and its children must not survive a crashed/closed installer.
    # Keep the non-inheritable handle until process exit, when Windows closes it for us.
    if os.name != 'nt':
        return False
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return False
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Windows x64, LimitFlags at offset 16.
    if c.sizeof(c.c_void_p) == 8:
        info = (c.c_byte * 144)()
        w.DWORD.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if kernel.SetInformationJobObject(job, 9, info, c.sizeof(info)) and kernel.AssignProcessToJobObject(job, -1):
            return True
    kernel.CloseHandle(job)
    return False


if __name__ == '__main__':
    if own_windows_job():
        print('MiniLM: job-owned', flush=True)
    if sys.argv[1:2] == ['--run-installer']:
        import runpy
        sys.argv = sys.argv[2:]
        runpy.run_path(sys.argv[0], run_name='__main__')
    else:
        raise SystemExit(main())
