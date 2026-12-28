import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { openWorker } from './search-worker.js'
import { startNightly } from './night-schedule.js'

export function bundledPython(root) {
  if (!root) return null
  const python = join(root, 'dependencies', 'python',
    ...(process.platform === 'win32' ? ['python.exe'] : ['bin', 'python3']))
  return existsSync(python) ? python : null
}

// Milliseconds, except two counts. Python works on `parallel` requests at a time; a further one would only wait there, where it can
// neither be timed nor withdrawn. `crashes` within `window` pause new starts for `pause`. A search reads what is new unless that was done
// `renew` ago (`again`, when nothing was found) and waits `look` for it (`empty`, when nothing was found); vectors follow every `vectors`.
const LIMITS = { semantic:20_000, query:60_000, cancel:3_000, first:1_000, suspend:300_000, idle:600_000, kill:2_000, parallel:4,
  crashes:3, renew:30_000, again:5_000, look:1_500, empty:20_000, vectors:600_000, window:60_000, pause:30_000, poll:5_000, busy:600_000, stall:1_800_000, delay:5_000, interval:60_000 }

// Repeating these changes nothing, so another process may take over when the first one had to be replaced.
const REPEATABLE = new Set(['status','overview','reports','report','operations','vectors','segments','locations','evidence','transcript',
  'project','sources','pair_search','pair_compare','latest_pair','handoff','search','recent','select','quote','read_session','compare_choices'])
const SEMANTIC = new Set(['pair_search','search','segments'])
const SLOW = '语义检索响应过慢，暂时只用关键词。'

// Which running job already does what a new request asks for.
const JOINS = { manual:['manual','nightly'], startup:['startup','manual','nightly'], nightly:['nightly'], register:['register'] }
const INDEXING = { manual_refresh:'manual', nightly:'nightly' }
// Read-only searches that may start (or wait for) the first scan themselves. A manual, nightly or
// register run is never waited for here: those can be long, and the caller asked for a search.
const RETRIEVAL = new Set(['search','pair_search','recent','vectors'])

const stopped = () => new Error('插件已停用')
const cancelled = () => Object.assign(new Error('检索已取消'), { name:'AbortError' })

function firstScanEvent(scan, signal, ms) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(cancelled())
    let timer, settled = false
    const finish = (how, value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      how(value)
    }
    const abort = () => finish(reject, cancelled())
    timer = setTimeout(() => finish(resolve, 'poll'), ms)
    signal?.addEventListener('abort', abort, { once:true })
    scan.then(() => finish(resolve, 'scan'), error => finish(reject, error))
  })
}

let lastSeq = 0
// Order of arrival. The number after each one is kept free for the repetition of a slow search.
const nextSeq = () => lastSeq = Math.max(Date.now() * 1000, lastSeq + 2)

// Later layers win. Windows treats Path and PATH as the same variable.
function environment(...layers) {
  const names = new Map(), result = {}
  for (const [name, value] of layers.flatMap(layer => Object.entries(layer ?? {}))) {
    if (value === undefined) continue
    const key = process.platform === 'win32' ? name.toUpperCase() : name
    delete result[names.get(key)]
    names.set(key, name)
    result[name] = value
  }
  return result
}

const identity = ({ command, args = [], env = {} }) => JSON.stringify([command, args, env])

// Interpreters may be found asynchronously. An answer is kept; after a failure or without one the next start asks again.
function interpreters(python, modelPython, signal) {
  const found = new Map()
  async function lookup(source) {
    if (!found.has(source)) found.set(source, (async () => typeof source === 'function' ? source(signal) : source)())
    try {
      const value = await found.get(source), tool = typeof value === 'string' ? { command:value } : value
      if (tool?.command) return tool
    } catch (error) {
      found.delete(source)
      throw error
    }
    found.delete(source)
  }
  async function basic() {
    const tool = await lookup(python)
    if (!tool) throw new Error('没有找到可用的 Python。')
    return tool
  }
  let separate = modelPython !== undefined && modelPython !== python
  const tools = {
    basic,
    note:'',        // why semantic search runs without its own interpreter
    async best() {
      if (!separate) return basic()
      try {
        const tool = await lookup(modelPython)
        tools.note = ''
        const same = !tool || await basic().then(other => identity(other) === identity(tool), () => false)
        return same ? basic() : { ...tool, model:true }
      } catch (error) {
        tools.note = '语义检索环境暂不可用，已改用基础 Python：' + error.message
        return basic()
      }
    },
    giveUp(reason) {
      separate = false
      tools.note = '语义检索环境无法启动，已改用基础 Python：' + reason
    },
    // A repaired model may get another chance: giveUp() disabled the separate interpreter for this
    // activation; an explicit reload after an install/replacement re-arms it as well as clearing found.
    reset() {
      separate = modelPython !== undefined && modelPython !== python
      tools.note = ''
      found.clear()
    },
    forget:() => found.clear(),
  }
  return tools
}

