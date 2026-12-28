import assert from 'node:assert/strict'
import {test} from 'node:test'
import {startNightly} from './night-schedule.js'

test('host timer crosses 23:00 and midnight without a renderer, and stops on unload',async()=>{
  let now=Date.parse('2026-11-19T22:59:00+08:00')
  let count=0
  const timer=startNightly(async()=>{count++;return {partial:false}},23,()=>now)
  await Promise.resolve()
  assert.equal(count,1)
  await timer.tick()
  assert.equal(count,1)
  now+=60_000;await timer.tick();assert.equal(count,2)
  now+=3600_000;await timer.tick();assert.equal(count,2)
  timer.stop()
  now+=86400_000;await timer.tick();assert.equal(count,2)
})

test('partial scan retries in the same period',async()=>{
  let now=Date.parse('2026-11-19T23:00:00+08:00'),count=0
  const timer=startNightly(async()=>({partial:++count===1}),23,()=>now)
  await Promise.resolve();now+=60_000;await timer.tick();assert.equal(count,1)
  now+=15*60_000;await timer.tick();assert.equal(count,2)
  timer.stop()
})

