import { $, post, request, sendSettings, voice, voices, notice, addVoice } from "./shared.js";
import { LiveAudio, canvasSize, clock, draw, previewVolume } from "./stream.js";

export function createStudio(app) {
  const script = $("#script"), generate = $("#generate");
  const examples = ["欢迎回来。窗边那本书，还翻在昨天那一页呢。",
    "等一下……这句再说一遍，我刚才差点笑出声。",
    "周三下午三点半，场景 B 的第 12 个镜头换成 Live2D。"];
  const exampleButtons = [...document.querySelectorAll("#examples button")];
  const tracks = new Map();
  let live = null, currentTrack = null;
  script.value = examples[0];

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

  function showTrack() {
    if (live) stopLive();
    if (currentTrack) {
      currentTrack.audio.pause();
      currentTrack.el.hidden = true;
    }
    const item = voices.get(voice.value), key = app.state.active;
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
        request("/sample/" + encodeURIComponent(item.id) + "/" + key).then(response => {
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

  const preference = "dss.voice.studio";
  function remember() {
    try { localStorage.setItem(preference, JSON.stringify({voice: voice.value, stream: $("#stream").checked})); }
    catch { /* Browser storage is optional. */ }
  }
  voice.onchange = () => { remember(); showTrack(); update(); };
  $("#stream").onchange = remember;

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
      remember();
      app.agent.render();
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

  function makeTrack(key, item) {
    const song = app.catalog[key].music;
    const name = song ? "YuE2" : app.catalog[key].name + " · " + item.name;
    const el = $("#track").content.firstElementChild.cloneNode(true);
    const find = selector => el.querySelector(selector);
    const audio = find("audio"), play = find(".play"), seek = find(".seek input");
    const save = find(".save"), error = find(".progress");
    const track = {el, key, voice: item?.id, audio, play, seek, save, error, canvas: find("canvas"), status: "等待生成"};
    el.dataset.model = key;
    el.setAttribute("aria-label", name);
    find("h3").textContent = name;
    find(".variant").textContent = song ? "48 kHz · 立体声" : key === "kitten" ? "CPU" : "CPU + GPU";
    play.setAttribute("aria-label", "播放 " + name);
    seek.setAttribute("aria-label", name + " 播放进度");
    save.setAttribute("aria-label", "下载 " + name + " WAV");
    save.download = song ? "DSS-YuE2.wav" : "DSS-" + item.name + "-" + key + ".wav";
    play.onclick = async () => {
      if (live?.track === track) {
        const ctx = live.context;
        if (ctx.state === "running") await ctx.suspend();
        else if (ctx.state === "suspended") await ctx.resume();
        return;
      }
      if (!audio.paused) return audio.pause();
      app.agent.stopReplay();
      if (app.agent.playing) return;
      if (song) pause();
      else app.music?.pause();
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
    $(song ? "#songTrack" : "#tracks").append(el);
    new ResizeObserver(() => draw(track)).observe(track.canvas);
    return track;
  }

  function update() {
    app.music?.update();
    const text = script.value.trim();
    $("#counter").textContent = script.value.length + " / 120";
    $("#clearBtn").disabled = app.running || !script.value;
    exampleButtons.forEach((button, i) => {
      button.disabled = app.running;
      button.setAttribute("aria-pressed", text === examples[i]);
    });
    script.disabled = app.running;
    voice.disabled = app.running || app.managing || !voices.size;
    $("#clone").disabled = !app.connected || app.running || app.managing;
    $("#stream").disabled = app.running;
    generate.disabled = live ? live.stopped : !app.connected || app.running || app.managing || !currentTrack || app.state.busy || !text;
    generate.classList.toggle("busy", !!live);
    generate.querySelector("use").setAttribute("href", live ? "#stop" : "#wave");
    generate.querySelector("span").textContent = live ? (live.complete ? "停止播放" : "停止生成") : app.running ? "合成中…" : "生成语音";
    for (const {el, lastText} of tracks.values()) {
      el.querySelector(".caption").textContent = live?.track.el !== el && lastText && lastText !== text ? "上次结果 · " + lastText : "";
    }
  }

  async function display(track, response, text, sample = false) {
    const {el, audio, play, save, seek} = track;
    if (!response.ok) throw new Error((await response.text()).slice(0, 150));
    const buffer = await response.arrayBuffer();
    if (sample && track.generated) return;
    // Both writers use a 44-byte header followed by interleaved PCM16.
    const view = new DataView(buffer);
    const rate = view.getUint32(24, true);
    const channels = view.getUint16(22, true);
    const song = app.catalog[track.key].music;
    if (channels !== (song ? 2 : 1) || (song && rate !== 48000) || view.getUint16(34, true) !== 16 ||
        view.getUint32(40, true) !== buffer.byteLength - 44) throw new Error("音频数据不完整，请重新生成。");
    const duration = (buffer.byteLength - 44) / (2 * channels * rate);
    const elapsed = Number(response.headers.get("X-Synthesis"));
    if (view.getUint32(0) !== 0x52494646 || !rate || !(duration > 0) || !elapsed)
      throw new Error("返回的 WAV 或计时数据不完整。");
    const pcm = new Int16Array(buffer, 44);
    // Keep only the peaks for the waveform of a full-length stereo song.
    if (song) {
      const peaks = new Uint16Array(Math.ceil(pcm.length / 1024));
      for (let i = 0; i < pcm.length; i++) {
        const bin = Math.floor(i / 1024);
        peaks[bin] = Math.max(peaks[bin], Math.abs(pcm[i]));
      }
      track.pcm = peaks;
    } else track.pcm = pcm;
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
    track.status = sample ? "本机问候样音" : song ? "歌曲已生成" : "已生成 · 24 kHz";
    if (track === currentTrack && !app.running) notice.textContent = track.status;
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
    app.agent.stopReplay();
    app.music?.pause();
    app.running = track.generated = true;
    audio.pause();
    audio.currentTime = 0;
    error.textContent = "";
    el.setAttribute("aria-busy", "true");
    app.library.render();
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
      app.running = false;
      if (track === currentTrack) notice.textContent = track.status;
      app.library.render();
      update();
    }
  }

  window.addEventListener("pagehide", stopLive);

  generate.onclick = synthesize;
  script.oninput = update;
  exampleButtons.forEach((button, i) => button.onclick = () => { script.value = examples[i]; update(); });
  $("#clearBtn").onclick = () => { script.value = ""; update(); script.focus(); };

  function load(example) {
    if (script.value === examples[0]) script.value = example.text;
    examples[0] = example.text;
    voice.replaceChildren();
    example.voices.forEach(addVoice);
    try {
      const saved = JSON.parse(localStorage.getItem(preference));
      if (voices.has(saved?.voice)) voice.value = saved.voice;
      if (!$("#liveOption").hidden && typeof saved?.stream === "boolean") $("#stream").checked = saved.stream;
    } catch { /* Use the default voice and playback mode. */ }
  }

  function pause() {
    currentTrack?.audio.pause();
    app.music?.pause();
    stopLive();
  }

  return {load, pause, showTrack, update, makeTrack, display};
}
