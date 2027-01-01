import assert from "node:assert/strict";
import test from "node:test";
import { LiveAudio } from "../modules/voice/web/stream.js";

globalThis.document = {querySelector: () => null};
const { fillVoices, voiceName, voiceSlot, voiceSlotForId } = await import("../modules/voice/web/shared.js");
const { createMossOnline, mossIssue } = await import("../modules/voice/web/moss-online.js");
const { createOnline, createCredits } = await import("../modules/voice/web/online.js");
delete globalThis.document;

const model = "moss-tts-2.0-flash-preview";
const personal = "moss:" + "a".repeat(24), official = "moss:" + "b".repeat(24);
const breeze = "breeze:" + "a".repeat(24);

test("积分入口按平台同步，区分零余额、授权中和失败，不重复查询", async t => {
  const original = globalThis.fetch;
  const lines = new Map(), calls = [];
  globalThis.document = {querySelector(id) {
    if (!lines.has(id)) {
      const button = {setAttribute() {}}, span = {};
      lines.set(id, {button, span, classList: {toggle() {}}, querySelector: key => key === 'button' ? button : span});
    }
    return lines.get(id);
  }};
  t.after(() => { delete globalThis.document; globalThis.fetch = original; });
  const app = {connected:true, revision:0, state:{online:{connected:true, balance:1234}, moss:{connected:true}},
    applyState(next) { this.state = next; }};
  const show = createCredits(app);
  show('#agentBalance','online');
  show('#breezeBalance','online');
  show('#mossBalance','moss');
  const agent = lines.get('#agentBalance'), cloud = lines.get('#breezeBalance'), moss = lines.get('#mossBalance');
  assert.equal(agent.span.textContent,'可用积分 1,234');
  assert.equal(moss.button.textContent,'授权查询');
  globalThis.fetch = async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return Response.json({online:{connected:true, balance:0}, moss:{connected:true, balanceBusy:true}});
  };
  const first = agent.button.onclick();
  assert.equal(cloud.button.disabled, true);
  await cloud.button.onclick();
  await first;
  assert.equal(agent.span.textContent,'可用积分 0');
  assert.equal(cloud.span.textContent,agent.span.textContent);
  show('#agentBalance','moss');
  await moss.button.onclick();
  assert.equal(agent.span.textContent, '正在查询积分…');
  assert.equal(agent.button.disabled,true);
  assert.deepEqual(calls, [['/api/online',{action:'balance'}],['/api/moss',{action:'balance'}]]);
  app.state.moss = {connected:true,balance:'1,234.5'};
  show('#agentBalance','moss');
  assert.equal(agent.span.textContent,'可用积分 1,234.5');
  globalThis.fetch = async () => new Response('private', {status:400});
  await agent.button.onclick();
  assert.equal(moss.button.textContent,'重试');
  assert.equal(moss.span.textContent,'积分查询失败');
  assert.equal(cloud.span.textContent,'可用积分 0');
  show('#agentBalance',null);
  assert.equal(agent.hidden,true);
});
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
  assert.deepEqual(picker.options.filter(o => o.value).map(o => o.value), [personal]);
  assert.equal(fillVoices(picker, state, official, "mossVoice").id, official);
  assert.equal(picker.value, official);
  assert.deepEqual(picker.options.filter(o => !o.hidden).map(o => o.text), ["演示 · 私有"]);
  assert.equal(fillVoices(picker, state, personal, "mossVoice").id, personal);
  assert.deepEqual(picker.options.map(o => o.value), [personal]);
  const none = {moss: {voices: {[official]: state.moss.voices[official]}}};
  assert.equal(fillVoices(picker, none, "", "mossVoice"), undefined);
  assert.deepEqual(picker.options.map(o => o.value), [""]);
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
      models: [model], voices: connected ? {[personal]: state.moss.voices[personal]} : {},
      hasMore: connected, warning: connected ? "公开音色暂时不可用。" : ""}});
  };
  const render = createMossOnline(app, () => {});
  render();
  assert.equal(control("#enableMoss").disabled, true);
  await control("#testMoss").onclick();
  assert.equal(app.state.moss.connected, false);
  assert.equal(control("#enableMoss").disabled, false);
  await control("#enableMoss").onclick();
  assert.equal(app.state.moss.connected, true);
  assert.match(control("#mossSummary").textContent, /已加载 1 个私有音色.*公开音色暂时不可用/);
  assert.equal(mossIssue({...state, ...app.state}, model, personal), "");
  await control("#testMoss").onclick();
  assert.match(control("#mossMessage").textContent, /公开音色暂时不可用/);
  await control("#disableMoss").onclick();
  assert.equal(app.state.moss.connected, false);
  assert.deepEqual(requests, ["test", "enable", "refresh", "disable"].map(action => ["/api/moss", {action}]));
});

