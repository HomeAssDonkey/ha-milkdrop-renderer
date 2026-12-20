#!/usr/bin/env python3
"""Milkdrop renderer.

A weak device's GPU can't run Milkdrop, so it runs here instead:

  Music Assistant's MilkDrop Visualizer plugin ─ws─┐
  audio device ──ws /audio──────────────────────────┼─▶ this server ──ws /page──▶ headless Chromium
                                                    │                            (butterchurn, WebGL 2)
  kiosk <img src=/stream?channel=…> ◀── MJPEG ── this server ◀── JPEG frames ──┘

Channels: several visualizers at once, one per channel, so two speakers playing
different music each get their own. A channel has its own Milkdrop (a canvas in
the same Chromium page), its own stream (/stream?channel=garage), devices,
settings pages and tuning. Without `channels` in the options there is one
channel, "main", that behaves as before. A URL without ?channel= means the first
channel. A channel only draws while somebody watches it.

Following a Music Assistant player: a channel's `player` names one (by name or
id). While the channel is watched, the app subscribes to that player's waveform
from Music Assistant's own MilkDrop Visualizer plugin
(ws://<ma>:8095/milkdrop_visualizer?player=<id>). The plugin reads the audio
Music Assistant is already decoding for the player, so it works for any player
(Echo, Cast, Sendspin, AirPlay, …) without grouping, extra players or a
second stream. Each frame carries the time (on Music Assistant's clock) it is
heard at; the app syncs to that clock and hands Chromium each frame when it is
due, plus the delay setting. Beats from the plugin make preset changes land on a
beat.

Other sources, as before: devices that send their own audio to /audio.
A channel listens to one of them, chosen by name, address or id (`audio_device`,
or from a settings page, which is remembered in /data/state.json and wins over the
option; empty = any device). A channel with a `player` hears it unless a device is
chosen.

/control?channel=… is for settings pages (no audio): it takes the same commands
as /audio's text messages plus {"type":"source","device":"<name>"} and sends back
that channel's state.

The page link (/page): text messages carry "ch" (the channel's index); binary
messages are [ch][kind][data], kind 1 = PCM (u32 rate + int16 mono), 2 = a
waveform (1024 × uint8, 128 = silence), 3 = a beat (flags, bit 0 = downbeat).
"""
import asyncio
import collections
import json
import os
import re
import shutil
import struct
import sys
import time
from pathlib import Path

import aiohttp
from aiohttp import WSMsgType, web

HERE = Path(__file__).parent
WWW = HERE / "www"
PORT = int(os.environ.get("MILKDROP_PORT", "8098"))
BOUNDARY = "milkdropframe"
STATE_FILE = Path(os.environ.get("STATE_FILE", "/data/state.json"))
# what render.js starts with; changeOn: "beat", "downbeat" or "clock" (don't wait for the music)
# titleStyle: how the song title is drawn: "white", "invert" (the inverse of the picture under it), "invert-outline",
# or "off" (not shown); the preset name and the buttons in the picture follow it (white when "off")
TUNING = {"cycle": 30, "minFps": 0, "delayMs": 200, "changeOn": "beat", "locked": False,   # locked: keep this preset
          "titleStyle": "white"}
LIMITS = {"cycle": (0, 3600), "minFps": (0, 60), "delayMs": (0, 10000)}
CHANGE_ON = ("beat", "downbeat", "clock")
TITLE_STYLES = ("white", "invert", "invert-outline", "off")
MAX_LISTS, MAX_IN_LIST, LIST_NAME = 30, 2000, 40       # lists of favorite presets
LIVE_SECONDS = 3                                       # audio this recently = "sending audio"
MAX_CHANNELS = 8
# A picture that stays black while someone watches means the drawing page came up broken (seen after a restart
# for a new size): Chromium is restarted. A black JPEG is a few KB at any size, a real picture tens of KB.
BLACK_SECONDS = float(os.environ.get("BLACK_SECONDS", "10"))   # black (or no picture) this long: restart Chromium
BLACK_BYTES_PER_PIXEL = 0.012                          # a frame smaller than this per pixel counts as black
MAX_BLACK_RESTARTS = 3                                 # in a row, with no real picture in between
GRACE = float(os.environ.get("FEED_GRACE", "30"))      # keep the plugin feed this long after the last viewer
PCM, WAVE, BEAT = 1, 2, 3                              # kinds of binary message to the page
WAVE_TAG, BEAT_TAG = 22, 17                            # the plugin's binary frames


def log(msg):
    print(msg, flush=True)


def options():
    """App options from Home Assistant (/data/options.json), or defaults."""
    opts = {"width": 640, "height": 400, "fps": 30, "jpeg_quality": 80, "gpu": True, "audio_device": "",
            "music_assistant": "",
            "music_assistant_token": "", "channels": []}
    try:
        opts.update(json.loads(Path(os.environ.get("OPTIONS_FILE", "/data/options.json")).read_text()))
    except (OSError, ValueError):
        pass
    return opts


def load_state():
    try:
        x = json.loads(STATE_FILE.read_text())
        return x if isinstance(x, dict) else {}
    except (OSError, ValueError):
        return {}


PAGE_DOES = ("settings", "list", "next", "prev", "preset", "forget_slow")   # what the picture's buttons may ask


