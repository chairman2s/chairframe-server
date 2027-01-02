"""Google Calendar (API v3). What it rests on, with links: docs/family-google.md.

**One Series is several resources in Google**: a master, and an exception for each changed or cancelled date, each
with its own etag. They are read together (`events.list?iCalUID=`) into one `Remote` whose etag covers all of them, so
somebody changing one date makes `update` raise `Changed`.

**A half-written change is never read as a person's.** Google has no write over several events, and changing the master
wipes what single dates had of their own (all of it when the time changes, else the fields that were changed). So when
one update takes more than one request, the first one, which changes the master, also carries a *journal* in the
master's private properties (`cfj…`): the single-date changes that were meant, and fingerprints of the single dates as
they were. Google takes or refuses the two together. Whoever reads a master with a journal, `get` and `changes` too,
first finishes the write, and the last request takes the journal away. A date that looks neither as it was, as Google
leaves it, nor as it was meant, has been changed by a person since: it is left alone and `update` raises `Changed`.
If finishing fails the read fails with `ServiceDown`; a half-written state is never returned.

**A series that a person moves in Google can leave its changed dates behind**, at their old time and beside the
occurrences they stood for. A read puts them right, by the same journal: the change goes to the occurrence of its date
now, and the one left behind goes to Google's bin. So does one whose date the series no longer has; the hub does not
show those either. Google does not say what happens to them, so this is done wherever they are found.

**Every time that is sent names its offset**, or the hour that is there twice, or never, would be Google's to guess.

**Our own writes are not newer than the hub.** Each event we write carries a fingerprint of what we wrote (`cfw`, and
`cfd` for all single dates together). While it still fits, nobody has touched the event since, and it does not count
in `Remote.updated` and `times` (0.0: only ours). So a write whose answer was lost cannot beat a later edit in the hub.
A write that only puts right, or finishes, what holds a person's words says since when they are there (`cfu`).

**Never doubled.** The event id is made from the key. A deleted id cannot be used again: the next one has a higher
generation, kept in `cfgen`. `Remote.key` is only given when id, key and generation agree, because Google
copies the private properties when a person duplicates or splits an event.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import html
import json
import logging
import os
import re
import secrets
import threading
import time
import zlib
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from ipaddress import IPv4Address, IPv4Network, ip_address
from typing import Any, Protocol
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx

from . import recur
from . import series as canonical
from .model import Changed, Changes, Closed, Denied, Remote, Series, ServerClock, ServiceDown, may_have_acted, undone
from .whose import OURS, PARTS, SAME, SOON, follows, whose

log = logging.getLogger(__name__)

API = "https://www.googleapis.com/calendar/v3"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
LIST_SCOPE = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"

# Working locations, focus time and out-of-office are a job's, not a family's: they are not read at all.
EVENT_TYPES = ("default", "birthday", "fromGmail")
_KEY, _GENERATION, _WROTE, _DATES, _SINCE, _JOURNAL = "cfkey", "cfgen", "cfw", "cfd", "cfu", "cfj"
_AHEAD = "cfa"  # see _ahead
_OUTSIDE = "cfx"  # see _Group.outside
_THEIRS = "~"  # before that mark on a date: what we wrote has something in it that a person had just said
_FOR = "cft"  # on a date: the change of its series that it was written for
_BEFORE = "cfb"  # on a series: what it said before our last change of its texts or times; see _Group._unaware
_SAME = "cfs"  # on a date: where we wrote it, and what of it was as in its series then
_CHUNK = 1000  # a property's value may have 1024 characters, longer ones are cut without a word
_MAX_JOURNAL = 24_000  # all properties of an event: 32 kB
_MAX_NOTES = 8192
_ONE_BY_ONE = 0.002  # seconds: nor older by more than this for each of them, should it write them before the series
_SAME_WRITE = 60.0  # seconds: what Google writes to the exceptions of a series together with it is not later than this
_ENDS = ("start", "end")
_TEXTS = {"title": "summary", "location": "location", "notes": "description"}
_BUSY = ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded")

Raw = dict[str, Any]


class Refused(Exception):
    """Google says no to this write, and will say so again. The text is for people. (sync.py knows it by its name.)

    `read_only`: the person may see this event but not change it. `bad_request`: a 400.
    """

    def __init__(self, message: str, read_only: bool = False, bad_request: bool = False) -> None:
        super().__init__(message)
        self.read_only, self.bad_request = read_only, bad_request


_AT_ONCE = 0.02  # seconds: with a series, Google writes its dates; they say nothing of when we wrote them
_JUST_BEFORE = 60.0  # seconds, by Google's clock: longer than our write of one event is under way
# What a person can give an event in Google that is no part of ours, and that a new one can be made with
_EXTRAS = ("colorId", "reminders", "transparency", "visibility")


class _Conflict(Exception):
    """412."""


class _Gone(Exception):
    """404 or 410."""


class Access(Protocol):
    """Where the adapter gets its access token; `TokenSource` is one."""

    def access(self, stale: str = "") -> str:
        """A token that works now; not `stale`, which Google has just turned down. Raises Denied, ServiceDown."""
        ...


# -- text --------------------------------------------------------------------------------------------------------------

_TAG = re.compile(
    r"</?(?:a|abbr|b|big|blockquote|br|code|div|em|font|h[1-6]|hr|html-blob|i|img|li|ol|p|pre|s|small|span|strike|"
    r"strong|sub|sup|table|tbody|td|th|thead|tr|tt|u|ul|wbr)(?:\s[^<>]*)?/?>",
    re.I,
)
_LINK = re.compile(r"<a\s[^<>]*?href=[\"']?([^\"'\s>]+)[^<>]*>(.*?)</a\s*>", re.I | re.S)


def notes_from_google(description: str) -> str:
    """A description may be HTML or plain text, and nothing says which: known tags and entities are HTML."""

    def link(m: re.Match[str]) -> str:
        shown = _TAG.sub("", m[2]).strip()
        return shown if m[1].removeprefix("mailto:") in (shown, shown + "/") else f"{shown} ({m[1]})"

    out = _LINK.sub(link, description)
    out = re.sub(r"<br\s*/?>|</(?:p|div|li|tr|h[1-6]|blockquote|pre)\s*>(?!\s*\Z)", "\n", out, flags=re.I)
    out = re.sub(r"<li(?:\s[^<>]*)?>", "• ", out, flags=re.I)
    return canonical.text(html.unescape(_TAG.sub("", out)).replace("\xa0", " "))


def notes_for_google(notes: str) -> str:
    """Plain text as it is, unless Google and we would read it as HTML."""
    return notes if notes_from_google(notes) == canonical.text(notes) else html.escape(notes, quote=False)


def event_id(key: str, generation: int = 0) -> str:
    """The id of the event for a key: 0-9 and a-v, as Google wants it."""
    digest = hashlib.sha256(f"chairframe\0{key}\0{generation}".encode()).digest()
    return base64.b32hexencode(digest).decode().rstrip("=").lower()


# -- one event with its single dates -----------------------------------------------------------------------------------


def _private(raw: Raw) -> dict[str, str]:
    return (raw.get("extendedProperties") or {}).get("private") or {}


def _print(content: Any) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:12]


def _stamp(raw: Raw) -> float:
    try:
        return datetime.fromisoformat(raw.get("updated") or "").timestamp()
    except ValueError:
        return 0.0


def _zone(name: Any) -> str:
    try:
        ZoneInfo(name)
    except Exception:
        return ""
    return name


def _instant(local: str, tz: str) -> datetime:
    return datetime.fromisoformat(local).replace(tzinfo=ZoneInfo(tz or "UTC")).astimezone(UTC)


def _local(when: Raw, tz: str) -> str:
    """Google's start or end in a zone, as a Series has it."""
    if when.get("date"):
        return when["date"]
    at = datetime.fromisoformat(when["dateTime"])
    if at.tzinfo is None:
        at = at.replace(tzinfo=ZoneInfo(_zone(when.get("timeZone")) or tz))
    return at.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")


def _moments(start: str, end: str, tz: str, second: Collection[str] = ()) -> tuple[datetime, datetime]:
    """In UTC; which one of a time that comes twice, and where one goes that the clocks skip: docs/family.md."""
    return recur.moments(datetime.fromisoformat(start), datetime.fromisoformat(end), tz, second)


def _when(start: str, end: str, tz: str, second: Collection[str] = ()) -> dict[str, Raw]:
    """For a PATCH: null takes the other form away."""
    if len(start) == 10:
        return {n: {"date": at, "dateTime": None, "timeZone": None} for n, at in zip(_ENDS, (start, end), strict=True)}
    at = [t.astimezone(ZoneInfo(tz)).isoformat() for t in _moments(start, end, tz, second)]
    return {n: {"date": None, "dateTime": t, "timeZone": tz} for n, t in zip(_ENDS, at, strict=True)}


def _clock(raw: Raw, tz: str) -> tuple[str, str, list[str]]:
    """Start, end and `second` of an event in a zone."""
    return _local(raw["start"], tz), _local(raw["end"], tz), [n for n in _ENDS if _second(raw[n], tz)]


@dataclass
class _Ahead:
    """How a series is written whose first time the clocks skip."""

    series: Series
    out: list[str]  # its dates before the first one, which are left out
    mark: str

    def body(self) -> Raw:
        s = self.series
        rule = "RRULE:" + canonical.rule_for_ical(s.rrule, s.start, s.tz)
        at = ",".join(re.sub("[-:]", "", d + s.start[10:]) + "00" for d in self.out)
        return {**_when(s.start, s.end, s.tz), "recurrence": [rule, f"EXDATE;TZID={s.tz}:{at}"]}


def _ahead(s: Series) -> _Ahead | None:
    """A series at 02:30 whose first night has no 02:30 would be at 03:30 on all its dates in Google. So it begins on an
    earlier date there, which is left out. None: there is no need to, or no way."""
    if not s.rrule or s.all_day or canonical.on_the_clock(s.start, s.end, s.tz)[:2] == (s.start, s.end):
        return None
    first = date.fromisoformat(s.start[:10])
    parts = dict(p.split("=", 1) for p in s.rrule.split(";"))
    back = {"DAILY": 1, "WEEKLY": 7}.get(parts["FREQ"], 0) * int(parts.get("INTERVAL", 1)) or 1
    new: dict[str, str | None] = {}
    by = {p for p in parts if p.startswith("BY")}
    if parts["FREQ"] == "MONTHLY" and not by:
        new["BYMONTHDAY"] = str(first.day)
    elif parts["FREQ"] == "YEARLY" and by <= {"BYMONTH"}:
        new |= {"BYMONTH": parts.get("BYMONTH", str(first.month)), "BYMONTHDAY": str(first.day)}
    if count := int(parts.get("COUNT", 0)):
        days = _dates(s, first, count)
        if len(days) < count:
            return None
        new |= {"COUNT": None, "UNTIL": f"{days[-1]:%Y%m%d}"}
    before = (first - timedelta(days=back)).isoformat()
    start, end = canonical.on_date(s.start, s.end, before)
    ahead = replace(s, start=start, end=end, rrule=recur.written(s.rrule, **new), overrides={}, second=[])
    if canonical.on_the_clock(start, end, s.tz)[:2] != (start, end):
        return None
    if _dates(ahead, first, 60) != _dates(s, first, 60):
        return None
    out = [d.isoformat() for d in recur.dates(ahead, date.fromisoformat(before), first)]
    return _Ahead(ahead, out, json.dumps([s.start, s.end, s.rrule]))


def _dates(s: Series, first: date, n: int) -> list[date]:
    """The first n, or as many as there are."""
    days, found = 400, []
    while len(found) < n and first.toordinal() + days < date.max.toordinal():
        found = recur.dates(s, first, first + timedelta(days=days))
        days *= 4
        if days > 400_000:
            break
    return found[:n]


def _meant(master: Raw, s: Series) -> Series:
    """What it is that begins on an earlier date there, unless a person has changed that."""
    try:
        start, end, rrule = json.loads(_private(master)[_AHEAD])
        meant = replace(s, start=start, end=end, rrule=rrule)
        ahead = _ahead(meant)
    except (KeyError, ValueError, TypeError):
        return s
    if ahead is None:
        return s
    there = canonical.canon(ahead.series, s.tz)
    same = there and (there.start, there.end, there.rrule) == (s.start, s.end, s.rrule)
    return meant if same else s


def _begun_ahead(master: Raw, s: Series, out: Collection[str]) -> Series:
    """A person has changed the repetition or the length of such a series. The dates that we left out are still not
    cancelled by anybody: it begins after them."""
    try:
        start, end, rrule = json.loads(_private(master)[_AHEAD])
        ahead = _ahead(replace(s, start=start, end=end, rrule=rrule))
        was = date.fromisoformat(start[:10])
    except (KeyError, ValueError, TypeError):
        return s
    if ahead is None or ahead.series.start != s.start or not out or not set(ahead.out) <= set(out):
        return s
    before = [d.isoformat() for d in recur.dates(s, date.fromisoformat(s.start[:10]), was)]
    left = _dates(s, was, 60)
    if not left or not set(before) <= set(ahead.out):
        return s
    start, end = canonical.on_date(s.start, s.end, left[0].isoformat())
    rule = s.rrule
    if count := dict(p.split("=", 1) for p in rule.split(";")).get("COUNT"):
        rule = recur.written(rule, COUNT=str(int(count) - len(before)))
    begun = replace(s, start=start, end=end, rrule=rule)
    return begun if _dates(begun, left[0], 60) == left else s


def _is_ahead(master: Raw, s: Series) -> bool:
    """Whether it is read as something else than its start says."""
    return bool(s.rrule) and _AHEAD in _private(master) and _local(master["start"], s.tz or "UTC") != s.start


