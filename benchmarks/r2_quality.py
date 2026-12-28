"""Child-side probes for the R2 benchmark. Each function runs in a process isolated by scripts/isolated.py."""
from contextlib import closing
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

import r2_dataset


def _tree_path(tree):
    tree = str(Path(tree).resolve())
    if not sys.path or sys.path[0] != tree:
        sys.path.insert(0, tree)
    return tree


def simulate(minilm):
    """Fixed hashed character pairs: checks fusion/selection only; no semantic claim."""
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


def modelcheck(tree):
    """Hashes against this tree's fetch_minilm.FILES, then load the encoder and encode a probe."""
    _tree_path(tree)
    import fetch_minilm
    import minilm

    folder = minilm.model_folder()
    files, checks = [], []
    for name, expected in fetch_minilm.FILES.items():
        path = folder / Path(name).name
        actual = fetch_minilm.checksum(path) if path.is_file() else None
        files.append(dict(name=Path(name).name, path=str(path), exists=path.is_file(),
                          bytes=path.stat().st_size if path.is_file() else None, sha256=actual, expected=expected,
                          matches=actual == expected))
    out = dict(tree=str(Path(tree).resolve()), model_folder=str(folder),
               expected={Path(k).name: v for k, v in fetch_minilm.FILES.items()},
               files=files, hashes_ok=all(f['matches'] for f in files), encoder_ok=False, error=None)
    if not out['hashes_ok']:
        out['error'] = 'model files missing or SHA-256 mismatch'
        return out
    try:
        import numpy as np
        tokenizer, session = minilm.encoder(folder)
        inputs = [dict(name=i.name, shape=list(i.shape), type=i.type) for i in session.get_inputs()]
        outputs = [dict(name=i.name, shape=list(i.shape), type=i.type) for i in session.get_outputs()]
        vectors = minilm.embed(['模型自检', 'semantic validation probe'])
        out.update(encoder_ok=True, embed_shape=list(vectors.shape), embed_dim=int(vectors.shape[-1]),
                   all_finite=bool(np.isfinite(vectors).all()),
                   norms=[round(float(n), 6) for n in np.linalg.norm(vectors, axis=1)],
                   inputs=inputs, outputs=outputs,
                   input_names=[i['name'] for i in inputs], output_names=[i['name'] for i in outputs],
                   tokenizer_class=type(tokenizer).__name__,
                   tokenizer_vocab=tokenizer.get_vocab_size(),
                   tokenizer_probe_tokens=len(tokenizer.encode('模型自检').ids),
                   onnxruntime=getattr(__import__('onnxruntime'), '__version__', None))
        if out['embed_dim'] != 384 or out['embed_shape'][0] != 2 or not out['all_finite']:
            raise ValueError(f'embed shape/dimension not as expected: {out["embed_shape"]}')
        if 'input_ids' not in out['input_names'] or 'attention_mask' not in out['input_names']:
            raise ValueError('encoder inputs missing input_ids/attention_mask')
    except Exception as exc:
        out.update(encoder_ok=False, error=f'{type(exc).__name__}: {exc}'[:500])
    return out


def _instrument(minilm):
    """Count semantic-lane attempts and real encoder calls without touching production code."""
    stats = dict(embed_calls=0, embed_texts=0, retrieve_calls=0, retrieve_reasons=0)
    original_embed = getattr(minilm, 'embed', None)
    original_retrieve = getattr(minilm, 'retrieve', None)
    if original_embed is not None:
        def counted_embed(texts):
            stats['embed_calls'] += 1
            stats['embed_texts'] += len(texts)
            return original_embed(texts)
        minilm.embed = counted_embed
    if original_retrieve is not None:
        def counted_retrieve(*args, **kwargs):
            stats['retrieve_calls'] += 1
            result = original_retrieve(*args, **kwargs)
            if isinstance(result, tuple) and len(result) >= 2 and result[1]:
                stats['retrieve_reasons'] += 1
            return result
        minilm.retrieve = counted_retrieve
    return stats, bool(original_embed is not None), bool(original_retrieve is not None)


def _clear_query_cache(minilm):
    cache = getattr(minilm, 'query_vector', None)
    clear = getattr(cache, 'cache_clear', None)
    if clear:
        clear()


