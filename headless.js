#!/usr/bin/env node
// One-shot standalone CLI: built-ins and shared local modules only; no Harness/Bohrium package is imported.
import { existsSync, mkdirSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { bundledPython, createMemoryHost } from './host-core.js'
import { formatLog } from './log-format.js'
import { displayTime, flat } from './tool-render.js'

const BACKEND = fileURLToPath(new URL('./memory.py', import.meta.url))
const SOURCE = 'headless'
const SOURCE_NAMES = Object.freeze({
  dsh:'DSH', codex:'Codex', claude:'Claude', kimi:'Kimi Code', workbuddy:'WorkBuddy',
  zcode:'ZCode', chatlab:'ChatLab', evoscientist:'EvoScientist', bohrium:'玻尔', chatgpt:'ChatGPT',
  pi:'Pi', openclaw:'OpenClaw', minilm:'语义向量',
})
const SHORT_USAGE = `asm · 查找这台电脑上和各种 AI 的旧对话

  asm recent              最近的会话
  asm search 拉曼 校准     找说过的话、文件名或关键词
  asm show <会话>          看全文
  asm refresh             读取新会话（第一次会自动读取最近 30 天）
  asm status              收录了多少

完整说明：asm help
`

const HELP = `会话汇总 · 无头 CLI（不启动 DeepSeek Harness 或玻尔）

用法:
  asm [--home <dir>] [--python <cmd>] [--model-python <cmd>] [--host <name>] [--json|--pretty|--text] <command> [options]

全局选项:
  --home <dir>          独立数据目录；默认 AGENT_MEMORY_HEADLESS_HOME 或 ~/.agent-session-memory-headless
                        （含 store/、models/）
  --python <cmd>        基础 Python；优先级为此项、AGENT_MEMORY_PYTHON、PATH 中可用的 Python、DSH 主运行时、系统默认名
  --model-python <cmd>  可选语义环境 Python；未给时与基础 Python 相同
  --host <name>         传给共享核心的宿主名；默认 headless
  --json                单行紧凑 JSON
  --pretty              两空格缩进的 JSON
  --text                面向人的文字输出；默认：终端用文字，管道用 JSON
  -h, --help            显示本帮助；也可以用 help 命令

命令:
  help
      显示帮助，不读取数据、不启动 Python。
  status
      返回 host.call({op:"status"}) 的结果（索引状态）。
  refresh [--days <N|all>]
      运行 host.sync("manual")，读取已登记目录与已启用来源，建立/更新索引。
  recent [--limit N] [--project <cwd>]
      返回最近更新的会话列表（默认前 20 条），不输入关键词即可快速浏览。
  show <session> [--page N]
      看会话全文，每页 20 条；默认第 1 页。
  search <query> [--sort relevance|newest|oldest] [--limit N] [--project <cwd>] [--keyword]
      调用 pair_search。--project 限定当前项目；--keyword 关闭语义检索；--limit 限制返回候选数。
  call <op> [--args '<json>']
      通用 host.call({op, ...args})；--args 必须是一个 JSON 对象。
  add-archive <name> <folder>
      调用 register_archive，并等这一轮目录读取完成；之后可直接 search。

退出码与输出:
  成功退出 0；search/recent 无结果退出 1；参数错误退出 2；运行失败退出 1。
  文字模式下进度和错误写到 stderr；JSON 模式的错误仍为单行 JSON 日志。
  结束总会 await host.stop()，不启动夜间定时任务。
`

class UsageError extends Error {}

let textMode = false

function logLine(level, event, message) {
  const text = String(message ?? '').replace(/\s+/g, ' ').trim().slice(0, 1000)
  if (textMode) {
    process.stderr.write(`${level === 'error' ? '出错：' : level === 'warn' ? '提示：' : ''}${text}\n`)
    return
  }
  process.stderr.write(formatLog({ level, source:SOURCE, event, message:text }))
}

function expandHome(value) {
  if (value === '~') return homedir()
  if (value.startsWith('~/') || value.startsWith('~\\')) return path.join(homedir(), value.slice(2))
  return value
}

const OPTIONS = new Set(['--home', '--python', '--model-python', '--host', '--sort', '--limit', '--project', '--days', '--args', '--page'])

function outputMode(argv, isTTY = process.stdout.isTTY) {
  let mode, literal = false
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i]
    if (literal) continue
    if (token === '--') { literal = true; continue }
    if (token === '--json') mode = 'json'
    else if (token === '--pretty') mode = 'pretty'
    else if (token === '--text') mode = 'text'
    else if (token.startsWith('-')) {
      const equal = token.indexOf('='), key = equal >= 0 ? token.slice(0, equal) : token
      if (equal < 0 && OPTIONS.has(key)) i++
    }
  }
  return mode || (isTTY ? 'text' : 'pretty')
}

