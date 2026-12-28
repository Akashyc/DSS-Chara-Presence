import { $, post, request, sendSettings, voice, voices } from "./shared.js";

export function createVoiceSync(app, language) {
  const dialog = $("#syncDialog"), consent = $("#syncConsent"), lang = $("#syncLanguage");
  const reference = $("#syncReference"), audio = $("#syncAudio"), status = $("#syncStatus");
  const preview = $("#syncPreview"), save = $("#syncSave"), later = $("#syncLater");
  let controller, role, model, sample, jobId, busy;

  function pending(id) {
    return app.tasks.jobs.findLast(j => j.mode === "clone" && j.voice === id && !j.clone.submitted &&
      j.clone.account === app.state.online.account && (j.active || j.download));
  }

  function fail(error) {
    status.classList.add("error");
    status.textContent = error instanceof TypeError ? "连接中断，请先核对任务列表和已有音色。" : error.message;
  }

  async function loadAudio(player, response, signal) {
    if (!response.ok) throw new Error((await response.text()).slice(0, 150));
    const blob = await response.blob();
    signal.throwIfAborted();
    player.src = URL.createObjectURL(blob);
  }

  function onJobs() {
    if (!app.state) return;
    $("#syncOnline").textContent = pending(voice.value) ? "查看克隆预览" : "同步到 Breeze";
    if (!dialog.open || !jobId || busy || !save.hidden) return;
    const job = app.tasks.jobs.find(j => j.id === jobId);
    if (!job || job.active) {
      status.textContent = job?.generating ? "正在生成克隆预览，稍后可回来试听。" : "已加入任务列表，等待生成预览。";
    } else if (!job.download) {
      fail(new Error(job.error || "预览已停止，已提交的请求仍可能计费。"));
    } else {
      const {units, verification, language: code} = job.clone;
      $("#syncUsage").textContent = language(code) + (units == null ? " · 以平台结算为准" : " · " + units / 10 + " 积分");
      $("#syncResult").hidden = save.hidden = false;
      save.disabled = true;
      status.textContent = verification ? "Breeze 要求验证声音，请在平台完成验证后选择个人音色。" : "试听满意后，可保存到当前 Breeze 账户的个人音色中。";
      const {signal} = controller;
      request("/api/result/" + jobId, {signal}).then(response => loadAudio(audio, response, signal))
        .then(() => { save.disabled = verification; })
        .catch(error => { if (!signal.aborted) fail(error); });
    }
  }

  async function open(key) {
    const c = app.state.online, item = voices.get(voice.value);
    if (!item || !c.models?.[key]) return;
    app.studio.pause();
    controller = new AbortController();
    const {signal} = controller;
    role = item.id;
    reference.dataset.voice = audio.dataset.voice = role;
    model = key;
    sample = "";
    jobId = pending(role)?.id;
    $("#syncRole").textContent = item.name + " · 当前凭据 …" + c.account;
    $("#syncDuration").textContent = item.seconds.toFixed(2) + " 秒";
    $("#syncSetup").hidden = preview.hidden = !!jobId;
    $("#syncResult").hidden = save.hidden = preview.disabled = true;
    $("#syncSlots").textContent = "";
    consent.checked = false;
    lang.replaceChildren(...c.models[key].map(code => new Option(language(code), code)));
    if (c.models[key].includes("zh")) lang.value = "zh";
    status.classList.remove("error");
    status.textContent = "正在读取本机录音…";
    dialog.showModal();
    try {
      const source = await post("online", {action: "source", voice: role}, signal);
      await loadAudio(reference, source, signal);
      if (jobId) return onJobs();
      status.textContent = "正在核对个人音色名额…";
      const response = await request("/api/online/voices?page=1&type=personal", {signal});
      if (!response.ok) throw new Error((await response.text()).slice(0, 150));
      const data = await response.json();
      signal.throwIfAborted();
      $("#syncSlots").textContent = "个人音色已用 " + data.total + " / " + c.slots + " · 账户 " + c.balance + " 积分";
      if (data.total >= c.slots) throw new Error("个人音色名额已满，可直接选择已有音色。");
      if (!c.balance || c.remaining === 0) throw new Error("账户余额或密钥额度不足。");
      status.textContent = Object.values(data.voices).some(v => v.name === item.name) ?
        "账户已有同名音色。可先切换至在线模型选择已有音色，避免重复扣费。" : "";
      sample = source.headers.get("X-DSS-Sample");
      consent.onchange();
    } catch (error) { if (!signal.aborted) fail(error); }
  }

  consent.onchange = () => { preview.disabled = !sample || !consent.checked || busy; };
  reference.onplay = () => audio.pause();
  audio.onplay = () => reference.pause();
  later.onclick = () => dialog.close();
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
  dialog.onclose = () => {
    controller.abort();
    for (const player of [reference, audio]) {
      player.pause();
      URL.revokeObjectURL(player.src);
      player.removeAttribute("src");
      player.load();
    }
  };

  async function submit(data) {
    if (busy) return;
    busy = consent.disabled = lang.disabled = later.disabled = $("#syncDialog .close").disabled = true;
    save.disabled = preview.disabled = true;
    status.classList.remove("error");
    status.textContent = jobId ? "正在保存到 Breeze…" : "正在提交预览任务…";
    app.revision++;
    try {
      const result = await sendSettings("online", data);
      if (jobId) {
        app.applyState(result);
        dialog.close();
      } else {
        jobId = result.id;
        $("#syncSetup").hidden = preview.hidden = true;
      }
    } catch (error) {
      fail(error);
    } finally {
      app.revision++;
      busy = consent.disabled = lang.disabled = later.disabled = $("#syncDialog .close").disabled = false;
      onJobs();
    }
  }
  preview.onclick = () => submit({action: "clone", model, voice: role, sample, language: lang.value, authorized: consent.checked});
  save.onclick = () => submit({action: "saveClone", id: jobId, confirmed: true});
  return {pending, open, onJobs};
}
