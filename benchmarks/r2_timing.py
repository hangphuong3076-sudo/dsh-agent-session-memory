"""Parent-side timing: every measurement is one fresh isolated home and its own child processes."""
from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import r2_dataset

try:
    import psutil
except ImportError:  # memory numbers are then explicitly unavailable
    psutil = None

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
TMP_ROOT = None


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def mb(value):
    return round(value / 2 ** 20, 1) if value is not None else None


class Sampler:
    """Sample the RSS of a child's process tree until it exits.

    A Windows venv python.exe is a small launcher that waits for the real interpreter, so sampling only the
    launched pid reports ~4 MB.  We sum RSS over the pid and all its descendants at each sample.
    """

    def __init__(self, pid, interval=.02):
        self.pid, self.interval = int(pid), interval
        self.samples = []
        self._stop = threading.Event()
        self._thread = None
        self.started = time.perf_counter()

    def start(self):
        if psutil is not None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def _sample(self):
        if psutil is None:
            return
        try:
            root = psutil.Process(self.pid)
            tree = [root] + root.children(recursive=True)
            rss_total, peaks, seen, cpu_total = 0, [], 0, 0.0
            for process in tree:
                try:
                    info = process.memory_info()
                    rss = getattr(info, 'rss', None)
                    if rss is None:
                        continue
                    rss_total += rss
                    seen += 1
                    peak = getattr(info, 'peak_wset', None) or getattr(info, 'peak_rss', None)
                    if peak is not None:
                        peaks.append(peak)
                    try:
                        times = process.cpu_times()
                        cpu_total += times.user + times.system
                    except Exception:
                        pass
                except Exception:
                    pass
            if seen:
                self.samples.append((rss_total, sum(peaks) if peaks else None, seen, cpu_total))
        except Exception:
            pass

    def _run(self):
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
        self._sample()
        if self._thread is not None:
            self._thread.join(timeout=1)
        values = [s[0] for s in self.samples]
        peaks = [s[1] for s in self.samples if s[1] is not None]
        processes = [s[2] for s in self.samples]
        cpus = [s[3] for s in self.samples]
        duration = time.perf_counter() - self.started
        out = dict(method=('sum of psutil RSS over the spawned pid and its descendant process tree (venv launcher + real interpreter), sampled every 20 ms; '
                           'peak_wset_mb is the maximum summed peak_wset of those processes; rss_peak_mb is the maximum sampled sum'
                           if psutil is not None else 'unavailable: psutil not installed in the parent interpreter'),
                   samples=len(values), interval_ms=int(self.interval * 1000), scope='refresh/vector child process tree',
                   processes_max=max(processes) if processes else None,
                   cpu_note='cumulative user+system CPU of the sampled process tree at the last sample; CPU% = CPU seconds / wall seconds')
        if values:
            out.update(rss_mean_mb=mb(statistics.mean(values)),
                       rss_rms_mb=mb(math.sqrt(statistics.mean(v * v for v in values))),
                       rss_peak_mb=mb(max(values)),
                       peak_wset_mb=mb(max(peaks)) if peaks else None,
                       cpu_seconds=round(max(cpus), 3) if cpus else None,
                       cpu_pct_wall=round(max(cpus) / duration * 100, 1) if cpus and duration > 0 else None)
        return out


class RunLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open('a', encoding='utf-8', newline='\n')

    def write(self, text):
        self.stream.write(text if text.endswith('\n') else text + '\n')
        self.stream.flush()

    def close(self):
        self.stream.close()


def _decode(data):
    return (data or b'').decode('utf-8', 'replace').replace('\r\n', '\n')


