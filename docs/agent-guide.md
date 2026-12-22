# Building for ChairFrame: a guide for agents

For a coding agent that is going to write a program that works with ChairFrame-Server, or add something to the server
itself. It stands on its own: you can read it without the repository. Where it and the code disagree, the code
(`https://github.com/chairman2s/chairframe-server`, branch `main`) is right.

## What it is

ChairFrame-Server plays pictures and videos on the photo frames in one house, over the LAN. It is a Python program
(FastAPI) in a Docker container on a NAS.

```
 your exporter ──files or HTTP──▶ albums ──scan──▶ renditions ──▶ a show per device ──polled by──▶ the frames
 your program ───HTTP───▶ notifications, pictures, web pages, settings ──────────┘
```

- **The server decides** what is on screen and for how long. Frames only poll (every 10 s) and show what they are told.
  Nothing is pushed to them, so a change can take up to 10 s to show.
- **There is no plugin loader.** Nothing is loaded at run time from a folder or a package. A "plugin" is one of:
  a separate program that uses the files or the HTTP API (prefer this), or a change to this repository.
- **One library, many devices.** Each device has its own albums, timing and features.

### Words

| Word | Meaning |
|---|---|
| Library | The one folder the server reads. It never writes to it |
| Album | A folder directly under the library. Loose files form the album `Unsorted` |
| Source file | Your original file in an album |
| Rendition | What the server makes of it for the frames: a JPEG, or an MP4 with a poster |
| Device | A frame as the server knows it: id, name, type, shape |
| Show | What one device plays: its own shuffled cycle, album switches and settings |
| Special day | A date that takes over the frames. The code calls it an *occasion* |
| Scene | An animation the server draws itself for a special day |

`GLOSSARY.md` has the full list. Use these words in names and texts.

### Device types

| Type | Shape | Reached through | Can show |
|---|---|---|---|
| `eo1` | portrait, 1080×1920 | its own player, which polls the server | art, notifications, pictures, weather and sky pictures |
| `lcd` | any | the ChairFrame Android app, or a browser at `/play?device=<id>` | art, notifications, pictures, clock, weather in the corner; with the app also web pages and night hours |
| `eink` | any | a Bloomin8 frame: it sleeps, and asks `/eink_pull` when it wakes (`docs/bloomin8.md`) | still pictures only; changes are seen at its next wake, often hours later |

Two devices always exist: `eo1` and `landscape` (the first landscape frame). Never hard-code what a device can do:
`GET /api/ui/devices` says it in `features` and `cannot`.

## Pick your way in