def quality(tree, mode):
    """Store the labelled sessions, build the requested index and answer every question twice (default/scoped)."""
    _tree_path(tree)
    import memory
    import minilm
    home = Path(os.environ['HOME'])
    if mode == 'simulated':
        folder = home / 'fixed-model'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'model_quantized.onnx').write_bytes(b'placeholder')
        os.environ['AGENT_MEMORY_MODEL_DIR'] = str(folder)
        simulate(minilm)
    scoped_supported = True
    try:
        scoped_supported = 'scope' in inspect.signature(__import__('session_search').ranked).parameters
    except Exception:
        scoped_supported = True
    stats, embedded, retrieved = _instrument(minilm)
    built, build_error = None, None
    with closing(memory.connect(home / 'quality/history-v1.sqlite')) as db:
        call = lambda **args: memory.dispatch(args, db, home / 'none')
        for sid, cwd, title, day, turns in r2_dataset.SESSIONS:
            messages, tools, updated = r2_dataset.rows(turns, day)
            memory.store_external(db, sid.replace(':', '://', 1), '1', sid, cwd, title, updated, messages or None, tools)
        try:
            built = minilm.build(db) if mode != 'keyword' else None
        except Exception as exc:
            build_error = f'{type(exc).__name__}: {exc}'[:500]
        try:
            coverage = minilm.coverage(db)
        except Exception as exc:
            coverage = dict(error=f'{type(exc).__name__}: {exc}'[:500])
        if mode == 'model' and not build_error:
            if not built or built.get('error') or not built.get('encoded') or coverage.get('indexed') != coverage.get('total'):
                build_error = (built or {}).get('error') or f'incomplete model build: {built} / {coverage}'
        db_counts = {}
        try:
            for sql, key in (("SELECT count(*) FROM catalog_v5", 'catalog_sources'),
                             ("SELECT count(*) FROM full_sources WHERE stamp IS NOT NULL", 'full_sources_complete'),
                             ("SELECT count(*) FROM full_vectors", 'full_vectors'),
                             ("SELECT count(*) FROM full_passages", 'full_passages')):
                try:
                    db_counts[key] = db.execute(sql).fetchone()[0]
                except Exception:
                    db_counts[key] = None
        except Exception:
            pass

        def run(scoped):
            for k in stats:
                stats[k] = 0
            _clear_query_cache(minilm)
            rows, errors, started = [], [], time.perf_counter()
            transcripts = {}

            def transcript_contains(sid, answer):
                if not sid or not answer:
                    return False
                if sid not in transcripts:
                    try:
                        transcripts[sid] = '\n'.join(t.get('markdown', '') for t in call(op='transcript', session=sid)['turns'])
                    except Exception:
                        transcripts[sid] = ''
                return answer in transcripts[sid]

            for q in r2_dataset.QUESTIONS:
                args = dict(op='pair_search', query=q['query'])
                if q['source']:
                    args['framework'] = q['source']
                applied = bool(scoped and q['project'])
                if applied:
                    args['scope'] = {'cwd': [q['project']]}
                row = dict(id=q['id'], kind=q['kind'], query=q['query'], project=q['project'], expected=q['expected'],
                           answer=q['answer'], source=q['source'], tags=list(q['tags']),
                           cross_project=q['cross_project'], scope_applied=applied)
                try:
                    found = call(**args)
                except Exception as exc:
                    row.update(error=f'{type(exc).__name__}: {exc}'[:500], top=[], first_correct=False, top3=False,
                               readable=False, silent=None, foreign_results=0, foreign_top1=False,
                               status='error', total=None, semantic_top=False, semantic_any=False, semantic_score=None,
                               semantic_error='', confidence=None, abstained=None, low_confidence=None, rejected=None,
                               confidence_signals=None, full_session_contains_answer=None, fallback=False,
                               top3_fallback=False)
                    rows.append(row)
                    errors.append(dict(id=q['id'], query=q['query'], error=row['error']))
                    continue
                top = (found.get('candidates') or [])[:3]
                first = top[0] if top else None
                first_ok = bool(q['expected'] and first and first['session'] == q['expected'])
                readable = False
                if first_ok:
                    for lane in ('hit', 'semantic'):
                        hit = first.get(lane) or {}
                        if hit.get('reference'):
                            try:
                                text = call(op='evidence', session=q['expected'], reference=hit['reference']).get('text', '')
                            except Exception:
                                text = ''
                            readable |= bool(q['answer'] and q['answer'] in text and
                                             text.startswith(hit.get('quote', ''), hit.get('offset', 0)))
                    if q['kind'] == 'title' and not readable:
                        try:
                            readable = any(q['answer'] and q['answer'] in t['markdown']
                                           for t in call(op='transcript', session=q['expected'])['turns'])
                        except Exception:
                            pass
                foreign = sum(1 for c in top if q['project'] and (c.get('project') or '') != q['project'])
                foreign_first = bool(q['project'] and first and (first.get('project') or '') != q['project'])
                semantic = (first or {}).get('semantic') or {}
                top3_ok = bool(q['expected'] and q['expected'] in [c.get('session') for c in top])
                full_contains = transcript_contains(q['expected'], q['answer']) if q['expected'] else None
                row.update(status=found.get('status'), total=found.get('total'),
                           top=[c.get('session') for c in top],
                           top_projects=[c.get('project') for c in top],
                           first_correct=first_ok, top3=top3_ok,
                           readable=bool(readable), silent=(not top) if q['expected'] is None else None,
                           full_session_contains_answer=full_contains,
                           fallback=bool(first_ok and not readable and full_contains),
                           top3_fallback=bool(top3_ok and not readable and full_contains),
                           foreign_results=foreign, foreign_top1=foreign_first,
                           semantic_top=bool(semantic), semantic_any=any('semantic' in c for c in top),
                           semantic_score=semantic.get('score'), semantic_error=found.get('semantic_error') or '',
                           confidence=found.get('confidence'), abstained=found.get('abstained'),
                           low_confidence=found.get('low_confidence'), rejected=found.get('rejected'),
                           confidence_signals=found.get('confidence_signals'))
                rows.append(row)
            only_project = [r for r in rows if r['project']]
            return dict(rows=rows, seconds=round(time.perf_counter() - started, 3), errors=errors,
                        stats=dict(stats), embedded=embedded, retrieved=retrieved,
                        semantic_scored_rows=sum(1 for r in rows if r['semantic_any']),
                        semantic_top_rows=sum(1 for r in rows if r['semantic_top']),
                        semantic_error_rows=sum(1 for r in rows if r['semantic_error']),
                        abstained_rows=sum(1 for r in rows if r.get('abstained') is True),
                        scope_applied=sum(1 for r in rows if r['scope_applied']))

        default = run(False) if not build_error or mode != 'model' else None
        scoped = run(True) if scoped_supported and (not build_error or mode != 'model') else None
        if mode == 'model' and build_error:
            return dict(tree=str(Path(tree).resolve()), mode=mode, status='invalid', error=build_error,
                        build=built, coverage=coverage, db=db_counts, scoped_supported=scoped_supported,
                        groups=None)
        return dict(tree=str(Path(tree).resolve()), mode=mode, status='ok', build=built, coverage=coverage,
                    db=db_counts, scoped_supported=scoped_supported,
                    instrument=dict(embedded=embedded, retrieved=retrieved),
                    groups=dict(default=default, scoped=scoped))