def once_child(python, tree, env, args, log, label, timeout=900, sample=True):
    """One standalone memory.py request in a child process."""
    cmd = [python, '-B', '-X', 'utf8', str(Path(tree) / 'memory.py')]
    started_at = datetime.now().astimezone().isoformat(timespec='seconds')
    started = time.perf_counter()
    job = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=str(tree), creationflags=CREATE_NO_WINDOW)
    sampler = Sampler(job.pid).start() if sample else None
    timed_out = False
    try:
        raw_out, raw_err = job.communicate(json.dumps(args, ensure_ascii=False).encode('utf-8'), timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        job.kill()
        raw_out, raw_err = job.communicate()
    seconds = time.perf_counter() - started
    memory = sampler.stop() if sampler else None
    out, err = _decode(raw_out), _decode(raw_err)
    reply = None
    try:
        reply = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
    except Exception:
        reply = None
    ok = job.returncode == 0 and not timed_out and isinstance(reply, dict) and not reply.get('error')
    log.write('\n'.join([
        f"=== child {label} ===",
        f"started {started_at}  python {python}  tree {tree}",
        f"args {json.dumps(args, ensure_ascii=False)}",
        f"exit {job.returncode}  seconds {seconds:.3f}  timed_out {timed_out}  ok {ok}",
        '--- stdout ---', out, '--- stderr ---', err,
        '--- memory ---', json.dumps(memory, ensure_ascii=False), '']))
    return dict(ok=ok, exit_code=job.returncode, seconds=round(seconds, 3), reply=reply,
                stdout=out, stderr=err, memory=memory, timed_out=timed_out, args=args)


class Worker:
    """Persistent memory.py --search-worker for first-search polling and hot-query latency."""

    def __init__(self, python, tree, env, log=None, label='worker'):
        self.label = label
        self.log = log
        self.child = subprocess.Popen([python, '-B', '-X', 'utf8', str(Path(tree) / 'memory.py'), '--search-worker'],
                                      env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      cwd=str(tree), encoding='utf-8', creationflags=CREATE_NO_WINDOW)
        self.count = 0
        self.started = time.perf_counter()

    def send(self, **args):
        self.count += 1
        self.child.stdin.write(json.dumps(dict(id=self.count, args=args), ensure_ascii=False) + '\n')
        self.child.stdin.flush()
        return self.count

    def wait(self, wanted):
        answers = {}
        while len(answers) < len(wanted):
            line = self.child.stdout.readline()
            if not line:
                raise RuntimeError('search worker stopped before answering')
            packet = json.loads(line)
            if packet.get('id') in wanted and 'event' not in packet:
                if 'error' in packet:
                    raise RuntimeError(str(packet['error'])[:500])
                answers[packet['id']] = packet['result']
        return [answers[i] for i in wanted]

    def call(self, **args):
        return self.wait([self.send(**args)])[0]

    def memory(self):
        if psutil is None:
            return dict(method='unavailable: psutil not installed', rss_mb=None, peak_wset_mb=None)
        try:
            root = psutil.Process(self.child.pid)
            tree = [root] + root.children(recursive=True)
            rss_total, peaks, cpu_total = 0, [], 0.0
            for process in tree:
                try:
                    info = process.memory_info()
                    rss_total += info.rss
                    peak = getattr(info, 'peak_wset', None) or getattr(info, 'peak_rss', None)
                    if peak is not None:
                        peaks.append(peak)
                    try:
                        times = process.cpu_times()
                        cpu_total += times.user + times.system
                    except Exception:
                        pass
                except Exception:
                    pass
            return dict(method='sum of psutil rss and peak_wset over the worker process tree, sampled once after the hot loop',
                        rss_mb=mb(rss_total), peak_wset_mb=mb(sum(peaks)) if peaks else None,
                        cpu_seconds=round(cpu_total, 3), cpu_pct_lifetime=round(cpu_total / max(.001, time.perf_counter() - self.started) * 100, 1),
                        lifetime_s=round(time.perf_counter() - self.started, 3))
        except Exception as exc:
            return dict(method='psutil', error=f'{type(exc).__name__}: {exc}', rss_mb=None, peak_wset_mb=None)

    def close(self):
        try:
            self.child.stdin.close()
        except Exception:
            pass
        rc = None
        try:
            rc = self.child.wait(5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            rc = self.child.wait()
        err = ''
        try:
            err = _decode(self.child.stderr.read())
        except Exception:
            pass
        if self.log is not None:
            self.log.write(f"\n=== {self.label} ===\nrequests {self.count}  exit {rc}  stderr:\n{err}\n")


def read_db_stats(path):
    path = Path(path)
    out = dict(exists=path.is_file(), path=str(path))
    if not path.is_file():
        return out
    db = None
    try:
        db = sqlite3.connect(str(path), timeout=15)
        db.row_factory = sqlite3.Row
        def scalar(sql, default=None):
            try:
                row = db.execute(sql).fetchone()
                return row[0] if row else default
            except Exception:
                return default
        out.update(catalog_sources=scalar('SELECT count(*) FROM catalog_v5'),
                   messages=scalar("SELECT count(*) FROM messages WHERE role!='metadata'"),
                   sources=scalar('SELECT count(*) FROM sources'),
                   full_sources_rows=scalar('SELECT count(*) FROM full_sources'),
                   full_sources_complete=scalar('SELECT count(*) FROM full_sources i JOIN sources s ON i.path=s.path AND i.stamp=s.stamp'),
                   full_sources_incomplete=scalar('SELECT count(*) FROM full_sources i LEFT JOIN sources s ON i.path=s.path AND i.stamp=s.stamp WHERE s.path IS NULL'),
                   full_vectors=scalar('SELECT count(*) FROM full_vectors'),
                   full_passages=scalar('SELECT count(*) FROM full_passages'),
                   distinct_passage_vectors=scalar('SELECT count(DISTINCT vid) FROM full_passages'),
                   unlinked_passages=scalar('SELECT count(*) FROM full_passages p LEFT JOIN full_vectors v ON v.id=p.vid WHERE v.id IS NULL'),
                   vector_model=scalar("SELECT value FROM index_meta WHERE key='vector_model'"),
                   indexed_total=scalar('SELECT count(*) FROM full_sources WHERE stamp IS NOT NULL'))
    except Exception as exc:
        out['error'] = f'{type(exc).__name__}: {exc}'[:300]
    finally:
        if db is not None:
            db.close()
    for suffix, key in (('', 'db_bytes'), ('-wal', 'wal_bytes'), ('-shm', 'shm_bytes')):
        candidate = Path(str(path) + suffix)
        out[key] = candidate.stat().st_size if candidate.is_file() else 0
    out['store_bytes'] = sum(out.get(k, 0) for k in ('db_bytes', 'wal_bytes', 'shm_bytes'))
    if out.get('full_sources_complete') is not None:
        out['coverage_complete'] = bool(out.get('catalog_sources') and
                                        out.get('full_sources_complete') == out.get('catalog_sources') and
                                        (out.get('full_vectors') or 0) > 0 and
                                        out.get('distinct_passage_vectors') == out.get('full_vectors') and
                                        out.get('unlinked_passages') == 0)
    return out


def directory_bytes(path):
    path = Path(path)
    if not path.exists():
        return 0
    total = 0
    for item in path.rglob('*'):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def run_timing_round(python, tree, variant, dataset_name, sessions, round_no, model, logs_dir, tag, hot_repeats=5,
                     poll_interval=.02, measure_vocab=True, run_label=None, prefix='benchmark-r2'):
    """One independent cold start: fresh home, raw logs, scan -> vocab -> vector build, unchanged/incremental refresh, hot queries."""
    # dataset_name selects model vs keyword behaviour; run_label (e.g. keyword240 vs keyword100) keeps run ids and
    # log names unique across main and scale tiers.
    label = run_label or dataset_name
    run_id = f'{tag}-{label}-r{round_no}-{variant}'
    log_path = Path(logs_dir) / f'{prefix}-{run_id}.log'
    if log_path.exists():
        log_path.unlink()
    log = RunLog(log_path)
    tree = str(Path(tree).resolve())
    version = None
    try:
        version = json.loads(Path(tree, 'package.json').read_text(encoding='utf-8'))['version']
    except Exception:
        pass
    started_at = datetime.now().astimezone().isoformat(timespec='seconds')
    home = Path(tempfile.mkdtemp(prefix=f'asm r2 {run_id} ', dir=TMP_ROOT))
    row = dict(run_id=run_id, tag=tag, dataset=label, round=round_no, variant=variant, tree=tree, version=version,
               sessions=sessions, messages_per_session=24, model=bool(model), started=started_at,
               status='failed', errors=[], failures=[], phases={}, sample='')
    log.write('\n'.join([f"=== {run_id} ===", f"tree {tree} version {version} variant {variant} dataset {dataset_name}",
                         f"fresh isolated home {home}", f"python {python} model {model or '(none)'}"]))
    try:
        scripts = Path(tree) / 'scripts'
        if not (scripts / 'isolated.py').is_file():
            scripts = Path(__file__).resolve().parent.parent / 'scripts'
        sys.path.insert(0, str(scripts))
        from isolated import environment
        env = environment(home, model if dataset_name == 'model' else None)
        marker = r2_dataset.write_logs(home, sessions)
        row['marker'] = marker
        setup_started = time.perf_counter()
        reg = once_child(python, tree, env, dict(op='register_archive', name='合成导出', folder=str(home / '导出 目录')),
                         log, 'register_archive', sample=False)
        row['register'] = dict(ok=reg['ok'], seconds=reg['seconds'], reply=reg['reply'])
        row['phases']['setup_s'] = round(time.perf_counter() - setup_started, 3)
        if not reg['ok']:
            row['errors'].append(f"register_archive failed: {reg['reply'] or reg['stderr'][-300:]}")

        # Pre-warm the polling search worker so first_searchable measures refresh visibility, not worker startup.
        poll_started = time.perf_counter()
        poll = Worker(python, tree, env, log, 'poll-worker')
        try:
            poll.call(op='pair_search', query='预热', grouped=True)
            row['phases']['poll_worker_warm_s'] = round(time.perf_counter() - poll_started, 3)

            scan_started = time.perf_counter()
            job = subprocess.Popen([python, '-B', '-X', 'utf8', str(Path(tree) / 'memory.py')],
                                   env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   cwd=tree, creationflags=CREATE_NO_WINDOW)
            job.stdin.write(json.dumps(dict(op='manual_refresh')).encode('utf-8'))
            job.stdin.close()
            sampler = Sampler(job.pid).start()
            any_hit = newest = None
            poll_error = None
            while True:
                elapsed = time.perf_counter() - scan_started
                try:
                    found = poll.call(op='pair_search', query='请按批次整理', grouped=True)
                    if any_hit is None and found.get('total'):
                        any_hit = elapsed
                    marked = poll.call(op='pair_search', query=marker)
                    if newest is None and marked.get('total'):
                        newest = time.perf_counter() - scan_started
                        break
                except Exception as exc:
                    poll_error = f'{type(exc).__name__}: {exc}'[:300]
                    break
                if job.poll() is not None:
                    try:
                        marked = poll.call(op='pair_search', query=marker)
                        if marked.get('total'):
                            newest = time.perf_counter() - scan_started
                    except Exception as exc:
                        poll_error = poll_error or f'{type(exc).__name__}: {exc}'[:300]
                    break
                if elapsed > 600:
                    poll_error = 'first-search poll timed out after 600 s'
                    break
                time.sleep(poll_interval)
            try:
                raw_out, raw_err = job.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                job.kill()
                raw_out, raw_err = job.communicate()
                row['errors'].append('manual_refresh timed out')
            scan_s = time.perf_counter() - scan_started
            scan_memory = sampler.stop()
            scan_out, scan_err = _decode(raw_out), _decode(raw_err)
            try:
                scan_reply = json.loads(scan_out.strip().splitlines()[-1]) if scan_out.strip() else None
            except Exception:
                scan_reply = None
            log.write('\n'.join(['\n=== scan child (manual_refresh) ===', f"exit {job.returncode} seconds {scan_s:.3f}",
                                 '--- stdout ---', scan_out, '--- stderr ---', scan_err,
                                 '--- memory ---', json.dumps(scan_memory, ensure_ascii=False), '']))
            row['scan'] = dict(exit_code=job.returncode, seconds=round(scan_s, 3), result=scan_reply,
                               stderr=scan_err[-1000:], memory=scan_memory)
            row['phases']['scan_s'] = round(scan_s, 3)
            row['first_searchable_s'] = round(any_hit, 3) if any_hit is not None else None
            row['newest_searchable_s'] = round(newest, 3) if newest is not None else None
            row['first_searchable_ok'] = any_hit is not None
            row['newest_searchable_ok'] = newest is not None
            if poll_error:
                row['errors'].append(f'first-search poll: {poll_error}')
            if job.returncode != 0 or (isinstance(scan_reply, dict) and scan_reply.get('error')):
                row['errors'].append(f"scan failed: exit {job.returncode} reply {scan_reply or scan_err[-300:]}")
        finally:
            try:
                poll.close()
            except Exception:
                pass

        db_path = home / 'store/history-v1.sqlite'
        row['after_scan'] = read_db_stats(db_path)
        build_started = scan_started
        vocab_seconds = None
        # On trees with personal vocabulary, time a full vocab rebuild as its own phase.  Normal refresh also
        # syncs incrementally inside scan_s; the phase below is the explicit build cost, reported separately.
        if measure_vocab and (Path(tree) / 'personal_vocab.py').is_file():
            vocab = once_child(python, tree, env, dict(op='vocab_rebuild'), log, 'vocab_rebuild')
            vocab_seconds = vocab['seconds']
            row['vocab_build'] = dict(exit_code=vocab['exit_code'], seconds=vocab['seconds'], result=vocab['reply'],
                                      stderr=vocab['stderr'][-1000:], memory=vocab['memory'])
            row['phases']['vocab_build_s'] = round(vocab_seconds, 3)
            if not vocab['ok']:
                row['errors'].append(f"vocab_rebuild failed: {vocab['reply'] or vocab['stderr'][-300:]}")
        else:
            row['phases']['vocab_build_s'] = None
        vector_seconds = 0.0
        if dataset_name == 'model':
            vector = once_child(python, tree, env, dict(op='minilm_index'), log, 'vector_index')
            vector_seconds = vector['seconds']
            row['vector'] = dict(exit_code=vector['exit_code'], seconds=vector['seconds'], result=vector['reply'],
                                 stderr=vector['stderr'][-1000:], memory=vector['memory'])
            row['phases']['vector_index_s'] = round(vector_seconds, 3)
            if not vector['ok']:
                row['errors'].append(f"vector_index failed: {vector['reply'] or vector['stderr'][-300:]}")
            build_finished = time.perf_counter()
            row['after_build'] = read_db_stats(db_path)
            row['vector']['encoded_by_index'] = ((vector['reply'] or {}).get('encoded')
                                                  if isinstance(vector['reply'], dict) else None)
            row['vector']['encoded_total'] = ((row['after_build'].get('full_vectors') or 0) -
                                              (row['after_scan'].get('full_vectors') or 0))
            row['vector_encoded_total'] = row['vector']['encoded_total']
            unchanged_vector = once_child(python, tree, env, dict(op='minilm_index'), log, 'unchanged_vector_index')
            row['unchanged_vector'] = dict(exit_code=unchanged_vector['exit_code'], seconds=unchanged_vector['seconds'],
                                           result=unchanged_vector['reply'], memory=unchanged_vector['memory'])
            row['phases']['unchanged_index_s'] = unchanged_vector['seconds']
            row['unchanged_encoded'] = (unchanged_vector['reply'] or {}).get('encoded') if isinstance(unchanged_vector['reply'], dict) else None
            after_unchanged_vector = read_db_stats(db_path)
            row['unchanged_vector_encoded_total'] = ((after_unchanged_vector.get('full_vectors') or 0) -
                                                     (row['after_build'].get('full_vectors') or 0))
            if not unchanged_vector['ok']:
                row['errors'].append(f"unchanged vector_index failed: {unchanged_vector['reply'] or unchanged_vector['stderr'][-300:]}")
            unchanged_scan = once_child(python, tree, env, dict(op='manual_refresh'), log, 'unchanged_refresh')
            row['unchanged_scan'] = dict(exit_code=unchanged_scan['exit_code'], seconds=unchanged_scan['seconds'],
                                         result=unchanged_scan['reply'], memory=unchanged_scan['memory'])
            row['phases']['unchanged_scan_s'] = unchanged_scan['seconds']
            if not unchanged_scan['ok']:
                row['errors'].append(f"unchanged refresh failed: {unchanged_scan['reply'] or unchanged_scan['stderr'][-300:]}")
        else:
            build_finished = time.perf_counter()
            row['after_build'] = read_db_stats(db_path)
            unchanged_scan = once_child(python, tree, env, dict(op='manual_refresh'), log, 'unchanged_refresh')
            row['unchanged_scan'] = dict(exit_code=unchanged_scan['exit_code'], seconds=unchanged_scan['seconds'],
                                         result=unchanged_scan['reply'], memory=unchanged_scan['memory'])
            row['phases']['unchanged_scan_s'] = unchanged_scan['seconds']
            row['unchanged_encoded'] = None
            if not unchanged_scan['ok']:
                row['errors'].append(f"unchanged refresh failed: {unchanged_scan['reply'] or unchanged_scan['stderr'][-300:]}")
        row['phases']['full_build_s'] = round(build_finished - build_started, 3)
        row['phases']['full_pipeline_s'] = row['phases']['full_build_s']

        # Incremental update: add exactly one new archive chat, refresh, confirm it is searchable, and for
        # the model tier encode only the new passages.  Unchanged runs before this saw zero new encoding.
        incremental_marker = f'增量标记{run_id.replace("-", "")}'
        before_incremental = read_db_stats(db_path)
        incremental_file = r2_dataset.write_incremental_marker(home, incremental_marker)
        incremental_scan = once_child(python, tree, env, dict(op='manual_refresh'), log, 'incremental_refresh')
        after_incremental_scan = read_db_stats(db_path)
        after_incremental = after_incremental_scan
        incremental = dict(marker=incremental_marker, file=str(incremental_file),
                           scan_s=incremental_scan['seconds'], scan_ok=incremental_scan['ok'],
                           scan_exit_code=incremental_scan['exit_code'],
                           before_sources=before_incremental.get('catalog_sources'),
                           after_sources=after_incremental_scan.get('catalog_sources'),
                           new_sources=((after_incremental_scan.get('catalog_sources') or 0) -
                                        (before_incremental.get('catalog_sources') or 0)),
                           vectors_before=before_incremental.get('full_vectors'),
                           vectors_after_scan=after_incremental_scan.get('full_vectors'),
                           vector_s=None, encoded=None, encoded_by_index=None, encoded_total=None,
                           searchable=None, coverage_complete=None)
        row['phases']['incremental_scan_s'] = incremental_scan['seconds']
        row['incremental_scan'] = dict(exit_code=incremental_scan['exit_code'], seconds=incremental_scan['seconds'],
                                       result=incremental_scan['reply'], memory=incremental_scan['memory'])
        if not incremental_scan['ok']:
            row['errors'].append(f"incremental refresh failed: {incremental_scan['reply'] or incremental_scan['stderr'][-300:]}")
        marker_worker = Worker(python, tree, env, log, 'incremental-search-worker')
        try:
            hit = marker_worker.call(op='pair_search', query=incremental_marker)
            incremental['searchable'] = bool(hit.get('total'))
        except Exception as exc:
            row['errors'].append(f'incremental search failed: {type(exc).__name__}: {exc}'[:300])
        finally:
            marker_worker.close()
        if dataset_name == 'model':
            incremental_vector = once_child(python, tree, env, dict(op='minilm_index'), log, 'incremental_vector_index')
            incremental['vector_s'] = incremental_vector['seconds']
            incremental['encoded'] = (incremental_vector['reply'] or {}).get('encoded') if isinstance(incremental_vector['reply'], dict) else None
            incremental['encoded_by_index'] = incremental['encoded']
            incremental['vector_ok'] = incremental_vector['ok']
            row['phases']['incremental_vector_s'] = incremental_vector['seconds']
            row['incremental_vector'] = dict(exit_code=incremental_vector['exit_code'], seconds=incremental_vector['seconds'],
                                             result=incremental_vector['reply'], memory=incremental_vector['memory'])
            if not incremental_vector['ok']:
                row['errors'].append(f"incremental vector_index failed: {incremental_vector['reply'] or incremental_vector['stderr'][-300:]}")
            after_incremental = read_db_stats(db_path)
            incremental['coverage_complete'] = after_incremental.get('coverage_complete')
            # Total new vectors in the index during the incremental step; keeps the check meaningful if a newer
            # tree encodes automatically during refresh and the explicit minilm_index call then encodes 0.
            incremental['encoded_total'] = ((after_incremental.get('full_vectors') or 0) -
                                            (before_incremental.get('full_vectors') or 0))
            incremental['encoded_by_scan'] = ((after_incremental_scan.get('full_vectors') or 0) -
                                              (before_incremental.get('full_vectors') or 0))
            row['incremental_vectors_after'] = after_incremental.get('full_vectors')
        else:
            row['phases']['incremental_vector_s'] = None
        row['incremental'] = incremental
        row['coverage'] = after_incremental
        row['index'] = {k: after_incremental.get(k) for k in ('db_bytes', 'wal_bytes', 'shm_bytes', 'store_bytes')}
        reports = once_child(python, tree, env, dict(op='reports'), log, 'reports')
        row['official'] = dict(ok=reports['ok'], result=reports['reply'], seconds=reports['seconds'])

        # Cold first query in a fresh worker, then hot P50/P95 on a persistent worker.
        cold_worker = Worker(python, tree, env, log, 'cold-query-worker')
        try:
            cold_started = time.perf_counter()
            cold_worker.call(op='pair_search', query='峰位 校准')
            row['cold_first_query_s'] = round(time.perf_counter() - cold_started, 3)
        finally:
            cold_worker.close()

        hot_worker = Worker(python, tree, env, log, 'hot-query-worker')
        samples = []
        try:
            hot_worker.call(op='pair_search', query='预热', grouped=True)
            for _ in range(hot_repeats):
                for number, query in enumerate(r2_dataset.HOT_QUERIES):
                    args = dict(op='pair_search', query=query, grouped=True)
                    if variant == 'C':
                        args['scope'] = {'cwd': [r2_dataset.HOT_SCOPES[number]]}
                    clock = time.perf_counter()
                    hot_worker.call(**args)
                    samples.append((time.perf_counter() - clock) * 1000)
            worker_memory = hot_worker.memory()
        finally:
            hot_worker.close()
        row['hot_query'] = dict(n=len(samples), p50=round(percentile(samples, .5), 2), p95=round(percentile(samples, .95), 2),
                                min=round(min(samples), 2), max=round(max(samples), 2),
                                mean=round(statistics.mean(samples), 2),
                                samples_ms=[round(s, 2) for s in samples],
                                scope='cwd per query' if variant == 'C' else 'none')
        row['memory'] = dict(method=('child processes: psutil RSS sampled every 20 ms, RMS and peak; query worker: rss/peak_wset sampled after the hot loop'
                                     if psutil is not None else 'psutil unavailable'),
                             scan=row['scan']['memory'], vector=(row.get('vector') or {}).get('memory'),
                             vocab=(row.get('vocab_build') or {}).get('memory'),
                             query_worker=worker_memory)
        store_bytes = directory_bytes(home / 'store')
        home_bytes = directory_bytes(home)
        row['disk'] = dict(home_bytes=home_bytes, store_bytes=store_bytes, raw_bytes=max(0, home_bytes - store_bytes))
        row['status'] = 'ok' if not row['errors'] else 'failed'
        row['failures'] = list(row['errors'])
    except Exception as exc:
        row['errors'].append(f'{type(exc).__name__}: {exc}')
        row['failures'] = list(row['errors'])
        row['status'] = 'failed'
        log.write(f'\n!!! run failed: {type(exc).__name__}: {exc}\n{traceback.format_exc()}\n')
    finally:
        if 'disk' not in row and home.exists():
            try:
                store_bytes = directory_bytes(home / 'store')
                home_bytes = directory_bytes(home)
                row['disk'] = dict(home_bytes=home_bytes, store_bytes=store_bytes, raw_bytes=max(0, home_bytes - store_bytes))
            except Exception:
                pass
        log.write(f"\n=== run end {run_id} status {row['status']} errors {len(row['errors'])} ===\n")
        log.close()
        shutil.rmtree(home, ignore_errors=True)
    row['log'] = str(log_path)
    return row


def summarize_timing(runs, dataset_name):
    """Median/min/max over independent rounds per variant; raw rounds remain in the run files."""
    def numbers(values):
        clean = [v for v in values if isinstance(v, (int, float))]
        if not clean:
            return None
        return dict(n=len(clean), median=round(statistics.median(clean), 3), min=round(min(clean), 3),
                    max=round(max(clean), 3), values=clean)

    out = dict(dataset=dataset_name, runs=len(runs), variants={})
    for variant in ('A', 'B', 'C'):
        rows = [r for r in runs if r['variant'] == variant]
        if not rows:
            continue
        item = dict(runs=len(rows), status='ok' if all(r['status'] == 'ok' for r in rows) else 'failed',
                    rounds=[r['round'] for r in rows])
        for key in ('first_searchable_s', 'newest_searchable_s', 'cold_first_query_s'):
            item[key] = numbers([r.get(key) for r in rows])
        for phase in ('scan_s', 'vocab_build_s', 'vector_index_s', 'full_build_s', 'full_pipeline_s',
                      'unchanged_scan_s', 'unchanged_index_s', 'incremental_scan_s', 'incremental_vector_s', 'setup_s'):
            item[phase] = numbers([(r.get('phases') or {}).get(phase) for r in rows])
        item['hot_query_p50_ms'] = numbers([(r.get('hot_query') or {}).get('p50') for r in rows])
        item['hot_query_p95_ms'] = numbers([(r.get('hot_query') or {}).get('p95') for r in rows])
        item['hot_query_n'] = [((r.get('hot_query') or {}).get('n')) for r in rows]
        item['unchanged_encoded'] = [r.get('unchanged_encoded') for r in rows]
        item['unchanged_encoded_all_zero'] = (all(r.get('unchanged_encoded') == 0 for r in rows)
                                              if dataset_name.startswith('model') else None)
        item['unchanged_encoded_total'] = [r.get('unchanged_vector_encoded_total') for r in rows]
        item['unchanged_encoded_total_all_zero'] = (all(r.get('unchanged_vector_encoded_total') == 0 for r in rows)
                                                    if dataset_name.startswith('model') else None)
        item['vector_encoded_total'] = [r.get('vector_encoded_total') for r in rows]
        item['incremental_encoded'] = [(r.get('incremental') or {}).get('encoded') for r in rows]
        item['incremental_encoded_total'] = [(r.get('incremental') or {}).get('encoded_total') for r in rows]
        item['incremental_encoded_by_index'] = [(r.get('incremental') or {}).get('encoded_by_index') for r in rows]
        item['incremental_new_sources'] = [(r.get('incremental') or {}).get('new_sources') for r in rows]
        item['incremental_searchable_all'] = all((r.get('incremental') or {}).get('searchable') for r in rows)
        item['incremental_coverage_complete_all'] = (all((r.get('incremental') or {}).get('coverage_complete') for r in rows)
                                                     if dataset_name.startswith('model') else None)
        item['scan_rss_peak_mb'] = numbers([((r.get('memory') or {}).get('scan') or {}).get('rss_peak_mb') for r in rows])
        item['scan_rss_rms_mb'] = numbers([((r.get('memory') or {}).get('scan') or {}).get('rss_rms_mb') for r in rows])
        item['vector_rss_peak_mb'] = numbers([(((r.get('memory') or {}).get('vector') or {}).get('rss_peak_mb')) for r in rows])
        item['vector_rss_rms_mb'] = numbers([(((r.get('memory') or {}).get('vector') or {}).get('rss_rms_mb')) for r in rows])
        item['vocab_rss_peak_mb'] = numbers([(((r.get('memory') or {}).get('vocab') or {}).get('rss_peak_mb')) for r in rows])
        item['scan_cpu_s'] = numbers([((r.get('memory') or {}).get('scan') or {}).get('cpu_seconds') for r in rows])
        item['scan_cpu_pct_wall'] = numbers([((r.get('memory') or {}).get('scan') or {}).get('cpu_pct_wall') for r in rows])
        item['vector_cpu_s'] = numbers([((r.get('memory') or {}).get('vector') or {}).get('cpu_seconds') for r in rows])
        item['vector_cpu_pct_wall'] = numbers([((r.get('memory') or {}).get('vector') or {}).get('cpu_pct_wall') for r in rows])
        item['vocab_cpu_s'] = numbers([((r.get('memory') or {}).get('vocab') or {}).get('cpu_seconds') for r in rows])
        item['query_worker_rss_mb'] = numbers([((r.get('memory') or {}).get('query_worker') or {}).get('rss_mb') for r in rows])
        item['query_worker_peak_mb'] = numbers([((r.get('memory') or {}).get('query_worker') or {}).get('peak_wset_mb') for r in rows])
        item['query_worker_cpu_pct'] = numbers([((r.get('memory') or {}).get('query_worker') or {}).get('cpu_pct_lifetime') for r in rows])
        item['index_bytes'] = numbers([((r.get('index') or {}).get('store_bytes')) for r in rows])
        item['disk_home_bytes'] = numbers([((r.get('disk') or {}).get('home_bytes')) for r in rows])
        item['disk_store_bytes'] = numbers([((r.get('disk') or {}).get('store_bytes')) for r in rows])
        item['disk_raw_bytes'] = numbers([((r.get('disk') or {}).get('raw_bytes')) for r in rows])
        item['coverage_complete_all'] = all(bool((r.get('coverage') or {}).get('coverage_complete')) for r in rows) if dataset_name.startswith('model') else None
        item['failures'] = [dict(round=r['round'], errors=r['errors']) for r in rows if r['errors']]
        out['variants'][variant] = item
    return out
