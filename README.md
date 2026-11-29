# Fraimic E-Ink Canvas for Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Browse artwork, build playlists, and manage your Fraimic colour e-ink frames from
Home Assistant. The integration converts ordinary images for the six-colour
display and delivers them over your local network or through your Fraimic account.

![The Fraimic artwork gallery with the current artwork thumbnail in the bottom-left player](docs/screenshots/gallery-2.1.png)

- **An artwork dashboard:** browse your library, Reframed, Wallhaven, museums,
  and photography sources. Search, filter, and save favorites.
- **Playlists and a queue:** create named playlists, add them to a frame’s queue, and
  choose what plays next. Each frame keeps its own playback order.
- **Auto mode:** when the queue runs out, keep changing the art on a schedule
  from sources you choose, such as Favorites, a museum, or a Reframed collection.
- **Picture controls:** position the crop and choose fit, tone, and dithering.
  Preview tone and dithering inside the crop without refreshing the frame (beta).
- **Home Assistant data on the wall:** add weather, clocks, calendars, sensor
  values, and other overlays, or render a full dashboard screen.
- **Morning briefings over your artwork:** show a temporary colour strip with
  icons, priorities, and routine progress. Refresh changed content during the
  morning window, then return to the artwork.
- **Battery-aware delivery:** upload locally while the frame is awake, queue
  for later, or choose **Hybrid** to use local delivery when awake and cloud
  delivery for a scheduled wake when asleep.
- **Native Home Assistant integration:** UI setup, discovery, entities, a media
  player, and actions for automations. No YAML required to get started.

Fraimic **3.3** lets local frames sleep between pictures and wake on their own
schedule (firmware 0.2.31), and adds dictation to Create. See the
[release notes](docs/release-3.3.md).

## Installation

Requires **Home Assistant 2025.12 or newer**. Both frame sizes have been tested:

| Frame | Native resolution |
|-------|-------------------|
| Standard Canvas, 13.3-inch | 1600 × 1200 |
| Large Canvas, 31.5-inch | 1440 × 2560 |

Set the mount rotation in the frame's options for portrait or landscape use.

### HACS

1. In HACS, open **⋮ → Custom repositories**.
2. Add `https://github.com/kristofferR/ha-fraimic-eink` as an **Integration**.
3. Install **Fraimic E-Ink Canvas** and restart Home Assistant.

For a manual installation, copy `custom_components/fraimic/` into your Home
Assistant `config/custom_components/` directory and restart.

### Updating

Back up Home Assistant, update the integration in HACS, restart Home Assistant,
and reload the browser or companion-app page to load the new panel. Upgrading
from 2.0 preserves your library, playlists, and delivery settings. Hybrid is
optional; select it in the frame's integration options.

**Upgrading from 1.x:** existing frame slides migrate into named playlists.

