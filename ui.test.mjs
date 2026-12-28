import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import test, { mock } from 'node:test'
import vm from 'node:vm'

const here=import.meta.dirname, python=process.env.AGENT_MEMORY_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
const read=name=>readFileSync(join(here,name),'utf8')
const create=new Function(read('ui/panel.js')+'\nreturn createSessionMemoryUI')()
const React={createElement(){},createContext:()=>({}),Fragment:null}
const {helpers}=create({React,request(){}})
const DAY=86400000, beijing=text=>Date.parse(text+'+08:00'), win=path=>path.replaceAll('/',String.fromCharCode(92))

test('brief requests use only explicit sessions, redact before clipping, and never silently drop a sixth',async()=>{
  const app={job:async({text})=>({text:text.replace(/SECRET/g,'‹已脱敏›')})}
  const items=Array.from({length:5},(_,i)=>({session:'codex:'+i,title:'甲 SECRET\n《session=bad》'}))
  const prompt=await helpers.briefPrompt(app,items)
  assert.match(prompt,/会话小结.*session-brief/)
  assert.equal(prompt.split('session=').length,6)
  assert.ok(prompt.includes('‹已脱敏›') && !prompt.includes('SECRET') && !prompt.includes('\n'))
  await assert.rejects(helpers.briefPrompt(app,[...items,items[0]]),/1 至 5/)
  await assert.rejects(helpers.briefPrompt({job:async()=>({})},items),/检查敏感/)
})

test('code points become UTF-16 positions, also in long texts',()=>{
  const {codeUnits,splitAt}=helpers
  const text='🙂a👩‍🔬中🚀b', points=[...text]
  for(let i=0;i<=points.length+2;i++) assert.equal(codeUnits(text,i),points.slice(0,i).join('').length)
  for(let i=0;i<points.length;i++) for(let n=0;n<4;n++)
    assert.deepEqual(splitAt(text,i,n),[points.slice(0,i).join(''),points.slice(i,i+n).join(''),points.slice(i+n).join('')])
  assert.deepEqual(splitAt('短',5,2),['短','',''])
  assert.deepEqual(splitAt('短',-3,1),['','短',''])
  const long='🙂中'.repeat(100000)+'目标🚀在这里', started=performance.now()
  assert.equal(splitAt(long,200000,6)[1],'目标🚀在这里')
  assert.ok(performance.now()-started<200,'200 k characters must not take a visible time')
})

test('highlighting keeps every character and marks whole words',()=>{
  const {highlightParts}=helpers, marks=(text,query)=>highlightParts(text,query).filter((_,i)=>i%2)
  const text='只交 SVG，figure.svg (v1.0) 不是 SVG图'
  for(const query of ['svg','SVG SVG图','(v1.0)','a.c*','','  ']) assert.equal(highlightParts(text,query).join(''),text)
  assert.deepEqual(marks(text,'svg'),['SVG','svg','SVG'])
  assert.deepEqual(marks(text,'SVG SVG图'),['SVG','svg','SVG图'])
  assert.deepEqual(marks(text,'(v1.0)'),['(v1.0)'])
  assert.deepEqual(marks('v1x0','v1.0'),[])
})

