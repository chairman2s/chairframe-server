# ChairFrame-Server: design

The decisions for v1, settled on 2026-12-04. Terms in **bold** are defined in [`GLOSSARY.md`](../GLOSSARY.md).
Decisions that need their reasons kept are in [`adr/`](adr/).

## Goal

A small server running in Docker on the ZimaCube that streams pictures and videos to the EO1 **frame** over the
LAN, so nothing has to be uploaded to GitHub and the frame's 488 MB storage stops being the limit.
**The server rejects anything that isn't portrait.**

## Why

The GitHub gallery (`~/eo1-gallery`, private repo `chairman2s/eo1-gallery`) works. But the frame keeps a
packed git copy *and* the files, so it needs about twice the built size.
- The Christmas album built to **181 MB**, which took **359 MB** on the frame. The storage is 488 MB in
  total and was 80% full.
- The first build at `crf 19` came out at 297 MB and would not have fitted at all.
- With a server, the frame streams one item at a time and stores nothing it doesn't want to.

## Architecture

```
ZimaCube (Docker)                                       EO1 (eo1bian)
┌──────────────────────────────────────┐   HTTP LAN   ┌──────────────────────────┐
│ library (read-only volume)           │◄─────────────│ player-layers.py         │
│   /photos/<Album>/*.jpg|webp|mp4…    │  /api/frame/ │  polls state every ~10 s │
│ scanner  → checks portrait, probes   │   state      │ agent.py (next/prev)     │
│ worker   → JPEG 1080×1920 / H.264    │  /api/now/*  │ gallery-sync.py          │
│ cache    (/data volume, by content   │  /healthz    │  (offline copy)          │
│           hash)                      │  /api/frame/ │                          │
│ cycle + clock (shuffle, display time)│   playlist   │                          │
│ small web UI: albums, rejects, status│              │                          │
└──────────────────────────────────────┘              └──────────────────────────┘
```

**Language and libraries:**
- **Python 3.12** with FastAPI and uvicorn, Pillow plus `pillow-heif` for HEIC, and ffmpeg/ffprobe from the
  image's packages.
- This matches eo1bian's own `build.py`, so the transcode recipes can be copied almost line for line.
- One container, one process. Transcoding runs in a background worker, **one ffmpeg job at a time** at low
  priority (`nice`), on the CPU with x264. Intel Quick Sync (`/dev/dri` exists on the ZimaCube) is left for
  later: its output would have to be checked on the frame again.

## Library and albums

- **Library:** a dedicated, curated folder on the NAS, `/DATA/Media/media/EO1/`, mounted **read-only** at
  `/photos`. It is *not* the family archive in `/DATA/Media/media/Gallery` (year folders, mostly landscape,
  used by PhotoPrism).
- **Albums are folders:** `/photos/Christmas/…` is the album "Christmas". Loose files at the top level form
  the album **Unsorted**, which works like any other.
- **New albums start switched on.** Dropping a folder in is the whole workflow; switch it off in the web UI.
- **The server never writes to the library.** Files are added and removed through the NAS (SMB or the ZimaOS
  Files app). There are no uploads in the web UI.
- **Noticing changes:** a rescan every 5 minutes, plus a "Rescan now" button. No live file watching: it is
  unreliable on bind mounts written over SMB. A deleted **source file** leaves the cycle at the next scan; its
  cached **rendition** is cleaned up later.
- **First content:** Christmas and Own, from `~/eo1-gallery` and `~/Pictures/eo1`.

## Portrait check (the requirement)

**Changed 2026-12-16:** landscape files are no longer rejected. They are made ready for landscape frames and never
sent to the EO1; only square files are rejected for their shape. See [`play.md`](play.md). What follows is the
original v1 decision; how the orientation is found still holds.

Decide orientation **after** applying EXIF orientation to pictures and the rotation metadata to videos.
Phone videos often store landscape pixels with a 90° rotation flag:
- Pictures: `ImageOps.exif_transpose`.
- Videos: `ffprobe … -show_entries stream_side_data=rotation` (displaymatrix) or `stream_tags=rotate`.

| Display aspect (w/h) | Result |
|---|---|
| `h > w` | **accepted**, whatever the ratio. Never cropped |
| `w >= h` (landscape or square) | **rejected**: listed in the web UI and the log with its size, for example "landscape 4032×3024" |

Pictures that aren't 9:16 get their empty edges filled on the frame (blur, mat or black, as set on its control
page). Videos that aren't 9:16 get **black bars**, baked in by the server.

## Renditions