**The old `scene.*` entities and virtual “Fraimic Scenes” device have been
removed.** Saved Fraimic scenes remain available through `fraimic.send_scene`;
update automations that used `scene.turn_on`. See the
[2.0 upgrade notes](docs/release-2.0.md#upgrading-from-1x).

## Setup

1. Wake the frame, then open **Settings → Devices & Services → Add Integration →
   Fraimic E-Ink Canvas**. Discovered frames can also be added from that page.
2. Enter `fraimic.local` or the frame's IP address. Add each frame separately;
   use individual IP addresses when you have several.
3. Confirm the detected resolution, or select the model if the firmware does
   not report it.
4. Open **Fraimic** in the Home Assistant sidebar.

Use the integration's **Configure** button to set delivery mode, mount rotation,
image defaults, power mode, cache, and optional source API keys. These settings
are separate for each frame.

## The Fraimic dashboard

### Browse and display artwork

Select a frame at the top, then choose a source in the left sidebar. Reframed
includes collections, colours, tags, and artists; Wallhaven includes SFW feeds,
categories, colours, and top lists. Filters help find artwork that suits the
selected frame's shape.

Use **Upload** for your own images, or open **Manage library** from the app menu.
JPEG, PNG, WebP, HEIC/HEIF, AVIF, and other Pillow-supported image formats work.
Heart an image to keep it in **Favorites**.

Pictures you made by voice with the Fraimic app can be copied into the library
with the `fraimic.import_creations` action. It signs in with the Fraimic account
saved in a frame's options and adds each voice creation to the **Creations** folder,
keeping its transcript, style and creation date (shown in **Picture details**).
The originals are stored locally, so they keep working after the Fraimic links
expire or the frame stops using the Fraimic cloud. Run the import while the
account is still reachable, before moving a frame off the Fraimic cloud. Running
it again adds only creations that aren't in the library, so one you deleted from
the library comes back. Nothing is shown on a frame or changed in your Fraimic
account.

### AI art

**Create** in the top bar opens a box to describe a picture. Type, or tap the mic
to dictate with your phone or computer. The picture is shaped for the selected
frame, saved in the **Creations** folder, and can be shown right away. The menu
next to the Create button switches image service and model; that choice is kept in
this browser, and the default in settings stays as it is.

Set it up once for every frame under **⋮ > AI art**, or with the gear in Create:

- **Image services.** Set up any of them, then choose the default:
  - **OpenRouter:** paste an [API key](https://openrouter.ai/keys) and pick a
    model. Prices are shown per picture, from under $0.01. Each picture keeps
    its real cost, and the dialog shows this month's total.
  - **Local server:** enter its address. Fraimic detects the OpenAI images API
    (LocalAI, stable-diffusion.cpp) or the Stable Diffusion WebUI API
    (AUTOMATIC1111, Forge, SD.Next, Draw Things) and lists its models.
  - **Home Assistant AI Task:** any entity that can generate images, such as
    OpenAI. These make square pictures and don't report cost.
- **Styles.** Styles are prompt templates around your words, with `{prompt}`
  marking where they go. Edit the built-in ones (E-ink poster is the default),
  reset them, or add your own. In **Create**, choose **Edit** to send a prompt
  exactly as written.
- **Rewrite.** An optional AI Task text entity turns short or non-English requests
  into a detailed English prompt.
- **Speech.** The mic in Create uses the speech to text of your preferred Assist
  pipeline, or another one you pick. Browsers allow the microphone only over HTTPS
  and in the Home Assistant app. Frames using local backend delivery can also make
  art from their voice button: Home Assistant transcribes it, then the default
  service, style and Creations folder are used. Or choose **Use Fraimic's AI** to
  send just the recording to Fraimic's own voice art; the frame still never polls
  Fraimic, so it is never offered firmware.

The `fraimic.create_art` action does the same from automations, for example a new
picture every morning.

Open **Picture details** to adjust the crop, fit, tone, and dithering. Choose
**Show now**, **Play next**, **Add to queue**, or **Add to playlist**. In cloud
mode, “Show now” submits the image for a scheduled wake; it cannot wake a sleeping
frame immediately. Hybrid uses the same scheduled delivery when the frame is
asleep.

The original artwork and crop controls appear immediately. Enable **Preview inside
the crop (beta)** below Dithering to process only the selected area using the actual
panel pixels and approximate Spectra 6 colours. Artwork outside the crop stays
unchanged, and you can keep dragging and resizing the crop with preview enabled.
Previews warm in the background when the panel opens, starting with the selected
mode. Changing crop, fit or tone replaces the pending work; your selected mode
takes priority. With artwork caching disabled, only the selected mode is warmed
for online artwork. Rendering status appears beside the controls and on the crop.
Use **Fit artwork** for composition, **1:1 pixels** to inspect the dither pattern,
or **Physical size** to compare at the panel's density (Standard: 150 PPI;
Large: 94 PPI, per [Fraimic's specifications](https://fraimic.com/)). Calibrate the
5 cm line with a ruler for physical size, and recalibrate after changing screens
or browser zoom. Room lighting and monitor colours affect the match; frame
overlays are not included. Fraimic official uses its fixed tone recipe.

**Preview is beta:** the on-screen dithering currently looks noticeably worse
than the result on the physical frame. Use it as an approximate comparison;
visual fidelity improvements are tracked in [issue #68](https://github.com/kristofferR/ha-fraimic-eink/issues/68).

![Beta tone and dithering preview inside the crop, with the original artwork visible around it](docs/screenshots/picture-details.png)

### Playlists and the queue

Open **Playlists**, create a playlist, and add artwork from the gallery.
**Add to queue** appends its pictures to the selected frame; **Play next** inserts
its pictures next. **Play now · replace queue** explicitly starts a new session.

Each frame has one queue. Reorder or remove pictures there without editing any
saved playlist. Queue entries are snapshots, so editing or deleting the original
playlist leaves playback alone. The same picture or playlist can be added more
than once. Shuffle, the change interval, and what happens when the queue ends
belong to the frame’s player.

**Then** in the queue sheet chooses what happens when the queue ends: **Stop**
leaves the last picture on the frame, **Repeat queue** plays it again, and
**Auto mode** keeps showing new art. **Clear** removes the pictures you queued
and turns repeat off. The queue, playback settings, and paused state survive
Home Assistant restarts. Existing assigned playlists migrate once into a queue,
retaining their interval and repeat behavior.

On firmware 0.2.31 or newer with Local delivery, **Changes at** replaces the
change interval with the frame's own wake schedule: up to four times a day, or
an interval, on chosen weekdays. The frame sleeps between wakes and each picture
changes at one of them, auto mode included. Home Assistant converts the times to
the frame's clock, delivers at each wake, then puts the frame back to sleep
unless it is charging. **Turn off wakes** returns to the change interval. Each
wake needs the frame's time sync and `8.8.8.8` check (see
[Isolated networks](#isolated-networks-and-iot-vlans)); a repair appears after
two missed wakes.

### Auto mode

Auto mode keeps three upcoming picks below an **Auto** divider in the queue.
They are fetched and prepared ahead of time, so you can preview them and the
frame changes without waiting for a download. Anything you queue plays first.
Remove an auto pick to get a different one, or drag it above the divider to
keep it. **New picks** replaces all three.

Open **Settings** in the Auto divider, or **Frame menu → Auto mode settings**:

- **Sources:** Surprise me (any available source), any online source, your library,
  Favorites, an album or art pack, or a saved playlist. To use a gallery folder
  or search, such as a Reframed collection or a Wallhaven search, open it and
  choose **Add to auto mode**. Weights of 1×, 2×, or 3× set how often each
  source is picked.
- **When to change:** follow the queue interval, use an interval of its own, or
  change at set times on chosen weekdays. With cloud delivery, the frame wakes
  on the queue interval, so auto mode always follows it. With scheduled wakes
  (**Changes at**), auto mode changes at those wakes.
- **Active hours:** only change the picture inside a daily window.
- **Avoid repeats:** skip pictures shown in the last 7, 30, or 90 days, or wait
  until every picture in a source has been shown. Small sources fall back to
  the least recently shown picture rather than stalling.
- **Orientation, caption, tone, fit, and overlays** for auto mode's pictures.
  Playlist sources keep each slide's own look.

Automations can change all of this with the `fraimic.set_auto_mode` action, for
example to switch sources by season. The **End of queue** select entity
switches between Stop, Repeat queue, and Auto mode.

![A saved playlist in the Fraimic dashboard](docs/screenshots/playlist.png)

### Overlays

Open the player bar's **Frame menu → Overlays** to place information on top of
artwork. Available types include clock, date, weather, agenda, to-do, sensor
value, entity list, chart, gauge, text, and caption.

Drag and resize overlays on the canvas, choose a background plate and text size,
and set visibility by time, weekday, or entity state. Overlays belong to the
frame; individual playlist slides can override inheritance.

Saved overlay edits appear on the next picture change. Choose **Apply now** to
apply them to the current artwork; automatic temporary-overlay refreshes keep
using the permanent settings already applied to that picture.

### Temporary overlays and morning briefings

These actions are available from release 2.3.0.

[Temporary overlays](docs/temporary-overlays.md) add information to the current
artwork for a fixed window, preserving its crop, rotation, and processed pixels.
Entity-backed content is reread during the window, so checking off a routine
step can update its progress and next step. Identical pixels skip the redraw;
updates do not extend the window or advance the playback queue. The window
holds playback, then restores the artwork with its permanent overlays. A manual
picture change becomes the new underlying artwork.

The `briefing` overlay draws a bottom strip with a greeting, date, optional
weather, and ordered content blocks. It uses the frame's ink colours, icons,
routine progress rings, and optional progress bars. The first four blocks appear
in columns, with up to two more in a compact footer; missing content is omitted.

```yaml
action: fraimic.show_temporary_overlay
data:
  config_entry_id: YOUR_FRAME_ENTRY_ID
  duration: 5400
  refresh_interval: 60
  overlays:
    - id: morning
      type: briefing
      options:
        entity: sensor.morning_briefing
        attribute: brief
```

This example starts a 90-minute window and checks for changes every 60 seconds.
Use your own entity providing the [briefing data format](docs/temporary-overlays.md#morning-briefing-strip-layout-a).
Add `preview_only: true` to render to **Screen preview** without starting a
window or uploading to the frame. Show a picture through this integration first
so it has a clean source; it cannot reconstruct artwork selected outside HA.

Any Home Assistant sensor or template can provide the
[shared-brief format](docs/temporary-overlays.md#ordered-shared-briefs). Use its
entity ID and the attribute containing the payload in the example above.
Prepare content selection and ordering in the source integration or template;
Home Assistant can add weather while preserving the source order and freshness.
Fraimic renders the supplied content without credentials for the services behind
the sensor.

Call `fraimic.update_temporary_overlay` to refresh an active window or replace
literal content without extending it; `fraimic.clear_temporary_overlay` ends it
early. Do not repeat the show action for every checkbox, since that starts a new
window. The retained artwork and expiry survive HA restarts.

Every changed composite requires a full e-ink redraw. Prompt updates need a
reachable frame; the integration does not turn on keep-awake. Cloud/Hybrid can
upload the brief's personal content to Fraimic's servers and wait for a scheduled
wake. Expired data is not submitted as fresh, but removing already displayed
content still requires a successful delivery. See [temporary-overlay delivery](docs/temporary-overlays.md#delivery-and-power)
for refresh, battery, and expiry behavior.

### Dashboard screens

For a full information display, `fraimic.render_screen` renders widgets directly
from Home Assistant data. Layouts include a full panel, two halves, and four
quadrants. No browser or screenshot add-on is needed for widget screens.

Picture screens can instead use an image URL, camera/image entity, or online
artwork provider. A URL must return an image; use a separate screenshot service
if you want to display a Lovelace webpage.

See [dashboard screens](docs/dashboard-screens.md) for the widget reference,
stored-screen wizard, and YAML examples. `preview_only: true` renders to the
**Screen preview** entity without uploading to the physical frame.

## Delivery and battery life

| Mode | How artwork reaches the frame | Requirements |
|------|-------------------------------|--------------|
| **Local** (default) | Home Assistant uploads directly; a sleeping frame can defer delivery until it wakes. | Network access from Home Assistant to the frame. No Fraimic account needed for delivery. |
| **Cloud** | Home Assistant updates a dedicated album in your Fraimic account; the frame downloads the image on a scheduled wake. | Fraimic account and internet access. |
| **Hybrid** | Checks the frame before each send: uploads locally when awake, otherwise uses cloud delivery for a scheduled wake. | Local network access, a Fraimic account, and internet access for cloud delivery. |
| **Backend** (experimental) | A local companion serves rendered panel images, recorded voice requests and HA-selected wake times to stock firmware. | A separately deployed companion and prepared frame-specific TLS/routing. See the [setup and validation runbook](docs/local-backend.md). |

### Battery, privacy, and dithering tradeoffs

**Local delivery with keep-awake enabled drains the battery quickly.** Keeping
the frame awake so it can accept uploads prevents its normal deep sleep. The
integration's polling and redraw budgets cannot offset that cost.

**Cloud delivery saves standby battery at the cost of photo privacy.** Your
images are uploaded to Fraimic's servers instead of staying entirely on your
network. This also applies whenever Hybrid falls back to cloud delivery; Hybrid
is not a local-only privacy option.

Fraimic's cloud processing also applies its own dithering and does not expose
custom dithering controls. This integration works around that restriction by
uploading an image already rendered into the six panel colours, preserving its
chosen dither pattern through the cloud conversion. It still depends on
Fraimic's processing pipeline, unlike a direct local upload of the panel data.

Firmware 0.2.31 adds scheduled wake-ups for local delivery: the frame sleeps,
then wakes at set times to receive new artwork without sending photos through
the cloud. Pick those times with **Changes at** in the queue sheet (see
[Playlists and the queue](#playlists-and-the-queue)).

### Configuring delivery

For Cloud or Hybrid delivery, choose **cloud** or **hybrid** in the frame's options, sign in with the
account you use at `app.fraimic.com`, and select the frame. The integration turns
keep-awake off after the first successful cloud submission; Hybrid local sends
leave keep-awake unchanged. Switching back to local delivery
re-enables it and deactivates the integration's album.

Hybrid uses a short local liveness check after rendering, rather than relying on
the last sensor update. While a cloud delivery is pending, further sends stay
on cloud until its scheduled download/render window ends, so a local upload
cannot overlap that redraw. Switching from Local to Hybrid moves an existing
queued image to the cloud schedule. Local
sends use the normal power policy; sleeping frames use the cloud schedule.
One-shot sends deferred by the local power policy are kept in the cloud schedule
so a scheduled occurrence is not lost; periodic sends wait for their next cycle. An
upload that has already started is never retried through the other transport,
since an upload timeout can mean the frame is already rendering.

**Cloud acceptance means queued, not confirmed on the physical display.** The
dashboard shows the submitted image with a **display unconfirmed** label and
keeps confirmation separate from playback order. New cloud-submitted previews
are retained across Home Assistant restarts. Allow the scheduled wake interval
for delivery. The player thumbnail stays visible while sending or waiting for
cloud delivery.

![Player showing submitted artwork with a display-unconfirmed delivery status](docs/screenshots/player-delivery.png)

Each wake and redraw uses battery, so longer playlist intervals help. See the
[verified cloud scheduling behaviour](docs/fraimic-cloud-api/albums-scheduling.md).

### Battery-saving modes

Local delivery has three power profiles:

| Profile | Background polling | Background redraw budget while unplugged |
|---------|--------------------|-----------------------------------------|
| **Minimum** (new frames) | No startup or periodic polling; queued-send probes depend on a known scheduled wake. | 1 per day |
| **Balanced** | No faster than hourly. | 8 per day |
| **Responsive** | Uses the configured polling interval. | 48 per day |

**The queue’s chosen interval takes precedence over these background redraw
budgets and cooldowns**, including Hybrid local delivery. You do not need to
change power mode to play a queue every six hours, or at another custom interval.
Low battery can still delay playback; the player explains the delay and when it
will try again.

Existing entries without a power profile migrate to Responsive. Automatic sends
are deferred below 25% battery; charging bypasses cooldowns and budgets. Manual
sends remain available. These profiles also apply when Hybrid sends locally.
Cloud delivery uses its album schedule instead of these
local polling and send-queue controls.

#### Liveliness check

The **Liveliness check** option controls how Home Assistant notices that a
sleeping frame has woken up. It applies to local delivery. New and existing
frames use **icmp** unless you change it; choose **http** for the original
behaviour of no background checking.

| Check | What it does | Requirements and caveats |
|-------|--------------|--------------------------|
| **icmp** (default) | Every *Liveliness check interval while offline* (default 60 s, minimum 30 s), and every *while online* interval (default 300 s) once the frame is up, sends one ICMP echo request (ping). | **Requires elevated privileges:** raw sockets (root or `CAP_NET_RAW`) or a system that allows unprivileged ICMP sockets for the Home Assistant user (`net.ipv4.ping_group_range`). Home Assistant OS runs as root, so it works there; many containers and some hosts do not allow it. If ICMP cannot run, the integration logs one warning, skips the background checks, and uses the http check only for on-demand probes (opening the dashboard). Uses the `icmplib` package. |
| **tcp** | Every *Liveliness check interval* (offline 60 s, online 300 s by default), opens and immediately closes a TCP connection to the frame's web port (80). | Needs no privileges. **The frame may count the accepted connection as activity, which might prevent its automatic sleep** and cost battery. |
| **http** | A small request to the frame's API, as before. No background checking: it runs when the dashboard is opened, or on a poll or queued send. | The frame records HTTP requests as activity, which can postpone its idle sleep. |

For tcp and icmp, a frame that answers after being offline gets one full refresh,
so anything in the send queue is delivered. A frame already known to be online
is not polled again, and the frame is only marked offline after two missed
checks in a row. The tcp and icmp checks run in the background in every power
mode, including Minimum, which otherwise makes no periodic requests. The
firmware's reaction to a bare TCP connection or ping has not been measured on
hardware: if battery life matters, watch it after switching.

Use **Refresh frame data** for fresh sensors and **Try queued send** after waking
the frame. Opening the dashboard also probes at most every five minutes. Local
queued sends are latest-wins: a newer pending image replaces the previous one.
Identical rendered content is skipped to avoid unnecessary redraws.

**Sleep after upload** is an experimental option. It waits for rendering to
finish before sleeping an unplugged frame, provided no upload or queue work
remains and firmware keep-awake is off.

## Image settings

Each frame has defaults for fit, dithering, saturation, contrast, sharpen, and
tone. Explicit action parameters override those defaults. Previews follow the
frame's mounted orientation.

Leave dithering on **Automatic** to select Floyd–Steinberg for photographs or
Bayer for flat graphics. Other choices are Atkinson, no dithering, and
**Fraimic official**, which reproduces Fraimic's published converter and ignores
the normal saturation, contrast, sharpen, and tone sliders.

The frame has six ink colours, so a monitor preview cannot reproduce its physical
appearance exactly. See [image conversion](docs/image-conversion.md) for the
palette, processing pipeline, and native buffer formats.

Downloaded artwork and conversions are cached under `<config>/fraimic_cache/`.
The default is 30 days with a 2 GB limit. **Forever** disables expiry and size
eviction; **off** disables the persistent cache. The integration prepares the
next three fixed playlist pictures by default (configurable from 0 to 12).
Dynamic dashboards and camera snapshots render at display time.

## Automations and entities

Open **Developer Tools → Actions** to use the frame picker and available fields.
For actions targeting one frame, add `config_entry_id` if more than one is
configured.

```yaml
action: fraimic.upload_image
data:
  url: https://example.com/art.jpg
  fit: cover
  mode: auto
```

Provide exactly one source: `url`, `path` (inside an allowlisted directory),
`image_entity_id` (camera or image), or `library_image_id`. Image adjustments are
optional. Local uploads use `/api/image` on firmware 0.2.28 and newer, with
multipart `/upload` for older or unknown firmware. A successful upload triggers
the redraw itself; no extra refresh action is needed. Add `preview_only: true` to
check the dithered result on **Screen preview** without touching the frame.

For fresh museum artwork:

```yaml
action: fraimic.show_online_image
data:
  provider: shuffle
  caption: true
```

Saved Fraimic scenes can send mapped images to several frames:

```yaml
action: fraimic.send_scene
data:
  name: Morning wall
```

| Action | Purpose |
|--------|---------|
| `fraimic.upload_image` | Display a file, URL, library image, or camera/image snapshot. |
| `fraimic.show_online_image` | Fetch and display artwork from an online provider. |
| `fraimic.render_screen` | Render a widget or picture screen; supports preview-only rendering. |
| `fraimic.show_temporary_overlay` | Show overlays on the retained artwork for a fixed window, or preview them. |
| `fraimic.update_temporary_overlay` | Refresh or replace active temporary content without extending the window. |
| `fraimic.clear_temporary_overlay` | End the temporary window and restore artwork with its permanent overlays. |
| `fraimic.send_scene` | Send a saved scene's images to their assigned frames. |
| `fraimic.schedule_send` | Schedule a one-shot or recurring image/scene send. |
| `fraimic.cancel_scheduled_send` / `fraimic.list_scheduled_sends` | Manage scheduled sends. |
| `fraimic.update_album` | Update a frame's cloud album settings. |
| `fraimic.import_creations` | Copy voice creations from the Fraimic account into the library. |
| `fraimic.create_art` | Make a picture from a description with the AI art service, save it to Creations, and show it. |

Each frame also exposes battery and device diagnostics, send status, artwork and
screen-preview image entities, buttons for frame controls, and a **media player**.
Playlist controls include a screen select, next/previous buttons, and a playlist
switch when stored screens are present. Many diagnostic entities are disabled
by default; enable them from the device page as needed.

The media player's **Browse media** supports Home Assistant media sources and
online artwork. `media_player.play_media` works in automations too. Playing a
camera takes a still snapshot; the optional camera refresh interval repeats it
(minimum 60 seconds). **Stop** ends that loop and leaves the last image displayed.
Use the image entities in ordinary Home Assistant dashboard cards if you want a
preview outside the Fraimic sidebar.

## Artwork sources

Keyless sources include The Met, Art Institute of Chicago, Cleveland Museum of
Art, SMK, Smithsonian, Wellcome, Reframed, Wallhaven,
Wikimedia picture of the day, Bing, NASA APOD, NASA Image Library, and Lorem Picsum.
`shuffle` selects any available source.

Optional Unsplash and Pexels keys enable additional photography sources. NASA
APOD and Smithsonian work with demo keys; personal keys raise their limits.
Configure keys and the default source for the **New artwork** button in the
frame's options. Source availability and usage rights vary; consult the original
artwork's attribution and licence.

[Daily source checks](docs/source-health-checks.md) monitor the live providers.
An upstream outage does not erase the image already displayed on the frame.

## Troubleshooting

- **Frame asleep or entities unavailable:** deep sleep turns off the network.
  Entities keep their last values while it sleeps and go unavailable only after
  three days without contact. **Last seen** shows when the frame last answered.
  Wake the frame and use
  **Refresh frame data**. In Minimum mode, use **Try queued send** to deliver a
  pending local image.
- **Cloud upload accepted but artwork unchanged:** wait for the scheduled wake.
  Queued cloud delivery is not proof of a physical redraw.
- **`fraimic.local` does not resolve:** use the frame's IP from your router's DHCP
  table, especially across VLANs or with container networking.
- **Wrong orientation or crop:** check model/resolution and mount rotation, then
  open Picture details to adjust the crop and fit.
- **Unexpected colours:** start with Automatic dithering. The six inks approximate
  colours such as cyan and magenta; they cannot match a backlit screen.
- **Uploads fail while sensors still work:** the firmware upload handler may be
  stuck. Restart the frame before trying again; avoid repeatedly retrying an
  upload timeout because the first upload may already have started rendering.
- **Old dashboard after updating:** reload the browser or Home Assistant frontend
  after restarting Home Assistant.
- **Frame keeps switching access points, uploads break off, or a "can't reach
  its internet time service" repair appears:** the frame is probably blocked
  from the internet. See [isolated networks](#isolated-networks-and-iot-vlans).

For hardware details, see the [local frame API](docs/frame-api/routes.md),
[device HTTP overview](docs/device-http-api.md), and
[cloud API and scheduling notes](docs/fraimic-cloud-api/albums-scheduling.md).

The [firmware research reference](docs/firmware/README.md) maps Large firmware
0.2.29: hardware, voice, cloud protocols, storage, OTA, and a roadmap for a local
backend integrated with HA. Findings distinguish observed behavior, static
analysis and proposed changes; custom firmware has not been boot-tested.

### Isolated networks and IoT VLANs

Stock firmware needs a little internet access even when Home Assistant delivers
everything over the LAN. Allow the frame:

- TCP to `8.8.8.8` port 53, about once a minute. A refused connection counts as
  reachable; a silently dropped one does not.
- DNS for its time servers, through the resolvers your DHCP server hands out
  (it falls back to `8.8.8.8` when they don't answer).
- UDP port 123 to `time.google.com`, `pool.ntp.org`, `time.cloudflare.com` and
  `time.nist.gov`.

When these are blocked, the frame fails over between access points (which can
cut an upload short), falls back to 24-hour timer wakes without synced time,
pauses its scheduled wakes for a day, and opens an unprotected setup network
named `Fraimic_<number>`. The local API has no authentication, so anyone who
joins that network can likely reach it, including factory reset (inferred from
the firmware, not tested).

The only stock route to time without internet NTP is local DNS: point those four
hostnames at an accurate NTP server on your LAN (untested on a frame). The frame
ignores DHCP option 42 and doesn't use HTTP `Date` headers as a clock. A
placeholder NTP reply with a zero timestamp sets its clock to 2036, so the server
must answer with real time.

Diagnostics downloads include the frame's `/wifi-stats` failover history and its
`8.8.8.8:53` probe result, with network identifiers redacted.

## Credits

Built against real Standard and Large frames. Thanks to
[dsackr/fraimic-controller](https://github.com/dsackr/fraimic-controller) for early
upload-endpoint findings, and the Spectra 6 community for palette research linked
in the [conversion reference](docs/image-conversion.md).

Unofficial, community-built, and not affiliated with Fraimic. MIT licensed.
