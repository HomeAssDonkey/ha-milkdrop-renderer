# Changelog

Newest first.

## 0.8.4

- **New option `plugin_gain`** (25–800 %, default 100), in the app's Configuration tab: makes the plugin's waveforms
  (local files) bigger for the picture. Local files are often quieter than the radio, which is loudness-normalised and
  squeezed by the station, so Milkdrop reacted less to them. It only changes the picture, never what you hear, and
  leaves the Sendspin player's audio (the radio) alone. Loud parts are clipped, as a loud song would be. `/status`
  and the startup log show the value in use.
- After merging: update the app. Nothing changes until you set it: try `plugin_gain: 200` and play a local file next to
  the radio on a preset that reacts sharply.

## 0.8.3

- **Local files now keep time like the radio.** The Sendspin player's audio (the radio) was drawn 0.1 s before it is
  heard, because the picture reaches the screen about that much later; the plugin's waveforms (local files) were drawn
  right when heard, so they showed up a little late. Both now get the same head start.
- **The head start is a new option, `picture_lead_ms`** (0–1000, default 100), in the app's Configuration tab. Raise it
  if the picture moves after the beat, lower it if before; "Zylot - Paint Spill (Music Reactive Paint Mix)" shows it
  best. The `delayMs` setting can only make the picture later, so it can't do this. `/status` shows the value in use.
- **`/status` shows whether the Sendspin audio reaches the picture.** A new `audio` part under `sendspin`: how often
  audio goes to the picture and how loud it is, how much is waiting and how soon it is due, whether the clock is
  synced, and how many chunks had to be dropped. Room for audio waiting was also raised well above what Music
  Assistant may send ahead, so none has to be dropped.
- After merging: update the app. Nothing to set: `picture_lead_ms` starts at 100, the head start the radio already had.

## 0.8.2

- **Swipe down again to choose the list.** On a locked preset that isn't a favorite, a second swipe down no longer
  puts it into the list being played (or "Favorites") by itself: it opens the **Favorite** panel, with every list to
  choose from and **New list with it**.
- **Swipe down again to take a preset out of the favorites.** On a locked preset that is already a favorite (★), a
  swipe down now takes it out of every list it is in, and the ★ goes away. It stays locked; swipe up to unlock. Another
  swipe down opens the lists again.
- After merging: update the app.

## 0.8.1

- **The picture no longer flips between sources on the radio.** On a radio station Music Assistant's plugin sends a
  short burst of waveforms about once a minute. Each burst took over from the Sendspin player for a few seconds, then
  it switched back. Now the plugin only takes over after 5 seconds of waveforms without a break, and only steady
  waveforms (30 s of them) make the Sendspin player leave the group.
- **Taken out of the group by hand, it joins again when Milkdrop is next opened.** It used to wait until nobody had
  watched for 30 seconds, which a screen that reconnects never reaches. Closing Milkdrop and opening it again is now
  enough.
- **A merged player is left alone.** If Milkdrop Garage is merged with another player in Music Assistant (Settings →
  Players → Merge), the app no longer groups it, since that player is a real speaker too; `/status` says so.
- A test (`test_sendspin.py`) could fail now and then on its own timing; fixed.
- After merging: update the app. If Milkdrop Garage is grouped with GarageRadio by hand now, it stays that way; to let
  the app handle it, take it out once and close and reopen Milkdrop.

## Unreleased

- **Home Assistant now shows this changelog.** It only reads a `CHANGELOG.md` inside the app's own folder, so the file
  moved from the top of the repo to `milkdrop-renderer/`. The app itself has not changed.
  After merging: in Home Assistant, **App store → ⋮ → Check for updates**. There is no update to install.

## 0.8.0

- **Radio stations now move the picture, with no Odroid in between.** Music Assistant's MilkDrop Visualizer plugin
  connects but sends no audio for a radio station (most likely because radio uses a rolling buffer the plugin finds empty; not proven). So each channel with a
  `player` now has its own silent Sendspin player in Music Assistant, **Milkdrop *channel*** (e.g. "Milkdrop Garage").
  Once it is in the speaker's group, Music Assistant sends it the same audio, timed to when it is heard, and the app
  draws that. This is what the Odroid's "Milkdrop odroid-c2-07bc" feed did from outside; it can be turned off once
  this works.
- **It groups itself** (new option `auto_group`, on by default): while the channel is watched, its player plays and
  the plugin has sent nothing for 6 seconds, the app adds its own player to that player's group, and takes it out
  again when nobody has watched for 30 seconds or the plugin has sent audio for 30 seconds. It only ever adds or
  removes its own player, and never one you grouped by hand. With `auto_group: false` it never groups; group it by
  hand.
- **One source at a time.** A channel used to draw every source that sent audio at once when no device was chosen.
  Now it picks one: the plugin while its waveforms arrive, otherwise the Sendspin player, otherwise a device, and it
  doesn't switch back and forth at song changes or pauses. Choosing a device by hand works as before.
