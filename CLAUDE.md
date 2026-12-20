# ha-milkdrop-renderer

## Pull requests

- Changes go to a `claude/<short-topic>` branch and a pull request. Don't push to `main` directly and don't merge your own PR; Adam reviews and merges. Review feedback goes on the same branch.
- Home Assistant and ESPHome changes are delivered as files in the PR for Adam to apply. The HA connectors are read-only on purpose; don't look for a way around that.
- Every pull request includes a changelog entry in this repo's `CHANGELOG.md`: newest first, in plain language, saying what changed and what to do after merging. If the repo has no changelog yet, the PR starts one.

## This project

- A Home Assistant app: `milkdrop-renderer/` (`config.yaml`, `Dockerfile`, `DOCS.md` for users, `rootfs/app/renderer.py` the server, `rootfs/app/www/render.js` the drawing page in headless Chromium). The README has the tests and how to run it off Home Assistant.
- Audio comes from Music Assistant's MilkDrop Visualizer plugin (a channel's `player`) or from devices that send it to `/audio`. The built-in Squeezelite player was removed in 0.7.2; don't add it back.
- A user-visible change bumps `version` in `config.yaml` and gets a matching `## <version>` heading in the changelog; options also go in `DOCS.md` and, for a new one, the `schema` in `config.yaml`.
- Run `node --test test/render.test.mjs` and every `python3 test/test_*.py` before a PR. On Windows set `PYTHONIOENCODING=utf-8` first, or the app dies printing `←`/`×` to the console (that was why `test_plugin_feed.py` seemed to fail there). The SIGTERM step of `test_crash_blame.py` only runs off Windows.
- It is installed on Home Assistant only through the app store, by Adam.