// Requests of the panel and of the tools: one process, several requests at a time.
function answering({ limit, clock, log, tools, open }) {
  const jobs = new Set(), queue = []
  let worker = null, launching = null, idle, crashes = [], lastCrash = '', pausedUntil = 0, suspendedUntil = 0, silent = 0
  let staleWorker = false
  // A clock that was set back must not turn seconds into hours.
  const remaining = (until, span) => { const left = until - clock(); return left > 0 && left <= span ? left : 0 }

  async function launch() {
    const wait = remaining(pausedUntil, limit.pause)
    if (wait) throw new Error(`本机检索进程连续退出，${Math.ceil(wait / 1000)} 秒后才会再次启动。最近一次：${lastCrash}`)
    const tool = await tools.best()
    if (!jobs.size) throw cancelled()       // everybody left while the interpreter was looked up
    let target
    try { target = open(tool, end => ended(target, tool, end)) }
    catch (error) {
      if (!tool.model) throw error
      tools.giveUp(error.message)
      return launch()
    }
    return worker = target
  }
  const ready = async () => worker ?? await (launching ??= launch().finally(() => { launching = null }))

  function ended(target, tool, end) {
    if (worker === target) worker = null
    if (end.how === 'closed') return
    if (end.spoke) silent = 0
    // Once may be a model that loads slowly. An interpreter that ends at once or is mute twice does not work here.
    else if (tool.model && (end.how === 'crashed' || ++silent > 1)) {
      tools.giveUp(end.how === 'crashed' ? end.reason : '启动后一直没有响应。')
      end.fallback = true
      return
    }
    if (end.how !== 'crashed') return
    const now = clock()
    lastCrash = end.reason
    crashes = [...crashes.filter(at => now - at < limit.window), now]
    if (crashes.length >= limit.crashes) pausedUntil = now + limit.pause
  }

  function rest() {
    clearTimeout(idle)
    // A model installed while a base request worker was already alive must be picked up without waiting
    // for that worker's idle timeout: retire it once its current requests settle.
    if (staleWorker) {
      staleWorker = false
      if (worker) { const old = worker; worker = null; old.close(); return }
    }
    idle = setTimeout(() => { const old = worker; worker = null; old?.close() }, limit.idle)
    idle.unref?.()
  }

  // Python is asked to stop. A process that does not react would hold up everything else, so it is replaced.
  function withdraw({ target, id }) {
    // One that is still loading cannot react yet.
    const patience = target.spoke ? limit.cancel : Math.max(limit.cancel, 3 * limit.cancel - (performance.now() - target.since))
    void target.cancel(id, patience).then(confirmed => confirmed ? pump() : target.kill('本机检索进程没有响应，已重新启动。请重试。'))
  }

  // Requests that still do not fit queue up again in the same order.
  const pump = () => { for (const deliver of queue.splice(0)) deliver() }

  // With `late`, a semantic search that takes too long is rejected with it. Its time runs from the moment Python has the request.
  function exchange(args, { signal, ms = limit.query, late, authority } = {}) {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(cancelled())
      let sent = null, moved = false, overdue
      const settle = (how, value) => {
        if (!jobs.delete(job)) return
        clearTimeout(timer)
        clearTimeout(overdue)
        signal?.removeEventListener('abort', abort)
        if (!jobs.size) rest()
        how(value)
        pump()
      }
      const job = {
        authority,
        done:result => settle(resolve, result),
        fail:error => settle(reject, error),
        lost(end) {
          sent = null
          if (end.fallback || (end.how === 'killed' && !moved && REPEATABLE.has(args.op))) {
            moved ||= !end.fallback
            deliver()
          } else settle(reject, new Error(end.reason))
        },
        // Nobody waits for the answer any more. This never leads to another attempt.
        drop(error) {
          const open = sent
          settle(reject, error)
          if (open) withdraw(open)
        },
      }
      const deliver = () => void ready().then(target => {
        if (!jobs.has(job)) return
        if (target.load >= limit.parallel) return queue.push(deliver)
        sent = { target, id:target.send(args, job) }
        if (late) overdue ??= setTimeout(() => job.drop(late), limit.semantic)
      }).catch(job.fail)
      const abort = () => job.drop(cancelled())
      const timer = setTimeout(() => job.drop(new Error(`检索超过 ${Math.round(limit.query / 1000)} 秒没有完成，已停止。请缩小范围或稍后再试。`)), ms)
      signal?.addEventListener('abort', abort, { once:true })
      clearTimeout(idle)
      jobs.add(job)
      deliver()
    })
  }

  async function answer(args, signal, numbered, authority) {
    if (!SEMANTIC.has(args.op) || args.semantic === false || !String(args.query ?? '').trim())
      return exchange(args, { signal, authority })
    const since = performance.now(), late = Symbol()
    const noted = (result, note) => !note ? result : { ...result, semantic_error:note, ...(args.op === 'segments' && { error:note }) }
    if (!remaining(suspendedUntil, limit.suspend)) {
      try { return noted(await exchange(args, { signal, late, authority }), tools.note) }
      catch (error) { if (error !== late) throw error }
      suspendedUntil = clock() + limit.suspend
      log(SLOW)
    }
    // The slow attempt may still finish. With its lower number it cannot replace the list the user is about to see.
    const again = { ...args, semantic:false, ...(numbered && { seq:args.seq + 1 }) }
    return noted(await exchange(again, { signal, authority, ms:Math.max(1, limit.query - (performance.now() - since)) }), SLOW)
  }

  return {
    answer,
    reloadModel() {
      tools.reset()
      silent = 0
      if (worker && !jobs.size) { const old = worker; worker = null; old.close() }
      else if (worker || launching || jobs.size) staleWorker = true
    },
    cancelWhere(match, reason) {
      for (const job of [...jobs]) if (match(job)) job.drop(reason)
    },
    stop(reason) {
      for (const job of [...jobs]) job.drop(reason)
      clearTimeout(idle)
    },
  }
}

