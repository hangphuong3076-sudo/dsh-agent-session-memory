import { homedir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

export const root = fileURLToPath(new URL('../', import.meta.url))

// Deny by construction: the host process holds BRAIN_AUTH_TOKEN and SCIX tokens, and SciX can add more KEEP variables.
const PASSABLE = /^(?:PATH|PATHEXT|SYSTEMROOT|WINDIR|SYSTEMDRIVE|COMSPEC|TEMP|TMP|TMPDIR|HOME|USERPROFILE|HOMEDRIVE|HOMEPATH|LOCALAPPDATA|APPDATA|PROGRAMDATA|PROGRAMFILES|PROGRAMFILES\(X86\)|LANG|LC_ALL|NUMBER_OF_PROCESSORS|OS|PROCESSOR_ARCHITECTURE|PYTHONNOUSERSITE|PYTHONDONTWRITEBYTECODE|PYTHONUTF8|PYTHONIOENCODING|PIP_REQUIRE_VIRTUALENV)$/i

// A separate store from DSH: under SciX's own plugin home when it provides one, otherwise under LOCALAPPDATA.
export function storagePaths(env = process.env) {
  const explicit = typeof env.AGENT_MEMORY_BOHRIUM_DIR === 'string' ? env.AGENT_MEMORY_BOHRIUM_DIR.trim() : ''
  const base = explicit ? path.resolve(explicit)
    : env.DSH_HOME ? path.join(path.resolve(env.DSH_HOME), 'agent-session-memory-bohrium')
    : path.join(env.LOCALAPPDATA || env.USERPROFILE || homedir(), 'BohriumAgentSessionMemory')
  return { root:base, store:path.join(base, 'store'), models:path.join(base, 'models'), home:path.join(base, 'host-home') }
}

// Only ordinary OS variables and the interpreter settings the host manages are copied. Nothing is read from process.env here.
export function childEnvironment(runtimeEnv = {}, env = process.env, signal) {
  signal?.throwIfAborted?.()
  const dirs = storagePaths(env), safe = {}
  for (const layer of [env, runtimeEnv]) {
    for (const [name, value] of Object.entries(layer || {})) {
      if (PASSABLE.test(name) && typeof value === 'string') safe[name] = value
    }
  }
  return {
    ...safe,
    DSH_HOME: dirs.home,
    AGENT_MEMORY_DIR: dirs.store,
    AGENT_MEMORY_MODEL_DIR: dirs.models,
    AGENT_MEMORY_HOST: 'bohrium',
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONNOUSERSITE: '1',
    PYTHONDONTWRITEBYTECODE: '1',
  }
}

export function installerEnvironment(toolEnv = {}, env = process.env) {
  return { ...toolEnv, ...Object.fromEntries(Object.entries(env)
    .filter(([name]) => /^(?:HTTP|HTTPS|ALL|NO)_PROXY$/i.test(name))) }
}

// host-core calls this for each start of the shared Python worker. The bundled interpreter needs no packages installed by us.
export async function resolvePython(ctx, config = {}, signal) {
  const explicit = typeof config.python === 'string' ? config.python.trim() : ''
  if (explicit) return { command:explicit, args:['-s', '-B'], env:childEnvironment({}, process.env, signal) }
  const service = ctx?.get?.('brainPython')
  if (typeof service?.resolve !== 'function') throw new Error('玻尔托管 Python 尚未就绪，请稍后重试。')
  const runtime = await service.resolve({ signal })
  signal?.throwIfAborted?.()
  if (!runtime?.python) throw new Error('玻尔托管 Python 没有返回解释器。')
  return { command:runtime.python, args:['-s', '-B'], env:childEnvironment(runtime.env, process.env, signal) }
}
