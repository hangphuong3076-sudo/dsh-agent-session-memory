import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { formatText, main, progressText, selectPython } from './headless.js'

const ROOT = fileURLToPath(new URL('.', import.meta.url))
const CLI = join(ROOT, 'headless.js')

function findPython() {
  const candidates = [process.env.ASM_TEST_PYTHON,
    process.platform === 'win32' ? 'python' : 'python3',
    process.platform === 'win32' ? 'python3' : 'python'].filter(Boolean)
  for (const candidate of candidates) {
    const probe = spawnSync(candidate, ['-B', '-X', 'utf8', '-c', 'import numpy'], {
      encoding:'utf8', windowsHide:true, timeout:15000,
    })
    if (probe.status === 0) return candidate
  }
  return null
}

const PYTHON = findPython()

test('progress and transcripts use known source labels only', () => {
  assert.equal(progressText({phase:'scan',source:'dsh',done:3,total:8}),'正在读取 DSH 3/8')
  assert.equal(progressText({phase:'scan',source:'',done:0,total:0}),'正在读取会话来源')
  assert.equal(progressText({phase:'scan',source:'local-b778'}),'正在读取会话来源')
  assert.equal(formatText({command:'show',session:'x',page:1},{title:'标题',framework:'codex',cwd:'E:/项目',turns:[]})
    .split('\n')[1], 'Codex · E:/项目')
  assert.equal(formatText({command:'show',session:'x',page:1},{title:'标题',framework:'local-b778',cwd:'E:/项目',turns:[]})
    .split('\n')[1], 'E:/项目')
})

test('Python selection follows overrides, skips empty PATH shims, then uses DSH', (t) => {
  const root=mkdtempSync(join(tmpdir(),'asm-headless-python-'))
  t.after(()=>rmSync(root,{recursive:true,force:true,maxRetries:5}))
  const empty=join(root,'empty'),real=join(root,'real'),runtime=join(root,'runtime')
  mkdirSync(empty);mkdirSync(real);mkdirSync(join(runtime,'dependencies','python'),{recursive:true})
  const python=process.platform==='win32'?'python.exe':'python'
  const python3=process.platform==='win32'?'python3.exe':'python3'
  writeFileSync(join(empty,python),Buffer.alloc(0))
  writeFileSync(join(real,python3),'not executed')
  const bundled=join(runtime,'dependencies','python',...(process.platform==='win32'?['python.exe']:['bin','python3']))
  mkdirSync(join(runtime,'dependencies','python','bin'),{recursive:true})
  writeFileSync(bundled,'not executed')
  const env={PATH:[empty,real].join(delimiter),DSH_HOME:root,DSH_PRIMARY_RUNTIME:runtime}
  assert.equal(selectPython({python:'explicit'},env),'explicit')
  assert.equal(selectPython({}, {...env,AGENT_MEMORY_PYTHON:'environment'}),'environment')
  assert.equal(selectPython({},env),join(real,python3))
  assert.equal(selectPython({}, {...env,PATH:empty}),bundled)
  const dshMain=join(root,'dsh-main'),mainRuntime=join(dshMain,'dsh-runtimes','dsh-primary-runtime')
  const fallback=join(mainRuntime,'dependencies','python',...(process.platform==='win32'?['python.exe']:['bin','python3']))
  mkdirSync(join(mainRuntime,'dependencies','python','bin'),{recursive:true})
  writeFileSync(fallback,'not executed')
  assert.equal(selectPython({}, {PATH:empty,DSH_HOME:dshMain}),fallback)
  assert.equal(selectPython({}, {PATH:'',DSH_HOME:join(root,'missing')}),
    process.platform==='win32'?'python':'python3')
})