// Index runs: one job at a time, each in processes of its own.
// beforeSync lets a host put authorized data in before the shared scan (Bohrium); it uses the same worker and single flight.
function indexing({ host, hour, limit, clock, tools, open, beforeSync }) {
  const waiting = []
  let running = null, progress = null, failure = '', lastResult = null, looked = 0, encoded = 0

  function sync(kind, { folders = [], signal, authority } = {}) {
    if (signal?.aborted) return Promise.reject(cancelled())
    if (!Object.hasOwn(JOINS, kind)) return Promise.reject(new Error('未知的索引任务。'))
    const covered = running && !running.quit.signal.aborted && running.authority === authority
      && JOINS[kind].includes(running.kind)
      && !(kind === 'manual' && running.outdated)
      && (kind !== 'register' || (folders.length > 0 && folders.every(folder => running.folders.has(folder))))
    let job = covered ? running : waiting.find(other => other.kind === kind && other.authority === authority)
    const joined = !!job
    if (!job) {
      job = { kind, authority, folders:new Set(), users:0, quit:new AbortController(), read:Promise.withResolvers(), ...Promise.withResolvers() }
      job.promise.catch(() => {})
      waiting.push(job)
    }
    if (kind === 'register') for (const folder of folders) job.folders.add(folder)
    const result = attend(job, signal).then(value => {
      // The night was already done. Whoever asked for a scan still needs one.
      if (joined && kind !== 'nightly' && (value.skipped || kind === 'manual' && value.paused))
        return sync(kind, { signal, authority, folders })
      return joined ? { ...value, joined:true } : value
    })
    advance()
    return result
  }

  // One caller of a job. A job ends when its last caller has left.
  function attend(job, signal) {
    job.users++
    return new Promise((resolve, reject) => {
      const leave = () => { reject(cancelled()); if (!--job.users) abandon(job, cancelled()) }
      const settle = how => value => { signal?.removeEventListener('abort', leave); how(value) }
      signal?.addEventListener('abort', leave, { once:true })
      job.promise.then(settle(resolve), settle(reject))
    })
  }

  function abandon(job, reason) {
    if (waiting.includes(job)) waiting.splice(waiting.indexOf(job), 1)
    job.reject(reason)
    job.quit.abort()
    job.child?.close()
  }

  function advance() {
    if (running || !waiting.length) return
    const job = running = waiting.shift()
    job.started = clock()
    const finish = (settle, value, error) => {
      running = progress = null
      job.read.resolve(null)
      if (!job.quit.signal.aborted) {
        failure = error ?? ''
        lastResult = { kind:job.kind, started:job.started, finished:clock(), ...(error === undefined ? value : { error }) }
      }
      settle(value)
      advance()
    }
    work(job).then(value => finish(job.resolve, value), error => finish(job.reject, error, error.message))
  }

  async function work(job) {
    const { signal } = job.quit
    let tool, authority = job.authority
    const enter = phase => { progress = { kind:job.kind, phase, started:job.started } }
    const use = async next => {
      if (job.child && identity(tool) === identity(next)) return
      await job.child?.close()
      if (signal.aborted) throw cancelled()
      job.child = open(tool = next)
    }
    const ask = args => new Promise((resolve, reject) => {
      let timer
      const alive = () => {
        clearTimeout(timer)
        timer = setTimeout(() => reject(new Error(`索引进程 ${Math.round(limit.stall / 60_000)} 分钟没有进展，已停止。`)), limit.stall)
      }
      const settle = how => value => { clearTimeout(timer); how(value) }
      alive()
      const wire = { host, ...(authority !== undefined && { authority }), ...args }
      job.child.send(wire, { done:settle(resolve), fail:settle(reject), lost:settle(end => reject(new Error(end.reason))),
        progress({ id, event, ...detail }) { alive(); progress = { ...progress, ...detail } } })
    })
    // The index has one writer across all windows. Wait for the other one, then do our own part: it is short when nothing changed.
    const ownTurn = async args => {
      const until = performance.now() + limit.busy, { phase } = progress
      for (;;) {
        const result = await ask(args)
        if (!result.busy) return result
        for (let other = true; other;) {
          if (performance.now() >= until) throw new Error(`另一个窗口一直在更新索引，已等待 ${Math.round(limit.busy / 60_000)} 分钟，请稍后再试。`)
          await sleep(limit.poll, undefined, { signal })
          other = (await ask({ op:'status' })).index?.running
          if (other) progress = { ...other, kind:job.kind, waiting:true }
        }
        enter(phase)
      }
    }
    enter('scan')
    try {
      await use(await tools.basic())
      const folders = [...job.folders]
      const adopt = value => { authority = value; job.authority = value }
      if (beforeSync && !signal.aborted) {
        const granted = await beforeSync({ kind:job.kind, folders, signal, ask, adopt })
        if (granted && typeof granted === 'object' && granted.authority !== undefined) adopt(granted.authority)
      }
      const result = await ownTurn(job.kind === 'manual' ? { op:'manual_refresh', hour } : job.kind === 'nightly' ? { op:'nightly', hour }
        : { op:'sync', kind:job.kind, ...(folders.length && { folders }) })
      looked = clock()
      job.read.resolve(result)
      if (result.paused || result.coverage?.paused || result.auto_paused) return result
      if (job.light && (host === 'headless' || !result.changed || clock() - encoded < limit.vectors)) return result
      encoded = clock()
      enter('vectors')
      try {
        await use(await tools.best())
        return { ...result, minilm:await ownTurn({ op:'minilm_index' }) }
      } catch (error) {
        if (signal.aborted) throw error
        return { ...result, minilm:{ error:error.message } }
      }
    } finally {
      await job.child?.close()
    }
  }

  return {
    sync,
    // Reads what is new and tells whether anything was. null: another run is on, or the last one is recent enough.
    look(authority, age, last = 0) {
      if (running || waiting.length || clock() - Math.max(looked, last) < age) return null
      sync('startup', { authority }).catch(() => {})
      if (running) running.light = true
      return running?.read.promise ?? null
    },
    outdate() { if (running) running.outdated = true },
    status:() => ({ running:!!running, progress, error:failure, hour, lastResult }),
    cancelWhere(match, reason) {
      for (const job of [running, ...waiting]) if (job && match(job)) abandon(job, reason)
    },
    stop(reason) { for (const job of [running, ...waiting]) if (job) abandon(job, reason) },
  }
}

