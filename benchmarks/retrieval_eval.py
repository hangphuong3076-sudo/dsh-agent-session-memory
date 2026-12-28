"""Independent retrieval evaluation for Round 2 (benchmarks/retrieval_sets.py).

Runs the same synthetic chats in three modes, each in a fresh isolated child process:
  keyword    no model installed (FTS + dictionary only)
  simulated  fixed character-pair hashed vectors (selection and fusion logic, no meaning)
  model      the real quantised MiniLM, only with --model DIR

Definitions used in the report (all rates are ratios, not percentages):
  positives / negatives      labelled by QUESTIONS[i]['expected'] being set / None
  first_correct              positives whose first returned session is the expected one
  direct_readable            first_correct and a hit/semantic quote round-trips through op='evidence'
                             to an original message that contains the labelled answer sentence
  fallback_readable          first_correct, direct failed, and op='transcript' of that session
                             contains the answer sentence
  readable                   direct_readable or fallback_readable
  miss                       positives with no candidate or a different first session
  false_positive             negatives that return at least one candidate

Usage:
  python -B -X utf8 scripts/isolated.py --model MODEL -- VENV_PYTHON -B -X utf8 \
      benchmarks/retrieval_eval.py --current . --baseline ../baseline --model MODEL \
      --out reports/retrieval-r2-independent.json
  python -B -X utf8 benchmarks/retrieval_eval.py --current . --modes keyword,simulated
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import retrieval_sets  # noqa: E402


def simulate(minilm):
    """Same fixed hashed character-pair vectors as compare_versions.py; no meaning, deterministic."""
    import numpy as np

    def embed(texts):
        out = np.zeros((len(texts), 384), '<f4')
        for i, text in enumerate(texts):
            plain = re.sub(r'\W+', ' ', text.casefold())
            for a, b in zip(plain, plain[1:]):
                out[i, int(hashlib.md5((a + b).encode()).hexdigest()[:8], 16) % 384] += 1
            out[i, 0] += 1e-3
        return (out / np.linalg.norm(out, axis=1, keepdims=True)).astype('<f4')
    minilm.embed = embed
    minilm.chunks = lambda text: ((n, text[n:n + 300]) for n in range(0, len(text), 300) if text[n:n + 300].strip())


def evaluate(version, mode):
    """Run the independent set against one source tree in one mode; returns rows and metrics."""
    sys.path.insert(0, version)
    import memory
    import minilm
    import session_search
    # scripts/isolated.py always supplies an isolated HOME; a direct call must never touch the real profile.
    home = Path(os.environ.get('HOME') or tempfile.mkdtemp(prefix='asm eval '))
    if mode == 'simulated':
        folder = home / 'fixed-model'
        folder.mkdir()
        (folder / 'model_quantized.onnx').write_bytes(b'placeholder')
        os.environ['AGENT_MEMORY_MODEL_DIR'] = str(folder)
        simulate(minilm)
    rows = []
    with closing(memory.connect(home / 'retrieval-r2/history-v1.sqlite')) as db:
        call = lambda **args: memory.dispatch(args, db, home / 'none')
        for sid, cwd, title, day, turns in retrieval_sets.SESSIONS:
            messages, tools = retrieval_sets.rows(turns, day)
            memory.store_external(db, sid.replace(':', '://', 1), '1', sid, cwd, title, messages[-1][3] or 0, messages, tools)
        if mode != 'keyword':
            built = minilm.build(db)
            if built.get('error'):
                raise RuntimeError(f'{mode} index failed: {built["error"]}')
        for index, item in enumerate(retrieval_sets.QUESTIONS):
            args = dict(op='pair_search', query=item['query'])
            if item.get('scope'):
                args['scope'] = item['scope']
            if item.get('framework'):
                args['framework'] = item['framework']
            found = call(**args)
            top = found.get('candidates', [])[:3]
            first = top[0] if top else None
            expected, answer = item['expected'], item['answer']
            first_correct = bool(expected and first and first['session'] == expected)
            direct = False
            if first_correct:
                for lane in ('hit', 'semantic'):
                    hit = first.get(lane) or {}
                    if not hit.get('reference'):
                        continue
                    text = call(op='evidence', session=expected, reference=hit['reference']).get('text', '')
                    direct |= answer in text and text.startswith(hit['quote'], hit['offset'])
            fallback = False
            if first_correct and not direct:
                transcript = call(op='transcript', session=expected)
                fallback = any(answer in turn['markdown'] for turn in transcript['turns'])
            got = [c['session'] for c in top]
            row = dict(index=index, id=item['id'], kind=item['kind'], query=item['query'], scope=item.get('scope'),
                       framework=item.get('framework'), expected=expected, got=got, first_correct=first_correct,
                       top3=bool(expected and expected in got), silent=not top,
                       direct_readable=direct, fallback_readable=fallback, readable=direct or fallback,
                       status=found.get('status'), total=found.get('total'), semantic_error=found.get('semantic_error', ''),
                       confidence=found.get('confidence'), abstained=found.get('abstained'),
                       rejected=found.get('rejected'), signals=found.get('confidence_signals'),
                       first_confidence=(first or {}).get('semantic', {}).get('score') if first else None)
            if expected:
                row['miss'] = not first_correct
                row['wrong_first'] = bool(top) and not first_correct
            else:
                row['false_positive'] = bool(top)
                row['abstained_negative'] = bool(found.get('abstained'))
            rows.append(row)

    positives = [r for r in rows if r['expected']]
    negatives = [r for r in rows if not r['expected']]
    first_correct = sum(r['first_correct'] for r in positives)
    direct = sum(r['direct_readable'] for r in positives)
    fallback = sum(r['fallback_readable'] for r in positives)
    readable = sum(r['readable'] for r in positives)
    top3 = sum(r['top3'] for r in positives)
    miss = sum(r['miss'] for r in positives)
    silent = sum(r['silent'] for r in positives)
    wrong_first = sum(r['wrong_first'] for r in positives)
    false_positive = sum(r['false_positive'] for r in negatives)
    abstained_negatives = sum(r['abstained_negative'] for r in negatives)
    missed_first_correct = first_correct - direct

    def rate(count, whole):
        return round(count / whole, 4) if whole else 0.0

    def by_kind(kind):
        pos = [r for r in positives if r['kind'] == kind]
        neg = [r for r in negatives if r['kind'] == kind]
        return dict(positives=len(pos), negatives=len(neg),
                    first_correct=sum(r['first_correct'] for r in pos),
                    direct_readable=sum(r['direct_readable'] for r in pos),
                    fallback_readable=sum(r['fallback_readable'] for r in pos),
                    miss=sum(r['miss'] for r in pos),
                    false_positive=sum(r['false_positive'] for r in neg))

    metrics = dict(
        positives=len(positives), negatives=len(negatives),
        first_correct=first_correct, first_correct_rate=rate(first_correct, len(positives)),
        direct_readable=direct, direct_readable_rate=rate(direct, len(positives)),
        direct_given_first_correct_rate=rate(direct, first_correct),
        fallback_readable=fallback, fallback_readable_rate=rate(fallback, len(positives)),
        fallback_given_direct_missed_rate=rate(fallback, missed_first_correct),
        readable=readable, readable_rate=rate(readable, len(positives)),
        top3=top3, top3_rate=rate(top3, len(positives)),
        miss=miss, miss_rate=rate(miss, len(positives)),
        silent_positives=silent, wrong_first=wrong_first,
        false_positive=false_positive, false_positive_rate=rate(false_positive, len(negatives)),
        abstained_negatives=abstained_negatives,
        abstained_negative_rate=rate(abstained_negatives, len(negatives)),
        rejected_candidates_total=sum(r['rejected'] or 0 for r in rows),
    )
    kinds = {}
    for kind in dict.fromkeys(r['kind'] for r in rows):
        kinds[kind] = by_kind(kind)
    return dict(mode=mode, questions=len(rows), sessions=len(retrieval_sets.SESSIONS), encoded=None, metrics=metrics,
                by_kind=kinds, rows=rows)


def run_child(python, version, mode, model):
    command = [python, '-B', '-X', 'utf8', str(HERE.parent / 'scripts/isolated.py')]
    if model and mode == 'model':
        command += ['--model', str(model)]
    command += ['--', python, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--child',
                '--repo', str(version), '--mode', mode]
    done = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace')
    line = next((x for x in done.stdout.splitlines() if x.startswith('RESULT ')), None)
    if not line:
        raise RuntimeError(f'{mode} child failed: ' + (done.stdout + done.stderr)[-2000:])
    return json.loads(line[7:])


def print_mode(label, mode, result):
    metrics = result['metrics']
    print(f"{label:8} {mode:9} answers={metrics['first_correct']}/{metrics['positives']} "
          f"direct={metrics['direct_readable']}/{metrics['positives']} fallback={metrics['fallback_readable']} "
          f"readable={metrics['readable']}/{metrics['positives']} miss={metrics['miss']} "
          f"false_pos={metrics['false_positive']}/{metrics['negatives']} "
          f"abstained_neg={metrics['abstained_negatives']} rejected={metrics['rejected_candidates_total']}")
    for row in result['rows']:
        if row['expected']:
            if not row['first_correct']:
                print(f"    MISS {row['id']} {row['kind']} {row['query']!r} expected={row['expected']} got={row['got']}")
            elif not row['readable']:
                print(f"    UNREADABLE {row['id']} {row['query']!r} got={row['got']} direct={row['direct_readable']} fallback={row['fallback_readable']}")
        elif row['false_positive']:
            print(f"    FALSE_POS {row['id']} {row['kind']} {row['query']!r} got={row['got']} confidence={row['confidence']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--current', default=str(HERE.parent), help='source tree evaluated as current')
    parser.add_argument('--baseline', help='optional source tree evaluated as baseline')
    parser.add_argument('--model', type=Path, help='verified local MiniLM folder for the model mode')
    parser.add_argument('--modes', default=None, help='comma list; default keyword,simulated plus model when --model is given')
    parser.add_argument('--out', type=Path, help='write the JSON report here')
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--repo', help=argparse.SUPPRESS)
    parser.add_argument('--mode', default='keyword', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        result = evaluate(str(Path(args.repo).resolve()), args.mode)
        print('RESULT ' + json.dumps(result, ensure_ascii=False))
        return
    modes = [m.strip() for m in args.modes.split(',')] if args.modes else ['keyword', 'simulated'] + (['model'] if args.model else [])
    python = sys.executable
    versions = {}
    for label, folder in (('baseline', args.baseline), ('current', args.current)):
        if not folder:
            continue
        folder = str(Path(folder).resolve(strict=True))
        version = json.loads(Path(folder, 'package.json').read_text(encoding='utf-8'))['version']
        versions[label] = dict(repo=folder, version=version, modes={})
        for mode in modes:
            result = run_child(python, folder, mode, args.model)
            versions[label]['modes'][mode] = result
            print_mode(label, mode, result)
    report = dict(created=time.strftime('%Y-%m-%dT%H:%M:%S%z'), set='benchmarks/retrieval_sets.py',
                  sessions=len(retrieval_sets.SESSIONS), positives=sum(1 for q in retrieval_sets.QUESTIONS if q['expected']),
                  negatives=sum(1 for q in retrieval_sets.QUESTIONS if not q['expected']), modes=modes,
                  versions=versions)
    if len(versions) == 2:
        comparison = {}
        for mode in modes:
            old = versions['baseline']['modes'][mode]['metrics']
            new = versions['current']['modes'][mode]['metrics']
            keys = ('first_correct', 'direct_readable', 'fallback_readable', 'readable', 'miss', 'false_positive')
            comparison[mode] = {key: dict(before=old[key], after=new[key]) for key in keys}
        report['comparison'] = comparison
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8', newline='\n')
    if comparison := report.get('comparison'):
        print('comparison:')
        for mode, values in comparison.items():
            print('  ', mode, ' '.join(f"{k}:{v['before']}->{v['after']}" for k, v in values.items()))


if __name__ == '__main__':
    main()