def _evaluate_change(got, expected):
    sections = ('current', 'superseded', 'pending', 'done', 'conflicts')
    expected = {k: sorted(set(expected.get(k, []))) for k in sections}
    got = {k: sorted(set(got.get(k, []))) for k in sections}
    omitted = {k: sorted(set(expected[k]) - set(got[k])) for k in sections if expected[k]}
    all_expected, all_got = set(), set()
    for k in sections:
        all_expected.update(expected[k])
        all_got.update(got[k])
    missing = sorted(all_expected - all_got)
    misplaced = []
    for k in sections:
        for value in sorted(set(expected[k]) - set(got[k])):
            elsewhere = [s for s in sections if s != k and value in got[s]]
            misplaced.append(dict(value=value, expected=k, found_in=elsewhere))
    return dict(expected={k: expected[k] for k in sections}, got={k: got[k] for k in sections},
                ok=(got['current'] == expected['current'] and got['done'] == expected['done'] and
                    got['superseded'] == expected['superseded'] and got['conflicts'] == expected['conflicts'] and
                    set(expected['pending']) <= set(got['pending'])),
                omitted=omitted, missing_everywhere=missing, misplaced=misplaced,
                old_as_current=sorted(set(got['current']) - set(expected['current'])),
                current_missing=sorted(set(expected['current']) - set(got['current'])))


