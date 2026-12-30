import { $, request, sendSettings, voice, voices, language, voiceSlot, fillVoices } from "./shared.js";
import { createVoiceSync } from "./voice-sync.js";
import { createMossOnline, mossIssue } from "./moss-online.js";

const amount = number => number.toLocaleString("zh-CN", {maximumFractionDigits: 3});

function modelButtons(app, panel, slot) {
  const actions = new Map();
  for (const [key, model] of Object.entries(app.catalog)) {
    if (voiceSlot(model) !== slot) continue;
    const button = document.createElement("button");
    button.className = "outline";
    button.onclick = () => app.library.select(key);
    panel.append(button);
    actions.set(key, button);
  }
  const studioLink = document.createElement("a");
  studioLink.href = "#studio";
  studioLink.textContent = "去语音室选择音色";
  panel.append(studioLink);
  return (connected, waiting) => {
    panel.hidden = !connected;
    for (const [key, button] of actions) {
      const selected = key === app.state.active;
      const available = app.state.models[key]?.status === "ready";
      button.textContent = app.catalog[key].name + (!available ? " · 不可用" : selected ? " · 使用中" : "");
      button.setAttribute("aria-pressed", selected);
      button.disabled = waiting || app.managing || selected || !available;
    }
    studioLink.hidden = !actions.has(app.state.active);
  };
}

