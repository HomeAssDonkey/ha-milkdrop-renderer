// render.js with a stand-in for butterchurn and a clock that runs when told to.
// Run: node --test test/render.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const code = readFileSync(new URL("../milkdrop-renderer/rootfs/app/www/render.js", import.meta.url), "utf8");

function page({ fps = 25, every = () => 1, encodeMs = null } = {}) { // the picture is 64×40 unless told
  let now = 1000, tick = null, sock = null, ticks = 0;
  const shown = [], sent = [];
  const names = ["a", "b", "c", "d", "e", "f"];
  const presets = Object.fromEntries(names.map((n) => [n, { n }]));
  const viz = { loadPreset: (p, blend) => shown.push({ at: now, name: p.n, blend }), render() {}, setRendererSize() {} };
  // a 2D context that draws nothing; text is 8 px a letter
  // what is set on it is kept in `sets`, and fillText calls in `filled` (with the blend mode at the time)
  const sets = [], filled = [];
  let blend = "source-over";
  const ctx2d = new Proxy({}, {
    get: (_, k) => (k === "measureText" ? (s) => ({ width: String(s).length * 8 })
      : k === "fillText" ? (s) => filled.push({ s: String(s), blend })
      : k === "restore" ? () => { blend = "source-over"; } : () => {}),
    set: (_, k, v) => { sets.push([k, v]); if (k === "globalCompositeOperation") blend = v; return true; },
  });
  const blobs = [], pending = [], listeners = {};
  const canvas = () => ({
    addEventListener: (k, f) => { listeners[k] = f; },
    getContext: (kind) => (kind === "2d" ? ctx2d : { getExtension: () => null }),
    // without encodeMs a picture is never made; with it, each takes that long (a number, or a function of the time)
    toBlob(f) { blobs.push(this); if (encodeMs == null) f(null); else pending.push({ f, due: now + (typeof encodeMs === "function" ? encodeMs(now) : encodeMs) }); },
  });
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
    shown, sent, say, names, blobs, sets, filled,
    lose: () => listeners.webglcontextlost(),
    touch(gesture, x = 0.5, y = 0.5) {
      sock.onmessage({ data: JSON.stringify({ ch: 0, type: "touch", id: ++ticks, gesture, x, y }) });
      return sent.filter((m) => m.type === "touched").at(-1).close;
    },
    bytes: (kind, ...b) => sock.onmessage({ data: new vm.Script("x => x").runInNewContext({}) && toBuffer([0, kind, ...b]) }),
    status: () => sent.filter((m) => m.type === "status").at(-1),
    // like run, but pictures finish when their time is up, and are sent
    async runEncoding(secs) {
      for (const end = now + secs * 1000; now < end;) {
        now += 1000 / 60; ticks++;
        while (pending.length && pending[0].due <= now) await pending.shift().f({ arrayBuffer: async () => new ArrayBuffer(100) });
        tick(now);
      }
    },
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
  assert.ok(Math.abs(p.status().drawFps - 20) < 0.6);
  assert.deepEqual(p.status().slow, []);
});

test("the buttons in the picture: hold shows them, taps press them, and a tap on nothing leaves", () => {
  const p = page({ fps: 30 });
  p.say({ type: "pool", names: null, lists: {}, playing: "" });
  p.run(1);
  const plain = p.blobs.at(-1);
  assert.equal(p.touch("tap"), true, "nothing showing: leave Milkdrop");
  const before = p.shown.length;
  assert.equal(p.touch("next"), false);
  assert.equal(p.shown.length, before + 1, "a swipe changes the preset");
  assert.equal(p.touch("hold"), false);
  p.run(0.2);
  assert.notEqual(p.blobs.at(-1), plain, "the picture now has the buttons drawn over it");
  // 64×40 picture: u = 11, bottom row at y 40 - 6.6 - 25 ≈ 8…34; ☆ Favorite is the third button
  const does = () => p.sent.filter((m) => m.type === "do").map((m) => m.m);
  assert.equal(p.touch("tap", 0.5, 0.05), false, "on the picture: only hides them");
  assert.equal(p.touch("tap"), true, "then a tap leaves");
  p.touch("hold");
  p.run(0.1);
  assert.equal(does().length, 0);
  p.run(25);
  assert.equal(p.touch("tap"), true, "they hide by themselves after a while");
});