def changes(tree):
    """Requirement ledger, including failed-tool / weak-tool recovery cases."""
    _tree_path(tree)
    import memory
    home = Path(os.environ['HOME'])
    has_handoff = Path(tree, 'handoff.py').exists()
    report = []
    for case in r2_dataset.CHANGES:
        name, chats, query, expected, tags = case['name'], case['chats'], case['query'], case['expected'], case['tags']
        with closing(memory.connect(home / f'changes/{name}/history-v1.sqlite')) as db:
            call = lambda **args: memory.dispatch(args, db, home / 'none')
            for sid, day, turns in chats:
                messages, tools, updated = r2_dataset.rows(turns, day)
                cwd = 'F:/别人/同名课题' if sid.endswith(':other') else 'E:/课题/同名课题'
                memory.store_external(db, sid.replace(':', '://', 1), '1', sid, cwd, name, updated, messages, tools)
            row = dict(name=name, tags=list(tags), query=query)
            sides = [sid for sid, _, _ in chats]
            if expected.get('superseded') and len(sides) == 2 and sides[0] != sides[1] and chats[0][2][0][0] == 'u' and chats[1][2][0][0] == 'u':
                try:
                    pairs = call(op='pair_compare', a=sides[0], b=sides[1], query=query)['changes']
                    old, new = chats[0][2][0][1:], chats[1][2][0][1:]
                    row['both_quotes'] = any(p.get('before') and p['before'].get('quote') == old and
                                             p.get('after') and p['after'].get('quote') == new for p in pairs)
                except Exception as exc:
                    row['both_quotes'] = False
                    row['pair_compare_error'] = f'{type(exc).__name__}: {exc}'[:300]
            if has_handoff:
                selected = [s for s in sides if not s.endswith(':other')]
                try:
                    draft = call(op='handoff', query=query, sessions=selected, mode='full')
                    got = {k: sorted({v for item in draft['sections'][k] for v in item['values']})
                           for k in ('current', 'superseded', 'pending', 'done', 'conflicts')}
                    row.update(_evaluate_change(got, expected))
                    row.update(chars=draft.get('chars'), tokens=draft.get('tokens'),
                               tokens_estimate=r2_dataset.estimate_tokens(draft.get('markdown', '')),
                               tokens_match=draft.get('tokens') == r2_dataset.estimate_tokens(draft.get('markdown', '')),
                               handoff_status=draft.get('status'))
                except Exception as exc:
                    row.update(ok=False, error=f'{type(exc).__name__}: {exc}'[:500], got={}, omitted={},
                               missing_everywhere=sorted({v for s in expected.values() for v in s}),
                               misplaced=[], old_as_current=[], current_missing=sorted(expected.get('current', [])))
            else:
                row.update(ok=False, both_quotes=row.get('both_quotes', False))
            report.append(row)
    asked = [r for r in report if 'both_quotes' in r]
    out = dict(cases=len(report), handoff_available=has_handoff,
               change_cases=len(asked), change_with_both_quotes=sum(bool(r.get('both_quotes')) for r in asked),
               rows=report)
    if has_handoff:
        expected_pairs = [(r['name'], k, v) for r in report for k, values in r.get('expected', {}).items() for v in values]
        in_expected = sum(1 for name, k, v in expected_pairs if v in r_by_name(report)[name]['got'].get(k, []))
        current_expected = [(r['name'], v) for r in report for v in r.get('expected', {}).get('current', [])]
        current_in = sum(1 for name, v in current_expected if v in r_by_name(report)[name]['got'].get('current', []))
        recovery = [r for r in report if 'recovery' in r.get('tags', [])]
        out.update(
            correct=sum(bool(r.get('ok')) for r in report),
            key_requirements=dict(expected_occurrences=len(expected_pairs), in_expected_section=in_expected,
                                  omitted_everywhere=sum(len(r.get('missing_everywhere', [])) for r in report),
                                  misplaced=sum(len(r.get('misplaced', [])) for r in report),
                                  current_expected=len(current_expected), current_present=current_in,
                                  current_missing=sum(len(r.get('current_missing', [])) for r in report),
                                  old_or_unconfirmed_as_current=sum(len(r.get('old_as_current', [])) for r in report),
                                  details=[dict(name=r['name'], missing=r.get('missing_everywhere', []),
                                                misplaced=r.get('misplaced', []), old_as_current=r.get('old_as_current', []))
                                           for r in report if r.get('missing_everywhere') or r.get('misplaced') or r.get('old_as_current')]),
            error_recovery=dict(cases=len(recovery), correct=sum(bool(r.get('ok')) for r in recovery),
                                failed_or_weak_marked_done=sum(
                                    1 for r in recovery
                                    if set(r.get('got', {}).get('done', [])) - set(r.get('expected', {}).get('done', []))),
                                false_done_values=[dict(name=r['name'], done=sorted(set(r.get('got', {}).get('done', [])) -
                                                                                    set(r.get('expected', {}).get('done', []))))
                                                   for r in recovery
                                                   if set(r.get('got', {}).get('done', [])) - set(r.get('expected', {}).get('done', []))],
                                details=[dict(name=r['name'], ok=bool(r.get('ok')), expected=r.get('expected'), got=r.get('got'),
                                              omitted=r.get('omitted')) for r in recovery]),
            tokens=dict(total_chars=sum(r.get('chars') or 0 for r in report),
                        total_tokens=sum(r.get('tokens') or 0 for r in report),
                        estimate_matches=all(r.get('tokens_match') for r in report if 'tokens_match' in r),
                        formula='ceil(0.6*cjk + 0.3*other)'),
            failures=[{k: r.get(k) for k in ('name', 'tags', 'query', 'expected', 'got', 'omitted', 'missing_everywhere',
                                             'misplaced', 'old_as_current', 'current_missing', 'error') if r.get(k) is not None}
                      for r in report if not r.get('ok')])
    else:
        out['failures'] = [dict(name=r['name'], both_quotes=False) for r in asked if not r.get('both_quotes')]
    return out


