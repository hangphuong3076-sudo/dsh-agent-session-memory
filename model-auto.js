// Install the local MiniLM files and CPU runtime in a host-owned process.
import { spawn, spawnSync } from 'node:child_process'
import { closeSync, mkdirSync, openSync, readFileSync, statSync, unlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const INSTALLER = fileURLToPath(new URL('./install-minilm.py', import.meta.url))
const LOCK = '.auto-install.lock'
const STATE = 'install-state.json'
const STATES = new Set(['starting', 'downloading', 'installing', 'verifying', 'done', 'failed'])
const ACTIVE_STATES = new Set(['starting', 'downloading', 'installing', 'verifying'])

export function autoModelEnabled(env = process.env) {
  return !/^(?:0|false|off|no|disable|disabled)$/i.test(String(env.AGENT_MEMORY_AUTO_MODEL ?? '').trim())
}

export function shouldAutoModel(status, env = process.env) {
  return autoModelEnabled(env) && status?.model?.ready === false && status?.model_mode !== 'keyword' &&
    !['starting', 'downloading', 'installing', 'verifying'].includes(status?.model?.install?.state)
}

function readState(folder) {
  try {
    const value = JSON.parse(readFileSync(join(folder, STATE), 'utf8'))
    return value && typeof value === 'object' && STATES.has(value.state) ? value : null
  } catch {
    return null
  }
}

function writeState(folder, state, message, extra = {}) {
  try {
    mkdirSync(folder, { recursive:true })
    writeFileSync(join(folder, STATE), JSON.stringify({
      schema:'asm.model-install.v1', state, message:String(message ?? '').slice(0, 500), updatedAt:Date.now(), ...extra,
    }) + '\n')
  } catch {}
}

function markInterrupted(folder) {
  const previous = readState(folder)
  if (previous && ACTIVE_STATES.has(previous.state))
    writeState(folder, 'failed', '模型安装已中断；可稍后重试')
}

function alive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try { process.kill(pid, 0); return true } catch (error) { return error.code === 'EPERM' }
}

// `wx` makes two host windows start only one installer. A lock left by a dead process is not respected.
function acquire(folder) {
  try { mkdirSync(folder, { recursive:true }) } catch { return '' }
  const path = join(folder, LOCK)
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const fd = openSync(path, 'wx')
      writeFileSync(fd, JSON.stringify({ pid:process.pid, at:Date.now() }))
      closeSync(fd)
      return path
    } catch (error) {
      if (error.code !== 'EEXIST') return ''
      let held = null
      try { held = JSON.parse(readFileSync(path, 'utf8')) } catch {}
      if (held && (alive(Number(held.pid)) || alive(Number(held.childPid)))) return ''
      let fresh = false
      try { fresh = statSync(path).mtimeMs > Date.now() - 5000 } catch {}
      if (held?.pid == null && held?.childPid == null && fresh) return ''
      try { unlinkSync(path) } catch {}
    }
  }
  return ''
}

function release(path) {
  if (path) try { unlinkSync(path) } catch {}
}

