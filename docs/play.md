# Landscape frames and the player page

The server plays to two kinds of frame from one library:

| Show | Files | Frames |
|---|---|---|
| Portrait | Taller than wide | The EO1, through eo1bian |
| Landscape | Wider than tall | Any frame or tablet with a web browser, at `http://<server>:8090/play` |

Each **show** has its own cycle, album switches, display time and transition. Pick which one the web UI is about at
the top of the page. Two landscape frames follow the same show.

## Which show a frame gets

From the screen size it reports: `GET /api/frame/state?scr=1280x800` is landscape, `scr=1080x1920` (what the EO1
sends) is portrait. Missing or square: portrait. Nothing needs to be configured.

## The player page

`/play` fills the screen, polls like the EO1 does and cross-fades. It fits pictures and videos to whatever
resolution the screen has. It is written for old browsers (plain ES5), because old frames have them. It sends
`client=page`, so the server never mistakes it for the EO1 (its address, its notifications).

In a kiosk app such as Fully Kiosk, use it as the screensaver URL, with a Home Assistant dashboard as the start URL.

## Renditions

- **Pictures:** JPEG that fits 1920×1200, upright, never cropped.
- **Videos:** H.264 as for the EO1, but upright, not padded, at most 1920×1080.

## Not for landscape yet

- Notifications, and the weather and sky pictures: they are drawn 1080×1920 and go to the portrait show.
- The scenes for special days. An album attached to a day does play on it.
- Living photos.
