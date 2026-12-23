// Runs in the renderer's headless Chromium: draws Milkdrop for every channel
// (one canvas and one butterchurn each) from that channel's audio, and sends
// each frame to renderer.py as a JPEG. On the link, text messages carry "ch"
// (the channel's index); binary messages are [ch][kind][data]: kind 1 = PCM
// (u32 rate + int16 mono), 2 = a waveform ready to draw (1024 × uint8, from
// Music Assistant, already timed to the sound), 3 = a beat.
"use strict";

const cfg = { w: 640, h: 400, fps: 30, quality: 0.8 };
let ws = null, gl = "", bc = null, presets = {}, presetNames = [];
const chans = [];

// The browser draws 60 times a second, so a frame comes every 2nd, 3rd… of
// those: 25 asked for comes out as 20. What can really be reached:
const reach = () => 60 / Math.max(1, Math.ceil((1000 / cfg.fps - 2) / (1000 / 60)));

class Chan {
  constructor(i) {
    this.i = i;
    this.canvas = document.createElement("canvas");
    this.canvas.width = cfg.w; this.canvas.height = cfg.h;
    document.body.appendChild(this.canvas);
    Object.assign(this, {
      viz: null, names: presetNames.slice().sort(() => Math.random() - 0.5), idx: -1,
      run: false, cycle: 30, minFps: 0, delayMs: 200, loaded: 0, judgeFrom: Infinity, judgeMade: 0,
      slow: new Set(), busy: false, frames: 0, fpsT: 0, shownFps: 0, last: 0,
      // what really reaches the viewers: pictures sent, drawn ones that were skipped, and the time a JPEG takes
      sent: 0, dropped: 0, encMs: 0, shownDrawn: 0, shownDropped: 0, shownEnc: 0,
      ring: new Int16Array(1 << 17), written: 0, rate: 48000, lastPush: 0, timeBytes: new Uint8Array(1024),
      wave: new Uint8Array(1024), lastWave: 0, lastBeat: 0,
      changeOn: "beat", only: null, bass: 0, lastHeard: 0,
      locked: false,      // the preset stays until it is unlocked: no change by the clock, a beat or the minimum fps
      titleStyle: "white", title: "", titleAt: -Infinity,   // the song title, drawn over the picture for TITLE_MS
    });
    this.menu = new Menu(this);
    this.viz = bc.createVisualizer(new AudioContext(), this.canvas, {
      width: cfg.w, height: cfg.h, pixelRatio: 1, textureRatio: 1,
    });
    // a preset that hangs the GPU makes Chromium take the WebGL context away: the app is told which preset it was,
    // skips it and restarts Chromium (the picture would stay black otherwise)
    this.canvas.addEventListener?.("webglcontextlost", () => send({ type: "lost", ch: this.i, preset: this.names[this.idx] || "" }));
    this.next(0);
  }

  // ── audio: u32 rate + int16 mono, kept in a ring ─────────────────────────
  push(buf) {
    const dv = new DataView(buf);
    this.rate = dv.getUint32(0, true) || this.rate;
    const s = new Int16Array(buf, 4), r = this.ring, mask = r.length - 1;
    for (let i = 0; i < s.length; i++) r[(this.written + i) & mask] = s[i];
    this.written += s.length;
    this.lastPush = performance.now();
  }
  setWave(buf) {
    this.wave.set(new Uint8Array(buf, 0, Math.min(1024, buf.byteLength)));
    this.lastWave = performance.now();
  }
  // Beats from Music Assistant (bit 0 of flags: the first beat of a bar). It
  // knows them for tracks it has analysed, not for live radio.
  beat(flags) {
    this.lastBeat = performance.now();
    this.onBeat(this.lastBeat, !!(flags & 1));
  }
  // a preset change that is due waits for the beat, or for the downbeat
  onBeat(now, down) {
    if (this.locked || this.changeOn === "clock" || !(this.cycle > 0) || now - this.loaded <= this.cycle * 1000) return;
    if (this.changeOn === "beat") this.next();
    else if (down) this.next(0.3); // quick, so the change is seen on the downbeat
  }
  // Without those, listen for the beat: a jump in the bass. It can't tell which
  // beat starts a bar, so for "downbeat" any clear beat has to do.
  listen(a, t) {
    let y = 0, e = 0;
    for (let i = 0; i < a.length; i++) { y += 0.02 * (a[i] - 128 - y); e += y * y; }
    e /= a.length;
    const jump = e > 4 && e > this.bass * 1.5 && t - this.lastHeard > 280;
    this.bass += 0.03 * (e - this.bass);
    if (!jump) return;
    this.lastHeard = t;
    if (t - this.lastBeat > 4000) this.onBeat(t, true);
  }
  samples() {
    const now = performance.now(), tb = this.timeBytes;
    if (now - this.lastWave < 500) return this.wave;
    if (now - this.lastPush > 1000) return tb.fill(128);
    // The device sends samples ahead of what's heard (Bluetooth delay); hold back
    const behind = Math.max(0, ((this.lastPush + this.delayMs - now) * this.rate) / 1000);
    const end = Math.floor(this.written - behind), mask = this.ring.length - 1;
    for (let i = 0; i < tb.length; i++) {
      const pos = end - tb.length + i;
      tb[i] = pos < 0 ? 128 : 128 + (this.ring[pos & mask] >> 8);
    }
    return tb;
  }

