# ChairFrame-Server

A self-hosted picture and video server for the photo frames in the house: an Electric Objects EO1 running
[eo1bian](https://github.com/eo1bian/eo1bian), and Android frames. It runs as a Docker app on a **ZimaCube running ZimaOS**.

- **Streaming:** the frame streams art over the LAN instead of storing it all on its 488 MB storage.
- **Albums:** folders of photos and videos become albums.
- **Devices:** every frame has its own albums, timing and features: the EO1, Android frames, anything with a browser
  ([`docs/play.md`](docs/play.md)), and Bloomin8 e-ink frames ([`docs/bloomin8.md`](docs/bloomin8.md)).
- **Portrait and landscape:** each file plays only on frames of its own shape: portrait on the EO1, landscape on
  other frames, through the player page at `/play` ([`docs/play.md`](docs/play.md)). Square files are rejected.
- **Adding photos:** from a phone, through a QR code on the frame, or from another program over HTTP
  ([`docs/uploads.md`](docs/uploads.md)).
- **Special days:** birthdays, 17. mai, Advent, Christmas and more take over the frame for the day, with
  animated scenes the server draws (candles, cake, flags, a tree, fireworks) and albums of your own.

**Status:** v0.1 written, not yet tried on the frame. Design in [`docs/design.md`](docs/design.md), terms in
[`GLOSSARY.md`](GLOSSARY.md).

**The name:** this was `eo1bian-server` until December 2026. The Python package is now `chairframe`, and so is the Home
Assistant integration from 0.6.0 (moving over: [`docs/home-assistant.md`](docs/home-assistant.md#from-the-eo1bian-integration-before-060)).
These keep the old name, so nothing has to be set up again: the data folder `/DATA/AppData/eo1bian-server` and the
Android app's id. An installed ZimaOS app needs one change: its image is now
`ghcr.io/chairman2s/chairframe-server:latest`.

## Docs

- [`docs/frame-contract.md`](docs/frame-contract.md): the HTTP API and file formats the frame expects, read
  from eo1bian's code. **Start here.**
- [`docs/design.md`](docs/design.md): the v1 decisions: library and albums, portrait rule, renditions,
  playback, offline copy, web UI, deployment and switching the frame over.
- [`docs/agent-guide.md`](docs/agent-guide.md): for a coding agent that builds a program for ChairFrame, or adds to it.
- [`GLOSSARY.md`](GLOSSARY.md): the project's terms (album, rendition, cycle, display time…).
- [`android/`](android/README.md): the app for Android photo frames: the player page full screen, and the screen off at
  night.
- [`docs/adr/`](docs/adr/): decisions whose reasons should be kept.
- [`docs/zimaos.md`](docs/zimaos.md): hosting on the ZimaCube: ZimaOS app format (`x-casaos`), the compose
  file, SSH, and what was checked on the device.
- [`docs/frame-setup.md`](docs/frame-setup.md): how the frame is set up today (SSH, paths, GitHub gallery)
  and how to point it at the server.

## Running it

On the ZimaCube: install [`docker-compose.yml`](docker-compose.yml) with ZimaOS **Custom Install**, put album
folders in `/DATA/Media/media/EO1/`, then point the frame at it (see [`docs/frame-setup.md`](docs/frame-setup.md)).
The web UI is at `http://192.168.1.13:8090/`.

Locally, with [uv](https://docs.astral.sh/uv/) and ffmpeg installed:

```sh
uv sync
PHOTOS_DIR=~/Pictures/eo1 DATA_DIR=/tmp/eo1-data uv run python -m chairframe   # http://localhost:8090/
uv run pytest            # tests (the ffmpeg ones need ffmpeg/ffprobe on PATH)
uv run ruff check . && uv run ruff format --check .
```

**Settings** (environment variables; the defaults suit the frame):

| Variable | Default | |
|---|---|---|
| `PHOTOS_DIR` | `/photos` | The library: one folder per album, read-only |
| `DATA_DIR` | `/data` | Renditions cache, `catalog.json`, `state.json`, and the photos that were sent to the server |
| `PORT` | `8090` | Keep it fixed: the frame's `eo1.txt` points at it |
| `RESCAN_SECONDS` | `300` | How often the library is scanned |
| `MAX_JOBS` | `1` | Renditions made at a time |
| `NICE` | `10` | Priority of that work, so the NAS stays responsive |
| `OFFLINE_BUDGET_MB` | `150` | Size of the frame's offline copy |
| `MAX_VIDEO_SECONDS`, `MAX_VIDEO_MB` | `60`, `35` | Longer or bigger videos are rejected |
| `MAX_UPLOAD_MB` | `500` | The biggest file that can be sent to the server ([`uploads.md`](docs/uploads.md)) |
| `DISPLAY_SECONDS`, `TRANSITION_SECONDS` | `900`, `3` | Starting values; then set in the web UI |
| `NOTIFY_KEY` | none | The key Home Assistant posts notifications with; none: notifications are off ([`notifications.md`](docs/notifications.md)) |
| `DEPTH_MODEL` | in the image | The depth model (ONNX) for living photos; empty: they are off. The Docker image has it |
| `FRAME_TOKEN`, `FRAME_ADDRESS` | none | The frame's access code and its IP address (both needed): a notification then shows at once instead of at the next poll. The code is only ever sent to that address |
| `LOG_LEVEL`, `ACCESS_LOG` | `INFO`, off | |

## Home Assistant

The integration in `custom_components/chairframe/` (install through HACS) shows each frame as a device of its own:
what is showing, next/previous, album switches and display time, with notifications, the screen for the EO1, and clock,
weather and pages for the others. See
[`docs/home-assistant.md`](docs/home-assistant.md).

## Code

| Module | |
|---|---|
| `library.py` | Reads the library: albums and source files |
| `media.py` | Probes a source file; the portrait and too-long rules |
| `render.py` | Makes renditions (JPEG / frame-ready MP4 + poster) |
| `catalog.py` | Every source file's status; the background scan and rendition work |
| `cycle.py` | The cycle: what is on screen now, next and previous |
| `offline.py` | Chooses the offline copy |
| `notify.py`, `notifiers.py`, `notecard.py` | The notification queue; how each type of device shows one; the picture of one over the art |
| `frame_agent.py` | Asks the frame's own agent to do something (look again now) |
| `uploads.py`, `qrcard.py` | Photos sent by phones and programs; the picture with the QR code |
| `bloomin8.py` | Bloomin8 e-ink frames: when they wake, connecting one, and pictures for their panel |
| `trmnl.py` | E-ink screens that fetch their pictures: TRMNL's protocol, and files in a panel's own inks ([`boards-protocol.md`](docs/boards-protocol.md)) |
| `daily/` | [The morning page](docs/morning-page.md): `editions.py` when it is made and which one a frame gets, `sources.py` what is on it, `page.py` and `art.py` how it looks, `sheet.py` the test sheet |
| `boards/` | Programs (ESPHome) for open colour e-ink boards ([`boards.md`](docs/boards.md)) |
| `overlay.py` | The weather for the player page's corner, beside its clock |
| `player.py` | Album switches, settings, and the JSON for the frame and the web UI |
| `app.py` | The HTTP endpoints ([`frame-contract.md`](docs/frame-contract.md), [`web-api.md`](docs/web-api.md)) |
| `static/index.html` | The web UI |
