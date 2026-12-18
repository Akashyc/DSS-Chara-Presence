"use strict";
const $ = selector => document.querySelector(selector);
const script = $("#script"), generate = $("#generate"), notice = $("#notice");
const examples = ["欢迎回来。窗边那本书，还翻在昨天那一页呢。",
  "等一下……这句再说一遍，我刚才差点笑出声。",
  "周三下午三点半，场景 B 的第 12 个镜头换成 Live2D。"];
const exampleButtons = [...document.querySelectorAll("#examples button")];
let connected = false, running = false, live = null;

function showView() {
  const links = [...document.querySelectorAll("nav a")];
  const active = links.find(link => link.hash === location.hash) || links[0];
  for (const link of links) {
    if (link === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  for (const view of document.querySelectorAll("[data-view]")) view.hidden = "#" + view.dataset.view !== active.hash;
  document.title = active.textContent + " · 众生绘卷语音";
  window.scrollTo(0, 0);
}
addEventListener("hashchange", showView);
showView();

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
const voice = $("#voice"), voices = new Map();
let catalog, runtime, mcpConfig, state, currentTrack, managing = false, revision = 0;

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
    ? (selected ? "该模型正在使用，将先停用。" : "") + "将永久删除以下模型文件，不经过回收站。其他模型、共享运行库和所有音色都会保留。"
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
    const {status, detail, done, total, speed} = state.models[key];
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
        (done / 1e9).toFixed(2) + " / " + (total / 1e9).toFixed(2) + " GB" +
        (status === "downloading" && speed ? " · 平均 " + formatSpeed(speed) : "");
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
  if (next.agent && (state?.agent?.voice !== next.agent.voice || state?.agent?.replyMode !== next.agent.replyMode)) {
    agentVoice.value = next.agent.voice || voice.value;
    const mode = next.agent.replyMode;
    for (const radio of replyModes.elements) radio.checked = radio.value === (mode === "message" ? mode : "speak");
    returnAudio.checked = mode === "both";
    $("#agentError").textContent = "";
  }
  state = next;
  renderAgent();
  if (changed) showTrack();
  renderLibrary();
  update();
}

function addVoice(item) {
  voices.set(item.id, item);
  voice.add(new Option(item.name, item.id));
  agentVoice.add(new Option(item.name, item.id));
}

function showTrack() {
  if (live) stopLive();
  if (currentTrack) {
    currentTrack.audio.pause();
    currentTrack.el.hidden = true;
  }
  const item = voices.get(voice.value), key = state.active;
  $("#reference").textContent = item ? item.seconds.toFixed(2) + " 秒" : "";
  $("#problem").hidden = !!item;
  $("#problem").textContent = item ? "" : "还没有可用的音色，请先点「克隆音色」导入录音。";
  $("#empty").hidden = !!key;
  currentTrack = null;
  if (!key || !item) {
    notice.textContent = !key ? "请先选择模型" : "请先选择音色";
    return;
  }
  const id = item.id + ":" + key;
  if (!tracks.has(id)) {
    const track = makeTrack(key, item);
    tracks.set(id, track);
    if (item.samples?.includes(key)) {
      fetch("/sample/" + encodeURIComponent(item.id) + "/" + key).then(response => {
        if (!track.generated) return display(track, response, examples[0], true);
      }).catch(() => {
        if (!track.lastText && !track.generated) track.error.textContent = "示例无法读取，可以重新生成。";
      });
    }
  }
  currentTrack = tracks.get(id);
  currentTrack.el.hidden = false;
  notice.textContent = currentTrack.status;
}

voice.onchange = () => { showTrack(); update(); };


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
    if (action === "select" && state.active === key && !$("#studioView").hidden) picker.focus();
  }
}

function post(action, data, signal) {
  return fetch("/api/" + action, {method: "POST", signal, headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data)});
}

picker.onchange = () => { if (picker.value) manage("select", picker.value); };
$("#scan").onclick = () => manage("rescan");
$("#manualScan").onclick = () => { $("#manualDialog").close(); manage("rescan"); };