test("the buttons send what they do to the app, which keeps it", () => {
  const p = page({ fps: 30, w: 720, h: 450 });
  p.say({ type: "config", width: 720, height: 450, fps: 30, channels: 1 });
  p.say({ type: "pool", names: null, lists: { Favorites: ["a"] }, playing: "" });
  p.touch("hold");
  p.run(0.1);
  const at = (x, y) => p.touch("tap", x / 720, y / 450);
  const does = () => p.sent.filter((m) => m.type === "do").map((m) => m.m);
  at(175, 417); p.run(0.1); // ☆ Favorite
  at(100, 353); p.run(0.1); // New list with it
  assert.deepEqual(does().at(-1), { type: "list", op: "create", name: "Favorites 2", preset: p.shown.at(-1).name });
  at(650, 417); p.run(0.1); // Settings
  at(674, 147); p.run(0.1); // + beside "Skip slower than"
  const set = does().at(-1);
  assert.equal(set.type, "settings");
  assert.equal(set.minFps, 5);
  at(674, 198); p.run(0.1); // + beside the least time
  assert.equal(does().at(-1).cycle, 35);
  at(674, 250); p.run(0.1); // + beside "Song title"
  assert.equal(does().at(-1).titleStyle, "invert");
  at(560, 353); p.run(0.1); // On the downbeat
  assert.equal(does().at(-1).changeOn, "downbeat");
});

test("the frame rate is what is sent: a slow encoder shows as dropped pictures, not as 30 fps", async () => {
  const fast = page({ fps: 30, encodeMs: 20 });
  await fast.runEncoding(10);
  let st = fast.status();
  assert.ok(Math.abs(st.fps - 30) < 1.5 && Math.abs(st.drawFps - 30) < 1.5, JSON.stringify(st));
  assert.equal(st.dropped, 0);
  assert.ok(st.encodeMs >= 15 && st.encodeMs <= 40, `encodeMs ${st.encodeMs}`);

  const slow = page({ fps: 30, encodeMs: 40 }); // longer than the 33 ms between pictures: every other one is skipped
  await slow.runEncoding(10);
  st = slow.status();
  assert.ok(Math.abs(st.drawFps - 30) < 1.5, `drawn ${st.drawFps}`);
  assert.ok(st.fps > 12 && st.fps < 18, `sent ${st.fps}`);
  assert.ok(st.dropped >= 24 && st.dropped <= 36, `dropped ${st.dropped} in 2 s`);
  assert.ok(st.encodeMs >= 35, `encodeMs ${st.encodeMs}`);
});

test("swipe down locks the preset: nothing changes it by itself; swipe up unlocks it", () => {
  const p = page({ fps: 30 });
  p.say({ type: "settings", cycle: 3, changeOn: "clock", minFps: 0, delayMs: 0 });
  p.run(10);
  assert.ok(p.shown.length >= 3, `it changes by the clock: ${p.shown.length} presets in 10 s`);
  assert.equal(p.touch("down"), false, "locking does not leave Milkdrop");
  assert.equal(p.status().locked, true);
  const was = p.shown.length;
  p.run(30);
  assert.equal(p.shown.length, was, "locked: no change in 30 s");
  assert.equal(p.touch("next"), false);
  assert.equal(p.shown.length, was + 1, "a swipe sideways still changes it by hand");
  assert.equal(p.touch("up"), false);
  assert.equal(p.status().locked, false);
  p.run(10);
  assert.ok(p.shown.length >= was + 3, "unlocked: it changes by the clock again");
});

test("a locked preset is kept on a beat too, and even when it is slower than the minimum fps", () => {
  const p = page({ fps: 30, every: () => 3 });   // every preset is heavy: 20 fps
  p.say({ type: "settings", cycle: 3, changeOn: "beat", minFps: 28, delayMs: 0 });
  p.touch("down");
  const was = p.shown.length;
  p.run(30, music(p));
  assert.equal(p.shown.length, was, "no change on a beat, and the slow preset is not skipped");
  assert.deepEqual(p.status().slow, []);
});

