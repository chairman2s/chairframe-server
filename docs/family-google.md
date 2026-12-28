# Google Calendar

`src/chairframe/family/google.py` is the adapter, `tests/family_fakes/google_fake.py` the Google it is tested against.
**It has not met the real Google Calendar**: there was no account and no client id. Everything below is from Google's pages as they
were on 28 December 2026, except where it says *reported*.

## Logging in

A home server has an address like `http://192.168.1.20:8000`. What Google allows:

| Way | Verdict |
|---|---|
| Code on another screen ([device flow][device]) | Not for calendars: only sign-in, Drive files and YouTube scopes are on its list |
| "Web application" client straight back to the home server | No: redirect addresses must be https and [no raw IP address][web] |
| "Desktop app" client, back to `http://127.0.0.1` ([loopback][native]) | Allowed, but a phone has nothing listening there: the person must copy the address from an error page |
| **"Web application" client, back to a static page of ours that passes the answer on** | Chosen |

The parent taps **Google**, picks the account, ticks both boxes, taps **Continue**, and is back in the calendar. The page in between,
[`docs/relay/index.html`](relay/index.html), is one static file. It stores and sends nothing, and forwards only to addresses that exist
inside a home (10/8, 172.16/12, 192.168/16, 127/8, a bare name, `.local`, `.lan`, `.home`, `.internal`, `.home.arpa`) and only to `/family/oauth/google`.
The phone must be on the home Wi-Fi at that moment. The page is needed only while somebody links an account.

Without `GOOGLE_RELAY_URL` the server uses the loopback way with copying (`GoogleLogin.paste`): good enough for trying it out, not for parents.

### What is a secret and what is not

- **The client secret is not one.** It is in every copy of the app we sell, and anybody can take it out. Google [says so itself][oauth] of installed
  apps, but not of the "Web application" type we need: its [policy][policy] tells us to guard it like a password and never to put
  it in a public repository. Keeping it on a server of ours would mean every home depends on that server every hour, for good.
  So: keep it out of git, put it in at build time, and know that Google may object.
- With it somebody could pretend to be ChairFrame, but Google still sends the code only to our page, and the page only into the person's own home network.
- What protects a login is the PKCE verifier, which never leaves the home server; a code seen on the way (the last hop is plain http) is worth
  nothing without it. `state` works once, for 15 minutes. Google's [metadata][meta] lists PKCE `S256`; its page on web clients does not mention it.
- The refresh token **is** a secret. It is only on the home server.

### Scopes

`calendar.events` (read and change events) and `calendar.calendarlist.readonly` (to choose which calendars). Google calls [reading calendar events sensitive][sens],
which means a review, but not restricted, which would mean a paid security assessment. Whether the second is sensitive is shown in the console when it is added.

## What the owner must do

It costs nothing except a domain name, about $10 a year. Google reviews for free.

1. **A domain.** Google wants the home page, the privacy policy and the redirect page on [a domain you have proved is yours][ver]. An address on `github.io` is
   not enough: people [report][ghio] that Google's form turns it down. GitHub Pages with your own domain is fine and free.
2. Put there: a home page that says what ChairFrame does, a privacy policy (what is read, that it stays on the server at home, that nobody else
   gets it, how to delete it), and `docs/relay/index.html`, for example as `https://YOUR-DOMAIN/connect/`.