def clean_settings(m):
    """The known settings in m, with sound values only."""
    out = {}
    for k, (low, high) in LIMITS.items():
        v = m.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            out[k] = min(max(v, low), high)
    if m.get("changeOn") in CHANGE_ON:
        out["changeOn"] = m["changeOn"]
    if isinstance(m.get("locked"), bool):
        out["locked"] = m["locked"]
    if m.get("titleStyle") in TITLE_STYLES:
        out["titleStyle"] = m["titleStyle"]
    return out


def clean_names(x):
    """A list of preset names: text only, each once."""
    names = [n for n in x if isinstance(n, str) and 0 < len(n) <= 300] if isinstance(x, list) else []
    return list(dict.fromkeys(names))[:MAX_IN_LIST]


def list_name(x):
    return " ".join(x.split())[:LIST_NAME].strip() if isinstance(x, str) else ""


class Favorites:
    """Named lists of presets, shared by every channel (each channel chooses which one it plays)."""

    def __init__(self, saved):
        self.lists = {}
        for name, presets in (saved.items() if isinstance(saved, dict) else ()):
            if list_name(name) and len(self.lists) < MAX_LISTS:
                self.lists[list_name(name)] = clean_names(presets)

    def change(self, m):
        """Carries out {"op": ..., "name": ...}. The (old name, new name) it touched, or None if it can't."""
        op, name = m.get("op"), list_name(m.get("name"))
        if not name:
            return None
        preset = clean_names([m.get("preset")])
        if op == "create" and name not in self.lists and len(self.lists) < MAX_LISTS:
            self.lists[name] = preset
            return name, name
        if name not in self.lists:
            return None
        if op == "add" and preset and len(self.lists[name]) < MAX_IN_LIST:
            self.lists[name] = clean_names(self.lists[name] + preset)
        elif op == "remove" and preset:
            self.lists[name] = [p for p in self.lists[name] if p != preset[0]]
        elif op == "delete":
            del self.lists[name]
            return name, ""
        elif op == "rename":
            to = list_name(m.get("to"))
            if not to or (to in self.lists and to != name):
                return None
            self.lists = {to if k == name else k: v for k, v in self.lists.items()}
            return name, to
        else:
            return None
        return name, name


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]


def ma_base(addr):
    """'192.0.2.5', '192.0.2.5:8095' or 'http://192.0.2.5:8095/' → 'ws://192.0.2.5:8095'."""
    a = addr.strip().rstrip("/")
    a = re.sub(r"^http", "ws", a) if re.match(r"^(https?|wss?)://", a) else "ws://" + a
    hostpart = re.sub(r"^wss?://", "", a).split("/")[0]
    if not re.search(r":\d+$", hostpart):
        a = a.replace(hostpart, hostpart + ":8095", 1)
    return re.sub(r"/ws$", "", a)


def channel_specs(opts):
    """The channels from the options: [{id, name, player, device}]; one 'main' channel when none are given."""
    raw = opts.get("channels") if isinstance(opts.get("channels"), list) else []
    specs, seen = [], set()
    for c in raw:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()[:40]
        cid = slug(name)
        if not cid or cid in seen:
            continue
        seen.add(cid)
        player = c.get("player") or c.get("follow")         # `follow` is 0.4.0's name for it
        specs.append({"id": cid, "name": name, "player": str(player or "").strip(),
                      "device": str(c.get("audio_device") or "")})
        if len(specs) == MAX_CHANNELS:
            break
    if not specs:
        specs = [{"id": "main", "name": "", "player": str(opts.get("player") or "").strip(),
                  "device": str(opts.get("audio_device") or "")}]
    return specs


class MusicAssistant:
    """What the app needs from Music Assistant: its address, the token, and player ids by name."""

    def __init__(self, addr, token):
        self.base = ma_base(addr)
        self.token = token
        self.ids = {}                   # name (lower case) or id → player_id

    async def player_id(self, key, refresh=False):
        """A player's id, from its name or id (asks Music Assistant's API once, then remembers)."""
        k = key.strip().lower()
        if refresh or k not in self.ids:
            async with aiohttp.ClientSession() as s, s.ws_connect(f"{self.base}/ws", heartbeat=30,
                                                                   max_msg_size=32 << 20) as ws:
                await ws.send_str(json.dumps({"message_id": "auth", "command": "auth", "args": {"token": self.token}}))
                await ws.send_str(json.dumps({"message_id": "players", "command": "players/all"}))
                players = []
                async for msg in ws:
                    if msg.type != WSMsgType.TEXT:
                        continue
                    m = json.loads(msg.data)
                    if m.get("message_id") in ("auth", "players", "connection") and "error_code" in m:
                        raise RuntimeError(f"Music Assistant: {m.get('details') or m['error_code']}")
                    if m.get("message_id") == "players":
                        players += list(m.get("result") or [])
                        if not m.get("partial"):
                            break
            self.ids = {}
            for p in players:
                pid = p.get("player_id")
                if pid:
                    for n in (pid, p.get("name"), p.get("display_name")):
                        if n:
                            self.ids.setdefault(str(n).strip().lower(), pid)
        return self.ids.get(k)


