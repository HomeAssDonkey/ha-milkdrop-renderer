"""Song titles from Music Assistant: while a channel with a `player` is watched, the page is sent the title playing
on that player, then each new one (from player_updated events), once each; nothing while nobody watches. Against
the real renderer.py, a stand-in Music Assistant API (/ws) and a stand-in drawing page. Needs python3-aiohttp.
Run: python3 test/test_titles.py"""
import asyncio, atexit, json, os, subprocess, sys, tempfile
import aiohttp
from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "milkdrop-renderer", "rootfs", "app", "renderer.py")
tmp = tempfile.mkdtemp()
MA_PORT, PORT = 18218, 18118
BASE = f"http://127.0.0.1:{PORT}"
media = {"uri": "x://1", "title": "Song One", "artist": "Band"}
clients = []


def player():
    return {"player_id": "car", "name": "Car-Radio", "current_media": dict(media)}


async def api(request):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    await ws.send_str(json.dumps({"server_id": "x", "server_version": "2.10.13", "schema_version": 30}))
    async for msg in ws:
        m = json.loads(msg.data)
        if m["command"] == "auth":
            ok = m["args"]["token"] == "secret"
            await ws.send_str(json.dumps({"message_id": "auth", "result": {}} if ok else
                                         {"message_id": "auth", "error_code": 20, "details": "Invalid token"}))
            if ok:
                clients.append(ws)          # events from now on
        elif m["command"] == "players/all":
            await ws.send_str(json.dumps({"message_id": m["message_id"], "result": [
                {"player_id": "tv", "name": "TV", "current_media": {"uri": "y", "title": "Not this one"}}, player()]}))
    if ws in clients:
        clients.remove(ws)
    return ws


async def event(pid="car", data=None):
    for ws in list(clients):
        await ws.send_str(json.dumps({"event": "player_updated", "object_id": pid, "data": data or player()}))


async def main():
    ma = web.Application()
    ma.router.add_get("/ws", api)
    runner = web.AppRunner(ma)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", MA_PORT).start()
    json.dump({"width": 640, "height": 400, "music_assistant": f"http://127.0.0.1:{MA_PORT}",
               "music_assistant_token": "secret", "player": "Car-Radio"}, open(f"{tmp}/opts.json", "w"))
    env = {**os.environ, "MILKDROP_PORT": str(PORT), "MILKDROP_HOST": "127.0.0.1", "STATE_FILE": f"{tmp}/state.json",
           "OPTIONS_FILE": f"{tmp}/opts.json", "CHROMIUM_BIN": "/bin/false", "FEED_GRACE": "0"}
    p = subprocess.Popen([sys.executable, APP], env=env, stdout=open(f"{tmp}/log.txt", "a"), stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    try:
        await asyncio.sleep(1.5)
        async with aiohttp.ClientSession() as s:
            page = await s.ws_connect(f"{BASE}/page")
            titles = []

            async def read():
                async for msg in page:
                    if msg.type == aiohttp.WSMsgType.TEXT and json.loads(msg.data).get("type") == "title":
                        titles.append(json.loads(msg.data)["title"])
            asyncio.create_task(read())

            await event()
            await asyncio.sleep(1)
            assert titles == [] and clients == [], "titles while nobody watches"
            print("nobody watching: no titles, no connection")

            viewer = await s.get(f"{BASE}/stream")
            for _ in range(30):
                await asyncio.sleep(0.1)
                if titles:
                    break
            assert titles == ["Band – Song One"], titles
            print("watched: the title playing now")

            await event()                                               # the same song (its position moved)
            await event("tv", {"player_id": "tv", "current_media": {"uri": "z", "title": "Other player"}})
            media.update(title="Song Two", artist="")
            await event()
            await asyncio.sleep(0.5)
            assert titles == ["Band – Song One", "Song Two"], titles
            print("each new song once, only from its own player")

            viewer.close()
            await asyncio.sleep(1.5)
            await event()
            media.update(title="Song Three")
            await event()
            await asyncio.sleep(0.5)
            assert titles == ["Band – Song One", "Song Two"], titles
            print("closed: no more titles")
            await page.close()
            print("ok")
    finally:
        p.kill()
        await runner.cleanup()


asyncio.run(main())
