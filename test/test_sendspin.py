"""The channels' own Sendspin players, in the real renderer.py (imported, not started): which source a channel draws
(Channel.choose), Sendspin audio handed to the page at its play time and never together with the plugin's, the plugin
feed's status, and grouping the player in a stand-in Music Assistant API (Grouper). The Sendspin link itself is
aiosendspin's and is not run here; with aiosendspin installed the player's saved key is checked too.
Needs python3-aiohttp. Run: python3 test/test_sendspin.py"""
import asyncio, json, os, struct, sys, tempfile, time
from types import SimpleNamespace as NS

import aiohttp
from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp()
os.environ["STATE_FILE"] = f"{tmp}/state.json"
sys.path.insert(0, os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app"))
import renderer as R  # noqa: E402

MA_PORT = 18311
R.GRACE = 0
R.JOIN_AFTER, R.LEAVE_AFTER, R.JOIN_RETRY = 0.6, 1.0, 1.0


def make(opts=None):
    return R.Renderer({"width": 640, "height": 400, "fps": 30, "jpeg_quality": 80, "auto_group": True,
                       "music_assistant": f"127.0.0.1:{MA_PORT}", "music_assistant_token": "secret",
                       "channels": [{"name": "Garage", "player": "GarageRadio"}, {"name": "Shop"}], **(opts or {})})


class Page:
    closed = False

    def __init__(self):
        self.got = []

    async def send_bytes(self, b):
        self.got.append(b)

    async def send_str(self, _s):
        pass


async def test_choice():
    r = make()
    c = r.by_id["garage"]
    p, s = c.plugin_info, c.sendspin.info
    assert c.sendspin.name == "Milkdrop Garage" and c.sendspin.url == f"ws://127.0.0.1:{R.SENDSPIN_PORT}/sendspin"
    t = 1000.0
    await c.choose(t)
    assert c.active == "" and c.drawn() is None
    # radio: the plugin connects but sends nothing; the Sendspin player has the audio
    R.heard(s, t)
    await c.choose(t)
    assert c.active == "sendspin" and c.drawing(s) and not c.drawing(p)
    async def feed(t0, secs, *infos):
        """Each source sends audio every 0.25 s from t0 for secs; the channel chooses after each."""
        k = 0
        while k * 0.25 <= secs:
            for i in infos:
                R.heard(i, t0 + k * 0.25)
            await c.choose(t0 + k * 0.25)
            k += 1
        return t0 + (k - 1) * 0.25
    # radio, as seen live on Q95: the plugin sends a burst of ~1.5 s now and then; it must not take over
    tb = t
    for _ in range(3):
        tb = await feed(tb + 0.25, 1.5, p, s)
        assert c.active == "sendspin", "a burst took over"
        tb = await feed(tb + 0.25, 20, s)
        assert c.active == "sendspin"
    print("radio: the plugin's short bursts don't take over from the Sendspin player")
    # a local file: the plugin's waveforms keep coming; it takes over once they came STEADY seconds without a break
    t = tb + 1
    await feed(t, R.STEADY - 0.5, p, s)
    assert c.active == "sendspin"
    await feed(t + R.STEADY - 0.25, 0.75, p, s)
    assert c.active == "music-assistant"
    print(f"radio → the Sendspin player; a local file → the plugin, after {R.STEADY:g} s of waveforms")
    # a song change: the plugin pauses for under LIVE_SECONDS while Sendspin goes on: no switch
    t2 = t + R.STEADY + 0.5
    for dt in (0.5, 1.5, 2.5):
        R.heard(s, t2 + dt)
        await c.choose(t2 + dt)
        assert c.active == "music-assistant", dt
    R.heard(p, t2 + 2.8)
    await c.choose(t2 + 2.8)
    assert c.active == "music-assistant"
    # paused: nothing sends; the choice stays
    await c.choose(t2 + 60)
    assert c.active == "music-assistant"
    # back to the radio: only Sendspin sends
    R.heard(s, t2 + 70)
    await c.choose(t2 + 70)
    assert c.active == "sendspin"
    print("a song change or a pause doesn't switch; back to the radio → Sendspin again")
    # a device chosen by hand: only it is drawn, whatever sends
    c.device = "Milkdrop Garage"
    assert c.drawing(s) and not c.drawing(p)
    c.device = "music assistant"
    assert c.drawing(p) and not c.drawing(s)
    c.device = ""
    # a channel without a player: devices only, the first that sends stays drawn
    sh = r.by_id["shop"]
    assert sh.sendspin is None and sh.grouper is None and sh.plugin_info is None
    a = {"id": "10.0.0.5#1", "name": "a", "ip": "10.0.0.5", "last": 0.0, "since": 0.0}
    b = {"id": "10.0.0.6#2", "name": "b", "ip": "10.0.0.6", "last": 0.0, "since": 0.0}
    sh.sources = {"wsa": a, "wsb": b}
    R.heard(b, t)
    await sh.choose(t)
    R.heard(a, t + 1)
    R.heard(b, t + 1)
    await sh.choose(t + 1)
    assert sh.active == b["id"] and sh.drawing(b) and not sh.drawing(a)
    print("chosen by hand: only that one; a channel without a player: one device at a time")


class FakeClient:
    """aiosendspin's client as SendspinSource uses it: the server's clock is 5 s ahead of ours."""
    def now_us(self):
        return int(time.monotonic() * 1e6)

    def compute_play_time(self, server_ts):
        return server_ts - 5_000_000


def fmt(rate=48000, ch=2, codec="pcm", bits=16):
    return NS(codec=NS(value=codec), pcm_format=NS(sample_rate=rate, channels=ch, bit_depth=bits))


async def test_sendspin_audio():
    r = make()
    c = r.by_id["garage"]
    ss = c.sendspin
    ss.client = FakeClient()
    now = ss.client.now_us()
    # 100 ms of stereo (L=1000, R=3000) heard 0.5 s from now, on the server's clock
    chunk = struct.pack("<hh", 1000, 3000) * 4800
    ss.on_chunk(now + 5_000_000 + 500_000, chunk, fmt())
    ss.on_chunk(now, b"x" * 100, fmt(codec="flac"))          # not PCM: ignored
    ss.on_chunk(now, b"x" * 100, fmt(bits=24))               # not 16-bit: ignored
    assert len(ss.buf) == 1 and R.live(ss.info)
    assert ss.read() == (b"", 0)                             # not due yet
    await asyncio.sleep(0.5 - r.lead_us / 1e6 + 0.05)
    pcm, rate = ss.read()
    assert rate == 48000 and 0 < len(pcm) // 2 < 4800, len(pcm)
    assert set(struct.unpack(f"<{len(pcm) // 2}h", pcm)) == {2000}, "mono = the average of left and right"
    left = sum(len(x[3]) for x in ss.buf) // 4
    assert len(pcm) // 2 + left == 4800, "the rest of the chunk is kept"
    await asyncio.sleep(0.15)
    ss.skip()
    assert not ss.buf
    print(f"Sendspin samples released {r.lead_us // 1000} ms before they are heard, as mono 16-bit")
    # picture_lead_ms: the option, kept to 0…1000; the plugin's frames follow it too
    for v, want in ((250, 250_000), (-5, 0), (5000, 1_000_000), ("x", 100_000), (None, 100_000)):
        assert R.picture_lead_us({} if v is None else {"picture_lead_ms": v}) == want, (v, want)
    r2 = make({"picture_lead_ms": 300})
    c2 = r2.by_id["garage"]
    assert r2.lead_us == 300_000 and c2.feed.due(1_000_000) == 700_000, c2.feed.due(1_000_000)
    c2.sendspin.client = FakeClient()
    assert abs(c2.sendspin.due_us() - c2.sendspin.client.now_us() - 300_000) < 1000
    print("picture_lead_ms moves both the Sendspin samples and the plugin's waveforms")
    # plugin_gain: the option, kept to 25…800; scales the plugin's waveforms around 128 and clips them
    for v, want in ((300, 300), (5, 25), (5000, 800), ("x", 100), (None, 100), (True, 100)):
        assert R.plugin_gain({} if v is None else {"plugin_gain": v}) == want, (v, want)
    assert R.gain_table(100) is None and r2.gain == 100 and r2.gain_table is None
    t = R.gain_table(300)
    assert bytes([128, 138, 118, 200, 20, 0, 255]).translate(t) == bytes([128, 158, 98, 255, 0, 0, 255])
    r3 = make({"plugin_gain": 200})
    c3 = r3.by_id["garage"]
    sent = []

    async def to_page(kind, b):
        sent.append((kind, b))
    c3.to_page_bytes, c3.viewers, c3.drawing = to_page, {object()}, lambda info: True
    c3.feed.waves.append((0, bytes([128, 140, 100]) * 341 + bytes([128])))
    task = asyncio.create_task(c3.feed.pump())
    await asyncio.sleep(0.1)
    task.cancel()
    waves = [b for k, b in sent if k == R.WAVE]
    assert waves and waves[0][:3] == bytes([128, 152, 72]), waves[:1]
    print("plugin_gain scales the plugin's waveforms for the picture, clipped to 0…255")
    # a seek clears what comes after it
    ss.on_chunk(now + 9_000_000, chunk, fmt())
    ss.on_chunk(now + 9_100_000, chunk, fmt())
    ss.on_clear(NS(payload=NS(roles=None, from_timestamp=now + 9_050_000)))
    assert len(ss.buf) == 1
    ss.on_end(["player"])
    assert not ss.buf

    # Music Assistant may keep ~20 s queued ahead (what we said we can hold), in small chunks: all kept, read as they
    # come due, nothing dropped
    now = ss.client.now_us()
    small = struct.pack("<hh", 500, 500) * 1200             # 25 ms of stereo at 48 kHz
    for i in range(800):                                    # 20 s
        ss.on_chunk(now + 5_000_000 + 200_000 + i * 25_000, small, fmt())
    d = ss.diagnostics()
    assert d["chunks"] == 800 and d["dropped"] == 0, d
    assert 0 < d["first_due_s"] < 0.3 and 19 < d["last_due_s"] < 21, d
    await asyncio.sleep(0.35)
    pcm, rate = ss.read()
    assert pcm and rate == 48000 and set(struct.unpack(f"<{len(pcm) // 2}h", pcm)) == {500}, len(pcm)
    assert ss.bytes == sum(len(x[3]) for x in ss.buf)
    ss.on_end(None)
    assert ss.bytes == 0 and not ss.buf
    print("20 s queued ahead in small chunks: kept, and read as it comes due")

    # the pump: PCM reaches the page only while Sendspin is the source drawn, never with the plugin's waveforms
    page = r.page = Page()
    c.viewers.add("viewer")
    tasks = [asyncio.create_task(ss.pump()), asyncio.create_task(c.feed.pump())]
    try:
        c.active = "sendspin"
        now = ss.client.now_us()
        for i in range(10):
            ss.on_chunk(now + 5_000_000 + i * 100_000, chunk, fmt())
        await asyncio.sleep(0.6)
        kinds = {b[1] for b in page.got}
        assert kinds == {R.PCM} and all(b[0] == c.idx for b in page.got), kinds
        assert struct.unpack_from("<I", page.got[0], 2)[0] == 48000
        d = ss.diagnostics()
        assert d["sent_per_s"] > 0 and d["peak"] == 2000, d
        # now the plugin is drawn: its waveforms go to the page, Sendspin's PCM doesn't
        c.active = "music-assistant"
        await asyncio.sleep(0.1)
        page.got.clear()
        c.feed.offset_us = 0
        for k in range(5):
            c.feed.frame(struct.pack(">Bq", R.WAVE_TAG, c.feed.now_us() + k * 50_000) + bytes([200]) * 1024)
        await asyncio.sleep(0.5)
        kinds = {b[1] for b in page.got}
        assert kinds == {R.WAVE}, kinds
        print("only the source drawn reaches the page: Sendspin PCM, or the plugin's waveforms, never both")
    finally:
        for t in tasks:
            t.cancel()


async def test_plugin_status():
    r = make()
    c = r.by_id["garage"]
    f = c.feed
    await f.text({"type": "auth_ok"})
    await f.text({"type": "stream/start", "payload": {}})
    assert f.state == R.NO_AUDIO, f.state
    pump = asyncio.create_task(f.pump())
    try:
        await asyncio.sleep(0.2)
        assert f.state == R.NO_AUDIO, "stream/start alone isn't streaming"
        f.frame(struct.pack(">Bq", R.WAVE_TAG, 0) + bytes([128]) * 1024)
        await asyncio.sleep(0.1)
        assert f.state == R.STREAMING
        c.plugin_info["last"] -= R.LIVE_SECONDS            # no waveforms for LIVE_SECONDS
        await asyncio.sleep(0.1)
        assert f.state == R.NO_AUDIO
        st = c.control_state()
        assert st["player"]["state"] == R.NO_AUDIO and st["sendspin"]["name"] == "Milkdrop Garage", st
        print(f"plugin: \"{R.NO_AUDIO}\" until waveforms come, \"streaming\" while they do")
    finally:
        pump.cancel()


# ── a stand-in Music Assistant API, for grouping ─────────────────────────────
class MA:
    def __init__(self):
        self.players = {}
        self.calls = []             # every players/cmd/* call
        self.sockets = []
        self.fail = False

    def reset(self, ours_needs_setup=False, synced=False):
        self.calls.clear()
        self.players = {
            "garage-radio": {"player_id": "garage-radio", "name": "GarageRadio", "available": True,
                             "playback_state": "playing", "group_members": [], "synced_to": "leader" if synced else None,
                             "protocols": []},
            "leader": {"player_id": "leader", "name": "Kitchen", "available": True, "playback_state": "playing",
                       "group_members": ["leader", "garage-radio"] if synced else [], "synced_to": None,
                       "protocols": []},
            "up-ours": {"player_id": "up-ours", "name": "Milkdrop Garage", "available": True,
                        "needs_setup": ours_needs_setup, "playback_state": "idle", "group_members": [],
                        "synced_to": None,
                        "protocols": [{"protocol_id": "CLIENT-ID", "domain": "sendspin", "role": "native"}]},
        }

    async def emit(self, pid):
        for ws in self.sockets:
            if not ws.closed:
                await ws.send_str(json.dumps({"event": "player_updated", "object_id": pid, "data": self.players[pid]}))

    async def set_members(self, target, add=(), remove=()):
        t = self.players[target]
        for pid in add:
            t["group_members"] = list(dict.fromkeys((t["group_members"] or [target]) + [pid]))
            self.players[pid]["synced_to"] = target
        for pid in remove:
            t["group_members"] = [m for m in t["group_members"] if m != pid]
            if t["group_members"] == [target]:
                t["group_members"] = []
            self.players[pid]["synced_to"] = None
        await self.emit(target)
        for pid in list(add) + list(remove):
            await self.emit(pid)

    async def api(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        async for msg in ws:
            m = json.loads(msg.data)
            mid, cmd, args = m["message_id"], m["command"], m.get("args") or {}
            if cmd == "auth":
                await ws.send_str(json.dumps({"message_id": mid, "result": {}}))
            elif cmd == "players/all":
                ps = list(self.players.values())
                await ws.send_str(json.dumps({"message_id": mid, "result": ps[:1], "partial": True}))
                await ws.send_str(json.dumps({"message_id": mid, "result": ps[1:]}))
            elif cmd.startswith("players/cmd/"):
                self.calls.append((cmd, args))
                if self.fail:
                    await ws.send_str(json.dumps({"message_id": mid, "error_code": 999, "details": "nope"}))
                    continue
                await self.set_members(args["target_player"], args.get("player_ids_to_add") or [],
                                       args.get("player_ids_to_remove") or [])
                await ws.send_str(json.dumps({"message_id": mid, "result": None}))
        return ws


async def wait_for(pred, what, secs=6):
    end = time.time() + secs
    while time.time() < end:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"never saw: {what}")


async def test_grouping(ma):
    def setup(auto=True, joined=""):
        r = make({"auto_group": auto})
        c = r.by_id["garage"]
        c.sendspin.client_id = "CLIENT-ID"
        c.grouper.joined = joined
        c.grouper.restored = bool(joined)
        return r, c

    def only_ours():
        for cmd, args in ma.calls:
            assert cmd == "players/cmd/set_members", cmd
            ids = (args.get("player_ids_to_add") or []) + (args.get("player_ids_to_remove") or [])
            assert ids == ["up-ours"], f"touched {ids}: only Music Assistant's id of our own player may be"

    # not approved yet: nothing is done, and it says what to do
    ma.reset(ours_needs_setup=True)
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    c.watch_event.set()
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: "approving" in g.state, "asks for approval")
        await asyncio.sleep(R.JOIN_AFTER + 0.5)
        assert not ma.calls and g.ours == "up-ours", (ma.calls, g.ours)
        print("not approved:", g.state)
    finally:
        task.cancel()

    # approved, playing, the plugin silent: joins after JOIN_AFTER, by Music Assistant's id (not the client id)
    ma.reset()
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: ma.calls, "a join")
        assert ma.calls[0][1] == {"target_player": "garage-radio", "player_ids_to_add": ["up-ours"]}, ma.calls
        await wait_for(lambda: "joined automatically" in g.state, "grouped state")
        assert json.load(open(f"{tmp}/state.json"))["channels"]["garage"]["joined"] == "garage-radio"
        print("joined:", ma.calls[0][1])
        # the plugin starts sending (a local file) and keeps on: leaves after LEAVE_AFTER
        async def plugin_sends():
            while True:
                R.heard(c.plugin_info)
                await asyncio.sleep(0.2)
        ps = asyncio.create_task(plugin_sends())
        await wait_for(lambda: len(ma.calls) == 2, "a leave")
        ps.cancel()
        assert ma.calls[1][1] == {"target_player": "garage-radio", "player_ids_to_remove": ["up-ours"]}, ma.calls
        assert g.joined == "" and "up-ours" not in ma.players["garage-radio"]["group_members"]
        print("left once the plugin sent audio:", g.state)
        # radio again: joins again; then nobody watches: leaves
        c.plugin_info["last"] = 0.0
        await wait_for(lambda: len(ma.calls) == 3, "a second join")
        c.viewers.clear()
        c.unwatched_at = time.monotonic()
        await wait_for(lambda: len(ma.calls) == 4, "leave when unwatched")
        assert ma.calls[3][1]["player_ids_to_remove"] == ["up-ours"]
        await wait_for(lambda: "nobody watching" in g.state, "idle")
        print("joined for the radio again, left when nobody watched")
        only_ours()
    finally:
        task.cancel()

    # somebody takes it out by hand: it doesn't join again until the next watch
    ma.reset()
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: g.joined, "a join")
        g.joined_at -= 60                                     # past the grace after joining
        await ma.set_members("garage-radio", remove=["up-ours"])
        await wait_for(lambda: g.kicked, "noticed")
        await asyncio.sleep(R.JOIN_AFTER + 0.8)
        assert len(ma.calls) == 1, ma.calls
        print("taken out by hand: left out:", g.state)
        c.viewers.clear()                                     # Milkdrop closed and opened again (the screen
        await c.viewers_changed()                             # reconnecting counts too): joins again
        c.viewers.add("v2")
        await c.viewers_changed()
        await wait_for(lambda: len(ma.calls) == 2, "a join after opening again")
        print("opened again: joins again")
    finally:
        task.cancel()

    # grouped by hand and auto_group off: never touched, only reported
    ma.reset()
    await ma.set_members("garage-radio", add=["up-ours"])
    ma.calls.clear()
    r, c = setup(auto=False)
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: "by hand" in g.state, "reports by hand")
        c.viewers.clear()
        c.unwatched_at = time.monotonic()
        await asyncio.sleep(1)
        assert not ma.calls, ma.calls
        print("auto_group off:", g.state, "- never touched")
    finally:
        task.cancel()

    # auto on but grouped by hand before: left alone too, also when nobody watches
    ma.reset()
    await ma.set_members("garage-radio", add=["up-ours"])
    ma.calls.clear()
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: "by hand" in g.state, "by hand")
        c.viewers.clear()
        c.unwatched_at = time.monotonic()
        await asyncio.sleep(1)
        assert not ma.calls, ma.calls
        print("grouped by hand with auto_group on: never taken out")
    finally:
        task.cancel()

    # the channel's player is synced to another: the join goes to that leader; other members stay as they are
    ma.reset(synced=True)
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: ma.calls, "a join")
        assert ma.calls[0][1] == {"target_player": "leader", "player_ids_to_add": ["up-ours"]}, ma.calls
        assert ma.players["leader"]["group_members"] == ["leader", "garage-radio", "up-ours"]
        only_ours()
        print("player synced to Kitchen: joined Kitchen's group, nobody else moved")
    finally:
        task.cancel()

    # radio's short plugin bursts while grouped: it stays grouped
    ma.reset()
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: g.joined, "a join")
        for _ in range(3):
            end = time.monotonic() + 0.6                      # a burst shorter than LEAVE_AFTER
            while time.monotonic() < end:
                R.heard(c.plugin_info)
                await asyncio.sleep(0.1)
            await asyncio.sleep(1.2)                          # then a break
        assert len(ma.calls) == 1 and g.joined, ma.calls
        print("radio's short plugin bursts: stays grouped")
    finally:
        task.cancel()

    # merged with another player in Music Assistant: never touched
    ma.reset()
    ma.players["garage-radio"]["protocols"] = [{"protocol_id": "CLIENT-ID", "domain": "sendspin"},
                                               {"protocol_id": "alexa-1", "domain": "alexa"}]
    del ma.players["up-ours"]
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: "merged" in g.state, "merge noticed")
        await asyncio.sleep(R.JOIN_AFTER + 0.5)
        assert not ma.calls, ma.calls
        print("merged into GarageRadio:", g.state)
    finally:
        task.cancel()

    # a join that fails waits JOIN_RETRY before the next try
    ma.reset()
    ma.fail = True
    r, c = setup()
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: "couldn't join" in g.state, "failure reported")
        await asyncio.sleep(R.JOIN_RETRY * 0.5)
        assert len(ma.calls) == 1, ma.calls
        print("a failed join is reported and retried later:", g.state)
    finally:
        ma.fail = False
        task.cancel()

    # restarted while joined, and Music Assistant dropped the player meanwhile: not taken for "taken out by hand"
    ma.reset()
    r, c = setup(joined="garage-radio")
    g = c.grouper
    c.viewers.add("v")
    task = asyncio.create_task(g.run())
    try:
        await wait_for(lambda: ma.calls, "joins again after the restart")
        assert not g.kicked
        print("after a restart: joins again, not mistaken for being taken out")
    finally:
        task.cancel()