// Everything that belongs to one activation. After stop() it never starts another process.
function activate({ host = 'dsh', backend, python = 'python', modelPython, env, hour = 23, fresh = false, limits, clock = Date.now, spawn, log = () => {}, beforeSync }) {
  const limit = { ...LIMITS, ...limits }, life = new AbortController(), children = new Set()
  const tools = interpreters(python, modelPython, life.signal)
  let nightly, ending, readAt = 0

  // The only place that starts a process.
  function open(tool, onEnd = () => {}) {
    if (life.signal.aborted) throw stopped()
    const child = openWorker({ command:tool.command, args:tool.args, backend, spawn, killMs:limit.kill,
      env:environment(env ?? process.env, tool.env, { AGENT_MEMORY_HOST:host }),
      onEnd(end) {
        if (end.how !== 'closed') log(end.reason)
        if (end.how === 'crashed' && !end.spoke) tools.forget()       // it may have moved, for example after an update
        onEnd(end)
      } })
    children.add(child)
    void child.exited.then(() => children.delete(child))
    return child
  }
  const requests = answering({ limit, clock, log, tools, open })
  const index = indexing({ host, hour, limit, clock, tools, open, beforeSync })

  async function sync(kind, options) {
    if (life.signal.aborted) throw stopped()
    return index.sync(kind, options)
  }

  async function call(args, { signal, authority, outbound } = {}) {
    if (life.signal.aborted) throw stopped()
    if (INDEXING[args.op]) return sync(INDEXING[args.op], { signal, authority })
    if (args.op === 'sync') return sync(args.kind, { folders:args.folders, signal, authority })
    const numbered = args.chat !== undefined && args.seq === undefined
    const wire = { host, ...args, ...(outbound && { outbound:true }), ...(authority !== undefined && { authority }), ...(numbered && { seq:nextSeq() }) }
    // Check the live pause flag on the search result before launching a reader. A cached flag could
    // be stale if the user paused in another window.
    const current = fresh && RETRIEVAL.has(args.op) && args.op !== 'vectors', waits = numbered || host === 'headless'
    const result = await requests.answer(wire, signal, numbered, authority)
    readAt = result?.index?.last_success || readAt
    if (args.op === 'set_source' || args.op === 'index_manage' && args.action !== 'status') {
      // The active scan may have passed the change; the next manual request needs its own run.
      index.outdate()
    }
    if (args.op === 'register_archive') {
      // The user need not wait for the reading; a failure shows up in status().
      const { folder = args.folder } = result
      sync('register', { folders:[folder], authority }).catch(() => {})
      return { ...result, folder, indexing:true }
    }
    if (!RETRIEVAL.has(args.op) || result?.index?.paused) return result
    const running = result?.index?.running
    // A cold index has never been scanned; a startup scan already in flight is about to change the
    // answer. A manual/nightly/register run is not waited for: the old/updating answer is returned.
    if (host !== 'headless' && running?.kind === 'startup'
        && (args.op === 'pair_search' ? result?.candidates?.length : args.op === 'recent' && result?.sessions?.length)) return result
    const cold = result?.status === 'not_built' && !running
    if (!cold && running?.kind !== 'startup') {
      if (!current) return result
      const found = (result?.candidates ?? result?.sessions)?.length > 0
      // `again` is longer than a panel takes to ask once more after a reading, so that finding nothing never goes round in circles.
      const reading = index.look(authority, found ? limit.renew : limit.again, found ? readAt : 0)
      if (!reading) return result
      const pending = { ...result, index:{ ...result.index, running:{ kind:'startup', phase:'scan' } } }
      if (!waits) return pending
      const enough = new AbortController(), until = signal ? AbortSignal.any([signal, enough.signal]) : enough.signal
      const read = await Promise.race([reading, sleep(found ? limit.look : limit.empty, false, { signal:until }).catch(() => false)])
      enough.abort()
      if (signal?.aborted) throw cancelled()
      return read?.changed ? requests.answer(numbered ? { ...wire, seq:nextSeq() } : wire, signal, numbered, authority) : read === false ? pending : result
    }
    try {
      if ((args.op === 'pair_search' || args.op === 'recent') && host !== 'headless') {
        // A newer search can cancel this request, not the scan that later requests will join.
        const scan = sync('startup', { authority })
        scan.catch(() => {})
        while (await firstScanEvent(scan, signal, limit.first) === 'poll') {
          const partial = await requests.answer(wire, signal, numbered, authority)
          if (partial?.candidates?.length || partial?.sessions?.length) return partial
        }
        await scan
      } else await sync('startup', { signal, authority })
    } catch (error) {
      // Cancellation and shutdown stay errors. A failed scan keeps the readable answer and says why;
      // status().error and the next scan carry the same reason.
      if (signal?.aborted || life.signal.aborted || error?.name === 'AbortError' || error?.message === '插件已停用')
        throw error
      return { ...result, startup_error:String(error?.message || error).slice(0, 200) }
    }
    // The second ask is a new arrival for a numbered tool search. The first answer may already have
    // saved an empty receiver, or a slow semantic fallback may have used seq + 1; reusing the old
    // number would then be dropped by save_receiver and `select` would see the wrong list.
    const again = numbered ? { ...wire, seq:nextSeq() } : wire
    return requests.answer(again, signal, numbered, authority)
  }

  return {
    call, sync,
    reloadModel() { requests.reloadModel() },
    get stopped() { return life.signal.aborted },
    // The host verified another identity or scope: stop work of the old one without stopping this
    // activation, so the next verified request becomes the first user of the new scope.
    invalidate({ keep, reason = cancelled() } = {}) {
      const match = job => keep === undefined || job.authority !== keep
      requests.cancelWhere(match, reason)
      index.cancelWhere(match, reason)
    },
    status() {
      const { lastRun = null, lastSuccess = null, next = null } = nightly?.state ?? {}
      return { ...index.status(), lastRun, lastSuccess, next }
    },
    start() { nightly ??= startNightly(signal => sync('nightly', { signal }), hour, clock, limit.interval, { delayMs:limit.delay }) },
    stop() {
      return ending ??= (async () => {
        life.abort()
        nightly?.stop()
        requests.stop(stopped())
        index.stop(stopped())
        await Promise.all([...children].map(child => child.close()))
      })()
    },
  }
}

