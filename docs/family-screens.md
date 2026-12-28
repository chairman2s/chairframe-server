# The family calendar on the frames

[`family.md`](family.md) is the calendar itself. This is how it gets on the screens: frames, tablets, TVs and e-ink.

## What a device shows

Under **Devices** in the web UI, or in the app's menu, **On the screen**:

| Setting (`shows`) | |
|---|---|
| `photos` | As before. This is what every device does until someone chooses |
| `calendar` | The calendar, always |
| `both` | The calendar. The photos come when nobody has touched the screen or a key for 10 minutes (`photos_after`, 1 to 240); a touch or a key brings the calendar back, and does nothing else |

The EO1 cannot show it: its player has only pictures and videos. E-ink sleeps between its pages, so it has photos or the
calendar.

- `PUT /api/ui/settings?device=<id>` takes `shows` and `photos_after`; in the list of devices, `shows` is what the device
  makes of it.
- `GET /api/frame/state?client=page` then has `"calendar": {"url": "/family?device=kitchen", "photos_after_ms": 600000}`
  (`null`: never photos). Without the calendar the key is not there.
- `GET /api/frame/screen` has `"shows"` when it is not `photos`.
- `POST /api/frame/shows?device=<id>&scr=<size>` with `{"shows": "both"}`: what people chose on the frame itself.

## The player page

`/play` puts the calendar over the photos in an iframe from the same server, so the login is the same cookie. Night hours,
the Home Assistant dashboard and pages, and the app's menu work as before.

- **Notifications** show over the calendar, also those with a picture. The calendar's own reminders come over photos only where that is turned on.
- **Memory:** while the calendar shows, no photo or video is loaded, and the video decoder is given back. While the photos
  show, the calendar is kept, so that it is back at once and nothing half written is lost.
- The page inside hears `message` events with `{"chairframe": "hidden"}` when the photos come, and `{"chairframe": "shown"}`
  when it is back: the time to go to today again, or to rest.
- `/play?…&screen=tv` is passed on to the calendar. The app adds it on a TV.
- `/play?…&idle=1` starts with the photos when the device has both: for a screen saver.
- A new version of the page waits until nobody has used the calendar for a minute.

## Keys

The app gives the page plain key presses, the same as from a keyboard:

| Remote | The page gets |
|---|---|
| Arrows | `ArrowLeft`, `ArrowRight`, `ArrowUp`, `ArrowDown` |
| OK | `Enter`, when it is let go. In a text field it opens the keyboard instead |
| Back | `Escape`. It never leaves the app |
| Menu, or OK held down | Nothing: the app's menu |

The page must call `preventDefault()` on the arrows it uses, or the browser also moves the focus.

## A new screen

1. Install the app and open it. It looks for the server itself; with one server at home nobody types anything.
2. It asks what the screen should show.
3. The first screen sets the family up. Later ones show a code, to type on a phone that has the
   calendar (More, Screens and phones).

How it finds the server: it asks everyone on the network over UDP, port 8090 (`discovery.py` answers). **A server in Docker does
not hear that** unless it has `network_mode: host`. So when nobody answers, the app knocks on port 8090 of all 254 addresses
around its own, which takes about five seconds, and asks those that answer who they are. It does not find a server that
has another port, or is on another network (a guest Wi-Fi); then people type the address.

## TV

The app is on the home screen of Android TV and Google TV. There it differs in a few things, since a TV is also used for
other things:

- **Night hours** only count while the app is in front, so a film is not cut off. In the morning it turns the TV on only if it
  was the one that turned it off.
- Many TVs do not let an app turn the screen off. Then the page is black at night (seen in the emulator), and the TV may go to sleep as it is set
  up to. Any key brings the page back for five minutes.
- The app keeps the screen on while it is in front. OLED screens can burn in: choose `both`.
- **Screen saver:** ChairFrame is in Android's list of screen savers. Newer Google TVs may not show that list for
  other apps; there it takes (not tried) `adb shell settings put secure screensaver_components com.github.chairman2s.eo1frame/.Saver`.

## E-ink

A Bloomin8 frame with `shows` set to `calendar` gets a page made for its panel (`family/eink.py`), through the same
`/eink_pull` as its photos ([`bloomin8.md`](bloomin8.md)).

- Today is large: the events, the dinner, the chores. Then the six days after it. There is no scrolling, so what does not
  fit is counted: "+3 more". Late in the day, what is over makes room first.
- **It always says when it was made and when the next page comes.** A linked calendar that is behind is named too.
- People have one of the panel's inks *and* one or two letters, and no two have the same, so nobody has to tell the colours
  apart. Everything else is black on white, without greys, since the panel would make dots of them.
- Until the family is set up, the page says how, with a QR code. After that a frame has to be let in: choose the calendar for it **in a browser that has the calendar**, which
  must also be the one that pressed **Connect**. Until then its page says so. It is taken out under More, Screens and phones ([why](family.md#what-a-guest-sees)).

**When:** just after midnight (00:05), and at 6, 12, 16 and 19, in the family's time zone (`UPDATES`). A frame's clock is not exact:
one that wakes up to 20 minutes early gets the page of the update it woke for, also the new day's. An edit is seen at the next
one, or with **Show now**.

**Battery:** each update costs one wake and one refresh of the panel, whether something changed or not: otherwise the page would
promise an update that has passed. Five a day is about what photos cost at their usual six hours (four a day). To save, take
times out of `UPDATES`; midnight and 6 matter most.

The page's file has a name nobody can guess, since the frame fetches it without a login. It is deleted as soon as the frame says that it has it, and can be fetched for 15 minutes at most.