function lastLine(text) {
  const lines = String(text || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  return (lines.at(-1) || '').slice(0, 300)
}

// install-minilm.py starts venv/pip children. Killing only the Python parent would leave them behind.
function killTree(child, graceMs, jobOwned) {
  return new Promise(resolve => {
    let done = false, hard = null
    const finish = () => {
      if (done) return
      done = true
      clearTimeout(hard)
      clearTimeout(fallback)
      child.off('close', finish)
      resolve()
    }
    const fallback = setTimeout(finish, graceMs)
    // Descendants can keep the output pipes open after the installer exits.
    child.once('close', finish)
    if (!Number.isInteger(child.pid) || child.pid <= 0 || child.exitCode !== null || child.signalCode) return
    try {
      if (process.platform === 'win32') {
        if (jobOwned) child.kill()
        else spawnSync('taskkill', ['/pid', String(child.pid), '/t', '/f'], { windowsHide:true, stdio:'ignore', timeout:Math.max(1, graceMs) })
      } else {
        try { process.kill(-child.pid, 'SIGTERM') } catch { child.kill('SIGTERM') }
        hard = setTimeout(() => {
          if (child.exitCode !== null || child.signalCode) return
          try { process.kill(-child.pid, 'SIGKILL') } catch {}
        }, Math.min(1000, graceMs))
      }
    } catch { /* Keep the lock and wait for close if the OS refuses the stop request. */ }
  })
}

// stop() is bounded. done and the lock track the actual installer lifetime.
export function startModelAuto({ python = 'python', folder, runtime, installer = INSTALLER, env = process.env,
  log = () => {}, onReady = async () => {}, spawnChild = spawn, graceMs = 3000 } = {}) {
  if (!folder || !runtime) throw new Error('自动安装缺少模型目录或运行时目录')
  const lock = acquire(folder)
  if (!lock) return { started:false, done:Promise.resolve(false), stop:async () => false }

  writeState(folder, 'starting', '即将下载并安装本地模型（约 135 MB）')
  let child, stopped = false, settled = false, output = ''
  let resolveDone
  const done = new Promise(resolve => { resolveDone = resolve })
  const fail = message => {
    writeState(folder, 'failed', message)
    log('模型下载或安装失败：' + message)
    resolveDone(false)
  }

  try {
    const entry = process.platform === 'win32' && installer !== INSTALLER
      ? [INSTALLER, '--run-installer', installer] : [installer]
    child = spawnChild(python, ['-B', '-X', 'utf8', ...entry, '--python', python, '--folder', folder, '--runtime', runtime], {
      windowsHide:true, stdio:['ignore', 'pipe', 'pipe'], detached: process.platform !== 'win32',
      env:{ ...env, PYTHONUTF8:'1', PYTHONIOENCODING:'utf-8', AGENT_MEMORY_INSTALLER_LOCK_HELD:'1' },
    })
    if (child && Number.isInteger(child.pid) && child.pid > 0) {
      try { writeFileSync(lock, JSON.stringify({ pid:process.pid, childPid:child.pid, at:Date.now() })) } catch {}
    }
  } catch (error) {
    fail(String(error?.message || error).slice(0, 300))
    release(lock)
    return { started:true, done, stop:async () => done }
  }
  let jobOwned = false
  const collect = chunk => {
    output = (output + chunk.toString()).slice(-4000)
    if (output.includes('MiniLM: job-owned')) jobOwned = true
  }
  child.stdout?.on('data', collect)
  child.stderr?.on('data', collect)
  child.once('error', error => {
    if (stopped || settled) return
    settled = true
    fail(String(error?.message || error).slice(0, 300))
    release(lock)
  })
  child.once('close', (code, signal) => {
    if (settled) return
    settled = true
    if (stopped) { markInterrupted(folder); release(lock); return resolveDone(false) }
    if (code === 0) {
      if (readState(folder)?.state !== 'done') writeState(folder, 'done', '本地模型与 CPU 推理依赖已就绪')
      log('本地模型与 CPU 推理依赖已就绪，开始补建语义索引。')
      // Do not make plugin shutdown wait for this scan; host.stop() cancels it anyway.
      void Promise.resolve().then(onReady).catch(error => log('模型就绪后补建失败：' + String(error?.message || error)))
      release(lock)
      resolveDone(true)
    } else {
      const previous = readState(folder)
      const message = previous?.state === 'failed' && previous.message
        ? previous.message : (lastLine(output) || `模型下载或安装未完成（退出码 ${code ?? signal}）`)
      writeState(folder, 'failed', message, { exitCode:code ?? null })
      log('模型下载或安装失败：' + message)
      release(lock)
      resolveDone(false)
    }
  })

  const stopOnce = async () => {
    if (settled) return done
    stopped = true
    await killTree(child, graceMs, jobOwned)
    // A timeout only ends the caller's wait. Only close may release this lock.
    if (!settled) log('模型安装器尚未关闭，保留安装锁，等待退出后再重试。')
    return false
  }
  let stopping
  const stop = () => stopping ??= stopOnce()
  return { started:true, done, stop, pid:child.pid }
}
