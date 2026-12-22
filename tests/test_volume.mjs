import assert from "node:assert/strict";
import test from "node:test";
import { PlaybackLevel } from "../modules/voice/web/stream.js";

const block = value => new Float32Array(128).fill(value);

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
