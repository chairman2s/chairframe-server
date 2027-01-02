"""Outlook and Microsoft 365 calendars through Microsoft Graph v1.0. What it rests on: docs/family-outlook.md.

**One Series is several things in Graph**: a series master, its exceptions (each with its own id and etag) and a list of
cancelled dates. `get` and `changes` fold them into one `Remote`, whose etag covers all of them.

**A half-written change is never read as a person's.** Changing the times or the rule of a series makes Outlook forget
its single-date changes, so `update` has to write them back one by one, and may be cut off in the middle. The same
request that changes the master therefore also writes a marker into an extended property of the event
(`ChairFrameState`, `todo`): the times and rule that were meant, every single-date change that was meant, and what the
exceptions looked like before. While it is there, a date that is missing, or still looks as it did before, is reported
as it was meant; a date that looks like neither was changed by a person, and is reported as it is. If the master has
other times or another rule than the marker says, a person changed the series afterwards and the marker is void.
`changes` finishes what was cut off, and the last request takes the marker away. Changes that do not make Outlook
forget anything need no marker: cut off in the middle, each part is either as before or as the hub has it.

**Never doubled.** The event's key is in a second extended property (`ChairFrameKey`), which `create` looks for first.
`transactionId` is made from the key, so a create that arrives after all, however late, makes no second event. When the
event with that id has been deleted, the next one has the next id of the key. Microsoft does not say whether that holds
once the event is deleted, so each request also has a mark of its own (`ChairFrameBorn`), saved before it is sent.

**What Outlook rewrites** (text into HTML, zones into Windows names, rules into its own form) is compared in one normal
form. The property also holds what we wrote, and as long as Outlook's version still means the same, ours is reported.
"""

from __future__ import annotations

import base64
import calendar as _calendar
import contextlib
import hashlib
import html
import json
import re
import threading
import time
import unicodedata
import uuid
import zlib
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from itertools import islice, pairwise
from typing import Any
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo

import httpx

from . import recur, whose
from . import series as canonical
from .model import (
    Changed,
    Changes,
    Denied,
    NotThere,
    Remote,
    Series,
    ServerClock,
    ServiceDown,
    may_have_acted,
    undone,
)
from .series import on_the_clock
from .whose import SOON
from .winzones import TO_IANA, TO_WINDOWS, windows_zone

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com/common/oauth2/v2.0"
SCOPES = "Calendars.ReadWrite offline_access User.Read"

_SET = "{7c3f0f3e-6d0b-4c58-9a57-2f1d8f6f4b1e}"  # ours alone: made for this
_OURS = uuid.UUID("7c3f0f3e-6d0b-4c58-9a57-2f1d8f6f4b1e")
KEY_PROP = f"String {_SET} Name ChairFrameKey"
STATE_PROP = f"String {_SET} Name ChairFrameState"
BORN_PROP = f"String {_SET} Name ChairFrameBorn"  # another one for each time we make an event, and never changed
_PROPS = f"singleValueExtendedProperties($filter=id eq '{KEY_PROP}' or id eq '{STATE_PROP}' or id eq '{BORN_PROP}')"
_FIELDS = (
    "id,subject,body,start,end,isAllDay,location,recurrence,originalStartTimeZone,originalStart,type,seriesMasterId,"
    "iCalUId,createdDateTime,lastModifiedDateTime,changeKey,isOrganizer,isOnlineMeeting,attendees,"
    "categories,isReminderOn,reminderMinutesBeforeStart,showAs,importance,sensitivity"
)
# What a person can give an event in Outlook that is no part of ours, and that a new one can be made with
_EXTRAS = ("categories", "isReminderOn", "reminderMinutesBeforeStart", "showAs", "importance", "sensitivity")
_FULL = _FIELDS + ",occurrenceId,cancelledOccurrences,exceptionOccurrences"

FULL_EVERY = 86400.0  # read everything once a day, whatever the change lists say
WINDOW_BACK, WINDOW_AHEAD = 30, 335  # days of the change list; Exchange allows views of at most two years
_LONG = 2000  # longer notes are not repeated in the property


class _Gone(Exception):
    """404: no such event."""


class _Conflict(Changed):
    """409 or 412."""


class _Expired(Exception):
    """The change list has to start again."""


class Refused(ServiceDown):
    """Outlook says no to what we asked, and will say so again. The text is for people."""

    def __init__(self, words: str, code: str = "") -> None:
        super().__init__(words)
        self.code = code


class NoFit(ValueError):
    """Outlook has no form for this; the text is for people."""


# -- logging in --------------------------------------------------------------------------------------------------------


def login_start(client_id: str, client: httpx.Client | None = None, login_url: str = LOGIN) -> dict[str, Any]:
    """→ {url, code, device_code, interval, expires_at}. Show `url` and `code`; give all of it to `login_poll`."""
    if not client_id:
        raise Denied("Outlook is not set up on this server: MS_CLIENT_ID is missing")
    status, a = _login_post(client, f"{login_url}/devicecode", {"client_id": client_id, "scope": SCOPES})
    if status != 200:
        raise Denied(_login_words(a))
    return {
        "url": a["verification_uri"],
        "code": a["user_code"],
        "device_code": a["device_code"],
        "interval": float(a.get("interval") or 5),
        "expires_at": time.time() + float(a.get("expires_in") or 900),
    }


def login_poll(
    client_id: str, started: dict[str, Any], client: httpx.Client | None = None, login_url: str = LOGIN
) -> dict[str, Any] | None:
    """One question, at least `started["interval"]` seconds after the last. The tokens to keep, or None: not yet.
    Denied when the person said no or the code is too old."""
    status, a = _login_post(
        client,
        f"{login_url}/token",
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": client_id,
            "device_code": started["device_code"],
        },
    )
    if status == 200:
        return _tokens(a, {})
    if a.get("error") == "slow_down":
        started["interval"] = float(started.get("interval") or 5) + 5  # RFC 8628, 3.5
        return None
    if a.get("error") == "authorization_pending":
        return None
    if a.get("error") in ("expired_token", "code_expired"):
        raise Denied("The code is too old. Start again to get a new one")
    if a.get("error") in ("authorization_declined", "access_denied"):
        raise Denied("The login was turned down")
    raise Denied(_login_words(a))


def _login_words(a: dict[str, Any]) -> str:
    text = str(a.get("error_description") or a.get("error") or "no answer").splitlines()[0]
    return f"Microsoft did not let us in: {text}"


