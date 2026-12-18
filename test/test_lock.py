"""Locking a preset from a screen that shows the picture itself (POST /touch lock | unlock), against the real
renderer.py with no drawing page. The lock is kept in the channel's settings. Needs python3-aiohttp.
Run: python3 test/test_lock.py"""
import asyncio, atexit, json, os, subprocess, sys, tempfile
import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
PORT = 18115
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
            async def touch(g):
                async with s.post(f"{BASE}/touch?channel=garage", json={"gesture": g}) as r:
                    return r.status, (await r.json() if r.status == 200 else None)

            def kept():
                return json.load(open(f"{tmp}/state.json"))["channels"]["garage"]["settings"].get("locked")

            assert await touch("down") == (200, {"close": False, "buttons": False}), "locking does not leave Milkdrop (no page: only the lock)"
            await asyncio.sleep(0.3)
            assert kept() is True
            assert (await touch("up"))[0] == 200
            await asyncio.sleep(0.3)
            assert kept() is False
            assert (await touch("dance"))[0] == 400
            ctl = await s.ws_connect(f"{BASE}/control?channel=garage")
            await ctl.send_str(json.dumps({"type": "settings", "locked": "yes"}))   # not a boolean: ignored
            await asyncio.sleep(0.3)
            assert kept() is False
            await ctl.send_str(json.dumps({"type": "settings", "locked": True}))    # as from a settings page
            await asyncio.sleep(0.3)
            assert kept() is True

            # the preset it is on is kept, and comes back after a restart
            page = await s.ws_connect(f"{BASE}/page")
            await page.send_str(json.dumps({"type": "status", "ch": 0, "gl": "x", "preset": "Geiss - Spiral Artifact"}))
            await asyncio.sleep(0.3)
            assert json.load(open(f"{tmp}/state.json"))["channels"]["garage"]["preset"] == "Geiss - Spiral Artifact"
            await page.close()
            page = await s.ws_connect(f"{BASE}/page")
            got = []
            for _ in range(20):
                m = await asyncio.wait_for(page.receive(), 2)
                got.append(json.loads(m.data))
                if got[-1]["type"] == "run":
                    break
            assert {"type": "resume", "name": "Geiss - Spiral Artifact", "ch": 0} in got, got
            print("OK")
    finally:
        p.kill()


asyncio.run(main())
