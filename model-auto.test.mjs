import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { autoModelEnabled, shouldAutoModel, startModelAuto } from './model-auto.js'

function findPython() {
  const candidates = [process.env.ASM_TEST_PYTHON, process.platform === 'win32' ? 'python' : 'python3',
    process.platform === 'win32' ? 'python3' : 'python'].filter(Boolean)
  for (const candidate of candidates) {
    if (spawnSync(candidate, ['-B', '-X', 'utf8', '-c', 'import sys'], { windowsHide:true, encoding:'utf8' }).status === 0)
      return candidate
  }
  return ''
}
const PYTHON = findPython()
const fake = [
  'import json, os, subprocess, sys, time',
  'from pathlib import Path',
  'args = sys.argv[1:]',
  'folder = Path(args[args.index("--folder") + 1])',
  'folder.mkdir(parents=True, exist_ok=True)',
  'mode = os.environ.get("FAKE_MODEL_MODE", "success")',
  'if os.environ.get("AGENT_MEMORY_INSTALLER_LOCK_HELD") != "1":',
  '    print("missing AGENT_MEMORY_INSTALLER_LOCK_HELD", file=sys.stderr)',
  '    sys.exit(3)',
  'def state(name, message):',
  '    (folder / "install-state.json").write_text(json.dumps({"schema": "asm.model-install.v1", "state": name, "message": message, "updatedAt": int(time.time() * 1000)}), encoding="utf-8")',
  'if mode == "fail":',
  '    state("failed", "下载失败测试")',
  '    print("fake installer failed", file=sys.stderr)',
  '    sys.exit(2)',
  'if mode == "tree":',
  '    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])',
  '    (folder / "fake-pids.json").write_text(json.dumps({"parent": os.getpid(), "child": child.pid}), encoding="utf-8")',
  '    state("installing", "fake tree")',
  '    time.sleep(60)',
  '    sys.exit(0)',
  'state("downloading", "fake downloading")',
  'time.sleep(0.05)',
  '(folder / "model_quantized.onnx").write_bytes(b"fake")',
  '(folder / "tokenizer.json").write_bytes(b"fake")',
  'state("done", "fake done")',
  'print("fake installer done")',
].join('\n')

function lab(t) {
  const root = mkdtempSync(join(tmpdir(), 'asm model auto '))
  t.after(() => rmSync(root, { recursive:true, force:true }))
  const installer = join(root, 'fake-installer.py')
  writeFileSync(installer, fake + '\n', 'utf8')
  return { root, installer, folder:join(root, 'models'), runtime:join(root, 'runtime') }
}

const until = async (check, ms = 6000) => {
  const end = Date.now() + ms
  while (Date.now() < end) { if (await check()) return; await new Promise(resolve => setTimeout(resolve, 30)) }
  throw new Error('等待超时')
}
const pidAlive = pid => { try { process.kill(pid, 0); return true } catch { return false } }
const state = folder => JSON.parse(readFileSync(join(folder, 'install-state.json'), 'utf8'))

test('AGENT_MEMORY_AUTO_MODEL defaults on and accepts explicit off values', () => {
  for (const value of ['', '1', 'true', 'yes', 'on', 'auto']) assert.equal(autoModelEnabled({ AGENT_MEMORY_AUTO_MODEL:value }), true)
  for (const value of ['0', 'false', 'FALSE', 'off', 'no', 'disabled']) assert.equal(autoModelEnabled({ AGENT_MEMORY_AUTO_MODEL:value }), false)
})

test('shouldAutoModel requires a missing model, auto mode and no explicit opt-out', () => {
  const missing = { model:{ ready:false }, model_mode:'auto' }
  assert.equal(shouldAutoModel(missing, {}), true)
  assert.equal(shouldAutoModel({ model:{ ready:false } }, {}), true)
  assert.equal(shouldAutoModel(missing, { AGENT_MEMORY_AUTO_MODEL:'0' }), false)
  assert.equal(shouldAutoModel({ ...missing, model_mode:'keyword' }, {}), false)
  assert.equal(shouldAutoModel({ ...missing, model:{ ready:true } }, {}), false)
  assert.equal(shouldAutoModel({ model:{ ready:false }, model_mode:'keyword' }, { AGENT_MEMORY_AUTO_MODEL:'0' }), false)
  for (const state of ['starting', 'downloading', 'installing', 'verifying'])
    assert.equal(shouldAutoModel({ ...missing, model:{ ready:false, install:{ state } } }, {}), false, `an active manual/other install (${state}) must not start a second one`)
  assert.equal(shouldAutoModel({ ...missing, model:{ ready:false, install:{ state:'failed' } } }, {}), true)
  assert.equal(shouldAutoModel(undefined, {}), false)
})

test('a first load runs the installer once, records progress and triggers vector catch-up', { skip:!PYTHON && '没有可用的 Python' }, async t => {
  const { installer, folder, runtime, root } = lab(t)
  let ready = 0
  const log = []
  const auto = startModelAuto({ python:PYTHON, installer, folder, runtime, log:message => log.push(message),
    onReady:() => { ready++; return Promise.resolve() } })
  assert.equal(auto.started, true)
  assert.equal(await auto.done, true)
  await until(() => ready === 1)
  assert.equal(state(folder).state, 'done')
  assert.equal(state(folder).message, 'fake done')
  assert.deepEqual(log, ['本地模型与 CPU 推理依赖已就绪，开始补建语义索引。'])
  assert.equal(existsSync(join(root, 'models', '.auto-install.lock')), false)
})