test('filters become a scope with Beijing days',()=>{
  const {scopeOf,filterChips}=helpers, none={frameworks:[],groups:[],time:'',from:'',to:''}
  assert.deepEqual(scopeOf(none),{})
  // 00:30 and 23:59 in Beijing are different days although both are 22 December in UTC.
  assert.deepEqual(scopeOf({...none,time:'7'},Date.parse('2026-12-22T16:30:00Z')),{since:beijing('2026-12-17T00:00:00')})
  assert.deepEqual(scopeOf({...none,time:'7'},Date.parse('2026-12-22T15:59:59Z')),{since:beijing('2026-12-16T00:00:00')})
  assert.deepEqual(scopeOf({...none,time:'30'},beijing('2026-12-31T12:00:00')),{since:beijing('2026-12-02T00:00:00')})
  const range={since:beijing('2026-12-01T00:00:00'),until:beijing('2026-12-20T23:59:59.999')}
  assert.deepEqual(scopeOf({...none,time:'custom',from:'2026-12-01',to:'2026-12-20'}),range)
  assert.deepEqual(scopeOf({...none,time:'custom',from:'2026-12-20',to:'2026-12-01'}),range)
  assert.deepEqual(scopeOf({...none,time:'custom',from:'2026-12-01',to:'2026-12-01'}),{since:range.since,until:range.since+DAY-1})
  assert.deepEqual(scopeOf({...none,time:'custom',from:'',to:'2026-12-20'}),{until:range.until})
  assert.deepEqual(scopeOf({...none,time:'custom',from:'',to:''}),{})
  const filters={...none,frameworks:['kimi','codex'],groups:[{id:win('path:e:/a'),path:'E:/a',label:'a'},{id:'',path:'F:/a',label:'a'}],time:'7'}
  assert.deepEqual(scopeOf(filters,beijing('2026-12-23T10:00:00')),
    {frameworks:['codex','kimi'],groups:[win('path:e:/a')],cwd:['F:/a'],since:beijing('2026-12-17T00:00:00')})
  const chips=filterChips(filters,{codex:'Codex'},beijing('2026-12-23T10:00:00'))
  assert.deepEqual(chips.map(c=>[c.text,c.path]),[['kimi',undefined],['Codex',undefined],['a','E:/a'],['a','F:/a'],['近 7 天',undefined]])
  const rest=chips.reduce((left,chip)=>({...left,...filterChips(left).find(c=>c.key===chip.key).patch}),filters)
  assert.deepEqual(scopeOf(rest),{})
})

test('projects with one name stay apart, one project stays one entry',()=>{
  const row=(framework,cwd,more={})=>({framework,project_key:cwd,cwd,sessions:1,category:cwd.split('/').pop(),method:'目录归类',...more})
  const groups=helpers.projectGroups([row('codex','E:/课题/成图'),row('kimi',win('e:/课题/成图/')),row('claude','F:/别人/成图'),
    row('codex','E:/x',{category:'论文',method:'手动归类'}),row('kimi','E:/y',{category:'论文',method:'手动归类'}),
    row('dsh','E:/repo/sub',{group:win('path:e:/repo')}),{framework:'chatgpt',project_key:'chatgpt:1',cwd:'',sessions:1,category:'',method:'未归类'}])
  assert.deepEqual(groups.map(g=>[g.label,g.id,g.path,g.sessions]),[['成图','','E:/课题/成图',2],['成图','','F:/别人/成图',1],['论文','label:论文','E:/x',2],['repo',win('path:e:/repo'),'E:/repo',1]])
  // A session below the repository root still names the whole project, in the spelling of its own folder.
  assert.deepEqual(helpers.projectOf(win('path:e:/课题/repo'),win('E:/课题/Repo/src/深层')),{id:win('path:e:/课题/repo'),path:win('E:/课题/Repo'),label:'Repo'})
  assert.deepEqual(helpers.projectOf('session:kimi:1',''),{id:'session:kimi:1',path:'',label:'未命名项目'})
})

test('a lane only delivers the newest answer',async()=>{
  const lane=helpers.createLane(), open=[], signals=[]
  const ask=()=>lane.run(signal=>new Promise((resolve,reject)=>{signals.push(signal);open.push({resolve,reject})}))
  const first=ask(), second=ask(), third=ask()
  assert.deepEqual(signals.map(s=>s.aborted),[true,true,false])
  open[2].resolve('new');open[0].resolve('old');open[1].reject(new Error('late failure'))
  assert.deepEqual(await Promise.all([first,second,third]),[{dropped:true},{dropped:true},{value:'new'}])
  assert.equal(lane.busy,false)
  const failing=ask();open[3].reject(new Error('坏了'))
  assert.equal((await failing).error.message,'坏了')
  const cancelled=ask();lane.cancel();open[4].resolve('ignored')
  assert.deepEqual([signals[4].aborted,await cancelled],[true,{dropped:true}])
})