- **The plugin's status tells the truth.** It said "streaming" as soon as Music Assistant started a stream, even when
  no audio ever came (that hid the radio problem). It now says "connected, no audio" until waveforms arrive.
  `/status` and the log also say which source is being drawn and what the Sendspin player and grouping are doing.
- The app now runs from its own Python environment with pinned packages (`requirements.txt`; aiosendspin 14.0.0, the
  same as Music Assistant 2.11.1).
- **Claude's rules now come from one place.** The pull request rules that were repeated in `CLAUDE.md` now live in `HomeAssDonkey/claude-repo-template` and are copied into this repo's `.claude/` folder automatically; `CLAUDE.md` just points to `.claude/shared-rules.md`. New with it: a push guard (`.claude/hooks/guard-push`) that stops Claude from pushing to `main`, force-pushing or deleting branches, and short rules on making new repos from the template and on line endings. Nothing in the project itself changed.
  Later rule changes arrive on `main` as commits named "Sync shared Claude rules"; they need no review here.
- After merging: update the app in Home Assistant. Then in Music Assistant open **Settings → Players → Milkdrop Garage
  → Start setup → Connect unpaired** to approve the new player (once). Nothing else: the app groups it when it is
  needed. To keep the Odroid's feed out of the way while testing, ungroup "Milkdrop odroid-c2-07bc" from GarageRadio.

- **Claude's rules now come from one place.** The pull request rules that were repeated in `CLAUDE.md` now live in `HomeAssDonkey/claude-repo-template` and are copied into this repo's `.claude/` folder automatically; `CLAUDE.md` just points to `.claude/shared-rules.md`. New with it: a push guard (`.claude/hooks/guard-push`) that stops Claude from pushing to `main`, force-pushing or deleting branches, and short rules on making new repos from the template and on line endings. Nothing in the project itself changed.
  After merging: nothing. Later rule changes arrive on `main` as commits named "Sync shared Claude rules"; they need no review here.

## 0.7.4

- The pull request rules in `CLAUDE.md` are now the same in all of Adam's repos: every PR aims at `main`, stays a draft until it is done and tested, and goes back to draft (with a comment saying why) before it is changed. So: merge only PRs that aren't drafts. Nothing in the project itself changed.
  After merging: nothing to do.
- **All of Milkdrop's words and buttons now take the song title's look.** The preset name that pops up, the button
  labels and outlines, and the words in the Favorite, Presets and Settings panels are drawn the same way as the song
  title: with **Inverted** each letter and button edge is the inverse of the picture under it, with **Inverted + edge**
  it also gets a dark edge, and with **White** (or with the title **Off**) they stay white with a dark edge as before.
  The setting is still the one in **Settings → Song title & text** (renamed from "Song title"; `titleStyle` is
  unchanged).
- With an inverted look, the chosen button or row (the switch mode, the list tab, the preset playing) is marked by a
  darker fill and a thicker edge instead of a lighter fill, which would wash out the inverse letters on it.
- "Inverted + edge" no longer runs over the − button in Settings.
- After merging: update the app. If you already picked Inverted, the menus switch over by themselves.

## 0.7.3

- **"Skip slower than" now catches presets that are heavy on the GPU.** It used to count the pictures *drawn*, but a
  heavy preset still draws at full speed while reading each picture back from the GPU crawls, so viewers got a few
  frames a second and the preset was never skipped. It now counts the pictures really made.
- **A preset that crashes or freezes the visualizer is not come back to.** After Chromium restarted, the app went
  straight back to the preset it was on, without measuring it, so a preset that brought it down (for example
  "martin + flexi - diamond cutter") did it again and again. Now a preset that was showing when Chromium crashed, that
  made the GPU give up (the WebGL picture was taken away), or that froze the picture is skipped from then on (with
  "Skip slower than" on; with it off it is only not resumed), a lock on it is lifted, and the preset resumed after a
  restart is measured again like any other. The first preset after a restart is measured as well (it used to be
  chosen before the settings arrived, so it never was).
- **Song titles now actually show.** Nothing was sending titles to the app, so the Song title setting had nothing to
  apply to. A channel with a Music Assistant `player` now gets them by itself: the song playing when Milkdrop is
  opened, then each new song. **Settings → Song title** has a new choice, **Off**.
- After merging: update the app. Then, in the picture's Settings, press **Try … skipped again** once if presets were
  skipped before, so they are measured the new way.

## 0.7.2