class PluginFeed:
    """One channel's subscription to the MilkDrop Visualizer plugin: frames in, scheduled out to the page."""

    def __init__(self, channel):
        self.c = channel
        self.state = "off"
        self.error = ""
        self.offset_us = 0              # Music Assistant's clock minus ours
        self.best_rtt = None
        self.waves = collections.deque()
        self.beats = collections.deque()

    @staticmethod
    def now_us():
        return int(time.monotonic() * 1_000_000)

    async def set_state(self, s):
        if s != self.state:
            self.state = s
            log(f"{self.c.label()} ← {self.c.player}: {s}")
            await self.c.control_changed()

    def due(self, ts):
        """When a frame stamped with Music Assistant's time is heard, on our clock, plus the delay setting."""
        return ts - self.offset_us + int(float(self.c.tuning()["delayMs"]) * 1000)

    async def run(self):
        """Keep the feed while the channel is watched (and a little longer), retrying when it drops."""
        ma = self.c.r.ma
        if ma is None:
            return await self.set_state("needs music_assistant and music_assistant_token in the options")
        while True:
            if not self.c.watched():
                await self.set_state("idle (nobody watching)")
                await self.c.watch_event.wait()
                continue
            try:
                pid = await ma.player_id(self.c.player) or await ma.player_id(self.c.player, refresh=True)
                if not pid:
                    await self.set_state(f"no player called {self.c.player} in Music Assistant")
                else:
                    await self.session(ma, pid)
            except asyncio.CancelledError:
                raise
            except Exception as err:          # noqa: BLE001 - report and retry whatever went wrong
                await self.set_state(f"error: {str(err) or type(err).__name__}")
            await asyncio.sleep(5)

    async def session(self, ma, pid):
        url = f"{ma.base}/milkdrop_visualizer?player={pid}"
        async with aiohttp.ClientSession() as s, s.ws_connect(url, heartbeat=25, max_msg_size=1 << 20) as ws:
            await ws.send_str(json.dumps({"type": "auth", "token": ma.token}))
            self.best_rtt = None
            self.waves.clear()
            self.beats.clear()
            tasks = [asyncio.create_task(self.pinger(ws)), asyncio.create_task(self.pump())]
            try:
                async for msg in ws:
                    if msg.type == WSMsgType.BINARY:
                        self.frame(msg.data)
                    elif msg.type == WSMsgType.TEXT:
                        await self.text(json.loads(msg.data))
                    if not self.c.watched():
                        await ws.send_str(json.dumps({"type": "client/goodbye"}))
                        break
                if ws.close_code == 4001:
                    raise RuntimeError(f"Music Assistant refused the token ({ws.exception() or 'invalid'})")
                if ws.close_code and ws.close_code >= 4000:
                    raise RuntimeError(f"closed by Music Assistant ({ws.close_code})")
            finally:
                for t in tasks:
                    t.cancel()
        if not self.c.watched():
            return
        raise RuntimeError("Music Assistant closed the visualizer feed (is the MilkDrop Visualizer plugin on?)")

    def frame(self, b):
        if len(b) >= 9 + 1024 and b[0] == WAVE_TAG:
            ts = struct.unpack_from(">q", b, 1)[0]
            if self.waves and ts < self.waves[-1][0]:
                self.waves.clear()                     # the timeline jumped back (a seek)
            self.waves.append((ts, b[9:9 + 1024]))
        elif len(b) >= 10 and b[0] == BEAT_TAG:
            ts = struct.unpack_from(">q", b, 1)[0]
            if not self.beats or ts > self.beats[-1][0]:
                self.beats.append((ts, b[9:10]))

    async def text(self, m):
        t = m.get("type")
        if t == "auth_ok":
            await self.set_state("connected")
        elif t == "server/time":
            p = m.get("payload") or {}
            t1 = self.now_us()
            t0 = int(p.get("client_transmitted", t1))
            rtt = t1 - t0
            if self.best_rtt is None or rtt <= self.best_rtt * 1.5:
                self.best_rtt = rtt if self.best_rtt is None else min(self.best_rtt, rtt)
                self.offset_us = int(p.get("server_received", t0)) - (t0 + t1) // 2
        elif t in ("stream/start", "stream/clear", "stream/end"):
            self.waves.clear()
            self.beats.clear()
            if t == "stream/start":
                await self.set_state("streaming")
        elif t == "error":
            raise RuntimeError(m.get("message") or "error")

    async def pinger(self, ws):
        """Time sync with Music Assistant's clock: a burst at the start, then now and then."""
        n = 0
        while not ws.closed:
            await ws.send_str(json.dumps({"type": "client/time", "payload": {"client_transmitted": self.now_us()}}))
            n += 1
            await asyncio.sleep(0.2 if n < 8 else 10)

    async def pump(self):
        """Hand the page the newest waveform that is due, and each beat as it comes due (~60 times a second)."""
        while True:
            await asyncio.sleep(1 / 60)
            if not self.c.viewers or not self.c.wanted(self.c.plugin_info):
                continue
            now = self.now_us()
            wave = None
            while self.waves and self.due(self.waves[0][0]) <= now:
                ts, wave = self.waves.popleft()
            if wave is not None:
                self.c.plugin_info["last"] = time.monotonic()
                await self.c.to_page_bytes(WAVE, wave)
            while self.beats and self.due(self.beats[0][0]) <= now:
                _, flags = self.beats.popleft()
                await self.c.to_page_bytes(BEAT, flags)


