# The family calendar, round two: more of what a family needs

An addition to the contract in [`family.md`](family.md); the same rules hold (plain ES5 for Chrome 58, every edit an op, both languages, nothing depends on a
service we run, works without internet). Where a feature is built, this file says what it does; change both together.

## Records

| `coll` | Key | Fields |
|---|---|---|
| `people` | | also `birthday`: `YYYY-MM-DD`, or `--MM-DD` when the year is not known |
| `events` | | also `remind`: minutes before the start, a list of up to 5 (0..40320; all day: counted from 09:00 on the first day); `countdown`: bool. Neither is synced: they stay in the hub, and an override may have its own `remind` and `countdown` |
| `chores` | | also `every`: weeks between (1..8), counted from the week of `from`; `turns`: people keys who take it in turn, a week each, counted the same way (then `person` is ignored): with `every` 2 the next one has the next week it is due, not every week in between. Someone who is gone is left out. A week begins on the household's `week_start`; without `from`, weeks are counted from that of 2001-01-01; `part`: `""`, `morning`, `afternoon`, `evening` |
| `recipes` | made up | `title`, `servings`, `ingredients` (list of texts; the same one may be there twice), `steps` (text), `link` (http, https) |
| `meals` | `YYYY-MM-DD` | also `recipe`: a recipe's key |
| `items` | | also `person`, `due` (`YYYY-MM-DD`), `shelf` (a key from `shelves.js`, when a person has moved it) |
| `messages` | made up | `text` (up to 280), `person` (from, or empty), `until` (`YYYY-MM-DD`, last day shown; default a week) |
| `feeds` | made up | `name`, `url` (http, https; `webcal:` is kept as `https:`), `color`, `person`: a calendar by link, read only. Without `name` it has the calendar's own |
| `settings` | `family` | also `holidays`: `NO`, `SE`, `DK`, `GB`, `US` or `""`; `place`: `{name, lat, lon}` or null: weather is off without it (rounded to two decimals); `dark`: `auto` (default: by the sun or 21–07), `on`, `off` |

## `/view` also gives

- `days`: `{"2026-12-25": {"holiday": ["Christmas Day"], "birthdays": [{"person", "name", "age"}], "weather": {"icon", "max", "min", "rain"}}}`; only days that have something.
  `age` is null when the year is not known. Someone born on 29 February has their day on the 28th in other years. `max` and `min` are whole °C, `rain` mm. `icon`: `sun`, `partly`, `cloud`, `fog`, `rain`, `sleet`, `snow`, `thunder`.
- `countdowns`: the next 5 events with `countdown` from today on: `[{"event", "title", "date", "days", "people"}]`; not bound by `from` and `to`. Of a series the next date.
- a chore's `who`: `{"<date>": "<person key>"}` for each date it is due in the range; `""` is anyone. The pages show a chore on exactly these dates.
- `recipes`: `[{"key", "title"}]`; `messages` that are still current, the newest first: `[{"key", "text", "person", "until", "at"}]`; `feeds`: `[{"key", "name", "color", "person", "state", "read_at", "problem"}]`, never the `url`
  (such a link often is the only key to a calendar).
- events from a feed: `"feed": "<key>"`, `event` empty, `id` `f:<feed>:<hash>@<date>`. They cannot be edited. Every other event has `feed` empty.
- the new fields where the old ones are: `remind` (a list) and `countdown` of each event (of that date), `birthday` of people, `every`, `turns` and `part` of chores, `recipe` of
  meals, `person`, `due` and `shelf` of items, and `holidays`, `place` and `dark` in `settings`. What is not set is `""`, `[]`, `false`, `1` (`every`) or `null` (`place`).
- a feed's `state`: `new` (not read yet), `ok`, or `away`: `problem` says why, and what is shown is from `read_at` (null: never read).

New weather and changes in a feed give a new `rev` too, so that pages need not ask for them.

## Requests, under `/api/family`

