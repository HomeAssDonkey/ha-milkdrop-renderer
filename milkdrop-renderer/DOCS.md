# Milkdrop renderer

Draws the Milkdrop visualizer (butterchurn) on this machine and streams it to a kiosk or screen, so a
device with a weak GPU only has to show a picture.

```
Music Assistant (MilkDrop Visualizer plugin) ─┐
Music Assistant ─Sendspin─▶ "Milkdrop Garage" ─┼─▶ this app ──▶ headless Chromium (butterchurn, WebGL 2)
audio device ──ws /audio──────────────────────┘        │
kiosk <img src=/stream?channel=…> ◀── MJPEG ───────────┘
```

It only draws while the kiosk is showing it. If the app is stopped or unreachable, the kiosk draws Milkdrop
itself (slowly) and switches back once the app is running again.

## Setup with Music Assistant (recommended)

1. In Music Assistant: **Settings → Plugins → Add a plugin → MilkDrop Visualizer**. It reads the audio Music Assistant
   already decodes for each player, so it works with every player (Echo, Cast, Sendspin, AirPlay, …) with
   no grouping. It can't read a radio station; the channel's own Sendspin player covers that (below).
2. In Music Assistant, create a long-lived token in your user's profile. (Long-lived tokens last a year; renew it then.)
3. In this app's options set `music_assistant` (e.g. `192.0.2.5`, port 8095 is assumed), `music_assistant_token`, and
   a channel per speaker you want to watch:

   ```yaml
   music_assistant: 192.0.2.5
   music_assistant_token: "eyJ…"
   channels:
     - name: Garage
       player: Car-Radio
     - name: Kitchen
       player: KitchenEcho
   ```
4. Point each kiosk at its channel: `http://<home-assistant-ip>:8190/stream?channel=garage`.

5. Approve the channel's Sendspin player once (see below): **Settings → Players → Milkdrop Garage → Start setup →
   Connect unpaired**.

That's all: while a kiosk watches a channel, the app takes that player's waveform from Music Assistant, timed to
when it is heard. When nobody has watched for 30 seconds it lets go.

### Radio: the channel's own Sendspin player

The plugin can't read everything: for a radio station (and music a provider streams straight to the device) it
connects but sends no audio. For that, each channel with a `player` also has its own silent player in Music
Assistant, **Milkdrop *channel*** (e.g. "Milkdrop Garage"; "Milkdrop" without channels). It is a Sendspin player: once
it is in the speaker's group, Music Assistant sends it the same audio, stamped with when it is heard, and the app draws
each sample at that moment. It plays nothing out loud.

- **Approve it once.** It appears in Music Assistant after the app starts. Open **Settings → Players**, choose it, then
  **Start setup → Connect unpaired**. Its key is kept in the app's own storage, so updates and restarts keep the same
  player. (Renaming a channel makes a new one; remove the old one in Music Assistant.)
- **Grouping is automatic** (`auto_group`, on by default): while the channel is watched, its player is playing and the
  plugin hasn't sent audio steadily for 6 seconds, the app adds its own player to that player's group (to the group's leader
  when the player is synced to another). It takes it out again when nobody has watched for 30 seconds, or when the
  plugin has sent audio for 30 seconds without a break (a local file). On a radio station the plugin sends a short
  burst now and then; that doesn't count. It only ever adds or removes its own player, never changes
  another member, the playback or the volume, and never takes out a player it didn't add itself: if you group it by
  hand, it stays. If you take it out by hand, it isn't added again until the channel is next opened (closing Milkdrop
  and opening it again is enough). A player that plays in a group player is left alone (group by hand), and so is
  Milkdrop Garage if it was merged with another player in Music Assistant.
- With `auto_group: false` the app never groups: group the player with the speaker by hand in Music Assistant and
  leave it there.
- If Music Assistant can't be reached or the player isn't approved yet, everything else works as before; `/status`
  says what it is waiting for.

The app looks for Music Assistant's Sendspin server on the same host as `music_assistant`, port 8927.

## Setup with a device that sends its own audio

1. Install and start this app.
2. Point the device that plays the music (and the kiosk that shows the picture) at
   `http://<home-assistant-ip>:8190`: audio goes to `/audio`, the picture comes from `/stream`.

## Options