export function createOnline(app, doubleUnits) {
  const settings = $("#cloudDialog"), picker = $("#pickerDialog");
  const message = $("#cloudMessage"), feedback = $("#pickerMessage");
  const official = $("#officialVoice"), lang = $("#cloudLanguage");
  const catalog = $("#voiceCatalog"), sync = createVoiceSync(app, language);
  const page = $("#voicePage"), prev = $("#voicePrev"), next = $("#voiceNext");
  const keyword = $("#voiceKeyword"), find = $("#findVoice");
  const extra = new RegExp(doubleUnits, "gu");
  const showBreeze = modelButtons(app, $("#cloudModels"), "onlineVoice");
  const showMoss = createMossOnline(app, modelButtons(app, $("#mossModels"), "mossVoice"));
  let busy = false, pickerModel, target, pageRequest, currentPage = 0;
  let mossPicker = false, cursors = [];
  let loading = false, catalogError = "";

  function summary(c) {
    if (!c.account) return "";
    return "账户 " + amount(c.balance) + " 积分" +
      (c.remaining == null ? "" : " · 密钥剩余 " + amount(c.remaining) + " 积分") +
      (c.pending ? " · 有待结算用量" : "");
  }

  function refreshNotice(c) {
    if (!c.connected) return "";
    const count = Object.values(c.voices || {}).filter(item => item.unverified).length;
    return [c.usage === null && "用量未更新", count && count + " 个音色暂未核验"].filter(Boolean).join("，");
  }

  function render() {
    showMoss();
    const c = app.state.online;
    const waiting = busy || c.busy || !app.connected;
    const exhausted = c.balance === 0 || c.remaining === 0;
    const status = $("#cloudStatus");
    status.textContent = c.busy ? "正在连接" : c.connected ? (exhausted ? "已连接 · 额度不足" : "已连接") :
      c.enabled ? "连接不可用" : c.account ? "已测试 · 未启用" : "未启用";
    status.classList.toggle("ok", c.connected && !exhausted);
    $("#cloudSummary").textContent = c.error || [summary(c), refreshNotice(c)].filter(Boolean).join(" · ") ||
      "使用 Breeze 账户积分，无需下载模型或导入录音。";
    $("#cloudSettings").disabled = !app.connected;
    showBreeze(c.connected, waiting);
    $("#creditDetails").hidden = !c.account;
    if (c.account) {
      $("#cloudAccount").textContent = "…" + c.account;
      $("#cloudBalance").textContent = amount(c.balance);
      $("#cloudRemaining").textContent = c.remaining == null ? "平台未设限" : amount(c.remaining);
      $("#cloudUsageRow").hidden = c.usage === undefined;
      $("#cloudUsage").textContent = c.usage == null ? "用量未更新" : amount(c.usage) + " 积分";
      $("#cloudTerms").textContent = (c.commercial ? "账户支持商用" : "账户不含商用权益") +
        " · " + Object.keys(c.models).length + " 款可用模型。平台结算可能延迟。";
    }
    $("#testCloud").disabled = waiting;
    $("#testCloud").textContent = c.busy ? "正在核对账户…" : c.connected ? "刷新用量和音色" : c.enabled ? "重新连接" : "测试连接";
    $("#disableCloud").hidden = !c.enabled;
    $("#disableCloud").disabled = waiting;
    $("#enableCloud").hidden = c.connected;
    $("#enableCloud").disabled = waiting || !c.account || !Object.keys(c.models).length;
  }

  async function ensureCatalog() {
    const c = app.state.online;
    if (!c.connected || c.busy || !c.voices || c.catalogLoaded || loading || catalogError || !app.connected) return;
    loading = true;
    const revision = app.revision;
    try {
      const next = await sendSettings("online", {action: "catalog"});
      if (revision === app.revision && app.state.online.account === c.account && app.state.online.connected && !app.managing) {
        app.applyState({...app.state, online: next.online});
      }
    } catch (error) {
      if (app.state.online.account !== c.account || !app.state.online.connected) return;
      catalogError = error instanceof TypeError ? "在线音色读取失败，请在模型库刷新。" : error.message;
      app.studio.update();
      app.agent.render();
    } finally {
      loading = false;
    }
  }

  async function configure(action) {
    if (busy) return;
    busy = true;
    app.revision++;
    render();
    const output = message;
    output.classList.remove("error");
    output.textContent = {test: "正在核对平台信息…", refresh: "正在刷新用量和音色…", enable: "正在核对账户和用量…",
      disable: "正在停用…"}[action];
    try {
      const next = await sendSettings("online", {action});
      catalogError = "";
      app.applyState(next);
      const c = next.online;
      if (action === "test" || action === "refresh") {
        const notice = refreshNotice(c);
        output.textContent = c.error || (!Object.keys(c.models).length ? "账户暂无支持的模型。" :
          c.balance === 0 || c.remaining === 0 ? "已连接，额度不足。" :
          notice ? "已连接，" + notice + "。请稍后刷新。" : "连接正常，未生成语音。");
      } else {
        settings.close();
        $("#libraryStatus").textContent = action === "disable" ? "已停用在线合成，Windows 凭据和音色选择仍保留。" :
          "已启用 Breeze 在线。选择在线模型后可直接使用个人或官方音色。";
      }
    } catch (error) {
      output.classList.add("error");
      output.textContent = error instanceof TypeError ? "本机服务中断，请检查启动窗口。" : error.message;
    } finally {
      app.revision++;
      busy = false;
      render();
      app.studio.update();
    }
  }

  $("#cloudSettings").onclick = () => {
    const c = app.state.online;
    $("#cloudGuide").open = !c.account;
    if (!busy) {
      message.textContent = c.error || refreshNotice(c);
      message.classList.toggle("error", !!c.error);
    }
    settings.showModal();
  };
  $("#testCloud").onclick = () => configure(app.state.online.enabled ? "refresh" : "test");
  $("#enableCloud").onclick = () => configure("enable");
  $("#disableCloud").onclick = () => configure("disable");

  function onlineModel() {
    return voiceSlot(app.catalog[app.state.active]) === "onlineVoice" ? app.state.active : Object.keys(app.state.online.models || {})[0];
  }

  function issue(state, model, id) {
    if (voiceSlot(app.catalog[model]) === "mossVoice") return mossIssue(state, model, id);
    const c = state.online;
    if (!c.voices) return "语音服务版本已更新，请在当前任务结束后重启语音室。";
    if (!c.connected) return c.error || "请到模型库连接 Breeze 在线。";
    if (!c.models[model]) return "当前账户不支持这款模型，请切换模型。";
    const item = c.voices[id];
    if (!item) return catalogError || (loading && !c.catalogLoaded && !Object.keys(c.voices).length ?
      "正在读取在线音色…" : "请选择在线音色。");
    if (item.unverified) return "该音色暂未核验，请在模型库刷新用量和音色。";
    if (!c.models[model].includes(item.language)) return "当前模型不支持所选语言，请在「更多在线音色与语言」中更改朗读语言。";
    return "";
  }

  function preview(model, text) {
    const slot = voiceSlot(app.catalog[model]);
    const moss = slot === "mossVoice", cloud = slot !== "voice";
    const c = moss ? app.state.moss : app.state.online;
    if (slot === "onlineVoice") ensureCatalog();
    const local = !cloud && voices.has(voice.value);
    const warning = cloud ? issue(app.state, model, voice.value) :
      !local ? "还没有本机音色，请点「克隆音色」导入录音。" : "";
    $("#problem").hidden = !warning;
    $("#problem").textContent = warning;
    const choose = $("#chooseOnline"), upload = $("#syncOnline");
    choose.hidden = !cloud;
    $("#studioBalance").hidden = !moss || !c?.connected;
    choose.textContent = moss ? "更多 MOSS 音色" : "更多在线音色与语言";
    upload.hidden = !local;
    $("#onlinePreview").hidden = !c?.connected || (!cloud && !local);
    if (!c?.connected) return warning;
    const item = c.voices?.[voice.value];
    if (moss) {
      choose.disabled = !app.connected || c.busy || !c.models.includes(model);
      $("#voiceSource").textContent = item ? (item.type === "private" ? "MOSS 私有音色" : "MOSS 公开音色") : "MOSS 在线";
      $("#voiceCost").textContent = "台词将发送至 MOSS，按平台规则计费。不会上传本机录音。" + (c.warning || "");
      return warning;
    }
    $("#voiceSource").textContent = cloud ?
      (item?.type === "default" ? "Breeze 官方音色" : item?.type === "personal" ? "Breeze 个人音色" : "Breeze 在线") :
      "本地合成使用本机录音";
    const cost = ([...text].length + (text.match(extra)?.length || 0)) / 10;
    $("#voiceCost").textContent = cloud ? "朗读预计 " + cost.toFixed(1) + " 积分 · " + summary(c) : "";
    upload.textContent = sync.pending(voice.value) ? "查看克隆预览" : "同步到 Breeze";
    choose.disabled = upload.disabled = !app.connected || !c.models[onlineModel()] || busy || c.busy || !c.voices;
    return warning;
  }

  $("#syncOnline").onclick = () => sync.open(onlineModel());
  $("#chooseOnline").onclick = () => openPicker(app.state.active, voice);

  function selectLanguage(preferred) {
    const supported = app.state.online.models?.[pickerModel] || [];
    lang.value = supported.includes(preferred) ? preferred : supported.includes("zh") ? "zh" : supported[0];
  }

  function unlockPicker() {
    catalog.disabled = false;
    keyword.disabled = find.disabled = !mossPicker;
    page.disabled = lang.disabled = mossPicker;
    prev.disabled = currentPage <= 1;
    next.disabled = mossPicker ? !cursors[currentPage] : currentPage >= Number(page.max);
    official.disabled = $("#selectVoice").disabled = !official.value;
  }

  async function loadPage(number) {
    if (pageRequest) return;
    const controller = pageRequest = new AbortController();
    for (const field of $("#pickerForm").elements) field.disabled = true;
    feedback.classList.remove("error");
    feedback.textContent = "正在读取第 " + number + " 页音色…";
    try {
      if (mossPicker) {
        const data = await sendSettings("moss", {action: "page", source: catalog.value,
          keyword: keyword.value.trim(), after: cursors[number - 1]}, controller.signal);
        if (controller.signal.aborted) return;
        const items = Object.entries(data.voices);
        official.replaceChildren(...items.map(([id, item]) =>
          new Option([item.name, item.language].filter(Boolean).join(" · "), id)));
        if (data.voices[target.value]) official.value = target.value;
        currentPage = number;
        cursors[number] = data.next;
        $("#mossPage").textContent = "第 " + number + " 页";
        $("#voicePager").hidden = number === 1 && !data.next;
        $("#voiceCount").textContent = "本页 " + items.length + " 个";
        feedback.textContent = items.length ? "" : "本页没有匹配的音色。可更换来源或搜索词。";
        return;
      }
      const response = await request("/api/online/voices?page=" + number + "&type=" + catalog.value, {signal: controller.signal});
      if (!response.ok) throw new Error((await response.text()).slice(0, 150));
      const data = await response.json();
      if (controller.signal.aborted) return;
      const items = Object.entries(data.voices);
      items.sort(([, a], [, b]) => Number(b.language === "zh") - Number(a.language === "zh") || a.name.localeCompare(b.name, "zh"));
      official.replaceChildren();
      for (const [id, item] of items) {
        const option = new Option(item.name + " · " + language(item.language), id);
        option.dataset.language = item.language;
        official.add(option);
      }
      currentPage = data.page;
      page.max = $("#voicePages").textContent = data.pages;
      $("#voicePager").hidden = data.pages <= 1;
      $("#voiceCount").textContent = "共 " + amount(data.total) + " 个";
      selectLanguage(official.selectedOptions[0]?.dataset.language);
      const current = app.state.online.voices[target.value];
      if (number === 1 && current?.type === catalog.value) {
        if (![...official.options].some(option => option.value === current.voice)) {
          const option = new Option(current.name + " · 当前音色", current.voice);
          option.dataset.language = current.sourceLanguage;
          official.prepend(option);
        }
        official.value = current.voice;
        selectLanguage(current.language);
      }
      feedback.textContent = official.value ? "" : catalog.value === "personal" ?
        "暂无个人音色。可同步本机录音，或切换到官方音色。" : "本页没有可用的官方音色。";
    } catch (error) {
      if (controller.signal.aborted) return;
      feedback.classList.add("error");
      feedback.textContent = error instanceof TypeError ? "音色列表读取失败，请重试。" : error.message;
    } finally {
      if (pageRequest === controller) {
        pageRequest = null;
        page.value = currentPage || "";
        unlockPicker();
      }
    }
  }
  prev.onclick = () => loadPage(currentPage - 1);
  next.onclick = () => loadPage(currentPage + 1);
  page.onchange = () => {
    const n = page.valueAsNumber;
    if (page.validity.valid && n && n !== currentPage) loadPage(n);
    else page.value = currentPage;
  };
  page.onkeydown = e => {
    if (e.key === "Enter") { e.preventDefault(); page.blur(); }
  };
  picker.onclose = () => {
    pageRequest?.abort();
    pageRequest = null;
  };

  function openPicker(model, select) {
    mossPicker = voiceSlot(app.catalog[model]) === "mossVoice";
    const c = mossPicker ? app.state.moss : app.state.online;
    if (busy || !c?.connected || !c.voices || !(mossPicker ? c.models.includes(model) : c.models[model])) return;
    pickerModel = model;
    target = select;
    $("#pickerTitle").textContent = mossPicker ? "选择 MOSS 音色" : "选择在线音色";
    $("#mossSearch").hidden = $("#mossPage").hidden = !mossPicker;
    $("#pickerLanguage").hidden = $("#breezePage").hidden = mossPicker;
    keyword.value = "";
    if (mossPicker) {
      catalog.replaceChildren(new Option("公开音色", "public"), new Option("私有音色", "private"));
      catalog.value = c.voices[target.value]?.type || "public";
    } else {
      catalog.replaceChildren(new Option("我的 Breeze 音色", "personal"), new Option("官方音色", "default"));
      catalog.value = c.voices[target.value]?.type ||
        (c.catalogLoaded && !Object.values(c.voices).some(item => item.type === "personal") ? "default" : "personal");
      lang.replaceChildren(...c.models[model].map(code => new Option(language(code), code)));
    }
    $("#pickerHint").textContent = app.catalog[model].name + (target === voice ?
      " · 用于语音室试听。" : " · 选好后请保存宿主设置。");
    picker.showModal();
    return catalog.onchange();
  }

  function clearPage() {
    official.replaceChildren();
    currentPage = 0;
    cursors = [null];
    $("#voicePager").hidden = true;
    $("#voiceCount").textContent = "";
  }
  catalog.onchange = find.onclick = () => {
    clearPage();
    return loadPage(1);
  };
  keyword.oninput = () => {
    clearPage();
    unlockPicker();
    feedback.classList.remove("error");
    feedback.textContent = "按回车或点「搜索」查看结果。";
  };
  keyword.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      find.click();
    }
  };
  official.onchange = () => {
    if (!mossPicker) selectLanguage(official.selectedOptions[0]?.dataset.language);
  };
  $("#pickerForm").onsubmit = async event => {
    event.preventDefault();
    if (busy || pageRequest || !official.value) return;
    busy = true;
    const revision = ++app.revision;
    const data = {action: "choose", model: pickerModel, voice: official.value};
    if (!mossPicker) data.language = lang.value;
    for (const field of $("#pickerForm").elements) field.disabled = true;
    feedback.classList.remove("error");
    feedback.textContent = "正在选择…";
    try {
      const provider = mossPicker ? "moss" : "online";
      const {state, choice} = await sendSettings(provider, data);
      if (!picker.open || revision !== app.revision) return;
      app.applyState(state);
      const active = target === voice ? state.active : $("#profileModel").value || state.active;
      if (active !== pickerModel || !state[provider].voices[choice]) throw new Error("语音模型或账户已更改，请重新选择。");
      if (mossPicker) fillVoices(target, state, choice, "mossVoice");
      else target.value = choice;
      target.dispatchEvent(new Event("change"));
      picker.close();
      target.focus();
    } catch (error) {
      feedback.classList.add("error");
      feedback.textContent = error instanceof TypeError ? "连接中断，请重试。" : error.message;
    } finally {
      app.revision++;
      busy = false;
      unlockPicker();
      app.studio.update();
    }
  };
  return {render, issue, summary, preview, openPicker, ensureCatalog, onJobs: sync.onJobs};
}
