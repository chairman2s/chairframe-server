# The web UI's API

The frame's own endpoints are in [`frame-contract.md`](frame-contract.md). These are the ones the server's web UI
(`GET /`, a single page) uses. All JSON. No login: LAN only (see `design.md`).

**Which device:** `status`, `albums`, `settings`, `now/next` and `now/prev` take `?device=<id>` (see
[Devices](#devices); 404: no such device). Without it they are about the EO1, or the first landscape frame with
`?orientation=landscape`: what Home Assistant uses. In `status`, `device` says which it is (as in the list of devices),
and an album's `ready` counts the files that device can play.

## `GET /api/ui/status`

Everything the page shows, in one call. The page polls it every 5 s.

```json
{
  "now": {
    "id": "3f1c…", "title": "Snow at night", "album": "Christmas", "kind": "video",
    "preview": "/media/img/3f1c….poster.jpg",
    "started_at": 1764866400.0, "remaining_s": 512.3
  },
  "next": {"id": "9a0b…", "title": "Tree", "album": "Christmas", "kind": "picture",
           "preview": "/media/img/9a0b….jpg"},
  "albums": [
    {"name": "Christmas", "enabled": true, "occasion": "Julaften", "ready": 40, "waiting": 2, "rejected": 3},
    {"name": "Unsorted", "enabled": false, "occasion": null, "ready": 1, "waiting": 0, "rejected": 0}
  ],
  "rejected": [
    {"path": "Christmas/IMG_0001.jpg", "album": "Christmas", "reason": "square",
     "detail": "1080×1080"}
  ],
  "work": {
    "current": {"path": "Christmas/clip.mov", "started_at": 1764866700.0},
    "waiting": 2
  },
  "settings": {"display_seconds": 900, "transition_seconds": 3.0, "clock": false, "weather": false,
               "night": false, "night_from": "23:00", "night_to": "07:00", "dashboard": "",
               "shows": "photos", "photos_after": 10,
               "videos": true, "living": true, "special_days": true, "notifications": true, "reminders": false},
  "offline": {"items": 120, "bytes": 98304000, "budget_bytes": 157286400},
  "scan": {"last_at": 1764866000.0, "running": false},
  "frame": {"address": "192.168.1.41", "seen_at": 1764866790.0, "control_url": "http://192.168.1.41:2324/"},
  "notification": {"showing": {"title": "Door", "message": "Someone rang", "ends_at": 1764866830.0}, "waiting": 0},
  "occasions": {"showing": ["3. søndag i advent"], "special_day": true},
  "server_time": 1764866800.0,
  "version": "0.1.0"
}
```

- `now` and `next` are `null` when nothing is ready to play.
- `preview` is the picture rendition, or the poster for a video: a URL the page can put in an `<img>`.
- `work.current` is `null` when no rendition is being made.
- `notification`: the notification over the art now (`null` if none) and how many wait
  ([`notifications.md`](notifications.md)).
- `server_time` is the server's clock: the UI measures `seen_at`, `last_at` and `started_at` against it, so a
  phone whose clock is off still shows the right "2 min ago".
- `frame` is the address the frame last polled from (kept in memory only), and the link to eo1bian's own control
  page on it (brightness, sleep); `null` before the frame's first poll since the server started.
- `albums` is sorted by name; `rejected` by path. `occasion` names the special day an album belongs to: it plays
  only on that day.
- `occasions.showing`: today's special days (or the one being shown for a test). `special_day` is true while they
  have something ready to show, so only their scenes and albums play.
- `reason` is one of `square`, `too long`, `unreadable`.

## `POST /api/ui/albums/{name}`

Body `{"enabled": true}`. Switches an album on or off. Returns the new `status` (as above). 404 for an unknown
album. `{name}` is URL-encoded (album names have spaces).

## `PUT /api/ui/settings`

Body: any of the `settings` in `status`. `display_seconds` 10–86400, `transition_seconds` 0–10. `clock` and `weather`:
over the art on the player page ([`play.md`](play.md)). `night`, `night_from` and `night_to` (`HH:MM`): when the
Android app has the screen off. `shows` (`photos`, `calendar`, `both`) and `photos_after` (1–240 minutes):
[`family-screens.md`](family-screens.md). `dashboard`: an `http` or `https` address it shows beside the photos, or empty.
Returns the new `status`. 422 on values out of range.

`videos`, `living`, `special_days` and `notifications`: whether the device shows them. What its type cannot do is stored
but has no effect. With `notifications` off, what is waiting goes away and `POST /api/notify` answers `"place": null`.

`reminders`: the [family calendar's reminders](family.md#what-a-guest-sees) as notifications, off at first. Turning it on, and choosing the calendar for an e-ink device, takes a browser that has
the calendar: 401 for others, 409 when there is no calendar yet or the frame has to be connected again, 503 when the calendar cannot be opened.

Photos sent from phones and programs, and the QR code: [`uploads.md`](uploads.md).

## Devices

`GET /api/ui/devices`:

```json
{
  "devices": [
    {"id": "landscape", "name": "Living room", "type": "lcd", "orientation": "landscape", "new": false, "builtin": true,
     "screen": "1280x800", "width": 1280, "height": 800, "display": "colour", "address": "192.168.1.206", "seen_at": 1797530000.0, "play": "/play?device=landscape",
     "add_photos": true, "shows": "photos",
     "features": {"videos": true, "living": false, "special_days": true, "notifications": true, "reminders": false, "clock": true,
                  "weather": true, "night": true, "dashboard": true},
     "cannot": {"living": "Living photos are made from portrait pictures only."}}
  ],
  "types": [{"id": "eo1", "title": "EO1"}, {"id": "lcd", "title": "LCD frame"}, {"id": "eink", "title": "E-ink frame"}],
  "server_time": 1797530010.0
}
```

- `features`: what is switched on and works on this type. `cannot`: why the others do not.
- `width`, `height`: the screen as the frame last reported it (`screen`), else the type's usual size (the EO1's
  1080×1920, which it never reports). `null` when neither is known. `display`: `eink` or `colour`.
- `new`: it came by itself and nobody has changed it yet. `seen_at` and `address` are kept in memory only.
- `builtin`: `eo1` and `landscape`, which are always there ([`play.md`](play.md#which-device-a-frame-is)).

Changes:

- `POST /api/ui/devices` (201): `{"name", "type"?, "orientation"?}`. Answers the list, with the new id in `added`.
- `PUT /api/ui/devices/{id}`: any of `name`, `type`, `orientation`. Answers the list.
- `DELETE /api/ui/devices/{id}`: the device and its settings. Answers the list. 409 for a built-in one. A frame that
  still asks comes back as a new device.

- `POST /api/ui/devices/{id}/bloomin8`: `{"address": "192.168.1.50"}` connects the Bloomin8 frame that is awake there
  ([`bloomin8.md`](bloomin8.md)). Answers the list, where `bloomin8` is then
  `{"battery", "wakes_at", "shown", "serial", "address", "show"}` (else `null`); `shown` is the `id` of the picture on its panel (`null` for the calendar). An e-ink device with `shows`: `calendar` has `let_in`: whether it gets it. 409,
  with the reason: not an E-ink device, the frame does not answer, or this page was opened by a name.
- `POST /api/ui/devices/{id}/show` (202): Show now. The server sends the frame its picture as soon as it is awake, for at
  most two minutes. `show` in the list is then `{"id", "state", "detail"}`, with the state `waking`, `sending`, `sent` or
  `failed` (why: `detail`). 409: not a connected Bloomin8 frame.

422: a bad name, type or shape, or too many devices (40). 404: no such device.

## `GET /api/ui/info`

What this server is and can do, for a program that also works with older ones:

```json
{"name": "ChairFrame-Server", "version": "0.1.0", "features": ["sizes", "shape", "title", "calendar"]}
```

`features` are fixed names, added when something new ships and never renamed: `sizes` (every device has `width`,
`height` and `display`), `shape` and `title` (an upload can say which frames it is for and what it is called,
[`uploads.md`](uploads.md#for-one-shape-of-frame-and-a-title-of-its-own)). `calendar`: a device can show the family calendar (`shows`). 404: an older server, which has none of them.

## A page instead of the pictures

`PUT /api/devices/{id}/page`, body `{"url": "http://…", "tag": "printer", "seconds": 600}`: the frame shows this web
page until it is cleared, or for `seconds` (5 to 604800). `tag` and `seconds` may be left out. Answers `{"id", "until"}`. The
same tag again keeps the `id`, unless the page was about to end and now is not. The frame gets it with its next
`GET /api/frame/screen`. 404: no such device; 409: not a frame with the app; 422: a bad address.

`DELETE /api/devices/{id}/page`, optionally `?tag=`: answers `{"cleared": true}`. Both need `NOTIFY_KEY`, like
notifications ([`notifications.md`](notifications.md)).

`DELETE /api/ui/devices/{id}/page`: the same for the web UI, without the key. Answers the list of devices, where `page`
says what is shown: `{"url", "tag", "until"}` or `null`.

## `POST /api/ui/rescan`

Starts a scan of the library now (returns at once). Returns `{"started": true}`, or `{"started": false}` when
one is already running.

## `POST /api/now/next`, `POST /api/now/prev`

The same endpoints the frame's control page uses. Return the new `status`.

## Renditions

`GET /media/img/<key>.jpg`, `GET /media/img/<key>.poster.jpg`, `GET /media/vid/<key>.mp4`, and scenes for special
days at `GET /media/occ/vid/<key>.mp4` and `GET /media/occ/img/<key>.poster.jpg`. Immutable (a
changed source gets a new key): served with `Cache-Control: public, max-age=31536000, immutable`.

## `GET /api/ui/photos`

The ready pictures, for choosing living photos (see `design.md`). `status` carries `library_version`, which changes
when this may have, and `living.available`.

```json
{"available": true, "version": 41, "photos": [
  {"id": "3f1c…", "title": "Beach", "album": "Own", "preview": "/media/img/3f1c….jpg",
   "on": true, "state": "waiting", "detail": null}
]}
```

`state`: `off`, `waiting` (being made), `ready`, or `failed` (`detail` says why; the still plays). `available` is
false when the server has no depth model (`DEPTH_MODEL`).

## `PUT /api/ui/photos/{id}/living`

Body `{"on": true}`. Returns the photos, as above. 404: no such photo; 409: not a ready picture; 503: no model.

## Special days

`GET /api/ui/occasions`:

```json
{
  "today": "2026-12-13",
  "preview": null,
  "scenes": [{"id": "advent", "title": "Adventslys"}, {"id": "birthday", "title": "Bursdagskake"}],
  "albums": ["Christmas", "Emma"],
  "occasions": [
    {"id": "advent3", "name": "3. søndag i advent", "rule": "advent:3", "scene": "advent", "album": null,
     "enabled": true, "builtin": true, "born": null, "next": "2026-12-13", "age": null, "showing": true,
     "scene_state": "ready", "scene_error": null},
    {"id": "o3fa9c1b2d4", "name": "Emma", "rule": "03-02", "scene": "birthday", "album": "Emma",
     "enabled": true, "builtin": false, "born": 2017, "next": "2027-03-02", "age": 10, "showing": false,
     "scene_state": "later", "scene_error": null}
  ]
}
```

- Sorted by the next date. `rule`: `MM-DD`, `easter±N`, `advent:N` or `sunday:M:N` (the Nth Sunday of month M).
- `scene_state` (`null` without a scene): `later` (made `MAKE_AHEAD_DAYS` = 6 days before), `waiting`, `making`,
  `ready`, `failed` (then `scene_error` says why).
- `preview`: `{"id": …, "until": <unix time>}` while one is shown for a test.

Changes, each returning the same as `GET`:

- `POST /api/ui/occasions` (201): `{"name", "rule", "scene"?, "album"?, "born"?}`: one's own day.
- `PUT /api/ui/occasions/{id}`: any of `name`, `rule`, `scene`, `album`, `enabled`, `born`; built-in days take
  only `scene`, `album`, `enabled`. `null` clears scene or album.
- `DELETE /api/ui/occasions/{id}`: one's own only (409 for built-in days: switch them off).
- `POST /api/ui/occasions/{id}/preview`: shows that day on the frame now, for 15 minutes, as if it were its day.
  `DELETE /api/ui/occasions-preview` stops it.

422: a bad name, date, scene or year of birth; 404: no such day.
