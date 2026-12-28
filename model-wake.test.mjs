import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { startModelWake } from './model-wake.js'

test('a model installed after a failed vector run is detected and builds once', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'asm model wake '))
  try {
    let synced = 0, fail = '未部署本地模型', paused = false
    const host = { status: () => ({ lastResult: { minilm: fail ? { error: fail } : { indexed: 1, encoded: 1 } } }),
      async sync(kind) { synced++; assert.equal(kind, 'startup'); fail = '' } }
    const wake = startModelWake(host, { folder, enabled: () => !paused })
    await wake.tick()                    // no model file yet: nothing starts
    assert.equal(synced, 0)
    writeFileSync(join(folder, 'model_quantized.onnx'), 'weights')
    writeFileSync(join(folder, 'tokenizer.json'), 'tokenizer')
    writeFileSync(join(folder, 'install-state.json'), '{"state":"installing"}')
    await wake.tick()
    assert.equal(synced, 0, 'do not rescan during pip installation')
    writeFileSync(join(folder, 'install-state.json'), '{"state":"failed"}')
    await wake.tick()
    assert.equal(synced, 0, 'do not rescan after a failed install')
    writeFileSync(join(folder, 'install-state.json'), '{"state":"done"}')
    await wake.tick()
    assert.equal(synced, 1)
    await wake.tick()                    // same signature and success: never builds again
    assert.equal(synced, 1)
    wake.stop()
  } finally { rmSync(folder, { recursive: true, force: true }) }
})

test('a signature change reloads a live request worker even when there is no failed run to retry', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'asm model wake '))
  try {
    let reloads = 0, synced = 0
    const host = { status: () => ({ lastResult: { minilm: { indexed: 1, encoded: 1 } } }),
      reloadModel() { reloads++ }, async sync() { synced++ } }
    const wake = startModelWake(host, { folder })
    writeFileSync(join(folder, 'model_quantized.onnx'), 'weights')
    writeFileSync(join(folder, 'tokenizer.json'), 'tokenizer')
    await wake.tick()
    assert.equal(reloads, 1)
    assert.equal(synced, 0, 'a successful window does not run an extra scan')
    await wake.tick()
    assert.equal(reloads, 1, 'the same signature reloads only once')
    writeFileSync(join(folder, 'install-state.json'), '{"state":"done"}')
    await wake.tick()
    assert.equal(reloads, 2, 'a completed install marker changes the signature')
    wake.stop()
  } finally { rmSync(folder, { recursive: true, force: true }) }
})

test('a changed model signature after failure retries; a disabled user preference never starts', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'asm model wake '))
  try {
    let synced = 0, fail = '模型文件校验失败', paused = true
    const host = { status: () => ({ lastResult: { minilm: { error: fail } } }),
      async sync() { synced++; fail = '' } }
    const wake = startModelWake(host, { folder, enabled: () => !paused })
    writeFileSync(join(folder, 'model_quantized.onnx'), 'one')
    writeFileSync(join(folder, 'tokenizer.json'), 'tok')
    await wake.tick()
    assert.equal(synced, 0)
    paused = false
    await wake.tick()
    assert.equal(synced, 1)
    // A repaired download has a different size/mtime and is picked up again.
    fail = '模型文件校验失败'
    writeFileSync(join(folder, 'model_quantized.onnx'), 'two repaired bytes')
    await wake.tick()
    assert.equal(synced, 2)
    wake.stop()
  } finally { rmSync(folder, { recursive: true, force: true }) }
})