class TitleFeed:
    """The song titles of a channel's Music Assistant `player`, for the page to show over the picture: the one playing
    when the channel starts being watched, then each new one. Only while the channel is watched."""

    def __init__(self, channel):
        self.c = channel
        self.last = None            # the title shown last on this watch
        self.error = ""

    async def run(self):
        ma = self.c.r.ma
        if ma is None:
            return
        while True:
            if not self.c.watched():
                self.last = None    # shown again when it is opened again
                await self.c.watch_event.wait()
                continue
            try:
                pid = await ma.player_id(self.c.player) or await ma.player_id(self.c.player, refresh=True)
                if pid:
                    await self.session(ma, pid)
            except asyncio.CancelledError:
                raise
            except Exception as err:          # noqa: BLE001 - report once and retry whatever went wrong
                e = str(err) or type(err).__name__
                if e != self.error:
                    log(f"{self.c.label()}: no song titles from Music Assistant ({e})")
                    self.error = e
            await asyncio.sleep(10)

    async def session(self, ma, pid):
        """Music Assistant's API sends every player's changes (player_updated events) once authenticated."""
        async with aiohttp.ClientSession() as s, s.ws_connect(f"{ma.base}/ws", heartbeat=30,
                                                               max_msg_size=32 << 20) as ws:
            await ws.send_str(json.dumps({"message_id": "auth", "command": "auth", "args": {"token": ma.token}}))
            await ws.send_str(json.dumps({"message_id": "players", "command": "players/all"}))
            async for msg in ws:
                if not self.c.watched():
                    return
                if msg.type != WSMsgType.TEXT:
                    continue
                m = json.loads(msg.data)
                if m.get("message_id") in ("auth", "players") and "error_code" in m:
                    raise RuntimeError(m.get("details") or m["error_code"])
                if m.get("message_id") == "players":
                    for p in m.get("result") or []:
                        if isinstance(p, dict) and p.get("player_id") == pid:
                            await self.media(p.get("current_media"))
                elif m.get("event") == "player_updated" and m.get("object_id") == pid:
                    await self.media((m.get("data") or {}).get("current_media"))
                self.error = ""

    async def media(self, cm):
        if not isinstance(cm, dict):
            return
        title, artist = (" ".join(str(cm.get(k) or "").split()) for k in ("title", "artist"))
        text = f"{artist} – {title}" if artist and title else title
        if text and text != self.last:
            self.last = text
            await self.c.to_page({"type": "title", "title": text})


