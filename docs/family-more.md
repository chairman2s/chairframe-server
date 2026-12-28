# The family calendar, round two: more of what a family needs

An addition to the contract in [`family.md`](family.md); the same rules hold (plain ES5 for Chrome 58, every edit an op, both languages, nothing depends on a
service we run, works without internet). Where a feature is built, this file says what it does; change both together.

## Records

| `coll` | Key | Fields |
|---|---|---|
| `people` | | also `birthday`: `YYYY-MM-DD`, or `--MM-DD` when the year is not known |
| `events` | | also `remind`: minutes before the start, a list of up to 5 (0..40320; all day: counted from 09:00 on the first day); `countdown`: bool. Neither is synced: they stay in the hub, and an override may have its own `remind` |
| `chores` | | also `every`: weeks between (1..8), counted from the week of `from`; `turns`: people keys who take it in turn, a week each, counted the same way (then `person` is ignored); `part`: `""`, `morning`, `afternoon`, `evening` |
| `recipes` | made up | `title`, `servings`, `ingredients` (list of texts), `steps` (text), `link` (http, https) |
| `meals` | `YYYY-MM-DD` | also `recipe`: a recipe's key |
| `items` | | also `person`, `due` (`YYYY-MM-DD`), `shelf` (a key from `shelves.js`, when a person has moved it) |
| `messages` | made up | `text` (up to 280), `person` (from, or empty), `until` (`YYYY-MM-DD`, last day shown; default a week) |
| `feeds` | made up | `name`, `url`, `color`, `person`: a calendar by link, read only |
| `settings` | `family` | also `holidays`: `NO`, `SE`, `DK`, `GB`, `US` or `""`; `place`: `{name, lat, lon}` or null: weather is off without it; `dark`: `auto` (default: by the sun or 21–07), `on`, `off` |

## `/view` also gives

- `days`: `{"2026-12-25": {"holiday": ["Christmas Day"], "birthdays": [{"person", "name", "age"}], "weather": {"icon", "max", "min", "rain"}}}`; only days that have something.
  `age` is null when the year is not known. `icon`: `sun`, `partly`, `cloud`, `fog`, `rain`, `sleet`, `snow`, `thunder`.
- `countdowns`: the next 5 events with `countdown` from today on: `[{"event", "title", "date", "days", "people"}]`; not bound by `from` and `to`.
- a chore's `who`: `{"<date>": "<person key>"}` for each date it is due in the range; `""` is anyone. The pages show a chore on exactly these dates.
- `recipes`: `[{"key", "title"}]`; `messages` that are still current; `feeds`: `[{"key", "name", "color", "person", "state", "read_at", "problem"}]`, never the `url`
  (such a link often is the only key to a calendar).
- events from a feed: `"feed": "<key>"`, `event` empty, `id` `f:<feed>:<hash>@<date>`. They cannot be edited. Every other event has `feed` empty.

## Requests, under `/api/family`

| | |
|---|---|
| `GET /recipes/<key>` | all its fields |
| `GET /search?q=` | `{"events": [occurrence…], "recipes": […], "items": […]}`: words in title, place and notes, any order, å = a as a last resort. For a repeating event the next occurrence, else the last. At most 30 |
| `GET /places?q=` | `{"places": [{"name", "region", "lat", "lon"}]}` from Open-Meteo; only when a person searches |
| `GET /history?before=&limit=50` | `{"entries": [{"rev", "at", "by", "coll", "key", "what", "title"}]}`; `by`: the device's name, or the linked calendar's; `what`: `new`, `change`, `delete`. 90 days are kept |
| `POST /history/restore` `{rev}` | puts the record back as it was before that change, as an ordinary edit (so it reaches the linked calendars, and can itself be undone) |
| `GET /backup` | the calendar as one file, without cookies, passwords and tokens |
| `POST /backup` | that file as the body: everything becomes as in it. A copy of the present is made first. Linked calendars are then compared, never emptied: they go to `check` first |
| `GET /reminders` | the next 24 hours: `[{"at", "id", "title", "start", "people"}]` |

## What it does

- **Reminders** come on the walls (a strip on the page until touched or over, and through the notification queue on frames that show pictures) and, with Home Assistant, as the event
  `chairframe_reminder`, so that a phone can be told. A restart never repeats or drops one that is under 10 minutes late.
- **Holidays** are worked out, not fetched, so they are right for any year without internet. The names are in the household's language.
- **Weather** is Open-Meteo's, asked every hour at most, for the chosen place rounded to two decimals. Older than 12 hours: not shown.
- **Feeds** are read every 30 min with `If-None-Match`; http and https, at most 5 MB, 5 redirects, never an address in the home itself unless a person typed that very address. The last
  good copy is shown while the source is away.
- **Shopping lists** group by shelf (`shelves.js`, words in both languages), and offer what was bought before. **Meals** offer earlier dinners.
- **Home Assistant** has a calendar (read and write), a to-do list for each list, and a sensor for each person's stars, over `/api/family` with a code let in once.
