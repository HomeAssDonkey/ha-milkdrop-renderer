"""A picture that stays black while someone watches restarts Chromium; real pictures, no viewers and a fresh page
don't. Against the real renderer.py with a stand-in for its drawing page. Needs python3-aiohttp.
Run: python3 test/test_black_watch.py"""
import asyncio, atexit, json, os, subprocess, sys, tempfile
import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
PORT = 18114
BASE = f"http://127.0.0.1:{PORT}"
BLACK, REAL = b"\xff\xd8" + b"\0" * 600, b"\xff\xd8" + b"\1" * 40000     # 640×400: a picture is "black" under ~3 KB


def log_text():
    return open(f"{tmp}/log.txt").read()


async def main():
    json.dump({"width": 640, "height": 400}, open(f"{tmp}/opts.json", "w"))
    env = {**os.environ, "MILKDROP_PORT": str(PORT), "MILKDROP_HOST": "127.0.0.1", "STATE_FILE": f"{tmp}/state.json",
           "OPTIONS_FILE": f"{tmp}/opts.json", "CHROMIUM_BIN": "/bin/false", "BLACK_SECONDS": "2"}
    p = subprocess.Popen([sys.executable, APP], env=env, stdout=open(f"{tmp}/log.txt", "a"), stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            page = await s.ws_connect(f"{BASE}/page")

            async def draw(frame, seconds):
                end = asyncio.get_event_loop().time() + seconds
                while asyncio.get_event_loop().time() < end:
                    await page.send_bytes(b"\0" + frame)
                    await asyncio.sleep(0.1)

            async def drain():
                async for _ in page:
                    pass
            asyncio.create_task(drain())

            # black pictures but nobody watching: nothing happens
            await draw(BLACK, 3.5)
            assert "restarting Chromium" not in log_text(), "restarted with no viewer"
            print("black with no viewer: left alone")

            # a viewer and real pictures: nothing happens
            viewer = await s.get(f"{BASE}/stream")
            await draw(REAL, 3.5)
            assert "restarting Chromium" not in log_text(), "restarted on real pictures"
            print("real pictures: left alone")

            # still watching, the page now draws black: restarted once, after about 2 s
            await draw(BLACK, 1.0)
            assert "restarting Chromium" not in log_text(), "restarted too soon"
            await draw(BLACK, 2.5)
            text = log_text()
            assert text.count("restarting Chromium (1 of 3)") == 1, text
            print("black for BLACK_SECONDS with a viewer: Chromium restarted")

            # the restart gets time to come up: no second restart right away
            await draw(BLACK, 3.0)
            assert text.count("restarting Chromium") == log_text().count("restarting Chromium") == 1
            print("no second restart while Chromium starts")

            # a new page (what Chromium coming back does) starts the clock again
            page2 = await s.ws_connect(f"{BASE}/page")
            await page2.send_bytes(b"\0" + REAL)
            await asyncio.sleep(1.0)
            assert log_text().count("restarting Chromium") == 1
            viewer.close()
            await page2.close()
            print("ok")
    finally:
        p.kill()


asyncio.run(main())