  // ── presets ──────────────────────────────────────────────────────────────
  // With little time between changes the fade is shorter, and so is the time a
  // preset is judged in (choose), so that it is done before the next change.
  fits(secs, share) { return this.cycle > 0 ? Math.min(secs, this.cycle * share) : secs; }
  next(blend = this.fits(2.5, 0.25), step = 1) {
    // the list being played, if any of it exists here; without the slow ones, unless all are
    const mine = this.only ? this.names.filter((n) => this.only.has(n)) : [];
    const from = mine.length ? mine : this.names;
    const list = from.filter((n) => !this.slow.has(n));
    const pool = list.length ? list : from;
    if (pool.length === 1 && pool[0] === this.names[this.idx]) { this.loaded = performance.now(); return; }
    const cur = pool.indexOf(this.names[this.idx]);
    this.choose(pool[((cur < 0 ? -1 : cur) + step + pool.length) % pool.length], blend, true);
  }
  choose(name, blend = 0, judge = false) {
    if (!presets[name]) return;
    this.idx = this.names.indexOf(name);
    this.viz.loadPreset(presets[name], blend);
    this.loaded = performance.now();
    this.judge(judge, blend);
    this.status();
  }
  // Start judging the preset that is showing: after the fade and a moment to settle, the pictures really made
  // (drawn, read back from the GPU and made into a JPEG) are counted for a few seconds. Drawn alone is not enough:
  // a preset that is heavy on the GPU still "draws" at full speed while reading each picture back crawls.
  judge(on = true, blend = 0) {
    const name = this.names[this.idx];
    this.judgeFrom = on && this.minFps > 0 && name && !this.slow.has(name) ? performance.now() + (blend + this.fits(1.5, 0.15)) * 1000 : Infinity;
    this.judgeMade = 0;
  }
  status() {
    send({ type: "status", ch: this.i, gl, preset: this.names[this.idx] || "",
      // fps: pictures actually sent a second; drawFps: pictures drawn (the same unless the encoder can't keep up);
      // dropped: drawn pictures skipped in the last 2 s; encodeMs: the average time to make one JPEG
      fps: Math.round(this.shownFps * 10) / 10, drawFps: Math.round(this.shownDrawn * 10) / 10,
      dropped: this.shownDropped, encodeMs: Math.round(this.shownEnc * 10) / 10,
      maxFps: Math.round(reach()), presets: presetNames,
      slow: [...this.slow], beats: this.beats(), locked: this.locked });
  }
  // where the beats come from right now: "music" (Music Assistant), "heard" or ""
  beats() {
    const now = performance.now();
    return now - this.lastBeat < 4000 ? "music" : now - this.lastHeard < 4000 ? "heard" : "";
  }
  resize() {
    this.canvas.width = cfg.w; this.canvas.height = cfg.h;
    this.viz.setRendererSize(cfg.w, cfg.h);
  }

