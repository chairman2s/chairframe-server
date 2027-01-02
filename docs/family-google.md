# Google Calendar

`src/chairframe/family/google.py` is the adapter, `tests/family_fakes/google_fake.py` the Google it is tested against.
**It has not met the real Google Calendar**: there was no account and no client id. Everything below is from Google's pages as they
were on 28 December 2026, except where it says *reported*.

## For one home

Each home makes its own registration with Google. It is free, needs no billing account, no domain and no review, and nobody else is involved.

1. Open the [Google Cloud console](https://console.cloud.google.com) with the Google account that has the family's calendar, and make a project.
2. **APIs & Services → Library**: enable **Google Calendar API**.
3. **Google Auth Platform**: choose who the project is for. This decides whether you have to log in again and again:

| | Who can log in | How long a login lasts | What you see | |
|---|---|---|---|---|
| **[Personal][aud]** | only the Google account that made the project | no 7-day end | no warning | **The shortest way.** Chosen once: such a project can never be shared or changed to another kind, nor another kind to this |
| **External, "In production"**, not verified | anybody, [100 people at most][aud], counted over the project's whole life | no 7-day end | "Google hasn't verified this app": tap **Advanced**, then go on | For parents who each link an account of their own. Google [asks for no review][noverify] below 100 people |
| **External, "Testing"** | up to 100 people you have listed | **[7 days from the login][aud]**, then the calendar asks to log in again, every week | a warning too | Only for a first try. It is where an External project starts: tap **Audience → Publish app** to leave it |

   One account is enough for most homes: share the other parent's calendar with it in Google Calendar ("Make changes to events"), and it can be chosen here too.

4. **External only → Data Access**: add the scopes `calendar.events` and `calendar.calendarlist.readonly`.
5. **Clients → Create client → Desktop app**. Google shows a client id and a client secret, the secret only once.
6. Start the server with these two, and **without** `GOOGLE_RELAY_URL`:

   ```
   GOOGLE_CLIENT_ID=….apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=GOCSPX-…
   ```

7. In the family calendar tap **Google**, choose the account, tick both boxes, tap **Continue**. The browser then shows a page that cannot be opened, with an address that starts
   with `http://127.0.0.1:8976/`. That is as it should be: copy the whole address and paste it into the family calendar.

Any login also ends when [it is not used for six months, or when you take it back][oauth] in your Google account.

*Reported*, not in Google's pages: for some External projects **Publish app** [cannot be tapped][ghio] until a domain has been proved. Personal has no such step. Nobody has walked
through these steps for ChairFrame with a real account yet; the names of the buttons are from Google's pages.

### Without copying an address

The last step can go by itself, from a phone too. It takes a web address of your own with https, about $10 a year:

1. Put [`docs/relay/index.html`](relay/index.html) there, for example as `https://YOUR-DOMAIN/connect/`.
2. In step 5 make a **Web application** client instead, with exactly that address, slash included, as its **Authorized redirect URI**.
3. Set `GOOGLE_RELAY_URL` to the same address.

The page is one static file. It stores and sends nothing, and forwards only to addresses that exist inside a home (10/8, 172.16/12, 192.168/16, 127/8, a bare name,
`.local`, `.lan`, `.home`, `.internal`, `.home.arpa`) and only to `/family/oauth/google`. The phone must be on the home Wi-Fi at that moment.

### Why it is like this

A home server has an address like `http://192.168.1.20:8000`, and Google does not send anybody straight back to one: redirect addresses of a web client must be https and
[no raw IP address][web]. A desktop client may use [`http://127.0.0.1`][native], where nothing answers on a phone, hence the copying. A code typed on another
screen ([device flow][device]) is not offered for calendars.

- **The refresh token is a secret.** It is only on the home server. So is your client secret as far as you are concerned: Google [wants it guarded][policy], and it is in no copy of ChairFrame.
- What protects a login is the PKCE verifier, which never leaves the home server: a code seen on the way is worth nothing without it. `state` works once, for 15 minutes.
- **Scopes.** `calendar.events` reads and changes events, `calendar.calendarlist.readonly` lists the calendars to choose from. Nothing else is asked for.
- **Requests.** Google allows [600 a minute for each person][quota], free of charge; a home reading once a minute is far below that.

## How events are kept

- **Reading.** `events.list` with a [sync token][sync]; 410, or a token Google does not know, reads everything again. An answer without `nextSyncToken` at its end is an error, never "all deleted".
- **A series** is a master and an exception for each date of its own. An exception can come alone in a list, so for each series touched, all of it is read:
  `events.list?iCalUID=…&showDeleted=true` (all parts [have the same iCalUID][events]).
- **Which date an exception is for** is its `originalStartTime`, and that must be the moment the series has on that date now. A cancelled exception with another time is a leftover from
  before the series moved, not a cancelled date.
- **What happens to exceptions when the series changes** Google does not say. *Reported* from trying it ([1][r1], [2][r2]): a changed field is written over the exceptions' own;
  a new time undoes all of them, and deleted dates come back. The adapter puts back what the hub has, whatever Google did. The tests run with four ways: as reported; the exceptions stay at
  their old time; they go along to their date in UTC; or to their date in the zone of the series.
  - **By the date in UTC** an exception can end up on the date before or after: 2 June 21:30 in New York is 3 June in UTC, and 3 June 06:15 is too. After a move the adapter looks where those that are gone
    from their old time are now, the cancelled and the changed ones, and which of the two ways fits; then it puts each on its own date and gives the neighbour back. That counts as well for a cancelled one that is left of a date after the series' end. It takes all of them along or none, so one that is missing, or that stayed, tells too.
    What it finds is written into the journal before the first date is touched (one more request, only when the date in UTC becomes another one). So our own writes cannot be mistaken for Google's, wherever we are cut off. If somebody moves the series once more before that is written, the ways cannot be told apart any more. Then a
    cancelled date that is new and next to one that was cancelled before is given back: no date is cancelled on a guess.
  - **When only the length of a series changes**, its dates keep their time, so an exception that Google cancels for it
    looks like one that a person cancelled. Google is asked what is as new as our write: a cancel that is older, by more than 2 ms for each exception, is
    a person's (Google may write the exceptions one by one before the series). Anything newer than that is given back,
    unless the series had other exceptions and Google has left all of those alone. When only its *end* changes, Google cancels none of the dates
    that are left, so there every cancel from before our write is a person's, also of a date that had something of its own (`_cancelled_in_place`). Only the program that made the change knows when that arrived; one that was stopped in between gives the date back.
  - **What a person cancels in the moment between our read and our move** stays cancelled. Google gives no time for a cancelled date, but can be asked for what changed since the series did (`updatedMin`). When somebody renames the series before we are done, its own time is that of the new name: then the time that the answer to our move gave counts (`_moved_by`, the later of the event's `updated` and the `Date` of the answer): what is changed after it, a person changed, also two seconds later. A program that was stopped in between does not have it, and gives the date back.
    Google does not say either which `updated` it gives the exceptions that it moves itself: an earlier one than the series', the same, or a later one. The tests run with all three. If one of those it moved is not later than the series, then none of them is by Google's doing, and what is later is a person's.
    If all are later, the time tells nothing, except of what is later by more than a minute.
    Four cases cannot be told, and only in that moment. (1) The exceptions stay behind, the date had a change of its own, and it is the only one: "cancelled" may be Google's own doing, so the date is
    kept, with its change. The same when it had none of its own that we know of: a person may have given it one in that moment, and Google have cancelled it for that. No date is cancelled on such a guess; it stays, and the person cancels it once more. Whether Google left the exceptions behind shows in one that is alive at its old time, or in a cancelled one that nobody has touched since our read (`updatedMin`, by the time that the list itself gives for the calendar, `updated`). A cancelled one alone does not show it: a person may have put it back just before our move, and Google have cancelled it, with all the others, for that. (2) By UTC, the series has cancelled dates only, and a person cancels the neighbour of one of them: 1 and 2 June look like 2 and 3 June. Then the
    person's date stays (`_doubtful`), and those that were cancelled before are cancelled.
    (3) The date in UTC becomes another one with the move, and none of the exceptions that came to a new time is as old as the series: either because Google gives them a later time, or because the one that was cancelled is the only one there is (the others of the series were cancelled dates that are gone, or outside
    the series now). Then a cancelled date can be the person's own on that date, or one that Google brought there from the date beside it, or that the person cancelled there before the move. No date is cancelled on such a guess: it stays, and the person cancels it once more (`_doubtful`). So it is where the series has the very time of a cancelled date both before and after the move (to other days at the same hour): Google may have cancelled one that somebody changed in that instant, and it stays unless the cancel is clearly older or later than our change, or others show that Google leaves them alone (`_at_both`). That is why every move has a journal, also of a series without exceptions. A date that they *changed* in that moment keeps the change,
    on the date that the exception belongs to.
    (4) Google undoes the exceptions when a series gets a new time (*as reported*), and somebody there gives one date something of its own (a time, a title, a place or notes, whichever) in the moment between our read and our move of its series.
    Changing a date gives the series no new `etag`, so our write is not refused, and of a cancelled exception Google promises only [`id`, `recurringEventId` and `originalStartTime`][events]; the answer to our write
    and the instances show the new series. So nothing says any more what that person wrote: that one edit is lost everywhere. What the date had before that comes back from here. Where Google leaves the exceptions or takes them along, the edit is kept.
  - **What our write of a series takes from a date that a person changes just then** is put back: a text that Google wrote over the date's own, or all that it had when Google began with an empty date. Once we have put it back it is no longer ours to judge: then it was a person who changed the series after us.
  - **A date that we write as its series has it** (its own values were taken away here) can arrive just after somebody has changed the series; nothing refuses that. `cfs` on the date says which of its parts were as in the series, and where; if the series is not newer than the date and has something else, the next read puts the date right. So also where somebody had just changed another part of the date: `cfw` then begins with `~`, which is not taken for a date as only we left it, but shows that nobody has touched it since. A date that we have just moved with the series, and whose id is still that of its old time, is ours when it says what we wrote (`cfw`), also when somebody has moved the series once more since.
  - **A date that somebody saves in the instant before our change of its series** gets a copy of all that the series said until then, and nobody gave it that. One rule holds for each field (`followed`): what the date shows of just what the series said until our change goes with the series; only what differs is a person's. It does not count which of the two Google says is the newer, whether it left the date at its old time or took it along, to another day even, what else the series has, or whether somebody has changed the series once more.
    What the series said is in `cfb` on it, or in the journal where there is one (texts as marks). Not for what the date had for its own when we read it last, unless it is a new exception that Google began: who takes the place of a date away says so, also when the series had none until then. While we finish our change, the rule ends five seconds after that arrived, by Google's clock; in what we then read, it holds as [family.md](family.md) says (`Remote.later`). When that was, only the running program knows; after a restart the time of the series itself counts, if nobody has changed it since. Should somebody have chosen just the old value in that very instant, it goes with the series as well.
    The same rule (`follows` in `whose.py`) holds when a *person* changes the series in Google and Google leaves its changed dates as they were: the sync asks it of every reading ([family.md](family.md)).
  - **Our own writes do not make a person's older text newer.** `updated` is that of the last write, also when it was ours and only put something right or took the journal away. So each such write says since when a person's words have been there: `cfu`, that time and a mark of what it is about. While the mark fits, this is the time that counts.
    The series and each date have a time of their own (`Remote.times`).
  - **A date that somebody puts back while we are about to do so** is theirs, as it is then, also when it shows what we had written on it once. And what they said of a date just before our move of its series, and Google left at the old time, is not lost when they change the same date once more before we have brought it over.
  - **A date that our shorter series no longer has** and that somebody changed just before that arrived is taken out there, and what they gave it is kept here (`_tell`): it is there again when the series is. Its changed date in Google goes to the bin. `cfx` on the series names those that we take out so, and is written before the first of them is cancelled: were we stopped, or refused, between the two, they would look like a person's cancels. A name goes from it when the date lives there by another id that we have written since, and the old one is nowhere: a cancel after that is a person's. What `cfx` names is never taken for one, whatever the times and lists say. When a date is put back here, the cancelled exceptions that are left of it from other times of the series are named there as well: moved back to such a time, the series would lose the date again. (Not when somebody puts it back in Google itself: we write nothing then.) It is needed since
    nobody cancelled them: should the series have such a date again, it is an ordinary one. When the series has the date again and the exception is nowhere, its mark is taken off: what is cancelled on that date from then on, a person cancels. If a person then changes the title of the whole series in Google before we have read it, Google may have written that over the date's own title, and then that is what the date has.
  - **A person changes the series after our write of it and before its dates are right.** The journal has the times that the series had by our write (`when`). As long as it still has those, what Google did to the dates is measured from our write;
    a title that the person gave the whole series is then no news of its dates. A date that we have just written ourselves, and that looks different when we read it again, was changed by a person, or by a new title of the series.
  - **A date is changed after we have read them all and before its turn comes.** When we fetch it to write it and it is not as its series any more, we read everything again before we write: the change stays.
  - **A text of one date that a person gives in the same moment as we give that text to the whole series** is lost: Google writes the new one over the date's own, and both look the same afterwards. The same when a person gives the whole series a new title and we give one of its dates another one just then. It is seen as: the date has the text of the series.
  - **A person gives the series another zone before its dates are right.** The hours in the journal are on the clocks of the zone that it names (`zone`). When it is read they become the same moments on the clocks of the zone that the series has by then.
  - **Which edit is newer** is asked of Google's times, corrected by the `Date` of its answers (`ServerClock`): the clock of a home server can be half a minute off.
  - **A person changes what we had just written, and we never had an answer.** The mark on the series or on the date (`cfw`), on a version that we had not read before, shows that our write arrived (`Remote.over`), so what differs from it was said after it. It wins over what we sent, whatever the clock here and Google's say: a date that we cancelled, and that somebody has put back since, stays.
  - **Our journal goes with a copy** that a person makes of the event. It names the event it is about (`of`), so a copy made while we are not done is what Google shows, and has nothing left to be done.
  - **An `EXDATE` for a time that the series does not have** leaves out nothing. It is taken out when the series moves, since it would count as soon as the series gets that time.
  - **404 for a date** can mean that its series was moved and the date has another id: the event is only gone when its series is.
- **When a person moves a whole series in Google**, its changed dates can stay behind at their old time, beside the occurrences they stood for. The next read puts them right in Google: the change goes to the
  same date of the moved series, and the one left behind to Google's bin. One whose date the series no longer has goes there too, and can be restored from it for some time; the hub does not show those either.
  Where Google has undone the changes itself, they are gone there, and so in the family calendar.
- **The nights the clocks change.** Every time is sent with its offset, and which one of a time that comes twice is read from the offset (`second` in [family.md](family.md)).
  Google keeps a moment, so a series whose *first* date begins or ends at a time the clocks skip would be an hour later on all its dates. It is written as a series that begins one step
  earlier, with that date left out (`EXDATE`) and `COUNT` as the date it ends on; `cfa` in the private properties holds what was meant. When somebody gives such a series another end or length there, the date that we left out is still nobody's cancel: it is read as a series that begins after that date (`_begun_ahead`). Not tried with a real account. Where the rule has no such
  form (every other month, first on the 1st), all its dates are an hour later, here as there.
- **Half-written events** are finished by the next read; see the top of `google.py`. The journal names, by the end of their ids, which cancelled dates are from before or left by a move; any other cancelled date is a person's and stays so. So is every new one of a series that only got another end: Google cancels none for that. That holds also when the program was stopped in between, and does not know any more when its write arrived. And a date that was there after our write, and is cancelled when we look once more, a person has cancelled: Google does it with the write or not at all.
- **Ids.** We choose the event id from the key ([a-v and 0-9, never used twice][events]); a used one answers 409.
- **Only what changed is sent** (PATCH, `If-Match`, `sendUpdates=none`), so guests, reminders, video links, colours, visibility, and formatted text in unchanged notes stay as they are.
- **EXDATE** is read as a cancelled date. **RDATE** (extra dates) stays in Google but is not shown on the wall.

| Not ours to change | |
|---|---|
| Birthdays | Shown. They come from Google Contacts |
| Events from Gmail (flights, bookings) | Shown |
| Invitations from others, unless guests may change them | Shown |
| One date of somebody else's series | Shown as an event of its own |
| A calendar shared for looking only | Shown |
| Focus time, out of office, working location | Not read: they belong to a job |

A write to one of these raises `Refused` with a sentence for people, and never reaches Google. `read_only(remote)` tells in advance.

## What cannot be done

**A person renames one date in the same instant in which we rename the series.** When the change of the date reaches Google after our last read and before our `PATCH`, the new name of that date is lost. All calendars are the same afterwards.
The same goes for its place and notes, when we change that field of the series.

- The `PATCH` can have one condition, the etag of the series (`If-Match`). A date of its own is another resource with another etag. Nothing in Google's pages says that making one changes the etag of the series, and there is no
  request that takes conditions on both.
- Google is reported to write a changed field over the exceptions' own. The answer and every later read then show our text. No request returns what was there before: `events` has no history, and `updated` only says that there was a change, which ours was too.
- Reading once more before the `PATCH` makes the window smaller, not zero. It is one request wide already: the event is read, and the next request is the `PATCH`.
- Naming the series' dates one by one instead would make each an exception for ever, and a later rename by a person in Google would no longer reach them.

What was changed before our last read is kept (`test_a_date_renamed_before_we_read_is_kept_and_one_in_the_same_instant_is_not`). A new time for one date also survives, when we change only texts.

**A person changes one date in the same instant in which we move its series.** Where Google undoes the exceptions of a moved series (*as reported*), what that person said is lost; see case (4) above.
There is a way around it: make a new event with the new times and delete the old one. The old event and its changed date are then still in the bin to be read. We do not go that way, on purpose: every move would give the event
another id, and with it lose its links, the guests' answers and what other programs know of it; the guests would get a cancellation and a new invitation; and a program that is stopped between the two requests leaves the event there twice.
That is a high price on every move for a window of milliseconds. The window is as small as it can be: the list with all dates of the series is the last request before the one that moves it.
The same can happen where Google otherwise leaves the exceptions alone: a date cancelled in that instant, or one whose day by UTC becomes another by the move (late in the evening, early in the morning), is afterwards as our own move could have left it. Then it stays, by the same rule as above.

**A date that is to get its own text when its series gets another** is written after the series. `had` in the journal has marks of what it showed before: when a person gives it something else in between (another time), and the date still shows the old text, that text is not theirs, and it gets ours. A date that was to be cancelled, and that a person keeps by such a change, gets the new text of its series in the same way. A date that still shows an old text of its series (`unaware`) is as somebody saved it: when it is saved once more before we have put that right, only the old text is ours to change.

**Google has one time for the whole of a series' own fields.** Somebody renames a series in Google; here the name is changed a little later, by somebody who has not seen that; and then the same series gets another place in Google, all before we read it. The one reading shows a new name and a new place, both with the time of the place.
Nothing says that the name is older than the one given here, and Google's wins. What we had read, or written, before is no news, whatever its time; and an edit of a date has a time of its own. So this takes two edits of the same series there, with one of ours in between, within one round of reading.

## Not sure about the real Google

In the order of what would hurt most. Each needs one try with a real account.

1. The steps for one home above, in Personal mode above all.
2. What changing a series does to exceptions, above all whether their ids and `originalStartTime` are as reported.
3. That `iCalUID=` with `showDeleted=true` gives the master and all exceptions, and that a cancelled date can be brought back with `status: confirmed`.
4. That etags of a series and its exceptions are the same in `list`, `get` and the answer to a write, and that changing one date leaves the master's etag alone. If not, writes are retried more often; nothing is lost.
5. After a person has split a series with "this and following", Google is [reported][r3] to answer 200 and ignore a longer rule. The adapter sees it and says so.
6. How long lists lag behind writes. What was changed since our write is only believed from a list that shows that write, or from three lists (`_since`): what is missing in an old one would pass for an older cancel, and so for a person's. A list older than the master is asked for again; one that is late for a single date is noticed when the news names that date, and the date is then asked for by itself.
7. `originalStart` for all-day events: its form is not documented. There is a second way when it finds nothing.
8. Whether every phone browser goes from the https page to a http address at home without a question.

## If it were given to many homes with one registration

Not planned; for the day somebody wants it. One registration for all would need a domain [proved to be yours][ver], a home page, a privacy policy, and Google's
[review of sensitive scopes][sens] (free; a video of the login; "up to 10 days") before the 101st person. The secret would be in every copy, which Google's
[policy][policy] is against for a web client. All homes would share [10,000 requests a minute][quota]: at two calendars each, 8,000 homes could read every 3 minutes at most.

[device]: https://developers.google.com/identity/protocols/oauth2/limited-input-device#allowedscopes
[web]: https://developers.google.com/identity/protocols/oauth2/web-server#uri-validation
[native]: https://developers.google.com/identity/protocols/oauth2/native-app
[oauth]: https://developers.google.com/identity/protocols/oauth2
[policy]: https://developers.google.com/identity/protocols/oauth2/policies
[sens]: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
[ver]: https://support.google.com/cloud/answer/13464321
[noverify]: https://support.google.com/cloud/answer/13464323
[aud]: https://support.google.com/cloud/answer/15549945
[ghio]: https://discuss.google.dev/t/google-oauth-domain-not-found-for-verified-github-pages-domain/404025
[quota]: https://developers.google.com/workspace/calendar/api/guides/quota
[sync]: https://developers.google.com/workspace/calendar/api/guides/sync
[events]: https://developers.google.com/workspace/calendar/api/v3/reference/events
[r1]: https://github.com/ncukondo/gcal-cli/pull/71
[r2]: https://github.com/TabMail/tabmail-ios/issues/561
[r3]: https://discuss.google.dev/t/google-calendar-api-sometimes-silently-fails-to-update-recurrence-rules/269516

Also read: [errors](https://developers.google.com/workspace/calendar/api/guides/errors),
[etags](https://developers.google.com/workspace/calendar/api/guides/version-resources),
[recurring events](https://developers.google.com/workspace/calendar/api/guides/recurringevents),
[event types](https://developers.google.com/workspace/calendar/api/guides/event-types),
[extended properties](https://developers.google.com/workspace/calendar/api/guides/extended-properties).
