import { $, request, sendSettings, voices } from "./shared.js";
import { clock } from "./stream.js";

export function createMusic(app) {
  const lyrics = $("#lyrics"), style = $("#songStyle"), score = $("#score");
  const action = $("#makeSong"), notice = $("#songNotice"), steps = $("#songSteps");
  const track = app.studio.makeTrack("yue2");
  const singer = $("#singer"), model = $("#singerModel"), hint = $("#singerHint");
  const stages = ["load", "plan", "song", "synthesize", "decode", "separate", "reference", "sing", "mix"];
  let lastScore, active, started, timer;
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

  const singers = new Map();
  let singerSlot;
  function updateVoices(options, slot) {
    if (singerSlot !== undefined) singers.set(singerSlot, singer.value);
    singerSlot = slot;
    singer.replaceChildren(new Option("YuE2 原唱", ""),
      ...[...options].filter(o => o.value && !o.hidden).map(o => o.cloneNode(true)));
    const selected = singers.get(slot);
    singer.value = selected && [...singer.options].some(o => o.value === selected) ? selected : "";
  }

  function missingModel() {
    return singer.value && app.state?.models.yue2.status === "ready" ? "soulx-singer" : "yue2";
  }

  function update() {
    if (!app.state) return;
    const key = app.state.active;
    const state = app.state.models[missingModel()];
    const ready = state?.status === "ready";
    const pending = ["queued", "downloading", "checking", "pausing", "cancelling"].includes(state?.status);
    const role = singer.value;
    const online = app.catalog[key]?.online;
    model.hidden = !role;
    model.textContent = app.catalog[key]?.name || "选择语音模型";
    let issue = "";
    if (role) {
      if (!ready) issue = "需安装 " + app.catalog[missingModel()].name + "。";
      else if (!key) issue = "请先到语音室选择模型。";
      else if (online) issue = app.cloud.issue(app.state, key, role);
      else if (!voices.has(role)) issue = "当前模型需要本机音色，请更换音色或语音模型。";
    }
    hint.classList.toggle("warn", !!issue || !!(role && online));
    hint.querySelector("span").textContent = issue || (!role ? "按曲风生成原唱。选择音色可改由角色演唱。" :
      online ? "将发送最多两行歌词给 " + (app.catalog[key].provider === "moss" ? "MOSS" : "Breeze") +
        " 朗读，可能产生费用。SoulX 在本机演唱。" :
        "在本机朗读最多两行歌词，供 SoulX 演唱。");
    $("#musicState").textContent = app.state.models.yue2.status === "ready" ? "已就绪" : pending ? "安装中" : "待安装";
    $("#lyricsCount").textContent = lyrics.value.length + " / 2000";
    $("#scoreMode").textContent = score.value.trim() ? "使用指定乐谱" : "自动编曲";
    $("#clearLyrics").disabled = !lyrics.value;
    $("#useScore").disabled = !lastScore;
    $("#clearScore").disabled = !score.value;
    action.disabled = !app.connected || app.managing || (ready && (!!issue || !style.value.trim() || !lyrics.value.trim()));
    action.querySelector("span").textContent = ready ? "生成歌曲" : pending ? "查看安装进度" : "前往模型库";
    action.querySelector("use").setAttribute("href", ready ? "#musicNote" : "#layers");
  }

  function library(event) {
    event.preventDefault();
    location.hash = "library";
    setTimeout(() => app.library.focus(missingModel()), 0);
  }

  function tick() {
    const {stage, done, total} = active.progress;
    const current = stages.indexOf(stage);
    Array.from(steps.children).forEach((step, i) => {
      step.hidden = !active.voice && i >= 5;
      step.className = i < current ? "done" : i === current ? "current" : "";
    });
    const label = current < 0 ? "准备中" : steps.children[current].textContent + "中";
    notice.textContent = label + (total ? " " + Math.round(100 * done / total) + "%" : "") +
      " · " + clock((performance.now() - started) / 1000);
  }

  async function sync(jobs) {
    const songs = jobs.filter(job => job.mode === "song" && !job.project);
    const latest = songs.at(-1);
    if (!latest) return;
    const ready = songs.findLast(job => job.download);
    const running = songs.find(job => job.generating);
    if (running?.id !== active?.id) {
      clearInterval(timer);
      if (running) {
        started = performance.now();
        timer = setInterval(tick, 1000);
      }
    }
    active = running;
    steps.hidden = !running;
    if (running) tick();
    else if (latest.status === "queued") notice.textContent = latest.wait === "memory" ? "等待显存" : "已排队";
    else if (latest.download) notice.textContent = "已生成 · 用时 " + clock(latest.elapsed);
    else notice.textContent = (latest.error ? "生成失败" : "已停止") + (ready ? " · 已保留上次结果" : "");
    $("#songError").textContent = latest.error ||
      (latest.truncated ? "歌曲达到生成长度上限，可能未唱完。可下载当前片段或缩短歌词重试。" : "");
    $("#songEmpty").hidden = !!running || !!ready;
    if (ready) {
      lastScore = ready.score && ready.id;
      await app.studio.restore(track, ready);
      track.el.hidden = !track.audio.src;
    }
    update();
  }

  async function generate(event) {
    if (app.state.models[missingModel()].status !== "ready") return library(event);
    $("#songError").textContent = "";
    try {
      await sendSettings("music", {model: "yue2", style: style.value.trim(), lyrics: lyrics.value.trim(),
        abc: score.value.trim(), singer: singer.value || undefined, voiceModel: singer.value ? app.state.active : undefined});
      if (!active) notice.textContent = "已加入任务列表";
    } catch (error) {
      $("#songError").textContent = error instanceof TypeError ? "连接中断，请检查启动窗口。" : error.message;
    }
  }

  $("#musicModel").onclick = library;
  $("#songExample").onclick = example;
  $("#clearLyrics").onclick = () => { lyrics.value = ""; update(); lyrics.focus(); };
  $("#useScore").onclick = async () => {
    try {
      const response = await request("/api/score/" + lastScore);
      if (!response.ok) throw new Error();
      score.value = await response.text();
      update();
      score.focus();
    } catch { $("#songError").textContent = "未能载入这首歌的乐谱，请在任务记录里下载。"; }
  };
  $("#clearScore").onclick = () => { score.value = ""; update(); };
  lyrics.oninput = style.oninput = score.oninput = update;
  singer.onchange = update;
  action.onclick = generate;
  example();
  return {update, updateVoices, sync, track, pause: () => track.audio.pause()};
}