| Source file | Rendition |
|---|---|
| Still picture: jpg, png, heic, **webp** … | **Picture rendition:** JPEG, 1080×1920, upright, sRGB, quality ~92. Every picture is re-encoded, webp included, because only JPEG gets the frame's fast decode |
| Video: mp4, mov … | **Video rendition:** the frame-ready MP4 (see [`frame-contract.md`](frame-contract.md)) plus a **poster** |
| Animation: **GIF, animated webp** | **Video rendition**, like a video, so it plays as a loop rather than a still |
| One-frame video or animation | **Picture rendition** |

- **Video recipe:** as `build.py`: H.264 Main 4.1, `yuv420p`, ≤30 fps, no audio, `+faststart`, exactly
  1920×1080 with the portrait picture turned 90° clockwise (`transpose=1`), padded with black, keyframe every
  2 s, `-crf 24 -maxrate 10M -preset slow`, short clips repeated to at least 12 s. Check the rotation on the
  frame with one video before transcoding everything.
- **Made in the background:** a file is **ready** once its rendition exists, and only ready files play. A new
  album appears gradually as its files finish.
- **Cache:** `/data/cache/{img,vid}/<sha>.jpg|.mp4`, keyed by a hash of the source's path, size and mtime,
  plus a recipe version. Changing a transcode setting bumps the recipe version, which rebuilds every file.

## Rejected files

A **rejected file** never plays. It is listed in the web UI with its reason:
- **Not portrait:** landscape or square, with its size.
- **Too long:** a source video over **60 s** (checked with ffprobe before transcoding), or a video rendition
  over **35 MB** (the frame downloads each video into a 128 MB RAM disk, keeping two at once). The reason gives
  the duration or the size. Long videos are rejected, not trimmed.
- **Unreadable:** files that can't be decoded, unknown file types and zero-length files.

## Playback

