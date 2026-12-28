import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { setTimeout as sleep } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { createMemoryHost } from './host-core.js'
import { startNightly } from './night-schedule.js'
import { renderTool } from './tool-render.js'

// Stands in for `memory.py --search-worker`. plan.json says per operation how it misbehaves; everything it sees goes to log.jsonl.
const FAKE = String.raw`
import { appendFileSync, readFileSync } from 'node:fs'
import { setTimeout as sleep } from 'node:timers/promises'
const dir = process.env.FAKE_DIR, counts = {}, open = new Map()
const note = entry => appendFileSync(dir + '/log.jsonl', JSON.stringify({ pid:process.pid, at:Date.now(), ...entry }) + '\n')
const plan = () => { try { return JSON.parse(readFileSync(dir + '/plan.json', 'utf8')) } catch { return {} } }
const send = packet => process.stdout.write(JSON.stringify(packet) + '\n')
note({ event:'start', argv:process.argv.slice(2), names:Object.keys(process.env),
  env:Object.fromEntries(Object.entries(process.env).filter(([name]) => /^(ASM_|AGENT_MEMORY_HOST$)/.test(name))) })
process.on('exit', () => note({ event:'exit' }))
async function answer({ id, args }) {
  const act = { ...plan()[args.op], ...args.fake }, quit = new AbortController(), turn = counts[args.op] = (counts[args.op] ?? 0) + 1
  note({ event:'request', op:args.op, args })
  open.set(id, act.deaf ? new AbortController() : quit)
  if (act.stdout) process.stdout.write(act.stdout)
  if (act.crash !== undefined) { process.stderr.write('Traceback (most recent call last):\nRuntimeError: 模拟崩溃\n'); process.exit(act.crash) }
  for (const event of act.progress ?? []) send({ event:'progress', id, ...event })
  for (const end = Date.now() + (args.semantic === false ? 0 : act.block ?? 0); Date.now() < end;);
  try {
    const wait = act.hang ? 1e8 : (act.delay ?? 0) + (args.semantic === false ? 0 : act.model ?? 0)
    if (wait) await sleep(wait, undefined, { signal:quit.signal })
    if (act.error !== undefined) send({ id, error:act.error })
    else if (turn <= (act.busy ?? 0)) send({ id, result:{ busy:true } })
    else send({ id, result:{ op:args.op, pid:process.pid, semantic:args.semantic ?? true, ...(act.turns?.[turn - 1] ?? act.result) } })
    note({ event:'answer', op:args.op })
  } catch { send({ id, error:'检索已取消' }); note({ event:'cancelled', op:args.op }) }
}
let text = ''
process.stdin.setEncoding('utf8').on('data', chunk => {
  const lines = (text += chunk).split('\n')
  text = lines.pop()
  for (const line of lines) {
    const packet = JSON.parse(line)
    if (packet.cancel) { note({ event:'cancel' }); open.get(packet.cancel)?.abort() } else void answer(packet)
  }
}).on('end', () => { note({ event:'eof' }); if (plan().ignoreEof) setInterval(() => {}, 1000); else process.exit(0) })
`

const alive = pid => { try { process.kill(pid, 0); return true } catch { return false } }
async function until(check, ms = 8000) {
  const end = Date.now() + ms
  for (let value; ; await sleep(10)) {
    if ((value = await check())) return value
    if (Date.now() > end) assert.fail('等待超时：' + check)
  }
}
const timed = async promise => { const from = performance.now(); await promise.catch(() => {}); return performance.now() - from }

// A host with the fake backend. `options` may be a function of { dir, node }. After each test every process must be gone.
function lab(t, options = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'asm 宿主 ')), file = join(dir, 'log.jsonl')
  writeFileSync(join(dir, 'fake.mjs'), FAKE)
  const set = value => writeFileSync(join(dir, 'plan.json'), JSON.stringify(value))
  const log = () => existsSync(file) ? readFileSync(file, 'utf8').trim().split('\n').map(line => JSON.parse(line)) : []
  const node = (...args) => ({ command:process.execPath, args:[join(dir, 'fake.mjs'), ...args] })
  const { plan = {}, limits, ...rest } = typeof options === 'function' ? options({ dir, node }) : options
  const hidden = (command, args, options) => { assert.equal(options.windowsHide, true); return spawn(command, args, options) }
  const settings = { backend:'memory.py', python:async () => node(), modelPython:undefined, env:{ ...process.env, FAKE_DIR:dir }, spawn:hidden,
    limits:{ cancel:400, kill:1500, poll:40, ...limits }, ...rest }
  const host = createMemoryHost(settings)
  set(plan)
  const undo = []
  const events = name => log().filter(entry => entry.event === name)
  const pids = () => [...new Set(log().map(entry => entry.pid))]
  t.after(async () => {
    for (const end of [...undo, host.stop]) await end()
    assert.deepEqual(pids().filter(alive), [], '遗留进程')
    rmSync(dir, { recursive:true, force:true, maxRetries:5 })
  })
  return { host, node, settings, undo, set, log, events, pids, starts:() => events('start').length, asked:() => events('request').map(entry => entry.op) }
}

test('requests share one process and run at the same time', async t => {
  const { host, starts } = lab(t)
  await host.call({ op:'overview' })
  const from = performance.now()
  const answers = await Promise.all([1, 2, 3, 4].map(n => host.call({ op:'report', day:String(n), fake:{ delay:600, result:{ n } } })))
  assert.deepEqual(answers.map(a => a.n), [1, 2, 3, 4])
  assert.ok(performance.now() - from < 1800, '应同时处理')
  assert.equal(starts(), 1)
})

test('a fifth request waits in the host, where it can be withdrawn and is not mistaken for slow', async t => {
  const { host, asked, events } = lab(t, { limits:{ semantic:700 } })
  await host.call({ op:'overview' })
  const four = [1, 2, 3, 4].map(() => host.call({ op:'handoff', fake:{ delay:900 } }))
  const user = new AbortController(), left = host.call({ op:'report' }, { signal:user.signal }), next = host.call({ op:'pair_search', query:'甲' })
  await until(() => asked().length === 5)
  user.abort()
  await assert.rejects(left, { name:'AbortError' })
  assert.deepEqual([(await next).semantic, 'semantic_error' in await next], [true, false])
  await Promise.all(four)
  assert.deepEqual([asked().includes('report'), events('cancel').length, events('request').at(-1).op], [false, 0, 'pair_search'])
})

test('long answers, unusual line separators and foreign output on stdout do no harm', async t => {
  const { host, starts } = lab(t)
  const body = '甲\u2028乙\u2029丙\u0085丁🚀\r\n'.repeat(60_000)
  const result = await host.call({ op:'transcript', fake:{ stdout:'Warning: 库的提示\n123\nnull\n{"id":77,"result":{}}\n[1\n', result:{ body } } })
  assert.equal(result.body, body)
  await assert.rejects(host.call({ op:'report', fake:{ error:'该日期的日报尚未生成' } }), /^Error: 该日期的日报尚未生成$/)
  await assert.rejects(host.call({ op:'report', fake:{ error:'' } }), /没有给出原因/)
  assert.equal(starts(), 1)
})

test('cancelling a slow query answers at once and does not hold up the next one', async t => {
  const { host, asked, events, starts } = lab(t)
  await host.call({ op:'overview' })
  const user = new AbortController()
  const slow = host.call({ op:'pair_search', query:'慢', fake:{ hang:true } }, { signal:user.signal })
  await until(() => asked().includes('pair_search'))
  const left = timed(slow)
  user.abort()
  await assert.rejects(slow, { name:'AbortError', message:'检索已取消' })
  assert.ok(await left < 300)
  assert.ok(await timed(host.call({ op:'pair_search', query:'快' })) < 1000)
  await until(() => events('cancelled').length === 1)
  assert.deepEqual([asked(), starts()], [['overview', 'pair_search', 'pair_search'], 1])
})

test('a process that ignores the cancel is replaced: reads move on once, changes are reported', async t => {
  const { host, asked, pids } = lab(t)
  const { pid } = await host.call({ op:'overview' })
  const user = new AbortController()
  const stuck = host.call({ op:'pair_search', query:'卡住', fake:{ hang:true, deaf:true } }, { signal:user.signal })
  const read = host.call({ op:'reports', fake:{ delay:900 } }), change = host.call({ op:'classify', fake:{ delay:900 } })
  await until(() => asked().length === 4)
  user.abort()
  await assert.rejects(stuck, { name:'AbortError' })
  await assert.rejects(change, /没有响应/)
  const moved = await read
  assert.notEqual(moved.pid, pid)
  assert.equal(alive(pid), false)
  assert.deepEqual(asked(), ['overview', 'pair_search', 'reports', 'classify', 'reports'])
  assert.equal(pids().length, 2)
})

test('a request cancelled before or during the start is never sent', async t => {
  let found
  const { host, node, asked, starts } = lab(t, { python:() => new Promise(resolve => { found = resolve }) })
  await assert.rejects(host.call({ op:'overview' }, { signal:AbortSignal.abort() }), { name:'AbortError' })
  assert.equal(found, undefined)
  const user = new AbortController(), early = host.call({ op:'search', query:'甲', chat:'c' }, { signal:user.signal })
  user.abort()
  await assert.rejects(early, { name:'AbortError' })
  found(node())
  await sleep(300)
  assert.deepEqual([asked(), starts()], [[], 0])
  await host.call({ op:'overview' })
  assert.deepEqual([asked(), starts()], [['overview'], 1])
})

