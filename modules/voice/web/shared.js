export const $ = selector => document.querySelector(selector);
export const notice = $("#notice");
export const voice = $("#voice"), agentVoice = $("#agentVoice");
export const voices = new Map();

export function fillVoices(picker, state, saved) {
  const items = new Map(voices);
  for (const id of Object.keys(state.online.bindings)) {
    if (!items.has(id)) items.set(id, {id, name: id});
  }
  picker.replaceChildren(...[...items.values()].map(item => new Option(item.name, item.id)));
  if (!items.size || (picker === agentVoice && saved && !items.has(saved))) {
    const placeholder = new Option("请选择音色", "");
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
