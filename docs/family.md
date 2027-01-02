# The family calendar

A week on the wall with a colour for each person, chores with stars, dinners, shopping lists, and two-way sync with
Google, Outlook and Apple calendars. Everything runs on the home server. Nothing depends on a service we would have to run.

More fields, requests and features are in [`family-more.md`](family-more.md).

This file is the contract between the parts. Where the code and this file disagree, fix one of them in the same change.

## Parts

| Part | Where |
|---|---|
| Records, edits and their order | `family/store.py`; what each field may hold: `family/fields.py` |
| Repeating events and time zones | `family/recur.py` |
| What the pages read (`/view`) | `family/view.py` |
| Holidays, chores in turn, weather, calendars by link | `family/holidays.py`, `chores.py`, `weather.py`, `feeds.py`; when the last two ask: `outside.py` |
| The merge with other calendars | `family/sync.py`; when two events are the same: `family/series.py` |
| One file per service | `family/caldav.py` (its text form: `family/ical.py`), `family/google.py`, `family/outlook.py` |
| Linking a calendar | `family/accounts_api.py` |
| Who may open it | `family/access.py` |
| History, backup, reminders | `family/history.py`, `backup.py`, `reminders.py`; HTTP: `records_api.py`; see [`family-more.md`](family-more.md) |
| HTTP | `family/api.py`: `router(...)`, included by `app.py` |
| Reading a school note | `family/ocr.py` (picture → text), `static/family/notes.js` (text → dates) |
| The e-ink page | `family/eink.py`; it and the other screens: [`family-screens.md`](family-screens.md) |
| The pages | `static/family/` |

