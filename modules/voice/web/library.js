import { $, post, request, sendSettings, notice } from "./shared.js";

const gb = bytes => (bytes / 1e9).toFixed(2) + " GB";

function filesFor(model, indexes) {
  return indexes ? indexes.map(i => model.files[i]) : model.files;
}

export function createLibrary(app) {
  const rows = new Map(), picker = $("#model");

  function makeRow(key, model, shelf) {
    const el = $("#modelRow").content.firstElementChild.cloneNode(true);
    const find = selector => el.querySelector(selector);
    el.setAttribute("aria-label", model.name);
    find("h3").textContent = model.name;
    const moss = key.startsWith("moss-") && model.files[0]?.size;
    find(".size").textContent = moss ? "GGUF " + gb(model.files[0].size) : gb(model.size);
    if (moss) {
      const sizes = document.createElement("span");
      sizes.className = "dependencies";
      find(".description").append(sizes);
    }
    if (model.experimental) {
      const badge = document.createElement("span");
      badge.className = "experimental";
      badge.textContent = "实验版";
      find(".size").append(badge);
    }
    find(".description p").textContent = model.advice;
    find(".description span").textContent = [model.hardware, model.warning].filter(Boolean).join(" · ");
    find(".manual").setAttribute("aria-label", "手动安装 " + model.name);
    find(".manual").onclick = () => manual(model, app.state.models[key].missingFiles);
    find(".action").onclick = () => {
      const action = find(".action").dataset.action;
      if (action === "music") location.hash = "music";
      else manage(action, key);
    };
    find(".destructive").onclick = () => confirmRemoval(key);
    shelf.append(el);
    rows.set(key, el);
  }

  function manual(model, missingFiles) {
    $("#manualTitle").textContent = "手动安装 · " + model.name;
    const folders = $("#folders");
    folders.replaceChildren();
    const groups = new Map();
    for (const file of filesFor(model, missingFiles)) {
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
      if (folder === app.runtime.folder && !app.runtime.bundled) {
        const note = document.createElement("p"), link = document.createElement("a");
        link.href = app.runtime.url;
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
    const dialog = $("#confirmDialog"), model = app.catalog[key];
    const {status, removeFiles} = app.state.models[key];
    const remove = ["ready", "runtime"].includes(status);
    const files = filesFor(model, removeFiles);
    const current = app.state.active;
    const selected = current === key;
    const assigned = Object.values(app.state.agent.profiles).some(profile => profile.model === key);
    $("#confirmTitle").textContent = (remove ? "删除 " : "取消下载 ") + model.name + "？";
    $("#confirmMessage").textContent = remove
      ? (selected ? "语音室将先停用该模型。" : "") +
        (assigned ? "已指定此模型的宿主需更换模型或重新安装后才能发声。" : "") +
        "将永久删除以下模型文件，不经过回收站。其他模型、共享运行库和所有音色都会保留。"
      : "任务会退出队列，并清理这个模型的下载临时文件。已安装的文件会保留。想保留进度可以选择暂停。";
    $("#filePreview").hidden = !remove;
    $("#filePreview").open = remove && files.length === 1;
    const bytes = removeFiles ? files.reduce((sum, file) => sum + file.size, 0) : model.size;
    $("#filePreview summary").textContent = files.length + " 个文件 · " + gb(bytes);
    $("#filePreview ul").replaceChildren(...files.map(file => {
      const li = document.createElement("li");
      li.textContent = file.folder + "\\" + file.name;
      return li;
    }));
    $("#confirmAction").textContent = remove ? (selected ? "停用并删除" : "确认删除") : "确认取消下载";
    $("#confirmAction").onclick = () => {
      dialog.close();
      manage(remove ? "delete" : "cancel", key, {confirm: true, active: current, removeFiles});
    };
    dialog.showModal();
  }
  $(".close-confirm").onclick = () => $("#confirmDialog").close();

  function renderLibrary() {
    const labels = {missing: "一键下载", partial: "补齐文件", queued: "等待下载", downloading: "下载中",
      checking: "校验中", pausing: "正在暂停", paused: "已暂停", cancelling: "正在取消",
      failed: "重试下载", invalid: "校验失败", ready: "切换使用", runtime: "安装依赖"};
    const blocked = !app.connected || app.managing;
    const ready = [];
    let pending = 0, installedCount = 0;
    for (const [key, row] of rows) {
      const {status, detail, done, total, speed, runtimeOnly, downloadSize} = app.state.models[key];
      const selected = key === app.state.active;
      const music = app.catalog[key].music;
      const sizes = row.querySelector(".dependencies");
      if (sizes) {
        const {size, files} = app.catalog[key];
        sizes.textContent = "共用文件 " + gb(size - files[0].size) + " · 合计 " + gb(size) +
          (downloadSize > 0 ? " · 还需下载 " + (downloadSize < 5e6 ? "不足 0.01 GB" : gb(downloadSize)) : "");
      }
      if (status === "ready") {
        installedCount++;
        if (!music) ready.push(key);
      }
      const pausable = ["queued", "downloading", "checking"].includes(status);
      const stopping = ["pausing", "cancelling"].includes(status);
      if (pausable || stopping) pending++;
      row.classList.toggle("selected", selected);
      const installed = status === "ready" || status === "runtime";
      row.querySelector(".manual").hidden = installed || !!runtimeOnly;
      const btn = row.querySelector(".action");
      const openMusic = music && status === "ready";
      const label = openMusic ? "进入音乐室" : selected ? "使用中" : pausable ? "暂停下载" : status === "paused" ? "继续下载" : labels[status];
      btn.dataset.action = openMusic ? "music" : pausable ? "pause" : status === "ready" ? "select" : "download";
      btn.textContent = label;
      btn.setAttribute("aria-label", label + " " + app.catalog[key].name);
      btn.disabled = app.managing || stopping || status === "invalid" || (status === "ready" && !music && (selected || blocked));
      const destructive = row.querySelector(".destructive");
      destructive.hidden = !(pausable || installed || ["paused", "failed"].includes(status));
      const used = app.tasks.jobs.some(job =>
        (job.model === key || job.voiceModel === key || (job.voiceModel && key === "soulx-singer")) &&
        (job.generating || job.status === "queued" || job.status === "stopping"));
      destructive.disabled = blocked || (installed && used);
      destructive.title = used ? "任务正在使用这个模型" : "";
      destructive.textContent = installed ? "删除" : "取消下载";
      destructive.setAttribute("aria-label", destructive.textContent + " " + app.catalog[key].name);
      btn.classList.toggle("switch", status === "ready");
      const message = row.querySelector(".progress");
      message.setAttribute("role", status === "failed" || status === "invalid" ? "alert" : "status");
      if (message.textContent !== (detail || "")) message.textContent = detail || "";
      const transfer = row.querySelector(".transfer");
      transfer.hidden = !total;
      if (total) {
        const percent = 100 * done / total;
        const bar = transfer.querySelector("progress");
        bar.setAttribute("aria-label", app.catalog[key].name + " 下载进度");
        bar.value = done / total;
        transfer.querySelector("span").textContent = (status === "partial" ? "待补齐" : labels[status]) +
          " · " + percent.toFixed(1) + "% · " +
          (done / 1e9).toFixed(2) + " / " + (total / 1e9).toFixed(2) + " GB" +
          (status === "downloading" && speed ? " · 平均 " + formatSpeed(speed) : "");
      }
    }
    $("#installed").textContent = "已安装 " + installedCount + " / " + rows.size + (pending ? " · " + pending + " 个任务" : "");
    app.cloud.render();
    for (const [key, model] of Object.entries(app.catalog)) {
      if (model.online && app.state.models[key].status === "ready") ready.push(key);
    }
    $("#scan").disabled = $("#manualScan").disabled = blocked;
    const missing = app.state.active && !ready.includes(app.state.active) ? app.state.active : "";
    const signature = ready.join(",") + (app.state.active ? "," + missing : ",none");
    if (picker.dataset.options !== signature) {
      picker.dataset.options = signature;
      picker.replaceChildren();
      if (!app.state.active) picker.add(new Option(ready.length ? "选择模型" : "暂无可用模型", ""));
      if (missing) picker.add(new Option(app.catalog[missing].name + "（不可用）", missing));
      for (const key of ready) picker.add(new Option(app.catalog[key].name, key));
    }
    picker.value = app.state.active || "";
    picker.disabled = blocked || !ready.length;
  }

  async function manage(action, key, options = {}) {
    if (app.managing || !app.state) return;
    const message = $("#libraryStatus");
    app.managing = true;
    app.revision++;
    message.textContent = action === "rescan" ? "正在校验本地文件…" : "";
    if (action === "select") notice.textContent = message.textContent = "正在切换到 " + app.catalog[key].name + "…";
    renderLibrary();
    app.studio.update();
    try {
      const response = await post(action, {model: key, ...options});
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      app.applyState(result);
      if (action === "rescan") {
        message.textContent = "扫描完成，已安装 " + [...rows.keys()].filter(k => result.models[k].status === "ready").length + " 个模型。";
      } else if (action === "select") {
        message.textContent = "当前使用 " + app.catalog[key].name + "。";
      } else {
        const status = result.models[key].status;
        const messageByAction = {
          download: app.catalog[key].music ? " 已加入下载队列，完成后可进入音乐室。" : " 已加入下载队列，完成后可以手动切换。",
          pause: status === "pausing" ? " 正在暂停…" : " 下载已暂停。",
          cancel: status === "cancelling" ? " 正在取消…" : " 已取消下载。",
          delete: " 已删除。"
        };
        message.textContent = app.catalog[key].name + messageByAction[action];
      }
    } catch (error) {
      message.textContent = error instanceof TypeError ? "连接中断，请检查启动窗口。" : error.message;
      if (action === "select") notice.textContent = message.textContent;
    } finally {
      app.managing = false;
      app.revision++;
      renderLibrary();
      app.studio.update();
      if (action === "select" && app.state.active === key && !$("#studioView").hidden) picker.focus();
    }
  }

  picker.onchange = () => { if (picker.value) manage("select", picker.value); };
  $("#scan").onclick = () => manage("rescan");
  $("#manualScan").onclick = () => { $("#manualDialog").close(); manage("rescan"); };

  const proxyDialog = $("#proxyDialog"), address = $("#address"), proxyStatus = $("#proxyStatus");
  let probeController;
  proxyDialog.onclose = () => probeController?.abort();
  const formatSpeed = speed => speed >= 1e6 ? (speed / 1e6).toFixed(2) + " MB/s" : Math.round(speed / 1000) + " KB/s";
  $("#proxy").onclick = async () => {
    $("#proxy").disabled = true;
    proxyStatus.className = "";
    proxyStatus.textContent = address.value = $("#proxyHint").textContent = "";
    try {
      const response = await request("/api/proxy");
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

  function onState(next, changed) {
    if (changed && app.state) $("#libraryStatus").textContent = "";
    for (const [key, item] of Object.entries(next.models)) {
      const previous = app.state?.models[key].status;
      if (previous === "cancelling" && ["missing", "partial", "runtime"].includes(item.status)) $("#libraryStatus").textContent = app.catalog[key].name + " 已取消下载。";
      if (previous === "pausing" && item.status === "paused") $("#libraryStatus").textContent = app.catalog[key].name + " 下载已暂停。";
      if (!["queued", "downloading", "checking", "cancelling"].includes(previous)) continue;
      if (item.status === "ready") $("#libraryStatus").textContent = app.catalog[key].name + " 已安装。";
      if (item.status === "failed") $("#libraryStatus").textContent = app.catalog[key].name + " 下载未完成。";
    }
  }

  function load() {
    const families = new Map();
    for (const [key, model] of Object.entries(app.catalog)) {
      if (model.online) continue;
      const family = model.family || model.name;
      if (!families.has(family)) families.set(family, []);
      families.get(family).push([key, model]);
    }
    for (const [family, entries] of families) {
      const section = $("#modelFamily").content.firstElementChild.cloneNode(true);
      const heading = section.querySelector(".edition");
      heading.querySelector("h2").textContent = family;
      heading.querySelector("span").textContent = entries.length + " 个版本";
      const [key, model] = entries[0];
      if (key.startsWith("breeze-")) heading.append($("#breezeNote").content.cloneNode(true));
      if (key.startsWith("moss-")) heading.append($("#mossNote").content.cloneNode(true));
      if (key === "yue2") heading.append($("#yueNote").content.cloneNode(true));
      $(model.music ? "#musicModels" : "#voiceModels").append(section);
      if (!key.startsWith("moss-")) entries.sort(([, a], [, b]) => a.experimental - b.experimental || a.size - b.size);
      for (const [id, item] of entries) makeRow(id, item, section.querySelector(".shelf"));
    }
    $("#proxy").disabled = false;
  }

  return {load, onState, render: renderLibrary, select: key => manage("select", key),
    focus: key => rows.get(key).querySelector(".action").focus()};
}