async function sendSettings(action, data, signal) {
  const response = await post(action, data, signal);
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  return response.json();
}

const cloneDialog = $("#cloneDialog"), recording = $("#recording"), preview = $("#preview");
const cloneStatus = $("#cloneStatus");
$("#clone").onclick = () => {
  currentTrack?.audio.pause();
  cloneDialog.showModal();
};
$("#cloneDialog .dismiss").onclick = () => cloneDialog.close();

function resetPreview() {
  preview.pause();
  if (preview.src) URL.revokeObjectURL(preview.src);
  preview.removeAttribute("src");
  preview.hidden = true;
  cloneStatus.textContent = "";
}

cloneDialog.onclose = () => {
  resetPreview();
  $("#cloneForm").reset();
};
recording.onchange = () => {
  resetPreview();
  const file = recording.files[0];
  if (!file) return;
  if (file.size > 16 * 1024 * 1024 || !file.size) {
    recording.value = "";
    cloneStatus.textContent = "请选择不超过 16 MB 的有效录音。";
    return;
  }
  preview.src = URL.createObjectURL(file);
  preview.hidden = false;
};

function readAudio(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(new Error("无法读取录音，请重新选择。"));
    reader.readAsDataURL(file);
  });
}

cloneDialog.oncancel = event => { if ($("#createVoice").disabled) event.preventDefault(); };
$("#cloneForm").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = {name: $("#voiceName").value.trim(), text: $("#transcript").value.trim(),
    authorized: $("#authorized").checked};
  const file = recording.files[0];
  preview.pause();
  cloneStatus.textContent = "正在本机处理录音…";
  for (const control of form.elements) control.disabled = true;
  try {
    data.audio = await readAudio(file);
    const item = await sendSettings("voices", data);
    addVoice(item);
    voice.value = item.id;
    renderAgent();
    showTrack();
    update();
    cloneDialog.close();
    voice.focus();
  } catch (error) {
    cloneStatus.textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
  } finally {
    for (const control of form.elements) control.disabled = false;
  }
};