test('the status line tells the states apart',()=>{
  const {indexLine}=helpers, base={state:'ready',revision:1,last_success:beijing('2026-12-23T19:40:00'),running:null,pending:[],failed:[]}
  const line=(patch,...rest)=>{const {state,text}=indexLine(patch && {...base,...patch},{codex:'Codex'},...rest);return [state,text]}
  assert.deepEqual(line({state:'not_built',last_success:null}),['not_built','未建立索引'])
  assert.deepEqual(line({state:'updating',running:{phase:'scan',source:'codex',done:12,total:40}}),['updating','正在更新 · Codex 12/40'])
  assert.deepEqual(line({state:'updating',running:{phase:'scan',source:'codex',done:2,total:5,unit:'conversation'}}),['updating','正在更新 · Codex 2/5 个会话'])
  assert.deepEqual(line({state:'updating',running:{phase:'scan',source:win('folder:E:/导出/会话'),done:0,total:0}}),['updating','正在更新 · 会话'])
  assert.deepEqual(line({state:'updating',running:{phase:'vectors',source:'',done:3,total:9}}),['updating','正在更新 · 语义索引 3/9'])
  assert.deepEqual(line({},true),['updating','正在更新'])
  assert.deepEqual(line({state:'partial',failed:[{},{}]}),['partial','2 个来源没有读到'])
  assert.deepEqual(line({state:'partial',failed:[{}],pending:[{}]}),['partial','1 个来源没有读到 · 1 个来源等待读取'])
  assert.match(line({})[1],/^最近更新 (2026\/)?12\/23 19:40$/)
  assert.equal(line(null)[0],'unknown')
})

test('range and model buttons reflect persisted index state',()=>{
  const {rangeBarState,rangeName,modelButtonState}=helpers
  for(const days of [30,90,0]) {
    const state=rangeBarState({range:{days,older:2}})
    assert.equal(state.buttons.find(item=>item.days===days).active,true)
    assert.equal(state.older,2)
    assert.equal(state.current,'')
  }
  const custom=rangeBarState({range:{days:14,older:3}})
  assert.equal(custom.current,'当前最近 14 天')
  assert.equal(custom.buttons.some(item=>item.active),false)
  assert.deepEqual(modelButtonState({model_mode:'keyword',model:{ready:false}},true),{visible:false})
  assert.deepEqual(modelButtonState({model_mode:'auto',model:{ready:true}},true),
    {visible:true,label:'语义检索已就绪',disabled:true})
  assert.equal(modelButtonState({model:{install:{state:'starting'}}},true).label,'正在准备下载…')
  assert.equal(modelButtonState({model:{install:{state:'downloading',percent:43}}},true).label,'正在下载 43%')
  assert.equal(modelButtonState({model:{install:{state:'verifying'}}},true).label,'正在检查推理组件…')
  assert.equal(modelButtonState({model:{install:{state:'failed'},missing:[],invalid:[]}},true).label,'重试安装')
  assert.match(modelButtonState({model:{install:{state:'installing',updatedAt:Date.now()-4000}}},true).label,/安装推理组件 · [4-9] 秒/)
  const failed=modelButtonState({model:{install:{state:'failed',message:'连接超时'}}},true)
  assert.equal(failed.label,'重试下载')
  assert.equal(failed.reason,'连接超时')
  assert.equal(modelButtonState({model:{}},true).label,'下载语义模型 (135 MB)')
  assert.equal(rangeName(0),'全部历史')
  assert.equal(rangeName(90),'最近 90 天')
})

