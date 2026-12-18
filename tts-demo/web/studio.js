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

const tracks = new Map(), rows = new Map(), picker = $("#model");
let catalog, runtime, state, managing = false, revision = 0;

function makeRow(key, model) {
  const el = $("#modelRow").content.firstElementChild.cloneNode(true);
  const find = selector => el.querySelector(selector);
  el.setAttribute("aria-label", model.name);
  find("h3").textContent = model.name;
  find(".size").textContent = (model.size / 1e9).toFixed(2) + " GB";
  find(".description p").textContent = model.advice;
  find(".description span").textContent = model.hardware;
  find(".manual").setAttribute("aria-label", "手动安装 " + model.name);
  find(".manual").onclick = () => manual(model);
  find(".action").onclick = () => manage(find(".action").dataset.action, key);
  find(".destructive").onclick = () => confirmRemoval(key);
  $(model.experimental ? "#experimental" : "#standard").append(el);
  rows.set(key, el);
}

function manual(model) {
  $("#manualTitle").textContent = "手动安装 · " + model.name;
  const folders = $("#folders");
  folders.replaceChildren();
  const groups = new Map();
  for (const file of model.files) {
    if (!groups.has(file.folder)) groups.set(file.folder, []);
    groups.get(file.folder).push(file);
  }
  for (const [folder, files] of groups) {
    const head = document.createElement("div"), code = document.createElement("code");
    const copy = document.createElement("button"), links = document.createElement("div");
    head.className = "row folder";
    code.textContent = folder;
    copy.textContent = "复制路径";
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(folder);
        copy.textContent = "已复制";
      } catch { copy.textContent = "请手动复制"; }
    };
    head.append(code, copy);
    folders.append(head, links);
    for (const file of files) {
      const link = document.createElement("a");
      link.href = file.url + "?download=true";
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = file.name;
      links.append(link);
    }
    if (folder === runtime.folder) {
      const note = document.createElement("p"), link = document.createElement("a");
      link.href = runtime.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = "下载 Windows 运行库";
      note.append("首次安装 Breeze 还需", link, "，将压缩包内的 libbreeze.dll、LICENSE 和 THIRD_PARTY_NOTICES.txt 解压到同一目录。已有运行库可跳过。");
      folders.append(note);
    }
  }
  $("#manualDialog").showModal();
}

function confirmRemoval(key) {
  const dialog = $("#confirmDialog"), model = catalog[key];
  const remove = state.models[key].status === "ready";
  const current = state.active;
  const selected = current === key;
  $("#confirmTitle").textContent = (remove ? "删除 " : "取消下载 ") + model.name + "？";
  $("#confirmMessage").textContent = remove
    ? (selected ? "该模型正在使用，将先停用。" : "") + "将永久删除以下模型文件，不经过回收站。其他模型、共享运行库和艾斯特拉的录音都会保留。"
    : "任务会退出队列，并清理这个模型的下载临时文件。已安装的文件会保留。想保留进度可以选择暂停。";
  $("#filePreview").hidden = !remove;
  $("#filePreview").open = remove && model.files.length === 1;
  $("#filePreview summary").textContent = model.files.length + " 个文件 · " + (model.size / 1e9).toFixed(2) + " GB";
  $("#filePreview ul").replaceChildren(...model.files.map(file => {
    const li = document.createElement("li");
    li.textContent = file.folder + "\\" + file.name;
    return li;
  }));
  $("#confirmAction").textContent = remove ? (selected ? "停用并删除" : "确认删除") : "确认取消下载";
  $("#confirmAction").onclick = () => {
    dialog.close();
    manage(remove ? "delete" : "cancel", key, {confirm: true, active: current});
  };
  dialog.showModal();
}
$(".close-confirm").onclick = () => $("#confirmDialog").close();

