import { $, post, sendSettings, voices, agentVoice } from "./shared.js";
import { LiveAudio, clock, draw, packetBytes, speechPackets } from "./stream.js";

export function createAgent(app) {
  let mcpConfig, mcpName, autoRule;
  const deck = $("#agentPlayer"), agentPause = $("#agentPause"), listenHere = $("#listenHere");
  let speaker, agentLive, lastClip, agentTimer;
  let speakerMessage = "";
  const host = $("#agentHost"), model = $("#profileModel");
  const drafts = new Map();
  const hostName = key => key === "*" ? "通用设置" : key;
  const voiceName = key => voices.get(key)?.name || key || "未选择音色";
  const needsPlayer = info => Object.values(info.profiles).some(p => p.voice && p.replyMode !== "message");

  function profile(info, key = host.value) {
    return Object.hasOwn(info.profiles, key) ? info.profiles[key] : info.profiles["*"];
  }

  function renderSpeaker() {
    const info = app.state.agent;
    if (lastClip && (!info.authorized || lastClip.voice !== profile(info, lastClip.host).voice)) lastClip = null;
    const clip = agentLive || lastClip;
    deck.hidden = !info.authorized || (!needsPlayer(info) && !clip);
    $("#fileState").hidden = !deck.hidden;
    $("#receiver").textContent = !app.connected ? "—" : !info.authorized ? "待授权" : deck.hidden ? "仅返回文件" :
      speaker?.ready ? "本页接收" : speaker ? "正在连接" : info.connected ? "其他页面接收" : "未连接";
    const source = clip?.host || (info.mode === "message" && info.jobHost) || host.value;
    const label = hostName(source) + " · " + voiceName(clip?.voice || profile(info, source).voice);
    if (deck.hidden) {
      $("#fileState").textContent = label + (info.mode === "message" ? " · " + agentStates[info.status] : "");
      return;
    }
    $("#agentLabel").textContent = clip ? label : "Agent 播放器";
    listenHere.hidden = !!speaker;
    listenHere.disabled = info.connected && !!info.mode && ["playing", "generating", "paused"].includes(info.status);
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

  function startClip(id, key, voiceId, source, replay = false) {
    closeClip();
    if (!replay) lastClip = null;
    speakerMessage = "";
    app.studio.pause();
    const context = speaker.context;
    const clip = agentLive = new LiveAudio({key}, context);
    Object.assign(clip, {id, voice: voiceId, host: source, replay, started: performance.now()});
    if (context.state === "suspended") context.resume();
    clip.drained.then(() => { if (clip === agentLive) closeClip(true); });
    agentTimer = setInterval(renderSpeaker, 150);
    renderSpeaker();
    return clip;
  }

  agentPause.onclick = async () => {
    if (!speaker) return;
    if (!agentLive && lastClip) {
      const clip = startClip("", lastClip.track.key, lastClip.voice, lastClip.host, true);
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
          startClip(packet.begin, packet.model, packet.voice, packet.host);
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
  const quickReply = $("#quickReply"), replyModes = $("#replyModes");
  const returnAudio = $("#returnAudio");
  const autoMode = $("#autoMode");
  const frequency = {interval: $("#autoEvery"), probability: $("#autoChance"), content: $("#autoLevel")};
  const preference = "dss.voice.agentHost";

  function selectedAuto() {
    const mode = autoMode.value, input = frequency[mode];
    return {mode, value: input ? Number(input.value) : 0};
  }

  function showAuto() {
    const {mode, value} = selectedAuto();
    frequency.interval.parentElement.hidden = mode !== "interval";
    frequency.probability.parentElement.hidden = mode !== "probability";
    frequency.content.hidden = mode !== "content";
    $("#autoHint").textContent = {
      off: "只有明确要求朗读或发语音时才开口。",
      interval: "只统计 Agent 主动提交的回复。共享连接的 Codex 按会话计次，其他宿主按连接计次。",
      probability: "每次独立决定，0% 不主动说，100% 每次都说。",
      content: ["只在闲聊和表达关心时开口。", "朗读闲聊和简短问答，工作汇报只发文字。", "闲聊、简短问答和工作结论都用语音回复。"][value - 1],
    }[mode];
  }

  function restoreAuto(auto) {
    if (auto && (auto.mode === "off" || Object.hasOwn(frequency, auto.mode))) {
      autoMode.value = auto.mode;
      if (frequency[auto.mode]) frequency[auto.mode].value = auto.value;
    }
    showAuto();
  }

  function selectedMode() {
    if (replyModes.querySelector(":checked").value === "message") return "message";
    return returnAudio.checked ? "both" : "speak";
  }

  const agentStates = {paused: "已暂停", accepted: "已接收", generating: "合成中", playing: "朗读中", stopping: "正在停止",
    stopped: "已停止", finished: "已完成", failed: "失败，请检查模型或本机音频输出"};

  const clientsDialog = $("#clientsDialog"), clientList = $("#clientList"), clientNotice = $("#clientNotice");
  let managingClient = false;
  $("#manageClients").onclick = () => {
    clientNotice.textContent = "";
    renderClients(app.state.agent.clients);
    clientsDialog.showModal();
  };

  function clientLabel(client) {
    return client.pid ? "MCP 进程 " + client.pid : "连接 " + client.id.slice(0, 8);
  }

  function confirmDelete(client) {
    if (managingClient) return;
    const dialog = $("#confirmDialog");
    $("#confirmTitle").textContent = "删除这条连接？";
    $("#confirmMessage").textContent = client.host + " · " + clientLabel(client) +
      " 将停止使用语音并从列表移除。需在宿主重新连接 MCP 才能再次接入，宿主配置会保留。";
    $("#filePreview").hidden = true;
    $("#confirmAction").textContent = "确认删除";
    $("#confirmAction").onclick = () => { dialog.close(); updateClient(client, "delete"); };
    dialog.showModal();
  }

  async function updateClient(client, action) {
    if (managingClient) return;
    const revision = ++app.revision;
    managingClient = true;
    clientList.setAttribute("aria-busy", "true");
    clientNotice.textContent = "";
    clientNotice.classList.remove("error");
    try {
      const next = await sendSettings("agent/connection", {id: client.id, action, confirm: action === "delete"});
      if (revision === app.revision) app.applyState(next);
      clientNotice.textContent = client.host + " · " + clientLabel(client) +
        ({disconnect: " 已断开。", resume: " 已恢复。", delete: " 已删除。"})[action];
    } catch (error) {
      clientNotice.classList.add("error");
      clientNotice.textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
    } finally {
      managingClient = false;
      clientList.removeAttribute("aria-busy");
    }
  }

  function renderClients(clients) {
    const offline = !app.connected;
    if (clientList.inert !== offline) {
      clientList.inert = offline;
      clientNotice.classList.toggle("error", offline);
      clientNotice.textContent = offline ? "本机服务中断，正在重新连接。" : "";
    }
    $("#clientsEmpty").hidden = !!clients.length;
    $("#clientsHint").hidden = !clients.length;
    for (const row of [...clientList.children]) {
      if (clients.some(c => c.id === row.dataset.id)) continue;
      if (row.contains(document.activeElement)) clientsDialog.querySelector(".close").focus();
      row.remove();
    }
    for (const client of clients) {
      let row = clientList.querySelector('[data-id="' + client.id + '"]');
      if (!row) {
        row = $("#clientTemplate").content.firstElementChild.cloneNode(true);
        row.dataset.id = client.id;
        clientList.append(row);
      }
      const label = clientLabel(client), state = row.querySelector("span");
      row.querySelector("strong").textContent = client.host;
      state.textContent = client.disconnected ? "已断开" : client.active ? "语音使用中" : "已连接";
      state.classList.toggle("ok", !client.disconnected);
      const time = new Date(client.since * 1000).toLocaleTimeString("zh-CN", {hour12: false});
      const shared = client.sessions > 1 ? " · " + client.sessions + " 个会话共享" :
        client.sessions === 1 ? " · 1 个会话" :
        client.host === "Codex" && client.sessions == null ? " · 重连后可尝试共享" : "";
      row.querySelector("small").textContent = label + " · " + time + " 接入" + shared +
        (client.supportsAuto ? "" : " · 需重连以启用自动语音");
      const toggle = row.querySelector(".outline"), remove = row.querySelector(".destructive");
      toggle.textContent = client.disconnected ? "恢复" : "断开";
      for (const button of [toggle, remove]) button.setAttribute("aria-label", button.textContent + " " + client.host + " " + label);
      toggle.onclick = () => updateClient(client, client.disconnected ? "resume" : "disconnect");
      remove.onclick = () => confirmDelete(client);
    }
  }

  function renderAgent() {
    const info = app.state.agent;
    if (!info) return;
    const enabled = info.authorized, current = profile(info);
    const mcp = $("#mcpStatus"), clients = info.clients || [];
    $("#manageClients").disabled = !app.connected || !info.clients;
    mcp.textContent = !app.connected ? "服务中断" : !info.clients ? "请重启服务" :
      info.clientCount ? "已连接 · " + info.clientCount : clients.length ? "已断开 · " + clients.length : "等待连接";
    mcp.classList.toggle("ok", app.connected && !!info.clientCount);
    const hosts = new Map();
    for (const client of clients) {
      if (!client.disconnected) hosts.set(client.host, (hosts.get(client.host) || 0) + 1);
    }
    $("#clientHosts").textContent = app.connected ?
      [...hosts].map(([name, count]) => count > 1 ? name + " × " + count : name).join("、") : "";
    if (clientsDialog.open) renderClients(clients);
    const active = current.model || app.state.active;
    $("#agentGrant").textContent = !app.connected ? "—" : enabled ? "已授权 · 全部宿主" : "未授权";
    $("#profileVoice").textContent = hostName(host.value) + " · " + voiceName(current.voice);
    $("#agentModel").textContent = active ? app.catalog[active].name +
      (app.state.models[active]?.status === "ready" ? "" : "（未安装）") : "选择模型";
    $("#agentStatus").textContent = app.connected ? (info.jobHost ? info.jobHost + " · " : "") +
      (agentStates[info.status] || "暂无任务") : "—";
    $("#agentTransport").hidden = !enabled;
    $("#noVoices").hidden = !!voices.size;
    host.disabled = model.disabled = !app.connected;
    agentVoice.disabled = !voices.size || !app.connected;
    const busy = ["accepted", "generating", "playing", "paused", "stopping"].includes(info.status);
    quickReply.hidden = !enabled;
    $("#quickHost").textContent = hostName(host.value);
    quickReply.value = current.replyMode;
    quickReply.title = "更改 " + hostName(host.value) + " 的回复方式";
    quickReply.setAttribute("aria-label", quickReply.title);
    const mode = selectedMode();
    $("#returnOption").hidden = $("#playHint").hidden = mode === "message";
    $("#fileHint").hidden = mode === "speak";
    $("#stopAgent").hidden = !busy;
    $("#stopAgent").disabled = info.status === "stopping";
    $("#stopAgent").lastChild.textContent = info.mode === "message" ? "停止生成" : "停止朗读";
    $("#disableAgent").hidden = !enabled;
    $("#enableAgent").hidden = enabled;
    $("#saveProfile").className = enabled ? "primary" : "outline";
    const auto = selectedAuto();
    const outdated = info.clientCount - info.autoClientCount;
    const reminder = $("#autoReconnect");
    reminder.hidden = !app.connected || auto.mode === "off" || !outdated;
    if (!reminder.hidden) reminder.textContent = `${outdated} 个连接还没有自动语音工具，请在对应的 Agent 中重新连接 MCP。`;
    const issue = voices.size && !voices.has(agentVoice.value) ? "原音色不可用，请重新选择音色。" :
      model.value && app.state.models[model.value]?.status !== "ready" ? "这个模型尚未安装，请重新选择或到模型库安装。" : "";
    $("#profileIssue").hidden = !issue;
    $("#profileIssue").textContent = issue;
    const dirty = drafts.has(host.value);
    const inherited = !Object.hasOwn(info.profiles, host.value);
    const status = $("#profileStatus");
    status.textContent = dirty ? "有未保存的更改" : inherited ? "沿用通用设置" : "已保存";
    status.classList.toggle("pending", dirty);
    const unavailable = !app.connected || !agentVoice.value || !!issue;
    $("#saveProfile").disabled = unavailable || (!dirty && !inherited);
    $("#enableAgent").disabled = unavailable;
    quickReply.disabled = unavailable || dirty;
    renderSpeaker();
    if (busy && info.mode !== "message") {
      app.studio.pause();
    }
  }

  function showAgentConfig() {
    if ($("#clientFormat").value === "rule") {
      $("#agentConfig").textContent = autoRule;
      $("#connectHelp").textContent = "若 Agent 没有主动发语音，请重新连接 MCP，再把这段规则发到当前对话。";
      $("#copyAgent span").textContent = "复制规则";
      return;
    }
    const codex = $("#clientFormat").value === "codex";
    const command = JSON.stringify(mcpConfig.command.replaceAll("\\", "/"));
    const args = JSON.stringify(mcpConfig.args.map(arg => arg.replaceAll("\\", "/")));
    const cwd = JSON.stringify(mcpConfig.cwd.replaceAll("\\", "/"));
    const config = "mcp_servers." + mcpName + "={command=" + command + ",args=" + args + ",cwd=" + cwd +
      ",startup_timeout_sec=35,tool_timeout_sec=300}";
    $("#agentConfig").textContent = codex ? "codex -c '" + config.replaceAll("'", "''") + "'" :
      JSON.stringify({mcpServers: {[mcpName]: mcpConfig}}, null, 2)
        .replace(/\[\n[^]*?\n +\]/, () => JSON.stringify(mcpConfig.args));
    $("#connectHelp").textContent = codex
      ? "在项目目录的 PowerShell 7 运行，仅本次 Codex 会话生效。"
      : "在 DeepSeek Harness 等宿主中添加此配置。已有其他服务时，仅合并 " + mcpName + "。";
    $("#copyAgent span").textContent = codex ? "复制命令" : "复制配置";
  }
  $("#clientFormat").onchange = showAgentConfig;
  function readEditor() {
    return {voice: agentVoice.value, model: model.value || null, replyMode: selectedMode(), autoReply: selectedAuto()};
  }

  function fillEditor(next) {
    const value = drafts.get(host.value) || profile(next.agent);
    agentVoice.value = value.voice || voices.keys().next().value || "";
    const choices = [new Option("跟随语音室", "")];
    const entries = Object.entries(app.catalog).sort(([, a], [, b]) => a.size - b.size);
    for (const [key, item] of entries) {
      if (item.music) continue;
      const ready = next.models[key]?.status === "ready";
      if (!ready && key !== value.model) continue;
      const option = new Option(item.name + (ready ? "" : "（未安装）"), key);
      option.disabled = !ready;
      choices.push(option);
    }
    model.replaceChildren(...choices);
    model.value = value.model || "";
    for (const radio of replyModes.elements) radio.checked = radio.value === (value.replyMode === "message" ? "message" : "speak");
    returnAudio.checked = value.replyMode === "both";
    restoreAuto(value.autoReply);
    $("#agentError").textContent = "";
  }

  function edit() {
    const draft = readEditor(), saved = profile(app.state.agent);
    if (draft.voice === saved.voice && draft.model === saved.model && draft.replyMode === saved.replyMode &&
        draft.autoReply.mode === saved.autoReply.mode && draft.autoReply.value === saved.autoReply.value) {
      drafts.delete(host.value);
    } else {
      drafts.set(host.value, draft);
    }
    showAuto();
    renderAgent();
  }
  $("#autoReply").oninput = agentVoice.onchange = model.onchange = replyModes.onchange = returnAudio.onchange = edit;
  host.onchange = () => {
    try { localStorage.setItem(preference, host.value); } catch { /* Browser storage is optional. */ }
    fillEditor(app.state);
    renderAgent();
  };

  async function controlAgent(data) {
    const revisionNow = ++app.revision;
    $("#agentError").textContent = "";
    let context;
    try {
      if (!speaker && !data.stop && data.voice !== null && (app.state.agent.authorized || data.authorize) &&
          (data.replyMode !== "message" || needsPlayer(app.state.agent))) {
        context = new AudioContext({latencyHint: "interactive"});
        await context.resume();
      }
      const next = await sendSettings("agent", data);
      if (data.host && data.voice) drafts.delete(data.host);
      if (revisionNow === app.revision) {
        app.applyState(next);
        if (context && next.agent.authorized && needsPlayer(next.agent) && !speaker) {
          listenToAgent(context);
          context = null;
        }
      }
    } catch (error) {
      quickReply.value = profile(app.state.agent).replyMode;
      $("#agentError").textContent = error instanceof TypeError ? "本机连接中断，请检查启动窗口。" : error.message;
    } finally {
      if (context) context.close();
    }
  }
  function saveProfile(authorize) {
    const input = frequency[autoMode.value];
    if (input && !input.reportValidity()) return;
    controlAgent({host: host.value, ...readEditor(), authorize});
  }
  $("#saveProfile").onclick = () => saveProfile(false);
  $("#enableAgent").onclick = () => saveProfile(true);
  quickReply.onchange = async () => {
    quickReply.disabled = true;
    try { await controlAgent({host: host.value, replyMode: quickReply.value}); }
    finally { renderAgent(); }
  };
  $("#disableAgent").onclick = () => controlAgent({voice: null});
  $("#stopAgent").onclick = () => controlAgent({stop: true});
  $("#copyAgent").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("#agentConfig").textContent);
      $("#copyAgent span").textContent = "已复制";
    } catch { $("#copyAgent span").textContent = "请手动复制"; }
  };

  function onState(next) {
    const previous = app.state;
    const info = next.agent;
    const previousHost = host.value;
    if (JSON.stringify(previous?.agent.hosts) !== JSON.stringify(info.hosts)) {
      let key = host.value;
      if (!key) {
        try { key = localStorage.getItem(preference); } catch { /* Use the first connected host. */ }
      }
      host.replaceChildren(...info.hosts.map(name => new Option(hostName(name), name)));
      host.value = info.hosts.includes(key) ? key : info.clients.find(c => !c.disconnected)?.host || info.hosts[0];
    }
    if (!previous || previousHost !== host.value || JSON.stringify(profile(previous.agent)) !== JSON.stringify(profile(info)) ||
        Object.keys(next.models).some(key => next.models[key].status !== previous.models[key]?.status)) {
      fillEditor(next);
    }
    if (!info.authorized) speaker?.controller.abort();
  }

  function configure(config, name, rule) {
    mcpConfig = config;
    mcpName = name;
    autoRule = rule;
    $("#autoReply").hidden = $("#clientFormat option[value=rule]").hidden = !rule;
    $("#clientFormat").disabled = $("#copyAgent").disabled = false;
    showAgentConfig();
  }

  function stopReplay() {
    if (agentLive?.replay) closeClip();
  }

  return {configure, onState, stopReplay, render: renderAgent, get playing() { return !!agentLive; }};
}
