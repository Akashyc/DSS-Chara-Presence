import assert from "node:assert/strict";
import test from "node:test";
import { LiveAudio } from "../modules/voice/web/stream.js";

globalThis.document = {querySelector: () => null};
const { fillVoices, voiceName, voiceSlot, voiceSlotForId } = await import("../modules/voice/web/shared.js");
const { createMossOnline, mossIssue } = await import("../modules/voice/web/moss-online.js");
delete globalThis.document;

const model = "moss-tts-2.0-flash-preview";
const personal = "moss:" + "a".repeat(24), official = "moss:" + "b".repeat(24);
const breeze = "breeze:" + "a".repeat(24);
const state = {
  models: {[model]: {status: "ready"}},
  online: {voices: {[breeze]: {name: "演示", type: "personal", language: "zh"}}},
  moss: {connected: true, voices: {
    [personal]: {name: "演示", type: "private", language: ""},
    [official]: {name: "演示", type: "public", language: "普通话"},
  }},
};

test("MOSS, Breeze and local selections stay separate for identical voice names", t => {
  globalThis.Option = class { constructor(text, value) { Object.assign(this, {text, value}); } };
  t.after(() => { delete globalThis.Option; });
  const picker = {
    replaceChildren(...options) { this.options = options; this.value = options[0]?.value; },
    add(option) { this.options.unshift(option); },
  };
  assert.equal(voiceSlot({online: false, name: "MOSS-TTS"}), "voice");
  assert.equal(voiceSlot({online: true, provider: "breeze"}), "onlineVoice");
  assert.equal(voiceSlot({online: true, provider: "moss"}), "mossVoice");
  assert.deepEqual(["local", breeze, personal].map(voiceSlotForId), ["voice", "onlineVoice", "mossVoice"]);
  assert.equal(fillVoices(picker, state, breeze, "mossVoice"), undefined);
  assert.equal(picker.value, "");
  assert.equal(fillVoices(picker, state, official, "mossVoice").id, official);
  assert.deepEqual(picker.options.map(o => o.text), ["演示 · 私有", "演示 · 普通话 · 公开"]);
  assert.equal(voiceName(state, personal), "演示");
  assert.equal(fillVoices(picker, state, personal, "onlineVoice"), undefined);
  assert.equal(picker.value, "");
});

test("MOSS requires its own connected account, available model and voice", () => {
  assert.equal(mossIssue(state, model, personal), "");
  assert.ok(mossIssue(state, model, breeze));
  assert.ok(mossIssue(state, "unavailable", personal));
  assert.ok(mossIssue({...state, moss: {connected: false, tested: true}}, model, personal));
  assert.ok(mossIssue({...state, moss: {connected: true, voices: {}}}, model, personal));
});

test("MOSS settings send only the requested action and require a separate enable step", async t => {
  const controls = new Map(), requests = [];
  const control = id => {
    if (!controls.has(id)) controls.set(id, {classList: {toggle() {}, remove() {}, add() {}}, close() {}});
    return controls.get(id);
  };
  const original = globalThis.fetch;
  globalThis.document = {querySelector: control};
  t.after(() => { delete globalThis.document; globalThis.fetch = original; });
  const app = {
    connected: true, revision: 0, state: {moss: {enabled: false, tested: false}},
    applyState(next) { this.state = next; },
  };
  globalThis.fetch = async (path, options) => {
    const data = JSON.parse(options.body);
    requests.push([path, data]);
    const connected = ["enable", "refresh"].includes(data.action);
    return Response.json({moss: {tested: data.action !== "disable", enabled: connected, connected,
      models: [model], voices: connected ? state.moss.voices : {}}});
  };
  const render = createMossOnline(app, () => {});
  render();
  assert.equal(control("#enableMoss").disabled, true);
  await control("#testMoss").onclick();
  assert.equal(app.state.moss.connected, false);
  assert.equal(control("#enableMoss").disabled, false);
  await control("#enableMoss").onclick();
  assert.equal(app.state.moss.connected, true);
  await control("#testMoss").onclick();
  await control("#disableMoss").onclick();
  assert.equal(app.state.moss.connected, false);
  assert.deepEqual(requests, ["test", "enable", "refresh", "disable"].map(action => ["/api/moss", {action}]));
});

test("48 kHz streaming MOSS starts after 320 ms and retains the sample rate on resume", () => {
  const buffers = [];
  const context = {
    currentTime: 0,
    createGain: () => ({connect() {}, disconnect() {}}),
    createBufferSource: () => ({connect() {}, start() {}}),
    createBuffer(channels, size, rate) {
      buffers.push([channels, size, rate]);
      return {duration: size / rate, getChannelData: () => new Float32Array(size)};
    },
  };
  const job = {mode: "preview", sampleRate: 48000, model};
  const clip = new LiveAudio(job, context, 0);
  clip.queue(new Int16Array(15359), performance.now());
  assert.deepEqual(buffers, []);
  clip.queue(new Int16Array(1), performance.now());
  assert.equal(clip.duration, .32);
  assert.deepEqual(buffers, [[1, 15360, 48000]]);
  const resumed = new LiveAudio(job, context, 4800);
  resumed.queue(clip.pcm, performance.now(), true);
  assert.equal(resumed.played, .1);
  assert.deepEqual(buffers.at(-1), [1, 10560, 48000]);
  clip.close();
  resumed.close();
});
