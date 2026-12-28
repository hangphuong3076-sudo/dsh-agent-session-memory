import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'

// Exercise actual panel controls without a web server.
const code=readFileSync(new URL('./ui/panel.js',import.meta.url),'utf8')
const create=new Function(code.replace('return {Panel,Icon,helpers:', 'return {Handoff,Panel,Icon,helpers:')+
  '\nreturn createSessionMemoryUI')()
test('optional handoff evidence starts unchecked and bulk selection includes only other chats',()=>{
  let wire
  const app={}
  const React={createElement:(type,props,...children)=>({name:type?.name || type,props,children}),
    createContext:()=>({}),useContext:()=>app,useMemo:f=>f(),useSyncExternalStore:(_,read)=>read(),
    useState:x=>[x,()=>{}],useReducer:()=>[0,()=>{}],useRef:current=>({current}),useEffect:()=>{}}
  const {Handoff,helpers}=create({React})
  app.memory=helpers.createMemory()
  const item=(id,text)=>({id,text,checked:false,evidence:[{key:id,session:id,quote:text}]})
  const sections={related:[item('a','SVG'),item('b','英文摘要')],
    review:[item('c','请先核对')],unclassified:[item('d','未分类内容')]}
  app.memory.answer=key=>{
    wire=JSON.parse(key)
    return {epoch:0,data:{status:'ready',sections,markdown:'PDF',sources:[{key:'b',title:'会话 B'}]}}
  }
  const draw=()=>{
    const nodes=[]
    function walk(node) {
      if (!node || typeof node!=='object') return
      if (Array.isArray(node)) return node.forEach(walk)
      nodes.push(node)
      node.children.forEach(walk)
    }
    walk(Handoff({level:{id:'test',sessions:['only'],query:''}}))
    return {rows:nodes.filter(x=>x.name==='Item'),bulk:nodes.find(x=>x.props?.['data-key']==='select:related'),
      captions:nodes.filter(x=>x.name==='Fold').map(x=>x.props.summary)}
  }
  let state=draw()
  assert.deepEqual(wire.decisions,{})
  assert.equal(state.rows.length,4)
  assert.ok(state.rows.every(r=>!r.props.check.on))
  assert.ok(state.captions.includes('同项目其他会话后来提过的要求（2 条）'))
  assert.ok(state.captions.includes('还有 1 句你说过的话没有归类 · 默认不带入草稿，点此核对'))
  assert.equal(state.rows[2].props.about({key:'b'}).title,'会话 B')
  state.bulk.props.onClick()
  state=draw()
  assert.deepEqual(wire.decisions,{a:'confirm',b:'confirm'})
  state.rows.find(r=>r.props.item.id==='d').props.check.change()
  state=draw()
  assert.deepEqual(wire.decisions,{a:'confirm',b:'confirm',d:'confirm'})
  state.bulk.props.onClick()
  state=draw()
  assert.deepEqual(wire.decisions,{d:'confirm'})
  state.rows.find(r=>r.props.item.id==='c').props.check.change()
  draw()
  assert.deepEqual(wire.decisions,{c:'confirm',d:'confirm'})
  delete sections.related
  assert.equal(draw().bulk,undefined)
})