- CLAUDE.md now describes the project (layout, versioning, tests). Nothing to do.
- **The old built-in Squeezelite player is gone.** Music Assistant's own MilkDrop plugin (`player`, or a channel's
  `player`) does its job for every kind of speaker, without grouping or a second stream. The options
  `squeezelite_server` and `player_name` are removed (Home Assistant drops them from your options by itself), and the
  image is smaller without Squeezelite. **After updating:** if you still had `squeezelite_server` set, set `player` to
  the Music Assistant player you want to visualize instead, and remove the old **Visualizer** player from Music
  Assistant (Settings → Players).
- **The song title can be drawn in the inverse colours of the visualizer.** The app now draws the song title itself
  instead of leaving it to butterchurn, with a new setting `titleStyle`: `white` (white with a dark edge, the default),
  `invert` (each letter shows the inverse of the picture under it, so it always stands out) or `invert-outline` (the
  inverse with a dark edge, for when the picture is mid-grey and the inverse alone would disappear). Choose it from a
  settings page (`{"type":"settings","titleStyle":"invert"}` on `/control`), or on a thin screen from the buttons in
  the picture: **Settings → Song title**. The title shows for 6 seconds, fading in and out, on up to two lines and
  smaller if it has to be. It costs almost nothing: only while a title shows is the picture copied once more before
  it is made into a JPEG. In the buttons' Settings panel the frame rate moved into the "Skip slower than" line, and
  "Try … skipped again" sits beside "Then switch", to make room.
  After merging: update the app. Titles stay white until you pick another style; they now fade in and grow a little
  instead of butterchurn's flying text.

## 0.7.1

- **A black picture now fixes itself.** Now and then the drawing page (Chromium) came up after a restart, for example
  after changing `width` and `height`, and drew only black: the app reported 30 frames a second and the screen stayed
  black until the app was restarted by hand. Now, when someone is watching and no real picture has come for 10 seconds,
  the app restarts Chromium by itself and logs `the picture has been black for 10 s, restarting Chromium`. It tries at
  most 3 times in a row (then logs that it is leaving it alone), and starts counting again with the first real picture.
  Nothing happens while nobody is watching.
  After merging: update the app. Nothing to change in the settings.

- **The frame rate now tells the truth.** `fps` (in `/status` and in Milkdrop's own buttons) used to count pictures
  *drawn*, as a 2-second average, so it could read a steady 30 while pictures were being skipped because the last JPEG
  was still being made. It now counts pictures actually sent. New in `/status`: `drawFps` (drawn, what `fps` used to
  say), `dropped` (drawn but skipped in the last 2 seconds) and `encodeMs` (the average time to make one JPEG). If
  `dropped` is more than 0 or `encodeMs` is near or above the time between pictures (33 ms at 30 fps), the picture
  stutters: lower `jpeg_quality` or the size, or the `fps`.
  After merging: update the app. Anything that reads `fps` from `/status` now sees the sent rate.

- **Swipe down to lock a preset, again to keep it as a favorite, up to unlock.** On a board that plays Milkdrop itself:
  - **Swipe down** locks the preset that is playing: nothing changes it by itself (not the time between switches, not
    a beat, not the minimum frame rate, which would skip a slow one). A swipe sideways still moves to another preset by
    hand, and the lock stays on.
  - **Swipe down again while locked** keeps the preset in the favorites: in the list being played, or in a list called
    "Favorites" (made the first time). A preset that is already a favorite is left as it is. **Swipe up** unlocks.
  - **A ★ in front of the name** (the one that shows in the corner after a swipe and when the buttons are up) says the
    preset is a favorite, and `Locked ·` says it is locked. `/status` shows `locked`.
  - **Closing Milkdrop and opening it again now comes back to the same preset.** Before, the time it was closed counted
    towards the next change, so it often opened on a new one. The preset is also kept over a restart of the app.
  The lock is kept like the other settings. A board's player sends the swipes as `POST /touch` with the gesture `down`
  or `up`; a settings page can send `{"type":"swipe","dir":"down"}` (or `up`), or set `locked` in `settings`.
  After merging: update the app. For the swipes on a thin screen board, also update HA-ThinClient-Odroid-C2 (its
  player sends them), and Brassworks Studio for the screen that draws Milkdrop itself.

## 0.7.0

- **Milkdrop's buttons are drawn into the picture**, for a screen that plays the stream itself (a thin screen board).
  The board passes its touches on (`POST /touch`): hold shows or hides the buttons, a tap presses one, a swipe changes
  the preset. Name and frame rate, previous and next, ☆ Favorite (keep the preset in a list, or a new list), Presets
  (the lists, play only one, delete one) and Settings (skip slow presets, least time between switches, switch right
  away, on a beat or on the downbeat). They hide after 20 seconds untouched, and cost nothing while hidden. Lists are
  renamed in Brassworks Studio (Winamp's settings), where there is a keyboard.
- Every channel is told when the lists change.

  After merging: update the app. The board's player needs HA-ThinClient-Odroid-C2 `claude/renderer-buttons` to use this.

- **The repository moved to the `HomeAssDonkey` GitHub organisation.** Links and clone addresses in this repo now use `HomeAssDonkey/…` instead of `A7QG59F2/…`. The old addresses still redirect, so nothing breaks in the meantime.
  After merging: in Home Assistant, replace the old add-on repository address with the new `https://github.com/HomeAssDonkey/ha-milkdrop-renderer` one (Settings → Apps → App store → ⋮ → Repositories), then reload the store.

## 0.6.0

- **Lists of favorite presets**, shared by all channels. A channel can play one list, and then only its presets come up.
- **Switch on the downbeat** (`changeOn`: `beat` as before, `downbeat`, or `clock`). The time between presets (`cycle`)
  is now the least time: once it is up, the switch waits for the beat you chose. Music Assistant only knows the bars of
  tracks it has analysed, not of live radio; there the app listens for a strong beat itself.
- **Skipping slow presets works with short times too.** With less than about 7 seconds between presets, a slow one was
  never measured long enough to be skipped. Skipped presets are now remembered across restarts, and a minimum higher
  than the app can reach no longer skips everything.
- The status says the highest frame rate that can be reached. The browser draws 60 times a second and can only use
  every 2nd, 3rd… of those, so `fps: 25` really gives 20, and `fps: 30` gives 30.
- A settings page that sends only some settings no longer resets the others.

  After merging: update the app. To get more than 20 frames a second, set `fps` to 30.

## 0.5.0

- **Music Assistant's own MilkDrop Visualizer plugin feeds the visualizer** (`music_assistant`,
  `music_assistant_token`, and `player` on a channel). The app takes the waveform Music Assistant already decodes
  for a player, timed to when it is heard, so it works with every player (Squeezelite, Echo, Cast, Sendspin…) with
  no grouping, no extra player and no second stream. This replaces 0.4.0's following (sync/mirror with a built-in
  player per channel).