function parse(argv, isTTY = process.stdout.isTTY) {
  if (argv.includes('--help') || argv.includes('-h')) return { help:true }
  const opts = {}, positionals = []
  let literal = false
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i]
    if (literal) { positionals.push(token); continue }
    if (token === '--') { literal = true; continue }
    if (token === '--json') { opts.format = 'json'; continue }
    if (token === '--pretty') { opts.format = 'pretty'; continue }
    if (token === '--text') { opts.format = 'text'; continue }
    if (token === '--keyword') { opts.keyword = true; continue }
    if (token.startsWith('-')) {
      const equal = token.indexOf('=')
      const key = equal >= 0 ? token.slice(0, equal) : token
      if (!OPTIONS.has(key)) throw new UsageError('未知选项，请使用 asm help 查看用法。')
      const value = equal >= 0 ? token.slice(equal + 1) : argv[++i]
      if (value === undefined || value === '') throw new UsageError(`选项 ${key} 缺少值。`)
      opts[key.slice(2)] = value
      continue
    }
    positionals.push(token)
  }
  if (!positionals.length) throw new UsageError('缺少命令；使用 help 查看用法。')
  const command = positionals[0]
  if (command === 'help') return { help:true }
  const allowed = new Set(['status', 'refresh', 'recent', 'show', 'search', 'call', 'add-archive'])
  if (!allowed.has(command)) throw new UsageError('未知命令，请使用 asm help 查看用法。')
  if (opts.keyword && command !== 'search') throw new UsageError('--keyword 仅用于 search。')
  if (opts.sort !== undefined && command !== 'search') throw new UsageError('--sort 仅用于 search。')
  if (opts.project !== undefined && !['search', 'recent'].includes(command))
    throw new UsageError('--project 仅用于 search 或 recent。')
  if (opts.days !== undefined && command !== 'refresh') throw new UsageError('--days 仅用于 refresh。')
  if (opts.limit !== undefined && !['search', 'recent'].includes(command))
    throw new UsageError('--limit 仅用于 search 或 recent。')
  if (opts.args !== undefined && command !== 'call') throw new UsageError('--args 仅用于 call。')
  if (opts.page !== undefined && command !== 'show') throw new UsageError('--page 仅用于 show。')
  const mode = opts.format || outputMode(argv, isTTY)
  const parsed = { command, json:mode === 'json', text:mode === 'text', home:opts.home, python:opts.python,
    modelPython:opts['model-python'], host:opts.host }
  if (command === 'status' || command === 'refresh') {
    if (positionals.length !== 1) throw new UsageError(`${command} 不接受额外参数。`)
    if (command === 'refresh' && opts.days !== undefined) {
      if (/^all$/i.test(opts.days)) parsed.days = 0
      else if (/^(?:0|[1-9]\d*)$/.test(opts.days) && Number(opts.days) <= 3650) parsed.days = Number(opts.days)
      else throw new UsageError('--days 需要 0 到 3650 的整数或 all。')
    }
  } else if (command === 'recent') {
    if (positionals.length !== 1) throw new UsageError('recent 不接受额外参数。')
    let limit = 20
    if (opts.limit !== undefined) {
      if (!/^[1-9]\d*$/.test(opts.limit) || Number(opts.limit) > 1000)
        throw new UsageError('--limit 需要 1 到 1000 的整数。')
      limit = Number(opts.limit)
    }
    parsed.limit = limit
    if (opts.project !== undefined && !opts.project.trim()) throw new UsageError('--project 需要目录路径。')
    parsed.project = opts.project
  } else if (command === 'show') {
    if (positionals.length !== 2 || !positionals[1]) throw new UsageError('show 需要会话 ID：show <session> [--page N]。')
    const page = opts.page === undefined ? 1 : Number(opts.page)
    if (!/^[1-9]\d*$/.test(String(opts.page ?? '1')) || !Number.isSafeInteger(page) || page > 1000000)
      throw new UsageError('--page 需要 1 或更大的整数。')
    Object.assign(parsed, { session:positionals[1], page, offset:(page - 1) * 20 })
  } else if (command === 'search') {
    const query = positionals.slice(1).join(' ').trim()
    if (!query) throw new UsageError('search 需要检索词：search <query>。')
    const sort = opts.sort ?? 'relevance'
    if (!['relevance', 'newest', 'oldest'].includes(sort)) throw new UsageError('--sort 只能是 relevance、newest 或 oldest。')
    let limit
    if (opts.limit !== undefined) {
      if (!/^[1-9]\d*$/.test(opts.limit) || Number(opts.limit) > 1000)
        throw new UsageError('--limit 需要 1 到 1000 的整数。')
      limit = Number(opts.limit)
    }
    if (opts.project !== undefined && !opts.project.trim()) throw new UsageError('--project 需要目录路径。')
    Object.assign(parsed, { query, sort, limit, project:opts.project, keyword:opts.keyword === true })
  } else if (command === 'call') {
    if (positionals.length !== 2 || !positionals[1]) throw new UsageError('call 需要操作名：call <op> [--args \'<json>\']。')
    let args = {}
    if (opts.args !== undefined) {
      try { args = JSON.parse(opts.args) } catch { throw new UsageError('--args 不是有效的 JSON。') }
      if (!args || typeof args !== 'object' || Array.isArray(args)) throw new UsageError('--args 必须是一个 JSON 对象。')
    }
    Object.assign(parsed, { op:positionals[1], args })
  } else if (command === 'add-archive') {
    if (positionals.length !== 3 || !positionals[1].trim() || !positionals[2].trim())
      throw new UsageError('add-archive 需要名称和目录：add-archive <name> <folder>。')
    Object.assign(parsed, { name:positionals[1], folder:positionals[2] })
  }
  return parsed
}

