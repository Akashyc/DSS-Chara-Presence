import { $, request, sendSettings, voice, voices } from "./shared.js";
import { createVoiceSync } from "./voice-sync.js";

const names = new Intl.DisplayNames(["zh-CN"], {type: "language"});
const language = code => names.of(code) || code;
const amount = number => number.toLocaleString("zh-CN", {maximumFractionDigits: 3});

export function createOnline(app, doubleUnits) {
  const settings = $("#cloudDialog"), binding = $("#bindingDialog");
  const message = $("#cloudMessage"), feedback = $("#bindingMessage");
  const role = $("#bindingRole"), official = $("#officialVoice"), lang = $("#cloudLanguage");
  const catalog = $("#voiceCatalog"), sync = createVoiceSync(app, language);
  const page = $("#voicePage"), prev = $("#voicePrev"), next = $("#voiceNext");
  const extra = new RegExp(doubleUnits, "gu");
  const models = Object.keys(app.catalog).filter(key => app.catalog[key].online);
  const actions = new Map();
  let busy = false, bindingModel, pageRequest, currentPage = 0;

  for (const key of models) {
    const button = document.createElement("button");
    button.className = "outline";
    button.onclick = () => app.library.select(key);
    $("#cloudModels").append(button);
    actions.set(key, button);
  }
  const studioLink = document.createElement("a");
  studioLink.href = "#studio";
  studioLink.textContent = "去语音室选择音色";
  $("#cloudModels").append(studioLink);

  function summary(c) {
    if (!c.account) return "";
    return "账户 " + amount(c.balance) + " 积分" +
      (c.remaining == null ? "" : " · 密钥剩余 " + amount(c.remaining) + " 积分") +
      (c.pending ? " · 有待结算用量" : "");
  }

  function refreshNotice(c) {
    if (!c.connected) return "";
    const count = Object.values(c.bindings).filter(item => item.unverified).length;
    return [c.usage === null && "用量未更新", count && count + " 个音色暂未核验"].filter(Boolean).join("，");
  }

  function render() {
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
    $("#cloudModels").hidden = !c.connected;
    for (const [key, button] of actions) {
      const selected = key === app.state.active;
      const available = app.state.models[key].status === "ready";
      button.textContent = app.catalog[key].name + (!available ? " · 不可用" : selected ? " · 使用中" : "");
      button.setAttribute("aria-pressed", selected);
      button.disabled = waiting || app.managing || selected || !available;
    }
    studioLink.hidden = !models.includes(app.state.active);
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

  async function configure(action, data = {}) {
    if (busy) return;
    busy = true;
    app.revision++;
    render();
    const output = binding.open ? feedback : message;
    output.classList.remove("error");
    output.textContent = {test: "正在核对平台信息…", refresh: "正在刷新用量和已绑定音色…", enable: "正在核对账户和用量…",
      disable: "正在停用…", bind: "正在保存…", unbind: "正在解除绑定…"}[action];
    try {
      const next = await sendSettings("online", {action, ...data});
      app.applyState(next);
      const c = next.online;
      if (action === "test" || action === "refresh") {
        const notice = refreshNotice(c);
        output.textContent = c.error || (!Object.keys(c.models).length ? "账户暂无支持的模型。" :
          c.balance === 0 || c.remaining === 0 ? "已连接，额度不足。" :
          notice ? "已连接，" + notice + "。请稍后刷新。" : "连接正常，未生成语音。");
      } else if (action === "bind" || action === "unbind") {
        binding.close();
        if (action === "bind") {
          voice.value = data.role;
          voice.dispatchEvent(new Event("change"));
        }
        $("#bindOnline").focus();
      } else {
        settings.close();
        $("#libraryStatus").textContent = action === "disable" ? "已停用在线合成，Windows 凭据和绑定仍保留。" :
          "已启用 Breeze 在线。选择下方的在线模型，再去语音室同步或绑定音色。";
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
    return app.catalog[app.state.active]?.online ? app.state.active : Object.keys(app.state.online.models || {})[0];
  }

  function issue(state, model, name) {
    const c = state.online;
    if (!c.connected) return c.error || "请到模型库连接 Breeze 在线。";
    if (!c.models[model]) return "当前账户不支持这款模型，请切换模型。";
    if (!Object.hasOwn(c.bindings, name)) return "请在语音室同步本机音色，或绑定已有音色。";
    if (c.bindings[name].unverified) return "该音色暂未核验，请在模型库刷新用量和音色。";
    if (!c.models[model].includes(c.bindings[name].language)) return "当前模型不支持所选朗读语言，请更改绑定或切换模型。";
    return "";
  }

  function preview(model, text) {
    const c = app.state.online;
    const cloud = !!app.catalog[model]?.online, local = voices.has(voice.value);
    const item = Object.hasOwn(c.bindings, voice.value) && c.bindings[voice.value];
    const warning = cloud ? issue(app.state, model, voice.value) :
      !voice.value ? "还没有本机音色，请点「克隆音色」导入录音。" :
      !local ? "此音色只有在线绑定，请切换到在线模型或导入同名本机录音。" : "";
    const missing = cloud && c.connected && c.models[model] && !item;
    $("#problem").hidden = !warning || !!missing;
    $("#problem").textContent = warning;
    $("#onlinePreview").hidden = !c.connected;
    if (!c.connected) return warning;
    const sameName = item && item.name === voices.get(voice.value)?.name;
    $("#voiceSource").textContent = item?.unverified ? "Breeze 绑定已保留 · 暂未核验" : item ?
      (sameName && item.type === "personal" ? "本机和 Breeze 已同步" : "Breeze 已绑定 · " + item.name) + " · " + language(item.language) :
      local ? (cloud ? "首次在线使用，请同步本机录音或绑定已有音色" : "本机音色 · 尚未同步") :
      "选择「克隆音色」导入录音，或绑定已有音色";
    const cost = ([...text].length + (text.match(extra)?.length || 0)) / 10;
    $("#voiceCost").textContent = cloud ? "朗读预计 " + cost.toFixed(1) + " 积分 · " + summary(c) :
      local ? "本地合成直接使用本机录音。" : "";
    const bind = $("#bindOnline"), upload = $("#syncOnline");
    bind.hidden = false;
    bind.textContent = item ? "管理绑定" : "绑定已有音色";
    upload.hidden = !local || !!item;
    upload.textContent = sync.pending(voice.value) ? "查看克隆预览" : "同步到 Breeze";
    bind.disabled = upload.disabled = !app.connected || !c.models[onlineModel()] || busy || c.busy;
    return warning;
  }

  $("#syncOnline").onclick = () => sync.open(onlineModel());

  function roleId() {
    const name = role.value.trim();
    return [...voice.options].find(item => item.text.toLowerCase() === name.toLowerCase() ||
      item.value.toLowerCase() === name.toLowerCase())?.value || name;
  }

  function selectLanguage(preferred) {
    const supported = app.state.online.models[bindingModel];
    lang.value = supported.includes(preferred) ? preferred : supported.includes("zh") ? "zh" : supported[0];
  }
  function fillBinding() {
    const c = app.state.online;
    const id = roleId();
    const current = Object.hasOwn(c.bindings, id) ? c.bindings[id] : null;
    $("#newBinding").hidden = $("#unbindRole").hidden = !current;
    if (current && current.type === catalog.value) {
      if (![...official.options].some(option => option.value === current.voice)) {
        const option = new Option(current.name + " · 已绑定", current.voice);
        option.dataset.language = current.sourceLanguage;
        official.prepend(option);
      }
      official.value = current.voice;
      selectLanguage(current.language);
    }
  }

  async function loadPage(number) {
    if (pageRequest) return;
    const controller = pageRequest = new AbortController();
    catalog.disabled = page.disabled = prev.disabled = next.disabled = official.disabled = $("#saveBinding").disabled = true;
    feedback.classList.remove("error");
    feedback.textContent = "正在读取第 " + number + " 页音色…";
    try {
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
      fillBinding();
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
        catalog.disabled = page.disabled = false;
        official.disabled = !official.value;
        prev.disabled = currentPage <= 1;
        next.disabled = currentPage >= Number(page.max);
        $("#saveBinding").disabled = !official.value;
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
  binding.onclose = () => {
    pageRequest?.abort();
    pageRequest = null;
  };
  $("#bindOnline").onclick = () => {
    bindingModel = onlineModel();
    const c = app.state.online;
    if (!c.connected || !c.models[bindingModel]) return;
    $("#roleNames").replaceChildren(...[...voice.options].filter(item => item.value).map(item => new Option(item.text, item.text)));
    role.value = voices.get(voice.value)?.name || voice.value;
    catalog.value = c.bindings[voice.value]?.type || (voices.has(voice.value) ? "personal" : "default");
    $("#bindingHint").textContent = app.catalog[bindingModel].name + " · 选择已有音色和朗读语言。绑定不会上传录音或生成语音。";
    lang.replaceChildren(...c.models[bindingModel].map(code => new Option(language(code), code)));
    binding.showModal();
    catalog.onchange();
  };
  catalog.onchange = () => {
    official.replaceChildren();
    currentPage = 0;
    $("#voicePager").hidden = true;
    $("#voiceCount").textContent = "";
    fillBinding();
    loadPage(1);
  };
  role.oninput = fillBinding;
  official.onchange = () => selectLanguage(official.selectedOptions[0]?.dataset.language);
  $("#newBinding").onclick = () => { role.value = ""; fillBinding(); role.focus(); };
  $("#bindingForm").onsubmit = event => {
    event.preventDefault();
    if (pageRequest || !official.value) return;
    configure("bind", {model: bindingModel, role: roleId(), voice: official.value, language: lang.value});
  };
  $("#unbindRole").onclick = () => configure("unbind", {role: roleId()});
  return {render, issue, summary, preview, onJobs: sync.onJobs};
}