test('slow semantic search falls back to keywords and stays off for five minutes', async t => {
  let now = 1796000000000
  const { host, events } = lab(t, { clock:() => now, limits:{ semantic:300 } })
  await host.call({ op:'overview' })
  const search = () => host.call({ op:'search', query:'光栅', chat:'c', fake:{ model:60_000 } })
  const first = await search()
  assert.deepEqual([first.semantic, first.semantic_error], [false, '语义检索响应过慢，暂时只用关键词。'])
  assert.ok(await timed(search()) < 250)
  assert.equal((await host.call({ op:'segments', session:'a', query:'光栅', fake:{ model:60_000 } })).error, '语义检索响应过慢，暂时只用关键词。')
  const plain = await host.call({ op:'pair_search', query:'光栅', semantic:false })
  assert.equal('semantic_error' in plain, false)
  now += 5 * 60_000
  assert.equal((await host.call({ op:'pair_search', query:'光栅' })).semantic, true)
  now -= 6 * 60_000                         // still suspended, unless a clock that was set back is recognised
  assert.equal((await host.call({ op:'pair_search', query:'光栅' })).semantic, true)
  const sent = events('request').filter(entry => entry.op === 'search').map(entry => entry.args)
  assert.deepEqual(sent.map(args => args.semantic), [undefined, false, false])
  // A late answer of the slow attempt has the lowest number and cannot replace the list that was shown.
  assert.ok(sent[0].seq < sent[1].seq && sent[1].seq < sent[2].seq && sent.every(args => Number.isSafeInteger(args.seq)))
})

test('a model interpreter that is installed later is used from the next start on', async t => {
  let installed = false
  const { host, events } = lab(t, ({ node }) => ({ modelPython:() => installed ? node('模型') : null, limits:{ idle:100 } }))
  const usual = await host.call({ op:'pair_search', query:'光栅' })
  assert.equal('semantic_error' in usual, false)
  installed = true
  await host.sync('manual')
  await until(() => events('eof').length === 3)
  await host.call({ op:'pair_search', query:'光栅' })
  assert.deepEqual(events('start').map(entry => entry.argv.includes('模型')), [false, false, true, true])
})

test('reloadModel retires a live base worker so an installed model is used without waiting for idle', async t => {
  let installed = false
  const { host, events } = lab(t, ({ node }) => ({ modelPython:() => installed ? node('模型') : null, limits:{ idle:10_000 } }))
  await host.call({ op:'overview' })
  assert.deepEqual(events('start').map(entry => entry.argv.includes('模型')), [false])
  installed = true
  host.reloadModel()
  await until(() => events('eof').length === 1)
  const found = await host.call({ op:'pair_search', query:'光栅' })
  assert.equal(found.semantic, true)
  assert.deepEqual(events('start').map(entry => entry.argv.includes('模型')), [false, true])
})

test('when the model freezes the whole process, the keyword search moves to a fresh one', async t => {
  const { host, asked, pids } = lab(t, { limits:{ semantic:300 } })
  const { pid } = await host.call({ op:'overview' })
  const found = await host.call({ op:'pair_search', query:'光栅', fake:{ block:20_000 } })
  assert.deepEqual([found.semantic, found.semantic_error, found.pid === pid], [false, '语义检索响应过慢，暂时只用关键词。', false])
  assert.deepEqual([asked(), alive(pid), pids().length], [['overview', 'pair_search', 'pair_search'], false, 2])
})

test('a model interpreter that starts but stays mute is given up after the second time', async t => {
  const { host, starts } = lab(t, { modelPython:{ command:process.execPath, args:['-e', 'setInterval(() => {}, 1000)', '--'] }, limits:{ query:400, cancel:100 } })
  for (let i = 0; i < 2; i++) await assert.rejects(host.call({ op:'overview' }), /没有完成/)
  const result = await until(() => host.call({ op:'pair_search', query:'光栅' }).catch(() => null))
  assert.match(result.semantic_error, /已改用基础 Python：启动后一直没有响应/)
  assert.equal(starts(), 1)
})

test('reloadModel re-arms a model interpreter that was given up, so a repaired install is used', async t => {
  let fixed = false
  const mute = { command:process.execPath, args:['-e', 'setInterval(() => {}, 1000)', '--'] }
  const { host, events } = lab(t, ({ node }) => ({
    modelPython:() => fixed ? node('模型') : mute, limits:{ query:400, cancel:100 },
  }))
  for (let i = 0; i < 2; i++) await assert.rejects(host.call({ op:'overview' }), /没有完成/)
  const fallback = await until(() => host.call({ op:'pair_search', query:'光栅' }).catch(() => null))
  assert.match(fallback.semantic_error, /已改用基础 Python：启动后一直没有响应/)
  fixed = true
  host.reloadModel()
  const found = await until(() => host.call({ op:'pair_search', query:'光栅' }).catch(() => null))
  assert.equal(found.semantic, true)
  assert.ok(events('start').some(entry => entry.argv.includes('模型')), 'the repaired model worker must be tried again')
})

test('a model interpreter that cannot start is replaced by the plain one', async t => {
  const broken = { 'not there':'C:/没有/python.exe', 'ends at once':{ command:process.execPath, args:['-e', 'console.error("No Python at C:/old");process.exit(103)', '--'] } }
  for (const [name, tool] of Object.entries(broken)) await t.test(name, async t => {
    let looked = 0
    const { host, starts, asked } = lab(t, { modelPython:async () => (looked++, tool) })
    const [found, saved] = await Promise.all([host.call({ op:'pair_search', query:'光栅' }), host.call({ op:'classify' })])
    assert.match(found.semantic_error, /语义检索环境无法启动/)
    assert.equal(saved.op, 'classify')
    assert.match((await host.call({ op:'pair_search', query:'光栅' })).semantic_error, /语义检索环境无法启动/)
    assert.deepEqual([looked, starts(), asked().sort()], [1, 1, ['classify', 'pair_search', 'pair_search']])
  })
})

test('a crash is reported once and readable; three within a minute pause new starts', async t => {
  let now = 1796000000000
  const { host, starts, set } = lab(t, { clock:() => now, plan:{ report:{ crash:3 } } })
  const waiting = host.call({ op:'overview', fake:{ delay:5000 } })
  await assert.rejects(host.call({ op:'report' }), /意外退出（代码 3）：RuntimeError: 模拟崩溃/)
  await assert.rejects(waiting, /意外退出/)
  assert.equal((await host.call({ op:'overview' })).op, 'overview')
  await assert.rejects(host.call({ op:'report' }), /意外退出/)
  await assert.rejects(host.call({ op:'report' }), /意外退出/)
  assert.equal(starts(), 3)
  await assert.rejects(host.call({ op:'overview' }), /连续退出，30 秒后.*模拟崩溃/)
  assert.equal(starts(), 3)
  set({})
  now += 31_000
  assert.equal((await host.call({ op:'overview' })).op, 'overview')
})

test('a missing Python is explained and looked up again', async t => {
  const { host, node, starts } = lab(t, { python:(() => { let n = 0; return async () => { if (!n++) throw new Error('运行环境尚未准备好'); return n === 2 ? 'C:/没有/python.exe' : null } })() })
  await assert.rejects(host.call({ op:'overview' }), /运行环境尚未准备好/)
  await assert.rejects(host.call({ op:'overview' }), /找不到 Python 程序（C:\/没有\/python\.exe）/)
  await assert.rejects(host.call({ op:'overview' }), /没有找到可用的 Python/)
  assert.equal(starts(), 0)
  const store = lab(t, { python:{ command:process.execPath, args:['-e', 'console.error("Python was not found");process.exit(9009)', '--'] } })
  if (process.platform === 'win32') await assert.rejects(store.host.call({ op:'overview' }), /找不到 Python 程序/)
})

test('the general limit stops a request and an idle process leaves by itself', async t => {
  const { host, events, pids } = lab(t, { limits:{ query:500, idle:300 } })
  await host.call({ op:'overview' })
  await assert.rejects(host.call({ op:'handoff', fake:{ hang:true } }), /没有完成，已停止/)
  await until(() => events('cancelled').length === 1)
  await until(() => events('eof').length === 1 && !pids().some(alive))
  assert.equal((await host.call({ op:'overview' })).op, 'overview')
  assert.equal(pids().length, 2)
})