  frame(t) {
    if (!this.run || t - this.last < 1000 / cfg.fps - 2) return;
    this.last = t;
    const a = this.samples();
    this.listen(a, t);
    this.viz.render({ audioLevels: { timeByteArray: a, timeByteArrayL: a, timeByteArrayR: a } });
    // Snapshot now (the WebGL buffer is only valid in this task); skip a frame
    // if the last one is still being encoded or sent.
    if (!this.busy && ws?.readyState === 1 && ws.bufferedAmount < 2e6 * chans.length) {
      this.busy = true;
      const began = performance.now();
      // the buttons, if they show, drawn over the picture now, while it is still there
      // and the song title, while it shows
      const menu = this.menu.active(t), title = this.titleShows(t);
      const shot = menu || title ? this.menu.paint(this.canvas, t, menu, title) : this.canvas;
      shot.toBlob(async (b) => {
        if (began >= this.judgeFrom) this.judgeMade++;
        if (b && ws?.readyState === 1) {
          const jpeg = new Uint8Array(await b.arrayBuffer());
          const out = new Uint8Array(jpeg.length + 1);
          out[0] = this.i; out.set(jpeg, 1);
          ws.send(out);
          this.sent++; this.encMs += performance.now() - began;
        }
        this.busy = false;
      }, "image/jpeg", cfg.quality);
    } else {
      this.dropped++;           // drawn, but the last picture is still being made or sent
    }
    this.frames++;
    if (t - this.fpsT >= 2000) {
      const secs = (t - this.fpsT) / 1000;
      this.shownDrawn = this.frames / secs;
      this.shownFps = this.sent / secs;
      this.shownDropped = this.dropped;
      this.shownEnc = this.sent ? this.encMs / this.sent : 0;
      this.frames = this.sent = this.dropped = this.encMs = 0; this.fpsT = t;
      this.status();
    }
    if (t > this.judgeFrom && !this.locked) {   // a locked preset is kept, however slow
      const secs = (t - this.judgeFrom) / 1000;
      if (secs >= this.fits(3, 0.5)) {
        this.judgeFrom = Infinity;
        // asking for more than can be reached would skip every preset
        if (this.judgeMade / secs < Math.min(this.minFps, reach() * 0.9)) { this.slow.add(this.names[this.idx]); this.next(0); return; }
      }
    }
    // by the clock if that is the setting, if there are no beats, or if the right one doesn't come
    const over = t - this.loaded - this.cycle * 1000;
    if (!this.locked && this.cycle > 0 && over > 0 && (this.changeOn === "clock" || !this.beats() || over > 8000)) this.next();
  }

  titleShows(t) { return !!this.title && this.titleStyle !== "off" && t - this.titleAt < TITLE_MS; }

  handle(m) {
    switch (m.type) {
      case "run":
        if (m.on && !this.run) this.loaded = performance.now();   // the time it was closed doesn't count towards a change
        this.run = !!m.on; this.fpsT = performance.now(); this.frames = this.sent = this.dropped = this.encMs = 0; break;
      case "settings":
        if (m.cycle != null) this.cycle = Number(m.cycle);
        if (m.minFps != null && Number(m.minFps) !== this.minFps) {
          if (this.tuned) { this.slow.clear(); this.status(); } // another limit: judge them again
          this.minFps = Number(m.minFps);
          // the first preset is chosen before the settings come: judge it now (and the one showing at a new limit)
          if (this.judgeFrom === Infinity) { this.judge(); this.status(); }
        }
        if (m.changeOn) this.changeOn = m.changeOn;
        if (typeof m.locked === "boolean" && m.locked !== this.locked) { this.locked = m.locked; this.status(); }
        this.tuned = true;
        if (m.delayMs != null) this.delayMs = Number(m.delayMs);
        if (TITLE_STYLES.some(([k]) => k === m.titleStyle)) this.titleStyle = m.titleStyle;
        break;
      case "resume": if (presets[m.name]) this.choose(m.name, 0, true); break;   // the preset it was on before a restart (judged again)
      case "swipe": this.menu.touch(m.dir === "down" ? "down" : "up", 0.5, 0.5, performance.now()); break;   // from a settings page
      case "next": this.next(0, 1); break;
      case "prev": this.next(0, -1); break;
      case "preset": this.slow.delete(m.name); this.choose(m.name); break;
      case "touch": send({ type: "touched", id: m.id, close: this.menu.touch(m.gesture, m.x, m.y, performance.now()) }); break;
      case "pool": {
        this.menu.lists = m.lists && typeof m.lists === "object" ? m.lists : {};
        this.menu.playing = m.playing || "";
        this.only = Array.isArray(m.names) && m.names.length ? new Set(m.names) : null;
        // a list that was just chosen shows at once
        const here = this.only && this.names.some((n) => this.only.has(n));
        if (here && !this.only.has(this.names[this.idx])) this.next(0.5);
        break;
      }
      case "slow":
        for (const n of m.names || []) if (presets[n]) this.slow.add(n);
        if (this.slow.has(this.names[this.idx]) && !this.locked) this.next(0);   // not on one the app found too slow
        else this.status();
        break;
      case "forget_slow": this.slow.clear(); this.status(); break;
      // drawn by us (drawTitle), not by butterchurn, so it can be white or the inverse of the picture under it
      case "title": if (m.title) { this.title = String(m.title).slice(0, 200); this.titleAt = performance.now(); } break;
      case "status": this.status(); break;
    }
  }
}