async def test_identity():
    try:
        import aiosendspin  # noqa: F401
    except ImportError:
        print("aiosendspin not installed: the saved key isn't checked")
        return
    r = make()
    ss = r.by_id["garage"].sendspin
    a = (await ss.make_client(), ss.client_id)[1]
    r2 = make()
    ss2 = r2.by_id["garage"].sendspin
    b = (await ss2.make_client(), ss2.client_id)[1]
    assert a and a == b, (a, b)
    assert (ss.dir / "identity.key").exists() and str(ss.dir).endswith(os.path.join("sendspin", "garage"))
    print("the player's key is kept in", ss.dir, "- same client id after a restart")


async def test_no_aiosendspin():
    """Without aiosendspin, the player only says so (the rest of the app is unaffected)."""
    r = make()
    ss = r.by_id["garage"].sendspin
    saved = sys.modules.get("aiosendspin.client")
    sys.modules["aiosendspin.client"] = None                 # makes the import fail
    try:
        await asyncio.wait_for(ss.run(), 5)
    finally:
        if saved is not None:
            sys.modules["aiosendspin.client"] = saved
        else:
            del sys.modules["aiosendspin.client"]
    assert ss.state.startswith("off: aiosendspin isn't installed"), ss.state
    print("without aiosendspin:", ss.state)


async def main():
    ma = MA()
    app = web.Application()
    app.router.add_get("/ws", ma.api)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", MA_PORT).start()
    await test_choice()
    await test_sendspin_audio()
    await test_plugin_status()
    await test_grouping(ma)
    await test_identity()
    await test_no_aiosendspin()
    await runner.cleanup()
    print("ALL OK")


if __name__ == "__main__":
    asyncio.run(main())
