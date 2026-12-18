import { $, post, sendSettings, voice, voices, agentVoice } from "./shared.js";
import { LiveAudio, clock, draw, packetBytes, speechPackets } from "./stream.js";

export function createAgent(app) {
  let mcpConfig, mcpName;
  const deck = $("#agentPlayer"), agentPause = $("#agentPause"), listenHere = $("#listenHere");
  let speaker, agentLive, lastClip, agentTimer;
  let speakerMessage = "";

  function renderSpeaker() {
    const info = app.state.agent;
    if (lastClip && lastClip.voice !== info.voice) lastClip = null;
    deck.hidden = !info.voice || !info.replyMode || (info.replyMode === "message" && !agentLive);
    $("#fileState").hidden = !deck.hidden;
    $("#receiver").textContent = !app.connected ? "—" : !info.voice ? "待授权" : deck.hidden ? "仅返回文件" :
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
    app.studio.pause();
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
  const quickReply = $("#quickReply"), replyModes = $("#replyModes");
  const returnAudio = $("#returnAudio");
  function selectedMode() {
    if (replyModes.querySelector(":checked").value === "message") return "message";
    return returnAudio.checked ? "both" : "speak";
  }

  const agentStates = {paused: "已暂停", accepted: "已接收", generating: "合成中", playing: "朗读中", stopping: "正在停止",
    stopped: "已停止", finished: "已完成", failed: "失败，请检查模型或本机音频输出"};

  function renderAgent() {
    const info = app.state.agent;
    if (!info) return;
    const enabled = !!info.voice;
    const mcp = $("#mcpStatus");
    mcp.textContent = !app.connected ? "服务中断" : info.clientCount == null ? "请重启服务" :
      info.clientCount ? "已连接 · " + info.clientCount : "等待连接";
    mcp.classList.toggle("ok", app.connected && !!info.clientCount);
    $("#agentGrant").textContent = !app.connected ? "—" : enabled ? "已授权 · " + (voices.get(info.voice)?.name || info.voice) : "未授权";
    $("#agentModel").textContent = app.catalog[app.state.active]?.name || "选择模型";
    $("#agentStatus").textContent = app.connected ? agentStates[info.status] || "暂无任务" : "—";
    $("#agentTransport").hidden = !enabled;
    $("#noVoices").hidden = !!voices.size;
    agentVoice.disabled = !voices.size || !app.connected;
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
    $("#enableAgent").disabled = !app.connected || !agentVoice.value || unchanged;
    $("#enableAgent").textContent = enabled ? "保存更改" : "允许本次使用";
    renderSpeaker();
    if (busy && info.mode !== "message") {
      app.studio.pause();
    }
  }

  function showAgentConfig() {
    const codex = $("#clientFormat").value === "codex";
    const command = JSON.stringify(mcpConfig.command.replaceAll("\\", "/"));
    const args = JSON.stringify(mcpConfig.args.map(arg => arg.replaceAll("\\", "/")));
    const config = "mcp_servers." + mcpName + "={command=" + command + ",args=" + args +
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
  agentVoice.onchange = replyModes.onchange = returnAudio.onchange = renderAgent;
  async function controlAgent(data) {
    const revisionNow = ++app.revision;
    $("#agentError").textContent = "";
    let context;
    try {
      if (!speaker && !data.stop && data.voice !== null && data.replyMode !== "message") {
        context = new AudioContext({latencyHint: "interactive"});
        await context.resume();
      }
      const next = await sendSettings("agent", data);
      if (revisionNow === app.revision) {
        app.applyState(next);
        if (context && next.agent.voice && !speaker) {
          listenToAgent(context);
          context = null;
        }
      }
      if (context) context.close();
    } catch (error) {
      if (context) context.close();
      quickReply.value = app.state.agent.replyMode;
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

  function onState(next) {
    if (next.agent && (app.state?.agent?.voice !== next.agent.voice || app.state?.agent?.replyMode !== next.agent.replyMode)) {
      agentVoice.value = next.agent.voice || voice.value;
      const mode = next.agent.replyMode;
      for (const radio of replyModes.elements) radio.checked = radio.value === (mode === "message" ? mode : "speak");
      returnAudio.checked = mode === "both";
      $("#agentError").textContent = "";
    }
  }

  function configure(config, name) {
    mcpConfig = config;
    mcpName = name;
    $("#clientFormat").disabled = $("#copyAgent").disabled = false;
    showAgentConfig();
  }

  function stopReplay() {
    if (agentLive?.replay) closeClip();
  }

  return {configure, onState, stopReplay, render: renderAgent, get playing() { return !!agentLive; }};
}
