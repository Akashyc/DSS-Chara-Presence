export type Audition = {
  speakMs: number
  interruptMs: number
  waveMs: number
  restMs: number
  durationMs: number
}
export const vowels = ['aa', 'ih', 'ou', 'ee', 'oh'] as const
export type Vowel = typeof vowels[number]
export type Mouth = { vowel: Vowel, strength: number }
export type ClockEvent = {
  // Issued by the playback owner. One generation is scoped to one session.
  session: string, generation: number, sequence: number
  samples: number, hz: number, state: 'playing' | 'paused' | 'stopped' | 'finished'
  vowel?: Vowel, strength?: number, rms?: number
}

const clamp = (x: number) => Math.max(0, Math.min(1, x))
export const closed: Mouth = { vowel: 'aa', strength: 0 }

export class SpeechClock {
  private sequence = -1
  private stopped = false
  private samples = 0
  private hz = 0
  private mouth = closed
  private readonly session: string
  private readonly generation: number

  constructor(session: string, generation: number) {
    this.session = session
    this.generation = generation
  }

  get frame() {
    return { ms: this.hz ? 1000 * this.samples / this.hz : 0, mouth: this.mouth, ended: this.stopped }
  }

  accept(event: ClockEvent) {
    if (this.stopped || !this.session || event.session !== this.session || event.generation !== this.generation
      || !Number.isSafeInteger(event.sequence) || event.sequence <= this.sequence) return false
    if (event.state === 'stopped' || event.state === 'finished') {
      this.stopped = true
      this.mouth = closed
      return true
    }
    if (!['playing', 'paused'].includes(event.state) || !Number.isSafeInteger(event.hz)
      || event.hz <= 0 || (this.hz && this.hz !== event.hz)
      || !Number.isSafeInteger(event.samples) || event.samples < this.samples) return false
    this.sequence = event.sequence
    this.hz = event.hz
    this.samples = event.samples
    const hasCue = event.vowel && vowels.includes(event.vowel)
    const strength = hasCue ? event.strength ?? 1 : ((event.rms ?? 0) - 0.015) * 5
    this.mouth = event.state === 'playing' && Number.isFinite(strength)
      ? { vowel: hasCue ? event.vowel! : 'aa', strength: clamp(strength) }
      : closed
    return true
  }
}

function smooth(n: number) {
  const t = clamp(n)
  return t * t * (3 - 2 * t)
}

export function poseAt(ms: number, a: Audition, tempo = 1) {
  const t = Math.max(0, Math.min(a.durationMs, ms))
  const speaking = t >= a.speakMs && t < a.interruptMs
  const follow = smooth((t - 140) / 650) * smooth((a.restMs - t) / 820)
  const glance = smooth(t / 480) * smooth((a.restMs + 260 - t) / 900)
  const wave = smooth((t - a.waveMs) / 570) * smooth((a.restMs - t) / 680)
  const blink = Math.max(0, 1 - Math.abs((t - 710) / 86), 1 - Math.abs((t - a.interruptMs - 210) / 96))
  const phase = blink > 0.5 ? '眨眼' : t < 710 ? '注视' : t < a.speakMs ? '转头' : speaking ? '口型' : t < a.waveMs ? '打断' : t < a.restMs ? '招呼' : '复位'
  return { phase, follow, glance, wave, blink, wrist: wave * Math.sin((t-a.waveMs) * 0.012 * tempo) }
}

// A quaternion and its negative represent the same rotation. Ignore seeks and long frame gaps.
export function springWarning(dot: number, deltaSeconds: number) {
  if (!Number.isFinite(dot)) return '旋转数值异常'
  if (deltaSeconds > 0 && deltaSeconds <= 0.05 && Math.abs(dot) < Math.SQRT1_2) return '单帧转角超过 90°'
}

// Test movements only. A silent audition is never presented as measured speech.
export function auditionMouth(ms: number, a: Audition): Mouth {
  if (ms < a.speakMs || ms >= a.interruptMs) return closed
  const syllable = (ms - a.speakMs) / 260
  return { vowel: vowels[Math.floor(syllable) % vowels.length], strength: 0.82 * Math.sin(Math.PI * (syllable % 1)) }
}