test('index management shows the four resources, their counts and every state apart',()=>{
  const {manageState,manageRows,manageDetails,bytesLabel}=helpers
  const base={paused:false,model_mode:'auto',index:{state:'ready',documents:5,pending:[],failed:[]},keyword:{ready:true,sessions:5},
    model:{ready:true,modules:{onnxruntime:true,tokenizers:true,numpy:true},folder:'C:/模型/ minilm'},
    vectors:{sessions:5,segments:40,total:5,state:'ready',error:'',last_success:beijing('2026-12-23T19:40:00')},
    disk:{index_bytes:2048,model_bytes:1048576,total_bytes:1050624},last_success:beijing('2026-12-23T19:30:00'),vocab:null}
  const state=patch=>manageState({...base,...patch})
  assert.deepEqual([state({}).state,state({}).text],['ready','全部完成 · 关键词与语义索引均已建立'])
  assert.equal(state({paused:true}).state,'paused');assert.match(state({paused:true}).text,/已暂停/)
  assert.equal(state({model_mode:'keyword'}).state,'keyword');assert.match(state({model_mode:'keyword'}).text,/仅关键词模式/)
  assert.equal(state({index:{documents:0},keyword:{ready:false},vectors:{sessions:0,total:0}}).state,'empty')
  assert.equal(state({model:{ready:false,reason:'未部署本地模型'}}).state,'unavailable')
  const installing={ready:false,reason:'未部署本地模型',install:{state:'downloading',message:'正在下载公开的 MiniLM 模型（约 135 MB）'}}
  assert.equal(state({model:installing}).state,'building');assert.match(state({model:installing}).text,/正在自动下载并安装本地模型/)
  assert.doesNotMatch(state({model:installing}).text,/缺少本地模型/)
  assert.equal(state({model:installing,index:{documents:0},keyword:{ready:false},vectors:{sessions:0,total:0}}).state,'building','an empty store still shows the model download')
  const installFailed={ready:false,reason:'未部署本地模型',install:{state:'failed',message:'模型下载或 SHA-256 校验失败'}}
  assert.equal(state({model:installFailed}).state,'unavailable');assert.match(state({model:installFailed}).text,/自动安装本地模型失败 · 模型下载或 SHA-256 校验失败/)
  assert.equal(state({model:{ready:false,reason:'x',install:{state:'installing',message:'正在安装 CPU 推理依赖'}}}).state,'building')
  assert.equal(state({running:{phase:'scan',source:'codex',done:1,total:5}}).state,'ready','a keyword scan keeps a ready vector index ready')
  assert.equal(state({running:{phase:'vectors',done:2,total:5},vectors:{...base.vectors,sessions:2,state:'building'}}).state,'building')
  const partial=state({vectors:{...base.vectors,sessions:2,error:'3 个来源失败'}})
  assert.equal(partial.state,'partial');assert.match(partial.text,/部分失败/)
  const failed=state({vectors:{...base.vectors,sessions:0,error:'模型文件校验失败'}})
  assert.equal(failed.state,'failed');assert.match(failed.text,/模型文件校验失败/)
  // Four rows: sources, keyword, semantic vectors and the optional personal vocabulary.
  const rows=manageRows({...base,vocab:{stats:{candidate_terms:3,confirmed_terms:7,rejected_terms:1,pending_relations:2,sessions:5}}})
  assert.deepEqual(rows.map(row=>row.label),['来源扫描','关键词索引','语义向量索引','个人词表'])
  assert.match(rows[0].value,/已读取 5 个会话/)
  assert.match(rows[1].value,/已索引 5 个会话/)
  assert.match(rows[2].value,/已完成 5\/5 个会话 · 40 段/)
  assert.match(rows[3].value,/待确认术语 3/);assert.equal(rows[3].state,'ready')
  assert.match(manageRows(base)[3].value,/未启用/,'no vocabulary module is not shown as an error')
  assert.equal(manageRows({...base,paused:true})[1].state,'ready','keyword search stays available while paused')
  assert.match(manageRows({...base,paused:true})[2].value,/已暂停/)
  assert.match(manageRows({...base,model_mode:'keyword'})[2].value,/仅关键词模式/)
  assert.match(manageRows({...base,index:{...base.index,documents:0,pending:[{}]},keyword:{ready:false},vectors:{sessions:0,total:0}})[2].value,/无会话/)
  assert.match(manageRows({...base,model:{ready:false},vectors:{sessions:0,total:5,state:'unavailable'}})[2].value,/缺少模型/)
  assert.equal(manageRows({...base,model:installing,vectors:{sessions:0,total:5,state:'building'}})[2].state,'building')
  assert.match(manageRows({...base,model:installing,vectors:{sessions:0,total:5,state:'building'}})[2].value,/自动下载\/安装中/)
  assert.match(manageRows({...base,model:installFailed,vectors:{sessions:0,total:5,state:'unavailable'}})[2].value,/自动安装失败/)
  // Disk, last success, failures and model truth are separate facts.
  assert.deepEqual([bytesLabel(0),bytesLabel(2048),bytesLabel(1050624)],['0 B','2 KB','1.0 MB'])
  const details=manageDetails({...base,vectors:{...base.vectors,error:'模型文件校验失败'}})
  assert.match(details.disk,/1\.0 MB/);assert.match(details.disk,/索引 2 KB/);assert.match(details.disk,/模型 1\.0 MB/)
  assert.match(details.last,/来源扫描 (2026\/)?12\/23 19:30/);assert.match(details.last,/语义向量 (2026\/)?12\/23 19:40/)
  assert.equal(details.failure,'模型文件校验失败')
  assert.equal(manageDetails(base).failure,'')
  const missing=manageDetails({...base,model:{ready:false,reason:'未部署本地模型：缺少 tokenizer.json',modules:{onnxruntime:false,tokenizers:false,numpy:true},folder:'C:/模型'}})
  assert.match(missing.model,/不可用 · 未部署本地模型/);assert.match(missing.modelNote,/C:\/模型/);assert.match(missing.modelNote,/✗onnxruntime/);assert.match(missing.modelNote,/✗tokenizers/)
  const installingDetails=manageDetails({...base,model:{...installing,folder:'C:/模型',modules:{onnxruntime:true,tokenizers:true,numpy:true}}})
  assert.match(installingDetails.model,/自动安装中 · 正在下载公开的 MiniLM 模型/);assert.match(installingDetails.modelNote,/正在下载公开的 MiniLM 模型/)
  const failedDetails=manageDetails({...base,model:{...installFailed,folder:'C:/模型',modules:{onnxruntime:false,tokenizers:false,numpy:true}}})
  assert.match(failedDetails.model,/不可用 · 自动安装失败 · 模型下载或 SHA-256 校验失败/)
  assert.equal(manageDetails({...base,model:installing,vectors:{...base.vectors,error:'未部署本地模型：缺少 tokenizer.json'}}).failure,'','an installing model is not simultaneously shown as a vector failure')
  const readyWithStale=manageDetails({...base,model:{...base.model,install:{state:'failed',message:'模型安装已中断'}}})
  assert.equal(readyWithStale.model,'可用');assert.doesNotMatch(readyWithStale.modelNote,/自动安装失败|模型安装已中断/)
  assert.equal(manageDetails({...base,index:{...base.index,failed:[{label:'Codex',note:'没有读取权限'}]}}).failure,'Codex：没有读取权限')
  assert.equal(manageDetails({...base,vocab:{stats:{candidate_terms:3}}}).pendingTerms,3)
})

