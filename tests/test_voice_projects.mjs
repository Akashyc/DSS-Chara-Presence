import assert from "node:assert/strict";
import test from "node:test";

globalThis.document = {querySelector: () => null};
const { quality, replaceAudio } = await import("../modules/voice/web/projects.js");
const { fillVoices, voices, voiceName } = await import("../modules/voice/web/shared.js");
delete globalThis.document;

test("local and Breeze voices use distinct keys even with identical display names", t => {
  const id = "breeze:" + "a".repeat(24);
  const state = {online: {voices: {[id]: {name: "演示", type: "personal", language: "zh"}}}};
  const picker = {
    replaceChildren(...options) { this.options = options; this.value = options[0]?.value; },
    add(option) { this.options.unshift(option); },
  };
  globalThis.Option = class { constructor(text, value) { Object.assign(this, {text, value}); } };
  t.after(() => { delete globalThis.Option; voices.clear(); });
  voices.set("local", {name: "演示", id: "local"});
  assert.equal(fillVoices(picker, state, "local", "voice").id, "local");
  assert.deepEqual(picker.options.map(o => o.value), ["local"]);
  assert.equal(fillVoices(picker, state, "local", "onlineVoice"), undefined);
  assert.equal(picker.value, "");
  assert.equal(fillVoices(picker, state, id, "onlineVoice").name, "演示");
  assert.deepEqual(picker.options.map(o => o.value), [id]);
  assert.equal(voiceName(state, id), "演示");
});

test("recording inspection distinguishes clipping, low level and extended silence", () => {
  const samples = new Float32Array(6 * 24000).fill(.2);
  const inspect = () => quality({duration: 6, sampleRate: 24000, getChannelData: () => samples});
  assert.match(inspect(), /初检正常/);
  samples.fill(1, 0, 200);
  samples.fill(0, 24000, 72000);
  assert.match(inspect(), /削波/);
  assert.match(inspect(), /静音/);
  samples.fill(.004);
  assert.match(inspect(), /音量偏低/);
  assert.match(inspect(), /偏短/);
});

test("switching song stems follows position, respects pause and ignores stale loads", () => {
  const audio = {
    paused: false, currentTime: 2.5, duration: 7, src: "blob:old",
    pause() { this.paused = true; },
    play() { this.paused = false; return Promise.resolve(); },
  };
  replaceAudio(audio, "blob:lead", true, false);
  audio.currentTime = 0;
  audio.onloadedmetadata();
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 2.5);
  audio.pause();
  replaceAudio(audio, "blob:backing", true, false);
  const stale = audio.onloadedmetadata;
  audio.currentTime = 3.5;
  replaceAudio(audio, "blob:original", true, false);
  audio.currentTime = 0;
  stale();
  assert.equal(audio.currentTime, 0);
  audio.onloadedmetadata();
  assert.equal(audio.currentTime, 3.5);
  assert.equal(audio.paused, true);
  replaceAudio(audio, "blob:new", false, true);
  audio.onloadedmetadata();
  assert.equal(audio.paused, false);
});
