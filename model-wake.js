// After a model is installed or repaired, notice it without asking the user to restart or refresh.
// The watcher only touches the file system; a Python indexing run starts only when the model signature
// changes and the last indexing run actually reported a model/vector problem.
import { statSync } from 'node:fs'
import { join } from 'node:path'

const FILES = ['model_quantized.onnx', 'tokenizer.json']

function signature(folder) {
  try {
    const model = FILES.map(name => {
      const stat = statSync(join(folder, name))
      return `${name}:${stat.size}:${stat.mtimeMs}`
    }).join('|')
    // The installer writes this marker after pip/import verification. Watching it retries a scan that
    // ran between the model files appearing and their CPU runtime becoming importable.
    let install = ''
    try {
      const stat = statSync(join(folder, 'install-state.json'))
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
      await host.sync('manual')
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