function renderLibrary() {
  const labels = {missing: "一键下载", partial: "补齐文件", queued: "等待下载", downloading: "下载中",
    checking: "校验中", pausing: "正在暂停", paused: "已暂停", cancelling: "正在取消",
    failed: "重试下载", invalid: "校验失败", ready: "切换使用"};
  const blocked = running || managing || state.busy;
  const ready = [];
  let pending = 0;
  for (const [key, row] of rows) {
    const {status, detail, done, total} = state.models[key];
    const selected = key === state.active;
    if (status === "ready") ready.push(key);
    const pausable = ["queued", "downloading", "checking"].includes(status);
    const stopping = ["pausing", "cancelling"].includes(status);
    if (pausable || stopping) pending++;
    row.classList.toggle("selected", selected);
    row.querySelector(".manual").hidden = status === "ready";
    const btn = row.querySelector(".action");
    const label = selected ? "使用中" : pausable ? "暂停下载" : status === "paused" ? "继续下载" : labels[status];
    btn.dataset.action = pausable ? "pause" : status === "ready" ? "select" : "download";
    btn.textContent = label;
    btn.setAttribute("aria-label", label + " " + catalog[key].name);
    btn.disabled = managing || stopping || status === "invalid" || (status === "ready" && (selected || blocked));
    const destructive = row.querySelector(".destructive");
    destructive.hidden = !(pausable || ["ready", "paused", "failed"].includes(status));
    destructive.disabled = managing || (status === "ready" && blocked);
    destructive.textContent = status === "ready" ? "删除" : "取消下载";
    destructive.setAttribute("aria-label", destructive.textContent + " " + catalog[key].name);
    btn.classList.toggle("switch", status === "ready");
    row.querySelector(".progress").textContent = detail || "";
    const transfer = row.querySelector(".transfer");
    transfer.hidden = !total;
    if (total) {
      const percent = 100 * done / total;
      const bar = transfer.querySelector("progress");
      bar.setAttribute("aria-label", catalog[key].name + " 下载进度");
      bar.value = done / total;
      transfer.querySelector("span").textContent = (status === "partial" ? "待补齐" : labels[status]) +
        " · " + percent.toFixed(1) + "% · " +
        (done / 1e9).toFixed(2) + " / " + (total / 1e9).toFixed(2) + " GB";
    }
  }
  $("#installed").textContent = "已安装 " + ready.length + " / " + rows.size + (pending ? " · " + pending + " 个任务" : "");
  $("#scan").disabled = $("#manualScan").disabled = blocked;
  const signature = ready.join(",") + (state.active ? "" : ",none");
  if (picker.dataset.options !== signature) {
    picker.dataset.options = signature;
    picker.replaceChildren();
    if (!state.active) picker.add(new Option(ready.length ? "选择模型" : "尚未安装模型", ""));
    for (const key of ready) picker.add(new Option(catalog[key].name, key));
  }
  picker.value = state.active || "";
  picker.disabled = blocked || !ready.length;
}

function applyState(next) {
  const changed = !state || state.active !== next.active;
  if (changed && state) $("#libraryStatus").textContent = "";
  for (const [key, item] of Object.entries(next.models)) {
    const previous = state?.models[key].status;
    if (previous === "cancelling" && ["missing", "partial"].includes(item.status)) $("#libraryStatus").textContent = catalog[key].name + " 已取消下载。";
    if (previous === "pausing" && item.status === "paused") $("#libraryStatus").textContent = catalog[key].name + " 下载已暂停。";
    if (!["queued", "downloading", "checking", "cancelling"].includes(previous)) continue;
    if (item.status === "ready") $("#libraryStatus").textContent = catalog[key].name + " 已安装。";
    if (item.status === "failed") $("#libraryStatus").textContent = catalog[key].name + " 下载未完成。";
  }
  state = next;
  if (changed) {
    for (const track of tracks.values()) {
      track.audio.pause();
      track.el.hidden = track.key !== next.active;
    }
    $("#empty").hidden = !!next.active;
    const key = next.active;
    if (key && !tracks.has(key)) {
      const track = makeTrack(key, catalog[key].name);
      if (catalog[key].sample && connected) {
        fetch("/sample/" + key).then(response => {
          if (!track.generated) return display(track, response, examples[0], true);
        }).catch(() => {
          if (!track.lastText) track.error.textContent = "示例无法读取，可以重新生成。";
        });
      }
    }
    notice.textContent = key ? tracks.get(key).status : "请先选择模型";
  }
  renderLibrary();
  update();
}

async function manage(action, key, options = {}) {
  if (managing || !state) return;
  const message = $("#libraryStatus");
  managing = true;
  revision++;
  message.textContent = action === "rescan" ? "正在校验本地文件…" : "";
  if (action === "select") notice.textContent = message.textContent = "正在切换到 " + catalog[key].name + "…";
  renderLibrary();
  update();
  try {
    const response = await post(action, {model: key, ...options});
    if (!response.ok) throw new Error(await response.text());
    const result = await response.json();
    applyState(result);
    if (action === "rescan") {
      message.textContent = "扫描完成，已安装 " + Object.values(result.models).filter(m => m.status === "ready").length + " 个模型。";
    } else if (action === "select") {
      message.textContent = "当前使用 " + catalog[key].name + "。";
    } else {
      const status = result.models[key].status;
      const messageByAction = {
        download: " 已加入下载队列，完成后可以手动切换。",
        pause: status === "pausing" ? " 正在暂停…" : " 下载已暂停。",
        cancel: status === "cancelling" ? " 正在取消…" : " 已取消下载。",
        delete: " 已删除。"
      };
      message.textContent = catalog[key].name + messageByAction[action];
    }
  } catch (error) {
    message.textContent = error instanceof TypeError ? "连接中断，请检查启动窗口。" : error.message;
    if (action === "select") notice.textContent = message.textContent;
  } finally {
    managing = false;
    revision++;
    renderLibrary();
    update();
    if (action === "select" && state.active === key) picker.focus();
  }
}

