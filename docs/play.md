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

On an Android frame, use the app in [`android/`](../android/README.md): it starts with the frame and turns the screen
off at night. In another kiosk app, such as Fully Kiosk, use it as the start URL. With a Home Assistant dashboard as
the start URL it can be the screensaver URL instead, but then a tap ends the screensaver rather than reaching the
page.

An open page loads itself again when the server has a newer one: `/api/frame/state` tells the page (`client=page`) its
version in `page`.

## Night and dashboard

Under **Settings** for landscape frames: when the screen is off, and a Home Assistant dashboard to swipe to. Only the
Android app follows them. It asks `GET /api/frame/screen?scr=1280x800`, which answers `{"night": {"from": "23:00",
"to": "07:00"}, "dashboard": "http://…"}`. The hours are in the frame's own time. Either is `null` when it is not set.

## Clock and weather

The page can draw the time, the date (Norwegian) and the weather now over the art, in the bottom left corner. Both are
off at first: switch them on under **Settings** in the web UI, with **Landscape frames** chosen at the top.

- **Tap the screen** to hide or show them on that frame. It remembers, also after a restart. Switching both off and on
  again in the web UI brings them back on every frame.
- The time is the frame's own, so its time zone must be right. The page moves the text a little every few minutes, so
  it does not burn into the screen.
- The weather is what Home Assistant sent last. Let it call `eo1bian.update_weather` every 15 to 30 minutes
  ([`home-assistant.md`](home-assistant.md)); after two hours without news it goes away.
- The EO1 is not affected: only the player page draws this.

## Renditions

- **Pictures:** JPEG that fits 1920×1200, upright, never cropped.
- **Videos:** H.264 as for the EO1, but upright, not padded, at most 1920×1080.

## Not for landscape yet

- Notifications, and the weather and sky pictures: they are drawn 1080×1920 and go to the portrait show.
- The scenes for special days. An album attached to a day does play on it.
- Living photos.
