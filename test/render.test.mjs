// render.js with a stand-in for butterchurn and a clock that runs when told to.
// Run: node --test test/render.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const code = readFileSync(new URL("../milkdrop-renderer/rootfs/app/www/render.js", import.meta.url), "utf8");

function page({ fps = 25, every = () => 1 } = {}) {
  let now = 1000, tick = null, sock = null, ticks = 0;
  const shown = [], sent = [];
  const names = ["a", "b", "c", "d", "e", "f"];
  const presets = Object.fromEntries(names.map((n) => [n, { n }]));
  const viz = { loadPreset: (p, blend) => shown.push({ at: now, name: p.n, blend }), render() {}, setRendererSize() {} };
  const canvas = () => ({ getContext: () => ({ getExtension: () => null }), toBlob() {} });
  class WS {
    constructor() { sock = this; this.readyState = 1; this.bufferedAmount = 0; }
    send(t) { if (typeof t === "string") sent.push(JSON.parse(t)); }
  }
  const window = { butterchurn: { createVisualizer: () => viz }, butterchurnPresets: { getPresets: () => presets } };
  vm.runInNewContext(code, {
    window, document: { createElement: canvas, body: { appendChild() {} } }, location: { host: "x" },
    performance: { now: () => now }, requestAnimationFrame: (f) => (tick = f), WebSocket: WS,
    AudioContext: class {}, setTimeout, console,
  });
  const say = (m) => sock.onmessage({ data: JSON.stringify({ ch: 0, ...m }) });
  say({ type: "config", width: 64, height: 40, fps, channels: 1 });
  say({ type: "run", on: true });
  return {
    shown, sent, say, names,
    bytes: (kind, ...b) => sock.onmessage({ data: new vm.Script("x => x").runInNewContext({}) && toBuffer([0, kind, ...b]) }),
    status: () => sent.filter((m) => m.type === "status").at(-1),
    // 60 ticks a second; every(name) > 1 makes that preset heavy: only each nth tick comes
    run(secs, each = () => {}) {
      for (const end = now + secs * 1000; now < end;) {
        now += 1000 / 60; ticks++;
        each(now);
        if (ticks % every(shown.at(-1)?.name) === 0) tick(now);
      }
    },
  };
  function toBuffer(a) { return Uint8Array.from(a).buffer; }
}
// render.js checks `instanceof ArrayBuffer`; give the page this realm's
const original = vm.runInNewContext;
vm.runInNewContext = (c, g) => original(c, { ...g, ArrayBuffer, Uint8Array, Int16Array, DataView });

// beats every half second, a bar of four; the first one at 0
const music = (p, t0 = 1000) => {
  let n = 0;
  return (now) => { while (now >= t0 + n * 500) p.bytes(3, n++ % 4 === 0 ? 1 : 0); };
};

for (const [changeOn, grid] of [["downbeat", 2000], ["beat", 500]]) {
  test(`${changeOn}: never before the minimum time, then on the next ${changeOn}`, () => {
    const p = page();
    p.say({ type: "settings", cycle: 3, changeOn, minFps: 0, delayMs: 0 });
    p.run(30, music(p));
    const gaps = p.shown.slice(1).map((s, i) => s.at - p.shown[i].at);
    assert.ok(gaps.length >= 6, gaps);
    for (const g of gaps.slice(1)) assert.ok(g >= 3000 && g <= 3000 + grid + 20, `gap ${g}`);
    for (const s of p.shown.slice(1)) assert.ok((s.at - 1000) % grid < 20, `off the beat by ${(s.at - 1000) % grid} ms`);
  });
}

test("clock: changes when the time is up, whatever the music does", () => {
  const p = page();
  p.say({ type: "settings", cycle: 3.3, changeOn: "clock" });
  p.run(20, music(p));
  for (const [i, s] of p.shown.slice(2).entries()) assert.ok(Math.abs(s.at - p.shown[i + 1].at - 3300) < 70);
});

test("no beats at all: still changes", () => {
  const p = page();
  p.say({ type: "settings", cycle: 3, changeOn: "downbeat" });
  p.run(10);
  assert.ok(p.shown.length >= 4);
});

test("radio without known beats: a kick in the sound is heard, and the change lands on one", () => {
  const p = page();
  p.say({ type: "settings", cycle: 3, changeOn: "downbeat" });
  let kick = -1e9, n = 0, next = 0;
  p.run(30, (now) => {
    if (now < next) return;
    next = now + 23;
    if (now >= 1000 + n * 600) { kick = now; n++; }
    const loud = 100 * Math.exp(-(now - kick) / 60) + 4;
    const wave = Array.from({ length: 1024 }, (_, i) => Math.round(128 + loud * Math.sin((2 * Math.PI * 60 * i) / 44100)));
    p.bytes(2, ...wave);
  });
  assert.equal(p.status().beats, "heard");
  const late = p.shown.slice(2).map((s) => (s.at - 1000) % 600);
  assert.ok(late.length >= 5 && late.every((ms) => ms < 120), `after the kick by ${late.map(Math.round)}`);
});

test("only the chosen list is played; an empty choice plays everything again", () => {
  const p = page();
  p.say({ type: "pool", names: ["b", "e", "gone"] });
  assert.ok(["b", "e"].includes(p.shown.at(-1).name), "shown at once");
  const from = p.shown.length;
  for (let i = 0; i < 4; i++) p.say({ type: "next" });
  assert.deepEqual(new Set(p.shown.slice(from).map((s) => s.name)), new Set(["b", "e"]));
  p.say({ type: "pool", names: null });
  for (let i = 0; i < 6; i++) p.say({ type: "prev" });
  assert.equal(new Set(p.shown.slice(-6).map((s) => s.name)).size, 6);
});

test("presets below the minimum frame rate are skipped, and one picked by hand is kept", () => {
  const heavy = (n) => (n === "b" || n === "d" ? 5 : 1); // 12 a second
  for (const cycle of [2, 6, 30]) {
    const q = page({ fps: 30, every: heavy });
    q.say({ type: "settings", cycle, changeOn: "clock", minFps: 20 });
    q.run(cycle * 14);
    assert.deepEqual(q.status().slow.sort(), ["b", "d"], `every ${cycle} s`);
  }
  const p = page({ fps: 30, every: heavy });
  p.say({ type: "settings", cycle: 6, changeOn: "clock", minFps: 20 });
  p.run(90);
  assert.deepEqual(p.status().slow.sort(), ["b", "d"]);
  const seen = p.shown.length;
  p.run(60);
  assert.ok(!p.shown.slice(seen).some((s) => s.name === "b" || s.name === "d"));
  p.say({ type: "preset", name: "b" });
  p.run(5.5);
  assert.equal(p.shown.at(-1).name, "b");
  p.say({ type: "settings", minFps: 10 });
  assert.deepEqual(p.status().slow, [], "another limit: judged again");
});

test("a minimum above what the settings allow does not skip everything", () => {
  const p = page({ fps: 25 });
  p.say({ type: "settings", cycle: 6, changeOn: "clock", minFps: 24 });
  p.run(60);
  assert.equal(p.status().maxFps, 20); // 25 asked for: every third tick of 60
  assert.ok(Math.abs(p.status().fps - 20) < 0.6);
  assert.deepEqual(p.status().slow, []);
});