function post(action, data) {
  return fetch("/api/" + action, {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data)});
}

picker.onchange = () => { if (picker.value) manage("select", picker.value); };
$("#scan").onclick = () => manage("rescan");
$("#manualScan").onclick = () => { $("#manualDialog").close(); manage("rescan"); };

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
  const save = find(".save"), error = find(".progress");
  const track = {el, key, name, audio, play, seek, save, error, canvas: find("canvas"), status: "等待生成"};
  el.dataset.model = key;
  el.setAttribute("aria-label", name);
  find("h3").textContent = name;
  find(".variant").textContent = key === "kitten" ? "CPU" : "CPU + GPU";
  play.setAttribute("aria-label", "播放 " + name);
  seek.setAttribute("aria-label", name + " 播放进度");
  save.setAttribute("aria-label", "下载 " + name + " WAV");
  save.download = "DSS-Estella-" + key + ".wav";
  play.onclick = async () => {
    if (!audio.paused) return audio.pause();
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
  tracks.set(key, track);
  return track;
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
  generate.disabled = !connected || running || managing || !state?.active || state.busy || !text;
  generate.querySelector("span").textContent = running ? "合成中…" : "生成语音";
  for (const {el, lastText} of tracks.values()) {
    el.querySelector(".caption").textContent = lastText && lastText !== text ? "上次结果 · " + lastText : "";
  }
}

async function display(track, response, text, sample = false) {
  const {el, audio, play, save, seek} = track;
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  const buffer = await response.arrayBuffer();
  if (sample && track.generated) return;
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
  track.status = sample ? "本机问候样音" : "已生成 · 24 kHz";
  if (state.active === track.key && !running) notice.textContent = track.status;
  draw(track);
  update();
}

async function synthesize() {
  if (generate.disabled) return;
  const text = script.value.trim();
  const track = tracks.get(state.active);
  const {el, key, error} = track;
  running = track.generated = true;
  track.audio.pause();
  renderLibrary();
  update();
  const started = Date.now();
  const tick = () => {
    notice.textContent = "合成中 · " + Math.floor((Date.now() - started) / 1000) + " 秒";
  };
  error.textContent = "";
  el.setAttribute("aria-busy", "true");
  tick();
  const timer = setInterval(tick, 1000);
  try {
    await display(track, await post("speech", {model: key, voice: "estella", text}), text);
  } catch (err) {
    const reason = err instanceof TypeError ? "本地连接中断，请检查启动窗口。" : err.message;
    error.textContent = reason + (track.lastText ? " 已保留上次结果。" : "");
    track.status = "合成失败";
  } finally {
    clearInterval(timer);
    el.removeAttribute("aria-busy");
    running = false;
    if (state.active === key) notice.textContent = track.status;
    renderLibrary();
    update();
  }
}

generate.onclick = synthesize;
script.oninput = update;
exampleButtons.forEach((button, i) => button.onclick = () => { script.value = examples[i]; update(); });
$("#clearBtn").onclick = () => { script.value = ""; update(); script.focus(); };
$("#helpBtn").onclick = () => $("#helpDialog").showModal();
document.querySelectorAll("dialog .close").forEach(btn => btn.onclick = () => btn.closest("dialog").close());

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
      const current = revision;
      const response = await fetch("/api/resources", {signal: AbortSignal.timeout(5000)});
      if (!response.ok) throw new Error();
      const {cpu, threads, ram, gpu, service, state: next} = await response.json();
      if (catalog && !managing && current === revision) {
        if (running) next.busy = false;
        if (JSON.stringify(next) !== JSON.stringify(state)) applyState(next);
      }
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
  try {
    const response = await fetch("/api/models");
    if (!response.ok) throw new Error();
    const data = await response.json();
    catalog = data.catalog;
    runtime = data.runtime;
    const bySize = Object.entries(catalog).sort(([, a], [, b]) => a.size - b.size);
    for (const [key, model] of bySize) makeRow(key, model);
    const voice = await fetch("/api/example");
    if (voice.ok) {
      const example = await voice.json();
      if (script.value === examples[0]) script.value = example.text;
      examples[0] = example.text;
      $("#reference").textContent = "参考录音 " + example.seconds.toFixed(2) + " 秒";
      connected = true;
      $("#online").textContent = "本机已连接";
      $("#online").className = "ok";
    } else {
      $("#online").textContent = "声线不可用";
      $("#problem").textContent = await voice.text();
      $("#problem").hidden = false;
    }
    applyState(data.state);
    if (location.hash === "#library") $("#library").scrollIntoView();
    monitor();
  } catch {
    $("#online").textContent = "未连接";
    $("#offline").hidden = false;
    $("#live").textContent = "未连接";
  }
  update();
}
init();