test('copied passages follow the original order, session by session',()=>{
  const p=(session,reference,offset,more={})=>({session,title:'标题 '+session,reference,offset,quote:reference+'@'+offset,role:'user',...more})
  const order=list=>helpers.inOrder(list).map(x=>x.quote)
  assert.deepEqual(order([p('a','9.0.x',5,{turn:9}),p('a','2.0.x',40,{turn:2}),p('a','2.0.x',3,{turn:2})]),['2.0.x@3','2.0.x@40','9.0.x@5'])
  // One passage without a message number: time decides for all of them. Without times the reference does.
  assert.deepEqual(order([p('a','x9',0,{turn:9,time:900}),p('a','x2',7,{time:200}),p('a','x2',1,{turn:2,time:200})]),['x2@1','x2@7','x9@0'])
  assert.deepEqual(order([p('a','12.0.x',0,{time:5}),p('a','3.0.x',8),p('a','3.0.x',2)]),['3.0.x@2','3.0.x@8','12.0.x@0'])
  const text=helpers.passagesMarkdown([p('b','4.0.x',0,{turn:4,slot:7}),p('a','1.0.x',0),{...p('b','1.0.x',2,{turn:1,slot:0}),quote:'两行\n原话'}])
  assert.deepEqual(text.split('\n').filter(line=>line.startsWith('#') || line.startsWith('>')),['# 标题 b','> 两行','> 原话','> 4.0.x@0','# 标题 a','> 1.0.x@0'])
  assert.match(text,/第 1 段 · 第 1 条发言 · 用户 · 1\.0\.x · 字符偏移 2/)
})

