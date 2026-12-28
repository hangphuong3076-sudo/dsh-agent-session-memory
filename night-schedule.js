// The Harness service owns this timer. Closing a renderer panel has no effect on it.
export function startNightly(run, hour, clock = Date.now, intervalMs = 60_000, { delayMs = 0 } = {}) {
  const controller = new AbortController()
  const state = { running:false, error:'', hour, lastRun:null, lastSuccess:null, next:clock()+delayMs }
  let completedPeriod = ''
  let retryAt = 0

  async function tick() {
    const now = clock()
    const local = new Date(now + 8 * 3600_000)
    if (local.getUTCHours() < hour) local.setUTCDate(local.getUTCDate()-1)
    const period = local.toISOString().slice(0,10)
    if (state.running || completedPeriod === period || now < retryAt || controller.signal.aborted) return
    Object.assign(state, { running:true, lastRun:now, next:null })
    try {
      const result = await run(controller.signal)
      if (controller.signal.aborted) return
      state.error = ''
      // Pauses count from the end: a run can take longer than the pause itself.
      if (result.partial) retryAt = state.next = clock() + 15 * 60_000
      else {
        completedPeriod = period; retryAt = 0
        if (!result.skipped) state.lastSuccess = clock()
        state.next = Date.parse(period) + 86400_000 + (hour - 8) * 3600_000
      }
    } catch (err) {
      if (controller.signal.aborted) return
      state.error = String(err.message || err)
      retryAt = state.next = clock() + 5 * 60_000
    } finally {
      state.running = false
    }
  }
  const timer = setInterval(tick, intervalMs)
  timer.unref?.()
  // The plugin waits a few seconds so that opening the application stays fast.
  const first = delayMs > 0 ? setTimeout(tick, delayMs) : void tick()
  first?.unref?.()
  return {state, tick, stop() {clearInterval(timer);clearTimeout(first);controller.abort();state.next=null} }
}

