import { spawn as spawnChild } from 'node:child_process'

// Children that are still running. When the application leaves without calling stop(), they go with it.
const live = new Set()
const reap = () => { for (const child of live) child.kill() }
function track(child) {
  if (!live.size) process.on('exit', reap)
  live.add(child)
}
function untrack(child) {
  if (live.delete(child) && !live.size) process.off('exit', reap)
}

const lastLine = text => text.trim().split('\n').pop().trim().slice(0, 200)

function startFailure(command, error) {
  return error.code === 'ENOENT' ? `找不到 Python 程序（${command}）。请修复宿主的自带运行环境，或安装 64 位 Python 3.11 及以上版本并将环境变量 AGENT_MEMORY_PYTHON 设为解释器完整路径，随后重启应用。`
    : `无法启动 Python（${command}）：${error.code || error.message}`
}

// One Python process running `memory.py --search-worker`: a JSON object per line in both directions.
// This file knows the protocol only. Restarts, limits and fallbacks are decided in host-core.js.
export function openWorker({ command, args = [], env, backend, killMs = 2000, spawn = spawnChild, onEnd = () => {} }) {
  const label = env?.AGENT_MEMORY_CLI ? '--python' : command
  let child
  try {
    child = spawn(command, [...args, '-B', '-X', 'utf8', backend, '--search-worker'], { windowsHide:true, stdio:['pipe','pipe','pipe'], env })
  } catch (error) {
    throw new Error(startFailure(label, error))
  }
  if (!child.stdin) {                       // out of file handles: Node reports it later, without pipes
    child.once('error', () => {})
    throw new Error(startFailure(label, { code:'EMFILE' }))
  }
  track(child)
  const pending = new Map()
  let nextId = 0, spoke = false, tail = '', end = null, gone = false, killer

  // how: closed (we ended it), killed (it stopped reacting) or crashed. Every open request hears about it exactly once.
  function finish(how, reason) {
    if (end) return
    end = { how, reason, spoke }
    onEnd(end)
    const left = [...pending.values()]
    pending.clear()
    for (const request of left) request.lost(end)
  }

  function receive(line) {
    let packet
    // A library may print to stdout. Such a line is not an answer and must not take the other requests down.
    try { packet = JSON.parse(line) } catch { return }
    const request = pending.get(packet?.id)
    if (!request) return
    spoke = true
    if (packet.event) return request.progress?.(packet)
    pending.delete(packet.id)
    if (packet.error === undefined) request.done(packet.result ?? {})
    else request.fail(new Error(packet.error || '本机检索出错，后台没有给出原因。'))
  }

  // Split on LF bytes only: chat text may contain other Unicode line separators.
  let rest = []
  child.stdout.on('data', chunk => {
    let from = 0
    for (let at; (at = chunk.indexOf(10, from)) >= 0; from = at + 1) {
      rest.push(chunk.subarray(from, at))
      const line = rest.length > 1 ? Buffer.concat(rest) : rest[0]
      rest = []
      receive(line.toString('utf8'))
    }
    if (from < chunk.length) rest.push(chunk.subarray(from))
  })
  child.stderr.setEncoding('utf8').on('data', text => { if (!env?.AGENT_MEMORY_CLI) tail = (tail + text).slice(-2000) })
  // Broken pipes are reported by the end of the process.
  for (const stream of [child.stdin, child.stdout, child.stderr]) stream.on('error', () => {})

  const exited = new Promise(resolve => {
    let grace
    const leave = reason => {
      if (gone) return
      gone = true
      clearTimeout(killer)
      clearTimeout(grace)
      untrack(child)
      finish('crashed', reason)
      resolve()
    }
    // 9009: Windows ships a `python` that only offers the store.
    const crash = (code, signal) => leave(code === 9009 ? startFailure(label, { code:'ENOENT' })
      : `本机检索进程意外退出（代码 ${code ?? signal}）${lastLine(tail) && '：' + lastLine(tail)}`)
    child.once('error', error => { if (child.pid === undefined) leave(startFailure(label, error)) })
    child.once('close', crash)
    // `close` waits for the pipes, which a grandchild may hold open.
    child.once('exit', (code, signal) => { grace = setTimeout(() => { crash(code, signal); child.stdout.destroy(); child.stderr.destroy() }, 500) })
  })

  const write = packet => { child.stdin.write(JSON.stringify(packet) + '\n') }
  return {
    exited,
    since:performance.now(),
    get pid() { return child.pid },
    get spoke() { return spoke },           // it has answered or reported something
    get load() { return pending.size },     // open requests, cancelled ones included until Python confirms
    // request: { done(result), fail(error), lost(end), progress?(event) }; exactly one of the first three is called.
    send(args, request) {
      if (end) { queueMicrotask(() => request.lost(end)); return 0 }
      const id = ++nextId
      pending.set(id, request)
      write({ id, args })
      return id
    },
    // The request is forgotten at once. Resolves to false when Python does not confirm within ms.
    cancel(id, ms) {
      if (!pending.has(id)) return Promise.resolve(true)
      return new Promise(resolve => {
        const timer = setTimeout(resolve, ms, false)
        const confirm = () => { clearTimeout(timer); resolve(true) }
        pending.set(id, { done:confirm, fail:confirm, lost:confirm })
        write({ cancel:id })
      })
    },
    // Closing stdin tells Python that the host is gone. It gets killMs to leave by itself.
    close() {
      finish('closed', '')
      child.stdin.destroy()
      if (!gone) killer ??= setTimeout(() => child.kill(), killMs)
      return exited
    },
    kill(reason) {
      finish('killed', reason)
      child.stdin.destroy()
      child.kill()
      return exited
    },
  }
}