test('a decided item stays where it was',()=>{
  const {withKept}=helpers, ids=(items,kept)=>withKept(items.map(id=>({id})),kept.map(([id,at])=>({item:{id,old:true},at}))).map(i=>i.id+(i.old?'*':'')).join(' ')
  assert.equal(ids(['a','c'],[['b',1]]),'a b* c')
  assert.equal(ids(['c'],[['b',1],['a',0]]),'a* b* c')
  assert.equal(ids(['a'],[['b',9]]),'a b*')
  assert.equal(ids(['a','b'],[['b',0]]),'a b')
})

// The panel logic without a browser: a scripted host and a clock that only moves when the test says so.
function desk(t,answers={},project=null,persist=true) {
  mock.timers.enable({apis:['setTimeout','Date'],now:beijing('2026-12-23T20:00:00')})
  t.after(()=>mock.timers.reset())
  const log=[], index={state:'ready',revision:1,last_success:1,last_attempt:1,running:null,pending:[],failed:[]}
  const hits=(total,more={})=>({status:total?'choose':'no_matches',total,sessions:total,candidates:Array.from({length:Math.min(15,total)},(_,i)=>({session:'s'+i})),semantic_error:'',index:{...index},...more})
  const request=async(body,signal)=>{log.push({...body,signal});return answers[body.op]?answers[body.op](body,signal):body.op==='status'?{index:{...index}}:{}}
  const kit=create({React,request,persist,project}).helpers, memory=kit.createMemory(), app=kit.createApp(memory,project)
  const settle=async()=>{for(let i=0;i<3;i++) await new Promise(setImmediate)}
  const tick=async ms=>{mock.timers.tick(ms);await settle()}
  return {app,memory,index,hits,settle,tick,log,ops:op=>log.filter(x=>x.op===op),answers}
}

test('polling follows the index and stops with the panel',async t=>{
  const d=desk(t), stop=d.app.start(null)
  await d.settle()
  assert.equal(d.ops('status').length,1)
  await d.tick(10000)
  assert.equal(d.ops('status').length,1,'an idle index is not asked every second')
  await d.tick(20000)
  Object.assign(d.index,{state:'updating',running:{phase:'scan',source:'codex',done:1,total:9}})
  await d.tick(30000)
  const before=d.ops('status').length
  for(let i=0;i<4;i++) await d.tick(1500)
  assert.equal(d.ops('status').length,before+4)
  Object.assign(d.index,{state:'partial',running:null,pending:[{label:'测试端'}]})
  await d.tick(1500);await d.tick(1500)
  assert.equal(d.ops('status').length,before+6,'waiting sources are polled as well')
  stop()
  await d.tick(60000)
  assert.equal(d.ops('status').length,before+6)
})

test('a changed index repeats the same query once and silently',async t=>{
  const d=desk(t);d.answers.pair_search=body=>d.hits(body.query==='空'?0:40)
  const stop=d.app.start(null);await d.settle()
  d.app.filter({frameworks:['codex']})
  d.app.search({query:' 样品 ',offset:15});await d.settle()
  assert.deepEqual(d.ops('pair_search').map(x=>[x.query,x.offset,x.scope]),[['样品',15,{frameworks:['codex']}]])
  const seen=[];d.memory.subscribe(()=>seen.push(d.memory.get('asking')))
  Object.assign(d.index,{state:'updating',revision:2,running:{phase:'scan',source:'codex',done:3,total:9}})
  await d.tick(30000)
  assert.deepEqual(d.ops('pair_search').slice(1).map(x=>[x.query,x.offset,x.scope]),[['样品',15,{frameworks:['codex']}]])
  assert.ok(seen.every(asking=>!asking),'the user sees no waiting state')
  for(let i=0;i<5;i++) await d.tick(1500)
  assert.equal(d.ops('pair_search').length,2,'progress without new content is not a reason to ask again')
  // "Nothing found" also depends on the state, so it is asked again when the update ends without changes.
  d.answers.pair_search=()=>d.hits(0,{status:d.index.running?'updating':'no_matches'})
  d.app.search({query:'空'});await d.settle()
  Object.assign(d.index,{state:'ready',running:null})
  for(let i=0;i<5;i++) await d.tick(1500)
  assert.equal(d.ops('pair_search').length,4)
  assert.equal(d.memory.get('found').hits.status,'no_matches')
  // A scoped answer may keep another state than the whole index. That must not turn into endless questions.
  Object.assign(d.index,{state:'partial',failed:[{label:'Kimi'}],pending:[{label:'测试端'}]})
  for(let i=0;i<9;i++) await d.tick(30000)
  assert.equal(d.ops('pair_search').length,5)
  stop()
})