function writeJson(value, compact) {
  process.stdout.write(JSON.stringify(value, null, compact ? 0 : 2) + '\n')
}

function pathPython(env) {
  const names = process.platform === 'win32' ? ['python.exe', 'python3.exe'] : ['python3', 'python']
  for (const folder of String(env.PATH || '').split(path.delimiter).filter(Boolean)) {
    for (const name of names) {
      try {
        const candidate = path.join(folder, name), info = statSync(candidate)
        if (info.isFile() && info.size > 0) return candidate
      } catch {}
    }
  }
  return null
}

export function selectPython(command = {}, env = process.env) {
  const dsh = env.DSH_HOME || path.join(homedir(), '.dsh')
  const runtime = env.DSH_PRIMARY_RUNTIME || path.join(dsh, 'dsh-runtimes', 'dsh-primary-runtime')
  return command.python || env.AGENT_MEMORY_PYTHON || pathPython(env) || bundledPython(runtime) ||
    (process.platform === 'win32' ? 'python' : 'python3')
}

function sessionMeta(item) {
  const project = typeof item.project === 'string' ? item.project : item.project?.path || item.project?.cwd || item.cwd
  return [displayTime(item.updated ?? item.time), flat(item.framework || item.source, 60), flat(project, 200)]
    .filter(Boolean).join(' · ')
}

