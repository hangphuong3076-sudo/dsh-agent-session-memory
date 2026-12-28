"""SQLite schema, source state and receiver ownership for the session index."""
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
import json
import ntpath
import os
from pathlib import Path
import re
import sqlite3
import threading
import time


SCHEMA = '0.13.0'
TITLE = 200
_LOCKS = {}
_LOCK_GUARD = threading.Lock()
_SCHEMA_GUARD = threading.Lock()


def terms(text):
    import re
    result = []
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.casefold()):
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            result.extend(word[i:i + 2] for i in range(len(word) - 1))
        else:
            result.append(word)
    return result


def short_stamp(stamp):
    """Some clients use the whole first request as the title of a chat. A stamp only has to change with it."""
    return stamp if len(stamp) <= TITLE else stamp[:120] + '#' + sha256(stamp.encode('utf-8', 'surrogatepass')).hexdigest()


def ref(seq, block, value):
    return f"{seq}.{block}.{sha256(value.encode()).hexdigest()[:16]}"


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _meta(db, key, default=None):
    if not _has_table(db, 'index_meta'):
        return default
    row = db.execute('SELECT value FROM index_meta WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def _set_meta(db, key, value):
    db.execute('INSERT OR REPLACE INTO index_meta(key,value) VALUES(?,?)', (key, str(value)))


class ScopeChanged(RuntimeError):
    """The host verified a different identity or authorization scope for this request."""


def check_authority(db, authority):
    """Old requests may not read or write after the host moved to another authorization scope."""
    if authority is None:
        return
    if _meta(db, 'authority', '') != authority:
        raise ScopeChanged('授权范围已变化，请重新读取。')


def _bohrium_id(sid):
    return sid[len('bohrium:'):] if isinstance(sid, str) and sid.startswith('bohrium:') else sid


def _prune_receivers(db, sids):
    """Remove choices and comparisons that point at sessions which are no longer available."""
    sids = [sid for sid in set(sids) if sid]
    if not sids:
        return
    marks = ','.join('?' for _ in sids)
    db.execute(f'DELETE FROM comparisons WHERE a IN ({marks}) OR b IN ({marks})', tuple(sids) * 2)
    chats = {sid for sid in sids}
    chats.update(sid.split(':', 1)[1] for sid in sids if ':' in sid)
    for row in db.execute('SELECT receiver,ids,selected FROM receiver_state').fetchall():
        try:
            ids = json.loads(row['ids'] or '[]')
        except (TypeError, json.JSONDecodeError):
            ids = []
        chat = row['receiver'].split(':', 1)[1] if ':' in row['receiver'] else row['receiver']
        if row['selected'] in sids or any(item in sids for item in ids) or chat in chats:
            db.execute('DELETE FROM receiver_state WHERE receiver=?', (row['receiver'],))
    for (receiver,) in db.execute('SELECT receiver FROM comparisons').fetchall():
        chat = receiver.split(':', 1)[1] if ':' in receiver else receiver
        if chat in chats:
            db.execute('DELETE FROM comparisons WHERE receiver=?', (receiver,))


def apply_scope(db, authority, allowed, identity):
    """Remember the verified authorization scope and remove everything outside it.

    A temporary failure to read the session directory never reaches here: the host keeps its cache
    and answers 503. This function runs only after the host has positively verified who is allowed.
    """
    if not isinstance(authority, str) or not authority or len(authority) > 128:
        raise ValueError('授权标识无效')
    if not isinstance(identity, str) or not identity or len(identity) > 128:
        raise ValueError('身份标识无效')
    if not isinstance(allowed, list) or not all(isinstance(value, str) and value for value in allowed):
        raise ValueError('授权会话列表无效')
    allowed = sorted(set(allowed))
    with db:
        previous = _meta(db, 'authority', '')
        previous_identity = _meta(db, 'identity', '')
        try:
            previous_allowed = set(json.loads(_meta(db, 'allowed', '[]')))
        except (TypeError, ValueError):
            previous_allowed = set()
        if previous == authority:
            return dict(changed=False, purged=0, authority=authority)
        rows = db.execute("SELECT path,sid FROM sources WHERE path LIKE 'bohrium://%'").fetchall()
        rewrite = not previous_identity or previous_identity != identity
        allowed_set = set(allowed)
        purge = [row['path'] for row in rows
                 if rewrite or _bohrium_id(row['sid']) not in allowed_set]
        removed = []
        for path in purge:
            sid = next((row['sid'] for row in rows if row['path'] == path), '')
            if sid:
                removed.append(sid)
            _remove_source(db, path, bump=False)
        _prune_receivers(db, removed)
        # Window choices also belong to an authorized conversation id.
        for (receiver,) in db.execute('SELECT receiver FROM receiver_state').fetchall():
            chat = receiver.split(':', 1)[1] if ':' in receiver else receiver
            if chat not in allowed_set:
                db.execute('DELETE FROM receiver_state WHERE receiver=?', (receiver,))
        for (receiver,) in db.execute('SELECT receiver FROM comparisons').fetchall():
            chat = receiver.split(':', 1)[1] if ':' in receiver else receiver
            if chat not in allowed_set:
                db.execute('DELETE FROM comparisons WHERE receiver=?', (receiver,))
        db.execute('DELETE FROM summary_snapshot WHERE id=1')
        if rewrite or allowed_set != previous_allowed:
            # Rebuild old days from the current index on the next read or nightly pass.
            db.execute('INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs')
            if rewrite:
                db.execute("UPDATE daily_runs SET signature=''")
        if purge or rewrite:
            # The previous source state belonged to another scope. Keep "disabled" if the user turned it off.
            if source_enabled(db, 'bohrium'):
                db.execute(
                    "INSERT OR REPLACE INTO source_state(source,state,note,documents,failed,attempted,succeeded) "
                    "VALUES('bohrium','never',?,0,0,?,NULL)",
                    ('授权范围已变化，等待重新读取', int(time.time() * 1000)))
            db.execute('DELETE FROM summary_snapshot WHERE id=1')
        _set_meta(db, 'authority', authority)
        _set_meta(db, 'identity', identity)
        _set_meta(db, 'allowed', json.dumps(allowed, ensure_ascii=False))
        if purge or rewrite:
            bump_revision(db, True)
    return dict(changed=True, purged=len(purge), authority=authority)


def _create_schema(db):
    statements = (
        "CREATE TABLE IF NOT EXISTS operations(path TEXT,seq INTEGER,tool TEXT,target TEXT,time INTEGER,reported_error INTEGER NULL,PRIMARY KEY(path,seq))",
        "CREATE INDEX IF NOT EXISTS ops_by_path ON operations(path)",
        "CREATE TABLE IF NOT EXISTS operation_sources(path TEXT PRIMARY KEY,stamp TEXT)",
        "CREATE TABLE IF NOT EXISTS sources(path TEXT PRIMARY KEY,stamp TEXT,sid TEXT,cwd TEXT,title TEXT,updated INTEGER)",
        "CREATE INDEX IF NOT EXISTS src_id ON sources(sid)",
        "CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,path TEXT,ref TEXT,role TEXT,body TEXT,occurred INTEGER)",
        "CREATE INDEX IF NOT EXISTS msg_by_role ON messages(path,role)",
        "DROP INDEX IF EXISTS msg_path",
        "CREATE INDEX IF NOT EXISTS msg_ref ON messages(path,ref)",
        "CREATE VIRTUAL TABLE IF NOT EXISTS idx USING fts5(words)",
        "CREATE TABLE IF NOT EXISTS categories(framework TEXT,project_key TEXT,label TEXT,PRIMARY KEY(framework,project_key))",
        "CREATE TABLE IF NOT EXISTS archive_folders(folder TEXT PRIMARY KEY COLLATE NOCASE,source TEXT,label TEXT)",
        """CREATE VIEW IF NOT EXISTS catalog_v5 AS SELECT *,
            CASE WHEN instr(path,'+md://')>0 THEN substr(path,1,instr(path,'+md://')-1)
                 WHEN instr(path,'://')>0 THEN substr(path,1,instr(path,'://')-1) ELSE 'dsh' END AS framework,
            CASE WHEN cwd IS NULL OR cwd='' THEN sid ELSE cwd END AS project_key
            FROM sources WHERE sid IS NOT NULL AND EXISTS(
                SELECT 1 FROM messages WHERE path=sources.path AND role!='metadata')""",
        "CREATE TABLE IF NOT EXISTS latest_comparison(slot INTEGER PRIMARY KEY,a TEXT,b TEXT,query TEXT)",
        "CREATE TABLE IF NOT EXISTS choices(chat TEXT PRIMARY KEY,ids TEXT,selected TEXT,query TEXT)",
        "CREATE TABLE IF NOT EXISTS minilm_choices(chat TEXT PRIMARY KEY,hits TEXT)",
        "CREATE TABLE IF NOT EXISTS summary_snapshot(id INTEGER PRIMARY KEY,payload TEXT,night TEXT)",
        "CREATE INDEX IF NOT EXISTS msgs_by_date ON messages(occurred) WHERE occurred IS NOT NULL",
        "CREATE TABLE IF NOT EXISTS daily_runs(day TEXT PRIMARY KEY,signature TEXT,built TEXT,closed INTEGER,partial INTEGER,coverage TEXT,projects INTEGER,messages INTEGER,vectors INTEGER)",
        "CREATE TABLE IF NOT EXISTS daily_content(day TEXT PRIMARY KEY,reports TEXT,entries TEXT,matrix BLOB)",
        "CREATE TABLE IF NOT EXISTS daily_dirty(day TEXT PRIMARY KEY)",
        """CREATE TRIGGER IF NOT EXISTS daily_insert AFTER INSERT ON messages WHEN NEW.occurred IS NOT NULL BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs
            WHERE day=date(NEW.occurred/1000,'unixepoch','+8 hours'); END""",
        """CREATE TRIGGER IF NOT EXISTS daily_delete AFTER DELETE ON messages WHEN OLD.occurred IS NOT NULL BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs
            WHERE day=date(OLD.occurred/1000,'unixepoch','+8 hours'); END""",
        """CREATE TRIGGER IF NOT EXISTS daily_relabel AFTER INSERT ON categories BEGIN
            INSERT OR IGNORE INTO daily_dirty SELECT DISTINCT d.day FROM catalog_v5 s
            JOIN messages m ON m.path=s.path JOIN daily_runs d ON d.day=date(m.occurred/1000,'unixepoch','+8 hours')
            WHERE s.framework=NEW.framework AND s.project_key=NEW.project_key; END""",
        "CREATE TABLE IF NOT EXISTS index_meta(key TEXT PRIMARY KEY,value TEXT)",
        "CREATE TABLE IF NOT EXISTS source_state(source TEXT PRIMARY KEY,state TEXT,note TEXT,documents INTEGER,failed INTEGER,attempted INTEGER,succeeded INTEGER)",
        "CREATE TABLE IF NOT EXISTS source_policy(source TEXT PRIMARY KEY,enabled INTEGER NOT NULL)",
        "CREATE TABLE IF NOT EXISTS archive_files(folder TEXT,key TEXT,file TEXT,stamp TEXT,PRIMARY KEY(folder,key))",
        "CREATE TABLE IF NOT EXISTS project_roots(cwd TEXT PRIMARY KEY,root TEXT)",
        "CREATE TABLE IF NOT EXISTS receiver_state(receiver TEXT PRIMARY KEY,seq INTEGER,query TEXT,ids TEXT,hits TEXT,selected TEXT,updated INTEGER)",
        "CREATE TABLE IF NOT EXISTS comparisons(receiver TEXT PRIMARY KEY,seq INTEGER,a TEXT,b TEXT,query TEXT,created INTEGER)",
    )
    db.execute("CREATE TABLE IF NOT EXISTS sources(path TEXT PRIMARY KEY,stamp TEXT,sid TEXT,cwd TEXT,title TEXT,updated INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,path TEXT,ref TEXT,role TEXT,body TEXT)")
    columns = {row[1] for row in db.execute('PRAGMA table_info(messages)')}
    if 'occurred' not in columns:
        db.execute('ALTER TABLE messages ADD COLUMN occurred INTEGER')
        db.execute("UPDATE sources SET stamp='legacy:'||stamp")
        if _has_table(db, 'chatgpt_files'):
            db.execute("UPDATE chatgpt_files SET stamp='legacy:'||stamp")
    db.execute('UPDATE messages SET occurred=NULL WHERE occurred=0')
    db.execute('UPDATE sources SET updated=NULL WHERE updated=0')
    for statement in statements:
        db.execute(statement)
    _slim(db)


def _slim(db):
    """Up to 0.12 a title of 300,000 characters was kept in the title, in three stamps and in the text index."""
    db.create_function('short_stamp', 1, short_stamp, deterministic=True)
    for table in ('sources', 'operation_sources', 'full_sources'):
        if _has_table(db, table):
            db.execute(f'UPDATE {table} SET stamp=short_stamp(stamp) WHERE length(stamp)>{TITLE}')
    for mid, title, cwd in db.execute(f"""SELECT m.id,substr(s.title,1,{TITLE}),s.cwd FROM sources s JOIN messages m
            ON m.path=s.path AND m.role='metadata' WHERE length(s.title)>{TITLE}""").fetchall():
        body = title + ' ' + (cwd or '')
        db.execute('UPDATE messages SET body=? WHERE id=?', (body, mid))
        db.execute('UPDATE idx SET words=? WHERE rowid=?', (' '.join(terms(body)), mid))
    db.execute(f'UPDATE sources SET title=substr(title,1,{TITLE}) WHERE length(title)>{TITLE}')


def _enable_wal(db):
    deadline = time.monotonic() + 15
    while True:
        try:
            db.execute('PRAGMA journal_mode=WAL')
            return
        except sqlite3.OperationalError as exc:
            if 'locked' not in str(exc).casefold() or time.monotonic() >= deadline:
                raise
            time.sleep(.05)


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=15000')
    # WAL + NORMAL preserves database integrity; the derived index is rebuildable from source sessions.
    db.execute('PRAGMA synchronous=NORMAL')
    with _SCHEMA_GUARD:
        current = _meta(db, 'schema')
        if current == SCHEMA:
            return db
        redacted = False
        try:
            _enable_wal(db)
            # Another process may be converting a large index right now.
            db.execute('PRAGMA busy_timeout=300000')
            db.execute('BEGIN IMMEDIATE')
            db.execute('PRAGMA busy_timeout=15000')
            if _meta(db, 'schema') != SCHEMA:
                _create_schema(db)
                if not _meta(db, 'operation_redacted') and _has_table(db, 'operations'):
                    rows = db.execute('SELECT path,seq,target FROM operations').fetchall()
                    if rows:
                        from redact import mask
                        db.execute('PRAGMA secure_delete=ON')
                        for row in rows:
                            target = mask(row['target'] or '')[0].strip()[:160]
                            db.execute('UPDATE operations SET target=? WHERE path=? AND seq=?',
                                       (target, row['path'], row['seq']))
                        redacted = True
                    _set_meta(db, 'operation_redacted', '1')
                _set_meta(db, 'schema', SCHEMA)
                _set_meta(db, 'revision', _meta(db, 'revision', '0'))
                _set_meta(db, 'last_success', _meta(db, 'last_success', ''))
                _set_meta(db, 'last_attempt', _meta(db, 'last_attempt', ''))
                db.commit()
            else:
                db.commit()
        except Exception:
            db.rollback()
            db.close()
            raise
        if redacted:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        return db


def clear_source(db, path):
    ids = db.execute('SELECT id FROM messages WHERE path=?', (path,)).fetchall()
    if ids:
        db.execute('DELETE FROM idx WHERE rowid IN (SELECT id FROM messages WHERE path=?)', (path,))
    db.execute('DELETE FROM operations WHERE path=?', (path,))
    db.execute('DELETE FROM operation_sources WHERE path=?', (path,))
    db.execute('DELETE FROM messages WHERE path=?', (path,))
    db.execute('DELETE FROM sources WHERE path=?', (path,))


def bump_revision(db, force=False):
    now = int(time.time() * 1000)
    revision = int(_meta(db, 'revision', '0') or 0)
    changed = _meta(db, 'revision_pending', '0') == '1'
    previous = int(_meta(db, 'revision_time', '0') or 0)
    if force or not previous or now - previous >= 1000:
        if changed or force or not previous:
            _set_meta(db, 'revision', revision + 1)
            _set_meta(db, 'revision_time', now)
            _set_meta(db, 'revision_pending', '0')
            return revision + 1
    _set_meta(db, 'revision_pending', '1')
    return revision


def finish_sync(db, changed=False):
    if changed or _meta(db, 'revision_pending', '0') == '1':
        if db.in_transaction:
            return bump_revision(db, True)
        with db:
            return bump_revision(db, True)
    return int(_meta(db, 'revision', '0') or 0)


def mark_full_success(db):
    now = int(time.time() * 1000)
    with db:
        _set_meta(db, 'last_full_success', now)
    return now


def _remove_source(db, path, bump=True):
    source = db.execute('SELECT sid FROM sources WHERE path=?', (path,)).fetchone()
    changed = any(db.execute(f'SELECT 1 FROM {table} WHERE path=? LIMIT 1', (path,)).fetchone()
                  for table in ('sources', 'messages', 'operations', 'operation_sources'))
    clear_source(db, path)
    if _has_table(db, 'full_passages'):
        vectors = {row[0] for row in db.execute('SELECT vid FROM full_passages WHERE path=?', (path,))}
        changed = changed or bool(vectors)
        db.execute('DELETE FROM full_passages WHERE path=?', (path,))
        db.executemany('DELETE FROM full_vectors WHERE id=?1 AND NOT EXISTS (SELECT 1 FROM full_passages WHERE vid=?1)',
                       ((vid,) for vid in vectors))
    if _has_table(db, 'full_sources'):
        changed = bool(db.execute('SELECT 1 FROM full_sources WHERE path=?', (path,)).fetchone()) or changed
        db.execute('DELETE FROM full_sources WHERE path=?', (path,))
    if _has_table(db, 'archive_files'):
        changed = bool(db.execute('SELECT 1 FROM archive_files WHERE key=? LIMIT 1', (path,)).fetchone()) or changed
        db.execute('DELETE FROM archive_files WHERE key=?', (path,))
    if source and source['sid']:
        _prune_receivers(db, [source['sid']])
    if changed and bump:
        bump_revision(db)
    return changed


def remove_source(db, path):
    if db.in_transaction:
        return _remove_source(db, path)
    with db:
        return _remove_source(db, path)


def store_operations(db, path, stamp, operations):
    from redact import mask
    db.execute('DELETE FROM operations WHERE path=?', (path,))
    safe = []
    for op in operations:
        target = mask(op.get('target', '') or '')[0].strip()
        safe.append((path, len(safe), op.get('tool', ''), target[:160], op.get('time', 0),
                     op.get('reported_error')))
    db.executemany('INSERT INTO operations VALUES(?,?,?,?,?,?)', safe)
    db.execute('INSERT OR REPLACE INTO operation_sources VALUES(?,?)', (path, stamp))


def _store_external(db, path, stamp, sid, cwd, title, updated, rows, operations=None, operation_stamp=None,
                    authority=None):
    check_authority(db, authority)
    updated = updated or None
    title = title and title[:TITLE]
    converted = [(row[0][1] if isinstance(row[0], tuple) and len(row[0]) == 2 and row[0][0] == 'ref'
                  else ref(row[0], 0, row[2]), row[1], row[2],
                  (row[3] or None) if len(row) > 3 else (updated if row[1] == 'document' else None))
                 for row in rows]
    metadata = (('', 'metadata', (title or '') + ' ' + (cwd or ''), None),) if rows else ()
    old = db.execute("SELECT id,ref,role,body,occurred FROM messages WHERE path=? ORDER BY id", (path,)).fetchall()
    old_messages = [row for row in old if row['role'] != 'metadata']
    old_rows = [tuple(row[1:]) for row in old_messages]
    old_meta = [row for row in old if row['role'] == 'metadata']
    new_meta = metadata[0] if metadata else None
    unchanged = old_rows == converted and (
        (not old_meta and new_meta is None) or
        (len(old_meta) == 1 and new_meta is not None and tuple(old_meta[0][1:]) == new_meta)
    )
    source = db.execute('SELECT stamp,sid,cwd,title,updated FROM sources WHERE path=?', (path,)).fetchone()
    changed = not unchanged or source is None or tuple(source) != (stamp, sid, cwd, title, updated)
    explicit_operation_stamp = operation_stamp is not None
    update_operations = operations is not None or explicit_operation_stamp
    operation_stamp = operation_stamp or stamp
    previous_operation_stamp = db.execute('SELECT stamp FROM operation_sources WHERE path=?',
                                          (path,)).fetchone()
    prefix = 0
    while prefix < min(len(old_rows), len(converted)) and old_rows[prefix] == converted[prefix]:
        prefix += 1
    db.execute('INSERT OR REPLACE INTO sources(path,stamp,sid,cwd,title,updated) VALUES(?,?,?,?,?,?)',
               (path, stamp, sid, cwd, title, updated))
    if (converted[prefix:] or old_rows[prefix:] or
            (new_meta is None and old_meta) or
            (new_meta is not None and (len(old_meta) != 1 or tuple(old_meta[0][1:]) != new_meta))):
        delete_ids = [row['id'] for row in old_messages[prefix:]]
        if delete_ids:
            db.executemany('DELETE FROM idx WHERE rowid=?', ((mid,) for mid in delete_ids))
            db.executemany('DELETE FROM messages WHERE id=?', ((mid,) for mid in delete_ids))
        for number, row in enumerate(old_meta):
            if new_meta is None or tuple(row[1:]) != new_meta or number > 0:
                db.execute('DELETE FROM idx WHERE rowid=?', (row['id'],))
                db.execute('DELETE FROM messages WHERE id=?', (row['id'],))
        for reference, role, body, occurred in converted[prefix:]:
            mid = db.execute('INSERT INTO messages(path,ref,role,body,occurred) VALUES(?,?,?,?,?)',
                             (path, reference, role, body, occurred)).lastrowid
            db.execute('INSERT INTO idx(rowid,words) VALUES(?,?)', (mid, ' '.join(terms(body))))
        if new_meta and (len(old_meta) != 1 or tuple(old_meta[0][1:]) != new_meta):
            mid = db.execute('INSERT INTO messages(path,ref,role,body,occurred) VALUES(?,?,?,?,?)',
                             (path, *new_meta)).lastrowid
            db.execute('INSERT INTO idx(rowid,words) VALUES(?,?)', (mid, ' '.join(terms(new_meta[2]))))
    if update_operations and (not explicit_operation_stamp or not previous_operation_stamp
                              or previous_operation_stamp[0] != operation_stamp):
        store_operations(db, path, operation_stamp, operations or [])
    if changed:
        bump_revision(db)
    return changed


def store_external(db, path, stamp, sid, cwd, title, updated, rows, operations=None, operation_stamp=None,
                   authority=None):
    nested = db.in_transaction
    if nested:
        db.execute('SAVEPOINT memory_store_external')
    else:
        db.execute('BEGIN IMMEDIATE')
    try:
        changed = _store_external(db, path, stamp, sid, cwd, title, updated, rows,
                                  operations, operation_stamp, authority)
        if nested:
            db.execute('RELEASE SAVEPOINT memory_store_external')
        else:
            db.commit()
        return changed
    except Exception:
        if nested:
            db.execute('ROLLBACK TO SAVEPOINT memory_store_external')
            db.execute('RELEASE SAVEPOINT memory_store_external')
        else:
            db.rollback()
        raise


def record_source(db, source, state, note='', documents=0, failed=0, older=0):
    now = int(time.time() * 1000)
    with db:
        db.execute("""INSERT INTO source_state(source,state,note,documents,failed,attempted,succeeded)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET
            state=excluded.state,note=excluded.note,documents=excluded.documents,failed=excluded.failed,
            attempted=excluded.attempted,
            succeeded=CASE WHEN excluded.state='ok' THEN excluded.attempted ELSE source_state.succeeded END""",
                   (source, state, note, documents, failed, now, now if state == 'ok' else None))
        if state == 'ok':
            _set_meta(db, 'last_success', max(now, int(_meta(db, 'last_success', '0') or 0)))
        try:
            older_by_source = json.loads(_meta(db, 'index_older', '{}') or '{}')
        except (TypeError, json.JSONDecodeError):
            older_by_source = {}
        if older:
            older_by_source[source] = int(older)
        else:
            older_by_source.pop(source, None)
        _set_meta(db, 'index_older', json.dumps(older_by_source, ensure_ascii=False))
    return now


def source_enabled(db, source):
    from extra_sources import DETECTED
    if source in DETECTED and not db.execute('SELECT 1 FROM archive_folders WHERE source=? LIMIT 1', (source,)).fetchone():
        # Keep old preferences intact for a future archive, without treating detection as consent or coverage.
        return False
    row = db.execute('SELECT enabled FROM source_policy WHERE source=?', (source,)).fetchone()
    if row:
        return bool(row[0])
    if db.execute('SELECT 1 FROM archive_folders WHERE source=? LIMIT 1', (source,)).fetchone():
        return True
    host = os.getenv('AGENT_MEMORY_HOST', 'dsh')
    return source == 'bohrium' if host == 'bohrium' else True


def set_source(db, source, enabled):
    if not isinstance(source, str) or not source or type(enabled) is not bool:
        raise ValueError('来源设置无效')
    purged = False
    with db:
        db.execute('INSERT OR REPLACE INTO source_policy(source,enabled) VALUES(?,?)',
                   (source, int(enabled)))
        if source == 'chatgpt' and _has_table(db, 'chatgpt_files'):
            db.execute('DELETE FROM chatgpt_files')
        if not enabled:
            paths = [row[0] for row in db.execute(
                "SELECT path FROM catalog_v5 WHERE framework=?", (source,))]
            for path in paths:
                purged = _remove_source(db, path, bump=False) or purged
        db.execute('INSERT OR REPLACE INTO source_state(source,state,note,documents,failed,attempted,succeeded) '
                   'VALUES(?,?,?,?,?,?,?)', (source, 'disabled' if not enabled else 'never', '', 0, 0,
                                             int(time.time() * 1000), None))
        for (folder,) in db.execute('SELECT folder FROM archive_folders WHERE source=?', (source,)).fetchall():
            db.execute('INSERT OR REPLACE INTO source_state(source,state,note,documents,failed,attempted,succeeded) '
                       'VALUES(?,?,?,?,?,?,?)', ('folder:' + folder, 'disabled' if not enabled else 'never',
                                                 '', 0, 0, int(time.time() * 1000), None))
        if not enabled:
            try:
                older_by_source=json.loads(_meta(db,'index_older','{}') or '{}')
            except (TypeError,json.JSONDecodeError):
                older_by_source={}
            older_by_source.pop(source,None)
            for (folder,) in db.execute('SELECT folder FROM archive_folders WHERE source=?',(source,)):
                older_by_source.pop('folder:'+folder,None)
            _set_meta(db,'index_older',json.dumps(older_by_source,ensure_ascii=False))
        # Cached summaries/reports must follow the new policy immediately, not at the next refresh.
        db.execute('DELETE FROM summary_snapshot WHERE id=1')
        if not enabled:
            db.execute('INSERT OR IGNORE INTO daily_dirty SELECT day FROM daily_runs')
        if purged:
            bump_revision(db, True)


def own_session(host, chat):
    return chat if host == 'dsh' else f'{host}:{chat}'


def receiver_id(host, chat):
    return f'{host}:{chat}'


def group_id(label, cwd, sid, root):
    if label:
        return 'label:' + label
    folder = root or cwd
    if folder:
        return 'path:' + path_key(folder)
    return 'session:' + str(sid)


_WIN_PATH = re.compile(r'^(?:[A-Za-z]:[\\/]|\\\\|//)')


def windows_path(value):
    """True for a Windows drive/UNC path even when the current host is POSIX (tests/imports)."""
    return bool(_WIN_PATH.match(str(value or '')))


def is_absolute_path(value):
    """Host-independent absolute check: POSIX absolute or Windows drive/UNC path."""
    if not value:
        return False
    return os.path.isabs(os.fspath(value)) or windows_path(value)


def path_name(value):
    text = str(value or '')
    if windows_path(text):
        return ntpath.basename(text.replace('/', '\\').rstrip('\\'))
    return os.path.basename(text.rstrip('/'))


@lru_cache(maxsize=16384)
def path_key(value):
    """Stable grouping key: Windows paths use ntpath rules on every host; native paths use os.path."""
    text = os.fspath(value)
    prefix = '\\\\?\\'
    if text.startswith(prefix) and len(text) > len(prefix) + 1 and text[len(prefix)].isalpha() \
            and text[len(prefix) + 1] == ':':
        text = text[len(prefix):]
    if windows_path(text):
        return ntpath.normcase(ntpath.normpath(text.replace('/', '\\')))
    return os.path.normcase(os.path.normpath(text))


def save_receiver(db, receiver, seq, query, ids, hits, authority=None):
    if type(seq) is not int:
        seq = None
    now = int(time.time() * 1000)
    with db:
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        check_authority(db, authority)
        current = db.execute('SELECT seq FROM receiver_state WHERE receiver=?', (receiver,)).fetchone()
        if seq is None:
            seq = (current[0] + 1) if current else 1
        if current and current[0] > seq:
            return False
        db.execute("""INSERT OR REPLACE INTO receiver_state(receiver,seq,query,ids,hits,selected,updated)
            VALUES(?,?,?,?,?,?,?)""",
                   (receiver, seq, query, json.dumps(ids, ensure_ascii=False),
                    json.dumps(hits, ensure_ascii=False), None, now))
    return True


def load_receiver(db, receiver):
    row = db.execute('SELECT * FROM receiver_state WHERE receiver=?', (receiver,)).fetchone()
    if not row:
        return None
    return {**dict(row), 'ids': json.loads(row['ids'] or '[]'), 'hits': json.loads(row['hits'] or '{}')}


def store_folder(db):
    row = db.execute('PRAGMA database_list').fetchone()
    return Path(row[2]).resolve().parent if row and row[2] else Path.cwd()


@contextmanager
def sync_lock(folder):
    folder = store_folder(folder) if isinstance(folder, sqlite3.Connection) else Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    lock_path = str(folder / 'sync.lock')
    fh = None
    acquired = False
    with _LOCK_GUARD:
        if not _LOCKS.get(lock_path):
            fh = open(lock_path, 'a+b')
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b'\0')
                fh.flush()
            for _ in range(5):
                try:
                    if os.name == 'nt':
                        import msvcrt
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    _LOCKS[lock_path] = 1
                    break
                except (OSError, BlockingIOError):
                    time.sleep(.04)
    if not acquired:
        if fh:
            fh.close()
        yield False
        return
    try:
        yield True
    finally:
        with _LOCK_GUARD:
            if os.name == 'nt':
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            _LOCKS.pop(lock_path, None)
        fh.close()