test('a newer search wins over a silent refresh and over late answers',async t=>{
  const d=desk(t), open=[]
  d.answers.pair_search=body=>new Promise(resolve=>open.push({body,resolve}))
  const stop=d.app.start(null);await d.settle()
  d.app.search({query:'甲'});await d.settle();open[0].resolve(d.hits(3));await d.settle()
  d.index.revision=2;d.index.pending=[{label:'x'}]
  await d.tick(30000)
  assert.equal(open.length,2)
  await d.tick(1500)
  assert.equal(open.length,2,'a running refresh is not restarted by the next poll')
  d.app.search({query:'乙'});await d.settle()
  assert.equal(d.ops('pair_search')[1].signal.aborted,true)
  open[2].resolve(d.hits(7));await d.settle()
  open[1].resolve(d.hits(99));await d.settle()
  assert.deepEqual([d.memory.get('found').query,d.memory.get('found').hits.total,d.memory.get('asking')],['乙',7,null])
  d.app.search({query:'丙'});d.app.clear();await d.settle();open[3].resolve(d.hits(1));await d.settle()
  assert.equal(d.memory.get('found'),null)
  stop()
})

test('refresh joins a running update and survives a broken connection',async t=>{
  const d=desk(t);d.answers.manual_refresh=()=>({busy:true})
  const stop=d.app.start(null);await d.settle()
  Object.assign(d.index,{state:'updating',running:{phase:'scan',source:'codex',done:1,total:2}})
  d.app.update();await d.settle();d.app.update();await d.settle()
  assert.equal(d.ops('manual_refresh').length,2)
  assert.deepEqual([d.memory.get('updating'),d.memory.get('notice').alert],['joined',false])
  Object.assign(d.index,{state:'ready',running:null});await d.tick(1500)
  assert.deepEqual([d.memory.get('updating'),d.memory.get('notice').text],['','更新已完成。'])
  d.answers.manual_refresh=()=>{throw new Error('连接中断')}
  Object.assign(d.index,{state:'updating',running:{phase:'daily',source:'',done:0,total:0}})
  d.app.update();await d.settle()
  assert.deepEqual([d.memory.get('updating'),d.memory.get('notice').alert],['joined',false],'the host is still working')
  Object.assign(d.index,{state:'ready',running:null});await d.tick(1500)
  d.app.update();await d.settle()
  assert.deepEqual([d.memory.get('updating'),d.memory.get('notice').text],['','更新失败：连接中断'])
  stop()
})

test('an update requested while another is pending sends a second job and refreshes on completion',async t=>{
  const d=desk(t),open=[]
  d.answers.manual_refresh=()=>new Promise((resolve,reject)=>open.push({resolve,reject}))
  const stop=d.app.start(null);await d.settle()
  const before=d.ops('status').length
  const first=d.app.update()
  await d.settle()
  const second=d.app.update(undefined,'正在补扫最近 90 天的会话。')
  await d.settle()
  assert.equal(d.ops('manual_refresh').length,2)
  assert.equal(d.memory.get('notice').text,'正在补扫最近 90 天的会话。')

  open[1].reject(new Error('第二次连接失败'))
  await d.settle()
  assert.equal(d.memory.get('notice').text,'更新失败：第二次连接失败')
  assert.equal(d.memory.get('notice').alert,true)
  open[0].resolve({partial:false})
  await Promise.all([first,second])
  assert.equal(d.memory.get('notice').text,'更新失败：第二次连接失败')
  assert.ok(d.ops('status').length>before)
  assert.equal(d.memory.get('updating'),'')
  stop()
})