// ── Buttons in the picture ──────────────────────────────────────────────────
// For a screen that shows the stream itself (a thin screen board), which can't
// draw buttons of its own: they are drawn into the picture it is sent. The
// board passes on its touches (POST /touch): hold shows or hides them, a tap
// presses one, and a tap on the picture hides them, or leaves Milkdrop when
// none show (renderer.py tells the board). A swipe changes the preset and
// shows its name for a moment. Only drawn while they show.
const HIDE_MS = 20000, FLASH_MS = 3000;
const pretty = (n) => String(n || "").replace(/\.milk$/i, "");
const CHANGE_ON = [["clock", "Right away"], ["beat", "On a beat"], ["downbeat", "On the downbeat"]];
// The song title: white with a dark edge, the inverse of the picture under it, or that with a dark edge as well
// (the inverse alone disappears where the picture is mid-grey), or none. The preset name, the buttons and the
// menus take the same look (white with an edge when the title is off). Same names in renderer.py.
const TITLE_STYLES = [["white", "White"], ["invert", "Inverted"], ["invert-outline", "Inverted + edge"], ["off", "Off"]];
const TITLE_MS = 6000, TITLE_FADE_IN = 400, TITLE_FADE_OUT = 1200;
function newListName(lists) {
  if (!lists.Favorites) return "Favorites";
  let n = 2;
  while (lists[`Favorites ${n}`]) n++;
  return `Favorites ${n}`;
}
function stepSeconds(v, way) {
  v = Math.round(Number(v) || 0);
  const by = way > 0 ? (v < 10 ? 1 : 5) : v <= 10 ? 1 : 5;
  return Math.min(600, Math.max(0, v + way * by));
}
function stepFps(v, way, max) {
  const next = Math.round(Number(v) || 0) + way;
  if (next < 5) return way > 0 ? 5 : 0;
  return Math.min(next, Math.max(5, Math.round(max)));
}
const seconds = (s) => (!s ? "never" : s < 60 ? `${s} s` : `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`);

class Menu {
  constructor(ch) {
    Object.assign(this, { ch, shown: false, panel: "", view: "", top: 0, sure: false, until: 0, flash: 0, hits: [], out: null, lists: {}, playing: "" });
  }
  active(now) {
    if (this.shown && now > this.until) this.hide();
    return this.shown || now < this.flash;
  }
  hide() { this.shown = false; this.panel = ""; this.sure = false; }
  // a gesture from the board, x and y 0…1; true: the board is to leave Milkdrop
  touch(g, x, y, now) {
    if (g === "next" || g === "prev") {
      this.ch.next(0, g === "next" ? 1 : -1);
      this.flash = now + FLASH_MS;
      if (this.shown) this.until = now + HIDE_MS;
      return false;
    }
    if (g === "down" || g === "up") {
      // swipe down: lock the preset that is playing; again while locked: show the Favorite panel to choose a list (or
      // start a new one), or, when it is a favorite already, take it out of every list it is in (it stays locked).
      // Swipe up: unlock.
      const c = this.ch, name = c.names[c.idx] || "";
      if (g === "up") c.locked = false;
      else if (!c.locked) c.locked = true;
      else if (name && !this.liked(name)) {
        this.shown = true;
        this.panel = "";
        this.open("favorite");
      } else if (name) {
        const lists = { ...this.lists };
        for (const [list, names] of Object.entries(this.lists)) {
          if (!names.includes(name)) continue;
          this.list({ op: "remove", name: list, preset: name });
          lists[list] = names.filter((n) => n !== name);                                   // shown at once; the app confirms
        }
        this.lists = lists;
      }
      c.status();
      this.settings({ locked: c.locked });
      this.flash = now + FLASH_MS;
      if (this.shown) this.until = now + HIDE_MS;
      return false;
    }
    if (g === "hold") {
      if (this.shown) this.hide();
      else { this.shown = true; this.until = now + HIDE_MS; }
      return false;
    }
    if (!this.shown) return true;
    this.until = now + HIDE_MS;
    const px = x * cfg.w, py = y * cfg.h;
    const hit = this.hits.find((h) => px >= h.x && px <= h.x + h.w && py >= h.y && py <= h.y + h.h);
    if (hit) { if (hit.act !== this.confirm) this.sure = false; hit.act(); }
    else if (this.panel) { this.panel = ""; this.sure = false; }
    else this.hide();
    return false;
  }
  liked(name) { return Object.values(this.lists).some((l) => l.includes(name)); }
  do(m) { send({ type: "do", ch: this.ch.i, m }); }
  list(m) { this.do({ type: "list", ...m }); }
  settings(change) {
    const c = this.ch;
    this.do({ type: "settings", cycle: c.cycle, minFps: c.minFps, delayMs: c.delayMs, changeOn: c.changeOn, titleStyle: c.titleStyle, ...change });
  }
  open(p) { this.panel = this.panel === p ? "" : p; this.top = 0; this.sure = false; if (p === "presets") this.view = this.playing; }