def r_by_name(report):
    return {r['name']: r for r in report}


def continuation(tree):
    """Old search+select payload vs handoff draft on the same sessions and query, same token estimator."""
    _tree_path(tree)
    import memory
    home = Path(os.environ['HOME'])
    tokenizer = None
    try:
        from tokenizers import Tokenizer
        model_folder = Path(os.environ.get('AGENT_MEMORY_MODEL_DIR', ''))
        tokenizer_file = model_folder / 'tokenizer.json'
        if tokenizer_file.is_file():
            tokenizer = Tokenizer.from_file(str(tokenizer_file))
            tokenizer.no_truncation()
            tokenizer.no_padding()
    except Exception:
        tokenizer = None

    def tokens(text):
        if tokenizer is None:
            return None
        try:
            return len(tokenizer.encode(text).ids)
        except Exception:
            return None

    tasks = []
    for task in r2_dataset.CONTINUATION:
        name, query, selected = task['name'], task['query'], task['sessions']
        with closing(memory.connect(home / f'cont/{name}/history-v1.sqlite')) as db:
            call = lambda **args: memory.dispatch(args, db, home / 'none')
            for sid, day, turns in task['chats']:
                messages, tools, updated = r2_dataset.rows(turns, day)
                memory.store_external(db, sid.replace(':', '://', 1), '1', sid, task['project'], name, updated, messages, tools)
            chat_id = f'r2-{name}'
            row = dict(name=name, query=query, sessions=selected, project=task['project'], expected=task['expected'])
            try:
                search = call(op='search', chat=chat_id, query=query)
                numbers = [c['number'] for c in search.get('candidates', []) if c['session'] in selected]
                selects = [call(op='select', chat=chat_id, number=n) for n in numbers]
                tool_text = json.dumps(search, ensure_ascii=False) + ''.join(json.dumps(s, ensure_ascii=False) for s in selects)
                row['tool_path'] = dict(continued_sessions=len(numbers), missing_sessions=[s for s in selected if s not in
                                         [c['session'] for c in search.get('candidates', [])]],
                                        chars=len(tool_text), tokens_estimate=r2_dataset.estimate_tokens(tool_text),
                                        tokens_tokenizer=tokens(tool_text),
                                        search_json_chars=len(json.dumps(search, ensure_ascii=False)),
                                        continue_json_chars=sum(len(json.dumps(s, ensure_ascii=False)) for s in selects))
                row['tool_text'] = tool_text
            except Exception as exc:
                row['tool_path'] = dict(error=f'{type(exc).__name__}: {exc}'[:500])
            for mode in ('brief', 'full'):
                try:
                    draft = call(op='handoff', query=query, sessions=selected, mode=mode)
                    got = {k: sorted({v for item in draft['sections'][k] for v in item['values']})
                           for k in ('current', 'superseded', 'pending', 'done', 'conflicts')}
                    want = task['expected'].get(mode, {})
                    omitted = {k: sorted(set(want.get(k, [])) - set(got.get(k, []))) for k in want}
                    row[mode] = dict(status=draft.get('status'), chars=draft.get('chars'), tokens=draft.get('tokens'),
                                     tokens_estimate=r2_dataset.estimate_tokens(draft.get('markdown', '')),
                                     tokens_tokenizer=tokens(draft.get('markdown', '')),
                                     tokens_match=draft.get('tokens') == r2_dataset.estimate_tokens(draft.get('markdown', '')),
                                     got=got, expected=want, omitted=omitted,
                                     omitted_count=sum(len(v) for v in omitted.values()),
                                     markdown=draft.get('markdown', ''))
                except Exception as exc:
                    row[mode] = dict(error=f'{type(exc).__name__}: {exc}'[:500], got={}, omitted={}, omitted_count=None)
            tasks.append(row)

    tool_tokens = sum((t.get('tool_path') or {}).get('tokens_estimate') or 0 for t in tasks)
    brief_tokens = sum((t.get('brief') or {}).get('tokens_estimate') or 0 for t in tasks)
    full_tokens = sum((t.get('full') or {}).get('tokens_estimate') or 0 for t in tasks)
    tool_tok = sum((t.get('tool_path') or {}).get('tokens_tokenizer') or 0 for t in tasks) if tokenizer else None
    brief_tok = sum((t.get('brief') or {}).get('tokens_tokenizer') or 0 for t in tasks) if tokenizer else None
    full_tok = sum((t.get('full') or {}).get('tokens_tokenizer') or 0 for t in tasks) if tokenizer else None
    expected_brief = sum(len(v) for t in tasks for v in t['expected'].get('brief', {}).values())
    expected_full = sum(len(v) for t in tasks for v in t['expected'].get('full', {}).values())
    brief_missing = sum((t.get('brief') or {}).get('omitted_count') or 0 for t in tasks)
    full_missing = sum((t.get('full') or {}).get('omitted_count') or 0 for t in tasks)
    return dict(status='ok', tasks=tasks,
                tokenizer=dict(available=tokenizer is not None, name='paraphrase-multilingual-MiniLM-L12-v2 tokenizer' if tokenizer else None),
                formula='handoff estimate: ceil(0.6*cjk_chars + 0.3*other_chars)',
                totals=dict(tool_tokens_estimate=tool_tokens, brief_tokens_estimate=brief_tokens,
                            full_tokens_estimate=full_tokens,
                            brief_over_tool=round(brief_tokens / tool_tokens, 3) if tool_tokens else None,
                            full_over_tool=round(full_tokens / tool_tokens, 3) if tool_tokens else None,
                            tool_tokens_tokenizer=tool_tok, brief_tokens_tokenizer=brief_tok, full_tokens_tokenizer=full_tok),
                omissions=dict(brief_expected=expected_brief, brief_omitted=brief_missing,
                               full_expected=expected_full, full_omitted=full_missing),
                tokens_match=all(t.get(m) and t[m].get('tokens_match') for t in tasks for m in ('brief', 'full')))