test('text output includes missing-source, no-match and older-session guidance', () => {
  assert.equal(formatText({command:'status'},{
    index:{state:'partial',documents:408,range:{days:30,older:2},failed:[{label:'Codex',note:'没有读取权限'}],
      pending:[{label:'Claude'}]},
  }), '已收录 408 个会话（最近 30 天）\n还有 2 个更早的会话没有收录：运行 asm refresh --days all\nCodex：没有读取权限\n还有来源没有读取，运行 asm refresh。')
  assert.equal(formatText({command:'search',query:'校准'},{
    candidates:[],index:{range:{days:30,older:2089}},
  }), '没有找到「校准」。\n还有 2089 个更早的会话没有收录：asm refresh --days all')
})

test('text search distinguishes assistant and title excerpts', () => {
  const output=formatText({command:'search',query:'计划'},{
    sessions:2,candidates:[
      {title:'助手结论',session:'a',framework:'Codex',hit:{role:'assistant',quote:'备选日期为周五。'}},
      {title:'项目计划',session:'b',framework:'DSH',semantic:{role:'title',field:'title',quote:'年度计划'}},
    ],
  })
  assert.match(output,/助手说的：备选日期为周五。/)
  assert.match(output,/标题：年度计划/)
})

test('no arguments print short usage on a TTY', async () => {
  let output=''
  const original=process.stdout.write
  process.stdout.write=chunk=>{output+=String(chunk);return true}
  try { assert.equal(await main([],true),0) }
  finally { process.stdout.write=original }
  assert.match(output,/^asm · 查找这台电脑上和各种 AI 的旧对话/)
  assert.match(output,/asm recent/)
  assert.match(output,/完整说明：asm help/)
})

test('no command with --text prints short usage in a pipe', (t) => {
  const root=mkdtempSync(join(tmpdir(),'asm-headless-short-usage-'))
  t.after(()=>rmSync(root,{recursive:true,force:true,maxRetries:5}))
  const result=run(['--text'],environment(root))
  assert.equal(result.status,0,result.stderr)
  assert.match(result.stdout,/^asm · 查找这台电脑上和各种 AI 的旧对话/)
  assert.match(result.stdout,/完整说明：asm help/)
  assert.equal(result.stderr,'')
})

test('a fast CLI call exits without a leftover progress timer', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root = mkdtempSync(join(tmpdir(), 'asm-headless-fast-call-'))
  t.after(() => rmSync(root, { recursive:true, force:true, maxRetries:5 }))
  const started = performance.now()
  const result = run(['--home', join(root, 'home'), '--python', PYTHON, 'call', 'status', '--json'], environment(root))
  assert.equal(result.status, 0, result.stderr)
  assert.ok(performance.now() - started < 1000, 'a completed call must not wait for the progress timer')
})

function environment(root) {
  const user = join(root, 'user')
  const local = join(root, 'AppDataLocal')
  const roaming = join(root, 'AppDataRoaming')
  const temp = join(root, 'tmp')
  for (const dir of [user, local, roaming, temp]) mkdirSync(dir, { recursive:true })
  return {
    ...process.env, HOME:user, USERPROFILE:user, APPDATA:roaming, LOCALAPPDATA:local,
    TEMP:temp, TMP:temp, TMPDIR:temp, AGENT_MEMORY_USER_DIR:user,
    AGENT_MEMORY_ZCODE_DB:join(root, 'no-zcode.sqlite'), AGENT_MEMORY_CHATGPT_EXPORTS:join(root, 'no-exports'),
    AGENT_MEMORY_HEADLESS_HOME:join(root, 'unused-headless-home'),
    AGENT_MEMORY_DIR:join(root, 'unused-store'), AGENT_MEMORY_MODEL_DIR:join(root, 'unused-models'),
    DSH_HOME:join(root, 'unused-dsh'), AGENT_MEMORY_INDEX_DAYS:'0', PYTHONUTF8:'1', PYTHONIOENCODING:'utf-8',
  }
}

function run(args, env, options = {}) {
  return spawnSync(process.execPath, [CLI, ...args], {
    cwd:options.cwd || ROOT, env, encoding:'utf8', windowsHide:true, timeout:120000, maxBuffer:16 * 1024 * 1024,
  })
}

function errorLines(result) {
  const lines = result.stderr.split(/\r?\n/).filter(Boolean)
  assert.ok(lines.length > 0, 'stderr 应有 JSON 日志')
  return lines.map(line => JSON.parse(line))
}

