import assert from "node:assert/strict";
import test from "node:test";

globalThis.document = {querySelector: () => null};
const { quality, replaceAudio } = await import("../modules/voice/web/projects.js");
delete globalThis.document;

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