test('after stop nothing runs and nothing starts, whatever was going on', async t => {
  const situations = {
    request:async ({ host, asked }) => { const p = host.call({ op:'pair_search', query:'甲', fake:{ hang:true, deaf:true } }); await until(() => asked().length); return [p] },
    start:async ({ host }) => [host.call({ op:'overview' }), host.sync('manual')],
    indexing:async ({ host, asked }) => {
      const all = [host.sync('manual'), host.sync('nightly'), host.sync('register', { folders:['a'] })]
      await until(() => asked().includes('manual_refresh'))
      return all
    },
    'deaf process':async ({ host, asked }) => { const p = host.call({ op:'pair_search', query:'甲', fake:{ hang:true } }); await until(() => asked().length); return [p] },
  }
  for (const [name, prepare] of Object.entries(situations)) await t.test(name, async t => {
    let spawned = 0
    const place = lab(t, { plan:{ manual_refresh:{ hang:true }, ignoreEof:name === 'deaf process' }, spawn:(...args) => (spawned++, spawn(...args)) })
    const open = (await prepare(place)).map(promise => assert.rejects(promise, /插件已停用/))
    const seen = spawned, from = performance.now()
    await Promise.all([place.host.stop(), place.host.stop()])
    const needed = performance.now() - from
    assert.ok(name === 'deaf process' ? needed > 1400 && needed < 4000 : needed < 1400, `停用用了 ${needed} 毫秒`)
    await Promise.all(open)
    assert.deepEqual(place.pids().filter(alive), [])
    await assert.rejects(place.host.call({ op:'pair_search', query:'甲' }), /插件已停用/)
    await assert.rejects(place.host.sync('manual'), /插件已停用/)
    await sleep(300)
    assert.deepEqual([spawned, place.host.status().running], [seen, false])
  })
})

test('an application that leaves without stopping the host takes the processes along', async t => {
  const before = process.listenerCount('exit'), { host } = lab(t)
  const { pid } = await host.call({ op:'overview' })
  assert.equal(process.listenerCount('exit'), before + 1)
  process.listeners('exit').at(-1)()
  await until(() => !alive(pid) && process.listenerCount('exit') === before)
})

test('twenty quick start and stop cycles leave no process, timer or listener', async t => {
  const count = () => process.getActiveResourcesInfo().filter(name => /Process|Pipe|Timeout/.test(name)).length
  const before = [count(), process.listenerCount('exit')], children = []
  const { host, pids } = lab(t, { limits:{ delay:1 }, spawn:(...args) => { const child = spawn(...args); children.push(child); return child } })
  for (let i = 0; i < 20; i++) {
    host.start()
    host.start()
    const work = [host.call({ op:'overview' }), host.sync('manual'), host.call({ op:'pair_search', query:'甲', fake:{ hang:true } })]
    for (const promise of work) promise.catch(() => {})
    if (i % 4 === 1) await sleep(i * 15)
    const end = host.stop()
    if (i % 5 === 4) await end
  }
  await host.stop()
  assert.ok(children.length > 10)
  assert.deepEqual([children.filter(child => alive(child.pid)).length, pids().filter(alive)], [0, []])
  await sleep(50)
  assert.deepEqual([count(), process.listenerCount('exit')], before)
  host.start()
  assert.equal((await host.call({ op:'overview' })).op, 'overview')
})

test('index runs never overlap and equal requests are joined', async t => {
  const { host, asked, events, log } = lab(t, { plan:{ manual_refresh:{ delay:300, result:{ days:1, partial:false } }, nightly:{ delay:100 } } })
  const all = [host.sync('manual'), host.sync('manual'), host.sync('nightly'), host.sync('register', { folders:['甲', '乙'] }), host.sync('register', { folders:['乙', '丙'] })]
  assert.equal(host.status().running, true)
  const [first, second, night, folder, folders] = await Promise.all(all)
  assert.deepEqual([first.joined, second.joined, night.joined, folder.joined, folders.joined], [undefined, true, undefined, undefined, true])
  assert.deepEqual([first.days, first.minilm.op], [1, 'minilm_index'])
  assert.deepEqual(asked(), ['manual_refresh', 'minilm_index', 'nightly', 'minilm_index', 'sync', 'minilm_index'])
  const request = op => events('request').find(entry => entry.op === op).args
  assert.deepEqual([request('manual_refresh').hour, request('nightly').hour], [23, 23])
  assert.deepEqual([request('sync').kind, request('sync').folders], ['register', ['甲', '乙', '丙']])
  assert.deepEqual(log().map(entry => entry.event).filter(name => name === 'start' || name === 'exit'), ['start', 'exit', 'start', 'exit', 'start', 'exit'])
  assert.equal(host.status().running, false)
})

test('asking again for a folder that is being read joins that run, another folder does not', async t => {
  const { host, asked, events } = lab(t, { plan:{ sync:{ delay:400 } } })
  const first = host.sync('register', { folders:['甲', '乙'] })
  await until(() => asked().includes('sync'))
  const [, same, other] = await Promise.all([first, host.sync('register', { folders:['乙'] }), host.sync('register', { folders:['丙'] })])
  assert.deepEqual([same.joined, other.joined], [true, undefined])
  assert.deepEqual(events('request').filter(entry => entry.op === 'sync').map(entry => entry.args.folders), [['甲', '乙'], ['丙']])
})

test('a manual refresh joins the nightly run, unless that had nothing to do', async t => {
  const { host, asked, set } = lab(t, { plan:{ nightly:{ delay:300, result:{ days:2, partial:false } } } })
  const [, joined] = await Promise.all([host.sync('nightly'), host.sync('manual')])
  assert.deepEqual([joined.days, joined.joined, asked().includes('manual_refresh')], [2, true, false])
  set({ nightly:{ delay:300, result:{ skipped:true } }, manual_refresh:{ result:{ days:3 } } })
  const [skipped, real] = await Promise.all([host.sync('nightly'), host.sync('manual')])
  assert.deepEqual([skipped.skipped, real.days, real.joined], [true, 3, undefined])
})

test('a range change during a nightly scan queues one manual pass and joins its next caller', async t => {
  const { host, asked, events } = lab(t, { plan:{
    nightly:{ delay:300, result:{ partial:false } }, index_manage:{ result:{ saved:true } },
    manual_refresh:{ delay:40, result:{ days:90, partial:false } },
  } })
  const night = host.sync('nightly')
  await until(() => asked().includes('nightly'))
  await host.call({ op:'index_manage', action:'set_index_days', days:90 })
  const first = host.sync('manual'), second = host.sync('manual')
  assert.equal(asked().includes('manual_refresh'), false)
  const [, scanned, joined] = await Promise.all([night, first, second])
  assert.deepEqual([scanned.days, scanned.joined, joined.joined], [90, undefined, true])
  assert.equal(asked().filter(op => op === 'manual_refresh').length, 1)
  assert.ok(events('request').find(event => event.op === 'manual_refresh').at >
    events('answer').find(event => event.op === 'nightly').at)
})

test('enabling a source during a nightly scan schedules a fresh manual scan', async t => {
  const { host, asked } = lab(t, { plan:{
    nightly:{ delay:300, result:{ partial:false } }, manual_refresh:{ delay:40, result:{ partial:false } },
  } })
  const night = host.sync('nightly')
  await until(() => asked().includes('nightly'))
  await host.call({ op:'set_source', source:'codex', enabled:true })
  const manual = host.sync('manual')
  await Promise.all([night, manual])
  assert.equal(asked().filter(op => op === 'manual_refresh').length, 1)
})

test('index status does not mark the running scan outdated', async t => {
  const { host, asked } = lab(t, { plan:{
    nightly:{ delay:300, result:{ partial:false } }, manual_refresh:{ result:{ partial:false } },
  } })
  const night = host.sync('nightly')
  await until(() => asked().includes('nightly'))
  await host.call({ op:'index_manage', action:'status' })
  const manual = host.sync('manual')
  const [, joined] = await Promise.all([night, manual])
  assert.equal(joined.joined, true)
  assert.equal(asked().includes('manual_refresh'), false)
})

test('a registered folder is indexed in the background, also during a full run', async t => {
  const { host, asked, events } = lab(t, { plan:{ manual_refresh:{ delay:700 }, register_archive:{ result:{ source:'local-1', folder:'E:/导出' } }, sync:{ error:'目录读取失败' } } })
  const full = host.sync('manual')
  await until(() => asked().includes('manual_refresh'))
  const saved = await host.call({ op:'register_archive', name:'测试端', folder:'e:/导出/' })
  assert.deepEqual([saved.source, saved.folder, saved.indexing, host.status().running], ['local-1', 'E:/导出', true, true])
  assert.equal(asked().includes('sync'), false)
  await full
  await until(() => !host.status().running)
  assert.deepEqual(events('request').filter(entry => entry.op === 'sync').map(entry => entry.args.folders), [['E:/导出']])
  assert.deepEqual([host.status().error, host.status().lastResult.kind], ['目录读取失败', 'register'])
})

test('while another window indexes, this one waits, shows its progress and then does its own part', async t => {
  const other = { kind:'nightly', phase:'scan', source:'codex', done:3, total:40 }
  const { host, asked, set } = lab(t, { plan:{ manual_refresh:{ busy:2, result:{ days:1 } }, status:{ turns:[{ index:{ running:other } }, { index:{ running:null } }] } }, limits:{ poll:150, busy:3000 } })
  const done = host.sync('manual')
  const shown = await until(() => host.status().progress?.waiting && host.status().progress)
  assert.deepEqual([shown.kind, shown.source, shown.done, shown.total], ['manual', 'codex', 3, 40])
  assert.equal((await done).days, 1)
  assert.deepEqual(asked(), ['manual_refresh', 'status', 'status', 'manual_refresh', 'status', 'manual_refresh', 'minilm_index'])
  set({ manual_refresh:{ busy:1e9 }, status:{ result:{ index:{ running:other } } } })
  await assert.rejects(host.sync('manual'), /另一个窗口一直在更新索引/)
  assert.match(host.status().error, /另一个窗口/)
})

