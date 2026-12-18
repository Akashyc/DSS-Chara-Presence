"use strict";
const $ = selector => document.querySelector(selector);
const script = $("#script"), BOTH = $("#both"), notice = $("#notice");
const examples = ["欢迎回来。窗边那本书，我给你留在昨天那一页了。",
  "等一下……这句你再说一遍，我刚才差点笑出声。",
  "周三下午三点半，场景 B 的第 12 个镜头换成 Live2D。"];
const presets = [...document.querySelectorAll("#examples button")];
let connected = false, running = false;

function canvasSize(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  canvas.width = Math.round(width * devicePixelRatio);
  canvas.height = Math.round(height * devicePixelRatio);
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  return {ctx, width, height};
}

// Decorative standing waves in the editor. The timelines below use PCM samples.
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

function draw(track) {
  const {canvas, pcm, audio} = track;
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

function track(key, name, variant, icon) {
  const el = $("#track").content.firstElementChild.cloneNode(true);
  el.classList.add(key);
  el.setAttribute("aria-label", name);
  const find = s => el.querySelector(s);
  const audio = find("audio"), play = find(".play"), seek = find(".seek input");
  const voice = find("select"), single = find(".single"), save = find(".save");
  const t = {el, key, name, audio, play, seek, voice, single, save, canvas: find("canvas"),
    progress: find(".progress"), caption: find(".caption"), file: find("input[type=file]"),
    consent: find("input[type=checkbox]"), transcript: find("textarea")};
  find("h3").textContent = name;
  find(".avatar use").setAttribute("href", "#" + icon);
  find(".variant").textContent = variant;
  single.setAttribute("aria-label", "单独生成 " + name);
  play.setAttribute("aria-label", "播放 " + name);
  seek.setAttribute("aria-label", name + " 播放进度");
  voice.setAttribute("aria-label", name + " 音色");
  save.setAttribute("aria-label", "下载 " + name + " WAV");
  save.title = "下载 WAV";
  if (key === "kitten") {
    voice.add(new Option("简体中文 · 预设声", "Chinese"));
    voice.add(new Option("参考录音克隆", "clone"));
  } else {
    for (let sid = 3; sid <= 102; sid++) {
      voice.add(new Option((sid < 58 ? "中文女声" : "中文男声") + " · " + sid, sid));
    }
    find(".clone").remove();
  }
  voice.onchange = () => {
    if (key === "kitten") find(".clone").hidden = voice.value !== "clone";
    t.progress.textContent = "";
    update();
  };
  t.file.onchange = () => {
    t.consent.checked = false;
    t.progress.textContent = "";
    update();
  };
  t.transcript.oninput = t.consent.onchange = () => {
    t.progress.textContent = "";
    update();
  };
  play.onclick = async () => {
    if (!audio.paused) return audio.pause();
    for (const other of tracks) if (other !== t) other.audio.pause();
    try { await audio.play(); }
    catch { t.progress.textContent = "浏览器未能播放音频，请下载 WAV 试听。"; }
  };
  audio.onplay = audio.onpause = () => {
    play.querySelector("use").setAttribute("href", audio.paused ? "#play" : "#pause");
    play.setAttribute("aria-label", (audio.paused ? "播放 " : "暂停 ") + name);
  };
  audio.ontimeupdate = () => {
    const time = audio.currentTime;
    seek.value = time;
    seek.setAttribute("aria-valuetext", clock(time));
    find(".position").textContent = clock(time);
    draw(t);
  };
  seek.oninput = () => { audio.currentTime = Number(seek.value); };
  single.onclick = () => generate([t]);
  $("#tracks").append(el);
  new ResizeObserver(() => draw(t)).observe(t.canvas);
  return t;
}

const tracks = [
  track("kitten", "KittenTTS 2", "1.7B · 中文 / 音色克隆", "cat"),
  track("kokoro", "Kokoro", "82M · 中英双语 v1.1", "feather")
];

function settings(t) {
  const options = {text: script.value.trim(), voice: t.voice.value};
  if (options.voice === "clone") {
    options.file = t.file.files[0];
    options.transcript = t.transcript.value.trim();
    options.consent = t.consent.checked;
  }
  return options;
}

function update() {
  const text = script.value.trim();
  $("#counter").textContent = script.value.length + " / 120";
  $("#clearBtn").disabled = running || !script.value;
  presets.forEach((button, i) => button.setAttribute("aria-pressed", text === examples[i]));
  BOTH.disabled = !connected || running || !text;
  for (const t of tracks) {
    t.single.disabled = BOTH.disabled;
    const current = settings(t);
    const old = t.last;
    const stale = old && Object.keys(current).some(k => current[k] !== old[k]);
    t.caption.textContent = stale ? "上次结果 · " + old.label + "　" + old.text : "";
  }
}

async function display(t, response, options) {
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  const buffer = await response.arrayBuffer();
  // Both adapters produce canonical mono PCM16 WAV through Python's wave writer.
  const view = new DataView(buffer);
  const rate = view.getUint32(24, true);
  const duration = (buffer.byteLength - 44) / (2 * rate);
  const elapsed = Number(response.headers.get("X-Synthesis"));
  const load = Number(response.headers.get("X-Load"));
  if (view.getUint32(0) !== 0x52494646 || !rate || !(duration > 0) || !elapsed)
    throw new Error("返回的 WAV 或计时数据不完整。");
  t.pcm = new Int16Array(buffer, 44);
  t.audio.pause();
  // Attenuate louder previews to about -24 dBFS RMS without changing the WAV.
  let energy = 0;
  for (const value of t.pcm) energy += value * value;
  t.audio.volume = Math.min(1, 2068 / Math.sqrt(energy / t.pcm.length));
  if (t.url) URL.revokeObjectURL(t.url);
  t.url = URL.createObjectURL(new Blob([buffer], {type: "audio/wav"}));
  t.save.href = t.audio.src = t.url;
  t.save.download = "DSS-" + t.key + "-" + options.voice + ".wav";
  t.save.removeAttribute("aria-disabled");
  t.seek.max = duration;
  t.seek.value = 0;
  t.play.disabled = t.seek.disabled = false;
  t.el.querySelector(".position").textContent = "0:00";
  t.el.querySelector(".duration").textContent = clock(duration);
  const metrics = t.el.querySelectorAll("dd");
  [duration, elapsed, elapsed / duration].forEach((value, i) => {
    metrics[i].textContent = value.toFixed(2);
    if (i !== 2) {
      const unit = document.createElement("small");
      unit.textContent = " 秒";
      metrics[i].append(unit);
    }
  });
  t.last = options;
  t.progress.textContent = "";
  draw(t);
  update();
  return load;
}

async function request(t) {
  const input = settings(t);
  const data = {model: t.key, text: input.text, voice: input.voice};
  input.label = t.voice.selectedOptions[0].text;
  if (input.voice === "clone") {
    if (!input.file || !input.transcript || !input.consent)
      throw new Error("请选择录音，填写逐字稿并确认有权使用该声音。");
    if (input.file.size > 16 * 1024 * 1024) throw new Error("参考录音不能超过 16 MB。");
    const reader = new FileReader();
    data.audio = await new Promise((resolve, reject) => {
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("读取录音失败。"));
      reader.readAsDataURL(input.file);
    });
    data.transcript = input.transcript;
    data.consent = true;
  }
  const response = await fetch("/api/speech", {method: "POST",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
  return display(t, response, input);
}

async function generate(selected) {
  if (running || !connected || !script.value.trim()) return;
  running = true;
  const controls = document.querySelectorAll("#examples button, #script, select, .clone input, .clone textarea");
  controls.forEach(el => el.disabled = true);
  update();
  const status = [];
  try {
    for (const t of selected) {
      const started = Date.now();
      const tick = () => { notice.textContent = t.name + " 合成中 · " + Math.floor((Date.now() - started) / 1000) + " 秒"; };
      tick();
      const timer = setInterval(tick, 1000);
      t.progress.textContent = "";
      t.el.setAttribute("aria-busy", "true");
      try {
        const load = await request(t);
        status.push(t.name + (load > .05 ? " 载入 " + load.toFixed(1) + " 秒" : " 已生成"));
      } catch (err) {
        t.progress.textContent = err instanceof TypeError ? "本地连接中断，请检查启动窗口。" : err.message;
        status.push(t.name + " 未生成");
      } finally {
        clearInterval(timer);
        t.el.removeAttribute("aria-busy");
      }
    }
  } finally {
    running = false;
    controls.forEach(el => el.disabled = false);
    notice.textContent = status.join("　");
    update();
  }
}

script.oninput = update;
presets.forEach((button, i) => button.onclick = () => { script.value = examples[i]; update(); });
$("#clearBtn").onclick = () => { script.value = ""; update(); script.focus(); };
BOTH.onclick = () => generate(tracks);
$("#helpBtn").onclick = () => $("#helpDialog").showModal();
$("#closeBtn").onclick = () => $("#helpDialog").close();

async function init() {
  script.value = examples[0];
  update();
  try {
    const response = await fetch("/api/example");
    const example = await response.json();
    examples[0] = example.text;
    script.value = example.text;
    await Promise.all(tracks.map(async t => {
      try {
        const sample = await fetch("/sample/" + t.key);
        if (sample.ok) await display(t, sample, {text: example.text, voice: example.voices[t.key],
          label: t.voice.options[0].text});
      } catch {
        t.progress.textContent = "示例无法读取，可以重新生成。";
      }
    }));
    connected = true;
    $("#online").textContent = "本机 CPU";
    $("#online").className = "ok";
    notice.textContent = tracks.every(t => t.last) ? "当前为本机预生成示例" : "首次生成需要加载模型";
  } catch {
    $("#online").textContent = "未连接";
    $("#offline").hidden = false;
  }
  update();
}
init();