function statusText(value) {
  const index = value?.index || value || {}
  if (index.state === 'not_built') return '还没有读取过，运行 asm refresh 开始。'
  const documents = Number(index.documents) || 0, days = index.range?.days ?? 30
  const last = displayTime(index.last_success)
  const lines = [`已收录 ${documents} 个会话（${days === 0 ? '全部' : `最近 ${days} 天`}）${last ? ' · 上次读取 '+last : ''}`]
  if (index.range?.older > 0) lines.push(`还有 ${index.range.older} 个更早的会话没有收录：运行 asm refresh --days all`)
  const missing = (items, fallback) => {
    for (const item of items || []) {
      const label = typeof item === 'string' ? item : item.label || item.source || item.framework || '来源'
      const reason = typeof item === 'string' ? fallback : item.note || item.error || fallback
      lines.push(`${flat(label, 100)}：${flat(reason, 200)}`)
    }
  }
  missing(index.failed, '读取失败')
  if (index.pending?.length) lines.push('还有来源没有读取，运行 asm refresh。')
  return lines.join('\n')
}

export function formatText(command, value) {
  if (command.command === 'status' || command.command === 'refresh' || command.command === 'add-archive')
    return statusText(value)
  if (command.command === 'recent') {
    const sessions = value?.sessions || [], lines = [`最近 ${sessions.length} 个会话（共收录 ${Number(value?.index?.documents) || 0} 个）`, '']
    for (const [i, item] of sessions.entries())
      lines.push(`${i + 1}. ${flat(item.title || item.session, 79)}`, `   ${sessionMeta(item)}`,
        `   ${item.session}`, '')
    lines.push('看全文：asm show <会话ID>')
    return lines.join('\n')
  }
  if (command.command === 'search') {
    const candidates = value?.candidates || [], total = Number.isFinite(value?.sessions) ? value.sessions :
      Number.isFinite(value?.total) ? value.total : candidates.length
    const lines = candidates.length ? [`找到 ${total} 个会话：${flat(command.query)}`, ''] :
      [`没有找到「${flat(command.query)}」。`]
    for (const [i, item] of candidates.entries()) {
      const match = item.hit?.quote ? item.hit : item.semantic
      const kind = match?.field === 'title' || match?.role === 'title' ? '标题' :
        match?.role === 'assistant' ? '助手说的' : '你说的'
      lines.push(`${i + 1}. ${flat(item.title || item.session, 79)}`, `   ${sessionMeta(item)}`,
        `   ${item.session}`)
      if (match?.quote) lines.push(`   ${kind}：${flat(match.quote, 119)}`)
      lines.push('')
    }
    if (value?.index?.range?.older > 0)
      lines.push(`还有 ${value.index.range.older} 个更早的会话没有收录：asm refresh --days all`)
    return lines.join('\n').trimEnd()
  }
  if (command.command === 'show') {
    const lines = [`# ${flat(value?.title || command.session, 79)}`,
      [SOURCE_NAMES[value?.framework] || '', flat(value?.cwd, 200)].filter(Boolean).join(' · '), '']
    for (const turn of value?.turns || []) {
      const role = ({ user:'你', assistant:'助手', document:'导出原文', tool:'工具' })[turn.role] || flat(turn.role)
      lines.push(`${role} · ${displayTime(turn.time) || '时间未记录'}`, turn.markdown ?? '', '')
    }
    if (value?.more) lines.push(`下一页：asm show ${command.session} --page ${command.page + 1}`)
    return lines.join('\n').trimEnd()
  }
  return JSON.stringify(value, null, 2)
}

