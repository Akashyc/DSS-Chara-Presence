"use strict";
const $ = selector => document.querySelector(selector);
const script = $("#script"), generate = $("#generate"), notice = $("#notice");
const examples = ["欢迎回来。窗边那本书，还翻在昨天那一页呢。",
  "等一下……这句再说一遍，我刚才差点笑出声。",
  "周三下午三点半，场景 B 的第 12 个镜头换成 Live2D。"];
const exampleButtons = [...document.querySelectorAll("#examples button")];
let connected = false, running = false;

function canvasSize(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  canvas.width = Math.round(width * devicePixelRatio);
  canvas.height = Math.round(height * devicePixelRatio);
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  return {ctx, width, height};
}

// Decorative standing waves in the editor. The playback waveform uses PCM samples.
function ribbon() {
  const {ctx, width, height} = canvasSize($("#ribbon"));
  const span = Math.min(490, width * .55), left = width - span;
  const ink = ctx.createLinearGradient(left, 0, width, 0);
  ink.addColorStop(0, "#ed754300");
  ink.addColorStop(.54, "#f4825644");
  ink.addColorStop(.8, "#ffc68c85");
  ink.addColorStop(1, "#fc76435e");
  ctx.strokeStyle = ink;
  ctx.lineWidth = .85;
  for (let i = 0; i < 52; i++) {
    const t = i / 51;
    ctx.beginPath();
    for (let x = 0; x <= span; x += 1) {
      const u = x / span;
      const y = Math.sin(u * 11 - 1.6 + t * 2.4) * (.11 + .11 * u)
        + Math.sin(u * 20 + t * 4) * .06 + (t - .5) * .17;
      ctx.lineTo(left + x, height * (.51 + y * .84));
    }
    ctx.stroke();
  }
}
new ResizeObserver(ribbon).observe($("#ribbon"));

const tracks = [];

function draw({canvas, audio, pcm}) {
  const {ctx, width, height} = canvasSize(canvas);
  const color = getComputedStyle(canvas);
  const played = width * audio.currentTime / audio.duration || 0;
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

function clock(time) {
  return Math.floor(time / 60) + ":" + String(Math.floor(time % 60)).padStart(2, "0");
}

function makeTrack(key, name) {
  const el = $("#track").content.firstElementChild.cloneNode(true);
  const find = selector => el.querySelector(selector);
  const audio = find("audio"), play = find(".play"), seek = find(".seek input");
  const save = find(".save"), single = find(".single"), error = find(".progress");
  const track = {el, key, name, audio, play, seek, save, single, error, canvas: find("canvas")};
  el.dataset.model = key;
  el.setAttribute("aria-label", name);
  find("h3").textContent = name;
  find(".variant").textContent = key === "kitten" ? "CPU" : "CPU + GPU";
  play.setAttribute("aria-label", "播放 " + name);
  seek.setAttribute("aria-label", name + " 播放进度");
  single.setAttribute("aria-label", "单独生成 " + name);
  save.setAttribute("aria-label", "下载 " + name + " WAV");
  save.download = "DSS-Estella-" + key + ".wav";
  single.onclick = () => synthesize([track]);
  play.onclick = async () => {
    if (!audio.paused) return audio.pause();
    for (const other of tracks) if (other !== track) other.audio.pause();
    try { await audio.play(); }
    catch { error.textContent = "浏览器未能播放音频，请下载 WAV 试听。"; }
  };
  audio.onplay = audio.onpause = () => {
    play.querySelector("use").setAttribute("href", audio.paused ? "#play" : "#pause");
    play.setAttribute("aria-label", (audio.paused ? "播放 " : "暂停 ") + name);
    el.classList.toggle("playing", !audio.paused);
  };
  audio.ontimeupdate = () => {
    seek.value = audio.currentTime;
    seek.setAttribute("aria-valuetext", clock(audio.currentTime));
    find(".position").textContent = clock(audio.currentTime);
    draw(track);
  };
  seek.oninput = () => { audio.currentTime = Number(seek.value); };
  $("#tracks").append(el);
  new ResizeObserver(() => draw(track)).observe(track.canvas);
  tracks.push(track);
}

function update() {
  const text = script.value.trim();
  $("#counter").textContent = script.value.length + " / 120";
  $("#clearBtn").disabled = running || !script.value;
  exampleButtons.forEach((button, i) => {
    button.disabled = running;
    button.setAttribute("aria-pressed", text === examples[i]);
  });
  script.disabled = running;
  generate.disabled = !connected || running || !text;
  for (const {single, el, lastText} of tracks) {
    single.disabled = generate.disabled;
    el.querySelector(".caption").textContent = lastText && lastText !== text ? "上次结果 · " + lastText : "";
  }
}

async function display(track, response, text) {
  const {el, audio, play, save, seek} = track;
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  const buffer = await response.arrayBuffer();
  // The local wave writer returns a 44-byte header followed by mono PCM16.
  const view = new DataView(buffer);
  const rate = view.getUint32(24, true);
  const duration = (buffer.byteLength - 44) / (2 * rate);
  const elapsed = Number(response.headers.get("X-Synthesis"));
  if (view.getUint32(0) !== 0x52494646 || !rate || !(duration > 0) || !elapsed)
    throw new Error("返回的 WAV 或计时数据不完整。");
  const pcm = track.pcm = new Int16Array(buffer, 44);
  audio.pause();
  // Attenuate louder previews to about -24 dBFS RMS without changing the WAV.
  let energy = 0;
  for (const value of pcm) energy += value * value;
  audio.volume = Math.min(1, 2068 / Math.sqrt(energy / pcm.length));
  if (audio.src) URL.revokeObjectURL(audio.src);
  save.href = audio.src = URL.createObjectURL(new Blob([buffer], {type: "audio/wav"}));
  save.removeAttribute("aria-disabled");
  seek.max = duration;
  seek.value = 0;
  play.disabled = seek.disabled = false;
  el.querySelector(".position").textContent = "0:00";
  el.querySelector(".duration").textContent = clock(duration);
  const load = Number(response.headers.get("X-Load"));
  const metrics = el.querySelectorAll("dd");
  [duration, load, elapsed, elapsed / duration].forEach((value, i) => {
    metrics[i].textContent = value.toFixed(2) + (i < 3 ? " s" : "");
  });
  track.lastText = text;
  draw(track);
  update();
}

async function synthesize(selected) {
  const text = script.value.trim();
  if (running || !connected || !text) return;
  running = true;
  update();
  let done = 0;
  for (const [index, track] of selected.entries()) {
    const {el, key, name, error} = track;
    const started = Date.now();
    const tick = () => {
      const seconds = Math.floor((Date.now() - started) / 1000);
      notice.textContent = (index + 1) + " / " + selected.length + "　" + name + " 合成中 · " + seconds + " 秒";
    };
    error.textContent = "";
    el.setAttribute("aria-busy", "true");
    tick();
    const timer = setInterval(tick, 1000);
    try {
      const response = await fetch("/api/speech", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({model: key, voice: "estella", text})});
      await display(track, response, text);
      done++;
    } catch (err) {
      const reason = err instanceof TypeError ? "本地连接中断，请检查启动窗口。" : err.message;
      error.textContent = reason + (track.lastText ? " 已保留上次结果。" : "");
    } finally {
      clearInterval(timer);
      el.removeAttribute("aria-busy");
    }
  }
  notice.textContent = selected.length === 1
    ? selected[0].name + (done ? " 已生成" : " 合成失败")
    : "已生成 " + done + " / " + selected.length + " 段";
  running = false;
  update();
}

