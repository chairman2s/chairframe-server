# Devices and the player page

Every frame in the house is a **device** with its own show: albums, display time, shuffle and features. All of them play
from one library, and each plays the files of its own shape, portrait or landscape.

| Type | What it is |
|---|---|
| EO1 | The Electric Objects EO1, through eo1bian |
| LCD frame | An Android frame with the [ChairFrame app](../android/README.md), or anything with a web browser |
| E-ink frame | Still pictures only. It gets them in their usual colours for now |

Under **Devices** in the web UI: name them, pick the type, and switch features on or off. What a type cannot do is shown
with the reason. Choose a device at the top of the page for its albums and display time.

## Which device a frame is

- **It says so:** `device=<id>` in its requests. The page passes on what is in its own address, so open
  `http://<server>:8090/play?device=kitchen` on a frame. The web UI shows this address for each device.
- **It is new:** a frame with an id the server has not seen is added as a new LCD frame, and shows pictures at once.
- **It does not say:** then the shape of its screen decides. `scr=1080x1920` (what the EO1 sends), square or missing is
  the EO1, and `scr=1280x800` is the first landscape frame. These two devices are always there.
- **The app** makes up an id the first time. The first landscape frame with the app takes over the first landscape
  device, so updating the app from a version without ids keeps the settings.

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

## The family calendar

A device can show the family calendar instead of the photos, or both: [`family-screens.md`](family-screens.md).

## Night and dashboard

Under **Devices**: when the screen is off, and a Home Assistant dashboard to swipe to. Only the
Android app follows them. It asks `GET /api/frame/screen?scr=1280x800&device=<id>`, which answers
`{"night": {"from": "23:00", "to": "07:00"}, "dashboard": "http://…", "page": null}`. The hours are in the frame's own
time. Each is `null` when it is not set.

Home Assistant can also put a page on the frame by itself, such as a 3D printer while it prints: `chairframe.show_page` in
[`home-assistant.md`](home-assistant.md). The frame then gets it in `page`, as `{"id", "url"}`.

## Clock and weather

The page can draw the time, the date (Norwegian) and the weather now over the art, in the bottom left corner. Both are
off at first: switch them on under **Devices** in the web UI.

- **Tap the screen** to hide or show them on that frame. It remembers, also after a restart. Switching both off and on
  again in the web UI brings them back on every frame.
- The time is the frame's own, so its time zone must be right. The page moves the text a little every few minutes, so
  it does not burn into the screen.
- The weather is what Home Assistant sent last. Let it call `chairframe.update_weather` every 15 to 30 minutes
  ([`home-assistant.md`](home-assistant.md)); after two hours without news it goes away.
- The EO1 is not affected: only the player page draws this.

## Notifications

The page shows the ones for its device ([`notifications.md`](notifications.md)): a dark band at the bottom with the text, and
the clock and weather away meanwhile. A tap closes it. A picture takes the art's place.

In `GET /api/frame/state`, the page sends `notes=1` while it can be seen, so a waiting one may start, and `done=<id>` for one
that people closed. The answer has `"notification": {"id", "title", "message", "left_ms"}` while one shows.

## Renditions

- **Pictures:** JPEG that fits 1920×1200, upright, never cropped.
- **Videos:** H.264 as for the EO1, but upright, not padded, at most 1920×1080.

## Not for landscape yet

- The weather and sky pictures are drawn 1080×1920: a landscape frame shows them in the middle, with blurred sides.
- The scenes for special days, which are portrait. An album attached to a day does play on it.
- Living photos.
