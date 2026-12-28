"""Round 2: authorization scope, identity switches, partial sources and late/stale work.

All sessions are synthetic and every database lives in a temporary directory.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import index_store
import memory

ROOT = Path(__file__).resolve().parent
BEIJING = timezone(timedelta(hours=8))
NODE = os.environ.get('ASM_TEST_NODE') or shutil.which('node') or 'node'
DAY = (datetime.now(BEIJING) - timedelta(days=1)).date().isoformat()
TS = int(datetime.combine(datetime.fromisoformat(DAY), datetime.min.time(), BEIJING).timestamp() * 1000) + 12 * 3600000


def event(text, when=TS):
    return {'type': 'user/message', 'seq': 0, 'time': when,
            'data': {'source': {'kind': 'user'}, 'message': {'content': [{'type': 'text', 'text': text}]}}}


def session(sid, text, when=TS, workspace=None, **more):
    return {'id': sid, 'updated': when, 'workspace': str(workspace or ('E:/' + sid)), 'last_seq': 0,
            'events': [[0, 'user/message', event(text, when)]], **more}


class ScopeCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, {
            'AGENT_MEMORY_HOST': 'bohrium', 'AGENT_MEMORY_DIR': str(self.home / 'store'),
            'AGENT_MEMORY_USER_DIR': str(self.home / 'user'), 'AGENT_MEMORY_MODEL_DIR': str(self.home / 'no-model'),
            'AGENT_MEMORY_ZCODE_DB': str(self.home / 'no-zcode.sqlite'),
            'AGENT_MEMORY_CHATGPT_EXPORTS': str(self.home / 'no-exports'), 'DSH_HOME': str(self.home / 'dsh-home'),
        })
        env.start()
        self.addCleanup(env.stop)
        self.db = memory.connect(self.home / 'store/history-v1.sqlite')
        self.addCleanup(self.db.close)
        self.root = self.home / 'dsh-home/sessions'

    def op(self, name, **args):
        return memory.dispatch(dict(op=name, **args), self.db, self.root)

    def ingest(self, *sessions, live=None, complete=True, authority=None, **extra):
        packet = dict(sessions=list(sessions),
                      live=[item['id'] for item in sessions] if live is None else live,
                      complete=complete, **extra)
        args = dict(op='ingest', packet=packet)
        if authority is not None:
            args['authority'] = authority
        return memory.dispatch(args, self.db, self.root)

    def compare(self, chat, left, right, query, **extra):
        return self.op('pair_compare', chat=chat, a='bohrium:' + left, b='bohrium:' + right,
                       query=query, **extra)

    def recent(self, chat=None):
        result = self.op('latest_pair', **({'chat': chat} if chat else {}))
        return [(item['chat'], item['query']) for item in result.get('recent', [])]


class CurrentSession(ScopeCase):
    def test_pair_search_excludes_the_current_session_like_tool_search(self):
        workspace = self.home / 'Project'
        self.ingest(session('self', '当前会话 SELFTOKEN', workspace=workspace),
                    session('peer', '另一个会话 SELFTOKEN', workspace=workspace))
        scope = {'cwd': [str(workspace)]}
        panel = self.op('pair_search', query='SELFTOKEN', chat='self', host='bohrium', scope=scope)
        tool = self.op('search', chat='self', host='bohrium', query='SELFTOKEN')
        self.assertEqual((panel['total'], [c['session'] for c in panel['candidates']]),
                         (1, ['bohrium:peer']))
        self.assertEqual((tool['total'], [c['session'] for c in tool['candidates']]),
                         (1, ['bohrium:peer']))
        # The shared search still returns the current session when no receiver is given.
        self.assertEqual(self.op('pair_search', query='SELFTOKEN')['total'], 2)
        self.assertEqual(self.op('pair_search', query='SELFTOKEN', chat='peer', host='bohrium')['total'], 1)


class IdentitySwitch(ScopeCase):
    def test_switch_hides_overview_daily_vectors_comparisons_quotes_and_drafts_at_once(self):
        a1 = session('a1', '请保存测试样本 KEEPALPHA42。')
        a2 = session('a2', 'Alpha 第二个要求。')
        win1 = session('win1', '测试窗口 WINDOWONE。')
        self.ingest(a1, a2, win1)
        self.op('manual_refresh')
        self.assertEqual(self.op('pair_search', query='KEEPALPHA42')['total'], 1)
        self.assertIn('KEEPALPHA42', json.dumps(self.op('overview'), ensure_ascii=False))
        self.assertIn('KEEPALPHA42', json.dumps(self.op('report', day=DAY), ensure_ascii=False))
        self.assertTrue(self.op('vectors', day=DAY, query='KEEPALPHA42')['hits'])
        self.compare('win1', 'a1', 'a2', 'Alpha compare')
        self.assertEqual(self.recent(), [('win1', 'Alpha compare')])
        found = self.op('search', chat='win1', host='bohrium', query='KEEPALPHA42')
        reference = found['candidates'][0]['hit']['reference']
        self.op('select', chat='win1', host='bohrium', number=1)
        self.assertIn('KEEPALPHA42', self.op('quote', chat='win1', host='bohrium', reference=reference)['quote'])

        b1 = session('b1', '这里记录测试样本 BETANOTE。')
        b2 = session('b2', 'Beta 第二个要求。')
        win2 = session('win2', '测试窗口 WINDOWTWO。')
        self.ingest(b1, b2, win2)
        self.op('sync', kind='startup')
        # No manual refresh: every read must already follow the current catalog.
        self.assertEqual(self.op('pair_search', query='KEEPALPHA42')['total'], 0)
        overview = json.dumps(self.op('overview'), ensure_ascii=False)
        self.assertNotIn('KEEPALPHA42', overview)
        self.assertIn('BETANOTE', overview)
        report = json.dumps(self.op('report', day=DAY), ensure_ascii=False)
        self.assertNotIn('KEEPALPHA42', report)
        self.assertNotIn('Alpha 第二个要求', report)
        self.assertIn('BETANOTE', report)
        self.assertEqual(self.op('vectors', day=DAY, query='KEEPALPHA42')['hits'], [])
        self.assertEqual(self.recent(), [])
        self.assertEqual(self.recent('win1'), [])
        # Old candidates, selected rows, quotes and drafts cannot reach the removed sessions.
        with self.assertRaises(ValueError):
            self.op('select', chat='win1', host='bohrium', number=1)
        with self.assertRaises(ValueError):
            self.op('quote', chat='win1', host='bohrium', reference=reference)
        self.assertTrue(self.op('evidence', session='bohrium:a1', reference=reference).get('missing'))
        draft = self.op('handoff', sessions=['bohrium:a1'], query='KEEPALPHA42')
        self.assertNotIn('KEEPALPHA42', json.dumps(draft, ensure_ascii=False))
        self.assertEqual(draft['status'], 'empty')
        # B's own comparison is the only one shown.
        self.compare('win2', 'b1', 'b2', 'Beta compare')
        self.assertEqual(self.recent(), [('win2', 'Beta compare')])
        self.op('manual_refresh')
        self.assertIn('BETANOTE', json.dumps(self.op('overview'), ensure_ascii=False))

    def test_source_disable_clears_derived_data_and_restore_rebuilds(self):
        b1 = session('b1', '这里记录测试样本 BETANOTE。')
        b2 = session('b2', 'Beta 第二个要求。')
        win2 = session('win2', '测试窗口 WINDOWTWO。')
        self.ingest(b1, b2, win2)
        self.op('manual_refresh')
        self.compare('win2', 'b1', 'b2', 'Beta compare')
        self.assertTrue(self.op('vectors', day=DAY, query='BETANOTE')['hits'])
        self.op('set_source', source='bohrium', enabled=False)
        self.assertEqual(self.op('pair_search', query='BETANOTE')['total'], 0)
        self.assertNotIn('BETANOTE', json.dumps(self.op('overview'), ensure_ascii=False))
        self.assertNotIn('BETANOTE', json.dumps(self.op('report', day=DAY), ensure_ascii=False))
        self.assertEqual(self.op('vectors', day=DAY, query='BETANOTE')['hits'], [])
        self.assertEqual(self.recent(), [])
        state = next(row for row in self.op('sources')['sources'] if row['source'] == 'bohrium')
        self.assertEqual((state['enabled'], state['state']), (False, 'disabled'))
        # Restoring the source and re-sending the currently authorized sessions rebuilds it.
        self.op('set_source', source='bohrium', enabled=True)
        self.ingest(b1, b2, win2)
        self.op('manual_refresh')
        self.assertIn('BETANOTE', json.dumps(self.op('overview'), ensure_ascii=False))
        self.assertIn('BETANOTE', json.dumps(self.op('report', day=DAY), ensure_ascii=False))
        self.assertTrue(self.op('vectors', day=DAY, query='BETANOTE')['hits'])
        self.compare('win2', 'b1', 'b2', 'Beta compare again')
        self.assertEqual(self.recent(), [('win2', 'Beta compare again')])


class PartialSource(ScopeCase):
    def test_partial_is_visible_everywhere_and_clears_after_recovery(self):
        alpha = session('ProjectAlpha', '请保存测试样本 ANOTE。')
        self.ingest(alpha)
        self.assertEqual(self.op('manual_refresh')['partial'], False)
        missing = dict(alpha, updated=TS + 60000, last_seq=1, events=None)
        self.ingest(missing)
        source = next(row for row in self.op('sources')['sources'] if row['source'] == 'bohrium')
        self.assertEqual(source['state'], 'partial')
        self.assertEqual(self.op('status')['index']['state'], 'partial')
        refreshed = self.op('manual_refresh')
        self.assertEqual(refreshed['partial'], True)
        self.assertEqual(self.op('status')['index']['state'], 'partial')
        self.assertEqual(self.op('overview')['partial'], True)
        days = self.op('reports')['days']
        self.assertTrue(days and all(day['partial'] for day in days))
        self.assertEqual(self.op('report', day=DAY)['partial'], True)
        first = self.op('nightly')
        second = self.op('nightly')
        self.assertEqual((first['partial'], second.get('skipped', False), second['partial']), (True, False, True))
        self.assertEqual(self.op('status')['index']['state'], 'partial')
        # The host provides the missing events again; a successful pass clears partial everywhere.
        self.ingest(session('ProjectAlpha', '请保存测试样本 ANOTE 已恢复。', when=TS + 60000, last_seq=1))
        recovered = self.op('manual_refresh')
        self.assertEqual(recovered['partial'], False)
        source = next(row for row in self.op('sources')['sources'] if row['source'] == 'bohrium')
        self.assertEqual(source['state'], 'ok')
        self.assertEqual(self.op('status')['index']['state'], 'ready')
        self.assertEqual(self.op('overview')['partial'], False)
        self.assertTrue(all(not day['partial'] for day in self.op('reports')['days']))
        self.assertEqual(self.op('report', day=DAY)['partial'], False)
        self.assertEqual(self.op('nightly')['partial'], False)
        self.assertTrue(self.op('nightly').get('skipped'))


class AuthorityFence(ScopeCase):
    def authorize(self, authority, identity, allowed):
        return self.op('authorize', authority=authority, identity=identity, allowed=allowed)

    def test_scope_change_purges_and_stale_reads_or_writes_are_rejected(self):
        alpha = session('a1', '请保存 ALPHANOTE。')
        second = session('a2', 'Alpha 第二段。')
        self.authorize('AUTH-A', 'ID-A', ['a1', 'a2', 'win1'])
        self.ingest(alpha, second, authority='AUTH-A')
        self.assertEqual(self.op('manual_refresh', authority='AUTH-A')['partial'], False)
        self.op('search', chat='win1', host='bohrium', query='ALPHANOTE', authority='AUTH-A')
        self.op('pair_compare', chat='win1', a='bohrium:a1', b='bohrium:a2', query='Alpha',
                authority='AUTH-A')
        self.assertEqual(self.recent('win1'), [('win1', 'Alpha')])

        # The host has verified account B's scope. Everything of A disappears before B is ingested.
        self.authorize('AUTH-B', 'ID-B', ['b1', 'win2'])
        self.assertEqual(list(self.db.execute('SELECT sid FROM catalog_v5')), [])
        self.assertEqual(self.db.execute('SELECT count(*) FROM comparisons').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM receiver_state').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM summary_snapshot').fetchone()[0], 0)
        state = self.db.execute("SELECT state FROM source_state WHERE source='bohrium'").fetchone()[0]
        self.assertEqual(state, 'never')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.op('pair_search', query='ALPHANOTE', authority='AUTH-A')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.op('search', chat='win1', host='bohrium', query='ALPHANOTE', authority='AUTH-A')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.ingest(alpha, authority='AUTH-A')
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.op('pair_compare', chat='win1', a='bohrium:a1', b='bohrium:a2', query='Alpha',
                    authority='AUTH-A')
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM receiver_state').fetchone()[0], 0)

        beta = session('b1', '这里记录 BETANOTE。')
        self.ingest(beta, authority='AUTH-B')
        self.assertEqual(self.op('manual_refresh', authority='AUTH-B')['partial'], False)
        self.assertIn('BETANOTE', json.dumps(self.op('overview', authority='AUTH-B'), ensure_ascii=False))
        self.assertNotIn('ALPHANOTE', json.dumps(self.op('report', day=DAY, authority='AUTH-B'), ensure_ascii=False))
        # An old background refresh cannot write its snapshot over B.
        with self.assertRaisesRegex(RuntimeError, '授权范围已变化'):
            self.op('manual_refresh', authority='AUTH-A')
        self.assertIn('BETANOTE', json.dumps(self.op('overview', authority='AUTH-B'), ensure_ascii=False))

        # Re-authorizing the original account rebuilds from the current authorization.
        self.authorize('AUTH-A2', 'ID-A', ['a1', 'a2', 'win1'])
        self.assertEqual(list(self.db.execute('SELECT sid FROM catalog_v5')), [])
        self.ingest(alpha, second, authority='AUTH-A2')
        self.op('manual_refresh', authority='AUTH-A2')
        self.assertIn('ALPHANOTE', json.dumps(self.op('overview', authority='AUTH-A2'), ensure_ascii=False))


NODE_SCOPE = r"""
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { registerHooks } from 'node:module'
import { Readable } from 'node:stream'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