  // the picture with the song title and/or the buttons over it, on a 2D canvas of its own
  paint(gl, now, menu = true, title = false) {
    const w = cfg.w, h = cfg.h;
    if (!this.out || this.out.width !== w || this.out.height !== h) {
      this.out = document.createElement("canvas");
      this.out.width = w; this.out.height = h;
    }
    const g = this.out.getContext("2d");
    g.drawImage(gl, 0, 0, w, h);
    if (title) drawTitle(g, w, h, now, this.ch);
    if (menu) this.draw(g, w, h, now);
    return this.out;
  }

  draw(g, w, h, now) {
    const c = this.ch, u = Math.max(11, h / 24), H = Math.round(u * 2.3), pad = u * 0.7, gap = u * 0.45, m = u * 0.6;
    const hits = (this.hits = []);
    const font = (size, weight = 600) => (g.font = `${weight} ${Math.round(size)}px "DejaVu Sans", sans-serif`);
    const fit = (s, max) => {
      s = String(s);
      if (g.measureText(s).width <= max) return s;
      while (s.length > 1 && g.measureText(s + "…").width > max) s = s.slice(0, -1);
      return s + "…";
    };
    // the words and button edges take the same look as the song title: inverted (each letter the inverse of the
    // picture under it), inverted with a dark edge, or white with a dark edge (also when the title is off)
    const invert = c.titleStyle === "invert" || c.titleStyle === "invert-outline", edge = c.titleStyle !== "invert";
    const text = (s, x, y, align = "left", max = w) => {
      g.textAlign = align; g.textBaseline = "middle";
      s = fit(s, max);
      g.lineWidth = Math.max(2, u / 5); g.strokeStyle = "rgba(0,0,0,.85)"; g.lineJoin = "round";
      if (edge) g.strokeText(s, x, y);
      g.save();
      if (invert) g.globalCompositeOperation = "difference";
      g.fillStyle = "#fff"; g.fillText(s, x, y);
      g.restore();
    };
    // a chosen button or row: lighter, or (inverted) darker with a thicker edge, as a light fill would wash out the
    // inverse letters on it
    const ON = invert ? "on" : "rgba(255,255,255,.25)";
    const box = (x, y, bw, bh, fill) => {
      const on = fill === "on";
      g.beginPath(); g.roundRect(x, y, bw, bh, u * 0.35);
      if (fill) { g.fillStyle = on ? "rgba(0,0,0,.65)" : fill; g.fill(); }
      g.save();
      if (invert) g.globalCompositeOperation = "difference";
      g.lineWidth = Math.max(1.5, u / 8) * (on ? 2.2 : 1); g.strokeStyle = "#fff"; g.stroke();
      g.restore();
    };
    const size = (label) => g.measureText(label).width + pad * 2;
    const button = (x, y, label, act, { on = false, width = size(label), off = false } = {}) => {
      box(x, y, width, H, on ? ON : "rgba(0,0,0,.35)");
      g.globalAlpha = off ? 0.45 : 1;
      text(label, x + width / 2, y + H / 2, "center", width - pad);
      g.globalAlpha = 1;
      if (!off) hits.push({ x, y, w: width, h: H, act });
      return width;
    };
    const row = (x, y, items, right = false) => { // [label, act, opts]
      font(u);
      const sizes = items.map(([l, , o]) => o?.width ?? size(l));
      let at = right ? x - sizes.reduce((a, b) => a + b, 0) - gap * (items.length - 1) : x;
      items.forEach(([l, act, o], i) => { button(at, y, l, act, o); at += sizes[i] + gap; });
    };

    const now_ = c.names[c.idx] || "";
    font(u * 1.15);
    text((this.liked(now_) ? "★ " : "") + (c.locked ? "Locked · " : "") + (pretty(now_) || "No preset yet"), m, m + u * 0.7, "left", w - m * 2 - (this.shown ? u * 6 : 0));
    if (!this.shown) return;
    font(u * 0.75, 500);
    text(`${Math.round(c.shownFps)} fps${this.playing ? ` · playing ${this.playing}` : ""} · swipe for another`, m, m + u * 1.9, "left", w * 0.6);

    row(w - m, m, [["Hide", () => this.hide()]], true);
    const bottom = h - m - H;
    const liked = this.liked(now_);
    row(m, bottom, [["◀", () => c.next(0, -1)], ["▶", () => c.next(0, 1)], [`${liked ? "★" : "☆"} Favorite`, () => this.open("favorite"), { on: this.panel === "favorite" }]]);
    row(w - m, bottom, [["Presets", () => this.open("presets"), { on: this.panel === "presets" }], ["Settings", () => this.open("settings"), { on: this.panel === "settings" }]], true);

    // a panel above the buttons
    const pw = Math.min(w - m * 2, u * (this.panel === "favorite" ? 22 : 30)), top = m + u * 3, ph = bottom - gap - top;
    const px = this.panel === "favorite" ? m : w - m - pw;
    if (!this.panel) return;
    font(u);
    const lines = Math.max(1, Math.floor((ph - pad * 2 + gap) / (H + gap)));
    const used = (n) => n * H + (n - 1) * gap + pad * 2;
    const panel = (n) => { const ph2 = used(Math.min(n, lines)); const y = bottom - gap - ph2; box(px, y, pw, ph2, "rgba(0,0,0,.72)"); return y + pad; };
    const inner = pw - pad * 2, x0 = px + pad;
    const listRow = (y, label, act, opts = {}) => listRowAt(this, g, hits, x0, y, inner, H, gap, pad, u, label, act, { onFill: invert ? "on" : undefined, ...opts }, font, text, button, box);
    const names = Object.keys(this.lists);

    if (this.panel === "favorite") {
      const has = (n) => this.lists[n].includes(now_);
      const shown = names.slice(0, lines - 2);
      let y = panel(shown.length + 2);
      font(u * 0.85); text("Keep this preset in", x0, y + H / 2); y += H + gap;
      for (const n of shown) {
        listRow(y, `${has(n) ? "★" : "☆"} ${n}`, () => this.list({ op: has(n) ? "remove" : "add", name: n, preset: now_ }), { on: has(n), right: String(this.lists[n].length) });
        y += H + gap;
      }
      font(u); button(x0, y, "New list with it", () => this.list({ op: "create", name: newListName(this.lists), preset: now_ }), { width: inner });
      return;
    }

    if (this.panel === "settings") {
      let y = panel(5);
      const line = (label, value, act) => {
        font(u); text(label, x0, y + H / 2, "left", act ? inner - H * 2 - u * 6.4 - gap : inner - u * 8);
        if (act) {
          const b = H;
          button(x0 + inner - b, y, "+", () => act(1), { width: b });
          font(value.length > 9 ? u * 0.68 : u); text(value, x0 + inner - b - u * 3.2, y + H / 2, "center", u * 6.1);
          button(x0 + inner - b * 2 - u * 6.4, y, "−", () => act(-1), { width: b });
        } else text(value, x0 + inner, y + H / 2, "right");
        y += H + gap;
      };
      line(`Skip slower than (now ${Math.round(c.shownFps)} of ${Math.round(reach())})`, c.minFps ? `${c.minFps} fps` : "off", (way) => this.settings({ minFps: stepFps(c.minFps, way, reach()) }));
      line("Least time between switches", seconds(c.cycle), (way) => this.settings({ cycle: stepSeconds(c.cycle, way) }));
      const ts = Math.max(0, TITLE_STYLES.findIndex(([k]) => k === c.titleStyle));
      line("Song title & text", TITLE_STYLES[ts][1], (way) => this.settings({ titleStyle: TITLE_STYLES[(ts + way + TITLE_STYLES.length) % TITLE_STYLES.length][0] }));
      font(u); text("Then switch", x0, y + H / 2, "left", inner / 2);
      if (c.slow.size) { // a button to try the skipped ones again, beside it
        const label = `Try ${c.slow.size} skipped again`;
        const bw = Math.min(size(label), inner / 2);
        button(x0 + inner - bw, y, label, () => this.do({ type: "forget_slow" }), { width: bw });
      }
      y += H + gap;
      const bw = (inner - gap * 2) / 3;
      CHANGE_ON.forEach(([k, l], i) => { font(u * 0.85); button(x0 + i * (bw + gap), y, l, () => this.settings({ changeOn: k }), { on: c.changeOn === k, width: bw }); });
      return;
    }

    // presets: the lists as tabs, then the chosen one's presets, a page at a time
    if (this.view && !this.lists[this.view]) this.view = "";
    const all = this.view ? this.lists[this.view] : presetNames;
    let y = panel(lines);
    const tabs = [["All", ""], ...names.map((n) => [n, n])];
    font(u);
    let tx = x0;
    for (const [label, name] of tabs) {
      const tw = Math.min(size(label), inner / 2);
      if (tx + tw > x0 + inner - H) break;
      button(tx, y, label, () => { this.view = name; this.top = 0; this.sure = false; }, { on: this.view === name, width: tw });
      tx += tw + gap;
    }
    button(x0 + inner - H, y, "+", () => this.list({ op: "create", name: newListName(this.lists) }), { width: H });
    y += H + gap;
    const playingThis = this.playing === this.view;
    const actions = [[playingThis ? (this.view ? "Playing only these" : "Playing all") : this.view ? "Play only these" : "Play all",
      () => this.list({ op: "play", name: this.view }), { on: playingThis, off: !!this.view && !all.length }]];
    if (this.view) actions.push([this.sure ? "Delete it?" : "Delete", (this.confirm = () => {
      if (!this.sure) return void (this.sure = true);
      this.list({ op: "delete", name: this.view }); this.view = ""; this.sure = false;
    })]);
    row(x0, y, actions);
    y += H + gap;
    const room = lines - 2, paging = all.length > room, n = paging ? room : all.length;
    const per = paging ? room : n;
    this.top = Math.min(Math.max(0, this.top), Math.max(0, all.length - per));
    if (!all.length) { font(u * 0.8, 500); text("Nothing here yet: touch ☆ Favorite.", x0, y + H / 2, "left", inner); }
    const listW = inner - (paging ? H + gap : 0);
    for (let i = 0; i < per && this.top + i < all.length; i++) {
      const p = all[this.top + i], yy = y + i * (H + gap);
      const keep = { on: p === now_, right: c.slow.has(p) ? "slow" : "", remove: this.view ? () => this.list({ op: "remove", name: this.view, preset: p }) : null };
      listRowAt(this, g, hits, x0, yy, listW, H, gap, pad, u, pretty(p), () => this.do({ type: "preset", name: p }), { onFill: invert ? "on" : undefined, ...keep }, font, text, button, box);
    }
    if (paging) {
      font(u);
      button(x0 + inner - H, y, "▲", () => (this.top -= per), { width: H, off: this.top === 0 });
      button(x0 + inner - H, y + (per - 1) * (H + gap), "▼", () => (this.top += per), { width: H, off: this.top + per >= all.length });
    }
  }
}
// The song title, centred, fading in and out and growing a little: up to two lines, smaller if it has to be.
function drawTitle(g, w, h, now, c) {
  const age = now - c.titleAt;
  const alpha = Math.max(0, Math.min(1, age / TITLE_FADE_IN, (TITLE_MS - age) / TITLE_FADE_OUT));
  if (!(alpha > 0)) return;
  const max = w * 0.9;
  let size = h / 8, lines = [];
  for (; size >= h / 24; size *= 0.9) {
    g.font = `700 ${Math.round(size)}px "DejaVu Sans", sans-serif`;
    lines = [];
    let cur = "";
    for (const word of c.title.split(/\s+/).filter(Boolean)) {
      const next = cur ? `${cur} ${word}` : word;
      if (!cur || g.measureText(next).width <= max) cur = next;
      else { lines.push(cur); cur = word; }
    }
    if (cur) lines.push(cur);
    if (lines.length <= 2 && lines.every((l) => g.measureText(l).width <= max)) break;
  }
  lines = lines.slice(0, 2);
  const grow = 0.94 + 0.08 * Math.min(1, age / TITLE_MS), lh = size * 1.15;
  g.save();
  g.translate(w / 2, h / 2);
  g.scale(grow, grow);
  g.textAlign = "center"; g.textBaseline = "middle"; g.lineJoin = "round";
  g.lineWidth = Math.max(2, size / 9);
  g.globalAlpha = alpha;
  const each = (f) => lines.forEach((l, i) => f(l, (i - (lines.length - 1) / 2) * lh));
  if (c.titleStyle !== "invert") { g.strokeStyle = "rgba(0,0,0,.8)"; each((l, y) => g.strokeText(l, 0, y)); }
  // white "difference" over a colour is 255 minus that colour: the exact inverse of the picture under the letters
  if (c.titleStyle !== "white") g.globalCompositeOperation = "difference";
  g.fillStyle = "#fff";
  each((l, y) => g.fillText(l, 0, y));
  g.restore();
}

