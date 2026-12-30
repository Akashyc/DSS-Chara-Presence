// A browser read may split a line or contain several PCM packets.
export async function* speechPackets(response) {
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      const lines = (pending + value).split("\n");
      pending = lines.pop();
      for (const line of lines) {
        const packet = JSON.parse(line);
        if (packet.error) throw new Error(packet.error);
        yield packet;
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (pending) throw new Error("语音流不完整。");
}

export function packetBytes(value) {
  return Uint8Array.from(atob(value), char => char.charCodeAt(0));
}

export function songPeaks(pcm) {
  const peaks = new Uint16Array(Math.ceil(pcm.length / 1024));
  for (let i = 0; i < pcm.length; i++) {
    const bin = Math.floor(i / 1024);
    peaks[bin] = Math.max(peaks[bin], Math.abs(pcm[i]));
  }
  return peaks;
}

export class LiveAudio {
  constructor(job, context, offset, output) {
    this.job = job;
    this.offset = offset;
    this.stopped = false;
    this.context = context;
    this.gain = this.context.createGain();
    this.gain.connect(output);
    this.pcm = new Int16Array(0);
    this.next = 0;
    this.channels = job.mode === "song" ? 2 : 1;
    this.rate = job.mode === "song" ? 48000 : job.sampleRate || 24000;
    this.position = offset / this.rate;
    this.first = 0;
    this.drained = new Promise(resolve => { this.resolve = resolve; });
  }

  get duration() { return this.pcm.length / this.channels / this.rate; }
  get paused() { return this.context.state === "suspended"; }

  get played() {
    if (!this.next) return Math.min(this.position, this.duration);
    this.position = Math.max(this.position, this.duration - Math.max(0, this.next - this.context.currentTime));
    return this.position;
  }

  queue(pcm, started, final = false) {
    if (this.stopped) return;
    if (this.channels === 2) {
      if (pcm.length % 2) throw new Error("歌曲声道不完整。");
      this.pcm = pcm;
      this.peaks = songPeaks(pcm);
    } else {
      const joined = new Int16Array(this.pcm.length + pcm.length);
      joined.set(this.pcm);
      joined.set(pcm, this.pcm.length);
      this.pcm = joined;
    }
    const ctx = this.context;
    // Keep the same warm-up duration for 24 kHz local and 48 kHz online MOSS speech.
    if (!this.next) {
      pcm = this.pcm.subarray(this.offset * this.channels);
      const minimum = Math.round(this.rate * (this.job.model?.startsWith("moss-") ? .32 : .8));
      if (!pcm.length || (!final && this.job.model !== "kitten" && pcm.length < minimum)) return;
    }
    const buffer = ctx.createBuffer(this.channels, pcm.length / this.channels, this.rate);
    for (let c = 0; c < this.channels; c++) {
      const channel = buffer.getChannelData(c);
      for (let i = 0; i < channel.length; i++) channel[i] = pcm[i * this.channels + c] / 32768;
    }
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(this.gain);
    const when = Math.max(ctx.currentTime + .035, this.next);
    if (!this.first) this.first = (performance.now() - started) / 1000 + when - ctx.currentTime;
    source.start(when);
    this.next = when + buffer.duration;
    source.onended = () => {
      if (this.complete && ctx.currentTime + .002 >= this.next) this.resolve();
    };
  }

  finish(started) {
    if (!this.pcm.length) throw new Error("没有收到音频。");
    if (!this.next && this.channels === 1) this.queue(new Int16Array(0), started, true);
    this.complete = true;
    if (this.context.currentTime >= this.next) this.resolve();
  }

  close() {
    this.stopped = true;
    this.resolve();
    this.gain.disconnect();
  }
}

export function canvasSize(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  canvas.width = Math.round(width * devicePixelRatio);
  canvas.height = Math.round(height * devicePixelRatio);
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  return {ctx, width, height};
}

export function draw({canvas, audio, pcm}, fraction = audio.currentTime / audio.duration) {
  const {ctx, width, height} = canvasSize(canvas);
  const color = getComputedStyle(canvas);
  const played = width * fraction || 0;
  const active = color.getPropertyValue("--accent"), idle = color.getPropertyValue("--wave");
  const bars = Math.floor(width / 4);
  const stride = pcm ? pcm.length / bars : 0;
  for (let i = 0; i < bars; i++) {
    let peak = 0;
    for (let j = Math.floor(stride * i); j < Math.floor(stride * (i + 1)); j++) {
      peak = Math.max(peak, Math.abs(pcm[j]));
    }
    const x = i * width / bars;
    const size = Math.max(2, Math.sqrt(peak / 32768) * (height - 2));
    ctx.fillStyle = x < played ? active : idle;
    ctx.beginPath();
    ctx.roundRect(x, (height - size) / 2, 2.5, size, 2);
    ctx.fill();
  }
}

export function clock(time) {
  return Math.floor(time / 60) + ":" + String(Math.floor(time % 60)).padStart(2, "0");
}

// Measure the rendered signal in the audio thread. Network packet sizes and
// pauses in generation must not decide the level of the rest of a sentence.
export class PlaybackLevel {
  constructor(rate) {
    this.rate = rate;
    this.reset();
  }

  reset(volume = 1) {
    this.power = .13 ** 2;
    this.weight = this.rate * .12;
    this.gain = volume;
    this.limit = 1;
  }

  render(input, output, volume, balance) {
    const count = input[0].length;
    let energy = 0, peak = 0;
    for (const channel of input) {
      for (let i = 0; i < count; i++) {
        const value = channel[i];
        energy += value * value;
        peak = Math.max(peak, Math.abs(value));
      }
    }
    const power = energy / (count * input.length);
    // Ignore breaths and quiet gaps. Limit correction to protect the delivery.
    if (balance && power > .005 ** 2) {
      this.weight = Math.min(this.weight + count, this.rate * 1.5);
      this.power += (power - this.power) * count / this.weight;
    }
    const level = balance ? Math.min(2, Math.max(.5, .13 / Math.sqrt(this.power))) : 1;
    const start = this.gain;
    const target = volume * level;
    this.gain += (target - start) * Math.min(1, count / (this.rate * .012));
    if (Math.abs(this.gain - target) < 1e-5) this.gain = target;

    // Share the envelope across stereo channels, leaving ~2 dB for reconstruction.
    const ceiling = .8 / Math.max(1e-6, peak * Math.max(start, this.gain));
    const first = start * Math.min(ceiling, this.limit);
    this.limit = Math.min(ceiling, 1, this.limit + count / (this.rate * .12));
    const step = (this.gain * this.limit - first) / count;
    for (let ch = 0; ch < input.length; ch++) {
      const src = input[ch], dest = output[ch];
      for (let i = 0; i < count; i++) dest[i] = src[i] * (first + step * (i + 1));
    }
  }
}

// This module is also loaded directly by AudioWorklet, without DOM imports.
if (typeof registerProcessor === "function") {
  registerProcessor("studio-level", class extends AudioWorkletProcessor {
    constructor() {
      super();
      this.level = new PlaybackLevel(sampleRate);
      this.level.reset(0);
      this.volume = 0;
      this.port.onmessage = ({data}) => {
        this.volume = data.volume;
        this.balance = data.balance;
        if (data.reset) this.level.reset(data.volume);
        else if (data.start) this.level.gain = data.volume;
      };
    }

    process([input], [output]) {
      if (input.length) this.level.render(input, output, this.volume, this.balance);
      return true;
    }
  });
}

export async function playbackOutput(context) {
  await context.audioWorklet.addModule(import.meta.url);
  const output = new AudioWorkletNode(context, "studio-level");
  output.connect(context.destination);
  return output;
}
