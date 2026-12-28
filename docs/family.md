# The family calendar

A week on the wall with a colour for each person, chores with stars, dinners, shopping lists, and two-way sync with
Google, Outlook and Apple calendars. Everything runs on the home server. Nothing depends on a service we would have to run.

This file is the contract between the parts. Where the code and this file disagree, fix one of them in the same change.

## Parts

| Part | Where |
|---|---|
| Records, edits and their order | `family/store.py` |
| Repeating events and time zones | `family/recur.py` |
| What the pages read (`/view`) | `family/view.py` |
| The merge with other calendars | `family/sync.py` |
| One file per service | `family/caldav.py`, `family/google.py`, `family/outlook.py` |
| Who may open it | `family/access.py` |
| HTTP | `family/api.py`: `router(...)`, included by `app.py` |
| Reading a school note | `family/ocr.py` (picture → text), `static/family/notes.js` (text → dates) |
| The e-ink page | `family/eink.py` |
| The pages | `static/family/` |

The database is one SQLite file, `DATA_DIR/family.sqlite3`. Only the standard library's `sqlite3`.

## Records

A record is `(coll, key, fields)`; `key` matches `^[A-Za-z0-9_@.:-]{1,120}$`. Clients make their own keys, so sending an
edit twice never makes two records. Unknown fields are kept. Times are the household's local time, without an offset.

| `coll` | Key | Fields |
|---|---|---|
| `people` | made up | `name`, `color` (`#rrggbb`), `order`, `child` (bool) |
| `events` | made up | `title`, `start`, `end` (`YYYY-MM-DDTHH:MM`, or `YYYY-MM-DD` for all day, `end` exclusive), `all_day`, `tz` (IANA; empty for all day), `location`, `notes`, `rrule` (RFC 5545 value without `RRULE:`, or empty), `people` (list of keys) |
| `overrides` | `<event key>@<YYYY-MM-DD>` | one date of a repeating event: any of the event's fields except `rrule`, `tz`; or `cancelled`: true |
| `chores` | made up | `title`, `person` (key, or empty: anyone), `days` (list of 0..6, Monday is 0; empty: every day), `stars`, `order`, `from`, `until` |
| `done` | `<chore key>@<YYYY-MM-DD>` | `person`, `stars`, `at` (Unix seconds) |
| `rewards` | made up | `title`, `cost`, `person` (or empty) |
| `spent` | made up | `reward`, `title`, `cost`, `person`, `at` |
| `meals` | `YYYY-MM-DD` | `title`, `notes`, `shopping` (list of texts) |
| `lists` | made up | `title`, `order` |
| `items` | made up | `list`, `text`, `done`, `order` |
| `settings` | `family` | `name`, `tz`, `lang` (`en`, `nb`), `week_start` (0 Monday, 6 Sunday) |

**An override is known by the date the occurrence had in the pattern, in the event's own time zone**, not by its time. Rules are daily or coarser,
so a day holds at most one occurrence, and moving the whole series to another time of day leaves every single-date change
in place. An override whose date the pattern no longer has is dormant: kept, not shown, not synced.

## Edits

`POST /api/family/ops`

```json
{"client": "wall-3f2a", "ops": [
  {"id": "k3j9…", "coll": "events", "key": "e1", "set": {"title": "Football"}, "base": 412},
  {"id": "k3ja…", "coll": "items", "key": "i7", "delete": true, "base": 412},
  {"id": "k3jb…", "coll": "events", "key": "e1", "split": "2027-01-14", "to": "e9", "set": {"start": "2027-01-14T18:00"}, "base": 412}
]}
```

→ `{"rev": 415, "results": [{"id": "k3j9…", "rev": 413}, …]}`. An op that cannot be applied gives `{"id", "error"}` and the others still count.

- The server's order decides. An op's `id` is remembered, so a repeated one does nothing and gives its first answer.
- `set` changes only the fields it names. Two people changing different fields both get their way; for the same field the
  last to reach the server wins.
- `base` is the revision the client had seen. **An edit beats a delete that did not know of it:** deleting a record that has changed since `base` does nothing;
  editing a deleted record brings it back.
- `split` is "this and all later dates": the series ends before that date, and `to` is a new event from it on, with `set` on top.
  Overrides from that date on follow to the new event.
  With `"delete": true` instead of `set` and `to`, the series just ends there. When `split` is the first date, the whole event is meant.
- `"occurrence": "2027-01-14"` beside `set` on an event is "all dates", said from one of them: `start` and `end` in `set` are what that occurrence
  becomes, in the household's zone. The server moves the series' own first date just as far, and gives it the new time of day and length. A move to
  another weekday moves the days in `BYDAY` along, and `BYMONTHDAY` for a monthly one; overrides and `UNTIL` move with it.
- Deleting an event deletes its overrides.

`GET /api/family/rev` → `{"rev": 415, "page": "<version of the page>"}`. Cheap; pages ask every 3 s. With `?after=415&wait=25` it
answers as soon as there is something newer, or after 25 s.

## What the pages read

`GET /api/family/view?from=2026-12-28&to=2027-01-04` (`to` exclusive, at most 62 days):