const proxyDialog = $("#proxyDialog"), address = $("#address"), proxyStatus = $("#proxyStatus");
let probeController;
proxyDialog.onclose = () => probeController?.abort();
const formatSpeed = speed => speed >= 1e6 ? (speed / 1e6).toFixed(2) + " MB/s" : Math.round(speed / 1000) + " KB/s";
$("#proxy").onclick = async () => {
  $("#proxy").disabled = true;
  proxyStatus.className = "";
  proxyStatus.textContent = address.value = $("#proxyHint").textContent = "";
  try {
    const response = await fetch("/api/proxy");
    if (!response.ok) throw new Error(await response.text());
    const settings = await response.json();
    address.value = settings.address;
    $("#proxyHint").textContent = settings.detected ? "已检测到系统或环境代理。请勿填写账号密码。" :
      "未检测到代理，留空将直接连接。请勿填写账号密码。";
  } catch (error) {
    proxyStatus.className = "error";
    proxyStatus.textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
  }
  $("#proxy").disabled = false;
  proxyDialog.showModal();
};
address.oninput = () => { proxyStatus.textContent = ""; };
async function configureProxy(test) {
  if (test) probeController = new AbortController();
  proxyStatus.className = "";
  address.disabled = $("#probe").disabled = $("#saveProxy").disabled = true;
  proxyStatus.textContent = test ? "正在测试模型下载线路…" : "正在保存…";
  try {
    const result = await sendSettings(test ? "probe" : "proxy", {address: address.value.trim()}, probeController?.signal);
    if (test) {
      proxyStatus.textContent = "连接成功，单连接约 " + formatSpeed(result.speed) + "（含连接耗时）。";
    } else {
      proxyDialog.close();
      $("#libraryStatus").textContent = address.value.trim() ? "已保存下载代理，新任务生效。" : "下载已恢复跟随系统设置。";
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    proxyStatus.className = "error";
    proxyStatus.textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
  } finally {
    probeController = null;
    address.disabled = $("#probe").disabled = $("#saveProxy").disabled = false;
  }
}
$("#probe").onclick = () => configureProxy(true);
$("#proxyForm").onsubmit = event => { event.preventDefault(); configureProxy(false); };

const deck = $("#agentPlayer"), agentPause = $("#agentPause"), listenHere = $("#listenHere");
let speaker, agentLive, lastClip, agentTimer;
let speakerMessage = "";

function renderSpeaker() {
  const info = state.agent;
  if (lastClip && lastClip.voice !== info.voice) lastClip = null;
  deck.hidden = !info.voice || !info.replyMode || (info.replyMode === "message" && !agentLive);
  $("#fileState").hidden = !deck.hidden;
  $("#receiver").textContent = !connected ? "—" : !info.voice ? "待授权" : deck.hidden ? "仅返回文件" :
    speaker?.ready ? "本页接收" : speaker ? "正在连接" : info.connected ? "其他页面接收" : "未连接";
  const label = "Agent · " + (voices.get(info.voice)?.name || info.voice);
  if (deck.hidden) {
    $("#fileState").textContent = label + (info.mode === "message" ? " · " + agentStates[info.status] : "");
    return;
  }
  $("#agentLabel").textContent = label;
  listenHere.hidden = !!speaker;
  listenHere.disabled = info.connected && !!info.mode && ["playing", "generating", "paused"].includes(info.status);
  const clip = agentLive || lastClip;
  const waiting = agentLive && !clip.complete && clip.first && clip.played >= clip.duration;
  const message = !speaker ? speakerMessage || (info.connected ? "正在其他页面接收" : "播放器未连接")
    : !speaker.ready ? "正在连接" : !agentLive ? speakerMessage || (lastClip ? "播放完毕" : "等待回复")
    : !clip.first ? "正在合成" : clip.paused ? "已暂停" : waiting ? "等待下一段"
    : clip.complete ? "播放中" : "边生成边播";
  const status = $("#agentProgress");
  if (status.textContent !== message) status.textContent = message;
  agentPause.hidden = !speaker || !clip?.first;
  agentPause.textContent = !agentLive ? "重播" : clip.paused ? "继续" : "暂停";
  $("#agentTime").textContent = clip?.duration ? clock(clip.played) + " / " + clock(clip.duration) : "";
  draw({canvas: deck.querySelector("canvas"), pcm: clip?.pcm}, clip?.played / clip?.duration || 0);
}

function reportPlayer(clip, playback) {
  if (!clip.replay) post("agent", {id: clip.id, playback}).catch(() => {});
}

function closeClip(finished = false) {
  const clip = agentLive;
  if (!clip) return;
  clearInterval(agentTimer);
  agentLive = null;
  if (finished) {
    lastClip = clip;
    reportPlayer(clip, "ended");
  }
  clip.close();
  renderSpeaker();
}

function startClip(id, key, voiceId, replay = false) {
  closeClip();
  if (!replay) lastClip = null;
  speakerMessage = "";
  currentTrack?.audio.pause();
  if (live) stopLive();
  const context = speaker.context;
  const clip = agentLive = new LiveAudio({key}, context);
  Object.assign(clip, {id, voice: voiceId, replay, started: performance.now()});
  if (context.state === "suspended") context.resume();
  clip.drained.then(() => { if (clip === agentLive) closeClip(true); });
  agentTimer = setInterval(renderSpeaker, 150);
  renderSpeaker();
  return clip;
}

agentPause.onclick = async () => {
  if (!speaker) return;
  if (!agentLive && lastClip) {
    const clip = startClip("", lastClip.track.key, lastClip.voice, true);
    clip.queue(lastClip.pcm, clip.started, true);
    clip.finish(clip.started);
  } else if (agentLive) {
    const clip = agentLive;
    if (clip.paused) await clip.context.resume();
    else await clip.context.suspend();
    if (clip === agentLive) reportPlayer(clip, clip.paused ? "paused" : "playing");
  }
  renderSpeaker();
};

async function listenToAgent(context) {
  const controller = new AbortController();
  speaker = {context, controller, ready: false};
  speakerMessage = "";
  renderSpeaker();
  try {
    const response = await post("agent/listen", {}, controller.signal);
    for await (const packet of speechPackets(response)) {
      if (packet.ready) {
        speaker.ready = true;
        renderSpeaker();
      } else if (packet.begin) {
        startClip(packet.begin, packet.model, packet.voice);
      } else if (agentLive && !agentLive.replay) {
        const clip = agentLive, first = clip.first;
        if (packet.pcm) clip.queue(new Int16Array(packetBytes(packet.pcm).buffer), clip.started);
        if (packet.end === clip.id) clip.finish(clip.started);
        if (packet.stop === clip.id) {
          speakerMessage = packet.failed ? "合成失败" : "已停止";
          closeClip();
        }
        if (!first && clip.first) reportPlayer(clip, "playing");
      }
    }
  } catch (error) {
    if (agentLive) reportPlayer(agentLive, "failed");
    if (!controller.signal.aborted) speakerMessage = error instanceof TypeError ? "播放连接中断" : error.message;
  } finally {
    controller.abort();
    closeClip();
    speaker = null;
    lastClip = null;
    context.close();
    renderSpeaker();
  }
}

listenHere.onclick = () => controlAgent({});
window.addEventListener("pagehide", () => speaker?.controller.abort());

const agentVoice = $("#agentVoice");
const quickReply = $("#quickReply"), replyModes = $("#replyModes");
const returnAudio = $("#returnAudio");
function selectedMode() {
  if (replyModes.querySelector(":checked").value === "message") return "message";
  return returnAudio.checked ? "both" : "speak";
}

const agentStates = {paused: "已暂停", accepted: "已接收", generating: "合成中", playing: "朗读中", stopping: "正在停止",
  stopped: "已停止", finished: "已完成", failed: "失败，请检查模型或本机音频输出"};

function renderAgent() {
  const info = state.agent;
  if (!info) return;
  const enabled = !!info.voice;
  const mcp = $("#mcpStatus");
  mcp.textContent = !connected ? "服务中断" : info.clientCount == null ? "请重启服务" :
    info.clientCount ? "已连接 · " + info.clientCount : "等待连接";
  mcp.classList.toggle("ok", connected && !!info.clientCount);
  $("#agentGrant").textContent = !connected ? "—" : enabled ? "已授权 · " + (voices.get(info.voice)?.name || info.voice) : "未授权";
  $("#agentModel").textContent = catalog[state.active]?.name || "选择模型";
  $("#agentStatus").textContent = connected ? agentStates[info.status] || "暂无任务" : "—";
  $("#agentTransport").hidden = !enabled;
  $("#noVoices").hidden = !!voices.size;
  agentVoice.disabled = !voices.size || !connected;
  const busy = ["accepted", "generating", "playing", "paused", "stopping"].includes(info.status);
  quickReply.hidden = !enabled || !info.replyMode;
  quickReply.value = info.replyMode || "speak";
  replyModes.hidden = !info.replyMode;
  const mode = selectedMode();
  $("#returnOption").hidden = $("#playHint").hidden = !info.replyMode || mode === "message";
  $("#fileHint").hidden = !info.replyMode || mode === "speak";
  $("#stopAgent").hidden = !busy;
  $("#stopAgent").disabled = info.status === "stopping";
  $("#stopAgent").lastChild.textContent = info.mode === "message" ? "停止生成" : "停止朗读";
  $("#disableAgent").hidden = !enabled;
  const unchanged = agentVoice.value === info.voice && mode === info.replyMode;
  $("#enableAgent").disabled = !connected || !agentVoice.value || unchanged;
  $("#enableAgent").textContent = enabled ? "保存更改" : "允许本次使用";
  renderSpeaker();
  if (busy && info.mode !== "message") {
    currentTrack?.audio.pause();
    if (live && !live.stopped) stopLive();
  }
}

function showAgentConfig() {
  const codex = $("#clientFormat").value === "codex";
  const command = JSON.stringify(mcpConfig.command.replaceAll("\\", "/"));
  const args = JSON.stringify(mcpConfig.args.map(arg => arg.replaceAll("\\", "/")));
  const config = "mcp_servers.dss_tts={command=" + command + ",args=" + args +
    ",startup_timeout_sec=35,tool_timeout_sec=300}";
  $("#agentConfig").textContent = codex ? "codex -c '" + config.replaceAll("'", "''") + "'" :
    JSON.stringify({mcpServers: {dss_tts: mcpConfig}}, null, 2)
      .replace(/\[\n[^]*?\n +\]/, () => JSON.stringify(mcpConfig.args));
  $("#connectHelp").textContent = codex
    ? "在项目目录的 PowerShell 7 运行，仅本次 Codex 会话生效。"
    : "在 DeepSeek Harness 等宿主中添加此配置。已有其他服务时，仅合并 dss_tts。";
  $("#copyAgent span").textContent = codex ? "复制命令" : "复制配置";
}
$("#clientFormat").onchange = showAgentConfig;
agentVoice.onchange = replyModes.onchange = returnAudio.onchange = renderAgent;
async function controlAgent(data) {
  const revisionNow = ++revision;
  $("#agentError").textContent = "";
  let context;
  try {
    if (!speaker && !data.stop && data.voice !== null && data.replyMode !== "message") {
      context = new AudioContext({latencyHint: "interactive"});
      await context.resume();
    }
    const next = await sendSettings("agent", data);
    if (revisionNow === revision) {
      applyState(next);
      if (context && next.agent.voice && !speaker) {
        listenToAgent(context);
        context = null;
      }
    }
    if (context) context.close();
  } catch (error) {
    if (context) context.close();
    quickReply.value = state.agent.replyMode;
    $("#agentError").textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
  }
}
$("#enableAgent").onclick = () => controlAgent({voice: agentVoice.value, replyMode: selectedMode()});
quickReply.onchange = async () => {
  quickReply.disabled = true;
  try { await controlAgent({replyMode: quickReply.value}); }
  finally { quickReply.disabled = false; }
};
$("#disableAgent").onclick = () => controlAgent({voice: null});
$("#stopAgent").onclick = () => controlAgent({stop: true});
$("#copyAgent").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("#agentConfig").textContent);
    $("#copyAgent span").textContent = "已复制";
  } catch { $("#copyAgent span").textContent = "请手动复制"; }
};

