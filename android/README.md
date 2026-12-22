# The ChairFrame app

A small Android app (about 25 kB, no libraries) that makes an Android photo frame or tablet a frame for this server. It
shows the player page ([`docs/play.md`](../docs/play.md)) full screen, with a Home Assistant dashboard a swipe away, and
turns the screen off at night.

Android 8 or newer. Tried on an Exibel (Clas Ohlson) Frameo frame: Rockchip RK3326, 1 GB RAM, Android 11.

Inside, it keeps its first name, `eo1frame`: Android takes a new id for a new app, without the old one's settings, login
and permissions.

## Build

Needs a JDK (17 or newer) and the Android SDK's build tools and `platforms/android-34`, in `$ANDROID_HOME` or
`~/Android/Sdk`.

```sh
./build.sh     # → build/eo1frame.apk
```

The first build makes a signing key, `~/.android/eo1frame.keystore`. Keep it: Android installs an update only when it is
signed with the same key. Raise `--version-code` in `build.sh` for a new version.

## Install, over USB

```sh
P=com.github.chairman2s.eo1frame
adb install -r build/eo1frame.apk
adb shell dpm set-active-admin $P/.Admin                                  # may turn the screen off
adb shell am start -n $P/.MainActivity --es server http://192.168.1.13:8090
```

Once it works, let it start with the frame, as the home screen:

```sh
adb shell am start -n $P/.MainActivity --ez home true
adb shell cmd package set-home-activity $P/.Home
```

Wait half a minute before restarting the frame: Android saves such changes with a delay.

Or pick **Start with the frame** in the app's menu, and the app in the list Android then shows.

To undo: `--ez home false`, or the menu, gives the home screen back, and
`adb shell dpm remove-active-admin $P/.Admin` (or Android's settings, under device admin apps) is needed before
`adb uninstall $P`.

## Use

- **A tap** hides or shows the clock and weather.
- **Hold a finger on the screen** for 1.5 seconds for the menu: reload, server address, start with the
  frame, Wi-Fi, Android settings, Frameo.
- **Swipe left** for the dashboard. **Bilder** at the top, or a swipe to the right from the left edge, goes back to the
  photos; they also come back two minutes after the last touch. Set the dashboard's address under **Devices** in the
  server's web UI, and log in on the frame the first time, with a user that is not an administrator: anyone at the frame
  can use it.
- **A page from Home Assistant** (`chairframe.show_page`) comes up by itself and stays until Home Assistant takes it away.
  **Bilder** closes it for good; the menu can bring it back.
- **Night:** set the hours in the server's web UI, under **Devices**. The app asks the server
  every 10 seconds and remembers the hours, so they also hold while the server is away. They are in the frame's own time.
- **At night the power button** turns the screen on; it goes off again after five minutes without a touch. On the Exibel
  the touch panel is not set up to wake the frame.
- With the server away, the page keeps what it shows. An app started without the server tries again every 10 seconds.

## How it works

| File | |
|---|---|
| `MainActivity.java` | The photos, the dashboard beside them, swipes and the menu |
| `Page.java` | One web page in a WebView, trying again when it fails |
| `ScreenService.java` | Asks for the hours; turns the screen off (device admin) and on (wake lock) |
| `Night.java` | The hours; tested by `test/NightTest.java` at each build |
| `Prefs.java` | What survives a restart |

The dashboard loads half a minute after the start, so that it opens at once, and sleeps while the photos show. The app
turns on Home Assistant's own kiosk mode in it, which hides the sidebar and header.

Frameo has a sleep schedule of its own. While it is the home screen, updating this app puts Frameo in front for a
moment, and at its night it turns the screen off. The power button, or `input keyevent KEYCODE_WAKEUP`, turns it on.

The service keeps the CPU awake with the screen off, so a frame should be on mains power. An alarm starts it again at the
next change if Android has stopped it.