def error_probe(tree, mode):
    """Missing / corrupt / failing-encoder runs must report the error and never expose semantic scores."""
    _tree_path(tree)
    import memory
    import minilm
    home = Path(os.environ['HOME'])
    with closing(memory.connect(home / f'probes/{mode}/history-v1.sqlite')) as db:
        call = lambda **args: memory.dispatch(args, db, home / 'none')
        for sid, cwd, title, day, turns in r2_dataset.SESSIONS[:2]:
            messages, tools, updated = r2_dataset.rows(turns, day)
            memory.store_external(db, sid.replace(':', '://', 1), '1', sid, cwd, title, updated, messages or None, tools)
        if mode == 'encode_failure':
            def boom(texts):
                raise RuntimeError('synthetic encode failure (benchmark fault injection)')
            minilm.embed = boom
            _clear_query_cache(minilm)
        build, build_error = None, None
        try:
            build = minilm.build(db)
        except Exception as exc:
            build_error = f'{type(exc).__name__}: {exc}'[:500]
        queries = []
        for query in ('库仑效率', '最后要交什么格式'):
            try:
                found = call(op='pair_search', query=query)
                candidates = found.get('candidates') or []
                semantic_candidates = sum(1 for c in candidates if 'semantic' in c or 'semantic' in (c.get('others') or []))
                queries.append(dict(query=query, status=found.get('status'), total=found.get('total'),
                                    semantic_candidates=semantic_candidates,
                                    semantic_error=found.get('semantic_error') or '',
                                    keyword_candidates=len(candidates)))
            except Exception as exc:
                queries.append(dict(query=query, error=f'{type(exc).__name__}: {exc}'[:500], semantic_error='',
                                    semantic_candidates=0))
        error = build_error or (build or {}).get('error') or 'no error reported'
        encoded = (build or {}).get('encoded')
        reported = bool(build_error or (build or {}).get('error'))
        no_fabricated = reported and encoded in (0, None) and \
                        all(q.get('semantic_candidates', 0) == 0 and q.get('semantic_error') for q in queries)
        return dict(tree=str(Path(tree).resolve()), mode=mode, model_folder=str(minilm.model_folder()),
                    build=build, build_error=build_error, encoded=encoded, queries=queries,
                    error=error, no_fabricated_scores=bool(no_fabricated))