// Owns every Python process of one application window: call() answers requests, sync() indexes, start() adds the nightly run.
export function createMemoryHost(options) {
  let active = activate(options), ended = Promise.resolve()
  return {
    call:(args, extra) => active.call(args, extra),
    sync:(kind, extra) => active.sync(kind, extra),
    reloadModel:() => active.reloadModel(),
    invalidate:(options) => active.invalidate(options),
    status:() => active.status(),
    start() {
      if (active.stopped) active = activate(options)
      active.start()
    },
    // Resolves when every process this host ever started is gone.
    stop() {
      const end = active.stop()
      return ended = Promise.all([ended, end]).then(() => {})
    },
  }
}

// ---- Requests of a panel, the same for every application ----
const text = value => typeof value === 'string'
const flag = value => typeof value === 'boolean'
const count = value => Number.isSafeInteger(value) && value >= 0
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const one = (...allowed) => value => allowed.includes(value)
const list = check => value => Array.isArray(value) && value.every(check)
const shape = fields => value => record(value) && !fault(fields, value)
const sort = one('relevance', 'newest', 'oldest')
const scope = shape({ exclude:list(text), frameworks:list(text), groups:list(text), cwd:list(text), sessions:list(text), since:count, until:count })
// Everything the panel may ask for; a star marks a required argument. The chat identity is missing on purpose:
// only a tool call knows it for certain.
const PANEL = {
  status:{}, overview:{}, reports:{}, sources:{}, latest_pair:{}, manual_refresh:{},
  redact:{ 'text*':text },
  recent:{ limit:count, scope, preview:flag },
  index_manage:{ action:one('status', 'pause', 'resume', 'rebuild', 'clear', 'set_model_mode', 'set_index_days'),
    mode:one('auto', 'keyword', 'vectors', 'all'), confirm:flag, days:count },
  bohrium_download_model:{},
  sync:{ kind:one('manual', 'register', 'startup'), folders:list(text) },
  report:{ 'day*':text },
  vectors:{ 'query*':text, sort, day:text },
  project:{ 'project*':text, framework:text, offset:count },
  transcript:{ 'session*':text, offset:count, reference:text },
  operations:{ 'session*':text, offset:count },
  segments:{ 'session*':text, query:text, offset:count, semantic:flag },
  locations:{ 'session*':text, 'query*':text, offset:count },
  evidence:{ 'session*':text, 'reference*':text, offset:count, quote:text },
  pair_search:{ 'query*':text, sort, offset:count, grouped:flag, framework:text, scope, semantic:flag, enhance:flag, include_current:flag },
  pair_compare:{ 'a*':text, 'b*':text, query:text },
  handoff:{ 'sessions*':list(text), query:text, scope, mode:one('brief', 'full'), exclude:list(text), include:list(text),
    decisions:value => record(value) && Object.values(value).every(one('a', 'b', 'both', 'confirm', 'reject')),
    extra:list(shape({ 'session*':text, 'reference*':text, offset:count, quote:text })) },
  classify:{ 'framework*':text, 'project*':text, 'label*':text },
  set_source:{ 'source*':text, 'enabled*':flag },
  register_archive:{ 'name*':text, 'folder*':text },
  unregister_archive:{ 'folder*':text },
  import_chatgpt:{ 'payload*':value => typeof value === 'object' },
  vocab:{ status:one('all', 'candidate', 'pending', 'confirmed', 'rejected'), kind:one('both', 'terms', 'relations'),
    category:text, term:text, relation:text, limit:count, offset:count, scope },
  vocab_decide:{ 'kind*':one('term', 'relation'), 'id*':text, 'action*':one('confirm', 'reject', 'rename', 'delete', 'reset'),
    direction:one('short_to_long', 'long_to_short', 'both'), surface:text, short:text, long:text },
  vocab_pause:{ paused:flag, accumulate:flag, enhance:flag },
  vocab_settings:{ accumulate:flag, enhance:flag },
  vocab_clear:{}, vocab_rebuild:{},
}

