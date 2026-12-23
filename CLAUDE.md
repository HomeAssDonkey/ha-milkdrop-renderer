# ha-milkdrop-renderer

## Pull requests

@.claude/shared-rules.md

The shared rules above are synced from `HomeAssDonkey/claude-repo-template`; change them there. If they didn't load: never push to `main`, never merge; Adam merges.

## This project

- A Home Assistant app: `milkdrop-renderer/` (`config.yaml`, `Dockerfile`, `DOCS.md` for users, `rootfs/app/renderer.py` the server, `rootfs/app/www/render.js` the drawing page in headless Chromium). The README has the tests and how to run it off Home Assistant.
- Audio comes from Music Assistant's MilkDrop Visualizer plugin (a channel's `player`), from the channel's own silent Sendspin player in Music Assistant ("Milkdrop <channel>", for what the plugin can't read, such as radio; grouped with the channel's player by `Grouper` unless `auto_group` is off), or from devices that send it to `/audio`. One source is drawn per channel (`Channel.choose`). aiosendspin is pinned to Music Assistant's own version in `milkdrop-renderer/requirements.txt` (MA 2.11.1 → 14.0.0) and installed into `/opt/venv`; the player's key and pairing live in `/data/sendspin/<channel>/`. The Odroid's Sendspin feed (HomeAssDonkey/ODroid-C2) did the same job from outside and is being retired. The built-in Squeezelite player was removed in 0.7.2; don't add it back.
- A user-visible change bumps `version` in `config.yaml` and gets a matching `## <version>` heading in the changelog, `milkdrop-renderer/CHANGELOG.md` (Home Assistant only shows it from the app's folder); options also go in `DOCS.md` and, for a new one, the `schema` in `config.yaml`.
- Run `node --test test/render.test.mjs` and every `python3 test/test_*.py` before a PR (`test_sendspin.py` also checks the saved key when aiosendspin is installed). On Windows set `PYTHONIOENCODING=utf-8` first, or the app dies printing `←`/`×` to the console (that was why `test_plugin_feed.py` seemed to fail there). The SIGTERM step of `test_crash_blame.py` only runs off Windows.
- It is installed on Home Assistant only through the app store, by Adam.
