// DeepSeek Harness shell: registrations, transport and the optional way into a chat draft.
window.__ModuleLoader__.load({
  id: 'dsh-agent-session-memory',
  factory(require) {
    const panelId = 'agent-session-memory'
    const api = 'api/session-memory.overview'

    async function request(body, signal) {
      let response
      try {
        response = await fetch(api, { method:'POST',signal,cache:'no-store',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(body) })
      } catch (error) {
        if (signal?.aborted) throw error
        throw new Error('连接不上本机服务，请稍后重试。')
      }
      const result = await response.json().catch(() => null)
      if (response.ok && result) return result
      throw new Error(result?.error || '本机服务没有正常回答（HTTP '+response.status+'）。')
    }

    // The only place that reaches a composer. The host opens a blank chat of the current workspace, appends the
    // text to its draft and never sends it. startSession returns nothing, so a missing workspace is checked before.
    let workspaces, target
    async function insertDraft(text) {
      const list = workspaces?.list?.getSnapshot?.()
      if (list && (list.phase !== 'ready' || !list.items?.length))
        return { ok:false,message:'还没有可用的工作区。请先在左侧新建或选择一个，再放入草稿；也可以直接复制 Markdown。' }
      target.startSession(undefined, { prompt:text,whenDraftExists:'append' })
      return { ok:true,message:'正在新聊天里放入草稿，不会发送。' }
    }

    const options = { React:require('react'),request,persist:true,project:null,hostName:'DeepSeek Harness' }
    const { Panel, Icon } = createSessionMemoryUI(options)

    function apply(ctx) {
      ctx.slots.inject('main', () => ctx.slots.register({ name:'main',key:panelId }, Panel))
      ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
        name:'sidebar.panellist',id:panelId,order:20,label:'会话汇总'
      }, Icon))
      // Optional services: without uiWorkspace the button is not shown.
      ctx.inject?.(['workspaces'], scope => { workspaces = scope.workspaces; return () => { workspaces = undefined } })
      ctx.inject?.(['uiWorkspace'], scope => {
        if (typeof scope.uiWorkspace?.startSession !== 'function') return
        target = scope.uiWorkspace
        options.insertDraft = insertDraft
        return () => { delete options.insertDraft }
      })
    }
    return { inject:['slots'], apply }
  }
})
