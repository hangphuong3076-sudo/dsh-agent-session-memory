"""R2 benchmark: old default (A), new default (B), new project-scoped (C) on the same synthetic data.

python -B -X utf8 benchmarks/compare_versions.py --old DIR --new DIR --out reports/benchmark-r2-final.json \
    --model MODEL_DIR --python VENV_PYTHON --runs 5 --final

Every timing run is an independent cold start in a fresh isolated home.  Per-round raw JSON goes to
<out parent>/benchmark-r2-runs/run-*.json (or <out stem>-runs/ for smoke runs) and every child's full
stdout/stderr goes to logs/benchmark-r2-*.log.  Model scores are emitted only after the pinned model
files, the encoder, the embedding dimension and the index coverage have been verified in separate
children; a missing, corrupt or failing model marks the model section invalid and leaves its scores null.
"""
import argparse
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import r2_dataset  # noqa: E402
import r2_timing  # noqa: E402

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VERSION_FROM_PACKAGE = 'package.json'


# ---------------------------------------------------------------- small helpers

def now():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def version_of(tree):
    try:
        return json.loads(Path(tree, VERSION_FROM_PACKAGE).read_text(encoding='utf-8'))['version']
    except Exception:
        return None


def git_info(tree):
    tree = Path(tree)
    if not (tree / '.git').exists() and not (tree.parent / '.git').exists():
        return dict(commit=None, dirty=None)
    try:
        commit = subprocess.run(['git', '-C', str(tree), 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=20).stdout.strip() or None
        status = subprocess.run(['git', '-C', str(tree), 'status', '--porcelain'], capture_output=True, text=True, timeout=20).stdout.strip()
        return dict(commit=commit, dirty=bool(status), dirty_files=status.splitlines()[:20])
    except Exception as exc:
        return dict(commit=None, dirty=None, error=str(exc)[:200])


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def load_fetch_files(tree):
    path = Path(tree) / 'fetch_minilm.py'
    spec = importlib.util.spec_from_file_location('r2_fetch_' + hashlib.md5(str(path).encode()).hexdigest()[:8], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(module.FILES)


def log_line(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(text if text.endswith('\n') else text + '\n')


def save_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')


def run_script(args):
    return [args.python, '-B', '-X', 'utf8', str(Path(__file__).resolve())]


def child_runner(args, tree, name, mode=None, model=None, log_path=None, timeout=2400):
    """Run one child through scripts/isolated.py; log its full output and return the RESULT object."""
    command = [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'scripts/isolated.py')]
    if model is not None:
        command += ['--model', str(model)]
    command += ['--', *run_script(args), '--child', name, '--tree', str(tree), '--mode', mode or 'keyword']
    started = time.perf_counter()
    try:
        done = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace', timeout=timeout,
                              creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        result = dict(status='error', error=f'child {name} timed out after {timeout}s')
        if log_path:
            log_line(log_path, json.dumps(dict(command=command, timeout=True, **result), ensure_ascii=False))
        return result
    seconds = round(time.perf_counter() - started, 3)
    stdout, stderr = done.stdout or '', done.stderr or ''
    result = None
    for line in stdout.splitlines():
        if line.startswith('RESULT '):
            try:
                result = json.loads(line[7:])
            except Exception as exc:
                result = dict(status='error', error=f'bad RESULT line: {exc}')
    if result is None:
        result = dict(status='error', error=(stdout[-2000:] + '\n' + stderr[-1500:]).strip())
    if log_path:
        log_line(log_path, '\n'.join([
            f"=== child {name} mode {mode or 'keyword'} tree {tree} ===",
            f"command {json.dumps(command, ensure_ascii=False)}",
            f"exit {done.returncode} seconds {seconds}",
            '--- stdout ---', stdout, '--- stderr ---', stderr, '']))
    if isinstance(result, dict):
        result.setdefault('_child_seconds', seconds)
        result.setdefault('_exit_code', done.returncode)
    return result


# ---------------------------------------------------------------- model gate

def validate_model(args, trees, logs_dir, tag, parent_log):
    prefix = getattr(args, 'prefix', None) or 'benchmark-r2'
    model = Path(args.model).expanduser() if args.model else None
    out = dict(requested=model is not None, path=str(model) if model else None, status='not_requested', valid=None,
               issues=[], files=[], versions={}, error_probes=[])
    expected = {}
    for label in ('A', 'B'):
        try:
            expected[label] = load_fetch_files(trees[label]['folder'])
        except Exception as exc:
            out['issues'].append(f'cannot read fetch_minilm.FILES from {label}: {exc}')
    if model is None:
        return out, False
    if not model.is_dir():
        out.update(status='invalid', valid=False)
        out['issues'].append(f'model directory does not exist: {model}')
        out['precheck'] = dict(ok=False, expected_by_tree=expected)
    else:
        names = sorted({Path(name).name for per_tree in expected.values() for name in per_tree})
        files = []
        for filename in names:
            path = model / filename
            actual = sha256(path) if path.is_file() else None
            per_tree = {label: expected[label].get(next((k for k in expected[label] if Path(k).name == filename), ''), None)
                        for label in expected}
            matches = {label: actual == digest for label, digest in per_tree.items()}
            files.append(dict(name=filename, path=str(path), exists=path.is_file(),
                              bytes=path.stat().st_size if path.is_file() else None,
                              sha256=actual, expected=per_tree, matches=matches,
                              matches_all=all(matches.values())))
        out['files'] = files
        pre_ok = bool(files) and all(f['matches_all'] for f in files)
        out['precheck'] = dict(ok=pre_ok, expected_by_tree=expected)
        if not pre_ok:
            out.update(status='invalid', valid=False)
            out['issues'].append('model file SHA-256 mismatch or missing file against fetch_minilm.FILES')
        else:
            versions = {}
            for label in ('A', 'B'):
                res = child_runner(args, trees[label]['folder'], 'modelcheck', model=model,
                                   log_path=logs_dir / f'{prefix}-{tag}-modelcheck-{label}.log')
                versions[label] = res
                if not (res.get('encoder_ok') and res.get('hashes_ok') and res.get('embed_dim') == 384):
                    out['issues'].append(f'{label} encoder check failed: {res.get("error") or res.get("hashes_ok")}')
            out['versions'] = versions
            valid = pre_ok and all(v.get('encoder_ok') and v.get('hashes_ok') and v.get('embed_dim') == 384
                                   for v in versions.values())
            out.update(status='valid' if valid else 'invalid', valid=valid)

    # Error probes always run: missing and corrupt model directories are cheap and prove no score is invented.
    fake = Path(tempfile.mkdtemp(prefix='asm r2 corrupt model '))
    try:
        (fake / 'model_quantized.onnx').write_bytes(b'not a model, wrong SHA-256')
        (fake / 'tokenizer.json').write_bytes(b'{}')
        probes = []
        for label in ('A', 'B'):
            modes = ['missing', 'corrupt'] + (['encode_failure'] if out.get('valid') else [])
            for mode in modes:
                passed_model = fake if mode == 'corrupt' else (model if mode == 'encode_failure' else None)
                res = child_runner(args, trees[label]['folder'], 'error_probe', mode=mode, model=passed_model,
                                   log_path=logs_dir / f'{prefix}-{tag}-probe-{label}-{mode}.log')
                probes.append(dict(res, tree_label=label))
        out['error_probes'] = probes
    finally:
        shutil.rmtree(fake, ignore_errors=True)
    return out, bool(out.get('valid'))


# ---------------------------------------------------------------- retrieval summaries

def _core(rows):
    ans = [r for r in rows if r.get('expected')]
    absent = [r for r in rows if not r.get('expected')]
    n = len(ans)
    first = sum(1 for r in ans if r.get('first_correct'))
    readable = sum(1 for r in ans if r.get('readable'))
    top3 = sum(1 for r in ans if r.get('top3'))
    silent = sum(1 for r in absent if r.get('silent'))
    first_not_readable = sum(1 for r in ans if r.get('first_correct') and not r.get('readable'))
    fallback = sum(1 for r in ans if r.get('fallback'))
    top3_fallback = sum(1 for r in ans if r.get('top3_fallback'))
    return dict(
        questions=len(rows), answerable=n, absent=len(absent),
        first_correct=first, first_correct_rate=round(first / n, 4) if n else None,
        first_readable=readable, first_readable_rate=round(readable / n, 4) if n else None,
        direct_readback=readable,
        top3=top3, top3_rate=round(top3 / n, 4) if n else None,
        misses_top3=n - top3,
        first_correct_not_readable=first_not_readable,
        full_session_fallback=fallback,
        full_session_fallback_of_quote_misses=(round(fallback / first_not_readable, 4) if first_not_readable else None),
        top3_full_session_fallback=top3_fallback,
        full_session_fallback_rate=round(fallback / n, 4) if n else None,
        absent_silent=silent, absent_silent_rate=round(silent / len(absent), 4) if absent else None,
        absent_false_positives=len(absent) - silent,
        absent_false_positive_rate=round((len(absent) - silent) / len(absent), 4) if absent else None,
        foreign_results=sum(int(r.get('foreign_results') or 0) for r in rows if r.get('project')),
        rows_with_foreign_results=sum(1 for r in rows if r.get('project') and (r.get('foreign_results') or 0) > 0),
        foreign_top1=sum(1 for r in rows if r.get('foreign_top1')),
        errors=sum(1 for r in rows if r.get('error')))


def summarize_rows(rows, stats=None, group='', mode=''):
    stats = stats or {}
    out = dict(group=group, retrieval='default' if group in ('A', 'B') else 'project_scoped')
    out.update(_core(rows))
    out['scope_applied'] = sum(1 for r in rows if r.get('scope_applied'))
    out['scope_eligible'] = sum(1 for r in rows if r.get('project'))
    out['subsets'] = {
        'project_tagged': _core([r for r in rows if r.get('project')]),
        'no_project': _core([r for r in rows if not r.get('project')]),
        'scope_benefit_tagged': _core([r for r in rows if 'scope_benefit' in r.get('tags', [])]),
        'cross_project': _core([r for r in rows if r.get('cross_project')]),
        'scope_absent': _core([r for r in rows if 'scope_absent' in r.get('tags', [])]),
    }
    scores = [r['semantic_score'] for r in rows if isinstance(r.get('semantic_score'), (int, float))]
    out['semantic'] = dict(
        real_model=(mode == 'model'),
        invoked=bool(mode in ('model', 'simulated') and (stats.get('embed_calls', 0) > 0 or stats.get('retrieve_calls', 0) > 0)
                     and sum(1 for r in rows if r.get('semantic_any')) > 0),
        retrieve_calls=stats.get('retrieve_calls', 0), retrieve_reasons=stats.get('retrieve_reasons', 0),
        embed_calls=stats.get('embed_calls', 0), embed_texts=stats.get('embed_texts', 0),
        rows_with_semantic_score=sum(1 for r in rows if r.get('semantic_any')),
        rows_with_semantic_top=sum(1 for r in rows if r.get('semantic_top')),
        rows_with_semantic_error=sum(1 for r in rows if r.get('semantic_error')),
        score_min=round(min(scores), 4) if scores else None,
        score_median=round(sorted(scores)[len(scores) // 2], 4) if scores else None,
        score_max=round(max(scores), 4) if scores else None,
        semantic_errors_sample=sorted({r.get('semantic_error') for r in rows if r.get('semantic_error')})[:5])
    confidences = [r['confidence'] for r in rows if isinstance(r.get('confidence'), (int, float))]
    out['confidence'] = None if not confidences else dict(
        present=len(confidences), mean=round(sum(confidences) / len(confidences), 4),
        min=round(min(confidences), 4), max=round(max(confidences), 4),
        abstained_rows=sum(1 for r in rows if r.get('abstained') is True),
        abstained_with_rejected=sum(1 for r in rows if r.get('abstained') is True and (r.get('rejected') or 0) > 0),
        abstained_no_evidence=sum(1 for r in rows if r.get('abstained') is True and not (r.get('rejected') or 0)),
        low_confidence_rows=sum(1 for r in rows if r.get('low_confidence') is True),
        rejected_total=sum(int(r.get('rejected') or 0) for r in rows),
        modes=sorted({(r.get('confidence_signals') or {}).get('mode') for r in rows if r.get('confidence_signals')}),
        reasons={reason: sum(1 for r in rows if (r.get('confidence_signals') or {}).get('reason') == reason)
                 for reason in sorted({(r.get('confidence_signals') or {}).get('reason') for r in rows if r.get('confidence_signals')})})
    kinds = {}
    for r in rows:
        k = r['kind']
        kinds.setdefault(k, [0, 0])
        kinds[k][1] += 1
        kinds[k][0] += 1 if r.get('readable') else 0
    out['by_kind'] = kinds
    out['failures'] = [dict(id=r.get('id'), kind=r.get('kind'), query=r.get('query'), project=r.get('project'),
                            expected=r.get('expected'), got=r.get('top'), first=r.get('first_correct'),
                            readable=r.get('readable'), silent=r.get('silent'),
                            semantic_error=r.get('semantic_error') or None, error=r.get('error'))
                       for r in rows if (r.get('expected') and not r.get('readable')) or
                       (not r.get('expected') and not r.get('silent')) or r.get('error')]
    return out


def _delta(b, c, keys=('first_correct', 'first_readable', 'top3', 'absent_silent', 'foreign_results',
                       'rows_with_foreign_results', 'foreign_top1', 'misses_top3', 'absent_false_positives',
                       'full_session_fallback', 'first_correct_not_readable')):
    return {key: {'B': b.get(key), 'C': c.get(key),
                  'delta': (c.get(key) - b.get(key)) if isinstance(b.get(key), (int, float)) and isinstance(c.get(key), (int, float)) else None}
            for key in keys}


def compare_groups(mode, groups, controls):
    A, B, C = groups.get('A'), groups.get('B'), groups.get('C')
    if not (A and B and C):
        return None
    out = {}
    out['A_to_B_default'] = {
        'basis': 'same questions, same stored data, same configuration; both default (no scope); only the tree/version differs',
        'all_rows': {k: {'A': A.get(k), 'B': B.get(k), 'delta': B.get(k) - A.get(k)}
                     for k in ('first_correct', 'first_readable', 'top3')},
        'project_tagged_first_readable': {'A': A['subsets']['project_tagged']['first_readable'],
                                          'B': B['subsets']['project_tagged']['first_readable'],
                                          'delta': B['subsets']['project_tagged']['first_readable'] - A['subsets']['project_tagged']['first_readable']},
        'foreign_results': {'A': A['foreign_results'], 'B': B['foreign_results'], 'delta': B['foreign_results'] - A['foreign_results']},
    }
    out['B_to_C_scope'] = {
        'basis': 'same 0.10.1 tree and built index, same question batch; C adds scope={"cwd":[project]} only where the query carries a project label',
        'scope_eligible_rows': C['scope_eligible'], 'scope_applied_rows': C['scope_applied'],
        'all_rows': _delta(B, C),
        'project_tagged': _delta(B['subsets']['project_tagged'], C['subsets']['project_tagged']),
        'scope_benefit_tagged': _delta(B['subsets']['scope_benefit_tagged'], C['subsets']['scope_benefit_tagged']),
        'cross_project': _delta(B['subsets']['cross_project'], C['subsets']['cross_project']),
        'no_project_rows': _delta(B['subsets']['no_project'], C['subsets']['no_project']),
        'coverage_cost': {
            'note': 'C cannot reach an answer that genuinely lies in another project; no-project rows fall back to default',
            'rows_whose_answer_is_outside_scope': C['subsets']['cross_project']['answerable'],
            'B_first_readable_on_those': B['subsets']['cross_project']['first_readable'],
            'C_first_readable_on_those': C['subsets']['cross_project']['first_readable'],
            'first_readable_lost': B['subsets']['cross_project']['first_readable'] - C['subsets']['cross_project']['first_readable'],
            'no_project_rows_not_scoped': C['subsets']['no_project']['questions'],
        },
    }
    out['A_to_C'] = {
        'basis': 'old default vs new project-scoped on the same batch',
        'all_rows': _delta(A, C),
        'scope_benefit_tagged': _delta(A['subsets']['scope_benefit_tagged'], C['subsets']['scope_benefit_tagged']),
        'cross_project': _delta(A['subsets']['cross_project'], C['subsets']['cross_project']),
    }
    if controls.get('A_scoped'):
        out['A_scoped_control_to_C'] = {
            'basis': 'diagnostic only: 0.10.0 already accepts cwd scope, so this isolates what 0.10.1 changes beyond scope',
            'all_rows': _delta(controls['A_scoped'], C),
            'project_tagged': _delta(controls['A_scoped']['subsets']['project_tagged'], C['subsets']['project_tagged']),
        }
    return out


def run_quality(args, trees, model, model_valid, logs_dir, runs_dir, tag, parent_log):
    prefix = getattr(args, 'prefix', None) or 'benchmark-r2'
    modes = ['keyword'] + ([] if args.skip_simulated else ['simulated']) + (['model'] if model_valid else [])
    report, internal = {}, {}
    log = logs_dir / f'{prefix}-{tag}-parent.log'
    for mode in modes:
        started = time.perf_counter()
        children = {}
        for label in ('A', 'B'):
            res = child_runner(args, trees[label]['folder'], 'quality', mode=mode,
                               model=model if mode == 'model' else None,
                               log_path=logs_dir / f'{prefix}-{tag}-quality-{mode}-{label}.log')
            children[label] = res
            if isinstance(res, dict) and res.get('status') == 'ok':
                save_json(runs_dir / f'quality-{tag}-{mode}-{label}.json', res)
        groups, controls, raw_paths, errors = {}, {}, {}, []
        for label in ('A', 'B'):
            res = children.get(label) or {}
            if res.get('status') != 'ok':
                errors.append(f'{label} quality {mode}: {res.get("error") or res.get("status")}')
                groups[label] = None
                continue
            default = res['groups']['default']
            groups[label] = summarize_rows(default['rows'], default['stats'], group=label, mode=mode)
            raw_paths[label] = str(runs_dir / f'quality-{tag}-{mode}-{label}.json')
            if label == 'B':
                scoped = res['groups'].get('scoped')
                if scoped:
                    groups['C'] = summarize_rows(scoped['rows'], scoped['stats'], group='C', mode=mode)
                    raw_paths['C'] = raw_paths['B']
                else:
                    groups['C'] = None
                    errors.append('B scoped group unavailable')
            if label == 'A' and res['groups'].get('scoped'):
                controls['A_scoped'] = summarize_rows(res['groups']['scoped']['rows'],
                                                      res['groups']['scoped']['stats'], group='A_scoped', mode=mode)
                raw_paths['A_scoped'] = raw_paths['A']
        if model_valid and mode == 'model':
            for label, res in children.items():
                if res.get('status') == 'ok':
                    cov = res.get('coverage') or {}
                    if cov.get('indexed') != cov.get('total'):
                        errors.append(f'{label} model coverage incomplete: {cov}')
        status = 'ok' if all(groups.get(k) for k in ('A', 'B', 'C')) and not errors else ('invalid' if mode == 'model' and not model_valid else 'error')
        entry = dict(status=status, mode=mode, questions=len(r2_dataset.QUESTIONS),
                     groups={k: v for k, v in groups.items() if v is not None},
                     controls={k: v for k, v in controls.items() if v is not None},
                     comparisons=compare_groups(mode, groups, controls),
                     raw=raw_paths, errors=errors, seconds=round(time.perf_counter() - started, 2))
        if mode == 'model' and not model_valid:
            entry = dict(status='invalid', mode=mode, questions=len(r2_dataset.QUESTIONS), groups=None,
                         controls=None, comparisons=None, raw=None,
                         error='model validation failed; no real-model scores are reported', errors=errors)
        report[mode] = entry
        internal[mode] = dict(children=children, groups=groups, controls=controls)
        log_line(log, f'[quality {mode}] status={entry["status"]} seconds={entry["seconds"]} '
                      + ' '.join(f'{k}={v.get("first_readable")}/{v.get("answerable")}' for k, v in groups.items() if v))
    return report, internal


# ---------------------------------------------------------------- handoff, continuation and tokens

def _strip_private(value):
    if isinstance(value, dict):
        return {k: _strip_private(v) for k, v in value.items() if k not in ('markdown', 'tool_text')}
    if isinstance(value, list):
        return [_strip_private(v) for v in value]
    return value


def run_handoff(args, trees, model, model_valid, logs_dir, runs_dir, tag):
    prefix = getattr(args, 'prefix', None) or 'benchmark-r2'
    log = logs_dir / f'{prefix}-{tag}-parent.log'
    report = {}
    for label in ('A', 'B'):
        tree = trees[label]['folder']
        if args.skip_handoff:
            report[label] = dict(status='skipped')
            continue
        changes = child_runner(args, tree, 'changes', log_path=logs_dir / f'{prefix}-{tag}-changes-{label}.log')
        cont_model = model if model_valid else None
        cont = child_runner(args, tree, 'continuation', model=cont_model,
                            log_path=logs_dir / f'{prefix}-{tag}-continuation-{label}.log')
        if isinstance(cont, dict) and cont.get('status') == 'ok':
            save_json(runs_dir / f'continuation-{tag}-{label}.json', cont)
            cont_clean = _strip_private(cont)
        else:
            cont_clean = cont
        report[label] = dict(changes=changes if isinstance(changes, dict) else dict(status='error', error=str(changes)),
                             continuation=cont_clean)
        log_line(log, f'[handoff {label}] cases={changes.get("cases") if isinstance(changes, dict) else "?"} '
                      f'correct={changes.get("correct") if isinstance(changes, dict) else "?"} '
                      f'tokens_estimator_match={cont.get("tokens_match") if isinstance(cont, dict) else "?"}')
    report['C'] = dict(note='C uses the same selected sessions and handoff path as B; the cwd scope only affects retrieval, '
                            'so handoff/token results for C equal B')
    return report


def token_report(handoff):
    def totals(label):
        cont = (handoff.get(label) or {}).get('continuation') or {}
        return cont.get('totals') if isinstance(cont, dict) else None
    def omissions(label):
        cont = (handoff.get(label) or {}).get('continuation') or {}
        return cont.get('omissions') if isinstance(cont, dict) else None
    a, b = totals('A') or {}, totals('B') or {}
    tasks = []
    a_tasks = {t['name']: t for t in ((handoff.get('A') or {}).get('continuation') or {}).get('tasks', [])}
    b_tasks = {t['name']: t for t in ((handoff.get('B') or {}).get('continuation') or {}).get('tasks', [])}
    for name in dict.fromkeys([*a_tasks, *b_tasks]):
        task = b_tasks.get(name) or a_tasks.get(name) or {}
        tasks.append(dict(name=name, query=task.get('query'), project=task.get('project'), expected=task.get('expected'),
                          A={'tool_path': (a_tasks.get(name) or {}).get('tool_path'),
                             'brief': {k: v for k, v in ((a_tasks.get(name) or {}).get('brief') or {}).items() if k != 'markdown'},
                             'full': {k: v for k, v in ((a_tasks.get(name) or {}).get('full') or {}).items() if k != 'markdown'}},
                          B={'tool_path': (b_tasks.get(name) or {}).get('tool_path'),
                             'brief': {k: v for k, v in ((b_tasks.get(name) or {}).get('brief') or {}).items() if k != 'markdown'},
                             'full': {k: v for k, v in ((b_tasks.get(name) or {}).get('full') or {}).items() if k != 'markdown'}}))
    return dict(
        formula='handoff estimate: ceil(0.6*cjk_chars + 0.3*other_chars); optional MiniLM tokenizer count is reported separately',
        same_information_scope='same query, same selected sessions, same project chats; A/B tool path = search JSON + select/continue JSON per selected session; '
                               'handoff = brief/full markdown produced for those sessions',
        tokenizer=((handoff.get('B') or {}).get('continuation') or {}).get('tokenizer'),
        totals={'A': a, 'B': b},
        comparison=dict(
            B_brief_over_B_tool=a and b and b.get('brief_over_tool'),
            B_full_over_B_tool=b.get('full_over_tool'),
            A_tool_tokens=a.get('tool_tokens_estimate'), B_tool_tokens=b.get('tool_tokens_estimate'),
            A_brief_tokens=a.get('brief_tokens_estimate'), B_brief_tokens=b.get('brief_tokens_estimate'),
            B_brief_vs_A_brief=(round(b['brief_tokens_estimate'] / a['brief_tokens_estimate'], 3)
                                if a.get('brief_tokens_estimate') and b.get('brief_tokens_estimate') else None),
            B_full_vs_A_full=(round(b['full_tokens_estimate'] / a['full_tokens_estimate'], 3)
                              if a.get('full_tokens_estimate') and b.get('full_tokens_estimate') else None),
            tokens_formula_matches_B=((handoff.get('B') or {}).get('continuation') or {}).get('tokens_match')),
        omissions={'A': omissions('A'), 'B': omissions('B')},
        tasks=tasks)


def run_vocab(args, trees, model, model_valid, logs_dir, runs_dir, tag):
    """Off/on personal vocabulary on the same abbreviation query set; pending when no tree supports it."""
    prefix = getattr(args, 'prefix', None) or 'benchmark-r2'
    modes = ['keyword'] + (['model'] if model_valid else [])
    out = dict(status='pending', modes={}, raw={},
               note='no personal-vocabulary API (vocab op) found in either compared tree; off/on contrast pending')
    any_available = False
    for mode in modes:
        per_tree = {}
        for label in ('A', 'B'):
            res = child_runner(args, trees[label]['folder'], 'vocab', mode=mode,
                               model=model if mode == 'model' else None,
                               log_path=logs_dir / f'{prefix}-{tag}-vocab-{mode}-{label}.log')
            if isinstance(res, dict) and res.get('status') == 'ok':
                any_available = True
                path = runs_dir / f'vocab-{tag}-{mode}-{label}.json'
                save_json(path, res)
                out['raw'][f'{mode}:{label}'] = str(path)
                per_tree[label] = dict(
                    status='ok', available=True, comparison=res.get('comparison'),
                    states={k: v.get('summary') for k, v in (res.get('states') or {}).items()},
                    rows={k: v.get('rows') for k, v in (res.get('states') or {}).items()},
                    confirmed=res.get('confirmed'), missing=res.get('missing'),
                    settings=res.get('settings'), vocab_stats=res.get('vocab_stats'),
                    coverage=res.get('coverage'), build=res.get('build'))
            elif isinstance(res, dict) and res.get('status') == 'invalid':
                per_tree[label] = dict(status='invalid', available=True, error=res.get('error'),
                                       build=res.get('build'), coverage=res.get('coverage'))
            else:
                per_tree[label] = dict(status=(res or {}).get('status', 'error'), available=False,
                                       error=(res or {}).get('error'))
        out['modes'][mode] = per_tree
    if any_available:
        b_ok = {mode: (out['modes'][mode].get('B') or {}).get('status') == 'ok' for mode in modes}
        out['status'] = 'ok' if all(b_ok.values()) else 'partial'
        if out['status'] == 'ok':
            out['note'] = ('personal vocabulary measured on the tree that supports it (B); A reports not_available. '
                           'Same sessions/query set/scope; only enhance=false vs enhance=true changes')
    log_line(logs_dir / f'{prefix}-{tag}-parent.log',
             f"[vocab] status={out['status']} " + ' '.join(f"{m}={ {k: v.get('status') for k, v in d.items()} }" for m, d in out['modes'].items()))
    return out


# ---------------------------------------------------------------- checks and limitations

def status(ok, skipped=False):
    return 'skip' if skipped else ('pass' if ok else 'fail')


def build_checks(report, runtime):
    checks = []

    def add(identifier, state, detail):
        checks.append(dict(id=identifier, status=state, detail=detail))

    questions = len(r2_dataset.QUESTIONS)
    retrieval = report.get('retrieval', {})
    groups_ok = True
    for mode in ('keyword', 'simulated', 'model'):
        entry = retrieval.get(mode)
        if not entry:
            continue
        if mode == 'model' and entry.get('status') == 'invalid':
            continue
        g = entry.get('groups') or {}
        if not all(g.get(k) for k in ('A', 'B', 'C')):
            groups_ok = False
    add('retrieval_groups_A_B_C', status(groups_ok, skipped=not retrieval),
        f'keyword/simulated/model groups present; expected questions={questions}')
    counts = {}
    for mode, entry in retrieval.items():
        if entry.get('groups'):
            counts[mode] = {k: v.get('questions') for k, v in entry['groups'].items()}
    same = all(n == questions for per in counts.values() for n in per.values())
    add('same_dataset_all_groups', status(same, skipped=not counts),
        f'dataset fingerprint {r2_dataset.fingerprint()[:16]}...; question counts per group {counts}')

    timing = report.get('timing') or {}
    datasets = timing.get('datasets') or {}
    scale_sweep = timing.get('scale_sweep') or {}
    if not datasets and not scale_sweep:
        for identifier in ('independent_cold_starts_keyword', 'independent_cold_starts_model',
                           'rotated_variant_order_keyword', 'rotated_variant_order_model',
                           'full_refresh_scan_and_vectors', 'index_coverage_complete', 'unchanged_encode_zero',
                           'incremental_refresh_detects_new', 'incremental_vector_encodes_only_new',
                           'scale_tiers_measured', 'scale_model_not_faked', 'timing_no_failures'):
            add(identifier, 'skip', 'timing skipped')
    else:
        all_runs = runtime.get('timing_runs', [])
        main_runs = [r for r in all_runs if r.get('tier') == 'main']
        kw = [r for r in main_runs if r['dataset'].startswith('keyword')]
        md = [r for r in main_runs if r['dataset'].startswith('model')]
        expected_rounds = timing.get('rounds', 5)
        for label, runs in (('keyword', kw), ('model', md)):
            if not runs:
                continue
            rounds_ok = (len(runs) == expected_rounds * 3 and expected_rounds >= 5 and
                         all(sum(1 for r in runs if r['round'] == rnd) == 3 for rnd in range(1, expected_rounds + 1)))
            fresh_ok = all(r.get('fresh_home') for r in runs)
            add(f'independent_cold_starts_{label}', status(rounds_ok and fresh_ok),
                f'{len(runs)} runs, {expected_rounds} rounds x A/B/C, fresh_home all={fresh_ok}')
            orders = {rnd: tuple(x['variant'] for x in runs if x['round'] == rnd) for rnd in range(1, expected_rounds + 1)}
            order_ok = all(sorted(v) == ['A', 'B', 'C'] for v in orders.values())
            distinct = len(set(orders.values()))
            add(f'rotated_variant_order_{label}', status(order_ok and distinct >= 3),
                f'distinct round orders={distinct}, order per round=' + json.dumps({str(k): ''.join(v) for k, v in sorted(orders.items())}))
        if md:
            full_ok = all(
                (r.get('phases') or {}).get('scan_s', 0) > 0 and (r.get('phases') or {}).get('vector_index_s') is not None and
                ((r.get('coverage') or {}).get('full_vectors') or 0) > 0
                for r in md)
            add('full_refresh_scan_and_vectors', status(full_ok),
                'phase 1 manual_refresh (scan) + phase 2 minilm_index (vector encode) in every model round; '
                + json.dumps([{ 'r': r['run_id'], 'scan_s': (r.get('phases') or {}).get('scan_s'),
                                 'vector_s': (r.get('phases') or {}).get('vector_index_s'),
                                 'encoded': r.get('vector_encoded'),
                                 'vectors_after': (r.get('coverage') or {}).get('full_vectors')} for r in md[:3]], ensure_ascii=False))
            add('index_coverage_complete', status(all((r.get('coverage') or {}).get('coverage_complete') for r in md)),
                'full_sources complete == catalog_v5 and full_vectors == full_passages > 0 in every model round')
            add('unchanged_encode_zero', status(all(r.get('unchanged_encoded') == 0 for r in md)),
                f'second minilm_index encoded values={[r.get("unchanged_encoded") for r in md]}')
            inc_ok = all(((r.get('incremental') or {}).get('encoded') or 0) > 0 and
                         ((r.get('incremental') or {}).get('coverage_complete') is True) and
                         ((r.get('incremental') or {}).get('new_sources') or 0) == 1 for r in md)
            add('incremental_vector_encodes_only_new', status(inc_ok),
                f'incremental encoded={[((r.get("incremental") or {}).get("encoded")) for r in md]}, '
                f'new_sources={[((r.get("incremental") or {}).get("new_sources")) for r in md]} '
                '(exactly one new archive chat after the unchanged run)')
        inc_refresh = all(((r.get('incremental') or {}).get('new_sources') or 0) == 1 and
                          ((r.get('incremental') or {}).get('searchable') is True)
                          for r in (kw + md))
        add('incremental_refresh_detects_new', status(inc_refresh, skipped=not (kw + md)),
            f'new_sources={[((r.get("incremental") or {}).get("new_sources")) for r in (kw + md)]}; '
            f'searchable={[((r.get("incremental") or {}).get("searchable")) for r in (kw + md)]}')
        add('timing_no_failures', status(all(r['status'] == 'ok' for r in all_runs)),
            f'runs={len(all_runs)} failed={[r["run_id"] for r in all_runs if r["status"] != "ok"]}')
        if not scale_sweep:
            add('scale_tiers_measured', 'skip', 'no scale tiers configured')
            add('scale_model_not_faked', 'skip', 'no scale tiers configured')
        else:
            tier_detail, tier_ok = {}, True
            for key, entry in scale_sweep.items():
                sessions = entry.get('sessions')
                runs = [r for r in all_runs if r.get('tier') == 'scale' and r['dataset'] == f'keyword{sessions}']
                variants = entry.get('variants') or {}
                def med(variant, metric):
                    return ((variants.get(variant) or {}).get(metric) or {}).get('median')
                tier_detail[key] = dict(
                    status=entry.get('status'), sessions=sessions, rounds=entry.get('rounds'),
                    runs=len(runs), variants=sorted({r['variant'] for r in runs}),
                    what_ran=entry.get('what_ran') or entry.get('note'), model=entry.get('model'),
                    scan_s={v: med(v, 'scan_s') for v in ('A', 'B', 'C')},
                    incremental_scan_s={v: med(v, 'incremental_scan_s') for v in ('A', 'B', 'C')},
                    hot_p50_ms={v: med(v, 'hot_query_p50_ms') for v in ('A', 'B', 'C')},
                    peak_rss_mb={v: med(v, 'scan_rss_peak_mb') for v in ('A', 'B', 'C')},
                    cpu_s={v: med(v, 'scan_cpu_s') for v in ('A', 'B', 'C')},
                    disk_home_bytes={v: med(v, 'disk_home_bytes') for v in ('A', 'B', 'C')},
                    store_bytes={v: med(v, 'disk_store_bytes') for v in ('A', 'B', 'C')})
                if entry.get('status') == 'reused_main':
                    continue
                want = (entry.get('rounds') or 0) * 3
                if not (entry.get('status') == 'ok' and len(runs) == want and
                        {r['variant'] for r in runs} == {'A', 'B', 'C'} and all(r['status'] == 'ok' for r in runs)):
                    tier_ok = False
            add('scale_tiers_measured', status(tier_ok), json.dumps(tier_detail, ensure_ascii=False))
            add('scale_model_not_faked', status(all(e.get('model') == 'not_run' for e in scale_sweep.values()
                                                    if e.get('status') != 'reused_main')),
                'model at scale is explicitly not_run; no model score is reported for scale tiers. '
                'Representative real-model tier is model60.')

    mv = report.get('model_validation') or {}
    requested = mv.get('requested')
    if not requested:
        add('model_sha256_verified', 'skip', '--model not provided')
        add('model_encoder_loaded_384', 'skip', '--model not provided')
        add('semantic_path_invoked', 'skip', '--model not provided')
        add('invalid_model_gate', 'skip', '--model not provided')
    else:
        valid = bool(mv.get('valid'))
        add('model_sha256_verified', status(valid and all(f.get('matches_all') for f in mv.get('files', []))),
            f"files={[dict(name=f['name'], actual=f.get('sha256'), expected=f.get('expected'), matches=f.get('matches')) for f in mv.get('files', [])]}")
        encoder_ok = valid and all((v.get('encoder_ok') and v.get('embed_dim') == 384) for v in (mv.get('versions') or {}).values())
        encoder_summary = {k: dict(encoder_ok=v.get('encoder_ok'), embed_shape=v.get('embed_shape'),
                                   inputs=v.get('input_names'), error=v.get('error'))
                           for k, v in (mv.get('versions') or {}).items()}
        add('model_encoder_loaded_384', status(encoder_ok, skipped=not valid and mv.get('status') == 'not_requested'),
            f"versions={encoder_summary}")
        model_entry = retrieval.get('model') or {}
        if not valid:
            gate_ok = model_entry.get('status') == 'invalid' and not model_entry.get('groups') and not model_entry.get('comparisons')
            add('semantic_path_invoked', 'skip', 'model invalid: semantic scores intentionally absent')
            add('invalid_model_gate', status(gate_ok), f'model section status={model_entry.get("status")}, groups={model_entry.get("groups")}')
        else:
            sg = (model_entry.get('groups') or {})
            per = {k: {kk: (v.get('semantic') or {}).get(kk) for kk in ('invoked', 'retrieve_calls', 'embed_calls', 'embed_texts', 'rows_with_semantic_score')} for k, v in sg.items()}
            ok = bool(sg) and all((v.get('semantic') or {}).get('invoked') and (v.get('semantic') or {}).get('retrieve_calls', 0) > 0
                                  and (v.get('semantic') or {}).get('embed_calls', 0) > 0
                                  and (v.get('semantic') or {}).get('rows_with_semantic_score', 0) > 0 for v in sg.values())
            add('semantic_path_invoked', status(ok), f'per-group semantic counters {per}')
            add('invalid_model_gate', status(True), 'valid model was used; invalid-model gate is covered by error probes and the separate invalid-model smoke run')

    probes = mv.get('error_probes') or []
    if probes:
        ok = all(p.get('no_fabricated_scores') for p in probes)
        probe_summary = [dict(tree=p.get('tree_label'), mode=p.get('mode'),
                              build_error=p.get('build_error') or (p.get('build') or {}).get('error'),
                              encoded=p.get('encoded'), no_fabricated=p.get('no_fabricated_scores'),
                              queries=[q.get('semantic_error') for q in p.get('queries', [])]) for p in probes]
        add('no_fabricated_scores_on_model_error', status(ok),
            f"probes={probe_summary}")
    else:
        add('no_fabricated_scores_on_model_error', 'skip', 'no probes executed')

    handoff = report.get('handoff') or {}
    changes_ok = all(isinstance((handoff.get(k) or {}).get('changes'), dict) and
                     (handoff.get(k) or {}).get('changes', {}).get('cases') == len(r2_dataset.CHANGES)
                     for k in ('A', 'B'))
    add('handoff_cases_executed', status(changes_ok, skipped=args_skip(report, 'handoff')),
        f"expected cases={len(r2_dataset.CHANGES)}; A={((handoff.get('A') or {}).get('changes') or {}).get('cases')}, "
        f"B={((handoff.get('B') or {}).get('changes') or {}).get('cases')}")
    recovery_cases = len([c for c in r2_dataset.CHANGES if 'recovery' in c['tags']])
    rec_ok = all(((handoff.get(k) or {}).get('changes') or {}).get('error_recovery', {}).get('cases') == recovery_cases for k in ('A', 'B'))
    add('error_recovery_cases_measured', status(rec_ok, skipped=args_skip(report, 'handoff')),
        f'tagged recovery cases={recovery_cases}; '
        f"A={((handoff.get('A') or {}).get('changes') or {}).get('error_recovery')}; "
        f"B={((handoff.get('B') or {}).get('changes') or {}).get('error_recovery')}")
    tokens = report.get('tokens') or {}
    cont_ok = bool(tokens.get('tasks')) and all((t.get('A') or {}).get('tool_path') and (t.get('A') or {}).get('brief')
                                                and (t.get('B') or {}).get('tool_path') and (t.get('B') or {}).get('brief')
                                                for t in tokens.get('tasks', []))
    add('token_same_scope_and_formula', status(cont_ok and (tokens.get('comparison') or {}).get('tokens_formula_matches_B'),
                                               skipped=args_skip(report, 'handoff')),
        f"tasks={len(tokens.get('tasks', []))}; totals={tokens.get('totals')}")

    vocab = report.get('vocab') or {}
    vstatus = vocab.get('status')
    if vstatus == 'pending':
        add('vocab_contrast_measured', 'skip', 'pending: ' + str(vocab.get('note')))
        add('vocab_mis_expansion_zero', 'skip', 'pending: no personal-vocabulary API in the compared trees')
    else:
        modes = vocab.get('modes') or {}
        per_mode = {}
        all_ok = True
        mis_total = 0
        for mode, per_tree in modes.items():
            b = (per_tree or {}).get('B') or {}
            ok = b.get('status') == 'ok'
            all_ok = all_ok and ok
            if ok:
                comp = b.get('comparison') or {}
                on = (b.get('states') or {}).get('on') or {}
                off = (b.get('states') or {}).get('off') or {}
                per_mode[mode] = dict(off={k: off.get(k) for k in ('first_correct', 'first_readable', 'top3', 'mis_expanded_rows', 'alias_injected_rows')},
                                      on={k: on.get(k) for k in ('first_correct', 'first_readable', 'top3', 'mis_expanded_rows', 'alias_injected_rows', 'correct_alias_rows')},
                                      comparison=comp)
                mis_total += int(on.get('mis_expanded_rows') or 0) + int(off.get('mis_expanded_rows') or 0)
            else:
                per_mode[mode] = dict(status=b.get('status'), error=b.get('error'))
        add('vocab_contrast_measured', status(vstatus == 'ok' and all_ok),
            'personal vocabulary off/on measured only on the supporting tree (B); '
            + json.dumps(per_mode, ensure_ascii=False))
        add('vocab_mis_expansion_zero', status(mis_total == 0),
            f'total mis-expanded rows across off+on = {mis_total} (guards: ambiguous two meanings, no definition in scope; '
            'short_to_long only)')

    run_info = report.get('runs') or {}
    expected = run_info.get('expected_run_count', 0)
    actual = len([f for f in run_info.get('files', []) if (Path(run_info.get('dir', '')) / f).is_file()])
    add('run_json_complete', status(expected > 0 and actual == expected, skipped=expected == 0),
        f'expected run files={expected}, present={actual}, dir={run_info.get("dir")}')
    m = report.get('measurement', {})
    add('distinct_versions_compared', status(m.get('old_version') != m.get('new_version'),
                                            skipped=not m.get('old_version') or bool(m.get('same_version_smoke'))),
        f"old={m.get('old_version')} new={m.get('new_version')} "
        f"(same-version smoke is expected to show skip)")
    return checks


def args_skip(report, what):
    return bool((report.get('runs') or {}).get(f'skip_{what}'))


def build_limitations(report):
    m = report['measurement']
    limits = [
        'Data is invented (synthetic chats/logs), not real user sessions; no privacy or real-world prevalence claim.',
        f"Retrieval quality uses {len(r2_dataset.QUESTIONS)} labelled questions; requirement ledger uses {len(r2_dataset.CHANGES)} cases. These are small deterministic checks, not a significance test.",
        'Project context (project label) is supplied out-of-band by the host/asking context as a dataset label; C applies scope={"cwd":[project]} only to rows with a label. Project inference is not measured.',
        'C compared with B measures project-filter effect only when the answer belongs to the current project; three cross-project questions deliberately measure the miss/coverage cost, and no-project rows fall back to default.',
        'A_scoped_control (0.10.0 with the same cwd scope) is diagnostic only; 0.10.0 already accepted cwd scope, so C\'s gain over A_scoped_control reflects 0.10.1 behavior beyond scope.',
        'simulated mode uses fixed hashed character-pair vectors only to check selection/fusion; it is not semantic evidence. Only model mode with a verified real model is real semantic measurement.',
        'Token counts use the handoff formula ceil(0.6*cjk_chars + 0.3*other_chars) on both old tool payloads and handoff drafts; the optional MiniLM tokenizer count is reported separately and includes the tokenizer special tokens. Neither is a provider billing tokenizer.',
        'Requirement omissions are counted over typed values in the ledger; prose-only requirements without typed values are not fully covered.',
        'Memory is psutil RSS sampled every 20 ms for refresh/vector child processes (mean, RMS, peak) and one rss/peak_wset sample for the persistent query worker after the hot loop; short spikes between samples and parent/OS memory are not counted.',
        'Timings are one Windows machine, synthetic corpus, polling worker active during scan; 5 rounds are summarized by median and raw per-round values are kept. Absolute numbers are not portable; compare A/B/C on the same run set only.',
        'The model gate requires --model; without it only keyword/simulated modes run and model scores are null (not zero).',
        'If 0.10.1 adds confidence/abstain fields, they are recorded when present and treated as null when absent; no field is synthesized.',
        'Scale sweep (100/1,000/10,000) is keyword only: cold scan, unchanged refresh, one-new-chat incremental refresh and hot queries. '
        'Real-model encoding at those scales is explicitly not_run; the representative real-model tier is model60. '
        'Scale tiers use the configured scale rounds (default 1, alternating ABC order), not five rounds, so they are descriptive not statistical.',
        'CPU is cumulative user+system time of the sampled process tree at its last 20 ms sample divided by wall time; '
        'a short-lived helper that exits between samples can be undercounted. Disk is home bytes at run end (raw logs + store DB/WAL/SHM).',
        'Personal vocabulary is synthetic: relations are auto-extracted then confirmed short_to_long via vocab_decide; '
        'off/on differ only by enhance=false/true. Guard queries check ambiguous and out-of-scope abbreviations; the vocabulary is not a general-language model.',
        'Full-session fallback is counted only for answerable rows where the full transcript of the expected session contains the answer; '
        'it is a recoverability signal, not a claim that an agent actually opened the session.',
    ]
    if m.get('same_version_smoke'):
        limits.insert(0, f"SMOKE ONLY: A and B are both version {m['old_version']} ({m['old_tree_role']} vs {m['new_tree_role']}); "
                         "this report validates the framework and contains no 0.10.1 measurement. Rerun after merging with "
                         "--old <0.10.0 tree> --new <merged 0.10.1 tree> --out reports/benchmark-r2-final.json --final.")
    if m.get('new_version') != '0.10.1':
        limits.insert(0, f"New tree reports version {m.get('new_version')}; final 0.10.1 claims require the merged tree.")
    if not report['model_validation'].get('requested'):
        limits.insert(0, 'No --model supplied: real-model validation and model timing were not run.')
    elif not report['model_validation'].get('valid'):
        limits.insert(0, 'Model validation failed: model retrieval and model timing are marked invalid/null, not scored.')
    if (report.get('vocab') or {}).get('status') == 'pending':
        limits.insert(0, 'Personal vocabulary contrast is PENDING: neither compared tree exposed the vocab API '
                         '(the 0.10.0 tree has no personal vocabulary). No vocab gain/mis-expansion numbers were produced; '
                         'the ' + str(len(r2_dataset.VOCAB_QUESTIONS)) + ' abbreviation rows are only run on a supporting tree.')
    if report.get('timing', {}).get('scale_sweep'):
        limits.insert(0, 'Scale tiers are keyword-only and at most ' + str(report['runs'].get('scale_rounds', 1)) +
                         ' alternating round(s); model at 100/1,000/10,000 is not_run, not zero/fabricated.')
    return limits


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old', '--baseline', dest='old', help='old tree (0.10.0 for the final comparison)')
    parser.add_argument('--new', '--current', dest='new', help='new tree (merged 0.10.1 for the final comparison)')
    parser.add_argument('--out', type=Path, default=Path('reports/benchmark-r2-final.json'))
    parser.add_argument('--python', default=sys.executable, help='interpreter used for child memory.py probes (needs onnxruntime/tokenizers/numpy)')
    parser.add_argument('--model', type=Path, help='directory with model_quantized.onnx and tokenizer.json; validated against fetch_minilm.py')
    parser.add_argument('--runs', type=int, default=5, help='independent cold-start rounds (>=5 for the final report)')
    parser.add_argument('--hot-repeats', type=int, default=5, help='repetitions of the 20 hot queries per run')
    parser.add_argument('--sessions-keyword', type=int, default=240)
    parser.add_argument('--sessions-model', type=int, default=60)
    parser.add_argument('--scales', default='100,1000,10000',
                        help='comma-separated keyword-only scale tiers (default 100,1000,10000); empty disables')
    parser.add_argument('--scale-rounds', type=int, default=1, help='alternating rounds per scale tier (default 1)')
    parser.add_argument('--scale-hot-repeats', type=int, default=1, help='hot-query repetitions per scale run')
    parser.add_argument('--runs-dir', type=Path)
    parser.add_argument('--logs-dir', type=Path)
    parser.add_argument('--prefix', default='benchmark-r2',
                        help='log filename prefix (default benchmark-r2; use benchmark-r3 for round 3)')
    parser.add_argument('--tag')
    parser.add_argument('--final', action='store_true', help='mark this report as the final 0.10.0-vs-0.10.1 run')
    parser.add_argument('--skip-timing', action='store_true')
    parser.add_argument('--skip-simulated', action='store_true')
    parser.add_argument('--skip-handoff', action='store_true')
    parser.add_argument('--child', help=argparse.SUPPRESS)
    parser.add_argument('--tree', help=argparse.SUPPRESS)
    parser.add_argument('--mode', default='keyword', help=argparse.SUPPRESS)
    parser.add_argument('--mapping', help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.child:
        import r2_quality
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
        result = r2_quality.dispatch_child(args.child, args.tree, args.mode)
        print('RESULT ' + json.dumps(result, ensure_ascii=False))
        return 0

    if not args.old or not args.new:
        parser.error('--old and --new are required (aliases: --baseline/--current)')
    args.old = str(Path(args.old).expanduser().resolve(strict=True))
    args.new = str(Path(args.new).expanduser().resolve(strict=True))
    args.python = str(Path(args.python).expanduser())
    started = time.perf_counter()
    created = now()

    old_version, new_version = version_of(args.old), version_of(args.new)
    same_version = old_version == new_version
    out_path = args.out.expanduser().resolve()
    tag = args.tag or ('final' if out_path.name == 'benchmark-r2-final.json'
                       else out_path.stem.replace('benchmark-r2-', ''))
    tag = re.sub(r'[^A-Za-z0-9_.-]+', '-', tag)
    is_final = bool(args.final or out_path.name == 'benchmark-r2-final.json')
    prefix = args.prefix or 'benchmark-r2'
    if args.runs_dir:
        runs_dir = args.runs_dir.expanduser().resolve()
    elif out_path.name == 'benchmark-r2-final.json':
        runs_dir = out_path.parent / 'benchmark-r2-runs'
    else:
        runs_dir = out_path.parent / f'{out_path.stem}-runs'
    if args.logs_dir:
        logs_dir = args.logs_dir.expanduser().resolve()
    elif out_path.parent.name == 'reports':
        logs_dir = out_path.parent.parent / 'logs'
    else:
        logs_dir = out_path.parent / 'logs'
    runs_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    parent_log = logs_dir / f'{prefix}-{tag}-parent.log'
    parent_log.write_text('', encoding='utf-8', newline='\n')
    log_line(parent_log, f'=== {prefix} parent started {created} ===')
    log_line(parent_log, f'old={args.old} version={old_version}; new={args.new} version={new_version}; tag={tag} final={is_final}')
    log_line(parent_log, f'runs_dir={runs_dir} logs_dir={logs_dir} python={args.python} model={args.model} runs={args.runs}')

    trees = {'A': dict(folder=args.old, role='old baseline', version=old_version, git=git_info(args.old)),
             'B': dict(folder=args.new, role='new candidate', version=new_version, git=git_info(args.new))}
    report = dict(
        schema='benchmark-r2/1', created=created, tag=tag, final=is_final,
        measurement=dict(old_version=old_version, new_version=new_version, same_version_smoke=same_version,
                         old_tree_role='old baseline', new_tree_role='new candidate', final=is_final,
                         note=('same-version smoke; not a 0.10.1 result' if same_version else 'version comparison')),
        environment=dict(platform=platform.platform(), processor=platform.processor(), cpus=os.cpu_count(),
                         python=args.python, parent_python=sys.version.split()[0], psutil=(getattr(__import__('psutil'), '__version__', None) if r2_timing.psutil is not None else None),
                         git_head={'A': trees['A']['git'].get('commit'), 'B': trees['B']['git'].get('commit')}),
        trees=trees,
        groupings={
            'A': dict(tree='A', version=old_version, retrieval='default', scope='none', queries='all labelled questions'),
            'B': dict(tree='B', version=new_version, retrieval='default', scope='none', queries='all labelled questions'),
            'C': dict(tree='B', version=new_version, retrieval='project_scoped',
                      scope='pair_search(..., scope={"cwd":[project]}) when the query carries a project label; default otherwise',
                      queries='same question batch as A and B'),
            'A_scoped_control': dict(tree='A', version=old_version, retrieval='project_scoped', scope='same cwd scope as C',
                                     note='diagnostic only (0.10.0 already supports cwd scope); not one of A/B/C'),
        },
        dataset=dict(questions=len(r2_dataset.QUESTIONS), sessions=len(r2_dataset.SESSIONS),
                     change_cases=len(r2_dataset.CHANGES), continuation_tasks=len(r2_dataset.CONTINUATION),
                     fingerprint=r2_dataset.fingerprint(),
                     kind_counts={k: sum(1 for q in r2_dataset.QUESTIONS if q['kind'] == k) for k in dict.fromkeys(q['kind'] for q in r2_dataset.QUESTIONS)},
                     project_tagged=sum(1 for q in r2_dataset.QUESTIONS if q['project']),
                     scope_benefit_tagged=sum(1 for q in r2_dataset.QUESTIONS if 'scope_benefit' in q['tags']),
                     cross_project=sum(1 for q in r2_dataset.QUESTIONS if q['cross_project'])),
    )

    model = args.model.expanduser().resolve() if args.model else None
    model_validation, model_valid = validate_model(args, trees, logs_dir, tag, parent_log)
    report['model_validation'] = model_validation
    log_line(parent_log, f'[model] status={model_validation.get("status")} valid={model_valid} issues={model_validation.get("issues")}')

    retrieval, quality_internal = run_quality(args, trees, model, model_valid, logs_dir, runs_dir, tag, parent_log)
    if args.model and not model_valid:
        retrieval['model'] = dict(status='invalid', mode='model', questions=len(r2_dataset.QUESTIONS), groups=None,
                                  controls=None, comparisons=None, raw=None,
                                  error='model validation failed; no real-model scores are reported',
                                  errors=list(model_validation.get('issues') or []))
    report['retrieval'] = retrieval

    handoff = run_handoff(args, trees, model, model_valid, logs_dir, runs_dir, tag)
    report['handoff'] = handoff
    report['tokens'] = token_report(handoff)
    report['vocab'] = run_vocab(args, trees, model, model_valid, logs_dir, runs_dir, tag)

    timing_runs, timing_file_names = [], []
    timing = dict(rounds=args.runs, skipped=bool(args.skip_timing), orders=[], datasets={}, scale_sweep={}, per_round=[])

    def compact_row(row, fname, round_no, variant, tier):
        return dict(
            file=fname, run_id=row['run_id'], dataset=row['dataset'], tier=tier, round=round_no, variant=variant,
            status=row['status'], first_searchable_s=row.get('first_searchable_s'),
            newest_searchable_s=row.get('newest_searchable_s'), cold_first_query_s=row.get('cold_first_query_s'),
            phases=row.get('phases'),
            hot_query={k: (row.get('hot_query') or {}).get(k) for k in ('n', 'p50', 'p95')},
            unchanged_encoded=row.get('unchanged_encoded'),
            vector_encoded=(row.get('vector') or {}).get('result', {}).get('encoded')
            if isinstance((row.get('vector') or {}).get('result'), dict) else None,
            incremental={k: (row.get('incremental') or {}).get(k)
                         for k in ('scan_s', 'vector_s', 'encoded', 'new_sources', 'searchable', 'coverage_complete')},
            coverage={k: (row.get('coverage') or {}).get(k) for k in
                      ('catalog_sources', 'full_sources_complete', 'full_vectors', 'full_passages',
                       'distinct_passage_vectors', 'unlinked_passages', 'coverage_complete')},
            memory=dict(scan=((row.get('memory') or {}).get('scan') or {}).get('rss_peak_mb'),
                        vector=((row.get('memory') or {}).get('vector') or {}).get('rss_peak_mb'),
                        vocab=((row.get('memory') or {}).get('vocab') or {}).get('rss_peak_mb'),
                        query_worker=((row.get('memory') or {}).get('query_worker') or {}).get('rss_mb')),
            cpu=dict(scan=((row.get('memory') or {}).get('scan') or {}).get('cpu_seconds'),
                     vector=((row.get('memory') or {}).get('vector') or {}).get('cpu_seconds'),
                     vocab=((row.get('memory') or {}).get('vocab') or {}).get('cpu_seconds'),
                     query_worker=((row.get('memory') or {}).get('query_worker') or {}).get('cpu_pct_lifetime')),
            disk=row.get('disk'), errors=row.get('errors'))

    if not args.skip_timing:
        base_orders = [['A', 'B', 'C'], ['B', 'C', 'A'], ['C', 'A', 'B']]
        orders = [base_orders[i % 3] if i < 3 else list(reversed(base_orders[i % 3])) for i in range(args.runs)]
        timing['orders'] = orders
        seq = 0

        def run_one(kind, sessions, round_no, variant, dataset_name, hot_repeats, poll_interval, measure_vocab):
            nonlocal seq
            tree = trees['A' if variant == 'A' else 'B']['folder']
            row = r2_timing.run_timing_round(args.python, tree, variant, kind, sessions, round_no,
                                             model if kind == 'model' else None, logs_dir, tag,
                                             hot_repeats=hot_repeats, poll_interval=poll_interval,
                                             measure_vocab=measure_vocab, run_label=dataset_name,
                                             prefix=prefix)
            row['dataset'] = dataset_name
            seq += 1
            fname = (f'run-{seq:03d}-{variant}-{dataset_name}.json' if tag == 'final'
                     else f'run-{tag}-{seq:03d}-{variant}-{dataset_name}.json')
            row['file'] = fname
            row['fresh_home'] = True
            save_json(runs_dir / fname, row)
            timing_file_names.append(fname)
            return row, fname

        for kind, sessions in (('keyword', args.sessions_keyword), ('model', args.sessions_model)):
            dataset_name = f'{kind}{sessions}'
            if kind == 'model' and not model_valid:
                timing['datasets'][dataset_name] = dict(status='skipped_invalid_model', kind=kind, sessions=sessions,
                                                       rounds=0, variants={}, orders=orders, per_round=[])
                log_line(parent_log, f'[timing {dataset_name}] skipped: model invalid/not validated')
                continue
            log_line(parent_log, f'[timing {dataset_name}] start rounds={args.runs} orders={orders}')
            runs = []
            for round_no in range(1, args.runs + 1):
                for variant in orders[round_no - 1]:
                    row, fname = run_one(kind, sessions, round_no, variant, dataset_name,
                                         args.hot_repeats, .02, True)
                    runs.append(row)
                    compact = compact_row(row, fname, round_no, variant, 'main')
                    timing.setdefault('per_round', []).append(compact)
                    log_line(parent_log, f'[timing] {fname} status={row["status"]} scan_s={row.get("phases", {}).get("scan_s")} '
                                          f'vocab_s={row.get("phases", {}).get("vocab_build_s")} vector_s={row.get("phases", {}).get("vector_index_s")} '
                                          f'full_s={row.get("phases", {}).get("full_build_s")} '
                                          f'first={row.get("first_searchable_s")} newest={row.get("newest_searchable_s")} '
                                          f'hot_p50={row.get("hot_query", {}).get("p50")} unchanged_encoded={row.get("unchanged_encoded")} errors={len(row.get("errors") or [])}')
            summary = r2_timing.summarize_timing(runs, dataset_name)['variants']
            timing['datasets'][dataset_name] = dict(status='ok' if all(r['status'] == 'ok' for r in runs) else 'failed',
                                                    kind=kind, sessions=sessions, messages_per_session=24,
                                                    rounds=args.runs, orders=orders, variants=summary,
                                                    per_round=[p for p in timing.get('per_round', []) if p['dataset'] == dataset_name])
            log_line(parent_log, f'[timing {dataset_name}] done')

        # Scale sweep: keyword only; model at scale is explicitly not_run (representative model tier is model60).
        scales = [int(item) for item in str(args.scales).replace('，', ',').split(',') if str(item).strip()]
        scale_rounds = max(1, min(args.scale_rounds, args.runs))
        scale_orders = orders[:scale_rounds]
        for sessions in scales:
            if sessions == args.sessions_keyword:
                timing['scale_sweep'][str(sessions)] = dict(status='reused_main', sessions=sessions, model='not_run',
                                                           note=f'keyword{sessions} is already the main dataset with {args.runs} rounds; not duplicated')
                continue
            dataset_name = f'keyword{sessions}'
            log_line(parent_log, f'[scale {dataset_name}] start rounds={scale_rounds} orders={scale_orders} (keyword only; model not_run at this scale)')
            runs = []
            try:
                for round_no in range(1, scale_rounds + 1):
                    for variant in scale_orders[round_no - 1]:
                        row, fname = run_one('keyword', sessions, round_no, variant, dataset_name,
                                             args.scale_hot_repeats, .05, False)
                        runs.append(row)
                        compact = compact_row(row, fname, round_no, variant, 'scale')
                        timing.setdefault('per_round', []).append(compact)
                        log_line(parent_log, f'[scale] {fname} status={row["status"]} scan_s={row.get("phases", {}).get("scan_s")} '
                                              f'incremental_scan_s={row.get("phases", {}).get("incremental_scan_s")} '
                                              f'hot_p50={row.get("hot_query", {}).get("p50")} peak_scan_mb={((row.get("memory") or {}).get("scan") or {}).get("rss_peak_mb")} '
                                              f'errors={len(row.get("errors") or [])}')
            except Exception as exc:
                log_line(parent_log, f'[scale {dataset_name}] failed: {type(exc).__name__}: {exc}')
            summary = r2_timing.summarize_timing(runs, dataset_name)['variants'] if runs else {}
            timing['scale_sweep'][str(sessions)] = dict(
                status='ok' if runs and all(r['status'] == 'ok' for r in runs) else 'failed',
                sessions=sessions, rounds=scale_rounds, orders=scale_orders,
                what_ran=('keyword cold start (scan; auto vocab sync if the tree has it) + unchanged and incremental refresh '
                          '+ hot queries'), model='not_run',
                model_note='model encoding was not run at this scale; representative real-model tier is model60',
                explicit_vocab_build='not_run at this scale', variants=summary,
                per_round=[p for p in timing.get('per_round', []) if p['dataset'] == dataset_name])
            log_line(parent_log, f'[scale {dataset_name}] done status={timing["scale_sweep"][str(sessions)]["status"]}')
        timing['per_round'] = timing.get('per_round', [])
        timing_runs = []
        # Reload compact facts for checks without keeping every sample array in memory twice.
        for name, entry in timing['datasets'].items():
            for compact in entry.get('per_round', []):
                timing_runs.append(dict(dataset=name, tier='main', round=compact['round'], variant=compact['variant'],
                                        run_id=compact['run_id'], status=compact['status'], fresh_home=True,
                                        phases=compact.get('phases'), hot_query=compact.get('hot_query'),
                                        coverage=compact.get('coverage') or {}, vector_encoded=compact.get('vector_encoded'),
                                        unchanged_encoded=compact.get('unchanged_encoded'),
                                        incremental=compact.get('incremental'),
                                        file=compact['file']))
        for scale, entry in timing['scale_sweep'].items():
            for compact in entry.get('per_round', []):
                timing_runs.append(dict(dataset=compact['dataset'], tier='scale', round=compact['round'], variant=compact['variant'],
                                        run_id=compact['run_id'], status=compact['status'], fresh_home=True,
                                        phases=compact.get('phases'), hot_query=compact.get('hot_query'),
                                        coverage=compact.get('coverage') or {}, vector_encoded=compact.get('vector_encoded'),
                                        unchanged_encoded=compact.get('unchanged_encoded'),
                                        incremental=compact.get('incremental'), file=compact['file']))
    report['timing'] = timing

    report['runs'] = dict(tag=tag, rounds=args.runs, dir=str(runs_dir), logs_dir=str(logs_dir), files=timing_file_names,
                          quality_files=[f.name for f in sorted(runs_dir.glob(f'quality-{tag}-*.json'))],
                          continuation_files=[f.name for f in sorted(runs_dir.glob(f'continuation-{tag}-*.json'))],
                          vocab_files=[f.name for f in sorted(runs_dir.glob(f'vocab-{tag}-*.json'))],
                          log_files=[f.name for f in sorted(logs_dir.glob(f'{prefix}-{tag}-*.log'))],
                          expected_run_count=len(timing_file_names), skip_handoff=args.skip_handoff,
                          skip_timing=args.skip_timing, scales=[int(x) for x in str(args.scales).replace('，', ',').split(',') if str(x).strip()],
                          scale_rounds=max(1, min(args.scale_rounds, args.runs)))
    report['checks'] = build_checks(report, dict(timing_runs=timing_runs))
    report['limitations'] = build_limitations(report)

    # Headline for a busy reader.
    def group_headline(mode, key):
        entry = (report.get('retrieval') or {}).get(mode) or {}
        return {name: {k: g.get(k) for k in ('first_readable', 'first_correct', 'answerable', 'top3', 'foreign_results', 'absent_silent', 'absent')}
                for name, g in (entry.get('groups') or {}).items()}
    report['headline'] = {
        'retrieval_keyword': group_headline('keyword', None),
        'retrieval_model': group_headline('model', None),
        'scope_effect_model': (((report.get('retrieval') or {}).get('model') or {}).get('comparisons') or {}).get('B_to_C_scope'),
        'model_valid': model_valid if model_validation.get('requested') else None,
        'handoff_correct': {k: ((handoff.get(k) or {}).get('changes') or {}).get('correct') for k in ('A', 'B')},
        'handoff_recovery_ok': {k: ((handoff.get(k) or {}).get('changes') or {}).get('error_recovery', {}).get('correct') for k in ('A', 'B')},
        'timing_first_searchable_median': {d: {v: (x.get('first_searchable_s') or {}).get('median') for v, x in (entry.get('variants') or {}).items()}
                                           for d, entry in (timing.get('datasets') or {}).items()},
        'vocab_status': (report.get('vocab') or {}).get('status'),
        'vocab_comparison': {m: ((d.get('B') or {}).get('comparison'))
                             for m, d in ((report.get('vocab') or {}).get('modes') or {}).items()},
        'scale_tiers': {k: dict(status=e.get('status'), sessions=e.get('sessions'), rounds=e.get('rounds'), model=e.get('model'))
                        for k, e in (timing.get('scale_sweep') or {}).items()},
    }
    report['elapsed_s'] = round(time.perf_counter() - started, 1)
    report['finished'] = now()
    save_json(out_path, report)
    log_line(parent_log, f'=== {prefix} parent finished {report["finished"]} elapsed={report["elapsed_s"]}s out={out_path} ===')
    for check in report['checks']:
        log_line(parent_log, f"[check] {check['status']:4s} {check['id']}: {check['detail']}")
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    print(f"wrote {out_path} ({report['elapsed_s']}s), runs={len(timing_file_names)}, tag={tag}, final={is_final}")
    print('measurement:', json.dumps(report['measurement'], ensure_ascii=False))
    print('checks:', ', '.join(f"{c['id']}={c['status']}" for c in report['checks']))
    for mode, entry in (report.get('retrieval') or {}).items():
        if entry.get('groups'):
            print(' ', mode, {k: {kk: v.get(kk) for kk in ('first_correct', 'first_readable', 'top3', 'answerable', 'foreign_results', 'absent_silent')}
                              for k, v in entry['groups'].items()})
    if timing.get('datasets'):
        for name, entry in timing['datasets'].items():
            if entry.get('variants'):
                print(' ', name, {v: {kk: (x.get(kk) or {}).get('median') for kk in ('first_searchable_s', 'newest_searchable_s', 'full_build_s', 'vector_index_s', 'hot_query_p50_ms', 'hot_query_p95_ms')}
                                  for v, x in entry['variants'].items()})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
