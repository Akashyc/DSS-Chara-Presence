export const $ = selector => document.querySelector(selector);
export const notice = $("#notice");
export const voice = $("#voice"), agentVoice = $("#agentVoice");
export const voices = new Map();

const languages = new Intl.DisplayNames(["zh-CN"], {type: "language"});
export const language = code => languages.of(code) || code;

export function voiceSlot(model) {
  if (!model?.online) return "voice";
  return model.provider === "moss" ? "mossVoice" : "onlineVoice";
}

export function voiceSlotForId(id) {
  if (id.startsWith("moss:")) return "mossVoice";
  return id.startsWith("breeze:") ? "onlineVoice" : "voice";
}

export function voiceName(state, id) {
  if (!id) return "未选择音色";
  if (id.startsWith("moss:")) return state.moss?.voices?.[id]?.name || "MOSS 音色暂不可用";
  if (id.startsWith("breeze:")) return state.online.voices?.[id]?.name || "在线音色暂不可用";
  return voices.get(id)?.name || "本地音色暂不可用";
}

export function fillVoices(picker, state, saved, slot = "voice") {
  const moss = slot === "mossVoice", cloud = slot !== "voice";
  const source = moss ? state.moss : state.online;
  const items = cloud ? new Map(Object.entries(source?.voices || {})
    .filter(([id, item]) => !moss || item.type === "private" || id === saved)
    .map(([id, item]) => [id, {...item, id, name: item.name || "暂未核验"}])) : voices;
  picker.replaceChildren(...[...items.values()].map(item => {
    const label = moss ? [item.name, item.language, item.type === "private" ? "私有" : "公开"] :
      cloud ? [item.name, language(item.language), item.type === "default" && "官方"] : [item.name];
    const option = new Option(label.filter(Boolean).join(" · "), item.id);
    // Show an explicit public selection when collapsed without adding it to the private list.
    option.hidden = moss && item.type !== "private";
    option.disabled = !!item.unverified;
    return option;
  }));
  if (!items.size || ((picker === agentVoice || cloud) && !items.has(saved))) {
    const placeholder = new Option(moss ? "请选择 MOSS 音色" : cloud ? "请选择在线音色" : "请选择本地音色", "");
    placeholder.disabled = true;
    picker.add(placeholder, 0);
    picker.value = "";
  } else if (items.has(saved)) picker.value = saved;
  return items.get(picker.value);
}

let pageKey = "";

export function request(path, options = {}) {
  return fetch(path, {...options, headers: {...options.headers, "X-DSS-Page": pageKey}});
}

export function connectPage(recovery) {
  pageKey = crypto.randomUUID().replaceAll("-", "");
  return post("page", {recovery});
}

export function leavePage() {
  return request("/api/leave", {method: "POST", keepalive: true,
    headers: {"Content-Type": "application/json"}, body: "{}"});
}

export function post(action, data, signal) {
  return request("/api/" + action, {method: "POST", signal, headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data)});
}

export async function sendSettings(action, data, signal) {
  const response = await post(action, data, signal);
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  return response.json();
}
