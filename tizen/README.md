# ChairFrame on a Samsung TV

A small Tizen app that fills the TV with the server's player page, `/play` ([`docs/play.md`](../docs/play.md)). To the
server the TV is one more LCD frame, with a show of its own: albums, display time, clock and weather, notifications.
Tested on an S90F (2025, Tizen 9).

## Remote

| Key | Does |
|---|---|
| ◀ ▶, ⏪ ⏩, ⏮ ⏭ | The picture before or after |
| OK, ⏯ | Like a tap on a frame: closes a notification, or hides and shows the clock and weather |
| Back, red | Leaves the app |

While it is open, the app tells the TV every minute to keep its own screensaver away, and the whole picture drifts
a few pixels every two minutes, too slowly to see, so the panel is never quite still. On an OLED TV, also keep the
display time short under **Devices** (a few minutes).

On the S90F, Samsung's OLED screensaver still comes after about 2 minutes: it protects the panel and ignores the
app's request. What to do about it is planned in [`docs/oled-panels.md`](../docs/oled-panels.md).

## Building and installing

Needs [Tizen Studio](https://developer.samsung.com/smarttv/develop/getting-started/setting-up-sdk/installing-tv-sdk.html)
with the TV extensions, the TV in Developer Mode with this computer's address in it, and a **Samsung** certificate
profile (Certificate Manager) whose distributor certificate has the TV's DUID in it. A Tizen certificate is not enough
for a Samsung TV.

```sh
TV=192.168.1.71 tizen/build.sh
```

That builds `tizen/build/ChairFrame.wgt`, installs it and opens it. Without `TV` it only builds. Other settings, with
what they are when left out: `SERVER=http://192.168.1.13:8090`, `DEVICE=samsung-tv`, `NAME="Samsung TV"`,
`PROFILE=tv`. The first time it opens, the TV turns up under **Devices** in the web UI as a new device.

The app id is `ChairFrmTV.ChairFrame`. To open it from a terminal: `tizen run -p ChairFrmTV.ChairFrame -s <TV>:26101`.

## How it is made

- `index.html` holds the player page in a frame. Keys go to the app, never to the page inside, so the page must not
  take the focus. Next and previous go to `POST /api/now/next|prev?device=…`, and then the app asks the page to poll
  at once with `postMessage("chairframe:poll")`. OK sends `chairframe:tap` (`play.html` listens for both).
- Until the server answers `/healthz` the app says it cannot find it, and tries again every 30 s. Once the page is
  there it keeps itself going, as on any frame.
- The TV's web runtime ignores `<style>` and inline scripts in the app's own pages: CSS and JavaScript are files.
- To debug: `sdb shell 0 debug ChairFrmTV.ChairFrame` prints a port; `sdb forward tcp:9334 tcp:<port>` and then
  `http://localhost:9334/json` gives the page's DevTools address. Do not run `sdb forward --remove-all`: on this TV it
  drops the connection.

## Not yet

- Developer-mode apps cannot be the TV's own screensaver or Ambient Mode, and they stop working when the developer
  certificate runs out. Open it from the Apps row, or let Home Assistant open it.
