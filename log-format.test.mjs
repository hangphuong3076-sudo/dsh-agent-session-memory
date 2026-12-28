import test from 'node:test'
import assert from 'node:assert/strict'
import { LOG_SCHEMA, formatLog, logRecord, parseLog, logWriter } from './log-format.js'

const AT = () => Date.parse('2026-12-24T07:30:00.000Z')

test('log records are stable JSONL with the shared schema, ISO time and escaped newlines', () => {
  const line = formatLog({ level:'warn', source:'dsh', event:'worker-exit', message:'line1\nline2\r\n', op:'search', error:new Error('坏了') }, { now:AT })
  assert.equal(line.endsWith('\n'), true)
  assert.equal(line.trim().split('\n').length, 1)
  const record = parseLog(line)
  assert.deepEqual(Object.keys(record), ['schema', 'ts', 'level', 'source', 'event', 'message', 'error', 'op'])
  assert.equal(record.schema, LOG_SCHEMA)
  assert.equal(record.ts, '2026-12-24T07:30:00.000Z')
  assert.equal(record.message, 'line1\nline2\r\n')
  assert.equal(record.error, '坏了')
  assert.equal(record.op, 'search')
})

test('unknown levels fall back to info, bad input is rejected by parseLog and a writer emits one line per call', () => {
  assert.equal(logRecord({ level:'loud', message:'x' }, { now:AT }).level, 'info')
  assert.equal(parseLog('not json'), null)
  assert.equal(parseLog('{"schema":"other"}'), null)
  const lines = []
  const write = logWriter(message => lines.push(message), { source:'headless', event:'test' })
  write({ level:'error', message:'一\n二', code:7 })
  write('plain text')
  assert.equal(lines.length, 2)
  assert.equal(parseLog(lines[0]).source, 'headless')
  assert.equal(parseLog(lines[0]).message, '一\n二')
  assert.equal(parseLog(lines[0]).code, 7)
  assert.equal(parseLog(lines[1]).message, 'plain text')
})