function checkErrorLog(line, pattern) {
  assert.equal(line.schema, 'asm.log.v1')
  assert.equal(line.level, 'error')
  assert.equal(line.source, 'headless')
  assert.equal(line.event, 'command-failed')
  assert.equal(typeof line.ts, 'string')
  assert.match(line.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/)
  assert.equal(typeof line.message, 'string')
  if (pattern) assert.match(line.message, pattern)
}

test('--help succeeds without DSH packages, Python, or touching a home', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'asm-headless-help-'))
  t.after(() => rmSync(root, { recursive:true, force:true, maxRetries:5 }))
  const env = environment(root)
  delete env.NODE_PATH
  const result = run(['--help'], env, { cwd:tmpdir() })
  assert.equal(result.status, 0, result.stderr)
  assert.match(result.stdout, /用法:/)
  assert.match(result.stdout, /recent/)
  assert.match(result.stdout, /search <query>/)
  assert.match(result.stdout, /show <session>/)
  assert.match(result.stdout, /--text/)
  assert.match(result.stdout, /终端用文字，管道用 JSON/)
  assert.equal(result.stderr, '')
  assert.equal(existsSync(env.AGENT_MEMORY_HEADLESS_HOME), false)
  const source = readFileSync(CLI, 'utf8')
  assert.doesNotMatch(source, /@deepseek-ai|from\s+['"][^'"]*(?:index\.js|bohrium)/)
  assert.doesNotMatch(source, /import\s+[^'"]*['"][^'"]*(?:index\.js|bohrium)/)
})