test("swipe down again while locked shows the lists to choose from; swipe up only unlocks", () => {
  const p = page({ fps: 30, w: 720, h: 450 });
  p.say({ type: "config", width: 720, height: 450, fps: 30, channels: 1 });
  p.say({ type: "pool", names: null, lists: { Favorites: ["a"] }, playing: "" });
  p.say({ type: "preset", name: "c" });
  p.run(0.1);
  const listed = () => p.sent.filter((m) => m.type === "do" && m.m.type === "list").map((m) => m.m);
  p.touch("down"); // locks
  p.run(0.1);
  assert.equal(p.touch("tap", 0.5, 0.05), true, "locking shows no buttons: a tap still leaves");
  p.touch("down"); // again: the Favorite panel, nothing added yet
  p.run(0.1);
  assert.deepEqual(listed(), []);
  assert.equal(p.touch("tap", 100 / 720, 353 / 450), false, "a button was hit"); // New list with it
  assert.deepEqual(listed(), [{ type: "list", op: "create", name: "Favorites 2", preset: "c" }]);
  assert.equal(p.status().locked, true);
  p.touch("up");
  assert.equal(p.status().locked, false);
  p.touch("up");
  assert.equal(listed().length, 1, "up never adds anything");
});

test("swipe down on a locked favorite takes it out of every list it is in, and it stays locked", () => {
  const p = page({ fps: 30 });
  p.say({ type: "pool", names: null, lists: { Favorites: ["c", "a"], Rock: ["c"], Jazz: ["b"] }, playing: "" });
  p.say({ type: "preset", name: "c" });
  const listed = () => p.sent.filter((m) => m.type === "do" && m.m.type === "list").map((m) => m.m);
  p.touch("down"); // locks
  assert.deepEqual(listed(), []);
  p.touch("down"); // a favorite already: out of Favorites and Rock, Jazz untouched
  assert.deepEqual(listed(), [{ type: "list", op: "remove", name: "Favorites", preset: "c" },
                              { type: "list", op: "remove", name: "Rock", preset: "c" }]);
  assert.equal(p.status().locked, true, "still locked");
  p.touch("down"); // not a favorite any more: the lists to choose from again, nothing sent by itself
  assert.equal(listed().length, 2);
});

test("closing Milkdrop and opening it again stays on the same preset, however long it was closed", () => {
  const p = page({ fps: 30 });
  p.say({ type: "settings", cycle: 3, changeOn: "clock", minFps: 0, delayMs: 0 });
  p.say({ type: "preset", name: "e" });
  p.run(1);
  p.say({ type: "run", on: false });
  p.run(120); // closed for two minutes: the time doesn't count
  const was = p.shown.length;
  p.say({ type: "run", on: true });
  p.run(1);
  assert.equal(p.shown.length, was, "no change as it opens");
  assert.equal(p.shown.at(-1).name, "e");
  p.run(5);
  assert.ok(p.shown.length > was, "and it goes on changing by the clock after that");
});

test("resume: back on the preset it was playing before a restart", () => {
  const p = page({ fps: 30 });
  p.say({ type: "resume", name: "f" });
  assert.equal(p.shown.at(-1).name, "f");
  p.say({ type: "resume", name: "no such preset" });
  assert.equal(p.shown.at(-1).name, "f");
});

test("the song title is drawn over the picture for a few seconds, then the picture goes out as it is", () => {
  const p = page({ fps: 30 });
  p.run(0.5);
  const plain = p.blobs.at(-1);
  p.say({ type: "title", title: "Let Him In Anyway" });
  p.run(1);
  assert.notEqual(p.blobs.at(-1), plain, "while the title shows, the picture is the one with the title on it");
  assert.ok(p.filled.length, "the title is drawn");
  p.run(6);
  assert.equal(p.blobs.at(-1), plain, "after it, the picture is sent straight from Milkdrop again");
});