class Channel:
    def __init__(self, r, idx, spec, state):
        self.r, self.idx, self.id, self.name = r, idx, spec["id"], spec["name"]
        self.player = spec["player"]
        self.sources = {}           # /audio websocket → {id, name, ip, last}: devices that send audio
        self.controllers = set()    # /control websockets: settings pages
        self.viewers = set()        # /stream responses
        self.unwatched_at = -1e9    # when the last viewer left
        self.watch_event = asyncio.Event()
        self.frame = None           # latest JPEG
        self.frame_event = asyncio.Event()
        self.lit = time.monotonic() # when a real (not black) picture last came, or when watching began
        self.drew = False           # a real picture came from this page: a black one now means it froze
        self.status = {"type": "status", "presets": [], "preset": "", "fps": 0}
        # Music Assistant's waveform of `player`: one more source to listen to
        self.plugin_info = {"id": "music-assistant", "name": self.player, "ip": "Music Assistant", "last": 0.0} if self.player else None
        self.feed = PluginFeed(self) if self.player else None
        self.titles = TitleFeed(self) if self.player else None
        if isinstance(state.get("device"), str):
            self.device = state["device"]
        elif spec["device"]:
            self.device = spec["device"]
        else:
            self.device = ""
        self.settings = clean_settings(state["settings"]) if isinstance(state.get("settings"), dict) else {}
        self.playing = list_name(state.get("playing"))      # the list of favorites presets come from; "" = all
        if self.playing not in r.favorites.lists:
            self.playing = ""
        self.slow = clean_names(state.get("slow"))          # found too slow on this machine (minFps)
        self.preset = clean_names([state.get("preset")])[0] if clean_names([state.get("preset")]) else ""   # where it was
        if self.player and "delayMs" not in self.settings:
            self.settings["delayMs"] = 0           # the plugin's frames are already timed to the sound

    def tuning(self):
        return {**TUNING, **self.settings}

    async def blame(self, name, why):
        """The preset `name` brought the drawing page down (froze it, lost the GPU, or was showing when Chromium
        died): it is not resumed after the restart, a lock on it is lifted, and with "Skip slower than" on it is
        skipped from now on, like one that was measured too slow."""
        if not name:
            return
        skip = self.tuning()["minFps"] > 0
        log(f"{self.label()}: {name} {why}" + ("; skipping it from now on" if skip else "; not coming back to it"))
        if self.preset == name:
            self.preset = ""
        if self.settings.get("locked"):
            self.settings["locked"] = False
            await self.control_changed()
        if skip and name not in self.slow:
            self.slow = clean_names(self.slow + [name])
        self.r.save_state()
        await self.to_page({"type": "slow", "names": self.slow})

    def watched(self):
        return bool(self.viewers) or time.monotonic() - self.unwatched_at < GRACE

    def label(self):
        return f"Channel {self.name}" if self.id != "main" else "Visualizer"

    # ── sources ──────────────────────────────────────────────────────────────
    def wanted(self, info):
        d = self.device.strip().lower()
        if not d:
            return True
        return d in (info["name"].lower(), info["ip"].lower(), info["id"])

    def source_list(self):
        now = time.monotonic()
        infos = list(self.sources.values()) + ([self.plugin_info] if self.plugin_info else [])
        return [{"id": i["id"], "name": i["name"], "ip": i["ip"], "live": now - i["last"] < LIVE_SECONDS}
                for i in infos]

    def control_state(self):
        return {"type": "control", "channel": self.id, "device": self.device, "sources": self.source_list(),
                "settings": self.tuning(), "lists": self.r.favorites.lists, "playing": self.playing,
                "player": None if not self.feed else {"name": self.player, "state": self.feed.state}}

    def state(self):
        return {"device": self.device, "settings": self.settings, "playing": self.playing,
                "slow": self.slow, "preset": self.preset}

    async def send_want(self):
        for ws, info in list(self.sources.items()):
            if not ws.closed:
                await ws.send_str(json.dumps({"type": "want", "on": bool(self.viewers) and self.wanted(info)}))

    async def to_controllers(self, m):
        text = json.dumps(m)
        for ws in list(self.controllers):
            if not ws.closed:
                await ws.send_str(text)

    async def control_changed(self):
        await self.to_controllers(self.control_state())

    async def to_page(self, m):
        await self.r.to_page({**m, "ch": self.idx})

    async def to_page_bytes(self, kind, b):
        await self.r.to_page_bytes(bytes([self.idx, kind]) + b)

    async def command(self, m):
        """A command from the listened-to device or a controller, for the page."""
        if m.get("type") == "settings":
            # only what it names: a page that doesn't know a setting must not reset it
            self.settings = {**self.settings, **clean_settings(m)}
            self.r.save_state()
            await self.control_changed()
            m = {"type": "settings", **self.tuning()}
        elif m.get("type") == "list":
            return await self.r.change_lists(self, m)
        elif m.get("type") in ("pool", "slow", "run", "config"):
            return                     # the app's own messages to the page
        await self.to_page(m)          # next / prev / preset / title / settings / forget_slow

    async def send_pool(self):
        """Tell the page which presets to choose from: the list being played, or all (null)."""
        await self.to_page({"type": "pool", "names": self.r.favorites.lists.get(self.playing) or None,
                            "lists": self.r.favorites.lists, "playing": self.playing})

    def heard_slow(self, names):
        """Remember the presets the page found too slow, so a restart doesn't have to find them again."""
        names = clean_names(names)
        if set(names) != set(self.slow):
            self.slow = names
            self.r.save_state()

    async def to_sources(self, m):
        text = json.dumps(m)
        for ws in list(self.sources):
            if not ws.closed:
                await ws.send_str(text)
        await self.to_controllers(m)

    async def viewers_changed(self):
        on = bool(self.viewers)
        if on:
            self.lit = time.monotonic()         # the black-picture clock starts with the first viewer
            self.watch_event.set()
            self.watch_event = asyncio.Event()
        else:
            self.unwatched_at = time.monotonic()
        log(f"{self.label()}: " + ("streaming" if on else "no viewers, paused"))
        await self.to_page({"type": "run", "on": on})
        await self.send_want()


