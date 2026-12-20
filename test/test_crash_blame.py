"""A preset that brings the drawing page down is not resumed after the restart, and with "Skip slower than" on it is
skipped from now on: Chromium going down by itself, WebGL taken away, and a picture that froze (black after real
ones). Restarts the app means on purpose blame nothing. Against the real renderer.py with a stand-in for its
drawing page. Needs python3-aiohttp. Run: python3 test/test_crash_blame.py"""
import asyncio, atexit, json, os, signal, subprocess, sys, tempfile
import aiohttp

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
PORT = 18117
BASE = f"http://127.0.0.1:{PORT}"
BLACK, REAL = b"\xff\xd8" + b"\0" * 600, b"\xff\xd8" + b"\1" * 40000     # 640×400: a picture is "black" under ~3 KB


def log_text():
    return open(f"{tmp}/log.txt").read()


def state():
    return json.load(open(f"{tmp}/state.json"))["channels"]["main"]


def start(env):
    p = subprocess.Popen([sys.executable, APP], env=env, stdout=open(f"{tmp}/log.txt", "a"), stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    return p


async def main():
    json.dump({"width": 640, "height": 400}, open(f"{tmp}/opts.json", "w"))
    env = {**os.environ, "MILKDROP_PORT": str(PORT), "MILKDROP_HOST": "127.0.0.1", "STATE_FILE": f"{tmp}/state.json",
           "OPTIONS_FILE": f"{tmp}/opts.json", "CHROMIUM_BIN": "/bin/false", "BLACK_SECONDS": "2"}
    p = start(env)
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            control = await s.ws_connect(f"{BASE}/control")

            async def page_with(preset):
                """A page that is showing `preset`; returns it and the messages it was sent as it connected."""
                page = await s.ws_connect(f"{BASE}/page")
                got = []
                try:
                    while True:
                        m = await page.receive(timeout=0.5)
                        got.append(json.loads(m.data))
                except asyncio.TimeoutError:
                    pass
                slow = [n for m in got if m["type"] == "slow" for n in m["names"]]      # as a real page keeps them
                await page.send_str(json.dumps({"type": "status", "ch": 0, "preset": preset, "slow": slow}))
                await asyncio.sleep(0.3)
                return page, got

            # skipping on, the preset locked: Chromium dies by itself while A shows
            await control.send_str(json.dumps({"type": "settings", "minFps": 15, "locked": True}))
            page, _ = await page_with("A")
            assert state()["preset"] == "A"
            await page.close()
            await asyncio.sleep(2.5)
            st = state()
            assert st["slow"] == ["A"] and st["preset"] == "" and st["settings"]["locked"] is False, st
            assert "A was showing when the drawing page went down; skipping it from now on" in log_text()
            print("crash: the preset showing is skipped, not resumed, and unlocked")

            # the next page is told, and not sent back to A
            page, got = await page_with("B")
            assert not any(m["type"] == "resume" for m in got), got
            assert {"type": "slow", "names": ["A"], "ch": 0} in got, got
            print("the new page is told to skip it and doesn't resume it")

            # WebGL taken away on B: blamed at once; the restart that follows blames nothing more
            await page.send_str(json.dumps({"type": "lost", "ch": 0, "preset": "B"}))
            await asyncio.sleep(0.3)
            await page.close()
            await asyncio.sleep(2.5)
            assert state()["slow"] == ["A", "B"], state()
            assert "B made the GPU give up" in log_text()
            print("WebGL lost: that preset is skipped")

            # a picture that froze: real pictures on C, then black with a viewer
            page, _ = await page_with("C")
            viewer = await s.get(f"{BASE}/stream")
            for frame, n in ((REAL, 10), (BLACK, 30)):
                for _ in range(n):
                    await page.send_bytes(b"\0" + frame)
                    await asyncio.sleep(0.1)
            assert "C froze the picture for 2 s" in log_text(), log_text()
            assert state()["slow"] == ["A", "B", "C"]
            viewer.close()
            print("frozen picture: that preset is skipped")

            # a page that comes up black blames nothing (it never drew), nor does a page replaced by a new one
            page, _ = await page_with("D")
            page2, _ = await page_with("E")
            await asyncio.sleep(2.5)
            assert "D " not in log_text() and state()["slow"] == ["A", "B", "C"], log_text()
            print("a page replaced by a new one: nothing blamed")

            # skipping off: a crash only keeps it from being resumed
            await control.send_str(json.dumps({"type": "settings", "minFps": 0}))
            await asyncio.sleep(0.2)
            await page2.close()
            await asyncio.sleep(2.5)
            st = state()
            assert st["slow"] == ["A", "B", "C"] and st["preset"] == "", st
            assert "E was showing when the drawing page went down; not coming back to it" in log_text()
            print("skipping off: not resumed, not skipped")

            if os.name != "nt":         # stopping the app (SIGTERM) is not a crash
                page, _ = await page_with("F")
                p.send_signal(signal.SIGTERM)
                p.wait(10)
                assert state()["preset"] == "F", state()
                print("stopping the app: nothing blamed")
            print("ok")
    finally:
        p.kill()


asyncio.run(main())