def _login_post(client: httpx.Client | None, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
    try:
        r = client.post(url, data=data) if client else httpx.post(url, data=data, timeout=30)
    except httpx.TransportError as e:
        raise ServiceDown(f"No contact with Microsoft: {type(e).__name__}") from e
    if r.status_code == 429 or r.status_code >= 500:
        raise ServiceDown("Microsoft's login is busy", _retry_after(r))
    try:
        a = r.json()
    except ValueError as e:
        raise ServiceDown("Microsoft's login gave an answer we cannot read") from e
    return r.status_code, a if isinstance(a, dict) else {}


def _tokens(a: dict[str, Any], old: dict[str, Any]) -> dict[str, Any]:
    new = a.get("refresh_token") or old.get("refresh_token", "")
    kept = old.get("refresh_token") if new != old.get("refresh_token") else old.get("previous")
    return {
        "access_token": a["access_token"],
        "expires_at": time.time() + float(a.get("expires_in") or 3600),
        "refresh_token": new,
        "previous": kept or "",
    }


class Tokens:
    """The tokens of one account. Every refresh gives a new refresh token: it is saved before the access token is used,
    and the one before is kept, since Microsoft does not revoke it: a crash at any point leaves one that works."""

    def __init__(
        self,
        client_id: str,
        data: dict[str, Any],
        save: Callable[[dict[str, Any]], None],
        client: httpx.Client | None = None,
        login_url: str = LOGIN,
    ) -> None:
        self._client_id, self._data, self._save = client_id, dict(data), save
        self._client, self._url = client, login_url
        self._lock = threading.Lock()

    def access(self, refused: str | None = None) -> str:
        """A token to use now. `refused`: the one Graph just turned down."""
        with self._lock:
            token = self._data.get("access_token") or ""
            if token and token != refused and self._data.get("expires_at", 0) - 120 > time.time():
                return token
            words = "Log in to Outlook again"
            for refresh in dict.fromkeys((self._data.get("refresh_token"), self._data.get("previous"))):
                if not refresh:
                    continue
                form = {
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "refresh_token": refresh,
                    "scope": SCOPES,
                }
                status, a = _login_post(self._client, f"{self._url}/token", form)
                if status == 200:
                    new = _tokens(a, {**self._data, "refresh_token": refresh})
                    self._save(dict(new))
                    self._data = new
                    return new["access_token"]
                words = f"Log in to Outlook again. {_login_words(a)}"
            raise Denied(words)


# -- rules -------------------------------------------------------------------------------------------------------------

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_BY = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_INDEX = {"first": 1, "second": 2, "third": 3, "fourth": 4, "last": -1}
_NTH = {v: k for k, v in _INDEX.items()}
_DAY_SETS = (frozenset(range(7)), frozenset(range(5)), frozenset((5, 6)))


@dataclass(frozen=True, slots=True)
class Rule:
    """A Graph recurrence without the parts that say nothing. `day` past the end of a month is its last day."""

    kind: str  # Graph's type
    interval: int = 1
    days: frozenset[int] = frozenset()  # Monday is 0
    nth: int = 0
    day: int = 0
    month: int = 0
    wkst: int = 0  # 0 when it makes no difference
    count: int = 0
    until: date | None = None

    def dates(self, start: date) -> Iterator[date]:
        n = 0
        for d in self._all(start):
            if d < start:
                continue
            if self.until and d > self.until:
                return
            yield d
            n += 1
            if n == self.count:
                return

    def _all(self, start: date) -> Iterator[date]:
        try:
            if self.kind == "daily":
                while True:
                    yield start
                    start += timedelta(days=self.interval)
            if self.kind == "weekly":
                week = start - timedelta(days=(start.weekday() - self.wkst) % 7)
                offsets = sorted((d - self.wkst) % 7 for d in self.days)
                while True:
                    for o in offsets:
                        yield week + timedelta(days=o)
                    week += timedelta(weeks=self.interval)
            step = self.interval * (12 if self.kind.endswith("Yearly") else 1)
            at = start.year * 12 + ((self.month or start.month) - 1)
            while True:
                yield self._in_month(at // 12, at % 12 + 1)
                at += step
        except (OverflowError, ValueError):  # the year 10000
            return

    def _in_month(self, year: int, month: int) -> date:
        last = _calendar.monthrange(year, month)[1]
        if self.kind.startswith("absolute"):
            return date(year, month, min(self.day, last))
        fits = [d for d in range(1, last + 1) if date(year, month, d).weekday() in self.days]
        return date(year, month, fits[self.nth - 1 if self.nth > 0 else self.nth])


def _lengths(interval: int, month: int) -> tuple[int, int]:
    """The shortest and the longest of the months a rule comes to."""
    months = {(month - 1 + k * interval) % 12 + 1 for k in range(12)}
    return min(_calendar.monthrange(2027, m)[1] for m in months), max(_calendar.monthrange(2028, m)[1] for m in months)


def _week_counts(interval: int, days: frozenset[int], start: date) -> bool:
    """Whether the first day of the week makes a difference."""
    return interval > 1 and days != {start.weekday()}


def rule_from_rrule(rrule: str, start: date, tz: str = "", clock: str = "00:00") -> Rule:
    """Exactly the same dates, or NoFit."""
    parts = dict(p.split("=", 1) for p in rrule.upper().removeprefix("RRULE:").split(";") if "=" in p)
    freq = parts.pop("FREQ", "")
    known = {"INTERVAL", "COUNT", "UNTIL", "WKST", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS"}
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or set(parts) - known:
        raise NoFit("Outlook has no such way of repeating")
    try:
        interval, count = int(parts.get("INTERVAL", 1)), int(parts.get("COUNT", 0))
        setpos = [int(x) for x in parts["BYSETPOS"].split(",")] if "BYSETPOS" in parts else []
        mdays = sorted({int(x) for x in parts["BYMONTHDAY"].split(",")}) if "BYMONTHDAY" in parts else []
        months = {int(x) for x in parts["BYMONTH"].split(",")} if "BYMONTH" in parts else set()
        wkst = _BY.index(parts.get("WKST", "MO"))
        byday = []
        for x in filter(None, parts.get("BYDAY", "").split(",")):
            byday.append((int(x[:-2]) if x[:-2] else 0, _BY.index(x[-2:])))
        until = _until(parts["UNTIL"], tz, clock) if "UNTIL" in parts else None
    except ValueError as e:
        raise NoFit("Outlook cannot read this way of repeating") from e
    if interval > 99:
        raise NoFit("Outlook repeats at most every 99 days, weeks, months or years")
    if count > 999:
        raise NoFit("Outlook repeats at most 999 times")
    if interval < 1 or count < 0 or ("COUNT" in parts and not count) or (count and until):
        raise NoFit("Outlook cannot read this way of repeating")
    if until and until.year > 4499:
        until = None  # ErrorRecurrenceEndDateTooBig, and nobody will miss it
    ends: dict[str, Any] = {"count": count, "until": until}
    days = frozenset(d for _, d in byday)
    nths = {n for n, _ in byday}
    no = NoFit("Outlook cannot repeat on this mix of days")

    if freq == "DAILY":
        if mdays or months or setpos or nths - {0}:
            raise no
        if not days:
            return Rule("daily", interval, **ends)
        if interval != 1:
            raise no
        freq = "WEEKLY"
    if freq == "WEEKLY":
        if mdays or months or setpos or nths - {0}:
            raise no
        days = days or frozenset((start.weekday(),))
        return Rule("weekly", interval, days, wkst=wkst if _week_counts(interval, days, start) else 0, **ends)

    yearly = freq == "YEARLY"
    if yearly and not months:
        if byday or (mdays and mdays != [start.day]):
            raise NoFit("Outlook repeats in one month of the year only")
        if mdays:  # RFC 5545: that day of every month
            if interval != 1:
                raise no
            yearly = False
        else:
            months = {start.month}
    if len(months) > 1 or (months and not yearly):
        raise NoFit("Outlook repeats either every so many months, or in one month of the year")
    month = months.pop() if months else start.month
    kind, at = ("Yearly", {"month": month}) if yearly else ("Monthly", {})
    shortest, longest = _lengths(12 if yearly else interval, month)

    if byday:
        if mdays:
            raise no
        if len(byday) == 1 and byday[0][0] and not setpos:
            nth = byday[0][0]
        elif nths == {0} and len(setpos) == 1:
            nth = setpos[0]
            if len(days) > 1 and days not in _DAY_SETS:
                raise no
        else:
            raise NoFit("Outlook repeats on one day of the month")
        if nth not in _NTH:
            raise NoFit("Outlook only knows the first, second, third, fourth and last such day of a month")
        return Rule("relative" + kind, interval, days, nth, **at, **ends)
    if mdays == [-1] and not setpos:
        day = 31
    elif setpos == [-1] and len(mdays) > 1 and mdays == list(range(28, mdays[-1] + 1)):
        day = mdays[-1]  # the 30th, or the last day of a shorter month
    elif len(mdays) > 1 or setpos or (mdays and mdays[0] < 1):
        raise NoFit("Outlook repeats on one day of the month")
    else:
        day = mdays[0] if mdays else start.day
        if day > shortest:
            raise NoFit(
                f"Outlook moves day {day} to the last day of shorter months instead of leaving those months out"
            )
    return Rule("absolute" + kind, interval, day=31 if day >= longest else day, **at, **ends)


def _until(value: str, tz: str, clock: str) -> date:
    """The last date that can have an occurrence, in the event's zone."""
    value = value.replace("-", "").replace(":", "")
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").date()
    at = datetime.strptime(value.removesuffix("Z")[:13], "%Y%m%dT%H%M")
    if value.endswith("Z") and tz:
        at = at.replace(tzinfo=UTC).astimezone(ZoneInfo(tz)).replace(tzinfo=None)
    return at.date() - timedelta(days=at.strftime("%H:%M") < clock)


def rule_to_rrule(rule: Rule, start: date) -> str:
    """The shortest text with the same dates. UNTIL is the last date, in the event's zone."""
    yearly = rule.kind.endswith("Yearly")
    out = ["FREQ=" + {"daily": "DAILY", "weekly": "WEEKLY"}.get(rule.kind, "YEARLY" if yearly else "MONTHLY")]
    if rule.interval > 1:
        out.append(f"INTERVAL={rule.interval}")
    byday = ",".join(_BY[d] for d in sorted(rule.days))
    if rule.kind == "weekly" and rule.days != {start.weekday()}:
        out.append(f"BYDAY={byday}")
        if rule.wkst:
            out.append(f"WKST={_BY[rule.wkst]}")
    elif rule.kind.startswith("relative"):
        if yearly:
            out.append(f"BYMONTH={rule.month}")
        out.append(f"BYDAY={rule.nth}{byday}" if len(rule.days) == 1 else f"BYDAY={byday};BYSETPOS={rule.nth}")
    elif rule.kind.startswith("absolute"):
        shortest, longest = _lengths(12 if yearly else rule.interval, rule.month or start.month)
        if rule.day <= shortest or shortest == longest:
            day = f"BYMONTHDAY={min(rule.day, longest)}"
        elif rule.day >= longest:
            day = "BYMONTHDAY=-1"
        else:
            day = f"BYMONTHDAY={','.join(map(str, range(28, rule.day + 1)))};BYSETPOS=-1"
        plain = day == f"BYMONTHDAY={start.day}"
        if yearly and not (plain and rule.month == start.month):
            out += [f"BYMONTH={rule.month}", day]
        elif not yearly and not plain:
            out.append(day)
    if rule.count:
        out.append(f"COUNT={rule.count}")
    if rule.until:
        out.append(f"UNTIL={rule.until:%Y%m%d}")
    return ";".join(out)


def rule_to_graph(rule: Rule, start: date) -> dict[str, Any]:
    pattern: dict[str, Any] = {"type": rule.kind, "interval": rule.interval}
    if rule.days:
        pattern["daysOfWeek"] = [_DAYS[d] for d in sorted(rule.days)]
    if rule.kind == "weekly":
        pattern["firstDayOfWeek"] = _DAYS[rule.wkst]
    if rule.nth:
        pattern["index"] = _NTH[rule.nth]
    if rule.month:
        pattern["month"] = rule.month
    if rule.day:
        yearly = rule.kind.endswith("Yearly")
        pattern["dayOfMonth"] = min(rule.day, _lengths(12 if yearly else rule.interval, rule.month or start.month)[1])
    span: dict[str, Any] = {"type": "noEnd", "startDate": start.isoformat()}
    if rule.count:
        span |= {"type": "numbered", "numberOfOccurrences": rule.count}
    elif rule.until:
        span |= {"type": "endDate", "endDate": rule.until.isoformat()}
    return {"pattern": pattern, "range": span}


def rule_from_graph(recurrence: dict[str, Any], start: date) -> Rule:
    p, span = recurrence["pattern"], recurrence.get("range") or {}
    kind, interval = p["type"], int(p.get("interval") or 1)
    days = frozenset(_DAYS.index(d.lower()) for d in p.get("daysOfWeek") or ())
    r = Rule(kind, interval)
    if kind == "weekly":
        first = _DAYS.index((p.get("firstDayOfWeek") or "sunday").lower())
        days = days or frozenset((start.weekday(),))
        r = replace(r, days=days, wkst=first if _week_counts(interval, days, start) else 0)
    elif kind.startswith("relative"):
        r = replace(r, days=days, nth=_INDEX[(p.get("index") or "first").lower()])
    elif kind.startswith("absolute"):
        month = int(p.get("month") or 0) or start.month
        longest = _lengths(12 if kind.endswith("Yearly") else interval, month)[1]
        r = replace(r, day=31 if int(p["dayOfMonth"]) >= longest else int(p["dayOfMonth"]))
    if kind.endswith("Yearly"):
        r = replace(r, month=int(p.get("month") or start.month))
    if span.get("type") == "numbered":
        r = replace(r, count=int(span["numberOfOccurrences"]))
    elif span.get("type") == "endDate":
        r = replace(r, until=date.fromisoformat(span["endDate"][:10]))
    return r


# -- times -------------------------------------------------------------------------------------------------------------


def _zone(name: str | None) -> str | None:
    """The IANA name for what Graph calls a zone; None: a custom one (tzone://Microsoft/Custom) or unknown."""
    name = (name or "").strip()
    if name.lower().endswith("/utc") and name.startswith("tzone:"):
        return "UTC"
    return TO_IANA.get(name) or (name if name in TO_WINDOWS else None)


# A start, an end, and "start" and "end" when they are the second of a time that comes twice
_When = tuple[str, ...]


def _naive(value: str) -> datetime:
    return datetime.fromisoformat(value[:19])


def _in(value: dict[str, Any], tz: str) -> datetime:
    """A dateTimeTimeZone as a clock time in tz."""
    there = _zone(value.get("timeZone")) or "UTC"
    at = _naive(value["dateTime"])
    return at if there == tz else at.replace(tzinfo=ZoneInfo(there)).astimezone(ZoneInfo(tz)).replace(tzinfo=None)


def _span_of(raw: dict[str, Any], zone: str) -> _When:
    out, second = [], []
    for name in ("start", "end"):
        there = _zone(raw[name].get("timeZone")) or "UTC"
        at = _naive(raw[name]["dateTime"]).replace(tzinfo=ZoneInfo(there)).astimezone(ZoneInfo(zone))
        out.append(_text_of(at.replace(tzinfo=None)))
        if at.fold:
            second.append(name)
    return (*out, *second)


def _day(value: dict[str, Any], zone: str) -> str:
    """The date of an all-day time: midnight as it is written, or midnight in the event's own zone."""
    at = _naive(value["dateTime"])
    if at.time() != datetime.min.time():
        at = _in(value, zone) + timedelta(hours=12)
    return at.date().isoformat()


def _exists(at: str, tz: str) -> str:
    """The same moment as the clocks show it: later, when they skip this one."""
    zone = ZoneInfo(tz)
    there = datetime.fromisoformat(at).replace(tzinfo=zone).astimezone(UTC).astimezone(zone)
    return _text_of(there.replace(tzinfo=None))


def _after_gap(at: str, tz: str) -> bool:
    """Whether a time the clocks skip comes to this one."""
    local = datetime.fromisoformat(at)
    return any(_exists(_text_of(local - timedelta(minutes=m)), tz) == at for m in (30, 60, 120))


def _text_of(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M")


def _shift(start: str, end: str, day: str) -> tuple[str, str]:
    """When the pattern has the occurrence of a date: the same clock times, as many days on."""
    move = date.fromisoformat(day) - date.fromisoformat(start[:10])
    return day + start[10:], (date.fromisoformat(end[:10]) + move).isoformat() + end[10:]


def _span(o: dict[str, Any], pattern: tuple[str, str]) -> tuple[str, str]:
    """The times of a date with its changes. A start that moved alone takes the end along."""
    start, end = o.get("start") or pattern[0], o.get("end") or ""
    if not end:
        if start == pattern[0]:
            return pattern
        if len(start) == len(pattern[0]):
            length = datetime.fromisoformat(pattern[1]) - datetime.fromisoformat(pattern[0])
            end = (datetime.fromisoformat(start) + length).isoformat()[: len(start)]
    if len(end) != len(start):
        end = start
    if len(start) == 10 and end <= start:
        end = (date.fromisoformat(start) + timedelta(days=1)).isoformat()
    return start, end if "end" in (o.get("second") or ()) else max(start, end)


# -- texts -------------------------------------------------------------------------------------------------------------


class _Plain(HTMLParser):
    """HTML to the text a person sees. Links keep their address when the text does not show it."""

    BLOCKS = frozenset(re.findall(r"\w+", "p div ul ol table tr h1 h2 h3 h4 h5 h6 blockquote pre hr section article"))
    SILENT = frozenset(("head", "style", "script", "title"))

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.silent = 0
        self.links: list[tuple[str, int]] = []

    def _line(self) -> None:
        if self.out and not self.out[-1].endswith("\n"):
            self.out.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SILENT:
            self.silent += 1
        elif tag == "br":
            self.out.append("\n")
        elif tag == "li":
            self._line()
            self.out.append("- ")
        elif tag in self.BLOCKS:
            self._line()
        elif tag == "a":
            self.links.append((dict(attrs).get("href") or "", len(self.out)))
        elif tag == "td" and self.out and not self.out[-1].endswith(("\n", " ")):
            self.out.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SILENT:
            self.silent = max(0, self.silent - 1)
        elif tag in self.BLOCKS or tag == "li":
            self._line()
        elif tag == "a" and self.links:
            href, at = self.links.pop()
            shown = "".join(self.out[at:])
            if href.startswith("http") and href.rstrip("/") not in shown.replace(" ", ""):
                self.out.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        if self.silent:
            return
        data = re.sub(r"[ \t\r\n\f]+", " ", data)
        if not self.out or self.out[-1].endswith("\n"):
            data = data.lstrip(" ")
        if data:
            self.out.append(data)


def text_of(body: dict[str, Any] | None) -> str:
    content = (body or {}).get("content") or ""
    if (body or {}).get("contentType", "").lower() == "text":
        return _norm(content)
    p = _Plain()
    p.feed(content)
    p.close()
    return _norm("".join(p.out))


def _norm(text: str) -> str:
    """What Outlook keeps of a text: not the spaces at the ends of lines, nor empty lines at the ends. The two ways to
    write é are the same text: else it would be written with every change, over what a person has just made of it."""
    text = (
        unicodedata.normalize("NFC", text)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\xa0", " ")
        .replace("\t", " ")
    )
    text = "\n".join(re.sub(" +", " ", x).strip() for x in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _html(text: str) -> str:
    return html.escape(text.replace("\r\n", "\n"), quote=False).replace("  ", " &nbsp;").replace("\n", "<br>\n")


def _keep_meeting(old: str, notes: str) -> str:
    """New notes in the body of an online meeting. Without the block with the link the meeting stops being online
    (event: update), so everything from its line of underscores on stays as it is; without such a line, everything."""
    body = re.search(r"<body[^>]*>", old)
    top = body.end() if body else 0
    at = old.find("____", top)
    if at < 0:
        return f"{old[:top]}<div>{_html(notes)}</div>\n{old[top:]}"
    at = max(old.rfind(tag, top, at) for tag in ("<div", "<p", "<span")) if "<" in old[top:at] else at
    return f"{old[:top]}<div>{_html(re.split('_{4,}', notes)[0].rstrip())}</div>\n{old[max(at, top) :]}"


def _short(text: str) -> str:
    """A subject or a place as Exchange keeps it: one line, a subject of at most 255 characters."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()[:255].strip()


# -- one event as Graph has it -----------------------------------------------------------------------------------------

_TEXTS = ("title", "location", "notes")
_PLAIN = {"title": _short, "location": _short, "notes": _norm}
_GRAPH = {"title": "subject", "location": "location", "notes": "body"}


@dataclass(slots=True)
class _Seen:
    """A date that has an exception, or is cancelled."""

    raw: dict[str, Any]  # empty when cancelled
    own: dict[str, Any]  # what differs from the series; {"cancelled": True}
    when: _When = ()


@dataclass(slots=True)
class _View:
    series: Series  # as it is to be reported
    rule: Rule | None
    seen: dict[str, _Seen]  # what is really there
    state: dict[str, Any] = field(default_factory=dict)  # our extended property
    real: tuple[Any, ...] = ()  # the times and the rule that are really there (_when_key)
    unfinished: bool = False  # the marker is there and counts
    zone: str = ""  # of the series, also when it is all day
    kept: dict[str, dict[str, Any]] = field(default_factory=dict)  # dates reported as they were, not as they are
    back: list[str] = field(default_factory=list)  # cancelled there, put back here, and Outlook did not take that

    def unseen(self) -> tuple[str, ...]:
        """Dates that are reported as they were meant, without anything there that says so."""
        return tuple(d for d in self.series.overrides if d not in self.seen)


def _first(s: Series, rule: Rule | None) -> tuple[str, str]:
    """The first occurrence: a start outside the pattern gives no occurrence of its own in Outlook."""
    if rule is None:
        return s.start, s.end
    first = next(rule.dates(date.fromisoformat(s.start[:10])), None)
    return _shift(s.start, s.end, first.isoformat()) if first else (s.start, s.end)


def _when_key(s: Series, rule: Rule | None) -> tuple[Any, ...]:
    return (
        *_first(s, rule),
        s.all_day,
        "" if s.all_day else (windows_zone(s.tz) or s.tz),
        rule,
        () if rule else tuple(s.second),
    )


def _prop(raw: dict[str, Any], name: str) -> str | None:
    for p in raw.get("singleValueExtendedProperties") or ():
        if p.get("id", "").lower() == name.lower():
            return p.get("value")
    return None


def _meeting(raw: dict[str, Any]) -> bool:
    return bool(raw.get("attendees"))


def _read_only(raw: dict[str, Any]) -> str:
    if raw.get("isOrganizer") is False:
        return "Someone else invited you to this: only they can change it. Answer or decline it in Outlook"
    return ""


def _content(e: dict[str, Any]) -> str:
    """What an exception says. Its own version is no use: it may change with every write to the series."""
    names = ("id", "subject", "start", "end", "isAllDay", "originalStartTimeZone")
    place = (e.get("location") or {}).get("displayName")
    return json.dumps([*(e.get(n) for n in names), place, text_of(e.get("body"))], sort_keys=True)


def _edited(was: Series | None, now: Series | None) -> bool:
    """Whether somebody changed it. That dates are missing says nothing of an event that is deleted."""
    if was is None or now is None:
        return False
    dates = {d: x for d, x in now.overrides.items() if not x.get("cancelled")}
    return replace(was, overrides={}) != replace(now, overrides={}) or any(
        was.overrides.get(d) != x for d, x in dates.items()
    )


def _etag(raw: dict[str, Any]) -> str:
    """Of the master, the exceptions and the cancelled dates together. It begins with that of the master alone, which is
    all that a list shows."""
    parts = [raw.get("changeKey") or raw.get("@odata.etag") or ""]
    parts += sorted(_content(e) for e in raw.get("exceptionOccurrences") or ())
    parts += sorted(raw.get("cancelledOccurrences") or ())
    return f"{_version(raw)}-{hashlib.sha256(chr(10).join(parts).encode()).hexdigest()[:32]}"


def _stamp(raw: dict[str, Any], dates: bool = True) -> float:
    out = 0.0
    for e in (raw, *((raw.get("exceptionOccurrences") or ()) if dates else ())):
        if when := e.get("lastModifiedDateTime"):
            out = max(out, datetime.fromisoformat(when[:19]).replace(tzinfo=UTC).timestamp())
    return out


def _said(s: Series, when: tuple[Any, ...]) -> str:
    """Of a series, without its dates. `when`: see _when_key"""
    return _mark(json.dumps([[_PLAIN[f](getattr(s, f)) for f in _TEXTS], repr(when)]))


def _own_mark(x: _Seen | None) -> str:
    return _mark(json.dumps(_plain(x.own) if x else {}, sort_keys=True))


def _later(raw: dict[str, Any], view: _View, before: Any, doubt: bool) -> dict[str, bool]:
    """See `Remote.later`; only dates that had nothing. When the series was changed is known from that reading if it
    says the same since. Else Outlook says it, but may count a change of one date as one of the series: then that
    date has the time of the series. So has one saved in the second that a write of ours arrived (`doubt`)."""
    if not isinstance(before, dict) or "dates" not in before:
        return {}
    (at, said), now = before["said"], _stamp(raw, False)
    known = said == _said(view.series, view.real)
    at = at if known else now + SOON if doubt else now - 0.5
    return {d: True for d, x in view.seen.items() if x.raw and d not in before["dates"] and _stamp(x.raw) > at}


def _uid(raw: dict[str, Any]) -> str:
    """The iCalendar UID. Exchange wraps those of other calendars in its own (MS-OXOCAL, PidLidGlobalObjectId)."""
    uid = raw.get("iCalUId") or ""
    try:
        data = bytes.fromhex(uid)
    except ValueError:
        return uid
    at = data.find(b"vCal-Uid\x01\x00\x00\x00")
    return data[at + 12 :].rstrip(b"\x00").decode("utf-8", "replace") if at >= 0 else uid


class OutlookCalendar:
    """`calendar_id`: from `calendars`, or empty for the account's own calendar. `tz`: the household's zone, used for
    all-day events and for events in a zone Outlook does not name.

    Meetings: one that someone else organises is never written: `update` gives it back as it is and `delete` leaves it
    (`raw["read_only"]` says why, in words). One the person organises is written, and Outlook then mails the guests;
    nothing in Graph switches that off. Fields that did not change are never sent."""

    one_mailbox = True

    def __init__(
        self,
        tokens: Tokens,
        calendar_id: str = "",
        *,
        tz: str = "UTC",
        base_url: str = GRAPH,
        client: httpx.Client | None = None,
        now: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._tokens, self._id, self._tz = tokens, calendar_id, tz
        self._base = base_url.rstrip("/")
        self._calendar = f"/me/calendars/{quote(calendar_id, safe='')}" if calendar_id else "/me/calendar"
        self._client = client or httpx.Client(timeout=30)
        self._sleep = sleep
        self._copies: set[str] = set()  # events a person copied in Outlook, our key and all
        self._first: dict[str, str] = {}  # see _find_copies
        self._filters = True  # Outlook looks for events by their UID
        self._made: dict[str, tuple[int, int]] = {}  # key → which transactionId is next, how often it was in the way
        self.made: Callable[[str, str], None] | None = None  # see Service
        self.used: Callable[[str], None] | None = None
        self.deletes: Callable[[], None] | None = None
        self.acted = False
        self.arrived: dict[str, Any] = {}
        self._written: tuple[str, dict[str, Any]] = "", {}  # the last event that we changed, and `arrived` of that
        self._unwritten: dict[str, set[str]] = {}  # event → its dates that we were to write, and certainly have not
        self.extra: Any = None
        self.creates: Callable[[str, str], None] | None = None
        self.doubted: dict[str, Remote] = {}
        self.still: Callable[[str], None] | None = None
        self.seen: Callable[[Remote], None] | None = None
        self.found: Callable[[str, dict[str, Any], str, float], None] | None = None
        self.asleep: Callable[[str, str], dict[str, dict[str, Any]]] | None = None
        self.recall: Callable[[str, Series, tuple[str, ...]], Series] | None = None
        self._given: set[str] = set()  # ids of the events we made
        self._versions: dict[str, str] = {}  # event → the version that the last answer with it had, whatever was asked
        self.server_clock = ServerClock(now)
        self._refused: dict[str, str] = {}  # what it did not accept, and its words: not asked for again
        self._clocks: dict[str, tuple[str, tuple[str, str] | None, tuple[str, str] | None]] = {}  # what _clock found

    # -- HTTP

    def _call(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        etag: str = "",
        prefer: str = "",
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else self._base + path
        if urlsplit(url)[:2] != urlsplit(self._base)[:2]:
            raise ServiceDown("Outlook pointed us to another server")  # it would get the token
        if params:
            url += ("&" if "?" in url else "?") + "&".join(f"{k}={quote(v, safe='')}" for k, v in params.items())
        headers = {"Prefer": ", ".join(filter(None, ('IdType="ImmutableId"', 'outlook.timezone="UTC"', prefer)))}
        if etag:
            seen = self._versions.get(unquote(urlsplit(url).path.rpartition("/")[2]), etag)
            if seen != etag:  # a server that does not look at If-Match would write over what somebody did
                raise _Conflict("Outlook has shown another version since")
            headers["If-Match"] = etag
        refused, waits = None, 0
        while True:
            token = self._tokens.access(refused)
            headers["Authorization"] = f"Bearer {token}"
            before, self.acted = self.acted, self.acted or may_have_acted(method)
            try:
                r = self._client.request(method, url, json=body, headers=headers)
            except httpx.TransportError as e:
                raise ServiceDown(f"No contact with Outlook: {type(e).__name__}", undone=undone(method)) from e
            self.acted = before or may_have_acted(method, r.status_code)
            if r.status_code == 401 and refused is None:
                refused = token
                continue
            wait = _retry_after(r)
            if method == "GET" and r.status_code in (429, 503) and waits < 2 and (wait or 0) <= 10:
                waits += 1
                self._sleep(wait or 1)
                continue
            break
        self.server_clock.heard(r.headers.get("Date"))
        answer = self._answer(r, method)
        rows = answer.get("value")
        for row in rows if isinstance(rows, list) else [answer]:
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row.get("@odata.etag"):
                self._versions[row["id"]] = row["@odata.etag"]
        return answer

    def _answer(self, r: httpx.Response, method: str) -> dict[str, Any]:
        try:
            a = r.json() if r.content else {}
        except ValueError:
            a = {}
        if r.is_success:
            return a if isinstance(a, dict) else {}
        error = a.get("error") if isinstance(a, dict) else None
        error = error if isinstance(error, dict) else {}
        code, message = str(error.get("code") or r.status_code), str(error.get("message") or "")
        if r.status_code == 401:
            raise Denied("Log in to Outlook again")
        if r.status_code == 410 or "syncstate" in code.lower():
            raise _Expired
        if r.status_code == 404:
            if code == "MailboxNotEnabledForRESTAPI":
                raise Denied("This Microsoft account has no Outlook calendar")
            raise _Gone(message)
        if r.status_code == 403:
            raise Denied(f"Outlook does not let us use this calendar: {message or code}")
        if r.status_code in (409, 412) or code == "ErrorIrresolvableConflict":
            raise _Conflict(message or code)
        if r.status_code in (408, 423, 429) or r.status_code >= 500:
            raise ServiceDown(f"Outlook is busy ({r.status_code})", _retry_after(r), undone(method, r.status_code))
        raise Refused(f"Outlook did not accept a change: {message or code}", code)

    def _pages(self, path: str, params: dict[str, str], prefer: str = "") -> Iterator[dict[str, Any]]:
        a = self._call("GET", path, params, prefer=prefer)
        for _ in range(10000):
            yield from a.get("value") or ()
            if not (url := a.get("@odata.nextLink")):
                return
            a = self._call("GET", url, prefer=prefer)

    # -- reading

    def _read(self, event: str) -> dict[str, Any] | None:
        """The master with its exceptions and cancelled dates, and our properties."""
        path = f"/me/events/{quote(event, safe='')}"
        try:
            try:
                return self._call("GET", path, {"$select": _FULL, "$expand": f"exceptionOccurrences,{_PROPS}"})
            except Refused:  # both at once is not promised anywhere
                for _ in range(3):
                    raw = self._call("GET", path, {"$select": _FULL, "$expand": "exceptionOccurrences"})
                    own = self._call("GET", path, {"$select": "id,changeKey", "$expand": _PROPS})
                    if raw.get("changeKey") == own.get("changeKey"):
                        raw["singleValueExtendedProperties"] = own.get("singleValueExtendedProperties") or []
                        return raw
                raise ServiceDown("The event keeps changing") from None
        except _Gone:
            return None

    def _here(self, raw: dict[str, Any]) -> bool:
        """Still in this calendar. An event keeps its id when it is deleted, that is moved to Deleted Items, or moved
        to another calendar, so being able to read it proves nothing."""
        here = self._by_uid(raw)
        return raw["id"] in self._ids() if here is None else here

    def _by_uid(self, raw: dict[str, Any]) -> bool | None:
        """None: Outlook does not look for events by their UID."""
        if not self._filters:
            return None
        uid = str(raw.get("iCalUId") or "").replace("'", "''")
        try:
            rows = self._pages(f"{self._calendar}/events", {"$filter": f"iCalUId eq '{uid}'", "$select": "id"})
            return any(r["id"] == raw["id"] for r in rows)
        except Refused:
            self._filters = False
            return None
        except _Gone:
            raise NotThere("The calendar is no longer in Outlook. Choose another") from None

    def _ids(self) -> set[str]:
        """Every event of the calendar. Listed twice, as the pages count from the front: a delete on the way hides the
        event at the seam."""
        try:
            return {i for _ in range(2) for i in self._list({"$select": "id", "$top": "1000"})}
        except _Gone:
            raise NotThere("The calendar is no longer in Outlook. Choose another") from None

    def _view(self, raw: dict[str, Any]) -> _View:
        try:
            state = json.loads(_prop(raw, STATE_PROP) or "{}")
        except ValueError:
            state = {}
        state = state if isinstance(state, dict) else {}
        if state.get("of", "" if raw["id"] in self._copies else _mark(raw["id"])) != _mark(raw["id"]):
            for n in ("todo", "kept", "back"):  # of the event that it is a copy of; the copy is as Outlook shows it
                state.pop(n, None)
        ours = state.get("ours") or {}
        recurrence = raw.get("recurrence")
        span = (recurrence or {}).get("range") or {}
        named = raw.get("originalStartTimeZone") or raw["start"].get("timeZone")
        zone = _zone(span.get("recurrenceTimeZone")) or _zone(named) or self._tz
        for own in (ours.get("tz"), self._tz):  # Outlook's "W. Europe" is Oslo as well as Berlin
            if own and windows_zone(own) == windows_zone(zone) != "":
                zone = own
                break
        elsewhere = ours.get("tz") and not windows_zone(ours["tz"])
        if zone == "UTC" and not recurrence and (elsewhere or (ours.get("second") and _zone(ours.get("tz")))):
            zone = ours["tz"]  # it was written in UTC to say which of two times it is, or for want of its zone
        s = Series(all_day=bool(raw.get("isAllDay")), tz="" if raw.get("isAllDay") else zone)
        s.start, s.end, *second = self._times(raw, zone)
        s.second = [] if recurrence else second
        if recurrence and not s.all_day and (_after_gap(s.start, zone) or _after_gap(s.end, zone)):
            s.start, s.end = self._clock(raw, s, zone, ours)
        s.title, s.location, s.notes = self._texts(raw)
        first = date.fromisoformat(s.start[:10])
        rule = rule_from_graph(recurrence, first) if recurrence else None
        if rule:
            # For the hub the first date always counts; in Outlook only when the rule has it
            s.start, s.end = _first(s, rule)
            s.rrule = rule_to_rrule(rule, date.fromisoformat(s.start[:10]))
        seen = self._seen(raw, s, rule, zone) if rule else {}

        view = _View(s, rule, seen, state, zone=zone)
        for f in _TEXTS:  # ours, as long as Outlook's means the same
            if isinstance(ours.get(f), str) and _PLAIN[f](ours[f]) == getattr(s, f):
                setattr(s, f, ours[f])
        if rule and ours.get("rrule") and bool(ours.get("all_day")) == s.all_day:
            mine = replace(s, start=ours["start"], end=ours["end"], rrule=ours["rrule"])
            if self._rule(mine) == rule and _first(mine, rule) == _first(s, rule):
                s.start, s.end, s.rrule = mine.start, mine.end, mine.rrule
        s.overrides = {d: dict(x.own) for d, x in seen.items() if x.own}
        view.real = _when_key(s, rule)
        for d, own in (state.get("back") or {}).items():
            if d in seen and not seen[d].raw and not state.get("todo"):  # still: nobody has cancelled it since
                view.back.append(d)
                s.overrides.pop(d)
                s.overrides |= {d: dict(own)} if own else {}
        if rule and state.get("kept") and ours.get("rrule") and not state.get("todo"):
            mine = replace(s, start=ours["start"], end=ours["end"], rrule=ours["rrule"])
            if _when_key(mine, self._rule(mine)) == view.real:  # else a person changed the series since
                for d, b in state["kept"].items():
                    pattern = _shift(s.start, s.end, d)
                    if d not in seen or _as_before(seen[d], b, pattern):
                        view.kept[d] = b
                        s.overrides[d] = dict(b["own"])
                    else:
                        s.overrides[d] = self._with_edit(seen[d], b["own"], b, s, d, zone, None, True)
                s.overrides = {d: o for d, o in s.overrides.items() if o}
        self._unfinished(view, raw)
        return view

    def _times(self, raw: dict[str, Any], zone: str, s: Series | None = None) -> _When:
        """`s`: the series it is a date of. A date of an all-day series that has a time has it in the home's zone."""
        if raw.get("isAllDay"):
            own = _zone(raw.get("originalStartTimeZone")) if s else ""
            if own and all(_in(raw[k], own).time() == datetime.min.time() for k in ("start", "end")):
                zone = own  # a date that was saved after the home had moved has the midnights of another zone
            return _day(raw["start"], zone), _day(raw["end"], zone)
        zone = self._tz if s and s.all_day else zone
        return _span_of(raw, zone)

    def _clock(self, raw: dict[str, Any], s: Series, zone: str, ours: dict[str, Any]) -> tuple[str, str]:
        """The times of a series whose first date starts or ends in the hour that the clocks skip, or right after it:
        read in UTC the two are the same. Its other dates tell (event: List instances). One that has been changed is
        asked last, after what we wrote, and only believed when it comes to what the first date shows."""
        version, found, changed = self._clocks.get(raw["id"], ("", None, None))
        if not version or version != raw.get("changeKey"):
            found, changed, first = None, None, date.fromisoformat(s.start[:10])
            days = (d for d in rule_from_graph(raw["recurrence"], first).dates(first) if d > first)
            for d in islice(days, 5):
                for e in self._day_of(raw["id"], d):
                    when = self._times(e, zone)[:2]
                    if when[0][:10] != d.isoformat() or any(_after_gap(t, zone) for t in when):
                        continue
                    there = _shift(*when, s.start[:10])
                    if e.get("type") == "occurrence":
                        found = there
                    elif not changed and self._comes_to(there, (s.start, s.end), zone):
                        changed = there
                if found:
                    break
            if found and not self._comes_to(found, (s.start, s.end), zone):
                found = None  # someone has moved the series since we read it: those are the dates of another version
            self._clocks[raw["id"]] = raw.get("changeKey") or "", found, changed
        if found:
            return found
        # No other date that is as the series: ours, if it comes to the same
        mine = tuple(str(ours.get(k) or "") for k in ("start", "end"))
        if all(len(t) == 16 and _exists(t, zone) == x for t, x in zip(mine, (s.start, s.end), strict=True)):
            return mine[0], mine[1]
        return changed or (s.start, s.end)

    def _comes_to(self, said: tuple[str, str], shown: tuple[str, str], zone: str) -> bool:
        """Whether that is what the clocks make of it, with the end by itself or as long as on the other dates."""
        by_itself = _exists(said[0], zone), _exists(said[1], zone)
        return shown in (by_itself, self._on_the_clock(*said, zone)[:2])

    def _day_of(self, series: str, day: date) -> Iterator[dict[str, Any]]:
        """The dates of a series around a day."""
        params = {
            "startDateTime": f"{day - timedelta(days=1)}T00:00:00Z",
            "endDateTime": f"{day + timedelta(days=3)}T00:00:00Z",
        }
        return self._pages(f"/me/events/{quote(series, safe='')}/instances", params)

    @staticmethod
    def _texts(raw: dict[str, Any]) -> tuple[str, str, str]:
        place = (raw.get("location") or {}).get("displayName") or ""
        return _short(raw.get("subject") or ""), _short(place), text_of(raw.get("body"))

    def _seen(self, raw: dict[str, Any], s: Series, rule: Rule, zone: str) -> dict[str, _Seen]:
        exceptions = raw.get("exceptionOccurrences") or []
        named = [(e, _oid(e.get("occurrenceId")), e.get("originalStart")) for e in exceptions]
        named += [({}, _oid(o), None) for o in raw.get("cancelledOccurrences") or ()]
        if not named:
            return {}
        last = max(date.fromisoformat(d or o[:10]) for _, d, o in named if d or o) + timedelta(days=3)
        pattern = set()
        for d in rule.dates(date.fromisoformat(s.start[:10])):
            if d > last:
                break
            pattern.add(d.isoformat())
        by_utc = {}
        if not s.all_day:  # the date of an id is in the zone of the rule; should it be UTC's, it still finds its own
            for d in pattern:
                at = datetime.fromisoformat(d + s.start[10:]).replace(tzinfo=ZoneInfo(zone))
                by_utc[at.astimezone(UTC).date().isoformat()] = d
        out: dict[str, _Seen] = {}
        for e, day, original in named:
            if original:
                at = {"dateTime": original, "timeZone": "UTC"}
                d = _day(at, zone) if s.all_day else _text_of(_in(at, zone))[:10]
                day = d if d in pattern or not day else day
            if not day:
                continue
            day = day if day in pattern else by_utc.get(day, day)
            if not e:
                out[day] = _Seen({}, {"cancelled": True})
                continue
            out[day] = self._exception(e, s, day, zone)
        return out

    def _exception(self, e: dict[str, Any], s: Series, day: str, zone: str) -> _Seen:
        own: dict[str, Any] = {}
        for f, v in zip(_TEXTS, self._texts(e), strict=True):
            if not _alike(f, v, _PLAIN[f](getattr(s, f))):
                own[f] = v
        when = self._when_of(e, s, day, zone)
        if when != _shift(s.start, s.end, day):
            own["start"], own["end"], *second = when
            if second:
                own["second"] = second
        return _Seen(e, own, when)

    def _when_of(self, e: dict[str, Any], s: Series, day: str, zone: str) -> _When:
        """The times of one date. When the clocks change the same event may end at another time of day, or start at
        one that does not exist: that is still the pattern."""
        when, pattern = self._times(e, zone, s), _shift(s.start, s.end, day)
        if when == pattern or e.get("isAllDay") or s.all_day:
            return when
        if e.get("type") == "exception":  # its times are its own, and as Outlook shows them
            return pattern if when == self._on_the_clock(*pattern, zone) else when
        at = datetime.fromisoformat(pattern[0]).replace(tzinfo=ZoneInfo(zone)).astimezone(UTC).replace(tzinfo=None)
        length = datetime.fromisoformat(s.end) - datetime.fromisoformat(s.start)
        start, end = _in(e["start"], "UTC"), _in(e["end"], "UTC")
        return pattern if start == at and (end - start == length or when[1:] == pattern[1:]) else when

    @staticmethod
    def _on_the_clock(start: str, end: str, tz: str, second: Collection[str] = ()) -> _When:
        start, end, names = on_the_clock(start, end, tz, second)
        return (start, end, *names)

    def _unfinished(self, view: _View, raw: dict[str, Any]) -> None:
        """Reports what was meant where a change was cut off."""
        todo = view.state.get("todo")
        if not todo:
            return
        s = view.series
        meant = Series(**todo["series"])
        for was in todo["old"].values():
            # Of a text that we did not change: should a date still show it, then somebody else gave the series another
            same = {f for f, x in (was.get("copy") or {}).items() if x == (todo.get("texts") or {}).get(f)}
            was["copy"] = {f: x for f, x in (was.get("copy") or {}).items() if f not in same}
        rule = self._rule(meant)
        via, written = todo.get("via"), self._written[1] if self._written[0] == raw["id"] else {}
        if view.real != _when_key(meant, rule):
            written = {}
            alone = via and via != "over"  # it may still be the single event that we made it for a moment
            if not alone and not (view.rule and _dropped(todo)):
                # A person has made it a single event, or moved it when we had not touched when it is. A date that was
                # cancelled then and is to come back was not cancelled by that
                for d, was in todo["old"].items() if view.rule else ():
                    own = meant.overrides.get(d) or {}
                    still = d in view.seen and not view.seen[d].raw
                    if still and was["own"].get("cancelled") and not own.get("cancelled"):
                        s.overrides.pop(d, None)
                        s.overrides |= {d: dict(own)} if own else {}
                        view.unfinished = True
                return
            if view.rule:
                # A person moved the series afterwards: its dates had lost what they had by us, not by that
                own = {d: o for d, o in meant.overrides.items() if _has(view.rule, s.start, d)}
                if meant.all_day != s.all_day:
                    own = {
                        d: {f: v for f, v in o.items() if f not in ("start", "end", "second")} for d, o in own.items()
                    }
                meant = replace(s, overrides={d: o for d, o in own.items() if o})
                rule = view.rule
            elif view.real == _when_key(meant, None):
                s.start, s.end, s.rrule = meant.start, meant.end, meant.rrule
            else:  # moved while it was a single event for a moment: that is no word about its other dates
                s.rrule = _moved_rule(meant, s)
        view.unfinished = True
        old, out = todo["old"], {d: dict(o) for d, o in meant.overrides.items()}
        # The dates are written in this order: where one is missing, those after it have not been written, and where one
        # is as it is to be, those before it have
        order = sorted(out, key=lambda d: (not out[d].get("cancelled"), d))
        done = [n for n, d in enumerate(order) if d in view.seen and _plain(view.seen[d].own) == _plain(out[d])]
        there: dict[str, bool | None] = {
            d: True if done and n < done[-1] else None if all(e in view.seen for e in order[:n]) else False
            for n, d in enumerate(order)
        } | dict.fromkeys(written, True)
        there |= dict.fromkeys(self._unwritten.get(raw["id"], ()), False)
        out = {d: o for d, o in out.items() if d not in written or d in view.seen}
        for d, x in view.seen.items():
            # A single event has no dates, so none is as it was
            before = None if via or d in written else old.get(d)
            pattern = _shift(s.start, s.end, d)
            if before and _as_before(x, before, pattern if todo.get("moved", True) else None):
                continue
            to_be = out.get(d) or {}
            if to_be.get("cancelled"):  # an edit wins: with what the date had
                to_be = (old.get(d) or {}).get("own") or {}
            if own := self._with_edit(x, to_be, before, s, d, view.zone, there.get(d, False), _dropped(todo)):
                out[d] = own
            else:
                out.pop(d, None)
        s.overrides = out

    def _with_edit(
        self,
        x: _Seen,
        to_be: dict[str, Any],
        before: dict[str, Any] | None,
        s: Series,
        day: str,
        zone: str,
        written: bool | None,
        dropped: bool,
    ) -> dict[str, Any]:
        """What a date has after a person changed it while we were at it. Outlook drops what single dates have when we
        rewrite the times or the rule of their series (`dropped`), so a part that is only as in the series was not taken
        away by that person: it is still `to_be`. Unless it was `written` before that (None: perhaps), or the date shows
        that it had what is its own. When we wrote no times and no rule, that person took away what is missing. A text
        that is still a copy of what the series had is nobody's edit either."""
        if not x.raw or to_be.get("cancelled"):
            return dict(x.own)
        pattern = _shift(s.start, s.end, day)
        times = [tuple(before[n]) for n in ("when", "then") if before.get(n)] if before else []
        to_be_at = self._on_the_clock(*_span(to_be, pattern), zone, to_be.get("second") or ())
        own, reset, lacked, had, ours = dict(to_be), [], [], False, False
        for part in (("title",), ("location",), ("notes",), ("start", "end", "second")):
            now = {f: x.own[f] for f in part if f in x.own}
            meant = {f: to_be[f] for f in part if f in to_be}
            if part[0] == "start":
                its = whose.whose(x.when, to_be_at, wrote=times)
            else:
                f = part[0]
                was = now if before is not None and _same_text(x, before, f) else None
                its = whose.whose(now, was, wrote=(_plain(meant),))
                if meant and not now and _plain(meant)[f] == _PLAIN[f](getattr(s, f)):
                    continue  # the series has the same by now
            # That it is when its series was tells nothing of what it had besides: a person can say that too
            tells = part[0] != "start" or not dropped or not before or any(f in before["own"] for f in part)
            ours = ours or (its == whose.OURS and tells)
            if not now and meant and not dropped and before and any(f in before["own"] for f in part):
                own = {f: v for f, v in own.items() if f not in part}
            elif not now and meant:
                (reset if before is None or any(f in before["own"] for f in part) else lacked).append(part)
            elif now and its != whose.PERSON:  # nothing at all, no place or no notes, is what a person may give it too
                had = had or (tells and any(now.values()))
            elif now:
                own = {f: v for f, v in own.items() if f not in part} | now
        if written or ours:  # else it had no such thing before our change either: nobody took that away
            reset += lacked
        if reset and (written or (had and (written is None or before)) or (before and not x.own)):
            own = {f: v for f, v in own.items() if not any(f in part for part in reset)}
        return own

    def _remote(self, raw: dict[str, Any]) -> Remote:
        view = self._view(raw)
        copy = raw["id"] in self._copies
        return Remote(
            remote_id=raw["id"],
            etag=_etag(raw),
            key=None if copy else (_prop(raw, KEY_PROP) or None),
            uid=_uid(raw),
            updated=self.server_clock.ours(_stamp(raw)),
            stamp=_stamp(raw),
            times={"": self.server_clock.ours(_stamp(raw, False))}
            | {
                d: self.server_clock.ours(_stamp(x.raw))
                for d, x in view.seen.items()
                if x.raw.get("lastModifiedDateTime")
            },
            series=view.series,
            raw={
                "ical": raw.get("iCalUId") or "",  # as Outlook has it; `uid` is what is in it
                "read_only": _read_only(raw),
                "meeting": _meeting(raw),
                # A date can get the time of its series as we write that: no later than it is one that we have seen
                "dates": {
                    d: [max(_stamp(x.raw), _stamp(raw, False)), _own_mark(x)] for d, x in view.seen.items() if x.raw
                },
                "etag": _mark(_etag(raw)),
                "said": [_stamp(raw, False), _said(view.series, view.real)],
                "extras": {n: raw[n] for n in _EXTRAS if raw.get(n) is not None},
                # What was given up, or cannot be finished, is reported all the same: then the family has to be told
                "partly": bool(view.kept or view.back or view.unfinished),
            },
            born="" if copy else _prop(raw, BORN_PROP) or "",
            mark="" if copy else _prop(raw, BORN_PROP) or "",
            unseen=view.unseen(),
            over=lambda sent, day, before: self._arrived_since(view, sent, day, before),
            later=lambda before, doubt: _later(raw, view, before, doubt),
            copies=whose.TEXTS,  # when it is, a date loses when its series is moved: that it got after that
        )

    def _arrived_since(self, view: _View, sent: Series, day: str, before: Any) -> bool:
        """See `Remote.over`. Our mark is on the series. A change of dates alone leaves none, and a date that is as it
        was before, though somebody has saved it since, may have been saved with no change in it: nothing is taken back
        by that."""
        if day or not isinstance(before, dict) or "etag" not in before:
            return False
        return view.state.get("wrote") == self._mark_of_change(sent, before["etag"])

    def _mark_of_change(self, series: Series, version: str) -> str:
        """Of one change of ours: what was to be written, over which version."""
        return _mark(f"{version} {_what(canonical.canon(series, self._tz) or series)}")

    def get(self, remote_id: str) -> Remote | None:
        raw = self._read(remote_id)
        return self._remote(raw) if raw and self._here(raw) else None

    # -- what is new

    def changes(self, token: str | None) -> Changes:
        """What to read again comes from two places: a list of every event with its version, which also shows what is
        gone, and Graph's change list, which also names series when only one of their dates changed. Neither is trusted
        for ever: once a day everything is read."""
        t = _unpack(token)
        now = self.server_clock.now()
        full = t is None or t.get("calendar") != self._id or not 0 <= now - t["full_at"] < FULL_EVERY
        t = t if t and t.get("calendar") == self._id else {"seen": {}, "half": [], "delta": ""}
        link = t["delta"]
        if link and link != "-" and now - t.get("window", 0) > 20 * 86400:
            link = ""  # its days are running out
        delta, touched, unknown = self._delta(link, full, now)
        window = now if touched is None else t.get("window", now)

        fields = _FIELDS if full else "id,type,changeKey,createdDateTime"
        try:
            rows = self._list({"$select": fields, "$expand": _PROPS, "$top": "100" if full else "500"})
        except _Gone:
            raise NotThere("The calendar is no longer in Outlook. Choose another") from None
        self._copies, self._first = _find_copies(rows, set(t.get("copies") or ()), t.get("first"), t["seen"])
        seen = {i: _version(r) for i, r in rows.items()}

        gone, miss, ids = [], set(), None
        for i in t["seen"].keys() - seen.keys():
            here = self._by_uid(raw) if (raw := self._read(i)) else False
            if here is None:
                ids = self._ids() if ids is None else ids
                here = i in ids
            if here:  # list and event disagree: no reason to believe it deleted
                seen[i] = t["seen"][i]
                miss.add(i)
            else:
                gone.append(i)

        masters = {i for i, r in rows.items() if r.get("type") == "seriesMaster"}
        if full:
            again = set(rows) | miss
        else:
            again = {i for i, r in rows.items() if t["seen"].get(i) != seen[i]} | set(t["half"])
            again |= (touched or set()) & set(rows)
            if touched is None or unknown - set(t["seen"]) - set(gone):
                again |= masters  # somewhere a date was deleted, or we do not know
        items, half = [], []
        for i in sorted(again):
            row = rows.get(i)
            raw = row if full and row and i not in masters else self._read(i)
            # One that is not as the list has it, or not in the list, can have been deleted: it is read all the same
            if raw is None or (_version(raw) != seen.get(i) and not self._here(raw)):
                if not full:
                    gone.append(i)
                seen.pop(i, None)
                continue
            if ours := bool((_view := self._view(raw)).state.get("todo")):
                raw = self._finish(raw, _view)
                if self._view(raw).state.get("todo"):
                    half.append(i)
            items.append(self._remote(raw))
            if ours:  # the last change may be ours, now or before we were cut off
                items[-1].stamp = 0.0
            if self.seen:
                self.seen(items[-1])
        if not full:
            items += [Remote(i, deleted=True, updated=now) for i in dict.fromkeys(gone)]
        new = {
            "calendar": self._id,
            "seen": seen,
            "half": half,
            "copies": sorted(self._copies),
            "first": self._first,
            "delta": delta,
            "window": window,
            "full_at": now if full else t["full_at"],
        }
        return Changes(items, _pack(new), full)

    def _list(self, params: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Every single event and series master of the calendar (event: List)."""
        rows = {}
        for r in self._pages(f"{self._calendar}/events", params):
            self._listed(r)
            rows[r["id"]] = r
        return rows

    def _listed(self, row: dict[str, Any]) -> None:
        was = self.doubted.get(row.get("id") or "")
        if was and self.still and row.get("changeKey") and was.etag.startswith(f"{_version(row)}-"):
            self.still(was.remote_id)

    def _delta(self, link: str, full: bool, now: float) -> tuple[str, set[str] | None, set[str]]:
        """→ the next link, the events and series it names (None: cannot say), and removed ids of unknown kind.
        A link of "-": this calendar has no change list; asked again with every full reading."""
        if link == "-" and not full:
            return link, set(), set()
        for url in dict.fromkeys((link.strip("-"), "")):
            touched: set[str] = set()
            removed: set[str] = set()
            params = {}
            if not url:
                at = datetime.fromtimestamp(now, UTC)
                params = {
                    "startDateTime": f"{at - timedelta(days=WINDOW_BACK):%Y-%m-%dT00:00:00Z}",
                    "endDateTime": f"{at + timedelta(days=WINDOW_AHEAD):%Y-%m-%dT00:00:00Z}",
                }
            try:
                path = url or f"{self._calendar}/calendarView/delta"
                a = self._call("GET", path, params, prefer="odata.maxpagesize=200")
                while True:
                    for e in a.get("value") or ():
                        self._listed(e)
                        if "@removed" in e:
                            removed.add(e["id"])
                        touched |= {x for x in (e.get("id"), e.get("seriesMasterId")) if x}
                    if not a.get("@odata.nextLink"):
                        break
                    a = self._call("GET", a["@odata.nextLink"], prefer="odata.maxpagesize=200")
                return a.get("@odata.deltaLink") or "", touched if url else None, removed
            except (_Expired, _Gone, Refused):
                continue  # start again; if that fails too, this calendar has no change list, and the other one does
        return "-", None, set()

    def _finish(self, raw: dict[str, Any], view: _View) -> dict[str, Any]:
        """Does the rest of a change that was cut off."""
        meant = self.recall(raw["id"], view.series, unseen) if self.recall and (unseen := view.unseen()) else None
        try:
            try:
                return self._write(raw, meant or view.series, view.state.get("wrote") or "")
            except Refused:
                return self._give_up(raw["id"]) or raw
        except (Changed, ServiceDown):
            return self._read(raw["id"]) or raw

    def _give_up(self, event: str) -> dict[str, Any] | None:
        """What is left of a change that Outlook refuses is not tried again, and no longer reported as if it were
        there. The dates that Outlook dropped with it are reported as they were: nobody took them away. One that is
        still cancelled there, and was to come back, is reported as it is here: nobody cancels it once more."""
        raw = self._read(event)
        todo = (view := self._view(raw)).state.get("todo") if raw else None
        if not raw or not todo or (view.unfinished and view.rule is None):
            return raw
        kept = _kept(todo["old"], view, todo["old"].keys(), _dropped(todo)) if view.unfinished else {}
        said = view.series.overrides
        back = {d: said.get(d, {}) for d, x in view.seen.items() if not x.raw and not said.get(d, {}).get("cancelled")}
        wrote = view.state.get("wrote") or ""
        state = self._state(view.state.get("ours") or {}, kept=kept, of=raw["id"], back=back, wrote=wrote)
        return self._patch_master(raw, {"singleValueExtendedProperties": [state]})

    # -- writing

    def create(self, key: str, series: Series) -> Remote:
        self.arrived = {}
        if raw := self._find(key):
            view = self._view(raw)
            return self._remote(self._finish(raw, view) if view.state.get("todo") else raw)
        want, rule = self._normal(series)
        todo = {"series": _as_json(want), "old": {}} if want.overrides else None
        body = {
            "subject": _short(want.title),
            "body": {"contentType": "text", "content": want.notes},
            "location": {"displayName": _short(want.location)},
            **self._when(want, rule),
            "singleValueExtendedProperties": [
                {"id": KEY_PROP, "value": key},
                self._state(_ours(want), todo),
                {"id": BORN_PROP, "value": ""},  # see _post
            ],
        }
        body |= self.extra or {}
        if rule is None:
            del body["recurrence"]
        asked = self.server_clock.at  # when it was not there yet
        for _ in range(5):
            got, born = self._post(key, body, series)
            if got is None:  # it is there
                if raw := self._find(key):
                    return self._remote(raw)
                raise ServiceDown("Outlook says the event is there already, but not where")
            if (other := self._not_new(got, body, want, rule, asked)) is None:
                self._given.add(got["id"])
                if self.made:
                    self.made(got["id"], born)
                break
            if other:  # as it is: a person may have changed it since, and the hub merges the two
                view = self._view(other)
                return self._remote(self._finish(other, view) if view.state.get("todo") else other)
            if self.used:  # we were given it, and it is not there: should it come back, a person has put it back
                self.used(got["id"])
            self._next(key)
        else:
            raise ServiceDown("Outlook gives us the deleted event instead of a new one")
        raw = {**got, "singleValueExtendedProperties": body["singleValueExtendedProperties"]}
        if not born and (raw := self._read(got["id"])) is None:
            raise Changed("deleted right after it was made", gone=True)
        if todo:
            try:
                raw = self._write(raw, want)
            except Refused as e:
                self._remember(series, e)
                raise
        return self._remote(raw)

    def _post(self, key: str, body: dict[str, Any], series: Series) -> tuple[dict[str, Any] | None, str]:
        """What is there now, and the mark of the request that made it: "" when it can be the one before. None: Outlook
        says it is there already."""

        def post() -> dict[str, Any]:
            body["singleValueExtendedProperties"][-1]["value"] = born = uuid.uuid4().hex
            if self.creates:
                self.creates(born, "")
            return self._call("POST", f"{self._calendar}/events", body=body)

        n, in_the_way = self._made.get(key, (0, 0))
        # Of this calendar: it may count in the whole mailbox, and the same again gives the event of another calendar
        body = {**body, "transactionId": str(uuid.uuid5(_OURS, f"{key} {n} {self._id}"))}
        try:
            try:
                got = post()
                return got, body["singleValueExtendedProperties"][-1]["value"]
            except Refused as e:
                self._remember(series, e)
                raise
            except ServiceDown as e:
                if e.retry_after:
                    raise
                # The answer was lost, perhaps: the same transactionId does not make another one
                return post(), ""
        except _Conflict:
            self._made[key] = (n, in_the_way + 1)
            if in_the_way >= 2:  # not found time after time: it is a deleted one
                self._next(key)
            return None, ""
        except _Gone:
            raise NotThere("The calendar is no longer in Outlook. Choose another") from None

    def _next(self, key: str) -> None:
        if len(self._made) > 5000:
            self._made.clear()
        self._made[key] = (self._made.get(key, (0, 0))[0] + 1, 0)

    def _not_new(self, got: dict[str, Any], body: dict[str, Any], want: Series, rule: Rule | None, asked: float) -> Any:
        """None: this was made of what we sent just now. Else it is what an earlier request made, that arrived late: as
        it is now, or {} when it is no longer in this calendar."""
        try:
            made = datetime.fromisoformat(got["createdDateTime"][:19]).replace(tzinfo=UTC).timestamp()
        except (KeyError, TypeError, ValueError):
            made = 0.0
        if made >= asked - 1 and got["id"] not in self._given:
            raw = {**got, "singleValueExtendedProperties": body["singleValueExtendedProperties"]}
            if not self._differences(raw, self._view(raw), want, rule)[0]:
                return None
        raw = self._read(got["id"])
        return raw if raw and self._here(raw) else {}

    def _find(self, key: str) -> dict[str, Any] | None:
        """The event that carries the key: the first one, should a person have copied it."""
        query = f"singleValueExtendedProperties/Any(ep: ep/id eq '{KEY_PROP}' and ep/value eq '{key}')"
        rows = self._list({"$filter": query, "$select": "id,createdDateTime"})
        for r in sorted(rows.values(), key=lambda r: (r.get("createdDateTime") or "", r["id"])):
            if r["id"] in self._copies or not (raw := self._read(r["id"])):
                continue
            if self._first.get(_making(raw), _mark(r["id"])) == _mark(r["id"]):  # else a copy, made just now
                return raw
        return None

    def update(self, remote: Remote, series: Series) -> Remote:
        self.arrived = {}
        # Read last: what somebody does between that and our write may be lost. A delete in between shows after it
        uid = (remote.raw or {}).get("ical")  # not in what an older version has kept
        gone = bool(uid) and not self._here({"id": remote.remote_id, "iCalUId": uid})
        raw = None if gone else self._read(remote.remote_id)
        if raw is None or (not uid and not self._here(raw)):
            raise Changed("It is no longer in Outlook", gone=True)
        if _etag(raw) != remote.etag:
            raise Changed("It was changed in Outlook")
        new = self._write(raw, series)
        if not self._here(new):  # it takes a change of one in Deleted Items, should it not look at If-Match
            raise Changed("It was deleted in Outlook while we changed it", gone=True)
        return self._remote(new)

    def delete(self, remote: Remote) -> None:
        self.was_gone = False
        raw = self._read(remote.remote_id)
        if raw is None:
            self.was_gone = True
            return
        if _etag(raw) != remote.etag:
            if not self._here(raw):
                self.was_gone = True
                return
            raise Changed("It was changed in Outlook")
        if _read_only(raw):
            return
        if self.deletes:
            self.deletes()
        try:
            self._call("DELETE", f"/me/events/{quote(raw['id'], safe='')}", etag=raw.get("@odata.etag") or "")
        except _Gone:
            self.was_gone = True
            return
        # Should Outlook not look at If-Match: what someone changed since we read it can still be read in Deleted Items
        with contextlib.suppress(ServiceDown):
            after = self._read(raw["id"])
            if after and _edited(self._remote(raw).series, (left := self._remote(after)).series):
                raise Changed("It was changed in Outlook just before", gone=True, left=left)

    def _write(self, raw: dict[str, Any], series: Series, wrote: str = "") -> dict[str, Any]:
        try:
            return self._make_like(raw, series, wrote)
        except Refused as e:
            self._remember(series, e)
            raise

    def _remember(self, series: Series, e: Refused) -> None:
        if len(self._refused) > 5000:
            self._refused.clear()
        self._refused[_what(series)] = str(e)

    def _make_like(self, raw: dict[str, Any], series: Series, wrote: str) -> dict[str, Any]:
        """Makes the event like `series`, whatever it is like now, with as few requests as it takes. The new raw.
        `wrote`: the mark of the change that this is the rest of.
        Refused: a date was not accepted, and all the rest is done."""
        if _read_only(raw):
            return raw
        wrote = wrote or self._mark_of_change(series, _mark(_etag(raw)))
        self._written = raw["id"], self.arrived
        self._unwritten.pop(raw["id"], None)
        want, rule = self._normal(series)
        view = self._view(raw)
        patch, moved = self._differences(raw, view, want, rule)
        marked = bool(view.state.get("todo") or view.back)
        meant = view.state["todo"]["series"] if view.state.get("todo") and view.unfinished else None
        cancelled = {d for d, x in view.seen.items() if not x.raw}
        back = {d for d in cancelled if not want.overrides.get(d, {}).get("cancelled")}
        if rule and back:
            back = {d for d in back if _has(rule, want.start, d)}
        need = bool(rule) and (
            (moved and bool(want.overrides or view.seen))
            or bool(back)
            or bool(view.state.get("kept"))
            or meant not in (None, _as_json(want))
            # It may keep a copy of the text that the series had, which must not look like an edit later
            or any(x.raw and f not in x.own for x in view.seen.values() for f, n in _GRAPH.items() if n in patch)
        )
        old = {d: _as_it_is(x, view.series) for d, x in view.seen.items()}
        old |= view.kept
        if meant:  # what it was before the change that was cut off
            before = view.state["todo"]
            old |= _kept(before["old"], view, before["old"].keys(), _dropped(before))
        if moved and rule:  # should Outlook leave a date at its time: that time as it is read in the series to come
            for d in old.keys() & view.seen.keys():
                if view.seen[d].raw:
                    then = self._when_of(view.seen[d].raw, want, d, want.tz or view.zone)
                    old[d] = {**old[d], "then": then}
        todo = None
        if need:
            before_that = meant and _dropped(view.state["todo"])
            texts = {f: _mark_of(f, getattr(want, f)) for f in _TEXTS}
            todo = {"series": _as_json(want), "old": old, "moved": bool(moved or before_that), "texts": texts}
        elif meant and rule:
            todo = view.state["todo"]  # stays until the rest is done
        silent = _ours(want) != _ours(view.series)  # the same to Outlook, but not to us
        if (
            rule
            and not want.all_day
            and any(_exists(t, view.zone) != t or _after_gap(t, view.zone) for t in (want.start, want.end))
        ):
            # Its other dates tell whether Outlook shows another time than it has: not when all of them are changed
            said = view.state.get("ours") or {}
            silent = silent or any(said.get(f) != getattr(want, f) for f in ("start", "end"))
        if patch or need or (silent and not _meeting(raw)):
            ours, said = _ours(want), view.state.get("ours") or {}
            if not rule and "start" not in patch and said.get("second") and said.get("tz") == want.tz:
                ours.setdefault("second", said["second"])  # it stays in UTC, whatever a person has moved it to since
            patch["singleValueExtendedProperties"] = [self._state(ours, todo, of=raw["id"], wrote=wrote)]
            raw = self._patch_master(raw, patch)
            self.arrived[""] = True
            marked = todo is not None
        if rule is None:
            return {**raw, "exceptionOccurrences": [], "cancelledOccurrences": []}
        if patch:
            raw, before = self._again(raw), view
            view = self._view(raw)
            for d in sorted(view.seen.keys() - before.seen.keys()):
                # Somebody saved a date just before our write, so Outlook left it as it was, new in it or not
                if as_it_was := self._saved_only(view.seen[d], before.series, want, d):
                    self._follow(raw["id"], d, as_it_was, before.series)
            if self._touched(before, view, want, old, moved):
                raise Changed("A date was changed in Outlook meanwhile")

        refused: dict[str, str] = {}
        back = {d for d, x in view.seen.items() if not x.raw and not want.overrides.get(d, {}).get("cancelled")}
        if back := {d for d in back if _has(rule, want.start, d)}:
            # Graph has no way to bring a cancelled date back but to make it a single event for a moment, which has no
            # dates to remember, and then a series again
            assert todo is not None
            todo["via"] = True
            body = {
                "recurrence": None,
                "singleValueExtendedProperties": [self._state(_ours(want), todo, of=raw["id"], wrote=wrote)],
            }
            raw = self._patch_master(raw, body)
            todo["via"] = "over"
            state = self._state(_ours(want), todo, of=raw["id"], wrote=wrote)
            back_again = {"recurrence": self._when(want, rule)["recurrence"], "singleValueExtendedProperties": [state]}
            raw = self._patch_master(raw, back_again)
            raw = self._again(raw)
            view = self._view(raw)
            for d, x in view.seen.items():  # it has forgotten them all, so what a date has now is a person's
                if x.raw and _plain(x.own) != _plain((old.get(d) or {}).get("own") or {}):
                    raise Changed("A date was changed in Outlook meanwhile")
            for d in sorted(back):
                if d in view.seen and not view.seen[d].raw:
                    refused[d] = f"Outlook does not bring back a cancelled date ({d}) of “{want.title}”"

        steps = {}
        for d in sorted(want.overrides.keys() | view.seen.keys()):
            own = want.overrides.get(d, {})
            is_now = view.seen[d].own if d in view.seen else {}
            if d not in refused and _plain(own) != _plain(is_now) and _has(rule, want.start, d):
                steps[d] = own
        silently: dict[str, Any] = {}
        if steps:
            raw = self._single_dates(raw, view, want, rule, steps, refused, silently)
        # What was refused and went with the old times is still reported: else it looks as if a person took it away
        kept = silently | (_kept(old, self._view(raw), refused.keys(), moved) if refused else {})
        still = {d: want.overrides.get(d, {}) for d in refused if d in view.seen and not view.seen[d].raw}
        if marked or kept or still:
            state = self._state(_ours(want), kept=kept, of=raw["id"], back=still, wrote=wrote)
            raw = self._patch_master(raw, {"singleValueExtendedProperties": [state]})
        if refused:
            raise Refused(refused[min(refused)])
        return raw

    @staticmethod
    def _saved_only(x: _Seen, was: Series, now: Series, day: str) -> set[str]:
        """What a date shows only because its series had it before our change: nobody gave it that."""
        if not x.raw:
            return set()
        shown = {f: x.own.get(f, getattr(now, f)) for f in _TEXTS}
        same = {f for f, v in shown.items() if _alike(f, _PLAIN[f](v), _PLAIN[f](getattr(was, f)))}
        return same | ({"start"} if x.when == _shift(was.start, was.end, day) else set())

    @staticmethod
    def _touched(before: _View, view: _View, want: Series, old: dict[str, dict[str, Any]], moved: bool) -> bool:
        """Whether a date shows something that is neither from before our write of the series, nor meant, nor what the
        write makes of it. The version of the series says nothing of it: it may stay the same when a date is changed."""
        if view.seen.keys() - before.seen.keys():  # a write of the series makes none of these
            return True
        for d, was in before.seen.items():
            x, own = view.seen.get(d), want.overrides.get(d, {})
            if not was.raw:  # what becomes of a cancelled one shows by itself
                continue
            if goes := bool(own.get("cancelled")):
                own = was.own  # nothing of it is meant, so only what was there before is no news
            if x is None or not x.raw:  # as in the series now, or cancelled
                if (x is not None and not goes) or (x is None and was.own and not moved):
                    return True
                continue
            pattern = _shift(want.start, want.end, d)
            times = [tuple(old[d][n]) for n in ("when", "then") if n in old[d]] if d in old else [was.when]
            if x.when not in (*times, _span(own, pattern), *((pattern,) if moved else ())):
                return True
            for f in _TEXTS:
                now, plain = x.own.get(f, getattr(view.series, f)), _PLAIN[f]
                may = [was.own.get(f, getattr(before.series, f)), own.get(f, getattr(want, f))]
                if moved or f not in was.own:
                    may.append(getattr(want, f))
                if plain(now) not in map(plain, may):
                    return True
        return False

    def _single_dates(
        self,
        raw: dict[str, Any],
        view: _View,
        want: Series,
        rule: Rule,
        steps: dict[str, dict[str, Any]],
        refused: dict[str, str],
        silently: dict[str, Any],
    ) -> dict[str, Any]:
        """What is not accepted goes into `refused`, date → words, and the others go on. In a night that skips an hour
        Outlook may show other times than we do, and those may be the very times a date is to have: they are written
        all the same, so that they are its own. Should Outlook not take that for a change, what was said is remembered
        (`silently`)."""
        zone = want.tz or view.zone
        wrote: dict[str, dict[str, Any]] = {}
        nothing: set[str] = set()  # to Outlook it is so already
        again: dict[str, dict[str, Any]] = {}  # and these are written all the same
        copied: dict[str, list[str]] = {}  # the texts that a date got from us because the series has them
        todo = sorted(steps, key=lambda d: (not steps[d].get("cancelled"), d))
        unwritten = self._unwritten[raw["id"]] = set(steps)
        while todo:
            left = []
            for d in todo:
                now = view.seen[d].raw if d in view.seen else self._occurrence(raw, want, d, zone)
                try:
                    if steps[d].get("cancelled"):
                        self._one_date("DELETE", now)
                        wrote[d] = {}
                        self.arrived[d] = steps[d]
                    elif body := self._date_patch(now, want, d, steps[d], zone):
                        copied[d] = [f for f in _TEXTS if _GRAPH[f] in body and f not in steps[d]]
                        wrote[d] = {**now, **self._one_date("PATCH", now, body)}
                        self.arrived[d] = steps[d]
                    elif "start" in steps[d] and now.get("type") == "occurrence":
                        when = self._times(now, zone, want)
                        again[d] = {"own": steps[d], "when": when}
                        tz = self._tz if want.all_day and len(when[0]) > 10 else zone
                        body = self._span_json(when[0], when[1], tz, when[2:])
                        wrote[d] = {**now, **self._one_date("PATCH", now, body)}
                    else:
                        nothing.add(d)
                    unwritten.discard(d)
                except _Gone:
                    raise Changed("The date is gone in Outlook") from None
                except Refused as e:
                    if e.code in ("ErrorOccurrenceCrossingBoundary", "ErrorOccurrenceTimeSpanTooBig"):
                        left.append(d)  # its neighbour may have to move first
                    else:
                        refused[d] = str(e)
                except ServiceDown as e:
                    if not e.undone:
                        unwritten.discard(d)
                    raise
            if len(left) == len(todo):
                for d in left:
                    refused[d] = f"Outlook does not let one date of “{want.title}” ({d}) come to or past the next one"
                break
            todo = left

        if not unwritten:
            self._unwritten.pop(raw["id"], None)

        # Whatever is not as we left it was changed by a person in the meantime: that has to be merged first
        after = self._read(raw["id"])
        if after is None:
            raise Changed("It was deleted in Outlook", gone=True)
        new = self._view(after)
        behind = {}
        for d, x in new.seen.items():
            if (
                d not in refused
                and x.raw
                and (late := {f for f in copied.get(d, ()) if self._late(x, new.series, want, f)})
            ):
                behind[d] = late
        for d, late in sorted(behind.items()):
            # It had to be as in the series, and somebody gave that another text just before our write arrived
            self._follow(raw["id"], d, late, want)
        if behind:
            raise Changed("The series was changed in Outlook meanwhile")
        for d in want.overrides.keys() | new.seen.keys():
            x, ok = new.seen.get(d), True
            if d in refused:
                continue
            if d in again and x is None:
                silently[d] = again[d]
                continue
            if d in wrote:
                if wrote[d]:
                    mine = self._exception(wrote[d], new.series, d, zone)
                    ok = x is not None and bool(x.raw) and (x.own, x.when) == (mine.own, mine.when)
                else:
                    ok = x is not None and not x.raw
            elif d not in nothing:
                ok = _plain(want.overrides.get(d, {})) == _plain(x.own if x else {}) or not _has(rule, want.start, d)
            if not ok:
                raise Changed("It was changed in Outlook meanwhile")
        if new.real != _when_key(want, rule) or any(
            _PLAIN[f](getattr(new.series, f)) != _PLAIN[f](getattr(want, f)) for f in _TEXTS
        ):
            raise Changed("It was changed in Outlook meanwhile")
        return after

    def _follow(self, event: str, day: str, texts: Collection[str], want: Series) -> None:
        """Gives a date the texts, and the times ("start"), that its series has now, while it still shows those of
        `want`: what we meant the series to have, or what it had before. And looks again: the series may have got
        yet another text just before this arrived."""
        for _ in range(4):
            raw = self._read(event)
            view = self._view(raw) if raw else None
            x = view.seen.get(day) if view else None
            if not view or not x or not x.raw:
                return
            late = {f for f in _TEXTS if f in texts and self._late(x, view.series, want, f)}
            if "start" in texts and x.when == _shift(want.start, want.end, day) and "start" in x.own:
                late |= {"start", "end", "second"}
            if not late:
                return
            own = {n: v for n, v in x.own.items() if n not in late}
            with contextlib.suppress(_Conflict):
                self._one_date("PATCH", x.raw, self._date_patch(x.raw, view.series, day, own, view.zone))
                want = view.series

    @staticmethod
    def _late(x: _Seen, now: Series, want: Series, f: str) -> bool:
        """Whether a date shows what we meant the series to have, and the series does not have that."""
        plain, meant = _PLAIN[f], getattr(want, f)
        return f in x.own and _alike(f, plain(x.own[f]), plain(meant)) and plain(meant) != plain(getattr(now, f))

    def _one_date(self, method: str, now: dict[str, Any], body: dict[str, Any] | None = None) -> dict[str, Any]:
        path = f"/me/events/{quote(now['id'], safe='')}"
        try:
            return self._call(method, path, body=body, etag=now.get("@odata.etag") or "")
        except _Conflict:  # perhaps only because we wrote another date of the series
            fresh = self._call("GET", path, {"$select": _FIELDS})
            if _content(fresh) != _content(now):
                raise
            return self._call(method, path, body=body, etag=fresh.get("@odata.etag") or "")

    def _occurrence(self, raw: dict[str, Any], s: Series, day: str, zone: str) -> dict[str, Any]:
        """The occurrence of a date, which must still be as the pattern has it (event: List instances)."""
        texts = _short(s.title), _short(s.location), _norm(s.notes)
        for e in self._day_of(raw["id"], date.fromisoformat(day)):
            if self._when_of(e, s, day, zone) != _shift(s.start, s.end, day) or self._texts(e) != texts:
                continue
            if e.get("type") == "occurrence":
                return e
        raise Changed("The date was changed in Outlook")

    def _date_patch(self, now: dict[str, Any], s: Series, day: str, own: dict[str, Any], zone: str) -> dict[str, Any]:
        body: dict[str, Any] = {}
        title, place, notes = self._texts(now)
        if (v := own.get("title", s.title)) is not None and _short(v) != title:
            body["subject"] = _short(v)
        if _short(v := own.get("location", s.location)) != place:
            body["location"] = {"displayName": _short(v)}
        if _norm(v := own.get("notes", s.notes)) != notes:
            body["body"] = self._body(now, v)
        start, end = _span(own, _shift(s.start, s.end, day))
        second = own.get("second") or ()
        tz = self._tz if s.all_day and len(start) > 10 else zone
        meant = self._on_the_clock(start, end, tz, second)
        if self._times(now, zone, s) != meant or bool(now.get("isAllDay")) != (len(start) == 10):
            start, end, *second = meant
            body |= self._span_json(start, end, tz, second)
        return body

    def _patch_master(self, raw: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        try:
            got = self._call(
                "PATCH", f"/me/events/{quote(raw['id'], safe='')}", body=body, etag=raw.get("@odata.etag") or ""
            )
        except _Gone:
            raise Changed("It was deleted in Outlook", gone=True) from None
        new = {**raw, **got}
        for name in ("exceptionOccurrences", "cancelledOccurrences"):
            new[name] = raw.get(name)
        props = {p["id"]: p for p in (raw.get("singleValueExtendedProperties") or ())}
        props |= {p["id"]: p for p in body.get("singleValueExtendedProperties") or ()}
        new["singleValueExtendedProperties"] = list(props.values())
        return new

    def _again(self, raw: dict[str, Any]) -> dict[str, Any]:
        """The master as it is right after our own write, with the exceptions Outlook left."""
        new = self._read(raw["id"])
        if new is None:
            raise Changed("It was deleted in Outlook", gone=True)
        if new.get("changeKey") != raw.get("changeKey"):
            raise Changed("It was changed in Outlook meanwhile")
        return new

    def _differences(
        self, raw: dict[str, Any], view: _View, want: Series, rule: Rule | None
    ) -> tuple[dict[str, Any], bool]:
        patch: dict[str, Any] = {}
        title, place, notes = self._texts(raw)
        if _short(want.title) != title:
            patch["subject"] = _short(want.title)
        if _short(want.location) != place:
            patch["location"] = {"displayName": _short(want.location)}
        if _norm(want.notes) != notes:
            patch["body"] = self._body(raw, want.notes)
        moved = view.real != _when_key(want, rule)
        if moved:
            patch |= self._when(want, rule)
            span = (raw.get("recurrence") or {}).get("range") or {}
            from_same = span.get("startDate", "")[:10] == want.start[:10] and view.real[3] == _zone_key(want)
            if view.real[4] == rule and (rule is None or from_same):
                del patch["recurrence"]
        return patch, moved

    def _body(self, raw: dict[str, Any], notes: str) -> dict[str, str]:
        if raw.get("isOnlineMeeting"):
            return {
                "contentType": "html",
                "content": _keep_meeting((raw.get("body") or {}).get("content") or "", notes),
            }
        return {"contentType": "text", "content": notes}

    def _when(self, s: Series, rule: Rule | None) -> dict[str, Any]:
        start = date.fromisoformat(s.start[:10])
        when = self._span_json(s.start, s.end, s.tz or self._tz, () if rule else s.second)
        return {**when, "recurrence": rule_to_graph(rule, start) if rule else None}

    def _span_json(self, start: str, end: str, tz: str, second: Collection[str] = ()) -> dict[str, Any]:
        """A time in a zone is the first of two: to name the second there is only UTC, for both."""
        if second or (len(start) > 10 and not windows_zone(tz)):  # or a zone that Outlook does not have
            at = zip((start, end), ("start", "end"), strict=True)
            both = [datetime.fromisoformat(t).replace(tzinfo=ZoneInfo(tz), fold=int(n in second)) for t, n in at]
            start, end = (_text_of(t.astimezone(UTC)) for t in both)
            tz = "UTC"
        zone = windows_zone(tz) or "UTC"
        all_day = len(start) == 10
        clock = "T00:00:00" if all_day else ":00"
        return {
            "start": {"dateTime": start + clock, "timeZone": zone},
            "end": {"dateTime": end + clock, "timeZone": zone},
            "isAllDay": all_day,
        }

    @staticmethod
    def _state(
        ours: dict[str, Any],
        todo: dict[str, Any] | None = None,
        kept: dict[str, Any] | None = None,
        of: str = "",
        back: dict[str, Any] | None = None,
        wrote: str = "",
    ) -> dict[str, str]:
        """`of`: the id of the event that the others are about, as a copy of it gets them too. `back`: see `_View`.
        `wrote`: which of our changes this is, see `_wrote`."""
        state: dict[str, Any] = {"ours": ours}
        if wrote:
            state["wrote"] = wrote
        if of and (todo or kept or back):
            state["of"] = _mark(of)
        if todo:
            state["todo"] = todo
        if kept:
            state["kept"] = kept
        if back:
            state["back"] = back
        return {"id": STATE_PROP, "value": json.dumps(state, ensure_ascii=False, separators=(",", ":"))}

    # -- what fits

    @staticmethod
    def _rule(s: Series) -> Rule | None:
        if not s.rrule:
            return None
        clock = s.start[11:16] or "00:00"
        return rule_from_rrule(s.rrule, date.fromisoformat(s.start[:10]), s.tz, clock)

    def _normal(self, series: Series) -> tuple[Series, Rule | None]:
        """With only the changes that count: of dates the pattern has, and different from the series."""
        if words := self.fits(series):
            raise Refused(words)
        s = replace(series, tz="" if series.all_day else series.tz or self._tz, overrides={})
        rule = self._rule(s)
        for d, o in sorted(series.overrides.items()) if rule else ():
            if not _has(rule, s.start, d):
                continue
            if o.get("cancelled"):
                s.overrides[d] = {"cancelled": True}
                continue
            own = {f: o[f] for f in _TEXTS if o.get(f) is not None and _PLAIN[f](o[f]) != _PLAIN[f](getattr(s, f))}
            pattern = _shift(s.start, s.end, d)
            if (span := _span(o, pattern)) != pattern or o.get("second"):
                own["start"], own["end"] = span
                if o.get("second"):
                    own["second"] = list(o["second"])
            if own:
                s.overrides[d] = own
        return s, rule

    def extras(self, raw: Any) -> Any:
        return {n: v for n, v in ((raw or {}).get("extras") or {}).items() if v != "unknown"} or None

    def fits(self, series: Series) -> str | None:
        """Also what Outlook refused before: it is asked for again when the event is another, or after a restart."""
        s = series
        if self._refused and (words := self._refused.get(_what(s))):
            return words
        try:
            start, end = datetime.fromisoformat(s.start), datetime.fromisoformat(s.end)
        except ValueError:
            return "The event has no start and end"
        if (end < start and "end" not in s.second) or (s.all_day and end <= start):
            return "The event ends before it starts"
        if end - start > timedelta(days=5 * 365):
            return "Outlook keeps events of at most five years"
        tz = s.tz or self._tz
        if s.rrule and not s.all_day and not windows_zone(tz):  # one that does not repeat is written in UTC
            return f"Outlook does not know the time zone {tz}"
        if not s.rrule:
            return None
        try:
            rule = self._rule(s)
        except NoFit as e:
            return str(e)
        assert rule is not None
        first = date.fromisoformat(s.start[:10])
        # Far enough past the last change to have its neighbours, and enough to see the shortest step of the pattern
        far = max([first, *(date.fromisoformat(d) for d in s.overrides)])
        dates: list[date] = []
        for d in rule.dates(first):
            dates.append(d)
            if d > far and len(dates) > 60 and sum(1 for x in reversed(dates[-40:]) if x > far) > 30:
                break
        if not dates:
            return "The event repeats on no date at all"
        if dates[0] != first:
            return (
                "Outlook starts a repeating event on the first date that fits its days, and this one starts before it"
            )
        gap = min((b - a for a, b in pairwise(dates)), default=None)
        if gap and end - start > gap:
            return "Outlook does not let a repeating event last until the next time"
        return self._crossing(s, dates)

    @staticmethod
    def _crossing(s: Series, dates: list[date]) -> str | None:
        """An occurrence may not come to or past the day of its neighbours (event: Update)."""
        moved = {d for d, o in s.overrides.items() if o.get("start") or o.get("end")}
        if not moved:
            return None
        there = []
        for d in (x.isoformat() for x in dates):
            o = s.overrides.get(d, {})
            if not o.get("cancelled"):
                span = _span(o, _shift(s.start, s.end, d))
                there.append((d, *(t if len(t) > 10 else t + "T00:00" for t in span)))
        for a, b in pairwise(there):
            if a[0] not in moved and b[0] not in moved:
                continue
            if b[1][:10] <= a[1][:10] or b[1] < a[2]:
                d = a[0] if a[0] in moved else b[0]
                return f"Outlook does not let one date of a repeating event ({d}) come to or past the next one"
        return None


def _zone_key(s: Series) -> str:
    return "" if s.all_day else (windows_zone(s.tz) or s.tz)


def _has(rule: Rule, start: str, day: str) -> bool:
    at = date.fromisoformat(day)
    for d in rule.dates(date.fromisoformat(start[:10])):
        if d >= at:
            return d == at
    return False


def _plain(own: dict[str, Any]) -> dict[str, Any]:
    return {f: _PLAIN[f](v) if f in _PLAIN else v for f, v in own.items()}


def _ours(s: Series) -> dict[str, Any]:
    out: dict[str, Any] = {"title": s.title, "location": s.location, "tz": s.tz, "all_day": s.all_day}
    if len(s.notes) <= _LONG:
        out["notes"] = s.notes
    if s.rrule:
        out |= {"rrule": s.rrule, "start": s.start, "end": s.end}
    elif s.second:
        out["second"] = s.second
    return out


def _moved_rule(old: Series, new: Series) -> str:
    """The rule of a series whose first date was moved, as the store does it."""
    first, day = (date.fromisoformat(s.start[:10]) for s in (old, new))
    move = recur.moved(old.rrule, first, first, day)
    return recur.refit(move.rrule if move else old.rrule, old.start, old.tz, new.start, new.tz, (day - first).days)


def _what(s: Series) -> str:
    texts = {f: _PLAIN[f](getattr(s, f)) for f in _TEXTS}
    dates = {d: _plain(o) for d, o in s.overrides.items()}
    said = json.dumps([texts, _as_json(s) | {"overrides": dates}], sort_keys=True)
    return hashlib.sha256(said.encode()).hexdigest()[:32]


def _as_json(s: Series) -> dict[str, Any]:
    names = ("start", "end", "all_day", "tz", "rrule", "overrides", "second")
    return {n: getattr(s, n) for n in names}


def _oid(value: str | None) -> str | None:
    """OID.{series}.{date} → the date."""
    m = re.search(r"\.(\d{4}-\d\d-\d\d)$", value or "")
    return m[1] if m else None


def _version(row: dict[str, Any]) -> str:
    return hashlib.sha256((row.get("changeKey") or row.get("@odata.etag") or "").encode()).hexdigest()[:12]


def _as_it_is(x: _Seen, s: Series) -> dict[str, Any]:
    """To compare with later. `copy`: marks of the texts that it has from the series."""
    copy = {f: _mark_of(f, getattr(s, f)) for f in _TEXTS if f not in x.own} if x.raw else {}
    return {"own": x.own, "when": x.when, "copy": copy}


def _same_text(x: _Seen, before: dict[str, Any], f: str) -> bool:
    now, copy = x.own.get(f), before.get("copy") or {}
    had = before["own"].get(f)
    if now is None or had is None:
        return now == had or (now is not None and f in copy and copy[f] == _mark_of(f, now))
    return _alike(f, now, had)


def _alike(f: str, a: str, b: str) -> bool:
    return whose.same_notes(a, b) if f == "notes" else a == b


def _mark_of(f: str, text: str) -> str:
    """The same for notes that differ by an empty line only."""
    text = _PLAIN[f](text)
    return _mark("\n".join(text.split()) if f == "notes" else text)


def _dropped(todo: dict[str, Any]) -> bool:
    """Whether Outlook may have dropped the single dates by what we did: we moved the series, or made it a single event
    for a moment."""
    return bool(todo.get("moved", True) or todo.get("via"))


def _as_before(x: _Seen, before: dict[str, Any], pattern: tuple[str, str] | None) -> bool:
    """Whether a date is still as it was before we changed the series, which may have moved it along: to the `pattern`,
    if that was a change of its time or rule. After any other change a date at that time was put there."""
    was = before["own"]
    return (
        bool(was.get("cancelled")) == (not x.raw)
        and all(_same_text(x, before, f) for f in _TEXTS)
        and (not x.raw or x.when in (tuple(before["when"]), tuple(before.get("then") or ()), pattern))
    )


def _kept(old: dict[str, Any], view: _View, days: Iterable[str], moved: bool) -> dict[str, Any]:
    """Those of the days that nobody but us changed: Outlook dropped them, or left them at the old time."""
    out = {}
    for d in days:
        if (before := old.get(d)) is None:
            continue
        x, pattern = view.seen.get(d), _shift(view.series.start, view.series.end, d) if moved else None
        if (x is None and before["own"]) or (x and x.own != before["own"] and _as_before(x, before, pattern)):
            out[d] = before
    return out


def _find_copies(
    rows: dict[str, dict[str, Any]], known: set[str], first: dict[str, str] | None, seen: Collection[str]
) -> tuple[set[str], dict[str, str]]:
    """A copy that a person makes has all our properties. What we make has a BORN_PROP of its own, also when it is made
    for a key that has an event: the one before was deleted then, and somebody has put it back. So of those that are of
    one making, the first is ours and the others are copies. Which one was the first is remembered (`first`: short
    marks of the making → of the id): copies stay copies, and are copied again, when that one is long gone.
    `known` were copies the last time. → the copies, and `first` for the next time"""
    copies = known & rows.keys()
    if first is None:  # it was not remembered yet: what was `seen` and was no copy
        first = {_making(r): _mark(i) for i, r in rows.items() if i in seen and i not in copies}
    first = dict(first)
    for r in sorted(rows.values(), key=lambda r: (r.get("createdDateTime") or "", r["id"])):
        mark = "" if r["id"] in copies else _mark(r["id"])
        if (making := _making(r)) and first.setdefault(making, mark) != mark:
            copies.add(r["id"])
    return copies, first


def _making(row: dict[str, Any]) -> str:
    key = _prop(row, KEY_PROP)
    return _mark(f"{key} {_prop(row, BORN_PROP) or ''}") if key else ""


def _mark(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _pack(token: dict[str, Any]) -> str:
    return "1" + base64.urlsafe_b64encode(zlib.compress(json.dumps(token, separators=(",", ":")).encode(), 9)).decode()


def _unpack(token: str | None) -> dict[str, Any] | None:
    try:
        return json.loads(zlib.decompress(base64.urlsafe_b64decode(token[1:]))) if token and token[0] == "1" else None
    except (ValueError, zlib.error):
        return None


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return max(0.0, float(r.headers["Retry-After"]))
    except (KeyError, ValueError):
        return None


def calendars(tokens: Tokens, base_url: str = GRAPH, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """The account's calendars, to choose from: [{id, name, main, writable}]."""
    me = OutlookCalendar(tokens, base_url=base_url, client=client)
    fields = {"$select": "id,name,isDefaultCalendar,canEdit"}
    return [
        {"id": c["id"], "name": c["name"], "main": bool(c.get("isDefaultCalendar")), "writable": bool(c.get("canEdit"))}
        for c in me._pages("/me/calendars", fields)
    ]