function listRowAt(_menu, g, hits, x0, y, rw0, H, gap, pad, u, label, act, { on = false, right = "", remove = null, onFill = "rgba(255,255,255,.18)" }, font, text, button, box) {
  const rw = rw0 - (remove ? H + gap : 0);
  if (on) box(x0, y, rw, H, onFill);
  font(u); text(label, x0 + pad / 2, y + H / 2, "left", rw - pad - (right ? u * 3 : 0));
  if (right) { font(u * 0.75, 500); text(right, x0 + rw - pad / 2, y + H / 2, "right"); }
  hits.push({ x: x0, y, w: rw, h: H, act });
  if (remove) { font(u); button(x0 + rw + gap, y, "×", remove, { width: H }); }
}

// ── Milkdrop: the engine once, then a channel per canvas ───────────────────
function setup(n) {
  if (!bc) {
    // What draws: the GPU or SwiftShader (shown in the app's log)
    const probe = document.createElement("canvas").getContext("webgl2");
    if (!probe) { send({ type: "nogl", error: "getContext('webgl2') gave nothing" }); return; }
    const dbg = probe.getExtension("WEBGL_debug_renderer_info");
    gl = dbg ? probe.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : "WebGL 2";
    bc = window.butterchurn.default || window.butterchurn;
    const packs = window.butterchurnPresets.default || window.butterchurnPresets;
    presets = packs.getPresets();
    presetNames = Object.keys(presets).sort((a, b) => a.localeCompare(b));
  }
  while (chans.length < n) chans.push(new Chan(chans.length));
  for (const c of chans) c.resize();
}

