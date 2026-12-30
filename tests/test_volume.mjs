import assert from "node:assert/strict";
import test from "node:test";
import { LiveAudio, PlaybackLevel } from "../modules/voice/web/stream.js";

const block = value => new Float32Array(128).fill(value);

test("each MOSS version starts on the first 320 ms and schedules the tail without buffering it again", () => {
  const starts = [];
  const context = {
    currentTime: 0,
    createGain: () => ({connect() {}, disconnect() {}}),
    createBufferSource: () => ({connect() {}, start: when => starts.push(when)}),
    createBuffer: (_, size, rate) => ({duration: size / rate, getChannelData: () => new Float32Array(size)}),
  };
  for (const model of ["moss-q4km", "moss-f16", "moss-split-q4km", "moss-split-q5km", "moss-split-q6k",
    "moss-split-q8", "moss-split-f16"]) {
    starts.length = 0;
    const clip = new LiveAudio({mode: "preview", model}, context, 0);
    const started = performance.now();
    clip.queue(new Int16Array(7679), started);
    assert.equal(starts.length, 0);
    clip.queue(new Int16Array(1), started);
    assert.equal(starts.length, 1);
    clip.queue(new Int16Array(1920), started);
    assert.equal(starts[1], starts[0] + .32);
    clip.close();
  }
});

test("a resumed voice starts at the acknowledged sample and ignores late packets after detach", () => {
  const samples = new Float32Array(2);
  const context = {
    currentTime: 0,
    createGain: () => ({connect() {}, disconnect() {}}),
    createBufferSource: () => ({connect() {}, start() {}}),
    createBuffer(count, size, rate) {
      assert.deepEqual([count, size, rate], [1, 2, 24000]);
      return {duration: size / rate, getChannelData: () => samples};
    },
  };
  const clip = new LiveAudio({mode: "speak"}, context, 1);
  clip.queue(Int16Array.of(0, 16384, -8192), performance.now(), true);
  clip.finish();
  clip.close();
  clip.queue(Int16Array.of(1), performance.now(), true);
  assert.deepEqual([...samples], [.5, -.25]);
  assert.equal(clip.played, 1 / 24000);
});

test("song playback resumes in 48 kHz stereo frames", () => {
  const channels = [];
  const context = {
    currentTime: 0,
    createGain: () => ({connect() {}, disconnect() {}}),
    createBufferSource: () => ({connect() {}, start() {}}),
    createBuffer(count, size, rate) {
      assert.deepEqual([count, size, rate], [2, 2, 48000]);
      return {duration: size / rate, getChannelData: i => channels[i] = new Float32Array(size)};
    },
  };
  const clip = new LiveAudio({mode: "song"}, context, 1);
  clip.queue(Int16Array.of(0, 0, 16384, -16384, 8192, 4096), performance.now(), true);
  clip.finish();
  assert.deepEqual([...channels[0]], [.5, .25]);
  assert.deepEqual([...channels[1]], [-.5, .125]);
  assert.equal(clip.duration, 3 / 48000);
  assert.equal(clip.played, 1 / 48000);
  clip.close();
});

test("speech adapts after a loud opening, ignores gaps and resets for replay", () => {
  const level = new PlaybackLevel(48000);
  const output = [block(0)];
  function play(value, blocks) {
    const input = [block(value)];
    for (let i = 0; i < blocks; i++) level.render(input, output, 1, true);
    return output[0].at(-1);
  }
  const opening = play(.28, 160);
  assert.ok(opening < .2);
  const soft = play(.055, 1400);
  assert.ok(soft > .055 && soft <= .11);
  const before = level.power;
  assert.equal(play(0, 500), 0);
  assert.equal(level.power, before);
  level.reset();
  assert.equal(play(.28, 160), opening);
});

test("mute and stereo peak protection leave the source unchanged", () => {
  const level = new PlaybackLevel(44100);
  const input = [block(.8), block(-.4)], output = [block(0), block(0)];
  level.reset(4);
  level.render(input, output, 4, true);
  assert.ok(output[0].every((v, i) => v > 0 && v <= Math.fround(.8) && v === -2 * output[1][i]));
  level.reset(0);
  level.render(input, output, 0, true);
  assert.ok(output.every(channel => channel.every(v => v === 0)));
  level.reset();
  level.render(input, output, 1, false);
  assert.deepEqual(output, [block(.8), block(-.4)]);
  assert.deepEqual(input, output);
});
