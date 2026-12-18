export const $ = selector => document.querySelector(selector);
export const notice = $("#notice");
export const voice = $("#voice"), agentVoice = $("#agentVoice");
export const voices = new Map();

export function addVoice(item) {
  voices.set(item.id, item);
  voice.add(new Option(item.name, item.id));
  agentVoice.add(new Option(item.name, item.id));
}

export function post(action, data, signal) {
  return fetch("/api/" + action, {method: "POST", signal, headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data)});
}

export async function sendSettings(action, data, signal) {
  const response = await post(action, data, signal);
  if (!response.ok) throw new Error((await response.text()).slice(0, 150));
  return response.json();
}
