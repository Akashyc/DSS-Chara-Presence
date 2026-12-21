import { $, post, sendSettings } from "./shared.js";
import { clock, packetBytes, speechPackets } from "./stream.js";

export function createMusic(app) {
  const lyrics = $("#lyrics"), style = $("#songStyle"), score = $("#score");
  const action = $("#makeSong"), notice = $("#songNotice"), steps = $("#songSteps");
  const track = app.studio.makeTrack("yue2");
  const stages = ["load", "plan", "song", "synthesize", "decode"];
  let job, lastScore = "", stage, started;
  track.el.hidden = true;
  track.el.querySelector("dl > div:nth-child(2)").hidden = true;
  const warning = app.catalog.yue2.warning;
  $("#musicWarning").textContent = warning;
  $("#musicWarning").hidden = !warning;

  function example() {
    lyrics.value = "[Verse]\n末班车开走以后\n我们沿着河堤往回走\n你把围巾绕了两圈半\n把手藏进我的袖口\n\n[Chorus]\n慢一点走 再慢一点走\n月亮才爬上那座小楼\n这条路我走了那么久\n头一回嫌它太快到头";
    style.value = "普通话女声，咬字清晰，温暖的流行民谣，指弹木吉他和轻柔钢琴，副歌旋律舒展，94 BPM";
    score.value = "";
    update();
  }

  function update() {
    const state = app.state?.models.yue2;
    const ready = state?.status === "ready";
    const pending = ["queued", "downloading", "checking", "pausing", "cancelling"].includes(state?.status);
    $("#musicState").textContent = ready ? "已就绪" : pending ? "安装中" : "待安装";
    $("#lyricsCount").textContent = lyrics.value.length + " / 2000";
    $("#scoreMode").textContent = score.value.trim() ? "使用指定乐谱" : "自动编曲";
    lyrics.disabled = style.disabled = score.disabled = $("#songExample").disabled = !!job;
    $("#clearLyrics").disabled = !!job || !lyrics.value;
    $("#useScore").disabled = !!job || !lastScore;
    $("#clearScore").disabled = !!job || !score.value;
    action.disabled = job ? job.stopping : !app.connected || app.managing ||
      (ready && (app.running || app.state.busy || !style.value.trim() || !lyrics.value.trim()));
    action.querySelector("span").textContent = job ? (job.stopping ? "正在停止" : "停止生成") :
      ready ? "生成歌曲" : pending ? "查看安装进度" : "前往模型库";
    action.querySelector("use").setAttribute("href", job ? "#stop" : ready ? "#musicNote" : "#layers");
  }

  function library(event) {
    event.preventDefault();
    location.hash = "library";
    setTimeout(() => $("#songs .action").focus(), 0);
  }

  function tick() {
    const text = job.stopping ? "正在释放资源" : stage;
    notice.textContent = text + " · " + clock((performance.now() - started) / 1000);
  }

  async function stop() {
    if (!job || job.stopping) return;
    job.stopping = true;
    const {id, controller} = job;
    update();
    try {
      const result = await sendSettings("stop", {id}, AbortSignal.timeout(5000));
      if (!result.stopped) controller.abort();
    } catch { controller.abort(); }
  }

  async function generate(event) {
    if (job) return stop();
    if (app.state.models.yue2.status !== "ready") return library(event);
    const id = crypto.randomUUID(), controller = new AbortController();
    const request = {model: "yue2", id, style: style.value.trim(), lyrics: lyrics.value.trim(), abc: score.value.trim()};
    app.studio.pause();
    app.agent.stopReplay();
    job = {id, controller};
    started = performance.now();
    stage = "准备中";
    app.running = true;
    app.revision++;
    $("#songError").textContent = "";
    $("#songEmpty").hidden = true;
    steps.hidden = false;
    for (const step of steps.children) step.className = "";
    app.studio.update();
    app.library.render();
    tick();
    const timer = setInterval(tick, 1000);
    try {
      const response = await post("music", request, controller.signal);
      const chunks = [];
      let result;
      for await (const packet of speechPackets(response)) {
        if (packet.stage) {
          const current = stages.indexOf(packet.stage);
          Array.from(steps.children).forEach((step, i) => {
            step.className = i < current ? "done" : i === current ? "current" : "";
          });
          stage = steps.children[current].textContent + "中";
          if (packet.total) stage += " " + Math.round(100 * packet.done / packet.total) + "%";
          tick();
        }
        if (packet.wav) chunks.push(packetBytes(packet.wav));
        if (packet.elapsed) result = packet;
      }
      if (!result || !chunks.length) throw new Error("未收到完整歌曲，请检查本机服务。");
      const wav = new Response(new Blob(chunks, {type: "audio/wav"}), {headers: {
        "X-Load": result.load, "X-Synthesis": result.elapsed - result.load
      }});
      await app.studio.display(track, wav, request.lyrics);
      lastScore = result.score;
      track.el.hidden = false;
      track.save.download = "DSS-YuE2-" + id.slice(0, 8) + ".wav";
      notice.textContent = "已生成 · 用时 " + clock(result.elapsed);
      if (result.truncated) $("#songError").textContent = "已达到生成长度上限，歌曲可能未唱完。可下载当前片段或缩短歌词重试。";
    } catch (error) {
      notice.textContent = job.stopping ? "已停止生成" : "未能生成";
      if (!job.stopping) $("#songError").textContent = error instanceof TypeError ? "连接中断，请检查启动窗口。" : error.message;
      if (track.audio.src) notice.textContent += " · 保留上次结果";
    } finally {
      clearInterval(timer);
      steps.hidden = true;
      $("#songEmpty").hidden = !track.el.hidden;
      job = null;
      app.running = false;
      app.revision++;
      app.studio.update();
      app.library.render();
    }
  }

  $("#musicModel").onclick = library;
  $("#songExample").onclick = example;
  $("#clearLyrics").onclick = () => { lyrics.value = ""; update(); lyrics.focus(); };
  $("#useScore").onclick = () => { score.value = lastScore; update(); score.focus(); };
  $("#clearScore").onclick = () => { score.value = ""; update(); };
  lyrics.oninput = style.oninput = score.oninput = update;
  action.onclick = generate;
  window.addEventListener("pagehide", stop);
  example();
  return {update, pause: () => track.audio.pause()};
}