| You want to | Do this |
|---|---|
| Add pictures or videos to what plays | [Send them over HTTP](#send-them-over-http), or [write files into an album](#1-files-add-pictures-and-videos) |
| Show a message or a picture on a frame for a while | [`POST /api/notify`](#2-notifications-and-pictures) |
| Show live or custom content on an **Android frame** | [Host a web page and show it](#3-a-web-page-on-an-android-frame) |
| Read what is showing, switch albums, change settings | [The control API](#4-read-and-control) |
| Build a new kind of frame or player | [The frame protocol](#5-be-a-frame) |
| Add an animation for a special day | [A scene module](#6-a-scene-inside-the-server) |
| Anything in Home Assistant | The `chairframe` integration's actions, see `docs/home-assistant.md` |

Each device type either shows notifications or says why it cannot, in `cannot.notifications`. E-ink frames cannot.

## Ground rules

1. **Address.** Let people set the base address. The default port is 8090. In this house it is
   `http://192.168.1.13:8090`. `GET /healthz` answers `{"ok":true}`.
2. **LAN only.** There is no login on `/api/ui/*`, `/api/now/*` and `/media/*`. Never expose the port, through a tunnel or
   a proxy, and never put its content on a public page.
3. **The key.** `/api/albums`, `/api/notify`, `/api/weather`, `/api/sky` and `/api/devices/{id}/page` need
   `Authorization: Bearer <NOTIFY_KEY>`. Read the key from the environment or a secret store. Never log it, commit it or put it
   in a URL. Ask the person for it: the server does not hand it out.
4. **Do not poll as a frame by accident.** `GET /api/frame/state`, `/screen` and `/playlist` are for frames, and the request
   itself changes things: an unknown `device` is **added as a new frame**, and a call to `state` without
   `client=page` starts waiting notifications nobody sees, and without a `device` passes for the EO1. To look, use `GET /api/ui/status`.
5. **Poll gently.** `status` every 5 to 10 s is what the web UI and Home Assistant do.
6. **No CORS.** A web page from another address cannot call the API from the browser. Call it from your own server side.
7. **Times** are Unix seconds (floats) on the server's clock. Compare with `server_time`, not with your own clock.
8. **No API version.** Ignore fields you do not know, and treat missing ones as absent.
9. **Old names.** The project was called `eo1bian-server`. The Android id `com.github.chairman2s.eo1frame` still has
   the old name, for now. The Python package and the Home Assistant domain are `chairframe`. eo1bian itself is the
   EO1's own software, and keeps its name.

## 1. Files: add pictures and videos

### Send them over HTTP

For a program that cannot reach the library's folder, such as a photo manager on another machine. With the key:

1. `GET /api/albums` to choose an album, or `POST /api/albums` with `{"name": "Trips"}` to make one (no error if it is there).
2. `GET /api/albums/{album}/photos` for what was sent before, each with `name` and `sha256`. Skip what has not changed.
3. `PUT /api/albums/{album}/photos/{name}` with the file itself as the body. The same name again replaces it. The answer says
   which `frames` can play it; 422 says why none ever can (square, too long, unreadable). Add `?shape=9x16` when the file
   is cut for frames of that shape only, and `&title=…` for what the frames call it (`docs/uploads.md`).
4. `DELETE /api/albums/{album}/photos/{name}` for what is gone. Only what was sent can be deleted, never the library's files.

URL-encode `{album}` and `{name}`. Every field and error is in `docs/uploads.md`. What plays where is below; the rules about the
folder do not apply.

### Write into the library folder

Needs no API, but access to the disk. Write into `<library>/<Album name>/`. In this house the library is
`/DATA/Media/media/EO1` on the NAS, `/photos` inside the container (read-only).

**What plays where:** a file plays only on frames of its own shape, after its rotation data is applied. Portrait files play on
portrait frames, landscape files on landscape frames. **Exactly square files are rejected.**

| | |
|---|---|
| Pictures | `.jpg .jpeg .png .webp .bmp .tif .tiff .heic .heif` |
| Animations | `.gif`, animated `.webp` and `.png` (become videos) |
| Videos | `.mp4 .m4v .mov .webm .mkv .avi`, at most 60 s, and at most 35 MB once converted. No sound is played |
| Best picture size | portrait 1080×1920, landscape 1920×1200 or 1920×1080. Larger is scaled down, never cropped |
| Title | the file name without its ending, `_` shown as a space |

You do not need to convert anything: the server makes the renditions. Other shapes than 9:16 work, and the frame fills the
edges.

**Rules for an exporter**

- **Write atomically.** Write to a name that starts with `.` in the same folder, then rename. Names that start with
  `.` are ignored; a half-written file under its real name may show up as rejected.
- **Use UTF-8 names.** Other names are skipped. Symbolic links are not followed.
- **Subfolders belong to the album above them.** `Trips/2026/a.jpg` is in the album `Trips`.
- **Keep names stable.** A file is known by its path, size and modification time. Change one of them and it
  is a new file: it is converted again and gets a new id. So skip files that have not changed.
- **Only delete what you made.** People put files there too. Keep a list of your own files, or use an album of
  your own.
- A new album is **on** for every device at once.
- If the whole library looks empty, the server keeps what it knew (it takes it for an unmounted share). So deleting the
  very last files has no effect.

The library is scanned every 5 minutes. To have it now: `POST /api/ui/rescan`, which answers `{"started": true}`, or `false`
when a scan is already running. The conversion follows in the background, pictures before videos.

To check the result, read `GET /api/ui/status`: your album in `albums` has `ready`, `waiting` and `rejected` counts, and
`rejected` lists each file with a `reason` (`square`, `too long`, `unreadable`) and a `detail`. `ready` counts what the device you
asked about can play, so ask about a portrait and a landscape device.

```python
# example: export (Python 3.12, standard library only)
import json, os, shutil, urllib.request
from pathlib import Path


def export(src: Path, library: Path, album: str) -> Path:
    """Copies src into the album, unless the same file is there already."""
    folder = library / album
    folder.mkdir(parents=True, exist_ok=True)
    dst, st = folder / src.name, src.stat()
    if dst.exists() and (dst.stat().st_size, int(dst.stat().st_mtime)) == (st.st_size, int(st.st_mtime)):
        return dst
    tmp = folder / f".{src.name}.part"
    shutil.copy2(src, tmp)  # keeps the modification time
    os.replace(tmp, dst)
    return dst


def rescan(server: str) -> bool:
    request = urllib.request.Request(f"{server}/api/ui/rescan", data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=10) as r:
        return json.load(r)["started"]
```

## 2. Notifications and pictures

`POST /api/notify?device=<id>`, with the key. Without `device` it is for the EO1. It covers the art for a while; then the art comes back with the time it had left.

```json
{"title": "Washing machine", "message": "Done.", "seconds": 120, "urgent": false, "tag": "washer"}
```

| Field | Default | |
|---|---|---|
| `message` | | Up to 1000 characters. Needed unless there is a `picture` |
| `title` | empty | Up to 200 characters |
| `seconds` | 60 | 5 to 3600 |
| `urgent` | false | Goes ahead in the queue, and wakes a dark screen, on the EO1 only and if the server is set up for it |
| `tag` | made up | Up to 100 characters. The same tag again replaces the earlier one in place. **Always set one** for things that change |
| `picture` | none | JPEG or PNG, base64, up to 10 MB: shown instead of the art. Best in the frame's shape: 1080×1920 or 1920×1200 |

Answers `{"tag": "washer", "place": 1}`: 0 replaced the one showing, 1 is next in line. `"place": null` means notifications are
switched off for that frame in the web UI; that is not an error. 404: no such device. 409: its type cannot show them.

- `DELETE /api/notify/{tag}` clears one, `DELETE /api/notify` **clears everybody's**. On every frame, or on one with
  `?device=<id>`. Answers `{"cleared": 1}`.
- One shows at a time, and 5 can wait. A sixth gets 429: drop it, or try later.
- A notification waits while the screen sleeps, or while a web page or the dashboard covers the pictures. A server restart forgets them all.

To draw something of your own (a chart, a score), make a picture and send it as `picture`. The server also draws
two itself, from numbers: `POST /api/weather` and `POST /api/sky`, also with `device`, always drawn in portrait. Their fields are in `docs/notifications.md`.
`PUT /api/weather` takes the same body but only fills the weather in the corner of the other frames. It is forgotten after 2 hours,
so repeat it.

```python
# example: notify
import base64, json, urllib.request


def notify(
    server: str, key: str, message: str = "", *, device: str = "eo1", picture: bytes | None = None, **fields
) -> dict:
    body = {"message": message, **fields}
    if picture:
        body["picture"] = base64.b64encode(picture).decode()
    request = urllib.request.Request(
        f"{server}/api/notify?device={device}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as r:
        return json.load(r)
```

## 3. A web page on an Android frame

The way to show something live: your program serves a web page, and the frame shows it instead of the pictures. Needs the
ChairFrame app 1.3 or newer on the frame; a frame that is only a browser at `/play` ignores it.

`PUT /api/devices/{id}/page`, with the key:

```json
{"url": "http://192.168.1.50:9000/score", "tag": "score", "seconds": 600}
```

- `tag` and `seconds` (5 to 604800) can be left out. Without `seconds` it stays until it is cleared. Prefer to set it and ask
  again while your program runs: then the page goes away by itself if your program stops.
- **Asking again with the same `tag` goes on with the same page.** If people closed it on the frame, it stays closed. A different tag, or asking
  again without `seconds` when the page had a time limit, makes a new page that comes up again.
- A device shows **one page at a time**. A new one replaces another program's.
- `DELETE /api/devices/{id}/page?tag=score` takes it away, only if it is yours. Always send the tag.
- It does not light a dark screen.
- 404: no such device. 409: this type of device cannot show pages (the EO1, E-ink). 422: a bad address.

**The page itself** runs full screen in an Android WebView:

- The frame must be able to open the address: use the IP address of your server, not `localhost`. Plain `http` is fine.
- Support an old browser engine and test on the frame itself: the tested frame has Android 11, 1 GB of memory and a slow
  processor. Keep animations light.
- JavaScript, `localStorage` and videos that start by themselves work.
- When the page cannot be opened, or answers an HTTP error, the app says so and tries again by itself. After that the
  page has to update itself: the app does not reload it.
- Fill the screen at any size, with large text that can be read across a room, on a dark background. No hover.

## 4. Read and control

No key. Everything is JSON. For all of these, `?device=<id>` picks the device; without it they are about the EO1, or the
`landscape` device with `?orientation=landscape`. An unknown device gives 404.

| Request | |
|---|---|
| `GET /api/ui/devices` | All devices, each with `id`, `name`, `type`, `orientation`, `seen_at`, `features`, `cannot`, `page` |
| `GET /api/ui/status` | What shows now and next, albums, rejected files, work, settings, the notification showing |
| `POST /api/now/next`, `POST /api/now/prev` | Change the picture (or dismiss the notification showing) |
| `POST /api/ui/albums/{name}` | `{"enabled": false}`: an album on or off. URL-encode the name |
| `PUT /api/ui/settings` | Any of: `display_seconds` (10 to 86400), `transition_seconds` (0 to 10), `videos`, `living`, `special_days`, `notifications`, `clock`, `weather`, `night`, `night_from`, `night_to` (`HH:MM`), `dashboard` (an address) |
| `POST /api/ui/rescan` | Scan the library now |
| `GET`, `POST /api/ui/occasions`, `PUT`, `DELETE /api/ui/occasions/{id}` | Special days |
| `POST /api/ui/occasions/{id}/preview` | Show that day on the frames now, for 15 minutes |

`next`, `prev`, `albums` and `settings` answer with the new `status`. The full shapes are in `docs/web-api.md`.

From `status`, the parts most programs need:

```json
{
  "now": {"id": "3f1c…", "title": "Snow at night", "album": "Christmas", "kind": "video", "living": false,
          "preview": "/media/img/3f1c….poster.jpg", "started_at": 1764866400.0, "remaining_s": 512.3},
  "next": {"id": "9a0b…", "title": "Tree", "album": "Christmas", "kind": "picture", "living": false,
           "preview": "/media/img/9a0b….jpg"},
  "albums": [{"name": "Christmas", "enabled": true, "occasion": null, "ready": 40, "waiting": 2, "rejected": 3}],
  "device": {"id": "eo1", "name": "EO1"},
  "server_time": 1764866800.0
}
```

- `now` and `next` can be `null`. `preview` is always a still picture, relative to the base address.
- Files under `/media/` never change under the same name, so cache them.
- An album with an `occasion` belongs to a special day and plays only on that day.

**Special days without code:** a program can add one (a birthday from a calendar, say) with
`POST /api/ui/occasions` and `{"name": "Emma", "rule": "03-02", "scene": "birthday", "album": "Emma", "born": 2017}`. `scene`, `album` and
`born` can be left out. Rules: `MM-DD`, `easter+N` or `easter-N`, `advent:N` (1 to 4), `sunday:M:N` (the Nth Sunday of month M). All rules
repeat every year. On that day **only** its scene and album play. Read the list first, so you do not add the same one twice.

## 5. Be a frame

For a new player: a TV app, another tablet, a desktop screensaver. If it has a web browser, do not write one: open
`/play?device=<id>`. Otherwise:

```
GET /api/frame/state?client=page&device=kitchen&scr=1280x800&name=Kitchen
```

- `device`: your own fixed id, `^[a-z0-9][a-z0-9-]{0,39}$`. The first request adds it as a new LCD device. Not one that starts with
  `app-`: those are the Android app's.
- `scr`: the screen in pixels, width first. It decides the shape of a new device.
- `client=page`: always send it. Without it you get no `turned` or `overlay`.
- `notes=1`: send it while people can see the screen and you can show notifications. Waiting ones then start.

```json
{
  "item": {"id": "9a0b…", "title": "Tree", "type": "video", "native": {"url": "/media/vid/9a0b….mp4"},
           "poster": "/media/img/9a0b….poster.jpg", "url": "/media/img/9a0b….poster.jpg"},
  "next": {"id": "3f1c…", "title": "Snow", "type": "image", "url": "/media/img/3f1c….jpg"},
  "transition": 3.0, "poll_ms": 10000, "remaining_ms": 42000, "blank": false,
  "turned": false, "page": "5d41402abc4b", "overlay": {"clock": true, "weather": null}
}
```

1. Show `item`: for `"type": "image"` the picture at `url`; for `"video"` loop the MP4 at `native.url`, without sound, with
   `poster` while it loads. `item` is `null` when there is nothing to play.
2. Change only when `id` or the address changes, with a cross-fade of `transition` seconds. Fetch `next` ahead; it may be missing.
3. Ask again after `poll_ms`, or `remaining_ms` + 300 ms if that is sooner. Do not keep time yourself.
4. **`turned`: true** means videos are stored turned 90° clockwise, for the EO1. Turn them 90° back (counter-clockwise).
   Pictures and posters are always upright.
5. `blank`: true means a black screen.
6. `overlay`: draw the clock and the weather if you can. `null` means neither.
7. `notification`: `{"id", "title", "message", "left_ms"}` while one shows. Draw the text over the art, hide the overlay, and
   take it away after `left_ms`. A picture comes as `item`. When people close it, send `done=<id>` with your next request.
8. When the server is away, keep showing what you have and try again every 10 s.

`GET /api/frame/screen` with the same `device` and `scr` gives the night hours, the dashboard and the page to show (section 3):
`{"night": {"from": "23:00", "to": "07:00"}, "dashboard": null, "page": {"id": "…", "url": "…"}}`. A page with a new `id` should come up;
one that people closed stays closed while it has the same `id`.

The EO1 itself follows an older, fixed contract: `docs/frame-contract.md`. Do not change those answers.

## 6. A scene inside the server

A scene is an animation for a special day. Add one module in `src/chairframe/scenes/`: it is found by itself and
can then be picked for any special day in the web UI. It is part of the image, so it needs a pull request and a new build.

```python
"""Midsummer: one big flame under the evening sky."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from . import common as c

ID = "bonfire"  # what special days name it by; never change it later
TITLE = "Sankthansbål"  # for people, in Norwegian
VERSION = 1  # raise it when the look changes


def inputs(ctx) -> dict:
    """What of the context changes the picture."""
    return {"name": ctx.name}


def painter(ctx) -> Callable[[int], np.ndarray]:
    # once: everything that stands still
    yy, _ = c.grid()
    sky = c.linear([0.01, 0.015, 0.05]) * (1 - yy / c.H)[..., None]
    text, glow = c.text_mask([(ctx.name, c.SERIF_ITALIC, 96, 420, 1.0)])
    fire = c.Flicker(seed=7)

    def paint(i: int) -> np.ndarray:
        # for each of the N frames: only what moves
        strength, sway, height = fire.at(i)
        img = sky + c.falloff(c.W / 2, 1400, 180, 0.5 * strength)[..., None] * c.WARM
        c.flame(img, c.W / 2, 1400, 320 * height, sway, strength, width=80)
        img += c.GOLD * (text * 0.9 + glow * 0.3)
        return c.tone(img, i)

    return paint
```

- `ctx` has `day` (a date), `name`, `age` (or `None`) and `number` (which Advent Sunday, or `None`).
- `paint(i)` returns an upright 1920×1080×3 array (rows, columns, RGB) of `uint8`.
- **The loop must have no seam:** frame `N` (360, 12 s at 30 fps) must equal frame 0. Everything that moves must turn a whole number of
  times per loop. `common.wave`, `Flicker` and `tone` do. Use fixed random seeds.
- Work in linear light and end with `common.tone`. Do the heavy work once in `painter`: `paint` runs 360 times on a NAS.
- Scenes are portrait only for now, so landscape frames do not show them. They are made up to 6 days ahead.
- Draw everything in code, or use fonts and data whose licence allows it. The fonts are in `scenes/fonts/`.
- Add the id to the list in `test_built_in_days_are_there_and_today_is_the_third_advent_sunday` (`tests/test_occasions.py`). The other scene tests pick it
  up by themselves and check the size, the loop and that it is not blank.
- To make it the default for a built-in day, set `scene=` in `BUILTIN` in `occasions.py`.

## Changing the server

```sh
uv sync
PHOTOS_DIR=/tmp/lib DATA_DIR=/tmp/eo1-data NOTIFY_KEY=test uv run python -m chairframe   # http://localhost:8090/
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Needs Python 3.12, uv and ffmpeg. **Develop against this local server, not the one in the house**: what you post there shows up on
people's walls.

| To change | Look in |
|---|---|
| Endpoints and what they accept | `app.py` |
| What a device type can do | `features.py` (one table: add the feature and why a type cannot do it) |
| Devices and pages | `devices.py` |
| What plays, settings, the frame's JSON | `player.py`, `cycle.py` |
| Reading and converting files | `library.py`, `media.py`, `render.py`, `catalog.py` |
| Photos that were sent | `uploads.py`, `qrcard.py`, `static/add.html` |
| Notifications: the queue, and how each device type shows one | `notify.py`, `notifiers.py` |
| Bloomin8 frames, and pictures for e-ink | `bloomin8.py`, the two `/eink_` endpoints in `app.py` |
| Pictures the server draws | `notecard.py`, `weathercard.py`, `skycard.py` |
| Special days | `occasions.py`, `scenes/` |
| The web UI, the player page | `static/index.html`, `static/play.html` (plain ES5, for old browsers) |
| Home Assistant | `custom_components/chairframe/`, tests in `tests_ha/` |
| The Android app | `android/` |

- **A new device type** goes in `DeviceType` and the table in `features.py`. It needs either a `Notifier` in `notifiers.py`
  or a reason in `features.py` why it shows no notifications: the server does not start without one.
- **A new picture** follows `skycard.py`: a function that returns a 1080×1920 JPEG, and an endpoint that gives it to
  `queue(...)` in `app.py`.
- **A new setting** goes through `Settings` in `app.py`, `Player` (load, `_settings`, `set_settings`), the web UI, and the
  docs. Saved files must still load without it.
- If you change how renditions are made, raise `RECIPE_VERSION` in `models.py`: everything is then converted again.
- Keep old frames and older Home Assistant integrations working: add fields, do not rename or remove them.
- Add tests, and update the file in `docs/` that describes what you changed.
- Pull requests go to `main`. CI runs ruff and the tests. A merge builds `ghcr.io/chairman2s/chairframe-server:latest`; the
  owner then updates the NAS by hand, so a merged change is not live at once.

## Before you say it works

- [ ] Tried against a local server, with real files or requests.
- [ ] The base address and the key come from settings. No key in logs, code or URLs.
- [ ] It copes with the server being away, with 401, 404, 429 and 503, and with `"place": null`.
- [ ] Nothing polls `/api/frame/*` unless it is a frame.
- [ ] Every notification and page has a `tag`, and only your own are cleared.
- [ ] An exporter writes atomically, skips unchanged files and deletes only its own.

## More

| File | |
|---|---|
| `docs/web-api.md` | The web UI's API, devices, pages and special days, with full examples |
| `docs/uploads.md` | Sending photos, and the QR code for phones |
| `docs/notifications.md` | Notifications, weather and sky: every field |
| `docs/play.md` | Devices and the player page |
| `docs/bloomin8.md` | Bloomin8 e-ink frames |
| `docs/frame-contract.md` | What the EO1 expects, and its file formats |
| `docs/home-assistant.md` | The integration, with example automations |
| `docs/design.md` | Why things are as they are |
| `android/README.md` | The Android app |
