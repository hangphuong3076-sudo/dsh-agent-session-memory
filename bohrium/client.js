// 由 scripts/build_client.py 生成。请修改 ui/panel.js 或 bohrium/shell.js 后重新生成，不要直接编辑本文件。
;(() => {
// 会话汇总 · the panel shared by every host. No imports, no JSX: scripts/build_client.py joins this file
// with ui/dsh.js or bohrium/shell.js. The shell passes React, request() and whatever the host can do.
function createSessionMemoryUI(options) {
  const React=options.React
  const h=React.createElement
  const F=React.Fragment
  const NONE=Object.freeze({}),LIST=Object.freeze([])
  const NO_BASKET=Object.freeze({sessions:LIST,passages:LIST})
  const NO_FILTERS=Object.freeze({frameworks:LIST,groups:LIST,time:'',from:'',to:''})
  const DAY=86400000,PAGE=15
  const roles={user:'用户',assistant:'助手',document:'导出原文'}

  // ---- text and time ----------------------------------------------------------------------------

  // Backend offsets count Unicode characters; JavaScript indexes UTF-16 code units.
  function codeUnits(text,points,from=0) {
    let i=from
    for(;points>0 && i<text.length;points--) i+=text.codePointAt(i)>0xffff?2:1
    return i
  }
  function splitAt(text,offset,length) {
    const start=codeUnits(text,offset),end=codeUnits(text,length,start)
    return [text.slice(0,start),text.slice(start,end),text.slice(end)]
  }
  function pointCount(text) {
    let n=0
    for(const _ of text) n++
    return n
  }
  const clean = value => String(value || '').replace(/\\(?=[^A-Za-z0-9])/g,'').replace(/(\*\*|__|`)/g,'')
    .replace(/(^|\n|\s)#{1,6}\s+/g,'$1').replace(/(^|\n)\s*>\s+/g,'$1').replace(/\s+/g,' ').trim()
  // Odd positions of the result are the matches. Longer words go first so that they are not cut short.
  function highlightParts(text,query) {
    const words=[...new Set(String(query || '').trim().split(/\s+/).filter(Boolean))].sort((a,b)=>b.length-a.length)
    return words.length ? text.split(new RegExp('('+words.map(w=>w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','i')) : [text]
  }
  const displayPath = value => String(value || '').replace(/^\\\\\?\\/, '')
  const folderName = value => displayPath(value).replace(/^folder:/,'').replace(/[\\/]+$/,'').split(/[\\/]/).filter(Boolean).pop() || ''
  const displayProject = value => folderName(value) || value || '未命名项目'
  const stamp = n => new Date(n).toLocaleString('zh-CN', { hour12: false, timeZone:'Asia/Shanghai' })
  const listStamp = n => {
    const d=new Date(n), year=d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric'})
    const current=new Date().toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric'})
    const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(d)
    const v=Object.fromEntries(parts.map(x=>[x.type,x.value]))
    return year===current ? `${v.month}/${v.day} ${v.hour}:${v.minute}` : `${v.year}/${v.month}/${v.day} ${v.hour}:${v.minute}`
  }
  const when = n => n ? listStamp(n) : '时间未记录'

  // ---- filters ----------------------------------------------------------------------------------

  const beijingDay = ms => new Date(ms+8*3600000).toISOString().slice(0,10)
  const dayStart = day => Date.parse(day+'T00:00:00+08:00')
  function timeRange({time,from,to},now=Date.now()) {
    if (time==='7' || time==='30') return {since:dayStart(beijingDay(now))-(time-1)*DAY}
    if (time!=='custom') return {}
    let [a,b]=[dayStart(from),dayStart(to)]   // NaN while a date is still empty
    if (a>b) [a,b]=[b,a]
    return {...(a>=0?{since:a}:{}),...(b>=0?{until:b+DAY-1}:{})}
  }
  function scopeOf(filters,now) {
    const groups=filters.groups.filter(g=>g.id).map(g=>g.id),cwd=filters.groups.filter(g=>!g.id && g.path).map(g=>g.path)
    return {...(filters.frameworks.length?{frameworks:[...filters.frameworks].sort()}:{}),
      ...(groups.length?{groups}:{}),...(cwd.length?{cwd}:{}),...timeRange(filters,now)}
  }
  function filterChips(filters,names=NONE,now) {
    const without=(list,item)=>list.filter(x=>x!==item)
    const {since,until}=timeRange(filters,now),year=beijingDay(now ?? Date.now()).slice(0,5)
    const slash=n=>beijingDay(n).replace(year,'').replaceAll('-','/')
    const range=filters.time!=='custom'?'近 '+filters.time+' 天':(since?slash(since):'最早')+' – '+(until?slash(until):'今天')
    return [...filters.frameworks.map(f=>({key:'f:'+f,text:names[f] || f,patch:{frameworks:without(filters.frameworks,f)}})),
      ...filters.groups.filter(g=>!g.here).map(g=>({key:'g:'+(g.id || g.path),text:g.label,path:g.path,patch:{groups:without(filters.groups,g)}})),
      ...(filters.time && (since || until)?[{key:'time',text:range,patch:{time:'',from:'',to:''}}]:[])]
  }
  const pathKey = path => path.replace(/[\\/]+/g,'/').replace(/\/$/,'').toLowerCase()
  // The group of a repository is its root, while a session may have worked in a folder below it.
  function projectOf(group,cwd) {
    const path=displayPath(cwd)
    if (group?.startsWith('label:')) return {id:group,path,label:group.slice(6)}
    const root=group?.startsWith('path:')?group.slice(5):'',whole=root && pathKey(path).startsWith(pathKey(root))?path.slice(0,root.length):path
    return {id:group || '',path:whole,label:displayProject(whole)}
  }
  const sameProject = (a,b) => a.id && b.id?a.id===b.id:pathKey(a.path)===pathKey(b.path)
  // One entry per project of the index. Equal names stay apart because the key is the group or the full path.
  function projectGroups(projects) {
    const groups=new Map()
    for (const p of projects) {
      const manual=p.method==='手动归类' && p.category
      if (!manual && !p.cwd) continue
      const project=projectOf(p.group || (manual?'label:'+p.category:''),p.cwd),key=project.id || pathKey(project.path),known=groups.get(key)
      if (known) known.sessions+=p.sessions
      else groups.set(key,{...project,sessions:p.sessions})
    }
    return [...groups.values()]
  }

  // ---- index state ------------------------------------------------------------------------------

  function indexLine(index,names=NONE,waiting=false) {
    const run=index?.running
    if (run || waiting) {
      const label=run?.phase==='vectors'?'语义索引':run?.phase==='daily'?'整理日报':names[run?.source] || folderName(run?.source)
      const unit=run?.unit==='conversation'?' 个会话':''
      return {state:'updating',done:run?.total>0?run.done/run.total:null,
        text:['正在更新',[label,run?.total>0 && run.done+'/'+run.total+unit].filter(Boolean).join(' ')].filter(Boolean).join(' · ')}
    }
    if (!index) return {state:'unknown',text:'正在读取索引状态…'}
    if (index.state==='not_built') return {state:'not_built',text:'未建立索引'}
    const failed=index.failed?.length,pending=index.pending?.length
    if (failed || pending) return {state:'partial',text:[failed && failed+' 个来源没有读到',pending && pending+' 个来源等待读取'].filter(Boolean).join(' · ')}
    return {state:'ready',text:index.last_success?'最近更新 '+listStamp(index.last_success):'索引已建立'}
  }

  function rangeBarState(index) {
    const days=index?.range?.days
    return {days,buttons:[30,90,0].map(value=>({days:value,active:days===value})),
      current:Number.isInteger(days) && ![0,30,90].includes(days)?`当前最近 ${days} 天`:'',
      older:index?.range?.older || 0}
  }
  function rangeName(days) {
    return days===0?'全部历史':Number.isInteger(days)?`最近 ${days} 天`:'当前索引范围'
  }
  function modelButtonState(status,enabled) {
    const model=status?.model || NONE,install=model.install || NONE,state=install.state
    if (!enabled || status?.model_mode==='keyword') return {visible:false}
    if (model.ready===true) return {visible:true,label:'语义检索已就绪',disabled:true}
    if (state==='downloading') return {visible:true,label:`正在下载 ${Math.min(99,Math.max(0,Number(install.percent)||0))}%`,disabled:true,busy:true}
    if (state==='starting') return {visible:true,label:'正在准备下载…',disabled:true,busy:true}
    if (['installing','verifying'].includes(state)) {
      const elapsed=install.updatedAt?Math.max(0,Math.floor((Date.now()-install.updatedAt)/1000)):0
      const step=state==='verifying'?(model.bundled?'正在验证语义模型':'正在检查推理组件'):install.message?.includes('运行环境')?'正在准备运行环境':'正在安装推理组件'
      return {visible:true,label:step+(elapsed?' · '+elapsed+' 秒':'…'),disabled:true,busy:true,
        note:state==='installing' && step==='正在安装推理组件'
          ? (install.message?.split(' · ')[1] || '模型已下载')+'。3 分钟无下载进展会停止，最长 10 分钟。可以照常搜索。'
          : '可以照常搜索'}
    }
    const reason=state==='failed'?(install.message || model.reason || '下载失败，请重试。'):''
    const cached=model.missing?.length===0 && model.invalid?.length===0
    return {visible:true,label:cached?(model.bundled?'重新验证模型':'重试安装'):reason?'重试下载':'下载语义模型 (135 MB)',disabled:false,reason}
  }

  // ---- index management -------------------------------------------------------------------------
  // Everything about the four local resources: scanned sources, the keyword index, the semantic
  // vectors and the optional personal vocabulary. Missing fields from an older backend stay readable.
  const bytesLabel = n => {
    const value=Number(n)||0
    return value>=1048576 ? (value/1048576).toFixed(1)+' MB' : value>=1024 ? Math.round(value/1024)+' KB' : value+' B'
  }
  function vocabFacts(vocab) {
    if (!vocab || typeof vocab!=='object') return null
    const stats=vocab.stats && typeof vocab.stats==='object' ? vocab.stats : vocab
    const number=key=>stats[key]!==undefined && stats[key]!==null && Number.isFinite(Number(stats[key])) ? Number(stats[key]) : null
    return {pending:number('candidate_terms'),confirmed:number('confirmed_terms'),relations:number('pending_relations'),sessions:number('sessions')}
  }
  const installingModel = model => !!model?.install && ['starting','downloading','installing','verifying'].includes(model.install.state)
  function manageState(status) {
    const s=status||NONE,index=s.index||NONE,vectors=s.vectors||NONE,model=s.model||NONE
    const docs=Number(index.documents ?? s.keyword?.sessions ?? 0)||0
    const indexed=Number(vectors.sessions ?? vectors.indexed ?? 0)||0,total=Number(vectors.total ?? docs)||0
    const running=s.running || index.running || null,mode=s.model_mode || s.modelMode || 'auto'
    const failure=vectors.error || (s.failed || LIST).map(item=>item.note).filter(Boolean).join('；')
    if (s.paused) return {state:'paused',text:'已暂停后台索引 · 关键词检索仍可用'}
    if (mode==='keyword') return {state:'keyword',text:'仅关键词模式 · 不建立或使用语义向量'}
    if (model.ready===false && installingModel(model))
      return {state:'building',text:options.modelDownload?'正在下载并安装语义模型（约 135 MB）':'正在自动下载并安装本地模型（约 135 MB） · 完成后自动建立语义索引'}
    if (model.ready===false && model.install?.state==='failed')
      return {state:'unavailable',text:(options.modelDownload?'语义模型未就绪 · ':'自动安装本地模型失败 · ')+
        (model.install.message || '可重试或运行 install-minilm.py').slice(0,120)}
    if (model.ready===false) return {state:'unavailable',text:'缺少本地模型 · 关键词检索可用，语义索引未建立'}
    if (!docs) return {state:'empty',text:'空库 · 还没有可索引的会话，新增内容后会自动建立'}
    if (running && (running.phase==='vectors' || vectors.state==='building'))
      return {state:'building',text:'关键词已可用 · 语义索引正在建立'+(total?' '+indexed+'/'+total:'')}
    if (total>0 && indexed>=total && !failure) return {state:'ready',text:'全部完成 · 关键词与语义索引均已建立'}
    if (indexed>0) return {state:'partial',text:(failure?'部分失败 · ':'语义索引正在补建 · ')+indexed+'/'+total}
    if (failure) return {state:'failed',text:'语义索引失败 · '+failure}
    return {state:'pending',text:'关键词已可用 · 等待建立语义索引'}
  }
  function manageRows(status) {
    const s=status||NONE,index=s.index||NONE,vectors=s.vectors||NONE,model=s.model||NONE
    const docs=Number(index.documents ?? s.keyword?.sessions ?? 0)||0
    const indexed=Number(vectors.sessions ?? vectors.indexed ?? 0)||0,total=Number(vectors.total ?? docs)||0
    const segments=Number(vectors.segments ?? 0)||0,pending=index.pending || LIST,failed=index.failed || LIST
    const mode=s.model_mode || s.modelMode || 'auto'
    const failure=vectors.error || failed.map(item=>item.note || item.label).filter(Boolean).join('；')
    const scanState=failed.length?'failed':pending.length?'partial':docs?'ready':'empty'
    const scanText=failed.length?'有 '+failed.length+' 个来源没有读到'+(docs?' · 已读取 '+docs+' 个会话':'')
      :pending.length?'还有 '+pending.length+' 个来源待读取'+(docs?' · 已读取 '+docs+' 个会话':'')
      :docs?'已读取 '+docs+' 个会话':'还没有发现可读取的会话'
    let vectorText,vectorState
    if (s.paused) {vectorText='已暂停，不再编码';vectorState='paused'}
    else if (mode==='keyword') {vectorText='仅关键词模式，不建立语义向量';vectorState='keyword'}
    else if (model.ready===false && installingModel(model)) {vectorText=options.modelDownload?'语义模型下载/安装中':'本地模型自动下载/安装中，完成后自动建立语义向量';vectorState='building'}
    else if (model.ready===false && model.install?.state==='failed') {vectorText=options.modelDownload?'语义模型未就绪，未建立向量':'本地模型自动安装失败，未建立语义向量';vectorState='unavailable'}
    else if (model.ready===false) {vectorText='缺少模型，未建立（原因见下方）';vectorState='unavailable'}
    else if (!docs) {vectorText='无会话，等待新增内容';vectorState='empty'}
    else if (s.running?.phase==='vectors' || vectors.state==='building') {vectorText='正在建立 '+indexed+'/'+total+' 个会话 · '+segments+' 段';vectorState='building'}
    else if (total>0 && indexed>=total && !failure) {vectorText='已完成 '+indexed+'/'+total+' 个会话 · '+segments+' 段';vectorState='ready'}
    else if (indexed>0) {vectorText=(failure?'部分失败 ':'正在补建 ')+indexed+'/'+total+' 个会话 · '+segments+' 段';vectorState='partial'}
    else if (failure) {vectorText='失败，未建立向量';vectorState='failed'}
    else {vectorText='尚未建立，等待处理';vectorState='pending'}
    const facts=vocabFacts(s.vocab)
    const vocabText=!s.vocab ? '未启用（词表模块接入后显示）'
      : !facts ? '已启用' : [facts.pending!=null && '待确认术语 '+facts.pending,facts.confirmed!=null && '已确认 '+facts.confirmed,
          facts.relations!=null && '待确认关系 '+facts.relations,facts.sessions!=null && facts.sessions+' 个会话'].filter(Boolean).join(' · ') || '已启用'
    return [
      {key:'sources',label:'来源扫描',value:scanText,state:scanState},
      {key:'keyword',label:'关键词索引',value:docs?'已索引 '+docs+' 个会话，可立即搜索':'空库，等待新增会话',state:docs?'ready':'empty'},
      {key:'vectors',label:'语义向量索引',value:vectorText,state:vectorState},
      {key:'vocab',label:'个人词表',value:vocabText,state:s.vocab?'ready':'idle'}]
  }
  function manageDetails(status) {
    const s=status||NONE,index=s.index||NONE,vectors=s.vectors||NONE,model=s.model||NONE,disk=s.disk||NONE
    const failed=index.failed || LIST
    const install=model.ready===true ? null : (model.install||null),installing=model.ready===false && installingModel(model)
    const failure=(model.ready===false && installingModel(model)) ? '' : (vectors.error || failed.map(item=>(item.label?item.label+'：':'')+(item.note || '没有读到')).join('；'))
    const scanSuccess=index.last_success ?? s.last_success
    const records=[scanSuccess && '来源扫描 '+listStamp(scanSuccess),
      (vectors.last_success || s.last_vectors_success) && '语义向量 '+listStamp(vectors.last_success || s.last_vectors_success)].filter(Boolean)
    const modules=model.modules && ['onnxruntime','tokenizers','numpy'].map(name=>(model.modules[name]?'✓':'✗')+name).join(' ')
    const indexBytes=Number(disk.index_bytes ?? disk.indexBytes ?? 0)||0,modelBytes=Number(disk.model_bytes ?? disk.modelBytes ?? 0)||0
    const totalBytes=Number(disk.total_bytes ?? disk.totalBytes ?? (indexBytes+modelBytes))||0
    const facts=vocabFacts(s.vocab)
    const installNote=installing ? (install.message || (options.modelDownload?'正在安装语义模型':'正在自动安装本地模型')) : install?.state==='failed'
      ? ((options.modelDownload?'模型未就绪':'自动安装失败')+(install.message?' · '+install.message:'')) : ''
    return {mode:s.model_mode || s.modelMode || 'auto',
      model:model.ready===true?'可用':installing?(options.modelDownload?'下载/安装中':'自动安装中')+(install.message?' · '+install.message:'')
        :install?.state==='failed'?'不可用 · '+(options.modelDownload?'模型未就绪':'自动安装失败')+(install.message?' · '+install.message:'')
        :('不可用'+(model.reason?' · '+model.reason:'')),
      modelNote:[model.folder && displayPath(model.folder),modules,model.ready===true?'文件校验与依赖就绪':'',installNote].filter(Boolean).join(' · '),
      disk:bytesLabel(totalBytes)+(disk.index_bytes!=null?'（索引 '+bytesLabel(indexBytes)+' · 模型 '+bytesLabel(modelBytes)+'）':''),
      last:records.length?records.join(' · '):'还没有成功记录',failure,
      pendingTerms:facts && facts.pending!=null?facts.pending:null}
  }
  // Results of an older revision are asked again. An empty answer also depends on the state of the index.
  const outdated = (found,index) => !!(index && found?.hits.index) &&
    (found.hits.index.revision!==index.revision || !found.hits.total && found.state!==index.state)

  // One lane answers one question. A newer question aborts the older one, and an answer that arrives
  // late is dropped even when the host ignores the abort signal.
  function createLane() {
    let current=null
    return {
      get busy() {return current!==null},
      cancel() {current?.abort();current=null},
      async run(ask) {
        current?.abort()
        const mine=current=new AbortController()
        let turn
        try {turn={value:await ask(mine.signal)}} catch(error) {turn={error}}
        if (current!==mine) return {dropped:true}
        current=null
        return turn
      }
    }
  }

  // ---- selected passages ------------------------------------------------------------------------

  const passageKey = p => JSON.stringify([p.session,p.reference,p.offset,p.quote])
  // Original order inside one session: message number when every passage has one, otherwise time, otherwise
  // the number at the start of the reference. Mixing the criteria would not give a consistent order.
  function inOrder(passages) {
    const rank=['turn','time'].find(key=>passages.every(p=>p[key]>0))
    const value=p=>rank?p[rank]:parseInt(p.reference,10) || 0
    const first=new Map()
    passages.forEach((p,i)=>{if(!first.has(p.reference)) first.set(p.reference,i)})
    return [...passages].sort((a,b)=>value(a)-value(b) || first.get(a.reference)-first.get(b.reference) || a.offset-b.offset)
  }
  function bySession(passages) {
    const sessions=new Map()
    for (const p of passages) sessions.set(p.session,[...(sessions.get(p.session) || []),p])
    return [...sessions.values()].map(inOrder)
  }
  function passagesMarkdown(passages) {
    return bySession(passages).map(list=>['# '+(list[0].title || list[0].session),'会话 '+list[0].session,...list.map(p=>
      [p.slot>=0 && '第 '+(p.slot+1)+' 段',p.turn>0 && '第 '+p.turn+' 条发言',roles[p.role] || p.role,p.reference,'字符偏移 '+p.offset].filter(Boolean).join(' · ')+
        '\n\n'+p.quote.split('\n').map(line=>'> '+line).join('\n'))].join('\n\n')).join('\n\n')
  }
  // A decided item leaves its section in the next draft. It stays visible in its old place so that the
  // choice can be changed again and the focus is not lost.
  function withKept(items,kept) {
    const rows=[...items]
    for (const {item,at} of [...kept].sort((a,b)=>a.at-b.at))
      if (!rows.some(row=>row.id===item.id)) rows.splice(Math.min(at,rows.length),0,item)
    return rows
  }

  // ---- memory and behaviour ---------------------------------------------------------------------

  // Whatever the user would miss after a detour: query, pages, opened rows, checks, scroll positions and
  // the last answers. Memory only, never written to disk.
  function createMemory() {
    const values=new Map(),listeners=new Set(),answers=new Map()
    return {
      scroll:new Map(),
      get:(key,initial)=>values.has(key)?values.get(key):initial,
      set(key,value) {
        if (values.has(key) && Object.is(values.get(key),value)) return
        values.set(key,value)
        listeners.forEach(listener=>listener())
      },
      forget(prefix) {for (const key of [...values.keys()]) if (key.startsWith(prefix)) values.delete(key)},
      subscribe(listener) {listeners.add(listener);return ()=>listeners.delete(listener)},
      answer:key=>answers.get(key),
      clearAnswers() {answers.clear()},
      keep(key,answer) {
        answers.delete(key)
        answers.set(key,answer)
        if (answers.size>40) answers.delete(answers.keys().next().value)
      }
    }
  }

  function createApp(memory,project) {
    const {get,set}=memory
    const lanes={search:createLane(),status:createLane()},jobs=new Set()
    let root=null,running=false,timer=0,checked=0,focus=''
    const here=project?.cwd?{id:'',path:project.cwd,label:project.label || folderName(project.cwd),here:true}:null
    if (!get('filters')) set('filters',here?{...NO_FILTERS,groups:[here]}:NO_FILTERS)

    async function call(body,signal) {
      const value=await options.request(body,signal)
      const labels={...value?.detected,...value?.frameworks,...(body.op==='sources'?Object.fromEntries(value.sources.map(s=>[s.source,s.label])):NONE)}
      if (Object.keys(labels).length) set('names',{...get('names',NONE),...labels})
      return value
    }
    // Changes and long work do not belong to a lane: a second one never replaces the first.
    async function job(body) {
      const controller=new AbortController()
      jobs.add(controller)
      try {return await call(body,controller.signal)} finally {jobs.delete(controller)}
    }
    const say=(text,alert=false)=>set('notice',text?{text,alert}:null)
    const renew=()=>set('epoch',get('epoch',0)+1)

    async function search({query,offset=0,silent=false}) {
      query=(query || '').trim()
      if (!query) return
      if (!silent) {set('asking',{query,offset});set('searchError','')}
      const sort=get('sort','relevance'),state=get('index')?.state
      const turn=await lanes.search.run(signal=>call({op:'pair_search',query,sort,offset,grouped:true,
        ...(options.currentSession && {include_current:true}),scope:scopeOf(get('filters'))},signal))
      if (turn.dropped) return
      if (!silent) set('asking',null)
      if (turn.error) {if (!silent) set('searchError',turn.error.message);return}
      const hits=turn.value,last=Math.max(0,Math.ceil(hits.total/PAGE)-1)*PAGE
      if (!hits.candidates.length && offset>last) return search({query,offset:last,silent})
      if (get('found')?.query!==query) memory.forget('row:')
      set('found',{query,sort,offset,hits,state})
      plan(hits.index?.running && 1500)
    }
    function clear() {
      lanes.search.cancel()
      for (const [key,value] of [['input',''],['asking',null],['found',null],['searchError','']]) set(key,value)
    }
    function again() {
      const last=get('asking') || get('found')
      if (last) search({query:last.query})
    }
    function filter(patch) {set('filters',{...get('filters'),...patch});again()}

    // The index may be updated by this panel, by the nightly job or by another window.
    function take(index) {
      const before=get('index'),phase=x=>x?.running?.phase || ''
      set('index',index)
      if (!index.running && get('updating')==='joined') {set('updating','');say('更新已完成。')}
      if (before) {
        if (phase(before) && phase(before)!==phase(index) || !index.running && (before.revision!==index.revision || before.last_attempt!==index.last_attempt)) renew()
        if (!before.running!==!index.running) set('spoken',index.running?'正在更新索引':'索引更新完成')
      }
      const found=get('found')
      if (outdated(found,index) && !lanes.search.busy) search({query:found.query,offset:found.offset,silent:true})
    }
    const visible=()=>!root || root.getClientRects().length>0 && document.visibilityState!=='hidden'
    async function check() {
      if (!running) return
      clearTimeout(timer)
      checked=Date.now()
      const turn=await lanes.status.run(signal=>call({op:'status'},signal))
      if (turn.dropped || !running) return
      set('indexError',turn.error?turn.error.message:'')
      if (turn.value?.index) take(turn.value.index)
      plan()
    }
    function plan(delay) {
      clearTimeout(timer)
      if (!running) return
      const index=get('index'),soon=index?.running || (!index?.paused && index?.pending?.length) || get('updating') || outdated(get('found'),index)
      timer=setTimeout(()=>visible()?check():plan(),delay || (get('indexError')?5000:get('updating')==='own' && !index?.running?.waiting?500:soon?1500:30000))
    }
    async function update(body={op:'manual_refresh'},begin,end) {
      if (get('updating')) {
        if (begin) say(begin)
        try {await job(body)} catch(error) {say('更新失败：'+error.message,true)}
        renew()
        return check()
      }
      set('updating','own')
      say(begin || (get('index')?.last_success?'正在读取本机来源，当前仍显示上次结果。':'正在第一次读取本机来源，所需时间取决于记录数量。'))
      const answer=job(body)
      plan(300)
      try {
        const result=await answer
        if (result.busy) {set('updating','joined');say('已有一次更新在进行，完成后会自动显示新结果。')}
        else if (!get('notice')?.alert) say(end?end(result):result.minilm?.error && !/^未(?:部署|找到)本地模型/.test(result.minilm.error)?'会话已更新，语义索引待更新：'+result.minilm.error:result.partial?'会话已更新，部分来源没有读到。':'会话已是最新。')
      } catch(error) {
        // The connection may break while the host keeps working. Only the index knows.
        await check()
        if (running && get('index')?.running) {set('updating','joined');say('更新仍在进行，完成后会自动显示新结果。')}
        else say('更新失败：'+error.message,true)
      }
      if (get('updating')==='own') set('updating','')
      renew()
      return check()
    }

    // Details open on top of a view. Every level remembers where it was scrolled and what opened it.
    const view=()=>get('view','find'),trail=()=>get('trail:'+view(),LIST)
    const place=()=>view()+'/'+(trail().at(-1)?.id || 0)
    const leave=()=>{if (root) memory.scroll.set(place(),root.scrollTop)}
    function open(level) {
      leave()
      const id=get('levels',0)+1,node=typeof document==='undefined'?null:document.activeElement
      set('levels',id)
      focus='back'
      set('trail:'+view(),[...trail(),{...level,id:'level'+id,opener:root?.contains(node)?node.dataset.key:''}])
    }
    function drop(count) {
      for (const level of trail().slice(count)) {memory.forget(level.id+':');memory.scroll.delete(view()+'/'+level.id)}
      set('trail:'+view(),trail().slice(0,count))
    }
    function back() {focus=trail().at(-1)?.opener || '';drop(trail().length-1)}
    function go(next) {
      leave()
      if (next===view()) drop(0)
      else set('view',next)
    }
    // Runs before the content of a new level gets a chance to scroll to its own target.
    function arrive() {
      if (!root) return
      root.scrollTop=memory.scroll.get(place()) || 0
      if (focus) root.querySelector('[data-key="'+CSS.escape(focus)+'"]')?.focus({preventScroll:true})
      focus=''
    }
    const head=()=>root.querySelector('.tabs').getBoundingClientRect().bottom-root.getBoundingClientRect().top
    // Only the first visit scrolls to the quote. Later refreshes and returns keep the position of the reader.
    function reveal(node,share=.5) {
      if (!root || !node || memory.scroll.has(place())) return
      root.scrollTop+=node.getBoundingClientRect().top-root.getBoundingClientRect().top-Math.max(head()+12,root.clientHeight*share-node.offsetHeight/2)
      leave()
    }
    function toTop(node) {
      if (!root || !node) return
      const gap=node.getBoundingClientRect().top-root.getBoundingClientRect().top-head()-8
      if (gap<0) root.scrollTop+=gap
    }
    // Title and folder matches have no message behind them: they open the session, never a quote.
    function openHit(hit) {
      const {session,title,quote,offset,turn,words}=hit
      open(hit.reference?{kind:'evidence',session,title,quote,offset,turn,reference:hit.reference}:
        {kind:'reader',session,title,quote,offset,words,field:hit.field || 'title'})
    }

    function toggle(kind,item,same) {
      const basket=get('basket',NO_BASKET),list=basket[kind]
      set('basket',{...basket,[kind]:list.some(same)?list.filter(x=>!same(x)):[...list,item]})
    }
    function start(node) {
      root=node;running=true
      arrive()
      const asking=get('asking')
      if (asking) search(asking)
      check()
      const wake=()=>{if (visible() && Date.now()-checked>1500) check()}
      if (root) {document.addEventListener('visibilitychange',wake);window.addEventListener('focus',wake)}
      return ()=>{
        leave()
        running=false
        clearTimeout(timer)
        for (const lane of Object.values(lanes)) lane.cancel()
        if (!options.persist) for (const controller of jobs) controller.abort()
        if (root) {document.removeEventListener('visibilitychange',wake);window.removeEventListener('focus',wake)}
      }
    }
    return {memory,project,here,start,call,job,say,renew,search,clear,again,filter,check,update,open,back,go,arrive,reveal,toTop,openHit,
      toggleSession:item=>toggle('sessions',item,x=>x.session===item.session),
      togglePassage:item=>toggle('passages',item,x=>passageKey(x)===passageKey(item)),
      emptyBasket:()=>set('basket',NO_BASKET),
      focusSearch() {const input=root?.querySelector('.finder input[type=search]');input?.focus();return !!input}}
  }

  // ---- style ------------------------------------------------------------------------------------

  const frameworkHue = id => [...String(id || '')].reduce((n,c)=>(n*31+c.charCodeAt(0))%360,0)
  // Widths are those of the panel, not of the window: the same panel is a full page or a narrow rail.
  const style = `
    .asm{--s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:24px;--r1:8px;--r2:12px;--f1:12px;--f2:13px;--f3:14px;--f4:16px;--f5:20px;--mono:ui-monospace,Consolas,Menlo,system-ui,monospace;--accent:light-dark(#176355,#81cfb7);--quiet:color-mix(in srgb,CanvasText 65%,Canvas);--line:color-mix(in srgb,CanvasText 16%,Canvas);--surface:color-mix(in srgb,Canvas 96%,CanvasText 4%);--surface2:color-mix(in srgb,Canvas 91%,CanvasText 9%);container:asm/inline-size;flex:1 1 auto;height:100%;max-height:100vh;min-width:0;min-height:0;overflow:auto;box-sizing:border-box;background:color-mix(in srgb,Canvas 97%,#799b94);color:CanvasText;font:var(--f3)/1.5 system-ui,sans-serif}
    .asm .column{--side:20px;--bar:52px;max-width:1080px;margin:auto;padding:0 var(--side) 48px;box-sizing:border-box}
    .asm section,.asm footer{margin-bottom:var(--s4)}.asm .row{display:flex;gap:var(--s2);align-items:center;flex-wrap:wrap}.asm .row+.row{margin-top:var(--s2)}
    .asm h1{font-size:var(--f5);margin:0}.asm h2{font-size:var(--f4);margin:var(--s4) 0 var(--s2)}
    .asm button,.asm input,.asm select,.asm textarea{font:inherit;color:inherit;background:transparent;border:1px solid var(--line);border-radius:var(--r1);padding:6px 10px;box-sizing:border-box;max-width:100%;transition:background 120ms,border-color 120ms,color 120ms}
    .asm select option{color:CanvasText;background:Canvas}.asm button,.asm summary,.asm label:has(input[type=checkbox],input[type=radio]){cursor:pointer}.asm button:disabled{opacity:.45;cursor:default}
    .asm input[type=checkbox],.asm input[type=radio]{flex:none;width:16px;height:16px;margin:0;padding:0;accent-color:var(--accent);cursor:pointer}
    .asm input[type=search]{width:min(100%,440px)}.asm input[type=file]{max-width:100%}
    .asm textarea{display:block;width:100%;min-height:180px;font:var(--f1)/1.5 var(--mono)}.asm code{font-family:var(--mono)}
    .asm article{padding:var(--s3);border-bottom:1px solid var(--line);overflow-wrap:anywhere}
    .asm .title{font-weight:650;text-align:left;border:0;padding:0;text-decoration:none;color:var(--accent)}
    .asm small,.asm .muted{font-size:var(--f1);color:var(--quiet)}.asm p{margin:var(--s2) 0}
    .asm details{margin:var(--s2) 0}.asm pre{font-family:inherit;white-space:pre-wrap;overflow-wrap:anywhere;background:var(--surface2);padding:var(--s3);border-radius:var(--r1)}
    .asm .markdown{line-height:1.65;max-width:75ch;overflow-wrap:anywhere}.asm .markdown ul,.asm .markdown ol{padding-inline-start:2em;list-style:revert}
    .asm .markdown table{display:block;max-width:100%;overflow-x:auto;border-collapse:collapse}.asm .markdown td,.asm .markdown th{border:1px solid var(--line);padding:3px 8px}
    .asm .markdown blockquote{border-inline-start:3px solid var(--line);padding-inline-start:12px;margin-inline:0}
    .asm .cmp-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--s4);overflow-wrap:anywhere}
    .asm .cmp-title,.asm .clamp-2{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
    .asm .clamp-3{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden}
    .asm .clamp-6{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:6;overflow:hidden}
    .asm .appbar{position:sticky;top:0;z-index:5;height:var(--bar);box-sizing:border-box;margin:0 calc(-1*var(--side));padding:0 var(--side);display:flex;align-items:center;gap:var(--s3);background:color-mix(in srgb,Canvas 88%,transparent);backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
    .asm .appbar h1{font-size:var(--f4);white-space:nowrap}.asm .appbar small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}.asm .appbar .status{margin-left:auto}
    .asm .appbar button{margin-left:auto;padding:4px 10px;font-size:var(--f2)}
    .asm .settings{margin:var(--s2) 0;padding:var(--s3);border:1px solid var(--line);border-radius:var(--r2);background:var(--surface)}
    .asm .settings>.rangebar,.asm .settings>.index-status,.asm .settings>details{display:block;margin:0;padding-block:var(--s2);border-bottom:1px solid var(--line)}
    .asm .settings>.model-download-row{padding-block:var(--s2);border-bottom:1px solid var(--line)}
    .asm .settings>details{border:0;margin-bottom:0;padding-bottom:0}
    .asm .rangebar{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;min-width:0;margin:0;font-size:var(--f1)}
    .asm .settings .index-line{margin-top:0}
    .asm .rangebar>p{flex:1 0 100%;margin:0}
    .asm .range-actions{display:flex;flex:1 1 auto;flex-wrap:wrap;align-items:center;gap:4px;min-width:0}
    .asm .range-actions strong{margin-right:2px;white-space:nowrap}.asm .range-actions button{padding:3px 8px;font-size:var(--f1);white-space:nowrap}
    .asm .range-actions button[aria-pressed=true]{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 16%,Canvas);font-weight:650}
    .asm .range-current{white-space:nowrap;color:var(--quiet)}
    .asm .range-note,.asm .range-error{flex:1 0 100%;min-width:0;overflow-wrap:anywhere}.asm .range-error{color:light-dark(#b42318,#ff8a80)}
    .asm .spinner{display:inline-block;width:12px;height:12px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;vertical-align:-2px;animation:asm-spin .7s linear infinite;box-sizing:border-box}
    .asm .model-download-row{display:flex;align-items:center;flex-wrap:wrap;gap:var(--s1) var(--s2);min-width:0;font-size:var(--f1)}
    .asm .model-download-row button{max-width:100%;font-size:var(--f1);white-space:normal;text-align:left}
    .asm .model-hint{display:flex;align-items:center;flex-wrap:wrap;gap:var(--s1) var(--s2);margin:var(--s2) 0;font-size:var(--f1)}
    .asm .model-hint .model-download-row{display:contents}
    .asm .model-hint .range-error{flex-basis:100%}
    .asm nav.tabs{position:sticky;top:var(--bar);z-index:4;display:flex;gap:var(--s1);margin:0 calc(-1*var(--side));padding:var(--s2) var(--side);border-bottom:1px solid var(--line);background:color-mix(in srgb,Canvas 90%,transparent);backdrop-filter:blur(10px)}
    .asm nav.tabs button{border:0;border-radius:0;padding:8px 14px;font-weight:650;white-space:nowrap;color:color-mix(in srgb,CanvasText 70%,CanvasText);border-bottom:2px solid transparent}
    .asm nav.tabs button[aria-pressed=true]{color:var(--accent);border-bottom-color:var(--accent);background:transparent}
    .asm :focus-visible{outline:2px solid var(--accent);outline-offset:2px}.asm :is(button,input,select,summary,pre){scroll-margin-block:110px 96px}.asm :is(.appbar,.tabs,.basket) *{scroll-margin-block:0}
    .asm button:not(:disabled):hover,.asm .link:hover{background:var(--surface2)}
    .asm .primary{background:var(--accent);color:Canvas;border-color:var(--accent);font-weight:650}.asm .primary:not(:disabled):hover{background:color-mix(in srgb,var(--accent) 86%,CanvasText)}
    .asm .finder{margin:var(--s3) 0;padding:var(--s3) 0;border-bottom:1px solid var(--line)}
    .asm .finder form input[type=search]{flex:1 1 200px;min-width:0}.asm .filters{margin-top:var(--s2)}.asm .filters select{font-size:var(--f2);padding:5px 8px;max-width:190px;text-overflow:ellipsis}
    .asm .finder-controls{justify-content:space-between}.asm .scope-segments{display:flex;flex-wrap:wrap;gap:2px;min-width:0}
    .asm .scope-segments button{font-size:var(--f1);padding:4px 8px}.asm .scope-segments button[aria-pressed=true]{background:color-mix(in srgb,var(--accent) 14%,Canvas);border-color:var(--accent)}
    .asm .coverage{margin:var(--s2) 0;font-size:var(--f1);overflow-wrap:anywhere}.asm .coverage .spinner{margin-right:6px}
    .asm .results-summary{margin:var(--s3) 0;align-items:center}.asm .results-summary strong{margin-right:auto}
    .asm .recent-section h2{margin-top:var(--s3)}.asm .recent-prompts{display:flex;align-items:center;flex-wrap:wrap;gap:var(--s1) var(--s2);margin:var(--s3) 0;font-size:var(--f1)}
    .asm .recent-prompts .small{font-size:var(--f1);padding:3px 8px}
    .asm .chips{margin-top:var(--s2)}.asm .chip{display:inline-flex;align-items:center;gap:6px;min-width:0;max-width:100%;border-radius:999px;padding:3px 10px;font-size:var(--f1);border-color:transparent;color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,Canvas)}
    .asm .chip span,.asm .index-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.asm .chip small{color:inherit}
    .asm .index-line{display:flex;align-items:center;gap:var(--s2);height:34px;margin-top:var(--s2);font-size:var(--f1);color:var(--quiet)}.asm .index-text{flex:0 1 auto}
    .asm button.index-text{border:0;padding:2px 0;color:CanvasText;text-align:left;text-decoration:underline;text-underline-offset:3px}
    .asm .dot{flex:none;width:8px;height:8px;border-radius:50%;background:var(--quiet)}.asm .dot.ready{background:var(--accent)}.asm .dot.partial,.asm .dot.not_built{background:light-dark(#b26a00,#e8b04b)}.asm .dot.updating{background:var(--accent);animation:asm-pulse 1.2s ease-in-out infinite}
    .asm .refresh{margin-left:auto;flex:none;font-size:var(--f1);padding:4px 10px;white-space:nowrap;color:CanvasText}
    .asm .manage{margin-top:var(--s2);padding:var(--s3);border:1px solid var(--line);border-radius:var(--r2);background:var(--surface)}
    .asm .manage-state{display:flex;align-items:center;gap:var(--s2);font-weight:650;margin:0 0 var(--s2)}
    .asm .manage-rows{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--s1) var(--s3)}
    .asm .manage-rows li{display:flex;gap:var(--s2);align-items:baseline;min-width:0;padding:2px 0;overflow-wrap:anywhere}
    .asm .manage-rows strong{flex:none;min-width:84px}.asm .manage-rows span{min-width:0}
    .asm .manage-facts{margin:var(--s2) 0 0;display:grid;gap:2px}
    .asm .manage-facts>div{display:flex;gap:var(--s2);min-width:0;overflow-wrap:anywhere}
    .asm .manage-facts dt{flex:none;color:var(--quiet);min-width:72px;margin:0}.asm .manage-facts dd{margin:0;min-width:0}
    .asm .manage-actions{margin-top:var(--s2)}.asm .manage-ask{border:1px solid var(--line);border-radius:var(--r1);padding:var(--s2) var(--s3);margin-top:var(--s2);background:var(--surface2)}
    .asm .vocab{margin-top:var(--s3);border-top:1px solid var(--line);padding-top:var(--s2)}
    .asm .vocab-list{list-style:none;margin:var(--s2) 0 0;padding:0}.asm .vocab-list>li{padding:var(--s1) 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
    .asm .vocab-line{display:flex;gap:var(--s2);flex-wrap:wrap;align-items:baseline}.asm .vocab-actions{margin-top:2px}
    .asm .vocab-actions button,.asm .vocab-edit button{padding:2px 8px;font-size:var(--f1)}.asm .vocab-edit{margin-top:var(--s2)}.asm .vocab-edit input{flex:1 1 140px;min-width:0;padding:4px 6px}
    .asm .dot.building{background:var(--accent);animation:asm-pulse 1.2s ease-in-out infinite}.asm .dot.paused,.asm .dot.keyword,.asm .dot.empty,.asm .dot.idle{background:var(--quiet)}
    .asm .dot.partial,.asm .dot.pending,.asm .dot.unavailable{background:light-dark(#b26a00,#e8b04b)}.asm .dot.failed{background:light-dark(#b42318,#ff8a80)}
    .asm .track{height:2px;border-radius:2px;overflow:hidden}.asm .track.on{background:var(--line)}
    .asm .track.on:after{content:"";display:block;height:100%;width:35%;background:var(--accent);animation:asm-progress 1.1s ease-in-out infinite}
    .asm .track.on[style]:after{width:calc(var(--done)*100%);animation:none;transition:width 300ms}
    .asm .results.pending{opacity:.5;pointer-events:none}.asm .skeleton{height:68px;border-radius:var(--r2);background:var(--surface2);margin:var(--s2) 0}
    .asm .result-card,.asm .digest{box-sizing:border-box;background:var(--surface);border:1px solid var(--line);border-radius:var(--r2);padding:var(--s3);margin-block:var(--s2)}
    .asm .result-head{display:flex;align-items:center;gap:var(--s2);min-width:0}.asm .project-name{font-size:var(--f4);font-weight:700;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .asm .result-title{display:flex;align-items:flex-start;gap:var(--s2);min-width:0}.asm .result-title>input{margin-top:5px}
    .asm .result-title .title{flex:1;min-width:0;width:100%;margin:0;padding:0;border:0;text-align:left;font-size:var(--f4);font-weight:650}
    .asm .result-meta{display:flex;align-items:center;flex-wrap:wrap;gap:2px var(--s1);min-width:0;margin-top:var(--s1);font-size:var(--f1)}
    .asm .result-meta .project-name{font-size:var(--f1);font-weight:500}
    .asm .path{display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .asm .badge{display:inline-flex;align-items:center;flex:none;border-radius:999px;padding:2px 8px;font-size:var(--f1);white-space:nowrap}
    .asm .framework{color:light-dark(hsl(var(--hue) 70% 27%),hsl(var(--hue) 72% 80%));background:color-mix(in srgb,hsl(var(--hue) 68% 50%) 16%,Canvas)}
    .asm .category{background:var(--surface2);color:color-mix(in srgb,CanvasText 72%,Canvas)}.asm .chosen{background:color-mix(in srgb,var(--accent) 14%,Canvas);color:var(--accent)}
    .asm .caution{color:light-dark(#8a5200,#efbe66);background:color-mix(in srgb,#d08a1e 14%,Canvas)}.asm .failure{color:light-dark(#a83232,#ff9f9f);background:color-mix(in srgb,#d44 14%,Canvas)}
    .asm .snippet{margin:var(--s2) 0;line-height:1.45}.asm mark{background:#f5d77a;color:#352800;border-radius:3px}
    .asm .member{border-top:1px solid var(--line);padding-top:var(--s2);margin-top:var(--s2)}
    .asm .result-card .title{display:-webkit-box;max-width:100%;margin-top:2px}
    .asm .result-actions{display:flex;gap:2px var(--s3);flex-wrap:wrap;margin-top:var(--s2)}
    .asm .result-actions button,.asm .link{border:0;background:transparent;color:var(--accent);font-size:var(--f2);padding:2px 0;text-align:left}
    .asm .result-actions button.primary{border:1px solid var(--accent);padding:4px 10px;background:var(--accent);color:Canvas;font-size:var(--f1);font-weight:650}
    .asm .more-actions{padding-top:var(--s1);border-top:1px solid var(--line)}
    .asm .result-actions button[aria-expanded=true]{font-weight:700;text-decoration:underline}.asm button[aria-pressed=true]{color:var(--accent);border-color:var(--accent)}
    .asm .locations{margin-top:var(--s2);border-top:1px solid var(--line);padding-top:var(--s2)}
    .asm .passage-row{display:block;flex:1 1 auto;min-width:0;width:100%;text-align:left;border:0;border-inline-start:2px solid var(--line);border-radius:0;padding:var(--s2) var(--s3);margin:var(--s1) 0;overflow-wrap:anywhere;white-space:normal}
    .asm .passage-row .meta{display:block;margin-bottom:2px}
    .asm .passage{display:flex;gap:var(--s2);align-items:flex-start;padding:var(--s2) 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.asm .passage>input{margin-top:3px}.asm .passage .passage-row{border:0;padding:0;margin:0}
    .asm .digest summary{overflow-wrap:anywhere;list-style:none}.asm .digest summary::-webkit-details-marker,.asm .digest summary::marker{display:none;content:''}
    .asm .digest .disclosure{display:inline-block;color:var(--accent);transition:transform 120ms}.asm .digest[open] .disclosure{transform:rotate(90deg)}
    .asm .digest-preview{margin:var(--s2) 0 0}.asm .digest-meta{display:flex;gap:var(--s1) var(--s2);align-items:center;flex-wrap:wrap}
    .asm .citation-row{padding:8px 0;border-bottom:1px solid var(--line)}
    .asm .metrics{display:flex;gap:var(--s1) var(--s3);flex-wrap:wrap;margin:var(--s2) 0;color:var(--quiet);font-size:var(--f2)}
    .asm .metrics strong{color:var(--accent);font-size:var(--f4);font-variant-numeric:tabular-nums;margin-right:var(--s1)}
    .asm .daily-date{margin-bottom:var(--s3)}.asm .daily-content{min-width:0}.asm .daily-search{margin-top:var(--s4);padding-top:var(--s3);border-top:1px solid var(--line)}
    .asm .term-chip{font-size:var(--chip-size,13px);padding:4px 9px;border-color:transparent;background:var(--surface2)}.asm .term-chip small{margin-left:4px}
    .asm .op-row{box-sizing:border-box;min-height:44px;display:grid;grid-template-columns:112px 135px minmax(0,1fr) auto;gap:2px var(--s2);align-items:center;padding:4px 0;border-bottom:1px solid var(--line)}.asm .op-row .badge{justify-self:start;max-width:100%;overflow:hidden}
    .asm .op-target{font:var(--f2)/1.4 var(--mono);border:0;padding:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:left}
    .asm .op-target[aria-expanded=true]{white-space:normal;overflow-wrap:anywhere}
    .asm .turn{max-width:75ch;margin:var(--s3) 0;padding-left:var(--s3);border-inline-start:3px solid var(--line)}
    .asm .turn.user{border-inline-start-color:var(--accent)}.asm .turn-label{color:var(--accent)}.asm .turn.focus{background:color-mix(in srgb,#f5d77a 16%,Canvas);border-inline-start-color:#d9a514}
    .asm .markdown-toggle{position:sticky;top:104px;z-index:2;float:right;font-size:var(--f1);background:Canvas}
    .asm .project-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px var(--s3);align-items:center;width:100%;text-align:left;padding:8px var(--s2);border:0;border-bottom:1px solid var(--line);border-radius:0}
    .asm .project-row .project-name{font-size:var(--f3)}.asm .project-row .path{grid-column:1/-1;grid-row:2}
    .asm .project-row .count{grid-column:2;grid-row:1;justify-self:end;font-variant-numeric:tabular-nums}.asm .source-chip .count{margin-left:5px}
    .asm .crumb{display:flex;align-items:center;gap:var(--s2);margin:var(--s3) 0;color:var(--quiet);min-width:0}
    .asm .crumb button{flex:none;border:0;color:var(--accent);padding:2px 0;background:none}.asm .crumb strong{color:CanvasText;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .asm .quote{padding:var(--s1) 0 var(--s1) var(--s3);border-inline-start:2px solid var(--line);margin:var(--s2) 0;overflow-wrap:anywhere}.asm .quote p{margin:var(--s1) 0;white-space:pre-wrap}.asm .cmp-grid .quote{margin:0}.asm .cmp-grid+.row{margin-top:var(--s3)}.asm .ledger{margin-top:var(--s3)}
    .asm .note{padding:var(--s2) var(--s3);border-radius:var(--r1);background:var(--surface2);overflow-wrap:anywhere}.asm .note.caution{color:light-dark(#6f4200,#f3cd8b);background:color-mix(in srgb,#d08a1e 14%,Canvas)}
    .asm .empty{padding:var(--s4);border:1px dashed var(--line);border-radius:var(--r2);margin:var(--s3) 0}.asm .empty h2{margin-top:0}.asm .empty .row{margin-top:var(--s3)}
    .asm .plain{list-style:none;margin:var(--s2) 0;padding:0}.asm .plain li{padding:var(--s1) 0;overflow-wrap:anywhere}
    .asm .source-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:2px var(--s2);align-items:center;padding:var(--s2) 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.asm .source-row>small,.asm .source-row>.row{grid-column:2/-1}
    .asm .item{padding:var(--s2) 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.asm .item-head{display:flex;gap:var(--s2);align-items:flex-start}.asm .item-head>input{margin-top:3px}.asm .item-head strong{font-weight:600;min-width:0}.asm .item.off .item-head strong{text-decoration:line-through;color:var(--quiet)}
    .asm .item .quote{margin-left:24px}.asm .choices{display:flex;flex-wrap:wrap;align-items:center;gap:var(--s1);margin:var(--s2) 0 var(--s1) 24px}.asm .choices button{font-size:var(--f1);padding:3px 10px}.asm .choices button[aria-pressed=true]{background:color-mix(in srgb,var(--accent) 12%,Canvas)}
    .asm .preview{max-height:420px;overflow:auto;font:var(--f1)/1.6 var(--mono)}
    .asm .basket{position:sticky;bottom:0;z-index:5;margin:var(--s4) calc(-1*var(--side)) 0;padding:var(--s2) var(--side);background:color-mix(in srgb,Canvas 94%,transparent);backdrop-filter:blur(12px);border-top:1px solid var(--line)}
    .asm .basket .row{gap:6px var(--s2)}.asm .basket .grow{margin-right:auto}.asm .basket ul{max-height:38vh;overflow:auto}.asm .basket li{display:flex;gap:var(--s2);align-items:baseline}.asm .basket li button:first-child{flex:1 1 auto;min-width:0}.asm .basket button{font-size:var(--f2)}
    .asm .sr{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
    @keyframes asm-spin{to{transform:rotate(360deg)}}@keyframes asm-pulse{50%{opacity:.35}}@keyframes asm-progress{0%{transform:translateX(-100%)}100%{transform:translateX(300%)}}
    @container asm (max-width:650px){.asm .cmp-grid{grid-template-columns:1fr;gap:4px}.asm .appbar .status{display:none}.asm .op-row{grid-template-columns:auto 1fr auto}.asm .op-row .op-target{grid-column:1/-1}}
    @container asm (max-width:460px){.asm .column{--side:12px;--bar:42px}.asm .result-head{flex-wrap:wrap}.asm .result-head .project-name{flex:1 0 calc(100% - 30px)}.asm .digest .result-head{flex-wrap:nowrap}.asm .digest .project-name{flex:1 1 auto}
      .asm nav.tabs{padding-block:0}.asm input[type=date]{padding-inline:6px}.asm nav.tabs button{flex:1 1 auto;padding:8px 4px}.asm .filters{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}.asm .filters select{width:100%;max-width:none}.asm .compact label>span{display:none}
      .asm .markdown-toggle{position:static;float:none;display:block;margin-left:auto}.asm .item .quote,.asm .choices{margin-left:0}
      .asm .manage-rows{grid-template-columns:minmax(0,1fr)}}
    @container asm (max-width:360px){.asm .refresh span{display:none}.asm .finder form button[type=submit]{flex:1 1 auto}}
    @media(prefers-reduced-motion:reduce){.asm *,.asm *:before,.asm *:after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important;scroll-behavior:auto!important}}
  `

  // ---- hooks and small parts --------------------------------------------------------------------

  const REPORTS='{"op":"reports"}'
  const App=React.createContext(null)
  const useApp=()=>React.useContext(App)
  // State that survives a detour through a detail page and, with persist, closing the panel.
  function useKept(key,initial) {
    const {memory}=useApp(),read=()=>memory.get(key,initial)
    const value=React.useSyncExternalStore(memory.subscribe,read,read)
    return [value,next=>memory.set(key,typeof next==='function'?next(memory.get(key,initial)):next)]
  }
  const useNames=()=>useKept('names',NONE)[0]
  // The last answer is shown at once and asked again after an index update. `keep` leaves the previous
  // page or draft in place while the next one is on its way.
  function useRemote(body,keep=false,revision) {
    const app=useApp(),[epoch]=useKept('epoch',0),key=body?JSON.stringify(body):''
    const [failed,fail]=React.useState(NONE),[,redraw]=React.useReducer(n=>n+1,0),held=React.useRef(NONE)
    const answer=app.memory.answer(key) || (held.current.key===key?held.current.answer:undefined)
    if (answer) held.current={key,answer}
    const fresh=answer?.epoch===epoch && answer?.revision===revision,error=failed.key===key && failed.epoch===epoch?failed.message:''
    const stale=!!error && failed.offline===true
    React.useEffect(()=>{
      if (!key || fresh || error) return
      const controller=new AbortController()
      app.call(body,controller.signal).then(data=>{
        if (!controller.signal.aborted) {app.memory.keep(key,{data,epoch,revision});redraw()}
      },problem=>{
        if (controller.signal.aborted) return
        // Revoked or changed authorization must never stay as "last content".
        if (problem.status===401||problem.status===403) {app.memory.clearAnswers();held.current=NONE;app.renew();redraw()}
        fail({key,epoch,message:problem.message,status:problem.status,
              offline:problem.offline===true || problem.stale===true})
      })
      return ()=>controller.abort()
    },[key,epoch,error,revision])
    const kept=answer?{key,answer}:keep && key?held.current:NONE   // `from` is the request that belongs to the shown data
    return {data:kept.answer?.data,from:kept.key,error,stale,pending:!!key && !fresh && !error,retry:()=>fail(NONE)}
  }
  // After turning a page, reading starts at its top instead of where the old page ended.
  function usePageTop(page,pending) {
    const app=useApp(),node=React.useRef(null),shown=React.useRef(page)
    React.useLayoutEffect(()=>{
      if (pending || shown.current===page) return
      shown.current=page
      app.toTop(node.current)
    },[page,pending])
    return node
  }
  const button = (label, action, props={}) => h('button', {type:'button',onClick:action,...props},label)
  const link = (label, action, props={}) => button(label,action,{className:'link',...props})
  const timeTag = n => n ? h('time',{dateTime:new Date(n).toISOString(),title:stamp(n)+'（北京时间）'},listStamp(n)) : h('span',null,'时间未记录')
  const highlighted = (value,query) => highlightParts(clean(value),query).map((part,i)=>i%2?h('mark',{key:i},part):part)
  const Track = ({on,done}) => h('div',{className:'track'+(on?' on':''),'aria-hidden':true,...(on && done!=null?{style:{'--done':done}}:{})})
  // Some answers name a source by its key and some by its label. The colour always follows the key.
  function Source({id,label}) {
    const names=useNames(),key=names[id]?id:Object.keys(names).find(k=>names[k]===id) || id
    return h('span',{className:'badge framework',style:{'--hue':frameworkHue(key)}},label || names[key] || id)
  }
  // Waiting, failure and refresh look the same for everything that is read from the index.
  function ready(state,show) {
    if (!state.data) return state.error?h('p',{className:'note caution',role:'alert'},state.error+' ',link('重试',state.retry)):
      h('p',{className:'muted',role:'status'},'正在读取…')
    const notice=state.stale?'来源暂时不可用，以下为上次授权内容，可能过期；自动重试中。':
      state.error && '没有更新成功，下面是上次的内容。'+state.error
    return h(F,null,h(Track,{on:state.pending}),notice && h('p',{className:'note caution',role:'alert','data-stale':state.stale?'1':undefined},notice+' ',link('重试',state.retry)),show(state.data))
  }
  function Fold({id,summary,className,open=false,children}) {
    const [shown,show]=useKept(id,open)
    return h('details',{open:shown,className,onToggle:e=>{if (e.currentTarget.open!==shown) show(e.currentTarget.open)}},
      h('summary',null,summary),shown && children)
  }
  function Crumb({label}) {
    const app=useApp()
    return h('div',{className:'crumb'},button('← 返回',app.back,{'data-key':'back'}),h('span',{'aria-hidden':true},'/'),h('strong',{title:label},label))
  }
  function pages(offset, step, set, more) {
    if (!offset && !more) return null
    return h('footer',{className:'row'},button('上一页',()=>set(Math.max(0,offset-step)),{disabled:!offset}),
      h('small',null,'第 '+(offset/step+1)+' 页'),button('下一页',()=>set(offset+step),{disabled:!more}))
  }
  const sortOptions=[['relevance','相关度'],['newest','时间从新到旧'],['oldest','时间从旧到新']]
  const selectBox = (label,value,change,choices,props={}) => h('label',null,h('span',null,label+' '),
    h('select',{value,'aria-label':label,onChange:e=>change(e.target.value),...props},choices.map(([key,text,title])=>h('option',{key,value:key,title},text))))
  const selectAll = node => {node?.focus({preventScroll:true});node?.select()}
  async function safeExport(app,text) {
    const result=await app.job({op:'redact',text})
    if (typeof result?.text!=='string') throw new Error('未能检查敏感内容，请重试。')
    return result.text
  }
  async function put(app,text) {
    text=await safeExport(app,text)
    if (!options.insertDraft) return {ok:false,message:'当前窗口没有聊天输入框。'}
    try {return await options.insertDraft(text)}
    catch {return {ok:false,message:'当前窗口无法写入聊天草稿。'}}
  }
  async function briefPrompt(app,items) {
    if (!items.length || items.length>5) throw new Error('一次可总结 1 至 5 个会话，请调整选择。')
    // Redact full titles before clipping. A title cannot add its own session field.
    const lines=items.map(item=>String(item.title || '未命名会话').replace(/\s+/gu,' ').trim())
    const safe=(await safeExport(app,lines.join('\n'))).split('\n')
    const targets=items.map(({session},i)=>{
      if (!session || /[\r\n（）()《》]/u.test(session)) throw new Error('会话编号异常，请重新选择。')
      const title=clean(safe[i]).replace(/[《》]/g,' ').replace(/session\s*=/ig,'编号为')
      return '《'+Array.from(title || '未命名会话').slice(0,80).join('')+'》（session='+session+'）'
    })
    return '用「会话小结」技能（session-brief）总结'+(items.length===1?'这个会话':'以下会话')+'：'+targets.join('、')+'。'
  }
  function Brief({items}) {
    const app=useApp(),[copy,copied,forget]=useCopy(),[status,set]=React.useState(NONE)
    const tooMany=items.length>5
    async function request() {
      forget();set({busy:true})
      try {
        const text=await briefPrompt(app,items)
        const result=await put(app,text)
        if (result?.ok===false) {
          set({error:result.message?.split('。')[0] || '没有放入聊天输入框'})
          await copy(text,'已复制总结请求，请粘贴到聊天框，检查后发送。')
        } else set({message:result?.message || '已放入聊天输入框，检查后再发送。'})
      } catch (error) {set({error:error.message || '无法准备总结请求，请重试。'})}
    }
    return h(F,null,button('让 AI 总结',request,{'data-key':'brief',disabled:tooMany || !!status.busy}),
      tooMany && h('small',{role:'status'},'每次最多总结 5 个会话，请先移除多选的会话。'),
      status.error && h('small',{role:'alert'},status.error),status.message && h('small',{role:'status'},status.message),copied)
  }
  function useCopy() {
    const app=useApp(),[state,setState]=React.useState(NONE)
    async function copy(text,done) {
      try {text=await safeExport(app,text)}
      catch {setState({message:'未能检查敏感内容，未复制。请重试。'});return}
      try {await navigator.clipboard.writeText(text);setState({message:done})}
      catch {setState({text,message:'系统没有允许写入剪贴板。请按 Ctrl+C 复制下面已选中的文字。'})}
    }
    return [copy,state.message && h(F,null,h('small',{role:'status'},state.message),
      state.text && h('textarea',{readOnly:true,value:state.text,'aria-label':'要复制的文字',ref:selectAll})),()=>setState(NONE)]
  }
  // A title or folder match. Both are shown without the Windows long-path prefix. The quote may be the
  // whole title, so the searched words inside it are marked when there are any.
  function marked(text,{quote,offset=0,words}) {
    const shown=displayPath(text)
    let parts=splitAt(shown,offset-(pointCount(String(text || ''))-pointCount(shown)),pointCount(quote || ''))
    if (parts[1]!==quote) {
      const at=quote?shown.indexOf(quote):-1
      parts=at<0?[shown,'','']:[shown.slice(0,at),quote,shown.slice(at+quote.length)]
    }
    const inner=highlightParts(parts[1],words)
    return parts[1]?h(F,null,parts[0],inner.length>1?inner.map((part,i)=>i%2?h('mark',{key:i},part):part):h('mark',null,parts[1]),parts[2]):shown
  }

  // ---- index state, filters, selection ----------------------------------------------------------

  function Missing({index}) {
    return h('ul',{className:'plain'},(index?.failed || LIST).map((s,i)=>h('li',{key:'f'+i},h('strong',null,s.label),' · '+(s.note || '没有读到')+' ',
        h('small',null,s.last_success?'上次读到 '+listStamp(s.last_success):'还没有成功读取过'))),
      (index?.pending || LIST).map((s,i)=>h('li',{key:'p'+i},h('strong',null,s.label),' · 等待读取')))
  }
  async function scanAllRange(app) {
    try {
      await app.job({op:'index_manage',action:'set_index_days',days:0})
      await app.update(undefined,'正在读取更早的会话。')
    } catch(error) {app.say('收录更早的会话失败：'+error.message,true)}
  }
  function PauseNotice() {
    const app=useApp(),[index]=useKept('index',null),[busy,setBusy]=React.useState(false),[error,setError]=React.useState('')
    if (!index?.paused) return null
    async function resume() {
      setBusy(true);setError('')
      try {
        await app.job({op:'index_manage',action:'resume'})
        app.renew();app.check()
        await app.update(undefined,'已恢复自动更新，正在读取新会话。')
      } catch(e) {setError('恢复失败：'+e.message)}
      finally {setBusy(false)}
    }
    return h('div',{className:'note caution',role:'status','data-key':'pause-notice'},
      '自动更新已暂停，新会话不会自动进来。 ',button('恢复',resume,{disabled:busy,'data-key':'resume-here'}),
      error && h('p',{role:'alert'},error))
  }
  function IndexStatus() {
    const app=useApp(),names=useNames(),[index]=useKept('index',null),[problem]=useKept('indexError','')
    const [updating]=useKept('updating',''),[notice]=useKept('notice',null),[open,show]=useKept('missing',false)
    const line=problem?{state:'partial',text:'读不到索引状态：'+problem}:indexLine(index,names,!!updating)
    const busy=line.state==='updating',missing=line.state==='partial' && !problem,hour=app.memory.answer(REPORTS)?.data.schedule?.hour ?? 23
    return h('div',{className:'index-status'},h('div',{className:'index-line'},h('i',{className:'dot '+line.state,'aria-hidden':true}),
        missing?button(line.text,()=>show(!open),{className:'index-text','aria-expanded':open}):h('span',{className:'index-text',title:line.text},line.text),
        button(h(F,null,busy?h('i',{className:'spinner','aria-hidden':true}):h('b',{'aria-hidden':true},'⟳'),h('span',null,' 刷新')),()=>app.update(),
          {className:'refresh','aria-label':'刷新',title:busy?'正在更新，再次点击会等待同一次更新':'读取本机来源的最新内容。每日 '+String(hour).padStart(2,'0')+':00（北京时间）自动汇总'})),
      h(Track,{on:busy,done:line.done}),
      missing && open && h(Missing,{index}),
      notice && h('p',{className:'muted',role:notice.alert?'alert':'status'},notice.text))
  }

  function RangeBar({status}) {
    const app=useApp(),[index]=useKept('index',null),[busy,setBusy]=React.useState(false),[error,setError]=React.useState('')
    const current=rangeBarState(status?.index || index)
    async function setRange(days) {
      setBusy(true);setError('')
      try {
        await app.job({op:'index_manage',action:'set_index_days',days})
        await app.update(undefined,days===0?'正在调整收录范围。':`正在调整收录范围为最近 ${days} 天。`)
      } catch(problem) {setError(problem.message);app.say('设置收录范围失败：'+problem.message,true)}
      finally {setBusy(false)}
    }
    return h('section',{className:'rangebar','aria-label':'收录范围'},
      h('div',{className:'range-actions'},
        h('strong',null,'收录范围'),
        current.current && h('span',{className:'range-current'},current.current),
        current.buttons.map(item=>button(item.days===0?'全部':item.days+'天',()=>setRange(item.days),{
          key:item.days,disabled:busy,'aria-pressed':item.active,'data-range':item.days}))),
      h('p',{className:'muted'},'缩小范围不会删除已收录的内容。'),
      current.days!==undefined && current.older>0 &&
        h('small',{className:'range-note'},`另有 ${current.older} 个更早的会话未收录`),
      error && h('small',{className:'range-error',role:'alert'},error))
  }
  function ModelDownload({status,inline=false}) {
    const app=useApp(),[busy,setBusy]=React.useState(false),[error,setError]=React.useState('')
    const model=modelButtonState(status,options.modelDownload)
    if (!status || !model.visible || inline && status.model?.ready===true) return null
    if (status?.model?.ready===true)
      return h('div',{className:'model-download-row'},h('strong',null,'语义模型'),
        h('span',{className:'muted'},'语义检索已就绪，换个说法也能搜到'))
    async function download() {
      setBusy(true);setError('')
      try {await app.job({op:'bohrium_download_model'});app.renew();await app.check()}
      catch(problem) {setError(problem.message);app.say('模型下载未开始：'+problem.message,true)}
      finally {setBusy(false)}
    }
    return h('div',{className:'model-download-row'+(inline?' inline':'')},
      !inline && h('strong',null,'语义模型'),
      button(error?'重试下载':model.label,download,{className:'model-download',disabled:busy || model.disabled,
        title:error || model.reason || model.label,'aria-label':error?'重试下载':model.label}),
      (error || model.reason) && h('small',{className:'range-error',role:'alert'},error || model.reason),
      model.busy && h('small',{className:'muted',role:'status'},model.note || '下载期间可以照常搜索'),
      !inline && !model.busy && h('small',{className:'muted'},status.model?.bundled?'已内置推理组件，只需下载模型。':'装好后，换个说法也能搜到'))
  }
  function Coverage() {
    const app=useApp(),names=useNames(),[index]=useKept('index',null),[problem]=useKept('indexError','')
    const [updating]=useKept('updating',''),[open,show]=useKept('missing',false)
    const line=problem?{state:'problem',text:'读不到索引状态：'+problem}:indexLine(index,names,!!updating)
    const older=index?.range?.older || 0,days=index?.range?.days,
      failed=index?.failed?.length || 0,pending=index?.pending?.length || 0,missing=failed+pending
    if (line.state==='updating') {
      const detail=line.text.replace(/^正在更新\s*·?\s*/,'')
      return h(F,null,h('p',{className:'coverage muted','data-key':'coverage'},
        h('i',{className:'spinner','aria-hidden':true}),'正在读取 '+detail),
        h(Track,{on:true,done:line.done}))
    }
    if (line.state==='problem') return h('p',{className:'coverage note caution','data-key':'coverage'},line.text)
    if (line.state==='unknown') return h('p',{className:'coverage muted','data-key':'coverage'},line.text)
    if (line.state==='not_built') return h('p',{className:'coverage muted','data-key':'coverage'},'还没有读取过会话记录 · ',
      link('现在读取',()=>app.update(undefined,'正在读取本机上的会话记录。')))
    return h(F,null,h('p',{className:'coverage muted','data-key':'coverage'},
      `已收录 ${Number(index?.documents)||0} 个会话（${days===0?'全部':'最近 '+(Number.isInteger(days)?days:30)+' 天'}）`,
      older>0 && h(F,null,' · 还有 '+older+' 个更早的 ',link('也收录',()=>scanAllRange(app))),
      missing>0 && h(F,null,' · 有 '+missing+' 个来源没有读到 ',link('看原因',()=>show(!open),{'aria-expanded':open}))),
      missing>0 && open && h(Missing,{index}))
  }

  // Keep detailed index controls behind the existing status line; active model installs refresh in place.
  function IndexManage() {
    const app=useApp(),state=useRemote({op:'index_manage',action:'status'})
    const [busy,setBusy]=React.useState(''),[confirming,setConfirming]=React.useState(''),[message,say]=React.useState(null)
    async function run(action,extra,note,then) {
      setBusy(action)
      try {
        await app.job({op:'index_manage',action,...extra})
        say({text:note})
        app.renew();setConfirming('')
        if (then) await then()
        await app.check()
      } catch(error) {say({text:'操作没有完成：'+error.message,alert:true})}
      finally {setBusy('')}
    }
    const resume=()=>run('resume',{},'已恢复自动更新。',()=>app.update(undefined,'正在读取新会话并补建索引。'))
    const pause=()=>run('pause',{},'已暂停自动更新，仍可搜索已收录的会话。')
    const mode=next=>next==='keyword'
      ? run('set_model_mode',{mode:'keyword'},'已改用仅关键词检索，不再建立语义向量。')
      : run('set_model_mode',{mode:'auto'},'已恢复自动语义索引。',()=>app.update(undefined,'已恢复自动语义索引，正在后台补建。'))
    const rebuild=what=>run('rebuild',{mode:what,confirm:true},what==='all'?'已开始重建全部索引，正在后台读取。':'已开始重建向量索引，关键词索引保留。',
      ()=>app.update(undefined,what==='all'?'正在重建全部索引。':'正在重建语义向量。'))
    const clear=()=>run('clear',{confirm:true},'已清除派生索引；原始会话、已关联目录和手动词表没有改动。')
    return h('div',{className:'manage','data-key':'manage',role:'group','aria-label':'索引管理'},ready(state,status=>{
      const line=manageState(status),rows=manageRows(status),details=manageDetails(status),paused=!!status.paused,keyword=details.mode==='keyword'
      const act=(label,action,props={})=>button(label,action,{disabled:!!busy,...props})
      return h(F,null,
        h('p',{className:'manage-state','data-state':line.state},h('i',{className:'dot '+line.state,'aria-hidden':true}),h('span',null,line.text)),
        h('ul',{className:'manage-rows'},rows.map(row=>h('li',{key:row.key,'data-key':'manage:'+row.key},
          h('i',{className:'dot '+row.state,'aria-hidden':true}),h('strong',null,row.label),h('span',null,row.value)))),
        h('dl',{className:'manage-facts'},
          h('div',null,h('dt',null,'模型'),h('dd',null,details.model,details.modelNote && h('small',null,' · '+details.modelNote))),
          h('div',null,h('dt',null,'磁盘占用'),h('dd',null,details.disk)),
          h('div',null,h('dt',null,'最近成功'),h('dd',null,details.last)),
          details.failure && h('div',null,h('dt',null,'失败原因'),h('dd',null,h('span',{role:'alert'},details.failure))),
          details.pendingTerms!=null && h('div',null,h('dt',null,'待确认术语'),h('dd',null,details.pendingTerms+' 条（在词表面板中确认）'))),
        (details.model.startsWith('不可用') || details.model.includes('安装中')) && h('p',{className:'muted'},
          options.modelDownload
            ? '模型缺失或损坏不影响关键词检索。玻尔版不会自动下载；可在上面的「语义模型」下载，失败后可重试。'
            : '模型缺失或损坏不影响关键词检索。DSH 桌面版首次加载后会自动下载公开的 MiniLM 模型并安装 CPU 推理依赖（约 135 MB，不上传会话）；设置 AGENT_MEMORY_AUTO_MODEL=0 可关闭。'),
        h('p',{className:'muted'},'暂停后，新会话不会自动进来；手动刷新和勾选来源仍然有效。'),
        h('div',{className:'row manage-actions'},
          act(paused?'恢复自动更新':'暂停自动更新',()=>paused?resume():pause(),{'data-key':'manage:'+(paused?'resume':'pause'),'aria-pressed':paused}),
          act(h(F,null,busy?h('i',{className:'spinner','aria-hidden':true}):null,'重试 / 增量检查'),()=>app.update(undefined,'正在增量检查并补建索引。'),{'data-key':'manage:retry'}),
          act(keyword?'恢复自动向量':'仅用关键词',()=>mode(keyword?'auto':'keyword'),{'data-key':'manage:mode','aria-pressed':keyword}),
          act('重建向量',()=>setConfirming('vectors'),{'data-key':'manage:rebuild-vectors'}),
          act('重建全部索引',()=>setConfirming('all'),{'data-key':'manage:rebuild-all'}),
          act('清除个人索引',()=>setConfirming('clear'),{'data-key':'manage:clear',className:'link'})),
        confirming && h('div',{className:'manage-ask',role:'alertdialog','aria-label':'确认索引操作'},
          h('p',null,confirming==='clear'
            ? '清除会删除派生索引：关键词索引、语义向量、日报缓存与个人词表统计；不会删除原始聊天、已关联目录、来源设置和手动词表 aliases.json。需要时再读取即可重建。'
            : confirming==='all'
              ? `重建全部索引会清空关键词索引、语义向量与日报缓存，并按当前索引范围（${rangeName(status.index?.range?.days)}）从原始会话重新读取；原始聊天和手动词表不变。`
              : '重建向量会清空现有语义向量并重新编码；关键词索引保留，原始聊天不变。'),
          h('div',{className:'row'},
            act(confirming==='clear'?'确认清除个人索引':confirming==='all'?'确认重建全部索引':'确认重建向量',
              ()=>confirming==='clear'?clear():rebuild(confirming),{'data-key':'manage:confirm',className:'primary'}),
            act('取消',()=>setConfirming(''),{'data-key':'manage:cancel'}))),
        message && h('p',{className:message.alert?'note caution':'muted',role:message.alert?'alert':'status'},message.text),
        status.vocab && h(VocabManage))
    }))
  }

  // The vocabulary module owns its data. This is only a small entry: pending/confirmed terms and
  // relations, confirm/reject/rename/delete, pause automatic accumulation, enhancement and clear.
  function VocabManage() {
    const app=useApp(),state=useRemote({op:'vocab',limit:12})
    const [busy,setBusy]=React.useState(''),[editing,setEditing]=React.useState(null),[message,say]=React.useState(null),[confirmClear,setConfirmClear]=React.useState(false)
    async function act(op,args,note) {
      setBusy(op)
      try {await app.job({op,...args});say({text:note});setEditing(null);setConfirmClear(false);app.renew();await app.check()}
      catch(error) {say({text:'词表操作没有完成：'+error.message,alert:true})}
      finally {setBusy('')}
    }
    const decide=(kind,id,action,extra={})=>act('vocab_decide',{kind,id,action,...extra},
      action==='confirm'?'已确认。':action==='reject'?'已拒绝。':action==='rename'?'已改名并确认。':action==='delete'?'已删除。':'已恢复为待确认。')
    return h('div',{className:'vocab','data-key':'vocab','role':'group','aria-label':'个人词表管理'},ready(state,data=>{
      const paused=!!data.paused,enhance=data.enhance!==false,terms=data.terms || LIST,relations=data.relations || LIST
      const stats=data.stats || NONE,statusLabel=value=>value==='confirmed'?'已确认':value==='rejected'?'已拒绝':value==='deleted'?'已删除':'待确认'
      return h(F,null,
        h('p',{className:'muted'},'个人词表由会话自动积累，与手动词表 aliases.json 并存；确认后才会用于检索扩展。'),
        h('div',{className:'row vocab-head'},
          button(paused?'恢复自动积累':'暂停自动积累',()=>act('vocab_pause',{paused:!paused},paused?'已恢复自动积累个人词表。':'已暂停自动积累个人词表。'),{'data-key':'vocab:pause','aria-pressed':paused,disabled:!!busy}),
          button(enhance?'关闭个人词表增强':'开启个人词表增强',()=>act('vocab_settings',{enhance:!enhance},enhance?'已关闭个人词表增强。':'已开启个人词表增强。'),{'data-key':'vocab:enhance','aria-pressed':enhance,disabled:!!busy}),
          button('重建词表',()=>act('vocab_rebuild',{},'已重建个人词表。'),{'data-key':'vocab:rebuild',disabled:!!busy}),
          button('清空个人词表',()=>setConfirmClear(true),{'data-key':'vocab:clear',className:'link',disabled:!!busy})),
        h('p',{className:'muted'},'待确认词条 '+(stats.candidate_terms ?? 0)+' · 已确认 '+(stats.confirmed_terms ?? 0)+' · 待确认关系 '+(stats.pending_relations ?? 0)+' · 已确认关系 '+(stats.confirmed_relations ?? 0)),
        confirmClear && h('div',{className:'manage-ask',role:'alertdialog','aria-label':'确认清空个人词表'},
          h('p',null,'清空个人词表会删除自动积累的词条、别名关系与确认记录；手动词表 aliases.json 和原始会话不受影响。'),
          h('div',{className:'row'},button('确认清空词表',()=>act('vocab_clear',{},'已清空个人词表；手动词表 aliases.json 未改动。'),{'data-key':'vocab:confirm-clear',className:'primary',disabled:!!busy}),
            button('取消',()=>setConfirmClear(false),{'data-key':'vocab:cancel-clear'}))),
        terms.length>0 && h('ul',{className:'vocab-list','aria-label':'词条'},terms.map(item=>{
          const key='term:'+item.id,label=item.term || item.surface || item.id
          return h('li',{key,'data-key':'vocab:'+key,className:'vocab-item'},
            h('div',{className:'vocab-line'},h('strong',null,label),h('small',null,statusLabel(item.status)+(item.sessions?' · '+item.sessions+' 个会话':'')+(item.category?' · '+item.category:''))),
            h('div',{className:'row vocab-actions'},
              item.status!=='confirmed' && button('确认',()=>decide('term',item.id,'confirm'),{'data-key':'vocab:confirm:'+key,disabled:!!busy}),
              item.status!=='rejected' && button('拒绝',()=>decide('term',item.id,'reject'),{'data-key':'vocab:reject:'+key,disabled:!!busy}),
              button('改名',()=>setEditing({key,kind:'term',id:item.id,surface:label}),{'data-key':'vocab:rename:'+key,disabled:!!busy}),
              item.status!=='candidate' && button('恢复待确认',()=>decide('term',item.id,'reset'),{'data-key':'vocab:reset:'+key,disabled:!!busy}),
              button('删除',()=>decide('term',item.id,'delete'),{'data-key':'vocab:delete:'+key,disabled:!!busy})))
        })),
        relations.length>0 && h('ul',{className:'vocab-list','aria-label':'别名关系'},relations.map(item=>{
          const key='rel:'+item.id,label=(item.short || '')+' → '+(item.long || '')
          return h('li',{key,'data-key':'vocab:'+key,className:'vocab-item'},
            h('div',{className:'vocab-line'},h('strong',null,label),h('small',null,statusLabel(item.status)+(item.direction?' · '+item.direction:'')+(item.sessions?' · '+item.sessions+' 个会话':''))),
            h('div',{className:'row vocab-actions'},
              item.status!=='confirmed' && button('确认',()=>decide('relation',item.id,'confirm'),{'data-key':'vocab:confirm:'+key,disabled:!!busy}),
              item.status!=='rejected' && button('拒绝',()=>decide('relation',item.id,'reject'),{'data-key':'vocab:reject:'+key,disabled:!!busy}),
              button('改名',()=>setEditing({key,kind:'relation',id:item.id,short:item.short || '',long:item.long || ''}),{'data-key':'vocab:rename:'+key,disabled:!!busy}),
              item.status!=='pending' && button('恢复待确认',()=>decide('relation',item.id,'reset'),{'data-key':'vocab:reset:'+key,disabled:!!busy}),
              button('删除',()=>decide('relation',item.id,'delete'),{'data-key':'vocab:delete:'+key,disabled:!!busy})))
        })),
        !terms.length && !relations.length && h('p',{className:'muted'},'还没有待确认或已确认的词条与关系。'),
        editing && h('div',{className:'row vocab-edit','data-key':'vocab:editor'},
          editing.kind==='term'
            ? h('input',{value:editing.surface,onChange:e=>setEditing({...editing,surface:e.target.value}),'aria-label':'改名后的词条','data-key':'vocab:draft'})
            : h(F,null,h('input',{value:editing.short,onChange:e=>setEditing({...editing,short:e.target.value}),'aria-label':'简称','data-key':'vocab:short'}),
                h('input',{value:editing.long,onChange:e=>setEditing({...editing,long:e.target.value}),'aria-label':'全称','data-key':'vocab:long'})),
          button('保存改名',()=>decide(editing.kind,editing.id,'rename',editing.kind==='term'?{surface:editing.surface.trim()}:{short:editing.short.trim(),long:editing.long.trim()}),{'data-key':'vocab:save-rename',className:'primary',disabled:!!busy}),
          button('取消改名',()=>setEditing(null),{'data-key':'vocab:cancel-rename'})),
        message && h('p',{className:message.alert?'note caution':'muted',role:message.alert?'alert':'status'},message.text))
    }))
  }

  const toggled=(list,item,same)=>list.some(same)?list.filter(x=>!same(x)):[...list,item]
  function Filters({projects}) {
    const app=useApp(),names=useNames(),[filters]=useKept('filters',NO_FILTERS),[sort,setSort]=useKept('sort','relevance'),[found]=useKept('found',null)
    const groups=React.useMemo(()=>projectGroups(projects),[projects]),here=app.project?.cwd
    const chosen=g=>x=>sameProject(x,g)
    const available=[...new Set([...projects.map(p=>p.framework),...(found?.hits.candidates || LIST).map(c=>c.source).filter(Boolean),...filters.frameworks])].sort()
    const date=key=>h('label',null,key==='from'?'从 ':'到 ',h('input',{type:'date',value:filters[key],max:beijingDay(Date.now()),onChange:e=>app.filter({[key]:e.target.value})}))
    return h(F,null,h('div',{className:'row filters compact'},
      selectBox('排序',sort,value=>{setSort(value);app.again()},sortOptions),
      selectBox('来源','',value=>value && app.filter({frameworks:toggled(filters.frameworks,value,x=>x===value)}),
        [['',filters.frameworks.length?'已选 '+filters.frameworks.length+' 个来源':'全部来源'],...available.map(f=>[f,(filters.frameworks.includes(f)?'✓ ':'')+(names[f] || f)])]),
      selectBox('项目','',value=>{
        if (value==='all') app.filter({groups:LIST})
        else if (value==='here') app.filter({groups:[app.here]})
        else if (value) {const g=groups[value];app.filter({groups:toggled(filters.groups.filter(x=>!x.here),{id:g.id,path:g.path,label:g.label},chosen(g))})}
      },[['',filters.groups.length?filters.groups[0].here?'当前项目':'已选 '+filters.groups.length+' 个项目':here?'全部项目':'全部项目'],
        ...(here?[['here','当前项目 · '+app.here.label],['all','全部项目']]:LIST),
        ...groups.map((g,i)=>[String(i),(filters.groups.some(chosen(g))?'✓ ':'')+g.label+(g.path?' · '+g.path:'')])]),
      selectBox('时间',filters.time,time=>app.filter({time}),[['','全部时间'],['7','近 7 天'],['30','近 30 天'],['custom','自定义日期']])),
      filters.time==='custom' && h('div',{className:'row filters'},date('from'),date('to')))
  }
  function Chips() {
    const app=useApp(),names=useNames(),[filters]=useKept('filters',NO_FILTERS),chips=filterChips(filters,names)
    return chips.length>0 && h('div',{className:'row chips',role:'group','aria-label':'当前筛选'},chips.map(c=>
      button(h(F,null,h('span',null,c.text),h('b',{'aria-hidden':true},'×')),()=>app.filter(c.patch),
        {key:c.key,className:'chip',title:c.path || c.text,'aria-label':'移除筛选 '+c.text})))
  }
  // Why nothing was found. "No match" is only said when the index is complete for this request.
  function EmptyResult({found}) {
    const app=useApp(),names=useNames(),[filters]=useKept('filters',NO_FILTERS),[index]=useKept('index',null),[updating]=useKept('updating','')
    const {hits,query}=found,status=index?.running || updating?'updating':hits.status,limits=filterChips(filters,names)
    const range=hits.index?.range,older=range?.older>0 && range.days>0
    const card=(title,text,...rest)=>h('div',{className:'empty','data-status':status},h('h2',null,title),text && h('p',null,text),...rest)
    const olderNote=older && h('p',{className:'muted'},`另有 ${range.older} 个更早的会话没有收录，可能在里面。`)
    const scanAll=older && h('div',{className:'row'},button('也收录更早的会话',()=>scanAllRange(app),{className:'primary'}))
    if (status==='updating') {
      const line=indexLine(index,names,true)
      return card('正在更新，结果会自动补上',line.text,h(Track,{on:true,done:line.done}))
    }
    if (status==='not_built') return card('还没有读取过会话记录','读取全程在本机完成，读完后这次搜索会自动补上结果。',
      h('div',{className:'row'},button('现在读取',()=>app.update(undefined,'正在读取本机上的会话记录。'),{className:'primary'})))
    if (status==='partial') return card('已读取的来源里没有找到','下面还有来源没有读到，结果可能不完整。',
      h(Missing,{index:hits.index}),olderNote,
      h('div',{className:'row'},button('重试',()=>app.update(),{className:'primary'})),scanAll)
    return card('没有找到「'+query+'」','可以换一种说法：更短的关键词、文件名、编号，或当时可能用过的词。',
      olderNote,scanAll,
      limits.length>0 && h('div',{className:'row'},h('span',null,'现在只看 '+limits.map(c=>c.text).join('、')),button('清除筛选',()=>app.filter(NO_FILTERS),{className:'primary'})))
  }
  function PickSession({item}) {
    const app=useApp(),[basket]=useKept('basket',NO_BASKET)
    return h('input',{type:'checkbox',checked:basket.sessions.some(s=>s.session===item.session),onChange:()=>app.toggleSession(item),'aria-label':'选择会话 '+clean(item.title || item.session)})
  }
  function PickPassage({passage}) {
    const app=useApp(),[basket]=useKept('basket',NO_BASKET),key=passageKey(passage),has=basket.passages.some(p=>passageKey(p)===key)
    return link(has?'✓ 已加入交接':'加入交接',()=>app.togglePassage(passage),{'aria-pressed':has,title:has?'再次点击移除':'把这段原话放进已选内容'})
  }

  // ---- results ----------------------------------------------------------------------------------

  function Segments({id,session,title,framework,query=''}) {
    const app=useApp(),[byTopic,rank]=useKept(id+':topic',Boolean(query)),[offset,page]=useKept(id+':page',0),[basket]=useKept('basket',NO_BASKET)
    const state=useRemote({op:'segments',session,query:byTopic?query:'',offset},true),top=usePageTop(offset,state.pending)
    const picked=new Set(basket.passages.map(passageKey))
    return h('div',{ref:top,className:'locations'},ready(state,data=>!data.total ? h('p',{className:'muted'},'此会话还没有完成全文分段索引') : h(F,null,
      h('div',{className:'row'},h('strong',null,'共 '+data.total+' 段'),query && selectBox('分段排序',byTopic?'topic':'original',value=>{rank(value==='topic');page(0)},
        [['topic','语义相关度'],['original','原文顺序']])),
      data.error && h('small',{role:'status'},data.error),
      data.hits.map(hit=>{
        const {slot,reference,offset:at,quote,role,time,turn}=hit,passage={session,title,framework,reference,offset:at,quote,role,time,turn,slot}
        return h('div',{key:slot,className:'passage'},!reference ? h('span',null,h('small',{className:'meta'},'会话标题 '),clean(quote)) : h(F,null,
          h('input',{type:'checkbox',checked:picked.has(passageKey(passage)),onChange:()=>app.togglePassage(passage),'aria-label':'选择第 '+(slot+1)+' 段'}),
          button(h(F,null,h('small',{className:'meta'},'第 '+turn+' 条发言 · '+roles[role]+(time?' · '+listStamp(time):'')),h('span',null,clean(quote))),
            ()=>app.openHit(passage),{className:'passage-row','data-key':id+':'+slot})))
      }),
      pages(offset,12,page,offset+12<data.total))))
  }

  function HitPositions({id,session,title,query}) {
    const app=useApp(),[offset,page]=useKept(id+':page',0),squeeze=value=>value.replace(/\s+/g,' ')
    const state=useRemote({op:'locations',query,session,offset},true),top=usePageTop(offset,state.pending)
    return h('div',{ref:top,className:'locations'},ready(state,data=>h(F,null,h('small',{role:'status'},'共 '+data.total+' 处'),
      data.hits.map((hit,i)=>button(h(F,null,
        h('small',{className:'meta'},(hit.field==='message'?'第 '+hit.number+' 条发言 · '+roles[hit.role]:hit.field==='title'?'会话标题':'工作目录')+' · 第 '+hit.line+' 行'+(hit.time?' · '+listStamp(hit.time):'')),
        h('span',{className:'clamp-3'},squeeze(hit.before),h('mark',null,hit.quote),squeeze(hit.after))),
        ()=>app.openHit({...hit,turn:hit.number,session,title}),{key:offset+i,className:'passage-row','data-key':id+':'+(offset+i)})),
      pages(offset,12,page,offset+12<data.total))))
  }

  function Member({c,query,lead=false,recent=false}) {
    const app=useApp(),[filters]=useKept('filters',NO_FILTERS),id=JSON.stringify([c.session,query])
    const [segments,showSegments]=useKept('row:s:'+id+':'+recent,false),[places,showPlaces]=useKept('row:p:'+id,false),[more,showMore]=useKept('row:more:'+id+':'+recent,false)
    const {hit,semantic}=c,matched=c.matched || LIST,words=[query,...matched].join(' '),about={session:c.session,title:c.title}
    const field=hit?.field && hit.field!=='message'?hit.field:'',project=projectOf(c.group,c.project)
    const only=filters.groups.length===1 && sameProject(filters.groups[0],project)
    const related=matched.filter(word=>!query.toLocaleLowerCase().includes(word.toLocaleLowerCase()))
    const read=()=>hit?app.openHit({...hit,...about,words}):semantic?app.openHit({...semantic,...about,words}):
      app.open({kind:'reader',session:c.session,title:c.title})
    const continueChat=()=>app.open({kind:'handoff',query,sessions:[c.session],title:c.title})
    const projectFilter=(lead || recent) && c.project && !only && button('只看此项目',()=>app.filter({groups:[project]}),{title:project.path})
    const moreActions=recent
      ? h(F,null,button(segments?'收起分段':'按段浏览',()=>showSegments(!segments),{'aria-expanded':segments}),projectFilter)
      : h(F,null,button(segments?'收起分段':'按段浏览',()=>showSegments(!segments),{'aria-expanded':segments}),
          (hit || matched.length>0) && button(places?'收起位置':'所有出现的位置',()=>showPlaces(!places),{'aria-expanded':places}),
          hit && semantic && button('看相近的原话',()=>app.openHit({...semantic,...about,words}),{'data-key':'near:'+c.session}),projectFilter)
    return h(F,null,recent
        ? c.request && h('p',{className:'snippet clamp-3'},highlighted(c.request,query))
        : h(F,null,related.length>0 && h('small',null,'按近义词找到：'+related.join('、')),
            hit && h('p',{className:'snippet clamp-3'},field && h('strong',null,field==='title'?'标题命中　':'目录命中　'),highlighted(hit.quote,words)),
            semantic && h('p',{className:'snippet clamp-3'},h('strong',null,'意思相近 · '+(semantic.role==='user'?'你说的':semantic.role==='assistant'?'助手说的':'标题')+'　'),highlighted(semantic.quote,words))),
      h('div',{className:'result-actions'},
        button('接着聊',continueChat,{className:'primary small','data-key':'go:'+c.session}),
        button('看原话',read,{'data-key':'read:'+c.session}),
        button('更多',()=>showMore(!more),{'aria-expanded':more,'data-key':'more:'+c.session})),
      more && h('div',{className:'result-actions more-actions'},h(Brief,{items:[about]}),moreActions),
      segments && h(Segments,{id:'row:segments:'+id,framework:c.source || c.framework,query,...about}),
      !recent && places && h(HitPositions,{id:'row:places:'+id,query,...about}))
  }

  function SessionCard({c,query,recent=false,compare=false,children}) {
    const app=useApp(),path=displayPath(c.project),open=()=>app.open({kind:'reader',session:c.session,title:c.title})
    const item={session:c.session,title:c.title,framework:c.source || c.framework,project:c.project}
    return h('article',{className:'result-card'},
      h('div',{className:'result-title'},(!recent || compare) && h(PickSession,{item}),
        c.session===options.currentSession && h('small',{className:'muted'},'当前会话'),
        button(clean(c.title) || '未命名会话',open,{className:'title clamp-2','data-key':'title:'+c.session,title:'打开此会话全文'})),
      h('div',{className:'result-meta'},
        h('strong',{className:'project-name',title:path},displayProject(c.project)),
        h('span',{'aria-hidden':true},' · '),h(Source,{id:c.source || c.framework,label:c.framework}),
        h('span',{'aria-hidden':true},' · '),h('small',null,timeTag(c.updated))),
      h(Member,{c,query,lead:!recent,recent}),
      children)
  }
  function Result({c,query}) {
    const app=useApp(),open=x=>()=>app.open({kind:'reader',session:x.session,title:x.title})
    const mark=x=>(x.updated?listStamp(x.updated):'时间未记录')+' · '+x.session.slice(-8)
    const others=c.others?.length>0 && h(Fold,{id:'row:others:'+JSON.stringify([c.session,query]),
      summary:'同目录、标题显示相同的其他会话（'+c.others.length+'）'},c.others.map(x=>{
        const item={session:x.session,title:x.title,framework:x.source || x.framework,project:x.project}
        return h('div',{key:x.session,className:'member'},h('div',{className:'row'},h(PickSession,{item}),
          link(mark(x),open(x),{'data-key':'title:'+x.session})),h(Member,{c:x,query}))
      }))
    return h(SessionCard,{c,query},others)
  }

  // Comparisons made by the agent in a chat of this host. Every chat keeps its own latest one.
  function RecentPairs() {
    const app=useApp(),[state,setState]=useKept('recent',NONE)
    const open=pair=>{setState(NONE);app.open({kind:'report',a:pair.a,b:pair.b,query:pair.query || ''})}
    async function ask() {
      setState({busy:true})
      try {
        const last=await app.job({op:'latest_pair'}),same=p=>p.a===last.a && p.b===last.b && p.chat===last.chat
        const pairs=(last.recent?.length?last.recent:last.a?[last]:[]).map(p=>({...p,available:p.available || (same(p)?last.available:null) || NONE}))
        if (!pairs.length) return setState({error:'还没有在聊天中完成的双会话比较。'})
        if (pairs.length===1 && pairs[0].available.a!==false && pairs[0].available.b!==false) return open(pairs[0])
        setState({pairs})
      } catch(error) {setState({error:error.message})}
    }
    const side=(p,key)=>key.toUpperCase()+' · '+(clean(p.titles?.[key]) || p[key])+(p.available[key]===false?'（已不在索引中）':'')
    return h(F,null,button('打开最近一次聊天比较',ask,{disabled:!!state.busy,'data-key':'recent',title:'打开在'+(options.hostName || '聊天')+'里让 Agent 做过的比较'}),
      state.error && h('p',{className:'note',role:'status'},state.error),
      state.pairs && h('ul',{className:'plain','aria-label':'选择一次聊天比较'},state.pairs.map((p,i)=>{
        const lost=p.available.a===false || p.available.b===false
        return h('li',{key:i,className:'item'},h('strong',null,p.query?'「'+p.query+'」':'未填写主题'),' ',h('small',null,when(p.created)+(p.chat?' · 聊天 '+String(p.chat).slice(-8):'')),
          h('div',null,side(p,'a')),h('div',null,side(p,'b')),
          lost?h('small',null,'有一侧会话已不在索引中，无法再打开这次比较。'):link('打开这次比较',()=>open(p),{'data-key':'recent:'+i}))
      })))
  }
  function CompareTools() {
    const app=useApp(),[{sessions}]=useKept('basket',NO_BASKET)
    return h('section',null,h('div',{className:'row'},h('small',{className:'muted'},sessions.length===2?'已选好两个会话，点底部的「比较」。':
        sessions.length>2?'比较需要正好两个会话，现在选了 '+sessions.length+' 个。':'勾选两个会话，再点底部的「比较」。已选 '+sessions.length+' / 2')),
      sessions.length>0 && h('div',{className:'row chips'},sessions.map((s,i)=>button(h(F,null,h('span',null,(sessions.length<3?'AB'[i]+' · ':'')+clean(s.title || s.session)),h('b',{'aria-hidden':true},'×')),
        ()=>app.toggleSession(s),{key:s.session,className:'chip',title:'移除此会话'}))),
      h('div',{style:{marginTop:8}},h(RecentPairs)))
  }

  function Settings({status}) {
    return h('section',{className:'settings','aria-label':'设置'},
      h(RangeBar,{status}),
      options.modelDownload && h(ModelDownload,{status}),
      h(IndexStatus),
      h(Fold,{id:'settings:advanced',summary:'高级：索引、词表与修复'},h(IndexManage)))
  }
  function Recent({compare=false}) {
    const app=useApp(),[filters]=useKept('filters',NO_FILTERS),[index]=useKept('index',null)
    const [limit,setLimit]=useKept('recent:limit',10)
    const [notice,setNotice]=React.useState(''),state=useRemote({op:'recent',limit:limit+(options.currentSession?1:0),preview:true,scope:scopeOf(filters)},true,index?.revision)
    const rows=state.data?.sessions || LIST,current=options.currentSession && rows.find(c=>c.session===options.currentSession),
      sessions=rows.filter(c=>c!==current).slice(0,limit),
      total=Math.max(0,(Number(state.data?.total)||0)-(current?1:0)),
      scanning=!!(index?.running || state.data?.index?.running || state.pending && !state.data)
    const prompts=[
      ['接着上次的进度','列出我最近的会话，让我选一个，然后接着往下做。'],
      ['找一段讨论','帮我找一下以前的讨论，列出会话让我选。主题：'],
      ['对比两次方案','帮我找出以前的两次讨论，对照需求和结论有什么变化。主题：'],
    ]
    async function ask(prompt) {
      try {
        const result=await options.insertDraft(prompt)
        setNotice(result?.message || '已放入聊天输入框。')
      } catch(error) {setNotice('没有放入聊天输入框：'+error.message)}
    }
    return h('section',{className:'recent-section'},h('h2',null,'最近的会话'),
      current && h('div',{className:'active-conversation'},h(SessionCard,{c:current,query:'',recent:true,compare})),
      sessions.length>0?h('div',{className:'recent'},sessions.map(c=>h(SessionCard,{key:c.session,c,query:'',recent:true,compare:compare} ))):current?null:
        h('div',{className:'empty','data-status':scanning?'updating':'empty'},
          h('p',null,scanning?'正在读取这台电脑上的会话记录，读到的会先出现在这里':state.error?'暂时无法读取会话记录':'这里还没有会话'),
          !scanning && !state.error && app.here && h('p',{className:'muted'},'可以换成「全部项目」，或在「项目」页打开其他来源')),
      state.error && h('p',{className:'note caution',role:'alert'},state.error,' ',link('重试',state.retry)),
      total>sessions.length && link('再显示 20 个',()=>setLimit(limit+20),{'data-key':'recent:more'}),
      h('p',{className:'recent-prompts'},h('small',null,'也可以直接在聊天里问 AI：'),
        prompts.map(([label,prompt])=>options.insertDraft?button(label,()=>ask(prompt),{key:label,className:'small'}):h('span',{key:label},label))),
      notice && h('p',{role:'status',className:'muted'},notice))
  }
  function Finder({compare,projects,modelStatus}) {
    const app=useApp(),[filters]=useKept('filters',NO_FILTERS),[input,setInput]=useKept('input',''),
      [filtersOpen,showFilters]=useKept('filters:open',false),[asking]=useKept('asking',null),
      [found]=useKept('found',null),[error]=useKept('searchError','')
    const hits=found?.hits,top=usePageTop(found?.offset || 0,!!asking)
    const here=app.here,hereOn=!!here && filters.groups.some(g=>g.here),allOn=!hereOn && !filters.groups.length
    const filterToggle=button('筛选',()=>showFilters(!filtersOpen),{'aria-expanded':filtersOpen,'data-key':'filters'})
    return h(F,null,h('section',{className:'finder'},compare && h('h2',null,'比较'),
      h('form',{className:'row',role:'search',onSubmit:e=>{e.preventDefault();app.search({query:input})}},
        h('input',{type:'search',value:input,onChange:e=>setInput(e.target.value),placeholder:'当时说过的话、文件名或关键词','aria-label':'搜索会话',onKeyDown:e=>{if (e.key==='Escape' && !e.nativeEvent.isComposing) app.clear()}}),
        h('button',{type:'submit',className:'primary',disabled:!input.trim()},'搜索'),
        !here && filterToggle),
      here && h('div',{className:'row finder-controls'},
        h('div',{className:'scope-segments','role':'group','aria-label':'项目范围','data-key':'project-scope'},
          button('当前项目',()=>app.filter({groups:[here]}),{'aria-pressed':hereOn}),
          button('全部项目',()=>app.filter({groups:LIST}),{'aria-pressed':allOn})),
        filterToggle),
      filtersOpen && h(Filters,{projects}),
      h(Chips),
      h(Coverage),
      !compare && modelStatus && modelButtonState(modelStatus,options.modelDownload).visible && modelStatus.model?.ready!==true && h('div',{className:'model-hint'},
        h('span',null,'现在按关键词找。'),h(ModelDownload,{status:modelStatus,inline:true}),
        !['starting','downloading','installing','verifying'].includes(modelStatus?.model?.install?.state) &&
          h('small',{className:'muted'},'装好后，换个说法也能搜到')),
      compare && h(CompareTools),
      h(Track,{on:!!asking}),
      error && h('p',{className:'note caution',role:'alert'},error),
      asking && !found && h('div',{role:'status','aria-label':'正在检索'},link('取消检索',app.clear),h('div',{className:'skeleton'}),h('div',{className:'skeleton'}),h('div',{className:'skeleton'})),
      found && h(F,null,
        h('div',{className:'row results-summary',ref:top,'data-key':'results',title:hits.semantic_error || undefined},
          hits.total>0 && h('strong',{role:'status'},'找到 '+hits.sessions+' 个会话'),
          hits.candidates.length>0 && link('把这些结果带进聊天',()=>app.open({kind:'handoff',query:found.query,sessions:hits.candidates.map(c=>c.session)}),
            {'data-key':'draft:results',title:hits.semantic_error || '使用本页列出的会话和当前筛选'}),
          link('清除',app.clear)),
        h('div',{className:'results'+(asking?' pending':''),'aria-busy':!!asking},hits.candidates.map(c=>h(Result,{key:c.session,c,query:found.query}))),
        !hits.total && h(EmptyResult,{found}),
        pages(found.offset,PAGE,offset=>app.search({query:found.query,offset}),found.offset+PAGE<hits.total))),
      !found && !asking && h(Recent,{compare}))
  }

  // Sessions and passages collected anywhere in the panel. The bar stays while pages change.
  function Basket() {
    const app=useApp(),[basket]=useKept('basket',NO_BASKET),[found]=useKept('found',null),[open,show]=useKept('basket:open',false)
    const [copy,copied,forget]=useCopy(),{sessions,passages}=basket,query=found?.query || '',pair=sessions.length===2
    React.useEffect(forget,[basket])
    if (!sessions.length && !passages.length) return null
    const remove=(action,label)=>button('×',action,{'aria-label':'移除 '+label,className:'link'})
    return h('div',{className:'basket',role:'region','aria-label':'已选内容'},
      open && h('ul',{className:'plain'},sessions.map((s,i)=>h('li',{key:s.session},
          link((pair?'AB'[i]+' · ':'')+clean(s.title || s.session),()=>app.open({kind:'reader',session:s.session,title:s.title}),{'data-key':'basket:'+s.session}),h(Source,{id:s.framework}),remove(()=>app.toggleSession(s),clean(s.title)))),
        bySession(passages).flat().map(p=>h('li',{key:passageKey(p)},link('「'+clean(p.quote).slice(0,60)+'」 '+clean(p.title),()=>app.openHit(p),{'data-key':'basket:'+passageKey(p)}),remove(()=>app.togglePassage(p),'这段原话')))),
      copied,
      h('div',{className:'row'},button('已选 '+[sessions.length && sessions.length+' 个会话',passages.length && passages.length+' 段原话'].filter(Boolean).join(' · ')+(open?' ▾':' ▴'),()=>show(!open),{className:'link grow','aria-expanded':open,title:'查看或移除已选内容'}),
        button('比较',()=>app.open({kind:'report',a:sessions[0].session,b:sessions[1].session,query}),{disabled:!pair,'data-key':'compare',title:pair?'':'需要正好两个会话'}),
        passages.length>0 && button('复制原话',()=>copy(passagesMarkdown(passages),'已复制 '+passages.length+' 段原话')),
        button('接着聊',()=>app.open({kind:'handoff',query}),{'data-key':'draft:basket',className:'primary'}),
        button('清空',app.emptyBasket)))
  }

  // ---- details ----------------------------------------------------------------------------------

  // The button appears only when the text is really cut off, which depends on the width of the panel.
  function Clamped({id,text}) {
    const [open,show]=useKept(id,false),[cut,setCut]=React.useState(false),node=React.useRef(null)
    React.useLayoutEffect(()=>{
      const measure=()=>setCut(node.current.scrollHeight>node.current.clientHeight+1),observer=new ResizeObserver(measure)
      measure()
      observer.observe(node.current)
      return ()=>observer.disconnect()
    },[open,text])
    return h(F,null,h('p',{ref:node,className:open?undefined:'clamp-6'},text),(open || cut) && link(open?'收起':'展开',()=>show(!open),{'aria-expanded':open}))
  }
  // Every quoted sentence names its speaker and leads back to its message.
  function Quote({id,e,lead,about=NONE,action='看原话',pick=true}) {
    const app=useApp(),title=about.title || e.title || ''
    return h('div',{className:'quote'},
      h('div',{className:'digest-meta'},e.kind && h('span',{className:'badge category'},e.kind),e.framework && h(Source,{id:about.source || e.framework}),
        h('small',null,[lead,!e.kind && roles[e.role],clean(title),when(e.time)].filter(Boolean).join(' · '))),
      h(Clamped,{id,text:e.quote+(e.clipped?'…':'')}),
      e.reference && h('div',{className:'result-actions'},link(action,()=>app.openHit({...e,title}),{'data-key':id}),
        pick && h(PickPassage,{passage:{session:e.session,title,framework:about.source || e.framework,reference:e.reference,offset:e.offset,quote:e.quote,role:e.role,time:e.time}})))
  }

  const gone={session_removed:'这个会话已不在索引里。它可能被删除、移动，或所属来源已关闭。',message_changed:'会话还在，但这条消息已被删除或改写。'}
  const positions={moved:'这句话在消息里的位置变了，已标出它现在的位置。',changed:'这条消息后来被改写，已经找不到当时的原话。下面先列当时的摘录，再列消息现在的内容。'}
  function EvidenceDetail({level}) {
    const app=useApp(),mark=React.useRef(null),[copy,copied]=useCopy()
    const {session,reference,offset,quote,turn}=level,state=useRemote({op:'evidence',session,reference,offset:offset>=0?offset:undefined,quote}),e=state.data
    const at=e?.position || NONE,exact=['exact','moved'].includes(at.state)
    const parts=React.useMemo(()=>exact?splitAt(e.text,at.offset,at.length):[e?.text || '','',''],[e])
    React.useLayoutEffect(()=>app.reveal(mark.current),[e])
    const old=quote && h('section',null,h('h2',null,'当时摘录'),h('div',{className:'quote'},h('p',null,quote)))
    const neighbour=(label,m)=>m && h(Fold,{id:level.id+':'+label,summary:label+' · '+(roles[m.role] || m.role)},h('pre',null,m.text))
    const visit=target=>link('打开所在会话',()=>app.open({kind:'reader',session,title:e.title || level.title,...target}),{'data-key':'visit'})
    const passage=exact && {session,title:e.title || level.title,framework:e.framework,reference,offset:at.offset,quote:parts[1],role:e.role,time:e.time,turn}
    return h('section',null,h(Crumb,{label:clean(e?.title || level.title) || '会话原话'}),ready(state,()=>e.missing ?
      h(F,null,h('p',{className:'note caution',role:'alert'},gone[e.reason] || '原消息已变化或移除。'),old,e.reason!=='session_removed' && visit()) :
      h(F,null,h('div',{className:'digest-meta'},h(Source,{id:e.framework}),h('small',null,[roles[e.role],e.time?stamp(e.time)+'（北京时间）':'时间未记录'].join(' · '))),
        h('div',{className:'result-actions'},visit({reference}),passage && h(PickPassage,{passage}),passage && link('复制原话',()=>copy(passagesMarkdown([passage]),'已复制这段原话'))),copied,
        positions[at.state] && h('p',{className:'note'+(at.state==='changed'?' caution':''),role:'status'},positions[at.state]),
        at.state==='changed' && h(F,null,old,h('h2',null,'消息现在的内容')),
        neighbour('上一条发言',e.previous),
        h('pre',null,parts[0],parts[1] && h('mark',{ref:mark},parts[1]),parts[2]),
        neighbour('下一条发言',e.following))))
  }

  // A link inside a quoted message must never replace the page of the host, and a relative one leads nowhere.
  function outside(event) {
    const link=event.target.closest?.('a')
    if (!link) return
    event.preventDefault()
    if (/^https?:/i.test(link.getAttribute('href') || '')) window.open(link.href,'_blank','noopener,noreferrer')
  }
  function Reader({level}) {
    const app=useApp(),names=useNames(),{id,session,reference}=level,target=React.useRef(null)
    // A page of its own number, or the page that contains the message the reader came from.
    const [page,setPage]=useKept(id+':page',reference?null:0),[toolPage,setToolPage]=useKept(id+':tools',0),[raw,setRaw]=useKept(id+':raw',false),[wide,widen]=useKept(id+':wide',-1)
    const state=useRemote({op:'transcript',session,...(page===null?{reference}:{offset:page})},true),tools=useRemote({op:'operations',session,offset:toolPage},true)
    // useRemote retains the visible page until the next one arrives. Keep its numbering and footer.
    const data=state.data,offset=data?.offset ?? page ?? 0,top=usePageTop(page,state.pending)
    React.useLayoutEffect(()=>app.reveal(target.current,.3),[data])
    return h(F,null,h(Crumb,{label:'会话原文'}),ready(state,()=>h(F,null,
      h('header',null,h('h1',null,level.field==='title'?marked(data.title,level):data.title || '未命名会话'),
        h('small',null,(names[data.framework] || data.framework)+' · ',level.field==='cwd'?marked(data.cwd,level):displayPath(data.cwd) || '无工作目录'),
        h('label',{className:'row'},h(PickSession,{item:{session,title:data.title,framework:data.framework,project:data.cwd}}),h('small',null,'选入比较或交接')),
        h(Brief,{items:[{session,title:data.title}]})),
      level.field && h('p',{className:'note'},'这次命中的是'+(level.field==='title'?'会话标题':'工作目录')+'，正文里没有对应的消息。'),
      page===null && !data.turns.some(t=>t.reference===reference) && h('p',{className:'note caution'},'那条消息已不在这个会话里，从头显示。'),
      tools.data?.total>0 && h(Fold,{id:id+':operations',summary:'工具操作（'+tools.data.total+' 条）'},
        tools.data.operations.map((op,i)=>h('div',{key:toolPage+i,className:'op-row'},h('small',null,timeTag(op.time)),
          h('span',{className:'badge framework',style:{'--hue':frameworkHue(data.framework)}},op.tool),
          op.target && button(op.target,()=>widen(wide===i?-1:i),{className:'op-target',title:op.target,'aria-expanded':wide===i}),
          op.reported_error===true && h('span',{className:'badge failure'},'失败'))),
        pages(toolPage,20,offset=>{widen(-1);setToolPage(offset)},tools.data.more)),
      h(Fold,{id:id+':segments',summary:'按段浏览'},h(Segments,{id:id+':segment',session,title:data.title,framework:data.framework})),
      h('div',{ref:top},button(raw?'阅读 Markdown':'查看 Markdown 源文',()=>setRaw(!raw),{'aria-pressed':raw,className:'markdown-toggle'}),
        data.turns.map((t,i)=>{
          const here=!!reference && t.reference===reference
          return h('article',{key:i+t.reference,ref:here?target:undefined,className:'turn'+(t.role==='user'?' user':'')+(here?' focus':'')},
            h('small',{className:'turn-label'},[offset+i+1,{user:'用户',assistant:'Agent',document:'导出原文（未标注逐条角色）'}[t.role] || t.role,t.time && listStamp(t.time),here && '从这条消息打开'].filter(Boolean).join(' · ')),
            raw?h('pre',null,t.markdown):h('div',{className:'markdown',onClick:outside,dangerouslySetInnerHTML:{__html:t.html}}))
        })),
      pages(offset,20,setPage,data.more))))
  }

  // ---- comparison and handoff -------------------------------------------------------------------

  const basis={user_choice:'你的选择',rule:'按规则整理'}
  // One statement of the ledger or the draft, with the quotes it rests on.
  function Item({id,item,about,check,pick,children}) {
    const quotes=(list,name,lead)=>(list || LIST).map((e,i)=>h(Quote,{key:name+i,id:[id,item.id,name,i].join(':'),e,lead,about:about(e),pick}))
    return h('div',{className:'item'+(check && !check.on?' off':'')},
      h(check?'label':'div',{className:'item-head'},check && h('input',{type:'checkbox',checked:check.on,disabled:!!check.follows,title:check.follows?'它依据的事项已经去掉':undefined,onChange:check.change}),
        h('strong',null,item.text),basis[item.basis] && h('span',{className:'badge chosen'},basis[item.basis])),
      item.note && h('small',null,item.note),children,quotes(item.evidence,'e'),
      item.replaced_by?.length>0 && quotes(item.replaced_by,'r','后来改为'),
      (item.sides || LIST).map(side=>h('div',{key:side.side},h('strong',null,side.side.toUpperCase()+' · '+side.text),quotes(side.evidence,side.side))))
  }

  const ledgerNames=[['current','当前'],['superseded','已被替代'],['pending','待确认'],['conflicts','冲突']]
  function Report({level}) {
    const app=useApp(),{id,a,b,query}=level,state=useRemote({op:'pair_compare',a,b,query})
    function citation(c,lead,key) {
      return c?h(Quote,{id:id+':'+key,e:c,lead:lead || c.side,action:'看 '+c.side+' 原话'}):h('small',null,'缺少可对齐的原话')
    }
    return h('section',null,h(Crumb,{label:'比较'}),ready(state,report=>{
      const about=e=>{const s=report.sessions.find(x=>x.session===e.session);return s?{title:s.side+' · '+(s.title || s.session)}:NONE}
      return h(F,null,h('h2',null,'两段会话的比较'),
        h('div',{className:'cmp-grid'},report.sessions.map(s=>h('div',{key:s.side},
          button(s.side+' · '+(clean(s.title) || '未命名会话'),()=>app.open({kind:'reader',session:s.session,title:s.title}),{className:'title cmp-title','data-key':'side:'+s.side,title:'打开此会话全文'}),
          h('small',{className:'path',title:displayPath(s.project)},s.framework+' · '+(displayPath(s.project) || '工作目录未知'))))),
        h('div',{className:'row'},button('接着聊',()=>app.open({kind:'handoff',query,sessions:[a,b]}),{'data-key':'draft:report',className:'primary'}),query && h('small',null,'主题「'+query+'」')),
        report.ledger && h('section',null,h('h2',null,ledgerNames.map(([key,label])=>label+' '+(report.ledger[key]?.length || 0)).join(' · ')),
          ledgerNames.filter(([key])=>report.ledger[key]?.length).map(([key,label])=>h('div',{key,className:'ledger'},h('span',{className:'badge '+(key==='current'?'chosen':key==='superseded'?'category':'caution')},label),
            report.ledger[key].map(item=>h(Item,{key:item.id,id:id+':ledger',item,about}))))),
        h('h2',null,'用户是否调整了条件'),
        report.change_count>report.changes.length && h('small',null,'共识别 '+report.change_count+' 条调整线索，本页选列 '+report.changes.length+' 条。'),
        report.changes.length?report.changes.map((change,i)=>h('article',{key:i},h('strong',null,change.status),change.values?.length>0 && h('p',null,change.values.join(' · ')),
          h('div',{className:'cmp-grid'},citation(change.before,'此前相关原话 · '+(change.before?.side || ''),'before'+i),citation(change.after,'后续原话 · '+(change.after?.side || ''),'after'+i)))) :
          h('p',null,'这两段记录中未识别到明确的用户调整。缺时间或只有助手转述时，请结合原话判断。'),
        report.sections.filter(section=>section.rows.length || !['未标注角色的材料','其他相关原话'].includes(section.name)).map(section=>
          h('section',{key:section.name},h('h2',null,section.name),
            section.name==='理由与验证记录' && h('small',null,'这里列出会话中陈述的理由、日志或测试结果，保留发言人。'),
            section.rows.length?section.rows.map((row,i)=>h('article',{key:i},h('strong',null,row.topic+' · '+row.status),
              h('div',{className:'cmp-grid'},citation(row.a,'',section.name+i+'a'),citation(row.b,'',section.name+i+'b')))):h('p',null,'两侧均缺少可识别的相关原话。'))))
    }))
  }

  const draftSections=[['current','当前要求','没有找到明确的当前要求。'],['done','已完成及依据','没有可证明已完成的事项。'],['pending','待确认事项','没有待确认的事项。'],['next','下一步','没有写明下一步。']]
  const verdicts={pending:[['confirm','确认','已确认'],['reject','不采用','不会写进草稿'],['','仍待确认','']],
    conflicts:[['a','以 A 为准','A 已写进当前要求'],['b','以 B 为准','B 已写进当前要求'],['both','都要','两条都已写进当前要求'],['','暂不决定','']]}
  const reasons={session_removed:'所在会话已不在索引中',message_changed:'消息已被删除或改写',other_project:'属于另一个项目'}
  const without=(map,key)=>{const {[key]:_,...others}=map;return Object.keys(others).length?others:NONE}
  // The draft is only text. The user copies it or puts it into a composer; it is never sent from here.
  function Handoff({level}) {
    const app=useApp(),{id}=level,[basket]=useKept('basket',NO_BASKET),[filters]=useKept('filters',NO_FILTERS)
    const [mode,setMode]=useKept(id+':mode','brief'),[off,setOff]=useKept(id+':off',NONE),[made,setMade]=useKept(id+':made',NONE),[project,setProject]=useKept(id+':project',null)
    const [topic,setTopic]=useKept(id+':topic',level.query),[typed,type]=useKept(id+':typed',level.query)
    const [copy,copied,forget]=useCopy(),[placed,place]=React.useState(NONE)
    const sessions=level.sessions || (basket.sessions.length?basket.sessions.map(s=>s.session):[...new Set(basket.passages.map(p=>p.session))])
    const {cwd,...rest}=scopeOf(filters),scope=project?{...rest,groups:[project.group]}:{...rest,...(cwd?{cwd}:{})}
    const [included,setIncluded]=useKept(id+':included',NONE)
    const state=useRemote(sessions.length?{op:'handoff',query:topic,scope,sessions,mode,exclude:Object.keys(off).sort(),
      ...(Object.keys(included).length?{include:Object.keys(included).sort()}:{}),
      decisions:Object.fromEntries(Object.keys(made).sort().map(key=>[key,made[key].choice])),
      extra:basket.passages.map(({session,reference,offset,quote})=>({session,reference,offset,quote}))}:null,true),draft=state.data
    React.useEffect(()=>{forget();place(NONE)},[draft])
    const about=e=>{const s=draft.sources?.find(x=>x.key===e.key) || draft.sources?.find(x=>x.session===e.session);return s?{title:s.title || s.session,source:s.source}:NONE}
    const unchecked=React.useMemo(()=>new Set(state.from?JSON.parse(state.from).exclude:LIST),[state.from])
    const rows=section=>withKept(draft.sections?.[section] || LIST,[...Object.values(off),...Object.values(made)].filter(k=>k.section===section))
    const optional=(section,label,all=false)=>{
      const items=draft.sections?.[section] || LIST
      if (!items.length) return null
      const toggle=(subset,on)=>{
        const next={...made}
        for (const item of subset) {
          if (on) next[item.id]={section,choice:'confirm'}
          else delete next[item.id]
        }
        setMade(Object.keys(next).length?next:NONE)
      }
      const checked=items.every(i=>made[i.id])
      const uncertain=section==='unclassified' && items.some(item=>item.note)
      const hint=uncertain?' · 有待确认的取值，默认不带入草稿':
        section==='unclassified'?' · 默认不带入草稿，点此核对':''
      return h(Fold,{id:id+':'+section,summary:label(items.length)+hint,open:section==='review' || uncertain},
        all && button(checked?'全不选':'全选',()=>toggle(items,!checked),{'data-key':'select:'+section}),
        items.map(item=>h(Item,{key:item.id,id:id+':'+section,item,about,pick:false,
          check:{on:!!made[item.id],change:()=>toggle([item],!made[item.id])}})))
    }
    const list=section=>rows(section).map((item,at)=>{
      const choice=made[item.id]?.section===section?made[item.id].choice:'',kept={item,section,at}
      // A step follows from other items. When those are unchecked it leaves with them, although nobody unchecked it.
      const follows=!item.opt_in && item.checked===false && !off[item.id] && !unchecked.has(item.id)
      const selection=item.opt_in
        ? {on:!!included[item.id],change:()=>setIncluded(included[item.id]?without(included,item.id):{...included,[item.id]:true})}
        : {on:!off[item.id] && !follows,follows,change:()=>setOff(off[item.id]?without(off,item.id):{...off,[item.id]:kept})}
      return h(Item,{key:item.id,id:id+':'+section,item,about,pick:false,check:choice?null:selection},
        verdicts[section] && h('div',{className:'choices',role:'group','aria-label':'决定：'+item.text},verdicts[section].filter(([key])=>!item.alternatives || key!=='confirm').map(([key,label])=>
          button(label,()=>setMade(key?{...made,[item.id]:{...kept,choice:key}}:without(made,item.id)),{key,'aria-pressed':choice===key})),
          h('small',{role:'status'},verdicts[section].find(([key])=>key===choice)[2])))
    })
    async function insertText(text,direct=false) {
      forget();place({busy:true})
      try {
        if (direct) text='请用会话汇总找到我之前的会话「'+(await safeExport(app,text)).slice(0,60)+'」（session='+sessions[0]+'），读完后接着往下做。'
        const result=await put(app,text)
        place({text:result?.message || '已放入聊天输入框。',alert:result?.ok===false})
      }
      catch(error) {place({text:'没有放入聊天输入框：'+error.message,alert:true})}
    }
    const insert=()=>insertText(draft.markdown)
    // Rejecting the only item empties the draft. The choice must stay visible, otherwise it could not be taken back.
    const nothing=draft?.status==='empty' && made===NONE && off===NONE
    const usable=!!draft?.markdown && !state.pending && !state.error,undecided=draft?.sections?.conflicts?.length || 0
    const directTitle=clean(draft?.sources?.find(s=>s.session===sessions[0])?.title || level.title || sessions[0] || '')
    // The number after the title tells chats of one name apart.
    const direct=options.insertDraft && sessions.length===1 &&
      (()=>insertText(directTitle,true))
    const answer=placed.text && h('p',{role:placed.alert?'alert':'status'},placed.text)
    // What a lost reference was, as far as the selection still knows it. Without a reference the whole session is gone.
    const stale=draft?.stale || LIST,lost=s=>{
      const passages=basket.passages.filter(p=>p.session===s.session && (!s.reference || p.reference===s.reference)),session=!s.reference && basket.sessions.find(x=>x.session===s.session)
      return {text:s.reference && passages.length?'「'+clean(passages[0].quote).slice(0,60)+'」':'会话 '+(clean((session || passages[0])?.title) || s.session),
        remove:(passages.length || session) && (()=>{passages.forEach(app.togglePassage);if (session) app.toggleSession(session)})}
    }
    return h(F,null,h('section',null,h(Crumb,{label:'接着聊'}),h('h2',null,'接着聊'),
      h('p',{className:'muted'},'从 '+sessions.length+' 个会话的原话里整理出要求和结论，每条都附出处。勾掉不需要的，再放进聊天输入框。'),
      sessions.length>0 && h('div',{className:'row'},
        direct && !nothing && link('让 AI 直接读这个会话',direct,{'data-key':'read-direct'}),
        h(Brief,{key:JSON.stringify(sessions),items:sessions.map(session=>({session,
          title:draft?.sources?.find(s=>s.session===session)?.title || basket.sessions.find(s=>s.session===session)?.title ||
            basket.passages.find(p=>p.session===session)?.title || (sessions.length===1?level.title:'')}))})),
      h('form',{className:'row',onSubmit:e=>{e.preventDefault();setTopic(typed.trim())}},
        h('input',{type:'search',value:typed,onChange:e=>type(e.target.value),placeholder:'主题，留空则包含全部要求','aria-label':'草稿主题'}),
        h('button',{type:'submit',disabled:typed.trim()===topic},'按主题更新'),
        h('span',{className:'row',role:'group','aria-label':'草稿长度'},[['brief','简版'],['full','完整']].map(([key,label])=>button(label,()=>setMode(key),{key,'aria-pressed':mode===key})))),
      h(Chips),
      project && h('div',{className:'row chips'},button(h(F,null,h('span',null,'只交接 '+project.label,h('small',null,' '+displayPath(project.path))),h('b',{'aria-hidden':true},'×')),()=>setProject(null),{className:'chip','aria-label':'重新选择项目'})),
      !sessions.length?h('p',{className:'empty'},'还没有选中的会话。返回后勾选会话或原话，再接着聊。'):ready(state,()=>draft.status==='choose_project' ?
        h('div',{className:'empty',role:'radiogroup','aria-label':'选择要交接的项目'},h('h2',null,'这些会话属于不同项目，请选择一个'),h('p',null,'不同项目的内容不会合并进同一份草稿。'),
          draft.projects.map(p=>h('label',{key:p.group,className:'item item-head'},h('input',{type:'radio',name:id,checked:project?.group===p.group,onChange:()=>setProject(p)}),
            h('span',null,h('strong',null,p.label),h('small',null,' '+(p.sessions?.length ?? p.sessions)+' 个会话'),h('br'),h('small',null,displayPath(p.path) || '没有工作目录'))))) :
        h(F,null,nothing && h('div',{className:'empty'},h('h2',null,'没有能写进草稿的要求或结论'),
            h('p',null,draft.projects?.length && !draft.project?.group && filters.groups.length?'所选会话不在当前筛选的项目里，可以移除上面的筛选。':'可以换一个主题，或返回多选几个会话。'),
            direct && button('让 AI 直接读这个会话',direct,{className:'primary','data-key':'read-direct'}),answer),
          stale.length>0 && h('div',{className:'note caution'},h('strong',null,stale.length+' 条引用已失效，没有写进草稿'),h('ul',{className:'plain'},stale.map((s,i)=>
            h('li',{key:i},lost(s).text+' '+(reasons[s.reason] || s.reason)+' ',lost(s).remove && link('移除',lost(s).remove))))),
          !nothing && draftSections.map(([key,label,none])=>h('section',{key},h('h2',null,label),rows(key).length?list(key):h('p',{className:'muted'},none))),
          optional('review',n=>'有 '+n+' 条历史指令需要你核对，默认不带入草稿'),
          optional('related',n=>'同项目其他会话后来提过的要求（'+n+' 条）',true),
          optional('unclassified',n=>'还有 '+n+' 句你说过的话没有归类'),
          rows('extra').length>0 && h('section',null,h('h2',null,'你选的原话'),list('extra')),
          rows('conflicts').length>0 && h(Fold,{id:id+':conflicts',summary:'冲突（'+rows('conflicts').length+'）'+(undecided?' · 需要你选择':'')},list('conflicts')),
          rows('superseded').length>0 && h(Fold,{id:id+':superseded',summary:'已被替代的旧要求（'+rows('superseded').length+'）'},list('superseded')),
          draft.sources?.length>0 && h(Fold,{id:id+':sources',summary:'来源（'+draft.sources.length+'）'},h('ul',{className:'plain'},draft.sources.map(s=>h('li',{key:s.key},
            link(s.key+' · '+(clean(s.title) || s.session),()=>app.open({kind:'reader',session:s.session,title:s.title}),{'data-key':'source:'+s.key}),' ',h(Source,{id:s.source || s.framework,label:s.framework}),' ',
            h('small',null,displayPath(s.project)+(s.selected===false?' · 同一项目里的相关会话，自动核对':'')))))),
          draft.markdown && h('section',null,h('h2',null,'草稿全文'),h('pre',{className:'preview',tabIndex:0,'aria-label':'草稿全文'},draft.markdown))))),
      draft?.markdown && h('div',{className:'basket',role:'region','aria-label':'草稿操作'},copied,answer,
        h('div',{className:'row'},h('small',{className:'grow',role:'status'},state.pending?'正在更新草稿…':[draft.chars+' 字','约 '+draft.tokens+' tokens',draft.excluded>0 && '已去掉 '+draft.excluded+' 项',
            draft.masked>0 && '已遮住 '+draft.masked+' 处疑似密钥'].filter(Boolean).join(' · ')),
          options.insertDraft && button('放进聊天输入框',insert,{'data-key':'insert',className:'primary',disabled:!usable || !!placed.busy,'aria-describedby':id+'-note'}),
          button('复制',()=>{place(NONE);copy(draft.markdown,'已复制草稿全文')},{className:options.insertDraft?'':'primary',disabled:!usable}),
          h('small',{id:id+'-note',className:'draft-note'},'由你检查后发送'))))
  }

  // ---- daily report -----------------------------------------------------------------------------

  function DailyReports({state}) {
    const app=useApp(),names=useNames(),[sort,setSort]=useKept('daily:sort','relevance'),[selected,setSelected]=useKept('daily:day',''),[filter,setFilter]=useKept('daily:filter','')
    const [input,setInput]=useKept('daily:input',''),[query,setQuery]=useKept('daily:query','')
    const days=state.data?.days || LIST,preferred=days.find(d=>Number(d.messages)>0) || days[0],
      info=days.find(d=>d.day===selected) || preferred,day=info?.day,at=days.indexOf(info)
    const report=useRemote(day?{op:'report',day}:null),vector=useRemote(query?{op:'vectors',query,sort}:null)
    const citation=(key,f,i)=>h('div',{key:i,className:'citation-row'},
      h('div',{className:'digest-meta'},h('span',{className:'badge category'},f.kind),h(Source,{id:f.framework}),h('small',null,[f.day,roles[f.role],clean(f.title)].filter(Boolean).join(' · '))),
      h('p',{className:'snippet'+(f.snapshot?'':' clamp-3')},clean(f.quote)),
      f.snapshot?h('span',{className:'badge category'},'历史快照（来源已移除）'):link('看原话',()=>app.openHit(f),{'data-key':key+i}))
    const digest=g=>{
      const id='digest:'+day+':'+g.project+':'+(g.findings[0]?.session || '')
      return h(Fold,{key:id,id,className:'digest',summary:h(F,null,
        h('div',{className:'result-head'},h('span',{className:'disclosure','aria-hidden':true},'▸'),h('strong',{className:'project-name',title:displayPath(g.project)},displayProject(g.project))),
        h('div',{className:'digest-meta'},h('small',null,g.sessions+' 个会话 · '+g.messages+' 条原文'),g.sources.map(k=>h(Source,{key:k,id:k}))),
        g.findings[0] && h('p',{className:'digest-preview clamp-2'},clean(g.findings[0].kind+' · '+g.findings[0].quote)))},
        g.findings.length?g.findings.map((f,i)=>citation(id+':',f,i)):h('p',null,'没有可摘录的正文句子。'))
    }
    return h('section',{className:'daily'},h('h2',null,'每日汇总'),ready(state,list=>h(F,null,
      list.schedule?.error && h('p',{className:'note caution',role:'alert'},'上次运行失败，将自动重试：'+list.schedule.error),
      !day?h('div',{className:'empty'},h('strong',null,'还没有已保存的日报'),h('p',null,'可以点「设置」里的「刷新」生成第一份，也可以等今晚自动汇总。')) :
      h(F,null,h('div',{className:'row compact daily-date'},button('←',()=>setSelected(days[at+1]?.day),{'aria-label':'前一天',disabled:at>=days.length-1}),
          selectBox('日报日期',day,setSelected,days.map(d=>[d.day,d.day])),button('→',()=>setSelected(days[at-1]?.day),{'aria-label':'后一天',disabled:at<=0}),
          h('input',{type:'search',value:filter,'aria-label':'筛选日报项目',onChange:e=>setFilter(e.target.value),placeholder:'筛选日报项目'})),
        h('div',{className:'daily-content'},
          Number(info.messages)>0 ? h(F,null,
            report.data?.top_terms?.length>0 && h('div',{className:'row',role:'group','aria-label':'当天高频词 Top 10'},h('strong',null,'当天高频词 Top 10'),
              report.data.top_terms.map(({term,count,sessions},i)=>button(h(F,null,term,h('small',null,count)),()=>{setInput(term);setQuery(term)},
                {key:term,title:'出现于 '+sessions+' 个会话',className:'term-chip',style:{'--chip-size':(13*(1.15-i*.015))+'px'}}))),
            [info.projects,info.messages,info.vectors].some(value=>Number(value)>0) && h('div',{className:'metrics'},[[info.projects,'个项目'],[info.messages,'条原话'],[info.vectors,'个索引片段']]
              .map(([value,label])=>h('div',{key:label},h('strong',null,Number(value).toLocaleString()),h('span',null,label)))),
            !!info.partial && h('p',{className:'note caution'},'部分来源读取失败，后台会重试。'),
            ready(report,data=>{
              const groups=data.reports.filter(g=>g.project.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()))
              return groups.length?groups.map(digest):h('p',null,filter?'没有匹配的项目。':'当天没有可归入此日期的会话原文。')
            }))
            : h('p',null,'这一天没有会话。'),
          h(Fold,{id:'daily:origin',summary:'这份汇总怎么来的'},
            h('p',null,'本日报内容截止 '+stamp(Math.min(Date.parse(info.built),Date.parse(day+'T23:59:59.999+08:00')))+'（北京时间）'),
            h('p',null,'按消息发生时间分日，整篇 Markdown 按文件更新时间列出。'+(list.undated==null?'':'另有 '+list.undated+' 条原文缺少时间。')),
            Object.entries(report.data?.coverage || NONE).filter(([,v])=>typeof v==='string').map(([k,v])=>h('p',{key:k},(names[k] || k)+' · '+v)))),
        h('form',{className:'row compact daily-search',onSubmit:e=>{e.preventDefault();setQuery(input.trim())}},
          h('input',{type:'search',value:input,'aria-label':'跨日报搜索',onChange:e=>{setInput(e.target.value);if (!e.target.value) setQuery('')},placeholder:'跨日报搜索项目讨论或结论'}),
          h('button',{type:'submit'},'查找摘录'),selectBox('排序',sort,setSort,sortOptions),query && button('返回日报',()=>{setInput('');setQuery('')})),
        query && ready(vector,data=>h(F,null,h('p',{role:'status'},'相关原文 · '+data.hits.length+' 条'),data.hits.map((f,i)=>citation('found:',f,i))))))))
  }

  function Project({level,projects}) {
    const app=useApp(),names=useNames(),{id,framework,project}=level,p=projects.find(x=>x.framework===framework && x.project_key===project)
    const [offset,setOffset]=useKept(id+':page',0),[label,setLabel]=useKept(id+':label',p?.category || ''),[saving,save]=React.useState(NONE),choices=React.useId()
    const state=useRemote(p?{op:'project',framework,project,offset}:null,true),top=usePageTop(offset,state.pending)
    async function classify() {
      save({busy:true})
      try {await app.job({op:'classify',framework,project,label:label.trim()});save({text:'已保存'});app.renew();app.again()} catch(error) {save({text:'保存失败：'+error.message})}
    }
    if (!p) return h(F,null,h(Crumb,{label:'项目详情'}),h('p',null,'此项目已从当前索引移除。'))
    return h(F,null,h(Crumb,{label:'项目详情'}),h('header',null,h('h1',null,displayProject(p.cwd || p.title)),h('small',null,(names[framework] || framework)+' · '+(displayPath(p.cwd) || '无工作目录')+' · '+p.sessions+' 个会话')),
      h('section',null,h('p',null,p.category?'已归类 · '+p.category+'（'+p.method+'）':'未归类'),
        h('div',{className:'row'},h('input',{'aria-label':'分类名称',placeholder:'填写分类名称，清空可移回未归类',list:choices,maxLength:80,value:label,onChange:e=>setLabel(e.target.value)}),
          h('datalist',{id:choices},[...new Set(projects.map(x=>x.category).filter(Boolean))].sort().map(c=>h('option',{key:c,value:c}))),
          button('保存分类',classify,{disabled:!!saving.busy}),h('small',{role:'status'},saving.text))),
      h('div',{ref:top},ready(state,data=>h(F,null,data.sessions.map(s=>h('article',{key:s.sid},
        button(clean(s.title) || '未命名会话',()=>app.open({kind:'reader',session:s.sid,title:s.title}),{className:'title',title:'打开 Markdown 对话全文','data-key':'title:'+s.sid}),
        h('p',null,h('small',null,timeTag(s.updated))),s.request && h('p',{className:'snippet clamp-3'},h('strong',null,'最近的用户原话　'),clean(s.request)),
        s.reply && h('p',{className:'snippet clamp-3'},h('strong',null,'最近的 Agent 回复　'),clean(s.reply)))),pages(offset,12,setOffset,data.more)))))
  }

  // ---- sources and projects ---------------------------------------------------------------------

  const stateNames={ok:['已读取','chosen'],partial:['部分读到','caution'],failed:['没有读到','caution'],absent:['未找到会话','category'],disabled:['已关闭','category'],never:['还没有读取','category']}
  const StateBadge=({state})=>h('span',{className:'badge '+(stateNames[state] || stateNames.never)[1]},(stateNames[state] || stateNames.never)[0])
  const sourceFacts=s=>[s.documents>0 && s.documents+' 份会话',s.last_success?'上次读到 '+listStamp(s.last_success):'',s.note].filter(Boolean).join(' · ')
  function Sources() {
    const app=useApp(),state=useRemote({op:'sources'}),[wanted,want]=React.useState(null),[asked,ask]=useKept('sources:ask',''),[filters]=useKept('filters',NO_FILTERS)
    const [index]=useKept('index',null),[notice]=useKept('notice',null),[reading,setReading]=useKept('sources:reading',NONE)
    async function read(s) {
      setReading(old=>({...old,[s.source]:true}))
      try {await app.update(undefined,'正在读取 '+s.label+' 的会话。')}
      finally {setReading(old=>({...old,[s.source]:false}))}
    }
    // A switch shows the wanted position at once and keeps it until the new list has arrived.
    React.useEffect(()=>want(null),[state.data,state.error])
    async function change(body,done) {
      want(body)
      try {
        const result=await app.job(body)
        // Turning a source off revokes its indexed content: never leave those results on screen as
        // if they were still current while the fresh (empty) state is being loaded.
        if (body.op==='set_source' && body.enabled===false) app.memory.clearAnswers()
        done(result)
        app.renew()
      } catch(error) {want(null);app.say('没有保存：'+error.message,true)}
      app.check()
    }
    const toggle=(s,enabled)=>change({op:'set_source',source:s.source,enabled},()=>{
      if (enabled) read(s)
      else app.say('已关闭'+s.label+'。只移除了索引里的内容，原文件没有改动。')
    })
    const forget=f=>change({op:'unregister_archive',folder:f.folder},result=>{ask('');app.say('已取消关联，移除了 '+(result.removed ?? 0)+' 份文档的索引，磁盘上的文件没有改动。')})
    function row(s) {
      const enabled=wanted?.source===s.source?wanted.enabled:!!s.enabled
      const progress=index?.running?.source===s.source?index.running:null
      const busy=enabled && (progress || reading[s.source] || wanted?.source===s.source)
      const state=enabled?s.state:'disabled',count=progress?.total>0?' '+(progress.done || 0)+'/'+progress.total:''
      return h('div',{key:s.source,className:'source-row'},
        h('input',{type:'checkbox',role:'switch',checked:enabled,disabled:!!wanted,onChange:()=>toggle(s,!enabled),'aria-label':'读取 '+s.label,id:'asm-read-'+s.source}),
        h('label',{htmlFor:'asm-read-'+s.source},h('strong',null,s.label)),
        busy?h('span',{role:'status',className:'badge'},'正在读取'+count):
          state==='ok' && s.documents>0?h('span',{role:'status',className:'badge chosen'},'已读取 · '+s.documents+' 个会话'):h(StateBadge,{state}),
        !busy && enabled && s.note && h('small',null,s.note),
        !busy && state==='never' && h('div',{className:'row'},link('现在读取',()=>read(s))))
    }
    return ready(state,data=>{
      // A client that only exists through its registered folders is managed in the folder rows below.
      const unavailable=data.sources.filter(s=>s.supported===false)
      const sources=data.sources.filter(s=>s.supported!==false && !(s.source.startsWith('local-') && data.folders?.some(f=>f.source===s.source)))
      const quiet=s=>!app.project && !(s.documents>0) && !s.enabled,rest=sources.filter(quiet)
      return h(F,null,notice?.alert && h('p',{className:'note caution',role:'alert'},notice.text),
        app.project && h(F,null,h('p',{className:'note'},'默认只读取玻尔会话，其他来源需要你开启。'),
          app.here && h('div',{className:'row',role:'group','aria-label':'项目范围'},h('span',null,'项目范围'),
            button('当前项目',()=>app.filter({groups:[app.here]}),{'aria-pressed':filters.groups.length===1 && !!filters.groups[0].here,title:displayPath(app.project.cwd)}),
            button('全部项目',()=>app.filter({groups:LIST}),{'aria-pressed':!filters.groups.length}))),
        sources.filter(s=>!quiet(s)).map(row),
        rest.length>0 && h(Fold,{id:'sources:rest',summary:'没有内容的来源（'+rest.length+'）'},rest.map(row)),
        unavailable.length>0 && h(Fold,{id:'sources:unsupported',summary:'装了，但暂时读不了（'+unavailable.length+'）'},
          h('p',null,'可把聊天导出成 Markdown，在下方点「添加其他客户端的 Markdown 导出目录」，填写对应的客户端名称并关联目录。'),
          unavailable.map(s=>h('p',{key:s.source},h('strong',null,s.label),' · '+s.note))),
        data.folders?.map(f=>h('div',{key:f.folder,className:'source-row'},h('span',{'aria-hidden':true},'▤'),
          h('span',{style:{minWidth:0}},h('strong',null,f.label),h('small',{className:'path',title:f.folder},displayPath(f.folder))),h(StateBadge,{state:f.state}),
          sourceFacts(f) && h('small',null,sourceFacts(f)),
          h('div',{className:'row'},asked===f.folder?h(F,null,h('span',null,'只移除索引里的 '+(f.documents || 0)+' 份文档，磁盘上的文件不会改动。'),
            button('确认取消关联',()=>forget(f),{disabled:!!wanted}),button('保留',()=>ask(''))):link('取消关联',()=>ask(f.folder),{'aria-label':'取消关联 '+f.folder})))),
        h('p',{className:'muted'},'关闭来源只会移除索引里的内容，不会改动原文件，再次开启时重新读取。'))
    })
  }
  function ArchiveFolder({known,added}) {
    const app=useApp(),[name,setName]=useKept('folder:name',''),[folder,setFolder]=useKept('folder:path',''),[message,say]=React.useState(NONE),list=React.useId()
    async function save(e) {
      e.preventDefault()
      say({text:'正在关联…'})
      try {
        const result=await app.job({op:'register_archive',name,folder})
        say({text:'已关联，正在读取这个目录。读完就能搜索，不需要再点刷新。'})
        setFolder('');added(result.source);app.renew()
        await app.update({op:'sync',kind:'register',folders:[result.folder || folder]},'正在读取新关联的目录。',done=>
          Object.values(done.coverage || NONE).some(v=>String(v).includes('失败'))?'目录没有完整读到，原因见来源状态。':'新关联的目录已读取，可以搜索了。')
        say(NONE)
      } catch(error) {say({text:error.message,alert:true})}
    }
    return h(Fold,{id:'folder:form',summary:'添加其他客户端的 Markdown 导出目录'},h('form',{onSubmit:save},h('p',null,'选择专门存放会话导出的目录。每个 Markdown 文件作为一篇会话原文，包含子目录。'),
      h('div',{className:'row'},h('input',{value:name,onChange:e=>setName(e.target.value),placeholder:'客户端名称','aria-label':'客户端名称',required:true,list}),
        h('datalist',{id:list},known.map(n=>h('option',{key:n,value:n}))),
        h('input',{value:folder,onChange:e=>setFolder(e.target.value),placeholder:'本机导出目录的完整路径','aria-label':'导出目录的完整路径',required:true,style:{flex:'1 1 220px',minWidth:0}}),
        h('button',{type:'submit'},'关联目录')),message.text && h('p',{role:message.alert?'alert':'status'},message.text)))
  }
  function ImportChats({done}) {
    const app=useApp(),[message,say]=React.useState(NONE)
    async function read(e) {
      const files=Array.from(e.target.files);e.target.value=''
      if (!files.length) return
      let updated=0,unchanged=0
      say({text:'正在导入…',busy:true})
      try {
        for (const file of files) {
          const data=JSON.parse((await file.text()).replace(/^\uFEFF/,'')),chats=Array.isArray(data)?data:[data]
          if (!chats.length) throw new Error('文件中没有会话')
          for (const chat of chats) {
            const result=await app.job({op:'import_chatgpt',payload:chat})
            updated+=result.updated;unchanged+=result.unchanged
          }
        }
        done()
        say({text:'导入完成，新增或更新 '+updated+' 个会话，已有 '+unchanged+' 个。'})
      } catch(error) {say({text:'导入中断，已更新 '+updated+' 个，已有 '+unchanged+' 个。'+error.message,alert:true})}
      if (updated || unchanged) app.update()
    }
    return h(Fold,{id:'import',summary:'导入 ChatGPT 会话'},h('p',null,'选择从 ChatGPT 导出并解压的 conversations.json 或会话分卷。文件仅在本机处理。'),
      h('input',{type:'file',accept:'.json',multiple:true,disabled:!!message.busy,onChange:read,'aria-label':'选择 ChatGPT 导出文件'}),message.text && h('p',{role:message.alert?'alert':'status'},message.text))
  }
  function Catalog({overview}) {
    const app=useApp(),names=useNames(),projects=overview.data?.projects || LIST
    const [source,setSource]=useKept('catalog:source',''),[status,setStatus]=useKept('catalog:status',''),[category,setCategory]=useKept('catalog:category','')
    const [query,setQuery]=useKept('catalog:query',''),[offset,setOffset]=useKept('catalog:page',0)
    const scoped=projects.filter(p=>!source || p.framework===source),classified=scoped.filter(p=>p.category).length,keyword=query.trim().toLocaleLowerCase()
    const found=scoped.filter(p=>(!status || (status==='done')===!!p.category) && (!category || category===p.category) &&
      [p.cwd,p.title,p.category,p.project_key].some(v=>(v || '').toLocaleLowerCase().includes(keyword)))
    const pos=Math.min(offset,Math.max(0,Math.floor((found.length-1)/20)*20)),top=usePageTop(pos,false)
    const field=(set,value)=>{set(value);setOffset(0)}
    const focus=id=>{field(setSource,id);setStatus('');setCategory('');setQuery('')}
    const used=[...new Set([...projects.map(p=>p.framework),source])].filter(Boolean).sort((a,b)=>(names[a] || a).localeCompare(names[b] || b,'zh-CN'))
    return h(F,null,
      h(Fold,{id:'sources',summary:'来源与读取状态',open:!!app.project},h(Sources)),
      h(ImportChats,{done:()=>focus('chatgpt')}),
      h(ArchiveFolder,{known:[...new Set(Object.values(names))],added:focus}),
      ready(overview,data=>h(F,null,h('h2',null,'来源'),h('div',{className:'row',role:'group','aria-label':'按来源查看项目'},['',...used].map(f=>
          button(h(F,null,f?names[f] || f:'全部来源',h('small',{className:'count'},projects.filter(p=>!f || p.framework===f).reduce((sum,p)=>sum+p.sessions,0))),
            ()=>{field(setSource,f);setCategory('')},{key:f,'aria-pressed':f===source,className:'source-chip'}))),
        data.coverage?.unreadable_files?h('p',null,'有 '+data.coverage.unreadable_files+' 个 Harness 日志暂时无法读取。'):null,
        h('h2',null,'项目'),h('div',{className:'row',role:'group','aria-label':'按归类查看项目'},[['','全部',scoped.length],['done','已归类',classified],['open','未归类',scoped.length-classified]].map(([v,l,n])=>
          button(l+' '+n,()=>{field(setStatus,v);setCategory('')},{key:v,'aria-pressed':status===v})),
          status!=='open' && h('select',{'aria-label':'按分类筛选',value:category,onChange:e=>field(setCategory,e.target.value)},h('option',{value:''},'所有分类名称'),
            [...new Set(scoped.map(p=>p.category).filter(Boolean))].sort().map(c=>h('option',{key:c},c)))),
        h('div',{className:'row',style:{marginTop:8}},h('input',{type:'search',placeholder:'搜索项目名、目录或分类','aria-label':'搜索项目',value:query,onChange:e=>field(setQuery,e.target.value)}),
          h('small',{role:'status'},found.length+' 个项目 · '+found.reduce((a,p)=>a+p.sessions,0)+' 个会话')),
        h('div',{ref:top},found.slice(pos,pos+20).map(p=>h('button',{key:JSON.stringify([p.framework,p.project_key]),type:'button',className:'project-row','data-key':'project:'+p.framework+':'+p.project_key,
          onClick:()=>app.open({kind:'project',framework:p.framework,project:p.project_key})},
          h('span',{className:'result-head'},h('strong',{className:'project-name'},displayProject(p.cwd || p.title)),h(Source,{id:p.framework}),h('span',{className:'badge category'},p.category?'已归类 / '+p.category:'未归类')),
          h('small',{className:'path',title:displayPath(p.cwd)},displayPath(p.cwd) || '无工作目录'),
          h('small',{className:'count'},p.sessions+' 个会话 · ',timeTag(p.updated))))),
        !found.length && h('p',null,source && !scoped.length ? '这个来源还没有列入汇总。读取完成后就能搜索，项目列表在下次刷新汇总时更新。' : '没有符合当前筛选条件的项目。'),
        pages(pos,20,setOffset,pos+20<found.length))))
  }

  // ---- panel ------------------------------------------------------------------------------------

  const levels={evidence:EvidenceDetail,reader:Reader,report:Report,handoff:Handoff,project:Project}
  function Place({id}) {
    const app=useApp()
    React.useLayoutEffect(()=>app.arrive(),[id])
    return null
  }
  function Body() {
    const app=useApp(),[view]=useKept('view','find'),[trail]=useKept('trail:'+view,LIST),[spoken]=useKept('spoken',''),
      [settingsOpen,setSettingsOpen]=useKept('settings:open',false)
    const reports=useRemote(view==='daily'?{op:'reports'}:null),overview=useRemote(view==='sessions'||view==='find'||view==='compare'?{op:'overview'}:null),
      model=useRemote(options.modelDownload?{op:'index_manage',action:'status'}:null),projects=overview.data?.projects || LIST
    const modelStatus=model.data,install=modelStatus?.model?.install?.state
    React.useEffect(()=>{
      if (!['starting','downloading','installing','verifying'].includes(install)) return
      const timer=setInterval(()=>app.renew(),2000)
      return ()=>clearInterval(timer)
    },[app,install])
    const level=trail.at(-1),Level=levels[level?.kind],place=view+'/'+(level?.id || 0)
    return h('div',{className:'column'},h('header',{className:'appbar'},h('h1',null,'会话汇总'),
        button('设置',()=>setSettingsOpen(!settingsOpen),{'data-key':'settings','aria-expanded':settingsOpen})),
      h('nav',{className:'tabs','aria-label':'汇总视图'},[['find','找会话'],['daily','每日汇总'],['sessions','项目'],['compare','比较']].map(([key,label])=>button(label,()=>app.go(key),{key,'aria-pressed':view===key}))),
      (view==='find' || view==='sessions') && h(PauseNotice),
      settingsOpen && h(Settings,{status:modelStatus}),
      h('p',{className:'sr',role:'status'},spoken),
      h(F,{key:place},h(Place,{id:place}),Level?h(Level,{level,projects}):view==='sessions'?h(Catalog,{overview}):
        view==='daily'?h(DailyReports,{state:reports}):h(Finder,{compare:view==='compare',projects,modelStatus})),
      level?.kind!=='handoff' && h(Basket))
  }

  let remembered=null
  function Frame({project}) {
    const [app]=React.useState(()=>createApp(options.persist?remembered??=createMemory():createMemory(),project)),root=React.useRef(null)
    React.useLayoutEffect(()=>app.start(root.current),[app])
    React.useEffect(()=>{
      const onKey=e=>{
        if (e.key!=='/' || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || /INPUT|TEXTAREA|SELECT/.test(e.target?.tagName || '') || e.target?.isContentEditable) return
        // A rail shares the window with other features, so it reacts only while it has the focus.
        if ((options.persist || root.current?.contains(e.target)) && app.focusSearch()) e.preventDefault()
      }
      document.addEventListener('keydown',onKey)
      return ()=>document.removeEventListener('keydown',onKey)
    },[app])
    return h(App.Provider,{value:app},h(options.persist?'main':'section',{className:'asm',ref:root,'aria-label':'会话汇总'},h('style',null,style),h(Body)))
  }
  // Without persist nothing outlives the panel or the project: another project gets a new, empty panel and
  // the requests of the old one are aborted. The shell may pass `project` as a prop when it changes.
  function Panel(props={}) {
    const project=(props.project===undefined?options.project:props.project) || null
    return h(Frame,{key:options.persist?'':JSON.stringify([project?.cwd,project?.label]),project})
  }
  function Icon() {
    return h('span', { 'aria-hidden': true, style: { fontSize: 17 } }, '▤')
  }
  return {Panel,Icon,helpers:{codeUnits,splitAt,clean,highlightParts,beijingDay,timeRange,scopeOf,filterChips,projectOf,projectGroups,indexLine,
    rangeBarState,rangeName,modelButtonState,outdated,briefPrompt,
    bytesLabel,vocabFacts,manageState,manageRows,manageDetails,createLane,inOrder,passagesMarkdown,withKept,createMemory,createApp}}
}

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
})()
