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

The plugin can't read every stream: for a radio station it connects but sends no
audio. So a channel with a `player` also has its own silent Sendspin player in
Music Assistant ("Milkdrop <channel>", SendspinSource): approved once in Music
Assistant, it is grouped with the channel's player (Grouper: automatically while
the channel is watched, the player plays and the plugin sends nothing, unless
`auto_group` is off) and gets the same audio, stamped with when it is heard.

Other sources, as before: devices that send their own audio to /audio.

One source is drawn at a time. A channel listens to one chosen by name, address
or id (`audio_device`, or from a settings page, which is remembered in
/data/state.json and wins over the option). With none chosen, the channel picks
(Channel.choose): the plugin while its waveforms arrive, else its Sendspin player,
else a device; a source that is drawn stays drawn while it sends audio, and the
plugin only takes over once its waveforms have kept coming for STEADY seconds without a break (on a radio station
it sends a short burst now and then, which must not take over).

/control?channel=… is for settings pages (no audio): it takes the same commands
as /audio's text messages plus {"type":"source","device":"<name>"} and sends back
that channel's state.

The page link (/page): text messages carry "ch" (the channel's index); binary
messages are [ch][kind][data], kind 1 = PCM (u32 rate + int16 mono), 2 = a
waveform (1024 × uint8, 128 = silence), 3 = a beat (flags, bit 0 = downbeat).
"""
import asyncio
import collections
import contextlib
import json
import os
import re
import shutil
import struct
import sys
import time
import urllib.parse
from array import array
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
NO_AUDIO, STREAMING = "connected, no audio", "streaming"   # the plugin feed's state once connected
# Choosing a channel's source (Channel.choose) and grouping its Sendspin player (Grouper)
STEADY = float(os.environ.get("SOURCE_STEADY", "5"))   # plugin waveforms this long without a break: it takes over
RUN_GAP = 1.0                                          # a gap in a source's audio longer than this is a break
JOIN_AFTER = float(os.environ.get("GROUP_JOIN_AFTER", "6"))      # playing, plugin silent this long: join the group
LEAVE_AFTER = float(os.environ.get("GROUP_LEAVE_AFTER", "30"))   # plugin sending this long while joined: leave
JOIN_RETRY = float(os.environ.get("GROUP_RETRY", "60"))          # after a failed join or leave
SENDSPIN_PORT = 8927                                   # Music Assistant's Sendspin server
# The picture reaches the screen ~0.1 s after it is drawn: audio from Music Assistant (the plugin's waveforms and the
# Sendspin player's samples) is drawn that much before it is heard. The `picture_lead_ms` option (Renderer.lead_us);
# 100 is the lead the Odroid's feed used.
PICTURE_LEAD_MS = 100
MAX_PICTURE_LEAD_MS = 1000
# The plugin's waveforms (local files) are often quieter than the radio, which is loudness-normalised and compressed:
# the `plugin_gain` option (percent) scales them for the picture only; nothing heard changes (Renderer.gain).
PLUGIN_GAIN = 100
MIN_PLUGIN_GAIN, MAX_PLUGIN_GAIN = 25, 800
SENDSPIN_FPS = 30                                      # PCM messages to the page per second


def log(msg):
    print(msg, flush=True)


def options():
    """App options from Home Assistant (/data/options.json), or defaults."""
    opts = {"width": 640, "height": 400, "fps": 30, "jpeg_quality": 80, "gpu": True, "audio_device": "",
            "music_assistant": "",
            "music_assistant_token": "", "auto_group": True, "picture_lead_ms": PICTURE_LEAD_MS,
            "plugin_gain": PLUGIN_GAIN, "channels": []}
    try:
        opts.update(json.loads(Path(os.environ.get("OPTIONS_FILE", "/data/options.json")).read_text()))
    except (OSError, ValueError):
        pass
    return opts


def picture_lead_us(opts):
    """The `picture_lead_ms` option in µs, kept to 0…MAX_PICTURE_LEAD_MS (the default when missing or not a number)."""
    v = opts.get("picture_lead_ms", PICTURE_LEAD_MS)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
        v = PICTURE_LEAD_MS
    return int(min(max(v, 0), MAX_PICTURE_LEAD_MS) * 1000)


def plugin_gain(opts):
    """The `plugin_gain` option in percent, kept to MIN…MAX_PLUGIN_GAIN (the default when missing or not a number)."""
    v = opts.get("plugin_gain", PLUGIN_GAIN)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
        v = PLUGIN_GAIN
    return int(min(max(v, MIN_PLUGIN_GAIN), MAX_PLUGIN_GAIN))


def gain_table(percent):
    """A bytes.translate table that scales a waveform (uint8, 128 = silence) by percent and clips it to 0…255, or None
    for 100 (left as it is)."""
    if percent == 100:
        return None
    g = percent / 100
    return bytes(min(255, max(0, round(128 + (b - 128) * g))) for b in range(256))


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


def sendspin_url(ma_ws_base):
    """Music Assistant's Sendspin server, on the same host as its API: 'ws://192.0.2.5:8095' → 'ws://192.0.2.5:8927/sendspin'."""
    host = urllib.parse.urlsplit(ma_ws_base).hostname or "localhost"
    return f"ws://{'[' + host + ']' if ':' in host else host}:{SENDSPIN_PORT}/sendspin"


def heard(info, now=None):
    """A source sent audio just now. `since` is when it started sending after a gap of LIVE_SECONDS, `run` when it
    last started after any break (RUN_GAP)."""
    now = time.monotonic() if now is None else now
    if now - info["last"] >= LIVE_SECONDS:
        info["since"] = now
    if now - info["last"] > RUN_GAP:
        info["run"] = now
    info["last"] = now


def steady(info, secs, now=None):
    """The source has sent audio without a break (no gap over RUN_GAP) for secs, up to now."""
    now = time.monotonic() if now is None else now
    return info is not None and now - info["last"] < RUN_GAP and info["last"] - info.get("run", info["last"]) >= secs


def live(info, now=None):
    return info is not None and (time.monotonic() if now is None else now) - info["last"] < LIVE_SECONDS


def mono16(raw, channels):
    """Interleaved little-endian int16 → mono int16 bytes."""
    if channels == 1:
        return raw[:len(raw) // 2 * 2]
    st = array("h")
    st.frombytes(raw[:len(raw) // (2 * channels) * 2 * channels])
    if sys.byteorder != "little":
        st.byteswap()
    mono = array("h", [sum(st[i:i + channels]) // channels for i in range(0, len(st), channels)])
    if sys.byteorder != "little":
        mono.byteswap()
    return mono.tobytes()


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
        """When a frame stamped with Music Assistant's time is to be drawn, on our clock: when it is heard, less the
        picture's lag, plus the delay setting."""
        return ts - self.offset_us - self.c.r.lead_us + int(float(self.c.tuning()["delayMs"]) * 1000)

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
            heard(self.c.plugin_info)                  # the plugin is sending audio (not only connected)
        elif len(b) >= 10 and b[0] == BEAT_TAG:
            ts = struct.unpack_from(">q", b, 1)[0]
            if not self.beats or ts > self.beats[-1][0]:
                self.beats.append((ts, b[9:10]))

    async def text(self, m):
        t = m.get("type")
        if t == "auth_ok":
            await self.set_state(NO_AUDIO)
        elif t == "server/time":
            p = m.get("payload") or {}
            t1 = self.now_us()
            t0 = int(p.get("client_transmitted", t1))
            rtt = t1 - t0
            if self.best_rtt is None or rtt <= self.best_rtt * 1.5:
                self.best_rtt = rtt if self.best_rtt is None else min(self.best_rtt, rtt)
                self.offset_us = int(p.get("server_received", t0)) - (t0 + t1) // 2
        elif t in ("stream/start", "stream/clear", "stream/end"):
            # stream/start comes even when no audio follows (a radio station): "streaming" waits for waveforms
            self.waves.clear()
            self.beats.clear()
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
            if self.state in (NO_AUDIO, STREAMING):
                await self.set_state(STREAMING if live(self.c.plugin_info) else NO_AUDIO)
            if not self.c.viewers or not self.c.drawing(self.c.plugin_info):
                # not drawn: what comes due is dropped, so a switch back doesn't replay it
                now = self.now_us()
                while self.waves and self.due(self.waves[0][0]) <= now:
                    self.waves.popleft()
                while self.beats and self.due(self.beats[0][0]) <= now:
                    self.beats.popleft()
                continue
            now = self.now_us()
            wave = None
            while self.waves and self.due(self.waves[0][0]) <= now:
                ts, wave = self.waves.popleft()
            if wave is not None:
                if self.c.r.gain_table is not None:
                    wave = wave.translate(self.c.r.gain_table)
                await self.c.to_page_bytes(WAVE, wave)
            while self.beats and self.due(self.beats[0][0]) <= now:
                _, flags = self.beats.popleft()
                await self.c.to_page_bytes(BEAT, flags)


class SendspinSource:
    """A channel's own silent Sendspin player in Music Assistant ("Milkdrop <channel>"). Grouped there with the
    channel's player, it is sent the same audio, each chunk stamped with when it is heard; the samples go to the page
    as PCM at that moment (less the picture's lag). Its key and pairing are kept in /data/sendspin/<channel>/, so an
    update or restart is the same player and needs no new approval. Nothing else depends on it: when aiosendspin is
    missing or Music Assistant can't be reached, it only says so in its state."""
    # What it tells Music Assistant it can hold (about 20 s at 48 kHz stereo). The buffer holds more than that, so it
    # never has to drop chunks that are still to come due; `dropped` in /status counts any it had to.
    BUFFER_CAPACITY = 4_000_000
    MAX_BYTES = 4 * BUFFER_CAPACITY

    def __init__(self, channel, url, state_dir):
        self.c = channel
        self.url = url
        self.dir = Path(state_dir)
        self.name = f"Milkdrop {channel.name}".strip() if channel.id != "main" else "Milkdrop"
        self.info = {"id": "sendspin", "name": self.name, "ip": "Sendspin", "last": 0.0, "since": 0.0, "run": 0.0}
        self.state = "off"
        self.client = None
        self.client_id = ""             # the Sendspin client id (its public key); not Music Assistant's player id
        self.allowed = None             # Music Assistant lets it play (None: can't tell)
        self.buf = collections.deque()  # [server_ts_us, rate, channels, bytes]
        self.bytes = 0                  # in buf
        self.dropped = 0                # chunks dropped because the buffer was full (should stay 0)
        self.sent = collections.deque() # (time, peak) of each PCM message to the page in the last 2 s

    async def set_state(self, s):
        if s != self.state:
            self.state = s
            log(f"{self.c.label()}: Sendspin player \"{self.name}\": {s}")
            await self.c.control_changed()

    # The client's callbacks run inside its reader: never let one raise.
    def on_chunk(self, ts, data, fmt, _send_ahead=0):
        try:
            pcm = fmt.pcm_format
            if getattr(fmt.codec, "value", fmt.codec) != "pcm" or pcm.bit_depth != 16:
                return
            self.buf.append([ts, pcm.sample_rate, pcm.channels, data])
            self.bytes += len(data)
            while self.bytes > self.MAX_BYTES and len(self.buf) > 1:
                self.bytes -= len(self.buf.popleft()[3])
                self.dropped += 1
            heard(self.info)
        except Exception as err:          # noqa: BLE001
            log(f"{self.c.label()}: Sendspin: bad audio chunk ignored ({err})")

    def on_clear(self, msg):
        p = msg.payload
        if p.roles is not None and "player" not in p.roles:
            return
        if p.from_timestamp is None:
            self.clear()
        else:
            self.buf = collections.deque(x for x in self.buf if x[0] < p.from_timestamp)
            self.bytes = sum(len(x[3]) for x in self.buf)

    def on_end(self, roles):
        if roles is None or "player" in roles:
            self.clear()

    def clear(self):
        self.buf.clear()
        self.bytes = 0

    def diagnostics(self):
        """For /status: whether the audio really reaches the picture."""
        c, now = self.client, time.monotonic()
        while self.sent and now - self.sent[0][0] > 2:
            self.sent.popleft()
        d = {"chunks": len(self.buf), "bytes": self.bytes, "dropped": self.dropped,
             "sent_per_s": round(len(self.sent) / 2, 1), "peak": max((x[1] for x in self.sent), default=0)}
        if c is not None:
            with contextlib.suppress(Exception):
                d["synced"] = bool(c.is_time_synchronized())
            if self.buf:
                with contextlib.suppress(Exception):
                    due = self.due_us()
                    d["first_due_s"] = round((c.compute_play_time(self.buf[0][0]) - due) / 1e6, 2)
                    d["last_due_s"] = round((c.compute_play_time(self.buf[-1][0]) - due) / 1e6, 2)
        return d

    def due_us(self):
        return self.client.now_us() + self.c.r.lead_us

    def read(self):
        """The samples whose moment has come, as (mono int16 bytes, rate)."""
        c = self.client
        if c is None or not self.buf:
            return b"", 0
        due = self.due_us()
        out, rate = [], 0
        while self.buf:
            ts, r, ch, data = self.buf[0]
            if rate and r != rate:
                break
            start = c.compute_play_time(ts)
            if start > due:
                break
            fb = 2 * ch
            frames = len(data) // fb
            n = min(frames, int((due - start) * r // 1_000_000) + 1)
            out.append(mono16(data[:n * fb], ch))
            rate = r
            if n < frames:              # keep the rest of this chunk for later
                self.buf[0] = [ts + n * 1_000_000 // r, r, ch, data[n * fb:]]
                self.bytes -= n * fb
                break
            self.bytes -= len(data)
            self.buf.popleft()
        return b"".join(out), rate

    def skip(self):
        """Drop what is due without converting it (not drawn)."""
        c = self.client
        if c is None:
            return
        due = self.due_us()
        while self.buf and c.compute_play_time(self.buf[0][0]) <= due:
            self.bytes -= len(self.buf.popleft()[3])

    async def pump(self):
        """Hand the page what is due, ~30 times a second, while the channel is watched and draws this player."""
        while True:
            await asyncio.sleep(1 / SENDSPIN_FPS)
            if not self.c.viewers or not self.c.drawing(self.info):
                self.skip()
                continue
            pcm, rate = self.read()
            if pcm and rate:
                a = array("h")
                a.frombytes(pcm[:len(pcm) // 2 * 2])
                if sys.byteorder != "little":
                    a.byteswap()
                self.sent.append((time.monotonic(), max((abs(x) for x in a[::16]), default=0)))
                await self.c.to_page_bytes(PCM, struct.pack("<I", rate) + pcm)

    def identity(self):
        from aiosendspin.noise.keys import Identity
        key = self.dir / "identity.key"
        with contextlib.suppress(OSError, ValueError):
            return Identity.from_private_bytes(key.read_bytes())
        ident = Identity.generate()
        tmp = key.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(ident.private_bytes)
        os.replace(tmp, key)
        log(f"{self.c.label()}: new Sendspin player key saved in {key}")
        return ident

    async def make_client(self):
        from aiosendspin.client import SendspinClient
        from aiosendspin.models.core import DeviceInfo
        from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
        from aiosendspin.models.types import AudioCodec, Roles
        from aiosendspin.noise.trust_store import FileClientPairingStore

        self.dir.mkdir(parents=True, exist_ok=True)
        store = await FileClientPairingStore.open(self.dir / "pairing.json")
        # Plain 16-bit PCM only: nothing to decode. Servers must offer 1 or 2 channels at 44.1 and 48 kHz.
        formats = [SupportedAudioFormat(codec=AudioCodec.PCM, channels=ch, sample_rate=r, bit_depth=16)
                   for r in (48000, 44100) for ch in (2, 1)]
        ident = self.identity()
        client = SendspinClient(
            ident, self.name, [Roles.PLAYER],
            pairing_store=store,
            device_info=DeviceInfo(product_name="Milkdrop renderer", manufacturer="ha-milkdrop-renderer",
                                   software_version="milkdrop-renderer"),
            player_support=ClientHelloPlayerSupport(supported_formats=formats, buffer_capacity=self.BUFFER_CAPACITY),
        )
        # Lets Music Assistant offer its one-time approval for this player (Start setup → Connect unpaired)
        await client.set_unpaired_access(enabled=True)
        client.add_audio_chunk_listener(self.on_chunk)
        client.add_stream_clear_listener(self.on_clear)
        client.add_stream_end_listener(self.on_end)
        self.client_id = ident.peer_id
        return client

    async def run(self):
        try:
            from aiosendspin.client import ConnectionRejectedError
            self.client = await self.make_client()
        except ImportError as err:
            return await self.set_state(f"off: aiosendspin isn't installed ({err})")
        except Exception as err:          # noqa: BLE001 - a broken key or store must not stop the app
            return await self.set_state(f"off: {type(err).__name__}: {err}")
        log(f"{self.c.label()}: Sendspin player \"{self.name}\" (client id {self.client_id}) → {self.url}")
        tasks = [asyncio.create_task(self.pump())]
        try:
            while True:
                ended = asyncio.Event()
                remove = self.client.add_disconnect_listener(ended.set)
                try:
                    if not self.state.startswith("can't reach"):     # retrying quietly
                        await self.set_state("connecting")
                    await self.client.connect(self.url)
                    await self.set_state("connected")
                    await self.watch(ended)
                    log(f"{self.c.label()}: Sendspin connection closed; reconnecting")
                except (ConnectionRejectedError, aiohttp.ClientError, OSError, asyncio.TimeoutError,
                        RuntimeError, ValueError) as err:
                    await self.set_state(f"can't reach Music Assistant's Sendspin server ({type(err).__name__}: {err})")
                finally:
                    remove()
                    self.clear()
                    self.allowed = None
                    with contextlib.suppress(Exception):
                        await self.client.disconnect()
                await asyncio.sleep(10)
        finally:
            for t in tasks:
                t.cancel()

    async def watch(self, ended):
        """Say whether Music Assistant lets this player play, until the link ends."""
        # The server activates the player role once the player is approved. aiosendspin 14 has no public getter for
        # the roles, so read the field and say nothing if it's gone in a later version.
        while not ended.is_set():
            roles = getattr(getattr(self.client, "_admitted_connection", None), "_active_roles", None)
            self.allowed = None if roles is None else any(str(r).startswith("player") for r in roles)
            if self.allowed is False:
                await self.set_state("waiting for approval in Music Assistant "
                                     f"(Settings → Players → {self.name} → Start setup → Connect unpaired)")
            elif live(self.info):
                await self.set_state("receiving audio")
            else:
                await self.set_state("connected" if self.allowed is None else "approved, no audio")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(ended.wait(), 1)


class Grouper:
    """Groups a channel's Sendspin player with the channel's Music Assistant player while it is needed: the channel is
    watched, the player plays and the plugin sends no audio (a radio station). It leaves again once nobody watches (after
    the grace time) or the plugin has sent audio for LEAVE_AFTER seconds. It only ever adds or removes its own player,
    never one it didn't add itself, and never touches another member, the playback or the volume. With `auto_group`
    off it only reports whether the player is grouped (by hand)."""

    def __init__(self, channel, auto, joined=""):
        self.c = channel
        self.auto = auto
        self.state = "off"
        self.players = {}               # Music Assistant's players by id, kept up to date from its events
        self.ours = ""                  # our Sendspin player's id in Music Assistant (not its Sendspin client id)
        # the group leader we joined ourselves ("" = none); kept in the state file, so after a restart the app still
        # knows it joined (and leaves again) rather than taking it for grouping by hand
        self.joined = joined if isinstance(joined, str) else ""
        self.restored = bool(self.joined)   # not yet seen grouped since the restart
        self.joined_at = -1e9
        self.kicked = False             # somebody took our player out of the group: not again until Milkdrop is opened
        self.quiet_since = None         # since when the player plays while the plugin sends nothing
        self.retry_at = 0.0
        self.calls, self.n = {}, 0

    async def set_state(self, s):
        if s != self.state:
            self.state = s
            log(f"{self.c.label()}: grouping: {s}")
            await self.c.control_changed()

    def set_joined(self, leader_id, now=None):
        self.joined = leader_id
        self.joined_at = time.monotonic() if now is None else now
        self.c.r.save_state()

    async def run(self):
        ma, ss = self.c.r.ma, self.c.sendspin
        if ma is None or ss is None:
            return
        while True:
            if not self.c.watched() and not self.joined:
                self.kicked = False
                self.quiet_since = None
                await self.set_state("idle (nobody watching)")
                await self.c.watch_event.wait()
                continue
            if not ss.client_id:
                await self.set_state(f"waiting for the Sendspin player ({ss.state})")
                await asyncio.sleep(2)
                continue
            try:
                await self.session(ma)
            except asyncio.CancelledError:
                raise
            except Exception as err:          # noqa: BLE001 - report and retry whatever went wrong
                await self.set_state(f"error: {str(err) or type(err).__name__}")
            await asyncio.sleep(10)

    async def session(self, ma):
        async with aiohttp.ClientSession() as s, s.ws_connect(f"{ma.base}/ws", heartbeat=30,
                                                               max_msg_size=32 << 20) as ws:
            self.players = {}
            self.calls = {}
            reader = asyncio.create_task(self.read(ws))
            try:
                await self.call(ws, "auth", token=ma.token)
                for p in await self.call(ws, "players/all") or []:
                    if isinstance(p, dict) and p.get("player_id"):
                        self.players[p["player_id"]] = p
                while not reader.done():
                    await self.decide(ws)
                    if not self.c.watched() and not self.joined:
                        return
                    await asyncio.wait({reader}, timeout=1)
                reader.result()
                raise RuntimeError("Music Assistant closed the connection")
            finally:
                reader.cancel()
                for f, _ in self.calls.values():
                    f.cancel()

    async def read(self, ws):
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            m = json.loads(msg.data)
            mid = m.get("message_id")
            if mid in self.calls:
                f, part = self.calls[mid]
                if m.get("partial"):
                    part += list(m.get("result") or [])
                elif not f.done():
                    if "error_code" in m:
                        f.set_exception(RuntimeError(f"Music Assistant: {m.get('details') or m['error_code']}"))
                    else:
                        r = m.get("result")
                        f.set_result(part + r if isinstance(r, list) else r)
            elif m.get("event") in ("player_added", "player_updated") and isinstance(m.get("data"), dict):
                self.players[m["object_id"] if m.get("object_id") else m["data"].get("player_id")] = m["data"]
            elif m.get("event") == "player_removed":
                self.players.pop(m.get("object_id"), None)

    async def call(self, ws, command, **args):
        self.n += 1
        mid = f"g{self.n}"
        f = asyncio.get_running_loop().create_future()
        self.calls[mid] = (f, [])
        try:
            await ws.send_str(json.dumps({"message_id": mid, "command": command, "args": args}))
            return await asyncio.wait_for(f, 20)
        finally:
            self.calls.pop(mid, None)

    def find_ours(self):
        """Our player in Music Assistant: the one made up of our Sendspin client (its protocol id), else by name."""
        cid = self.c.sendspin.client_id
        for pid, p in self.players.items():
            if pid == cid or any(isinstance(x, dict) and x.get("protocol_id") == cid for x in p.get("protocols") or []):
                return p
        return None

    def find_target(self):
        key = self.c.player.strip().lower()
        for pid, p in self.players.items():
            if key in (pid.lower(), str(p.get("name") or "").strip().lower(),
                       str(p.get("display_name") or "").strip().lower()):
                return p
        return None

    async def decide(self, ws, now=None):
        now = time.monotonic() if now is None else now
        ours, target = self.find_ours(), self.find_target()
        name = self.c.sendspin.name
        if ours is None:
            self.ours = ""
            return await self.set_state(f"{name} isn't in Music Assistant's players yet")
        self.ours = ours["player_id"]
        if target is None:
            return await self.set_state(f"no player called {self.c.player} in Music Assistant")
        cid = self.c.sendspin.client_id
        if self.ours == target["player_id"] or any(isinstance(x, dict) and x.get("protocol_id") != cid
                                                   for x in ours.get("protocols") or []):
            # merged with another player in Music Assistant (Settings → Players → Merge): it isn't only ours any more,
            # so adding or removing it could move a real speaker. Never touch it.
            return await self.set_state(f"left alone: {name} is merged with another player in Music Assistant "
                                        f"({ours.get('name')}); undo the merge to group it")
        leader_id = target.get("synced_to") or target["player_id"]
        leader = self.players.get(leader_id) or target
        members = leader.get("group_members") or []
        grouped = self.ours in members or ours.get("synced_to") == leader_id
        if self.joined and grouped and self.joined == leader_id:
            self.restored = False
        elif self.joined and self.restored:
            self.restored = False       # Music Assistant dropped it while the app was down: nobody took it out
            self.set_joined("")
        elif self.joined and now - self.joined_at > 15:
            log(f"{self.c.label()}: {name} was taken out of {leader.get('name') or leader_id}'s group by someone else; "
                "not joining again until Milkdrop is opened again")
            self.set_joined("")
            self.kicked = True
        if not self.auto:
            return await self.set_state(f"grouped with {leader.get('name')} (by hand)" if grouped else
                                        "not grouped (auto_group is off: group it by hand)")
        if self.joined:
            plugin = self.c.plugin_info
            done = not self.c.watched() or steady(plugin, LEAVE_AFTER, now)
            if done and now >= self.retry_at:
                why = "nobody watching" if not self.c.watched() else "the plugin sends audio"
                try:
                    await self.call(ws, "players/cmd/set_members", target_player=leader_id,
                                    player_ids_to_remove=[self.ours])
                except RuntimeError as err:
                    self.retry_at = now + JOIN_RETRY
                    return await self.set_state(f"couldn't leave {leader.get('name')}'s group ({err})")
                log(f"{self.c.label()}: {name} left {leader.get('name')}'s group ({why})")
                self.set_joined("")
                self.quiet_since = None
                return await self.set_state(f"not grouped ({why})")
            return await self.set_state(f"grouped with {leader.get('name')} (joined automatically)")
        if grouped:
            return await self.set_state(f"grouped with {leader.get('name')} (by hand)")
        if ours.get("needs_setup") or not ours.get("available", True):
            return await self.set_state(f"{name} needs approving in Music Assistant first "
                                        "(Settings → Players → Start setup → Connect unpaired)")
        if ours.get("synced_to") or len([m for m in ours.get("group_members") or [] if m != self.ours]):
            return await self.set_state(f"not grouped: {name} is in another group (left alone)")
        if target.get("active_group"):
            return await self.set_state(f"not grouped: {target.get('name')} plays in a group player (group by hand)")
        playing = str(leader.get("playback_state") or "") == "playing"
        plugin_sends = steady(self.c.plugin_info, STEADY, now)      # a short burst now and then doesn't count
        if not (self.c.watched() and playing and not plugin_sends):
            self.quiet_since = None
            return await self.set_state("not needed (" + ("the plugin sends audio" if plugin_sends
                                        else "not playing" if self.c.watched() else "nobody watching") + ")")
        if self.kicked:
            return await self.set_state("not grouped (taken out by hand; joins again when Milkdrop is next opened)")
        if self.quiet_since is None:
            self.quiet_since = now
        if now - self.quiet_since < JOIN_AFTER or now < self.retry_at:
            return await self.set_state("the plugin sends no audio; joining soon")
        try:
            await self.call(ws, "players/cmd/set_members", target_player=leader_id, player_ids_to_add=[self.ours])
        except RuntimeError as err:
            self.retry_at = now + JOIN_RETRY
            return await self.set_state(f"couldn't join {leader.get('name')}'s group ({err})")
        self.set_joined(leader_id, now)
        log(f"{self.c.label()}: {name} joined {leader.get('name')}'s group (the plugin sends no audio)")
        await self.set_state(f"grouped with {leader.get('name')} (joined automatically)")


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
        self.sources = {}           # /audio websocket → {id, name, ip, last, since}: devices that send audio
        self.device_n = 0           # devices connected so far (their ids stay unique)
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
        self.plugin_info = {"id": "music-assistant", "name": self.player, "ip": "Music Assistant", "last": 0.0,
                            "since": 0.0, "run": 0.0} if self.player else None
        self.feed = PluginFeed(self) if self.player else None
        self.titles = TitleFeed(self) if self.player else None
        # its own Sendspin player in Music Assistant, for what the plugin can't read (a radio station)
        self.sendspin = SendspinSource(self, sendspin_url(r.ma.base), STATE_FILE.parent / "sendspin" / self.id) \
            if self.player and r.ma else None
        self.grouper = Grouper(self, bool(r.opts.get("auto_group", True)), state.get("joined")) \
            if self.sendspin else None
        self.active = ""            # the id of the source drawn (with no device chosen), "" = none yet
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
        """The source is the device chosen, or none is chosen."""
        d = self.device.strip().lower()
        if not d:
            return True
        return d in (info["name"].lower(), info["ip"].lower(), info["id"])

    def infos(self):
        """Every source, in the order they are preferred: the plugin, the Sendspin player, then the devices."""
        return ([self.plugin_info] if self.plugin_info else []) + ([self.sendspin.info] if self.sendspin else []) \
            + list(self.sources.values())

    def drawing(self, info):
        """Whether this source's audio is drawn: only one source is."""
        if self.device.strip():
            return self.wanted(info)
        return info["id"] == self.active

    def drawn(self):
        """The source drawn now, or None."""
        if self.device.strip():
            return next((i for i in self.infos() if self.wanted(i) and live(i)), None)
        return next((i for i in self.infos() if i["id"] == self.active), None)

    async def choose(self, now=None):
        """Pick the one source to draw when no device is chosen. The plugin wins once its waveforms have come for
        STEADY seconds; otherwise a source that is drawn stays drawn while it sends audio; otherwise the first that
        sends audio (the plugin, the Sendspin player, then the devices). When nothing sends audio (a pause), the choice
        stays as it was, so a song change or a pause doesn't switch back and forth."""
        if self.device.strip():
            return
        now = time.monotonic() if now is None else now
        infos = self.infos()
        cur = next((i for i in infos if i["id"] == self.active), None)
        p = self.plugin_info
        if p and steady(p, STEADY, now):
            pick = p
        elif cur and live(cur, now):
            pick = cur
        else:
            pick = next((i for i in infos if live(i, now)), None)
        if pick is not None and pick["id"] != self.active:
            self.active = pick["id"]
            log(f"{self.label()}: drawing from {self.describe(pick)}")
            await self.control_changed()

    @staticmethod
    def describe(info):
        if info["id"] == "music-assistant":
            return f"Music Assistant's MilkDrop Visualizer plugin ({info['name']})"
        if info["id"] == "sendspin":
            return f"the Sendspin player {info['name']}"
        return f"{info['name']} (/audio)"

    def source_list(self):
        now = time.monotonic()
        return [{"id": i["id"], "name": i["name"], "ip": i["ip"], "live": now - i["last"] < LIVE_SECONDS,
                 "drawn": bool(self.viewers) and self.drawing(i) and live(i, now)} for i in self.infos()]

    def control_state(self):
        d = self.drawn()
        return {"type": "control", "channel": self.id, "device": self.device, "sources": self.source_list(),
                "settings": self.tuning(), "lists": self.r.favorites.lists, "playing": self.playing,
                "player": None if not self.feed else {"name": self.player, "state": self.feed.state},
                "source": None if d is None else {"id": d["id"], "name": d["name"], "ip": d["ip"], "live": live(d)},
                "sendspin": None if not self.sendspin else {
                    "name": self.sendspin.name, "state": self.sendspin.state, "client_id": self.sendspin.client_id,
                    "audio": self.sendspin.diagnostics(),
                    "player_id": self.grouper.ours or None, "group": self.grouper.state,
                    "auto_group": self.grouper.auto}}

    def state(self):
        return {"device": self.device, "settings": self.settings, "playing": self.playing,
                "slow": self.slow, "preset": self.preset, "joined": self.grouper.joined if self.grouper else ""}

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
            if self.grouper:
                self.grouper.kicked = False     # opened again: taken out by hand earlier no longer holds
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
        self.lead_us = picture_lead_us(opts)
        self.gain = plugin_gain(opts)
        self.gain_table = gain_table(self.gain)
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
        c.device_n += 1
        info = {"id": f"{ip}#{c.device_n}", "ip": ip, "last": 0.0, "since": 0.0, "run": 0.0,
                "name": (request.query.get("name") or "").strip()[:60] or ip}
        c.sources[ws] = info
        log(f"{info['name']} connected to /audio ({c.label()})" + ("" if c.wanted(info) else ", not the device listened to"))
        await ws.send_str(json.dumps(c.status))
        await ws.send_str(json.dumps({"type": "want", "on": bool(c.viewers) and c.wanted(info)}))
        await c.control_changed()
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    heard(info)
                    if c.viewers and c.drawing(info):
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

    async def source_watch(self):
        """Each channel picks the source it draws, 4 times a second."""
        while True:
            await asyncio.sleep(0.25)
            for c in self.channels:
                await c.choose()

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
        cs = c.control_state()
        return web.json_response({**c.status, "gl": self.gl, "viewers": len(c.viewers), "devices": len(c.sources),
                                  "page": self.page is not None, "device": c.device, "sources": cs["sources"],
                                  "channel": c.id, "player": cs["player"], "source": cs["source"],
                                  "sendspin": cs["sendspin"], "picture_lead_ms": self.lead_us // 1000,
                                  "plugin_gain": self.gain,
                                  "channels": [{"id": x.id, "name": x.name, "viewers": len(x.viewers),
                                                "player": x.player or None,
                                                "feed": x.feed.state if x.feed else None,
                                                "source": (x.drawn() or {}).get("name"),
                                                "sendspin": x.sendspin.state if x.sendspin else None,
                                                "group": x.grouper.state if x.grouper else None}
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
        tasks = [self.run_chromium(), self.ticker(), self.black_watch(), self.source_watch()]
        for c in self.channels:
            if c.feed:
                tasks.append(c.feed.run())
            if c.titles:
                tasks.append(c.titles.run())
            if c.sendspin:
                tasks.append(c.sendspin.run())
            if c.grouper:
                tasks.append(c.grouper.run())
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
    log(f"Milkdrop renderer on port {PORT}: {opts['width']}×{opts['height']} at up to {opts['fps']} fps; channels: {names}; "
        f"audio from Music Assistant drawn {r.lead_us // 1000} ms before it is heard (picture_lead_ms); "
        f"local-file waveforms at {r.gain}% (plugin_gain)")
    web.run_app(app, host=os.environ.get("MILKDROP_HOST", "0.0.0.0"), port=PORT, print=None, access_log=None)


if __name__ == "__main__":
    sys.exit(main())
