// One JSON object per line, UTF-8, LF-terminated. Pure Node: usable by hosts and by headless mode.
export const LOG_SCHEMA = 'asm.log.v1'
export const LOG_LEVELS = ['debug', 'info', 'warn', 'error']

const text = value => value === undefined || value === null ? '' : String(value)
const safeDetails = details => {
  const output = {}
  for (const key of Object.keys(details ?? {}).sort()) {
    const value = details[key]
    if (value === undefined || value === null || ['schema', 'ts', 'level', 'source', 'event', 'message'].includes(key)) continue
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') output[key] = value
    else if (value instanceof Error) output[key] = value.message
    else output[key] = String(value)
  }
  return output
}

export function logRecord(fields = {}, { now = Date.now } = {}) {
  const value = fields && typeof fields === 'object' ? fields : { message: fields }
  return {
    schema: LOG_SCHEMA,
    ts: new Date(now()).toISOString(),
    level: LOG_LEVELS.includes(value.level) ? value.level : 'info',
    source: text(value.source || 'core'),
    event: text(value.event || 'message'),
    message: text(value.message),
    ...safeDetails(value),
  }
}

// JSON.stringify escapes CR/LF and other separators, so a record never breaks the one-object-per-line contract.
export function formatLog(fields = {}, options) {
  return JSON.stringify(logRecord(fields, options)) + '\n'
}

export function parseLog(line) {
  try {
    const value = JSON.parse(String(line).trim())
    return value && typeof value === 'object' && value.schema === LOG_SCHEMA ? value : null
  } catch {
    return null
  }
}

// A sink that always writes complete UTF-8 lines. Host loggers can receive the same line through their own logger.
export function logWriter(write, base = {}) {
  if (typeof write !== 'function') throw new TypeError('logWriter needs a write function')
  return fields => write(formatLog({ ...base, ...(fields && typeof fields === 'object' ? fields : { message: fields }) }))
}
