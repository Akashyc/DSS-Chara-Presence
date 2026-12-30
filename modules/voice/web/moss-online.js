import { $, sendSettings } from "./shared.js";

export function mossIssue(state, model, id) {
  const c = state.moss;
  if (c?.busy) return "正在连接 MOSS…";
  if (!c?.connected) return c?.error || "请到模型库连接 MOSS 在线。";
  if (state.models[model]?.status !== "ready") return "这款 MOSS 模型暂不可用，请更换模型或在模型库刷新连接。";
  if (!Object.keys(c.voices).length) return c.warning || "暂无私有音色，可从「更多 MOSS 音色」选择公开音色。";
  return c.voices[id] ? "" : "请选择 MOSS 音色。";
}

export function createMossOnline(app, showModels) {
  const settings = $("#mossDialog"), status = $("#mossStatus"), message = $("#mossMessage");
  const test = $("#testMoss"), enable = $("#enableMoss"), disable = $("#disableMoss");
  const balances = [$("#mossBalance"), $("#agentBalance"), $("#studioBalance")];
  const count = c => Object.values(c.voices).filter(item => item.type === "private").length;
  let busy = false;

  function render() {
    const c = app.state.moss;
    $("#mossPanel").hidden = !c;
    if (!c) return;
    const waiting = busy || c.busy || !app.connected || app.managing;
    $("#mossBalance").hidden = !c.connected;
    for (const button of balances) {
      button.disabled = waiting || c.balanceBusy;
      button.textContent = c.balanceBusy ? "正在查询积分…" : c.balance != null ?
        "可用积分 " + c.balance + " · 刷新" : c.balanceError ? "积分查询失败 · 重试" : "授权查询积分余额";
      button.title = c.balanceError || "通过 MOSS 官方授权账号查询，需与语音账号一致。授权仅保留至本次服务退出。";
    }
    status.textContent = c.busy ? "正在连接" : c.connected ? "已连接" :
      c.enabled ? "连接不可用" : c.tested ? "已测试 · 未启用" : "未启用";
    status.classList.toggle("ok", c.connected);
    $("#mossSummary").textContent = c.error || (c.connected ?
      c.models.length + " 款模型 · 已加载 " + count(c) + " 个私有音色 · 按 MOSS 平台规则计费。" +
      (c.hasMore ? "可在「更多 MOSS 音色」中查找其余音色。" : "") + (c.warning || "") :
      "直接使用 MOSS 平台的公开或私有音色，无需下载模型或上传录音。");
    $("#mossSettings").disabled = !app.connected || app.managing;
    showModels(c.connected, waiting);
    test.disabled = disable.disabled = waiting;
    test.textContent = c.busy ? "正在连接…" : c.connected ? "刷新音色" : c.enabled ? "重新测试连接" : "测试连接";
    disable.hidden = !c.enabled;
    enable.hidden = c.enabled;
    enable.disabled = waiting || !c.tested;
  }

  async function configure(action) {
    if (busy) return;
    busy = true;
    const revision = ++app.revision;
    render();
    message.classList.remove("error");
    message.textContent = {test: "正在测试连接…", enable: "正在启用…", refresh: "正在刷新音色…", disable: "正在停用…"}[action];
    try {
      const next = await sendSettings("moss", {action});
      if (revision !== app.revision) return;
      app.applyState(next);
      if (next.moss.error) throw new Error(next.moss.error);
      if (action === "test" || action === "refresh") {
        message.textContent = next.moss.connected ? "已加载 " + count(next.moss) + " 个私有音色。" + (next.moss.warning || "") :
          "连接正常，未生成语音。点「启用在线」后可选择模型。";
      } else {
        settings.close();
        $("#libraryStatus").textContent = action === "disable" ? "已停用 MOSS 在线，Windows 凭据仍保留。" :
          "已启用 MOSS 在线。请先选择模型，再去语音室选择音色。";
      }
    } catch (error) {
      message.classList.add("error");
      message.textContent = error instanceof TypeError ? "本机服务中断，请检查启动窗口。" : error.message;
    } finally {
      app.revision++;
      busy = false;
      render();
    }
  }

  for (const button of balances) button.onclick = async () => {
    button.disabled = true;
    try {
      const revision = ++app.revision;
      const next = await sendSettings("moss", {action: "balance"});
      if (revision === app.revision) app.applyState(next);
    } catch {
      button.textContent = "积分查询失败 · 重试";
      button.disabled = false;
    }
  };
  $("#mossSettings").onclick = () => {
    const c = app.state.moss;
    $("#mossGuide").open = !c.tested && !c.enabled;
    if (!busy) {
      message.textContent = c.error || c.warning || "";
      message.classList.toggle("error", !!c.error);
    }
    settings.showModal();
  };
  test.onclick = () => configure(app.state.moss.connected ? "refresh" : "test");
  enable.onclick = () => configure("enable");
  disable.onclick = () => configure("disable");
  return render;
}
