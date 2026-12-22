export const $ = selector => document.querySelector(selector);
export const notice = $("#notice");
export const voice = $("#voice"), agentVoice = $("#agentVoice");
export const voices = new Map();

export function addVoice(item) {
  voices.set(item.id, item);
  for (const picker of [voice, agentVoice]) {
    if (!picker.dataset.online) picker.add(new Option(item.name, item.id));
  }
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