def _second(when: Raw, tz: str) -> bool:
    """Whether it is in the hour that is there twice, the second time."""
    if when.get("date"):
        return False
    at = datetime.fromisoformat(when["dateTime"])
    return at.tzinfo is not None and _instant(_local(when, tz), tz) != at.astimezone(UTC).replace(second=0)


def _without_nulls(when: Raw) -> Raw:
    return {k: v for k, v in when.items() if v is not None}


def _texts(raw: Raw) -> dict[str, str]:
    return {
        "title": canonical.text(raw.get("summary")),
        "location": canonical.text(raw.get("location")),
        "notes": notes_from_google(raw.get("description") or ""),
    }


CANCELLED = {"cancelled": True}


@dataclass(slots=True)
class _Group:
    master: Raw
    singles: dict[str, Raw]  # by id
    home: str
    # from here on: read out of the above
    series: Series = field(default_factory=Series)  # without overrides
    dates: dict[str, tuple[Raw, dict[str, Any]]] = field(default_factory=dict)  # what each exception is now
    skipped: set[str] = field(default_factory=set)  # by EXDATE
    strays: list[Raw] = field(default_factory=list)  # alive, but at a time the series no longer has
    astray: dict[str, dict[str, Any]] = field(default_factory=dict)  # of these: what they say of a date it still has
    unaware: dict[str, dict[str, Any]] = field(default_factory=dict)  # what is meant with a date, see `_unaware`
    asof: str = ""  # when anything in the calendar had last changed as this was read; Google's own clock
    ours: Mapping[str, float] = field(default_factory=dict)  # event → when our last change of it arrived, by that clock

    def __post_init__(self) -> None:
        self.read()

    def read(self) -> None:
        m, self.dates, self.skipped, self.strays, self.astray = self.master, {}, set(), [], {}
        self.unaware = {}
        tz = _zone(m["start"].get("timeZone")) or self.home
        lines = [x.strip() for x in m.get("recurrence") or []]
        rule = next((x for x in lines if x.upper().startswith("RRULE:")), "")
        s = Series(
            start=_local(m["start"], tz), end=_local(m["end"], tz), all_day="date" in m["start"], tz=tz, rrule=rule
        )
        if not lines:
            s.second = _clock(m, tz)[2]
        for f, v in _texts(m).items():
            setattr(s, f, v)
        self.series = s = canonical.canon(s, self.home) or s
        meant = _meant(m, s)
        if meant is not s:  # unless someone has put back the date that is only there to begin on
            out = {d for line in lines if line.upper().startswith("EXDATE") for d in self._exdates(line)}
            if (ahead := _ahead(meant)) and out.issuperset(ahead.out):
                self.series = s = meant
        elif _AHEAD in _private(m) and s.rrule:
            out = {d for line in lines if line.upper().startswith("EXDATE") for d in self._exdates(line)}
            self.series = s = _begun_ahead(m, s, out)
        if not s.rrule:
            return
        for line in lines:
            if line.upper().startswith("EXDATE"):
                self.skipped |= {d for d in self._exdates(line) if canonical.has_date(s, d)}
        for raw in self.singles.values():
            original, dead = raw.get("originalStartTime") or {}, raw.get("status") == "cancelled"
            day = self._day(original)
            if day and canonical.has_date(s, day):
                self.dates[day] = (raw, CANCELLED if dead else self._content(raw, day))
                if dead and self.outside(day):
                    self.unaware[day] = self.pattern(day)
                self._unaware(day, raw)
            elif not dead:
                self.strays.append(raw)
        for raw in sorted(self.strays, key=_stamp):  # the last one said it last
            day = self._old_day(raw.get("originalStartTime") or {})
            if day and day not in self.dates and day not in self.skipped and canonical.has_date(s, day):
                self.astray[day] = self._content(raw, day)
                self._unaware(day, raw)

    def outside(self, day: str = "") -> list[str]:
        """The exceptions that we cancelled because the series did not have their date any more. Should it have the date
        again, then nobody has cancelled that. `day`: only those for it, also when Google has taken it to a new time."""
        marks = (_private(self.master).get(_OUTSIDE) or "").split()
        if not day or not marks:
            return marks
        there, its = {_dead(i) for i in self.singles}, _dead(self.dates[day][0]["id"])
        return [x for x in marks if x == its or (x not in there and x[1:9] == day.replace("-", ""))]

    def with_marks(self, more: Collection[Raw]) -> str | None:
        """`outside`, and these."""
        return " ".join(list(dict.fromkeys([*self.outside(), *(_dead(x["id"]) for x in more)]))[-50:]) or None

    def done_for(self) -> set[str]:
        """Those of `outside` that are nowhere, though the series has their date again: what is cancelled on that date
        from now on, somebody cancels."""
        there, out = {_dead(i) for i in self.singles}, set()
        for x in self.outside():
            day = f"{x[1:5]}-{x[5:7]}-{x[7:9]}"
            if x in there or not canonical.has_date(self.series, day):
                continue
            raw, now = self.dates.get(day, ({}, CANCELLED))
            # One that we have written since, where it is now, is no longer the one that we cancelled
            if not raw or (now != CANCELLED and (_private(raw).get(_SAME) or "").split()[:1] == [_dead(raw["id"])]):
                out.add(x)
        return out

    def _unaware(self, day: str, raw: Raw, sure: bool = False) -> None:
        """We wrote a date as the series had it, and somebody had changed the series just before that arrived, which
        nothing refuses: the date has another version than its series. It is to be as the series is now. `sure`: an
        earlier reading has shown that, and the series has been changed once more since."""
        now = self.astray.get(day) or self.dates[day][1]
        if meant := self._left(day, raw, now):
            self.unaware[day] = meant
            return
        same = (_private(raw).get(_SAME) or "").split()
        # With another id it has gone along with the series since, and has a later time by that
        later = _stamp(raw) - _stamp(self.master)
        if same[:1] != [_dead(raw["id"])] or now == CANCELLED or not (sure or _AT_ONCE < later <= _JUST_BEFORE):
            return  # much later: somebody has put the date back since, with the texts it had
        if (_private(raw).get(_WROTE) or "").removeprefix(_THEIRS) != self.print(now):
            return  # somebody has changed it since
        pattern = self.pattern(day)
        meant = now | {f: pattern[f] for f in _TEXTS if f in same}
        if "start" in same:
            meant = {f: v for f, v in meant.items() if f != "second"} | {n: pattern[n] for n in _ENDS}
        if meant != now:
            self.unaware[day] = meant

    def _left(self, day: str, raw: Raw, now: dict[str, Any]) -> dict[str, Any] | None:
        """Somebody saved a date just before our change of its series, and Google left it as it was. None: there is no
        such thing."""
        private = _private(self.master)
        if now == CANCELLED or _BEFORE not in private:
            return None
        try:
            before = json.loads(private[_BEFORE])
        except ValueError:
            return None
        meant = self.followed(day, raw, now, before)
        return meant if meant != now else None

    def followed(
        self,
        day: str,
        raw: Raw,
        now: dict[str, Any],
        before: Mapping[str, Any],
        own: Collection[str] = (),
        sure: bool = False,
    ) -> dict[str, Any]:
        """What is meant with a date that somebody saved in the instant before our change of its series: Google gives it
        a copy of all that the series said until then, and nobody gave it that. So what it shows of just that goes with
        the series, field by field; only what differs is a person's. Nothing else counts: not which of the two Google
        says is the newer (it gives those that it takes along any time), nor what other dates there are, nor whether
        somebody has changed the series again. `before`: of what we changed: marks of texts; start, end and zone.
        `own`: what the date had for its own when we read it last: that is a person's, whatever it is. `sure`: a
        reading has shown before that it only follows, and somebody has been at the date once more since."""
        if now == CANCELLED or _private(raw).get(_WROTE) == self.print(now):
            return now  # as we wrote it
        known = self.ours.get(self.master["id"], 0.0)
        if not sure and not known and _private(self.master).get(_WROTE) != _print(_fields(self.series)):
            return now  # somebody has changed the series since, and nothing tells when ours was
        if not sure and _stamp(raw) > (known or _stamp(self.master)) + SOON:
            return now  # said well after it

        def old(part: str) -> bool:
            if part not in before:
                return False
            return (
                self._old_hours(before[part], day, now) if part == "start" else _print_text(now[part]) == before[part]
            )

        gone = {f for part in follows(own, old) for f in PARTS[part]}
        return {f: v for f, v in now.items() if f not in gone} | {
            f: v for f, v in self.pattern(day).items() if f in gone
        }

    def _old_hours(self, before: Sequence[str], day: str, now: Mapping[str, Any]) -> bool:
        """Whether a date shows the hours that its series had. Google may have put it on another day with the series."""
        if len(before[0]) != len(now["start"]):
            return False
        tz = self.series.tz or self.home
        at = _moments(now["start"], now["end"], tz, now.get("second") or ())
        by = date.fromisoformat(self.series.start[:10]) - date.fromisoformat(before[0][:10])
        days = {day, (date.fromisoformat(day) - by).isoformat()}
        return any(
            whose(at, _moments(*canonical.on_date(*before[:2], d), before[2] or tz)) == SAME for d in sorted(days)
        )

    def left_at(self, day: str) -> Raw:
        """Of `astray`: the exception itself, the last one."""
        out = [x for x in self.strays if self._old_day(x.get("originalStartTime") or {}) == day]
        return max(out, key=_stamp, default={})

    def _old_day(self, original: Raw) -> str | None:
        """The date an exception stood for before the series was moved."""
        if original.get("date"):
            return original["date"]
        if not original.get("dateTime"):
            return None
        return _local(original, _zone(original.get("timeZone")) or self.series.tz or self.home)[:10]

    def _day(self, original: Raw) -> str | None:
        """The date in the pattern an exception stands for. None when the series has since moved to another time: Google
        leaves the old ones behind as cancelled, and they say nothing about the occurrence that is there now."""
        if original.get("date"):
            return original["date"] if self.series.all_day else None
        if not original.get("dateTime") or self.series.all_day:
            return None
        at = datetime.fromisoformat(original["dateTime"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=ZoneInfo(_zone(original.get("timeZone")) or self.home))
        local = at.astimezone(ZoneInfo(self.series.tz))
        zone = ZoneInfo(self.series.tz)
        for day in (local.date(), local.date() - timedelta(days=1)):  # the day before: a time the clock change skips
            there = datetime.fromisoformat(day.isoformat() + self.series.start[10:])
            # Which one of a time that is there twice is Google's affair. One that is skipped is later, never earlier:
            # an hour earlier is what is left of a series that was moved.
            first, second = (there.replace(tzinfo=zone, fold=f).astimezone(UTC) for f in (0, 1))
            if at == first or (at == second and second > first):
                return day.isoformat()
        return None

    def _exdates(self, line: str) -> list[str]:
        head, _, values = line.partition(":")
        zone = re.search(r"TZID=\"?([^\";:]+)", head, re.I)
        out = []
        for v in values.split(","):
            m = re.fullmatch(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)(Z?))?", v.strip())
            if not m:
                continue
            day = f"{m[1]}-{m[2]}-{m[3]}"
            if m[4] is None:
                out.append({"date": day})
            else:
                tz = "UTC" if m[7] else (_zone(zone[1]) if zone else "") or self.series.tz or self.home
                out.append({"dateTime": f"{day}T{m[4]}:{m[5]}:{m[6]}", "timeZone": tz})
        return [d for d in map(self._day, out) if d]

    def _content(self, raw: Raw, day: str = "") -> dict[str, Any]:
        tz = self.series.tz or self.home
        start, end, second = _clock(raw, tz)
        if day:  # as the series has it, though the clocks skip that time on this date
            pattern = self.pattern(day)
            if (start, end, second) == canonical.on_the_clock(pattern["start"], pattern["end"], tz):
                start, end, second = pattern["start"], pattern["end"], []
        return _texts(raw) | {"start": start, "end": end} | ({"second": second} if second else {})

    def pattern(self, day: str) -> dict[str, Any]:
        s = self.series
        start, end = canonical.on_date(s.start, s.end, day)
        return {"title": s.title, "location": s.location, "notes": s.notes, "start": start, "end": end}

    def now(self, day: str) -> dict[str, Any]:
        if day in self.dates:
            return self.dates[day][1]
        return CANCELLED if day in self.skipped else self.pattern(day)

    def meant(self, day: str, overrides: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
        own = overrides.get(day) or {}
        return CANCELLED if own.get("cancelled") else self.pattern(day) | own

    def whole(self) -> Series:
        s = replace(self.series, overrides={d: dict(CANCELLED) for d in self.skipped})
        s.overrides |= {d: dict(content) for d, (_, content) in self.dates.items()}
        return canonical.canon(s, self.home) or s

    def right(self) -> Series:
        """With the changes that were left behind back on their dates."""
        s = self.whole()
        s.overrides |= {d: dict(content) for d, content in (self.astray | self.unaware).items()}
        return canonical.canon(s, self.home) or s

    def print(self, content: dict[str, Any]) -> str:
        """A fingerprint that stays the same when the series gets another time zone."""
        if content == CANCELLED or len(content["start"]) == 10:
            return _print(content)
        tz = self.series.tz or self.home
        at = _moments(content["start"], content["end"], tz, content.get("second") or ())
        plain = {k: v for k, v in content.items() if k != "second"}
        return _print(plain | {n: t.isoformat() for n, t in zip(_ENDS, at, strict=True)})

    def journal(self) -> dict[str, Any] | None:
        p = _private(self.master)
        if _JOURNAL not in p:
            return None
        try:
            entry = _unpacked(p)
            # A copy that was made before we were done has it too, and is as Google shows it
            if entry.get("of", (mine := _origin(self.master["id"]))) != mine:
                return None
            zone = self.series.tz or self.home
            if (old := entry.get("zone") or zone) != zone:  # somebody gave the series another one since: same moments
                entry["dates"] = {d: recur.rezoned(own, old, zone) for d, own in entry["dates"].items()}
                since = entry.get("since", {})
                entry["since"] = {d: (recur.rezoned(now, old, zone), look) for d, (now, look) in since.items()}
            return entry | {"zone": zone}
        except (KeyError, ValueError, zlib.error):
            log.warning("google: the journal of %s cannot be read", self.master.get("id"))
            return {"dates": {}, "known": [], "at": None, "lost": True}

    def parts(self) -> list[Raw]:
        """The exceptions; none for an event that does not repeat, whatever is left of a time when it did."""
        return list(self.singles.values()) if self.master.get("recurrence") else []

    def etag(self) -> str:
        parts = sorted(f"{r['id']} {r.get('etag') or r.get('status')}" for r in self.parts())
        own = self.master.get("etag", "")  # first by itself: a list shows no more of a series that has not changed
        return f"{_print_text(own)}-{hashlib.sha256(chr(10).join([own, *parts]).encode()).hexdigest()[:32]}"

    def all_dates(self) -> str:
        """A fingerprint of what the single dates are now."""
        return _print(sorted((day, self.print(content)) for day, (_, content) in self.dates.items()))

    def said_at(self, day: str = "") -> float:
        """When a person gave the series itself, or one of its dates, what it says now. 0: nobody, it is as we wrote it.
        A write of ours that only puts something right makes it newer there, and says itself when it was (`cfu`)."""
        raw = self.dates[day][0] if day else self.master
        own, mark = _private(raw), self.print(self.dates[day][1]) if day else _print(_fields(self.series))
        since, _, what = own.get(_SINCE, "").partition(" ")
        if what == mark:
            return float(since)
        return 0.0 if own.get(_WROTE) == mark else _stamp(raw)

    def since(self) -> dict[str, str]:
        """For a write to the series that says nothing new of it."""
        at = self.said_at()
        return {_SINCE: f"{at} {_print(_fields(self.series))}"} if at else {}

    def times(self) -> dict[str, float]:
        """See `Remote`. Google need not say it of a cancelled date: then 0, and an edit beats a delete."""
        as_left = _private(self.master).get(_DATES) == self.all_dates()
        return {"": self.said_at()} | {d: 0.0 if as_left else self.said_at(d) for d in self.dates}


def _all_of(read: Any) -> list[Raw]:
    """The event and its dates in a `Remote.raw`."""
    read = read if isinstance(read, dict) else {}
    return [read.get("event") or {}, *(read.get("exceptions") or ())]


def _marks(raw: Raw) -> tuple[str | None, str | None]:
    """Of the last write of ours that a date had."""
    own = _private(raw)
    return own.get(_WROTE), own.get(_SAME)


def _fields(s: Series) -> list[Any]:
    return [s.title, s.start, s.end, s.all_day, s.tz, s.location, s.notes, s.rrule, *s.second]


def _times(s: Series) -> list[Any]:
    return [s.start, s.end, s.all_day, s.tz, s.rrule, *s.second]


def _pack(
    dates: Mapping[str, Any],
    known: list[str],
    old: Mapping[str, str],
    at: float | None = None,
    texts: Mapping[str, str] | None = None,
    was: Sequence[Any] = (),
    over: Sequence[str] = (),
    left: Sequence[str] = (),
    before: Mapping[str, str] | None = None,
    taken: Sequence[str] = (),
    when: str = "",
    of: str = "",
    marked: Sequence[str] = (),
    asof: str = "",
    had: Mapping[str, Any] | None = None,
    zone: str = "",
) -> dict[str, str | None]:
    """The journal. `at`: when the person did what is only put right here. `texts`: of the series, as it was meant.
    `was`: its start and zone before a move, and which exceptions were cancelled, and which not; see `_went`.
    `over`: the texts that the series gets, which Google may write over those of its dates, and whether it "moves".
    `left`: exceptions that were cancelled already, but are for no date of the series; see `_cancelled_before`.
    `before`: marks of the texts that the series had, of those that it gets anew, and how long it was.
    `taken`: the exceptions that the series does not have any more, which we are about to cancel. `when`: a mark of
    when the series is to be. `of`: the event. `marked`: the dates that had our mark before a move.
    `asof`: when the calendar had last changed as we read it for the last time before a move.
    `had`: marks of what the dates showed where they are to get something else; see `_lost`.
    `zone`: whose clocks the hours of `dates` and `since` are on."""
    entry = {"dates": dates, "known": known, "at": at, "texts": texts or {}, "was": was, "over": over, "left": left}
    entry["before"], entry["taken"], entry["when"] = before or {}, taken, when
    entry |= ({"marked": marked} if marked else {}) | ({"asof": asof} if asof else {})
    entry |= ({"had": had} if had else {}) | ({"zone": zone} if zone else {})
    return _journalled(entry | ({"of": _origin(of)} if of else {}), old)


def _at(content: Mapping[str, Any]) -> dict[str, Any]:
    """The times of what a date shows."""
    return {f: v for f, v in content.items() if f in ("start", "end", "second") and v}


def _origin(event: str) -> str:
    """A mark of an event, the same for what "this and following" makes of it: that has another end to its id."""
    return _print_text(re.sub(r"_R\d{8}(T\d{6})?$", "", event))


def _journalled(entry: Mapping[str, Any], old: Mapping[str, str]) -> dict[str, str | None]:
    plain = json.dumps(entry, separators=(",", ":"), ensure_ascii=False)
    packed = base64.b64encode(zlib.compress(plain.encode(), 9)).decode()
    chunks = [packed[i : i + _CHUNK] for i in range(0, len(packed), _CHUNK)]
    return _no_journal(old) | {_JOURNAL: str(len(chunks))} | {f"{_JOURNAL}{i}": c for i, c in enumerate(chunks)}


def _unpacked(private: Mapping[str, Any]) -> dict[str, Any]:
    packed = "".join(private[f"{_JOURNAL}{i}"] for i in range(int(private[_JOURNAL])))
    return json.loads(zlib.decompress(base64.b64decode(packed)))


def _untouched(m: Raw) -> bool:
    """`updated` is the "last modification time of the main event data" (events: resource). To delete an event and to
    put it back are two of those, and nobody does both within two seconds of its making."""
    try:
        made, changed = (datetime.fromisoformat(m[n]).timestamp() for n in ("created", "updated"))
    except (KeyError, TypeError, ValueError):
        return False
    return changed - made < 2


def _length(start: str, end: str) -> str:
    return str(datetime.fromisoformat(end) - datetime.fromisoformat(start))


def _print_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _dead(exception: str) -> str:
    """In a journal: this exception is cancelled, or may be after a move. The end of its id is its original time."""
    return "x" + exception.rpartition("_")[2][-16:]


def _gone(journal: Mapping[str, Any], there: Collection[str], tz: str) -> list[tuple[str, str, str]]:
    """The exceptions that are not at the time any more that they had before a move: date, date in UTC, its mark."""
    out = []
    for old in journal["known"]:
        m = re.fullmatch(r"x(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)Z)?", old)
        if m and old not in there:
            day = utc = f"{m[1]}-{m[2]}-{m[3]}"
            if m[4]:
                day = _local({"dateTime": f"{utc}T{m[4]}:{m[5]}:{m[6]}+00:00"}, tz)[:10]
            out.append((day, utc, old))
    return out


def _around(day: str) -> list[str]:
    return [(date.fromisoformat(day) + timedelta(days=n)).isoformat() for n in (-1, 0, 1)]


def _day_in_utc(day: str, start: str, tz: str) -> str:
    """Of the occurrence of a date, in a series with that start."""
    return day if len(start) == 10 else _instant(day + start[10:], tz).date().isoformat()


def _moves(have: Series, want: Series) -> bool:
    """Whether the dates of a series get another time, or are others. Then Google may cancel a date that somebody
    changed in that instant, and it shows by nothing else that no person did."""
    return bool(have.rrule and want.rrule) and (have.start, have.tz) != (want.start, want.tz)


def _no_journal(private: Mapping[str, str]) -> dict[str, str | None]:
    return {k: None for k in private if k.startswith(_JOURNAL)}


# -- the adapter -------------------------------------------------------------------------------------------------------


class GoogleCalendar:
    """One calendar of one Google account. Not for several threads at once."""

    def __init__(
        self,
        tokens: Access,
        calendar_id: str,
        base_url: str = API,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        tz: str = "",
    ) -> None:
        """`tz`: the household's zone, for a date with a time in an all-day series and for events that name no zone.
        Without it the calendar's own is used."""
        self.tokens, self.calendar_id, self._sleep, self._household = tokens, calendar_id, sleep, tz
        self.made: Callable[[str, str], None] | None = None  # see Service
        self.used: Callable[[str], None] | None = None
        self.deletes: Callable[[], None] | None = None
        self.acted = False
        self.server_clock = ServerClock(time.time)
        self.arrived: dict[str, Any] = {}
        self._told: set[tuple[str, str]] = set()  # see _just_changed
        self._ours_at: dict[str, float] = {}  # event → when our last change of its texts or times arrived, as above
        self._moved = "", 0.0  # the last series that we moved, and when that arrived, by Google's clock
        self._moved_by = 0.0  # when its answer was sent: what Google did with that write is not later
        self.extra: Any = None
        self.creates: Callable[[str, str], None] | None = None
        self.doubted: dict[str, Remote] = {}
        self.still: Callable[[str], None] | None = None
        self.seen: Callable[[Remote], None] | None = None
        self.found: Callable[[str, dict[str, Any], str, float], None] | None = None
        self.asleep: Callable[[str, str], dict[str, dict[str, Any]]] | None = None
        self.recall: Callable[[str, Series, tuple[str, ...]], Series] | None = None
        self._url = f"{base_url.rstrip('/')}/calendars/{quote(calendar_id, safe='')}/events"
        self._client = client or httpx.Client(timeout=20)
        self._tz = self._role = ""

    # -- Service --

    def changes(self, token: str | None) -> Changes:
        items, new_token, full = self._everything(token)
        masters = {r["id"]: r for r in items if not r.get("recurringEventId")}
        singles: dict[str, dict[str, Raw]] = {}
        for r in items:
            if r.get("recurringEventId"):
                singles.setdefault(r["recurringEventId"], {})[r["id"]] = r
        out: list[Remote] = []

        def add(remote: Remote) -> None:
            out.append(remote)
            if self.seen and not remote.deleted:
                self.seen(remote)

        for mid, raw in masters.items():
            if raw.get("status") == "cancelled":
                if not full:
                    add(self._deleted(raw))
            elif full:
                add(self._settled(_Group(raw, singles.get(mid, {}), self._home(), ours=self._ours_at)))
            elif not raw.get("recurrence"):
                add(self._settled(_Group(raw, {}, self._home(), ours=self._ours_at)))
            else:  # the exceptions that did not change are not in the answer
                group = self._read(mid, singles.get(mid, {}))
                add(self._settled(group) if group else self._deleted(raw))
        for mid in singles.keys() - masters.keys():
            group = None if full else self._read(mid, singles[mid])
            if group:
                add(self._settled(group))
                continue
            if not full and self._is_deleted(mid):  # just now: the next list says so
                continue
            # Invited to single dates of somebody's series: each is an event of its own here
            for raw in singles[mid].values():
                if raw.get("status") != "cancelled":
                    add(self._remote(_Group(raw, {}, self._home(), ours=self._ours_at)))
                elif not full:
                    add(self._deleted(raw))
        return Changes(out, new_token, full)

    def get(self, remote_id: str) -> Remote | None:
        group = self._read(remote_id)
        remote = self._settled(group) if group else None
        return None if remote is None or remote.deleted else remote

    def create(self, key: str, series: Series) -> Remote:
        want = self._want(series)
        for generation in range(200):
            private: dict[str, Any] = {
                _KEY: key,
                _GENERATION: str(generation),
                _WROTE: _print(_fields(replace(want, overrides={}))),
            }
            if want.overrides:
                private |= _pack(
                    want.overrides, [], {}, over=["moves"], of=event_id(key, generation)
                )  # each date is a new one
            body: Raw = {
                "id": event_id(key, generation),
                "summary": want.title,
                "location": want.location,
                "description": notes_for_google(want.notes),
                **{n: _without_nulls(w) for n, w in _when(want.start, want.end, want.tz, want.second).items()},
                "extendedProperties": {"private": private},
            }
            body |= self.extra or {}
            if want.rrule:
                body["recurrence"] = ["RRULE:" + canonical.rule_for_ical(want.rrule, want.start, want.tz)]
            if ahead := _ahead(want):
                body |= ahead.body()
                private[_AHEAD] = ahead.mark
            try:
                made = self._call("POST", "", body=body, allow=(409,))
            except _Gone as e:
                raise self._closed(e) from None
            if made and self.made:
                self.made(made["id"], made["id"])
            if made and generation and (old := self._read(event_id(key, generation - 1))):
                # A person has restored the one before in this very moment: that one stays, and not two
                with contextlib.suppress(_Gone, _Conflict):
                    self._call("DELETE", made["id"], etag=made.get("etag"))
                    remote = self._settled(old)
                    if not remote.deleted:
                        return remote
                    continue
            group = self._read(body["id"]) if made is None else _Group(made, {}, self._home(), ours=self._ours_at)
            remote = self._settled(group) if group else None
            if remote and not remote.deleted:
                return remote
            # Made once and deleted since: its id is used up, and should it come back, a person has put it back
            if self.used:
                self.used(body["id"])
        raise Refused("Google has deleted this event too many times to make it again.")

    def update(self, remote: Remote, series: Series) -> Remote:
        self.arrived = {}
        want = self._want(series)
        group = self._current(remote)
        self._may_edit(group.master)
        try:
            return self._write(group, want)
        except _Conflict as e:
            raise Changed(str(e)) from None
        except _Gone as e:  # perhaps only one of its dates: a series that was moved has them under other ids
            raise Changed(str(e), gone=self._read(remote.remote_id) is None) from None

    def delete(self, remote: Remote) -> None:
        self.was_gone = False
        try:
            group = self._current(remote)
        except Changed as e:
            if e.gone:
                self.was_gone = True
                return
            raise
        self._may_edit(group.master)
        if self.deletes:
            self.deletes()
        try:
            self._call("DELETE", group.master["id"], etag=group.master.get("etag"))
        except _Conflict as e:
            raise Changed(str(e)) from None
        except _Gone:
            self.was_gone = True

    def extras(self, raw: Any) -> Any:
        event = (raw or {}).get("event") or {}
        return {n: event[n] for n in _EXTRAS if event.get(n) not in (None, {"useDefault": True})} or None

    def fits(self, series: Series) -> str | None:
        want = canonical.canon(series, "UTC")
        if want is None:
            return "It has no date."
        texts = [want.notes, *(o.get("notes", "") for o in want.overrides.values())]
        if max(len(notes_for_google(t)) for t in texts) > _MAX_NOTES:
            return f"The notes are longer than Google allows ({_MAX_NOTES} characters)."
        if sum(len(v or "") for v in _pack(want.overrides, ["0" * 12] * 2 * len(want.overrides), {}).values()) > (
            _MAX_JOURNAL
        ):
            return "It has more changed dates than can be written to Google safely."
        return None

    def read_only(self, remote: Remote) -> str | None:
        """Why the person cannot change this event in Google, in words; None: they can."""
        raw = (remote.raw or {}).get("event")
        return self._why_not(raw) if raw else None

    # -- reading --

    def _everything(self, token: str | None) -> tuple[list[Raw], str, bool]:
        while True:
            params: dict[str, Any] = {"maxResults": 2500, "eventTypes": EVENT_TYPES}
            if token:
                params["syncToken"] = token
            items: dict[str, Raw] = {}
            try:
                while True:
                    page = self._list(params)
                    items |= {r["id"]: r for r in page["items"]}
                    for r in page["items"]:
                        was = self.doubted.get(r["id"])
                        same = was and r.get("etag") and was.etag.startswith(f"{_print_text(r['etag'])}-")
                        if was and same and r.get("status") != "cancelled" and self.still:
                            self.still(was.remote_id)
                    if page.get("nextPageToken"):
                        params["pageToken"] = page["nextPageToken"]
                    elif page.get("nextSyncToken"):
                        return list(items.values()), page["nextSyncToken"], not token
                    else:  # not the end of the list: what is missing must not be taken for deleted
                        raise ServiceDown("Google's answer was cut off")
            except (_Gone, Refused) as e:
                if not token:
                    raise self._closed(e) from None
                log.info("google: reading %s from the start (%s)", self.calendar_id, e)
                token = None

    def _list(self, params: dict[str, Any], path: str = "") -> Raw:
        try:
            page = self._call("GET", path, params=params) or {}
        except _Gone as e:
            if path or "syncToken" in params:
                raise
            raise self._closed(e) from None  # the calendar, not an event
        if page.get("kind") != "calendar#events" or not isinstance(page.get("items"), list):
            raise ServiceDown("That was not an answer from Google Calendar")
        self._tz = _zone(page.get("timeZone")) or self._tz or "UTC"
        self._role = page.get("accessRole") or self._role
        return page

    @staticmethod
    def _closed(e: Exception) -> Closed:
        return Closed(f"This calendar is no longer open to the Google account ({e}).")

    @staticmethod
    def same_id(here: str, there: str) -> bool:
        return here == there

    def _home(self) -> str:
        if not self._tz:
            self._list({"maxResults": 1})
        return self._household or self._tz

    def _read(self, event: str, news: Mapping[str, Raw] | None = None) -> _Group | None:
        """The event as it is now, with its single dates. None: deleted, or it is a date of a series we can read.
        `news`: single dates that a list of changes has just told of."""
        try:
            raw = self._call("GET", event)
        except _Gone:
            return None
        if raw is None or raw.get("status") == "cancelled":
            return None
        if raw.get("recurringEventId"):
            return None if self._read(raw["recurringEventId"]) else _Group(raw, {}, self._home(), ours=self._ours_at)
        if not raw.get("recurrence"):
            return _Group(raw, {}, self._home(), ours=self._ours_at)
        try:
            group = self._regroup(raw, {})
        except _Gone:
            return None
        for i, told in (news or {}).items():  # the list of all may be older than the news, or newer
            if group.singles.get(i, {}).get("etag") != told.get("etag"):
                group.singles.pop(i, None)
                with contextlib.suppress(_Gone):
                    now = self._call("GET", i)
                    if now and now.get("recurringEventId") == event and now.get("etag"):
                        group.singles[i] = now
        group.read()
        return group

    def _is_deleted(self, event: str) -> bool:
        try:
            return (self._call("GET", event) or {}).get("status") == "cancelled"
        except _Gone:
            return False  # or it is somebody else's, which one cannot tell

    def _regroup(self, master: Raw, fresh: dict[str, Raw]) -> _Group:
        """All of a series in one list, not older than `master`. `fresh`: what our own writes were answered with, should
        the list lag behind for single dates."""
        mid = master["id"]
        for attempt in range(6):
            params: dict[str, Any] = {"iCalUID": master["iCalUID"], "showDeleted": "true", "maxResults": 2500}
            found: dict[str, Raw] = {}
            asof = ""
            while True:
                page = self._list(params)
                asof = asof or page.get("updated") or ""
                found |= {r["id"]: r for r in page["items"]}
                if not page.get("nextPageToken"):
                    break
                params["pageToken"] = page["nextPageToken"]
            there = found.get(mid)
            if there and there.get("status") == "cancelled":
                if self._is_deleted(mid):
                    raise _Gone("deleted meanwhile")
                # the list is older than its being restored
            elif there and _stamp(there) >= _stamp(master):
                break
            self._sleep(0.2 * 2**attempt)
        else:
            raise ServiceDown("Google's lists lag behind its events")
        for i, raw in fresh.items():
            if i not in found or 0 < _stamp(found[i]) < _stamp(raw):
                found[i] = raw
        singles = {i: r for i, r in found.items() if r.get("recurringEventId") == mid}
        return _Group(found[mid], singles, self._home(), asof=asof, ours=self._ours_at)

    def _current(self, remote: Remote) -> _Group:
        """What the remote stands for. Reads only when it has several parts: one part is guarded by If-Match."""
        raw = remote.raw or {}
        if raw.get("event"):
            group = _Group(
                raw["event"], {r["id"]: r for r in raw.get("exceptions") or []}, self._home(), ours=self._ours_at
            )
            if group.etag() == remote.etag and not group.master.get("recurrence"):
                return group
        now = self._read(remote.remote_id)
        if now is None:
            raise Changed("deleted", gone=True)
        if now.etag() != remote.etag or now.journal() is not None:
            raise Changed("changed since it was read")
        return now

    def _why_not(self, raw: Raw) -> str | None:
        if self._role in ("reader", "freeBusyReader"):
            return "This calendar is shared with you to look at, not to change."
        kind = raw.get("eventType", "default")
        if kind != "default":
            what = {"birthday": "Birthdays come", "fromGmail": "This comes"}.get(kind, "This comes")
            return f"{what} from {'Google Contacts' if kind == 'birthday' else 'a mail in Gmail'} and is changed there."
        organizer = raw.get("organizer")
        if organizer is not None and not organizer.get("self") and not raw.get("guestsCanModify"):
            return "Only the person who made this invitation can change it."
        if raw.get("locked") or raw.get("recurringEventId"):
            return "Google does not let this event be changed here."
        return None

    def _may_edit(self, raw: Raw) -> None:
        if why := self._why_not(raw):
            raise Refused(why, read_only=True)

    def _settled(self, group: _Group) -> Remote:
        """The Remote, after finishing what an update left half done and bringing back what a move left behind."""
        before, self.arrived = self.arrived, {}  # what an update wrote tells nothing here: it may be another event's
        # Before we finish it, which is a change too. With a journal in it, the last one may have been ours
        stamp = 0.0 if group.journal() else max(_stamp(x) for x in (group.master, *group.parts()))
        try:
            remote = self._settle(group)
        finally:
            self.arrived = before
        remote.stamp = stamp
        return remote

    def _settle(self, group: _Group) -> Remote:
        untouched = _untouched(group.master)  # before we finish it: that is a change too
        for attempt in range(8):
            journal = group.journal()
            if journal is None and not group.strays and not group.unaware and not group.done_for():
                return replace(self._remote(group), untouched=untouched)
            if back := [d for d in group.unaware if group.now(d) == CANCELLED]:  # what we took out: see `outside`
                own = self._sleeping(group, back)
                group.unaware |= {d: group.pattern(d) | own[d] for d in back if d in own}
            meant = group.right()
            if journal is None and (self._why_not(group.master) or self.fits(meant)):
                return self._remote(group, meant)
            try:
                if journal is None:
                    group = self._journalled(group, meant)
                group, _ = self._finish(group)
                continue  # a person may have moved it again in between
            except _Gone:
                return self._deleted(group.master)
            except _Conflict:
                self._sleep(0.1 * 2**attempt)
                again = self._read(group.master["id"])
                if again is None:
                    return self._deleted(group.master)
                # What the first reading told of a date stays true when somebody has changed only the series since
                for day in group.unaware.keys() & again.dates.keys() - again.unaware.keys():
                    first, now = group.singles, again.dates[day][0]
                    if now["id"] in first and first[now["id"]].get("etag") == now.get("etag"):
                        again._unaware(day, now, sure=True)
                group, untouched = again, _untouched(again.master)
            except Refused as e:  # no longer ours to write: say what was meant, not what was left behind
                log.warning("google: %s stays half written: %s", group.master["id"], e)
                if journal is not None:
                    dates = {d: group.meant(d, journal["dates"]) for d in journal["dates"]}
                    meant = canonical.canon(replace(group.series, overrides=dates), group.home) or meant
                return replace(self._remote(group, meant), half=True)
        raise ServiceDown("The event keeps changing in Google")

    def _journalled(self, group: _Group, meant: Series) -> _Group:
        """Begins to put right what was left behind when a person moved the series."""
        log.info("google: %s was moved, and %d of its dates were not", group.master["id"], len(group.strays))
        self._moved = "", 0.0
        private = self._journal_for(group, {}, meant, max(group.times().values())) | group.since()
        if group.unaware and _BEFORE in _private(group.master):  # what this reading has shown of them stays true
            with contextlib.suppress(ValueError):
                before = json.loads(_private(group.master)[_BEFORE])
                journal = _unpacked(private)
                shown = {"before": journal["before"] | before, "follow": sorted(group.unaware)}
                private |= _journalled(journal | shown, _private(group.master))
        body = {"extendedProperties": {"private": private}}
        made = self._call("PATCH", group.master["id"], body=body, etag=group.master.get("etag"))
        assert made is not None
        return self._regroup(made, {})

    def _remote(self, group: _Group, series: Series | None = None) -> Remote:
        m = group.master
        uid = m.get("iCalUID") or ""
        if m.get("recurringEventId"):  # a date of a series we cannot see; there may be more of them, all with one UID
            uid += "#" + _local(m["originalStartTime"], "UTC")
        return Remote(
            remote_id=m["id"],
            etag=group.etag(),
            key=self._key(m),
            uid=uid,
            updated=max((times := {d: self.server_clock.ours(at) for d, at in group.times().items()}).values()),
            times=times,
            series=series or group.whole(),
            raw={"event": m, "exceptions": group.parts(), "read_only": self._why_not(m) or ""},
            untouched=_untouched(m),
            born=m["id"] if self._key(m) else "",
            copies=PARTS,
            later=lambda before, _: self._later(group, before),
            over=lambda s, day, before: self._arrived_since(group, s, day, before),
        )

    def _deleted(self, raw: Raw) -> Remote:
        return Remote(
            raw["id"],
            raw.get("etag", ""),
            self._key(raw),
            raw.get("iCalUID") or "",
            self.server_clock.ours(_stamp(raw)),
            deleted=True,
            raw=None,
        )

    @staticmethod
    def _key(raw: Raw) -> str | None:
        p = _private(raw)
        key, generation = p.get(_KEY), p.get(_GENERATION, "")
        return key if key and generation.isdigit() and raw["id"] == event_id(key, int(generation)) else None

    # -- writing --

    @staticmethod
    def _as_read(raw: Raw, before: Any) -> bool:
        """Whether an event or a date is the version that was in the last reading (`Remote.raw`)."""
        return raw.get("etag") in [x.get("etag") for x in _all_of(before) if x.get("id") == raw["id"]]

    def _later(self, group: _Group, before: Any) -> dict[str, bool]:
        """See `Remote.later`. A person may have given a date again just what we wrote there long ago, when it has the
        marks of that write still; else what is as we wrote it is ours."""
        at = (group.said_at() or _stamp(group.master)) + SOON
        then, ids = [_marks(x) for x in _all_of(before)], {x.get("id") for x in _all_of(before)}
        out = {}
        for d, (raw, _) in group.dates.items():
            when = _stamp(raw) if _marks(raw) in then else group.said_at(d)
            if when > at and not self._as_read(raw, before):
                out[d] = any(ids) and raw["id"] not in ids
        return out

    def _arrived_since(self, group: _Group, sent: Series, day: str, before: Any) -> bool:
        """See `Remote.over`. The mark alone can be that of an older write, from before a person changed it."""
        raw = group.dates[day][0] if day in group.dates else None if day else group.master
        if raw is None or self._as_read(raw, before) or self.fits(sent):
            return False
        as_sent = _Group(group.master, {}, group.home)
        as_sent.series = self._want(sent)
        if day:
            mark = as_sent.print(as_sent.meant(day, as_sent.series.overrides))
        else:
            mark = _print(_fields(replace(as_sent.series, overrides={})))
        return _private(raw).get(_WROTE) == mark

    def _want(self, series: Series) -> Series:
        if why := self.fits(series):
            raise Refused(why)
        want = canonical.canon(series, self._home())
        assert want is not None  # fits() has looked
        start, end = want.start, want.end
        if want.rrule and _ahead(want) is None:  # a skipped first time that has no other form: Google has all like it
            start, end, _ = canonical.on_the_clock(start, end, want.tz)
        rule, until = want.rrule, re.search(r"UNTIL=(\d{8})", want.rrule)
        if not rule:
            return want
        if until and until[1] < (first := start[:10].replace("-", "")):
            # Moved past its own end: the first date is what is left, and Google does not say that it keeps that
            rule = rule.replace(until[0], f"UNTIL={first}")
        if (start, end, rule) != (want.start, want.end, want.rrule):
            want = canonical.canon(replace(want, start=start, end=end, rrule=rule), self._home()) or want
        return want

    def _write(self, group: _Group, want: Series) -> Remote:
        if want.rrule and not group.master.get("recurrence"):
            # Single dates from a time when it repeated may still be there, and count again
            again = self._regroup(group.master, {})
            if again.master["etag"] != group.master["etag"]:
                raise _Conflict("changed since it was read")
            group = again
        body = self._difference(group, want)
        have = group.series
        days = {d for d in {*want.overrides, *group.dates, *group.skipped} if canonical.has_date(have, d)}
        todo = [d for d in sorted(days) if group.now(d) != group.meant(d, want.overrides)]
        if not body and not todo:
            return self._remote(group)
        if not body and len(todo) == 1:
            meant = group.meant(todo[0], want.overrides)
            self._put_date(group, todo[0], meant)
            self.arrived[todo[0]] = meant
            return self._remote(group)
        private: dict[str, Any] = {_WROTE: _print(_fields(replace(want, overrides={}))), _SINCE: None}
        if group.singles or group.skipped or want.overrides or self._longer(have, want) or _moves(have, want):
            private |= self._journal_for(group, body, want)
        if "recurrence" in body and (_AHEAD in _private(group.master) or _ahead(want)):
            private[_AHEAD] = ahead.mark if (ahead := _ahead(want)) else None
        if want.rrule:  # with a journal, that says what was before; an older mark would not be true of this change
            private[_BEFORE] = None if _JOURNAL in private else self._before(group.series, want)
        body["extendedProperties"] = {"private": private}
        mid = group.master["id"]
        made = self._call("PATCH", mid, body=body, etag=group.master.get("etag"))
        assert made is not None
        self.arrived[""] = True
        if len(self._ours_at) > 5000:
            self._ours_at.clear()
        self._ours_at[mid] = _stamp(made)
        self._moved = (mid, _stamp(made)) if "start" in body or "recurrence" in body else ("", 0.0)
        self._moved_by = max(self.server_clock.at, _stamp(made)) + 1  # a `Date` has whole seconds
        after = _Group(made, {}, group.home, ours=self._ours_at)
        if after.series.rrule != want.rrule:
            # Seen when a person has split the series with "this and following": the old half may not grow again
            log.warning("google: %s kept its rule %s, not %s", mid, after.series.rrule, want.rrule)
            refused = "Google did not take the new repetition. Delete the event there and it is made again."
        else:
            refused = ""
        if after.journal() is None:
            if refused:
                raise Refused(refused)
            return self._remote(after)
        if after.series.rrule:
            after = self._regroup(made, {})
        done, foreign = self._finish(after)
        if refused:
            raise Refused(refused)
        if foreign:
            raise Changed("a person changed one of the dates meanwhile")
        return self._remote(done)

    @staticmethod
    def _before(have: Series, want: Series) -> str | None:
        """What the series says until now of what it gets anew. Not a text that a date is to have for its own."""
        if not have.rrule:
            return None
        out: dict[str, Any] = {}
        for f in _TEXTS:
            old = getattr(have, f)
            if old != getattr(want, f) and all(o.get(f) != old for o in want.overrides.values()):
                out[f] = _print_text(old)
        if (have.start, have.end, have.tz) != (want.start, want.end, want.tz):
            out["start"] = [have.start, have.end, have.tz]
        return json.dumps(out, separators=(",", ":")) if out else None

    def _difference(self, group: _Group, want: Series) -> Raw:
        """The fields of the master to change; those that mean the same already stay as they are written there."""
        have, body = group.series, {}
        for f, name in _TEXTS.items():
            if getattr(have, f) != getattr(want, f):
                v = getattr(want, f)
                body[name] = notes_for_google(v) if f == "notes" else v
        lines = group.master.get("recurrence") or []
        rules = [x for x in lines if x.upper().startswith("RRULE:")]
        moved = (have.start, have.end, have.second, have.tz) != (want.start, want.end, want.second, want.tz)
        if moved or (
            want.rrule and not lines and not want.all_day
        ):  # a series must name its zone, a single event need not
            body |= _when(want.start, want.end, want.tz, want.second)
        ahead = _ahead(want)
        if ahead or _is_ahead(group.master, have):
            if not moved and have.rrule == want.rrule and not group.skipped:
                return body
            keep = [x for x in lines if not x.upper().startswith(("RRULE", "EXRULE", "EXDATE"))]
            if ahead:
                now = ahead.body()
                return body | now | {"recurrence": [*now["recurrence"], *keep]}
            again = "RRULE:" + canonical.rule_for_ical(want.rrule, want.start, want.tz)
            when = _when(want.start, want.end, want.tz, want.second)
            return body | when | {"recurrence": [again, *keep] if want.rrule else []}
        # UNTIL is a moment there: with a new time of day it can mean another last date
        rule = canonical.rule(rules[0], want.start, want.tz) if rules else ""
        if have.all_day != want.all_day and "UNTIL" in rule:
            rule = "to be written in its other form"
        back = any(not want.overrides.get(d, {}).get("cancelled") for d in group.skipped)
        # One for a time that the series does not have now would count again, should it get that time
        left_out = group.skipped or any(x.upper().startswith("EXDATE") for x in lines)
        if rule != want.rrule or back or (moved and left_out):
            if want.rrule:
                keep = [x for x in lines if not x.upper().startswith(("RRULE", "EXRULE", "EXDATE"))]
                if rule != want.rrule:
                    rules = ["RRULE:" + canonical.rule_for_ical(want.rrule, want.start, want.tz)]
                body["recurrence"] = rules[:1] + keep  # what EXDATE said is cancelled date by date instead
            else:
                body["recurrence"] = []
        return body

    def _journal_for(self, group: _Group, body: Raw, want: Series, at: float | None = None) -> dict[str, str | None]:
        """What was meant, and how the dates may look that nobody but Google has touched: as before, or with the
        changed fields of the series written over their own."""
        over = {f: getattr(want, f) for f, name in _TEXTS.items() if name in body}
        known = set()
        contents = [content for _, content in group.dates.values()]
        for raw in group.singles.values():  # those of an earlier time of the series may fit again
            if raw.get("status") != "cancelled" and all(raw is not x for x, _ in group.dates.values()):
                contents.append(group._content(raw))
        moved = _Group(group.master, {}, group.home)
        moved.series = want
        # A series that moves leaves its old exceptions behind as cancelled, or takes those that were with it to their
        # date under another id. Any other cancelled date is a person's, whatever else is cancelled
        moves = "start" in body or "recurrence" in body
        for i, raw in group.singles.items():
            original = raw.get("originalStartTime") or {}
            if (moves or raw.get("status") == "cancelled") and (moved._day(original) or group._day(original)):
                known.add(_dead(i))
            if moves and raw.get("status") == "cancelled" and (day := group._old_day(original)):
                known.add("x" + day)
        for day, (_, content) in group.dates.items():  # Google may let those go along that were at the series' own time
            old = group.pattern(day)
            if content != CANCELLED and all(content[n] == old[n] for n in _ENDS) and canonical.has_date(want, day):
                contents.append(content | {n: moved.pattern(day)[n] for n in _ENDS})
        for content in contents:
            if content != CANCELLED:
                known |= {group.print(content), group.print(content | over)}
        texts = {f: _print_text(getattr(want, f)) for f in _TEXTS}
        before = {f: _print_text(getattr(group.series, f)) for f in over}
        before["long"] = _length(group.series.start, group.series.end)
        if self._longer(group.series, want):
            before["longer"] = "1"
        have = group.series
        if moves and have.rrule and (have.start, have.tz, have.all_day) == (want.start, want.tz, want.all_day):
            before["stays"] = "1"  # its dates begin when they did
        if moves and (have.start, have.end, have.tz) != (want.start, want.end, want.tz):
            before["start"] = [have.start, have.end, have.tz]
        off = [_dead(raw["id"]) for raw, content in group.dates.values() if content == CANCELLED]
        on = [_dead(raw["id"]) for raw, content in group.dates.values() if content != CANCELLED]
        was = (
            (group.series.start, group.series.tz or group.home, off, on)
            if moves and (group.singles or _moves(group.series, want))
            else ()
        )
        dead = {_dead(i) for i, raw in group.singles.items() if raw.get("status") == "cancelled"}
        left = sorted(dead.difference(off)) if moves else []
        taken = [*group.strays, *(raw for day, (raw, _) in group.dates.items() if not canonical.has_date(want, day))]
        taken = [raw for raw in taken if raw.get("status") != "cancelled"]
        marks = {_OUTSIDE: group.with_marks(taken)} if taken else {}
        return marks | _pack(
            want.overrides,
            sorted(known),
            _private(group.master),
            at,
            texts,
            was,
            [*sorted(over), *(["moves"] if moves else [])],
            left,
            before,
            [_dead(raw["id"]) for raw in taken],
            _print(_times(want)),
            group.master["id"],
            [day for day, (raw, _) in group.dates.items() if moves and _SAME in _private(raw)],
            group.asof if off and moves else "",
            {day: m for day, own in want.overrides.items() if (m := self._had(group, day, own))},
            want.tz or group.home,
        )

    @staticmethod
    def _had(group: _Group, day: str, own: Mapping[str, Any]) -> dict[str, str]:
        """Marks of what a date shows now, of the parts that it is to get anew."""
        now = group.now(day)
        if CANCELLED in (now, own):
            return {}
        out = {f: _print_text(now[f]) for f in _TEXTS if f in own and own[f] != now[f]}
        return out | ({"start": group.print(_at(now))} if "start" in own and _at(own) != _at(now) else {})

    def _finish(self, group: _Group) -> tuple[_Group, bool]:
        """Bring the single dates to what the journal says, then take it away. Also: whether a person had been there."""
        fresh: dict[str, Raw] = {}
        taken: dict[str, dict[str, Any]] = {}
        alive: set[str] = set()
        dead: set[str] = set()
        for attempt in range(8):
            journal = group.journal()
            if journal is None:
                return group, False
            since_ours: dict[str, dict[str, Any]] = {}
            unclear: set[str] = set()
            if _private(group.master).get(_WROTE) != _print(_fields(group.series)):
                # Somebody has changed the series since. Have they moved it, then what became of its dates tells nothing
                if journal.get("was") and journal.get("when") != _print(_times(group.series)):
                    unclear, journal["was"] = self._unclear(group, journal), ()
                journal["renamed"] = True
                asleep = self._sleeping(group, group.dates.keys() - journal["dates"].keys())
                journal["dates"] = {**asleep, **journal["dates"]}
            else:  # what we have just put there is not there any more
                unclear = self._by_google(group, journal)
                since_ours = {
                    d: group.now(d) for d, x in self.arrived.items() if d in group.dates and group.now(d) != x
                }
                # Google cancels with our write or not at all: one that was there after it, somebody has cancelled
                shown = {raw["id"]: d for d, (raw, now) in group.dates.items() if now == CANCELLED}
                since_ours |= {shown[i]: CANCELLED for i in alive & shown.keys() if not group.outside(shown[i])}
                if self._moved[0] == group.master["id"]:
                    with_it = self._moved[1] - self._span(journal)
                    alive |= {
                        raw["id"] for raw, now in group.dates.values() if now != CANCELLED and _stamp(raw) >= with_it
                    }
            # Cancelled as we last looked, and not put back by us: a person has, though it shows what we once wrote
            since_ours |= {
                d: now
                for d, (raw, now) in group.dates.items()
                if now != CANCELLED and raw["id"] in dead and raw["id"] not in fresh
            }
            dead |= {i for i, raw in group.singles.items() if raw.get("status") == "cancelled"}
            # The same date, changed before the series moved and once more after it: the first is as good as its own
            for raw in sorted(group.strays, key=_stamp):
                day = group._old_day(raw.get("originalStartTime") or {})
                if day in group.dates and group.print(group._content(raw)) not in journal["known"]:
                    own, was = journal["dates"].get(day) or {}, journal.get("before") or {}
                    texts = {f: v for f, v in self._own(group, raw).items() if f in _TEXTS}
                    texts = {f: v for f, v in texts.items() if _print_text(v) != was.get(f)}
                    if texts and not own.get("cancelled"):
                        journal["dates"] = {**journal["dates"], day: own | texts}
            foreign, at = bool(journal.get("lost")), ""
            try:
                # One left behind that a person has changed since: it is what they want for its date
                left = {d: c for d, c in group.astray.items() if group.print(c) not in journal["known"]}
                since = {d: self._followed(group, journal, d, c) for d, c in left.items()} | since_ours
                if journal.get("was") and (places := self._places(group, journal)):
                    group = self._looked(group, journal, *places)
                    journal = group.journal() or journal
                unclear |= {*journal.get("doubt", ()), *self._doubtful(group, journal), *self._at_both(group, journal)}
                since |= dict.fromkeys(self._cancelled_before(group, journal), CANCELLED)
                since |= dict.fromkeys(self._cancelled_in_place(group, journal), CANCELLED)
                # What was found then holds while the date looks as it did: after that somebody has been there, or we
                looks = {d: group.print(group.now(d)) for d in {**journal.get("went", {}), **journal.get("since", {})}}
                went = {d: before for d, (before, look) in journal.get("went", {}).items() if looks[d] == look}
                since |= {d: now for d, (now, look) in journal.get("since", {}).items() if looks[d] == look}
                foreign = foreign or bool(since or journal.get("since"))
                days = {*journal["dates"], *group.dates, *group.skipped, *since}
                # We cancelled it with the end of the series, and by now somebody has made that longer again
                ours = {d for d in group.dates if self._took(group, journal, d, taken)}
                asleep = self._sleeping(group, ours - journal["dates"].keys())
                back = {d: group.pattern(d) | (taken.get(group.dates[d][0]["id"]) or asleep.get(d) or {}) for d in ours}
                # What went to another date is put on its own before it goes from there, and all that before the rest:
                # should this be cut off, the next look still sees which way they went
                for day in sorted(days, key=lambda d: (d not in since or d not in went.values(), d not in went, d)):
                    if (journal.get("lost") and day not in since) or not canonical.has_date(group.series, day):
                        continue
                    theirs, kept = False, {}
                    now, meant = group.now(day), since.get(day) or group.meant(day, journal["dates"])
                    if day in back and day not in journal["dates"]:
                        meant = back[day]
                    if day in group.dates and CANCELLED not in (now, meant) and day not in since and day not in went:
                        kept = self._own_since(group, journal, day, now)
                        foreign, meant = foreign or bool(kept), meant | kept
                    if now == meant:
                        continue
                    known = day in went or day in back or self._shifted(group, day, now, meant)
                    known = known or self._as_known(group, journal, day, now)
                    right = group.unaware.get(day)
                    # Of one that we wrote or cancelled, or that was left at another time. Else a person saved the date,
                    # and may have done so once more by now
                    there = group.dates.get(day)
                    ours_now = not there or now == CANCELLED or _private(there[0]).get(_WROTE) == group.print(now)
                    known = known or bool(right and ours_now) or day in unclear
                    if day in group.dates and not known:
                        foreign = True
                        if now == CANCELLED:
                            continue
                        lost = {f: v for f, v in (right or {}).items() if v != now.get(f)}
                        if not (lost := lost | self._lost(group, journal, day, now)):
                            continue
                        meant = {f: v for f, v in now.items() if f != "second" or "start" not in lost} | lost
                        theirs = True
                    at = group.dates[day][0]["id"] if day in group.dates else ""
                    said = 0.0
                    if theirs or day in since or kept:
                        said = max(_stamp(group.left_at(day)), group.said_at(day) if day in group.dates else 0.0)
                    if raw := self._put_date(group, day, meant, _print(journal.get("texts")), theirs, said):
                        fresh[raw["id"]] = raw
                        if meant == group.meant(day, journal["dates"]) and not theirs:
                            self.arrived[day] = meant
                # Said before it is done: should we be stopped after it, nobody could tell it from a person's cancel
                if any(_dead(x["id"]) not in group.outside() for x in group.strays):
                    self._ours(group, group.strays)
                for stray in list(group.strays):  # one that stayed at the old time would show twice
                    self._tell(group, journal, stray)
                    at = stray["id"]
                    taken[at] = self._own(group, stray)
                    raw = self._call("PATCH", stray["id"], body={"status": "cancelled"}, etag=stray.get("etag"))
                    fresh[stray["id"]] = group.singles[stray["id"]] = raw or stray
                private = _no_journal(_private(group.master)) | {
                    _BEFORE: None,
                    _DATES: None if foreign else group.all_dates(),
                }
                here = {x for d in group.dates for x in group.outside(d)} | group.done_for()
                if marks := group.outside():
                    private[_OUTSIDE] = " ".join(x for x in marks if x not in here) or None
                body = {"extendedProperties": {"private": private | group.since()}}
                master = self._call("PATCH", group.master["id"], body=body, etag=group.master.get("etag"))
                assert master is not None
                return _Group(master, group.singles, group.home, ours=self._ours_at), foreign
            except (_Conflict, _Gone):  # somebody else, or a list that lagged behind: look again
                fresh.pop(at, None)
                self._sleep(0.1 * 2**attempt)
                again = self._call("GET", group.master["id"])
                if again is None or again.get("status") == "cancelled":
                    raise _Gone("deleted meanwhile") from None
                group = self._regroup(again, fresh)
        raise ServiceDown("The event keeps changing in Google")

    def _ours(self, group: _Group, strays: Collection[Raw]) -> None:
        """Names on the series the exceptions that we are about to cancel: see `_Group.outside`."""
        body = {"extendedProperties": {"private": {_OUTSIDE: group.with_marks(strays)} | group.since()}}
        made = self._call("PATCH", group.master["id"], body=body, etag=group.master.get("etag"))
        assert made is not None
        group.master = made

    @staticmethod
    def _took(group: _Group, journal: Mapping[str, Any], day: str, taken: Collection[str]) -> bool:
        raw, content = group.dates[day]
        return content == CANCELLED and (raw["id"] in taken or _dead(raw["id"]) in journal.get("taken", ()))

    @staticmethod
    def _shifted(group: _Group, day: str, now: Mapping[str, Any], meant: Mapping[str, Any]) -> bool:
        """Whether that is what we had written on another date, and Google brought it here as somebody moved the series
        before we were done. Of a date that was cancelled when we began it is no such thing: somebody has put it back,
        and then it is as we had written it before the cancel."""
        if day not in group.dates:
            return False
        raw = group.dates[day][0]
        mine = _private(raw)
        at = (mine.get(_SAME) or "").split()[:1]
        if at and meant == CANCELLED:
            journal = group.journal() or {}
            if at[0] in (journal["was"][2] if journal.get("was") else journal.get("known") or ()):
                return False
        return bool(at) and at != [_dead(raw["id"])] and mine.get(_WROTE) == group.print(dict(now))

    @staticmethod
    def _own(group: _Group, stray: Raw) -> dict[str, Any]:
        """What an exception has that is not as in its series."""
        day, content = group._old_day(stray.get("originalStartTime") or {}), group._content(stray)
        if not day:
            return {}
        pattern = group.pattern(day)
        own = {f: content[f] for f in _TEXTS if content[f] != pattern[f]}
        if "second" in content or any(content[n] != pattern[n] for n in _ENDS):
            own |= {n: content[n] for n in (*_ENDS, "second") if n in content}
        return own

    def _sleeping(self, group: _Group, days: Collection[str]) -> dict[str, dict[str, Any]]:
        """What dates are to have that our shorter series did not have, and that somebody has given it back."""
        zone = group.series.tz or group.home
        own = self.asleep(group.master["id"], zone) if self.asleep and days else {}
        return {d: own[d] for d in days if d in own}

    def _tell(self, group: _Group, journal: Mapping[str, Any], stray: Raw) -> None:
        """A person gave a date something just before our write took that date from the series. Here it goes, but what
        they said is kept for when the series has the date again."""
        original = stray.get("originalStartTime") or {}
        day, content = group._old_day(original), group._content(stray)
        if not self.found or not day or canonical.has_date(group.series, day):
            return
        if journal.get("at") is None and group.print(content) in journal["known"]:  # `at`: begun when it was there
            return
        if _private(stray).get(_WROTE) == group.print(content):  # it is as we left it: nobody said anything of it
            return
        own, before = {}, journal.get("before", {})
        for f in _TEXTS:
            if content[f] != getattr(group.series, f) and _print_text(content[f]) != before.get(f):
                own[f] = content[f]
        at = original.get("date") or _local(original, group.series.tz or group.home)
        long = _length(content["start"], content["end"])
        if content["start"] != at or long not in (_length(group.series.start, group.series.end), before.get("long")):
            own |= {n: content[n] for n in (*_ENDS, "second") if n in content}
        if own:
            self.found(
                group.master["id"], {day: own}, group.series.tz or group.home, self.server_clock.ours(_stamp(stray))
            )

    def _looked(self, group: _Group, journal: dict[str, Any], by_zone: set[str], by_utc: dict[str, str]) -> _Group:
        """Writes into the journal where Google put the exceptions, before any date is touched: what we write to them
        ourselves would hide it, should we be cut off."""
        went, sure, seen = self._went(group, journal, by_zone, by_utc)
        doubt = self._at_both(group, journal) | (set() if seen else self._doubtful(group, journal))
        since = dict.fromkeys(self._cancelled_before(group, journal), CANCELLED)
        for day, before in went.items():
            now = group.now(day)
            # Its id is an old one: the old time of one date can be the new time of the next
            dead = {"x" + before, _dead(group.dates[day][0]["id"])} if now == CANCELLED else set()
            known = group.print(now) in journal["known"] or not dead.isdisjoint([*journal["known"], *group.outside()])
            # Otherwise a person's, from just before the series moved. Should it be from just after, it was for `day`:
            # what they changed stays with what it was changed on, but no date is cancelled on a guess
            if not known and (sure or now != CANCELLED):
                since[before] = now
        found = {
            "went": {d: (before, group.print(group.now(d))) for d, before in went.items()},
            "since": {d: (now, group.print(group.now(d))) for d, now in since.items()},
            "doubt": sorted(doubt - since.keys() - went.keys()),
        }
        private = _journalled(journal | found | {"was": ()}, _private(group.master))
        body = {"extendedProperties": {"private": private | group.since()}}
        made = self._call("PATCH", group.master["id"], body=body, etag=group.master.get("etag"))
        assert made is not None
        return _Group(made, group.singles, group.home, ours=self._ours_at)

    @staticmethod
    def _longer(have: Series, want: Series) -> bool:
        """The dates of a series get another length, and begin when they did."""
        same = (have.start, have.tz, have.all_day) == (want.start, want.tz, want.all_day)
        return bool(have.rrule and want.rrule and same and have.end != want.end)

    def _by_google(self, group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Dates that Google itself has cancelled, as it does to all exceptions when their series gets another time.
        Mostly that shows, for they stay at the old time; not where only the length is another one, and somebody had
        changed the date since we read it. What a person cancelled before our write is older than that."""
        new = {
            raw["id"]: d
            for d, (raw, now) in group.dates.items()
            if now == CANCELLED and _dead(raw["id"]) not in journal["known"]
        }
        if not new or not journal.get("before", {}).get("longer"):
            return set()
        first = _stamp(group.master) - self._span(journal)
        by_then = self._since(group, first) - self._since_the_master(group, _SAME_WRITE)
        others = {raw["id"] for raw, _ in group.dates.values()} - new.keys()
        if others and by_then.isdisjoint(others):  # it has left all that were there before as they were
            return set()
        return {new[i] for i in new.keys() & by_then}

    def _cancelled_in_place(self, group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Dates that a person cancelled before our change of the length or the end of their series arrived. Google
        cancels exceptions for another length, if at all, together with it: one that is older is a person's. Only the
        program that made the change knows for certain when it arrived. For another end alone Google cancels none,
        whenever that was: then every new one is a person's."""
        if not journal.get("before", {}).get("stays"):
            return set()
        only_its_end = bool(journal.get("was")) and not journal["before"].get("longer") and not journal.get("renamed")
        if not only_its_end and self._moved[0] != group.master["id"]:
            return set()
        old = {*(journal.get("was") or ("", "", []))[2], *(journal.get("left") or ())}  # cancelled when we read them
        dead = {
            raw["id"]: d
            for d, (raw, now) in group.dates.items()
            if now == CANCELLED and _dead(raw["id"]) not in old and not group.outside(d)
        }
        if not dead:
            return set()
        if only_its_end:
            return set(dead.values())
        return {dead[i] for i in dead.keys() - self._since_the_master(group, -self._span(journal))}

    @staticmethod
    def _span(journal: Mapping[str, Any]) -> float:
        """How much older than their series the exceptions may be that Google writes with it."""
        _, _, off, on = journal.get("was") or ("", "", [], [])
        return _ONE_BY_ONE * (1 + len(off) + len(on) + len(journal.get("left") or ()))

    @staticmethod
    def _unclear(group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Cancelled dates of a series that was moved once more after our move, next to one that was cancelled before:
        Google may have put that one here (`_went`), and nothing tells any more. No date is cancelled on a guess."""
        _, tz, off, *_ = journal["was"]
        off = {*off, *(journal.get("left") or ())}
        before = {day for day, _, old in _gone(journal, {_dead(i) for i in group.singles}, tz) if old in off}
        return {
            d
            for d, (raw, now) in group.dates.items()
            if now == CANCELLED and d not in before and _dead(raw["id"]) not in journal["known"]
            if not before.isdisjoint(_around(d))
        }

    @staticmethod
    def _places(group: _Group, journal: Mapping[str, Any]) -> tuple[set[str], dict[str, str]] | None:
        """Where the exceptions belong that are gone from their old time, and which date each date has got if Google
        went by the date in UTC. None where that is the same."""
        _, tz, *_ = journal["was"]
        s, there = group.series, {_dead(i) for i in group.singles}
        by_zone, by_utc = set(), {}
        for day, utc, _ in _gone(journal, there, tz):
            if canonical.has_date(s, day):
                by_zone.add(day)
            for d in _around(utc):
                if _day_in_utc(d, s.start, s.tz) == utc and canonical.has_date(s, d):
                    by_utc[d] = day
        return None if by_utc == {d: d for d in by_zone} else (by_zone, by_utc)

    def _went(
        self, group: _Group, journal: Mapping[str, Any], by_zone: set[str], by_utc: Mapping[str, str]
    ) -> tuple[dict[str, str], bool, bool]:
        """Date → the date that what is on it now belongs to, where Google has moved the exceptions with their series
        and has put them on another date.

        Google does not say what it does with them. They can go by the date in the zone of the series: then all are
        where they belong. Or by the date in UTC, which can be the one before or after when the time of day changes.
        Which of the two it was shows in where those that are gone from their old time are now, the cancelled ones and
        the others. Where both fit as well, they are left where they are, but for those that `_doubtful` names. Also:
        whether the time told what a person has done since, and whether it was seen which of the two it was."""
        start, tz, off, *on = journal["was"]
        off = {*off, *(journal.get("left") or ())}  # also where the series did not have the date any more
        s, there = group.series, {_dead(i) for i in group.singles}
        cancelled: dict[str, bool] = {}  # the date it was on → was it?
        for day, _, old in _gone(journal, there, tz):
            cancelled[day] = old in off or cancelled.get(day, False)
        stayed = there.intersection(*on) if on else set()  # an old time can be a new one too
        if not by_utc.keys() <= group.dates.keys() or stayed - {_dead(r["id"]) for r, _ in group.dates.values()}:
            return {}, True, True  # it takes all of them along or none
        came = {d for d, (raw, _) in group.dates.items() if _dead(raw["id"]) not in journal["known"]}
        changed, sure = self._after_the_move(group, {group.dates[d][0]["id"] for d in came})
        later = {d for d, (raw, _) in group.dates.items() if raw["id"] in changed}
        came -= later

        def misfits(places: Mapping[str, str]) -> int:
            """What is not where it should be, is of another kind, or is there and should not. What a person wrote
            since does not tell what Google did."""
            here = {d: day for d, day in places.items() if d in group.dates}
            wrong = [d for d, day in here.items() if d not in later and cancelled[day] != (group.now(d) == CANCELLED)]
            return 2 * (len(places) - len(here)) + len(wrong) + len(came - places.keys())

        if (a := misfits(by_utc)) >= (b := misfits({d: d for d in by_zone})):
            return {}, sure, a > b
        out = {}
        for day in group.dates.keys() - later:
            utc = _day_in_utc(day, s.start, s.tz)
            before = by_utc.get(day) or next((d for d in _around(utc) if _day_in_utc(d, start, tz) == utc), day)
            if before != day:
                out[day] = before
        return out, sure, True

    def _doubtful(self, group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Cancelled dates that came to their time with the series, or may have, while the date in UTC is another one
        by our move: the person who cancelled it just before may have meant the date beside it."""
        if not (was := journal.get("was")):
            return set()
        start, tz, off, on = was
        if not {_dead(i) for i in group.singles}.isdisjoint({*off, *on}):
            return set()  # it has left one at its old time, so it takes none along
        s, came, out = group.series, set(), {}
        for d, (raw, now) in group.dates.items():
            if _dead(raw["id"]) not in journal["known"]:
                came.add(raw["id"])
                utc = _day_in_utc(d, s.start, s.tz)
                if now == CANCELLED and _day_in_utc(d, start, tz) != utc:
                    out[raw["id"]] = d
        return {out[i] for i in out.keys() - self._after_the_move(group, came)[0]} if out else set()

    def _at_both(self, group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Cancelled dates at a time that the series had before our move and has after it. Google may have done that to
        one that somebody changed just before: a person's is clearly older or later, or Google leaves others alive."""
        if not (was := journal.get("was")):
            return set()
        start, tz, _, on = was
        if (start, tz) == (group.series.start, group.series.tz):
            return set()  # only its end or its length is another: see _cancelled_in_place
        if any(_dead(i) in on and x.get("status") != "cancelled" for i, x in group.singles.items()):
            return set()
        old = _Group(group.master, {}, group.home)
        old.series = replace(group.series, start=start, tz=tz, all_day=len(start) == 10, second=[])
        out = {
            raw["id"]: d
            for d, (raw, now) in group.dates.items()
            if now == CANCELLED and _dead(raw["id"]) not in journal["known"] and old._day(raw["originalStartTime"]) == d
        }
        if not out:
            return set()
        sure = self._after_the_move(group, {*out})[0]
        if self._moved[0] == group.master["id"]:  # else nothing tells when our change arrived
            sure |= out.keys() - self._since_the_master(group, -self._span(journal))
        return {out[i] for i in out.keys() - sure}

    def _after_the_move(self, group: _Group, came: set[str]) -> tuple[set[str], bool]:
        """The ids of what somebody has changed after the series moved. `came`: the exceptions with another time than
        before. Google does not say which time it gives those that it moves itself. If one of them is not later than
        the series, none is by its doing. If all are, the time tells nothing, unless it is later than the answer to the
        write, or by so much that it cannot be of the same one. Also: whether it tells."""
        changed = self._since_the_master(group)
        if not came <= changed:
            return changed, True
        ours = self._moved[0] == group.master["id"]
        changed = self._since(group, self._moved_by) if ours else self._since_the_master(group, _SAME_WRITE)
        return changed, came <= changed

    def _since_the_master(self, group: _Group, by: float = 0.001) -> set[str]:
        """The ids of what was changed after the series was. Google gives no time for a cancelled one, but it takes one
        to ask by (events.list, `updatedMin`). By now somebody may have renamed the series: our own write counts."""
        at = self._moved[1] if self._moved[0] == group.master["id"] else 0.0
        return self._since(group, (at or _stamp(group.master)) + by)

    def _since(self, group: _Group, moment: float) -> set[str]:
        """The ids of what was changed at that moment or later. What is missing is taken for older, and a cancel that is
        older than our write for a person's. So a list that lags behind must not count: it has to show the series as we
        know it. When the moment is after that it cannot, and is asked for three times."""
        after = datetime.fromtimestamp(moment, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        params = {"iCalUID": group.master["iCalUID"], "showDeleted": "true", "maxResults": 2500, "updatedMin": after}
        at, found, asked = _stamp(group.master), set(), 0
        for attempt in range(6):
            items, more = {}, dict(params)
            while True:
                page = self._list(more)
                items |= {r["id"]: r for r in page["items"]}
                if not page.get("nextPageToken"):
                    break
                more["pageToken"] = page["nextPageToken"]
            found |= items.keys()
            if _stamp({"updated": after}) > at:
                asked += 1
                if asked == 3:
                    return found
            elif _stamp(items.get(group.master["id"], {})) >= at:
                return found
            else:
                self._sleep(0.1 * 2**attempt)
        raise _Conflict("the list lags behind")

    def _cancelled_before(self, group: _Group, journal: Mapping[str, Any]) -> set[str]:
        """Dates that a person cancelled between our last read and our move of the series, where Google leaves the
        exceptions at their old time. It may also leave a changed one behind as cancelled: that is no cancelled date.
        The others show whether it does: one that is alive at its old time, or that was cancelled and that nobody has
        touched since. (One that a person has just put back is cancelled as well when Google undoes them all.) With no
        others it cannot be known, and the date is kept."""
        if not (was := journal.get("was")):
            return set()
        if journal.get("renamed") and self._moved[0] != group.master["id"]:
            return set()  # what was after the move is told by the time of that, which only we know who made it
        start, tz, off, *_ = was
        ours = group.outside()  # cancelled by us as they stayed at the old time, whatever a list says
        dead = {_dead(i): i for i, r in group.singles.items() if r.get("status") == "cancelled"}
        alive = {_dead(r["id"]) for r in group.strays}
        if alive.isdisjoint(journal["known"]):
            stayed = {dead[x] for x in off if x in dead}
            if not stayed or not (asof := _stamp({"updated": journal.get("asof")})):
                return set()
            if stayed <= self._since(group, asof + 0.001):
                return set()
        there = {raw["id"] for raw, _ in group.dates.values()}
        left = journal.get("left") or ()  # cancelled long before, on a date that the series did not have then
        if not (ids := {i for x, i in dead.items() if x not in (*off, *left, *ours) and i not in there}):
            return set()
        old = _Group(group.master, {}, group.home)
        old.series = replace(group.series, start=start, tz=tz, all_day=len(start) == 10, second=[])
        # Those after the series were ours: `_finish` cancels what stayed at the old time, and may have been cut off
        days = {old._day(group.singles[i].get("originalStartTime") or {}) for i in ids - self._since_the_master(group)}
        return {d for d in days if d and canonical.has_date(group.series, d)}

    @staticmethod
    def _as_known(group: _Group, journal: Mapping[str, Any], day: str, now: Mapping[str, Any]) -> bool:
        """Whether a date looks as it did when we began, or as Google may have left it."""
        known = journal["known"]
        # The first: a journal from a version that did not say which of them were cancelled
        dead = {"x" + day} if now == CANCELLED else set()
        if dead and day in group.dates:
            dead.add(_dead(group.dates[day][0]["id"]))
        return whose(group.print(dict(now)), None, wrote=known) == OURS or not dead.isdisjoint(known)

    @staticmethod
    def _own_since(group: _Group, journal: Mapping[str, Any], day: str, now: Mapping[str, Any]) -> dict[str, Any]:
        """The series was given another text by someone before we were done: the date still has the one that was meant,
        and Google shows it as the date's own from now on."""
        own, was = journal["dates"].get(day) or {}, journal.get("texts") or {}
        late = group.unaware.get(day) or {}  # we wrote it after that: then it is not the date's own
        return {
            f: now[f]
            for f in _TEXTS
            if f not in own
            and late.get(f, now[f]) == now[f]
            and now[f] != getattr(group.series, f)
            and was.get(f) == _print_text(now[f])
        }

    @staticmethod
    def _followed(group: _Group, journal: Mapping[str, Any], day: str, now: dict[str, Any]) -> dict[str, Any]:
        raw = group.dates[day][0] if day in group.dates else group.left_at(day)
        before, own = journal.get("before") or {}, journal["dates"].get(day) or ()
        return group.followed(day, raw, now, before, own, day in journal.get("follow", ()))

    def _lost(self, group: _Group, journal: Mapping[str, Any], day: str, now: Mapping[str, Any]) -> dict[str, Any]:
        """What a date that a person has changed since lost by our change of its series, not by that person: Google may
        write the texts of the series over it, or begin with an empty date where the series is moved. Not once we have
        put it right: then it was that person who changed the series, and Google writes that over it as well."""
        own, mine = journal["dates"].get(day) or {}, _private(group.dates[day][0])
        if mine.get(_FOR) == _print(journal.get("texts")):
            return {}
        pattern = group.pattern(day)
        # A copy of the text that the series had, which Google leaves on the date
        before = journal.get("before") or {}
        old = {f for f in _TEXTS if f in before and whose(_print_text(now[f]), before[f]) == SAME}
        if own.get("cancelled"):  # and which that person did not give it when they put it back
            return {f: pattern[f] for f in old if pattern[f] != now.get(f)}
        same = {f for f in own if now.get(f) == pattern.get(f)}
        ends = {f for f in own if f in ("start", "end", "second")}
        if any(now[n] != pattern[n] for n in _ENDS):
            same -= ends
        elif ends:
            same |= ends
        # Is it a new one? One that had something of its own still has some of it, or the mark that we wrote it. (A new
        # one can have the marks of its series.) And one that had that mark, and has it no more, is new for certain
        still = any(now.get(f) == v != pattern.get(f) for f, v in own.items())
        marked = day in journal.get("marked", ())
        new = "moves" in (journal.get("over") or ()) and (not still or marked) and _SAME not in mine
        lost = {f: own[f] for f in same if new or f in (journal.get("over") or ())}
        # Of a date that still is what it was, a text that had been its own is no such copy: that person gave it that
        lost |= {f: own.get(f, pattern[f]) for f in old if new or f not in own}
        # What it showed before we changed the series, and was to get anew: that person changed something else of it
        had = (journal.get("had") or {}).get(day) or {}
        lost |= {f: own[f] for f in _TEXTS if f in own and had.get(f) == _print_text(now[f])}
        if "start" in own and had.get("start") == group.print(_at(now)):
            lost |= {f: own[f] for f in ends}
        lost |= {f: v for f, v in self._followed(group, journal, day, dict(now)).items() if v != now.get(f)}
        return {f: v for f, v in lost.items() if v != now.get(f)}

    def _put_date(
        self, group: _Group, day: str, meant: dict[str, Any], change: str = "", theirs: bool = False, said: float = 0.0
    ) -> Raw | None:
        """`change`: of the series, as part of which it is written. `theirs`: a person has just changed the date, and it
        must not look as if only we had. `said`: when a person gave it what we only write again."""
        now = group.now(day)
        raw = group.dates[day][0] if day in group.dates else self._instance(group, day)
        if raw is None:
            log.warning("google: %s has no %s", group.master["id"], day)
            return None
        if day not in group.dates and self._just_changed(group, day, raw):
            raise _Conflict("somebody has just changed that date")
        body: Raw
        if meant.get("cancelled"):
            body = {"status": "cancelled"}
        else:
            back = now == CANCELLED or raw.get("status") == "cancelled"
            # Cancelled ones from other times of the series may be left. Should it get such a time again, they would
            # count again, and look like a new cancel of the date that is put back now
            left = [x for x in group.singles.values() if x.get("status") == "cancelled" and x["id"] != raw["id"]]
            left = [x for x in left if group._old_day(x.get("originalStartTime") or {}) == day]
            if back and any(_dead(x["id"]) not in group.outside() for x in left):
                self._ours(group, left)
            body = {"status": "confirmed"} if back else {}
            for f, name in _TEXTS.items():
                if back or now[f] != meant[f]:
                    body[name] = notes_for_google(meant[f]) if f == "notes" else meant[f]
            tz = group.series.tz or group.home
            when = meant["start"], meant["end"], tz, meant.get("second") or ()
            if back or not raw.get("start") or _clock(raw, tz) != canonical.on_the_clock(*when):
                body |= _when(*when)
        pattern = group.pattern(day)
        # Only what is in this request: another text that the date shows is its own, if its series has a new one by now
        sent = [*(f for f, name in _TEXTS.items() if name in body), *(["start"] if "start" in body else [])]
        same = [f for f in sent if f in meant and meant[f] == pattern[f]]
        if "start" in same and (meant["end"] != pattern["end"] or meant.get("second")):
            same.remove("start")
        body["extendedProperties"] = {
            "private": {
                _WROTE: (_THEIRS if theirs else "") + group.print(meant),
                _SAME: " ".join([_dead(raw["id"]), *same]),
                _FOR: change,
                _SINCE: f"{said} {group.print(meant)}" if said else None,
            }
        }
        made = self._call("PATCH", raw["id"], body=body, etag=raw.get("etag")) or raw
        group.singles[made["id"]] = made
        group.read()
        return made

    def _just_changed(self, group: _Group, day: str, raw: Raw) -> bool:
        """An occurrence that is not as its series: it got something of its own after we had read them all. Said once of
        each version, should it only look so."""
        version = raw["id"], str(raw.get("etag"))
        if version in self._told:
            return False
        if raw.get("status") != "cancelled":
            pattern, tz = group.pattern(day), group.series.tz or group.home
            when = pattern["start"], pattern["end"], tz, pattern.get("second") or ()
            now = group._content(raw, day)
            if all(now[f] == pattern[f] for f in _TEXTS) and _clock(raw, tz) == canonical.on_the_clock(*when):
                return False
        self._told.add(version)
        return True

    def _instance(self, group: _Group, day: str) -> Raw | None:
        """The occurrence of a date that is not an exception yet."""
        s, path = group.series, group.master["id"] + "/instances"
        start = s.start[10:]
        zone = ZoneInfo(s.tz or group.home)
        at = day if s.all_day else datetime.fromisoformat(day + start).replace(tzinfo=zone).isoformat()
        begin = datetime.fromisoformat(day).replace(tzinfo=UTC)
        around = {
            "timeMin": (begin - timedelta(days=1)).isoformat(),
            "timeMax": (begin + timedelta(days=2)).isoformat(),
        }
        for params in ({"originalStart": at}, around):
            try:
                page = self._list({**params, "showDeleted": "true"}, path)
            except Refused as e:
                if not e.bad_request:
                    raise
                continue
            for raw in page["items"]:
                if group._day(raw.get("originalStartTime") or {}) == day:
                    return raw
        return None

    # -- HTTP --

    def _call(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: Raw | None = None,
        etag: str | None = None,
        allow: tuple[int, ...] = (),
    ) -> Raw | None:
        """The answer; None for an empty one or a status in `allow`."""
        params = dict(params or {})
        if method != "GET":
            params["sendUpdates"] = "none"
        url = self._url + (f"/{quote(path, safe='/')}" if path else "")
        headers = {"If-Match": etag} if etag else {}
        token = self.tokens.access()
        for again in (True, False):
            before, self.acted = self.acted, self.acted or may_have_acted(method)
            r = _send(self._client, method, url, params=params, json=body, headers=headers | _bearer(token))
            self.server_clock.heard(r.headers.get("Date"))
            self.acted = before or may_have_acted(method, r.status_code)
            if r.status_code != 401 or not again:
                break
            token = self.tokens.access(stale=token)
        if r.status_code in allow:
            return None
        return _answer(r, method)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _send(client: httpx.Client, method: str, url: str, **kw: Any) -> httpx.Response:
    try:
        return client.request(method, url, **kw)
    except httpx.HTTPError as e:
        raise ServiceDown(f"Google did not answer ({type(e).__name__})", undone=undone(method)) from e


def _answer(r: httpx.Response, method: str = "GET") -> Raw | None:
    """The JSON of a good answer; the right exception for any other."""
    status = r.status_code
    if status == 204:
        return None
    try:
        data = r.json()
    except ValueError:
        data = None
    if 200 <= status < 300:
        if not isinstance(data, dict):  # a hotel's or a router's login page, most likely
            raise ServiceDown("That was not an answer from Google")
        return data
    error = data.get("error") if isinstance(data, dict) else None
    error = error if isinstance(error, dict) else {}
    reasons = [str(e.get("reason")) for e in error.get("errors") or [] if isinstance(e, dict)]
    message = f"{status} {' '.join(reasons)}: {error.get('message') or ''}"
    try:
        wait = float(r.headers["Retry-After"])
    except (KeyError, ValueError):
        wait = None
    if status == 429 or (status == 403 and any(x in _BUSY for x in reasons)):
        raise ServiceDown(f"Google asks us to wait ({message})", wait or 60.0, True)
    if status >= 500 or status in (408, 407) or data is None:
        raise ServiceDown(f"Google is not well ({message})", wait, undone(method, status))
    if status == 401 or any("insufficientPermissions" in x or "insufficient" in x.lower() for x in reasons):
        raise Denied(f"Google wants you to log in again ({message})")
    if status == 403 and "accessNotConfigured" in reasons:
        raise ServiceDown(f"The Google Calendar API is not switched on for this app ({message})")
    if status == 403:
        raise Refused("Google does not let you change this event.", read_only=True)
    if status in (404, 410):
        raise _Gone(message)
    if status == 412:
        raise _Conflict(message)
    if status == 409:  # "conflict": two writes at once
        raise ServiceDown(message)
    raise Refused(f"Google did not take it ({message})", bad_request=True)


def calendars(tokens: Access, client: httpx.Client | None = None, base_url: str = API) -> list[dict[str, Any]]:
    """The calendars a person can link: `id`, `name`, `color`, `tz`, `primary`, `writable`; their own first."""
    client = client or httpx.Client(timeout=20)
    out, params = [], {"maxResults": 250}
    while True:
        token = tokens.access()
        url = f"{base_url}/users/me/calendarList"
        r = _send(client, "GET", url, params=params, headers=_bearer(token))
        if r.status_code == 401:
            r = _send(client, "GET", url, params=params, headers=_bearer(tokens.access(stale=token)))
        try:
            page = _answer(r) or {}
        except (_Gone, Refused) as e:
            raise Denied(f"Google does not show the calendars of this account ({e})") from None
        for c in page.get("items") or []:
            if c.get("accessRole") in ("owner", "writer", "reader"):
                out.append(
                    {
                        "id": c["id"],
                        "name": c.get("summaryOverride") or c.get("summary") or c["id"],
                        "color": c.get("backgroundColor") or "",
                        "tz": c.get("timeZone") or "",
                        "primary": bool(c.get("primary")),
                        "writable": c["accessRole"] != "reader",
                    }
                )
        if not page.get("nextPageToken"):
            return sorted(out, key=lambda c: (not c["primary"], not c["writable"], c["name"].lower()))
        params["pageToken"] = page["nextPageToken"]


# -- logging in --------------------------------------------------------------------------------------------------------

RETURN_PATH = "/family/oauth/google"  # where the relay page sends the phone back to; also in docs/relay/index.html
PASTE_URI = "http://127.0.0.1:8976/"  # without a relay: nothing answers there, and the person copies the address
_LOGIN_TIME = 900
_PRIVATE = [IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")]
_HOME_NAME = re.compile(r"(?:[a-z0-9-]+|(?:[a-z0-9-]+\.)+(?:local|lan|home|internal|home\.arpa))", re.I)


def home_address(address: str) -> str:
    """`http://host[:port]` when that is an address in a home; ValueError when it could be anywhere else."""
    p = urlsplit(address.strip())
    host = p.hostname or ""
    if p.scheme not in ("http", "https") or p.username is not None or p.path not in ("", "/") or p.query or p.fragment:
        raise ValueError(f"{address!r} is not the address of a server")
    try:
        ip = ip_address(host)
    except ValueError:
        ok = bool(_HOME_NAME.fullmatch(host)) and not host.replace(".", "").isdigit() and not host.startswith("0x")
    else:
        ok = isinstance(ip, IPv4Address) and any(ip in n for n in _PRIVATE)
    if not ok:
        raise ValueError(f"{host!r} is not an address in a home network")
    return f"{p.scheme}://{host}" + (f":{p.port}" if p.port else "")


class GoogleLogin:
    """OAuth for a server at home, authorization code with PKCE (docs/family-google.md, For one home).

    Each home has its own registration. What protects a login is the PKCE verifier, which never leaves this server, and
    `state`, which works once.
    """

    def __init__(
        self,
        client_id: str = "",
        client_secret: str = "",
        relay: str = "",
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client_id = client_id or os.environ.get("GOOGLE_CLIENT_ID", "")
        self.client_secret = client_secret or os.environ.get("GOOGLE_CLIENT_SECRET", "")
        self.relay = relay or os.environ.get("GOOGLE_RELAY_URL", "")
        self._client = client or httpx.Client(timeout=20)
        self._clock = clock
        self._waiting: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return bool(self.client_id)

    @property
    def paste(self) -> bool:
        """No relay page: the person has to copy the address they end at into a field (`login_finish({"url": …})`)."""
        return not self.relay

    def login_start(self, server_address: str) -> dict[str, str]:
        """`url` is where the phone goes, in its own browser: Google does not allow logins inside an app's web view."""
        nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        plain = json.dumps({"a": home_address(server_address), "s": "google", "n": nonce}, separators=(",", ":"))
        state = base64.urlsafe_b64encode(plain.encode()).decode().rstrip("=")
        now = self._clock()
        with self._lock:
            self._waiting = {n: w for n, w in self._waiting.items() if w[1] > now}
            self._waiting[nonce] = (verifier, now + _LOGIN_TIME)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        query = {
            "client_id": self.client_id,
            "redirect_uri": self.relay or PASTE_URI,
            "response_type": "code",
            "scope": f"{EVENTS_SCOPE} {LIST_SCOPE}",
            "access_type": "offline",  # with a refresh token
            "prompt": "consent select_account",  # and again when the same account is linked a second time
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
        }
        return {"url": f"{AUTH_URL}?{urlencode(query)}", "state": state}

    def login_finish(self, params: Mapping[str, str]) -> dict[str, Any]:
        """The query Google came back with, or `{"url": …}`, the address a person pasted. Returns the tokens to keep."""
        if params.get("url"):
            params = dict(parse_qsl(urlsplit(params["url"].strip()).query))
        try:
            state = params["state"]
            nonce = json.loads(base64.urlsafe_b64decode(state + "=" * (-len(state) % 4)))["n"]
        except (KeyError, ValueError, TypeError):
            raise Denied("That is not an answer from Google. Start again.") from None
        with self._lock:
            verifier, until = self._waiting.pop(nonce, ("", 0.0)) if isinstance(nonce, str) else ("", 0.0)
        if not verifier or until < self._clock():
            raise Denied("That took too long, or it was used already. Start again.")
        if params.get("iss", "https://accounts.google.com") != "https://accounts.google.com":
            raise Denied("That answer did not come from Google. Start again.")
        if params.get("error") or not params.get("code"):
            raise Denied("Google was not allowed to share the calendar. Start again and choose Allow.")
        tokens = self._token(
            {
                "grant_type": "authorization_code",
                "code": params["code"],
                "code_verifier": verifier,
                "redirect_uri": self.relay or PASTE_URI,
            }
        )
        if EVENTS_SCOPE not in tokens["scope"].split() or LIST_SCOPE not in tokens["scope"].split():
            raise Denied("Both boxes on Google's page must be ticked for the calendar to work. Start again.")
        if not tokens["refresh_token"]:
            raise Denied("Google did not give lasting access. Start again.")
        return tokens

    def refresh(self, tokens: Mapping[str, Any]) -> dict[str, Any]:
        new = self._token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
        return {**tokens, **{k: v for k, v in new.items() if v}}

    def revoke(self, tokens: Mapping[str, Any]) -> None:
        """Google forgets us; also fine when it already has. Ends every link this account has made with the app."""
        r = _send(self._client, "POST", REVOKE_URL, data={"token": tokens["refresh_token"]})
        if r.status_code not in (200, 400):
            raise ServiceDown(f"Google did not answer ({r.status_code})")

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        form |= {"client_id": self.client_id}
        if self.client_secret:
            form["client_secret"] = self.client_secret
        r = _send(self._client, "POST", TOKEN_URL, data=form)
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict) or r.status_code >= 500 or r.status_code == 429:
            raise ServiceDown(f"Google did not answer ({r.status_code})")
        if r.status_code != 200 or not data.get("access_token"):
            log.warning("google: %s %s", data.get("error"), data.get("error_description"))
            if data.get("error") in ("invalid_client", "unauthorized_client", "redirect_uri_mismatch"):
                raise Denied("This copy of ChairFrame is not known to Google. It may need an update.")
            raise Denied("Google wants you to log in again.")
        return {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token", ""),
            "expires_at": self._clock() + float(data.get("expires_in", 3600)),
            "scope": data.get("scope", ""),
        }


class TokenSource:
    """The tokens of one account, for all of its calendars. `save` gets the new dict each time it changes."""

    def __init__(self, login: GoogleLogin, tokens: dict[str, Any], save: Callable[[dict[str, Any]], None]) -> None:
        self._login, self._tokens, self._save = login, tokens, save
        self._lock = threading.Lock()

    def access(self, stale: str = "") -> str:
        with self._lock:
            t = self._tokens
            if t["access_token"] == stale or t["expires_at"] < self._login._clock() + 60:
                self._tokens = t = self._login.refresh(t)
                self._save(t)
            return t["access_token"]
