// After a model is installed or repaired, notice it without asking the user to restart or refresh.
// The watcher only touches the file system; a Python indexing run starts only when the model signature
// changes and the last indexing run actually reported a model/vector problem.
import { readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'

const FILES = ['model_quantized.onnx', 'tokenizer.json']

function signature(folder) {
  try {
    let modified = 0
    const model = FILES.map(name => {
      const stat = statSync(join(folder, name))
      modified = Math.max(modified, stat.mtimeMs)
      return `${name}:${stat.size}:${stat.mtimeMs}`
    }).join('|')
    // The installer writes this marker after pip/import verification. Watching it retries a scan that
    // ran between the model files appearing and their CPU runtime becoming importable.
    let install = ''
    try {
      const marker = join(folder, 'install-state.json')
      const stat = statSync(marker)
      const state = JSON.parse(readFileSync(marker, 'utf8')).state
      if (['starting', 'downloading', 'installing', 'verifying'].includes(state)) return ''
      // A failed component install cannot repair the index. Allow later manual model replacements.
      if (state === 'failed' && modified <= stat.mtimeMs) return ''
      install = `|install-state.json:${stat.size}:${stat.mtimeMs}`
    } catch {}
    return model + install
  } catch {
    return ''
  }
}

export function startModelWake(host, { folder, intervalMs = 5000, enabled = () => true, log = () => {} } = {}) {
  if (!folder) return { stop() {}, tick() {} }
  let timer, last = '', seen = '', busy = false, stopped = false
  const tick = async () => {
    if (stopped || busy || !enabled()) return
    const sig = signature(folder)
    if (!sig) { last = ''; seen = ''; return }
    // Another window may have installed the model while this window's base request worker was alive;
    // reload on every signature change even when this window has no failed vector run to retry.
    if (sig !== seen) { seen = sig; host.reloadModel?.() }
    const status = host.status?.()
    const result = status?.lastResult
    // A paused/skipped run is also revisited after the model or the pause state changes; a successful pass
    // (or a keyword-only skip) leaves no reason to start another scan.
    const failure = result?.minilm?.error || (result?.minilm?.paused ? 'paused' : '')
    // A successful vector pass, or a run that has not happened yet, needs no action. A changed signature
    // after a failure is the moment the install/replace has completed.
    if (!failure || sig === last) return
    last = sig
    busy = true
    try {
      await host.sync('startup')
    } catch (error) {
      log('模型就绪后补建失败：' + String(error?.message || error))
    } finally {
      busy = false
    }
  }
  timer = setInterval(() => { void tick() }, intervalMs)
  timer.unref?.()
  return { stop() { stopped = true; clearInterval(timer) }, tick }
}