function prepareHome(value) {
  const root = path.resolve(expandHome(value))
  const dirs = { root, store:path.join(root, 'store'), models:path.join(root, 'models') }
  for (const dir of Object.values(dirs)) mkdirSync(dir, { recursive:true })
  return dirs
}

function dshHome() {
  const configured = process.env.DSH_HOME
  return configured && existsSync(path.join(configured, 'sessions')) ? path.resolve(configured) : path.join(homedir(), '.dsh')
}

function childEnvironment(dirs, home) {
  return { ...process.env, AGENT_MEMORY_CLI:'1', AGENT_MEMORY_DIR:dirs.store, AGENT_MEMORY_MODEL_DIR:dirs.models, DSH_HOME:home }
}

async function search(host, command, withProgress) {
  const args = { op:'pair_search', query:command.query, sort:command.sort, echo_query:command.text }
  if (command.project !== undefined) args.scope = { cwd:[path.resolve(expandHome(command.project))] }
  if (command.keyword) args.semantic = false
  if (command.limit !== undefined) args.limit = command.limit
  const state = await host.call({ op:'status' })
  const initial = state?.index?.state === 'not_built'
    ? `首次使用：正在读取最近 ${state.index.range?.days ?? 30} 天的本机会话并建立索引` : ''
  const result = await withProgress(() => host.call(args),initial)
  if (result?.index?.running && !initial) logLine('info', 'progress', '还有新会话没有读完，以上是已读到的结果；运行 asm refresh 可全部读取。')
  // 0.10.3 pair_search has a fixed core limit; cap the presented candidates without hiding the core total.
  if (command.limit !== undefined && Array.isArray(result?.candidates) && result.candidates.length > command.limit)
    return { ...result, candidates:result.candidates.slice(0, command.limit) }
  return result
}

function progressText(progress) {
  const source = SOURCE_NAMES[progress.source] || ''
  const count = progress.total ? ` ${progress.done ?? 0}/${progress.total}` : ''
  if (progress.phase === 'scan')
    return `正在读取${source ? ' '+source : '会话来源'}${count}${progress.unit === 'conversation' ? ' 个会话' : ''}`
  if (progress.phase === 'vectors') return `正在建立语义向量${count}`
  if (progress.phase === 'daily') return `正在整理日报${count}`
  return `正在处理${source ? ' '+source : ''}${count}`
}

async function withProgress(host, task, initial = '') {
  let done = false
  const result = Promise.resolve().then(task)
  let previous = '', last = 0, wake
  const monitor = (async () => {
    if (initial) { logLine('info', 'progress', initial); previous = 'initial'; last = Date.now() }
    while (!done) {
      await new Promise(resolve => {
        const timer = setTimeout(resolve, 1000)
        wake = () => { clearTimeout(timer); resolve() }
      })
      if (done) break
      let progress
      try { progress = host.status()?.progress } catch {}
      if (!progress) continue
      const key = `${progress.phase || ''}:${progress.source || ''}`
      if (key !== previous || Date.now() - last >= 5000) {
        logLine('info', 'progress', progressText(progress))
        previous = key
        last = Date.now()
      }
    }
  })()
  try { return await result } finally { done = true; wake?.(); await monitor }
}