| Option | Default | |
|---|---|---|
| `width`, `height` | 640, 400 | Size Milkdrop is drawn at; the kiosk scales it up |
| `fps` | 30 | Frames a second, at most. It comes out as 60, 30, 20, 15…: 25 gives 20 |
| `jpeg_quality` | 80 | Picture quality of the stream (30–95) |
| `gpu` | true | Draw on the GPU (Intel/AMD through `/dev/dri`, Vulkan). Off = software (SwiftShader) only |
| `music_assistant` | *(empty)* | Your Music Assistant server: `192.0.2.5`, `192.0.2.5:8095` or `http://…` |
| `music_assistant_token` | *(empty)* | A long-lived Music Assistant token |
| `picture_lead_ms` | 100 | How much earlier than it is heard audio from Music Assistant (the plugin's and the Sendspin player's) is drawn, to make up for the picture reaching the screen later (0–1000). Raise it if the picture moves after the beat, lower it if before. The `delayMs` setting can only make the picture later |
| `plugin_gain` | 100 | How big the plugin's waveforms (local files) are drawn, in percent (25–800). Local files are often quieter than the radio, which is loudness-normalised and squeezed by the station; raise it (try 200) if Milkdrop reacts less to them. It only changes the picture, never what you hear, and not the Sendspin player's audio |
| `auto_group` | true | Group each channel's Sendspin player with its speaker by itself when the plugin sends no audio (radio). Off = group it by hand |
| `channels` | *(none)* | A visualizer per speaker: `name`, `player` (a Music Assistant player, by name or id), and optionally `audio_device`. None = one visualizer, as before |
| `player` | *(empty)* | Without channels: the Music Assistant player to visualize |
| `audio_device` | *(empty)* | Without channels: which source is heard, by name or address (e.g. `player-1` or `192.0.2.10`). Empty = any. A choice made from a settings page is remembered by the app and wins over this |

If the GPU gives no WebGL 2, the app switches to software by itself. Software only manages a few frames a
second at 640×400, so lower the size if that happens. The log names what it draws with (`Drawing with: …`).

If the drawing page comes up black (no real picture for 10 seconds while a screen is watching), the app restarts
Chromium by itself, up to 3 times in a row. The log says `the picture has been black for 10 s, restarting Chromium`.

A board that plays the picture itself passes its touches on (`POST /touch`): tap, hold, swipe left or right (`next`,
`prev`), swipe down (`down`: lock the preset that is playing; again while locked, show the **Favorite** panel to choose
the list to keep it in, or **New list with it**; again on a preset that is a favorite already, take it out of every list
it is in, still locked) and swipe up (`up`: unlock). A ★ before the name says it is a favorite, and
`Locked ·` that it is locked. The lock is the `locked` setting on `/control` and shows in `/status`. Closing Milkdrop and
opening it again, or restarting the app, comes back to the same preset.

