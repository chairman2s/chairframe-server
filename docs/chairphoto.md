# Requests from ChairPhoto

ChairPhoto is the house's desktop photo organizer. It will publish photos to ChairFrame through the upload API
(`docs/uploads.md`, "From a program"): you pick photos, an album and one or more frame shapes, crop each shape, and
ChairPhoto uploads one JPEG per shape. This page lists what it needs from the server. S1–S4 are wanted for the first
version, and S5 is for later.

**Status:** S1–S4 are built: [`uploads.md`](uploads.md#for-one-shape-of-frame-and-a-title-of-its-own) and
[`web-api.md`](web-api.md#get-apiuiinfo) describe them as they are. One difference from S3 below: `title` in an upload's
answer stays what the frames call the file, never `null`, as before; the title it was sent with is `own_title`.

Every request is optional for ChairPhoto. It asks `GET /api/ui/info` (S4) what the server can do, and on a server
without a feature it falls back as described under each one. Nothing here changes how phone uploads, the QR code or the
library folder work.

## What ChairPhoto uses as it is

| Call | For |
|---|---|
| `GET /api/ui/devices` | The frames, to offer one crop shape per frame shape |
| `GET /api/albums`, `POST /api/albums` | The album picker and "New album…" |
| `PUT /api/albums/{album}/photos/{name}` | Sending and re-sending a file under the same name |
| `GET /api/albums/{album}/photos` | The `sha256` of each file, to see that a file is still the one ChairPhoto sent before replacing or deleting it |
| `DELETE /api/albums/{album}/photos/{name}` | "Remove from album" in ChairPhoto |

It sends the key as `Authorization: Bearer`, never sends an exactly square picture (`media.py:99-100`), and reads
404, 422 and 507 as described in `docs/uploads.md`. It does not call `/api/ui/rescan` (an upload is picked up at once)
and never calls `/api/frame/*`.

Deleting the last uploaded file of an album works today: only the library folder is kept when it looks empty. Uploads
are kept only when their scan was incomplete (`catalog.py:219-232`). Please keep it that way.

## S1. Every device reports its size and kind of display

`GET /api/ui/devices` gives `screen` only once a frame has reported it, and the EO1 never does (`devices.py:66`,
`view` at `devices.py:359-380`). ChairPhoto needs a size for every device, to work out its shape.

Add to each device in `view()`:

```json
"width": 1080, "height": 1920, "display": "colour"
```

- `width` and `height`: the last reported `screen` when there is one, else the type's usual size (`eo1` 1080×1920,
  the one in `docs/agent-guide.md` "Device types"). `null` only when neither is known.
- `display`: `"eink"` for the `eink` type, else `"colour"`.
- Keep `screen` as it is.

Without S1, ChairPhoto uses `screen`, and for a device without one, the type's size from `agent-guide.md`.

## S2. An upload can be for one shape of frame

Today every file plays on every device of its orientation (`player.py:202-211`). ChairPhoto sends one file per shape,
such as a 9:16 and a 3:4 crop of the same photo into one album. Without S2 the EO1 would play both, the 3:4 one with
filled edges, and the e-ink frame would too.

- `PUT` and `POST …/photos` take an optional `shape=WxH`, for example `shape=9x16`, `3x4` or `16x10`: two whole numbers
  from 1 to 100, not equal. Store it with the file in the uploads index (`.index.json`, now `"album/name" → (size,
  mtime_ns, sha256)` at `uploads.py:116`). That needs a new index format that still reads the old one.
- A file with a shape plays on a device only when the device's width ÷ height is within 2% of the shape's. The other
  rules stay: kind, videos, album on or a special day (`_shows`, `would_play`).
- A file without a shape plays as today, by orientation alone.
- A shape that no device has is accepted. The file is kept and plays nowhere until such a frame turns up. The answer's
  `frames` lists the devices that will play it, as now, and is then empty.
- `GET …/photos` returns each file's `shape` (or `null`).
- A `PUT` without `shape` clears it. Each `PUT` states the whole truth about the file, so the server never has to
  merge.

For your frames today: EO1 1080×1920 is 9:16, the e-ink frame 1200×1600 is 3:4, and Exibel 1280×800 is 16:10. The
Bloomin8 path still crops or blurs to the panel (`bloomin8.py:309-320`). A file of the panel's own shape is simply not
cut.

Without S2, ChairPhoto warns when two ticked shapes have the same orientation, and sends them anyway if asked.

## S3. A title of its own

The title is the file name today (`SourceFile.title`, `models.py:96-99`). ChairPhoto names its files
`Sunset (9x16).jpg`, `Sunset (3x4).jpg`, because names in an album must be unique. That tag should not be what the
frames' page shows.

- `PUT` and `POST …/photos` take an optional `title`, at most 200 characters, stored in the index like `shape`.
- Wherever the server shows a file's title, it uses `title` when there is one, else the file name as now.
- `GET …/photos` returns `title` (or `null`). A `PUT` without `title` clears it.

Without S3, the file name, tag included, is the title.

## S4. What this server can do

A new `GET /api/ui/info`, without the key like the rest of `/api/ui/*`:

```json
{"name": "ChairFrame-Server", "version": "0.1.0", "features": ["sizes", "shape", "title"]}
```

- `features` lists fixed names: `sizes` for S1, `shape` for S2, `title` for S3. Add a name when a feature ships, and
  never rename one.
- A 404 tells ChairPhoto it is an older server that has none of them.

## S5. Later: a caption from the picture's own metadata

ChairPhoto writes into each JPEG:

- always the title (XMP `dc:title`) and the date it was taken (EXIF `DateTimeOriginal`, XMP `photoshop:DateCreated`);
- when the user switched them on, the place (XMP `photoshop:City`, `photoshop:Country`,
  `Iptc4xmpExt:LocationShown`) and the people in it (XMP `Iptc4xmpExt:PersonInImage`).

GPS position and keywords are never written.

The server could read these when it makes the rendition (it reads only EXIF orientation today, `media.py:64-125`)
and offer a caption line per device: title, date, place, people, each switched on or off in the device's settings.
This is not needed for ChairPhoto's first version.