test("MOSS pages, search and selection use their own source and cursor, without changing the voice on failure", async t => {
  const controls = new Map(), requests = [], original = globalThis.fetch;
  const control = id => {
    if (!controls.has(id)) controls.set(id, {
      value: "", elements: [], classList: {add() {}, remove() {}}, append() {},
      replaceChildren(...items) { this.value = items[0]?.value || ""; this.selectedOptions = items; },
      add(item) { this.selectedOptions.push(item); this.value ||= item.value; },
      showModal() { this.open = true; }, close() { this.open = false; this.onclose(); },
    });
    return controls.get(id);
  };
  globalThis.document = {querySelector: control, createElement: () => ({})};
  globalThis.Option = class { constructor(text, value) { Object.assign(this, {text, value, dataset: {}}); } };
  t.after(() => { delete globalThis.document; delete globalThis.Option; globalThis.fetch = original; });
  const later = "moss:" + "d".repeat(24);
  const app = {
    catalog: {[model]: {online: true, provider: "moss"}}, revision: 0, studio: {update() {}},
    state: {...state, active: model, moss: {...state.moss, models: [model]}},
    applyState(next) { this.state = next; },
  };
  const target = {value: personal, replaceChildren(...options) { this.options = options; },
    focus() {}, dispatchEvent(event) { this.event = event.type; }};
  let fail = false;
  globalThis.fetch = async (url, options) => {
    assert.equal(url, "/api/moss");
    const data = JSON.parse(options.body);
    requests.push(data);
    if (fail) return new Response("暂时无法读取。", {status: 400});
    if (data.action === "choose") {
      return Response.json({choice: later, state: {...app.state, moss: {...app.state.moss,
        voices: {...state.moss.voices, [later]: state.moss.voices[official]}}}});
    }
    const key = data.source === "private" ? personal : data.after ? later : official;
    return Response.json({voices: {[key]: state.moss.voices[official]}, next: data.after ? null : "cursor+/="});
  };
  const online = createOnline(app, "x");
  await online.openPicker(model, target);
  assert.deepEqual(requests[0], {action: "page", source: "private", keyword: "", after: null});
  assert.ok(control("#pickerLanguage").hidden && control("#cloudLanguage").disabled);
  control("#voiceCatalog").value = "public";
  await control("#voiceCatalog").onchange();
  control("#voiceKeyword").value = " 晴天 ";
  control("#voiceKeyword").oninput();
  assert.equal(control("#selectVoice").disabled, true);
  await control("#findVoice").onclick();
  await control("#voiceNext").onclick();
  assert.deepEqual(requests.at(-1), {action: "page", source: "public", keyword: "晴天", after: "cursor+/="});
  assert.equal(control("#voiceNext").disabled, true);
  fail = true;
  await control("#voicePrev").onclick();
  assert.equal(requests.at(-1).after, null);
  assert.equal(control("#officialVoice").value, later);
  assert.equal(target.value, personal);
  fail = false;
  await control("#pickerForm").onsubmit({preventDefault() {}});
  assert.deepEqual(requests.at(-1), {action: "choose", model, voice: later});
  assert.equal(target.value, later);
  assert.deepEqual(target.options.filter(o => !o.hidden).map(o => o.value), [personal]);
  assert.equal(target.event, "change");
  assert.equal(control("#pickerDialog").open, false);

  const other = "breeze-tts-2";
  app.catalog[other] = {online: true, provider: "breeze"};
  app.state.online = {connected: true, models: {[other]: ["zh"]}, voices: {}};
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(url);
    return Response.json({page: 1, pages: 2, total: 25, voices: {demo: {name: "晴", language: "zh"}}});
  };
  await online.openPicker(other, target);
  assert.equal(calls[0], "/api/online/voices?page=1&type=personal");
  assert.equal(control("#mossSearch").hidden, true);
  assert.equal(control("#pickerLanguage").hidden, false);
  assert.equal(control("#cloudLanguage").value, "zh");
  assert.equal(control("#voiceNext").disabled, false);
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