test('the vector phase uses the model interpreter and never fails the refresh', async t => {
  const { host, asked, events, node, set } = lab(t, { plan:{ manual_refresh:{ result:{ days:4, partial:false } } }, modelPython:async () => node('模型'), limits:{ stall:400 } })
  const first = await host.sync('manual')
  assert.deepEqual([first.days, first.minilm.op], [4, 'minilm_index'])
  assert.deepEqual(events('start').map(entry => entry.argv.includes('模型')), [false, true])
  set({ manual_refresh:{ result:{ days:5 } }, minilm_index:{ crash:1 } })
  const crashed = await host.sync('manual')
  assert.equal(crashed.days, 5)
  assert.match(crashed.minilm.error, /意外退出（代码 1）：RuntimeError/)
  // Reports of progress prove that a long run is alive. Silence ends it.
  set({ manual_refresh:{ result:{ days:6 } }, minilm_index:{ progress:[{ done:1, total:9 }], hang:true, deaf:true } })
  const silent = host.sync('manual')
  assert.deepEqual({ ...await until(() => host.status().progress?.total && host.status().progress), started:0 }, { kind:'manual', phase:'vectors', started:0, done:1, total:9 })
  const result = await silent
  assert.deepEqual([result.days, host.status().error, host.status().lastResult.days], [6, '', 6])
  assert.match(result.minilm.error, /没有进展/)
  assert.equal(asked().filter(op => op === 'manual_refresh').length, 3)
})

test('children get exactly the given environment, or that of the host when none is given', async t => {
  process.env.ASM_LEAK = '宿主自己的变量'
  t.after(() => { delete process.env.ASM_LEAK; delete process.env.FAKE_DIR })
  const kept = Object.fromEntries(['SystemRoot', 'PATH', 'ELECTRON_RUN_AS_NODE'].filter(name => process.env[name]).map(name => [name, process.env[name]]))
  const given = lab(t, ({ dir, node }) => ({ host:'bohrium', env:{ ...kept, FAKE_DIR:dir, ASM_A:'基础', ASM_B:'保留' }, python:async () => ({ ...node(), env:{ asm_a:'覆盖' } }) }))
  await given.host.call({ op:'overview' })
  await given.host.sync('manual')
  assert.equal(given.starts(), 2)
  for (const child of given.events('start')) {
    assert.deepEqual([child.env.ASM_LEAK, child.env.ASM_B, child.env.AGENT_MEMORY_HOST], [undefined, '保留', 'bohrium'])
    if (process.platform === 'win32') assert.deepEqual(child.names.filter(name => /^asm_a$/i.test(name)), ['asm_a'])
    assert.deepEqual(child.argv.slice(-5), ['-B', '-X', 'utf8', 'memory.py', '--search-worker'])
  }
  const own = lab(t, ({ dir }) => (process.env.FAKE_DIR = dir, { env:undefined }))
  await own.host.call({ op:'overview' })
  assert.deepEqual([own.events('start')[0].env.ASM_LEAK, own.events('start')[0].env.AGENT_MEMORY_HOST], ['宿主自己的变量', 'dsh'])
})

test('the nightly run catches up without a panel and only once', async t => {
  const now = Date.parse('2026-11-20T10:00:00+08:00')
  const { host, asked } = lab(t, { clock:() => now, hour:22, limits:{ delay:200, interval:60 }, plan:{ nightly:{ result:{ days:1, partial:false } } } })
  host.start()
  assert.equal(host.status().next, now + 200)
  await sleep(40)
  assert.equal(host.status().lastRun, null)
  await until(() => host.status().lastSuccess)
  await sleep(300)
  assert.deepEqual(asked(), ['nightly', 'minilm_index'])
  const { running, error, hour, next, lastResult } = host.status()
  assert.deepEqual([running, error, hour, next, lastResult.kind], [false, '', 22, Date.parse('2026-11-20T22:00:00+08:00'), 'nightly'])
})

test('the night timer never overlaps, waits after the end of a run and is quiet after stop', async () => {
  let now = Date.parse('2026-11-19T23:30:00+08:00'), runs = 0, finish
  const timer = startNightly(() => new Promise((resolve, reject) => { runs++; finish = { resolve, reject } }), 23, () => now)
  await timer.tick()
  assert.deepEqual([runs, timer.state.running, timer.state.next], [1, true, null])
  now += 40 * 60_000
  finish.resolve({ partial:true })
  await sleep(1)
  assert.equal(timer.state.next, now + 15 * 60_000)
  now += 14 * 60_000
  await timer.tick()
  assert.equal(runs, 1)
  now += 60_000
  void timer.tick()
  assert.equal(runs, 2)
  timer.stop()
  finish.reject(new Error('已中止'))
  await sleep(1)
  now += 86400_000
  await timer.tick()
  assert.deepEqual([runs, timer.state.running, timer.state.error, timer.state.next], [2, false, '', null])
})

// ---- index.js inside a stand-in for the DSH plugin context ----
registerHooks({ resolve:(name, context, next) => name !== '@deepseek-ai/dsh-tools' ? next(name, context)
  : { url:'data:text/javascript,export const defineTool = options => options', shortCircuit:true } })
const plugin = await import('./index.js')
const address = 'http://dsh.internal/api/session-memory.overview'

// Like the real registries it refuses a second registration, undoes effects when the plugin is unloaded, and undoes them once.
function harness() {
  const routes = new Map(), tools = new Map(), warnings = []
  async function load(create) {
    const undo = []
    const effect = run => { const end = run(); let done; const once = () => done ??= Promise.resolve(end()); undo.push(once); return once }
    const claim = (map, key, value) => effect(() => { assert.ok(!map.has(key), '重复注册 ' + key); map.set(key, value); return () => { map.delete(key) } })
    const ctx = { effect, inject:(_names, run) => run(ctx), tools:{ register:tool => claim(tools, tool.name, tool) },
      logger:{ warn:(...args) => warnings.push(args.map(String).join(' ')) },
      connection:{ fetch:{ register:route => claim(routes, route.path, route) } } }
    plugin.apply(ctx, {}, create)
    return () => Promise.all(undo.reverse().map(end => end()))
  }
  const send = async (query, init) => {
    const response = await routes.get('/api/session-memory.overview').fetch(new Request(address + query, init))
    return [response.status, await response.json()]
  }
  return { routes, tools, warnings, load, get:query => send(query),
    post:(body, init) => send('', { method:'POST', body:typeof body === 'string' ? body : JSON.stringify(body), ...init }) }
}

