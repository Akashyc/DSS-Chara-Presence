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

export class LiveAudio {
  constructor(track, context) {
    this.track = track;
    this.id = crypto.randomUUID();
    this.controller = new AbortController();
    this.shared = !!context;
    this.context = context || new AudioContext({latencyHint: "interactive"});
    this.gain = this.context.createGain();
    this.gain.connect(this.context.destination);
    this.pcm = new Int16Array(0);
    this.next = 0;
    this.position = 0;
    this.first = 0;
    this.drained = new Promise(resolve => { this.resolve = resolve; });
  }

  get duration() { return this.pcm.length / 24000; }
  get paused() { return this.context.state === "suspended"; }
  get stopped() { return this.controller.signal.aborted; }

  get played() {
    if (!this.next) return 0;
    this.position = Math.max(this.position, this.duration - Math.max(0, this.next - this.context.currentTime));
    return this.position;
  }

  queue(pcm, started, final = false) {
    if (this.stopped) return;
    const joined = new Int16Array(this.pcm.length + pcm.length);
    joined.set(this.pcm);
    joined.set(pcm, this.pcm.length);
    this.pcm = joined;
    const ctx = this.context;
    // Breeze starts with tiny packets. Give it a short lead before scheduling playback.
    if (!this.next) {
      if (!final && this.track.key !== "kitten" && this.duration < .8) return;
      pcm = this.pcm;
      this.gain.gain.value = previewVolume(pcm);
    }
    const buffer = ctx.createBuffer(1, pcm.length, 24000);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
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
    if (!this.next) this.queue(new Int16Array(0), started, true);
    this.complete = true;
    if (this.context.currentTime >= this.next) this.resolve();
  }

  async consume(response, started) {
    let end;
    for await (const packet of speechPackets(response)) {
      if (this.stopped) throw new DOMException("已停止", "AbortError");
      const bytes = packetBytes(packet.pcm ?? packet.header);
      if (packet.pcm) this.queue(new Int16Array(bytes.buffer), started);
      else end = {...packet, bytes};
    }
    if (!end || end.bytes.length !== 44 || !this.pcm.length ||
        new DataView(end.bytes.buffer).getUint32(40, true) !== this.pcm.byteLength) {
      throw new Error("语音流不完整。");
    }
    this.finish(started);
    return new Response(new Blob([end.bytes, this.pcm], {type: "audio/wav"}),
      {headers: {"X-Load": end.load, "X-Synthesis": end.elapsed}});
  }

  close() {
    this.controller.abort();
    this.resolve();
    this.gain.disconnect();
    if (!this.shared && this.context.state !== "closed") this.context.close();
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

export function previewVolume(pcm) {
  let energy = 0;
  for (const value of pcm) energy += value * value;
  return Math.min(1, 2068 / Math.sqrt(energy / pcm.length));
}
