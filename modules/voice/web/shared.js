export const $ = selector => document.querySelector(selector);
export const notice = $("#notice");
export const voice = $("#voice"), agentVoice = $("#agentVoice");
export const voices = new Map();

export function addVoice(item) {
  voices.set(item.id, item);
  voice.add(new Option(item.name, item.id));
  agentVoice.add(new Option(item.name, item.id));
}

let pageKey = "";

export function request(path, options = {}) {
  return fetch(path, {...options, headers: {...options.headers, "X-DSS-Page": pageKey}});
}

export async function connectPage(previous) {
  pageKey = crypto.randomUUID().replaceAll("-", "");
  const response = await post("page", {previous});
  if (response.ok) sessionStorage.setItem("studioPage", pageKey);
  return response;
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
