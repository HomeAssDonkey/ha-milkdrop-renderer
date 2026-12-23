# ha-milkdrop-renderer

## Pull requests

These are the same in every one of Adam's repos; change them in all of them or none.

- Work goes on a `claude/<short-topic>` branch made from `main`, in small commits with plain messages. Never push to `main`, force-push, delete a branch or merge; Adam reviews and merges.
- Every pull request aims at `main`, never at another branch (a PR merged into a branch that is already in `main` never reaches `main`). If it needs another PR merged first, say which.
- Open a PR as a draft, and mark it ready only once it is done and tested (on the real device where it can be). Adam merges only ready PRs. The description says what changed and why, how to test it, and anything risky (wiring, mains power, flashing a device, Home Assistant changes).
- Before changing a ready PR, put it back to draft (`gh pr ready --undo`) and say why in a PR comment; mark it ready again when done. Before pushing to a PR's branch, check it is still open (`gh pr view <n> --json state`); once it is merged, changes go in a new PR from `main`. Never edit a merged PR's description to cover unmerged work.
- Every pull request includes a changelog entry in this repo's `CHANGELOG.md`: newest first, in plain language, saying what changed and what to do after merging. If there is none yet, the PR starts one.
- Home Assistant and ESPHome changes are delivered as files in the PR for Adam to apply. Never write to Home Assistant directly (reading its state is fine); the HA connectors are read-only on purpose, so don't look for a way around that. Give any HA-side setup as steps for Adam. Install anything on Home Assistant only through the Apps store or HACS, with Adam's approval, never through the Supervisor API.

## This project

- A Home Assistant app: `milkdrop-renderer/` (`config.yaml`, `Dockerfile`, `DOCS.md` for users, `rootfs/app/renderer.py` the server, `rootfs/app/www/render.js` the drawing page in headless Chromium). The README has the tests and how to run it off Home Assistant.
- Audio comes from Music Assistant's MilkDrop Visualizer plugin (a channel's `player`) or from devices that send it to `/audio`. The built-in Squeezelite player was removed in 0.7.2; don't add it back.
- A user-visible change bumps `version` in `config.yaml` and gets a matching `## <version>` heading in the changelog; options also go in `DOCS.md` and, for a new one, the `schema` in `config.yaml`.
- Run `node --test test/render.test.mjs` and every `python3 test/test_*.py` before a PR. On Windows set `PYTHONIOENCODING=utf-8` first, or the app dies printing `←`/`×` to the console (that was why `test_plugin_feed.py` seemed to fail there). The SIGTERM step of `test_crash_blame.py` only runs off Windows.
- It is installed on Home Assistant only through the app store, by Adam.
