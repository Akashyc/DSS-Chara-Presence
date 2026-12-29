import test from 'node:test'
import assert from 'node:assert/strict'
import { SpeechClock, poseAt, springWarning, auditionMouth } from '../renderers/performance.ts'

const tick = { session: 'private', generation: 7, samples: 12000, hz: 24000, sequence: 1, state: 'playing' }

test('Only playback in the current generation moves the mouth', () => {
  const clock = new SpeechClock('private', 7)
  assert.equal(clock.accept({...tick, session:'other'}), false)
  assert.equal(clock.accept({...tick, generation:6}), false)
  assert.equal(clock.accept({...tick, vowel:'ee', strength:.6, rms:.1}), true)
  assert.deepEqual(clock.frame,{ms:500,mouth:{vowel:'ee',strength:.6},ended:false})
  assert.equal(clock.accept({...tick, sequence:2, state:'paused'}), true)
  assert.equal(clock.frame.mouth.strength,0)
  assert.equal(clock.accept({...tick, sequence:1, rms:.2}),false)
  assert.equal(clock.accept({...tick, sequence:3, rms:.2, samples:24000}),true)
  assert.ok(clock.frame.mouth.strength > .8)
  assert.equal(clock.accept({...tick, sequence:4, state:'stopped'}),true)
  assert.equal(clock.accept({...tick, sequence:5, samples:36000, rms:.2}),false)
  assert.equal(clock.frame.mouth.strength,0)
  assert.equal(clock.frame.ended,true)
})

test('No inferred lip sync without measurements or rebound after interruption', () => {
  const clock = new SpeechClock('private',7)
  assert.ok(clock.accept(tick))
  assert.equal(clock.frame.mouth.strength,0)
  const plan = {speakMs:1000,interruptMs:2620,waveMs:3540,restMs:6000,durationMs:7000}
  assert.ok(auditionMouth(2619,plan).strength > 0)
  assert.equal(auditionMouth(2620,plan).strength,0)
  assert.equal(poseAt(2620,plan).phase,'打断')
  assert.equal(poseAt(4400,plan).phase,'招呼')
  assert.equal(poseAt(7000,plan).wave,0)
})

test('Spring review flags sudden rotations, ignoring opposite signs, seeks and dropped frames', () => {
  assert.equal(springWarning(-1, 0.016), undefined)
  assert.equal(springWarning(Math.SQRT1_2, 0.016), undefined)
  assert.equal(springWarning(0, 0), undefined)
  assert.equal(springWarning(0, 0.12), undefined)
  assert.match(springWarning(-0.4, 0.02), /90/)
  assert.match(springWarning(NaN, 0), /数值异常/)
})