test('a synthetic Chinese/space archive is added, refreshed and searched with a citation', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root = mkdtempSync(join(tmpdir(), 'asm-headless-real-'))
  t.after(() => rmSync(root, { recursive:true, force:true, maxRetries:5 }))
  const env = environment(root)
  env.AGENT_MEMORY_INDEX_DAYS='30'
  const home = join(root, '无头 home')
  const archive = join(root, '导出 目录 中文')
  mkdirSync(archive, { recursive:true })
  writeFileSync(join(archive, '记录 一.md'),
    '# 光栅记录\n唯一标识 QX7731 的中文原话：先导出矢量图。\n', 'utf8')
  const base = ['--home', home, '--python', PYTHON]

  const added = run([...base, 'add-archive', '测试端', archive], env)
  assert.equal(added.status, 0, added.stderr)
  const registration = JSON.parse(added.stdout)
  assert.equal(registration.source.startsWith('local-'), true)
  assert.equal(registration.folder.toLowerCase().endsWith('导出 目录 中文'), true)
  assert.equal(statSync(registration.folder).isDirectory(), true)
  assert.equal(existsSync(join(home, 'store', 'history-v1.sqlite')), true)
  assert.equal(existsSync(join(home, 'models')), true)
  assert.equal(existsSync(join(home, 'home')), false)
  assert.equal(existsSync(env.AGENT_MEMORY_DIR), false, '默认不得写到外部 DSH store')
  assert.equal(existsSync(env.AGENT_MEMORY_HEADLESS_HOME), false, '--home 优先于环境默认值')

  const textArchive=join(root,'文字导出')
  mkdirSync(textArchive)
  writeFileSync(join(textArchive,'另一条.md'),'# 文字模式\n这是第二个归档来源。\n','utf8')
  const addedText=run([...base,'add-archive','文字端',textArchive,'--text'],env)
  assert.equal(addedText.status,0,addedText.stderr)
  assert.match(addedText.stdout,/^已收录 \d+ 个会话/)
  assert.doesNotMatch(addedText.stderr,/\{"schema":"asm\.log\.v1"/)

  const afterAdd = run([...base, 'status', '--json'], env)
  assert.equal(afterAdd.status, 0, afterAdd.stderr)
  assert.ok(JSON.parse(afterAdd.stdout).index.documents >= 1, 'add-archive 已等到目录读取完成')
  const recentText=run([...base,'recent','--limit','5','--text'],env)
  assert.equal(recentText.status,0,recentText.stderr)
  assert.match(recentText.stdout,/^最近 \d+ 个会话（共收录 \d+ 个）/)
  assert.match(recentText.stdout,/看全文：asm show <会话ID>/)
  assert.doesNotMatch(recentText.stderr,/\{"schema":"asm\.log\.v1"/)

  const refreshed = run([...base, 'refresh'], env)
  assert.equal(refreshed.status, 0, refreshed.stderr)
  assert.equal(typeof JSON.parse(refreshed.stdout).partial, 'boolean')

  const searched = run([...base, 'search', 'QX7731', '--json'], env)
  assert.equal(searched.status, 0, searched.stderr)
  assert.equal(searched.stdout.trim().split(/\r?\n/).length, 1, '--json 应紧凑单行')
  const found = JSON.parse(searched.stdout)
  assert.equal(searched.stdout,JSON.stringify(found)+'\n','--json keeps the compact byte format')
  assert.ok(Array.isArray(found.candidates) && found.candidates.length >= 1)
  assert.equal(found.status, 'choose')
  const candidate = found.candidates.find(item => item.title === '光栅记录') || found.candidates[0]
  assert.ok(candidate.hit && candidate.hit.reference, '候选必须带可回读引用')
  assert.match(candidate.hit.quote, /QX7731/)
  assert.equal(candidate.framework, '测试端')
  const searchText=run([...base,'search','QX7731','--keyword','--text'],env)
  assert.equal(searchText.status,0,searchText.stderr)
  assert.match(searchText.stdout,/^找到 \d+ 个会话：QX7731/)
  assert.match(searchText.stdout,/你说的：.*QX7731/)
  assert.doesNotMatch(searchText.stderr,/\{"schema":"asm\.log\.v1"/)

  const limited = run([...base, 'search', 'QX7731', '--sort', 'newest', '--limit', '1', '--keyword', '--json'], env)
  assert.equal(limited.status, 0, limited.stderr)
  const capped = JSON.parse(limited.stdout)
  assert.equal(capped.candidates.length, 1)
  assert.equal(capped.candidates[0].hit.reference, candidate.hit.reference)

  const status = run([...base, 'status'], env)
  assert.equal(status.status, 0, status.stderr)
  assert.match(status.stdout, /\n  "/, '默认输出 pretty JSON')
  const statusValue=JSON.parse(status.stdout)
  assert.equal(status.stdout,JSON.stringify(statusValue,null,2)+'\n','default pipes keep pretty JSON bytes')
  const index = statusValue.index
  assert.ok(index.documents >= 1)
  assert.ok(['ready', 'partial'].includes(index.state), index.state)
  const statusText=run([...base,'status','--text'],env)
  assert.equal(statusText.status,0,statusText.stderr)
  assert.match(statusText.stdout,/^已收录 \d+ 个会话（最近 30 天）/)
  assert.doesNotMatch(statusText.stderr,/\{"schema":"asm\.log\.v1"/)
  const pretty=run([...base,'status','--pretty'],env)
  assert.equal(pretty.status,0,pretty.stderr)
  const prettyValue=JSON.parse(pretty.stdout)
  assert.equal(pretty.stdout,JSON.stringify(prettyValue,null,2)+'\n','--pretty keeps the indented byte format')

  const managed = run([...base, 'call', 'index_manage', '--args', JSON.stringify({ action:'status' }), '--json'], env)
  assert.equal(managed.status, 0, managed.stderr)
  const keyword = JSON.parse(managed.stdout).keyword
  assert.equal(keyword.ready, true)
  assert.ok(keyword.sessions >= 1)

  const all = run([...base, 'refresh', '--days', 'all', '--json'], env)
  assert.equal(all.status, 0, all.stderr)
  const afterAll = run([...base, 'status', '--json'], env)
  assert.equal(JSON.parse(afterAll.stdout).index.range.days, 0)
  const refreshText=run([...base,'refresh','--text'],env)
  assert.equal(refreshText.status,0,refreshText.stderr)
  assert.match(refreshText.stdout,/^已收录 \d+ 个会话（全部）/)
})

test('recent indexes DSH_HOME sessions, scopes projects, caps titles and reports cold progress', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root=mkdtempSync(join(tmpdir(),'asm-headless-recent-'))
  t.after(()=>rmSync(root,{recursive:true,force:true,maxRetries:5}))
  const env=environment(root),home=join(root,'headless'),dsh=join(root,'custom-dsh'),sessions=join(dsh,'sessions')
  env.AGENT_MEMORY_INDEX_DAYS='30'
  env.DSH_HOME=dsh
  const writeSession=(id,cwd,title,time)=>{
    const folder=join(sessions,'agent',id)
    mkdirSync(folder,{recursive:true})
    const path=join(folder,'session.v1.jsonl')
    const events=[
      {type:'session',id,cwd,delegationDepth:0},
      {type:'session/title',data:{title}},
      {type:'user/message',seq:1,time,data:{source:{kind:'user'},content:[{type:'text',text:'recent fixture '+id}]}},
    ]
    writeFileSync(path,events.map(event=>JSON.stringify(event)).join('\n')+'\n','utf8')
    utimesSync(path,new Date(time),new Date(time))
    return path
  }
  const now=Date.now(),longTitle='最近标题'.repeat(100)
  const first=writeSession('first','E:/project/recent',longTitle,now-60_000)
  const second=writeSession('second','E:/project/other','最新会话',now)
  const before=[readFileSync(first),readFileSync(second)]
  const base=['--home',home,'--python',PYTHON,'recent','--json']
  const result=run(base,env)
  assert.equal(result.status,0,result.stderr)
  assert.equal(result.stdout.trim().split(/\r?\n/).length,1)
  const value=JSON.parse(result.stdout)
  assert.equal(value.sessions[0].session,'second')
  assert.equal(value.sessions[0].title,'最新会话')
  assert.equal(value.total,2)
  assert.ok(value.index.documents>=2)
  const logs=errorLines(result)
  const initial=logs.find(line=>line.event==='progress')
  assert.ok(initial)
  assert.match(initial.message,/首次使用：正在读取最近 30 天的本机会话并建立索引/)
  assert.equal(readdirSync(dsh).join(','),'sessions','DSH_HOME remains read-only')

  const project=run([...base,'--project','E:/project/recent'],env)
  assert.equal(project.status,0,project.stderr)
  const scoped=JSON.parse(project.stdout)
  assert.equal(scoped.total,1)
  assert.equal(scoped.sessions[0].session,'first')
  assert.equal(scoped.sessions[0].title.length,200)
  assert.deepEqual([readFileSync(first),readFileSync(second)],before)
})

test('recent with no sessions exits 1 and keeps result JSON on stdout', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root=mkdtempSync(join(tmpdir(),'asm-headless-recent-empty-'))
  t.after(()=>rmSync(root,{recursive:true,force:true,maxRetries:5}))
  const result=run(['--home',join(root,'home'),'--python',PYTHON,'recent','--json'],environment(root))
  assert.equal(result.status,1,result.stderr)
  assert.deepEqual(JSON.parse(result.stdout).sessions,[])
  checkErrorLog(errorLines(result).find(line=>line.level==='error'),/没有找到匹配的会话/)
})

test('show text reads a transcript in 20-message pages', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root=mkdtempSync(join(tmpdir(),'asm-headless-show-'))
  t.after(()=>rmSync(root,{recursive:true,force:true,maxRetries:5}))
  const env=environment(root),dsh=join(root,'dsh'),folder=join(dsh,'sessions','agent','paged')
  env.DSH_HOME=dsh
  mkdirSync(folder,{recursive:true})
  const events=[
    {type:'session',id:'paged',cwd:'E:/项目/分页',delegationDepth:0},
    {type:'session/title',data:{title:'分页测试'}},
    ...Array.from({length:21},(_,i)=>({type:'user/message',seq:i+1,time:Date.now()+i,
      data:{source:{kind:'user'},content:[{type:'text',text:'第 '+(i+1)+' 条消息'}]}})),
  ]
  writeFileSync(join(folder,'session.v1.jsonl'),events.map(event=>JSON.stringify(event)).join('\n')+'\n','utf8')
  const base=['--home',join(root,'headless'),'--python',PYTHON]
  const refresh=run([...base,'refresh','--text'],env)
  assert.equal(refresh.status,0,refresh.stderr)
  assert.match(refresh.stdout,/^已收录 \d+ 个会话/)
  assert.match(refresh.stderr,/正在读取/)
  assert.doesNotMatch(refresh.stderr,/\{"schema":"asm\.log\.v1"/)
  const first=run([...base,'show','paged','--text'],env)
  assert.equal(first.status,0,first.stderr)
  assert.equal((first.stdout.match(/^你 · /gm)||[]).length,20)
  assert.match(first.stdout,/下一页：asm show paged --page 2/)
  const second=run([...base,'show','paged','--page','2','--text'],env)
  assert.equal(second.status,0,second.stderr)
  assert.equal((second.stdout.match(/^你 · /gm)||[]).length,1)
  assert.doesNotMatch(second.stdout,/下一页：/)
})

test('bad arguments exit 2 with one-line JSON error logs and keep stdout empty', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'asm-headless-usage-'))
  t.after(() => rmSync(root, { recursive:true, force:true, maxRetries:5 }))
  const env = environment(root)
  for (const args of [
    [],
    ['search'],
    ['search', 'ALPHA', '--sort', 'random'],
    ['search', 'ALPHA', '--limit', '0'],
    ['search', 'ALPHA', '--limit', '1001'],
    ['search', 'ALPHA', '--unknown'],
    ['call', 'status', '--args', '{bad'],
    ['call', 'status', '--args', '[]'],
    ['add-archive', 'only-name'],
    ['not-a-command'],
  ]) {
    const result = run(args, env)
    assert.notEqual(result.status, 0, args.join(' '))
    assert.equal(result.status, 2, args.join(' '))
    assert.equal(result.stdout, '', args.join(' '))
    const lines = errorLines(result)
    assert.equal(lines.length, 1, args.join(' '))
    checkErrorLog(lines[0])
  }
})