The database is one SQLite file, `DATA_DIR/family.sqlite3`. Only the standard library's `sqlite3`. Each day's first change also makes a copy in
`DATA_DIR/family-backups/`; the last 7 are kept. To go back to one: stop the server, move `family.sqlite3`, `-wal` and `-shm` away, and copy it there as `family.sqlite3`.
When the file is damaged or gone, the page offers that itself: [When it cannot be opened](#when-it-cannot-be-opened).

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
so a day holds at most one occurrence (and `BYWEEKNO` is not supported), and moving the whole series to another time of day leaves every single-date change
in place. An override whose date the pattern no longer has is dormant: kept, not shown, not synced.
Its hours are on the clocks of the event's `tz`; in a series of whole days, which has none, on those of the household. **When a series gets another zone, or
becomes one of whole days, or of hours, the hours of its dates are written anew and stay at their moment**, also those of dormant ones and of dates that go
along in a split; so they do in a series of whole days when the household gets another zone. That is no edit of the date: its field keeps its time. Hours go
from one zone to another in one place only, `recur.rezoned`: here, in the merge of two calendars, and for times said in the household's zone.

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
`error` is in English; `code` and `code_args` say the same for a page with its own words: [the list](#what-an-op-can-be-refused-for).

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
  - **The date it was said of is always there afterwards**, on the day that was named. Where that cannot be, the whole edit is refused and nothing of it is saved:
    "the last weekday of the month" and the like have no "a day later". Then only the time can be changed for all dates (`day_fixed`), also when it is said of the series' first date.
    The page says to move this one date instead. An edit that names a new `rrule` too is not refused.
  - **Of several days of the month** ("the 3rd and the 10th") only the one that is moved goes, with what its dates have of their own. On a day that is there already, the two are one.
  - **"The 30th, or the last day of a shorter month"** (`BYMONTHDAY=28,29,30;BYSETPOS=-1`) stays one of that form: a day later it is the 31st or the last day, two days earlier simply the 28th.
  - **A series by month or year ends in the month (or year) that it ended in**, with `COUNT` as with `UNTIL`. "The 31st, ten times" that becomes "the 30th" gets the months that have no 31st as well, so `COUNT` becomes more:
    it is counted again. Moved into another month, the end goes along by as many: from 31 January to 1 February, and a series that ended in January ends in February. `UNTIL` goes as far as the days, and when that would add or drop a date, it is the last date.
    What one date has of its own is lost when the series has no such date any more: the 30th of April, when the 30th becomes the 31st.
  - A series' first date that is none of its rule (linked calendars have them) goes by itself: the rule and its end stay.
- Deleting an event deletes its overrides, and deleting a list its items. Bringing one back, with any `set`, brings them back too.
- A `spent` needs its stars: when the person has fewer than it costs, also because another device was first, it is refused with the code `stars`.
  Without `title` and `cost` it takes those of its `reward`. Putting back a backup or an entry of the history asks no such thing.
- `null` in `set` takes a field away; an override then has the series' value again.
- `start` and `end` over HTTP are in the household's zone, as the view gives them, and are put into the event's own `tz` (unless `set` names `tz`).
- A client knows its own edits: a delete right after one's own change needs no newer `base`. An edit of one date or one item keeps the whole event or list
  from a delete that did not know of it, and `cancelled` counts as a delete of that date. A delete that gave way has `"kept": true` in its result.
- After a delete the client knew of, a new `set` on an override, a meal or a `done` begins with nothing: these are known by their date, not by who made them.
- What is written into something that is not there any more is never lost in silence: [see below](#what-belongs-to-something).
- Edits that meet are made to fit: an end before a start that somebody else moved goes along with it. Only a client that names both gets an error.
  A single date that has only an end of its own (longer that day) and whose series is moved past that end, ends as its series does again: no date ends before it starts.
  Hours that a screen in another zone says of a series, and that end in the second of the two hours that come twice there: a series has no `second`, so it is as long by the clock as was said (20:00–21:00 in New York on 30 October is 02:00–03:00 in Oslo, and 15:00–21:30 is 21:00–03:30).
- An edit of a date that a `split` has given to another event since, goes to that event, unless the event it names has that date now: then it is an edit of that one. When it had the date again after the split and has lost it once more, it depends on what the writer had seen (`base`; one's own edits
  are known; for a calendar, what it had been given last): who had seen the date there again meant that one, and it is gone (`no_date`); who had not seen it meant the one that went. With several splits, the first that the writer had not heard of counts. The table `splits` has the revision and the
  client of each split, and of when the event had dates there again (`back`). Taking an old change back in the history always goes to the very date that was changed then. An edit of the split event itself goes to the other one only when the split was from the first date, so that the other is all of it. That is written down when it
  happens (table `became`): an event that is moved to the date of an old split and then deleted has become nothing, though it begins on the same date.
- Moving only the first date (`set` with `start`, no `occurrence`) to a day the rule does not have moves the rule along. A `set` that names `rrule` is
  taken as it is, but for `UNTIL`, which is kept as RFC 5545 wants it: a date for all day, else the end of that day in UTC.
- At most 1,000 ops in a request. **Only a result for an op says that it was taken or refused.** After any other answer, or none, send the same again: 404 or 403 may come from
  a server without its calendar, or from something else at its address. 401: wait until the device is let in again. 400, 413 or 422: send fewer at a time.

`GET /api/family/rev` → `{"rev": 415, "time": 1798466400.0, "page": "<version of the page>"}`. Cheap; pages ask every 3 s. With `?after=415&wait=25` it
answers as soon as there is something newer, or after 25 s.

### What belongs to something

A phone may write into something the server has not got: deleted on another screen, or made after the copy one went back to. **What the server takes, it shows; what it cannot show, it refuses**, and the page keeps it under "Not saved".

| | Its parent was deleted | It was never here |
|---|---|---|
| `items` → list | the list comes back; with its other items, unless the client knew that it was deleted | a list with that key is made, called "List" / "Liste" |
| `overrides` → event | the event comes back, the same way | `gone`. Taking a date away: nothing to do |
| `overrides` on a date the event has not, or has no more | `no_date`. Taking it away: nothing to do | |
| `split`, `occurrence` → event | the event comes back | `gone` |
| `done` → chore | taken when it gives stars to someone who is there; else `gone` | `gone` |
| `spent` → reward | taken when it says its `cost`, and the stars are there; else `gone` | the same |
| `meals` → recipe | taken when the dinner has a title, which is shown without the recipe; else `gone` | the same |
| a `person` anywhere | it is nobody's, or everybody's | the same |

The sync is not bound by this: it merges, and what it writes of a date brings back no event.
A `set` of a few fields of a record that is not here is refused as `missing`, when what it needs is not among them. Items that an earlier version took without their list get one at the next start.

### What an op can be refused for

`{"id": "k3j9…", "error": "title: is too long", "code": "too_long", "code_args": {"field": "title", "max": 300}}`. `field` is the field it is about, or the part of the op; one inside another is `place.lat`.

| `code` | `code_args` besides `field` | |
|---|---|---|
| `text`, `flag`, `number`, `date`, `time`, `key`, `link`, `color`, `place`, `object` | | is not one |
| `empty`, `missing` | | |
| `too_long`, `list` | `max` | too many letters; not a list, or too many in it |
| `whole_number`, `range` | `min`, `max` | |
| `one_of` | `allowed` | |
| `zone`, `rule` | | no such time zone; a repetition we cannot follow (`error` says why) |
| `end_first`, `end_kind` | | the end is before the start; one is a date and the other a time |
| `end_far` | `max` (days) | |
| `series_only` | | `rrule` or `tz` of a single date |
| `name`, `unkept` | | a field name we cannot take; something JSON cannot hold |
| `too_big` | `max` (bytes) | the whole record |
| `kind` | | no such `coll` |
| `revision` | | `base` |
| `both`, `nothing`, `events_only` | no `field` | `set` with `delete`; neither; `split` or `occurrence` of something else than an event |
| `gone`, `there_already` | | what it is about, or belongs to, is not here (`key`, `reward` or `recipe`); `to` is taken |
| `no_date` | | the event is not on this date (any more) |
| `day_fixed` | | `occurrence` on another day, of a rule whose days cannot be moved by a day ("the last weekday of the month"): nothing of the edit is saved |
| `no_repeat`, `no_later` | | `split` of a single event, or after the last date |
| `stars` | `have`, `cost`, no `field` | |
| `damaged` | no `field` | only in the log |

## What the pages read

`GET /api/family/view?from=2026-12-28&to=2027-01-04` (`to` exclusive, at most 62 days):

```json
{
  "rev": 415, "time": 1798462980.0, "now": "2026-12-28T14:03", "today": "2026-12-28",
  "settings": {"name": "", "tz": "Europe/Oslo", "lang": "en", "week_start": 0},
  "people": [{"key": "p1", "name": "Ida", "color": "#d6336c", "child": false, "stars": 0}],
  "events": [{"id": "e1@2026-12-29", "event": "e1", "date": "2026-12-29", "repeats": true, "rrule": "FREQ=WEEKLY", "changed": false,
              "title": "Football", "start": "2026-12-29T17:00", "end": "2026-12-29T18:30", "all_day": false,
              "location": "", "notes": "", "people": ["p2"]}],
  "chores": [{"key": "c1", "title": "Feed the cat", "person": "p2", "days": [], "stars": 1, "done": {"2026-12-28": "p2"},
              "gave": {}}],
  "rewards": [{"key": "r1", "title": "Film night", "cost": 10, "person": ""}],
  "meals": {"2026-12-28": {"title": "Fish soup", "notes": "", "shopping": []}},
  "lists": [{"key": "l1", "title": "Groceries", "items": [{"key": "i1", "text": "Milk", "done": false}]}],
  "accounts": [{"key": "a1", "service": "apple", "name": "Family", "state": "ok", "synced_at": 1798466400.0, "problem": ""}]
}
```

`time`, here, in `/rev` and in `/hello`, is the server's clock in Unix seconds.

`events` are occurrences, sorted by start; `start` and `end` are in the household's time zone whatever the event's own is. For a
single event `id` and `event` are the same and `date` is `null`. `stars` is what a person has earned and not spent.
Events also have their own `tz`; people, chores, lists and items their `order`; chores `from` and `until`. `UNTIL` in `rrule` is given as the last
date on the wall clock (`UNTIL=20270309T235959`), not in UTC. A person who is gone is left out of `people` of an event, and a chore of theirs is anyone's.

`invited` is there only for an event that somebody else invited the family to, and says where: `"google"` or `"outlook"`. Only that service can change it there, or decline it, and the pages say so
in the event, when it is moved and when it is deleted. It comes from what the service said of the event when it was last read (`Syncer.invited`). When we do not know, it is not there: Apple's calendars do not tell us,
and a calendar that is shared only to look at, or a birthday, is no invitation.

### The nights the clocks change

An event is from one moment to another, and that is what counts. Its times are what the clock on the wall shows then, in its own zone:

1. **A time that comes twice is the first of the two**, unless the record's `second` names it: `["start"]`, `["end"]` or both. An end that would else be before the start is the second, also when nobody said so.
2. **A start that is skipped** (02:30 in March) is as much later, and the end with it. An end alone that is skipped is as much later. The record keeps what was said.
   This is for what people say here. What comes from a calendar means what that calendar's own app shows. In a calendar file (Apple, feeds) a skipped time has the offset from before the change (RFC 5545, 3.3.5), start and
   end each by itself: 02:00–03:30 comes in as 03:00–03:30. A series keeps its time of day, for its other dates.
   A date of a series that is skipped is as long as the others: 02:00–03:30 is 03:00–04:30 that night, wherever the series was made, as RFC 5545 says (3.8.5.3: "the same exact duration will apply to all the members").
   **Elsewhere we differ from the RFC, on purpose.** Taken at its word, a file's weekly 01:00–06:00 would end at 07:00 or 05:00 on a night of change, and a series that starts on such a night would have that night's real length on all its dates. Here it ends at 06:00
   by the clock on every date: that is what people mean by "to 06:00". What Apple's own app shows, nobody has checked, and Google and Microsoft write down no rule. Real accounts must settle it.
3. **The end shown is never before the start.** Where the clock would say so, the end is the start and the length: 02:30 to the second 02:00 shows as 02:30–03:00. 02:00 to the second 02:00 is not before it: that is 02:00–02:00, and `minutes` is 60.
4. **The length shown is the real one.** Where the two times do not say it, the event has `minutes`: 01:00–06:00 in October is 360. Without `minutes`, it is what the times say.

`second` goes when someone names another time, and is only kept for a time that does come twice. A series has none, since its times are for every date; its single dates can. Naming the times again just as they were
shown changes nothing, so what a linked calendar said stays exactly as it was. Reading changes nothing either: a skipped time is compared with a calendar, and sent, as the later time it means, and the record is only written when the calendar has another
time than that. A calendar's adapter has to hand over `second` from the offset it gets, and send a time with its offset, or in UTC, when `second` names it.

## Sync

Each linked calendar holds the whole family calendar (`mirror`), or only shares its own events with the wall. The server is the hub: every
service is merged with the hub, never with another service.

- **A three-way merge.** For each event in each linked calendar the server keeps the *shadow*: what both sides agreed on last.
  Field by field: changed on one side only → that side; on both → the hub's value if it was changed after the service's `updated` time, else the service's. That time is asked for the series and for each date by itself (`Remote.at`), where the service tells: a new name of the series does not make an older edit of a date newer, nor does what we only put right there.
  An end of a series that was moved without a date coming or going does not count against a real change of the other side. That is also so when it was said in another way
  ("2 times" became "until 8 May") and the other side moved the series: its dates are other ones then, and it keeps the end that it had.
  **A new time or rule on one side and another end on the other: both hold**, whoever was later. The end is a day, not a moment: "until 25 May" is until 25 May at the new time too, whatever hour the service wrote it with, and no date is dropped or added for that hour.
  It is the same day also when the series was moved to other weekdays: Tuesdays until Tuesday 25 May that become Wednesdays end on the 19th. Only a series that stays at its moments, and is on the next day in its new zone, has its last day there. So many times (`COUNT`) stays so many times. When both changed the rule itself, or both the end, the later one holds.
  **The time of a single date** is compared as a moment, in the zone that the merged series gets. Who gives a series another zone has said nothing of a date that stays at its moment, or at its time on the clock. A series of whole days counts as one in the household's zone there.
- **Never doubled.** The event's key travels with it (Google: the event id and `extendedProperties.private`; Graph: `transactionId` and an extended property;
  CalDAV: the UID and file name). With two linked calendars of one login, what ties it to our key names the calendar too, and an answer that turns out to be an event in another calendar is never linked. A create whose answer was lost finds itself again. An event that was deleted there is remembered for 400 days (`sync_past`): put back, it is the same event here,
  and one we made in its place goes. Events with the same iCalendar UID are one.
- **Never lost.** Every write is conditional (`If-Match`); on 412 it reads, merges and tries again. A delete on one side against an edit on the other: the edit wins. The same time written in another way is no such edit, on either side (see below, `same_time`). An edit that arrives in an event that somebody has just deleted there (Outlook changes one in Deleted Items) has not been seen by that person, so it wins too.
- **A lost sync token** (410) reads everything again and compares with the shadow. It never takes an empty answer for "all deleted" without the service saying so.
- What a service cannot hold (`people`, or a rule Outlook has no form for) stays in the hub, and the account's `problem` says so in words.

```python
class Service(Protocol):
    """One linked calendar. All methods may raise ServiceDown (try later), Denied (the person must log in again)."""

    def changes(self, token: str | None) -> Changes:
        ...
        # Changes(items: list[Remote], token: str, full: bool); full: items is everything there is

    def get(self, remote_id: str) -> Remote | None: ...
    def create(self, key: str, series: Series) -> Remote: ...  # the same key again returns the first one
    def update(self, remote: Remote, series: Series) -> Remote: ...  # raises Changed when remote.etag is old
    def delete(self, remote: Remote) -> None: ...  # raises Changed; gone already is fine
    def fits(self, series: Series) -> str | None: ...  # why this service cannot hold it; None: it can


# Series: the canonical form both sides are compared in.
#   fields: title, start, end, all_day, tz, location, notes, rrule
#   overrides: {"2026-12-29": {"cancelled": True} | {any of title, start, end, location, notes}}
# Service.server_clock: what the service's clock is ahead of ours, heard from the `Date` of its answers; its times are ours by that
# Remote: remote_id, etag, key | None, uid, updated (Unix seconds), deleted, series | None, raw (kept as is),
#   times: updated of the series ("") and of each date; copies: the parts of a date that can be a copy of what its series said;
#   stamp: when a person last changed it there, by the service's clock (0: not known); later(raw, doubt), over(series, day, raw): see model.py
```

`raw` lets an adapter write back what it does not understand (alarms, guests, attachments) unchanged.

Details that matter when changing `sync.py`:

- What merges as one: `title`, `location`, `notes`, `rrule`, each single date, and *when* (`start`, `end`, `all_day` and `tz` together).
- There are two shadows, the hub's value and the service's, since a service may write the same thing in its own way. Its way is taken over once, and never
  sent back and forth.
- What is about to be sent is saved first (`intents`). After a crash or a lost answer the next round knows its own writing. A write that was refused for certain is taken out again (`Service.acted`), and one without an answer counts for
  one look only: once the event has another version than the one it was sent for, it is in there or it never comes. So a person who takes back what they had just changed is not mistaken for a late write of ours.
- **A date asleep** (dormant: the series does not have it now) has in a merge what the store has for it, as soon as the other side's series does have it. Nobody has said a thing of it by making the series shorter or longer, here or there. Only a date that a service had shown us
  with its own values, and that it now shows without them, was changed there. When our shorter series arrives in Google just as somebody gives one of the dates that go something of its own, we take the date out there and keep what they said here, asleep (`Service.found`).
- **Only part of a write arrived**: a series takes several requests in Google and Outlook. When one fails, the adapter says which of the earlier ones were confirmed (`Service.arrived`), and only those count as what the service has. This is known only in the running process; after a crash the service's own journal or state is all there is.
- **Taken back**: when a calendar shows again what it had before our last change, that is a person's wish only if it is newer than the change here. A change of ours that had no answer can have arrived, and a person can then have taken it back: what is there is as before, and yet not by our doing. So each write leaves a mark of what it was made of, and a file or event with that mark shows that ours had arrived (`Remote.over`; Apple: `X-CHAIRFRAME-WROTE`; Google: `cfw`, also on each date; Outlook: `wrote` in our state on the event). Without the mark nobody can know: an event or a date that is as it was and has been saved since may have been saved with no change in it, and that takes nothing back. Our change is then written again. So a person who takes back a change of ours that we had no answer for has to do it once more in two cases: in an app that drops our mark from Apple's file, and for one date in Outlook, which has no mark of its own. And who writes what reads the same (another form of the same letter, an empty place for none) has not changed anything, and gets no newer time for it.
- **A person's alarm, colour, availability, privacy and importance** are not shown here and stay as they are when we change an event. When we make an event in the place of one we deleted, or for "this and all later dates", the new one gets them too (`Service.extras`, the table `sync_extras`).
  Google: `colorId`, `reminders`, `transparency`, `visibility`. Outlook: `categories`, the reminder, `showAs` (not `unknown`, which Graph does not take), `importance`, `sensitivity`. Apple: all of the file but the invitation (organiser, guests) and what ties it to the old event.
  Not taken along: guests anywhere; in Google and Outlook the alarm or colour of one single date; in Apple those of a single date that is not in the new series.
- "This and all later dates" from the *first* date makes another event of the series here. An edit made meanwhile in the linked calendar goes to that one.
- Deleted and put back: the last thing a person did holds, and of two who did not know of each other the one who wants the event wins. A create or delete of ours that arrives late or gets no answer is not a person's.
  **Never deleted on a guess.** Where nobody can know whether an event is what a person put back or what a write of ours left, it stays. To delete it once more is a nuisance; to lose it is a loss. So an event deleted here can come in again (`Report.kept` counts them)
  when we made it there without an answer and see it for the first time after the delete, or when a delete of ours got no answer and the event has another version since. It is deleted for good when it is deleted once more.
  What we do know: Google uses an id once, so when it refuses one that is gone, that event existed and somebody deleted it; this is saved before the next request. The same is saved when Outlook answers a create with an event made earlier and we then find that it is gone. That is what our own request saw; Microsoft does not document what a `transactionId` gives after a delete. Google's `updated` is the last change of an event, so one that was not changed after its `created` was never put back.
  Microsoft documents `createdDateTime` and `lastModifiedDateTime` as times, and not whether deleting and putting back changes them, so they decide nothing. The same version (`etag`, `changeKey`) as before a delete without an answer means that nothing was done to it, and it is deleted.
  **Each create has a mark of its own**, chosen at random and saved before it is sent (`Service.creates`, `sync_creates`): in Apple's file `X-CHAIRFRAME-MADE`, in Outlook `ChairFrameBorn`. Google's id does the same. An event that comes back unchanged with the mark of a
  create that never got an answer, when a later one did, is that create, arrived late: nobody put it back, and it is deleted. In Apple the file must also still have the time that we wrote in it, since an app that saves a file writes its own. With other content, without a mark, or when no later create was answered, it stays.
  The same when somebody has deleted the one we knew there and the late one arrives before we look: the delete holds.
  Later writes of ours leave the mark as it is. Nobody has checked whether the real iCloud keeps such a property (RFC 5545, 3.8.8.2 allows it); if it does not, or an app drops it, the event stays.
  One person's act is lost by this rule: the first create had arrived after all, somebody deleted it there within the moment before the next one, that one was deleted here, and then somebody put the first one back. It is deleted once; put back again it stays.
  When Apple's list says that the first was deleted, or Outlook answers with it, we know that it was there, and it stays at once.
  Apple's file name alone says nothing of this. A create that was answered is known, also when its version (`etag`) is not: iCloud sends none, and reading it can fail. So is one that Apple answers with 412: the file is there from a create before. The adapter says so before its next request (`Service.made`), it is saved, and deleted here
  the event is deleted there, once it has been read. Only when it was missing there before we ever read it, and is there again, has someone put it back (`missed`), and it stays.
- **Which of our creates made it** is on the event (`Remote.born`: another one each time; Google's id, a property in Outlook; Apple has one file for a key). Two of ours for one event, because the first was put back while the second was on its way: the
  second goes, and what a person changed in it is kept. Two with the same `born`: a person has copied it.
  A create or delete without an answer is asked for once more at once, so that it is seldom unknown.
  Every state of a link against every such order is a table in tests/test_family_links.py, where `REAPPEARS` marks what comes back without a person.
  A series that gave its later dates to another event and is put back in a calendar after that stays the event it was. Only one whose split was from its first date goes on under another key, since its own leads to the other event; edits of the old key, putting it back here too, are for that one then (`store.became`).
- A delete is saved as asked for just before its own request, not before what is read first (`Service.deletes`).
- **A delete the service says it did not do** is not one without an answer (`ServiceDown.undone`: 429, 503, a refusal, or a request before it that only read). Another version after it is then no sign that someone put the event back.
  The same with two attempts, one right after the other: only the attempt that was shown not to act is forgotten. While the one before it has no answer, it may have been done, whatever the second one was told, and so an event that is there again may be one that a person put back: it stays.
  Put back here while our delete there has no answer: for 15 minutes (`LATE_SECONDS`) that delete can still come, as long as the event has the version we asked to be deleted. When it is gone within that time it was us, and it is made again; so is one that a person deletes there just then.
  And what we knew before a delete says nothing of that delete. Only a reading asked for after it does, in this round or in a list.
- **Whose change is it?** A date of a series can look different because a person changed it, or only because its series, a copy that a service made, or we ourselves did. That is asked in one place, `whose.py`, for every service and for the hub.
  What is compared is what the date *shows*, part by part (title; start and end; place; notes), never what it has "of its own": that only says how it differs from its series, and changes when the series does.
  | the date shows | whose change |
  |---|---|
  | what it showed when we last agreed | nobody's |
  | what we wrote | ours |
  | what its series says now, which said something else then | the series' |
  | anything else | a person's |

  Times are compared as moments, whatever zone they are written in; notes without their empty lines. Being cancelled, or put back, is a person's act, and what they give a date as they put it back is one too.
  Only a person's change counts when both sides differ: an edit beats a cancel, but a date that Google gave the new title of its series, or that lost its old one, is no edit, and stays cancelled. When an edit does put a date back, it has the edit, and of what people here gave it before they cancelled it what the other side had not heard of.
  When our change of a series has arrived and its dates have not, what the hub had is moved on for those that only went along with their series (`_partly`), or they would look like edits of a person here in the next round. Such a date is still to be written: as long as the change is under way (`pending`), it is not taken for the service's own way of writing ours (`_agree`). tests/test_family_whose.py has a table of every combination.
- **A date goes with its series in what it only shows because the series said so.** One rule (`follows` in `whose.py`), for every service and whoever changed the series: a part of a date that had nothing of its own in our last reading, and shows exactly what the series said just before, is nobody's;
  only another value is a person's. So a series that somebody renames in Google or Outlook has its new name on its changed dates too, here and, by our next write, there. The sync asks it of each reading (`_as_meant`), with what the series said in the last reading, in what we are sending (`intents`), and before the changes of ours since the last reading (`sync_links.before`), also after a restart. Until such a date is written there, `sr` has what it shows and `sh` what the hub has (as in `_partly`).
  It holds from a change of the series until our first reading after it: who changes a date after that has seen the new name, so an old one is then the date's own (`sync_links.before` is empty from there on). A date that somebody changes twice before we read has the time of the second, so that it is newer than its series says nothing of its old name. Unless there is nothing else that is new on it: a date that was saved more than five seconds after its series (`Remote.later`), and shows nothing new but what the series said before, was given just that. Only Google tells when a date was saved; Outlook has one time for a series and its dates. A date that had no exception of its own in our last reading, and is newer than its series, is a person's too, with the old value and all: no service makes an exception by itself when a series changes. After a write of ours that was answered, its time is known, and what is newer than that is a person's.
  Google's `originalStartTime` is no proof of any of this. Where one reading fits two histories, the one with fewer edits by people is taken. Not heard, an accepted limit: who gives a date in Google the value that its series had until then, within five seconds of our own answered write of the series, since Google may have touched the date itself. What the rule takes off a date is no edit, and keeps no event that somebody deletes.
- **No date is cancelled anywhere unless a reading shows that a person cancelled exactly that date.** What a service cancels or drops with a move of the series, what we took out ourselves, and what cannot be told, stays or comes back.
  Two things see to it. The adapter leaves out of its reading what is not a person's cancel (`Remote.unseen` for what the service dropped, `cfx` and `cfa` in family-google.md for what we took out). And all that a calendar says comes into the hub through `_Run._edit`, which cancels only the dates that this reading shows cancelled and the one before did not (`cancelled_there` in `whose.py`). Any other is left as it is, with an error in the log.
- **The same time written in another way is nobody's change** (`same_time` in `whose.py`, the one place where two times are compared for this): a single event that begins and ends at the same moments in another zone, or a series whose zone has the same clocks under another name (`Europe/Oslo`, `Europe/Berlin`; `America/New_York`, `US/Eastern`). Here too, also when the screen that named another zone names the old one again; who moved it in between and put it back has said so.
  It does not beat a move, whichever of the two is read first and whichever was later, nor a new rule of the series, and it does not keep an event that somebody deletes. Nor does a page that had not seen the move or the delete (its `base` is older): what its screen had then is in the history. That holds for what is done here and in every service. A series that goes by other clocks has other times, since they are for every date that it has and may get.
- **A cancel that comes to the other half of a split** (it was said of the series as it was before) does not take away what a person gave that date after what the calendar had seen (`knew` in the store).
- **A change of a series that arrived without its dates.** What a date has of its own is said against the series, so a date nobody touched can look as if it had the old text for its own. It is no edit when all it shows is what it showed before
  or was to show, and the series shows only our change. When someone else has changed the series meanwhile, what a date keeps is news. A date saved again in Outlook that only lost an empty line of its notes is no edit either. So it undoes neither that the date was cancelled here nor new notes that it got here.
  A date whose own times are those that Outlook shows for it anyway (a series 02:00–03:00 in the night that skips 02:00 shows 03:00–03:00 there) is written there all the same, so that they are its own. Should Outlook not take that for a change, what was said is remembered in our state on the event, or it would look as if someone took it away.
- What is learned in a step (which ids are listed, set aside, or gone) is looked up again when its turn comes: an event may have another id by then, or be made again under the same name.
- A list of changes says nothing of an event that was gone when the last list was made, came back, and is gone again. So one that was found after a list had said it was gone (`listed` = 0) is asked for by itself the next time, as is one that we have just made.
- **Two edits of the same part within the error of a clock.** When both sides have changed a part, the time decides: ours for what was done here, and what the event says for what was done there, which in Apple's file is the clock of the phone or Mac. A device that is 40 s slow can so lose to an edit that was made here up to 40 s before.
  That is also so when the device had already shown our edit, but our write of it got no answer: nothing in the file tells which text it was that the person replaced.
  A calendar gives one time for the whole event, that of its last change: an event that was changed twice before we read it has the time of the second change for both, also when that one was only a save without a change.
- **A write that got no answer is there as a whole or not at all.** What the series gets is one request, so is what one date gets, and an Apple event is one file (in Outlook the times and the rule may take several, and are judged alone). When a part of it is there and another is as it was before, a person has put that part back.
- **A series moved in Google can leave a date at its old time** (one that has a name of its own, say). Nobody gave the date that time, so an edit of the time of that date that was made here holds.
- **What somebody here names for one date is the date's own, for texts as for hours, also when it equals the series' value.** A screen that saves a date with the place it shows has given it that place: when somebody then gives the series another one in a calendar, the date keeps its own, whichever of the two we hear of first (`_as_named`).
  Nothing of it shows before that, so nothing of it is written to a calendar before that either. Who takes something else off the date there (its hours, also by moving the series in Outlook) has not taken that away. From then on it is what we meant, and no value of the series that was left behind, also when we are cut off halfway (`_as_meant`).
  That it shows now is no edit of now: who cancels the date in that calendar before it has been written there, has cancelled it.
- **Hours that somebody gives a date in a calendar are its own, also when they are those of its series.** A person gives a date 19:00 in a calendar while the series is moved to 19:00 here: nothing shows of it, but when the series moves on, the date stays at 19:00 (`_hidden_hours`).
- **What a date had of its own while its series left it out is no edit** when the series has the date again. So a date that somebody then cancels in a calendar is cancelled, whatever it had here. What a person here says about such a date while it is asleep counts from when it wakes, also if they put it back to be as its series.
- **A service may forget what a date had when a person moves its series there.** That is no word against an edit of that date that was made here in the meantime: the edit holds.
- **A series deleted here and changed there comes back** with what its dates had here, when the calendar it comes from had not heard of that, or the date was asleep. What that calendar knew and does not have any more is taken away.
- **What was read before something was done here says nothing about what a person did after it.** Each reading has the revision of the hub at the moment we asked (`Remote.asked`): the whole list has one, an event asked for on its own has its own. No clock is compared.
  An event deleted here after that revision was not put back there, however new it is to us: the one in the list is the one that was deleted, and it goes there too, unless its content is another than what we knew and than what was deleted here (then someone changed it there, and that wins). And when a list
  or an answer says that an event is gone, it stays here if it was made or put back here after that was asked (`Store.back_since`). The next reading is newer, and a restore shows in it. A create of ours that was found in such a list is known to have arrived all the same.
  When a round ends before it came to all of its list, what it saw stays in `sync_sights` (id, version, revision) until the event has been dealt with or a round is complete. The next list with the same version is no news: it was there before the delete. A person's restore gives a new version. An event read on its own inside such a list is kept too, as soon as it has been read (`Service.seen`): the rest of the list may never come. Not one that we have never known.
  The same tells that a delete of ours without an answer did not arrive: a list still had the version that we wanted to delete, more than 15 minutes (`LATE_SECONDS`) after we asked for that. Before then the delete may still arrive, and a person may put the event back after it, so it stays (`sync_links.deleting`, `sync_sights.at`) (the adapter says so for each page of a list, before it asks for the next: `Service.doubted`, `Service.still`). Another version after that is no sign that someone put the event back, and it is deleted. This is known until the next delete is asked for, also over rounds that end.
  **A restore that undid only their own delete.** An event is deleted here, and also in a calendar, and a person puts it back in that calendar. If we read nothing between that delete there and the restore, we never saw it gone: all that we see is an event that is there although it was deleted here,
  and it is deleted there once more. That is so with a new version as well as with the same one, and whether or not a round was cut off. We accept it: the restore took back that person's own delete, and the one here still stands. Put back once more after that, it stays.
- More than half of over 20 events deleted at once: nothing is deleted, the account's state is `check`, and a person answers `accept` or `restore`.
- **An event moved from one linked calendar to another is not a deletion.** It stays the one event that it is here, with all that is said of it later. A calendar with `mirror` holds every event, so it is made there again, once. One without holds only its own, and does not get it any more.
  - What is missing in a calendar is taken for deleted only when the other linked calendars of the same service and login have been read since (`sync_accounts.read_at`, `sync_links.lost`) and do not have it. **Until then the event stays here, however long that takes**: a calendar that does not answer, or that somebody has to log in to again, may have it, and with the event all that only we have of it (its people, its reminders) would go.
    Not waited for: a calendar that is unlinked, and one that is gone for good at the service, which Google and Apple say, and of which Outlook says five times in a row that there is none (`sync_accounts.closed`). Should the event turn up later after all, it is the same one again (`sync_past`).
  - Moved to a calendar that has what we had made of it, it is there twice until we have read both. What a person changed in ours is taken over first, then ours goes.
  - Ours and the event itself can change places before we have read either. Then the one that was moved last says where the event is to be (`Remote.stamp`, by the service's own clock; `sync_links.moved`): a calendar that holds only its own gives its one back, once the other calendar has been read after that and has it still. What we put right while we read it does not count. When nobody can tell when, the event stays in both. A file in Apple's calendar says when it was changed and not when it was moved, so that is asked of the server (`getlastmodified`). Nobody has checked what iCloud answers. From a server that does not say it, an event and our copy of it that have changed places stay in both calendars, also in one that holds only its own: an accepted limit.
  - Until we have read a move, a calendar that holds all shows the event twice. A person who deletes one of the two has not deleted the event: it stays, whichever it was.
    That the one they had just moved was there at all we only hear from the news of its deletion: Google names it as cancelled, and Apple's list of changes has its file as gone (`_passed_through`, `sync_links.passed`). RFC 6578 does not oblige a server to name a file that came and went between two looks. Where it does not, and always in Outlook, this reads just like an event that was deleted where it was, and it is deleted ([limit](family-outlook.md)).
  - A step that found something and left it for a later one, since the other calendar has to be read first, says so (`Report.waits`). It wrote nothing, and all the same the calendars are not at rest. What is changed here meanwhile waits too: it is not written to an event that is missing there.
- A meeting the family is only invited to cannot be changed in the service. An edit of it here stays on the wall, and `problem` says so, as does the event itself (`invited`, What the pages read).
- **Moved while we may only read.** A person moves a series in Google, which leaves the dates of the old rule behind, and we are not allowed to take them away (the calendar is shared with us to read). Nothing tells when we are allowed again, so the event is asked for every 6 hours until it is put right (`Remote.half`, `sync_links.half`).
- **Refused, deleted, and put back.** An event that a calendar refused (it could only be read for a while), that was deleted here and is put back, is new to that calendar: the earlier refusals do not make it wait. A delete that is refused is answered: it was not done, and who saves the event there as it is has not put it back. It goes when the calendar can be written again.
- **The home moves.** A date with a time in a series of whole days stays at its moment, and shows the clock of the new home. An event whose zone we know only by the home (Google's without a name, Outlook's with a name for several zones) keeps the one that it had here.
- An event that cannot be handled, even through a fault of ours, is set aside, counted in `problem` and tried again after 6 hours. The others go on.
- An event that is copied in a service, our key and all, is an event of its own: the copy has another UID. So is a copy of the copy, also when the first event is long gone.
- **A calendar file is valid by RFC 5545**, whatever was in it before. An event without a length has no `DTEND`, since that must be later than `DTSTART` (3.8.2.2, 3.6.1). A series whose first time the clocks skip can have both at the same moment; it says
  `DURATION` instead, which is read as the time of day its ordinary dates end at. A date with a time in an all-day series has it by the clocks of the home, in Google and Outlook as well.
- A changed date here keeps what only the hub has (people, a reminder, a countdown) when the rest of the change is taken back in a service.
- Extra dates (`RDATE`) and rules finer than daily stay in the calendar's own text, but the wall shows only the rule's dates, or the first date.

### How often

An edit made here is sent within about a second. Every linked calendar is asked for news once a minute: a random 54–66 s, never on the whole minute
(`POLL_SECONDS` in `family/sync.py`, the only place). "Sync now" and opening the settings page ask at once.

When there is no answer it waits 30 s, doubling to 1 h. When the service asks for a pause (429, or Google's 403 `rateLimitExceeded`): 5 min, doubling to 2 h, never
sooner than it said. Both vary by chance.

This assumes that a Google registration (`GOOGLE_CLIENT_ID`) serves one home or a few. Google allows [10,000 requests a minute](https://developers.google.com/workspace/calendar/api/guides/quotas)
for each registration (read in December 2026), and a quiet question is one request, so one registration can carry some thousands of homes, not all of them.
Should many share one, make the pause longer. Keep the project on the free Standard Tier:
the [Scaled Tier](https://developers.google.com/workspace/guides/quota-pricing) is charged from April 2027 for what goes over a million requests a day.

### Linking a calendar

Under `/api/family/accounts`, for those who may change the settings. Passwords and tokens go into `DATA_DIR/family-secrets.json` (mode 0600), and no answer holds them.

| | |
|---|---|
| `GET ""` | `{accounts, services}`. `services`: which can be linked (`ready`), and whether Google's answer must be pasted (`paste`) |
| `POST /apple` `{user, password}` | an app-specific password. `POST /caldav` `{url, user, password}` for any other server |
| `POST /google/start` `{address}` → `{url, paste}` | then Google sends the browser to `/family#login=<id>` or `/family#login-failed=<text>`; or `POST /google/finish` `{url}` with the pasted address |
| `POST /outlook/start` → `{id, url, code, interval, expires_at}` | show the code; `POST /outlook/poll` `{id}` → `{wait}` until it is done |
| `POST /calendars` `{login}` | the calendars of a login once more |
| `POST /link` `{login, calendar, person, mirror}` | `calendar` empty: find or make one called "Family". `person` is put on the events that come from there |
| `POST /{key}/sync-now`, `DELETE /{key}` | deleting unlinks; the events stay on both sides |
| `POST /{key}/check` `{answer}` | `accept` (delete them) or `restore` (put them back) |

A finished login answers `{login, calendars: [{id, name, color, writable}]}`. An account's `service` is `apple`, `caldav`, `google` or `outlook`; its `state`:

- `new`: not read yet. `ok`: up to date at `synced_at`, except for what `problem` says.
- `away`: no answer; it tries again by itself. `login`: a person must log in again. `check`: a person must answer.

`problem` is in English. For a page in another language `code` says the same, with numbers in `code_args`; the texts of the states are the page's own:

| `code` | `code_args` | Meaning |
| --- | --- | --- |
| `""` | | nothing is wrong |
| `events` | `{n}` | `n` events are not up to date in the service; `problem` says why |
| `away` | | no answer, or the service asked us to wait; it tries again by itself |
| `fault` | | something went wrong in the server; it tries again by itself |
| `login` | | a person must log in again |
| `deleted_there`, `deleted_here` | `{n, of}` | `n` of `of` events were deleted in the service, or here: is that right? |
| `check` | | another question for a person: an older backup was put back |

Beside the fields above an account has `person`, `mirror`, `events` (how many are linked) and `wall_only` (how many the service cannot hold).
Google needs `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and, for logging in from a phone, `GOOGLE_RELAY_URL`; Outlook needs `MS_CLIENT_ID`.

Tested by `tests/test_family_converge.py`: random edits on the wall and in up to three calendars, with lost answers, crashes and lost tokens, must end the same
everywhere, and the round after that writes nothing. `FAMILY_EDITS` and `FAMILY_SEED` set how many and which.

## Who may open it

A calendar says when a house is empty, so the family pages are not open to everyone on the network. The photos are, as before.

- The first screen or phone to open `/family` sets the family up and is let in.
- Others come in with a link, `/family/join/<code>`, which every wall shows as a QR code (**Phone**). A code works for 10 minutes, for as many phones as
  scan it. The phone then has a cookie of its own (256 random bits, of which the server keeps only a hash; `HttpOnly`, `SameSite=Lax`), which any phone can take
  away in the settings, except the last one.
- A frame shows a code of six letters and digits, and any device that is in types it (**Let a screen in**). The code is in plain sight, so it is worth nothing without
  the cookie the frame got when it asked.
- Everything under `/api/family/` answers 401 without the cookie, except what is marked in the table. Twenty wrong codes from an address: 429 for ten minutes.
- `FAMILY_OPEN=1` switches this off. It is also the way back in when every cookie is lost: set it, open `/family` once, take it away.

Any web site can make a browser at home send requests to an address at home. So the server also refuses (403) a change whose `Origin` is not its own, one that is
not `application/json` or a picture (415), and any request for a name that a stranger could have pointed at it. Good names are IP addresses,
`localhost`, names without a dot, and those ending in `.local`, `.lan`, `.home`, `.internal`, `.localdomain`, `.intranet` or `.home.arpa`. Others, such as a proxy's, go in
`FAMILY_HOSTS`.

| Under `/api/family` | | Without the cookie |
|---|---|---|
| `GET /hello` | `{"set_up", "known", "time", "page", "today", "week_start"}` (the last two when set up) | yes |
| `POST /setup` | `{name, tz, lang, week_start, people: [{name, color, child}], device}`; makes a shopping list too. The same again within 10 minutes is let in; else 409 | yes |
| `POST /ask` | `{name}` → `{"ask": "<code>"}` | yes |
| `GET /ask/<code>` | `{"known": false}`; once let in `true`, with the cookie. 404: ask again | yes |
| `POST /let-in` | `{code}` → `{"ok", "name"}` | |
| `POST /join` | `{"url", "qr": "data:image/svg+xml…", "code", "seconds"}`; `GET /join.svg` is only the picture | |
| `GET /devices` | `{"devices": [{"id", "name", "added", "seen", "me", "eink"}]}`; `DELETE /devices/<id>`. `eink`: a frame without a browser, [see below](#what-a-guest-sees) | |
| `POST /recover` | only while the calendar [cannot be opened](#when-it-cannot-be-opened) | |
| `POST /notes?lang=nb` | the photo as the body, see below; 501 when the server cannot read photos | |

Errors are `{"detail": "words for people"}`. The pages' own files are under `/family/static/`; `{{VERSION}}` in `index.html` becomes their version, and an address with
`?v=<version>` is kept by the browser for good.

### What a guest sees

Someone on the home network, or a device there, that was not let in:

| | |
|---|---|
| **Cannot see** | Anything of the calendar: events, names, lists, reminders, its history, backups and links. Nor can they give it to a frame |
| **Can see** | That there is a calendar, today's date and the first day of the week (`/hello`); the names of the frames and which of them show it; all photos, and what Home Assistant sends to frames |
| **Can do** | All that the photo part can: change a frame's settings, also take the calendar or its reminders *off* a frame, add photos, press **Show now** |

- **E-ink** has no browser, so no cookie. Choosing the calendar for such a frame, or connecting one that has it, takes a browser that was let in; the frame is then let in by its token
  (`X-Access-Token`, 401 or 409 otherwise, with words). It is in the list of screens and phones like the others, and is taken out there. A frame that is not let in shows how to do it.
  One that was connected before this, or by a guest, has to be connected again.
- **Reminders** on frames that show photos can be read by everyone who asks the server what such a frame shows. They are off until someone who was let in turns
  them on for that frame (**The calendar's reminders**, `reminders` in [`web-api.md`](web-api.md)). Walls that show the calendar have their own.
- **What this does not stop.** The home network has no encryption here: who can listen in on it can read what passes. And a Bloomin8 frame tells its own settings, the token too, to whoever asks it while
  it is awake; that is how it is made. A guest who knows that can fetch the page of an e-ink frame that has the calendar. For guests you do not trust: a guest Wi-Fi, or no calendar on e-ink.

### When it cannot be opened

The photos never wait for the calendar. While it is away, everything under `/api/family/` answers **503** (not 404, and `/hello` does not say `set_up: false`):

```json
{"detail": "words for people, in English", "code": "damaged", "known": true, "copies": [{"name": "family-2026-12-27", "day": "2026-12-27"}]}
```

| `code` | |
|---|---|
| `damaged` | SQLite cannot read `family.sqlite3`. Nothing is written to it |
| `empty` | it is empty or gone, but there are copies in `family-backups/` with a calendar in them. Without copies it is a new home, as at the first start |
| `unavailable` | something else: no rights, the disk is not there. The server tries again when asked, at most every 10 s |

A page keeps its edits and asks again, as when nobody answers. A 503 without a `code` is a full disk or the like. `known` and `copies` (newest first) are for a browser that was let in when that copy was made; others get
`false` and `[]`. `/family` itself answers 503 with a page of its own that says this and has the buttons.

`POST /api/family/recover` with `{"copy": "<name>"}` goes back to that copy, and with `{"new": true}` begins an empty calendar: 200 `{"ok": true, "already": false}` and it is there at once, without a restart. `already`: someone else had just done it, and nothing was changed. 401 or 404: not for this browser. 409: that copy is damaged too.
A screen that was taken out stays out: `DATA_DIR/family-taken-out.json` has the hashes of all that ever were, so it is not let in by an older copy, and cannot use `/recover`. Keep that file when you put a copy back by hand.
The damaged file is kept as `family-damaged-<time>.sqlite3`; for a new calendar the copies go to `family-backups/earlier-<time>/`. When no browser is known any more, `FAMILY_OPEN=1` lets anyone choose.

**One record** that cannot be read, or is of a kind this version does not know, is not a reason to stop. It is taken from the history or a daily copy when it is there as it was, else kept in the table `aside`, named in the log (never
with its text), and tried again at each start. An event that is lost this way is not deleted in a linked calendar; it comes back from there.

**A clock that is wrong for a while**, as after a power cut, takes nothing: history, copies and answers are only cleared out by a date that is within 7 days of the last one the server saw, or that has stood for a day.

## The pages

| Address | For |
|---|---|
| `/family` | Picks the page for this screen; `?screen=wall`, `phone`, `tv`, `eink` chooses, and is remembered |
| wall | Touch, landscape or portrait, from 1024×600 |
| phone | Everything can be done here |
| tv | Large type. Left and right change the day; up and down go through reminders, messages, events and chores; OK opens, or ticks and unticks a chore; Back closes. Nothing needs letters |
| eink | Today and the week, no scrolling. It always says when it was made |

They are plain ES5 and CSS that Chrome 58 (Android 8) knows: no flex `gap`, `clamp()`, `inset` or `aspect-ratio`. All talk to the server through
one function in `static/family/api.js`, `Family.request(method, path, body, callback(status, json))`, so the demo page puts a pretend server
in its place and runs the same files.

**Edits** (`outbox.js`) go into `localStorage` first, each under a key of its own (`family.op.<number>.<id>`), so that two tabs never write over each other's. Every tab sends all that
are there; the ids make repeats harmless. One leaves only with the server's result for it. When there is no room to keep one, the page says so, asks before it closes, and sends it from memory.
One the server refuses moves to `family.no.<id>`, and a sheet shows all that was written, with the field that is wrong, to put right and save again (`trouble.js`).
What an input lets in is what `fields.py` takes (`limits.js`, compared by a test).

**What the server says** is in English. `says.js` has the Norwegian for each code and each text a page can get; `tests/test_family_js.py` finds every one of them in the server, so a text
that is changed there must be changed here too. What it does not know is shown as the server wrote it.

**A damaged calendar:** an open page shows what it had, says what is wrong, and lets a screen that was let in go back to a copy. One that was not let in is told where that can be done.

**With the server away** a page shows what it had with the edits on top (`guess.js`), says so, and asks every 2.5 s whether it is back. `tests/test_family_js.py` compares what the page guesses
with what the server makes of the same edits. A reward's stars go at once, so it is not taken twice.

**What a page cannot know** of an edit without the server, such as whether a series had a date just outside the days shown, it shows with a dashed line (`unsure`), not wrongly or not at all.

**Edits that are answered with 400, 413 or 422** are sent fewer at a time. One that fails alone is held for 1 s, then 2, 4 and so on to 5 min, while the others go on; the first edit
that is taken frees all.

**What the server refuses** is kept under "Not saved" with its text (`trouble.js`). When what it belongs to is gone (`gone`, `no_date`), the sheet offers it as a new event, dinner or thing on a list.

**The time** (`clock.js`) is the server's, from `time` in `/view`, `/rev` and `/hello`, in the household's zone; in between, the time that has passed is counted. So a wrong clock on a tablet, one that is put
right, and summer time change nothing. A device that slept with the server away goes by its own clock until there is an answer.

`tests/test_family_pages.py` tries all this in a real browser, where there is one.

## A school note

1. The phone sends the photo: `POST /api/family/notes` (the JPEG as the body) → `{"text": "…", "lines": [{"text", "x", "y", "w", "h", "conf", "digits", "n", "cells"}]}`
   (the box as parts, 0–1, of the photo's width and height; `conf` 0–100, `digits` the same for the least clear number, -1 without one; `n` the line's index in `text`; `cells` its parts that stand apart: `[place in the line's text, left, right, middle from the top]`, as parts of the page's width). Tesseract, on the
   home server; the photo is not kept.
   A photo with no text that can be read gives 422 with a sentence for the person (take a flatter, sharper photo); one that was hard to read
   has the sentence in `warning`.
2. `Notes.read(text, {today: "2026-12-28", lang: "nb", lines: lines})` in `notes.js` → `[{title, start, end, all_day, notes, location, line, lines, sure, why, flags}]`.
   With `lines` from the server, a number the camera saw badly is never shown as sure.
   What is called off comes with the title `Avlyst: …` / `Cancelled: …`, the flag `cancelled` and `sure` 0.3 at most.
   The page passes `dateOrder` (`mdy` for the US, `dmy` for other countries) once the holidays' country is chosen, since 3/12 in English can be either.
   `sure` is 0.75 or more only when all the evidence is there (`missing` in `notes.js`): day and month written together, the name in the
   same part of the sentence or row, a weekday that agrees, soon, the shape of an announcement, and no word of moving, calling off,
   the past or doubt. A date that opens the note or stands beside a place or a sender needs an event of its own.
   A month drawn as a table is never sure (flag `grid`): in a photo all the numbers together show where the days stand (`cells`),
   in text the columns do, or the order when there is one name for each day. A list with one thing for each day, like a rota, is
   never sure, and neither is a date with a time of day beside it that was not understood.
   Left out: what is past (past rows in a list of dates stay, never sure), what is full, a week number beside its dates, case numbers, scores, numbered rules, menus and what is done every week.
   Everything else is under 0.75 with the reason in `why`; the flag `doubt` means the line may say that it is off or moved.
3. **The person sees each date beside the line it came from and confirms it. Nothing is saved before that**, however sure the reader is.