- **The server owns the timing.** In server mode the frame ignores its own "each picture" setting (and "keep
  this picture"); `player-layers.py` uses it only for the local slideshow.
- **Cycle:** every ready file in the switched-on albums plays once, in shuffled order, before anything repeats.
  Each new cycle is reshuffled, and never starts with the item that just ended.
  - Files that become ready, or albums switched on, mid-cycle are put into the **rest of the current cycle**
    at random places. At 15 min per item a cycle can last days, so they don't wait for the next one.
  - Items from an album switched off leave the current cycle at once.
- **Display time:** **15 minutes** by default, the same for pictures and videos, set in the web UI. A video
  loops for the whole display time. This matches the frame's current setting (`interval: 900`).
- **Fields served:** `remaining_ms` from the display time, `transition` (3 s by default, set in the web UI)
  and `poll_ms` (~10 s).
- **Next / Previous** (`POST /api/now/next|prev`): next moves on in the cycle; previous goes back to what was
  actually on screen before (a history). Both restart the display time.
- **Titles:** from the filename, with `_` as a space, as `build.py` does. They show only if titles are on in
  the frame's control page.
- **State:** the cycle, its position, the history, when the current item started and the album switches are
  kept in memory and saved to `/data/state.json`, so the frame resumes where it left off after a restart.

## Offline copy (`/api/frame/playlist`)

See [ADR 0001](adr/0001-server-offline-copy-replaces-github-gallery.md).
- **Pictures only**, from switched-on albums, within a **150 MB** budget.
- The sample is **stable**: the same pictures from one minute to the next, so `gallery-sync.py` doesn't
  download again every run. It changes only when albums or files change.
- Filenames are content hashes, so basenames are unique and a changed file is downloaded again.

## Web UI (v1)

- **Albums:** list each album with counts (ready, waiting, rejected), and switch them on or off. This
  replaces the frame control page's album card, which only knows the frame's local copy.
- **Rejected files:** listed with the reason.
- **Status:** what's being transcoded, what's waiting, and what's on screen now.
- **Settings:** display time and transition. "Rescan now".
- **No login.** The frame sends no credentials, so the API has to be open on the LAN; a login on the web UI
  alone would protect nothing. The family calendar is the exception: it says when the house is empty
  ([`family.md`](family.md), Who may open it).
- **Not in v1:** blank schedules (the frame already caps brightness at night itself: `night=19:00-07:00`,
  `night_max=80`), "show this now", per-album display times, crop options.

## Deployment on the ZimaCube (ZimaOS)

See [`zimaos.md`](zimaos.md) for the compose file and what was checked on the device. In short:
- **Image:** a **public** GitHub repo; GitHub Actions builds and pushes `ghcr.io/chairman2s/chairframe-server`.
  The code holds no secrets, so the ZimaCube needs no registry credentials.
- **Install:** ZimaOS Custom Install with `image:`. (`docker compose` isn't available to the SSH user.)
- **Port:** fixed at **8090**: the frame's `eo1.txt` points at it and is only read at boot.
- **Volumes:** `/DATA/Media/media/EO1` → `/photos` (read-only), `/DATA/AppData/eo1bian-server` → `/data`.
- **Address:** a DHCP reservation in UniFi for the ZimaCube (`192.168.1.13`), and
  `server=http://192.168.1.13:8090/frame` on the frame. Use the IP, not `.local`: the frame may not do mDNS,
  and `zimacube.local` also resolves to an IPv6 link-local address.
- **Never exposed outside the LAN:** no nginx-proxy-manager proxy host and no tunnel for 8090. Remote access
  only through the WireGuard VPN. (Checked 2026-12-04: the only proxy host points at the WireGuard UI on
  another machine.)

## Switching the frame over

**eo1bian bug (v1.1.2):** with `source=auto`, once the frame falls back to a local copy (which happens at
every boot, because the player starts before Wi-Fi is up) it never returns to the server. Until the fix in
[`upstream/`](upstream/) is in eo1bian, the frame runs with **`source=server`**: no local fallback; during an
outage it keeps the current picture and carries on when the server answers again. The offline copy
(ADR 0001) only becomes useful once the fix is released and the frame is set back to `source=auto`.

1. Run the server, add `server=` to the frame, set `source=server` and reboot it.
2. Watch it play for a few days.
3. Then clear the repo on the frame's control page, delete the deploy key, and remove `eo1-github/` from the
   frame. `gallery-sync.py` then fetches the server's offline copy instead. Archive `chairman2s/eo1-gallery`
   rather than delete it.

Steps are in [`frame-setup.md`](frame-setup.md).

## Testing without the frame

- **Contract check:** `curl /api/frame/state?scr=1080x1920` and check the fields against `frame-contract.md`.
- **Videos:** `ffprobe` each output for 1920×1080, H.264 Main, ≤30 fps and no audio. Look at a frame:
  `ffmpeg -i out.mp4 -vf transpose=2 -frames:v 1 check.png` should come out upright.
- **Pictures:** check 1080×1920 and upright.
- **Unit tests:** cover the portrait check (EXIF-rotated and rotation-flagged samples), the too-long rule, and
  the cycle (late arrivals, albums switched off, previous from history).
- **Example files:** `~/Pictures/eo1/Christmas/` has 1080×1920 webp and mp4 files from the original Electric
  Objects. The newer videos in `~/eo1-gallery/videos/Christmas/` are mixed sizes: `1080_1920_60fps`,
  `uhd_2160_4096` (not 9:16) and `uhd_2160_3840`. Those exercise 60 fps, 4K and non-9:16 portrait.
- **Real frame:** set `server=` on the frame (see `frame-setup.md`) and watch its player log:
  `ssh eo1@192.168.1.41 'journalctl -u eo1-player -f'`. It logs "image <id> <url>" or "video …" for each
  item, and "server not reachable: …" on errors.

## Later

- **PhotoPrism albums** as a second source, so albums can be curated from the phone.
- **Intel Quick Sync** transcoding.
- **Web pages as pictures:** a headless Chromium on the ZimaCube screenshots a page (a Home Assistant
  dashboard, weather, a calendar) at 1080×1920 every N minutes and serves it as a picture item, so it plays on
  the native player. Still to decide: the glossary term for a source that isn't a file in an album, whether
  it joins the cycle or shows at fixed times, and the ~300 MB Chromium adds to the image. The frame's own
  `player=browser` mode is not an option: it replaces the native player for the whole frame, renders in
  software, and is meant for troubleshooting only.
- **Omarchy desktop app** (Qt Quick, follows the theme): now playing, next/prev, albums, rescan.
- **TV client** (LG webOS, sideloaded, no root): see `docs/research/webos-screensaver.md`.

## Next (decided 2026-12-06)

Built in this order; each is useful on its own.

### 1. Frame control page patch (done 2026-12-06)

- Our own `control.html` ships as `patches/50-local.tar.gz` on the frame's boot partition. Every
  `patches/*.tar.gz` is unpacked over the RAM overlay at boot in name order, after eo1bian's `10-eo1`, so it
  survives reboots and eo1bian updates (which replace only `10-eo1`). `agent.py` and the Wi-Fi setup page are
  not touched.
- **Kept:** now showing with previous/screen/next, brightness, the sleep schedule, software updates, connect a
  computer.
- **Removed:** GitHub gallery, Immich, albums, each-picture time, order, around-pictures, uploads, hidden,
  install from stick, the live remote (ntfy) and Tailscale remote access. Home Assistant is the remote.
- The page source and a build/install script live in this repo.

### 2. Notifications (built 2026-12-08; see [notifications.md](notifications.md))

- How it was built: a notification starts when the frame next asks what to show. A frame with its screen off
  does not poll, so "waits for the screen" needs no access to the frame. Next or previous on the frame
  dismisses the one showing.
- Over a video the art stands still while a notification shows: the card is a picture (the video's first
  frame with the band). Kept that way (2026-12-09). A band over the moving video would need the server to
  re-encode the video with the band (about 5 s on the ZimaCube), or eo1-layers to blend it into every frame on
  the frame's CPU (the load eo1bian removed). The frame's two display layers have only a whole-layer alpha,
  and resizing one flashes the panel, so they cannot hold a band over a video.
- Urgent wake-up (2026-12-08): the agent could switch the screen only "by hand", and off by hand keeps it dark
  past the next scheduled morning. So our patch adds a `wake` command to `agent.py`
  (`docs/upstream/0002-agent-wake.patch`, shipped like the player fix): on for N seconds, then dark again only
  if it should be (off by hand, or in a sleep window). This changes the earlier "agent.py is not touched".


- Home Assistant posts a **notification** to the server; the server draws it as a banner over the current art
  (a dark bar on the bottom third: title, message, optional icon) and shows it as a temporary item.
- Then the art comes back with the display time it had left; the cycle does not move.
- 60 s by default, settable per notification; HA can clear it early.
- Up to 5 wait in a queue.
- While the screen sleeps, a notification waits, unless it is urgent: an urgent one wakes the screen
  through the frame's agent and puts it back to sleep after.
- Posting needs a shared key (an environment variable), so only HA can post.
- Pictures in notifications (a doorbell snapshot): built 2026-12-09, `picture` on the notification and
  `chairframe.show_picture` in Home Assistant.
- It reaches the frame within one poll (10 s).

### 3. Home Assistant integration (built 2026-12-08; see [home-assistant.md](home-assistant.md))

- Lives in this repository (`custom_components/chairframe/`, installed through HACS as a custom repository).
- The screen is a light entity (on/off and brightness). It switches "by hand", like the frame's button.
- Besides the plan: a camera with the screenshot, room light and temperature sensors, and automatic
  brightness.


- A custom integration (HACS).
- Entities:
  - Screen switch, brightness and screenshot camera, from the frame's agent.
  - Now playing sensor, next/prev buttons, album switches and display time, from the server.
  - `notify` for notifications.

## Living photos (2026-12-11)

- A chosen picture becomes a 14 s seamless video: a depth model (Depth Anything V2 Small, ONNX, on the CPU) and a
  virtual camera on a small ellipse (`living.py`). Chosen per photo in the web UI: drawings and text look wavy.
- Made from the original file, so photos larger than about 1300×2300 stay sharp; the output is always 1080×1920.
  It fills the screen (cropped), unlike a still.
- The choice is kept by library path (`living.json`), so it outlives a changed file. The still stays: the offline
  copy uses it, and the frame shows it until the video is ready or if it fails.
- The model (99 MB) is in the Docker image, pinned by checksum. Without `DEPTH_MODEL` the feature is off.

## Special days (2026-12-13)

- A special day (`occasions.py`) has a date rule and shows a scene, an album, or both. Norwegian holidays and
  special days are built in, the movable ones (Easter, Pentecost, Advent, Mother's and Father's Day) worked out
  each year; people add their own fixed dates (birthdays, with a year of birth for the age). Saved in
  `occasions.json`: one's own days, and only what was changed of the built-in ones.
- On the day, from local midnight to midnight (the container's `TZ`), the cycle holds only that day's scenes and
  album pictures; with nothing ready yet it stays the ordinary cycle. On other days the day's album is out of the
  cycle and the offline copy. Decided with the user: the day takes over the frame; not mixed in.
- Scenes (`scenes/`, one module each: Advent candles, birthday cake, 17. mai flags, Christmas tree, New Year
  fireworks) are drawn with numpy and Pillow as 12 s seamless loops and made into video renditions by
  `render.render_frames`, 6 days ahead, one at a time, in a background thread (2–5 minutes each). Adding a
  scene is adding a module. The fonts (Noto Serif Display, OFL) are in the package.
- "Show now" previews a day for 15 minutes, so a scene can be seen without waiting for its date.
