# For boards: the picture and the time to sleep

Any board that can make an HTTP request can be an e-ink frame of ChairFrame. It wakes, asks for its picture, draws it
exactly as it comes and sleeps for as long as the answer says. There is nothing to set up in the server first: a board
it has not seen appears on the **Devices** page by itself. Everything is plain HTTP on the home network, with no login.

Screens that run TRMNL's firmware use TRMNL's own protocol instead ([`web-api.md`](web-api.md#trmnl-type-screens)).

## Asking

```
GET http://192.168.1.13:8090/api/page?device=kitchen-a1b2c3&size=800x480&inks=six&battery=80&why=timer&slept=86123
If-None-Match: "3f1c0a…"
```

| | |
|---|---|
| `device` | Required. The board's own id, always the same: 1 to 40 of `a`–`z`, `0`–`9` and `-`, not starting with `-`. End it with part of the MAC address, so that two boards are not the same |
| `size` | Required. The panel's own width and height in pixels, as the board draws it: at least 100 a side, and at most 4 million pixels |
| `inks` | `six` (black, white, yellow, red, blue, green; the default), `bw` or `grey4` |
| `name` | What people see on the Devices page until they change it. The id when left out |
| `battery` | Percent, 0 to 100 |
| `ppi` | Pixels per inch, 50 to 600, if it is known. Otherwise the server guesses from the size |
| `why` | `timer` when the board woke because its time was up, `button` when someone woke it, `power` after a restart |
| `slept` | The `X-Sleep-Seconds` it was last told and slept for. Only with `why=timer`: from this the server learns how wrong the board's clock is, and asks for a little more or less |
| `If-None-Match` | A header: the `ETag` of the picture that **is on the panel**, with its quotes. Keep it only after the panel was drawn. Left out: the picture is always sent |

## The answer

Every answer has `X-Sleep-Seconds`: sleep this long, then ask again. It is a whole number, 60 to 99000.

| Status | |
|---|---|
| 200 | `Content-Type: image/png`, `Content-Length`, and an `ETag` (at most 40 characters). Draw it, then keep the `ETag` |
| 304 | No body. The panel already shows the right picture: do **not** refresh it, just sleep |
| 409 | The id belongs to a frame of another type, or too many new devices wait on the Devices page. The body says which, for people: `{"detail": "…"}` |
| 422 | Something in the address is wrong. The body says what |
| 503 | Nothing to show yet: there is nothing, or it is still being made. Keep what is on the panel |

`X-Page-Day: 2026-12-29` comes with a morning page: the day it is for.

**No answer at all**, or one without `X-Sleep-Seconds`: keep the picture and try again after 10 minutes, then 30, then
every hour. The page says which day it is for, so an old one is not mistaken for a new one.

The server answers within 10 seconds. It never redirects, compresses or uses chunks.

## The PNG

- Exactly `size`, whichever way the frame hangs: when people choose an upright frame on a lying panel, the server has
  turned the page (its top is at the panel's right edge). The board never turns or scales anything.
- Smaller than 1.5 MiB (1,572,864 bytes). At 1200×1600 in six inks it is at most 631 kB, at 800×480 126 kB.
- Not interlaced, without transparency, and with only the panel's inks: nothing to dither.
- `six`: 4 bits per pixel with a palette of 7. The palette's numbers are the ones a Spectra 6 panel uses itself, so an
  unpacked row can go to the panel as it is, two pixels per byte with the left one in the high half:
  0 black, 1 white, 2 yellow, 3 red, 5 blue, 6 green. Number 4 is not used.
- `bw`: 1 bit per pixel, greyscale. 1 is white.
- `grey4`: 2 bits per pixel, greyscale. 0 black, 1 dark, 2 light, 3 white.

The exact colours in the palette are `#000000`, `#FFFFFF`, `#FFFF00`, `#FF0000`, `#0000FF` and `#00FF00`.

## The same as JSON

For a program that would rather have it that way. The same address with `.json`, the same parameters, and `page=` for
the `ETag` without its quotes:

```
GET /api/page.json?device=kitchen-a1b2c3&size=800x480&inks=six&page=3f1c0a…
```

```json
{"new": true, "page": "3f1c0a…", "image_url": "http://192.168.1.13:8090/media/page/3f1c0a….png",
 "sleep_seconds": 86123, "day": "2026-12-29"}
```

`new` is false when the panel already shows it (`image_url` is there all the same). `page` and `image_url` are `null`
when there is nothing to show. `day` is `null` for anything but a morning page.

## When it wakes

With the [morning page](morning-page.md) on, `X-Sleep-Seconds` ends at the time the page changes, 05:30 unless people
chose another. A board that wakes up to an hour early gets the new day's page at once, and is told to sleep until the
next day. So there is one wake and one refresh a day, also when the board's clock is a few percent wrong. Woken with a
button in between it gets 304, unless someone pressed **Show now**.

With the morning page off, the frame shows pictures from its albums, 6 hours each unless people choose otherwise.