test('the panel reaches only listed operations with arguments of the right type', async t => {
  const calls = [], place = harness()
  let answer = () => ({ ok:true })
  // This test asserts the first-load readiness check, so make it independent of the runner's opt-out env.
  const savedAuto = process.env.AGENT_MEMORY_AUTO_MODEL
  process.env.AGENT_MEMORY_AUTO_MODEL = '1'
  let unload
  try {
    unload = await place.load(() => ({ start() {}, stop() {}, status:() => ({ running:false, hour:23 }),
      call:async args => { calls.push(args); return answer() }, sync:async (kind, extra) => { calls.push([kind, extra]); return answer() } }))
  } finally {
    if (savedAuto === undefined) delete process.env.AGENT_MEMORY_AUTO_MODEL
    else process.env.AGENT_MEMORY_AUTO_MODEL = savedAuto
  }
  t.after(unload)
  // Loading the plugin checks model readiness for first-load provisioning and starts the first scan at
  // once instead of waiting for the nightly tick.
  await until(() => calls.length === 2)
  assert.deepEqual(calls.splice(0), [{ op:'index_manage', action:'status' }, ['startup', undefined]])
  const scope = { exclude:['a'], frameworks:['codex'], groups:['path:e:'], cwd:['E:/项目'], sessions:['b'], since:1, until:2 }
  const good = [{ op:'overview' }, { op:'sources' }, { op:'latest_pair' }, { op:'report', day:'2026-11-20' }, { op:'vectors', query:'x', sort:'newest', day:'2026-11-20' },
    { op:'project', project:'E:/项目', framework:'codex', offset:12 }, { op:'transcript', session:'s', offset:0 }, { op:'transcript', session:'s', reference:'r' }, { op:'operations', session:'s' },
    { op:'segments', session:'s', query:'x', offset:12, semantic:false }, { op:'locations', session:'s', query:'x' }, { op:'evidence', session:'s', reference:'r', offset:3, quote:'原话' },
    { op:'pair_search', query:'x', sort:'relevance', offset:0, grouped:true, framework:'codex', scope, semantic:true }, { op:'pair_compare', a:'a', b:'b', query:'' },
    { op:'handoff', query:'x', scope, sessions:['a'], mode:'full', exclude:['h-1'], include:['h-3'], decisions:{ 'h-2':'both' }, extra:[{ session:'s', reference:'r', offset:0, quote:'q' }] },
    { op:'classify', framework:'dsh', project:'p', label:'' }, { op:'set_source', source:'codex', enabled:false }, { op:'register_archive', name:'n', folder:'f' },
    { op:'unregister_archive', folder:'f' }, { op:'import_chatgpt', payload:[{ mapping:null }] }]
  for (const body of good) assert.deepEqual([body, (await place.post(body))[0]], [body, 200])
  assert.deepEqual(calls.splice(0), good)
  await place.post({ op:'pair_search', query:'x', framework:null })
  assert.deepEqual(calls.splice(0), [{ op:'pair_search', query:'x' }])
  for (const body of [{ op:'manual_refresh' }, { op:'sync' }, { op:'sync', kind:'register', folders:['f'] }]) await place.post(body)
  assert.deepEqual(calls.splice(0), [['manual', undefined], ['manual', { folders:undefined }], ['register', { folders:['f'] }]])
  assert.deepEqual((await place.post({ op:'status' }))[1], { ok:true, schedule:{ running:false, hour:23 } })
  assert.deepEqual((await place.get('?reports=1'))[1].schedule, { running:false, hour:23 })
  calls.length = 0

  const bad = ['{"op":"overview", 口令 hunter2', '[]', 'null', '"overview"', {}, { op:'constructor' }, { op:'__proto__' }, { op:['overview'] }, { op:'index' }, { op:'nightly' }, { op:'ingest' },
    { op:'search', query:'x', chat:'c' }, { op:'select', number:1, chat:'c' }, { op:'latest_pair', chat:'c' }, { op:'pair_search', query:'x', chat:'c' }, { op:'pair_search', query:'x', host:'bohrium' },
    { op:'pair_search' }, { op:'pair_search', query:5 }, { op:'pair_search', query:'x', sort:'random' }, { op:'pair_search', query:'x', offset:-1 }, { op:'pair_search', query:'x', offset:'3' },
    { op:'pair_search', query:'x', framework:['codex'] }, { op:'pair_search', query:'x', grouped:1 }, { op:'pair_search', query:'x', scope:{ cwd:'E:/' } }, { op:'pair_search', query:'x', scope:{ unknown:[] } },
    { op:'pair_search', query:'x', scope:[] }, { op:'evidence', session:'s' }, { op:'evidence', session:'s', reference:'r', offset:1.5 }, { op:'sync', kind:'nightly' }, { op:'sync', folders:'f' },
    { op:'handoff', sessions:['a'], include:'h-1' }, { op:'handoff', sessions:'a' }, { op:'handoff', sessions:['a'], mode:'long' }, { op:'handoff', sessions:['a'], decisions:{ x:'yes' } }, { op:'handoff', sessions:['a'], extra:[{ session:'s' }] },
    { op:'set_source', source:'codex', enabled:'yes' }, { op:'import_chatgpt', payload:'x' }]
  for (const body of bad) {
    const [status, { error }] = await place.post(body)
    assert.equal(status, 400, JSON.stringify(body))
    assert.match(error, /[\u3400-\u9fff]/)
    assert.doesNotMatch(error, /hunter2|random|bohrium/)
  }
  for (const query of ['?session=s&offset=x', '?operations=s&offset=-1', '?evidence=r', '?locations=x', '?vectors=x&sort=random']) assert.equal((await place.get(query))[0], 400, query)
  assert.deepEqual(calls, [])

  for (const [query, args] of [['', { op:'overview' }], ['?report=2026-11-20', { op:'report', day:'2026-11-20' }], ['?operations=s&offset=20', { op:'operations', session:'s', offset:20 }],
    ['?vectors=x', { op:'vectors', sort:'relevance', query:'x' }], ['?segments=s&q=x', { op:'segments', session:'s', query:'x', offset:0 }], ['?locations=x&session=s', { op:'locations', query:'x', session:'s', offset:0 }],
    ['?evidence=r&session=s', { op:'evidence', session:'s', reference:'r' }], ['?session=s&offset=20', { op:'transcript', session:'s', offset:20 }],
    ['?project=p', { op:'project', project:'p', framework:'dsh', offset:0 }]]) {
    assert.equal((await place.get(query))[0], 200)
    assert.deepEqual(calls.splice(0), [args], query)
  }
  answer = () => { throw new Error('database is locked') }
  assert.deepEqual(await place.post({ op:'overview' }), [503, { error:'本机检索出错：database is locked' }])
  answer = () => { throw new Error('该日期的日报尚未生成') }
  assert.deepEqual(await place.get('?report=2026-11-20'), [503, { error:'该日期的日报尚未生成' }])
})

test('loading, unloading and loading again leaves one route, six tools and no process', async t => {
  const place = harness(), { settings, pids } = lab(t)
  const create = options => createMemoryHost({ ...options, ...settings })
  for (let i = 0; i < 2; i++) {
    const unload = await place.load(create)
    assert.deepEqual([place.routes.size, place.tools.size], [1, 7])
    assert.equal((await place.get(''))[1].op, 'overview')
    const refresh = place.post({ op:'manual_refresh' })
    await unload()
    assert.deepEqual(await refresh, [503, { error:'插件已停用' }])
    assert.deepEqual([place.routes.size, place.tools.size, pids().filter(alive).length], [0, 0, 0])
  }
})

test('closing the panel stops its queries but not the indexing', async t => {
  const place = harness(), { settings, undo, asked, events } = lab(t, { plan:{ handoff:{ hang:true }, manual_refresh:{ delay:400 } } })
  let host
  undo.push(await place.load(options => host = createMemoryHost({ ...options, ...settings })))
  // The startup scan started by loading the plugin finishes first; this test is about the panel's query.
  await until(() => host.status().lastResult?.kind === 'startup' && !host.status().running)
  const panel = new AbortController()
  const query = place.post({ op:'handoff', sessions:['a'] }, { signal:panel.signal }), refresh = place.post({ op:'manual_refresh' }, { signal:panel.signal })
  await until(() => asked().includes('handoff') && asked().includes('manual_refresh'))
  panel.abort()
  assert.equal((await query)[0], 503)
  await until(() => events('cancelled').length === 1)
  assert.equal((await refresh)[1].op, 'manual_refresh')
  assert.equal(host.status().lastResult.op, 'manual_refresh')
})

test('tool calls carry the chat, the application and their order of arrival', async t => {
  const place = harness(), { settings, undo, set, events } = lab(t)
  let host
  undo.push(await place.load(options => host = createMemoryHost({ ...options, ...settings })))
  await until(() => host.status().lastResult?.kind === 'startup' && !host.status().running)
  const user = new AbortController()
  const run = (name, args, session = { id:'窗口', header:{ cwd:'E:/项目' } }, signal = user.signal) => place.tools.get(name).execute(Object.freeze(args), { agent:{ session }, signal })
  // The startup scan and first-load model readiness check are not tool calls.
  const sent = () => events('request').map(entry => entry.args).filter(args => args.op !== 'sync' &&
    args.op !== 'minilm_index' && !(args.op === 'index_manage' && args.action === 'status'))
  set({ search:{ turns:[{ n:1 }, { n:2 }] } })
  // Arguments that the tool does not declare are not passed on: a model cannot choose the chat, the application or the order.
  await Promise.all([run('memory_find_sessions', { query:'甲', op:'classify', chat:'别的', host:'bohrium', seq:9e15, scope:{} }), run('memory_find_sessions', { query:'乙', project_only:true })])
  const [{ seq, ...first }, { seq:later, ...second }] = sent().sort((a, b) => a.seq - b.seq)
  assert.deepEqual([first, second], [{ host:'dsh', outbound:true, query:'甲', op:'search', chat:'窗口' }, { host:'dsh', outbound:true, query:'乙', op:'search', chat:'窗口', scope:{ cwd:['E:/项目'] } }])
  assert.ok(seq < later && later < 9e15)
  await assert.rejects(run('memory_find_sessions', { query:'甲', project_only:true }, { id:'窗口' }), /没有项目目录/)
  await assert.rejects(run('memory_find_sessions', { query:'甲' }, {}), /会话内使用/)

  const text = '🙂'.repeat(10) + '甲'.repeat(4000)
  set({ evidence:{ result:{ text, role:'user' } }, select:{ result:{ project:tmpdir() } }, quote:{ hang:true } })
  const evidence = await run('memory_daily_evidence', { session:'s', reference:'r', offset:9 })
  assert.deepEqual([evidence.text, evidence.offset, evidence.total_chars], ['🙂' + '甲'.repeat(2999), 9, 4010])
  assert.equal((await run('memory_continue_session', { number:1 })).project_directory_available, true)
  const [content] = place.tools.get('memory_daily_evidence').output.render({}, evidence)
  assert.ok(content.type === 'text' && content.text.includes('🙂甲') && !content.text.startsWith('{'))
  await run('memory_read_session',{session:'codex:s',page:3,who:'user',chat:'other',outbound:false})
  const {seq:serial,...read}=sent().find(args=>args.op==='read_session')
  assert.deepEqual(read,{host:'dsh',outbound:true,session:'codex:s',page:3,who:'user',op:'read_session',chat:'窗口'})
  const slow = run('memory_read_quote', { reference:'r' })
  await until(() => sent().some(args => args.op === 'quote'))
  user.abort()
  await assert.rejects(slow, { name:'AbortError' })
})

// ---- Real processes: the host dies, and Windows must not show a console ----
const PYTHON = process.env.ASM_TEST_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const runs = (...args) => spawnSync(PYTHON, args, { windowsHide:true, encoding:'utf8' })
const python = runs('-c', 'import sys;print(sys.version_info >= (3, 11))').stdout?.trim() === 'True'