registerHooks({ resolve:(name, context, next) => name !== '@deepseek-ai/dsh-tools' ? next(name, context)
  : { url:'data:text/javascript,export const defineTool = opts => opts', shortCircuit:true } })
const { apply } = await import(pathToFileURL(path.resolve('bohrium/host.js')))
const stamp = Date.now() - 86400000
const day = new Date(stamp + 8 * 3600000).toISOString().slice(0, 10)
const messages = { a1:'本次请记录 ALPHANOTE。', a2:'本次请记录 ASECOND。', win1:'测试窗口 WINDOWONE。',
  b1:'本次请记录 BETANOTE。', b2:'本次请记录 BSECOND。', win2:'测试窗口 WINDOWTWO。' }
const rows = Object.keys(messages).map(id => ({ id, kind:'user', updatedAt:stamp,
  workspacePath:path.join(process.env.HOME, id === 'win1' || id.startsWith('a') ? 'ProjectAlpha' : 'ProjectBeta') }))
const find = id => rows.find(row => row.id === id)
let principal = 'alpha', allowed = ['a1', 'a2', 'win1'], offline = false, retire
let blockA = false, gateHit = false, releaseGate
const gate = new Promise(resolve => { releaseGate = resolve })
const tools = new Map(), end = [], routes = []
const store = {
  readSessionDirectory:async () => { if (offline) throw new Error('offline'); return rows },
  readSession:async id => find(id), countSessionEvents:async () => 1,
  readSessionEventsOfType:async (id, type) => {
    if (blockA && id === 'a1' && type === 'user/message') { gateHit = true; await gate }
    return type === 'user/message' ? [{ seq:0, type, event:{
      type, seq:0, time:stamp, data:{ source:{ kind:'user' }, message:{ content:[{ type:'text', text:messages[id] }] } } } }] : []
  },
}
const access = async ids => ({ generation:principal, scope:principal,
  sessionIds:ids.filter(id => allowed.includes(id)), legacySessionIds:[] })
