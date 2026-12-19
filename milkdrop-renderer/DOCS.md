# Milkdrop renderer

Draws the Milkdrop visualizer (butterchurn) on this machine and streams it to a kiosk or screen, so a
device with a weak GPU only has to show a picture.

```
Music Assistant (MilkDrop Visualizer plugin) ─┐
audio device ──ws /audio──────────────────────┼─▶ this app ──▶ headless Chromium (butterchurn, WebGL 2)
kiosk <img src=/stream?channel=…> ◀── MJPEG ──────────────────────────┘
```

It only draws while the kiosk is showing it. If the app is stopped or unreachable, the kiosk draws Milkdrop
itself (slowly) and switches back once the app is running again.

## Setup with Music Assistant (recommended)

1. In Music Assistant: **Settings → Plugins → Add a plugin → MilkDrop Visualizer**. It reads the audio Music Assistant
   already decodes for each player, so it works with every player (Squeezelite, Echo, Cast, Sendspin, …) with
   no grouping and no extra player.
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

That's all: while a kiosk watches a channel, the app takes that player's waveform from Music Assistant, timed to
when it is heard. When nobody has watched for 30 seconds it lets go. Music a provider streams straight to the device
(not decoded by Music Assistant) gives no waveform, so the picture stays still while that plays.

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
| `channels` | *(none)* | A visualizer per speaker: `name`, `player` (a Music Assistant player, by name or id), and optionally `audio_device`. None = one visualizer, as before |
| `player` | *(empty)* | Without channels: the Music Assistant player to visualize |
| `audio_device` | *(empty)* | Without channels: which source is heard, by name or address (e.g. `player-1` or `192.0.2.10`). Empty = any. A choice made from a settings page is remembered by the app and wins over this |
| `squeezelite_server` | *(empty)* | Old way, without channels only: the address of a Music Assistant (or Lyrion) server for a built-in Squeezelite player (below). `player` replaces it |
| `player_name` | `Visualizer` | The built-in player's name |

If the GPU gives no WebGL 2, the app switches to software by itself. Software only manages a few frames a
second at 640×400, so lower the size if that happens. The log names what it draws with (`Drawing with: …`).

If the drawing page comes up black (no real picture for 10 seconds while a screen is watching), the app restarts
Chromium by itself, up to 3 times in a row. The log says `the picture has been black for 10 s, restarting Chromium`.

A board that plays the picture itself passes its touches on (`POST /touch`): tap, hold, swipe left or right (`next`,
`prev`), swipe down (`down`: lock the preset that is playing; again while locked, keep it in the favorites, in the list
being played or one called "Favorites") and swipe up (`up`: unlock). A ★ before the name says it is a favorite, and
`Locked ·` that it is locked. The lock is the `locked` setting on `/control` and shows in `/status`. Closing Milkdrop and
opening it again, or restarting the app, comes back to the same preset.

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
frames already come timed to the sound; if a speaker reports its position late (some do), raise it.

## The built-in player (old way)

Before Music Assistant had its plugin, the app ran its own silent Squeezelite player that you grouped with the
speaker. It still works for the single-visualizer setup, but `player` (above) is simpler and works with every
speaker.

Set `squeezelite_server` to your Music Assistant server's address (the Home Assistant machine's IP, if Music Assistant
runs as an app there; Squeezelite players connect on port 3483) and restart the app. In Music Assistant a new player
named **Visualizer** appears (turn on its Squeezelite/Slimproto provider if it doesn't). It makes no sound.

1. In Music Assistant, **group** the Visualizer with the player that makes the sound (the radio, a speaker): the player
   menu → *Group/sync with*. Music Assistant then sends both the same music, in step.
2. Choose it as the audio source: in `audio_device`, or on a settings page: **Visualizer** (shown as "built-in player").
3. Leave the Visualizer's volume at 100%: the picture is drawn from the samples after the volume is applied, so a
   quiet Visualizer is a flat one.
4. If the picture runs ahead of or behind the sound, use the audio delay setting.

Notes: it plays at 48 kHz, and Music Assistant converts to that. With the source set to "any device" the built-in
player is only heard while it carries real sound. Its identity (a made-up MAC address) is kept in the app's storage
so Music Assistant sees the same player after a restart. The app's image is larger for it (Squeezelite brings audio
libraries).

## Which device it hears

Any device can connect to `/audio` (`/audio?channel=garage` for a channel), but each channel listens to only one
source: a device, Music Assistant's waveform of its `player` (shown as "Music Assistant"), or the built-in player. Devices that aren't listened to are
told to stop sending, and their commands are ignored. A device is known by the name it gives (`/audio?name=player-1`,
or a `{"type":"hello","name":"player-1"}` message), or by its address if it gives none.

Choose the device (the built-in player included) from a settings page that uses `/control` (below; it can list the devices connected now and which
are sending), or set `audio_device` above. The choice is kept in the
app's own storage across restarts; "Any device" restores the old behaviour.

## Settings pages (`/control`)

`/control` (`/control?channel=garage`) is a WebSocket for a settings page (no audio). It sends the channel's state
(`control`: the channel, the chosen device, the sources it can see, the tuning, and `player`: the Music Assistant
player and what its feed is doing; `status`: presets, what it draws with, frames a second) and takes the same
commands as `/audio` (`settings` with any of `cycle`, `minFps`, `delayMs`, `changeOn`, `titleStyle`; `next`, `prev`, `preset`,
`forget_slow`, `title`) plus `{"type":"source","device":"player-1"}` (empty = any device). The tuning is kept across restarts too.

`{"type":"title","title":"Song name"}` shows the song title over the picture for 6 seconds (fading in and out, on up
to two lines). `titleStyle` says how it is drawn: `white` (the default, white with a dark edge), `invert` (the inverse
of the picture under the letters, so it always stands out from the colours behind it) or `invert-outline` (the
inverse with a dark edge, which keeps it readable where the picture is mid-grey). It can also be changed from the
buttons in the picture: **Settings → Song title**.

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