// Answers every request with facts about its own process. Leaves only when stdin ends.
const SILENT = `
import ctypes, json, os, sys
def facts():
    if os.name != 'nt': return {}
    user, seen = ctypes.windll.user32, []
    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    def visit(window, _):
        owner = ctypes.c_ulong()
        user.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(owner))
        if owner.value == os.getpid() and user.IsWindowVisible(ctypes.c_void_p(window)): seen.append(window)
        return 1
    user.EnumWindows(visit, None)
    return dict(console=ctypes.windll.kernel32.GetConsoleWindow(), visible=len(seen))
for line in sys.stdin:
    packet = json.loads(line)
    if 'id' in packet and packet['args'].get('op') != 'handoff':
        print(json.dumps(dict(id=packet['id'], result=dict(facts(), pid=os.getpid()))), flush=True)
`
// A host application of its own, without a console, as a desktop application is.
const PARENT = `
import { createMemoryHost } from ${JSON.stringify(new URL('./host-core.js', import.meta.url).href)}
const host = createMemoryHost({ backend:process.argv[2], python:process.argv[3], limits:{ delay:1 } })
const [one, two] = [await host.call({ op:'overview' }), await host.sync('manual')]
host.call({ op:'handoff' }).catch(() => {})
host.sync('manual').then(three => console.log(JSON.stringify({ one, two, three, minilm:three.minilm })))
setInterval(() => {}, 1000)
`

test('when the application is killed its Python processes end, and no console window was opened', { skip:!python && '没有可用的 Python' }, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'asm 进程 '))
  writeFileSync(join(dir, 'silent.py'), SILENT)
  writeFileSync(join(dir, 'parent.mjs'), PARENT)
  const parent = spawn(process.execPath, [join(dir, 'parent.mjs'), join(dir, 'silent.py'), PYTHON], { detached:true, windowsHide:true, stdio:['ignore', 'pipe', 'inherit'] })
  t.after(() => { parent.kill('SIGKILL'); rmSync(dir, { recursive:true, force:true, maxRetries:5 }) })
  let text = ''
  parent.stdout.setEncoding('utf8').on('data', chunk => { text += chunk })
  const { one, two, three, minilm } = JSON.parse(await until(() => text.includes('\n') && text))
  assert.equal(alive(one.pid), true)
  assert.equal(alive(two.pid) || alive(three.pid), false)
  if (process.platform === 'win32') for (const facts of [one, two, three, minilm]) assert.deepEqual([facts.console, facts.visible], [0, 0])
  parent.kill('SIGKILL')
  await until(() => !alive(parent.pid) && !alive(one.pid), 2000)
})

// ---- The real backend, with synthetic files in a home of its own ----
const backend = process.env.ASM_TEST_BACKEND || fileURLToPath(new URL('./memory.py', import.meta.url))
const missing = !python ? '没有可用的 Python' : !existsSync(join(dirname(backend), 'index_store.py')) && '后端还没有 0.10.0 的模块'

test('with the real backend a new folder is found by itself, two windows take turns and nothing stays behind', { skip:missing }, async t => {
  const home = mkdtempSync(join(tmpdir(), 'asm 后端 ')), folder = join(home, '导出 目录'), children = []
  const at = name => join(home, name), kept = ['SystemRoot', 'SystemDrive', 'PATH', 'PATHEXT', 'NUMBER_OF_PROCESSORS'].filter(name => process.env[name])
  mkdirSync(folder)
  writeFileSync(join(folder, '光栅.md'), '# 光栅记录\n唯一标识 QX7731 的原话。\u2028另起一行 🙂')
  const env = { ...Object.fromEntries(kept.map(name => [name, process.env[name]])), HOME:home, USERPROFILE:home, LOCALAPPDATA:at('local'), APPDATA:at('roaming'), DSH_HOME:at('.dsh'),
    TEMP:home, TMP:home, AGENT_MEMORY_DIR:at('store'), AGENT_MEMORY_USER_DIR:home, AGENT_MEMORY_ZCODE_DB:at('none'), AGENT_MEMORY_MODEL_DIR:at('none'), AGENT_MEMORY_CHATGPT_EXPORTS:at('none') }
  const window = () => createMemoryHost({ backend, python:PYTHON, env, limits:{ poll:100, delay:1 }, spawn:(...args) => { const child = spawn(...args); children.push(child); return child } })
  const one = window(), two = window()
  t.after(async () => { await Promise.all([one.stop(), two.stop()]); rmSync(home, { recursive:true, force:true, maxRetries:5 }) })

  assert.equal((await one.call({ op:'status' })).index.state, 'not_built')
  const saved = await one.call({ op:'register_archive', name:'测试端', folder })
  assert.equal(saved.indexing, true)
  const found = await until(async () => { const result = await one.call({ op:'search', chat:'窗口', query:'QX7731' }); return result.candidates.length && result }, 20_000)
  assert.equal(found.status, 'choose')
  const chosen = await one.call({ op:'select', chat:'窗口', number:1 })
  assert.ok(chosen.evidence.some(item => item.quote.includes('QX7731')))
  assert.match(renderTool('search', found), /「光栅记录」｜测试端.*session=/)
  const quote = await one.call({ op:'quote', chat:'窗口', reference:chosen.evidence[0].reference })
  assert.ok(quote.quote.includes('\u2028另起一行 🙂'))

  const user = new AbortController(), dropped = one.call({ op:'pair_search', query:'光栅 记录 原话' }, { signal:user.signal })
  user.abort()
  await assert.rejects(dropped, { name:'AbortError' })
  assert.equal((await one.call({ op:'pair_search', query:'光栅' })).total, 1)

  two.start()
  const both = await Promise.all([one.sync('manual'), two.sync('manual')])
  for (const result of both) assert.ok(!result.busy && result.minilm && 'partial' in result)
  await until(() => two.status().lastSuccess || two.status().error)
  assert.deepEqual([two.status().error, (await two.call({ op:'status' })).index.running], ['', null])
  assert.equal((await two.call({ op:'pair_search', query:'查无此词甲乙' })).status, 'no_matches')

  const indexing = one.sync('manual').catch(error => error.message), from = performance.now()
  await sleep(150)
  await Promise.all([one.stop(), two.stop()])
  assert.ok(performance.now() - from < 2500)
  assert.equal(await indexing, '插件已停用')
  assert.deepEqual(children.filter(child => alive(child.pid)).length, 0)
})

test('beforeSync can ingest through the index worker before the shared scan', async t => {
  const calls = []
  const { host, asked, events } = lab(t, { plan:{ manual_refresh:{ result:{ days:1, partial:false } } },
    beforeSync:async ({ kind, folders, ask }) => {
      calls.push([kind, folders])
      if (!folders.length) await ask({ op:'ingest', packet:{ sessions:[{ id:'s1', events:[] }], live:['s1'], complete:true } })
    } })
  await host.sync('manual')
  assert.deepEqual(calls, [['manual', []]])
  assert.deepEqual(asked(), ['ingest', 'manual_refresh', 'minilm_index'])
  assert.equal(events('request')[0].args.packet.live[0], 's1')
  await host.sync('register', { folders:['甲'] })
  assert.deepEqual(calls[1], ['register', ['甲']])
  assert.deepEqual(asked().slice(-2), ['sync', 'minilm_index'])
})

test('invalidate stops the old scope queries and index run, and the new scope still runs', async t => {
  const { host, asked, set } = lab(t, { plan:{ manual_refresh:{ delay:500, result:{ days:1 } }, handoff:{ hang:true } } })
  const oldRun = host.sync('manual', { authority:'A' })
  const oldQuery = host.call({ op:'handoff', sessions:['a'] }, { authority:'A' })
  await until(() => asked().includes('manual_refresh') && asked().includes('handoff'))
  const reason = new Error('身份已切换')
  host.invalidate({ keep:'B', reason })
  await assert.rejects(oldRun, /身份已切换/)
  await assert.rejects(oldQuery, /身份已切换/)
  set({ manual_refresh:{ delay:20, result:{ days:2 } }, handoff:{} })
  assert.equal((await host.sync('manual', { authority:'B' })).days, 2)
  assert.equal((await host.call({ op:'handoff' }, { authority:'B' })).op, 'handoff')
  assert.equal(host.status().lastResult.days, 2)
  await until(() => !host.status().running)
})

// ---- Cold searches start the first scan themselves ----

test('paused cold and warm searches never open a scan worker even after another window pauses', async t => {
  const old = Date.now()-120000
  const {host,asked,starts} = lab(t,{fresh:true, plan:{
    status:{result:{index:{last_success:old, paused:false}}},
    search:{result:{status:'choose',candidates:[{session:'a'}],index:{last_success:old,paused:true}}},
    recent:{result:{status:'not_built',sessions:[],index:{paused:true}}},
  }})
  await host.call({op:'status'})
  await host.call({op:'search',chat:'test',query:'示例'})
  await host.call({op:'recent'})
  assert.deepEqual(asked(), ['status','search','recent'])
  assert.equal(starts(),1)
})

test('paused nightly cannot swallow a manual refresh or trigger a vector worker', async t => {
  const {host,asked} = lab(t,{plan:{
    nightly:{delay:60,result:{paused:true}},
    manual_refresh:{result:{auto_paused:true,days:1}},
  }})
  const [,manual]=await Promise.all([host.sync('nightly'),host.sync('manual')])
  assert.equal(manual.days,1)
  assert.deepEqual(asked(),['nightly','manual_refresh'])
})

