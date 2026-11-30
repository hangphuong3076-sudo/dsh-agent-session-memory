window.__ModuleLoader__.load({
  id: 'dsh-agent-session-memory',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const panelId = 'agent-session-memory'

    function Icon() {
      return h('span', { 'aria-hidden': true, style: { fontSize: 17 } }, '▤')
    }

    function useLocalData(url, revision) {
      const [state, setState] = React.useState({})
      React.useEffect(() => {
        if (!url) return
        const controller = new AbortController()

        ;(async () => {
          try {
            const response = await fetch(url, { signal: controller.signal, cache: 'no-store' })
            const data = await response.json()
            if (!response.ok) throw new Error(data.error || ('HTTP ' + response.status))
            if (!controller.signal.aborted) setState({ url, revision, data, completed:revision, finishedAt:Date.now() })
          } catch (err) {
            if (!controller.signal.aborted) setState(prev => ({ ...(prev.url===url ? prev : {}), url, revision, error:err.message }))
          }
        })()
        return () => controller.abort()
      }, [url, revision])
      const current = state.url===url ? state : {}
      return { ...current, pending:current.revision!==revision }
    }
    const stamp = n => new Date(n).toLocaleString('zh-CN', { hour12: false, timeZone:'Asia/Shanghai' })
    const listStamp = n => {
      const d=new Date(n), year=d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric'})
      const current=new Date().toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric'})
      const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(d)
      const v=Object.fromEntries(parts.map(x=>[x.type,x.value]))
      return year===current ? `${v.month}/${v.day} ${v.hour}:${v.minute}` : `${v.year}/${v.month}/${v.day} ${v.hour}:${v.minute}`
    }
    const timeTag = n => h('time',{dateTime:new Date(n).toISOString(),title:stamp(n)+'（北京时间）'},listStamp(n))
    const api = 'api/session-memory.overview'
    const frameworkHue = id => [...String(id || '')].reduce((n,c)=>(n*31+c.charCodeAt(0))%360,0)
    const style = `
      .asm{--s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:24px;--r1:8px;--r2:12px;--f1:12px;--f2:13px;--f3:14px;--f4:16px;--f5:20px;--accent:light-dark(#176355,#81cfb7);--line:color-mix(in srgb,CanvasText 16%,Canvas);--surface:color-mix(in srgb,Canvas 96%,CanvasText 4%);--surface2:color-mix(in srgb,Canvas 91%,CanvasText 9%);height:100%;min-height:100vh;overflow:auto;box-sizing:border-box;background:color-mix(in srgb,Canvas 97%,#799b94);color:CanvasText;font:var(--f3)/1.5 system-ui,sans-serif}
      .asm .column{max-width:1080px;margin:auto;padding:0 20px 48px;box-sizing:border-box}
      .asm section,.asm footer{margin-bottom:var(--s4)}.asm .row{display:flex;gap:var(--s2);align-items:center;flex-wrap:wrap}
      .asm h1{font-size:var(--f5);margin:0}.asm h2{font-size:var(--f4);margin:var(--s4) 0 var(--s2)}
      .asm button,.asm input,.asm select{font:inherit;color:inherit;background:transparent;border:1px solid var(--line);border-radius:var(--r1);padding:6px 10px;box-sizing:border-box;transition:background 120ms,border-color 120ms,color 120ms}
      .asm select option{color:CanvasText;background:Canvas}.asm button,.asm summary{cursor:pointer}.asm button:disabled{opacity:.45;cursor:default}
      .asm input[type=search]{width:min(100%,440px)}.asm input[type=file]{max-width:100%}
      .asm article{padding:var(--s3);border-bottom:1px solid var(--line);overflow-wrap:anywhere}
      .asm .title{font-weight:650;text-align:left;border:0;padding:0;text-decoration:none;color:var(--accent)}
      .asm small,.asm .muted{font-size:var(--f1);color:color-mix(in srgb,CanvasText 65%,Canvas)}.asm p{margin:var(--s2) 0}
      .asm pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--surface2);padding:var(--s3);border-radius:var(--r1)}
      .asm .markdown{line-height:1.65;max-width:75ch}.asm .markdown ul,.asm .markdown ol{padding-inline-start:2em;list-style:revert}
      .asm .markdown table{border-collapse:collapse}.asm .markdown td,.asm .markdown th{border:1px solid var(--line);padding:3px 8px}
      .asm .markdown blockquote{border-inline-start:3px solid var(--line);padding-inline-start:12px}
      .asm .cmp-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--s4);overflow-wrap:anywhere}
      .asm .cmp-cite{padding:var(--s2) 0}.asm .cmp-cite p{white-space:pre-wrap}
      .asm .cmp-title,.asm .clamp-2{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
      .asm .clamp-3{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden}
      .asm .clamp-6{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:6;overflow:hidden}
      .asm .appbar{position:sticky;top:0;z-index:5;min-height:52px;box-sizing:border-box;margin:0 -20px;padding:8px 20px;display:flex;align-items:center;gap:var(--s3);background:color-mix(in srgb,Canvas 88%,transparent);backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
      .asm .appbar h1{font-size:var(--f4);white-space:nowrap}.asm .appbar .cutoff{font-size:var(--f1);color:color-mix(in srgb,CanvasText 65%,Canvas)}
      .asm .appbar .status{font-size:var(--f1);color:color-mix(in srgb,CanvasText 65%,Canvas);margin-left:auto}
      .asm .refresh{font-size:var(--f2);white-space:nowrap}.asm .spinner{display:inline-block;width:12px;height:12px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;vertical-align:-2px;animation:asm-spin .7s linear infinite}
      .asm nav.tabs{position:sticky;top:52px;z-index:4;display:flex;gap:var(--s1);padding:var(--s2) 0;border-bottom:1px solid var(--line);background:color-mix(in srgb,Canvas 90%,transparent);backdrop-filter:blur(10px)}
      .asm nav.tabs button{border:0;border-radius:0;padding:8px 14px;font-weight:650;color:color-mix(in srgb,CanvasText 70%,CanvasText);border-bottom:2px solid transparent}
      .asm nav.tabs button[aria-pressed=true]{color:var(--accent);border-bottom-color:var(--accent);background:transparent}
      .asm :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
      .asm button:not(:disabled):hover,.asm .link:hover{background:var(--surface2)}
      .asm .finder{margin:var(--s3) 0;padding:var(--s3) 0;border:0;border-bottom:1px solid var(--line);border-radius:0}
      .asm .finder input[type=search]{flex:1 1 200px;min-width:180px}.asm .finder select{font-size:var(--f2);padding:5px 8px}
      .asm .finder button[type=submit]{background:var(--accent);color:Canvas;border-color:var(--accent);font-weight:650}
      .asm .progress{height:2px;background:var(--line);overflow:hidden;margin-top:var(--s2)}
      .asm .progress:after{content:"";display:block;height:100%;width:35%;background:var(--accent);animation:asm-progress 1.1s ease-in-out infinite}
      .asm .results.pending{opacity:.5;pointer-events:none}.asm .skeleton{height:68px;border-radius:var(--r2);background:var(--surface2);margin:var(--s2) 0}
      .asm .result-card,.asm .digest{box-sizing:border-box;background:var(--surface);border:1px solid var(--line);border-radius:var(--r2);padding:var(--s3);margin-block:var(--s2)}
      .asm .result-head{display:flex;align-items:center;gap:var(--s2);min-width:0}.asm .project-name{font-size:var(--f4);font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .asm .path{display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:color-mix(in srgb,CanvasText 58%,Canvas)}
      .asm .badge{display:inline-flex;align-items:center;border-radius:999px;padding:2px 8px;font-size:var(--f1);white-space:nowrap}
      .asm .framework{color:color-mix(in srgb,hsl(var(--hue) 68% 42%) 80%,CanvasText);background:color-mix(in srgb,hsl(var(--hue) 68% 50%) 16%,Canvas)}
      .asm .category{background:var(--surface2);color:color-mix(in srgb,CanvasText 72%,Canvas)}
      .asm .snippet{margin:var(--s2) 0;line-height:1.45}.asm mark{background:#f5d77a;color:#352800;border-radius:3px}
      .asm .member{border-top:1px solid var(--line);padding-top:var(--s2);margin-top:var(--s2)}
      .asm .member .title{display:block;max-width:100%;text-align:left;font-size:var(--f3)}
      .asm .result-actions{display:flex;gap:var(--s3);flex-wrap:wrap;margin-top:var(--s2)}
      .asm .result-actions button,.asm .link{border:0;background:transparent;color:var(--accent);font-size:var(--f2);padding:2px 0}
      .asm .result-actions button[aria-expanded=true]{font-weight:700;text-decoration:underline}
      .asm .locations{margin-top:var(--s2)}.asm .passage,.asm .passage-row{border-inline-start:2px solid var(--line);padding:var(--s2) var(--s3);margin:var(--s1) 0;overflow-wrap:anywhere;background:transparent}
      .asm .passage-row{display:block;width:100%;text-align:left;border:0;border-inline-start:2px solid var(--line);border-radius:0;cursor:pointer;white-space:normal}
      .asm .passage-row .meta{display:block;margin-bottom:2px}
      .asm .passage-row:hover,.asm .citation-row:hover{background:var(--surface2)}
      .asm .passage-row:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
      .asm .passage{padding:4px 0;border:0;border-bottom:1px solid var(--line);margin:0}
      .asm .passage .passage-row{border:0;padding:4px 0}
      .asm .passage mark{background:#f5d77a;color:#352800}.asm .passage .meta{display:block}
      .asm .digest summary{overflow-wrap:anywhere;list-style:none}.asm .digest summary::-webkit-details-marker,.asm .digest summary::marker{display:none;content:''}
      .asm .digest .disclosure{display:inline-block;color:var(--accent);transition:transform 120ms;margin-right:var(--s2)}
      .asm .digest[open] .disclosure{transform:rotate(90deg)}
      .asm .digest-preview{margin:var(--s2) 0 0}.asm .digest-meta{display:flex;gap:var(--s2);align-items:center;flex-wrap:wrap}
      .asm .citation-row{padding:8px 0;margin:0;border:0;border-bottom:1px solid var(--line);border-radius:0;background:transparent}
      .asm .metrics{display:flex;gap:var(--s3);flex-wrap:wrap;margin:var(--s2) 0;color:color-mix(in srgb,CanvasText 68%,Canvas);font-size:var(--f2)}
      .asm .metrics strong{color:var(--accent);font-size:var(--f4);font-variant-numeric:tabular-nums;margin-right:var(--s1)}
      .asm .term-chip{font-size:var(--chip-size,13px);padding:4px 9px;border-color:transparent;background:var(--surface2)}
      .asm .term-chip[aria-pressed=true]{color:var(--accent);border-color:var(--accent)}
      .asm .term-chip small{margin-left:4px}.asm .digest cite{font-style:normal}
      .asm .op-row{box-sizing:border-box;height:44px;display:grid;grid-template-columns:112px 135px minmax(0,1fr) auto;gap:var(--s2);align-items:center;padding:4px 0;border-bottom:1px solid var(--line)}
      .asm .op-target{font:var(--f2)/1.4 ui-monospace,monospace;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:left}
      .asm .op-target[aria-expanded=true]{white-space:normal;overflow-wrap:anywhere}.asm .failure{color:#c84b4b;background:color-mix(in srgb,#d44 14%,Canvas)}
      .asm .turn{max-width:75ch;margin:var(--s3) 0;padding-left:var(--s3);border-inline-start:3px solid var(--line)}
      .asm .turn.user{border-inline-start-color:var(--accent)}.asm .turn-label{font-size:var(--f1);color:var(--accent)}
      .asm .markdown-toggle{position:sticky;top:104px;z-index:2;float:right;background:Canvas}
      .asm .project-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px var(--s3);align-items:center;width:100%;box-sizing:border-box;text-align:left;padding:8px var(--s2);margin:0;border:0;border-bottom:1px solid var(--line);border-radius:0;background:transparent}
      .asm .project-row .result-head{grid-column:1;grid-row:1}.asm .project-row:hover{background:var(--surface2)}
      .asm .project-row .project-name{font-size:var(--f3)}.asm .project-row .path{grid-column:1/-1;grid-row:2}
      .asm .project-row .count{grid-column:2;grid-row:1;justify-self:end;font-variant-numeric:tabular-nums}
      .asm .source-chip .count{margin-left:5px;color:color-mix(in srgb,CanvasText 55%,Canvas)}
      .asm .crumb{display:flex;align-items:center;gap:var(--s2);margin:var(--s3) 0;color:color-mix(in srgb,CanvasText 62%,Canvas)}
      .asm .crumb button{border:0;color:var(--accent);padding:0;background:none}.asm .crumb strong{color:CanvasText}
      .asm .cmp-cite p{white-space:pre-wrap}.asm .cmp-title{font-weight:700;overflow-wrap:anywhere}
      @keyframes asm-spin{to{transform:rotate(360deg)}}@keyframes asm-progress{0%{transform:translateX(-100%)}100%{transform:translateX(300%)}}
      @media(max-width:650px){.asm .cmp-grid{grid-template-columns:1fr;gap:4px}.asm .appbar .status{display:none}.asm .op-row{grid-template-columns:1fr auto}.asm .op-row .op-target{grid-column:1/-1}}
      @media(prefers-reduced-motion:reduce){.asm *, .asm *:before,.asm *:after{animation-duration:.01ms!important;transition-duration:.01ms!important;scroll-behavior:auto!important}}
    `
    const F = React.Fragment
    const button = (label, action, props={}) => h('button', {type:'button',onClick:action,...props},label)
    const titleOf = p => p.cwd ? p.cwd.split(/[\\/]/).filter(Boolean).pop() || p.cwd : p.title || '未命名会话'
    const displayPath = value => String(value || '').replace(/^\\\\\?\\/, '')
    const displayProject = value => displayPath(value).replace(/[\\/]+$/,'').split(/[\\/]/).filter(Boolean).pop() || value || '未命名项目'
    const clean = value => String(value || '').replace(/\\(?=[^A-Za-z0-9])/g,'').replace(/(\*\*|__|`)/g,'')
      .replace(/(^|\n|\s)#{1,6}\s+/g,'$1').replace(/(^|\n)\s*>\s+/g,'$1').replace(/\s+/g,' ').trim()
    function highlighted(value,query) {
      const text=clean(value),words=String(query || '').trim().split(/\s+/).filter(Boolean)
      if (!words.length) return text
      const pattern=new RegExp('('+words.map(w=>w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','ig')
      return text.split(pattern).map((part,i)=>words.some(w=>part.toLocaleLowerCase()===w.toLocaleLowerCase())?
        h('mark',{key:i},part):part)
    }
    let scrollStack=[]
    function enterDetail() {
      const node=document.querySelector('.asm')
      scrollStack.push(node?.scrollTop || 0)
      requestAnimationFrame(()=>{if(node)node.scrollTop=0})
    }
    function leaveDetail(action) {
      const node=document.querySelector('.asm'),top=scrollStack.pop() || 0
      action()
      requestAnimationFrame(()=>{if(node)node.scrollTop=top})
    }
    function Breadcrumb({back,label}) {
      return h('div',{className:'crumb'},button('← 返回',()=>leaveDetail(back)),h('span',null,'/'),h('strong',null,label))
    }
    function ExpandableQuote({text}) {
      const [expanded,setExpanded]=React.useState(false)
      const cleanText=clean(text)
      return h(F,null,h('p',{className:expanded?'':'clamp-6'},cleanText),
        cleanText.length>260 && button(expanded?'收起':'展开',()=>setExpanded(!expanded),{className:'link'}))
    }
    const route = args => api + '?' + new URLSearchParams(args)
    function pages(offset, step, set, more) {
      if (!offset && !more) return null
      return h('footer',{className:'row'},button('上一页',()=>set(offset-step),{disabled:!offset}),
        h('small',null,'第 '+(offset/step+1)+' 页'),button('下一页',()=>set(offset+step),{disabled:!more}))
    }
    function loading(state) {
      return state.error ? h('p',{role:'alert'},state.error) : h('p',{role:'status'},'正在读取本地索引…')
    }
    function StaleProgress({state}) {
      return state.pending && state.data ? h('div',{className:'progress','aria-label':'正在更新本地索引'}) : null
    }
    async function post(body) {
      const response=await fetch(api,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
      const result=await response.json()
      if (!response.ok) throw new Error(result.error || ('HTTP '+response.status))
      return result
    }
    function Reader({sid,back,frameworkNames,revision,backText='返回项目会话'}) {
      const [offset,setOffset]=React.useState(0)
      const [operationOffset,setOperationOffset]=React.useState(0)
      const [raw,setRaw]=React.useState(false)
      const [expandedOperation,setExpandedOperation]=React.useState(-1)
      const state=useLocalData(route({session:sid,offset}),revision)
      const operations=useLocalData(route({operations:sid,offset:operationOffset}),revision)
      const data=state.data
      return h(F,null,h(Breadcrumb,{back,label:'会话原文'}),h(StaleProgress,{state}),!data ? loading(state) : h(F,null,
        h('header',null,h('h1',null,data.title || '未命名会话'),h('small',null,frameworkNames[data.framework]+' · '+displayPath(data.cwd || '无工作目录'))),
        operations.data?.total>0 && h('details',null,
          h('summary',null,'工具操作（'+operations.data.total+' 条）'),
          operations.data.operations.map((op,i)=>h('div',{key:operationOffset+i,className:'op-row'},
            h('time',{title:op.time?stamp(op.time)+'（北京时间）':'时间未记录'},op.time?listStamp(op.time):'时间未记录'),
            h('span',{className:'badge framework',style:{'--hue':frameworkHue(data.framework)}},op.tool),
            op.target && button(op.target,()=>setExpandedOperation(expandedOperation===i?-1:i),
              {className:'op-target',title:op.target,'aria-expanded':expandedOperation===i}),
            op.reported_error===true && h('span',{className:'badge failure'},'失败'))),
          pages(operationOffset,20,setOperationOffset,operations.data.more)),
        h(SessionSegments,{sid,title:data.title,revision,frameworkNames}),
        button(raw?'阅读 Markdown':'查看 Markdown 源文',()=>setRaw(!raw),{'aria-pressed':raw,className:'markdown-toggle'}),
        ...data.turns.map((t,i)=>h('article',{key:t.reference,className:'turn '+(t.role==='user'?'user':'')},h('small',{className:'turn-label'},(offset+i+1)+' · '+({user:'用户',assistant:'Agent',document:'导出原文（未标注逐条角色）'}[t.role] || t.role)),
          raw ? h('pre',null,t.markdown) : h('div',{className:'markdown',dangerouslySetInnerHTML:{__html:t.html}}))),
        pages(offset,20,setOffset,data.more)))
    }
    function Project({project:p,back,categories,onSave,frameworkNames,revision}) {
      const [sid,setSid]=React.useState(null)
      const [offset,setOffset]=React.useState(0)
      const [label,setLabel]=React.useState(p.category)
      const [busy,setBusy]=React.useState(false)
      const [message,setMessage]=React.useState('')
      const state=useLocalData(route({framework:p.framework,project:p.project_key,offset}),revision)
      async function save() {
        setBusy(true); setMessage('')
        try {
          await post({op:'classify',framework:p.framework,project:p.project_key,label:label.trim()})
          onSave(label.trim()); setMessage('已保存')
        } catch(e) {setMessage('保存失败：'+e.message)} finally {setBusy(false)}
      }
      if (sid) return h(Reader,{sid,frameworkNames,revision,back:()=>setSid(null)})
      return h(F,null,h(Breadcrumb,{back,label:'项目详情'}),h(StaleProgress,{state}),h('header',null,h('h1',null,titleOf(p)),h('small',null,frameworkNames[p.framework]+' · '+displayPath(p.cwd || '无工作目录')+' · '+p.sessions+' 个会话')),
        h('section',null,h('p',null,p.category ? '已归类 · '+p.category+'（'+p.method+'）':'未归类'),
          h('div',{className:'row'},h('input',{'aria-label':'分类名称',placeholder:'填写分类名称，清空可移回未归类',list:'asm-labels',maxLength:80,value:label,onChange:e=>setLabel(e.target.value)}),
          h('datalist',{id:'asm-labels'},categories.map(c=>h('option',{key:c,value:c}))),button('保存分类',save,{disabled:busy}),h('small',{role:'status'},message))),
        !state.data ? loading(state) : h(F,null,...state.data.sessions.map(s=>h('article',{key:s.sid},
        button(s.title || '未命名会话',()=>{enterDetail();setSid(s.sid)},{className:'title',title:'打开 Markdown 对话全文'}),
          h('p',null,h('small',null,timeTag(s.updated))),s.request && h('p',{className:'snippet clamp-3'},h('strong',null,'最近的用户原话　'),clean(s.request)),
          s.reply && h('p',{className:'snippet clamp-3'},h('strong',null,'最近的 Agent 回复　'),clean(s.reply)))),pages(offset,12,setOffset,state.data.more)))
    }
    function ArchiveFolder({options,added}) {
      const [name,setName]=React.useState('')
      const [folder,setFolder]=React.useState('')
      const [msg,setMsg]=React.useState('')
      async function save(e) {
        e.preventDefault()
        try {
          const result=await post({op:'register_archive',name,folder})
          setMsg('已关联，刷新时会补读这个目录。');added(result.source)
        } catch(err) {setMsg(err.message)}
      }
      return h('details',null,h('summary',null,'添加其他客户端的 Markdown 导出目录'),
        h('form',{onSubmit:save},h('p',null,'选择专门存放会话导出的目录。每个 Markdown 文件作为一篇会话原文，包含子目录。'),
        h('div',{className:'row'},h('input',{value:name,onChange:e=>setName(e.target.value),placeholder:'客户端名称',required:true,list:'asm-sources'}),
        h('datalist',{id:'asm-sources'},options.map(n=>h('option',{key:n,value:n}))),
        h('input',{value:folder,onChange:e=>setFolder(e.target.value),placeholder:'本机导出目录的完整路径',required:true}),
        h('button',{type:'submit'},'关联目录')),msg && h('small',{role:'status'},msg)))
    }
    const sortOptions=[['relevance','相关度'],['newest','时间从新到旧'],['oldest','时间从旧到新']]
    function sortSelect(value,change,disabled=false) {
      return h('label',null,'排序 ',h('select',{value,disabled,onChange:e=>change(e.target.value)},sortOptions.map(([key,label])=>h('option',{key,value:key},label))))
    }
    const beijing=n=>new Date(n).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
    const roles={user:'用户',assistant:'助手',document:'导出原文'}
    function EvidenceDetail({item,revision,frameworkNames,back,backText}) {
      const state=useLocalData(route({evidence:item.reference,session:item.session}),revision)
      const e=state.data
      const mark=React.useRef(null)
      // Backend offsets count Unicode characters; JavaScript indexes UTF-16 code units.
      const start=e && !e.missing && item.offset ? Array.from(e.text).slice(0,item.offset).join('').length : 0
      const index=e && !e.missing ? e.text.indexOf(item.quote,start) : -1
      React.useEffect(()=>{if(index>=0) mark.current?.scrollIntoView({block:'center'})},[e,index])
      return h('section',null,h(Breadcrumb,{back,label:item.title || '会话原话'}),h(StaleProgress,{state}),
        state.error || !e ? loading(state) : e.missing ? h('p',{role:'alert'},'原消息已变化或移除。当时摘录：'+item.quote) :
        h(F,null,h('small',null,[frameworkNames[e.framework] || e.framework,roles[e.role],e.time?new Date(e.time).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+'（北京时间）':'时间未记录'].join(' · ')),
          e.previous && h('details',null,h('summary',null,'上一条发言 · '+roles[e.previous.role]),h('pre',null,e.previous.text)),
          h('pre',null,index<0 ? e.text : h(F,null,e.text.slice(0,index),h('mark',{ref:mark},item.quote),e.text.slice(index+item.quote.length))),
          e.following && h('details',null,h('summary',null,'下一条发言 · '+roles[e.following.role]),h('pre',null,e.following.text))))
    }
    function DailyReports({revision,frameworkNames,state}) {
      const [sort,setSort]=React.useState("relevance")
      const [selected,setSelected]=React.useState('')
      const [filter,setFilter]=React.useState('')
      const [input,setInput]=React.useState('')
      const [query,setQuery]=React.useState('')
      const [item,open]=React.useState(null)
      const list=state.data
      const day=selected || list?.days[0]?.day
      const info=list?.days.find(d=>d.day===day)
      const report=useLocalData(day ? route({report:day}) : null,info?.built)
      const vector=useLocalData(query ? route({vectors:query,sort}) : null,list?.days[0]?.built)
      function citation(f,i) {
        const name=frameworkNames[f.framework] || f.framework
        return h('article',{key:i,className:'citation-row'},h('div',{className:'digest-meta'},h('span',{className:'badge category'},f.kind),h('small',null,[f.day,roles[f.role],name,f.title].filter(Boolean).join(' · '))),
          h('p',{className:'snippet clamp-3'},clean(f.quote)),button('查看原话',()=>{enterDetail();open(f)},{className:'link'}))
      }
      if (item) return h(EvidenceDetail,{item,revision,frameworkNames,back:()=>open(null),backText:'返回晚间汇总'})
      if (!list || state.error) return loading(state)
      const groups=report.data?.reports.filter(g=>g.project.toLocaleLowerCase().includes(filter.toLocaleLowerCase())) || []
      return h('section',null,h('h2',null,'晚间汇总'),h(StaleProgress,{state}),
        
        list.schedule.running && h('p',{role:'status'},'后台正在整理会话与向量…'),
        list.schedule.error && h('p',{role:'alert'},'上次运行失败，将自动重试：'+list.schedule.error),
        h('form',{className:'row daily-search',onSubmit:e=>{e.preventDefault();setQuery(input.trim())}},h('label',null,'在日报中查找'),
          h('input',{type:'search',value:input,
          onChange:e=>{setInput(e.target.value);if (!e.target.value) setQuery('')},placeholder:'跨日报搜索项目讨论或结论'}),h('button',{type:'submit'},'查找摘录'),sortSelect(sort,setSort),
          query && button('返回日报',()=>{setInput('');setQuery('')})),
        query ? (vector.error || !vector.data ? loading(vector) : h(F,null,h('p',null,'相关原文 · '+vector.data.hits.length+' 条'),...vector.data.hits.map(citation))) :
        !day ? h('article',null,h('strong',null,'还没有已保存的日报'),h('p',null,'可手动刷新生成第一份，也可以等今晚自动汇总。')) :
        h(F,null,h('div',{className:'row'},h('label',null,'日报日期 ',button('←',()=>{const i=list.days.findIndex(d=>d.day===day);if(i<list.days.length-1)setSelected(list.days[i+1].day)},{'aria-label':'前一天'}),
          h('select',{value:day,onChange:e=>setSelected(e.target.value)},list.days.map(d=>h('option',{key:d.day,value:d.day},d.day))),
          button('→',()=>{const i=list.days.findIndex(d=>d.day===day);if(i>0)setSelected(list.days[i-1].day)},{'aria-label':'后一天'})),
          h('input',{type:'search',value:filter,onChange:e=>setFilter(e.target.value),placeholder:'筛选日报项目'})),
          report.data?.top_terms?.length>0 && h('div',{className:'row','aria-label':'当天高频词 Top 10'},
            h('strong',null,'当天高频词 Top 10'),
            ...report.data.top_terms.map(({term,count,sessions})=>button(h(F,null,term,h('small',null,count)),()=>{
              setInput(term);setQuery(term)
            },{key:term,title:'出现于 '+sessions+' 个会话',className:'term-chip','aria-pressed':query===term,
              style:{'--chip-size':(13*(1.15-report.data.top_terms.findIndex(x=>x.term===term)*.015))+'px'}}))),
          h('div',{className:'metrics'},[[info.projects,'个项目'],[info.messages,'条原话'],[info.vectors,'个索引片段']].map(([value,label])=>h('div',{key:label},h('strong',null,Number(value).toLocaleString()),h('span',null,label)))),
          h('p',{className:'cutoff'},'本日报内容截止 '+beijing(Math.min(Date.parse(info.built),Date.parse(day+'T23:59:59.999+08:00')))+'（北京时间）'),
          info.partial===1 && h('p',{role:'alert'},'部分来源读取失败，后台会重试。'),
          report.data && h('details',null,h('summary',null,'扫描范围与时间依据'),
            h('p',null,'按消息发生时间分日，整篇 Markdown 按文件更新时间列出。'+(list.undated==null?'':'另有 '+list.undated+' 条原文缺少时间。')),
            ...Object.entries(report.data.coverage).filter(([,v])=>typeof v==='string').map(([k,v])=>h('p',{key:k},(frameworkNames[k] || k)+' · '+v))),
          report.error || !report.data ? loading(report) : !groups.length ? h('p',null,filter?'没有匹配的项目。':'当天没有可归入此日期的会话原文。') :
          groups.map((g,i)=>h('details',{className:'digest',key:g.project+'-'+(g.findings[0]?.session || '')},h('summary',null,
            h('div',{className:'result-head'},h('span',{className:'disclosure','aria-hidden':true},'▸'),h('strong',{className:'project-name',title:displayPath(g.project)},displayProject(g.project))),
            h('div',{className:'digest-meta'},h('small',null,g.sessions+' 个会话 · '+g.messages+' 条原文'),
              ...g.sources.map(k=>h('span',{key:k,className:'badge framework',style:{'--hue':frameworkHue(k)}},frameworkNames[k] || k))),
            g.findings[0] && h('p',{className:'digest-preview clamp-2'},clean(g.findings[0].kind+' · '+g.findings[0].quote))),
            g.findings.length ? g.findings.map((f,i)=>citation(f,i)) : h('p',null,'没有可摘录的正文句子。')))))
    }


    function SessionSegments({sid,title,query='',revision,frameworkNames}) {
      const [expanded,expand]=React.useState(false)
      const [byTopic,rank]=React.useState(Boolean(query))
      const [offset,page]=React.useState(0)
      const [item,open]=React.useState(null)
      const [chosen,setChosen]=React.useState([])
      const [notice,setNotice]=React.useState('')
      const [copyText,setCopyText]=React.useState('')
      function toggle(hit) {
        setChosen(old=>old.some(x=>x.slot===hit.slot)?old.filter(x=>x.slot!==hit.slot):[...old,hit])
        setNotice('');setCopyText('')
      }
      async function copy() {
        const ordered=[...chosen].sort((a,b)=>a.slot-b.slot)
        const blocks=ordered.map(hit=>{
          const where=hit.reference?'第 '+hit.turn+' 条发言 · '+roles[hit.role]:'会话标题'
          const ref=hit.reference?' · '+hit.reference+' · 字符偏移 '+hit.offset:''
          return '第 '+(hit.slot+1)+' 段 · '+where+ref+'\n\n'+hit.quote.split('\n').map(line=>'> '+line).join('\n')
        })
        const text=['# '+(title || sid),'会话 '+sid,...blocks].join('\n\n')
        try {await navigator.clipboard.writeText(text);setNotice('已复制 '+ordered.length+' 段原话');setCopyText('')}
        catch {setCopyText(text);setNotice('请在下方文本框中复制选段')}
      }
      const state=useLocalData(expanded?route({segments:sid,q:byTopic?query:'',offset}):null,revision)
      if (item) return h(EvidenceDetail,{item,revision,frameworkNames,back:()=>open(null),backText:'返回会话分段'})
      return h('div',{className:'locations'},h(StaleProgress,{state}),button(expanded?'收起全部分段':'浏览全部分段',()=>expand(!expanded),{'aria-expanded':expanded}),
        expanded && (state.error || !state.data ? loading(state) : h(F,null,
          !state.data.total ? h('p',{className:'muted'},'此会话尚未完成全文分段索引') : h(F,null,
          h('div',{className:'row'},h('strong',null,'共 '+state.data.total+' 段'),
            query && h('select',{'aria-label':'分段排序',value:byTopic?'topic':'original',onChange:e=>{rank(e.target.value==='topic');page(0)}},
              h('option',{value:'topic'},'语义相关度'),h('option',{value:'original'},'原文顺序'))),
          chosen.length>0 && h('div',{className:'row'},button('复制所选原话（'+chosen.length+'）',copy),
            button('清空选择',()=>{setChosen([]);setCopyText('');setNotice('')})),
          notice && h('small',{role:'status'},notice),copyText && h('textarea',{readOnly:true,value:copyText,'aria-label':'所选原话'}),
          state.data.error && h('small',{role:'status'},state.data.error),
          state.data.hits.map(hit=>h('div',{key:hit.slot,className:'passage'},
            h('label',null,h('input',{type:'checkbox',checked:chosen.some(x=>x.slot===hit.slot),onChange:()=>toggle(hit),'aria-label':'选择第 '+(hit.slot+1)+' 段'})),
            hit.reference && button(h(F,null,h('small',{className:'meta'},'第 '+hit.turn+' 条发言 · '+roles[hit.role]+(hit.time?' · '+listStamp(hit.time):'')),h('span',null,clean(hit.quote))),
              ()=>{enterDetail();open({...hit,session:sid,title})},{className:'passage-row'}),
            !hit.reference && h('span',null,clean(hit.quote)))),
          pages(offset,12,page,offset+12<state.data.total)))))
    }

    function HitPositions({session,query,revision,frameworkNames}) {
      const [expanded,expand]=React.useState(false)
      const [offset,setOffset]=React.useState(0)
      const [item,open]=React.useState(null)
      const state=useLocalData(expanded?route({locations:query,session:session.session,offset}):null,revision)
      if (item) return h(EvidenceDetail,{item,revision,frameworkNames,back:()=>open(null),backText:'返回命中位置'})
      return h('div',{className:'locations'},h(StaleProgress,{state}),button(expanded?'收起命中位置':'展开命中位置',()=>expand(!expanded),{'aria-expanded':expanded}),
        expanded && (state.error || !state.data ? loading(state) : h(F,null,h('small',{role:'status'},' 共 '+state.data.total+' 处'),
          state.data.hits.map((hit,i)=>h('button',{className:'passage-row',key:i,type:'button',
            onClick:()=>{enterDetail();open({...hit,session:session.session,title:session.title})}},
            h('small',{className:'meta'},(hit.field==='message'?'第 '+hit.number+' 条发言 · '+roles[hit.role]:hit.field==='title'?'会话标题':'工作目录')+' · 第 '+hit.line+' 行'+(hit.time?' · '+listStamp(hit.time):'')),
            h('span',{className:'clamp-3'},highlighted(hit.before+hit.quote+hit.after,query)))),
          pages(offset,12,setOffset,offset+12<state.data.total))))
    }

    function SessionFinder({frameworkNames,availableFrameworks,revision,compare=false,children}) {
      const [input,setInput]=React.useState('')
      const [query,setQuery]=React.useState('')
      const [hits,setHits]=React.useState(null)
      const [sort,setSort]=React.useState('relevance')
      const [source,setSource]=React.useState('')
      const [offset,setOffset]=React.useState(0)
      const [sid,setSid]=React.useState(null)
      const [picked,setPicked]=React.useState([])
      const [report,setReport]=React.useState(null)
      const [item,open]=React.useState(null)
      const [busy,setBusy]=React.useState(false)
      const [error,setError]=React.useState('')
      async function request(action) {
        setBusy(true);setError('')
        try {await action()} catch(err){setError(err.message)} finally{setBusy(false)}
      }
      function search(key=input.trim(),order=sort,pos=0,framework=source) {
        if (!key) return
        request(async()=>{
          const result=await post({op:'pair_search',query:key,sort:order,offset:pos,grouped:true,
            ...(framework?{framework}:{})})
          setHits(result);setQuery(key);setSort(order);setOffset(pos);setSource(framework)
        })
      }
      function toggle(row) {
        setPicked(old=>old.some(c=>c.session===row.session) ? old.filter(c=>c.session!==row.session) : [...old,row].slice(0,2))
      }
      async function loadPair(a,b,key) {
        const value=await post({op:'pair_compare',a,b,query:key})
        enterDetail();setReport(value);open(null)
      }
      function latest() {
        request(async()=>{
          const pair=await post({op:'latest_pair'})
          if (!pair.a) throw new Error('还没有在聊天中完成的双会话比较。')
          await loadPair(pair.a,pair.b,pair.query)
        })
      }
      function citation(c,label,index=0) {
        if (!c) return h('small',null,'缺少可对齐的原话')
        return h('div',{className:'cmp-cite',key:[label,c.side,c.reference,c.offset,index].join('|')},
          h('small',null,[label || c.side,roles[c.role],c.time?listStamp(c.time):'时间未记录'].join(' · ')),
          h(ExpandableQuote,{text:c.quote+(c.clipped?'…':'')}),button('查看 '+c.side+' 原话',()=>{enterDetail();open(c)},{className:'link'}))
      }
      if (sid) return h(Reader,{sid,back:()=>setSid(null),frameworkNames,revision,backText:'返回检索结果'})
      if (item) return h(EvidenceDetail,{item,revision,frameworkNames,back:()=>open(null),backText:compare?'返回方案比较':'返回检索结果'})
      if (report) return h('section',null,h(Breadcrumb,{back:()=>setReport(null),label:'方案比较报告'}),h('h2',null,'两段会话的比较'),
        h('div',{className:'cmp-grid'},report.sessions.map(s=>h('div',{key:s.side},h('strong',{className:'cmp-title'},s.side+' · '+clean(s.title || '未命名会话')),
          h('small',{className:'path',title:displayPath(s.project)},s.framework+' · '+(displayPath(s.project) || '工作目录未知'))))),
        h('h2',null,'用户是否调整了条件'),
        report.change_count>report.changes.length && h('small',null,'共识别 '+report.change_count+' 条调整线索，本页选列 '+report.changes.length+' 条。'),
        report.changes.length ? report.changes.map((change,i)=>h('article',{key:[change.status,change.before?.reference,change.after?.reference,i].join('|')},h('strong',null,change.status),change.values?.length>0 && h('p',null,change.values.join(' · ')),
          h('div',{className:'cmp-grid'},citation(change.before,'此前相关原话 · '+(change.before?.side || ''),i+'a'),citation(change.after,'后续原话 · '+(change.after?.side || ''),i+'b')))) :
          h('p',null,'这两段记录中未识别到明确的用户调整。缺时间或只有助手转述时，请结合原话判断。'),
        report.sections.filter(section=>section.rows.length || !['未标注角色的材料','其他相关原话'].includes(section.name)).map(section=>
          h('section',{key:section.name},h('h2',null,section.name),
            section.name==='理由与验证记录' && h('small',null,'这里列出会话中陈述的理由、日志或测试结果，保留发言人。'),
            section.rows.length ? section.rows.map((row,i)=>h('article',{key:[section.name,row.topic,row.a?.reference,row.b?.reference,i].join('|')},h('strong',null,row.topic+' · '+row.status),
              h('div',{className:'cmp-grid'},citation(row.a,undefined,i+'a'),citation(row.b,undefined,i+'b')))) : h('p',null,'两侧均缺少可识别的相关原话。'))))
      function member(c,grouped=false) {
        const label=grouped?(c.updated?listStamp(c.updated):'时间未知')+' · '+c.session.slice(-8):(c.title || c.session)
        const has=picked.some(x=>x.session===c.session)
        return h('div',{key:c.session,className:grouped?'member':undefined},
          compare ? h('label',null,h('input',{type:'checkbox',checked:has,disabled:busy || (!has && picked.length===2),onChange:()=>toggle(c)}),' '+label) :
            h(F,null,h('div',{className:'result-head'},h('strong',{className:'project-name'},displayProject(c.project)),
              h('span',{className:'badge framework',style:{'--hue':frameworkHue(c.framework)}},frameworkNames[c.framework] || c.framework),
              c.updated && timeTag(c.updated)),
              c.project && h('small',{className:'path',title:displayPath(c.project)},displayPath(c.project)),
              button(clean(label),()=>{enterDetail();setSid(c.session)},{className:'title clamp-2',title:'打开此会话全文'})),
          c.matched.length>0 && h('small',{className:'match'},'匹配主题 · '+c.matched.join('、')),
          c.hit && h('p',{className:'snippet clamp-3'},highlighted(c.hit.quote,query)),
          c.semantic && h('p',{className:'snippet clamp-3'},h('strong',null,'语义相关 · '+(roles[c.semantic.role] || '标题')),highlighted(c.semantic.quote,query)),
          h('div',{className:'result-actions'},c.hit && button('查看命中原话',()=>{enterDetail();open({...c.hit,session:c.session,title:c.title})},{className:'link'}),
            h(SessionSegments,{key:JSON.stringify(['segments',c.session,query]),sid:c.session,title:c.title,query,revision,frameworkNames}),
            c.matched.length>0 && h(HitPositions,{key:JSON.stringify([c.session,query]),session:c,query,revision,frameworkNames}))
        )
      }
      return h(F,null,h('section',{className:'finder'},compare && h('h2',null,'比较方案'),
        h('form',{className:'row',onSubmit:e=>{e.preventDefault();search()}},h('input',{type:'search',value:input,disabled:busy,onChange:e=>setInput(e.target.value),
          placeholder:'⌕  搜索全部会话','aria-label':'会话全文关键词',onKeyDown:e=>{if(e.key==='Escape'){setInput('');setQuery('');setHits(null)}}}),h('button',{type:'submit',disabled:busy || !input.trim()},compare?'搜索候选':'搜索会话'),
          sortSelect(sort,v=>hits?search(query,v):setSort(v),busy),
          h('label',null,'来源 ',h('select',{value:source,disabled:busy,onChange:e=>{
            const value=e.target.value
            setSource(value)
            if (hits) search(query,sort,0,value)
          }},h('option',{value:''},'全部来源'),...(availableFrameworks || []).map(f=>
            h('option',{key:f,value:f},frameworkNames[f] || f)))),
          hits && button('清除检索',()=>{setInput('');setQuery('');setHits(null)},{disabled:busy})),
        compare && h('div',{className:'row'},button('比较所选会话',()=>request(()=>loadPair(picked[0].session,picked[1].session,query)),{disabled:busy || picked.length!==2}),
          button('打开最近一次聊天比较',latest,{disabled:busy}),h('small',null,'已选 '+picked.length+' / 2')),
        ...picked.map((c,i)=>h('div',{key:'picked-'+c.session},button((i?'B':'A')+' · '+clean(c.title || c.session)+' ×',()=>toggle(c),{disabled:busy,title:'移除此会话'}))),
        busy && h('div',{className:'progress','aria-label':'正在检索本地索引'}),
        error && h('p',{role:'alert'},error),
        hits?.semantic_error && h('small',{role:'status'},'使用关键词检索 · '+hits.semantic_error),
        hits && h('p',{role:'status'},'「'+query+'」 · '+hits.total+' 个条目 · '+hits.sessions+' 个会话'),
        !hits && busy && h('div',null,h('div',{className:'skeleton'}),h('div',{className:'skeleton'}),h('div',{className:'skeleton'})),
        h('div',{className:'results'+(busy?' pending':'')},...(hits?.candidates || []).map(c=>h('article',{key:'candidate-'+c.session,className:'result-card'},c.others?.length ? h(F,null,
          h('div',{className:'result-head'},h('strong',{className:'project-name'},displayProject(c.project)),
            h('span',{className:'badge framework',style:{'--hue':frameworkHue(c.framework)}},frameworkNames[c.framework] || c.framework),
            c.updated && timeTag(c.updated)),
          c.project && h('small',{className:'path',title:displayPath(c.project)},displayPath(c.project)),
          h('p',{className:'title clamp-2'},clean(c.title)),
          member(c,true),h('details',null,h('summary',null,'同目录、标题显示相同的其他会话（'+c.others.length+'）'),c.others.map(row=>member(row,true)))) :
          compare ? h(F,null,h('div',{className:'result-head'},h('strong',{className:'project-name'},displayProject(c.project)),
            h('span',{className:'badge framework',style:{'--hue':frameworkHue(c.framework)}},frameworkNames[c.framework] || c.framework),
            c.updated && timeTag(c.updated)),c.project && h('small',{className:'path',title:displayPath(c.project)},displayPath(c.project)),
            h('p',{className:'title clamp-2'},clean(c.title)),member(c)) : member(c)))),
        hits && !busy && pages(offset,15,n=>search(query,sort,n),offset+15<hits.total)),!hits && children)
    }

    function Panel() {
      const [view,setView]=React.useState('daily')
      const [revision,refresh]=React.useReducer(n=>n+1,0)
      const reports=useLocalData(route({reports:1}),revision)
      const overview=useLocalData(api,revision)
      const [selected,select]=React.useState(null)
      const [source,setSource]=React.useState('')
      const [status,setStatus]=React.useState('')
      const [category,setCategory]=React.useState('')
      const [query,setQuery]=React.useState('')
      const [offset,setOffset]=React.useState(0)
      const [busy,setBusy]=React.useState(false)
      const [message,setMessage]=React.useState('')
      React.useEffect(()=>{
        const onKey=e=>{
          if(e.key!=='/' || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '') || document.activeElement?.isContentEditable)return
          const input=document.querySelector('.asm .finder input[type=search]')
          if(input){e.preventDefault();input.focus()}
        }
        document.addEventListener('keydown',onKey)
        return ()=>document.removeEventListener('keydown',onKey)
      },[])
      async function scan() {
        setBusy(true);setMessage('正在扫描本地来源，当前仍显示上次汇总。')
        try {
          const result=await post({op:'manual_refresh'})
          setMessage(result.minilm?.error?'日报已保存，语义索引待更新：'+result.minilm.error:result.partial?'汇总已保存，部分来源读取失败。':'已保存最新汇总。');refresh()
        } catch(e){setMessage('刷新失败：'+e.message)} finally {setBusy(false)}
      }
      const frameworkNames=overview.data?.frameworks || reports.data?.frameworks || {}
      const projects=overview.data?.projects || []
      const availableFrameworks=[...new Set(projects.map(p=>p.framework))].sort()
      const categories=Array.from(new Set(projects.map(p=>p.category).filter(Boolean))).sort((a,b)=>a.localeCompare(b,'zh-CN'))
      const scoped=projects.filter(p=>!source || p.framework===source)
      const classified=scoped.filter(p=>p.category).length
      const keyword=query.trim().toLocaleLowerCase()
      const found=scoped.filter(p=>(!status || (status==='done')===!!p.category) && (!category || category===p.category) &&
        [p.cwd,p.title,p.category,p.project_key].some(v=>(v || '').toLocaleLowerCase().includes(keyword)))
      function field(set,value) {set(value);setOffset(0)}
      function update() {refresh()}
      async function importFiles(e) {
        const files=Array.from(e.target.files);e.target.value=''
        if (!files.length) return
        let updated=0,unchanged=0
        setBusy(true);setMessage('正在导入…')
        try {
          for (const file of files) {
            const data=JSON.parse((await file.text()).replace(/^\uFEFF/,''))
            const chats=Array.isArray(data)?data:[data]
            if (!chats.length) throw new Error('文件中没有会话')
            for (const chat of chats) {
              const result=await post({op:'import_chatgpt',payload:chat})
              updated+=result.updated;unchanged+=result.unchanged
            }
          }
          setSource('chatgpt');setStatus('');setCategory('');setQuery('')
          setMessage('导入完成，新增或更新 '+updated+' 个会话，已有 '+unchanged+' 个。')
        } catch(err) {setMessage('导入中断，已更新 '+updated+' 个，已有 '+unchanged+' 个。'+err.message)} finally {setBusy(false);if(updated || unchanged) await scan()}
      }
      const pos=Math.min(offset,Math.max(0,Math.floor((found.length-1)/20)*20))
      const active=selected && projects.find(p=>p.framework===selected.framework && p.project_key===selected.project_key)
      return h('main',{className:'asm'},h('style',null,style),h('div',{className:'column'},
        h('header',{className:'appbar'},h('h1',null,'会话汇总'),
          reports.data?.days?.[0] && h('small',{className:'cutoff'},'日报截止 '+listStamp(Math.min(Date.parse(reports.data.days[0].built),Date.parse(reports.data.days[0].day+'T23:00:00+08:00')))),
          reports.data?.minilm && h('small',{className:'status',title:'MiniLM 全文分段 · '+reports.data.minilm.indexed+' / '+reports.data.minilm.total+' 个会话 · '+reports.data.minilm.segments.toLocaleString()+' 段'},
            'MiniLM '+reports.data.minilm.indexed+' / '+reports.data.minilm.total+' 个会话'),
          button(h(F,null,busy&&h('i',{className:'spinner','aria-hidden':true}),' 手动刷新'),scan,{disabled:busy,className:'refresh',title:'每日 '+String(reports.data?.schedule.hour ?? 23).padStart(2,'0')+':00 北京时间自动汇总'})),
        message && h('p',{role:'status'},message),
        overview.error && overview.data && h('p',{role:'alert'},'读取失败：'+overview.error),
        h('nav',{className:'tabs','aria-label':'汇总视图'},[['daily','晚间汇总'],['sessions','项目分类'],['compare','比较方案']].map(([key,label])=>
          button(label,()=>setView(key),{key,'aria-pressed':view===key}))),
        view!=='sessions' ? h(SessionFinder,{key:view,revision,frameworkNames,availableFrameworks,compare:view==='compare'},
          view==='daily' && h(DailyReports,{revision,frameworkNames,state:reports})) : selected ? (active ? h(Project,{project:active,frameworkNames,revision:overview.completed,back:()=>select(null),categories,onSave:update}) :
          h(F,null,h(Breadcrumb,{back:()=>select(null),label:'项目详情'}),h('p',null,'此项目已从当前索引移除。'))) :
        h(F,null,
          h('details',null,h('summary',null,'导入 ChatGPT 会话'),h('p',null,'选择从 ChatGPT 导出并解压的 conversations.json 或会话分卷。文件仅在本机处理。'),
            h('input',{type:'file',accept:'.json',multiple:true,disabled:busy,onChange:importFiles,'aria-label':'选择 ChatGPT 导出文件'})),
          h(ArchiveFolder,{options:[...new Set(Object.values({...frameworkNames,...overview.data?.detected}))],added:id=>{setSource(id);setStatus('');setCategory('');setQuery('');scan()}}),

          !overview.data ? loading(overview) : h(F,null,
            h('h2',null,'来源'),h('section',{className:'row'},['',...Object.keys(frameworkNames)].map(f=>
              button(h(F,null,frameworkNames[f] || '全部来源',h('small',{className:'count'},projects.filter(p=>!f || p.framework===f).reduce((sum,p)=>sum+p.sessions,0)),
                ),()=>{field(setSource,f);setCategory('')},{key:f,'aria-pressed':f===source,className:'source-chip'}))),
            h('details',null,h('summary',null,'来源读取状态与待接入客户端'),Object.entries({...frameworkNames,...overview.data.detected}).map(([id,name])=>h('p',{key:id},name+' · '+(overview.data.coverage[id] || '待下次汇总更新')))),
            source && h('p',null,frameworkNames[source]+' · '+(overview.data.coverage[source] || '待下次汇总更新')),
            overview.data.coverage.unreadable_files ? h('p',null,'有 '+overview.data.coverage.unreadable_files+' 个 Harness 日志暂时无法读取。') : null,
            h('h2',null,'项目分类'),h('section',{className:'row'},[['','全部',scoped.length],['done','已归类',classified],['open','未归类',scoped.length-classified]].map(([v,l,n])=>
              button(l+' '+n,()=>{field(setStatus,v);setCategory('')},{key:v,'aria-pressed':status===v})),
              status!=='open' && h('select',{'aria-label':'按分类筛选',value:category,onChange:e=>field(setCategory,e.target.value)},h('option',{value:''},'所有分类名称'),
                [...new Set(scoped.map(p=>p.category).filter(Boolean))].sort().map(c=>h('option',{key:c},c)))),
            h('div',{className:'row'},h('input',{type:'search',placeholder:'搜索项目名、目录或分类',value:query,onChange:e=>field(setQuery,e.target.value)}),
              h('small',{role:'status'},found.length+' 个项目 · '+found.reduce((a,p)=>a+p.sessions,0)+' 个会话')),
            ...found.slice(pos,pos+20).map(p=>h('button',{key:JSON.stringify([p.framework,p.project_key]),type:'button',className:'project-row',
              onClick:()=>{enterDetail();select(p)}},
              h('span',{className:'result-head'},h('strong',{className:'project-name'},displayProject(p.cwd || p.title)),
                h('span',{className:'badge framework',style:{'--hue':frameworkHue(p.framework)}},frameworkNames[p.framework] || p.framework),
                h('span',{className:'badge category'},p.category?'已归类 / '+p.category:'未归类')),
              h('small',{className:'path',title:displayPath(p.cwd || '')},displayPath(p.cwd || '无工作目录')),
              h('small',{className:'count'},p.sessions+' 个会话 · ',timeTag(p.updated)))),
            !found.length && h('p',null,source==='chatgpt' && !scoped.length ? '选择上方“导入 ChatGPT 会话”可添加本地记录。' : '没有符合当前筛选条件的项目。'),
            pages(pos,20,setOffset,pos+20<found.length)))))
    }

    function apply(ctx) {
      ctx.slots.inject('main', () => ctx.slots.register({ name:'main',key:panelId }, Panel))
      ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
        name:'sidebar.panellist',id:panelId,order:20,label:'会话汇总'
      }, Icon))
    }
    return { inject:['slots'], apply }
  }
})