test('a failed installer leaves a readable failure, no onReady and no lock', { skip:!PYTHON && '没有可用的 Python' }, async t => {
  const { installer, folder, runtime } = lab(t)
  let ready = 0
  const log = []
  const auto = startModelAuto({ python:PYTHON, installer, folder, runtime, env:{ ...process.env, FAKE_MODEL_MODE:'fail' },
    log:message => log.push(message), onReady:() => { ready++ } })
  assert.equal(await auto.done, false)
  await until(() => log.length === 1)
  assert.equal(state(folder).state, 'failed')
  assert.equal(state(folder).message, '下载失败测试')
  assert.equal(ready, 0)
  assert.match(log[0], /模型下载或安装失败：下载失败测试/)
  assert.equal(existsSync(join(folder, '.auto-install.lock')), false)
})

test('stop kills the installer and its child and releases the lock', { skip:!PYTHON && '没有可用的 Python' }, async t => {
  const { installer, folder, runtime } = lab(t)
  const auto = startModelAuto({ python:PYTHON, installer, folder, runtime, env:{ ...process.env, FAKE_MODEL_MODE:'tree' } })
  await until(() => existsSync(join(folder, 'fake-pids.json')))
  const pids = JSON.parse(readFileSync(join(folder, 'fake-pids.json'), 'utf8'))
  assert.equal(pidAlive(pids.parent), true)
  assert.equal(pidAlive(pids.child), true)
  assert.equal(await auto.stop(), false)
  await until(() => !pidAlive(pids.parent) && !pidAlive(pids.child))
  assert.equal(existsSync(join(folder, '.auto-install.lock')), false)
  assert.equal(state(folder).state, 'failed')
  assert.match(state(folder).message, /模型安装已中断/)
  assert.equal(await auto.stop(), false, 'stop is idempotent')
})

test('stop keeps the install lock until close even after exit and the shutdown deadline', async t => {
  const { folder, runtime } = lab(t)
  // The installer has exited but another process still owns its output pipe.
  const child = Object.assign(new EventEmitter(), { exitCode:1, signalCode:null })
  const options = { folder, runtime, spawnChild:() => child, graceMs:15 }
  const auto = startModelAuto(options)
  const lock = join(folder, '.auto-install.lock')
  assert.equal(await auto.stop(), false)
  assert.equal(existsSync(lock), true)
  assert.equal(state(folder).state, 'starting')
  assert.equal(startModelAuto(options).started, false)
  assert.equal(await auto.stop(), false)
  child.emit('close', 1, null)
  assert.equal(await auto.done, false)
  assert.equal(existsSync(lock), false)
  assert.equal(state(folder).state, 'failed')
})

test('stopping a completed installer cannot release a newer installation lock', async t => {
  const { folder, runtime } = lab(t)
  const child = new EventEmitter()
  const auto = startModelAuto({ folder, runtime, spawnChild:() => child })
  child.emit('close', 1, null)
  assert.equal(await auto.done, false)
  const nextChild = new EventEmitter()
  const next = startModelAuto({ folder, runtime, spawnChild:() => nextChild })
  assert.equal(next.started, true)
  assert.equal(await auto.stop(), false)
  assert.equal(existsSync(join(folder, '.auto-install.lock')), true)
  nextChild.emit('close', 1, null)
  assert.equal(await next.done, false)
})

test('a live lock blocks a second window; a dead-pid lock is recovered', { skip:!PYTHON && '没有可用的 Python' }, async t => {
  const { installer, folder, runtime } = lab(t)
  mkdirSync(folder, { recursive:true })
  writeFileSync(join(folder, '.auto-install.lock'), JSON.stringify({ pid:process.pid, at:Date.now() }))
  const busy = startModelAuto({ python:PYTHON, installer, folder, runtime })
  assert.equal(busy.started, false)
  assert.equal(await busy.stop(), false)
  writeFileSync(join(folder, '.auto-install.lock'), JSON.stringify({ pid:99999999, at:Date.now() - 1000 }))
  let ready = 0
  const auto = startModelAuto({ python:PYTHON, installer, folder, runtime, onReady:() => { ready++ } })
  assert.equal(auto.started, true)
  assert.equal(await auto.done, true)
  await until(() => ready === 1)
  assert.equal(state(folder).state, 'done')
  assert.equal(existsSync(join(folder, '.auto-install.lock')), false)
})

test('a lock with dead parent pid but live childPid still blocks a second installer', { skip:!PYTHON && '没有可用的 Python' }, async t => {
  const { installer, folder, runtime } = lab(t)
  mkdirSync(folder, { recursive:true })
  writeFileSync(join(folder, '.auto-install.lock'), JSON.stringify({ pid:99999999, childPid:process.pid, at:Date.now() }))
  const busy = startModelAuto({ python:PYTHON, installer, folder, runtime })
  assert.equal(busy.started, false)
  assert.equal(await busy.stop(), false)
})