test('a cold search starts the first scan by itself and answers from the new index', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ turns:[{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } },
      { status:'choose', total:1, candidates:[{ session:'kimi:a' }], index:{ state:'ready', running:null } }] },
    sync:{ result:{ changed:true, revision:1 } } } })
  const found = await host.call({ op:'pair_search', query:'QX7731' })
  assert.deepEqual(asked(), ['pair_search', 'sync', 'minilm_index', 'pair_search'])
  assert.equal(found.status, 'choose')
  assert.equal(found.candidates[0].session, 'kimi:a')
})

test('a pair search with candidates during startup returns immediately without asking again', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ result:{ status:'updating', total:1, candidates:[{ session:'kimi:old' }],
      index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:0, total:2 } } } },
    sync:{ delay:300, result:{ changed:true } } } })
  const scan = host.sync('startup')
  await until(() => asked().includes('sync'))
  const from = performance.now()
  const found = await host.call({ op:'pair_search', query:'QX' })
  assert.ok(performance.now() - from < 150, 'the search should return before the startup scan ends')
  assert.equal(found.candidates[0].session, 'kimi:old')
  assert.equal(asked().filter(op => op === 'pair_search').length, 1)
  await scan
})

test('a cold pair search returns its first candidates while the startup scan continues', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ turns:[
      { status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } },
      { status:'updating', total:1, candidates:[{ session:'kimi:partial' }],
        index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:1, total:2 } } }] },
    sync:{ delay:1_500, result:{ changed:true } }, limits:{ first:20 } } })
  const found = await host.call({ op:'pair_search', query:'QX' })
  assert.equal(found.candidates[0].session, 'kimi:partial')
  assert.equal(host.status().running, true)
  assert.equal(asked().filter(op => op === 'pair_search').length, 2)
  await until(() => host.status().lastResult?.kind === 'startup' && !host.status().running)
  assert.equal(asked().filter(op => op === 'sync').length, 1)
})

test('a cold recent request returns its first sessions while the startup scan continues', async t => {
  const { host, asked } = lab(t, { plan:{
    recent:{ turns:[
      { status:'not_built', sessions:[], total:0, index:{ state:'not_built', running:null } },
      { status:'updating', sessions:[{ session:'kimi:partial', request:'第一条原话' }], total:1,
        index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:1, total:2 } } }] },
    sync:{ delay:1_500, result:{ changed:true } }, limits:{ first:20 } } })
  const found = await host.call({ op:'recent', limit:10, preview:true })
  assert.equal(found.sessions[0].request, '第一条原话')
  assert.equal(host.status().running, true)
  assert.equal(asked().filter(op => op === 'recent').length, 2)
  await until(() => host.status().lastResult?.kind === 'startup' && !host.status().running)
  assert.equal(asked().filter(op => op === 'sync').length, 1)
})

test('a headless recent request waits for the complete startup scan', async t => {
  const { host, asked } = lab(t, { host:'headless', limits:{ first:15 }, plan:{
    recent:{ turns:[
      { status:'updating', sessions:[{ session:'kimi:partial' }], total:1,
        index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:0, total:2 } } },
      { status:'choose', sessions:[{ session:'kimi:new' }], total:1, index:{ state:'ready', running:null } }] },
    sync:{ delay:180, result:{ changed:true } } } })
  const pending = host.call({ op:'recent', limit:10, preview:true })
  await until(() => asked().includes('sync'))
  await sleep(30)
  assert.equal(asked().filter(op => op === 'recent').length, 1)
  assert.equal(host.status().running, true)
  const found = await pending
  assert.equal(found.sessions[0].session, 'kimi:new')
  assert.deepEqual(asked(), ['recent', 'sync', 'minilm_index', 'recent'])
})

test('a pair search without candidates during startup waits and asks again', async t => {
  const { host, asked, events } = lab(t, { plan:{
    pair_search:{ turns:[{ status:'updating', total:0, candidates:[],
      index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:0, total:2 } } }],
      result:{ status:'no_matches', total:0, candidates:[], index:{ state:'ready', running:null } } },
    sync:{ delay:80, result:{ changed:true } }, limits:{ first:15 } } })
  const scan = host.sync('startup')
  await until(() => asked().includes('sync'))
  const found = await host.call({ op:'pair_search', query:'QX' })
  assert.equal(found.status, 'no_matches')
  assert.equal(found.candidates.length, 0)
  assert.ok(asked().filter(op => op === 'pair_search').length >= 2)
  assert.equal(host.status().running, false)
  const lastSearch = events('request').filter(event => event.op === 'pair_search').at(-1)
  assert.ok(lastSearch.at > events('answer').find(event => event.op === 'sync').at)
  await scan
})

test('a headless pair search waits for startup even when the first answer has candidates', async t => {
  const { host, asked } = lab(t, { host:'headless', limits:{ first:15 }, plan:{
    pair_search:{ turns:[
      { status:'updating', total:1, candidates:[{ session:'kimi:old' }],
        index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:0, total:2 } } },
      { status:'choose', total:1, candidates:[{ session:'kimi:new' }], index:{ state:'ready', running:null } }] },
    sync:{ delay:180, result:{ changed:true } } } })
  const pending = host.call({ op:'pair_search', query:'QX' })
  await until(() => asked().includes('sync'))
  await sleep(30)
  assert.equal(asked().filter(op => op === 'pair_search').length, 1)
  assert.equal(host.status().running, true)
  const found = await pending
  assert.equal(found.candidates[0].session, 'kimi:new')
  assert.equal(asked().filter(op => op === 'pair_search').length, 2)
})

test('a tool search during a startup scan waits for it and asks again, even with old candidates', async t => {
  const { host, asked } = lab(t, { plan:{
    search:{ turns:[{ status:'updating', total:1, candidates:[{ session:'kimi:old' }], index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:0, total:2 } } },
      { status:'choose', total:1, candidates:[{ session:'kimi:new' }], index:{ state:'ready', running:null } }] },
    sync:{ delay:250, result:{ changed:true } } } })
  const scan = host.sync('startup')
  await until(() => asked().includes('sync'))
  const from = performance.now()
  const found = await host.call({ op:'search', chat:'test-chat', query:'QX' })
  assert.ok(performance.now() - from >= 150, 'the tool search waited for the running startup scan')
  assert.equal(found.status, 'choose')
  assert.equal(found.candidates[0].session, 'kimi:new', 'old candidates are replaced by the answer after the scan')
  await scan
  assert.deepEqual(asked(), ['sync', 'search', 'minilm_index', 'search'])
})

test('a search during a manual scan returns at once and never starts a startup scan', async t => {
  const { host, asked } = lab(t, { plan:{
    manual_refresh:{ delay:600, result:{ days:1, partial:false } },
    pair_search:{ result:{ status:'updating', total:1, candidates:[{ session:'kimi:old' }], index:{ state:'updating', running:{ kind:'manual', phase:'scan', done:1, total:9 } } } } } })
  await host.call({ op:'overview' })                    // warm the answering worker, so the timing is about waiting
  const manual = host.sync('manual')
  await until(() => asked().includes('manual_refresh'))
  const from = performance.now()
  const found = await host.call({ op:'pair_search', query:'QX' })
  const elapsed = performance.now() - from
  assert.equal(found.status, 'updating')
  assert.equal(found.candidates[0].session, 'kimi:old')
  assert.ok(elapsed < 300, `a search during a manual scan waited ${Math.round(elapsed)} ms`)
  assert.deepEqual(asked(), ['overview', 'manual_refresh', 'pair_search'])
  await manual
  assert.deepEqual(asked(), ['overview', 'manual_refresh', 'pair_search', 'minilm_index'])
})

test('a later tool search reads what is new, asks again only after a change and does not read twice', async t => {
  const index = { last_success:Date.now() - 60_000 }, said = session => ({ status:'ready', candidates:[{ session }], index })
  const { host, asked, set } = lab(t, { fresh:true, plan:{ search:{ turns:[said('旧'), said('新'), said('新')] }, sync:{ result:{ changed:true } } } })
  const ops = () => asked().filter(op => op !== 'minilm_index')
  assert.equal((await host.call({ op:'search', query:'甲', chat:'c' })).candidates[0].session, '新')
  assert.deepEqual(ops(), ['search', 'sync', 'search'])
  await until(() => asked().includes('minilm_index'))
  await host.call({ op:'search', query:'甲', chat:'c' })
  assert.deepEqual(ops(), ['search', 'sync', 'search', 'search'])
  const other = lab(t, { fresh:true, plan:{ search:{ result:said('旧') }, sync:{ result:{ changed:false } } } })
  await other.host.call({ op:'search', query:'甲', chat:'c' })
  await until(() => !other.host.status().running)
  assert.deepEqual(other.asked(), ['search', 'sync'])
})

