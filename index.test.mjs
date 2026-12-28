import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { test } from 'node:test'

registerHooks({ resolve:(name, context, next) => name === '@deepseek-ai/dsh-tools'
  ? { url:'data:text/javascript,export const defineTool = options => options', shortCircuit:true }
  : next(name, context) })

const { apply } = await import('./index.js')

function selectedPython(config, env) {
  const previous = Object.fromEntries(['AGENT_MEMORY_PYTHON', 'DSH_PRIMARY_RUNTIME'].map(key => [key, process.env[key]]))
  try {
    for (const key of Object.keys(previous)) {
      if (env[key] === undefined) delete process.env[key]
      else process.env[key] = env[key]
    }
    let options
    apply({ effect(){}, inject(){} }, config, value => (options=value, {}))
    return options.python
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
  }
}

test('Python selection prefers the environment, config, DSH runtime, then the default name', t => {
  const runtime = mkdtempSync(join(tmpdir(), 'asm runtime path '))
  t.after(() => rmSync(runtime, { recursive:true, force:true }))
  const interpreter = join(runtime, 'dependencies', 'python',
    ...(process.platform === 'win32' ? ['python.exe'] : ['bin', 'python3']))
  mkdirSync(dirname(interpreter), { recursive:true })
  writeFileSync(interpreter, '')

  assert.equal(selectedPython({ python:'config-python' }, {
    AGENT_MEMORY_PYTHON:'explicit-python', DSH_PRIMARY_RUNTIME:runtime,
  }), 'explicit-python')
  assert.equal(selectedPython({ python:'config-python' }, { DSH_PRIMARY_RUNTIME:runtime }), 'config-python')
  assert.equal(selectedPython({}, { DSH_PRIMARY_RUNTIME:runtime }), interpreter)
  assert.equal(selectedPython({}, { DSH_PRIMARY_RUNTIME:join(runtime, 'missing') }), process.platform === 'win32' ? 'python' : 'python3')
})

test('the tools register without a web connection, and the panel follows when there is one', async () => {
  const { inject } = await import('./index.js')
  assert.deepEqual(inject, [])
  const run = services => {
    const tools = [], routes = []
    const ctx = { effect(start) { if (!String(start).includes('host.start')) start() },
      inject(names, use) { if (names.every(name => services.includes(name))) use(ctx) },
      connection:{ fetch:{ register:route => routes.push(route.path) } }, tools:{ register:tool => tools.push(tool.name) } }
    apply(ctx, {}, () => ({}))
    return { tools:tools.length, routes }
  }
  assert.deepEqual(run(['tools']), { tools:7, routes:[] })
  assert.deepEqual(run(['tools', 'connection']), { tools:7, routes:['/api/session-memory.overview'] })
})
