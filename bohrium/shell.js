// Bohrium shell: the shared panel lives in the current local session's right-side tab.
// A new session/project remounts the panel with persist:false, so old results and requests never carry over.
window.__ModuleLoader__.load({
  id: 'scix-agent-session-memory',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const tabId = 'agent-session-memory'
    const tabKind = 'agent-session-memory'
    const api = '/api/session-memory.overview'
    const title = () => '会话汇总'
    const AUTH_POLL_MS = 5000

    async function contextOf(sessionId, signal) {
      let response
      try {
        response = await fetch(api + '?sessionId=' + encodeURIComponent(sessionId), { signal, cache:'no-store' })
      } catch (error) {
        if (signal?.aborted) throw error
        throw new Error('连接不上本机会话汇总服务，请稍后重试。')
      }
      const result = await response.json().catch(() => null)
      if (response.ok && result) return result
      const error = new Error(result?.error || '本机会话汇总服务没有正常回答（HTTP ' + response.status + '）。')
      error.status = response.status
      throw error
    }

    function Body({ sessionId, inputActions, useTabInfo }) {
      const info = typeof useTabInfo === 'function' ? useTabInfo() : {}
      const tab = info?.tab
      const [context, setContext] = React.useState(null)
      const [error, setError] = React.useState('')
      const [nonce, setNonce] = React.useState(0)
      const [stale, setStale] = React.useState(false)
      const [recover, setRecover] = React.useState(0)
      const actions = React.useRef(inputActions)
      actions.current = inputActions
      const current = React.useRef(null)
      const offline = React.useRef(false)
      const expired = React.useRef(() => {})
      const markedOffline = React.useRef(() => {})
      // A rejected POST means the current context fingerprint may be stale: clear the panel and
      // verify GET /context again. The next matching context mounts a brand-new memory.
      expired.current = () => {
        current.current = null
        offline.current = false
        setContext(null)
        setStale(false)
        setError('')
        setNonce(value => value + 1)
      }
      // A 503 is retryable: keep the last verified context and its in-memory answers, but mark
      // them stale until GET /context succeeds again.
      markedOffline.current = () => {
        if (!current.current?.project?.cwd) return
        offline.current = true
        setStale(true)
        setError('')
      }

      React.useEffect(() => {
        let active = true
        const controller = new AbortController()
        let timer = null, checking = false
        const stop = () => { controller.abort(); clearInterval(timer) }
        async function read() {
          if (checking) return
          checking = true
          try {
            const value = await contextOf(sessionId, controller.signal)
            if (!active || controller.signal.aborted) return
            if (!value?.project?.cwd) {
              current.current = null
              offline.current = false
              setContext(null)
              setStale(false)
              setError('当前会话没有项目目录，无法限定项目读取会话历史。请从本地项目会话打开。')
              return
            }
            const wasStale = offline.current
            offline.current = false
            setStale(false)
            setError('')
            if (current.current?.auth === value.auth && current.current?.project?.cwd === value.project.cwd) {
              if (wasStale) setRecover(value => value + 1)
              return
            }
            current.current = value
            setContext(value)
            if (wasStale) setRecover(value => value + 1)
          } catch (problem) {
            if (!active || controller.signal.aborted) return
            const transient = problem.status === 503 || problem.status === undefined || problem.status === 0
            if (transient && current.current?.project?.cwd) {
              // Keep the last verified, authorized window on screen as explicitly stale data.
              offline.current = true
              setStale(true)
              setError('')
              return
            }
            // Revocation (401/403), an identity change, or a cold start without any cached window:
            // there is no authorized snapshot to show, so the gate explains the failure.
            offline.current = false
            current.current = null
            setContext(null)
            setStale(false)
            setError(problem.message || '无法读取当前会话的授权信息。')
          } finally {
            checking = false
          }
        }
        tab?.signal?.addEventListener('abort', stop, { once:true })
        offline.current = false
        current.current = null
        setContext(null)
        setStale(false)
        setRecover(0)
        setError('')
        read()
        // A tab can stay open while the account changes. Re-verify on focus, when it becomes
        // visible again and periodically, so the new context remounts the panel without a refresh.
        const whenVisible = () => { if (document.visibilityState !== 'hidden') read() }
        document.addEventListener('visibilitychange', whenVisible)
        window.addEventListener('focus', whenVisible)
        timer = setInterval(() => { if (document.visibilityState !== 'hidden') read() }, AUTH_POLL_MS)
        return () => {
          active = false
          clearInterval(timer)
          document.removeEventListener('visibilitychange', whenVisible)
          window.removeEventListener('focus', whenVisible)
          tab?.signal?.removeEventListener('abort', stop)
          controller.abort()
        }
      }, [sessionId, nonce, tab?.signal])

      const project = context?.project?.cwd ? { cwd:context.project.cwd } : null
      const ui = React.useMemo(() => {
        if (!project) return null
        async function request(body, signal) {
          // While the verified context is unavailable, cached data is shown read-only. Do not
          // send reads or writes that could look like fresh online results.
          if (offline.current) {
            const error = new Error('来源暂时不可用，以下为上次授权内容，可能过期；自动重试中。')
            error.status = 503
            error.stale = true
            throw error
          }
          let response
          try {
            response = await fetch(api, {
              method:'POST', signal, cache:'no-store', headers:{ 'Content-Type':'application/json' },
              body:JSON.stringify({ ...body, sessionId }),
            })
          } catch (problem) {
            if (signal?.aborted) throw problem
            markedOffline.current()
            const error = new Error('连接不上本机会话汇总服务，请稍后重试。')
            error.status = 503
            error.stale = true
            throw error
          }
          const result = await response.json().catch(() => null)
          if (response.ok && result) return result
          const error = new Error(result?.error || '本机会话汇总服务没有正常回答（HTTP ' + response.status + '）。')
          error.status = response.status
          error.offline = response.status === 503 && result?.offline === true
          if (response.status === 401 || response.status === 403) expired.current()
          else if (error.offline) markedOffline.current()
          throw error
        }
        const insertDraft = actions.current?.insertText && actions.current?.captureInsertion ? async text => {
          try {
            const span = actions.current.captureInsertion()
            await actions.current.insertText(String(text), span)
            return { ok:true, message:'已放入当前聊天草稿，不会自动发送。' }
          } catch {
            return { ok:false, message:'无法放入聊天草稿，请直接复制 Markdown。' }
          }
        } : undefined
        return createSessionMemoryUI({
          React, request, persist:false, project, hostName:'玻尔科学空间',
          modelDownload:true, currentSession:'bohrium:'+sessionId,
          ...(insertDraft && { insertDraft }),
        })
      }, [sessionId, project?.cwd])

      if (error) return h('div', { className:'asm-bohrium-gate', role:'alert' },
        h('style', null, '.asm-bohrium-gate{height:100%;box-sizing:border-box;display:grid;place-items:center;padding:24px;color:var(--dsw-alias-label-primary,CanvasText);font:14px/1.6 system-ui,sans-serif;background:color-mix(in srgb,Canvas 97%,#799b94)}.asm-bohrium-gate button{font:inherit;color:inherit;background:transparent;border:1px solid color-mix(in srgb,CanvasText 22%,Canvas);border-radius:8px;padding:6px 12px;cursor:pointer}'),
        h('div', { style:{ maxWidth:420, textAlign:'center' } }, h('p', { style:{ margin:'0 0 12px' } }, error),
          h('button', { type:'button', onClick:() => setNonce(value => value + 1) }, '重试')))
      if (!ui) return h('div', { className:'asm-bohrium-gate', 'aria-busy':true,
        style:{ height:'100%', boxSizing:'border-box', display:'grid', placeItems:'center', padding:'24px',
          color:'var(--dsw-alias-label-primary,CanvasText)', font:'14px/1.6 system-ui,sans-serif' } }, '正在读取当前会话…')
      return h('div', { style:{ height:'100%', minHeight:0, minWidth:0, display:'flex', flexDirection:'column' } },
        stale && h('div', { className:'asm-bohrium-stale', role:'alert', 'data-stale':'1',
          style:{ flex:'none', padding:'8px 14px', fontSize:12, lineHeight:1.5, textAlign:'center',
            color:'var(--dsw-alias-label-primary,CanvasText)',
            background:'color-mix(in srgb, #d99a00 24%, Canvas)', borderBottom:'1px solid color-mix(in srgb, #d99a00 45%, Canvas)' } },
          '来源暂时不可用，以下为上次授权内容，可能过期；自动重试中。'),
        h(ui.Panel, { key:sessionId + '|' + project.cwd + '|' + (context?.auth || '') + (recover ? '|' + recover : ''), project }))
    }

    return {
      inject:['slots', 'sidebarRightTabs', 'sidebarRight'],
      apply(ctx) {
        ctx.effect(() => ctx.sidebarRightTabs.register({
          id:tabId, kind:tabKind, title, guide:[{ id:'open', title }],
        }))
        const seat = 'sidebar.right.pane.tab'
        ctx.slots.inject(seat, () => ctx.slots.register({ name:seat, key:tabId }, Body))
        const header = 'conversation.session.header.utilities'
        const Button = () => h('button', {
          type:'button', 'aria-label':'打开会话汇总', title:'打开会话汇总',
          style:{ display:'inline-flex', alignItems:'center', gap:5, height:28, padding:'0 9px', cursor:'pointer',
            border:'1px solid var(--dsw-alias-border-l1, currentColor)', color:'inherit', fontSize:12,
            borderRadius:7, background:'transparent' },
          onClick:() => { try { ctx.sidebarRight.openTab(tabKind) } catch {} },
        }, h('svg', { width:15, height:15, viewBox:'0 0 18 18', fill:'none', stroke:'currentColor',
          strokeWidth:1.3, strokeLinecap:'round', strokeLinejoin:'round', 'aria-hidden':true },
          h('path', { d:'M3 4.2C3 3.5 3.5 3 4.2 3h9.6c.7 0 1.2.5 1.2 1.2v6.1c0 .7-.5 1.2-1.2 1.2H8.2L5 14v-2.5h-.8c-.7 0-1.2-.5-1.2-1.2Z' }),
          h('path', { d:'M5.5 6.3h7M5.5 8.8h4.5' })), '会话汇总')
        ctx.slots.inject(header, () => ctx.slots.register({ name:header, id:tabId }, Button))
      },
    }
  },
})
