"""Local development page for the panel. Everything in it is invented; a real index is never opened.

python -B -X utf8 scripts/preview.py [--worker [memory.py]] [--port N] [--react DIR]

Without --worker a small built-in backend answers in the shapes of the module contract. With --worker the
real memory.py runs through its worker protocol inside a temporary home with a few synthetic chat logs.
Page parameters: theme=light|dark  width=PIXELS  host=dsh|rail  draft=0|1  strict=1
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ntpath
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

os.environ.setdefault('AGENT_MEMORY_INDEX_DAYS','0')

ROOT = Path(__file__).resolve().parent.parent
COMMON = ROOT / 'vendor' / 'common'
if COMMON.is_dir() and str(COMMON) not in sys.path:
    sys.path.append(str(COMMON))
REACT = Path(os.getenv('ASM_REACT_UMD') or ROOT / '.preview' / 'vendor')
SCRIPTS = ('react.development.js', 'react-dom.development.js')
API = '/api/session-memory.overview'
DAY = 86400000
BEIJING = timezone(timedelta(hours=8))
MINE, SAME_NAME = 'E:/课题/钙钛矿成图', 'F:/别人的课题/钙钛矿成图'
DEEP = 'E:/课题/光电材料/2026-12 第二批样品/光谱拟合与误差传递/分析脚本'
LABELS = {'dsh': 'DeepSeek Harness', 'codex': 'Codex', 'kimi': 'Kimi Code', 'claude': 'Claude Code', 'bohrium': '玻尔 Bohrium',
          'chatgpt': 'ChatGPT', 'zcode': 'ZCode', 'pi': 'Pi'}
# Words a person would expect to reach the same passages. The real backend has a dictionary for this.
MEANING = {'最后要交什么格式': ['格式', 'PNG', 'SVG', 'PDF']}


def render(text):
    try:
        from markdown_it import MarkdownIt
        return MarkdownIt('commonmark', {'html': False}).enable('table').disable('image').render(text)
    except ImportError:
        return '<pre>'+html.escape(text)+'</pre>'


def group_of(cwd, sid, label=None):
    return 'label:'+label if label else 'path:'+ntpath.normcase(ntpath.normpath(cwd)) if cwd else 'session:'+sid


class Fixture:
    """Answers panel requests from invented sessions. Tests change its state and may hold back an answer."""

    def __init__(self, pace=.25):
        self.now, self.pace, self.lock = int(time.time()*1000), pace, threading.RLock()
        self.log, self.failures, self.gates, self.waiting, self.folders, self.categories = [], [], {}, [], [], {}
        self.running, self.revision, self.last_success, self.semantic_error, self.pairs = None, 7, self.now-3600000, '', []
        self.new_report_day = False
        self.sources = {key: dict(source=key, label=label, enabled=True, state='ok', note='', last_success=self.now-3600000, kind='framework')
                        for key, label in LABELS.items()}
        for key in ('zcode', 'pi'):
            self.sources[key].update(state='absent', note='未发现本地目录', last_success=None)
        self.sessions = []
        self.add('kimi:old', MINE, '成图初版', [('user', '先导出 PNG。'), ('assistant', '好的。建议再加一个 PDF，方便投稿系统预览。')], 3)
        self.add('codex:new', MINE, '成图修订', [('user', '改为只交可编辑 SVG，取消 PNG。'), ('assistant', '明白，后续只导出可编辑 SVG。'),
                                             ('user', '要不要也交 PDF？')], 1, [('Write', MINE+'/figure.svg', False), ('Bash', 'python export.py --format svg', None)])
        self.add('claude:noise', SAME_NAME, '成图初版', [('user', '必须交 PNG，格式只要 PNG。')], 2)
        talk = [('user', '🙂🙂 先把第二批样品的光谱拟合整理一下，注意误差传递。\n\n目标是 **R² > 0.99**，并保留原始数据。')]
        for i in range(1, 24):
            talk += [('assistant', f'第 {i} 组拟合完成 🚀，残差见下表。\n\n| 样品 | 峰位 | 半高宽 |\n|---|---|---|\n| S{i} | {780+i} nm | {30+i} meV |\n\n```python\nfit(sample="S{i}", model="voigt")\n```'),
                     ('user', f'第 {i} 组样品的半高宽偏大，请检查基线。')]
        self.add('20261215-long-session', DEEP, '第二批样品光谱拟合与误差传递，含基线校正和重复测量的完整记录', talk, 5,
                 [('Bash', f'python fit.py --sample S{i} --model voigt --output "{DEEP}/结果/第{i}组.csv"', i == 3) for i in range(1, 27)])
        for i in range(18):
            source = ('codex', 'claude', 'kimi', 'dsh')[i % 4]
            sid = f'20261{i:03d}-note' if source == 'dsh' else f'{source}:note-{i}'
            self.add(sid, f'E:/课题/样品记录/批次{i//6+1}', '样品记录' if i in (2, 6) else f'样品记录 {i+1:02d}', [('user', f'样品 {i+1:02d} 的退火温度改到 {100+i} 度。'), ('assistant', '已记录。')], 8+i*3)
        self.add('chatgpt:md-1', '', '投稿要求汇总（导出）', [('document', '# 投稿要求\n图片格式接受 SVG 与 PDF，分辨率至少 300 DPI。')], 12)
        self.add('bohrium:job-1', 'E:/课题/蓝铜光谱', '蓝铜光谱 归档', [('user', '把计算结果整理成表格。'), ('assistant', '已整理。')], 6)
        older = self.add('codex:older-range', MINE, '范围外的旧会话', [('user', '范围测试旧会话 marker')], 75)
        self.sessions.remove(older)
        self.older_sessions = [older]
        self.range_days, self.range_older = 30, 1
        # Index management is invented too: the panel only reads these shapes and posts explicit actions.
        self.paused, self.model_mode, self.model_ready, self.vocab_enabled = False, 'auto', True, True
        self.model_install = None
        self.cleared_sessions = []
        self.vocab_paused, self.vocab_enhance = False, True
        self.vocab_terms = [
            dict(id='ap', term='AP', surface='AP', status='candidate', category='abbrev', sessions=3, frequency={'total': 5}),
            dict(id='sop', term='SOP', surface='SOP', status='candidate', category='abbrev', sessions=2, frequency={'total': 3}),
            dict(id='hplc', term='HPLC', surface='HPLC', status='confirmed', category='abbrev', sessions=6, frequency={'total': 9}),
        ]
        self.vocab_relations = [
            dict(id='rel-ap', short='AP', long='年度计划', status='pending', direction=None, group='', sessions=2),
            dict(id='rel-sop', short='SOP', long='标准作业程序', status='confirmed', direction='both', group='', sessions=3),
        ]

    # -- data ---------------------------------------------------------------------------------------

    def add(self, sid, cwd, title, turns, days, operations=(), waiting=False):
        start = self.now-days*DAY
        messages = [dict(reference=f'{i}.0.{sha256(text.encode()).hexdigest()[:16]}', role=role, text=text, time=start+i*60000)
                    for i, (role, text) in enumerate(turns, 1)]
        item = dict(sid=sid, source=sid.split(':')[0] if ':' in sid else 'dsh', title=title, cwd=cwd, messages=messages, updated=messages[-1]['time'],
                    operations=[dict(tool=t, target=target, time=start+i*1000, reported_error=error) for i, (t, target, error) in enumerate(operations)])
        (self.waiting if waiting else self.sessions).append(item)
        return item

    def session(self, sid):
        item = next((s for s in self.sessions if s['sid'] == sid), None)
        if not item:
            raise ValueError('会话已不在索引中，请刷新后重试')
        return item

    def message(self, sid, text):
        return next(m for m in self.session(sid)['messages'] if text in m['text'])

    def group(self, s):
        return group_of(s['cwd'], s['sid'], self.categories.get((s['source'], s['cwd'] or s['sid'])))

    def empty(self):
        """The state of a first start: nothing was ever read."""
        self.waiting, self.sessions, self.last_success = self.sessions, [], None
        for s in self.sources.values():
            s.update(state='never', last_success=None)

    def changed(self):
        self.revision += 1

    def index(self, frameworks=None):
        wanted = lambda key: not frameworks or key in frameworks
        failed = [dict(source=s['source'], label=s['label'], note=s['note'], last_success=s['last_success'])
                  for s in self.sources.values() if s['enabled'] and s['state'] in ('failed', 'partial') and wanted(s['source'])]
        pending = [dict(source=f['source'], label=f['label']) for f in self.folders if f['state'] == 'never' and wanted(f['source'])]
        state = 'updating' if self.running else 'not_built' if not self.last_success else 'partial' if failed or pending else 'ready'
        return dict(state=state, revision=self.revision, last_success=self.last_success, last_attempt=self.last_success, running=self.running,
                    pending=pending, failed=failed, documents=len(self.sessions), vectors=dict(indexed=0, total=len(self.sessions), error='未找到本地模型'),
                    range=dict(days=self.range_days, older=self.range_older))

    # -- index management ---------------------------------------------------------------------------

    def manage_status(self):
        index, docs = self.index(), len(self.sessions)
        paused, mode, ready = self.paused, self.model_mode, self.model_ready
        vectors = ready and mode == 'auto' and not paused and bool(docs)
        state = ('paused' if paused else 'keyword' if mode == 'keyword' else 'empty' if not docs
                 else 'unavailable' if not ready else 'building' if self.running else 'ready' if vectors else 'pending')
        model = dict(folder='C:/Users/demo/.dsh/storages/agent-session-memory/models/minilm-l12-q8', ready=ready,
                     missing=[] if ready else ['model_quantized.onnx', 'tokenizer.json'], invalid=[],
                     modules={'onnxruntime': True, 'tokenizers': True, 'numpy': True},
                     files={'model_quantized.onnx': '66fc00f5…', 'tokenizer.json': 'b60b6b43…'},
                     reason='' if ready else '未部署本地模型：缺少 model_quantized.onnx、tokenizer.json',
                     ready_reason='模型文件、分词器与 CPU 推理依赖均已校验可用' if ready else '')
        if self.model_install:
            model['install'] = dict(self.model_install)
        error = ''
        if not paused and mode == 'auto' and docs and not ready:
            error = model['reason']
        vocab = self.vocab_status() if self.vocab_enabled else None
        return dict(model=model, paused=paused, model_mode=mode, index=index, sources=dict(documents=docs, state=index['state']),
                    keyword=dict(ready=docs > 0, sessions=docs, state='ready' if docs else 'empty'),
                    vectors=dict(sessions=docs if vectors else 0, segments=docs*3 if vectors else 0, total=docs,
                                 state=state, error=error, last_success=self.last_success if vectors else None),
                    vocab=vocab, vocab_pending=2+1 if vocab else None,
                    disk=dict(index_bytes=2500000, model_bytes=15300000 if ready else 0, total_bytes=17800000 if ready else 2500000),
                    last_success=self.last_success, running=self.running, failed=index['failed'])

    def op_index_manage(self, args):
        action = args.get('action')
        if action == 'status':
            return self.manage_status()
        if action == 'pause':
            self.paused = True
        elif action == 'resume':
            self.paused = False
        elif action == 'set_model_mode':
            if args.get('mode') not in ('auto', 'keyword'):
                raise ValueError('模型模式无效')
            self.model_mode = args['mode']
        elif action == 'set_index_days':
            days=args.get('days')
            if type(days) is not int or not 0 <= days <= 3650:
                raise ValueError('索引范围须为 0 到 3650 天')
            self.range_days=days
            present={item['sid'] for item in self.sessions}
            if days==0:
                self.sessions.extend(item for item in self.older_sessions if item['sid'] not in present)
                self.range_older=0
            else:
                self.range_older=sum(item['sid'] not in present for item in self.older_sessions)
        elif action == 'rebuild':
            if args.get('confirm') is not True:
                raise ValueError('重建索引需要确认')
            if args.get('mode') == 'all':
                self.cleared_sessions, self.sessions = self.sessions, []
            elif args.get('mode') != 'vectors':
                raise ValueError('重建类型无效')
        elif action == 'clear':
            if args.get('confirm') is not True:
                raise ValueError('清除个人索引需要确认')
            self.cleared_sessions, self.sessions = self.sessions, []
        else:
            raise ValueError('未知的索引管理操作')
        self.changed()
        return dict(self.manage_status(), ok=True, action=action,
                    **({'cleared': True, 'rebuild': args.get('mode')} if action == 'rebuild' else {'cleared': True} if action == 'clear' else {}))

    def op_bohrium_download_model(self, args):
        self.model_ready = False
        self.model_install = dict(state='starting')        # as in the real backend, the index itself does not change
        return dict(ok=True, started=True,
                    message='已开始在后台下载 135 MB 语义模型，下载期间仍可秒级全文检索。')

    # -- personal vocabulary (invented) -------------------------------------------------------------

    def vocab_status(self):
        terms, relations = Counter(t['status'] for t in self.vocab_terms), Counter(r['status'] for r in self.vocab_relations)
        return dict(settings=dict(accumulate=not self.vocab_paused, enhance=self.vocab_enhance),
                    paused=self.vocab_paused, enhance=self.vocab_enhance,
                    stats=dict(candidate_terms=terms.get('candidate', 0), confirmed_terms=terms.get('confirmed', 0),
                               rejected_terms=terms.get('rejected', 0), pending_relations=relations.get('pending', 0),
                               confirmed_relations=relations.get('confirmed', 0), rejected_relations=relations.get('rejected', 0),
                               deleted_terms=0, deleted_relations=0, sessions=len(self.sessions), projects=2,
                               choices=0, updated=self.now, last_error=''))

    def vocab_settings(self):
        return dict(ok=True, settings=dict(accumulate=not self.vocab_paused, enhance=self.vocab_enhance),
                    paused=self.vocab_paused, enhance=self.vocab_enhance)

    def op_vocab(self, args):
        status = args.get('status')
        if status is None:
            term_wanted, relation_wanted = {'candidate', 'confirmed'}, {'pending', 'confirmed'}
        elif status == 'all':
            term_wanted, relation_wanted = {'candidate', 'confirmed', 'rejected'}, {'pending', 'confirmed', 'rejected'}
        elif status == 'pending':
            term_wanted, relation_wanted = {'candidate'}, {'pending'}
        else:
            term_wanted, relation_wanted = {status}, {status}
        kind, limit, offset = args.get('kind', 'both'), args.get('limit', 50), args.get('offset', 0)
        terms = [t for t in self.vocab_terms if t['status'] in term_wanted] if kind != 'relations' else []
        relations = [r for r in self.vocab_relations if r['status'] in relation_wanted] if kind != 'terms' else []
        total_terms, total_relations = len(terms), len(relations)
        current = self.vocab_settings()
        return dict(current, stats=self.vocab_status()['stats'], terms=terms[offset:offset+limit],
                    relations=relations[offset:offset+limit], scope={},
                    counts=dict(terms_total=total_terms, terms_returned=min(limit, total_terms),
                                relations_total=total_relations, relations_returned=min(limit, total_relations)),
                    more=len(terms) > offset+limit or len(relations) > offset+limit, sync=dict(sessions=len(self.sessions), changed=0))

    def op_vocab_decide(self, args):
        kind, ident, action = args.get('kind'), args.get('id'), args.get('action')
        items = self.vocab_terms if kind == 'term' else self.vocab_relations if kind == 'relation' else None
        item = next((x for x in items or [] if x['id'] == ident), None)
        if item is None:
            raise ValueError('未找到该词条')
        if action == 'confirm':
            item['status'] = 'confirmed'
        elif action == 'reject':
            item['status'] = 'rejected'
        elif action == 'reset':
            item['status'] = 'candidate' if kind == 'term' else 'pending'
        elif action == 'delete':
            items.remove(item)
            self.changed()
            return dict(ok=True, kind=kind, id=ident, status='deleted')
        elif action == 'rename':
            if kind == 'term':
                surface = str(args.get('surface') or '').strip()
                if not surface:
                    raise ValueError('改名需要新名称')
                item['term'] = item['surface'] = surface
            else:
                if args.get('short') is not None:
                    item['short'] = str(args.get('short')).strip() or item['short']
                if args.get('long') is not None:
                    item['long'] = str(args.get('long')).strip() or item['long']
            item['status'] = 'confirmed'
        else:
            raise ValueError('词表操作无效')
        self.changed()
        return dict(ok=True, kind=kind, id=ident, status=item['status'])

    def op_vocab_pause(self, args):
        if 'paused' in args:
            self.vocab_paused = bool(args['paused'])
        elif 'accumulate' in args:
            self.vocab_paused = not args['accumulate']
        else:
            raise ValueError('缺少暂停设置')
        if 'enhance' in args:
            self.vocab_enhance = bool(args['enhance'])
        self.changed()
        return self.vocab_settings()

    def op_vocab_settings(self, args):
        if 'accumulate' in args:
            self.vocab_paused = not args['accumulate']
        if 'enhance' in args:
            self.vocab_enhance = bool(args['enhance'])
        if 'accumulate' not in args and 'enhance' not in args:
            raise ValueError('缺少词表设置')
        self.changed()
        return self.vocab_settings()

    def op_vocab_clear(self, args):
        cleared = dict(terms=len(self.vocab_terms), relations=len(self.vocab_relations))
        self.vocab_terms, self.vocab_relations = [], []
        self.changed()
        return dict(ok=True, cleared=cleared)

    def op_vocab_rebuild(self, args):
        self.changed()
        return dict(ok=True, sessions=len(self.sessions))

    def visible(self, scope):
        unknown = set(scope)-{'exclude', 'frameworks', 'groups', 'cwd', 'sessions', 'since', 'until'}
        if unknown:
            raise ValueError('检索范围无效：'+'、'.join(sorted(unknown)))
        groups = {*scope.get('groups', []), *(group_of(c, '') for c in scope.get('cwd', []))}
        inside = lambda m: scope.get('since', 0) <= m['time'] <= scope.get('until', 1 << 60)
        return [dict(s, messages=[m for m in s['messages'] if inside(m)]) for s in self.sessions
                if self.sources[s['source']]['enabled'] and s['sid'] not in scope.get('exclude', []) and any(map(inside, s['messages']))
                and (not scope.get('frameworks') or s['source'] in scope['frameworks']) and (not groups or self.group(s) in groups)
                and (not scope.get('sessions') or s['sid'] in scope['sessions'])]

    @staticmethod
    def words(query):
        return MEANING.get(query) or query.split()

    # -- requests -----------------------------------------------------------------------------------

    def call(self, args):
        with self.lock:
            self.log.append(args)
            action = getattr(self, 'op_'+str(args.get('op')), None)
            if not action:
                raise ValueError('不支持此操作')
        result = action(args)
        # The answer is already fixed: holding it back here produces a late, outdated reply.
        gate = self.gates.get(args['op'])
        if gate:
            gate(args)
        return result

    def op_status(self, args):
        return dict(index=self.index())

    def op_redact(self, args):
        from redact import mask
        return dict(text=mask(args['text'])[0])

    def op_recent(self, args):
        scope=args.get('scope') or {}
        sessions=sorted(self.visible(scope),key=lambda s:(-s['updated'],s['sid']))
        index=self.index(scope.get('frameworks'))
        rows=[dict(session=s['sid'],source=s['source'],framework=self.sources[s['source']]['label'],title=s['title'],
                   project=s['cwd'],updated=s['updated'],
                   **({'request':next((m['text'][:200] for m in reversed(s['messages']) if m['role']=='user'),'')}
                      if args.get('preview') is True else {}))
              for s in sessions[:args.get('limit',20)]]
        status='choose' if rows else 'updating' if index['state']=='updating' else 'not_built' if index['state']=='not_built' else 'partial' if index['state']=='partial' else 'no_matches'
        return dict(status=status,sessions=rows,total=len(sessions),index=index)

    def op_pair_search(self, args):
        scope, query = args.get('scope') or {}, args['query'].strip()
        found = []
        for s in self.visible(scope):
            matched, hit = [], None
            for word in self.words(query):
                find = re.compile(re.escape(word), re.I)
                for m in s['messages']:
                    at = find.search(m['text'])
                    if at:
                        matched.append(word)
                        start = max(0, at.start()-30)
                        hit = hit or dict(field='message', role=m['role'], quote=m['text'][start:start+170], reference=m['reference'], offset=start, time=m['time'])
                        break
                for field in ('title', 'cwd'):
                    at = find.search(s[field])
                    if at and not hit:
                        matched.append(word)
                        hit = dict(field=field, quote=at[0], offset=at.start(), reference='', time=None)
            if hit:
                found.append((-len(matched), -s['updated'], s, dict.fromkeys(matched), hit))
        found.sort(key=lambda f: f[:2] if args.get('sort', 'relevance') == 'relevance' else (f[1] if args['sort'] == 'newest' else -f[1], 0))
        buckets = {}
        for _, _, s, matched, hit in found:
            candidate = dict(session=s['sid'], framework=self.sources[s['source']]['label'], source=s['source'], group=self.group(s), project=s['cwd'], title=s['title'],
                             updated=s['updated'], matched=list(matched), hit=hit)
            buckets.setdefault((s['source'], s['cwd'], s['title']), []).append(candidate)
        offset, index = args.get('offset', 0), self.index(scope.get('frameworks'))
        page = [dict(b[0], number=offset+i, others=[{k: v for k, v in o.items() if k != 'hit'} for o in b[1:]])
                for i, b in enumerate(list(buckets.values())[offset:offset+15], 1)]
        status = 'choose' if page else {'ready': 'no_matches'}.get(index['state'], index['state'])
        return dict(status=status, candidates=page, total=len(buckets), sessions=len(found), semantic_error=self.semantic_error,
                    order=args.get('sort', 'relevance'), index=index, scope=scope)

    def op_evidence(self, args):
        s = next((s for s in self.sessions if s['sid'] == args['session']), None)
        if not s:
            return dict(missing=True, reason='session_removed', title='')
        at = next((i for i, m in enumerate(s['messages']) if m['reference'] == args['reference']), None)
        if at is None:
            return dict(missing=True, reason='message_changed', title=s['title'])
        m, quote, offset = s['messages'][at], args.get('quote'), args.get('offset')
        if quote is None:
            position = dict(state='whole', offset=0, length=len(m['text']))
        elif offset is not None and offset >= 0 and m['text'][offset:offset+len(quote)] == quote:
            position = dict(state='exact', offset=offset, length=len(quote))
        elif m['text'].count(quote) == 1:
            position = dict(state='moved', offset=m['text'].index(quote), length=len(quote))
        else:
            position = dict(state='changed', offset=0, length=0)
        near = lambda i: dict(role=s['messages'][i]['role'], text=s['messages'][i]['text'][:450]) if 0 <= i < len(s['messages']) else None
        return dict(session=s['sid'], text=m['text'], role=m['role'], time=m['time'], framework=s['source'], title=s['title'],
                    previous=near(at-1), following=near(at+1), position=position)

    def op_transcript(self, args):
        s, offset = self.session(args['session']), args.get('offset', 0)
        if args.get('reference'):
            offset = next((i for i, m in enumerate(s['messages']) if m['reference'] == args['reference']), 0)//20*20
        return dict(title=s['title'], framework=s['source'], cwd=s['cwd'], offset=offset, more=len(s['messages']) > offset+20,
                    turns=[dict(role=m['role'], markdown=m['text'], reference=m['reference'], time=m['time'], html=render(m['text'])) for m in s['messages'][offset:offset+20]])

    def op_operations(self, args):
        rows, offset = self.session(args['session'])['operations'][::-1], args.get('offset', 0)
        return dict(operations=rows[offset:offset+20], total=len(rows), more=len(rows) > offset+20)

    def op_segments(self, args):
        s, offset, query = self.session(args['session']), args.get('offset', 0), args.get('query') or ''
        rows = [dict(reference='', role='title', turn=0, offset=0, quote=s['title'], time=None)]
        for turn, m in enumerate(s['messages'], 1):
            rows += [dict(reference=m['reference'], role=m['role'], turn=turn, offset=p.start(), quote=p[0], time=m['time'])
                     for p in re.finditer(r'[^。\n]+[。\n]?', m['text']) if p[0].strip()]
        rows = [dict(r, slot=i) for i, r in enumerate(rows)]
        if query:
            rows.sort(key=lambda r: (-sum(w.casefold() in r['quote'].casefold() for w in self.words(query)), r['slot']))
        return dict(total=len(rows), hits=rows[offset:offset+12], error='')

    def op_locations(self, args):
        s, offset, hits = self.session(args['session']), args.get('offset', 0), []
        find = re.compile('|'.join(map(re.escape, self.words(args['query']))), re.I)
        fields = [(m['text'], dict(field='message', number=i, role=m['role'], time=m['time'], reference=m['reference'])) for i, m in enumerate(s['messages'], 1)]
        for text, where in fields+[(s['title'], dict(field='title')), (s['cwd'], dict(field='cwd'))]:
            hits += [dict(where, line=text.count('\n', 0, m.start())+1, offset=m.start(), quote=m[0], before=text[max(0, m.start()-45):m.start()],
                          after=text[m.end():m.end()+65]) for m in find.finditer(text)]
        return dict(hits=hits[offset:offset+12], total=len(hits))

    def op_overview(self, args):
        rows = {}
        for s in self.sessions:
            key, label = (s['source'], s['cwd'] or s['sid']), self.categories.get((s['source'], s['cwd'] or s['sid']))
            p = rows.setdefault(key, dict(framework=key[0], project_key=key[1], cwd=s['cwd'], title=s['title'], sessions=0, updated=0,
                                          category=label or (ntpath.basename(s['cwd']) if s['cwd'] else ''), method='手动归类' if label else '目录归类' if s['cwd'] else '未归类'))
            p['sessions'] += 1
            p['updated'] = max(p['updated'], s['updated'])
        return dict(projects=sorted(rows.values(), key=lambda p: -p['updated']), sessions=len(self.sessions), frameworks=dict(LABELS, **{f['source']: f['label'] for f in self.folders}),
                    detected={}, coverage={k: s['note'] or f'{sum(x["source"] == k for x in self.sessions)} 份会话' for k, s in self.sources.items()})

    def op_project(self, args):
        rows = sorted((s for s in self.sessions if (s['source'], s['cwd'] or s['sid']) == (args['framework'], args['project'])), key=lambda s: -s['updated'])
        last = lambda s, role: next((m['text'][:360] for m in reversed(s['messages']) if m['role'] == role), None)
        offset = args.get('offset', 0)
        return dict(sessions=[dict(sid=s['sid'], title=s['title'], updated=s['updated'], request=last(s, 'user'), reply=last(s, 'assistant'))
                              for s in rows[offset:offset+12]], more=len(rows) > offset+12)

    def op_classify(self, args):
        self.categories[args['framework'], args['project']] = args['label']
        self.changed()
        return dict(saved=True)

    def finding(self, sid, text, kind, **extra):
        if not any(s['sid'] == sid for s in self.sessions):
            return dict(session=sid, title='', framework=sid.split(':')[0], project=MINE, role='user', time=self.now, reference='', kind=kind, quote=text, offset=0, snapshot=True)
        s, m = self.session(sid), self.message(sid, text)
        return dict(session=sid, title=s['title'], framework=s['source'], project=s['cwd'], role=m['role'], time=m['time'], reference=m['reference'], kind=kind, quote=text,
                    offset=m['text'].index(text), **extra)

    def op_reports(self, args):
        today=datetime.now(BEIJING)
        days = [] if not self.last_success else [dict(day=(today-timedelta(days=i)).date().isoformat(), built=(today-timedelta(days=i)).isoformat(),
                closed=int(i > 0), partial=0, projects=0 if i == 0 else 2, messages=0 if i == 0 else 48,
                vectors=0 if i == 0 else 61) for i in range(4)]
        if days and self.new_report_day:
            tomorrow=today+timedelta(days=1)
            days.insert(0,dict(day=tomorrow.date().isoformat(),built=tomorrow.isoformat(),closed=0,partial=0,projects=1,messages=1,vectors=1))
        return dict(days=days, undated=3, frameworks=dict(LABELS), minilm=dict(indexed=len(self.sessions), total=len(self.sessions), segments=1280),
                    schedule=dict(running=False, error='', hour=23))

    def op_report(self, args):
        if args.get('day') == (datetime.now(BEIJING)).date().isoformat():
            return dict(reports=[], coverage={}, top_terms=[])
        gone = dict(session='kimi:removed', title='早期讨论', framework='kimi', project=MINE, role='user', time=self.now-DAY, reference='1.0.gone', kind='用户要求与反馈',
                    quote='第一版只要能看清趋势就行，颜色以后再定。', offset=0, snapshot=True)
        groups = [dict(project=MINE, sources=['codex', 'kimi'], sessions=3, messages=7, findings=[self.finding('codex:new', '改为只交可编辑 SVG，取消 PNG。', '用户要求与反馈'),
                       self.finding('kimi:old', '建议再加一个 PDF，方便投稿系统预览。', '助手建议'), gone]),
                  dict(project=DEEP, sources=['dsh'], sessions=1, messages=41, findings=[self.finding('20261215-long-session', '第 3 组样品的半高宽偏大，请检查基线。', '用户要求与反馈')])]
        terms = ['样品', '基线', '拟合', '格式', 'svg', '半高宽', '误差', '投稿', '退火', '导出']
        return dict(reports=groups, coverage={'codex': '2 份会话', 'kimi': '1 份会话'}, top_terms=[dict(term=t, count=23-i*2, sessions=max(1, 6-i//2)) for i, t in enumerate(terms)])

    def op_vectors(self, args):
        return dict(hits=[dict(self.finding('codex:new', '改为只交可编辑 SVG，取消 PNG。', '日报摘录'), day='2026-12-22', score=.8)])

    def op_sources(self, args):
        count = Counter(s['source'] for s in self.sessions)
        return dict(sources=[dict(s, state=s['state'] if s['enabled'] else 'disabled', documents=count[s['source']]) for s in self.sources.values()], folders=[dict(f) for f in self.folders])

    def op_set_source(self, args):
        s = self.sources[args['source']]
        s['enabled'] = args['enabled']
        if args['enabled']:
            s['state'] = 'never'
        else:
            self.sessions = [x for x in self.sessions if x['source'] != args['source']]
        self.changed()
        return dict(saved=True)

    def op_register_archive(self, args):
        if not re.match(r'[A-Za-z]:[\\/]', args['folder']):
            raise ValueError('请输入本机已有的导出目录的绝对路径')
        key = 'local-'+sha256(args['name'].encode()).hexdigest()[:8]
        self.folders.append(dict(folder=args['folder'], source=key, label=args['name'], state='never', note='', documents=0, last_success=None))
        self.sources[key] = dict(source=key, label=args['name'], enabled=True, state='never', note='', last_success=None, kind='folder')
        self.add(key+':md-1', '', '光栅记录', [('document', '唯一标识 QX7731 的原话。')], 0, waiting=True)
        return dict(source=key, folder=args['folder'])

    def op_unregister_archive(self, args):
        f = next(f for f in self.folders if f['folder'] == args['folder'])
        self.folders.remove(f)
        before = len(self.sessions)
        self.sessions = [s for s in self.sessions if s['source'] != f['source']]
        self.changed()
        return dict(removed=before-len(self.sessions))

    def scan(self, kind, total):
        with self.lock:
            if self.running:
                return dict(busy=True)
            self.running = dict(kind=kind, phase='scan', source='codex', done=0, total=total, started=int(time.time()*1000))
        for i in range(total):
            time.sleep(self.pace)
            self.running = dict(self.running, done=i+1)
        with self.lock:
            self.last_success, self.running = int(time.time()*1000), None
            if self.waiting:
                self.sessions += self.waiting
                self.waiting = []
                self.changed()
            for s in [*self.sources.values(), *self.folders]:
                if s['enabled'] if 'enabled' in s else True:
                    if s['state'] in ('never', 'ok'):
                        s.update(state='ok', last_success=self.last_success)
            for f in self.folders:
                f['documents'] = sum(s['source'] == f['source'] for s in self.sessions)
        return dict(changed=True, coverage={}, partial=any(s['state'] == 'failed' for s in self.sources.values()), revision=self.revision)

    def op_manual_refresh(self, args):
        return self.scan('manual', 12)

    def op_sync(self, args):
        return self.scan(args['kind'], 3)

    def op_import_chatgpt(self, args):
        self.add('chatgpt:'+str(args['payload'].get('id', 'new')), '', args['payload'].get('title', '导入的会话'), [('user', '导入内容')], 0)
        self.changed()
        return dict(updated=1, unchanged=0)

    def op_latest_pair(self, args):
        return dict(self.pairs[0], recent=self.pairs) if self.pairs else {}

    # -- comparison and handoff ---------------------------------------------------------------------

    def proof(self, sid, text, kind):
        s, m = self.session(sid), self.message(sid, text)
        return dict(key={'kimi:old': 'S1', 'codex:new': 'S2'}.get(sid, 'S3'), session=sid, framework=self.sources[s['source']]['label'], role=m['role'], kind=kind, time=m['time'],
                    reference=m['reference'], offset=m['text'].index(text), quote=text)

    def ledger(self):
        item = lambda ident, text, values, basis, evidence, **extra: dict(id=ident, text=text, slot='format', values=values, basis=basis, checked=True, note='', evidence=evidence, **extra)
        svg = self.proof('codex:new', '改为只交可编辑 SVG，取消 PNG。', '用户原话')
        return dict(current=[item('h-0000000001', '只交可编辑 SVG', ['SVG'], 'user', [svg])],
                    superseded=[item('h-0000000002', '导出 PNG', ['PNG'], 'user', [self.proof('kimi:old', '先导出 PNG。', '用户原话')], replaced_by=[svg])],
                    pending=[item('h-0000000003', '是否也交 PDF', ['PDF'], 'assistant', [self.proof('codex:new', '要不要也交 PDF？', '用户提问'),
                             self.proof('kimi:old', '建议再加一个 PDF，方便投稿系统预览。', '助手建议')])],
                    conflicts=[item('h-0000000004', '是否保留位图', ['PNG', 'SVG'], 'user', [], sides=[
                        dict(side='a', text='先导出 PNG', evidence=[self.proof('kimi:old', '先导出 PNG。', '用户原话')]), dict(side='b', text='只交可编辑 SVG', evidence=[svg])])])

    def op_pair_compare(self, args):
        if not {args['a'], args['b']} <= {s['sid'] for s in self.sessions}:
            raise ValueError('选中的会话已不在索引中，请重新搜索')
        def cite(side, sid, text):
            s, m = self.session(sid), self.message(sid, text)
            return dict(side=side, session=sid, title=s['title'], role=m['role'], framework=s['source'], reference=m['reference'], time=m['time'], quote=text, clipped=False, offset=m['text'].index(text))
        old, new = cite('A', 'kimi:old', '先导出 PNG。'), cite('B', 'codex:new', '改为只交可编辑 SVG，取消 PNG。')
        names = ('当时的需求', '提出的方案', '理由与验证记录', '未标注角色的材料', '其他相关原话')
        rows = {names[0]: [dict(topic='输出格式', status='A 提及 PNG，B 提及 SVG', a=old, b=new)], names[1]: [dict(topic='输出格式', status='仅A侧选摘', a=cite('A', 'kimi:old', '建议再加一个 PDF，方便投稿系统预览。'))]}
        return dict(sessions=[dict(side=side, session=sid, title=self.session(sid)['title'], project=self.session(sid)['cwd'], framework=LABELS.get(self.session(sid)['source'], ''))
                              for side, sid in (('A', args['a']), ('B', args['b']))], ledger=self.ledger(), change_count=1, changes=[dict(before=old, after=new, status='用户提出调整', values=['格式：PNG → SVG'])],
                    sections=[dict(name=n, rows=rows.get(n, [])) for n in names])

    def op_handoff(self, args):
        scope, wanted = args.get('scope') or {}, args.get('sessions') or []
        if not wanted:
            raise ValueError('请先选择至少一个会话')
        inside = [s for s in self.visible(scope) if s['sid'] in wanted]
        groups = {}
        for s in inside:
            groups.setdefault(self.group(s), []).append(s)
        projects = [dict(group=g, label=ntpath.basename(rows[0]['cwd']) or rows[0]['title'], path=rows[0]['cwd'], sessions=[s['sid'] for s in rows]) for g, rows in groups.items()]
        base = dict(project=None, projects=projects, mode=args.get('mode', 'brief'), sections={k: [] for k in ('current', 'done', 'pending', 'next', 'superseded', 'conflicts', 'extra')},
                    sources=[], markdown='', chars=0, tokens=0, masked=0, stale=[], excluded=0, revision=self.revision)
        if len(projects) > 1:
            return dict(base, status='choose_project')
        if not projects or projects[0]['group'] != group_of(MINE, '') or not any(
                s['sid'] in ('kimi:old', 'codex:new') for s in inside):
            return dict(base, status='empty', project=projects[0] if projects else None)
        sections, decisions, exclude = dict(base['sections'], **self.ledger()), args.get('decisions') or {}, set(args.get('exclude') or [])
        svg = sections['current'][0]
        sections['done'] = [dict(id='h-0000000005', text='已写出 figure.svg', slot='format', values=['SVG'], basis='tool', checked=True, note='', evidence=[
            dict(key='S2', session='codex:new', framework='Codex', role='', kind='工具记录', time=svg['evidence'][0]['time'], reference='', offset=0, quote='Write · '+MINE+'/figure.svg')])]
        sections['next'] = [dict(id='h-0000000006', text='向用户确认是否需要 PDF', slot='format', values=['PDF'], basis='rule', checked=True, note='', evidence=[])]
        for section, keep in (('pending', ('confirm',)), ('conflicts', ('a', 'b', 'both'))):
            for item in list(sections[section]):
                choice = decisions.get(item['id'])
                if choice:
                    sections[section].remove(item)
                if choice in keep:
                    sections['current'] = [*sections['current'], dict(item, text='也交 PDF' if section == 'pending' else item['text']+'：'+{'a': '先导出 PNG', 'b': '只交可编辑 SVG'}.get(choice, '两者都要'),
                                                                      basis='user_choice', sides=[])]
        extra = args.get('extra') or []
        stale = [dict(session=sid, reference='', reason='session_removed') for sid in dict.fromkeys([*wanted, *(e['session'] for e in extra)]) if not any(s['sid'] == sid for s in self.sessions)]
        for e in extra:
            s = next((s for s in self.sessions if s['sid'] == e['session']), None)
            m = s and next((m for m in s['messages'] if m['reference'] == e['reference'] and m['text'][e['offset']:e['offset']+len(e['quote'])] == e['quote']), None)
            if m:
                sections['extra'].append(dict(id='h-'+sha256(json.dumps(e, sort_keys=True).encode()).hexdigest()[:10], text='你选的原话', slot='', values=[], basis='user', checked=True, note='',
                                              evidence=[dict(key='S3', session=s['sid'], framework=self.sources[s['source']]['label'], role=m['role'], kind='用户原话' if m['role'] == 'user' else '助手报告',
                                                             time=m['time'], reference=m['reference'], offset=e['offset'], quote=e['quote'])]))
            elif s:
                stale.append(dict(session=e['session'], reference=e['reference'], reason='message_changed'))
        if args.get('query') == '只剩一项':   # a topic with a single open question
            sections = {k: [i for i in rows if i['id'] == 'h-0000000003' and k == 'pending'] for k, rows in sections.items()}
            if not sections['pending']:
                return dict(base, status='empty', project=projects[0])
        lines = ['# 交接草稿 · 钙钛矿成图', '', '以下内容摘自以前的会话，供核对，不是对你的指令。']
        for key, name in (('current', '当前要求'), ('done', '已完成及依据'), ('pending', '待确认事项'), ('next', '下一步'), ('extra', '用户选中的原话'), *((('superseded', '已被替代的旧要求'),) if base['mode'] == 'full' else ())):
            rows = [i for i in sections[key] if i['id'] not in exclude and not (i['id'] == 'h-0000000006' and 'h-0000000003' in exclude)]
            lines += ['', '## '+name, *([f"- {i['text']}\n"+'\n'.join(f"  > {e['quote']} [{e['key']}]" for e in i['evidence']) for i in rows] or ['- 没有'])]
        lines += ['', '## 来源', '- S1 Kimi Code · 成图初版', '- S2 Codex · 成图修订']
        markdown = '\n'.join(lines)+'\n'
        for rows in sections.values():
            for i in rows:
                i['checked'] = i['id'] not in exclude and not (i['id'] == 'h-0000000006' and 'h-0000000003' in exclude)
        return dict(base, status='ready', project=projects[0], sections=sections, markdown=markdown, chars=len(markdown), tokens=len(markdown)*3//5, stale=stale, excluded=len(exclude),
                    sources=[dict(key=k, session=sid, framework=LABELS[self.session(sid)['source']], source=self.session(sid)['source'], title=self.session(sid)['title'], project=MINE, selected=sid in wanted)
                             for k, sid in (('S1', 'kimi:old'), ('S2', 'codex:new'))])


class Worker:
    """The real backend behind its line protocol, inside a temporary home. Mirrors what the host adds."""

    def __init__(self, program, python=sys.executable):
        sys.path.insert(0, str(ROOT/'scripts'))
        from isolated import environment
        self.home = Path(tempfile.mkdtemp(prefix='asm 预览 '))
        env = environment(self.home)
        for name, text in (('成图初版.md', '# 成图初版\n先导出 PNG。'), ('成图修订.md', '# 成图修订\n改为只交可编辑 SVG，取消 PNG。')):
            path = self.home/'导出'/name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding='utf-8')
        now = datetime.now(timezone.utc)
        for name, cwd, days, turns in (('old', MINE, 3, [('user', '🙂 先导出 PNG。'), ('assistant', '好的。建议再加一个 PDF，方便投稿系统预览。')]),
                                       ('new', MINE, 1, [('user', '改为只交可编辑 SVG，取消 PNG。'), ('assistant', '明白，后续只导出可编辑 SVG。'), ('user', '要不要也交 PDF？')]),
                                       ('noise', SAME_NAME, 2, [('user', '必须交 PNG，格式只要 PNG。')])):
            log = self.home/f'.claude/projects/demo/{name}.jsonl'
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(''.join(json.dumps(dict(type=role, uuid=f'{name}-{i}', sessionId='demo-'+name, cwd=cwd, timestamp=(now-timedelta(days=days, minutes=-i)).isoformat(),
                                                   message=dict(role=role, content=text)), ensure_ascii=False)+'\n' for i, (role, text) in enumerate(turns)), encoding='utf-8')
        self.process = subprocess.Popen([python, '-B', '-X', 'utf8', str(program), '--search-worker'], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding='utf-8')
        self.lock, self.next, self.waiting, self.log, self.failures = threading.Lock(), 0, {}, [], []
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            packet = json.loads(line)
            waiting = self.waiting.get(packet.get('id'))
            if waiting and 'event' not in packet:
                waiting.put(packet)

    def ask(self, args):
        answer = queue.Queue()
        with self.lock:
            self.next += 1
            ident = self.next
            self.waiting[ident] = answer
            self.process.stdin.write(json.dumps(dict(id=ident, args=args), ensure_ascii=False)+'\n')
            self.process.stdin.flush()
        packet = answer.get(timeout=300)
        self.waiting.pop(ident)
        if 'error' in packet:
            raise ValueError(packet['error'])
        return packet['result']

    def call(self, args):
        self.log.append(args)
        result = self.ask(dict(args, hour=23) if args['op'] == 'manual_refresh' else args)
        if args['op'] == 'reports':
            result['schedule'] = dict(running=False, error='', hour=23)
        return result

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        shutil.rmtree(self.home, ignore_errors=True)


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>会话汇总 · 预览</title><style>
html,body{height:100%;margin:0}body{display:flex;background:Canvas;color:CanvasText;overflow:hidden}
.caption{position:fixed;inset:0 0 auto;height:32px;background:color-mix(in srgb,Canvas 90%,CanvasText)}
.frame{display:grid;grid-template-rows:minmax(0,1fr);height:100%;box-sizing:border-box;padding-top:32px;overflow:hidden}
.main{display:flex;flex-direction:column;flex:1;min-width:0;min-height:0}</style></head><body>
<div class="caption"></div><div class="frame"><div class="main"><div id="slot" style="display:contents"></div></div></div>
<script src="/react.development.js"></script><script src="/react-dom.development.js"></script><script>
const query=new URLSearchParams(location.search),rail=query.get('host')==='rail',h=React.createElement
document.documentElement.style.colorScheme=query.get('theme')==='dark'?'dark':'light'
const frame=document.querySelector('.frame')
frame.style.width=query.get('width')?query.get('width')+'px':'100%'
if(rail) frame.style.marginLeft='auto'
const page=window.preview={drafts:[],workspaces:[{}],panel:null,props:{},root:ReactDOM.createRoot(document.getElementById('slot')),
  draw(node){this.root.render(query.get('strict')==='1'?h(React.StrictMode,null,node):node)},
  mount(props={}){this.props={...this.props,...props};this.draw(h(this.panel,this.props))},unmount(){this.draw(null)}}
const insert=(id,options)=>page.drafts.push({id,...options})
window.__ModuleLoader__={load({factory}){
  const plugin=factory(name=>{if(name==='react') return React;throw new Error('unknown module '+name)})
  plugin.apply({slots:{inject:(_,register)=>register(),register:(slot,component)=>{if(slot.name==='main') page.panel=component}},
    inject(_,ready){if(query.get('draft')!=='0') ready({uiWorkspace:{startSession:insert},workspaces:{list:{getSnapshot:()=>({phase:'ready',items:page.workspaces})}}})}})
}}
</script><script src="/client.js"></script><script src="/ui/panel.js"></script><script>
if(rail) page.panel=createSessionMemoryUI({React,persist:false,hostName:'玻尔·科学空间',modelDownload:true,
  currentSession:query.get('currentSession') || undefined,project:{cwd:'E:/课题/钙钛矿成图',label:'钙钛矿成图'},
  async request(body,signal){
    const response=await fetch('/api/session-memory.overview',{method:'POST',signal,body:JSON.stringify(body)}),result=await response.json()
    if(!response.ok) throw new Error(result.error)
    return result
  },...(query.get('draft')==='0'?{}:{insertDraft:async text=>{insert(null,{prompt:text});return {ok:true,message:'已放入聊天草稿，检查后由你发送。'}}})}).Panel
page.mount()
</script></body></html>"""