def vocab(tree, mode):
    """Personal-vocabulary off/on on the same questions, same built sessions, same scope.

    Availability is detected dynamically: trees without a ``vocab`` op (0.10.0) report not_available and the
    parent marks the contrast pending, never scoring it.  On a supporting tree the script confirms the
    synthetic abbreviation relations (short -> long only) and then compares enhance=false with enhance=true.
    """
    _tree_path(tree)
    import memory
    home = Path(os.environ['HOME'])
    result = dict(tree=str(Path(tree).resolve()), mode=mode, available=False)
    with closing(memory.connect(home / 'vocab/history-v1.sqlite')) as db:
        call = lambda **args: memory.dispatch(args, db, home / 'none')
        try:
            listing = call(op='vocab', status='all', limit=500)
        except Exception as exc:
            return dict(result, status='not_available', error=f'{type(exc).__name__}: {exc}'[:300])
        if not isinstance(listing, dict) or listing.get('ok') is False:
            return dict(result, status='not_available', error='vocab op did not return a listing')
        for sid, cwd, title, day, turns in r2_dataset.VOCAB_SESSIONS:
            messages, tools, updated = r2_dataset.rows(turns, day)
            memory.store_external(db, sid.replace(':', '://', 1), '1', sid, cwd, title, updated, messages or None, tools)
        built, coverage = None, None
        if mode == 'model':
            import minilm
            built = minilm.build(db)
            coverage = minilm.coverage(db)
            if not built or built.get('error') or not built.get('encoded') or coverage.get('indexed') != coverage.get('total'):
                return dict(result, status='invalid', error=(built or {}).get('error') or f'incomplete vocab model build: {built} / {coverage}',
                            build=built, coverage=coverage)
        listing = call(op='vocab', status='all', limit=500)
        relations = listing.get('relations') or []
        wanted = {('ce', '库仑效率'), ('ce', '辅助电极'), ('als', '自适应基线拟合'),
                  ('als', '运动神经元病'), ('sem', '扫描电子显微镜')}
        confirmed, missing = [], []
        seen = set()
        for rel in relations:
            short = str(rel.get('short') or rel.get('short_surface') or rel.get('short_norm') or '').strip()
            long = str(rel.get('long') or rel.get('long_surface') or rel.get('long_norm') or '').strip()
            match = next((pair for pair in wanted if pair[0] == short.casefold() and
                          (pair[1] == long or pair[1] in long)), None)
            if not match or match in seen:
                continue
            seen.add(match)
            try:
                if str(rel.get('status')) != 'confirmed':
                    call(op='vocab_decide', kind='relation', id=rel['id'], action='confirm', direction='short_to_long')
                confirmed.append(dict(short=short, long=long, id=rel.get('id'), group=rel.get('group'), cwd=rel.get('cwd')))
            except Exception as exc:
                missing.append(dict(short=short, long=long, error=f'{type(exc).__name__}: {exc}'[:200]))
        for pair in sorted(wanted - seen):
            missing.append(dict(short=pair[0], long=pair[1], error='relation not extracted'))
        try:
            listing = call(op='vocab', status='all', limit=500)
        except Exception:
            pass
        states = {}
        for enabled in (False, True):
            rows = []
            for q in r2_dataset.VOCAB_QUESTIONS:
                args = dict(op='pair_search', query=q['query'], enhance=enabled)
                if q['project']:
                    args['scope'] = {'cwd': [q['project']]}
                row = dict(id=q['id'], kind=q['kind'], query=q['query'], project=q['project'], guard=q['guard'],
                           expected=q['expected'], expected_alias_to=q['expected_alias_to'])
                try:
                    found = call(**args)
                except Exception as exc:
                    row.update(error=f'{type(exc).__name__}: {exc}'[:300], top=[], first_correct=False, readable=False,
                               top3=False, alias_from=[], alias_targets=[], alias_reasons=False, correct_alias=False,
                               mis_expanded=False)
                    rows.append(row)
                    continue
                candidates = found.get('candidates') or []
                top = [c.get('session') for c in candidates[:3]]
                first = candidates[0] if candidates else None
                first_ok = bool(q['expected'] and first and first['session'] == q['expected'])
                readable = False
                if first_ok:
                    for lane in ('hit', 'semantic'):
                        hit = first.get(lane) or {}
                        if hit.get('reference'):
                            try:
                                text = call(op='evidence', session=q['expected'], reference=hit['reference']).get('text', '')
                            except Exception:
                                text = ''
                            readable |= bool(q['answer'] and q['answer'] in text and
                                             text.startswith(hit.get('quote', ''), hit.get('offset', 0)))
                personal = found.get('personalization') or {}
                aliases = personal.get('aliases') or []
                alias_targets = sorted({str(a.get('to')) for a in aliases if a.get('to')})
                alias_from = sorted({str(a.get('from')) for a in aliases if a.get('from')})
                alias_reasons = any('alias' in (c.get('reasons') or []) for c in candidates)
                expected_to = q['expected_alias_to']
                wrong_targets = [target for target in alias_targets if expected_to and target != expected_to]
                mis_expanded = bool(wrong_targets) or (not expected_to and bool(alias_targets or alias_reasons))
                row.update(top=top, first_correct=first_ok, readable=readable,
                           top3=bool(q['expected'] and q['expected'] in top),
                           alias_from=alias_from, alias_targets=alias_targets, alias_reasons=alias_reasons,
                           correct_alias=bool(expected_to and expected_to in alias_targets),
                           mis_expanded=mis_expanded, personalization=personal,
                           semantic_error=found.get('semantic_error') or '', status=found.get('status'),
                           total=found.get('total'))
                rows.append(row)
            states['on' if enabled else 'off'] = rows

    def summarize(rows):
        answerable = [r for r in rows if r.get('expected')]
        return dict(
            queries=len(rows), answerable=len(answerable),
            guard_rows=sum(1 for r in rows if r['kind'] == 'abbrev_guard'),
            first_correct=sum(1 for r in answerable if r.get('first_correct')),
            first_readable=sum(1 for r in answerable if r.get('readable')),
            top3=sum(1 for r in answerable if r.get('top3')),
            first_correct_rate=round(sum(1 for r in answerable if r.get('first_correct')) / len(answerable), 4) if answerable else None,
            first_readable_rate=round(sum(1 for r in answerable if r.get('readable')) / len(answerable), 4) if answerable else None,
            alias_injected_rows=sum(1 for r in rows if r.get('alias_targets') or r.get('alias_reasons')),
            correct_alias_rows=sum(1 for r in rows if r.get('correct_alias')),
            mis_expanded_rows=sum(1 for r in rows if r.get('mis_expanded')),
            mis_expanded_details=[dict(id=r['id'], query=r['query'], project=r['project'], guard=r['guard'],
                                       alias_targets=r.get('alias_targets'), expected_alias_to=r.get('expected_alias_to'))
                                  for r in rows if r.get('mis_expanded')],
            errors=sum(1 for r in rows if r.get('error')))

    off_summary, on_summary = summarize(states['off']), summarize(states['on'])
    comparison = dict(
        basis='same questions, same sessions/index, same scopes; enhance=false vs enhance=true; short_to_long relations only',
        first_correct_gain=on_summary['first_correct'] - off_summary['first_correct'],
        first_readable_gain=on_summary['first_readable'] - off_summary['first_readable'],
        top3_gain=on_summary['top3'] - off_summary['top3'],
        alias_injected_off=off_summary['alias_injected_rows'], alias_injected_on=on_summary['alias_injected_rows'],
        correct_alias_rows_on=on_summary['correct_alias_rows'],
        mis_expanded_off=off_summary['mis_expanded_rows'], mis_expanded_on=on_summary['mis_expanded_rows'],
        guard_rows=on_summary['guard_rows'],
        guard_alias_injected_on=sum(1 for r in states['on'] if r['kind'] == 'abbrev_guard' and
                                    (r.get('alias_targets') or r.get('alias_reasons'))))
    return dict(result, status='ok', available=True, build=built, coverage=coverage,
                settings=listing.get('settings'), vocab_stats=listing.get('stats'),
                confirmed=confirmed, missing=missing,
                states=dict(off=dict(summary=off_summary, rows=states['off']),
                            on=dict(summary=on_summary, rows=states['on'])),
                comparison=comparison)


def dispatch_child(name, tree, mode):
    try:
        if name == 'modelcheck':
            return modelcheck(tree)
        if name == 'quality':
            return quality(tree, mode)
        if name == 'changes':
            return changes(tree)
        if name == 'continuation':
            return continuation(tree)
        if name == 'error_probe':
            return error_probe(tree, mode)
        if name == 'vocab':
            return vocab(tree, mode)
        raise ValueError(f'unknown child {name}')
    except Exception as exc:
        return dict(status='error', error=f'{type(exc).__name__}: {exc}'[:1000], traceback=traceback.format_exc()[-2000:])
