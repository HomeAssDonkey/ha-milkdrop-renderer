"""Touches from a screen that shows the picture itself (POST /touch), against the real renderer.py with a
stand-in for its drawing page. Needs python3-aiohttp. Run: python3 test/test_touch.py"""
import asyncio, atexit, json, os, subprocess, sys, tempfile
import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
PORT = 18113
BASE = f"http://127.0.0.1:{PORT}"


async def main():
    json.dump({"channels": [{"name": "Garage"}]}, open(f"{tmp}/opts.json", "w"))
    env = {**os.environ, "MILKDROP_PORT": str(PORT), "MILKDROP_HOST": "127.0.0.1", "STATE_FILE": f"{tmp}/state.json",
           "OPTIONS_FILE": f"{tmp}/opts.json", "CHROMIUM_BIN": "/bin/false"}
    p = subprocess.Popen([sys.executable, APP], env=env, stdout=open(f"{tmp}/log.txt", "a"), stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            async def touch(g, **more):
                async with s.post(f"{BASE}/touch?channel=garage", json={"gesture": g, **more}) as r:
                    return r.status, (await r.json() if r.status == 200 else None)

            assert await touch("tap") == (200, {"close": True, "buttons": False}), "no page: a tap leaves"
            assert (await touch("dance"))[0] == 400 and (await touch("tap", x="left"))[0] == 400
            async with s.post(f"{BASE}/touch?channel=nope", json={"gesture": "tap"}) as r:
                assert r.status == 404
            print("no page: a tap leaves; nonsense refused")

            page = await s.ws_connect(f"{BASE}/page")
            got = []

            async def answer():
                async for m in page:
                    j = json.loads(m.data)
                    got.append(j)
                    if j["type"] == "touch":
                        await page.send_str(json.dumps({"type": "touched", "id": j["id"], "close": j["gesture"] == "tap" and j["x"] > 0.9}))
            task = asyncio.create_task(answer())
            await asyncio.sleep(0.3)
            assert await touch("hold", x=0.2, y=2) == (200, {"close": False, "buttons": True})
            assert [j for j in got if j["type"] == "touch"][-1] == {"type": "touch", "id": 1, "gesture": "hold", "x": 0.2, "y": 1.0, "ch": 0}
            assert (await touch("tap", x=0.95, y=0.5))[1]["close"] is True
            assert (await touch("tap", x=0.5, y=0.5))[1]["close"] is False
            print("the page decides, and the board is told")

            # the picture's buttons: what they ask is carried out and kept, as from a settings page
            ctl = await s.ws_connect(f"{BASE}/control?channel=garage")
            await page.send_str(json.dumps({"type": "do", "ch": 0, "m": {"type": "list", "op": "create", "name": "Favorites", "preset": "a"}}))
            await page.send_str(json.dumps({"type": "do", "ch": 0, "m": {"type": "settings", "changeOn": "downbeat"}}))
            await page.send_str(json.dumps({"type": "do", "ch": 0, "m": {"type": "pool", "names": ["x"]}}))
            await page.send_str(json.dumps({"type": "do", "ch": 7, "m": {"type": "next"}}))
            await asyncio.sleep(0.5)
            pools = [j for j in got if j["type"] == "pool"]
            assert pools[-1]["lists"] == {"Favorites": ["a"]} and pools[-1]["names"] is None, pools[-1]
            assert [j for j in got if j["type"] == "settings"][-1]["changeOn"] == "downbeat"
            state = json.load(open(f"{tmp}/state.json"))
            assert state["lists"] == {"Favorites": ["a"]}
            ctl_seen = []
            while True:
                try:
                    ctl_seen.append(json.loads((await asyncio.wait_for(ctl.receive(), 0.3)).data))
                except asyncio.TimeoutError:
                    break
            assert [c for c in ctl_seen if c["type"] == "control"][-1]["settings"]["changeOn"] == "downbeat"
            print("buttons in the picture: lists and settings kept, settings pages told; the app's own messages refused")

            # a page that doesn't answer: a tap still leaves
            task.cancel()
            assert (await touch("tap"))[1]["close"] is True
            print("a page that doesn't answer: a tap leaves")
    finally:
        p.kill(); p.wait()
    print("OK")


asyncio.run(main())