test('no-result search keeps pure result JSON on stdout, logs an error and exits 1', {
  skip:!PYTHON && '没有可用的 Python+numpy',
}, (t) => {
  const root = mkdtempSync(join(tmpdir(), 'asm-headless-empty-'))
  t.after(() => rmSync(root, { recursive:true, force:true, maxRetries:5 }))
  const env = environment(root)
  const home = join(root, '空主题 home')
  const archive = join(root, '空索引来源')
  mkdirSync(archive, { recursive:true })
  writeFileSync(join(archive, '其他.md'), '# 其他记录\n这里只有另一种内容。\n', 'utf8')
  const base = ['--home', home, '--python', PYTHON]
  const added = run([...base, 'add-archive', '空测试端', archive], env)
  assert.equal(added.status, 0, added.stderr)
  const refreshed = run([...base, 'refresh'], env)
  assert.equal(refreshed.status, 0, refreshed.stderr)
  const result = run([...base, 'search', '查无此词甲乙', '--json'], env)
  assert.equal(result.status, 1, result.stderr)
  const value = JSON.parse(result.stdout)
  assert.equal(value.status, 'no_matches')
  assert.deepEqual(value.candidates, [])
  const lines = errorLines(result)
  const error = lines.find(line => line.level === 'error')
  assert.ok(error)
  checkErrorLog(error, /没有找到匹配的会话/)
  const text = run([...base, 'search', '查无此词甲乙', '--text'], env)
  assert.equal(text.status, 1, text.stderr)
  assert.equal(text.stdout, '没有找到「查无此词甲乙」。\n')
  assert.equal(text.stderr, '')
  assert.doesNotMatch(text.stderr, /\{"schema":"asm\.log\.v1"/)
})