```json
{
  "rev": 415, "now": "2026-12-28T14:03", "today": "2026-12-28",
  "settings": {"name": "", "tz": "Europe/Oslo", "lang": "en", "week_start": 0},
  "people": [{"key": "p1", "name": "Ida", "color": "#d6336c", "child": false, "stars": 0}],
  "events": [{"id": "e1@2026-12-29", "event": "e1", "date": "2026-12-29", "repeats": true, "rrule": "FREQ=WEEKLY", "changed": false,
              "title": "Football", "start": "2026-12-29T17:00", "end": "2026-12-29T18:30", "all_day": false,
              "location": "", "notes": "", "people": ["p2"]}],
  "chores": [{"key": "c1", "title": "Feed the cat", "person": "p2", "days": [], "stars": 1, "done": {"2026-12-28": "p2"}}],
  "rewards": [{"key": "r1", "title": "Film night", "cost": 10, "person": ""}],
  "meals": {"2026-12-28": {"title": "Fish soup", "notes": "", "shopping": []}},
  "lists": [{"key": "l1", "title": "Groceries", "items": [{"key": "i1", "text": "Milk", "done": false}]}],
  "accounts": [{"key": "a1", "service": "apple", "name": "Family", "state": "ok", "synced_at": 1798466400.0, "problem": ""}]
}
```

`events` are occurrences, sorted by start; `start` and `end` are in the household's time zone whatever the event's own is. For a
single event `id` and `event` are the same and `date` is `null`. `stars` is what a person has earned and not spent.

## Sync

Each linked calendar holds the whole family calendar (`mirror`), or only shares its own events with the wall. The server is the hub: every
service is merged with the hub, never with another service.

- **A three-way merge.** For each event in each linked calendar the server keeps the *shadow*: what both sides agreed on last.
  Field by field: changed on one side only → that side; on both → the hub's value if it was changed after the service's `updated` time, else the service's.
- **Never doubled.** The event's key travels with it (Google: the event id and `extendedProperties.private`; Graph: `transactionId` and an extended property;
  CalDAV: the UID and file name). A create whose answer was lost finds itself again. Events with the same iCalendar UID are one.
- **Never lost.** Every write is conditional (`If-Match`); on 412 it reads, merges and tries again. A delete on one side against an edit on the other: the edit wins.
- **A lost sync token** (410) reads everything again and compares with the shadow. It never takes an empty answer for "all deleted" without the service saying so.
- What a service cannot hold (`people`, or a rule Outlook has no form for) stays in the hub, and the account's `problem` says so in words.

```python
class Service(Protocol):
    """One linked calendar. All methods may raise ServiceDown (try later), Denied (the person must log in again)."""

    def changes(self, token: str | None) -> Changes: ...
        # Changes(items: list[Remote], token: str, full: bool); full: items is everything there is
    def get(self, remote_id: str) -> Remote | None: ...
    def create(self, key: str, series: Series) -> Remote: ...    # the same key again returns the first one
    def update(self, remote: Remote, series: Series) -> Remote: ...  # raises Changed when remote.etag is old
    def delete(self, remote: Remote) -> None: ...                # raises Changed; gone already is fine
    def fits(self, series: Series) -> str | None: ...            # why this service cannot hold it; None: it can

# Series: the canonical form both sides are compared in.
#   fields: title, start, end, all_day, tz, location, notes, rrule
#   overrides: {"2026-12-29": {"cancelled": True} | {any of title, start, end, location, notes}}
# Remote: remote_id, etag, key | None, uid, updated (Unix seconds), deleted, series | None, raw (kept as is)
```

`raw` lets an adapter write back what it does not understand (alarms, guests, attachments) unchanged.

## Who may open it

A calendar says when a house is empty, so the family pages are not open to everyone on the network. The photos are, as before.

- The first screen or phone to open `/family` sets the family up and is let in.
- Others come in with a link, `/family/join/<code>`, which every wall shows as a QR code (**Phone**). A code works for 10 minutes. The phone then has a cookie of
  its own (`HttpOnly`, `SameSite=Lax`), which any phone can take away in the settings.
- Everything under `/api/family/` answers 401 without it, except `GET /api/family/hello` → `{"set_up": true, "known": false}`.
- Frames (`?device=<id>`) are let in from the web UI or by scanning the code they show.
- `FAMILY_OPEN=1` switches this off.

## The pages

| Address | For |
|---|---|
| `/family` | Picks the page for this screen; `?screen=wall`, `phone`, `tv`, `eink` chooses, and is remembered |
| wall | Touch, landscape or portrait, from 1024×600 |
| phone | Everything can be done here |
| tv | Large type. Left and right change the day, up and down the event, OK opens, Back closes |
| eink | Today and the week, no scrolling. It always says when it was made |

They are plain ES5 and CSS that Chrome 58 (Android 8) knows: no flex `gap`, `clamp()`, `inset` or `aspect-ratio`. All talk to the server through
one function in `static/family/api.js`, `Family.request(method, path, body, callback(status, json))`, so the demo page puts a pretend server
in its place and runs the same files.

Edits go into an outbox in `localStorage` first, and leave it when the server has answered. With the server away a page shows what it had, and says so.

## A school note

1. The phone sends the photo: `POST /api/family/notes` (the JPEG as the body) → `{"text": "…", "lines": [{"text", "x", "y", "w", "h", "conf"}]}`. Tesseract, on the
   home server; the photo is not kept.
2. `Notes.read(text, {today: "2026-12-28", lang: "nb"})` in `notes.js` → `[{title, start, end, all_day, line, sure, why}]`.
3. **The person sees each date beside the line it came from and confirms it. Nothing is saved before that**, however sure the reader is.
