"""Lists of favorite presets, the settings that reach the page, and what is remembered after a restart,
against the real renderer.py with a stand-in for its drawing page.
Needs python3-aiohttp. Run: python3 test/test_favorites.py"""
import asyncio, atexit, json, os, subprocess, sys, tempfile
import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
PORT = 18112
BASE = f"http://127.0.0.1:{PORT}"


def start():
    json.dump({"channels": [{"name": "Garage"}, {"name": "Kitchen"}]}, open(f"{tmp}/opts.json", "w"))
    env = {**os.environ, "MILKDROP_PORT": str(PORT), "MILKDROP_HOST": "127.0.0.1", "STATE_FILE": f"{tmp}/state.json",
           "OPTIONS_FILE": f"{tmp}/opts.json", "CHROMIUM_BIN": "/bin/false"}
    p = subprocess.Popen([sys.executable, APP], env=env, stdout=open(f"{tmp}/log.txt", "a"), stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    return p


async def drain(ws, secs=0.3):
    got = []
    while True:
        try:
            m = await asyncio.wait_for(ws.receive(), secs)
        except asyncio.TimeoutError:
            return got
        if m.type != aiohttp.WSMsgType.TEXT:
            return got
        got.append(json.loads(m.data))


def last(got, kind, ch=None):
    hits = [m for m in got if m["type"] == kind and (ch is None or m.get("ch") == ch)]
    return hits[-1] if hits else None


async def main():
    p = start()
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            page = await s.ws_connect(f"{BASE}/page")
            got = await drain(page)
            assert last(got, "pool", 0)["names"] is None, got
            assert last(got, "settings", 0)["changeOn"] == "beat"
            ctl = await s.ws_connect(f"{BASE}/control?channel=garage")
            other = await s.ws_connect(f"{BASE}/control?channel=kitchen")
            await drain(ctl), await drain(other)

            async def do(**m):
                await ctl.send_str(json.dumps({"type": "list", **m}))
                return last(await drain(ctl), "control")

            st = await do(op="create", name="  Favorites ", preset="a")
            assert st["lists"] == {"Favorites": ["a"]}, st
            await do(op="add", name="Favorites", preset="b")
            st = await do(op="add", name="Favorites", preset="b")
            assert st["lists"]["Favorites"] == ["a", "b"], st
            assert last(await drain(other), "control")["lists"] == st["lists"], "the other channel sees the same lists"
            await drain(page)

            st = await do(op="play", name="Favorites")
            assert st["playing"] == "Favorites"
            got = await drain(page)
            assert last(got, "pool", 0)["names"] == ["a", "b"] and last(got, "pool", 1)["names"] is None, got
            st = await do(op="rename", name="Favorites", to="Party")
            assert st["playing"] == "Party" and st["lists"] == {"Party": ["a", "b"]}, st
            await do(op="remove", name="Party", preset="a")
            assert last(await drain(page), "pool", 0)["names"] == ["b"]
            for bad in ({"op": "create", "name": ""}, {"op": "add", "name": "Nope", "preset": "a"},
                        {"op": "add", "name": "Party", "preset": 5}, {"op": "play", "name": "Nope"}, {"op": ["x"]}):
                await ctl.send_str(json.dumps({"type": "list", **bad}))
            await drain(ctl)
            print("lists: create, add, remove, rename, play; bad requests change nothing")

            # a page that knows only some settings doesn't reset the others; nonsense is dropped
            await ctl.send_str(json.dumps({"type": "settings", "changeOn": "downbeat", "minFps": 18}))
            await ctl.send_str(json.dumps({"type": "settings", "cycle": 45, "changeOn": "never", "delayMs": "x"}))
            want = {"cycle": 45, "minFps": 18, "delayMs": 200, "changeOn": "downbeat", "locked": False,
                    "titleStyle": "white"}
            assert last(await drain(ctl), "control")["settings"] == want
            got = last(await drain(page), "settings", 0)
            assert {k: got[k] for k in want} == want, got
            print("settings: merged and checked")
            # the app's own messages can't be sent from a settings page
            await ctl.send_str(json.dumps({"type": "pool", "names": ["zzz"]}))
            assert last(await drain(page), "pool") is None

            await page.send_str(json.dumps({"type": "status", "ch": 0, "preset": "b", "presets": ["a", "b"], "slow": ["a"]}))
            await asyncio.sleep(0.3)
    finally:
        p.kill(); p.wait()

    p = start()
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            page = await s.ws_connect(f"{BASE}/page")
            got = await drain(page)
            assert last(got, "pool", 0)["names"] == ["b"] and last(got, "slow", 0)["names"] == ["a"], got
            assert last(got, "settings", 0)["changeOn"] == "downbeat"
            ctl = await s.ws_connect(f"{BASE}/control")
            await ctl.send_str('{"type": "list", "op": "delete", "name": "Party"}')
            st = last(await drain(ctl), "control")
            assert st["lists"] == {} and st["playing"] == ""
            assert last(await drain(page), "pool", 0)["names"] is None
            print("restart: lists, the one playing, settings and slow presets are remembered; deleting it plays all")
    finally:
        p.kill(); p.wait()
    print("OK")


asyncio.run(main())