class Renderer:
    def __init__(self, opts):
        self.opts = opts
        self.page = None
        self.gl = ""
        self.gpu = bool(opts.get("gpu", True))
        self.chromium = None
        self.black_restarts = 0     # Chromium restarts for a black picture since the last real one
        self.meant = False          # the page is going away because the app said so: no preset is to blame
        self.closing = False        # the app is shutting down
        self.later = set()          # tasks started from the page's socket
        ma = str(opts.get("music_assistant") or "").strip()
        token = str(opts.get("music_assistant_token") or "").strip()
        self.ma = MusicAssistant(ma, token) if ma and token else None
        state = load_state()
        self.favorites = Favorites(state.get("lists"))
        self.touches, self.touch_id = {}, 0      # touches waiting for the page's answer
        chstate = state.get("channels") if isinstance(state.get("channels"), dict) else {}
        specs = channel_specs(opts)
        if not chstate and specs[0]["id"] == "main":        # the state file of 0.3.x: one channel
            chstate = {"main": {k: state[k] for k in ("device", "settings") if k in state}}
        self.channels = [Channel(self, i, s, chstate.get(s["id"]) if isinstance(chstate.get(s["id"]), dict) else {})
                         for i, s in enumerate(specs)]
        self.by_id = {c.id: c for c in self.channels}

    def save_state(self):
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            # written beside it first: a power cut must not cost the lists
            new = STATE_FILE.with_name(STATE_FILE.name + ".new")
            new.write_text(json.dumps({"channels": {c.id: c.state() for c in self.channels},
                                       "lists": self.favorites.lists}))
            new.replace(STATE_FILE)
        except OSError as err:
            log(f"Could not save {STATE_FILE}: {err}")

    async def change_lists(self, channel, m):
        """A settings page's change to the favorites: {"type": "list", "op": create | add | remove | rename |
        delete | play, "name": ..., "preset": ..., "to": ...}. play with an empty name plays all presets."""
        if m.get("op") == "play":
            name = list_name(m.get("name"))
            if name and name not in self.favorites.lists:
                return
            channel.playing = name
            changed = [channel]
        else:
            touched = self.favorites.change(m)
            if touched is None:
                await channel.control_changed()         # show the page what there really is
                return
            changed = [c for c in self.channels if c.playing == touched[0]]
            for c in changed:
                c.playing = touched[1]
        self.save_state()
        for c in self.channels:         # every channel's buttons show the lists
            await c.send_pool()
        for c in self.channels:
            await c.control_changed()

    def channel(self, request):
        """The channel a request is for (?channel=…), or None."""
        cid = (request.query.get("channel") or "").strip().lower()
        return self.channels[0] if not cid else self.by_id.get(cid) or self.by_id.get(slug(cid))

    # ── the Chromium page ───────────────────────────────────────────────────
    async def page_ws(self, request):
        ws = web.WebSocketResponse(max_msg_size=8 << 20)
        await ws.prepare(request)
        if self.page is not None and not self.page.closed:
            self.meant = True
            await self.page.close()
        self.page = ws
        self.meant = False
        log("Render page connected")
        now = time.monotonic()
        for c in self.channels:
            c.lit = now                         # a fresh page gets the whole time to show a picture
            c.drew = False
        o = self.opts
        await self.to_page({"type": "config", "width": o["width"], "height": o["height"], "fps": o["fps"],
                            "jpeg_quality": o["jpeg_quality"], "channels": len(self.channels)})
        for c in self.channels:
            await c.to_page({"type": "settings", **c.tuning()})
            await c.to_page({"type": "slow", "names": c.slow})
            await c.send_pool()
            if c.preset:
                await c.to_page({"type": "resume", "name": c.preset})     # back on the preset it was playing
            await c.to_page({"type": "run", "on": bool(c.viewers)})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    if len(msg.data) > 1 and msg.data[0] < len(self.channels):
                        c = self.channels[msg.data[0]]
                        c.frame = msg.data[1:]
                        if not self.is_black(c.frame):
                            c.lit = time.monotonic()
                            c.drew = True
                            self.black_restarts = 0
                        c.frame_event.set()
                        c.frame_event = asyncio.Event()
                elif msg.type == WSMsgType.TEXT:
                    m = json.loads(msg.data)
                    if m.get("type") == "status":
                        if m.get("gl") and m["gl"] != self.gl:
                            self.gl = m["gl"]
                            log(f"Drawing with: {self.gl}")
                        i = m.pop("ch", 0)
                        if isinstance(i, int) and 0 <= i < len(self.channels):
                            self.channels[i].status = m
                            if m.get("preset") and m["preset"] != self.channels[i].preset:
                                self.channels[i].preset = m["preset"]     # kept, so a restart comes back to it
                                self.save_state()
                            if "slow" in m:
                                self.channels[i].heard_slow(m["slow"])
                            await self.channels[i].to_sources(m)
                    elif m.get("type") == "touched":
                        waiting = self.touches.get(m.get("id"))
                        if waiting and not waiting.done():
                            waiting.set_result(m.get("close") is True)
                    elif m.get("type") == "do":
                        # a button drawn in the picture (render.js): as from a settings page
                        i, cmd = m.get("ch"), m.get("m")
                        if isinstance(i, int) and 0 <= i < len(self.channels) and isinstance(cmd, dict) \
                                and cmd.get("type") in PAGE_DOES:
                            await self.channels[i].command(cmd)
                    elif m.get("type") == "lost":
                        # a preset hung the GPU and Chromium took WebGL away: the page can't draw any more
                        i = m.get("ch", 0)
                        if isinstance(i, int) and 0 <= i < len(self.channels):
                            c = self.channels[i]
                            await c.blame(clean_names([m.get("preset")])[0] if clean_names([m.get("preset")])
                                          else c.preset, "made the GPU give up (WebGL context lost)")
                        self.restart_chromium()
                    elif m.get("type") == "nogl":
                        log(f"No WebGL 2 ({m.get('error', '')})")
                        if self.gpu:
                            log("The GPU didn't work: switching to software rendering (slow)")
                            self.gpu = False
                            self.restart_chromium()
        finally:
            if self.page is ws:
                self.page = None
                if not self.meant and not self.closing:
                    t = asyncio.create_task(self.blame_crash([(c, c.preset) for c in self.channels]))
                    self.later.add(t)
                    t.add_done_callback(self.later.discard)
                for c in self.channels:
                    c.drew = False
            log("Render page disconnected")
        return ws

    async def blame_crash(self, showing):
        """Chromium went down by itself (crashed, or killed for memory): the preset showing is the likely cause,
        and coming back to it would bring it down again. Decided a moment later, so that the app shutting down
        (which stops Chromium too) is not taken for a crash."""
        await asyncio.sleep(2)
        if self.meant or self.closing:
            return
        for c, name in showing:
            await c.blame(name, "was showing when the drawing page went down")

    def restart_chromium(self):
        """Kill Chromium on purpose (run_chromium starts it again): the page going away is nobody's fault."""
        self.meant = True
        if self.chromium and self.chromium.returncode is None:
            self.chromium.kill()

    def is_black(self, jpeg):
        return len(jpeg) < BLACK_BYTES_PER_PIXEL * int(self.opts["width"]) * int(self.opts["height"])

    async def black_watch(self):
        """Restart Chromium when someone watches and no real picture has come for BLACK_SECONDS: the drawing
        page sometimes comes up drawing black (or nothing) and never recovers by itself."""
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            stuck = [c for c in self.channels if c.viewers and now - c.lit > BLACK_SECONDS]
            if not stuck:
                continue
            if self.black_restarts >= MAX_BLACK_RESTARTS:
                if self.black_restarts == MAX_BLACK_RESTARTS:
                    log(f"Still no picture after {MAX_BLACK_RESTARTS} Chromium restarts: leaving it alone")
                    self.black_restarts += 1
                continue
            self.black_restarts += 1
            log(f"{stuck[0].label()}: the picture has been black for {BLACK_SECONDS:g} s, restarting Chromium "
                f"({self.black_restarts} of {MAX_BLACK_RESTARTS})")
            for c in stuck:
                if c.drew:      # it had a picture on this page and lost it: the preset froze it
                    await c.blame(c.preset, f"froze the picture for {BLACK_SECONDS:g} s")
            for c in self.channels:
                c.lit = now + 20                # time for Chromium to start; the page connecting resets it
                c.drew = False
            self.restart_chromium()

    async def touch(self, request):
        """A touch on a screen that shows the picture itself (a thin screen board):
        POST /touch?channel=… {"gesture": "tap" | "hold" | "next" | "prev", "x": 0…1, "y": 0…1}.
        The picture's own buttons take it (render.js). Answers {"close": true} when it was a tap with no
        button under it: the screen is to leave Milkdrop."""
        c = self.channel(request)
        if c is None:
            raise web.HTTPNotFound(text="no such channel")
        try:
            m = await request.json()
            g = m["gesture"]
            x, y = (min(max(float(m.get(k, 0.5)), 0.0), 1.0) for k in ("x", "y"))
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text="expected {gesture, x, y}") from None
        if g not in ("tap", "hold", "next", "prev", "down", "up") or x != x or y != y:
            raise web.HTTPBadRequest(text="unknown gesture")
        close = g == "tap"
        if self.page is None or self.page.closed:
            if g in ("next", "prev"):
                await c.command({"type": g})
            elif g in ("down", "up"):        # no page to draw it: only the lock
                await c.command({"type": "settings", "locked": g == "down"})
            return web.json_response({"close": close, "buttons": False})
        self.touch_id += 1
        tid = self.touch_id
        self.touches[tid] = asyncio.get_running_loop().create_future()
        try:
            await c.to_page({"type": "touch", "id": tid, "gesture": g, "x": x, "y": y})
            close = await asyncio.wait_for(self.touches[tid], 1.5)
        except asyncio.TimeoutError:
            pass
        finally:
            self.touches.pop(tid, None)
        return web.json_response({"close": close, "buttons": True})

    async def to_page(self, m):
        if self.page is not None and not self.page.closed:
            await self.page.send_str(json.dumps(m))

    async def to_page_bytes(self, b):
        if self.page is not None and not self.page.closed:
            await self.page.send_bytes(b)

    # ── devices ─────────────────────────────────────────────────────────────
    async def audio_ws(self, request):
        c = self.channel(request)
        if c is None:
            raise web.HTTPNotFound(text="no such channel")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=1 << 20)
        await ws.prepare(request)
        ip = request.remote or ""
        info = {"id": f"{ip}#{len(c.sources) + 1}", "ip": ip, "last": 0.0,
                "name": (request.query.get("name") or "").strip()[:60] or ip}
        c.sources[ws] = info
        log(f"{info['name']} connected to /audio ({c.label()})" + ("" if c.wanted(info) else ", not the device listened to"))
        await ws.send_str(json.dumps(c.status))
        await ws.send_str(json.dumps({"type": "want", "on": bool(c.viewers) and c.wanted(info)}))
        await c.control_changed()
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    info["last"] = time.monotonic()
                    if c.viewers and c.wanted(info):
                        await c.to_page_bytes(PCM, msg.data)
                elif msg.type == WSMsgType.TEXT:
                    m = json.loads(msg.data)
                    if m.get("type") == "hello":
                        info["name"] = str(m.get("name") or "").strip()[:60] or info["ip"]
                        await c.send_want()
                        await c.control_changed()
                    elif c.wanted(info):
                        await c.command(m)
        finally:
            c.sources.pop(ws, None)
            log(f"{info['name']} disconnected from /audio")
            await c.control_changed()
        return ws

    async def control_ws(self, request):
        c = self.channel(request)
        if c is None:
            raise web.HTTPNotFound(text="no such channel")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=1 << 16)
        await ws.prepare(request)
        c.controllers.add(ws)
        await ws.send_str(json.dumps(c.control_state()))
        await ws.send_str(json.dumps(c.status))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    m = json.loads(msg.data)
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                if m.get("type") == "source":
                    c.device = str(m.get("device") or "").strip()[:60]
                    log(f"{c.label()}: audio is now heard from {c.device or 'any device'}")
                    self.save_state()
                    await c.send_want()
                    await c.control_changed()
                elif m.get("type") in ("settings", "next", "prev", "preset", "forget_slow", "title", "list"):
                    await c.command(m)
        finally:
            c.controllers.discard(ws)
        return ws

    async def ticker(self):
        """Settings pages see which sources are live right now."""
        while True:
            await asyncio.sleep(2)
            for c in self.channels:
                if c.controllers:
                    await c.control_changed()

    # ── the picture ─────────────────────────────────────────────────────────
    async def stream(self, request):
        c = self.channel(request)
        if c is None:
            raise web.HTTPNotFound(text="no such channel")
        resp = web.StreamResponse(headers={
            "Content-Type": f"multipart/x-mixed-replace; boundary={BOUNDARY}",
            "Cache-Control": "no-cache, no-store",
            "Access-Control-Allow-Origin": "*",
        })
        await resp.prepare(request)
        c.viewers.add(resp)
        if len(c.viewers) == 1:
            await c.viewers_changed()
        try:
            while True:
                try:
                    await asyncio.wait_for(c.frame_event.wait(), 1)
                except asyncio.TimeoutError:
                    if request.transport is None or request.transport.is_closing():
                        break                           # the viewer left while no frames came
                    continue
                if c.frame:
                    await resp.write(b"--%s\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                     % (BOUNDARY.encode(), len(c.frame)) + c.frame + b"\r\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            c.viewers.discard(resp)
            if not c.viewers:
                await c.viewers_changed()
        return resp

    async def index(self, _request):
        links = "".join(f"<a href='?channel={c.id}' style='color:#ccc;margin:0 .5em'>{c.name}</a>"
                        for c in self.channels) if len(self.channels) > 1 else ""
        return web.Response(content_type="text/html", text=(
            "<!doctype html><title>Milkdrop renderer</title>"
            "<body style='margin:0;background:#000;color:#ccc;font:16px sans-serif'>"
            f"<div style='position:fixed;top:4px;left:4px'>{links}</div>"
            "<img id=i style='width:100vw;height:100vh;object-fit:contain'>"
            "<script>document.getElementById('i').src='stream'+location.search</script>"))

    async def status_json(self, request):
        c = self.channel(request) or self.channels[0]
        return web.json_response({**c.status, "gl": self.gl, "viewers": len(c.viewers), "devices": len(c.sources),
                                  "page": self.page is not None, "device": c.device, "sources": c.source_list(),
                                  "channel": c.id, "player": c.control_state()["player"],
                                  "channels": [{"id": x.id, "name": x.name, "viewers": len(x.viewers),
                                                "player": x.player or None,
                                                "feed": x.feed.state if x.feed else None}
                                               for x in self.channels]})

    # ── headless Chromium, kept running ─────────────────────────────────────
    async def run_chromium(self):
        exe = os.environ.get("CHROMIUM_BIN") or shutil.which("chromium") or shutil.which("chromium-browser")
        if not exe:
            log("No Chromium found")
            return
        w, h = int(self.opts["width"]), int(self.opts["height"])
        while True:
            if os.environ.get("CHROMIUM_GL_FLAGS"):        # for testing elsewhere
                gl = os.environ["CHROMIUM_GL_FLAGS"].split()
            elif self.gpu:
                gl = ["--enable-gpu", "--use-angle=vulkan", "--enable-features=Vulkan",
                      "--disable-vulkan-surface", "--ignore-gpu-blocklist"]
            else:
                gl = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            args = [
                exe, "--headless=new", "--no-sandbox", "--disable-dev-shm-usage", *gl,
                "--mute-audio", "--no-first-run", "--disable-extensions",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", "--max-active-webgl-contexts=32",
                f"--window-size={w},{h}",
                "--user-data-dir=" + os.environ.get("CHROMIUM_PROFILE", "/tmp/milkdrop-chromium"),
                f"http://127.0.0.1:{PORT}/render.html",
            ]
            log(f"Starting Chromium ({'GPU' if self.gpu else 'software'}, {len(self.channels)} channel(s))")
            self.chromium = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            rc = await self.chromium.wait()
            log(f"Chromium exited ({rc}), restarting in 5 s")
            await asyncio.sleep(5)

    async def start(self, app):
        tasks = [self.run_chromium(), self.ticker(), self.black_watch()]
        for c in self.channels:
            if c.feed:
                tasks.append(c.feed.run())
            if c.titles:
                tasks.append(c.titles.run())
        app["tasks"] = [asyncio.create_task(t) for t in tasks]

    async def shutting_down(self, _app):
        self.closing = True

    async def stop(self, app):
        for t in app["tasks"]:
            t.cancel()
        self.restart_chromium()     # shutting down: no preset is to blame


def main():
    opts = options()
    r = Renderer(opts)
    app = web.Application()
    app.router.add_get("/", r.index)
    app.router.add_get("/stream", r.stream)
    app.router.add_get("/status", r.status_json)
    app.router.add_get("/audio", r.audio_ws)
    app.router.add_get("/control", r.control_ws)
    app.router.add_post("/touch", r.touch)
    app.router.add_get("/page", r.page_ws)
    app.router.add_static("/", WWW)
    app.on_startup.append(r.start)
    app.on_shutdown.append(r.shutting_down)
    app.on_cleanup.append(r.stop)
    names = ", ".join((c.name or c.id) + (f" ← {c.player}" if c.player else "") for c in r.channels)
    log(f"Milkdrop renderer on port {PORT}: {opts['width']}×{opts['height']} at up to {opts['fps']} fps; channels: {names}")
    web.run_app(app, host=os.environ.get("MILKDROP_HOST", "0.0.0.0"), port=PORT, print=None, access_log=None)


if __name__ == "__main__":
    sys.exit(main())
