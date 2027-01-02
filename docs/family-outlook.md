# Outlook calendars

`family/outlook.py` links a calendar of a Microsoft account (Outlook.com, Hotmail, Microsoft 365) through Microsoft Graph v1.0.
It implements `Service` from [family.md](family.md). Read 28 December 2026.

**No real account has been used yet.** Everything here is proved against `tests/family_fakes/outlook_fake.py`, a pretend Graph written from
the pages listed below. What those pages leave open is under [Not certain](#not-certain), the most dangerous first.

## What the owner must do once

Without this, nobody can link an Outlook calendar. It gives one public number, the client id, which goes into the product.
There is no secret, and no server of ours is involved: each home server talks to Microsoft directly.

1. **Have a directory (tenant).** Since June 2024 an app cannot be registered on a personal account alone [1]. Microsoft's guide asks for an
   Azure account with an active subscription, and links to a free one [2]. Use a work account of the company in that directory,
   not a personal Microsoft account: an app registered with a personal account can never be publisher verified [3].
2. Open <https://entra.microsoft.com> → **Entra ID** → **App registrations** → **New registration**.
3. **Name**: `ChairFrame`. People see it when they log in.
4. **Supported account types**: **Any Entra ID Tenant + Personal Microsoft accounts**. The login uses `/common`, which needs this one.
5. No redirect URI. **Register**.
6. **Authentication** → **Settings** → **Allow public client flows** → **Enabled** → **Save**. Without it the login with a code is refused.
7. **API permissions** → **Add a permission** → **Microsoft Graph** → **Delegated permissions**: `Calendars.ReadWrite`, `User.Read`,
   `offline_access`. No admin consent for these is granted here; each person consents for themselves.
8. **Branding & properties**: the home page, terms and privacy pages, and a publisher domain that you own. Not `*.onmicrosoft.com`.
9. **Overview** → copy **Application (client) ID**. Set it as `MS_CLIENT_ID` on the server.
10. Try it with one Outlook.com account and one work account. Then work through [Not certain](#not-certain).

Do **not** make a client secret: it would be in every home, and a public client needs none.

### Publisher verification

It puts a blue "verified" badge with the company's name on the consent page. Needed [3]:

- a Microsoft AI Cloud Partner Program account (the partner *global* account) that has passed Microsoft's check of the company;
- the directory with the app linked to that account;
- the publisher domain equal to the domain of the e-mail address used in that check, or a DNS-verified domain of the directory;
- a person with the right role in both places, signed in with multifactor authentication.

Then: app registration → **Branding & properties** → **Publisher verification** → enter the Partner One ID.

| | Without | With |
|---|---|---|
| Personal accounts (most families) | They can log in, and the consent page says **Unverified** | The company's name with the badge |
| Work and school accounts | Where risk-based step-up consent is on, people cannot consent themselves to a new unverified app from another directory. An administrator has to | People can consent, where their administrator's policy allows it |

The first row is our reading: Microsoft describes the block for people in *directories* and says nothing of one for personal accounts.

**Cost: none.** "Microsoft doesn't charge developers for publisher verification", and there are no charges for the prerequisites [3]. The registration
and Graph's calendar calls are not billed either, as far as the pages read here say. A free Azure account may ask for a payment card.
The company check in Partner Center takes time and papers: begin early.

## Logging in

Device code flow [4]. `login_start` gives an address and a short code; the person types the code on their phone within 15 minutes; `login_poll` is asked every
`interval` seconds. Nothing has to reach the home server from outside. A personal account is asked to sign in a second time on that page.

Refresh tokens last 90 days since the last use, and each use gives a new one. Microsoft does not revoke the old one [5]. `Tokens` saves the new
one before it uses the access token and keeps the one before it, so a crash at any point leaves one that works. A changed password ends them: `Denied`, and
the person logs in again.

## How it works

| | |
|---|---|
| One series | the master, its `exceptionOccurrences` and `cancelledOccurrences`, read in one request [6][7]. The etag covers all of them. Exchange keeps their dates [in the zone of the series](https://learn.microsoft.com/en-us/openspecs/exchange_server_protocols/ms-oxocal/cf7153b4-f8b5-4cb6-bf14-e78d21f94814), not in UTC, so a series that moves to another time of day leaves none on its neighbour's date |
| What is new | a list of all events with their `changeKey`, compared with the last one, and `calendarView/delta` [8] for series where one date changed. The delta is only a hint: v1.0 has it for a window of dates only, it names deleted occurrences without their series, and people report that it misses deleted series. Everything is read once a day |
| Deleted | not in the list, and not found when asked for. An empty list alone deletes nothing |
| Same event twice | our key is in an extended property that `create` searches for first [9]; `transactionId` is made from the key and the calendar, so a create that arrives late makes no second one, and two calendars of one mailbox do not get one event for two. Not documented: whether it counts in a calendar or in the whole mailbox. An answer that is an event of another calendar is never taken for ours. If the event with that id was deleted, the key's next id is used. Not documented: what `transactionId` gives after a delete. So each request has a mark of its own too, and one that arrives after all is known by it (family.md, "Never deleted on a guess") |
| Which edit is newer | Outlook's times are corrected by the `Date` of its answers, should the clock here be wrong |
| A series only on nights that skip its time (last Sunday of March, 02:15) | No other date tells its time of day: it is kept as Outlook shows it, 03:15 |
| Two writers | the state is read and compared before each write, and `If-Match` is sent. Only fields that changed are sent. After a change we look whether it is still in the calendar: Outlook may change one that somebody has just put in Deleted Items, and then the change made here wins over that delete and the event is made again. After a delete the event is read once more: if Outlook ignored `If-Match` and an edit went with it, it comes in again. Where a deleted event cannot be read, an edit in the instant between is lost |
| Texts | sent as plain text; Outlook makes HTML of it. A body people wrote is not touched unless the notes changed. The block with the link of an online meeting stays, as Microsoft requires [10] |
| Time zones | Windows names [11]. `Europe/Oslo` and `Europe/Berlin` are the same zone in Outlook, so the event also remembers ours |
| A date Outlook refuses | the other dates are written, `update` raises `Refused` with Outlook's words, and `fits` repeats them. It is not asked for again until the event changes or the server restarts. Until then it is reported as it was before, not as done and not as taken away |
| A copy a person made | carries all our properties. `ChairFrameBorn` is another random value each time we make an event, so of those with the same one the first is ours and the others are copies. Which one was the first is remembered in the sync token, also when it is gone: a copy of a copy is no event of ours either. |
| A series that starts in the hour the clocks skip | read in UTC, 02:30 looks like 03:30 on that date, so the time of day is taken from another date of the series; from a changed one only when it comes to the same as the first date shows. When no other date shows it, the time that we knew stands, as long as the first date shows what the clocks make of it. What we write into such a series says its times in our state too, so they are known when all its other dates have been changed or cancelled |
| Cut off in the middle | the marker described at the top of `outlook.py` |
| Our change arrived, and a person took it back | our state on the event says what it was made of (`wrote`), and the version that we knew is another one by then |

Not touched by us: guests, reminders, categories, colours, attachments, how free or busy it shows.

### What Outlook cannot hold

`fits()` says these in words, and the event then stays on the wall:

- hourly rules; more than one weekday-in-month or day of the month ("the 1st and 15th"); several months of the year; week numbers; the fifth Tuesday;
- day 29, 30 or 31 "only in months that have it", and 29 February: Outlook takes the last day of a shorter month [12]. "The last day of the month" works;
- an interval over 99 or more than 999 times [12][13];
- a repeating event whose first date is not one its rule gives;
- one date moved to or past the day of its neighbour [10]. A daily event can therefore never have a date moved to another day;
- a repeating event that lasts into its next time;
- events over five years [14]; the zone `Antarctica/Troll`.

Titles and places are cut at 255 characters in Outlook [15]; the whole text stays with us.

### Meetings

- **Someone else organises it**: never written. `update` returns it as it is, `delete` leaves it. `Remote.raw["read_only"]` has the words.
- **The person organises it and it has guests**: Outlook mails the guests on every change, and once more for each date that was changed separately [10]; deleting
  it sends a cancellation [16]. Graph has no switch for this. We therefore write to a meeting only when something Outlook shows has changed. Moving a
  series with single-date changes, or bringing back a cancelled date, takes several requests, and so may send several mails.

### What a person's own change does

- Moving a whole series in Outlook makes Outlook forget its single-date changes. We report that as it is.
  When it is we who give the series another time or length, we put back what its dates had, one request each. Somebody who changes one of those dates between the two requests keeps what they wrote, and the date keeps what it had besides. One thing is not seen then: just the time that the series had until that moment. It reads as what Outlook left behind, and the date goes along with its series.
- "This and all later dates" in Outlook ends one series and starts another. The new one is an event of its own here.

### A person edits a date while a change of ours waits

A rewrite of a series takes several requests, and we can be cut off after each of them: a state on the event says what is still to be written (`todo`). To bring a cancelled date back the event is a single one for a moment (`via` in the state), and the request that gives it its rule again says so too (`via: over`):
if it is a single event after that, a person made it one. Dates that we were to write and certainly have not are remembered until they are written, so what a person gives such a date is merged with what it was to have. This is known only in the running process. Notes that are those of the series but for an empty line are the app's copy, and take nothing away. Outlook empties the single dates when the time or the rule is written.

- **A person moves the series while its dates wait to be written again.** They had lost what they had by our write, not by that person's: it is still reported, for the dates that the series has now, and written again. Whether
  some had been written already, and were dropped by that person's move, cannot be told: those are kept too.
- **A date in Outlook can hold a copy of a text that the series had.** With each write of the series the marker says which texts of a date were only the series' (as marks, not as text), so a copy that stayed behind is nobody's edit.
- **A date that somebody saved just before our change of its series** becomes an exception with the old texts and times of the series, and Outlook does not give it the new ones. Each part that shows only what the series said before our write follows the series (`_saved_only`); what that person gave it stays. Should we be stopped before that is put right, or the series be changed again, by us or in Outlook, the sync knows what it said before and asks the same rule of the next reading (`follows` in [family.md](family.md)): nothing more than that has to be in our state on the event. So a series renamed in Outlook has its new name on its changed dates as well, unless the date was given another name there itself. A date that is seen without something that it had was robbed of it by Outlook only when we wrote times or a rule (`_dropped`); after a write of a text alone a person took it away. That a date we were still to write does not have its own name yet says nothing, also when somebody has saved it meanwhile and we were stopped.
- **What our own marker says of dropped dates outlives a second change.** Not only a move makes Outlook forget the single dates, so does the moment as a single event (`_dropped`). When somebody changes a text of the series before we are done, the new marker still says so.
- **A cancelled date that is to come back** is noted before anything of it is done. When somebody gives the series another pattern right then, Outlook still shows the date cancelled: that is the old cancel, not a new one, and the date still comes back. Should Outlook then refuse the series as it is now (another date does not fit its new pattern), nothing more is tried, and `back` in our state names the date with what it has here: as long as it is still cancelled there, that is still the old cancel. The date stays in all other calendars, and the settings page says what does not fit.
- **A length that Outlook cannot hold.** Somebody may make the event longer in the moment that it is a single one, longer than the time to the next date of its rule. Outlook then refuses the rule. The edit is kept in ChairFrame and in the other calendars, and Outlook shows the first date only, until the event gets shorter. The account then says that this event is not up to date there, and why (`partly` in what the adapter reports). So it does for a date that Outlook refuses while we do the rest of a change that was cut off.
- **A date that a person changes in the instant before our move, or our shorter rule, arrives** is dropped by Outlook with all the other exceptions, and where the change does not give the series another version, nothing refuses our write and nothing shows it afterwards. That is an accepted limit; it is the same as with a move in Google.
- **Notes that differ by empty lines only** are the same notes, for a date as well as for its marks: Outlook's apps drop one when they save a date again.
- **What a date had, and was dropped by our own write, counts as its own** when something else has to be decided meanwhile (`Service.recall`): the adapter asks the sync for what the date was known to have before it writes the rest.
- **Our properties go with a copy that a person makes.** What is still to be done or remembered (`todo`, `kept`, `back`) names the event it is about (`of`), so a copy made just then is what Outlook shows, and does not take over the dates of the original.
- **Moved to the other linked calendar, and deleted there before we have read either.** We have a copy of our own there, and the event stood beside it for a moment. What Outlook tells of that is what it tells of an event that was deleted where it was. So it counts as a deletion, and our copy goes too. In Google and Apple the event stays (family.md, Sync). Deleting our copy and not the one that was moved is fine here as well.
- **Bringing back one cancelled date** makes the event a single one for a moment. Graph has no other way, and nothing says that another rule would do it, so that moment cannot be avoided. A person who moves the event in it moves the series: its rule stays, and it goes on from there.
- **Each part of a date for itself**: title, place, notes, and the times together. What a date shows only as its series does was dropped by us, not by the person who has just changed something else in it: it is still written. What it has of its own is the person's.
- The dates are written in a fixed order, the cancelled ones first. So a date that is as it is to be shows that those before it have been written: a part that is missing in one of those was taken away by a person, and stays away. Unless the date had no such part before our change either and nothing of ours shows on it: then our write has not come there, and nobody took anything away.
- An edit of a date that we were about to cancel wins, with what that date had.
  This is also so for a date that was cancelled long ago, and that Outlook shows again for a moment because our write gave the series another rule: who changes it in that moment sees it there and wants it.
- **A date gets the old text of its series** when somebody renames the series just before we write that date. It is read again after the write and gets the new text.
- **An event kept in UTC** is written in UTC, and the state says which of its times is the second one of the night the clocks go back.
- **Not to be told**: we are cut off right after a date was written and before the next, and just then a person takes one part of that date away, so that it is as in the series, and changes another part too. The part that they took away is written again.

## Not certain

To try with a real Outlook.com account **and** a Microsoft 365 account, in this order. The fake has a switch for those marked ⇄, and the tests run both ways.

1. **Is `If-Match` honoured for events?** ⇄ Microsoft's page for updating events does not mention it; only the general list of errors has 412. If not, a person's edit of
   the *same field* in the fraction of a second between our reading and writing is lost. So the event is read last: whether it is still in the calendar is asked before that, and once more after the write. We do not lean on it alone:
   the adapter remembers the version that any answer had last for an event, a list that asks for ids only too, and does not write against an older one; it reads again and merges. What is left is an accepted limit, of a server that ignores the condition only:
   an edit that comes after the last answer that showed this event's version, and before our write. Where the condition is honoured, that write is refused (412).
2. **How large may an extended property be?** The marker holds all single-date changes of a series. If a very long one is refused, nothing has been written, and the
   account says so.
3. **Which changes make Outlook forget single dates?** ⇄ Documented for Exchange ActiveSync only (times or rule). Dates that survive are handled.
4. **Does a cancelled date come back** when the series is made a single event (`recurrence: null`) and then a series again in the next request? Graph has
   no other way. If not, we say so in words and the date stays cancelled there.
5. **Does the master get a new `changeKey` when one date changes?** ⇄ If not, and the calendar has no delta either, such a change is seen at the next daily reading. And a write of the series is then not refused when a person has just changed a date. We read the dates again after our write and merge what is new there. Only when the write gives the series new times or another rule has Outlook dropped the date before anybody could read it: an edit made in the fraction of a second between our reading and that write is lost.
6. **Can exceptions and extended properties be read in one request?** ⇄ If refused, two are used.
7. **Does an event in Deleted Items still answer to its immutable id?** ⇄ Assumed yes; we check that it is in the calendar by its `iCalUId` ⇄. If that filter is
   refused, the calendar's ids are listed, twice, before anything counts as deleted.
8. **Is delta there for calendars other than the main one in v1.0?** ⇄ Microsoft's pages disagree. If not, the list alone is used.
9. **All-day events**: ⇄ midnight in the zone asked for, or converted to it. Both are read right. A single date that was saved after the home had moved can have the midnights of another zone than its series: its own `originalStartTimeZone` says which, when both ends are midnight there.
10. **Zones that are new in Unicode's table** (such as "Alberta Standard Time") may be refused by Exchange; the event then stays on the wall with the reason.
11. **What is left when the last date of a series is deleted.** Not in the fake.
12. **Does Outlook take a series whose first date starts in the hour the clocks skip**, and keep its time of day for the other dates? The fake says yes.
13. **`31`** in a monthly rule as "the last day" is documented for Exchange Web Services and Planner, not for Graph's events.

## Read

1. <https://learn.microsoft.com/entra/identity-platform/reference-breaking-changes> (June 2024)
2. <https://learn.microsoft.com/entra/identity-platform/quickstart-register-app>
3. <https://learn.microsoft.com/entra/identity-platform/publisher-verification-overview>, <https://learn.microsoft.com/entra/identity-platform/howto-configure-publisher-domain>
4. <https://learn.microsoft.com/entra/identity-platform/v2-oauth2-device-code>
5. <https://learn.microsoft.com/entra/identity-platform/refresh-tokens>
6. <https://learn.microsoft.com/graph/api/resources/event>
7. <https://learn.microsoft.com/graph/api/event-get>, <https://learn.microsoft.com/graph/api/event-list-instances>
8. <https://learn.microsoft.com/graph/api/event-delta>, <https://learn.microsoft.com/graph/delta-query-events>, <https://learn.microsoft.com/graph/delta-query-overview>;
   missed deletions: <https://learn.microsoft.com/answers/questions/2123396/graph-api-calendar-delta-queries-not-reflecting-re>
9. <https://learn.microsoft.com/graph/api/singlevaluelegacyextendedproperty-get>
10. <https://learn.microsoft.com/graph/api/event-update>
11. <https://learn.microsoft.com/graph/api/resources/datetimetimezone>, <https://github.com/unicode-org/cldr/blob/main/common/supplemental/windowsZones.xml>
12. <https://learn.microsoft.com/exchange/client-developer/web-service-reference/absolutemonthlyrecurrence>, <https://learn.microsoft.com/graph/api/resources/recurrencepattern>, <https://learn.microsoft.com/graph/outlook-schedule-recurring-events>
13. <https://learn.microsoft.com/exchange/client-developer/web-service-reference/numberofoccurrences>, <https://learn.microsoft.com/graph/api/resources/recurrencerange>
14. <https://learn.microsoft.com/exchange/client-developer/web-service-reference/responsecode>
15. <https://learn.microsoft.com/exchange/client-developer/web-service-reference/subject>
16. <https://learn.microsoft.com/graph/api/event-delete>
17. <https://learn.microsoft.com/graph/outlook-immutable-id>, <https://learn.microsoft.com/graph/throttling>, <https://learn.microsoft.com/graph/throttling-limits> (10,000 requests in 10 minutes and four at a time, for each app and mailbox)