3. Prove the domain is yours in [Search Console](https://search.google.com/search-console), with the Google account you use below.
4. In the [Google Cloud console](https://console.cloud.google.com): make a project. No billing account is needed.
5. **APIs & Services → Library**: enable **Google Calendar API**.
6. **Google Auth Platform → Branding**: name, logo, support address, home page, privacy policy, and the domain under **Authorized domains**.
7. **Audience**: **External**, then **Publish app**. Do not leave it in *Testing*: there every link [stops after 7 days][aud].
8. **Data Access**: add the two scopes above.
9. **Clients → Create client → Web application**. Authorized redirect URI: the address of the relay page, exactly as in step 2, slash included.
10. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_RELAY_URL` (that same address) for the server.
11. **It works now for the first 100 people**, after a warning, "Google hasn't verified this app". [The 100 are for the whole life of the project][aud] and are not
    given back, so do step 12 before selling.
12. **Verification Center**: ask for the review. It wants a reason for each scope and an unlisted YouTube video, in English, that shows the login with the address bar and
    what the app does with the calendar. Google says [up to 10 days][sens]; another of its pages warns of longer.

## Limits when it is sold

- **Requests.** [10,000 a minute for all homes together, 600 for each person][quota]; a PATCH counts three times. Reading each calendar once a minute, that is
  used up by 5,000 homes with two calendars each. Keep homes × calendars ÷ minutes between reads below 6,000: for 8,000 homes with two calendars, read
  every 3 minutes or slower, at random moments; 10 minutes leaves room for the years after.
- **Cost.** At those limits it is free ("Standard Tier"). More needs the "Scaled Tier", which from 1 April 2027 costs money above 1,000,000 good answers a day.
  8,000 homes × 2 calendars every 3 minutes are 7.7 million.
- A refresh token stops after [six months unused, or when the person takes it back][oauth]; the page then asks for a new login. One Google account can have 100 homes.

## How events are kept

- **Reading.** `events.list` with a [sync token][sync]; 410, or a token Google does not know, reads everything again. An answer without `nextSyncToken` at its end is an error, never "all deleted".
- **A series** is a master and an exception for each date of its own. An exception can come alone in a list, so for each series touched, all of it is read:
  `events.list?iCalUID=…&showDeleted=true` (all parts [have the same iCalUID][events]).
- **Which date an exception is for** is its `originalStartTime`, and that must be the moment the series has on that date now. A cancelled exception with another time is a leftover from
  before the series moved, not a cancelled date.
- **What happens to exceptions when the series changes** Google does not say. *Reported* from trying it ([1][r1], [2][r2]): a changed field is written over the exceptions' own;
  a new time undoes all of them, and deleted dates come back. The adapter puts back what the hub has, whatever Google did; the tests run with this and two other behaviours.
  When a *person* moves a whole series in Google, the changes of its single dates are gone there, and so in the family calendar.
- **Half-written events** are finished by the next read; see the top of `google.py`.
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

## Not sure about the real Google

In the order of what would hurt most. Each needs one try with a real account.

1. That Google accepts a "Web application" secret that is shipped to homes, in its review and after.
2. What changing a series does to exceptions, above all whether their ids and `originalStartTime` are as reported.
3. That `iCalUID=` with `showDeleted=true` gives the master and all exceptions, and that a cancelled date can be brought back with `status: confirmed`.
4. That etags of a series and its exceptions are the same in `list`, `get` and the answer to a write, and that changing one date leaves the master's etag alone. If not, writes are retried more often; nothing is lost.
5. After a person has split a series with "this and following", Google is [reported][r3] to answer 200 and ignore a longer rule. The adapter sees it and says so.
6. How long lists lag behind writes. A list older than the master is asked for again; one that is late only for a single date cannot be told.
7. `originalStart` for all-day events: its form is not documented. There is a second way when it finds nothing.
8. Whether every phone browser goes from the https page to a http address at home without a question.

[device]: https://developers.google.com/identity/protocols/oauth2/limited-input-device#allowedscopes
[web]: https://developers.google.com/identity/protocols/oauth2/web-server#uri-validation
[native]: https://developers.google.com/identity/protocols/oauth2/native-app
[oauth]: https://developers.google.com/identity/protocols/oauth2
[policy]: https://developers.google.com/identity/protocols/oauth2/policies
[meta]: https://accounts.google.com/.well-known/openid-configuration
[sens]: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
[ver]: https://support.google.com/cloud/answer/13464321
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