const ctx = { effect(fn) { const off = fn(); if (typeof off === 'function') end.push(off) }, get:name => ({
  brainStore:store, brainSessionAccess:access, brainConversationProtocol:{ onReady:() => () => {} } })[name],
  on:(kind, fn) => { if (kind === 'brain/identity-retire') retire = fn; return () => {} },
  tools:{ register:tool => { tools.set(tool.name, tool); return () => tools.delete(tool.name) } },
  webServer:{ register:route => { routes.push(route); return () => {} } } }
class Response extends EventEmitter { writeHead(status) { this.status = status } end(body) { this.body = JSON.parse(body); this.writableEnded = true } }
async function send(sessionId, op, params = {}) {
  const req = Readable.from([Buffer.from(JSON.stringify({ sessionId, op, ...params }))])
  req.method = 'POST'; req.url = routes[0].path
  const res = new Response(); await routes[0].handler(req, res)
  return { status:res.status, body:res.body }
}
async function context(sessionId) {
  const req = Readable.from([]); req.method = 'GET'; req.url = routes[0].path + '?sessionId=' + sessionId
  const res = new Response(); await routes[0].handler(req, res)
  return { status:res.status, body:res.body }
}
async function tool(sessionId, name, params) {
  return tools.get(name).execute(params, { agent:{ session:{ id:sessionId } }, signal:new AbortController().signal })
}
const titles = result => result.body.projects.map(project => path.basename(project.cwd))
const findings = result => result.body.reports.flatMap(group => group.findings.map(item => item.quote))
const sessions = result => result.body.reports.flatMap(group => group.findings.map(item => item.session))
apply(ctx, { python:process.argv[2] })
try {
  assert.equal((await send('win1', 'manual_refresh')).status, 200)
  assert.equal((await send('win1', 'pair_compare', { a:'bohrium:a1', b:'bohrium:a2', query:'Alpha compare' })).status, 200)
  const selfPanel = await send('win1', 'pair_search', { query:'WINDOWONE', scope:{ cwd:[find('win1').workspacePath] } })
  assert.equal(selfPanel.body.total, 0)
  assert.equal((await tool('win1', 'memory_find_sessions', { query:'WINDOWONE', project_only:true })).total, 0)
  const before = await context('win1')
  assert.equal(before.status, 200)
  assert.match(before.body.auth, /^[0-9a-f]{16}$/)

  retire(); principal = 'beta'; allowed = ['b1', 'b2', 'win2']
  assert.equal((await send('win2', 'pair_search', { query:'ALPHANOTE' })).body.total, 0)
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  const report = await send('win2', 'report', { day })
  assert.ok(findings(report).some(text => text.includes('BETANOTE')))
  assert.ok(findings(report).every(quote => !quote.includes('ALPHANOTE')))
  assert.ok(sessions(report).every(sid => ['bohrium:b1','bohrium:b2','bohrium:win2'].includes(sid)))
  const daily = await tool('win2', 'memory_search_daily_reports', { query:'ALPHANOTE', day })
  assert.deepEqual(daily.hits, [])
  await send('win2', 'pair_compare', { a:'bohrium:b1', b:'bohrium:b2', query:'Beta compare' })
  assert.deepEqual((await send('win2', 'latest_pair')).body.recent.map(item => [item.chat, item.query]), [['win2', 'Beta compare']])
  await send('win2', 'manual_refresh')
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  assert.equal((await tool('win2', 'memory_search_daily_reports', { query:'ALPHANOTE', day })).hits.length, 0)
  assert.deepEqual((await send('win2', 'latest_pair')).body.recent.map(item => item.chat), ['win2'])

  // Source disabled: old B summaries/reports/comparisons disappear immediately.
  assert.equal((await send('win2', 'set_source', { source:'bohrium', enabled:false })).status, 200)
  assert.deepEqual(titles(await send('win2', 'overview')), [])
  assert.deepEqual(await findings(await send('win2', 'report', { day })), [])
  assert.deepEqual((await tool('win2', 'memory_search_daily_reports', { query:'BETANOTE', day })).hits, [])
  assert.deepEqual((await send('win2', 'latest_pair')).body.recent || [], [])
  // Re-enable and rebuild from the still-authorized sessions.
  await send('win2', 'set_source', { source:'bohrium', enabled:true })
  assert.equal((await send('win2', 'manual_refresh')).status, 200)
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  assert.ok(findings(await send('win2', 'report', { day })).some(text => text.includes('BETANOTE')))

  // Temporary directory failure: 503, no data, DB retained until the host is reachable again.
  offline = true
  const offlineGet = await context('win2')
  assert.equal(offlineGet.status, 503)
  const offlinePost = await send('win2', 'overview')
  assert.equal(offlinePost.status, 503)
  assert.equal(offlinePost.body.projects, undefined)
  offline = false
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  const still = await context('win2')
  assert.equal(still.status, 200)
  assert.notEqual(still.body.auth, before.body.auth)
  // A retirement observed while the directory is unreachable is a revocation, not a retryable
  // offline snapshot: the frontend must clear instead of keeping the old window.
  offline = true
  retire()
  assert.equal((await context('win2')).status, 403)
  assert.equal((await send('win2', 'overview')).status, 403)
  offline = false
  assert.equal((await context('win2')).status, 200)

  // Explicit scope shrink: current window is no longer authorized -> 403 and its cache is removed.
  allowed = ['b1', 'b2']
  assert.equal((await context('win2')).status, 403)
  assert.equal((await send('win2', 'overview')).status, 403)
  allowed = ['b1', 'b2', 'win2']
  await send('win2', 'manual_refresh')
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  assert.ok(findings(await send('win2', 'report', { day })).some(text => text.includes('BETANOTE')))

  // A background refresh of the old identity is cancelled while it is reading; the next scope succeeds.
  principal = 'alpha'; allowed = ['a1', 'a2', 'win1']; retire()
  blockA = true
  const slow = send('win1', 'manual_refresh')
  for (let i = 0; i < 2000 && !gateHit; i++) await new Promise(resolve => setTimeout(resolve, 5))
  assert.equal(gateHit, true)
  principal = 'beta'; allowed = ['b1', 'b2', 'win2']; retire()
  releaseGate()
  const cancelled = await slow
  assert.ok([403, 503].includes(cancelled.status), 'old refresh must not report success')
  assert.equal(cancelled.body.projects, undefined)
  assert.equal((await send('win2', 'manual_refresh')).status, 200)
  assert.deepEqual(titles(await send('win2', 'overview')), ['ProjectBeta'])
  assert.ok(findings(await send('win2', 'report', { day })).some(text => text.includes('BETANOTE')))
  assert.ok(findings(await send('win2', 'report', { day })).every(quote => !quote.includes('ALPHANOTE')))
  console.log('SCOPE_ROUTE_OK')
} finally { for (const fn of end.reverse()) await fn() }
"""


@unittest.skipUnless(NODE, 'node is required for the host scenario')
class NodeScopeRoute(unittest.TestCase):
    def test_scope_route_switch_disable_offline_and_revoke(self):
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / 'scope-check.mjs'
            script.write_text(NODE_SCOPE, encoding='utf-8')
            done = subprocess.run(
                [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'scripts/isolated.py'), '--',
                 NODE, str(script), sys.executable],
                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=180)
        self.assertEqual(done.returncode, 0, done.stdout + '\n' + done.stderr)
        self.assertIn('SCOPE_ROUTE_OK', done.stdout)


if __name__ == '__main__':
    unittest.main()
