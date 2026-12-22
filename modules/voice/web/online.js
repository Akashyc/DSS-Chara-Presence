import { $, request, sendSettings, voice, voices } from "./shared.js";

const names = new Intl.DisplayNames(["zh-CN"], {type: "language"});
const language = code => names.of(code) || code;
const amount = number => number.toLocaleString("zh-CN", {maximumFractionDigits: 3});

export function createOnline(app, doubleUnits) {
  const settings = $("#cloudDialog"), binding = $("#bindingDialog");
  const message = $("#cloudMessage"), feedback = $("#bindingMessage");
  const role = $("#bindingRole"), official = $("#officialVoice"), lang = $("#cloudLanguage");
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
  studioLink.textContent = "去语音室绑定音色";
  $("#cloudModels").append(studioLink);

  function summary(c) {
    if (!c.account) return "";
    return "账户 " + amount(c.balance) + " 积分" +
      (c.remaining == null ? "" : " · 密钥剩余 " + amount(c.remaining) + " 积分") +
      (c.pending ? " · 有待结算用量" : "");
  }

  function render() {
    const c = app.state.online;
    const waiting = busy || c.busy || !app.connected;
    const exhausted = c.balance === 0 || c.remaining === 0;
    const status = $("#cloudStatus");
    status.textContent = c.busy ? "正在连接" : c.connected ? (exhausted ? "已连接 · 额度不足" : "已连接") :
      c.enabled ? "连接不可用" : c.account ? "已测试 · 未启用" : "未启用";
    status.classList.toggle("ok", c.connected && !exhausted);
    $("#cloudSummary").textContent = c.error || summary(c) || "使用 Breeze 账户积分，无需下载模型或导入录音。";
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
      $("#cloudUsageRow").hidden = c.usage == null;
      $("#cloudUsage").textContent = c.usage == null ? "" : amount(c.usage) + " 积分";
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
        output.textContent = c.error || (!Object.keys(c.models).length ? "账户暂无支持的模型。" :
          c.balance === 0 || c.remaining === 0 ? "已连接，额度不足。" : "连接正常，未生成语音。");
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
          "已启用 Breeze 在线。选择下方的在线模型，再去语音室绑定音色。";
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
    $("#cloudGuide").open = !app.state.online.account;
    if (!busy) {
      message.textContent = app.state.online.error;
      message.classList.toggle("error", !!message.textContent);
    }
    settings.showModal();
  };
  $("#testCloud").onclick = () => configure(app.state.online.enabled ? "refresh" : "test");
  $("#enableCloud").onclick = () => configure("enable");
  $("#disableCloud").onclick = () => configure("disable");

  function roles(state, model) {
    if (!app.catalog[model]?.online) return voices;
    return new Map(Object.entries(state.online.bindings).map(([id, item]) =>
      [id, {id, name: id, source: item.name, language: item.language}]));
  }

  function issue(state, model, name) {
    const c = state.online;
    if (!c.connected) return c.error || "请到模型库连接 Breeze 在线。";
    if (!c.models[model]) return "当前账户不支持这款模型，请切换模型。";
    if (!Object.hasOwn(c.bindings, name)) return "请在语音室绑定在线音色。";
    if (!c.models[model].includes(c.bindings[name].language)) return "当前模型不支持所选朗读语言，请更改绑定或切换模型。";
    return "";
  }

  function preview(model, text) {
    const c = app.state.online;
    const item = roles(app.state, model).get(voice.value);
    const cost = ([...text].length + (text.match(extra)?.length || 0)) / 10;
    const warning = issue(app.state, model, voice.value);
    $("#voiceSource").textContent = item ? item.source + " · " + language(item.language) : "在线合成仅发送台词、读法和合成参数";
    $("#voiceCost").textContent = "预计 " + cost.toFixed(1) + " 积分" + (c.account ? " · " + summary(c) : "");
    $("#problem").hidden = !warning;
    $("#problem").textContent = warning;
    $("#bindOnline").disabled = !app.connected || !c.models?.[model] || !c.connected || busy || c.busy;
    return warning;
  }

  function selectLanguage(preferred) {
    const supported = app.state.online.models[bindingModel];
    lang.value = supported.includes(preferred) ? preferred : supported.includes("zh") ? "zh" : supported[0];
  }
  function fillBinding() {
    const c = app.state.online;
    const current = Object.hasOwn(c.bindings, role.value) ? c.bindings[role.value] : null;
    $("#newBinding").hidden = $("#unbindRole").hidden = !current;
    if (current) {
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
    page.disabled = prev.disabled = next.disabled = official.disabled = $("#saveBinding").disabled = true;
    feedback.classList.remove("error");
    feedback.textContent = "正在读取第 " + number + " 页音色…";
    try {
      const response = await request("/api/online/voices?page=" + number, {signal: controller.signal});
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
      feedback.textContent = items.length ? "" : "本页没有可用的官方音色。";
    } catch (error) {
      if (controller.signal.aborted) return;
      feedback.classList.add("error");
      feedback.textContent = error instanceof TypeError ? "音色列表读取失败，请重试。" : error.message;
    } finally {
      if (pageRequest === controller) {
        pageRequest = null;
        page.value = currentPage || "";
        page.disabled = official.disabled = false;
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
    bindingModel = app.state.active;
    const c = app.state.online;
    if (!c.connected || !c.models[bindingModel]) return;
    const choices = new Set([...voices.values()].filter(item => !item.localOnly).map(item => item.id));
    Object.keys(c.bindings).forEach(name => choices.add(name));
    $("#roleNames").replaceChildren(...[...choices].map(name => new Option(name, name)));
    role.value = voice.value;
    $("#bindingHint").textContent = app.catalog[bindingModel].name + " · 选择官方音色和朗读语言。已有的本地参考录音不会上传。";
    lang.replaceChildren(...c.models[bindingModel].map(code => new Option(language(code), code)));
    official.replaceChildren();
    currentPage = 0;
    $("#voicePager").hidden = true;
    $("#voiceCount").textContent = "";
    fillBinding();
    binding.showModal();
    loadPage(1);
  };
  role.oninput = fillBinding;
  official.onchange = () => selectLanguage(official.selectedOptions[0]?.dataset.language);
  $("#newBinding").onclick = () => { role.value = ""; fillBinding(); role.focus(); };
  $("#bindingForm").onsubmit = event => {
    event.preventDefault();
    if (pageRequest || !official.value) return;
    configure("bind", {model: bindingModel, role: role.value.trim(), voice: official.value, language: lang.value});
  };
  $("#unbindRole").onclick = () => configure("unbind", {role: role.value});
  return {render, roles, issue, summary, preview};
}
