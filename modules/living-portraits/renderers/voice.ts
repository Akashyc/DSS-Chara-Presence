import { SpeechClock, closed } from './performance.ts'

// 双模型共用已明确选择的一个本地音轨，不采集麦克风。
export class Voice {
  private source?: AudioBufferSourceNode
  private clock?: SpeechClock
  private generation = 0
  private sequence = 0
  private startedAt = 0
  private offset = 0

  private constructor(private context: AudioContext, private buffer: AudioBuffer) {}

  static async load(file: File) {
    if (file.size < 44 || file.size > 100 * 1024 * 1024) throw new Error('请选择 100 MB 内的 PCM16 WAV。')
    const bytes = await file.arrayBuffer()
    const header = new DataView(bytes)
    if (header.getUint32(0) !== 0x52494646 || header.getUint32(8) !== 0x57415645 ||
        header.getUint32(12) !== 0x666d7420 || header.getUint16(20, true) !== 1 ||
        ![1, 2].includes(header.getUint16(22, true)) || header.getUint16(34, true) !== 16) {
      throw new Error('请选择单声道或双声道的 PCM16 WAV。')
    }
    const hz = header.getUint32(24, true)
    if (hz < 8000 || hz > 96000) throw new Error('采样率超出试镜范围。')
    const context = new AudioContext({sampleRate: hz})
    try {
      const audio = await context.decodeAudioData(bytes)
      return new Voice(context, audio)
    } catch {
      await context.close()
      throw new Error('音频解码失败，请检查 WAV 是否完整。')
    }
  }

  get duration() { return Math.ceil(this.buffer.duration * 1000) }

  start(ms: number, finish: () => void) {
    this.stop()
    const source = this.context.createBufferSource()
    this.source = source
    source.buffer = this.buffer
    source.connect(this.context.destination)
    this.clock = new SpeechClock('audition', ++this.generation)
    this.offset = ms / 1000
    this.startedAt = this.context.currentTime
    source.onended = () => { if (source === this.source) finish() }
    void this.context.resume().catch(() => { if (source === this.source) finish() })
    source.start(0, this.offset)
  }

  read() {
    if (!this.clock || !this.source) return {ms: 0, mouth: closed}
    const hz = this.buffer.sampleRate
    const now = this.context.getOutputTimestamp().contextTime ?? this.context.currentTime
    const elapsed = Math.max(0, now - this.startedAt)
    const samples = Math.min(this.buffer.length, Math.round((elapsed + this.offset) * hz))
    const start = Math.max(0, samples - Math.round(0.025 * hz))
    let power = 0
    for (let ch = 0; ch < this.buffer.numberOfChannels; ch++) {
      const channel = this.buffer.getChannelData(ch)
      for (let i = start; i < samples; i++) power += channel[i] ** 2
    }
    const rms = Math.sqrt(power / Math.max(1, samples - start) / this.buffer.numberOfChannels)
    this.clock.accept({session: 'audition', generation: this.generation, sequence: ++this.sequence,
      samples, hz, state: 'playing', rms})
    return this.clock.frame
  }

  stop() {
    if (!this.source) return
    this.source.onended = null
    this.source.stop()
    this.source.disconnect()
    this.source = undefined
    this.clock?.accept({session: 'audition', generation: this.generation, sequence: ++this.sequence,
      samples: 0, hz: this.buffer.sampleRate, state: 'stopped'})
    this.clock = undefined
  }

  dispose() { this.stop(); void this.context.close() }
}