function draw({canvas, audio, pcm}, fraction = audio.currentTime / audio.duration) {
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

function clock(time) {
  return Math.floor(time / 60) + ":" + String(Math.floor(time % 60)).padStart(2, "0");
}

function makeTrack(key, item) {
  const name = catalog[key].name + " · " + item.name;
  const el = $("#track").content.firstElementChild.cloneNode(true);
  const find = selector => el.querySelector(selector);
  const audio = find("audio"), play = find(".play"), seek = find(".seek input");
  const save = find(".save"), error = find(".progress");
  const track = {el, key, voice: item.id, audio, play, seek, save, error, canvas: find("canvas"), status: "等待生成"};
  el.dataset.model = key;
  el.setAttribute("aria-label", name);
  find("h3").textContent = name;
  find(".variant").textContent = key === "kitten" ? "CPU" : "CPU + GPU";
  play.setAttribute("aria-label", "播放 " + name);
  seek.setAttribute("aria-label", name + " 播放进度");
  save.setAttribute("aria-label", "下载 " + name + " WAV");
  save.download = "DSS-" + item.name + "-" + key + ".wav";
  play.onclick = async () => {
    if (live?.track === track) {
      const ctx = live.context;
      if (ctx.state === "running") await ctx.suspend();
      else if (ctx.state === "suspended") await ctx.resume();
      return;
    }
    if (!audio.paused) return audio.pause();
    if (agentLive?.replay) closeClip();
    if (agentLive) return;
    try { await audio.play(); }
    catch { error.textContent = "浏览器未能播放音频，请下载 WAV 试听。"; }
  };
  track.playing = active => {
    if (el.classList.contains("playing") === active) return;
    play.querySelector("use").setAttribute("href", active ? "#pause" : "#play");
    play.setAttribute("aria-label", (active ? "暂停 " : "播放 ") + name);
    el.classList.toggle("playing", active);
  };
  audio.onplay = audio.onpause = () => { if (live?.track !== track) track.playing(!audio.paused); };
  audio.ontimeupdate = () => {
    if (live?.track === track) return;
    seek.value = audio.currentTime;
    seek.setAttribute("aria-valuetext", clock(audio.currentTime));
    find(".position").textContent = clock(audio.currentTime);
    draw(track);
  };
  seek.oninput = () => { audio.currentTime = Number(seek.value); };
  $("#tracks").append(el);
  new ResizeObserver(() => draw(track)).observe(track.canvas);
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
  voice.disabled = running || managing || !voices.size;
  $("#clone").disabled = !connected || running || managing;
  $("#stream").disabled = running;
  generate.disabled = live ? live.stopped : !connected || running || managing || !currentTrack || state.busy || !text;
  generate.classList.toggle("busy", !!live);
  generate.querySelector("use").setAttribute("href", live ? "#stop" : "#wave");
  generate.querySelector("span").textContent = live ? (live.complete ? "停止播放" : "停止生成") : running ? "合成中…" : "生成语音";
  for (const {el, lastText} of tracks.values()) {
    el.querySelector(".caption").textContent = live?.track.el !== el && lastText && lastText !== text ? "上次结果 · " + lastText : "";
  }
}

function previewVolume(pcm) {
  let energy = 0;
  for (const value of pcm) energy += value * value;
  return Math.min(1, 2068 / Math.sqrt(energy / pcm.length));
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
  audio.volume = previewVolume(pcm);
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
  [duration, live?.track === track ? live.first : null, load, elapsed, elapsed / duration].forEach((value, i) => {
    metrics[i].textContent = value === null ? "—" : value.toFixed(2) + (i < 4 ? " s" : "");
  });
  track.lastText = text;
  track.status = sample ? "本机问候样音" : "已生成 · 24 kHz";
  if (track === currentTrack && !running) notice.textContent = track.status;
  draw(track);
  update();
}

function stopLive() {
  if (!live || live.stopped) return;
  if (!live.complete) post("stop", {id: live.id}).catch(() => {});
  live.close();
}

function showLive(progress, started) {
  if (progress.stopped || progress.track !== currentTrack) return;
  const {track, first, duration, played, paused, complete, pcm} = progress;
  const waiting = first && played >= duration && !complete;
  const elapsed = ((performance.now() - started) / 1000).toFixed(1);
  const stage = !first ? "正在缓冲" : paused ? "已暂停" : waiting ? "等待下一段" : complete ? "播放中" : "边生成边播";
  const label = stage + (first ? "" : " · " + elapsed + " 秒");
  if (notice.textContent !== label) notice.textContent = label;
  track.play.disabled = !first;
  track.playing(!!first && !paused);
  track.seek.disabled = true;
  track.el.querySelector(".position").textContent = clock(played);
  track.el.querySelector(".duration").textContent = clock(duration);
  const metrics = track.el.querySelectorAll("dd");
  if (!complete && duration) metrics[0].textContent = duration.toFixed(2) + " s";
  if (first) metrics[1].textContent = first.toFixed(2) + " s";
  draw({canvas: track.canvas, pcm}, played / duration || 0);
}

async function synthesize() {
  if (live) return stopLive();
  if (generate.disabled) return;
  const text = script.value.trim();
  const track = currentTrack;
  const {el, key, error, audio, play, seek, save} = track;
  const started = performance.now();
  const metrics = [...el.querySelectorAll("dd")];
  const previous = metrics.map(entry => entry.textContent);
  const data = {model: key, voice: track.voice, text};
  let timer, received = false;
  if (agentLive?.replay) closeClip();
  running = track.generated = true;
  audio.pause();
  audio.currentTime = 0;
  error.textContent = "";
  el.setAttribute("aria-busy", "true");
  renderLibrary();
  update();
  try {
    if ($("#stream").checked) {
      live = new LiveAudio(track);
      await live.context.resume();
      if (live.stopped) return;
      update();
      metrics.forEach(entry => { entry.textContent = "—"; });
      el.querySelector(".caption").textContent = "";
      save.removeAttribute("href");
      save.setAttribute("aria-disabled", "true");
      showLive(live, started);
      timer = setInterval(() => showLive(live, started), 120);
      const response = await post("speech", {...data, stream: true, id: live.id}, live.controller.signal);
      const wav = await live.consume(response, started);
      await display(track, wav, text);
      received = true;
      showLive(live, started);
      await live.drained;
    } else {
      const tick = () => { notice.textContent = "合成中 · " + Math.floor((performance.now() - started) / 1000) + " 秒"; };
      tick();
      timer = setInterval(tick, 1000);
      await display(track, await post("speech", data), text);
      received = true;
    }
  } catch (err) {
    if (!live?.stopped) {
      const reason = err instanceof TypeError ? "本地连接中断，请检查启动窗口。" : err.message;
      error.textContent = reason + (track.lastText ? " 已保留上次结果。" : "");
      track.status = "合成失败";
    }
  } finally {
    clearInterval(timer);
    if (live) {
      if (live.stopped) track.status = received ? "播放已停止" : "生成已停止";
      live.close();
      live = null;
      track.playing(false);
      if (!received) {
        previous.forEach((value, i) => { metrics[i].textContent = value; });
        if (audio.src) {
          save.href = audio.src;
          save.removeAttribute("aria-disabled");
        }
      }
      play.disabled = seek.disabled = !track.pcm;
      seek.value = 0;
      el.querySelector(".position").textContent = "0:00";
      el.querySelector(".duration").textContent = clock(track.pcm ? track.pcm.length / 24000 : 0);
      draw(track);
    }
    el.removeAttribute("aria-busy");
    running = false;
    if (track === currentTrack) notice.textContent = track.status;
    renderLibrary();
    update();
  }
}

window.addEventListener("pagehide", stopLive);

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

function setOnline(online) {
  if (connected === online) return;
  connected = online;
  $("#online").textContent = online ? "本机服务在线" : "本机服务中断";
  $("#online").classList.toggle("ok", online);
  if (state) {
    renderAgent();
    update();
  }
}

async function monitor() {
  if (!document.hidden) {
    try {
      const current = revision;
      const response = await fetch("/api/resources", {signal: AbortSignal.timeout(5000)});
      if (!response.ok) throw new Error();
      const {cpu, threads, ram, gpu, service, state: next} = await response.json();
      setOnline(true);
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
      setOnline(false);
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
    mcpConfig = data.mcp;
    if (mcpConfig) {
      $("#clientFormat").disabled = $("#copyAgent").disabled = false;
      showAgentConfig();
    } else {
      $("#agentConfig").textContent = "请重启语音服务以使用 MCP。";
    }
    if (!data.mcp || typeof LiveAudio === "undefined" || !window.AudioContext ||
        !window.TextDecoderStream || !crypto.randomUUID) {
      $("#stream").checked = false;
      $("#liveOption").hidden = true;
    }
    const bySize = Object.entries(catalog).sort(([, a], [, b]) => a.size - b.size);
    for (const [key, model] of bySize) makeRow(key, model);
    const responseExample = await fetch("/api/example");
    if (!responseExample.ok) throw new Error();
    const example = await responseExample.json();
    if (script.value === examples[0]) script.value = example.text;
    examples[0] = example.text;
    voice.replaceChildren();
    example.voices.forEach(addVoice);
    setOnline(true);
    $("#proxy").disabled = false;
    applyState(data.state);
    monitor();
  } catch {
    $("#online").textContent = $("#mcpStatus").textContent = "未连接";
    $("#agentConfig").textContent = "暂时无法获取配置，请启动本机语音服务后刷新。";
    $("#offline").hidden = false;
    $("#live").textContent = "未连接";
  }
  update();
}
init();
