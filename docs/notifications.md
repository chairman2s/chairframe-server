# Notifications

Home Assistant (or anything with the key) posts a **notification**. The frame shows it over the art on
screen: a dark band over the bottom third with the title and the message. When its time is up, the art comes
back with the display time it had left; the cycle does not move.

There is one API for all frames: `?device=<id>` says which one it is for, and each type of device shows it its own way or
says why it cannot.

| Type | How |
|---|---|
| EO1 | The server draws the text into a still of the art, 1080×1920 |
| LCD frame | The player page ([`play.md`](play.md)) draws the text; the art behind it plays on. A tap closes it |
| E-ink frame | Not supported: it changes too slowly |

In the code, a type has either a `Notifier` in `notifiers.py` or a reason in `features.py`, never both or neither.
`GET /api/ui/devices` tells them apart: `cannot.notifications` is the reason.

## Turning them on

Set `NOTIFY_KEY` on the server to a long random string (for example `openssl rand -hex 24`). Without it, the
endpoints below answer 503.

Optionally set `FRAME_TOKEN` to the frame's access code (see below) and `FRAME_ADDRESS` to
its IP address (192.168.1.41; give it a DHCP reservation). The code is sent only to that address, never to
whatever device polled last. With both, the server tells the frame to look at once, so a notification shows
within a second or two. Without them, it shows at the frame's next poll (within 10 s).

The frame's access code is its password for its control page. Unless `eo1.txt` sets `token=`, the frame
makes a random one at its first start and keeps it on its boot partition; the QR code it shows (hold its
button for 4 s) carries it. To read it, run this in your own terminal:

```sh
ssh eo1@192.168.1.41 'sudo sed -n "s/^token=//p" /etc/eo1/eo1.conf'
```

## How it behaves

- **Waiting while the screen sleeps.** A sleeping frame does not poll, so a notification waits and starts when
  the screen comes on, with its full time. On an LCD frame it also waits while the dashboard or a page from Home Assistant
  covers the pictures.
- **Queue.** One shows at a time; up to 5 more wait. A sixth is refused (429). Urgent ones go ahead of the
  others in the queue.
- **Replacing.** A post with the `tag` of one that is waiting or showing replaces it in place. A showing one
  keeps its time and gets the new text ("Washer: 9 min left").
- **Clearing.** `DELETE` by tag, or all at once. On the frame, next or previous dismisses the one showing (and
  leaves the art where it was).
- **Not kept.** A server restart forgets them.
- **Urgent ones wake a dark screen**, on the EO1 only (needs `FRAME_TOKEN` and `FRAME_ADDRESS`, and the agent patch from
  `frame/build.py`). The server asks the frame's agent to light the screen for as long as the notification (and
  any ahead of it) needs. Then the frame goes dark again if it still should be: switched off by hand, or inside
  a sleep window. A window that ended meanwhile leaves it on, and a hand on the screen in between wins. It is
  not an "off by hand", so the next scheduled morning comes as usual.
- **Pictures.** A notification can carry a picture (a doorbell snapshot): it is shown instead of the art,
  fitted like the art (one of another shape than the frame gets a blurred fill at the sides), with the band only when there
  is a title or a message.

## API

Every call needs `Authorization: Bearer <NOTIFY_KEY>`, and takes `?device=<id>` (the ids are in `GET /api/ui/devices`).
Without it, a post is for the EO1, and a `DELETE` clears on every frame. 404: no such device; 409: its type cannot show
notifications (`detail` says why).

### `POST /api/notify`

```json
{"title": "Someone is at the door", "message": "Front door, 18:42", "seconds": 60, "urgent": false, "tag": "door"}
```

| Field | | |
|---|---|---|
| `message` | required without a picture | Up to 1000 characters. It is cut with … when it does not fit the band. |
| `title` | optional | Up to 200 characters; at most two lines on the frame. |
| `seconds` | `60` | How long it shows: 5 to 3600. |
| `urgent` | `false` | Ahead of the others in the queue, and wakes a dark screen. |
| `tag` | made up | Up to 100 characters, to replace or clear it later. |
| `picture` | none | A JPEG or PNG, base64, up to 10 MB: shown instead of the art. |

Answers `{"tag": "door", "place": 1}`: `place` 0 means it replaced the one showing; 1 is next in line; `null`: switched off
for that frame in the web UI.

### `DELETE /api/notify/{tag}` and `DELETE /api/notify`

Clear one, or all. Answers `{"cleared": 1}`.

## From Home Assistant (until the integration exists)

`configuration.yaml`:

```yaml
rest_command:
  eo1_notify:
    url: http://192.168.1.13:8090/api/notify
    method: post
    headers:
      authorization: !secret eo1_notify_auth    # "Bearer <NOTIFY_KEY>" in secrets.yaml
    content_type: application/json
    payload: >-
      {"title": {{ title | default('') | tojson }}, "message": {{ message | tojson }},
       "seconds": {{ seconds | default(60) }}, "urgent": {{ urgent | default(false) | tojson }},
       "tag": {{ tag | default('') | tojson }}}
  eo1_clear:
    url: http://192.168.1.13:8090/api/notify/{{ tag }}
    method: delete
    headers:
      authorization: !secret eo1_notify_auth
```

In an automation:

```yaml
action: rest_command.eo1_notify
data:
  title: Washing machine
  message: Done. Time to hang it up.
  seconds: 120
  tag: washer
```

Or from a shell: `curl -H "Authorization: Bearer $KEY" -d '{"message":"hi"}' -H 'Content-Type: application/json' http://192.168.1.13:8090/api/notify`

## The weather picture

`POST /api/weather` (the same key) takes the numbers and draws the picture (`weathercard.py`), then queues it
like a notification with a picture. Home Assistant's `chairframe.show_weather` fills it in from a weather entity.
It is drawn in the frame's shape: tall on a portrait frame, and on a landscape frame (1920×1200) with the weather
now on the left and the next hours and days on the right.

| Field | Default | |
|---|---|---|
| `condition`, `temperature`, `now` | required | Home Assistant's condition (`partlycloudy`, `rainy`, ...), °, local time with its offset. |
| `location` | empty | Shown at the top. |
| `daytime` | true | Night colours and a moon when false. |
| `high`, `low`, `wind_speed`, `wind_unit` | none, `m/s` | Today's. |
| `hours` | empty | Up to 8 shown: `time`, `condition`, `temperature`, `precipitation`, `daytime`. |
| `days` | empty | Up to 5 shown: `time`, `condition`, `high`, `low`, `precipitation`. |
| `seconds`, `urgent`, `tag` | 120, false, `weather` | As for notifications. |

`PUT /api/weather` takes the same body, but only for the clock and weather on the player page ([`play.md`](play.md)):
nothing is queued. `POST` updates that too.

## The sky

`POST /api/sky` (the same key) draws the sky as seen from a place right now (`skycard.py`) and queues it like the
weather. Nothing is fetched: the stars are in the package, the rest is computed. Home Assistant's
`chairframe.show_sky` fills in the home's position and the time. On a landscape frame it is a wider window, lower in
the sky, with more of the horizon.

| Field | Default | |
|---|---|---|
| `latitude`, `longitude`, `now` | required | Degrees; local time with its offset. |
| `direction` | `south` | `north`, `east`, `south` or `west`. |
| `location` | empty | Shown below the sky. |
| `seconds`, `urgent`, `tag` | 120, false, `sky` | As for notifications. |