async function run(host, command) {
  if (command.command === 'status') return host.call({ op:'status' })
  if (command.command === 'refresh') {
    if (command.days !== undefined) await host.call({ op:'index_manage', action:'set_index_days', days:command.days })
    const state=await host.call({op:'status'})
    const initial=state?.index?.state==='not_built'
      ? `首次使用：正在读取最近 ${state.index.range?.days ?? 30} 天的本机会话并建立索引` : ''
    return withProgress(host, () => host.sync('manual'),initial)
  }
  if (command.command === 'recent') {
    const state = await host.call({ op:'status' })
    const initial = state?.index?.state === 'not_built'
      ? `首次使用：正在读取最近 ${state.index.range?.days ?? 30} 天的本机会话并建立索引` : ''
    const scope = command.project === undefined ? undefined : { cwd:[path.resolve(expandHome(command.project))] }
    return withProgress(host, () => host.call({ op:'recent', limit:command.limit, ...(scope && { scope }) }), initial)
  }
  if (command.command === 'show')
    return host.call({ op:'transcript', session:command.session, offset:command.offset })
  if (command.command === 'search') return search(host, command, (task,initial) => withProgress(host, task, initial))
  if (command.command === 'call') return withProgress(host, () => host.call({ ...command.args, op:command.op }))
  if (command.command === 'add-archive') {
    const result = await host.call({ op:'register_archive', name:command.name, folder:command.folder })
    // register_archive starts the same job in the background; join it before stopping so one-shot use is complete.
    await withProgress(host, () => host.sync('register', { folders:[result?.folder || command.folder] }))
    return { ...result, indexing:false, indexed:true }
  }
  throw new UsageError(`未知命令：${command.command}`)
}

async function main(argv = process.argv.slice(2), isTTY = process.stdout.isTTY) {
  textMode = outputMode(argv, isTTY) === 'text'
  if (!argv.length && textMode) { process.stdout.write(SHORT_USAGE); return 0 }
  let command
  try { command = parse(argv, isTTY) } catch (error) {
    if (error instanceof UsageError) {
      if (textMode && error.message.startsWith('缺少命令')) { process.stdout.write(SHORT_USAGE); return 0 }
      logLine('error', 'command-failed', error.message); return 2
    }
    throw error
  }
  textMode = command.text
  if (command.help) { process.stdout.write(HELP); return 0 }

  let dirs
  try {
    const configured = command.home || process.env.AGENT_MEMORY_HEADLESS_HOME || path.join(homedir(), '.agent-session-memory-headless')
    dirs = prepareHome(configured)
  } catch { logLine('error', 'command-failed', '无法准备数据目录，请检查 --home 路径及其写入权限。'); return 1 }

  const python = selectPython(command)
  let host
  try {
    host = createMemoryHost({
      host:command.host || 'headless', backend:BACKEND, python, modelPython:command.modelPython,
      env:childEnvironment(dirs, dshHome()), hour:23,
      log:message => logLine('warn', 'host-warning', message), fresh:true, limits:{ kill:300, look:4_000 },
    })
  } catch (error) { logLine('error', 'command-failed', error.message); return 1 }

  let code = 0
  try {
    const value = await run(host, command)
    if (command.text) {
      const display = ['refresh','add-archive'].includes(command.command) ? await host.call({ op:'status' }) : value
      // Use the same masked query as the returned matches, even for an unlabeled password.
      if (command.command === 'search') command.query = value.query
      if (command.command === 'show') command.session = (await host.call({ op:'redact', text:command.session })).text
      process.stdout.write(formatText(command, display) + '\n')
    } else writeJson(value, command.json)
    const noResults = command.command === 'search' && !(Array.isArray(value?.candidates) && value.candidates.length) ||
      command.command === 'recent' && !(Array.isArray(value?.sessions) && value.sessions.length)
    if (noResults) {
      if (!(command.text && command.command === 'search'))
        logLine('error', 'command-failed', `没有找到匹配的会话（status=${value?.status || 'unknown'}）。`)
      code = 1
    }
  } catch (error) {
    logLine('error', 'command-failed', error?.message || String(error))
    code = 1
  } finally {
    try { await host.stop() } catch (error) {
      logLine('error', 'command-failed', `停止本地检索进程失败：${error?.message || error}`)
      if (!code) code = 1
    }
  }
  return code
}

export { main, progressText }
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url))
  main().then(code => { process.exitCode = code }).catch(error => {
    logLine('error', 'command-failed', error?.message || String(error))
    process.exitCode = 1
  })
