"""Local index lifecycle: model health, pause/resume, clear and rebuild without touching original chats.

Everything here works on the derived SQLite index. ``aliases.json`` and the hosts' original session
logs are never opened for writing.
"""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import time

import index_store
import minilm_engine
import minilm
from fetch_minilm import FILES, checksum

_IMPORT_OK = set()
_WEIGHT_CHECKSUMS = {}


def _importable(name):
    """Actually import a runtime module (find_spec alone accepts a broken DLL / missing dependency).
    Only successful imports are cached; a failed probe is retried after the installer advances."""
    if name in _IMPORT_OK:
        return True
    try:
        minilm_engine.probe(name)
    except Exception:
        return False
    _IMPORT_OK.add(name)
    return True


def _meta(db, key, default=''):
    row = db.execute('SELECT value FROM index_meta WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def _set_meta(db, key, value):
    db.execute('INSERT OR REPLACE INTO index_meta(key,value) VALUES(?,?)', (key, str(value)))


def index_days(db):
    raw = _meta(db, 'index_days', None)
    if raw is None:
        raw = os.environ.get('AGENT_MEMORY_INDEX_DAYS')
    if raw is None:
        return 30
    text = str(raw).strip().lower()
    if text in ('0', 'all', 'off'):
        return 0
    try:
        days = int(text)
    except (TypeError, ValueError):
        return 30
    return days if 1 <= days <= 3650 else 30


def set_index_days(db, days):
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError('索引范围须为 0 到 3650 天')
    with db:
        _set_meta(db, 'index_days', days)
    return dict(index_days=days, range=index_store.index_state(db)['range'])


def index_since(db):
    days = index_days(db)
    return max(0, int((time.time() - days * 86400) * 1000)) if days else 0


def paused(db):
    return _meta(db, 'index_paused', '0') == '1'


def set_paused(db, value):
    if type(value) is not bool:
        raise ValueError('暂停设置无效')
    with db:
        _set_meta(db, 'index_paused', '1' if value else '0')
    return dict(paused=value)


def model_mode(db):
    mode = _meta(db, 'model_mode', 'auto')
    return mode if mode in ('auto', 'keyword') else 'auto'


def set_model_mode(db, mode):
    if mode not in ('auto', 'keyword'):
        raise ValueError('模型模式无效')
    with db:
        _set_meta(db, 'model_mode', mode)
    return dict(model_mode=mode)


def model_info():
    """Check the public weights, tokenizer and CPU runtime; never report a broken model as usable."""
    folder = minilm.model_folder()
    missing, invalid = [], []
    for name, expected in FILES.items():
        path = folder / Path(name).name
        if not path.is_file():
            missing.append(Path(name).name)
        else:
            try:
                stat = path.stat()
                key = (str(path), stat.st_size, stat.st_mtime_ns)
                actual = _WEIGHT_CHECKSUMS.get(key)
                if actual is None:
                    actual = checksum(path)
                    if actual == expected:
                        _WEIGHT_CHECKSUMS[key] = actual
                if actual != expected:
                    invalid.append(Path(name).name)
            except OSError as exc:
                invalid.append(f'{Path(name).name}（{type(exc).__name__}）')
    modules = {}
    for module in ('onnxruntime', 'tokenizers', 'numpy'):
        try:
            modules[module] = minilm_engine.available(module)
        except (ImportError, ValueError):
            modules[module] = False
    present = dict(modules)
    if not missing and not invalid and all(modules.values()):
        # The installer verifies by import; readiness must not be weaker (a broken onnxruntime DLL
        # or missing numpy dependency can still have a valid find_spec entry).
        for module in modules:
            modules[module] = _importable(module)
    # numpy is imported by minilm.py for the vector path; without it an "installing" (pip still running)
    # or failed install must not be reported as ready/done.
    ready = not missing and not invalid and modules['onnxruntime'] and modules['tokenizers'] and modules['numpy']
    reason = ''
    if missing:
        reason = '未部署本地模型：缺少 ' + '、'.join(missing)
    elif invalid:
        reason = '模型文件校验失败：' + '、'.join(invalid)
    elif not all(modules.values()):
        absent = [name for name in modules if not present[name]]
        broken = [name for name in modules if present[name] and not modules[name]]
        parts = []
        if absent: parts.append('缺少 ' + '、'.join(absent))
        if broken: parts.append('无法加载 ' + '、'.join(broken))
        reason = '文件已就绪，但 CPU 推理依赖' + '；'.join(parts)
        if minilm_engine.BUNDLED:
            reason += '。请重新安装完整插件，检查宿主 Python 和 Windows x64 运行库。无需重下模型。'
    install = install_state(folder)
    if ready and install and install['state'] != 'done':
        # A ready model wins over a marker left active/failed by a crash or a stop during the tiny
        # ready-before-done window; otherwise the panel would keep showing installation/failure forever.
        install = dict(state='done', message='本地模型与 CPU 推理依赖已就绪', updatedAt=install.get('updatedAt'))
    return dict(folder=str(folder), bundled=minilm_engine.BUNDLED, ready=bool(ready), missing=missing, invalid=invalid, modules=modules,
                reason=reason, files={Path(name).name: expected for name, expected in FILES.items()},
                install=install)


def _pid_alive(pid):
    """Is a lock owner still running? Never use os.kill(pid, 0) on Windows (it terminates the process)."""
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
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True  # cannot decide; do not discard a possibly live lock
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def install_state(folder):
    """Read installation progress and mark active state interrupted only when its lock is abandoned."""
    try:
        value = json.loads((Path(folder) / 'install-state.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(value, dict) or value.get('state') not in (
            'starting', 'downloading', 'installing', 'verifying', 'done', 'failed'):
        return None
    updated = value.get('updatedAt') if isinstance(value.get('updatedAt'), (int, float)) and not isinstance(value.get('updatedAt'), bool) else None
    result = dict(state=value['state'], message=str(value.get('message') or '')[:300], updatedAt=updated)
    if value['state'] in ('starting', 'downloading', 'installing', 'verifying'):
        if value['state'] == 'downloading':
            from fetch_minilm import TOTAL_BYTES
            done = sum(min(_size(Path(folder) / Path(name).name), TOTAL_BYTES) +
                       min(_size((Path(folder) / Path(name).name).with_suffix('.part')), TOTAL_BYTES)
                       for name in FILES)
            result['percent'] = min(99, int(done * 100 / TOTAL_BYTES))
        lock = Path(folder) / '.auto-install.lock'
        if lock.is_file():
            try:
                held = json.loads(lock.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError, TypeError):
                held = None
            pid = held.get('pid') if isinstance(held, dict) else None
            child = held.get('childPid') if isinstance(held, dict) else None
            if not _pid_alive(pid) and not _pid_alive(child):
                # The writer creates the file before storing the owner. Match the installer's grace period.
                try: stale = lock.stat().st_mtime < time.time() - 5
                except OSError: stale = False
                if stale or pid is not None or child is not None:
                    result.update(state='failed', message='模型安装已中断，请重试。')
        else:
            try: stale = (Path(folder) / 'install-state.json').stat().st_mtime < time.time() - 60
            except OSError: stale = True
            if stale:
                result.update(state='failed', message='模型安装已中断，请重试。')
    return result


def _size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def status(db):
    """One object for the panel: sources, keyword index, vectors, vocabulary, model and disk use."""
    index = index_store.index_state(db)
    db_file = db.execute('PRAGMA database_list').fetchone()[2] or ''
    coverage = None
    try:
        coverage = minilm.coverage(db)
    except sqlite3.Error:
        pass
    model = model_info()
    install = model.get('install') or {}
    installing = model['ready'] is False and install.get('state') in ('starting', 'downloading', 'installing', 'verifying')
    vocab = None
    try:
        import personal_vocab
        vocab = personal_vocab.status(db)
    except Exception:
        vocab = None
    disk = sum(_size(p) for p in (db_file, db_file + '-wal', db_file + '-shm') if p)
    model_bytes = sum(_size(Path(model['folder']) / name) for name in model['files']) if model['folder'] else 0
    docs = index.get('documents', 0)
    coverage = coverage or dict(indexed=0, segments=0, total=docs)
    vector_error = ''
    last = db.execute('SELECT state,note FROM source_state WHERE source=?', ('bohrium',)).fetchone()
    if last and last[0] in ('partial', 'failed'):
        vector_error = last[1] or ''
    if not model['ready'] and not installing:
        vector_error = model['reason']
    mode = model_mode(db)
    vector_state = ('disabled' if mode == 'keyword' else 'paused' if paused(db) else 'building' if installing else
                    'ready' if model['ready'] and coverage.get('indexed', 0) == docs
                    else 'building' if model['ready'] and index.get('running') else 'unavailable' if not model['ready']
                    else 'partial' if coverage.get('indexed', 0) < docs else 'ready')
    return dict(model=model, model_mode=mode, paused=paused(db), index=index, keyword=dict(ready=docs > 0, sessions=docs),
                vectors=dict(sessions=coverage.get('indexed', 0), segments=coverage.get('segments', 0),
                             total=coverage.get('total', docs), state=vector_state,
                             error=vector_error),
                vocab=vocab, disk=dict(index_bytes=disk, model_bytes=model_bytes, total_bytes=disk + model_bytes),
                last_success=index.get('last_success'), running=index.get('running'), failed=index.get('failed', []))


def clear(db):
    """Delete every derived session/index row; hosts' original chats and aliases.json stay untouched."""
    tables = [name for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('archive_folders','source_policy') "
        "AND (name IN ('sources','messages','operations','operation_sources','categories','choices','latest_comparison',"
            "'minilm_choices','summary_snapshot','daily_runs','daily_content','daily_dirty','full_sources','full_passages',"
            "'full_vectors','receiver_state','comparisons','archive_files','chatgpt_files','project_roots') OR name LIKE 'personal_%')")]
    counts = {}
    with db:
        for table in tables:
            counts[table] = db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            db.execute(f'DELETE FROM "{table}"')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='idx'").fetchone():
            db.execute('DELETE FROM idx')
        # Deleting messages fires the daily_dirty trigger; clear the report cache once more afterwards.
        for table in ('daily_content', 'daily_runs', 'daily_dirty', 'summary_snapshot'):
            if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                db.execute('DELETE FROM ' + table)
        db.execute('DELETE FROM source_state')
        for key in ('last_success', 'last_full_success', 'revision_pending', 'index_older'):
            db.execute('DELETE FROM index_meta WHERE key=?', (key,))
        _set_meta(db, 'revision', int(_meta(db, 'revision', '0') or 0) + 1)
        _set_meta(db, 'last_attempt', int(datetime.now().timestamp() * 1000))
        _set_meta(db, 'last_clear', int(datetime.now().timestamp() * 1000))
    return dict(cleared=True, tables=counts)


def rebuild(db, mode='vectors'):
    """Rebuild derived vectors (or the whole keyword index) in place, preserving model metadata and choices."""
    if mode not in ('vectors', 'all'):
        raise ValueError('重建类型无效')
    if mode == 'vectors':
        with db:
            for table in ('full_passages', 'full_sources', 'full_vectors'):
                if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    db.execute('DELETE FROM ' + table)
            db.execute("DELETE FROM index_meta WHERE key='vector_model'")
            index_store.bump_revision(db, True)
        return dict(rebuild='vectors', cleared=True)
    result = clear(db)
    return dict(rebuild='all', **result)