- Presets change on a beat when Music Assistant knows the beats.
- A channel fed by Music Assistant starts with an audio delay of 0 (its frames are already timed to the sound).

  After merging: update the app, turn on **MilkDrop Visualizer** in Music Assistant (Settings → Plugins). In the
  options, rename each channel's `follow` to `player` (`follow` still works) and remove `mode` if you set it. The
  per-channel built-in players ("Visualizer Garage", …) are gone: remove them in Music Assistant. The single
  built-in "Visualizer" player (`squeezelite_server`, no channels) still works but isn't needed any more.

## 0.4.0

- **Channels**: several visualizers at once, one per speaker (`channels` option). Each has its own picture
  (`/stream?channel=garage`), built-in Music Assistant player, tuning and settings pages, so two speakers playing
  different music each get their own. All channels draw in the same Chromium, and only while somebody watches.
- **Follow a speaker** (`music_assistant`, `music_assistant_token`, and `follow` on a channel): no more grouping by
  hand. While the speaker plays and the channel is watched, the app joins its built-in player to the speaker's sync
  group (Squeezelite speakers) or has it play the same track at the same position (Echo, Cast and others it can't
  sync with), and undoes that afterwards.
- The built-in player's level is evened out, so a lowered group volume no longer flattens the picture.
- `music_assistant` replaces `squeezelite_server` for most setups (`squeezelite_server` still works and wins).
- Fixed: the app noticed a kiosk leaving only when the next frame was sent.

  After merging: update the app. Nothing changes until you add `channels`; a single visualizer works as before and
  keeps its settings. To follow speakers, set `music_assistant` and a token, then add channels with `follow`
  (see DOCS.md). Kiosks for a channel use `/stream?channel=<name>`. Old built-in "Visualizer" player: with channels,
  new ones named "Visualizer <channel>" appear in Music Assistant; the old one can be removed there.

- CLAUDE.md spells out the coworker workflow (branch + PR, Adam merges, Home Assistant changes arrive as files). Permission rules also block `gh pr merge` and merging through the GitHub API.
  After merging: nothing.
- Claude Code permission rules (`.claude/settings.json`): branch pushes, new branches and pull requests are allowed; force-pushes, pushes to `main`/`master`, deletes and merges are blocked. Every PR now carries a changelog entry (see CLAUDE.md).
  After merging: nothing.

## 0.3.1

- Fixed: the drawing page never got its settings or audio on older aiohttp (the Home Assistant image's), so the visualizer stayed blank.

## 0.3.0

- Built-in Music Assistant player (`squeezelite_server`, `player_name`): the visualizer can follow what Music Assistant plays.
- Host port moved from 8097 to 8190 (Music Assistant uses 8097).

## 0.2.1

- Generic names and examples; the app slug is now `milkdrop_renderer` (uninstall an old `odroid_milkdrop` install).

## 0.2.0

- `audio_device` option and a `/control` socket: choose which device the music is heard from, and tune Milkdrop from a settings page.
