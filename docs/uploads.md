# Adding photos

Photos and videos can be sent to the server over the network: from a phone, or by a program such as a photo manager that
cannot reach the library's folder.

They are kept in the server's own data folder, `<DATA_DIR>/uploads/<album>/` (on the ZimaCube
`/DATA/AppData/eo1bian-server/uploads/`). The library stays read-only: nothing that is sent here can change or delete a file in
it. An album can have files from both. **Back the folder up** if the photos are nowhere else: they go when the app's data is
deleted.

## From a phone

1. Show the QR code on a frame: **Added photos → Show QR code** in the web UI, or the frame's **Show QR code** button in Home
   Assistant. It shows for 5 minutes; a tap or Next takes it away. The EO1 and LCD frames can show it, E-ink frames cannot.
2. Scan it with the phone's camera. The phone must be on the same network as the server.
3. Pick an album, or make a new one, and choose the photos. The page is in Norwegian on a Norwegian phone, otherwise English.

### For a party: one album

Choose the album under **Album for the QR code**, or make a new one such as Party. Its name then shows beside the code, and
the guests only choose photos: the code adds to that album and no other, and it works for 12 hours. In Home Assistant:

```yaml
action: chairframe.show_qr_code
data:
  device: landscape
  album: Party
  seconds: 1800
```

The album plays like any other, so new photos join the ones on the frames. To see only the party's, switch the other albums
off.

### What the code can do

The QR code holds the server's address and a random code. The code works for an hour (12 for one album), and can only list the
albums, make one and add photos: not replace, see or delete any. One for an album can only add to that album. Anyone who sees
the code can use it. A restart of the server ends all codes.

The address is the one the frame itself uses, or the one the web UI was opened with; one with an IP address goes first.

**Added photos** in the web UI shows everything that was sent and can delete it.

## From a program

With `Authorization: Bearer <NOTIFY_KEY>`, the same key as for notifications. `{album}` and `{name}` are URL-encoded.

| Request | |
|---|---|
| `GET /api/albums` | `{"albums": [{"name": "Trips", "occasion": null}], "only": null}`: also the library's. `occasion`: the special day it belongs to |
| `POST /api/albums` | `{"name": "Trips"}` → 201 `{"name": "Trips", "new": true}`. 200 when it is there, whatever its upper and lower case |
| `PUT /api/albums/{album}/photos/{name}` | The body is the file itself. Takes the place of the one sent under this name before |
| `POST /api/albums/{album}/photos?name=` | The same, but a name that is taken gets a number: `image (2).jpg` |
| `GET /api/albums/{album}/photos` | `{"photos": […]}`: what was sent to this album. Not the library's files |
| `DELETE /api/albums/{album}/photos/{name}` | `{"deleted": true}`; `false` when it is not one that was sent |

```sh
curl -H "Authorization: Bearer $KEY" -T sea.jpg http://192.168.1.13:8090/api/albums/Trips/photos/sea.jpg
```

Answers 201, or 200 with `"unchanged": true` when exactly this file is there already:

```json
{"id": "3f1c…", "album": "Trips", "name": "sea.jpg", "title": "sea", "own_title": null, "shape": null, "size": 812345,
 "sha256": "9b74…", "status": "waiting", "detail": null, "kind": "picture", "orientation": "portrait", "preview": null,
 "frames": [{"id": "eo1", "name": "EO1"}], "unchanged": false}
```

- `status`: `waiting` while the server converts it, then `ready`, or `rejected` with the reason in `detail`.
- `frames`: the ones that can play it: of its shape, and with the album switched on. Empty is not an error.
- `sha256` is of the file as it was sent. Compare it to send only what is new or changed.
- `title`: what the frames call it. `own_title` and `shape`: what it was sent with, or `null` (below).

### For one shape of frame, and a title of its own

`PUT` and `POST` take two optional query parameters:

- `shape=9x16`: the file is for frames of this shape (two whole numbers from 1 to 100 that are not equal). It plays only
  on a screen whose width ÷ height is within 2% of it: 9x16 on the EO1 (1080×1920), 3x4 on a 1200×1600 e-ink frame,
  16x10 on a 1280×800 screen. A file without a shape plays on every frame of its orientation. A shape no frame has is
  kept and plays nowhere until one turns up; `frames` is then empty. So one photo can be sent once per shape, each cut
  for its frames, and no frame shows a cut meant for another.
- `title=Sunset`: what the frames call it, at most 200 characters, instead of the name.

A `PUT` says everything about the file: without `shape` or `title`, it has none, even when the file is the same as
before. A `POST` of a file that is there already keeps what it had, unless it sends a shape or a title. Which sizes the
frames have: `width` and `height` in `GET /api/ui/devices`. Whether a server can do this: `GET /api/ui/info`
([`web-api.md`](web-api.md#get-apiuiinfo)) lists `shape` and `title`.

| Error | |
|---|---|
| 401 | Wrong or missing key |
| 404 | No such album: create it first, so a typing mistake does not make one |
| 413 | Bigger than `MAX_UPLOAD_MB` (500) |
| 422 | A bad name, shape or title, or a file that cannot play: `square`, `too long` (videos over a minute), unreadable, an unknown ending |
| 503 | The server has no `NOTIFY_KEY` |
| 507 | The server's disk is nearly full: it keeps 1 GB free |

Names: up to 60 characters for an album and 180 for a photo, not starting with `.` or `~`, and without `/ \ : * ? " < > |`. The
photo's name without its ending is its title on the frame, unless it was sent with a `title`.

Which files play on which frame, and what they are converted to: [`play.md`](play.md) and [`agent-guide.md`](agent-guide.md).

## The web UI's own

No key, like the rest of the web UI ([`web-api.md`](web-api.md)).

- `POST /api/ui/devices/{id}/qr`: shows the code on this frame. `{"seconds": 300, "album": null}`; 409 when it cannot, with the
  reason. The body may have `album` (the code is only for this one, which is made when it is not there) and `seconds` (5 to 3600).
  `add_photos` in the list of devices says which can.
- `GET /api/ui/albums`: as `GET /api/albums`.
- `POST /api/ui/add-code`: `{"url": "/add#…"}`, the page for phones with a new code.
- `GET /api/ui/uploads`: everything that was sent, as above. `DELETE /api/ui/uploads/{id}`: deletes one; answers the rest.