function frame(t) {
  requestAnimationFrame(frame);
  for (const c of chans) c.frame(t);
}

// ── Link to renderer.py ─────────────────────────────────────────────────────
function send(m) { if (ws?.readyState === 1) ws.send(JSON.stringify(m)); }
function connect() {
  const sock = new WebSocket(`ws://${location.host}/page`);
  sock.binaryType = "arraybuffer";
  sock.onmessage = (e) => {
    if (e.data instanceof ArrayBuffer) {
      const [i, kind] = new Uint8Array(e.data, 0, 2), ch = chans[i];
      if (!ch) return;
      // copy past the two header bytes, so the samples start on an even offset
      if (kind === 1 && e.data.byteLength > 6) ch.push(e.data.slice(2));
      else if (kind === 2) ch.setWave(e.data.slice(2));
      else if (kind === 3) ch.beat(new Uint8Array(e.data)[2] || 0);
      return;
    }
    const m = JSON.parse(e.data);
    if (m.type === "config") {
      cfg.w = m.width || cfg.w; cfg.h = m.height || cfg.h; cfg.fps = m.fps || cfg.fps;
      cfg.quality = (m.jpeg_quality || 80) / 100;
      setup(Math.max(1, m.channels || 1));
      return;
    }
    chans[m.ch || 0]?.handle(m);
  };
  sock.onclose = () => setTimeout(connect, 2000);
  ws = sock;
}
connect();
requestAnimationFrame(frame);