generate.onclick = () => synthesize(tracks);
script.oninput = update;
exampleButtons.forEach((button, i) => button.onclick = () => { script.value = examples[i]; update(); });
$("#clearBtn").onclick = () => { script.value = ""; update(); script.focus(); };
$("#helpBtn").onclick = () => $("#helpDialog").showModal();
$("#closeBtn").onclick = () => $("#helpDialog").close();

function meter(id, percent, detail) {
  const row = $(id), bar = row.querySelector("meter");
  bar.hidden = !Number.isFinite(percent);
  if (!bar.hidden) bar.value = percent;
  row.querySelector("strong").textContent = bar.hidden ? "—" : percent.toFixed(1) + "%";
  row.querySelector("span").textContent = detail;
}

const gib = bytes => (bytes / 2 ** 30).toFixed(2);
function memory(id, data) {
  if (!data) return meter(id, null, "不可用");
  meter(id, 100 * data.used / data.total, gib(data.used) + " / " + gib(data.total) + " GiB");
}

async function monitor() {
  if (!document.hidden) {
    try {
      const response = await fetch("/api/resources", {signal: AbortSignal.timeout(5000)});
      if (!response.ok) throw new Error();
      const {cpu, threads, ram, gpu, service} = await response.json();
      meter("#cpu", cpu, threads + " 个逻辑处理器");
      memory("#ram", ram);
      meter("#gpu", gpu?.usage, gpu ? gpu.name.replace(/^NVIDIA GeForce | GPU$/g, "") : "不可用");
      memory("#vram", gpu);
      $("#serviceCpu").textContent = "CPU " + service.cpu.toFixed(1) + "%";
      const size = service.ram < 2 ** 30 ? Math.round(service.ram / 2 ** 20) + " MiB" : gib(service.ram) + " GiB";
      $("#serviceRam").textContent = "内存 " + size + " (" + (100 * service.ram / ram.total).toFixed(1) + "%)";
      $("#live").textContent = "实时更新";
      $("#live").className = "ok";
    } catch {
      for (const id of ["#cpu", "#ram", "#gpu", "#vram"]) meter(id, null, "—");
      $("#serviceCpu").textContent = "CPU —";
      $("#serviceRam").textContent = "内存 —";
      $("#live").textContent = "读取失败，正在重试";
      $("#live").className = "";
    }
  }
  setTimeout(monitor, 500);
}

async function init() {
  script.value = examples[0];
  update();
  if (location.protocol === "http:") monitor();
  try {
    const response = await fetch("/api/example");
    if (!response.ok) {
      $("#online").textContent = "声线不可用";
      $("#problem").textContent = await response.text();
      $("#problem").hidden = false;
      return;
    }
    const example = await response.json();
    if (script.value === examples[0]) script.value = example.text;
    examples[0] = example.text;
    $("#reference").textContent = "参考录音 " + example.seconds.toFixed(2) + " 秒";
    for (const [key, name] of Object.entries(example.models)) makeTrack(key, name);
    await Promise.all(tracks.map(async track => {
      try {
        await display(track, await fetch("/sample/" + track.key), example.text);
      } catch {
        track.error.textContent = "示例无法读取，可以重新生成。";
      }
    }));
    connected = true;
    $("#online").textContent = "本机已连接";
    $("#online").className = "ok";
    notice.textContent = tracks.every(t => t.lastText) ? "本机示例 · 同一句台词" : "可单独生成任一段";
  } catch {
    $("#online").textContent = "未连接";
    $("#offline").hidden = false;
    $("#live").textContent = "未连接";
  }
  update();
}
init();