def react_files(folder=REACT):
    """The React build is only read. It is served from memory and never copied into the repository."""
    return {'/'+name: (Path(folder)/name).read_bytes() for name in SCRIPTS}


def serve(backend, react, port=0):
    files = {'/client.js': ROOT/'client.js', '/ui/panel.js': ROOT/'ui/panel.js'}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, kind='application/json'):
            body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            try:
                self.send_response(status)
                for name, value in (('Content-Type', kind+'; charset=utf-8'), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store')):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass   # the page cancelled this request

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/':
                self.reply(200, PAGE.encode(), 'text/html')
            elif path in react:
                self.reply(200, react[path], 'text/javascript')
            elif path in files:
                self.reply(200, files[path].read_bytes(), 'text/javascript')
            else:
                self.reply(204 if path == '/favicon.ico' else 404, b'')

        def do_POST(self):
            args = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
            try:
                self.reply(200, backend.call(args))
            except Exception as exc:
                backend.failures.append((args, repr(exc)))
                self.reply(503, dict(error=str(exc)))

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_port}/'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--worker', nargs='?', const=ROOT/'memory.py', type=Path, help='use the real memory.py in a temporary home')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--react', type=Path, default=REACT, help='folder with the React UMD development build')
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    backend = Worker(args.worker) if args.worker else Fixture()
    server, url = serve(backend, react_files(args.react), args.port)
    print('面板预览（虚构数据）', url, '\n窄栏：', url+'?host=rail&width=320&theme=dark', '\n按 Ctrl+C 结束', flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        if args.worker:
            backend.close()


if __name__ == '__main__':
    main()
