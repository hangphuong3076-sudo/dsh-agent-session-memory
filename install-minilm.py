#!/usr/bin/env python3
"""Cross-platform MiniLM installer (the POSIX counterpart of install-minilm.ps1).

Downloads and verifies the fixed public model files, creates a plugin-local venv with
system site packages, installs requirements-optional.txt, and checks the CPU runtime.
No model is bundled in the release archives. Usage:

  python install-minilm.py [--python PYTHON] [--folder MODEL_DIR] [--runtime VENV_DIR]
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent


def run(command, capture=False):
    print('+', ' '.join(str(part) for part in command), flush=True)
    if not capture:
        return subprocess.call(command)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding='utf-8', errors='replace')
    if result.stdout:
        print(result.stdout, end='', flush=True)
    if result.stderr:
        print(result.stderr, file=sys.stderr, end='', flush=True)
    return result.returncode, result.stderr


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
        state(args.folder, 'installing', '正在安装 CPU 推理依赖 onnxruntime / tokenizers')
        exe = args.runtime / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not exe.is_file() or run([str(exe), '-c', 'import sys']) != 0:
            if run([args.python, '-m', 'venv', '--clear', '--system-site-packages', str(args.runtime)]) != 0:
                return failed(args.folder, '无法创建插件专用的 Python 环境')
        if run([str(exe), '-m', 'pip', '--disable-pip-version-check', 'install', '--only-binary=:all:',
                '-r', str(HERE / 'requirements-optional.txt')]) != 0:
            return failed(args.folder, 'CPU 推理依赖安装失败；请检查网络或 pip 后重试')
        state(args.folder, 'verifying', '正在校验 CPU 推理依赖可以加载')
        if run([str(exe), '-c', 'import numpy,onnxruntime,tokenizers; '
                 'print("MiniLM CPU runtime:",onnxruntime.__version__,tokenizers.__version__)']) != 0:
            return failed(args.folder, 'CPU 推理依赖无法加载')
        state(args.folder, 'done', '本地模型与 CPU 推理依赖已就绪')
        return 0
    except Exception as exc:
        return failed(args.folder, f'自动安装异常：{type(exc).__name__}: {exc}')
    finally:
        release_lock(lock)


if __name__ == '__main__':
    raise SystemExit(main())