| | |
|---|---|
| `GET /recipes/<key>` | all its fields and `key`; 404 when there is none |
| `GET /search?q=` | `{"events": [occurrence…], "recipes": […], "items": [{"key", "list", "title", "text", "done"}]}`: words, or parts of them, in title, place and notes (recipes: title and ingredients; an item's `title` is its list's), any order; å = a only when nothing else is found. Events in feeds too. For a repeating event the next occurrence, else the last. What is to come first. At most 30 of each |
| `GET /places?q=` | `{"places": [{"name", "region", "lat", "lon"}]}` from Open-Meteo; only when a person searches. 503: no answer from there |
| `GET /history?before=&limit=50` | `{"entries": [{"rev", "at", "by", "coll", "key", "what", "title", "fields"}]}`, newest first; `before`: a `rev`, for the next page; `limit` up to 200. See [History](#history) |
| `POST /history/restore` `{rev}` | → `{"ok", "rev"}`: puts what that edit changed back as it was before it. 404: not remembered any more; 409: it cannot be taken back, `detail` says why |
| `GET /backup` | the calendar as one file (JSON) to download |
| `POST /backup` | that file as the body (`application/json`): everything becomes as in it → `{"ok", "rev", "feeds_left_out", "accounts"}`. 422: not a file we can use; 503: try again. After either nothing has changed. See [Backup](#backup) |
| `GET /reminders` | `{"reminders": [{"at", "id", "title", "start", "people", "key", "minutes", "location"}]}`: the next 24 hours, and the last 10 minutes for one who was away. See [Reminders](#reminders) |

## What it does

- **Reminders** ([more](#reminders)) come on the walls (a strip on the page until touched or over, and, where that is turned on, through the notification queue on frames that show pictures) and, with Home Assistant, as the event
  `chairframe_reminder`, so that a phone can be told. A restart never repeats or drops one that is under 10 minutes late.
- **Holidays** are worked out, not fetched, so they are right for any year without internet. The names are in the household's language.
  Only days that are holidays by law: not the eves. `GB` is England and Wales, with substitute days and the single extra days up to 2023; one decided later must be added in
  `holidays.py`. `US` is the federal days, and the day each is observed on.
- **Weather** is Open-Meteo's, asked every hour, for the chosen place rounded to two decimals. No answer: again after 5 min, doubling to an hour. Older than 12 hours: not shown.
  Their data is [CC BY 4.0](https://open-meteo.com/en/licence): they ask for a link, "Weather data by Open-Meteo.com", where it is shown. Free for non-commercial use only.
- **Feeds** are read every 30 min, each on its own, so that one that hangs holds up no other, with `If-None-Match`; http and https, at most 5 MB, 5 redirects, never an address in the home itself unless a person typed that very address. The last
  good copy is shown while the source is away; it is asked again after 5 min, doubling to 30.
  Typing `http://nas.local:8080/…` or `http://192.168.1.5/…` allows that host and port, and nothing else at home, redirects included. A name on the internet that points into the home
  is refused. The check is on the address connected to (`feeds.Guard`), so a name cannot change its answer in between; proxies set in the environment are not used.
  The copies are in `DATA_DIR/family-feeds/`, readable for the server only.
- **Shopping lists** group by shelf (`shelves.js`, words in both languages), and offer what was bought before. **Meals** offer earlier dinners.
- **Home Assistant** has a calendar (read and write), a to-do list for each list, and a sensor for each person's stars, over `/api/family` with a code let in once.

## History

The store writes down every edit, whoever made it: the revision, the time, the device's or the linked calendar's name, and each record it touched before and after.

- An edit is one entry, whatever went along with it: an event with its single dates, a list with its items, both halves of "this and all later dates". The entry is about the
  first of them. `fields` names what a `change` changed. `at` is in Unix seconds.
- A single date that is cancelled is a `delete`; any other change to one is a `change`. `title` is then the event's, unless the date has its own.
- `coll` is `backup`, with an empty `key`, when a backup was put in. That can be taken back too.
- Taking back is an ordinary edit by the device that asks: it reaches the linked calendars and is an entry itself. The record becomes exactly as it was, so later changes to
  it go too (they are entries as well). When a series goes back to other days, its single dates go back with it; else those stay as they are.
- What a date or an item belongs to comes back with it when it is gone. 409 for a series that "this and all later dates" has divided since (its later dates would be there twice:
  undo that first), and for the setup.
- 90 days are kept, at most 100,000 records or 48 MB; the oldest go first, but not by a [clock that is wrong](family.md#when-it-cannot-be-opened). In a database from before there was a history, what was deleted in the last 90 days can be put back.

## Backup

`{"format": "chairframe-family", "version": 1, "made", "rev", "sha256", "records": {coll: {key: fields}}}`; `sha256` is of `records`, with sorted keys.

- Not in it: cookies, passwords, tokens, the linked calendars, the history, and the `url` of feeds. A feed that is known on this server keeps its link. One that is not is left out,
  and `feeds_left_out` has its name: its link must be typed in again.
- Everything is checked before anything is changed. A file that is damaged, something else, or from a newer version (or with a kind of record we do not know) is refused.
  A new `version` is needed only when an older server would misread the file.
- A message that has no `until` gets the day it would have run out, so that it does not begin again. In an older file that is a week after it was made.
- The present is copied to `family-backups/before-backup-<time>.sqlite3` first (the last 5 are kept); without that copy nothing is changed. On a new server, set the calendar up first.
- **Linked calendars** go to `check`, and `accounts` has their names. Until someone has answered, nothing is written to them. `accept`: what is not in the backup is deleted there too, but
  not an event that was changed there since. `restore`: what is there comes back here. Whatever else makes the sync go on (a new login) does as `restore`.

## Reminders

- `minutes` before the start. Whole days are days on the wall clock, so "a day before" is the same time of day when the clocks change in between; the rest is counted as it passes.
- `key` is the same for as long as it is the same reminder: also after a new title, or when "this and all later dates" gives the event another `id`. An event that is moved has a new one.
  **Whoever tells people keeps the keys it has told, and tells each once.** `at` is in Unix seconds; `start` as in `/view`.
- On frames, only those that show photos **and where someone who was let in turned them on** get one in their queue, for 2 minutes: [everyone on the network can read it there](family.md#what-a-guest-sees); a wall that only shows the calendar has the strip. One that waits for a dark screen follows the event: it changes
  with it, and goes when the event is moved, deleted or has begun, or when the next reminder of the same event comes.
- One that is on a frame's screen goes when its event is deleted or moved: at once here, on the frame when it asks next (10 s at most).
- What was shown is written down within a second. Only a power cut in that second can make one come twice.