test('a panel is told that new conversations are being read; an AI waits a little, and longer when nothing was found', async t => {
  const index = { last_success:Date.now() - 60_000 }, old = { status:'ready', candidates:[{ session:'旧' }], index }, none = { status:'no_matches', candidates:[], index }
  const panel = lab(t, { fresh:true, plan:{ pair_search:{ result:old }, sync:{ delay:900, result:{ changed:true } } } })
  await panel.host.call({ op:'overview' })
  const from = performance.now(), shown = await panel.host.call({ op:'pair_search', query:'甲' })
  assert.deepEqual([shown.candidates[0].session, shown.index.running.kind, performance.now() - from < 800], ['旧', 'startup', true])
  const bare = lab(t, { fresh:true, plan:{ pair_search:{ result:{ ...none, index:{ last_success:Date.now() } } }, sync:{ result:{ changed:true } } } })
  assert.equal((await bare.host.call({ op:'pair_search', query:'甲' })).index.running.kind, 'startup')
  await until(() => !bare.host.status().running)
  assert.equal((await bare.host.call({ op:'pair_search', query:'甲' })).index.running, undefined)
  const slow = lab(t, { fresh:true, limits:{ look:100 }, plan:{ search:{ result:old }, sync:{ delay:3000, result:{ changed:true } } } })
  const kept = await slow.host.call({ op:'search', query:'甲', chat:'c' })
  assert.deepEqual([kept.candidates[0].session, kept.index.running.kind, slow.events('answer').some(e => e.op === 'sync')], ['旧', 'startup', false])
  const empty = lab(t, { fresh:true, host:'headless', limits:{ look:50 }, plan:{ pair_search:{ turns:[none, old] }, sync:{ delay:600, result:{ changed:true } } } })
  assert.equal((await empty.host.call({ op:'pair_search', query:'甲' })).candidates[0].session, '旧')
  assert.equal(empty.asked().includes('minilm_index'), false)
})

test('a non-retrieval op never starts the startup scan', async t => {
  const { host, asked } = lab(t, { plan:{ overview:{ result:{ projects:[] } } } })
  assert.deepEqual((await host.call({ op:'overview' })).projects, [])
  assert.deepEqual(asked(), ['overview'])
})

test('an empty library is scanned once per search and stays not_built without looping', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ result:{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } } },
    sync:{ result:{ changed:false, revision:0 } } } })
  const found = await host.call({ op:'pair_search', query:'查无此词' })
  assert.equal(found.status, 'not_built')
  assert.deepEqual(asked(), ['pair_search', 'sync', 'minilm_index', 'pair_search'])
})

test('a cold daily vector search also starts the startup scan', async t => {
  const { host, asked } = lab(t, { plan:{
    vectors:{ turns:[{ hits:[], status:'not_built', index:{ state:'not_built', running:null } },
      { hits:[{ session:'kimi:a', quote:'原文' }], status:'ready', index:{ state:'ready', running:null } }] } } })
  const found = await host.call({ op:'vectors', query:'QX7731' })
  assert.equal(found.hits.length, 1)
  assert.deepEqual(asked(), ['vectors', 'sync', 'minilm_index', 'vectors'])
})

test('a failed startup scan keeps the readable answer and reports why', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ result:{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } } },
    sync:{ error:'目录读取失败' } } })
  const found = await host.call({ op:'pair_search', query:'QX' })
  assert.equal(found.status, 'not_built')
  assert.equal(found.startup_error, '目录读取失败')
  assert.deepEqual(asked(), ['pair_search', 'sync'])
  assert.equal(host.status().error, '目录读取失败')
})

test('cancelling the first search leaves startup running for the next search to join', async t => {
  const { host, asked } = lab(t, { limits:{ first:20 }, plan:{
    pair_search:{ turns:[
      { status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } },
      { status:'choose', total:1, candidates:[{ session:'kimi:after-cancel' }],
        index:{ state:'updating', running:{ kind:'startup', phase:'scan', done:1, total:2 } } }] },
    sync:{ delay:300, result:{ changed:true } } } })
  const user = new AbortController()
  const pending = host.call({ op:'pair_search', query:'QX' }, { signal:user.signal })
  await until(() => host.status().running)
  user.abort()
  await assert.rejects(pending, { name:'AbortError' })
  assert.equal(host.status().running, true)
  const found = await host.call({ op:'pair_search', query:'QX' })
  assert.equal(found.candidates[0].session, 'kimi:after-cancel')
  await until(() => host.status().lastResult?.kind === 'startup' && !host.status().running)
  assert.equal(asked().filter(op => op === 'sync').length, 1)
  assert.equal(asked().filter(op => op === 'minilm_index').length, 1)
})

test('invalidating an authorization cancels its first search through the startup scan', async t => {
  const { host, asked } = lab(t, { plan:{
    pair_search:{ result:{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } } },
    sync:{ delay:400, result:{ changed:true } } } })
  const pending = host.call({ op:'pair_search', query:'QX' }, { authority:'A' })
  await until(() => asked().includes('sync'))
  host.invalidate({ keep:'B' })
  await assert.rejects(pending, { name:'AbortError' })
  await until(() => !host.status().running)
  assert.equal(host.status().running, false)
  assert.deepEqual(asked(), ['pair_search', 'sync'])
})

test('stopping a first search clears its startup timer and closes its process', async t => {
  const first = 54_321, { host, asked, pids } = lab(t, { limits:{ first }, plan:{
    pair_search:{ result:{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } } },
    sync:{ delay:60_000, result:{ changed:true } } } })
  const originalSetTimeout = globalThis.setTimeout, originalClearTimeout = globalThis.clearTimeout, timers = new Set()
  globalThis.setTimeout = (callback, ms, ...args) => {
    const timer = originalSetTimeout(callback, ms, ...args)
    if (ms === first) timers.add(timer)
    return timer
  }
  globalThis.clearTimeout = timer => {
    timers.delete(timer)
    return originalClearTimeout(timer)
  }
  try {
    const pending = host.call({ op:'pair_search', query:'QX' })
    const rejected = assert.rejects(pending, /插件已停用/)
    await until(() => asked().includes('sync') && timers.size === 1)
    await host.stop()
    await rejected
    assert.equal(timers.size, 0)
    assert.deepEqual(pids().filter(alive), [])
  } finally {
    globalThis.setTimeout = originalSetTimeout
    globalThis.clearTimeout = originalClearTimeout
  }
})

test('a cold tool search asks again with a newer arrival number', async t => {
  const { host, events, asked } = lab(t, { plan:{
    search:{ turns:[{ status:'not_built', total:0, candidates:[], index:{ state:'not_built', running:null } },
      { status:'choose', total:1, candidates:[{ session:'kimi:a' }], index:{ state:'ready', running:null } }] } } })
  const found = await host.call({ op:'search', chat:'窗口', query:'甲' })
  assert.equal(found.status, 'choose')
  assert.deepEqual(asked(), ['search', 'sync', 'minilm_index', 'search'])
  const [first, second] = events('request').filter(entry => entry.op === 'search').map(entry => entry.args)
  assert.deepEqual([first.chat, second.chat], ['窗口', '窗口'])
  assert.ok(second.seq > first.seq, `expected a newer arrival number: ${first.seq} -> ${second.seq}`)
})

test('the DSH plugin starts a startup scan at once and logs a failure without an unhandled rejection', async t => {
  const place = harness(), starts = []
  const unload = await place.load(() => ({ start() { starts.push(1) }, stop:async () => {}, status:() => ({ running:false, hour:23 }),
    call:async () => ({ ok:true }), sync:async kind => { assert.equal(kind, 'startup'); return { ok:true } } }))
  await until(() => starts.length === 1)
  assert.equal(place.warnings.length, 0)
  await unload()
  assert.deepEqual(starts, [1])
  const unloadAgain = await place.load(() => ({ start() { starts.push(1) }, stop:async () => {}, status:() => ({ running:false, hour:23 }),
    call:async () => ({ ok:true }), sync:async () => { throw new Error('目录读取失败') } }))
  await until(() => place.warnings.some(text => text.includes('启动扫描失败') && text.includes('目录读取失败')))
  assert.equal(starts.length, 2)
  await unloadAgain()
})

test('keyword-only mode is an explicit opt-out from the first-load model download', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'asm keyword-only '))
  const saved = { model:process.env.AGENT_MEMORY_MODEL_DIR, auto:process.env.AGENT_MEMORY_AUTO_MODEL }
  process.env.AGENT_MEMORY_MODEL_DIR = dir
  process.env.AGENT_MEMORY_AUTO_MODEL = '1'
  const place = harness(), calls = []
  let unload
  try {
    unload = await place.load(() => ({ start() {}, stop:async () => {}, status:() => ({ running:false, hour:23 }),
      call:async args => { calls.push(args); return args.op === 'index_manage'
        ? { model:{ ready:false }, model_mode:'keyword' } : { ok:true } },
      sync:async () => ({ ok:true }) }))
    await until(() => calls.some(args => args.op === 'index_manage'))
    await sleep(80)
    assert.equal(existsSync(join(dir, '.auto-install.lock')), false)
    assert.equal(existsSync(join(dir, 'install-state.json')), false)
    assert.deepEqual(calls.filter(args => args.op === 'index_manage'), [{ op:'index_manage', action:'status' }])
    assert.equal(place.warnings.length, 0)
  } finally {
    await unload?.()
    if (saved.model === undefined) delete process.env.AGENT_MEMORY_MODEL_DIR
    else process.env.AGENT_MEMORY_MODEL_DIR = saved.model
    if (saved.auto === undefined) delete process.env.AGENT_MEMORY_AUTO_MODEL
    else process.env.AGENT_MEMORY_AUTO_MODEL = saved.auto
    rmSync(dir, { recursive:true, force:true })
  }
})