`/status?channel=garage` also shows the audio: `player.state` is the plugin feed (`connected, no audio` until
waveforms really arrive, then `streaming`), `source` the source being drawn, and `sendspin` the channel's Sendspin
player: its `state` (`waiting for approval…`, `approved, no audio`, `receiving audio`, …), its Sendspin `client_id`
and Music Assistant `player_id` (they differ), `group`, what grouping is doing, and `audio`, whether its audio
really reaches the picture: `sent_per_s` (about 30 while it is drawn), `peak` (the loudest sample sent in the last
2 s, 0–32767; 0 means silence), `chunks` and `bytes` waiting, `first_due_s` and `last_due_s` (how soon the first and
last of them are drawn), `dropped` (chunks it had no room for; should stay 0) and `synced` (its clock is synced to
Music Assistant's).

`/status` shows how the picture is really doing: `fps` is pictures sent a second, `drawFps` pictures drawn,
`dropped` drawn ones skipped in the last 2 seconds (the last JPEG was still being made) and `encodeMs` the average
time for one JPEG. Skipped pictures show as stutter; if `encodeMs` is near the time between pictures (33 ms at
30 fps), lower `jpeg_quality`, the size or `fps`.

## Channels

Each channel is its own Milkdrop with its own picture, tuning and settings pages, so two speakers playing different
music each get their own visualizer. A channel's name in lower case is its URL: `?channel=garage` on `/stream`,
`/audio`, `/control` and `/status` (without it, the first channel). A channel only draws while somebody watches it.
Each costs about as much GPU as the single visualizer did, so 2–3 at 640×400 is comfortable on an Intel iGPU;
with more, lower the size or `fps`.

Presets change on a beat when Music Assistant knows the track's beats (it works them out a few seconds into a track);
for anything else, such as live radio, the app listens for a strong beat itself. `changeOn` chooses: `beat`,
`downbeat` (the first beat of a bar; a heard beat counts too, as that can't tell the bars) or `clock` (don't wait).
`cycle` is the least time between two presets, and 0 never changes them. A channel fed by Music Assistant starts with an audio delay of 0, because its
frames already come timed to the sound. Audio from Music Assistant (the plugin's and the Sendspin player's) is drawn
`picture_lead_ms` (0.1 s) before it is heard, because the picture reaches the screen about that much later. To tune it,
play something with a clear beat, show a preset that reacts sharply (such as "Zylot - Paint Spill (Music Reactive
Paint Mix)", black when there's no sound), and change the option until the picture lands on the beat. If local files
look tamer than the radio, raise `plugin_gain`: the radio arrives louder and more squeezed, so the same preset moves
more with it. If a speaker reports its
position late (some do), raise the delay.

## Which source it hears

Each channel draws one source at a time: Music Assistant's waveform of its `player` (shown as "Music Assistant"), its
Sendspin player ("Milkdrop Garage", shown as "Sendspin"), or a device on `/audio` (`/audio?channel=garage` for a
channel). With no device chosen the channel picks by itself: the plugin while its waveforms arrive, otherwise the
Sendspin player, otherwise a device. A source that is being drawn stays drawn while it sends audio, and the plugin
takes over only after its waveforms have kept coming for 5 seconds without a break, so song changes, pauses and the
plugin's short bursts on a radio station don't switch back and forth. The log says each switch (`drawing from …`), and `/status` shows it as `source` (and `drawn` in `sources`).

Devices that aren't chosen are told to stop sending, and their commands are ignored. A device is known by the name it
gives (`/audio?name=player-1`, or a `{"type":"hello","name":"player-1"}` message), or by its address if it gives none.

Choose the device from a settings page that uses `/control` (below; it can list the devices connected now and which
are sending), or set `audio_device` above; the Sendspin player can be chosen by its name. The choice is kept in the
app's own storage across restarts; "Any device" lets the channel pick again.

## Settings pages (`/control`)

`/control` (`/control?channel=garage`) is a WebSocket for a settings page (no audio). It sends the channel's state
(`control`: the channel, the chosen device, the sources it can see, the tuning, and `player`: the Music Assistant
player and what its feed is doing; `status`: presets, what it draws with, frames a second) and takes the same
commands as `/audio` (`settings` with any of `cycle`, `minFps`, `delayMs`, `changeOn`, `titleStyle`; `next`, `prev`, `preset`,
`forget_slow`, `title`) plus `{"type":"source","device":"player-1"}` (empty = any device). The tuning is kept across restarts too.

`minFps` (**Skip slower than** in the picture's Settings) skips presets this machine can't keep up with. Each preset
is measured for a few seconds after it fades in, by the pictures really made (drawn, read back from the GPU and turned
into a JPEG), not only the ones drawn. A preset that brings the drawing page down is treated the same way: one that
was showing when Chromium crashed, that made the GPU give up (WebGL context lost) or that froze the picture
(black for `BLACK_SECONDS` after real pictures) is skipped from then on, and is never the preset the app comes back
to after the restart (with `minFps` off it is only not come back to). The preset resumed after a restart is measured
again too. `forget_slow` (**Try … skipped again**) clears the list.

Song titles show over the picture for 6 seconds (fading in and out, on up to two lines). A channel with a Music
Assistant `player` gets them by itself: the song playing when the channel is opened, then each new one. Anything else
can send `{"type":"title","title":"Song name"}`. `titleStyle` says how it is drawn: `white` (the default, white with a
dark edge), `invert` (the inverse of the picture under the letters, so it always stands out from the colours behind
it), `invert-outline` (the inverse with a dark edge, which keeps it readable where the picture is mid-grey) or `off`
(no titles). The preset name, the buttons and the panels in the picture use the same look (white with a dark edge
when titles are `off`). It can also be changed from the buttons in the picture: **Settings → Song title & text**.

Favorites are named lists of presets, the same ones for every channel. `control` has them as `lists`, and the one this
channel plays as `playing` (empty = all presets). `{"type":"list","op":…,"name":…}` changes them: `create` (with a
`preset` if you like), `add` and `remove` (with `preset`), `rename` (with `to`), `delete`, and `play` (an empty name plays
all presets).

## Screens that show the picture themselves (`/touch`)

A screen that plays `/stream` with no web page of its own (a thin screen board) can't draw buttons, so the app draws
them into that channel's picture. The screen sends its touches: `POST /touch?channel=garage` with
`{"gesture": "tap" | "hold" | "next" | "prev", "x": 0…1, "y": 0…1}`. Hold shows or hides the buttons, a tap presses
one, next and prev change the preset. The answer `{"close": true}` means the tap was on no button with none showing:
the screen is to leave the visualizer. Everyone watching that channel sees the buttons while they show.

## Network

Port 8190 on the Home Assistant machine (8098 inside the app; Music Assistant uses 8097 and
another app may use 8098 on the machine): `/stream` (the picture), `/audio` (the devices' link), `/control` (settings pages), `/touch` (screens' touches), `/status` (JSON) and `/` (a page to watch
the stream in a browser). There's no login: anyone on your network can watch the visualizer, send it audio, or change its settings and favorites,
nothing more. To use another port, change it under the app's **Network** section and
point the audio device and the kiosk at the new port.