class Refused extends Error {}

function fault(fields, given) {
  const names = Object.keys(fields).map(key => key.replace('*', ''))
  if (Object.keys(given).some(key => !names.includes(key))) return '请求含有不支持的参数' + (names.length ? '，可用的参数：' + names.join('、') : '')
  for (const [key, check] of Object.entries(fields)) {
    const name = key.replace('*', ''), value = given[name]
    if (value === undefined ? key.endsWith('*') : !check(value)) return `参数 ${name} ${value === undefined ? '缺失' : '无效'}`
  }
  return ''
}

function checked(body) {
  if (!record(body) || !text(body.op) || !Object.hasOwn(PANEL, body.op)) throw new Refused('不支持此操作')
  const { op, ...rest } = body
  const given = Object.fromEntries(Object.entries(rest).filter(([, value]) => value !== null && value !== undefined))
  const wrong = fault(PANEL[op], given)
  if (wrong) throw new Refused(wrong)
  return { op, ...given }
}

function readable(error) {
  const message = String(error?.message || error).slice(0, 300)
  return /[\u3400-\u9fff]/.test(message) ? message : '本机检索出错：' + message
}

// body: JSON text or an object. Resolves to { status, value } and never rejects.
export async function answerPanel(host, body, signal) {
  try {
    if (typeof body === 'string') {
      // The parser's own message would repeat a part of the text.
      try { body = JSON.parse(body) } catch { throw new Refused('请求内容不是有效的 JSON') }
    }
    const { op, kind = 'manual', folders, ...rest } = checked(body)
    // Indexing goes on when the panel is closed; it does not follow the signal of the request.
    const value = op === 'manual_refresh' ? await host.sync('manual') : op === 'sync' ? await host.sync(kind, { folders }) : await host.call({ op, ...rest }, { signal })
    return { status:200, value:op === 'reports' || op === 'status' ? { ...value, schedule:host.status() } : value }
  } catch (error) {
    const offline = error?.offline === true || error?.name === 'OfflineError'
    return { status:error instanceof Refused ? 400 : 503,
      value:{ error:readable(error), ...(offline ? { offline:true } : {}) } }
  }
}