def _locked(folder):
    path = str(Path(folder) / 'sync.lock')
    with _LOCK_GUARD:
        if _LOCKS.get(path):
            return True
    try:
        fh = open(path, 'a+b')
    except OSError:
        return False
    try:
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, BlockingIOError):
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def run_active(db):
    """Cheap probe: True while a scan holds the store sync lock (this process or another)."""
    return _locked(store_folder(db))


def set_run(db, run):
    with db:
        _set_meta(db, 'run', json.dumps(run, ensure_ascii=False) if run else '')


def index_state(db, frameworks=None):
    import index_admin

    folder = store_folder(db)
    is_running = _locked(folder)
    if not is_running and _meta(db, 'revision_pending', '0') == '1':
        with db:
            bump_revision(db)
    run = None
    if is_running:
        try:
            run = json.loads(_meta(db, 'run', '') or 'null')
        except (TypeError, json.JSONDecodeError):
            run = None
    if isinstance(frameworks, str):
        frameworks = [frameworks]
    selected = set(frameworks) if frameworks is not None else None
    labels = {
        'dsh': 'DeepSeek Harness', 'codex': 'Codex', 'kimi': 'Kimi Code',
        'claude': 'Claude Code', 'workbuddy': 'WorkBuddy', 'bohrium': '玻尔 Bohrium',
        'pi': 'Pi', 'openclaw': 'OpenClaw', 'chatlab': 'ChatLab',
        'evoscientist': 'EvoScientist', 'zcode': 'ZCode', 'chatgpt': 'ChatGPT',
    }
    labels.update({source: label for source, label in db.execute('SELECT source,label FROM archive_folders')})
    labels.update({'folder:' + folder: label for folder, label in db.execute(
        'SELECT folder,label FROM archive_folders')})
    states = {row['source']: dict(row) for row in db.execute('SELECT * FROM source_state')}
    try:
        older_by_source = json.loads(_meta(db, 'index_older', '{}') or '{}')
    except (TypeError, json.JSONDecodeError):
        older_by_source = {}
    folders = db.execute('SELECT folder,source,label FROM archive_folders').fetchall()
    pending, failed = [], []
    last_success = 0
    folder_sources = {row['source']: [] for row in folders}
    folder_state_sources = {'folder:' + row['folder']: row['source'] for row in folders}
    folder_owners = {'folder:' + row['folder']: row['source'] for row in folders}
    allowed_cache = {}
    def allowed(source):
        owner = folder_state_sources.get(source, source)
        if owner not in allowed_cache:
            allowed_cache[owner] = source_enabled(db, owner)
        return allowed_cache[owner]
    for row in folders:
        folder_sources.setdefault(row['source'], []).append(row)
    for source, row in states.items():
        if not allowed(source):
            continue
        applies = selected is None or source in selected
        if source.startswith('folder:') and selected is not None:
            applies = folder_state_sources.get(source) in selected
        if row['succeeded'] and applies:
            last_success = max(last_success, row['succeeded'])
        if selected is not None and source not in selected and not source.startswith('folder:'):
            continue
        if selected is not None and source.startswith('folder:') and not applies:
            continue
        if row['state'] in ('partial', 'failed'):
            failed.append(dict(source=source, label=labels.get(source, source), note=row['note'] or '',
                              last_success=row['succeeded']))
    for row in folders:
        source = row['source']
        if not allowed(source):
            continue
        if selected is not None and source not in selected:
            continue
        state = states.get('folder:' + row['folder'], states.get(source))
        if selected is None and (not state or state['state'] == 'never'):
            pending.append(dict(source=source, label=row['label']))
    for source in list(failed):
        owner = folder_owners.get(source['source'])
        if owner and owner in states and states[owner]['state'] in ('partial', 'failed'):
            failed.remove(source)
    last_full = int(_meta(db, 'last_full_success', '0') or 0)
    if selected is None and not last_full:
        pending.append(dict(source='', label='其余来源尚未扫描'))
    if selected is not None:
        for source in selected:
            if not allowed(source):
                continue
            related = folder_sources.get(source, [])
            if related:
                states_for_source = [states.get('folder:' + item['folder'], states.get(source)) for item in related]
                for item, state in zip(related, states_for_source):
                    if not state or state['state'] == 'never':
                        pending.append(dict(source=source, label=item['label']))
                    elif state['succeeded']:
                        last_success = max(last_success, state['succeeded'])
                continue
            state = states.get(source)
            if not state or state['state'] == 'never':
                pending.append(dict(source=source, label=labels.get(source, source)))
            elif state['succeeded']:
                last_success = max(last_success, state['succeeded'])
    pending.sort(key=lambda item: (item['source'], item['label']))
    failed.sort(key=lambda item: item['source'])
    encoded = 'EXISTS(SELECT 1 FROM full_sources f WHERE f.path=s.path)' if _has_table(db, 'full_sources') else '0'
    total = indexed = 0
    for source, count, vectors in db.execute(f'SELECT framework,count(*),sum({encoded}) FROM catalog_v5 s GROUP BY framework'):
        if allowed(source) and (selected is None or source in selected):
            total += count
            indexed += vectors
    model = Path(os.getenv('AGENT_MEMORY_MODEL_DIR') or
                 Path.home() / '.dsh/storages/agent-session-memory/models/minilm-l12-q8')
    error = '' if (model / 'model_quantized.onnx').is_file() else '未找到本地模型'
    if run and is_running:
        state = 'updating'
    elif not last_success:
        state = 'not_built'
    elif pending or failed:
        state = 'partial'
    else:
        state = 'ready'
    older = sum(value for source, value in older_by_source.items()
                if not source.startswith('folder:') and source_enabled(db, source) and
                type(value) is int and value > 0)
    return dict(state=state, paused=index_admin.paused(db), revision=int(_meta(db, 'revision', '0') or 0),
                last_success=last_success or None,
                last_attempt=int(_meta(db, 'last_attempt', '0') or 0) or None,
                running=run, pending=pending, failed=failed, documents=total,
                vectors=dict(indexed=indexed, total=total, **({'error': error} if error else {})),
                range=dict(days=index_admin.index_days(db), older=older))