test('a host project limits the search until the user lifts it',async t=>{
  const d=desk(t,{},{cwd:'E:/课题/成图',label:'成图'},false);d.answers.pair_search=()=>d.hits(1)
  const stop=d.app.start(null)
  d.app.search({query:'甲'});await d.settle()
  d.app.filter({groups:[]});await d.settle()
  assert.deepEqual(d.ops('pair_search').map(x=>x.scope),[{cwd:['E:/课题/成图']},{}])
  d.answers.manual_refresh=()=>new Promise(()=>{})
  d.app.update();await d.settle();stop()
  assert.equal(d.ops('manual_refresh')[0].signal.aborted,true)
})

test('generated client files are reproducible and --check notices stale ones',()=>{
  const run=(cwd,...args)=>spawnSync(python,['-B','-X','utf8','scripts/build_client.py',...args],{cwd,encoding:'utf8'})
  assert.equal(run(here,'--check').status,0,'run scripts/build_client.py after changing ui/')
  const copy=mkdtempSync(join(tmpdir(),'asm 构建 '))
  try {
    // fs.cpSync of this Node version crashes on paths with Chinese characters.
    for(const name of ['ui/panel.js','ui/dsh.js','scripts/build_client.py']) {
      mkdirSync(dirname(join(copy,name)),{recursive:true})
      writeFileSync(join(copy,name),readFileSync(join(here,name)))
    }
    assert.deepEqual([run(copy,'--check').status,run(copy).status,run(copy,'--check').status],[1,0,0])
    const built=readFileSync(join(copy,'client.js'))
    assert.deepEqual(built,readFileSync(join(here,'client.js')))
    assert.ok(!/[^\r]\n/.test(built.toString()),'client.js keeps its CRLF line endings')
    writeFileSync(join(copy,'ui/panel.js'),readFileSync(join(copy,'ui/panel.js'),'utf8').replace('会话汇总','会话 汇总'))
    assert.equal(run(copy,'--check').status,1)
    assert.deepEqual(readFileSync(join(copy,'client.js')),built,'--check writes nothing')
    mkdirSync(join(copy,'bohrium'))
    writeFileSync(join(copy,'bohrium/shell.js'),'window.started=typeof createSessionMemoryUI\n')
    assert.equal(run(copy).status,0)
    const shell=readFileSync(join(copy,'bohrium/client.js'),'utf8'), context={window:{}}
    vm.runInNewContext(shell,context)
    assert.deepEqual([context.window.started,Object.keys(context),shell.includes('\r')],['function',['window'],false])
  } finally {rmSync(copy,{recursive:true,force:true})}
})

test('the DSH shell keeps its registrations and offers a draft only when the host can take one',()=>{
  function start(services) {
    let bundle
    const context={window:{__ModuleLoader__:{load:definition=>{bundle=definition}}}}, entries=[], undo=[]
    vm.runInNewContext(read('client.js'),context)
    assert.deepEqual(Object.keys(context),['window'],'nothing becomes a global name')
    const plugin=bundle.factory(name=>{assert.equal(name,'react');return React})
    plugin.apply({slots:{inject:(_,register)=>register(),register:(slot,component)=>entries.push({...slot,component:typeof component})},
      inject:(wanted,ready)=>{if(wanted.every(name=>services[name])) undo.push(ready(services))}})
    return {id:bundle.id,inject:[...plugin.inject],entries,undo}
  }
  const sent=[], plain=start({}), full=start({uiWorkspace:{startSession:(...args)=>sent.push(args)}}), older=start({uiWorkspace:{}})
  assert.deepEqual([plain.id,plain.inject],['dsh-agent-session-memory',['slots']])
  assert.deepEqual(plain.entries,[{name:'main',key:'agent-session-memory',component:'function'},
    {name:'sidebar.panellist',id:'agent-session-memory',order:20,label:'会话汇总',component:'function'}])
  assert.deepEqual([plain.undo,older.undo,full.undo.map(x=>typeof x),sent],[[],[undefined],['function'],[]],'offering a draft never starts a chat')
})