for (const [style, inverse, edge] of [["white", false, true], ["invert", true, false], ["invert-outline", true, true]]) {
  test(`title style ${style}: ${inverse ? "the inverse of the picture" : "white"}${edge ? ", with a dark edge" : ""}`, () => {
    const p = page({ fps: 30 });
    p.say({ type: "settings", titleStyle: style });
    p.say({ type: "title", title: "Song" });
    p.run(1);
    const text = p.filled.filter((f) => f.s === "Song");
    assert.ok(text.length);
    assert.ok(text.every((f) => (f.blend === "difference") === inverse));
    assert.equal(p.sets.some(([k, v]) => k === "strokeStyle" && /rgba\(0,0,0/.test(v)), edge);
  });
}

test("an unknown title style is ignored", () => {
  const p = page({ fps: 30 });
  p.say({ type: "settings", titleStyle: "invert" });
  p.say({ type: "settings", titleStyle: "rainbow" });
  p.say({ type: "title", title: "Song" });
  p.run(1);
  assert.ok(p.filled.filter((f) => f.s === "Song").every((f) => f.blend === "difference"));
});

test("a long title is split over two lines and made smaller, not cut", () => {
  const p = page({ fps: 30 });
  p.say({ type: "config", width: 640, height: 400, fps: 30, channels: 1 });
  p.say({ type: "title", title: "A Very Long Song Title That Will Not Fit On One Line At All Even When It Is Drawn Quite Small Today" });
  p.run(1);
  const lines = [...new Set(p.filled.map((f) => f.s))];
  assert.equal(lines.length, 2, lines.join(" | "));
  assert.equal(lines.join(" "), "A Very Long Song Title That Will Not Fit On One Line At All Even When It Is Drawn Quite Small Today");
});

test("a preset that is heavy on the GPU is skipped: it draws at full speed but its pictures come slowly", async () => {
  let p = null;
  p = page({ fps: 30, encodeMs: () => (p?.shown.at(-1)?.name === "c" ? 150 : 10) });
  p.say({ type: "settings", cycle: 6, changeOn: "clock", minFps: 15 });
  await p.runEncoding(90);
  assert.deepEqual(p.status().slow, ["c"]);
});

test("the preset resumed after a restart is judged too", () => {
  const p = page({ fps: 30, every: (n) => (n === "f" ? 5 : 1) });
  p.say({ type: "settings", cycle: 30, changeOn: "clock", minFps: 20 });
  p.say({ type: "resume", name: "f" });
  p.run(8);
  assert.deepEqual(p.status().slow, ["f"]);
  assert.notEqual(p.shown.at(-1).name, "f");
});

test("the first preset, chosen before the settings come, is judged once they do", () => {
  let first = null;
  const p = page({ fps: 30, every: (n) => (n === first ? 5 : 1) });
  first = p.shown[0].name;
  p.say({ type: "settings", cycle: 30, changeOn: "clock", minFps: 20 });
  p.run(8);
  assert.deepEqual(p.status().slow, [first]);
});

test("told that the preset showing is too slow (the app found it brought the page down), it moves on", () => {
  const p = page({ fps: 30 });
  p.say({ type: "settings", cycle: 30, changeOn: "clock", minFps: 20 });
  const now = p.shown.at(-1).name;
  p.say({ type: "slow", names: [now] });
  assert.notEqual(p.shown.at(-1).name, now);
  assert.ok(p.status().slow.includes(now));
});

test("WebGL taken away: the app is told which preset did it", () => {
  const p = page({ fps: 30 });
  p.say({ type: "preset", name: "d" });
  p.lose();
  assert.deepEqual(p.sent.at(-1), { type: "lost", ch: 0, preset: "d" });
});

test("title style off: a title that comes is not drawn", () => {
  const p = page({ fps: 30 });
  p.say({ type: "settings", titleStyle: "off" });
  p.run(0.5);
  const plain = p.blobs.at(-1);
  p.say({ type: "title", title: "Band – Song" });
  p.run(1);
  assert.equal(p.blobs.at(-1), plain, "the picture goes out as it is");
  assert.equal(p.filled.length, 0);
});
