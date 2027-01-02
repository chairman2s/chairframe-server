"""Tries to break the two-way calendar sync: random edits at the same time on the wall, on a phone and in the apps of
three calendar services, with everything going wrong on the way. Afterwards all of them must hold the same.

    uv run python tools/family_stress.py --seeds 90001-90020 --shards 4

It is written apart from the sync and its tests. What each side holds is read from the pretend services' own data by the
readers here and expanded into dates with python-dateutil, never through the adapters' or the hub's own conversion.
`Oracle` keeps what people did, and says after each round what has to be there.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import html
import itertools
import json
import multiprocessing
import os
import random
import re
import secrets
import shutil
import sys
import tempfile
import time
import traceback
import unicodedata
import uuid
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx
from dateutil.rrule import rrulestr

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

from family_fakes.caldav_fake import PARTITION, PASSWORD, USER, FakeDav  # noqa: E402
from family_fakes.google_fake import Error as GoogleError  # noqa: E402
from family_fakes.google_fake import FakeGoogle  # noqa: E402
from family_fakes.outlook_fake import Oops, OutlookFake  # noqa: E402

from chairframe.family.caldav import CalDav  # noqa: E402
from chairframe.family.google import GoogleCalendar  # noqa: E402
from chairframe.family.outlook import OutlookCalendar, Tokens  # noqa: E402
from chairframe.family.store import Store  # noqa: E402
from chairframe.family.sync import Syncer  # noqa: E402
from chairframe.family.view import View  # noqa: E402
from chairframe.family.winzones import TO_IANA, TO_WINDOWS  # noqa: E402

HOME = "Europe/Oslo"
INSTANT = (
    "a date's own text in Google, given in the same instant in which we changed that field of the series, was lost"
)
INSTANT_OUTLOOK = (
    "what a person gave one date in Outlook, in the same instant in which we changed the times or the rule of the"
    " series, was lost: Outlook drops its dates then"
)
INSTANT_MOVE = (
    "what a person gave one date in Google, in the same instant in which we moved its series, was lost: Google puts the"
    " dates of a moved series back (avoidable, at a price we do not take: a new event in place of the old at each move)"
)
INSTANT_BLIND = (
    "a time or rule that a person gave a series in Outlook, in the same instant in which we changed it, was partly"
    " written over: that Outlook ignores If-Match"
)
INSTANT_CARRIED = (
    "what a person gave one date in Google, in the same instant in which we moved its series, was lost: Google itself"
    " left nothing of the date, since its day by UTC is another one now"
)
INSTANT_CANCEL = (
    "a date that a person cancelled in Google, in the same instant in which we moved its series, is there: no other"
    " date of it shows whether Google cancelled it for the move, and none is cancelled on a guess"
)
INSTANT_OLD = (
    "the old text of a series, given to one date of it in Google within 5 s after our write of the new one, was lost:"
    " it cannot be told from what Google itself leaves on the dates"
)
# In the instant of a write of ours, or just after it; no others
ACCEPTED = (INSTANT, INSTANT_OLD, INSTANT_MOVE, INSTANT_CARRIED, INSTANT_CANCEL, INSTANT_OUTLOOK, INSTANT_BLIND)
ZONES = (HOME, HOME, HOME, HOME, "America/New_York", "Asia/Tokyo", "Europe/London")
HOMES = ("Europe/Oslo", "Europe/London", "America/New_York", "Asia/Tokyo")  # where a family lives, and moves to
# The same clocks by other names, as the apps of the services write them: older names, neighbours, the names that
# Windows has, and paths
ALIASES = {
    "Europe/Oslo": ("Europe/Stockholm", "Europe/Berlin", "Arctic/Longyearbyen"),
    "America/New_York": ("US/Eastern", "America/Toronto"),
    "Asia/Tokyo": ("Japan",),
    "Europe/London": ("GB", "Europe/Belfast"),
}
WINDOWS = {
    "Europe/Oslo": ("W. Europe Standard Time", "Romance Standard Time", "Central European Standard Time"),
    "America/New_York": ("Eastern Standard Time",),
    "Asia/Tokyo": ("Tokyo Standard Time",),
    "Europe/London": ("GMT Standard Time",),
}
PATHS = ("/freeassociation.sourceforge.net/", "/mozilla.org/20070129_1/", "/citadel.org/20250101_1/")
OWN_NAMES = {"(UTC+01:00) Amsterdam, Berlin, Bern, Oslo": "Europe/Oslo", "Customized Time Zone": "America/New_York"}
# For a VTIMEZONE: (name, offset from, offset to, begins, BYMONTH and BYDAY)
_EU = ("19810329T020000", "3;BYDAY=-1SU"), ("19961027T030000", "10;BYDAY=-1SU")
CLOCKS = {
    "Europe/Oslo": (("DAYLIGHT", "+0100", "+0200", *_EU[0]), ("STANDARD", "+0200", "+0100", *_EU[1])),
    "Europe/London": (("DAYLIGHT", "+0000", "+0100", "19810329T010000", "3;BYDAY=-1SU"),
                      ("STANDARD", "+0100", "+0000", "19961027T020000", "10;BYDAY=-1SU")),
    "America/New_York": (("DAYLIGHT", "-0500", "-0400", "20070311T020000", "3;BYDAY=2SU"),
                         ("STANDARD", "-0400", "-0500", "20071104T020000", "11;BYDAY=1SU")),
    "Asia/Tokyo": (("STANDARD", "+0900", "+0900", "19510101T000000", ""),),
}  # fmt: skip
FIRST, LAST = date(2026, 12, 1), date(2029, 2, 1)  # the years looked at
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
LONG_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SERVICES = ("google", "outlook", "apple")
NIGHTS = (date(2027, 3, 28), date(2027, 10, 31), date(2027, 10, 31))  # the clocks change
T0 = 1_798_466_400.0
LATE = 900.0  # seconds in which a request that got no answer may still be carried out (docs/family.md)
DAY = timedelta(days=1)


def set_home(tz: str) -> None:
    """Where the family lives. One household at a time in a process."""
    global HOME
    HOME = tz


def iana(name: str) -> str:
    """What a file or an app means by this name of a zone."""
    for z in [z for z, names in WINDOWS.items() if name in names]:
        return z
    return OWN_NAMES.get(name) or ("/".join(name.split("/")[-2:]) if name.startswith("/") else name)


def vtimezone(name: str) -> list[str]:
    """As the apps put it in a file, by whatever name they call it there."""
    z = iana(name)
    z = next((k for k, names in ALIASES.items() if z in names), z)
    out = ["BEGIN:VTIMEZONE", f"TZID:{name}"]
    for kind, a, b, begins, when in CLOCKS[z]:
        rule = [f"RRULE:FREQ=YEARLY;BYMONTH={when}"] if when else []
        out += [f"BEGIN:{kind}", f"DTSTART:{begins}", f"TZOFFSETFROM:{a}", f"TZOFFSETTO:{b}", *rule, f"END:{kind}"]
    return [*out, "END:VTIMEZONE"]


class Crash(BaseException):
    """The server was killed."""


# -- times and repeating -----------------------------------------------------------------------------------------------


# A local time is text, "2027-10-31T02:30". Where it comes twice that night, "2027-10-31T02:30*" is the second one.


def clean(local: str) -> str:
    return local.rstrip("*")


def twice(local: str, tz: str) -> bool:
    """Whether the clocks show this time twice."""
    at = datetime.fromisoformat(clean(local)).replace(tzinfo=ZoneInfo(tz))
    return len(local) > 10 and at.timestamp() < at.replace(fold=1).timestamp()


@lru_cache(200_000)
def absolute(local: str, tz: str) -> Any:
    """Minutes since 1970, or the date of an all-day time."""
    if len(local) == 10:
        return local
    at = datetime.fromisoformat(clean(local)).replace(tzinfo=ZoneInfo(tz), fold=int("*" in local and twice(local, tz)))
    return int(at.timestamp()) // 60


def in_zone(at: datetime, tz: str) -> str:
    there = at.astimezone(ZoneInfo(tz))
    return there.strftime("%Y-%m-%dT%H:%M") + "*" * there.fold


def convert(local: str, a: str, b: str) -> str:
    if len(local) == 10 or (a == b and "*" not in local):
        return local
    return in_zone(datetime.fromtimestamp(absolute(local, a) * 60, UTC), b)


def real(local: str, tz: str) -> bool:
    """Whether the clocks show this time."""
    return convert(local, tz, "UTC") and convert(convert(local, tz, "UTC"), "UTC", tz) == local


def settled(local: str, tz: str) -> str:
    """The time a clock shows for it, when it skips this one. A calendar service does so with the start and the end of
    a single event each on its own (RFC 5545, 3.3.5); that both move together is the rule for our own records."""
    return local if len(local) == 10 else convert(convert(local, tz, "UTC"), "UTC", tz)


def risky(local: str) -> bool:
    """Whether the clocks skip this time on some day of the year, in one of the zones here. Any date of a series can
    become the first date of another one."""
    return local[11:13] in ("01", "02") or not all(real(local, z) for z in set(ZONES))


def plus(local: str, by: timedelta) -> str:
    if not by:
        return local
    out = datetime.fromisoformat(clean(local)) + by
    return out.date().isoformat() if len(local) == 10 else out.isoformat(timespec="minutes")


def length(start: str, end: str) -> timedelta:
    return datetime.fromisoformat(clean(end)) - datetime.fromisoformat(clean(start))


@lru_cache(20_000)
def pattern(rule: str, start: str, tz: str, first_counts: bool = True) -> tuple[str, ...]:
    """The dates of a rule (RFC 5545) in the years looked at, by dateutil. The first date always counts, except in
    Outlook."""
    if not rule:
        return (start[:10],)
    parts = dict(p.split("=", 1) for p in rule.upper().removeprefix("RRULE:").split(";") if p)
    until, count = parts.pop("UNTIL", None), int(parts.pop("COUNT", 0))
    begin = datetime.fromisoformat(clean(start))
    stop = datetime.combine(LAST, datetime.max.time())  # all of the last day: strays are counted that far too
    if until:
        end = datetime.strptime(until[:8], "%Y%m%d")
        if "T" in until:
            end = datetime.strptime(until[:15], "%Y%m%dT%H%M%S")
            if until.endswith("Z") and len(start) > 10:
                end = end.replace(tzinfo=UTC).astimezone(ZoneInfo(tz)).replace(tzinfo=None)
        elif len(start) > 10:
            end += timedelta(hours=23, minutes=59)
        stop = min(stop, end)
    out: list[str] = []
    n = 0
    for at in rrulestr(";".join(f"{k}={v}" for k, v in parts.items()), dtstart=begin):
        if not n and at != begin and first_counts:
            n += 1
            out.append(start[:10])
        if at > stop or (count and n >= count):
            break
        n += 1
        out.append(at.date().isoformat())
    return tuple(out) or ((start[:10],) if first_counts or begin.date() > LAST else ())


def on_date(start: str, end: str, day: str) -> tuple[str, str]:
    by = date.fromisoformat(day) - date.fromisoformat(start[:10])
    return plus(start, by), plus(end, by)


@lru_cache(20_000)
def spans(rule: str, start: str, end: str, tz: str, first_counts: bool, shown: str = "") -> dict[str, tuple[Any, Any]]:
    """Each date of the pattern, and when it begins and ends in absolute time. Empty: as docs/family.md has it here.

    `shown`: as a calendar service may have it. "alone": the start and the end of a date are each that time of day, so
    a start that is skipped is later without its end. Neither Google nor Microsoft says so, or anything else.
    "exact": a calendar file. DTSTART and DTEND are each a moment (RFC 5545, 3.3.5), and "the same exact duration will
    apply to all the members" (3.8.5.3); "exact 60" says how many minutes (DURATION). A skipped start is a
    date like the others (3.3.10 with erratum 4271)."""
    out = {}
    long = absolute(end, tz) - absolute(start, tz) if shown.startswith("exact") and len(start) > 10 else -1
    long = int(shown[6:]) if shown.startswith("exact ") else long
    for d in pattern(rule, start, tz, first_counts):
        a, b = on_date(start, end, d)
        if long >= 0:
            out[d] = absolute(a, tz), absolute(a, tz) + long
        else:
            out[d] = span(settled(a, tz), settled(b, tz), tz) if shown else span(a, b, tz)
    return out


def span(start: str, end: str, tz: str) -> tuple[Any, Any]:
    """When it begins and ends: docs/family.md, "The nights the clocks change", 1 and 2."""
    a = absolute(start, tz)
    if len(start) == 10:
        return a, absolute(end, tz)
    later = length(clean(start), clean(convert(convert(start, tz, "UTC"), "UTC", tz)))
    if later > timedelta():  # it is skipped: so much later, and the end with it
        end = plus(end, later)
    b = absolute(end, tz)
    if b < a and twice(end, tz):  # an end that would else be before the start is the second
        b = absolute(clean(end) + "*", tz)
    if b < a:
        b = a + max(0, int(length(start, end).total_seconds()) // 60)
    return a, b


def settled_span(put: dict[str, Any], tz: str, to: str) -> tuple[str, str]:
    a, b = (in_zone(datetime.fromtimestamp(x * 60, UTC), to) for x in span(put["start"], put["end"], tz))
    return a, b


def on_the_wall(a: Any, b: Any) -> tuple[str, str, int | None]:
    """What the wall says of an event from one moment to another: the same, 3 and 4."""
    if isinstance(a, str):
        return a, b, None
    start, end = (clean(in_zone(datetime.fromtimestamp(x * 60, UTC), HOME)) for x in (a, b))
    real_length = timedelta(minutes=b - a)
    if end < start:
        end = plus(start, real_length)
    return start, end, None if length(start, end) == real_length else b - a


def clocks(tz: str) -> tuple[Any, ...]:
    return tuple(
        datetime(2027, m, d, 12, tzinfo=ZoneInfo(tz)).utcoffset()
        for m, d in ((1, 1), (3, 20), (4, 2), (7, 1), (10, 28))
    )


# -- what a side holds -------------------------------------------------------------------------------------------------


def squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def lines(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n")).strip()


@dataclass
class Ev:
    """One event as a side holds it, times in its own zone. `dates`: what single dates have, None when cancelled."""

    id: str
    title: str
    location: str
    notes: str
    start: str
    end: str
    tz: str
    rule: str = ""
    dates: dict[str, dict[str, str] | None] = field(default_factory=dict)
    strays: list[dict[str, str]] = field(default_factory=list)  # shown, at a date the pattern has not
    first_counts: bool = True
    way: str = "alone"  # see `spans`: how the app it is in shows its dates, when it is a service's

    @property
    def mark(self) -> str:
        m = re.match(r"#\d+", self.title)
        return m[0] if m else f"?{self.title[:20]}"

    def spans(self, shown: bool = False) -> dict[str, tuple[Any, Any]]:
        return spans(self.rule, self.start, self.end, self.tz, self.first_counts, self.way if shown else "")

    def occurrences(self, shown: bool = False) -> list[tuple[Any, ...]]:
        """(start, end, title, place, notes) of everything a person sees."""
        out = []
        for d, (a, b) in self.spans(shown).items():
            if d not in self.dates:
                out.append((a, b, self.title, self.location, self.notes))
            elif (x := self.dates[d]) is not None:
                out.append((*span(x["start"], x["end"], self.tz), x["title"], x["location"], x["notes"]))
        for x in self.strays:
            out.append((*span(x["start"], x["end"], self.tz), x["title"], x["location"], x["notes"]))
        return out

    def said(self) -> dict[str, Any]:
        """What people can have said about it, part by part, in a form that is the same on every side."""
        there = self.spans()
        first = next(iter(there.values()), None)
        out: dict[str, Any] = {
            "title": squeeze(self.title)[:255],
            "location": squeeze(self.location)[:255],
            "notes": squeeze(self.notes),
            "time": (
                first,
                clocks(self.tz) if self.rule and len(self.start) > 10 else (),
                tuple(there) if self.rule else (),
            ),
        }
        for d, x in self.dates.items():
            if d not in there:
                continue
            if x is None:
                out[f"{d} gone"] = True
                continue
            if (when := span(x["start"], x["end"], self.tz)) != there[d]:
                out[f"{d} time"] = when
            for f in ("title", "location", "notes"):
                if (v := squeeze(x[f])[: 255 if f != "notes" else None]) != out[f]:
                    out[f"{d} {f}"] = v
        return out


def brief(e: Ev | None) -> str:
    if e is None:
        return "nothing"
    dates = {d: x and {k: v[:40] for k, v in x.items() if v != on_that(e, d)[k]} for d, x in e.dates.items()}
    return f"{e.title!r} {e.start} {e.end} {e.tz} {e.rule} at {e.location!r} notes {e.notes[:30]!r} {dates} {e.strays or ''}"  # noqa: E501


def on_that(e: Ev, d: str) -> dict[str, str]:
    """What the pattern says of a date."""
    start, end = on_date(e.start, e.end, d)
    return {"title": e.title, "location": e.location, "notes": e.notes, "start": start, "end": end}


def read_hub(store: Store, key: str) -> Ev | None:
    f = store.get("events", key)
    if f is None:
        return None
    second = f.get("second", ())
    e = Ev(key, f.get("title", ""), f.get("location", ""), f.get("notes", ""), f["start"] + "*" * ("start" in second),
           f["end"] + "*" * ("end" in second), f.get("tz") or HOME, f.get("rrule", ""))  # fmt: skip
    there = pattern(e.rule, e.start, e.tz) if e.rule else ()
    for d, o in store.overrides(key).items():
        if d not in there:
            continue  # docs/family.md: dormant
        if o.get("cancelled"):
            e.dates[d] = None
            continue
        x = on_that(e, d)
        x |= {k: o[k] for k in ("title", "location", "notes") if k in o}
        all_day = o.get("all_day", len(o.get("start") or o.get("end") or e.start) == 10)
        if o.get("start") or o.get("end") or all_day != (len(e.start) == 10):
            start = o.get("start") or x["start"]
            start = start[:10] if all_day else start if len(start) > 10 else start + "T00:00"
            same = all_day == (len(e.start) == 10)
            long = length(e.start, e.end) if same else DAY if all_day else timedelta(hours=1)
            end = o.get("end") or plus(start, long)
            if not all_day:
                start, end = start + "*" * ("start" in o.get("second", ())), end + "*" * ("end" in o.get("second", ()))
            x["start"], x["end"] = start, end
        e.dates[d] = x
    return e


_TAGS = re.compile(r"</?(?:b|i|u|br|p|div|span|html|head|body|meta|style|em|strong|a|ul|li)(?:\s[^<>]*)?/?>", re.I)


def plain(text: str) -> str:
    """HTML to what is read; runs of white space say nothing."""
    text = re.sub(r"<(head|style)>.*?</\1>", "", text, flags=re.S)
    text = re.sub(r"<br\s*/?>|</(?:p|div)>", "\n", re.sub(r"[\r\n]+", " ", text) if "</" in text else text)
    return html.unescape(_TAGS.sub("", text)).replace("\xa0", " ")


# Google


def google_local(when: dict[str, str], tz: str) -> str:
    if when.get("date"):
        return when["date"]
    at = datetime.fromisoformat(when["dateTime"])
    return in_zone(at if at.tzinfo else at.replace(tzinfo=ZoneInfo(when.get("timeZone") or HOME)), tz)


def read_google(g: FakeGoogle, only: str = "") -> dict[str, Ev]:
    cal = g.calendars["primary"].events
    singles: dict[str, list[dict[str, Any]]] = {}
    for r in cal.values():
        if r.get("recurringEventId") and (not only or r["recurringEventId"] == only):
            singles.setdefault(r["recurringEventId"], []).append(r)
    out = {}
    for i, m in cal.items() if not only else [(only, cal[only])] if only in cal else []:
        if m["status"] == "cancelled" or m.get("recurringEventId"):
            continue
        tz = m["start"].get("timeZone") or HOME
        rules = m.get("recurrence") or []
        rule = next((x[6:] for x in rules if x.startswith("RRULE:")), "")
        e = Ev(i, m.get("summary", ""), m.get("location", ""), plain(m.get("description", "")),
               google_local(m["start"], tz), google_local(m["end"], tz), tz, rule)  # fmt: skip
        out[i] = e
        if not rule:
            continue
        at = {a: d for d, (a, _) in e.spans().items()}
        for line in rules:
            if line.startswith("EXDATE"):
                zone = re.search(r"TZID=([^:;]+)", line)
                for v in line.partition(":")[2].split(","):
                    s = f"{v[:4]}-{v[4:6]}-{v[6:8]}" + (f"T{v[9:11]}:{v[11:13]}" if "T" in v else "")
                    a = absolute(s, "UTC" if v.endswith("Z") else zone[1] if zone else tz)
                    if a in at:
                        e.dates[at[a]] = None
        for r in singles.get(i, ()):
            o = r["originalStartTime"]
            d = at.get(o["date"] if o.get("date") else absolute(google_local(o, "UTC"), "UTC"))
            if r["status"] == "cancelled":
                if d:
                    e.dates[d] = None
                continue
            x = {
                "title": r.get("summary", ""),
                "location": r.get("location", ""),
                "notes": plain(r.get("description", "")),
                "start": google_local(r["start"], tz),
                "end": google_local(r["end"], tz),
            }
            if d:
                e.dates[d] = x
            elif (o.get("date") or google_local(o, tz))[:10] <= LAST.isoformat():  # as far as the pattern is followed
                e.strays.append(x)
    return out


# Outlook


def graph_rule(p: dict[str, Any], r: dict[str, Any], start: datetime) -> str:
    kind, days = p["type"], ",".join(DAYS[LONG_DAYS.index(d)] for d in p.get("daysOfWeek", ()))
    out = [f"INTERVAL={p['interval']}"]
    if kind == "daily":
        out.insert(0, "FREQ=DAILY")
    elif kind == "weekly":
        first = DAYS[LONG_DAYS.index(p.get("firstDayOfWeek", "sunday"))]
        out = ["FREQ=WEEKLY", *out, f"BYDAY={days}", f"WKST={first}"]
    else:
        out.insert(0, "FREQ=YEARLY" if kind.endswith("Yearly") else "FREQ=MONTHLY")
        if kind.endswith("Yearly"):
            out.append(f"BYMONTH={p['month']}")
        if kind.startswith("absolute"):  # the last day when the month is shorter
            d = p["dayOfMonth"]
            out.append(
                f"BYMONTHDAY={d}" if d < 29 else f"BYMONTHDAY={','.join(map(str, range(28, d + 1)))};BYSETPOS=-1"
            )
        else:
            nth = {"first": 1, "second": 2, "third": 3, "fourth": 4, "last": -1}[p.get("index", "first")]
            out.append(f"BYDAY={days};BYSETPOS={nth}")
    if r["type"] == "numbered":
        out.append(f"COUNT={r['numberOfOccurrences']}")
    elif r["type"] == "endDate":
        out.append(f"UNTIL={r['endDate'].replace('-', '')}")
    return ";".join(out)


def read_outlook(o: OutlookFake, only: str = "") -> dict[str, Ev]:
    out = {}
    for i, x in o.events.items() if not only else [(only, o.events[only])] if only in o.events else []:
        if x.calendar != "cal-main":
            continue
        all_day = x.data["isAllDay"]
        zone = TO_IANA[x.zone]

        def text(at: datetime, tz: str, day: bool, single: bool, to: str = HOME if all_day else zone) -> str:
            if day:
                return at.date().isoformat()
            shown = at.isoformat(timespec="minutes")
            return convert(settled(shown, tz) if single else shown, tz, to)

        start = x.start
        rule = graph_rule(x.recurrence["pattern"], x.recurrence["range"], start) if x.recurrence else ""
        e = Ev(i, x.data["subject"], x.data["location"]["displayName"], plain(x.data["body"]["content"]),
               text(start, zone, all_day, not rule), text(x.end, zone, all_day, not rule), HOME if all_day else zone, rule,  # noqa: E501
               first_counts=False)  # fmt: skip
        out[i] = e
        there = e.spans()
        for d in x.cancelled:
            if d.isoformat() in there:
                e.dates[d.isoformat()] = None
        for d, s in x.singles.items():
            day = s.own.get("isAllDay", all_day)
            y = {
                "title": s.own.get("subject", x.data["subject"]),
                "location": s.own.get("location", x.data["location"])["displayName"],
                "notes": plain(s.own.get("body", x.data["body"])["content"]),
                "start": text(s.start, TO_IANA[s.zone], day, True),
                "end": text(s.end, TO_IANA[s.zone], day, True),
            }
            if d.isoformat() in there:
                e.dates[d.isoformat()] = y
            elif d <= LAST:
                e.strays.append(y)
    return out


# Apple: the text of a file, read and written as an app of its own would


def _unescape(v: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], v)


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _components(text: str) -> list[dict[str, list[tuple[str, str]]]]:
    """The VEVENTs: name → [(parameters, value)], without what is nested in them."""
    out, now, deep = [], None, 0
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        if line == "BEGIN:VEVENT":
            now, deep = {}, 0
        elif line == "END:VEVENT":
            out.append(now)
            now = None
        elif line.startswith("BEGIN:"):
            deep += 1
        elif line.startswith("END:"):
            deep -= 1
        elif now is not None and not deep:
            m = re.match(r'([A-Za-z0-9-]+)((?:;[^=:;]+=(?:"[^"]*"|[^";:]*))*):(.*)$', line, re.S)
            assert m, line
            now.setdefault(m[1].upper(), []).append((m[2], m[3]))
    return out  # type: ignore[return-value]


def _ics_when(props: str, v: str) -> tuple[str, str]:
    if "T" not in v:
        return f"{v[:4]}-{v[4:6]}-{v[6:8]}", ""
    zone = re.search(r'TZID=(?:"([^"]+)|([^";:]+))', props)
    zone = zone and [zone[0], zone[1] or zone[2]]
    tz = "UTC" if v.endswith("Z") else iana(zone[1]) if zone else HOME
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}T{v[9:11]}:{v[11:13]}", tz


def read_ics(i: str, text: str) -> Ev:
    all_ = _components(text)
    m = next(c for c in all_ if "RECURRENCE-ID" not in c)

    def texts(c: dict[str, Any]) -> tuple[str, ...]:
        return tuple(_unescape(c.get(n, [("", "")])[0][1]) for n in ("SUMMARY", "LOCATION", "DESCRIPTION"))

    def minutes(c: dict[str, Any]) -> int:
        m = re.fullmatch(
            r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:0+S)?)?", c.get("DURATION", [("", "P0D")])[0][1]
        )
        assert m, text
        w, d, h, n = (int(x or 0) for x in m.groups())
        return ((w * 7 + d) * 24 + h) * 60 + n

    def when(c: dict[str, Any], name: str, tz: str) -> str:
        if name == "DTEND" and name not in c:  # it ends when it starts, or with its day (RFC 5545, 3.6.1)
            at, n = when(c, "DTSTART", tz), minutes(c)
            if len(at) == 10:
                return (date.fromisoformat(at) + (timedelta(minutes=n) or DAY)).isoformat()
            if "RRULE" in c:
                return plus(at, timedelta(minutes=n))
            return in_zone(datetime.fromtimestamp((absolute(at, tz) + n) * 60, UTC), tz)
        at, zone = _ics_when(*c[name][0])
        return convert(at if "RRULE" in c else settled(at, zone), zone, tz) if zone else at

    start, tz = _ics_when(*m["DTSTART"][0])
    tz = tz or HOME
    start = start if "RRULE" in m or len(start) == 10 else settled(start, tz)
    e = Ev(i, *texts(m), start, when(m, "DTEND", tz), tz, m["RRULE"][0][1] if "RRULE" in m else "",
           way=f"exact {minutes(m)}" if "DURATION" in m and len(start) > 10 else "exact")  # fmt: skip
    if not e.rule:
        assert len(all_) == 1, text
        return e
    there = pattern(e.rule, e.start, e.tz)
    for props, values in m.get("EXDATE", ()):
        for v in values.split(","):
            at, zone = _ics_when(props, v)
            at = convert(at, zone, tz) if zone else at
            if clean(at)[10:] == clean(start)[10:] and at[:10] in there:
                e.dates[at[:10]] = None
    for c in all_:
        if c is m:
            continue
        at, zone = _ics_when(*c["RECURRENCE-ID"][0])
        d = convert(at, zone, tz) if zone else at
        t = texts(c)
        x = {
            "title": t[0],
            "location": t[1],
            "notes": t[2],
            "start": when(c, "DTSTART", tz),
            "end": when(c, "DTEND", tz),
        }
        if clean(d)[10:] == clean(start)[10:] and d[:10] in there:
            e.dates[d[:10]] = x
        elif d[:10] <= LAST.isoformat():
            e.strays.append(x)
    return e


_ONCE = {"UID", "DTSTAMP", "DTSTART", "DTEND", "DURATION", "RECURRENCE-ID", "CREATED", "LAST-MODIFIED", "SUMMARY",
         "DESCRIPTION", "LOCATION", "SEQUENCE", "STATUS", "TRANSP", "CLASS", "ORGANIZER", "PRIORITY", "URL", "GEO",
         "RRULE"}  # fmt: skip
_PARTS = {"FREQ": r"DAILY|WEEKLY|MONTHLY|YEARLY", "UNTIL": r"\d{8}(T\d{6}Z?)?", "COUNT": r"[1-9]\d*",
          "INTERVAL": r"[1-9]\d*", "WKST": r"MO|TU|WE|TH|FR|SA|SU", "BYMONTH": r"(1[0-2]|[1-9])(,(1[0-2]|[1-9]))*",
          "BYDAY": r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)(,([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU))*",
          "BYMONTHDAY": r"[+-]?[1-9]\d?(,[+-]?[1-9]\d?)*", "BYSETPOS": r"[+-]?[1-9]\d*(,[+-]?[1-9]\d*)*",
          "BYYEARDAY": r"[+-]?[1-9]\d*(,[+-]?[1-9]\d*)*", "BYWEEKNO": r"[+-]?[1-9]\d?(,[+-]?[1-9]\d?)*"}  # fmt: skip


def invalid(text: str) -> Counter[str]:
    """What RFC 5545 (and RFC 4791, 4.1: one event to a file) says must not be in a file with an event, in words
    without its values. What it only says should not be is left out: long lines, a start that its rule is not on."""
    out: Counter[str] = Counter()
    if not text:
        return out
    if re.search(r"(?<!\r)\n|\r(?!\n)", text):
        out["a line does not end with CRLF (3.1)"] += 1
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        out["a control character (3.1)"] += 1
    root: tuple[str, list[Any], list[Any]] = ("", [], [])
    stack, zones = [root], Counter[str]()
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines() if text.endswith("\n") else [""]:
        m = re.fullmatch(
            r"([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:\"[^\"]*\"|[^\";:,]*)(?:,(?:\"[^\"]*\"|[^\";:,]*))*)*):(.*)", line
        )
        if not m:
            out["a line that is no property (3.1)"] += 1
            continue
        name, value = m[1].upper(), m[3]
        given = [x.partition("=") for x in re.findall(r';((?:"[^"]*"|[^";])+)', m[2])]
        params = {k.upper(): v.strip('"') for k, _, v in given}
        if name == "BEGIN":
            new: tuple[str, list[Any], list[Any]] = (value.upper(), [], [])
            stack[-1][2].append(new)
            stack.append(new)
        elif name == "END":
            if len(stack) == 1 or stack.pop()[0] != value.upper():
                out["BEGIN and END do not match (3.4)"] += 1
                return out
        else:
            stack[-1][1].append((name, params, value))
    if len(stack) != 1 or root[1] or [c[0] for c in root[2]] != ["VCALENDAR"]:
        out["not one VCALENDAR (3.4)"] += 1
        return out
    _, props, parts = root[2][0]
    for name in ("VERSION", "PRODID"):
        if sum(p[0] == name for p in props) != 1:
            out[f"not one {name} (3.6)"] += 1
    if any(p[0] == "METHOD" for p in props):
        out["METHOD in a file of a calendar (RFC 4791, 4.1)"] += 1
    for kind, own, inner in parts:
        if kind != "VTIMEZONE":
            continue
        zones.update([p[2] for p in own if p[0] == "TZID"] or [""])
        good = bool(inner) and all(
            c[0] in ("STANDARD", "DAYLIGHT")
            and [len([p for p in c[1] if p[0] == n]) for n in ("DTSTART", "TZOFFSETTO", "TZOFFSETFROM")] == [1, 1, 1]
            and all(re.fullmatch(r"\d{8}T\d{6}", p[2]) and "TZID" not in p[1] for p in c[1] if p[0] == "DTSTART")
            and all(re.fullmatch(r"[+-]\d{4}(\d\d)?", p[2]) for p in c[1] if p[0].startswith("TZOFFSET"))
            for c in inner
        )
        out["a VTIMEZONE that says too little (3.6.5)"] += not good
    out["a zone is defined twice, or without a name (3.6.5)"] += any(n > 1 or not z for z, n in zones.items())
    events = [c for c in parts if c[0] == "VEVENT"]
    if not events:
        out["no event"] += 1
    out["events with other UIDs (RFC 4791, 4.1)"] += len({p[2] for c in events for p in c[1] if p[0] == "UID"}) > 1
    main = next((c for c in events if all(p[0] != "RECURRENCE-ID" for p in c[1])), None)
    first = next((_kind(p) for p in main[1] if p[0] == "DTSTART"), "") if main else ""
    ids = Counter(_ics_when(";TZID=" + p[1].get("TZID", ""), p[2]) for c in events for p in c[1]
                  if p[0] == "RECURRENCE-ID" and _kind(p))  # fmt: skip
    out["one date twice (3.8.4.4)"] += any(n > 1 for n in ids.values())
    out["the event itself twice"] += sum(all(p[0] != "RECURRENCE-ID" for p in c[1]) for c in events) > 1
    for _, own, _ in events:
        n = Counter(p[0] for p in own)
        got = {p[0]: p for p in own}
        for name in _ONCE:
            out[f"{name} twice (3.6.1)"] += n[name] > 1
        for name in ("UID", "DTSTAMP", "DTSTART"):
            out[f"no {name} (3.6.1)"] += not n[name]
        out["DTEND and DURATION (3.6.1)"] += bool(n["DTEND"] and n["DURATION"])
        for p in own:
            name, params, value = p
            if name in ("SUMMARY", "DESCRIPTION", "LOCATION", "UID"):
                rest = re.sub(r"\\[\\;,nN]", "", value)
                out[f"{name}: a character that is not escaped (3.3.11)"] += bool(re.search(r"[\\;,]", rest))
            elif name in ("DTSTAMP", "CREATED", "LAST-MODIFIED"):
                out[f"{name} is not in UTC (3.8.7)"] += not re.fullmatch(r"\d{8}T\d{6}Z", value)
            elif name == "SEQUENCE":
                out["SEQUENCE is no number (3.8.7.4)"] += not value.isdigit()
            elif name in ("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE"):
                kind = _kind(p)
                if "TZID" in params and not params["TZID"]:
                    out[f"{name}: TZID is empty (3.2.19)"] += 1
                elif not kind:
                    out[f"{name}: not a time as it is said to be (3.3.4, 3.3.5)"] += 1
                elif "TZID" in params and params["TZID"] not in zones:
                    out[f"{name}: its zone is not in the file (3.2.19)"] += 1
                if name in ("RECURRENCE-ID", "EXDATE") and kind and first and (kind == "date") != (first == "date"):
                    out[f"{name}: a date and a time (3.8.4.4)"] += 1
        a, b = got.get("DTSTART"), got.get("DTEND")
        if a and b and (ka := _kind(a)) and (kb := _kind(b)):
            if (ka == "date") != (kb == "date"):
                out["DTEND: a date and a time (3.8.2.2)"] += 1
            elif (ka == "local") != (kb == "local"):
                out["DTEND: one of the two has no zone (3.8.2.2)"] += 1
            else:
                known = all(p[1].get("TZID", "UTC") for p in (a, b))
                out["DTEND is not later than DTSTART (3.8.2.2)"] += known and _instant(b) <= _instant(a)
        if rule := got.get("RRULE"):
            said = [x.partition("=")[::2] for x in rule[2].split(";")]
            r = dict(said)
            bad = len(r) != len(said) or "FREQ" not in r or {"UNTIL", "COUNT"} <= r.keys()
            bad = bad or any(k not in _PARTS or not re.fullmatch(_PARTS[k], v) for k, v in said)
            bad = bad or ("BYSETPOS" in r and not any(k.startswith("BY") and k != "BYSETPOS" for k in r))
            bad = bad or (bool(re.search(r"\d", r.get("BYDAY", ""))) and r["FREQ"] not in ("MONTHLY", "YEARLY"))
            out["RRULE: not a rule (3.3.10)"] += bad
            if a and "UNTIL" in r and (k := _kind(a)):
                form = {"date": r"\d{8}", "local": r"\d{8}T\d{6}"}.get(k, r"\d{8}T\d{6}Z")
                out["RRULE: UNTIL is not as the start is (3.3.10)"] += not re.fullmatch(form, r["UNTIL"])
    return +out


def _kind(p: tuple[str, dict[str, str], str]) -> str:
    """Of a time: "date", "utc", "zone" or "local". Empty: it is none of them."""
    _, params, value = p
    as_, kinds = params.get("VALUE", "DATE-TIME"), set()
    for v in value.split(","):
        try:
            datetime.strptime(v.removesuffix("Z"), "%Y%m%dT%H%M%S" if "T" in v else "%Y%m%d")
        except ValueError:
            return ""
        z, zone = v.endswith("Z"), "TZID" in params
        good = not (z and zone) if "T" in v else not (z or zone)
        if not good or as_ != ("DATE-TIME" if "T" in v else "DATE"):
            return ""
        kinds.add("date" if "T" not in v else "utc" if z else "zone" if zone else "local")
    return kinds.pop() if len(kinds) == 1 else ""


def _instant(p: tuple[str, dict[str, str], str]) -> datetime:
    """A time that comes twice is the first (3.3.5)."""
    v, zone = p[2], p[1].get("TZID", "")
    at = datetime.strptime(v.removesuffix("Z"), "%Y%m%dT%H%M%S" if "T" in v else "%Y%m%d")
    try:
        return at.replace(tzinfo=ZoneInfo(zone) if zone else UTC).astimezone(UTC)
    except (ValueError, KeyError, OSError):  # a zone by a name of its own, or an empty one
        return at.replace(tzinfo=UTC)


def write_ics(e: Ev, uid: str, now: float, extra: str = "", zone: str = "") -> str:
    """`zone`: what the app calls the event's zone, and then it says in the file what that is, too. "Z": no zone, but
    the moment in UTC."""
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")

    def when(name: str, at: str) -> str:
        if "*" in at or ((e.tz == "UTC" or zone == "Z") and len(at) > 10):  # a zone's name does not tell which of two
            return f"{name}:{convert(at, e.tz, 'UTC').replace('-', '').replace(':', '')}00Z"
        v = at.replace("-", "").replace(":", "")
        return f"{name};VALUE=DATE:{v}" if len(at) == 10 else f"{name};TZID={called}:{v}00"

    called = f'"{zone}"' if re.search("[:;,]", zone) else zone or e.tz

    def event(x: dict[str, str], more: list[str]) -> list[str]:
        out = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", f"LAST-MODIFIED:{stamp}", *more]
        out += [when("DTSTART", x["start"]), when("DTEND", x["end"]), f"SUMMARY:{_escape(x['title'])}"]
        out += [f"LOCATION:{_escape(x['location'])}"] if x["location"] else []
        out += [f"DESCRIPTION:{_escape(x['notes'])}"] if x["notes"] else []
        return [*out, *([extra] if extra else []), "END:VEVENT"]

    start, end = (clean(e.start), clean(e.end)) if e.rule else (e.start, e.end)
    whole = {"title": e.title, "location": e.location, "notes": e.notes, "start": start, "end": end}
    more = [f"RRULE:{e.rule}"] if e.rule else []
    more += [when("EXDATE", d + clean(e.start)[10:]) for d, x in sorted(e.dates.items()) if x is None]
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Apple Inc.//macOS 15.0//EN"]
    out += vtimezone(zone) if zone and zone != "Z" else []
    out += event(whole, more)
    for d, x in sorted(e.dates.items()):
        if x is not None:
            out += event(x, [when("RECURRENCE-ID", d + clean(e.start)[10:])])
    return "\r\n".join([*out, "END:VCALENDAR", ""])


# -- making things up --------------------------------------------------------------------------------------------------

WORDS = ("Football", "Dentist", "Tannlege æøå", "Party 🎉👩‍👩‍👧", "Dinner; at 6, bring cake", "Swimming\\pool", "a < b & c",  # noqa: E501
         "e\u0301te\u0301", "50% \"off\"", "<b>bold</b> &amp; co", "Møte: del 2")  # fmt: skip


class Maker:
    def __init__(self, r: random.Random, gaps: bool = True) -> None:
        self.r, self.gaps = r, gaps

    def words(self) -> str:
        return f"{self.r.choice(WORDS)} {self.r.randrange(10000)}"

    def notes(self) -> str:
        x = self.r.random()
        if x < 0.15:
            return ""
        if x < 0.45:
            return f"First {self.words()}\nsecond, line\n\nlast {self.r.randrange(1000)}"
        if x < 0.5:
            return f"Long {self.r.randrange(1000)} " + "lorem ipsum æ " * self.r.choice((100, 250))
        return self.words()

    def day(self) -> date:
        x = self.r.random()
        if self.gaps and x < 0.04:
            return self.r.choice(NIGHTS)
        if x < 0.15:
            return date(2027, 3, 24) + timedelta(days=self.r.randrange(8))
        if x < 0.3:
            return date(2027, 10, 27) + timedelta(days=self.r.randrange(8))
        if x < 0.4:
            return date(2027, 12, 29) + timedelta(days=self.r.randrange(6))
        if x < 0.45:
            return date(2028, 2, 27) + timedelta(days=self.r.randrange(4))
        return date(2027, 1, 4) + timedelta(days=self.r.randrange(300))

    def span(self, day: date | None = None, all_day: bool | None = None) -> tuple[str, str]:
        while True:
            out = self._span(day, all_day)
            if not self.gaps and len(out[0]) > 10 and any(risky(x) for x in out):
                continue
            start, end = (  # the second of the two, said so
                x + "*" * (self.r.random() < 0.4) if self.gaps and any(twice(x, z) for z in ZONES) else x for x in out
            )
            return start, end

    def _span(self, day: date | None, all_day: bool | None) -> tuple[str, str]:
        day = day or self.day()
        if all_day is None:
            all_day = self.r.random() < 0.2
        if all_day:
            return day.isoformat(), (day + timedelta(days=self.r.choice((1, 1, 1, 2, 3)))).isoformat()
        hour = self.r.choice((0, 1, 2, 3, 7, 9, 12, 16, 17, 18, 20, 23))
        if self.gaps and day in NIGHTS:
            hour = self.r.choice((0, 1, 1, 2, 2, 2, 3, hour))
        start = f"{day}T{hour:02}:{self.r.choice((0, 0, 15, 30)):02}"
        return start, plus(start, timedelta(minutes=self.r.choice((0, 15, 30, 60, 60, 90, 120, 600))))

    def rule(self, start: str) -> str:
        """One the first date is on, as the apps make them."""
        d = date.fromisoformat(start[:10])
        me, nth = DAYS[d.weekday()], (d.day - 1) // 7 + 1
        last = (d + timedelta(days=7)).month != d.month
        both = ",".join(DAYS[x] for x in sorted({d.weekday(), self.r.randrange(7), self.r.randrange(7)}))
        rules = ["FREQ=WEEKLY", "FREQ=WEEKLY", f"FREQ=WEEKLY;BYDAY={both}", f"FREQ=WEEKLY;INTERVAL=2;BYDAY={both}",
                 f"FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY={both}", "FREQ=DAILY", "FREQ=DAILY;INTERVAL=3",
                 "FREQ=MONTHLY", "FREQ=YEARLY", f"FREQ=MONTHLY;INTERVAL=2;BYDAY={-1 if last else nth}{me}",
                 f"FREQ=MONTHLY;BYDAY={-1 if last else nth}{me}",
                 f"FREQ=YEARLY;BYMONTH={d.month};BYDAY={-1 if last else nth}{me}"]  # fmt: skip
        if d.weekday() < 5:
            rules.append("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")
        if (d + DAY).day == 1:
            rules.append("FREQ=MONTHLY;BYMONTHDAY=-1")
        if self.r.random() < 0.05:  # Outlook has no form for it
            rules = [f"FREQ=MONTHLY;BYMONTHDAY={','.join(map(str, sorted({d.day, 1 + d.day % 28})))}"]
        out, x = self.r.choice(rules), self.r.random()
        if x < 0.3:
            out += f";COUNT={self.r.choice((2, 5, 10, 20))}"
        elif x < 0.5:
            end = d + timedelta(days=self.r.choice((20, 60, 200, 400)))
            out += f";UNTIL={end:%Y%m%d}" + ("" if len(start) == 10 else "T")
        return out

    def ends(self, rule: str, days: list[str], own: list[str]) -> tuple[str, str]:
        """The same rule with another last day: for good, or until some date. Often one that has something of its own is
        just left out by that. Also that day, "" for none."""
        rule, r = re.sub(r";?(UNTIL|COUNT)=[^;]*", "", rule), self.r
        if len(days) < 2 or r.random() < 0.45:
            return rule, ""
        own = [d for d in own if d > days[0]]
        last = r.choice(days[:12])
        if own and r.random() < 0.6:
            last = max(days[0], (date.fromisoformat(r.choice(own)) - DAY).isoformat())
        return f"{rule};UNTIL={last.replace('-', '')}T", last

    def rfc(self, rule: str, start: str, tz: str) -> str:
        """UNTIL as the other apps write it: the last second of the day, in UTC."""
        m = re.search(r"UNTIL=(\d{8})(T\w*)?", rule)
        if not m:
            return rule
        if len(start) == 10:
            return rule.replace(m[0], f"UNTIL={m[1]}")
        end = datetime.strptime(m[1] + "235959", "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)
        return rule.replace(m[0], f"UNTIL={end:%Y%m%dT%H%M%SZ}")

    def graph(self, start: str) -> dict[str, Any]:
        d = date.fromisoformat(start[:10])
        me, nth = LONG_DAYS[d.weekday()], (d.day - 1) // 7
        last = (d + timedelta(days=7)).month != d.month
        index = "last" if last else ("first", "second", "third", "fourth")[nth]
        days = [LONG_DAYS[x] for x in sorted({d.weekday(), self.r.randrange(7)})]
        first = {"firstDayOfWeek": self.r.choice(("sunday", "monday"))}
        p = self.r.choice((
            {"type": "daily", "interval": self.r.choice((1, 2, 5))},
            {"type": "weekly", "interval": 1, "daysOfWeek": [me], **first},
            {"type": "weekly", "interval": self.r.choice((1, 2, 3)), "daysOfWeek": days, **first},
            {"type": "absoluteMonthly", "interval": self.r.choice((1, 3)), "dayOfMonth": d.day},
            {"type": "relativeMonthly", "interval": 1, "daysOfWeek": [me], "index": index},
            {"type": "absoluteYearly", "interval": 1, "dayOfMonth": d.day, "month": d.month},
            {"type": "relativeYearly", "interval": 1, "daysOfWeek": [me], "index": index, "month": d.month},
        ))  # fmt: skip
        x = self.r.random()
        span: dict[str, Any] = {"type": "noEnd", "startDate": start[:10]}
        if x < 0.3:
            span |= {"type": "numbered", "numberOfOccurrences": self.r.choice((2, 5, 12))}
        elif x < 0.5:
            span |= {"type": "endDate", "endDate": (d + timedelta(days=self.r.choice((30, 100, 400)))).isoformat()}
        return {"pattern": p, "range": span}


# -- the people --------------------------------------------------------------------------------------------------------


class Wall:
    """A page of ours: it edits what it last saw, keeps edits until they are answered, and sends some of them twice."""

    def __init__(self, house: House, name: str) -> None:
        self.h, self.name, self.n = house, name, 0
        self.away = False
        self.outbox: list[dict[str, Any]] = []
        self.sent: list[tuple[dict[str, Any], dict[str, Any]]] = []
        self.gone: list[tuple[str, dict[str, Any]]] = []
        self.look()

    def look(self) -> None:
        store = self.h.store
        self.base = store.rev
        self.events = store.all("events")
        self.h.called |= {k: m[0] for k, f in self.events.items() if (m := re.match(r"#\d+", f.get("title", "")))}
        self.overrides = {k: store.overrides(k) for k, f in self.events.items() if f.get("rrule")}

    def seen(self, key: str) -> Ev | None:
        """An event as this page has it."""
        page = SimpleNamespace(get=lambda _, k: self.events.get(k), overrides=lambda k: self.overrides.get(k, {}))
        return read_hub(page, key)  # type: ignore[arg-type]

    def put(self, op: dict[str, Any]) -> None:
        self.n += 1
        self.outbox.append({"id": f"{self.name}-{self.n}", "base": self.base, **op})
        if not self.away:
            self.flush()

    def everyday(self) -> None:
        """What people do all the time, and changes little or nothing: an event is opened and saved as it is, or with
        one thing changed and all the rest said again, or a series without an end is given to another every month."""
        h, r, m = self.h, self.h.r, self.h.maker
        key = r.choice(sorted(self.events, key=lambda k: (self.events[k].get("title", ""), self.events[k]["start"], k)))
        e, f, x = self.seen(key), self.events[key], r.random()
        assert e
        days = [d for d in list(e.spans())[:40] if e.dates.get(d, 1) is not None] if e.rule else []
        today = datetime.fromtimestamp(h.now, UTC).date().isoformat()
        if x < 0.14:
            endless = r"FREQ=(?!.*(COUNT|UNTIL))"
            loose = [k for k in self.events if re.search(endless, self.events[k].get("rrule") or "")]
            return self.again_and_again(r.choice(sorted(loose))) if loose and not self.away else None
        past = [d for d in days or [e.start[:10]] if d < today]
        if x < 0.24 and past:
            h.counts["everyday: a date that is past"] += 1
            d = r.choice(past)
            put = {"cancelled": True} if r.random() < 0.3 and days else {r.choice(("location", "notes")): m.words()}
            return self.put({"coll": "overrides", "key": f"{key}@{d}", "set": put} if days else
                            {"coll": "events", "key": key, "set": put})  # fmt: skip
        day = r.choice(days) if days else ""
        one = e.dates.get(day) or on_that(e, day) if day else {k: getattr(e, k) for k in (*TEXTS, "start", "end")}
        a, b = (v if isinstance(v, str) else clean(in_zone(datetime.fromtimestamp(v * 60, UTC), HOME))
                for v in span(one["start"], one["end"], e.tz))  # fmt: skip
        if b < a:  # over the second of two times: a page cannot say that
            return None
        if x < 0.34 and len(e.start) > 10:  # on a journey: the same moment by the clocks there
            return self.journey(key, e)
        put = {"start": a, "end": b, "all_day": len(a) == 10}
        if r.random() < 0.7:
            put |= {k: one[k] for k in TEXTS}
        what = "nothing"
        if (y := r.random()) < 0.2:
            what = "title"
            put["title"] = f"{e.mark} {m.words()}"
        elif y < 0.35 and len(a) > 10:  # longer, or it begins earlier; of the other end nothing is said, or the same
            what = "one end"
            end, by = r.random() < 0.6, timedelta(minutes=r.choice((15, 30, 60)))
            put["end" if end else "start"] = new = plus(b, by) if end else plus(a, -by)
            if r.random() < 0.5:
                del put["start" if end else "end"]
            if risky(new) or risky(a) or risky(b):
                return None
        h.counts[f"everyday: saved here, {what} changed"] += 1
        h.counts["  of these in another zone than the home's"] += f.get("tz") not in (None, "", HOME)
        if not day:
            return self.put({"coll": "events", "key": key, "set": put})
        if (y := r.random()) < 0.55:
            return self.put({"coll": "overrides", "key": f"{key}@{day}", "set": put})
        if y < 0.8 and day not in e.dates:
            return self.put({"coll": "events", "key": key, "occurrence": day, "set": put})
        if day == next(iter(e.spans())):
            return self.put({"coll": "events", "key": key, "set": put | {"rrule": f["rrule"]} if y < 0.9 else put})
        put |= {"title": f"{h.mark()} {m.words()}"}
        put.setdefault("start", a)
        put.setdefault("end", b)
        return self.put({"coll": "events", "key": key, "split": day, "to": f"{self.name}.{h.marks}", "set": put})

    def journey(self, key: str, e: Ev) -> None:
        tz = self.h.r.choice([z for z in HOMES if z != e.tz])
        start, end = (convert(settled(v, e.tz), e.tz, tz) for v in (e.start, e.end))
        if "*" in start + end or (e.rule and start[:10] != e.start[:10]) or any(risky(v) for v in (e.start, e.end)):
            return
        self.h.counts["everyday: the same moment in another zone, here"] += 1
        self.put({"coll": "events", "key": key, "set": {"start": start, "end": end, "tz": tz, "all_day": False}})

    def again_and_again(self, key: str) -> None:
        """A series that has no end: this and all later dates, and of these again, two to four times in a row."""
        h, r = self.h, self.h.r
        for _ in range(r.choice((2, 3, 4))):
            e = self.seen(key) if key in self.events else None
            days = [d for d in list(e.spans())[1:25] if d not in e.dates] if e and e.rule else []
            if not e or not days:
                return
            d, put = r.choice(days), {"title": f"{h.mark()} {h.maker.words()}"}
            if r.random() < 0.5 and len(e.start) > 10:  # and at another time
                start = convert(on_date(e.start, e.end, d)[0], e.tz, HOME)[:11] + "18:30"
                put |= {"start": start} if convert(start, HOME, e.tz)[:10] == d else {}
            h.counts["everyday: this and later, one of several in a row, here"] += 1
            to = f"{self.name}.{h.marks}"
            self.put({"coll": "events", "key": key, "split": d, "to": to, "set": put})
            if self.outbox:
                return
            self.look()
            key = to

    def edit(self) -> None:
        r = self.h.r
        if r.random() < 0.06:
            self.away = not self.away
        if not self.away and r.random() < 0.8 and not self.outbox:
            self.look()
        if self.h.daily and self.events and r.random() < self.h.daily:
            self.everyday()
            if not self.away:
                self.flush()
            return
        if op := self.make():
            put = op.get("set", {})
            f = self.events.get(op["key"], {}) if op["coll"] == "events" else {}
            again = [k for k in ("start", "end") if "*" in (put.get(k) or "")]
            for k in again:
                put[k] = clean(put[k])
            if again and not put.get("rrule", f.get("rrule")):  # a series has none, a date of it can
                put["second"] = again
            self.n += 1
            self.outbox.append({"id": f"{self.name}-{self.n}", "base": self.base, **op})
        if not self.away:
            self.flush()

    def flush(self) -> None:
        r = self.h.r
        if self.sent and r.random() < 0.1:  # sent again, long after
            op, first = r.choice(self.sent[-20:])
            rev = self.h.store.rev
            (again,) = self.h.store.apply(self.name, [copy.deepcopy(op)], tz=HOME)
            if again != first or self.h.store.rev != rev:
                raise Broken("repeat", f"an edit sent twice did something: {op} {first} {again}")
        while self.outbox:
            op = self.outbox[0]
            answer = self.h.said_here(self.name, op)
            if r.random() < 0.05:  # the answer was lost: it stays, and goes again next time
                return
            self.outbox.pop(0)
            self.sent.append((op, answer))

    def make(self) -> dict[str, Any] | None:
        h, r, m = self.h, self.h.r, self.h.maker
        x, events = r.random(), self.events
        if not events or x < h.birth(len(events)):
            start, end = m.span()
            tz = r.choice(ZONES)
            put = {"title": f"{h.mark()} {m.words()}", "start": start, "end": end, "notes": m.notes(), "tz": tz}
            if len(start) == 10:
                del put["tz"]
            if r.random() < 0.5:
                put["location"] = m.words()
            if r.random() < 0.5:
                put["people"] = r.sample(FOLK, r.randint(1, 2))
            if r.random() < 0.55:
                put["rrule"] = m.rfc(m.rule(start), start, tz)
            return {"coll": "events", "key": f"{self.name}.{h.marks}", "set": put}
        if x < 0.3 and self.gone and r.random() < 0.2:  # undo
            key, f = self.gone.pop()
            return {"coll": "events", "key": key, "set": {"title": f["title"]}}
        key = r.choice(sorted(events, key=lambda k: (events[k].get("title", ""), events[k]["start"], k)))
        f = events[key]
        op: dict[str, Any] = {"coll": "events", "key": key}
        if x < h.death(len(events)):
            self.gone.append((key, f))
            return op | {"delete": True}
        mark = re.match(r"#\d+", f.get("title", ""))
        title = f"{mark[0] if mark else '?'} {m.words()}"
        tz = f.get("tz") or HOME
        if f.get("rrule") and x < 0.72:
            days = pattern(f["rrule"], f["start"], tz)[:40]
            d = r.choice(days)
            one = {"coll": "overrides", "key": f"{key}@{d}"}
            y = r.random()
            if y < 0.2:
                return one | {"set": {"cancelled": True}}
            if y < 0.3 and (own := sorted(self.overrides.get(key, {}).keys() & {*days})):  # one that can be seen
                return one | {"key": f"{key}@{r.choice(own)}", "delete": True}
            if y < 0.4 and len(days) > 1:
                later = {"start": d + f["start"][10:]} if r.random() < 0.3 else {}
                if later and len(f["start"]) > 10:
                    later = {"start": convert(d + f["start"][10:], tz, HOME)[:11] + "18:30"}
                    later["start"] = later["start"] if convert(later["start"], HOME, tz)[:10] == d else ""
                later = {k: v for k, v in later.items() if v}
                put = {"title": f"{h.mark()} {m.words()}", **later}
                return op | {
                    "split": r.choice(days[1:]) if not later else d,
                    "to": f"{self.name}.{h.marks}",
                    "set": put,
                }
            if y < 0.45 and len(days) > 1:
                return op | {"split": r.choice(days[1:]), "delete": True}
            if y < 0.55:  # all dates, said from one
                start, end = m.span(
                    date.fromisoformat(d) + timedelta(days=r.choice((0, 0, 0, 1, -1))), len(f["start"]) == 10
                )
                if not m.gaps and len(start) > 10:  # the first date moves as far as this one
                    by = datetime.fromisoformat(start) - datetime.fromisoformat(on_date(f["start"], f["end"], d)[0])
                    ends = plus(f["start"], by), plus(f["start"], by + length(start, end))
                    if any(risky(x) for x in ends):
                        return None
                return op | {"occurrence": d, "set": {"start": start, "end": end}}
            put = {}
            if r.random() < 0.5:
                near = date.fromisoformat(d) + timedelta(days=r.choice((0, 0, 0, 1, -1, 3)))
                put["start"], put["end"] = m.span(near, len(f["start"]) == 10 if r.random() < 0.95 else None)
            if r.random() < 0.4 or not put:
                put["title"] = title
            if r.random() < 0.2:
                put["location"] = m.words()
            if r.random() < 0.2:
                put["notes"] = m.notes()
            return one | {"set": put}
        put = {}
        if f.get("rrule") and r.random() < 0.08:  # only another last day
            days, own = pattern(f["rrule"], f["start"], tz), sorted(self.overrides.get(key, {}))
            put["rrule"] = m.rfc(m.ends(f["rrule"], list(days), own)[0], f["start"], tz)
            return op | {"set": put}
        if r.random() < 0.4:
            put["title"] = title
        if r.random() < 0.25:
            put["location"] = r.choice(("", m.words()))
        if r.random() < 0.25:
            put["notes"] = m.notes()
        if r.random() < 0.3 or not put:
            put["start"], put["end"] = m.span()
        if r.random() < 0.1:
            put["people"] = r.sample(FOLK, r.randint(0, 2))
        if "start" in put:
            put["all_day"] = len(put["start"]) == 10
            if r.random() < 0.3 and not put["all_day"]:
                put["tz"] = r.choice(ZONES)
            if f.get("rrule") or r.random() < 0.3:
                put["rrule"] = (
                    "" if r.random() < 0.2 else m.rfc(m.rule(put["start"]), put["start"], put.get("tz") or HOME)
                )
        return op | {"set": put}


class There:
    """Somebody in a service's own app. `one` reads an event, `all` all of them; the rest does something to one."""

    name = ""

    def __init__(self, house: House) -> None:
        self.h, self.r, self.m = house, house.r, house.maker
        self.trash: list[tuple[str, Any]] = []
        self.bared: dict[str, Any] = {}  # event, by its mark: what it had there when a delete of ours took it away
        self.worn: dict[str, Any] = {}  # each event a person did something to there: its `more` then
        self.rested: dict[str, Any] = {}  # and what of that was so when all was last at rest: the program has read it
        # Event, by its mark, that "this and all later dates" here made of one that is there: which, and what that had
        self.passed: dict[str, tuple[str, Any, bool]] = {}
        self.ours: dict[str, int] = {}  # deleted there by the program, and when: what `trash` has of it is that

    def everyday(self, events: dict[str, Ev]) -> None:
        """The same as on the wall: saved as it is or nearly so, and the zone by any of the names it has."""
        r, count = self.r, self.h.counts
        e, x = r.choice(sorted(events.values(), key=lambda e: (e.mark, e.start, e.title))), r.random()
        if self.locked(e.id):
            return
        days = [d for d in list(e.spans())[:40] if e.dates.get(d, 1) is not None] if e.rule else []
        today = datetime.fromtimestamp(self.h.now, UTC).date().isoformat()
        past = [d for d in days or [e.start[:10]] if d < today]
        with self.h.allowed():
            if x < 0.14:
                loose = [e for e in events.values()
                         if re.search(r"FREQ=(?!.*(COUNT|UNTIL))", e.rule) and not self.locked(e.id)]  # fmt: skip
                if loose:
                    self.again_and_again(r.choice(sorted(loose, key=lambda e: (e.mark, e.start, e.title))))
            elif x < 0.24 and past:
                count[f"everyday: a date that is past, in {self.name}"] += 1
                d, some = r.choice(past), {r.choice(("location", "notes")): self.m.words()}
                if not days:
                    self.told([e.id], lambda: self.change(e, some))
                elif r.random() < 0.3:
                    self.told([e.id], lambda: self.cancel(e, d))
                else:
                    self.told([e.id], lambda: self.change_date(e, d, (e.dates.get(d) or on_that(e, d)) | some))
            elif x < 0.34 and len(e.start) > 10:
                tz = r.choice([z for z in HOMES if z != e.tz])
                start, end = (convert(settled(v, e.tz), e.tz, tz) for v in (e.start, e.end))
                if "*" not in start + end and (not e.rule or start[:10] == e.start[:10]) and not risky(e.start):
                    count[f"everyday: the same moment in another zone, in {self.name}"] += 1
                    put = {"start": start, "end": end, "tz": tz, "rule": e.rule}
                    self.told([e.id], lambda: self.change(e, put))
            else:
                day = r.choice(days) if days and r.random() < 0.55 else None
                title = f"{e.mark} {self.m.words()}" if r.random() < 0.25 else ""
                how = r.choice(self.spellings(e, day))
                count[f"everyday: saved in {self.name}, {'a title' if title else 'nothing'} changed"] += 1
                count[f"  the zone as {how}, in {self.name}"] += 1
                self.save_again(e, day, title, how)

    def spellings(self, e: Ev, day: str | None) -> list[str]:
        """The ways this service's apps can say the zone of this event, or of one of its dates."""
        raise NotImplementedError

    def again(self, e: Ev, day: str | None, title: str, how: str) -> None:
        """It is saved with all it has, and perhaps another title; the times are the same moments."""
        raise NotImplementedError

    def save_again(self, e: Ev, day: str | None, title: str, how: str) -> None:
        self.told([e.id], lambda: self.again(e, day, title, how))
        if how not in ("it is", "nothing of it"):  # it may be written so here too: said() is the same
            self.h.oracle.spelled |= {(e.mark, f) for f in ("start", "end", "tz", "rule")}
            self.h.oracle.named.add(e.mark)

    def again_and_again(self, e: Ev | None) -> None:
        for _ in range(self.r.choice((2, 3, 4))):
            days = [d for d in list(e.spans())[1:25] if d not in e.dates] if e and e.rule else []
            if not e or not days:
                return
            self.h.counts[f"everyday: this and later, one of several in a row, in {self.name}"] += 1
            made: list[str | None] = []
            d, put = self.r.choice(days), {"title": f"{self.h.mark()} {self.m.words()}"}

            def do(e: Ev = e, d: str = d, put: dict[str, str] = put, made: list[str | None] = made) -> str | None:
                made.append(self.split(e, d, put))
                return made[0]

            self.told([e.id], do)
            e = self.one(made[0]) if made and made[0] else None

    def edit(self) -> None:
        events = self.all()
        if self.h.daily and events and self.r.random() < self.h.daily:
            self.everyday(events)
            return
        x, n = self.r.random(), len(events)
        if not events or x < self.h.birth(n):
            if self.r.random() < 0.08:
                self.h.invite()
                return
            with self.h.allowed():
                self.told([], lambda: self.create(self.new()))
            return
        # What we take away is missed at once: that is when the program may not know yet that it did
        missed = self.trash and self.trash[-1][0] in self.h.ways[self.name].asked and self.trash[-1][0] in self.ours
        if self.trash and (x < 0.32 or missed) and self.r.random() < 0.3:
            i, was = self.trash.pop()
            mark = read_mark(was)
            if mark and all(e.mark != mark for e in events.values()) and not self.h.has_live(mark):
                self.told([i], lambda: self.restore(i, was))
            return
        if self.h.oracle.asleep and self.r.random() < 0.05:  # one that was cut short goes on after all
            marks = {m for m, _ in self.h.oracle.asleep}
            cut = [e for e in events.values() if e.mark in marks and "UNTIL" in e.rule and not self.locked(e.id)]
            if cut:
                e = min(cut, key=lambda e: (e.mark, e.start, e.title))
                rule = re.sub(r";?UNTIL=[^;]*", "", e.rule)
                put = {"start": e.start, "end": e.end, "tz": e.tz, "rule": rule, "until": ""}
                with self.h.allowed():
                    self.told([e.id], lambda: self.change(e, put))
                return
        self.act(self.r.choice(sorted(events.values(), key=lambda e: (e.mark, e.start, e.title))), x, n)

    def act(self, e: Ev, x: float, n: int) -> None:
        if self.locked(e.id):
            return
        days = list(e.spans())[:40] if e.rule else []
        alive = [d for d in days if e.dates.get(d, 1) is not None]
        dead = [d for d in days if e.dates.get(d, 1) is None]
        with self.h.allowed():
            if x < self.h.death(n):
                self.told([e.id], lambda: self.remove(e))
            elif x < 0.38:
                self.told([e.id], lambda: self.copy(e, f"{self.h.mark()} {self.m.words()}"))
            elif alive and x < 0.75:
                d, y = self.r.choice(alive), self.r.random()
                if y < 0.2:
                    self.told([e.id], lambda: self.cancel(e, d))
                elif y < 0.3 and dead:
                    self.told([e.id], lambda: self.uncancel(e, self.r.choice(dead)))
                elif y < 0.42 and d != days[0] and d not in e.dates:
                    put = {"title": f"{self.h.mark()} {self.m.words()}"}
                    self.told([e.id], lambda: self.split(e, d, put))
                elif y < 0.47 and d != days[0] and d not in e.dates:
                    self.told([e.id], lambda: self.split(e, d, None))
                else:
                    x = e.dates.get(d) or on_that(e, d)
                    self.told([e.id], lambda: self.change_date(e, d, x | self.some(e, d)))
            else:
                self.told([e.id], lambda: self.change(e, self.some(e, None)))

    def told(self, ids: list[str], do: Callable[[], str | None]) -> None:
        """Does it, and writes down what became of it."""
        before = {i: self.one(i) for i in ids}
        self.h.untouched(self, ids)
        made = do()
        after = {i: self.one(i) for i in [*ids, *([made] if made else [])]}
        if (
            (new := made or next(iter(ids), ""))
            and after[new]
            and not self.locked(new)
            and self.r.random() < (0.3 if made else 0.05)
        ):
            self.dress(new)
        for i, e in after.items():
            now = self.more(i) if e else None
            # Another alarm since the split, or none: which of them the new one has is not judged
            self.passed = {m: x for m, x in self.passed.items() if x[0] != i or x[1] == now}
            if e:
                self.worn[i] = now
                if not before.get(i):  # it is here again as this person has it: what we took away counts no more
                    self.bared.pop(e.mark, None)
            else:
                self.worn.pop(i, None)
        o = self.h.oracle
        for i, e in after.items():
            if e and not before.get(i) and e.mark in o.dropped:
                kind = "what the sync had deleted there" if self.ours.pop(i, None) is not None else "what a person had"
                self.h.counts[f"put back in {self.name}: {kind}"] += 1
                if not (dead := o.deleted.get(e.mark)):
                    continue  # it has been gone since an earlier round, and nobody deleted it now
                heard = self.h.heard[self.name]  # else a delete may be news that is older
                sure = all(n <= heard.get(side, -1) for n, side, _ in dead)
                if not sure and kind.startswith("what the sync") and self.h.ways[self.name].unheard(i, dead, heard):
                    self.h.counts[f"put back in {self.name}: after a delete of ours that we have no word of"] += 1
                    sure = True
                sure = sure and e.mark not in self.h.here()
                (o.put_back if sure else o.early)[e.mark] = self.name, o.n + 1
        o.note(self.name, before, after)

    def new(self) -> Ev:
        start, end = self.m.span()
        tz = self.r.choice(ZONES)
        notes = self.m.notes()
        e = Ev("", f"{self.h.mark()} {self.m.words()}", self.r.choice(("", self.m.words())), notes, start, end, tz)
        if self.r.random() < 0.55:
            e.rule = self.m.rfc(self.m.rule(start), start, tz)
            e.start, e.end = clean(start), clean(end)
        return e

    def some(self, e: Ev, day: str | None) -> dict[str, Any]:
        """What is changed; `start` and `end` come together, and with them `rule` and `tz` when it is all of it."""
        r, out = self.r, {}
        if r.random() < 0.4:
            out["title"] = f"{e.mark} {self.m.words()}"
        if r.random() < 0.2:
            out["location"] = r.choice(("", self.m.words()))
        if r.random() < 0.25:
            out["notes"] = self.m.notes()
        if out and r.random() < 0.7:
            return out
        if day:
            near = date.fromisoformat(day) + timedelta(days=r.choice((0, 0, 0, 0, 1, -1)))
            out["start"], out["end"] = self.m.span(near, len(e.start) == 10)
            return out
        if e.rule and r.random() < 0.25:  # only another last day
            rule, last = self.m.ends(e.rule, list(e.spans()), sorted(e.dates))
            return out | {"start": e.start, "end": e.end, "tz": e.tz, "rule": rule, "until": last}
        y = r.random()
        if y < 0.4:  # another time of day
            start, end = self.m.span(date.fromisoformat(e.start[:10]), len(e.start) == 10)
            start, end = (clean(start), clean(end)) if e.rule else (start, end)
            return out | {"start": start, "end": end, "tz": e.tz, "rule": e.rule}
        if y < 0.5 and len(e.start) > 10:
            return out | {"start": e.start, "end": e.end, "tz": r.choice(ZONES), "rule": e.rule}
        start, end = self.m.span()
        tz = e.tz if r.random() < 0.7 else r.choice(ZONES)
        rule = "new" if e.rule or r.random() < 0.3 else ""
        start, end = (clean(start), clean(end)) if rule else (start, end)
        return out | {"start": start, "end": end, "tz": tz, "rule": rule}

    def locked(self, i: str) -> bool:
        return False

    # each service

    def more(self, i: str) -> Any:
        """What an event has there that is no part of a family's calendar, and so not the program's to change: an alarm,
        a colour, whether one is busy."""
        raise NotImplementedError

    def dress(self, i: str) -> None:
        """Gives it some of that."""
        raise NotImplementedError

    def all(self) -> dict[str, Ev]:
        raise NotImplementedError

    def one(self, i: str) -> Ev | None:
        raise NotImplementedError

    def cancels(self, e: Ev) -> set[str]:
        """The dates it has there as cancelled, also those that its rule does not reach."""
        raise NotImplementedError

    def keep(self, e: Ev) -> Any:
        """What `restore` needs to put it back; its mark comes first."""
        return (e.mark,)


def read_mark(was: Any) -> str:
    m = re.search(r"#\d+", str(was[0] if isinstance(was, tuple) else was))
    return m[0] if m else ""


class InGoogle(There):
    name = "google"

    @property
    def g(self) -> FakeGoogle:
        return self.h.google

    def all(self) -> dict[str, Ev]:
        return read_google(self.g)

    def one(self, i: str) -> Ev | None:
        return read_google(self.g, i).get(i)

    def cancels(self, e: Ev) -> set[str]:
        events = self.g.calendars["primary"].events
        out = {d for d, x in e.dates.items() if x is None}
        for r in events.values():
            if r.get("recurringEventId") == e.id and r["status"] == "cancelled":
                o = r["originalStartTime"]
                out.add(o.get("date") or google_local(o, e.tz)[:10])
        lines = [x for x in events[e.id].get("recurrence") or [] if x.startswith("EXDATE")]
        return out | {f"{v[:4]}-{v[4:6]}-{v[6:8]}" for x in lines for v in x.partition(":")[2].split(",")}

    def locked(self, i: str) -> bool:
        o = self.g.calendars["primary"].events[i]
        return not o["organizer"].get("self") and not o.get("guestsCanModify")

    def more(self, i: str) -> Any:
        e = self.g.calendars["primary"].events[i]
        return {k: copy.deepcopy(e.get(k)) for k in ("colorId", "reminders", "transparency", "visibility")}

    def dress(self, i: str) -> None:
        alarm = {"useDefault": False, "overrides": [{"method": "popup", "minutes": self.r.randrange(1, 90)}]}
        some = {"colorId": str(self.r.randrange(1, 12)), "reminders": alarm, "transparency": "transparent",
                "visibility": "private"}  # fmt: skip
        k = self.r.choice(sorted(some))
        self.g.person.edit(i, **{k: some[k]})

    def html(self, notes: str) -> str:
        """What Google's page makes of what one types there."""
        if "<" in notes or "&" in notes or (notes and self.r.random() < 0.3):
            notes = html.escape(notes, quote=False)
            return "<br>".join(f"<b>{x}</b>" if i == 0 else x for i, x in enumerate(notes.split("\n")))
        return notes

    def body(self, put: dict[str, Any], tz: str) -> dict[str, Any]:
        names = {"title": "summary", "location": "location"}
        out = {names[k]: v for k, v in put.items() if k in names}
        if "notes" in put:
            out["description"] = self.html(put["notes"])
        for k in ("start", "end"):
            if k in put:
                v, day = put[k], len(put[k]) == 10
                if "*" in put["start"] + put["end"]:  # with its offset
                    at = datetime.fromtimestamp(span(put["start"], put["end"], tz)[k == "end"] * 60, ZoneInfo(tz))
                    at = at.isoformat()
                    out[k] = {"dateTime": at, "timeZone": tz, "date": None}
                    continue
                out[k] = {"date": v, "dateTime": None, "timeZone": None} if day else {"dateTime": v + ":00", "timeZone": tz, "date": None}  # fmt: skip # noqa: E501
        return out

    def rule(self, put: dict[str, Any], tz: str, old: str) -> None:
        if "rule" not in put:
            return
        rule = put["rule"]
        if rule == "new":
            rule = "" if self.r.random() < 0.2 else self.m.rule(put["start"])
        put["recurrence"] = [f"RRULE:{self.m.rfc(rule, put['start'], tz)}"] if rule else []

    def create(self, e: Ev) -> str:
        more = {"recurrence": [f"RRULE:{e.rule}"]} if e.rule else {}
        i = self.g.person.add(
            e.title, clean(e.start), clean(e.end), e.tz, location=e.location, description=self.html(e.notes), **more
        )
        if "*" in e.start + e.end:
            self.g.person.edit(i, **self.body({"start": e.start, "end": e.end}, e.tz))
        return i

    def spellings(self, e: Ev, day: str | None) -> list[str]:
        if len(e.start) == 10:
            return ["it is"]
        return ["it is", "offset", "Z", *ALIASES.get(e.tz, ()), *(["no name"] if day or not e.rule else [])]

    def again(self, e: Ev, day: str | None, title: str, how: str) -> None:
        raw = self.g.person._one(e.id, day) if day else self.g.calendars["primary"].events[e.id]
        put = {k: copy.deepcopy(raw[k]) for k in ("summary", "location", "description", "start", "end") if k in raw}
        if title:
            put["summary"] = title
        if not day and e.rule and self.r.random() < 0.5:
            put["recurrence"] = list(raw["recurrence"])
        for k in ("start", "end"):
            if "dateTime" in put[k] and how != "it is":
                at = datetime.fromisoformat(put[k]["dateTime"])
                tz = put[k].get("timeZone") or self.g.calendars["primary"].tz
                at = (at if at.tzinfo else at.replace(tzinfo=ZoneInfo(tz))).astimezone(ZoneInfo(tz))
                new = {"dateTime": at.isoformat(), "timeZone": tz, "date": None}
                if how == "Z":
                    new["dateTime"] = f"{at.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"
                elif how == "no name":
                    new["timeZone"] = None  # type: ignore[assignment]
                elif how != "offset":
                    new |= {"dateTime": at.replace(tzinfo=None).isoformat(), "timeZone": how}
                    if at.fold:
                        new["dateTime"] = at.isoformat()
                put[k] = new
        (self.g.person.edit_date(e.id, day, **put) if day else self.g.person.edit(e.id, **put))

    def change(self, e: Ev, put: dict[str, Any]) -> None:
        tz = put.get("tz", e.tz)
        same = put.get("rule") == e.rule != "" or put.pop("until", None) is not None
        self.rule(put, tz, e.rule)
        if same:  # it was not touched: the dates that are left out with it (EXDATE) stay so
            was = self.g.calendars["primary"].events[e.id].get("recurrence", [])
            put["recurrence"] += [x for x in was if not x.startswith("RRULE")]
        rule = {"recurrence": put["recurrence"]} if "recurrence" in put else {}
        self.g.person.edit(e.id, **self.body(put, tz), **rule)

    def change_date(self, e: Ev, d: str, x: dict[str, Any]) -> None:
        self.g.person.edit_date(e.id, d, **self.body(x, e.tz))

    def cancel(self, e: Ev, d: str) -> None:
        self.g.person.delete_date(e.id, d)

    def uncancel(self, e: Ev, d: str) -> None:
        cal = self.g.calendars["primary"]
        at = e.spans()[d][0]
        for r in list(cal.events.values()):
            if r.get("recurringEventId") == e.id and r["status"] == "cancelled":
                o = r["originalStartTime"]
                if at == (o.get("date") or absolute(google_local(o, "UTC"), "UTC")):
                    self.g.patch(cal, r, {"status": "confirmed"})

    def split(self, e: Ev, d: str, put: dict[str, Any] | None) -> str | None:
        if put is None:
            self.g.person.delete_following(e.id, d)
            return None
        return self.g.person.edit_following(e.id, d, **self.body(put, e.tz))

    def keep(self, e: Ev) -> Any:
        cal = self.g.calendars["primary"]
        return e.mark, [copy.deepcopy(x) for x in cal.events.values() if e.id in (x["id"], x.get("recurringEventId"))]

    def remove(self, e: Ev) -> None:
        was = self.keep(e)
        self.g.person.delete(e.id)
        self.trash.append((e.id, was))

    def restore(self, i: str, was: Any) -> None:
        cal = self.g.calendars["primary"]
        if cal.events.get(i, {}).get("status") == "cancelled":
            for x in was[1]:
                self.g._store(cal, copy.deepcopy(x))

    def copy(self, e: Ev, title: str) -> str:
        m = {k: copy.deepcopy(v) for k, v in self.g.calendars["primary"].events[e.id].items()
             if k in ("description", "location", "start", "end", "recurrence", "extendedProperties")}  # fmt: skip
        return self.g.insert(self.g.calendars["primary"], {**m, "summary": title})["id"]


class InOutlook(There):
    name = "outlook"

    @property
    def o(self) -> OutlookFake:
        self.h.outlook.time = max(self.h.outlook.time, self.h.now)
        return self.h.outlook

    def all(self) -> dict[str, Ev]:
        return read_outlook(self.o)

    def one(self, i: str) -> Ev | None:
        return read_outlook(self.o, i).get(i)

    def locked(self, i: str) -> bool:
        return not self.o.events[i].data["isOrganizer"]

    def cancels(self, e: Ev) -> set[str]:
        return {d for d, x in e.dates.items() if x is None} | {d.isoformat() for d in self.o.events[e.id].cancelled}

    def more(self, i: str) -> Any:
        e = self.o.events[i].data
        return {
            k: copy.deepcopy(e.get(k))
            for k in ("categories", "isReminderOn", "reminderMinutesBeforeStart", "showAs", "importance", "sensitivity")
        }

    def dress(self, i: str) -> None:
        some = {"categories": ["Red category"], "isReminderOn": False, "showAs": "free", "importance": "high",
                "reminderMinutesBeforeStart": self.r.randrange(1, 90), "sensitivity": "private"}  # fmt: skip
        k = self.r.choice(sorted(some))
        self.o.person_edits(i, **{k: some[k]})

    def body(self, put: dict[str, Any], tz: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "title" in put:
            out["subject"] = put["title"]
        if "location" in put:
            out["location"] = {"displayName": put["location"]}
        if "notes" in put:
            kind = self.r.choice(("text", "html"))
            text = put["notes"]
            if kind == "html":
                text = (
                    "".join(f"<p>{html.escape(x)}</p>" if x else "<p>&nbsp;</p>" for x in text.split("\n"))
                    if text
                    else ""
                )
            out["body"] = {"contentType": kind, "content": text}
        for k in ("start", "end"):
            if k in put:
                day = len(put[k]) == 10
                if "*" in put["start"] + put["end"]:
                    out[k] = {"dateTime": settled_span(put, tz, "UTC")[k == "end"] + ":00", "timeZone": "UTC"}
                    out["isAllDay"] = False
                    continue
                out[k] = {"dateTime": put[k] + ("T00:00:00" if day else ":00"), "timeZone": TO_WINDOWS[tz]}
                out["isAllDay"] = day
        return out

    def new(self) -> Ev:
        e = super().new()
        e.rule = "new" if e.rule else ""
        return e

    def create(self, e: Ev) -> str:
        body = self.body(
            {"title": e.title, "location": e.location, "notes": e.notes, "start": e.start, "end": e.end}, e.tz
        )
        if e.rule:
            body["recurrence"] = self.m.graph(e.start)
        return self.o.person_makes(**body).id

    def spellings(self, e: Ev, day: str | None) -> list[str]:
        zone = self.o.events[e.id].zone
        here = next((z for z in WINDOWS if zone in WINDOWS[z]), "")
        out = ["it is", "nothing of it", *(z for z in (here, *ALIASES.get(here, ())) if TO_WINDOWS.get(z) == zone)]
        if not e.dates and len(e.start) > 10 and here:  # another name drops what the dates have
            out += [z for z in WINDOWS[here] if z != zone]
        return [*out, "UTC"] if len(e.start) > 10 and (day or not e.rule) else out

    def again(self, e: Ev, day: str | None, title: str, how: str) -> None:
        x = self.o.events[e.id]
        s = x.singles.get(date.fromisoformat(day)) if day else None
        own = {**x.data, **(s.own if s else {})}
        start, end = (s.start, s.end) if s else x.when(date.fromisoformat(day)) if day else (x.start, x.end)
        zone = s.zone if s else x.zone
        body = {"subject": title or own["subject"], "location": {"displayName": own["location"]["displayName"]},
                "body": dict(own["body"]), "isAllDay": own["isAllDay"]}  # fmt: skip
        if how == "UTC" and own["isAllDay"]:
            how = "it is"
        for k, at in (("start", start), ("end", end)) if how != "nothing of it" else ():
            if how == "UTC":
                at = at.replace(tzinfo=ZoneInfo(TO_IANA[zone])).astimezone(UTC).replace(tzinfo=None)
            body[k] = {"dateTime": at.isoformat(), "timeZone": zone if how == "it is" else how}
        if x.recurrence and not day and self.r.random() < 0.4:
            body["recurrence"] = copy.deepcopy(x.recurrence)
        self.o.person_edits(e.id, day, **body)

    def change(self, e: Ev, put: dict[str, Any]) -> None:
        tz = put.get("tz", e.tz)
        body = self.body(put, tz)
        if put.get("rule") == "new" or ("start" in put and put["start"][:10] != e.start[:10]):
            body["recurrence"] = self.m.graph(put["start"]) if put["rule"] and self.r.random() < 0.8 else None
        elif "until" in put:
            now = self.o.events[e.id].recurrence
            first = {"startDate": now["range"]["startDate"]}
            last = {"type": "endDate", "endDate": put["until"]} if put["until"] else {"type": "noEnd"}
            body["recurrence"] = {"pattern": now["pattern"], "range": first | last}
        self.o.person_edits(e.id, **body)

    def change_date(self, e: Ev, d: str, x: dict[str, Any]) -> None:
        if len(x["start"]) > 10 and x["start"][:10] != d and self.r.random() < 0.5:
            return
        if len(x["start"]) > 10 and absolute(x["end"], e.tz) < absolute(x["start"], e.tz):
            return  # 02:30 to 03:00 when there is no 02:30: Outlook does not take an end before the start
        self.o.person_edits(e.id, d, **self.body(x, e.tz))

    def cancel(self, e: Ev, d: str) -> None:
        self.o.person_deletes(e.id, d)

    def uncancel(self, e: Ev, d: str) -> None:
        pass  # Outlook has no way

    def split(self, e: Ev, d: str, put: dict[str, Any] | None) -> str | None:
        if put is not None:
            return self.o.person_splits(e.id, d, **self.body(put, e.tz)).id
        x = self.o.events[e.id]
        end = {"type": "endDate", "startDate": x.recurrence["range"]["startDate"],
               "endDate": (date.fromisoformat(d) - DAY).isoformat()}  # fmt: skip
        kept = {k: v for k, v in x.singles.items() if k.isoformat() < d}, {k for k in x.cancelled if k.isoformat() < d}
        self.o.person_edits(e.id, recurrence={"pattern": x.recurrence["pattern"], "range": end})
        y = self.o.events[e.id]
        y.singles, y.cancelled = kept
        return None

    def remove(self, e: Ev) -> None:
        self.o.person_deletes(e.id)
        self.trash.append((e.id, self.keep(e)))

    def restore(self, i: str, was: Any) -> None:
        if self.o.events[i].calendar == "deleted":
            self.o.person_moves(i, "cal-main")

    def copy(self, e: Ev, title: str) -> str:
        new = self.o.person_copies(e.id)
        self.o.person_edits(new.id, subject=title)
        return new.id


ALARM = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:x\r\nTRIGGER:-PT15M\r\nEND:VALARM"


class InApple(There):
    name = "apple"

    def all(self) -> dict[str, Ev]:
        return read_apple(self.h.apple)

    def one(self, i: str) -> Ev | None:
        there = self.h.apple.events().get(i)
        return read_ics(i, there[1]) if there else None

    def locked(self, i: str) -> bool:
        return "ORGANIZER" in self.h.apple.events()[i][1]

    def cancels(self, e: Ev) -> set[str]:
        out = {d for d, x in e.dates.items() if x is None}
        for c in _components(self.h.apple.events()[e.id][1]):
            for props, values in c.get("EXDATE", ()):
                for at, zone in (_ics_when(props, v) for v in values.split(",")):
                    out.add((convert(at, zone, e.tz) if zone else at)[:10])
        return out

    def more(self, i: str) -> Any:
        """The lines of the first event of the file; our own may stand between them."""
        text = self.h.apple.events()[i][1].partition("END:VEVENT")[0]
        alarms = re.findall(r"BEGIN:VALARM.*?END:VALARM", text, re.S)
        return Counter([*alarms, *re.findall(r"^(?:CATEGORIES|CLASS|TRANSP|URL|X-APPLE)[^\r\n]*", text, re.M)])

    def dress(self, i: str) -> None:
        some = (ALARM.replace("15M", f"{self.r.randrange(1, 90)}M"), "CATEGORIES:School", "CLASS:PRIVATE",
                "TRANSP:TRANSPARENT", "URL;VALUE=URI:https://example.org/a?b=1")  # fmt: skip
        text, new = self.h.apple.events()[i][1], self.r.choice(some)
        if new.partition(";")[0].partition(":")[0] not in text or new == some[0]:
            self.h.apple.put(text.replace("END:VEVENT", f"{new}\r\nEND:VEVENT", 1), i)

    def put(self, i: str, uid: str, e: Ev, extra: str = "", zone: str = "") -> None:
        there = pattern(e.rule, e.start, e.tz) if e.rule else ()
        e.dates = {d: x for d, x in e.dates.items() if d in there}
        e.strays = []
        if i in self.h.apple.events():  # the app keeps what it has besides
            extra = extra or "\r\n".join(self.more(i).elements())
        self.h.apple.put(write_ics(e, uid, self.h.now + self.h.skew["apple"], extra, zone), i)

    def spellings(self, e: Ev, day: str | None) -> list[str]:
        if len(e.start) == 10 or e.tz not in CLOCKS:
            return ["it is"]
        out = ["it is", e.tz, *ALIASES[e.tz], *WINDOWS[e.tz], *(f"{p}{e.tz}" for p in PATHS)]
        return [*out, *(n for n, z in OWN_NAMES.items() if z == e.tz), *(["Z"] if not e.rule else [])]

    def again(self, e: Ev, day: str | None, title: str, how: str) -> None:
        if day:
            e.dates[day] = (e.dates.get(day) or on_that(e, day)) | ({"title": title} if title else {})
        elif title:
            old, e.title = e.title, title
            for x in e.dates.values():
                if x and x["title"] == old:
                    x["title"] = title
        self.put(e.id, self.uid(e.id), e, zone="" if how == "it is" else how)

    def uid(self, i: str) -> str:
        return _unescape(_components(self.h.apple.events()[i][1])[0]["UID"][0][1])

    def create(self, e: Ev) -> str:
        i, uid = f"/1234/calendars/family/{self.h.marks}-APPLE.ics", f"{self.h.marks:08X}-APPLE"
        self.put(i, uid, e, ALARM if self.r.random() < 0.3 else "")
        return i

    def change(self, e: Ev, put: dict[str, Any]) -> None:
        uid = self.uid(e.id)
        old = e.title, e.location, e.notes
        for f in ("title", "location", "notes"):
            if f in put:
                setattr(e, f, put[f])
        for x in e.dates.values():  # a date that had the old text gets the new, others keep theirs
            if x:
                for f, v in zip(("title", "location", "notes"), old, strict=True):
                    x[f] = getattr(e, f) if x[f] == v else x[f]
        if "start" in put:
            was = e.start, e.end
            e.start, e.end, e.tz = put["start"], put["end"], put["tz"]
            rule = put["rule"]
            if rule == "new":
                rule = "" if self.r.random() < 0.2 else self.m.rfc(self.m.rule(e.start), e.start, e.tz)
            elif rule:
                rule = self.m.rfc(rule, e.start, e.tz)
            e.rule = rule
            for d, x in list(e.dates.items()):
                if x and (x["start"], x["end"]) == on_date(*was, d):
                    x["start"], x["end"] = on_date(e.start, e.end, d)
                elif x and len(x["start"]) != len(e.start):
                    del e.dates[d]
        self.put(e.id, uid, e)

    def change_date(self, e: Ev, d: str, x: dict[str, Any]) -> None:
        e.dates[d] = {k: x[k] for k in ("title", "location", "notes", "start", "end")}
        self.put(e.id, self.uid(e.id), e)

    def cancel(self, e: Ev, d: str) -> None:
        e.dates[d] = None
        self.put(e.id, self.uid(e.id), e)

    def uncancel(self, e: Ev, d: str) -> None:
        del e.dates[d]
        self.put(e.id, self.uid(e.id), e)

    def split(self, e: Ev, d: str, put: dict[str, Any] | None) -> str | None:
        uid, days = self.uid(e.id), pattern(e.rule, e.start, e.tz)
        rest = copy.deepcopy(e)
        rest.start, rest.end = on_date(e.start, e.end, d)
        if m := re.search(r"COUNT=(\d+)", e.rule):
            rest.rule = e.rule.replace(m[0], f"COUNT={int(m[1]) - days.index(d)}")
        head = re.sub(r";(UNTIL|COUNT)=\w+", "", e.rule)
        e.rule = self.m.rfc(f"{head};UNTIL={date.fromisoformat(d) - DAY:%Y%m%d}T", e.start, e.tz)
        self.put(e.id, uid, e)
        if put is None:
            return None
        rest.title = put["title"]
        i = f"/1234/calendars/family/{self.h.marks}-APPLE.ics"
        self.put(i, f"{self.h.marks:08X}-APPLE", rest)
        return i

    def keep(self, e: Ev) -> Any:
        return e.mark, self.h.apple.events()[e.id][1]

    def remove(self, e: Ev) -> None:
        self.trash.append((e.id, self.keep(e)))
        self.h.apple.remove(e.id)

    def restore(self, i: str, was: Any) -> None:  # undo in the app: the same file again
        uid = _components(was[1])[0]["UID"][0][1]
        if i not in self.h.apple.events() and all(f"UID:{uid}\r\n" not in t for _, t in self.h.apple.events().values()):
            self.h.apple.put(was[1], i)

    def copy(self, e: Ev, title: str) -> str:
        e.title = title
        i = f"/1234/calendars/family/{self.h.marks}-APPLE.ics"
        self.put(i, f"{self.h.marks:08X}-APPLE", e)
        return i


def read_apple(dav: FakeDav) -> dict[str, Ev]:
    return {i: read_ics(i, text) for i, (_, text) in dav.events().items()}


# -- what must be there ------------------------------------------------------------------------------------------------


@dataclass
class Said:
    n: int
    side: str  # "hub", or a service
    part: str
    before: Any
    after: Any
    shown: Any = None  # of `time`: `after` as the service's own app shows it
    was: Ev | None = None  # the event before it, and then
    now: Ev | None = None
    at: float = 0.0  # by the clock

    def __repr__(self) -> str:
        if self.now and self.part.endswith("time"):  # the same in words that can be read
            return f"[{self.n} {self.side}: {self.part} from {clock_of(self.was)} to {clock_of(self.now)}]"
        return f"[{self.n} {self.side}: {self.part} from {self.before!r} to {self.after!r}]"


def _own(e: Ev, day: str, name: str) -> Any:
    """What a date that is an exception holds, the same as its series or not."""
    x = e.dates[day] or {}
    return span(x["start"], x["end"], e.tz) if name == "time" else squeeze(x[name])[: 255 if name != "notes" else None]


TEXTS = ("title", "location", "notes")
LETTERS = ("title", "location", "notes", "start", "end", "tz", "rule")


def clock_of(e: Ev | None) -> str:
    if not e:
        return "nothing"
    dates = {d: x and (x["start"], x["end"]) for d, x in e.dates.items()}
    return f"{e.start} {e.end} {e.tz} {e.rule} {dates}"


def fits_outlook(e: Ev) -> bool:
    """Whether Outlook can surely have it: an event of its own, or a plain series whose dates are well apart."""
    if not e.rule:
        return True
    rule, days = dict(x.split("=") for x in e.rule.split(";")), e.spans()
    if len(days) < 2 or int(e.start[8:10]) > 28 or next(iter(days)) != e.start[:10]:
        return False
    by = {k: v for k, v in rule.items() if k.startswith("BY")}
    if by and not (rule["FREQ"] == "WEEKLY" and by.keys() == {"BYDAY"}):
        return False
    if by and f"{date.fromisoformat(e.start[:10]):%a}"[:2].upper() not in by["BYDAY"].split(","):
        return False

    def minutes(x: Any) -> int:
        return x if isinstance(x, int) else date.fromisoformat(x).toordinal() * 1440

    there = [[minutes(x) for x in v] for v in days.values()]
    apart = min(b[0] - a[0] for a, b in itertools.pairwise(there))
    own = [span(x["start"], x["end"], e.tz) for x in e.dates.values() if x]
    if own and len(e.start) > 10 and e.start[:10] != e.end[:10]:  # one of them may be over the end of the one before
        return False
    same = all(x["start"][:10] == x["end"][:10] == d for d, x in e.dates.items() if x)
    return same and all(minutes(b) - minutes(a) < min(apart, 1440) for a, b in [*days.values(), *own])


GOES_ALONG = ("BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS")  # what goes along when the start of a series is moved


class Oracle:
    """What people did since all sides were last the same, event by event (by the number in its title)."""

    def __init__(self, trace: str = "") -> None:
        self.n, self.trace = 0, trace
        self.clock: Callable[[], float] = lambda: 0.0
        self.edits: Counter[str] = Counter()  # that took effect
        self.named: set[str] = set()  # events whose zone a person ever called by another name with the same clocks
        self.kinds: Counter[str] = Counter()
        self.ever: set[str] = set()
        self.dropped: set[str] = set()  # somebody deleted it, in any round
        self.exists: set[str] = set()  # when all were last the same
        self.last: dict[str, Ev] = {}  # each that was deleted, as it was then
        self.final: set[str] = set()  # came back, see `House.excuse`, and was deleted once more
        self.renamed: set[str] = set()  # one event's number on another
        self.shared: set[str] = set()  # not judged: invitations in two services, and what got another's number
        self.gone: set[tuple[str, str]] = set()  # dates that a person cancelled, in any round
        self.holds: Callable[[str], dict[str, set[str]]] = lambda mark: {}  # `House.holds`
        self.came_from: dict[str, str] = {}  # what came out of a split, in any round -> what was split
        # The texts each date of each event ever had: by event and date
        self.times: dict[tuple[str, str], set[Any]] = {}  # and times
        self.once: dict[tuple[str, str], set[tuple[str, str]]] = {}
        self.walked: set[str] = set()  # events whose first day was ever moved, and what is asleep with it
        # (event, date): what a date had of its own when its series, at rest, no longer reached it. None: cancelled
        self.asleep: dict[tuple[str, str], dict[str, str] | None] = {}
        self.agreed: dict[str, Ev] = {}  # each event as it was when all was last at rest
        # (event, date): what the wall or a phone, which still showed that date, said of one that its series does not
        # have any more. docs/family.md: it counts from when the date wakes. "" is a date as its series has it
        self.dreamt: dict[tuple[str, str], dict[str, Any]] = {}
        # (event, date) -> text: what somebody here named for that date, the same as its series has it or not
        self.named_here: dict[tuple[str, str], dict[str, str]] = {}
        self.restated: dict[tuple[str, str], dict[str, str]] = {}  # texts that somebody here named as the date had them
        # event -> date -> field -> (when, what): what a person last gave a date, by our own record, in any round. A
        # date may have it again when it wakes, and nothing older. A time is (start, end, zone), as it is on the clock
        self.given: dict[str, dict[str, dict[str, tuple[int, Any]]]] = {}
        self.behind: dict[str, set[str]] = {}  # events that some calendar could not have when all was last at rest
        self.fields = self.contested = 0
        self.unjudged: Counter[str] = Counter()
        self.judged: Counter[str] = Counter()  # of the contested parts
        self.silent: Counter[str] = Counter()  # parts nobody spoke of, that were compared
        self.limits: Counter[str] = Counter()  # differences that are known, and are not the program's to avoid
        # Put back before the program can be known to have read all its deletes, and gone again though nobody deleted it
        # since: it had been deleted elsewhere as well, by one who may not have known that it was put back.
        self.again: Counter[str] = Counter()
        self.new_round()

    def new_round(self) -> None:
        self.said: dict[str, dict[str, list[Said]]] = {}
        self.deleted: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
        self.deleted_at: dict[int, tuple[str, float]] = {}  # each of these: where, and when by the clock
        self.born: dict[str, list[tuple[int, str]]] = {}
        self.made: dict[str, tuple[int, Ev]] = {}  # each that is new: when, and as it was made
        self.loose: set[tuple[str, str]] = set()
        self.echoes: set[tuple[str, str]] = set()  # a date that shows what it did, the series being changed
        self.along: set[tuple[int, str, str]] = (
            set()
        )  # a date's text that went with that of its series, which was given
        self.spelled: set[tuple[str, str]] = set()  # written another way by a person, also if it says the same
        # Whose edit of a rule shows in no date of the years looked at: an end taken from a yearly one. It counts though
        self.unshown: dict[str, set[str]] = {}
        self.zoned: set[tuple[int, str]] = set()  # (when, event): a screen here only saved it in another zone
        self.ends: dict[str, list[str]] = {}  # and what the rule was then. It shows once somebody moves the series
        self.stored: dict[str, dict[str, dict[str, Any]]] = {}  # event -> date -> its record here, seen or not
        self.stepped: set[str] = set()  # events whose first day was moved: the store moves the dates along with it
        self.touched: set[str] = set()  # saved without a change, which a service takes for one
        self.saved: dict[tuple[str, str], int] = {}  # (event, side): when it was last saved there without any change
        # (event, date, field): a text of a date that its series did not have, written over by the app when a person
        # there gave the whole series another
        self.anew: dict[str, Ev] = {}  # brought back here by a screen that knew that it was deleted: as it was then
        self.written_over: set[tuple[str, str, str]] = set()
        # (when, event, field): what an event had as a screen here brought it back, and did not name
        self.brought: set[tuple[int, str, str]] = set()
        # What a person changed while a write of ours was on its way to that event: event -> its parts, "" when deleted
        self.races: dict[str, set[str]] = {}
        self.put_back: dict[str, tuple[str, int]] = {}  # in a calendar where the program had read that it was gone
        self.early: dict[str, tuple[str, int]] = {}  # the same, before the program can be known to have read that
        self.moved: dict[str, str] = {}  # what came out of a split -> what was split
        # (event, part): what a person said of one date in Google after our last read of the event and before our write
        # of the same field of its series, and what the wall had there then. From `Trouble.raced`, not the program.
        # Or before our move of its series there, or of one date in Outlook, before our write of the times or the rule
        # of its series, or of those themselves (`Trouble.dropped`). Last, which of the accepted limits that is
        self.raced: dict[tuple[str, str], tuple[int, Any, str]] = {}
        # (event, field): the text its series had in Google until our last write of it there, and when that was
        self.wrote: dict[tuple[str, str], tuple[str, float]] = {}
        # A date that a person had cancelled, when an edit gave it back to its series: who still had the cancel then
        self.held: dict[tuple[str, str], set[str]] = {}
        self.instant: list[
            tuple[str, str, str, str]
        ] = []  # lost so, if all else about the event is right: `House.check`
        self.unguarded: dict[str, int] = {}  # deleted by us, and If-Match not looked at -> what we knew
        # Gone here, and split from its first date after that: the new one, when, and what was said of that one then
        self.went_on: dict[str, tuple[str, int, set[str]]] = {}

    def note(self, side: str, before: dict[str, Ev | None], after: dict[str, Ev | None], who: str = "") -> None:
        self.n += 1
        if self.trace:
            for i in {**before, **after}:
                a, b = before.get(i), after.get(i)
                if (e := a or b) and (e.mark == self.trace or self.trace == "all"):
                    print(f"{self.n:4} {who or side} EDIT {i[:12]} {brief(a)}\n{'':>18}-> {brief(b)}")
        did = False
        new = [b.mark for i, b in after.items() if b and not before.get(i)]
        was = [i for i, a in before.items() if a and after.get(i) != a]
        old = [before[i].mark for i in was]  # type: ignore[union-attr]
        if new and old:  # what others say of the old one from here on may be said of the new
            self.moved[new[0]] = self.came_from[new[0]] = old[0]
            if not after.get(was[0]):
                self.shared |= {
                    new[0],
                    old[0],
                }  # all of it: the new one gets every later edit of the old, title and all
        elif len(new) > 1:  # split when it had been deleted: that brought it back, with what it had here
            self.moved[new[1]] = new[0]
        if new and (old or len(new) > 1):  # a split takes along what its dates have, also what is asleep
            one, other = (new[0], old[0]) if old else (new[1], new[0])
            for day, had in self.given.get(other, {}).items():
                mine = self.given.setdefault(one, {}).setdefault(day, {})
                mine.update({f: v for f, v in had.items() if f not in mine})
        for i in {**before, **after}:
            a, b = before.get(i), after.get(i)
            if a is None and b is None:
                continue
            x, y = a.said() if a else {}, b.said() if b else {}
            if a and b:
                self.spelled |= {(a.mark, f) for f in LETTERS if getattr(a, f) != getattr(b, f)}
            if a and b and a.rule != b.rule and x.get("time") == y.get("time"):
                self.unshown.setdefault(a.mark, set()).add(side)
                self.ends.setdefault(a.mark, []).append(b.rule)
                self.touched.add(a.mark)
            if a and b and a.start[:10] != b.start[:10]:
                self.stepped.add(a.mark)
                self.walked.add(a.mark)
            if a and b and side != "hub" and a.mark == b.mark:
                for f in ("title", "location", "notes"):
                    if getattr(a, f) != getattr(b, f):
                        old_ = {q["start"][:10]: q[f] for q in a.strays}
                        new_ = {q["start"][:10]: q[f] for q in b.strays}
                        self.written_over |= {
                            (a.mark, d, f) for d, v in old_.items() if d in new_ and v != new_[d] == getattr(b, f)
                        }
            if x == y:
                self.saved[a.mark, side] = self.n  # type: ignore[union-attr]
                if a.dates != b.dates:  # type: ignore[union-attr]
                    self.touched.add(a.mark)  # type: ignore[union-attr]
                continue
            did = True
            if (
                a and b and a.mark != b.mark
            ):  # an edit of an event that had become another by "this and all later dates"
                self.shared |= {a.mark, b.mark}
                self.renamed |= {a.mark, b.mark}
                self.ever.add(b.mark)
            mark = (a or b).mark  # type: ignore[union-attr]
            if b is None:
                self.deleted.setdefault(mark, []).append((self.n, side, x))
                self.deleted_at[self.n] = side, self.clock()
                self.dropped.add(mark)
                self.last[mark] = a  # type: ignore[assignment]
                self.kinds["delete"] += 1
                continue
            if a is None:
                self.final.discard(mark)
                self.born.setdefault(mark, []).append((self.n, side))
                self.made.setdefault(mark, (self.n, copy.deepcopy(b)))  # type: ignore[arg-type]
                self.ever.add(mark)
                self.kinds["create"] += 1
            else:
                self.kinds["change"] += 1
            cancels = [p[:10] for p in self.said.get(mark, {}) if p.endswith(" gone")] if a else []
            if again := [d for d in cancels if d in b.spans() and d not in a.spans()]:
                for who_has, days in self.holds(mark).items():
                    for d in days.intersection(again):
                        self.held.setdefault((mark, d), set()).add(who_has)
            # A date that this brings into the series again, and that is cancelled now: not by this person
            back = {d for d in b.dates if b.dates[d] is None and d not in a.spans()} if a else set()
            arose = {d for d in back if self.asleep.get((mark, d)) and mark not in self.stepped}
            arose |= {d for d in back if not self.dreamt.get((mark, d), {"cancelled": True}).get("cancelled")}
            self.gone |= {(mark, d) for d, one in b.dates.items() if one is None and d not in arose}
            for part in x.keys() | y.keys():
                if x.get(part) != y.get(part) and not (part.endswith(" gone") and part[:10] in arose):
                    if side != "hub" and " " in part and x.get("time") != y.get("time"):
                        self.loose.add((mark, part))  # the series was moved: what its dates lose is the service's doing
                    day, _, name = part.rpartition(" ")
                    same = (
                        bool(a)
                        and name in ("title", "location", "notes")
                        and x.get(part, x[name]) == y.get(part, y[name])
                    )
                    if side != "hub" and part in y and f"{day} gone" in x and f"{day} gone" not in y:
                        # Put back there, and it comes with what it copied of its series, which has another since
                        same = same or (name in ("title", "location", "notes") and y[part] in self._series(mark, name))
                    if (
                        a
                        and not same
                        and name in ("title", "location", "notes")
                        and name != part
                        and part not in y
                        and x.get(name) != y.get(name)
                    ):
                        self.along.add((self.n, mark, part))
                    if day and not same and (self.n, mark, part) not in self.along:
                        self._give(mark, day, name, x, y, side, b)
                    if not same:
                        self.named_here.get((mark, day), {}).pop(name, None)
                    (self.echoes.add if same and name != part else self.echoes.discard)((mark, part))
                    shown = None
                    if part == "time" and side != "hub":
                        shown = (next(iter(b.spans(True).values()), None), *y[part][1:])
                    self.said.setdefault(mark, {}).setdefault(part, []).append(
                        Said(self.n, side, part, x.get(part), y.get(part), shown, a, b, self.clock())
                    )
        if did:
            self.edits[who or side] += 1
        else:
            self.kinds["no effect"] += 1

    def _series(self, mark: str, name: str) -> set[str]:
        """Each text that the series itself has had since all was last at rest."""
        old = self.agreed.get(mark)
        said = [v for s in self.said.get(mark, {}).get(name, ()) for v in (s.before, s.after) if v is not None]
        return {*said, *([old.said()[name]] if old else [])}

    def _left_behind(self, mark: str, part: str, e: Ev, first: Ev, states: list[Ev]) -> bool:
        """Whether a date has what its series had until a screen here changed that, and nobody ever gave it that date:
        somebody gave it something else, or only saved it, and the app copied the rest (docs/family-google.md, `cfb`:
        it goes along). Not when people changed the series in a calendar: that leaves its dates as they are. And not
        what a date had of its own before, be it the same as its series."""
        day, _, name = part.rpartition(" ")
        got, edits = e.said().get(part), self.said.get(mark, {}).get(name, ())
        if got is None or not edits or any(s.side != "hub" for s in edits) or day in first.dates:
            return False
        if self._was_given(mark, part, got, e) or self._moved_with(mark, part, got, back=True):
            return False
        if name != "time" and self.restated.get((mark, day), {}).get(name) == got:
            return False
        if name != "time":
            return got in {v.said()[name] for v in states}
        return any(got == at and d not in first.dates for v in states for d, at in v.spans().items())

    def _give(self, mark: str, day: str, name: str, x: dict[str, Any], y: dict[str, Any], side: str, e: Ev) -> None:
        """Notes what a person gave one date, or that they took it away again: then it must not come back."""
        if name == "gone":
            return
        put: Any = y.get(f"{day} {name}")
        if put is None:
            if day not in e.spans() or f"{day} gone" in y or (side != "hub" and x.get("time") != y.get("time")):
                return  # not taken away: its series left it out, it was cancelled, or the service dropped it
        elif name == "time":
            put = e.dates[day]["start"], e.dates[day]["end"], e.tz  # type: ignore[index]
        self.given.setdefault(mark, {}).setdefault(day, {})[name] = self.n, put

    def give_asleep(self, mark: str, day: str, op: dict[str, Any]) -> None:
        """The same for an edit here of a date that is not to be seen: of one asleep, or of an event that is deleted."""
        put, had = op.get("set"), self.given.setdefault(mark, {}).setdefault(day, {})
        if put is None:
            had.update(dict.fromkeys(("title", "location", "notes", "time"), (self.n, None)))
            return
        for f in ("title", "location", "notes"):
            if f in put:
                had[f] = self.n, None if put[f] is None else squeeze(put[f])[: 255 if f != "notes" else None]
        if put.get("start") and put.get("end"):
            had["time"] = self.n, (put["start"], put["end"], HOME)
        if put.get("cancelled"):
            self.gone.add((mark, day))

    def _was_given(self, mark: str, part: str, got: Any, e: Ev) -> bool:
        """Whether this is the last that a person gave this date, in this event or in the one it was split from."""
        day, _, name = part.rpartition(" ")
        if not day:
            return False
        had = [g for m in {mark} | self._not_theirs(mark, day) if (g := self.given.get(m, {}).get(day, {}).get(name))]
        if not had:
            return False
        value = max(had, key=lambda g: g[0])[1]
        if value is None or got is None:
            return False
        if name == "time":
            start, end, tz = value
            fits = got in (span(start, end, tz), span(start, end, e.tz))
        else:
            fits = got == value
        self.judged["a date: with what a person had last given it, before it was asleep"] += fits
        return fits

    def walk(self, mark: str, days: int) -> None:
        """A screen here moved the series by some days, said of one of its dates: what its dates have goes along
        (docs/family.md), also what is asleep."""

        def there(day: str) -> str:
            return (date.fromisoformat(day) + timedelta(days=days)).isoformat()

        def moved(one: tuple[int, Any]) -> tuple[int, Any]:
            n, v = one
            return n, (*(there(x[:10]) + x[10:] for x in v[:2]), v[2]) if isinstance(v, tuple) else v

        line, all_ = self._line(mark), {}
        for m in sorted(line, key=lambda m: m == mark):
            for day, had in self.given.get(m, {}).items():
                all_.setdefault(there(day), {}).update({f: moved(v) for f, v in had.items()})
        self.given[mark] = all_
        self.gone |= {(mark, there(d)) for m, d in self.gone if m in line}
        mine = {k: v for k, v in self.dreamt.items() if k[0] == mark}
        self.dreamt = {k: v for k, v in self.dreamt.items() if k[0] != mark}
        for (_, day), own in mine.items():
            at = {k: there(v[:10]) + v[10:] for k, v in own.items() if k in ("start", "end") and v}
            self.dreamt[mark, there(day)] = own | at

    def _moved_with(self, mark: str, part: str, got: Any, back: bool = False) -> bool:
        """Whether a text said of a date, in a calendar that still had the series where it was, is on the date that this
        one became as a screen here moved the series. `back`: `part` is that other date."""
        day, _, name = part.rpartition(" ")
        if not day or name not in ("title", "location", "notes"):
            return False
        parts = self.said.get(mark, {})
        for o in parts.get("time", ()):
            if o.side != "hub" or not o.was or not o.now or o.was.start[:10] == o.now.start[:10]:
                continue
            days = date.fromisoformat(o.now.start[:10]) - date.fromisoformat(o.was.start[:10])
            before = (date.fromisoformat(day) - days).isoformat() if back else day
            s = (parts.get(f"{before} {name}") or [None])[-1]
            if s and s.side != "hub" and s.n > o.n and s.after == got and s.now and before in s.now.spans():
                return True
        return False

    def dream(self, mark: str, day: str, op: dict[str, Any]) -> None:
        """An edit of a date that is asleep, taken here. Nothing of it is to be seen yet, so `note` cannot tell."""
        put = op.get("set")
        had = self.dreamt.get((mark, day), {})
        if put is None:  # the date is to be as its series
            new: dict[str, Any] = {"": True}
        elif had.get("cancelled") or self.asleep.get((mark, day), {}) is None:  # an edit gives a cancelled date back
            new = dict(put)
        else:
            new = had | put
        self.dreamt[mark, day] = new
        self.give_asleep(mark, day, op)
        self.kinds["of a date that was asleep"] += 1
        self.asleep.pop((mark, day), None)
        if new.get("cancelled"):
            self.gone.add((mark, day))

    def _not_theirs(self, mark: str, day: str) -> set[str]:
        """What this was split from, if that has no such date (any more): what is said of it there is for this one."""
        gone = self.deleted.keys() | self.went_on.keys()
        line = self._line(mark) - {mark}
        return {m for m in line if m in gone or m not in self.agreed or day not in self.agreed[m].spans()}

    def _from_the_split(self, mark: str, day: str, name: str, got: Any, first: Ev) -> bool:
        """Whether a date is cancelled because a person cancelled it in the event that this one was split from, in a
        calendar that could not have the split or had not heard of it, and so still shows it there (docs/family.md:
        an edit of a date that a split has given to another event goes to that one). Not when the date had something
        of its own that the old event does not have there: "an edit beats a delete that did not know of it", and that
        is lost then."""
        # Those that had not got that date (again) here themselves: then it would be for them
        line = self._not_theirs(mark, day)
        if name in ("title", "location", "notes") and got is not None:
            old = [s for m in line for s in self.said.get(m, {}).get(f"{day} {name}", ())]
            s = max(old, key=lambda s: s.n) if old else None
            if s and s.side != "hub" and s.after == got and s.was and day in s.was.spans():
                self.judged["a date: given a text in the event it was split from, where that still has it"] += 1
                return True
        if name != "gone" or not got:
            return False
        for m in line:
            for s in self.said.get(m, {}).get(f"{day} gone", ()):
                if s.after and s.side != "hub" and (s.side in self.behind.get(m, ()) or m in self.went_on):
                    mine, theirs = first.dates.get(day) or {}, (s.was and s.was.dates.get(day)) or {}
                    fields = ("title", "location", "notes", "start", "end")
                    own = {f: mine[f] for f in fields if mine and mine[f] != on_that(first, day)[f]}
                    for f in ("title", "location", "notes"):  # and what it was given since, in this one
                        if (later := self.said.get(mark, {}).get(f"{day} {f}")) and later[-1].after is not None:
                            own[f] = later[-1].after
                    if all(f in theirs and squeeze(theirs[f]) == squeeze(v) for f, v in own.items()):
                        self.judged["a date: cancelled in the event it was split from, where that is as it was"] += 1
                        return True
        return False

    @staticmethod
    def _other_day(parts: dict[str, list[Said]], day: str, edits: list[Said]) -> bool:
        """Whether all edits of this date were made in a calendar that still showed it, after a screen here had given
        the series days without it, and before a screen moved the whole series by some days, which put one of its other
        dates on this day. That one is not the date they spoke of: that would be some days off, and there is none."""
        ours = [s for s in parts.get("time", ()) if s.side == "hub" and s.was and s.now and s.now.rule]
        for s in edits:
            before = [o for o in ours if o.n < s.n]
            moved = [o for o in ours if o.n > s.n and day not in o.was.spans() and day in o.now.spans()]
            if s.side == "hub" or not before or day in before[-1].now.spans() or not moved:
                return False
            if moved[0].was.start[:10] == moved[0].now.start[:10]:
                return False
        return bool(day and edits)

    def _there_and_edited(self, mark: str, day: str) -> bool:
        """Whether a person in a calendar saw this date, cancelled at rest, as one that is there, and gave it something.
        A calendar can show such a date for a moment while its series is moved (docs/family-google.md)."""
        for p, ss in self.said.get(mark, {}).items():
            for s in ss if p in {f"{day} {f}" for f in ("title", "location", "notes", "time")} else ():
                seen = s.was.dates.get(day, 0) if s.was and s.was.rule and day in s.was.spans() else None
                if s.side != "hub" and s.after is not None and seen is not None:
                    return True
        return False

    def _dreamt(self, mark: str, part: str, got: Any, e: Ev) -> bool:
        """Whether this is what somebody here said of the date while it was asleep."""
        day, _, name = part.rpartition(" ")
        own = self.dreamt.get((mark, day))
        if not day or own is None:
            return False
        self.silent["said of a date that was asleep"] += 1
        if name == "gone":
            return bool(got) == bool(own.get("cancelled"))
        if name == "time":
            if not own.get("start") and not own.get("end"):
                return got is None and "" in own
            on = {
                k: convert(own[k], HOME, e.tz) if len(own[k]) > 10 else own[k] for k in ("start", "end") if own.get(k)
            }
            x = e.dates.get(day) or on_that(e, day)
            return all(clean(x[k]) == clean(v) for k, v in on.items())
        want = own.get(name)
        if want is None:  # taken away, or not spoken of
            return got is None and ("" in own or name in own)
        return got == squeeze(want)[: 255 if name != "notes" else None] or (
            got is None and squeeze(want) == e.said()[name]
        )

    def verdict(self, hub: dict[str, Ev], skip: set[str]) -> list[tuple[str, str, str]]:
        """What is wrong: (kind, mark, words)."""
        out = []
        for mark in (self.exists | self.born.keys()) - self.shared:
            if mark in skip:
                continue
            dead, there = self.deleted.get(mark, []), mark in hub
            if mark in self.moved.values() and dead:  # a split at the first date: the event goes on under another name
                continue
            where, put = self.put_back.get(mark, ("", 0))
            heir, when, _ = self.went_on.get(mark, ("", 0, set()))
            if heir and when > put and not there and (heir in hub or heir in self.deleted):
                where = ""  # split from its first date after that: it goes on, all of it, under the other name
            goes_on = heir and not there and (heir in hub or heir in self.deleted)
            if where and not there and all(n < put for n, *_ in dead):
                if mark in self.unguarded:
                    self.limits["what was put back in Outlook was lost to our delete, without If-Match"] += 1
                else:
                    out.append(("lost", mark, f"put back in {where} after it was gone, and nobody deleted it since"))
            elif (early := self.early.get(mark)) and not there and dead and all(n < early[1] for n, *_ in dead):
                if goes_on and when > early[1]:
                    continue
                others = sorted({"here" if side == "hub" else f"in {side}" for _, side, _ in dead if side != early[0]})
                if others:
                    self.again[f"in {early[0]}, deleted {' and '.join(others)} too"] += 1
                else:
                    out.append(("lost", mark, f"put back in {early[0]}, and nobody deleted it anywhere else"))
            elif not dead:
                if not there:
                    out.append(("lost", mark, "nobody deleted it"))
                    continue
            elif len(dead) == 1:
                n, side, knew = dead[0]
                others = [s for parts in self.said.get(mark, {}).values() for s in parts if s.side != side]
                earlier = [s for parts in self.said.get(mark, {}).values() for s in parts if s.n < n]
                last = {s.part: s for s in earlier}  # of each part; what the one who deleted it had said is known
                last = {p: s for p, s in last.items() if s.side != side} | {s.part: s for s in others if s.n > n}
                own = {s.part for s in earlier if s.side == side}
                own |= {s.part for s in others if any(o.part == s.part and o.side != s.side for o in others)}
                first = {}
                for s in others:
                    first.setdefault((s.side, s.part), s.before)
                unseen = [
                    s
                    for s in last.values()
                    if (s.n > n or not knows(knew, s))
                    and s.part not in own  # two had changed it: only one can stay
                    and s.after != first[s.side, s.part]  # changed, and changed back
                    and (s.after is None or s.after != knew.get(s.part))  # to what the one who deleted it saw
                    and not knows_early(knew, s, self.said[mark])
                    and not self._went_along(mark, s, hub)
                ]
                after = [s for parts in self.said.get(mark, {}).values() for s in parts if s.n > n]
                known = self.unguarded.get(mark)
                between = known is not None and all(s.side == "outlook" and s.n > known for s in unseen)
                if unseen and not there and between:
                    self.limits["an edit in Outlook between our reading and our delete was lost"] += 1
                elif unseen and not there and any(s.part == "title" or " " not in s.part for s in unseen):
                    out.append(("edit lost to a delete", mark, f"{side} deleted without knowing of {unseen}"))
                if there and not others and not after and mark not in self.touched:
                    out.append(("back", mark, f"deleted in {side}, changed by nobody else"))
            elif there and self._again_by_one(mark, dead):
                out.append(("back", mark, f"deleted once more in {dead[-1][1]}, and nobody else did a thing with it"))
            elif there and not self.said.get(mark) and not self.born.get(mark) and mark not in self.touched:
                out.append(("back", mark, "deleted, and changed by nobody"))
            if there and not dead:
                out += self._parts(mark, hub[mark])
                out += self._unsaid(mark, hub[mark])
                out += self._named(mark, hub[mark])
                out += self._ended(mark, hub[mark])
                out += self._letters(mark, hub[mark])
        for mark in (self.exists | self.born.keys()) & self.shared - self.renamed - self.moved.keys():
            self.unjudged["an event in two calendars or split at its first date: only that it is there"] += 1
            if mark not in hub and mark not in self.deleted and mark not in self.moved.values():
                out.append(("lost", mark, "nobody deleted it, in either calendar"))
            if mark in hub:
                out += self._of_either(mark, hub[mark])
        for mark in hub.keys() - self.renamed:
            if mark not in self.ever:
                out.append(("made up", mark, "nobody made it"))
            elif mark not in self.exists and mark not in self.born and mark not in self.deleted and mark not in skip:
                out.append(("back", mark, "deleted in an earlier round"))
        return out

    def _line(self, mark: str) -> set[str]:
        """It, and what it was split from, and so on. A split takes along what is asleep."""
        marks, m = {mark}, mark
        while (m := self.came_from.get(m, "")) and m not in marks:
            marks.add(m)
        return marks

    def _woke(self, mark: str, day: str, f: str) -> set[str]:
        """The texts that this date may have been asleep with: its series did not have it when all was last at rest."""
        old = self.agreed.get(mark)
        if not day or not old or day in old.spans():
            return set()
        return {v for m in self._line(mark) for x, v in self.once.get((m, day), ()) if x == f}

    def _once_gone(self, mark: str, day: str) -> bool:
        """Whether a person ever cancelled this date, or one that a move of the series may have made this one."""
        marks = self._line(mark)
        if any((m, day) in self.gone for m in marks):
            return True
        return bool(marks & self.walked) and any(m in marks for m, _ in self.gone)

    def _of_either(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """An event of which nobody can say whose edits it gets: those of it, or of the one it came from. But every text
        in it is one that somebody gave one of them, or that they had before."""
        family = {mark}
        while more := {b for a, b in [*self.moved.items(), *((b, a) for a, b in self.moved.items())]
                       if a in family} - family:  # fmt: skip
            family |= more
        states = [v for m in family for ss in self.said.get(m, {}).values() for s in ss for v in (s.was, s.now) if v]
        states += [self.agreed[m] for m in family if m in self.agreed]
        states += [self.made[m][1] for m in family if m in self.made]
        if not states or self.renamed & family:
            self.unjudged["  of them not even whether each text is one that somebody gave it"] += 1
            return
        self.judged["an event in two calendars or split at its first date: each text"] += 1
        for f in ("title", "location", "notes"):
            limit = 255 if f != "notes" else None
            known = {
                squeeze(v)[:limit] for x in states for v in (getattr(x, f), *(d[f] for d in x.dates.values() if d))
            }
            for day, got in [("", getattr(e, f)), *((d, x[f]) for d, x in e.dates.items() if x)]:
                text = squeeze(got)[:limit]
                if day and any(self._was_given(m, f"{day} {f}", text, e) for m in family):
                    continue
                if text not in known | {v[:limit] for v in self._woke(mark, day, f)}:
                    yield "nobody's value", mark, f"{day} {f} is {got!r}, of {sorted(known)}, any of {sorted(family)}"

    def _again_by_one(self, mark: str, dead: list[tuple[int, str, dict[str, Any]]]) -> bool:
        """Deleted, put back and deleted again, all by the same side, and nobody else touched it: then it is gone."""
        n, side, _ = dead[-1]
        born, said = self.born.get(mark, []), [s for ss in self.said.get(mark, {}).values() for s in ss]
        if mark in self.touched or mark in self.put_back or mark in self.early or not born:
            return False
        return all(x[1] == side and x[0] <= n for x in [*born, *dead]) and all(
            s.side == side and s.n <= n for s in said
        )

    def name_here(self, mark: str, day: str, op: dict[str, Any], e: Ev) -> None:
        """docs/family.md says of hours, and the same holds of texts: what somebody names for one date is its own, also
        when it is what its series says. Until somebody says another thing of it."""
        if (put := op.get("set")) is None or put.get("cancelled"):
            self.named_here.pop((mark, day), None)
            return
        now = e.said()
        had = self.named_here.setdefault((mark, day), {})
        for f in TEXTS:
            if f in put:
                had.pop(f, None)
                text = squeeze(put[f] or "")[: 255 if f != "notes" else None]
                if put[f] is not None and now.get(f"{day} {f}", now[f]) == text:
                    had[f] = text

    def _named(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """Whether each text that somebody here named for one date is there, whatever became of the series since."""
        said, now, days = self.said.get(mark, {}), e.said(), e.spans() if e.rule else {}
        odd = self.stepped | self.renamed | self.touched | self.moved.keys() | set(self.moved.values()) | self.shared
        if mark in odd or mark in self.deleted or mark in self.born or "time" in said:
            return
        for (m, day), own in self.named_here.items():
            if m != mark or day not in days or f"{day} gone" in said or f"{day} gone" in now:
                continue
            for f, text in own.items():
                part = f"{day} {f}"
                if f not in said or (part in said and (mark, part) not in self.echoes) or (mark, part) in self.raced:
                    continue
                self.silent["a date: a text that was named here, its series has another now"] += 1
                if (got := now.get(f"{day} {f}", now[f])) != text:
                    yield "edit lost", mark, f"{day} {f} was named here, {text!r}, and is {got!r}: {said[f]}"

    def _ended(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """A calendar ended the series, and here it got another time or rule, and neither had heard of the other: both
        stand. It is as it was made here, up to the last day that was given there."""
        times = self.said.get(mark, {}).get("time", [])
        odd = self.stepped | self.renamed | self.touched | self.moved.keys() | set(self.moved.values()) | self.shared
        if len(times) != 2 or mark in odd or mark in self.deleted or mark in self.born or not e.rule:
            return
        here, there = sorted(times, key=lambda s: s.side != "hub")
        if here.side != "hub" or there.side == "hub" or here.before != there.before or not (here.after and there.after):
            return
        (first, clock, days), (then, its_clock, left), new = there.before, there.after, here.after
        if (then, its_clock) != (first, clock) or not left or left != days[: len(left)] or len(left) == len(days):
            return  # it did more than end it
        want, now = [d for d in new[2] if d <= left[-1]], e.said()["time"]
        if not want or (new[2] == days[: len(new[2])] and new[0] == first):
            return  # ended here too, or begun after that day
        self.judged["a series: ended there, and another time or rule here"] += 1
        fits = now[2][: len(want)] == tuple(want) and now[2] == new[2][: len(now[2])] and now[2][-1] < days[len(left)]
        if now[0] != new[0] or not fits:
            yield "edit lost", mark, f"ended there on {left[-1]} and changed here, and not both stand: {[here, there]}"

    def _unsaid(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """What is another than when all was last at rest, or than it was made, and nobody said so. When a side moves
        the series, what became of its dates there is said by it as well (`note`)."""
        old, parts = self.agreed.get(mark), self.said.get(mark, {})
        since, first = self.made.get(mark, (0, None)) if old is None else (0, old)  # then `_parts` has what it was made
        if first is None or mark in self.renamed or mark in self.moved or mark in self.moved.values():
            return
        spoken = parts.keys()
        was, now, before, days = first.said(), e.said(), first.spans(), e.spans()
        states = [first, *(v for ss in parts.values() for s in ss if s.n > since for v in (s.was, s.now) if v)]
        for (m, day), own in self.asleep.items():
            if m != mark or mark in self.stepped or day not in days or any(p.startswith(day) for p in spoken):
                continue
            if not e.rule:  # an event that no longer repeats has no dates, also not the one it is on: still asleep
                continue
            self.silent["of a date that was asleep"] += 1
            if own is None and f"{day} gone" not in now:
                yield "changed by nobody", mark, f"{day} was cancelled before its series left it out, and is there"
            elif own and f"{day} gone" not in now:
                got = {f: now.get(f"{day} {f}", now[f]) for f in own}
                if got != own:
                    yield "changed by nobody", mark, f"{day} had {own} before its series left it out, and now {got}"
        for (m, day), own in self.dreamt.items():  # what was said here of a date while it was asleep has to be there
            if m != mark or mark in self.stepped or day not in days or any(p.startswith(day) for p in spoken):
                continue
            if not e.rule:
                continue
            for part in ["gone"] if own.get("cancelled") else [f for f in ("title", "location", "notes") if f in own]:
                if not self._dreamt(mark, f"{day} {part}", now.get(f"{day} {part}"), e):
                    yield (
                        "edit lost",
                        mark,
                        f"{day} {part} was said here while it was asleep: {own}; now {now.get(f'{day} {part}')!r}",
                    )
        for part in {**was, **now}:
            day, _, name = part.rpartition(" ")
            if day in days and f"{day} gone" in spoken and name in ("title", "location", "notes") and part in now:
                # It was cancelled, or put back: with what it or its series ever had, and not with what nobody ever said
                ever = {x for v in states for x in (v.said()[name], v.said().get(part))}
                ever |= {v for m in self._line(mark) for x, v in self.once.get((m, day), ()) if x == name}
                if part not in spoken and now[part] not in ever and not self._was_given(mark, part, now[part], e):
                    yield "changed by nobody", mark, f"{part} is {now[part]!r}, which nobody gave it; {self._all(mark)}"
            if part in spoken or (day and (f"{day} gone" in spoken or day not in days)):
                continue
            if day and name != "gone" and self._left_behind(mark, part, e, first, states):
                yield (
                    "changed by nobody",
                    mark,
                    f"{part} is {now[part]!r}, which it only copied of its series before that was changed here; "
                    f"{self._all(mark)}",
                )
                continue
            if day and day not in before and (part not in now or name != "gone" or self._once_gone(mark, day)):
                # docs/family.md: what was once said of it was dormant. But nobody ever cancelled some
                self.unjudged["a date: what it has, that its series did not have before"] += 1
                continue
            how = "made" if since else "of a series that was moved" if day and "time" in spoken else "at rest"
            self.silent[how] += 1
            a, b = was.get(part), now.get(part)
            if a == b:
                continue
            if day and name != "gone":  # it may be as the series has it, or was: then that shows once it is another
                base, own = (before.get(day), days[day]) if name == "time" else (was[name], now[name])
                if (b or own) == (a or own) or (day in first.dates and (b or own) == (a or base)):
                    continue
                x, y = first.dates.get(day), e.dates.get(day)
                alike = name == "time" and x and y and (x["start"], x["end"]) == (y["start"], y["end"])
                if alike and (a is not None or own != base):
                    continue  # the same on the clock: the series has another zone
                # (Else it was saved as it was, at the moment of its series. That is when it was, and the date is not.)
                # An exception keeps what it copied of its series. Not where it had its own: what a person saved a date
                # with may be what a write of ours, stopped halfway, had left of it
                if a is None and (b or own) in [_own(v, day, name) for v in states if v.dates.get(day)]:
                    self.unjudged[
                        f"a date: {name}, which it copied of its series when somebody changed something else"
                    ] += 1
                    continue
                # Or what the series had since, if the date became one only then, and people in Outlook changed the
                # series last: Outlook leaves its exceptions as they are. Whoever changes it here means them too
                texts = parts.get(name, ()) if name != "time" and any(v.dates.get(day) for v in states) else ()
                if a is None and texts and texts[-1].side == "outlook" and (b or own) in [s.after for s in texts]:
                    self.unjudged[f"a date: {name}, that Outlook keeps when its series is changed"] += 1
                    continue
            if self._dreamt(mark, part, b, e) or self._from_the_split(mark, day, name, b, first):
                continue
            if b is not None and self.named_here.get((mark, day), {}).get(name) == b:
                self.judged["a date: a text that was named here as its series had it"] += 1
                continue
            if self._was_given(mark, part, b, e) or self._moved_with(mark, part, b, back=True):
                continue
            if name == "gone" and not b and self._there_and_edited(mark, day):
                self.judged["a date: cancelled, seen again there for a moment and then edited: the edit wins"] += 1
                continue
            if since and name == "time" and mark in self.dropped and b in self.times.get((mark, day), ()):
                self.judged["a date: with the time it had before its event was deleted"] += 1
                continue
            if since and name == "gone" and b and mark in self.dropped and (mark, day) in self.gone:
                # Put back by one who had not heard of the cancel, and it comes with what its dates had (docs/family.md)
                self.judged["a date: cancelled before its event was deleted, and put back without that"] += 1
                continue
            yield "changed by nobody", mark, f"{part} was {a!r} and is {b!r}; {how}; said: {sorted(spoken)}"

    def rest(self, hub: dict[str, Ev]) -> None:
        """All is at rest, and right. What a date has that its series no longer reaches is kept (docs/family.md, The
        record: dormant), and has to be there when the series reaches it again."""
        said = [(m, v) for m, ps in self.said.items() for ss in ps.values() for s in ss for v in (s.was, s.now) if v]
        for mark, e in [*hub.items(), *said]:
            for day, x in e.dates.items():
                texts = {(f, squeeze(x[f])) for f in ("title", "location", "notes")} if x else set()
                self.once.setdefault((mark, day), set()).update(texts)
                if x:
                    self.times.setdefault((mark, day), set()).add(e.said().get(f"{day} time"))
        odd = self.stepped | self.renamed | self.moved.keys() | set(self.moved.values()) | self.shared
        self.asleep = {k: v for k, v in self.asleep.items()
                       if k[0] in hub and k[0] not in odd
                       and not (hub[k[0]].rule and k[1] in hub[k[0]].spans())}  # fmt: skip
        for mark, e in hub.items():
            old, parts = self.agreed.get(mark), self.said.get(mark, {})
            if not old or not old.rule or mark in odd:
                continue
            was, before, days = old.said(), old.spans(), e.spans() if e.rule else {}
            for day, x in old.dates.items():
                if day not in before or day in days or (mark, day) in self.dreamt:
                    continue
                # Not seen any more by the one who changed the series: that is no wish
                if any(s.after is not None or not s.now or day in s.now.spans()
                       for p, ss in parts.items() if p.startswith(day) for s in ss):  # fmt: skip
                    continue
                if mark in self.anew and day in self.anew[mark].spans() and day not in self.anew[mark].dates:
                    continue  # docs/family.md, What belongs to something
                own = {f: was[f"{day} {f}"] for f in ("title", "location", "notes") if f"{day} {f}" in was}
                if own or x is None:
                    self.asleep[mark, day] = None if x is None else own
        self.agreed = dict(hub)
        for mark, table in self.given.items():  # two may have spoken of a date: what holds is what it has now
            for day, had in table.items() if mark in hub and hub[mark].rule else ():
                if day not in hub[mark].spans() or (x := hub[mark].dates.get(day, {})) is None:
                    continue
                own = hub[mark].said()
                for f, (n, _) in had.items():
                    v = own.get(f"{day} {f}")
                    had[f] = n, (x["start"], x["end"], hub[mark].tz) if v and f == "time" else v
        for (m, d), x in [*self.named_here.items()]:
            if not (e := hub.get(m)):
                continue  # deleted: who puts it back gets its dates as they were
            shows = e.said()
            own = {f: t for f, t in x.items() if shows.get(f"{d} {f}", shows[f]) == t}
            if e.rule and d in e.spans() and f"{d} gone" not in shows and own:
                self.named_here[m, d] = own
            else:
                del self.named_here[m, d]
        self.dreamt = {
            k: v for k, v in self.dreamt.items() if k[0] in hub and not (hub[k[0]].rule and k[1] in hub[k[0]].spans())
        }

    def _letters(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """The same to the letter: line ends and spaces, the zone by its name, the rule as it was written. The others
        cannot always say these, and that must not come back here."""
        old, parts = self.agreed.get(mark), self.said.get(mark, {})
        if not old or mark in self.renamed or mark in self.moved or mark in self.moved.values():
            return
        for f in LETTERS:
            if (mark, f) not in self.spelled and (f if f in ("title", "location", "notes") else "time") not in parts:
                self.silent["to the letter"] += 1
                a, b = ((x if twice(x, v.tz) else clean(x)) if f in ("start", "end") else x
                        for v in (old, e) for x in (getattr(v, f),))  # fmt: skip
                if f == "tz" and mark in self.named and clocks(a) == clocks(b):
                    continue  # which of its names it has on which side is nobody's loss
                if f == "rule" and a and b and sorted(a.split(";")) == sorted(b.split(";")):
                    continue  # RFC 5545, 3.3.10: its parts mean the same in any order
                if a != b:
                    yield "changed by nobody", mark, f"to the letter: {f} was {a!r} and is {b!r}; said: {sorted(parts)}"

    def _went_along(self, mark: str, s: Said, hub: dict[str, Ev]) -> bool:
        """Whether this edit of an event that was deleted, and then split from its first date by one who did not know
        that, is in the new one: as it was said, or because the split or somebody later said another thing."""
        new, n, put = self.went_on.get(mark, ("", 0, set()))
        if not new:
            return False
        if new not in hub:
            return new in self.deleted
        again = any(x.n > n for x in self.said.get(new, {}).get(s.part, ()))
        return again or s.part in put or knows(hub[new].said(), s)

    def _from_old(self, mark: str, s: Said, got: Any) -> bool:
        """Whether a part has what others said of the event this one goes on for (`_went_along`)."""
        for old, (new, n, _) in self.went_on.items():
            if new != mark or s.n != n:
                continue
            said = [x for x in self.said.get(old, {}).get(s.part, ()) if x.side != "hub"]
            if any(x.after == got for x in said) or (old, s.part) in self.loose:
                return True
            if s.part == "time" and got and s.after:  # of the time and the rule, each from one of the two
                values = [s.after, *(x.after for x in said if x.after)]
                return len(values) > 1 and all(any(v[i] == got[i] for v in values) for i in range(3))
        return False

    def _only_cut_off(self, mark: str, e: Ev, part: str, edits: list[Said]) -> Any:
        """What a date had when all was last at rest, if since then somebody made its series end before it and nobody
        said a thing of the date itself, and the series has it now all the same: that was dormant (docs/family.md), and
        has to be back. Not after "this and all later dates", nor where an app dropped it as it moved the series."""
        day, old = part.rpartition(" ")[0], self.agreed.get(mark)
        if not day or not old or not e.rule or day not in e.spans() or part not in old.said():
            return None
        odd = self.stepped | self.renamed | self.touched | self.moved.keys() | set(self.moved.values()) | self.shared
        spoken = [s for p, ss in self.said[mark].items() if p.startswith(f"{day} ") for s in ss]
        if mark in odd or any(s.after is not None or not s.now or day in s.now.spans() for s in spoken):
            return None
        if (mark, day) in self.dreamt:  # and who still saw it here has changed it since
            return None
        return old.said()[part]

    def _begins_later(self, mark: str, s: Said, got: Any) -> bool:
        """Whether these are the same dates but for the first ones, which that calendar has as cancelled, and which the
        event never had here: a series whose first time the clocks skip is written to Google as one that begins a step
        earlier, without that date (docs/family-google.md). Who gives it another end there has not asked for it."""
        here = self.agreed.get(mark)
        if s.side == "hub" or not s.now or not s.now.rule or not here or got is None:
            return False
        spans, known = s.now.spans(), here.spans()
        days = list(spans)
        while days and days[0] not in known and days[0] in s.now.dates and s.now.dates[days[0]] is None:
            days.pop(0)
        return 0 < len(days) < len(spans) and got == (spans[days[0]], s.now.said()["time"][1], tuple(days))

    def _half_written(self, mark: str, edits: list[Said]) -> list[Any]:
        """The times this event may have, if a person moved it while the app showed a series without its rule: Outlook
        gives cancelled dates back only when the rule is taken off and set again, in two writes. Nobody took the rule
        away then, so it has to be there still, from the new time on. Empty: it was not so."""
        now, last = edits[-1].now, edits[-1]
        single = [*itertools.takewhile(
            lambda s: s.side == last.side and s.was and s.now and not s.was.rule and not s.now.rule, reversed(edits)
        )][::-1]  # fmt: skip
        if not now or not single:
            return []
        # The rule is one that the series had until then, by whoever gave it
        olds = [s.now for s in edits[: -len(single)] if s.now] or [self.agreed.get(mark)]
        along: list[str] = []
        for old in olds:
            if not old or not old.rule or single[0].was.start != old.start:  # type: ignore[union-attr]
                continue
            # Who moves the first date to a day that the rule does not have moves the rule along (docs/family.md)
            n = (date.fromisoformat(now.start[:10]) - date.fromisoformat(old.start[:10])).days
            names = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
            days = re.search(r"BYDAY=([A-Z,]+)", old.rule) if "FREQ=WEEKLY" in old.rule else None
            mine = [old.rule]
            if days:
                moved = {names[(names.index(d) + n) % 7] for d in days[1].split(",")}
                mine.append(old.rule.replace(days[1], ",".join(d for d in names if d in moved)))
            if re.search(r"FREQ=(YEARLY|MONTHLY)", old.rule) and re.search(r"BYDAY=-?\d?[A-Z]{2}(;|$)", old.rule):
                mine.append(self._same_weekday(old.rule, now.start))  # the first Saturday of January, as a screen does
            for rule, end in [(x, m[1]) for x in mine if n and (m := re.search(r"UNTIL=(\d{8})", x))]:  # its last date
                until = date(int(end[:4]), int(end[4:6]), int(end[6:])) + timedelta(days=n)
                mine.append(re.sub(r"UNTIL=[^;]*", f"UNTIL={until:%Y%m%d}", rule))
            along += mine
        if not along:
            return []
        rules = self._rules([*along, *self.ends.get(mark, ())], [now.start])
        return [replace(now, rule=r).said()["time"] for r in rules]

    @staticmethod
    def _same_weekday(rule: str, start: str) -> str:
        """A yearly rule like the fourth Thursday of April, for another first date: the weekday in the month that it
        is, and the last one only if it was the last before, or if it is a fifth."""
        on = date.fromisoformat(start[:10])
        nth = (on.day - 1) // 7 + 1
        last = (on + timedelta(days=7)).month != on.month and ("=-1" in rule or nth == 5)
        rule = re.sub(r"BYDAY=-?\d?[A-Z]{2}", f"BYDAY={-1 if last else nth}{DAYS[on.weekday()]}", rule)
        rule = re.sub(r";BYSETPOS=-?\d", "", rule)  # as Outlook has it
        return re.sub(r"BYMONTH=\d+", f"BYMONTH={on.month}", rule)

    @staticmethod
    def _cut_short(parts: dict[str, list[Said]], want: Any, got: Any) -> bool:
        """Whether the series only begins later than said because people cancelled each of its dates until then. What
        there is to see is the same, and `compare` looks at that."""
        if not want[0] or not got[0] or isinstance(want[0][0], str) or want[1] != got[1] or not got[2]:
            return False
        before = [d for d in want[2] if d < got[2][0]]
        return (
            bool(before)
            and want[2][len(before) :] == got[2]
            and same_hour(want, got)
            and want[0][1] - want[0][0] == got[0][1] - got[0][0]
            and all(f"{d} gone" in parts and parts[f"{d} gone"][-1].after for d in before)
        )

    def _further(self, mark: str, part: str) -> list[Said]:
        """What was said of this date before its event came out of one that had come out of another itself: who had not
        heard of the splits said it of the first of them, and it goes to the one that has the date now (docs)."""
        out: list[Said] = []
        mark = self.moved.get(mark, "")
        while " " in part and (mark := self.moved.get(mark, "")):
            out += self.said.get(mark, {}).get(part, ())
        return out

    def _parts(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]] | list[tuple[str, str, str]]:
        out, now = [], e.said()
        parts = self.said.get(mark, {})
        time_sides = {s.side for s in parts.get("time", ())}
        origin = self.said.get(self.moved.get(mark, ""), {})
        for part, edits in parts.items():
            self.fields += 1
            sides = {s.side for s in edits}
            if part == "time" and (bare := [s for s in edits if (s.n, mark) in self.zoned]):
                # docs/family.md: another zone for a single event that still begins and ends when it did is no new time
                self.judged["a move, and a save here with only another zone"] += 1
                real = [s for s in edits if s not in bare]
                if real and now[part] in [s.after for s in bare] and now[part] not in [s.after for s in real]:
                    out.append(
                        ("edit lost", mark, f"{part} is {now[part]!r}, as one had it who saved only the zone: {real}")
                    )
                    continue
            others = [s for ss in origin.values() for s in ss] + self._further(mark, part)
            if (mark, part) in self.loose or any(s.side not in sides for s in others):
                self.contested += 1
                out += self._nobodys(mark, e, part, edits)
                continue
            if had := self._only_cut_off(mark, e, part, edits):
                self.judged["a date: what it had before its series was cut short and went on"] += 1
                if part not in now and now.get(part.rpartition(" ")[2]) != had:  # or it is as its series now
                    out.append(("edit lost", mark, f"{part} was {had!r}, and is not: {edits}"))
                    continue
            chain = all(b.before == a.after for a, b in itertools.pairwise(edits))
            chain = chain and not (part == "time" and self.unshown.get(mark, set()) - {edits[-1].side})
            back: list[int] = []
            if len(sides) > 1:  # back to an earlier value: whether the one who did so knew of the other, nobody can say
                values = [edits[0].before, *(s.after for s in edits)]
                back = [i for i, v in enumerate(values) if v in values[:i]]
                # But one does say it: the last, when they undo what had come to them from another side
                chain = chain and (not back or (back == [len(edits)] and self._undone(edits)))
            day, _, name = part.rpartition(" ")
            if day:
                around = {s.side for p, ss in parts.items() if p.startswith(day) for s in ss}
                if (mark, part) in self.echoes:  # nobody spoke of this date: who changes it with the series may
                    around |= {s.side for s in parts.get(name, ())}
                alone = not time_sides and not any(p != part and p.startswith(day) for p in parts)
                chain = chain and (len(around | time_sides) == 1 or (bool(back) and alone))
            if not chain:
                self.contested += 1
                out += self._nobodys(mark, e, part, edits)
                continue
            want = edits[-1].after
            if part == "time" and len(sides) == 1 and (whole := self._half_written(mark, edits)):
                self.judged["a time given to a series while it had no rule in between"] += 1
                if now[part] not in whole:
                    out.append(("edit lost", mark, f"{part} is {now[part]!r}, not one of {whole!r}: {edits}"))
                continue
            if not day:
                got = now[part]
            else:
                if not e.rule or day not in e.spans():
                    continue
                gone = f"{day} gone" in now
                if name == "gone":
                    got, last = gone or None, edits[-1].now
                    if got and want is None and last and day not in last.spans():
                        # Nobody took the cancel back: the series was cut short before it, and goes on now
                        if "hub" in (held := self.held.get((mark, day), set())):
                            self.judged["a date: a cancel that was asleep"] += 1  # docs/family.md: kept
                            continue
                        if held:
                            where = " and ".join(sorted(held))
                            self.unjudged[
                                f"a date that was left out, and is cancelled again: {where} still had that"
                            ] += 1
                            continue
                elif gone:
                    continue
                else:
                    got = now.get(part)
                    if want is None or got is None:  # as the series has it
                        base = e.spans()[day] if name == "time" else now[name]
                        seen = edits[-1].now if want is None and name != "time" else None
                        if seen and got is not None and got != base and got == seen.said()[name]:
                            # Who took it away saw another text in the series, that somebody else was changing then
                            self.judged["a date: with what its series had as its own was taken away"] += 1
                            continue
                        want, got = base if want is None else want, base if got is None else got
            if part == "time" and got != want and (got == edits[-1].shown or self._cut_short(parts, want, got)):
                continue
            if part == "time" and got != want and self._begins_later(mark, edits[-1], got):
                continue
            if got != want and (mark, part) in self.echoes and part not in now:
                continue  # it is as its series, whose text was changed: nobody had given the date the old one
            if got != want and not (len(edits) == 1 and self._from_old(mark, edits[0], got)):
                if self._in_the_instant(mark, part, edits, now, got):
                    continue
                if (edits[-1].n, mark, part) in self.along and got == edits[-1].before:
                    continue  # Google wrote over it: the date may keep what a person had given it
                out.append(("edit lost", mark, f"{part} is {got!r}, not {want!r}: {edits}"))
        return out

    @staticmethod
    def _undone(edits: list[Said]) -> bool:
        """Whether the last one took back what another side had said, and had it only from there."""
        *_, other, last = edits
        return other.side != last.side and all(s.after != last.before for s in edits[:-1] if s.side == last.side)

    def _in_the_instant(self, mark: str, part: str, edits: list[Said], now: dict[str, Any], got: Any) -> bool:
        """Lost because it was said between our last read of the event and a write of ours to its series, which wrote
        over it. Only when that was the last word on this part, and it is now as it was here then, or as its series."""
        at, left, why = self.raced.get((mark, part), (0, "", ""))
        last, field_ = edits[-1], part.rpartition(" ")[2]
        was, when = self.wrote.get((mark, field_), (None, 0.0))
        if " " in part and last.side == "google" and last.after == was and 0 <= last.at - when <= 5:
            at, why = last.n, INSTANT_OLD
        if at != edits[-1].n or not (got == left or part not in now):
            return False
        day, _, name = part.rpartition(" ")
        if day and name != "gone" and f"{day} gone" in now:
            return False  # what it had may be lost so, but not the date itself, however Google came to cancel it
        for f in ("title", "location", "notes") if name == "gone" else ():  # and nothing else happened to that date
            said = [s.after for s in self.said[mark].get(f"{day} {f}", ())]
            states = [self.agreed.get(mark), *(v for s in self._all(mark) for v in (s.was, s.now))]
            some = [x for v in states if v for x in (v.said()[f], v.said().get(f"{day} {f}"))]
            if now.get(f"{day} {f}", now[f]) not in [now[f], *said, *some]:
                return False
        self.instant.append((mark, part, f"it is {got!r}, not {edits[-1].after!r}, said in the same instant", why))
        return True

    def _nobodys(self, mark: str, e: Ev, part: str, edits: list[Said]) -> Iterator[tuple[str, str, str]]:
        """Two sides changed this part, or one did and another what it depends on. Which of them holds is not
        judged here, but what there is now has to be what one of them said, or what docs/family.md makes of both."""
        day, _, name = part.rpartition(" ")
        now, parts, days = e.said(), self.said[mark], e.spans()
        origin = self.said.get(self.moved.get(mark, ""), {})
        edits = [*edits, *origin.get(part, ()), *self._further(mark, part)]
        what = f"{'a date: ' * bool(day)}{name}"
        if day and mark in self.moved.values():  # what others say of the later dates is for the new one
            self.unjudged[f"{what}, of a series that was split"] += 1
            return
        # An event that no longer repeats has no dates, also not the one it is on (docs/family.md: dormant)
        if day and name in ("title", "location", "notes") and (not e.rule or day not in days):
            yield from self._kept(mark, e, part, edits)
            return
        if day and (not e.rule or day not in days or (name != "gone" and f"{day} gone" in now)):
            self.unjudged[f"{what}, that is not there"] += 1
            return
        self.judged[what] += 1
        at = {s.n for p in ("time", f"{day} gone") for s in parts.get(p, ())}
        # What a service dropped when it moved a series, and what went with a date that is there again
        values = [s.after for s in edits] + [
            s.before
            for s in edits
            if (mark, part) in self.loose
            or origin
            or (day and s.n in at)
            or (not day and mark in self.unshown)
            or (s.n, mark, part) in self.along  # Google wrote over it: the date may keep what a person had given it
        ]
        got = now.get(part)
        if day and name != "gone":
            base = days[day] if name == "time" else now[name]
            got, values = got or base, [v or base for v in values]
        elif day and got is None and self._wanted(mark, day, edits):
            return  # who changes a date that another cancels wants it (docs/family.md: the edit wins)
        elif day and got is None and all(s.after and s.was and day in s.was.spans() for s in edits) and not origin:
            # Of a date that its series did not have, nobody asked for the cancel: an old one came along with a rule
            states = [v for s in parts.get("time", ()) for v in (s.was, s.now) if v]
            if (mark, part) in self.loose or any(day not in v.spans() for v in states):
                self.unjudged["a date: cancelled, and there again since somebody's series did not have it"] += 1
                return
            if self._in_the_instant(mark, part, edits, now, got):
                return
            yield "cancel lost", mark, f"{day} is there again, and nobody spoke of it: {edits}; {self._all(mark)}"
            return
        elif (
            day
            and got
            and not origin
            and all(s.before and not s.after and s.now and day in s.now.spans() for s in edits)
            and not {s.n for s in edits} & {s.n for s in parts.get("time", ())}
        ):
            # They only put it back, and it is there, whatever its series was given meanwhile. Not when they moved the
            # series: then the service brings them all back by itself, and nobody asked for that
            if self._in_the_instant(mark, part, edits, now, got):
                return
            yield "cancelled again", mark, f"{day} was put back, and nobody cancelled it: {edits}; {self._all(mark)}"
            return
        elif day and got and (s := self._edited_after(mark, day, edits)):
            yield "cancelled over an edit", mark, f"{day}, of {edits} and then {s}"
        if part not in now and name in ("title", "location", "notes") and self._other_day(parts, day, edits):
            self.judged["a date: of a day that the series lost here before, and got anew as it was moved"] += 1
            return
        if day and got not in values and (mark, part) in self.echoes and part not in now:
            return  # it is as its series, whose text was changed: nobody had given the date the old one
        if got in values and got != values[len(edits) - 1] and self._newest(mark, part, edits):
            if self._in_the_instant(mark, part, edits, now, now.get(part)):
                return
            late = [
                n
                for s in edits
                if s.after == got and s.side != "hub" and (n := self.saved.get((mark, s.side), 0)) > edits[-1].n
            ]
            if late:  # docs/family.md: a calendar has one time for an event, also when it was only saved again
                self.unjudged[
                    "which of two texts is the newer: the older was saved once more, unchanged, after it"
                ] += 1
            else:
                yield "an older one won", mark, f"{part} is {got!r}, of {edits}"
        if got in values or (
            part == "time" and (got in [s.shown for s in edits] or self._mixed(edits, got, self.ends.get(mark, ())))
        ):
            return
        if part == "time" and any(self._cut_short(parts, v, got) for v in values if v):
            return
        if part == "time" and got in self._half_written(mark, edits):
            self.judged["a time given to a series while it had no rule in between"] += 1
            return
        if day and name == "time" and self._mixed_date(e, day, edits):
            return
        if part == "time" and any(self._begins_later(mark, s, got) for s in edits):
            return
        if self._in_the_instant(mark, part, edits, now, now.get(part)):
            return
        if self._was_given(mark, part, now.get(part), e):
            return
        if part not in now and self._moved_with(mark, part, edits[-1].after) and self._is_moved(mark, part, e, edits):
            self.judged["a date: said where the series still was, and it is where the series went"] += 1
            return
        what = f"{part} is {brief(e) if name == 'time' else got!r}"
        yield "nobody's value", mark, f"{what}, of {edits}; the whole: {self._all(mark)}"

    def _is_moved(self, mark: str, part: str, e: Ev, edits: list[Said]) -> bool:
        """And that other date has it."""
        day, _, name = part.rpartition(" ")
        now = e.said()
        for o in self.said[mark].get("time", ()):
            if o.side == "hub" and o.was and o.now:
                days = date.fromisoformat(o.now.start[:10]) - date.fromisoformat(o.was.start[:10])
                there = (date.fromisoformat(day) + days).isoformat()
                if days and there in e.spans() and now.get(f"{there} {name}", now[name]) == edits[-1].after:
                    return True
        return False

    def _all(self, mark: str) -> list[Said]:
        return [s for ss in self.said[mark].values() for s in ss]

    def _kept(self, mark: str, e: Ev, part: str, edits: list[Said]) -> Iterator[tuple[str, str, str]]:
        """The series has this date no longer, by an edit of one who did not know of these. Then what they said of the
        date is asleep here (docs/family.md): nobody sees it, but it has to be there when the date is. Judged when all
        that was said of it is a text, by people who wanted it."""
        day, _, name = part.rpartition(" ")
        parts, limit = self.said[mark], 255 if name != "notes" else None
        spoken = [s for p, ss in parts.items() if p.startswith(day) for s in ss]
        mine = self.stored.get(mark)
        if (
            mine is None
            or mark in self.stepped | self.touched | self.unshown.keys()
            or any(s.after is None for s in spoken)
            or any((mark, p) in self.loose or (mark, p) in self.echoes for p in parts if p.startswith(day))
        ):
            self.unjudged[f"a date: {name}, that is not there"] += 1
            return
        if (mark, day, name) in self.written_over:
            self.unjudged[
                f"a date: {name}, that is not there, and that the app wrote over with that of the series"
            ] += 1
            return
        self.judged["a date: a text that is asleep"] += 1
        got = mine.get(day)
        text = None if got is None else squeeze(str(got.get(name) or ""))[:limit]
        if (got is None or name not in got) and e.said()[name] in [s.after for s in edits if s.n == edits[-1].n]:
            self.judged["a date: asleep, and given just the text that its series has"] += 1
            return
        if got is None or name not in got or text not in [s.after for s in edits]:
            if text is None and self._in_the_instant(mark, part, edits, e.said(), None):
                return
            yield "edit lost", mark, f"{part}, asleep, is {got!r} in the store, of {edits}"

    def _wanted(self, mark: str, day: str, cancels: list[Said]) -> bool:
        """Whether anybody else spoke of a date that one side cancelled. Who gives the whole series another text does
        not: the date then shows what it did, or the service gives it the new text too."""
        sides, moved, last = {s.side for s in cancels}, False, max(s.n for s in cancels)
        for p, ss in self.said[mark].items():
            if not p.startswith(f"{day} ") or (mark, p) in self.echoes:
                continue
            # Or the same one, later: the date was there again
            others = [s for s in ss if (s.side not in sides or len(sides) > 1) or (s.n > last and s.after is not None)]
            others = [s for s in others if (s.n, mark, p) not in self.along]
            if others and (mark, p) not in self.loose:
                return True
            moved = moved or bool(others)
        if moved:
            self.unjudged["a date: cancelled, and there again since its series was moved"] += 1
        return moved

    def _edited_after(self, mark: str, day: str, edits: list[Said]) -> Said | None:
        """An edit of a date by one who still had it, after all the others had cancelled it: then it stays."""
        parts, last = self.said[mark], max(s.n for s in edits)
        if mark in self.touched or "time" in parts or self.moved.get(mark):
            return None
        # What the date shows after a change of the series there only because it showed that before is no edit of it
        parts = {p: ss for p, ss in parts.items() if (mark, p) not in self.echoes}
        later = [
            s
            for p, ss in parts.items()
            if p.startswith(f"{day} ") and not p.endswith("gone")
            for s in ss
            if (s.n, mark, p) not in self.along  # nor what the service wrote over there when the series was changed
        ]
        self.judged["  and whether an edit kept it"] += 1
        sides = {s.side for s in edits}
        return next((s for s in later if s.n > last and s.side not in sides and s.now and s.now.dates.get(day)), None)

    def _newest(self, mark: str, part: str, edits: list[Said]) -> bool:
        """Whether the last of these edits surely has to win (docs/family.md: the newer of two). Only a text, and only
        if nothing was said of the event after it, and all else that was said of the same part is much older: the
        clocks of the services differ, and what a service calls the time of an edit is that of its whole event."""
        parts, last = self.said[mark], edits[-1]
        if part.rpartition(" ")[2] in ("time", "gone") or self.moved.get(mark) or (mark, part) in self.loose:
            return False
        if (mark, part) in self.echoes or (
            last.n,
            mark,
            part,
        ) in self.brought:  # the last of them is nobody's: the date shows what it did
            return False
        if any(s.n > last.n for ss in parts.values() for s in ss) or last.after is None or mark in self.touched:
            return False
        self.judged["  and which of them has to win"] += 1
        return all(last.at - s.at > 900 for s in edits[:-1] if s.side != last.side)

    @staticmethod
    def _mixed_date(e: Ev, day: str, edits: list[Said]) -> bool:
        """The same for one date, whose times stay what they are on the clock when the series gets another zone."""
        had = [v.dates.get(day) or on_that(v, day) for s in edits for v in (s.was, s.now) if v and day in v.spans()]
        x = e.dates.get(day) or on_that(e, day)
        return any(x["start"] == v["start"] for v in had) and any(x["end"] == v["end"] for v in had)

    @staticmethod
    def _rules(rules: list[str], starts: list[str]) -> list[str]:
        """And each of these rules made to fit another start: on that one's day, and not over before it."""
        out = list(rules)
        for rule in rules:
            bare = ";".join(x for x in rule.split(";") if x.partition("=")[0] not in GOES_ALONG)
            until = [re.sub(r"UNTIL=[^;]*", f"UNTIL={s[:10].replace('-', '')}", bare) for s in starts]
            out += [bare, *until, *(re.sub(r"UNTIL=[^;]*", f"UNTIL={s[:10].replace('-', '')}", rule) for s in starts)]
        return list(dict.fromkeys(out))

    @staticmethod
    def _mixed(edits: list[Said], got: Any, ends: Iterable[str] = ()) -> bool:
        """Whether this time of an event is put together from several: the start, the end, the zone and the rule, each
        as somebody changed it, or as it was if nobody did. An event keeps its length when only its start is changed."""
        states = [(s.was, s.now) for s in edits if s.now]
        fields = []
        when = ("start", "end", "tz")
        for f in (*when, "rule"):  # who changes the end of an event says when it is
            some = when if f in when else (f,)
            said = {getattr(b, f) for a, b in states if not a or any(getattr(a, x) != getattr(b, x) for x in some)}
            fields.append(sorted(said or {getattr(a or b, f) for a, b in states}))
        for x in (x for ab in states for x in ab if x and "UNTIL" in x.rule):  # the last date, whatever its time
            if x.rule in fields[3] and (days := x.spans()):
                fields[3].append(re.sub(r"UNTIL=[^;]*", f"UNTIL={max(days).replace('-', '')}T235959", x.rule))
        if any(fields[3]):  # a series cannot begin at the second 02:30 of the night the clocks go back
            fields[:2] = [sorted({*xs, *(clean(x) for x in xs)}) for xs in fields[:2]]
        fields[3] = Oracle._rules([*fields[3], *ends], fields[0])
        lengths = {length(x.start, x.end) for ab in states for x in ab if x}
        if any(fields[3]):  # who sees a start that the clocks skip sees a later one, and an end of their own beside it
            fields[0] = list(dict.fromkeys([*fields[0], *(settled(x, z) for x in fields[0] for z in fields[2])]))
        for start, end, tz, rule in itertools.product(*fields):
            ends = {end, *(plus(start, n) for n in lengths)}
            for x in ends:
                if (len(x) > 10) != (len(start) > 10):
                    continue
                with contextlib.suppress(ValueError):
                    if replace(edits[0].now, start=start, end=x, tz=tz, rule=rule).said()["time"] == got:
                        return True
        return False


def same_hour(a: Any, b: Any) -> bool:
    """Whether two times of a series (`Ev.said`) that begin on other dates are at the same time of day, but for what
    the clocks do between the two."""
    days = date.fromisoformat(b[2][0]) - date.fromisoformat(a[2][0])
    return abs(b[0][0] - a[0][0] - days.days * 1440) <= 60


def knows(knew: dict[str, Any], s: Said) -> bool:
    """Whether a side that has these parts had heard of this edit. Of times and rules changed by two, a part. In Google
    a series whose first start is skipped begins one step earlier, on a cancelled date (docs/family-google.md)."""
    now = knew.get(s.part)
    if s.part == "time" and s.shown is not None and now == s.shown:
        return True  # just what the app shows there in which it was said, on a night the clocks skip it
    if s.part == "time" and now and s.after and now[0] and s.after[0] and s.after[2] and len(now[1]) > 0:
        early = [d for d in now[2] if d < s.after[2][0]]
        same = now[1] == s.after[1] and now[0][1] - now[0][0] == s.after[0][1] - s.after[0][0]
        if (
            early
            and same
            and same_hour(now, s.after)
            and now[2][len(early) :] == s.after[2]
            and all(f"{d} gone" in knew for d in early)
        ):
            return True
    if s.part != "time" or s.before is None or now is None:
        return now == s.after
    return any(a != b and b == c for a, b, c in zip(s.before, s.after, now, strict=True))


def knows_early(knew: dict[str, Any], s: Said, parts: dict[str, list[Said]]) -> bool:
    """The same the other way round: said in Google, where the series begins on cancelled dates that the others do not
    have. All that there is to see is the same."""
    now, times = knew.get("time"), [x for x in parts.get("time", ()) if x.side == "google"]
    if s.side != "google" or not times or not now or not (there := times[-1].after) or not now[0] or not there[0]:
        return False
    if isinstance(there[0][0], str) or isinstance(now[0][0], str) or not now[2] or not there[2]:
        return False
    early = [d for d in there[2] if d < now[2][0]]
    same = now[1] == there[1] and now[0][1] - now[0][0] == there[0][1] - there[0][0]
    if not early or not same or not same_hour(there, now) or there[2][len(early) :] != now[2]:
        return False
    had = times[-1].now.dates if times[-1].now else {}  # cancelled there from the start, and said by nobody
    if any((x[-1].after is not True) if (x := parts.get(f"{d} gone")) else had.get(d, "") is not None for d in early):
        return False
    return s.part == "time" or s.part in [f"{d} gone" for d in early]


class Broken(Exception):
    def __init__(self, kind: str, words: str) -> None:
        super().__init__(f"{kind}: {words}")
        self.kind, self.words = kind, words


# -- the house ---------------------------------------------------------------------------------------------------------


@dataclass
class Options:
    fixed: dict[str, str] = field(default_factory=dict)  # switches of the pretend services
    gaps: bool = True  # events may begin or end at a time the clocks skip on that day
    trace: str = ""  # print all that happens; a mark, "#12": what its events went through, on every side
    late: bool = True  # a request that seemed lost arrives after all, later
    size: int = 45  # events, about
    services: tuple[str, ...] = SERVICES  # which take part


@dataclass
class Sent:
    """A create or a delete of ours, as the service got it. Not what the program says of it."""

    kind: str  # "create" or "delete"
    guard: str = ""  # of a delete: the version it asked for, else the one that was there
    id: str = ""  # of the event it made, or was to delete
    left: Ev | None = None  # of a create: what it made; of a delete: what was there when it was asked for
    version: str = ""
    answered: bool = False
    heard: bool = False  # and the program lived to write something down after that
    n: int = 0  # how many edits there were when it was sent
    prior: Sent | None = None  # of a delete: the one before it, that had no answer. Forgotten with it, unless refused


# What each says to who may only read: Google, Calendar API, "Handle API errors" (403 requiredAccessLevel); Graph, error
# responses; RFC 3744, 7.1.1
MAY_NOT = {
    "google": (
        json.dumps({"error": {"code": 403, "message": "You need to have writer access to this calendar.",
                              "errors": [{"domain": "calendar", "reason": "requiredAccessLevel"}]}}), "application/json"
    ),
    "outlook": (
        json.dumps({"error": {"code": "ErrorAccessDenied", "message": "Access is denied. Check credentials and try"
                              " again."}}), "application/json"
    ),
    "apple": ('<?xml version="1.0" encoding="utf-8"?><D:error xmlns:D="DAV:"><D:need-privileges/></D:error>',
              "application/xml"),
}  # fmt: skip


class Trouble(httpx.BaseTransport):
    """The way to a service, where things go wrong. Before each request somebody may do something.

    It keeps its own record of what our creates and deletes did there and what the program was told, for `why_back`:
    since all was last at rest."""

    def __init__(self, house: House, name: str, inner: httpx.BaseTransport) -> None:
        self.h, self.name, self.inner = house, name, inner
        self.late: list[tuple[int, httpx.Request, int]] = []  # when it comes, and how many edits there were
        self.n = 0
        self.plan: Callable[[httpx.Request], str] | None = None  # a test says what goes wrong
        self.read_only = False  # its owner has taken our right to write away
        self.read: dict[str, int] = {}  # each event of Outlook: how many edits there had been when it was last read
        self.rest()
        self.seen: dict[
            str, int
        ] = {}  # each event of Google or Outlook: how many edits there had been when it was last read
        # What the program is deleting there right now, and what it had written down of that when it began
        self.deleting: tuple[str, list[Any]] | None = None
        self.telling: list[tuple[str, Any]] = []  # answers of which nothing is written down yet
        self.listed: set[str] = set()  # in a list that the program is going through

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        h, r = self.h, self.h.r
        request.read()
        self.n += 1
        h.now += r.random()
        before = h.oracle.n
        try:
            h.meanwhile(self.name)
        except Crash:
            if request.method == "DELETE":  # on its way, as far as the program can tell: it has no later word of it
                self.sent(request)
            raise
        self.arrive()
        self.amid(request)
        self.race(request, before)
        login = "login.microsoftonline" in str(request.url)
        write = request.method not in ("GET", "PROPFIND", "REPORT") and not login
        h.requests[self.name, "write" if write else "read"] += 1
        sent = request.extensions["sent"] = self.sent(request) if write else None
        what = self.plan(request) if self.plan else "" if r.random() >= h.trouble else "any"
        if write and self.read_only and what not in ("before", "crash", "401"):
            h.faults["a write to a calendar that can only be read"] += 1
            h.tell(f"{self.name} {request.method} {request.url.path[-50:]} MAY NOT")
            if sent:
                self.refused(sent)
                self.telling.append(("heard", sent))
            said, kind = MAY_NOT[self.name]
            return httpx.Response(403, text=said, headers={"Content-Type": kind}, request=request)
        if not what:
            answer = self.told(request, self.give(request))
            if h.options.trace and write:
                h.tell(
                    f"{self.name} {request.method} {request.url.path[-50:]} {request.content[:300]!r} {answer.status_code}"  # noqa: E501
                )
            return answer
        if what == "any":
            what = r.choice(
                ("before", "after", "429", "503", "401", "crash", "crash after", *(["late"] if write else []))
            )
        if login and what == "401":
            what = "503"
        if what == "late" and not h.options.late:
            what = "after"
        h.faults[what] += 1
        h.tell(f"{self.name} {request.method} {request.url.path[-50:]} FAULT {what}")
        if what == "before":
            raise httpx.ConnectTimeout("nothing there", request=request)
        if what == "after":
            self.give(request)
            raise httpx.ReadTimeout("no answer", request=request)
        if what == "late":
            self.late.append((self.n + r.randint(1, 12), request, h.oracle.n))
            raise httpx.ReadTimeout("no answer", request=request)
        if what.startswith("crash"):
            if what == "crash after":
                self.give(request)
            raise Crash
        if what == "401":
            h.expire_access(self.name)
            return self.told(request, self.give(request))
        if sent:  # an answer: it was not done
            self.refused(sent)
            self.telling.append(("heard", sent))
        return httpx.Response(
            int(what), headers={"Retry-After": "3"} if what == "429" else {}, json={}, request=request
        )

    def arrive(self, all_: bool = False) -> None:
        now, self.late = (
            [(since, q) for n, q, since in self.late if n <= self.n or all_],
            [x for x in self.late if x[0] > self.n and not all_],
        )
        for n, q in now:
            self.race(q, n)
            self.give(q)

    def race(self, request: httpx.Request, since: int) -> None:
        """Notes an event that somebody changed while this write of ours was on its way to it: on any side after we had
        made up our mind to send it (`since`, in edits), or in this service after we had last read the event."""
        oracle, p = self.h.oracle, self.h.people[self.name]
        if request.method not in ("PUT", "PATCH", "DELETE"):
            return
        i = unquote(request.url.path if self.name == "apple" else request.url.path.rpartition("/")[2])
        i = i if self.name == "apple" else re.split(r"[_.](?=20\d\d)", i)[0]
        e = p.one(i)
        mark = e.mark if e else next((read_mark(was) for x, was in reversed(p.trash) if x == i), "")
        read = min(since, self.seen.get(i, since))
        who = [(s.n, s.side, part) for part, ss in oracle.said.get(mark, {}).items() for s in ss]
        who += [(n, side, "") for n, side, _ in oracle.deleted.get(mark, ())]
        for n, side, part in who:
            if n > since or (side == self.name and n > read):
                oracle.races.setdefault(mark, set()).add(part)
                self.h.raced.add(n)

    # our own record

    def rest(self) -> None:
        """Every request has arrived and all has been read: from here on the program knows each event there. Not that a
        delete without an answer will not come any more: for that it waits (docs/family.md, `LATE_SECONDS`)."""
        wait = {
            i for i, at in getattr(self, "still_at", {}).items() if not self.asked[i].heard and self.h.now - at < LATE
        }
        asked = {i: self.asked[i] for i in wait if self.version(i)} if wait else {}
        self.made: dict[str, Sent] = {}  # the create that made each event
        self.asked: dict[str, Sent] = asked  # the last delete of each
        self.known: dict[str, str] = {}  # told of when it was here too, or that its id is taken: no news later on
        self.perhaps: set[str] = set()  # in a list, and the program was stopped before it had gone through it
        # Each that had been deleted here when the program next heard of it: its version, and how many edits there were
        self.first: dict[str, tuple[str, int]] = {}
        self.still_at: dict[str, float] = {
            i: self.still_at[i] for i in asked
        }  # of one that is wanted again: since when
        kept = self.still & asked.keys() if asked else set()
        self.still: set[str] = kept  # told that it was still there after it asked for the delete: that one came late

    def version(self, i: str) -> str:
        """Of an event that is there now, else empty."""
        h = self.h
        if self.name == "google":
            e = h.google.calendars["primary"].events.get(i, {"status": "cancelled"})
            return "" if e["status"] == "cancelled" else e["etag"]
        if self.name == "outlook":
            o = h.outlook.events.get(i)
            return h.outlook._etag(o) if o and o.calendar == "cal-main" else ""
        return h.apple.events().get(i, ("", ""))[0]

    def meant(self, i: str, guard: str) -> Ev | None:
        """The event that we ask to delete there. Not one that a person has saved since: we ask for another version."""
        return self.h.people[self.name].one(i) if guard and self.version(i) == guard else None

    def sent(self, request: httpx.Request) -> Sent | None:
        path = request.url.path
        i = unquote(path if self.name == "apple" else path.rpartition("/")[2])
        if request.method == "DELETE":
            if (self.name == "outlook" and "." in i) or (self.name == "google" and "_" in i):
                return None  # one date
            guard = request.headers.get("If-Match") or self.version(i)
            prior = x if (x := self.asked.get(i)) and not x.heard and x.guard == guard else None
            sent = self.asked[i] = Sent("delete", guard, i, self.meant(i, guard), n=self.h.oracle.n, prior=prior)
            self.first.pop(i, None)
            self.still.discard(i)
            self.still_at.pop(i, None)
            return sent
        if request.method == "POST" and path.endswith("/events"):
            return Sent("create", id=json.loads(request.content)["id"] if self.name == "google" else "")
        if request.method == "PUT" and request.headers.get("If-None-Match") == "*":
            return Sent("create", id=i)
        return None

    def arrived(self, sent: Sent, answer: httpx.Response, had: set[str]) -> None:
        """What a create left there. One that was asked for before is only given again."""
        if sent.kind == "create" and answer.is_success:
            i = sent.id = sent.id or answer.json()["id"]
            if i not in had:
                sent.left, sent.version = self.h.people[self.name].one(i), self.version(i)
                sent.n = self.h.oracle.n
                self.made[i] = sent
                self.known.pop(
                    i, None
                )  # Apple's file has the same name as one before it, and of this one nobody was told

    def refused(self, sent: Sent) -> None:
        """Only the attempt that was shown not to act is forgotten (docs/family.md): the one before it may still act."""
        if sent.kind == "delete" and sent.prior and self.asked.get(sent.id) is sent:
            self.asked[sent.id] = sent.prior

    def told(self, request: httpx.Request, answer: httpx.Response) -> httpx.Response:
        """The program has this answer now. What it does not write down before it is killed, it does not know."""
        if sent := request.extensions["sent"]:
            sent.answered = True
            if answer.status_code in (401, 429, 503) or (answer.status_code == 412 and sent.kind == "delete"):
                self.refused(sent)  # 412 says that this attempt did nothing, not that one before it did not either
            self.telling.append(("heard", sent))
            if sent.kind == "create" and (answer.is_success or answer.status_code in (409, 412)):
                bare = self.name == "apple" and "etag" not in answer.headers
                how = "our create was answered, but not with a version" if bare else "our create was answered"
                self.telling.append(("known", (sent.id, how)))  # it is there, or was
        if answer.is_success and answer.content:
            text = unquote(answer.text)
            still = {i for i in self.asked.keys() - self.still if i in text and self.version(i)}
            self.still |= still
        some = self.made.keys() - self.known
        some |= {i for i, x in self.asked.items() if not x.heard and i not in self.first}
        if some and answer.is_success and answer.content:
            text, here = unquote(answer.text), None
            if request.method == "GET":  # one event by its address: a calendar file does not say that itself
                text = f"{unquote(request.url.path)} {text}"
            path, query = request.url.path, request.url.query.decode()
            many = request.method in ("REPORT", "PROPFIND") or path.endswith(("/events", "/delta"))
            many = many and not re.search(r"(^|&)(iCalUID|(\$|%24)filter)=", query)
            for i in some:
                if i in text and (version := self.version(i)):
                    if here is None:
                        here = self.h.here()
                    e = self.h.people[self.name].one(i)
                    known = e is not None and e.mark in here
                    new = i, (version, self.h.oracle.n)
                    what = ("listed", i) if many else ("known", (i, "it was told of the event before"))
                    self.telling.append(what if known else ("first", new))
        return answer

    def written(self) -> None:
        """The program has saved something since."""
        for what, x in self.telling:
            if what == "heard":
                x.heard = True
            elif what == "known" and x[0] not in self.first:
                self.known[x[0]] = x[1]
            elif what == "listed" and x not in self.first:
                self.listed.add(x)
            elif what == "first":
                self.first.setdefault(*x)
        self.telling.clear()

    def stopped(self) -> None:
        """Killed just after it saved something. When that was about an event it was deleting here, before its request:
        it cannot know later that the request never went out, nor could it had it saved nothing (then it would take one
        that did for one that did not, and what a person put back would be lost)."""
        if self.deleting:
            i, before = self.deleting
            if self.version(i) and self.h.row(self.name, i) != before:
                self.asked[i] = Sent("delete", self.version(i), i, self.h.people[self.name].one(i), n=self.h.oracle.n)
                self.still.discard(i)
                self.still_at.pop(i, None)
                self.first.pop(i, None)

    def ended(self, well: bool) -> None:
        """The program has come to the end of a step, or it was stopped or killed."""
        if well:
            here = self.h.here() if any(not x.heard for x in self.asked.values()) else set()
            for i, x in self.asked.items():  # it is wanted again, and the program has seen to that here
                if not x.heard and (e := self.h.people[self.name].one(i)) and e.mark in here:
                    self.still_at.setdefault(i, self.h.now)
            self.known |= dict.fromkeys(self.listed, "it was told of the event before")
        else:
            self.perhaps |= self.listed
        self.listed.clear()
        self.telling.clear()

    def unheard(self, i: str, dead: list[tuple[int, str, Any]], heard: dict[str, int]) -> bool:
        """Whether a delete of ours took this away, and the program has no word of that: neither an answer, nor a list
        with the event still in it. When it finds it there again it has to allow for a person who put it back
        (docs/family.md, Never deleted on a guess). Not when a delete of somebody else may still be news to it."""
        x = self.asked.get(i)
        if not x or x.heard or i in self.still:
            return False
        return all(n <= x.n if side in ("hub", self.name) else n <= heard.get(side, -1) for n, side, _ in dead)

    def why_back(self, i: str, deleted: int) -> tuple[str, Ev | None]:
        """Why an event that was deleted may be here again, for all that the program could know: which write of ours got
        no answer. ("", None) if it could have known better, or if there was none. `deleted`: when, in edits."""
        made, asked, (first, n) = self.made.get(i), self.asked.get(i), self.first.get(i, ("", -1))
        by, at = self.h.oracle.deleted_at.get(deleted, ("", 0.0))
        told = self.still_at.get(i)
        if asked and not asked.heard and by == self.name and told is not None and 0 <= at - told <= LATE:
            # docs/family.md: for 15 minutes that delete can still come. Then nobody can say which of the two it was
            return "a delete that had no answer 15 minutes before a person deleted it there too", asked.left
        if n < deleted:
            return "", None  # not told of it after the delete
        before = bool(made and asked and asked.heard and asked.n < made.n)  # of one that was there earlier: done with
        if made and i not in self.known and (not asked or before):
            if self.name == "google" and first == made.version:
                return "", None  # Google says when it was made and last changed: nobody has put it back
            why = "a create" + ", killed before it wrote down the answer" * made.answered
            return why + ", killed while reading a list it was in" * (i in self.perhaps), made.left
        if asked and not asked.heard and first != asked.guard:
            return "a delete", asked.left
        return "", None

    def amid(self, request: httpx.Request) -> None:
        """Somebody saves the very event that a write of ours is on its way to. By chance alone that is so rare that
        nobody would see it if our writes no longer said which version they are of."""
        h = self.h
        if request.method not in ("PUT", "PATCH", "DELETE") or h.quiet or h.r.random() >= h.amid:
            return
        if self.name == "outlook" and not h.outlook.if_match:
            return  # that cannot be guarded (docs/family-outlook.md); `unguarded` has the deletes that come by chance
        i = unquote(request.url.path if self.name == "apple" else request.url.path.rpartition("/")[2])
        p = h.people[self.name]
        if e := p.one(re.split(r"[_.](?=20\d\d)", i)[0] if self.name != "apple" else i):
            h.counts["edits of the very event that a write of ours was on its way to"] += 1
            h.now += 1
            h.by.append("")
            p.act(e, h.r.uniform(0.38, 1.0), len(p.all()))
            h.by.pop()

    def raced(self, q: httpx.Request) -> httpx.Response:
        """Gives it to Google. When it changes a series, notes each date whose own text it writes over, if a person gave
        it that text after we had last read any of the event (docs/family-google.md, What cannot be done)."""
        i, oracle, people = unquote(q.url.path.rpartition("/")[2]), self.h.oracle, self.h.people["google"]
        write = q.method in ("PATCH", "PUT")
        old = people.one(i) if write else None
        had = self.singles(i) if old and old.rule else {}
        answer = self.inner.handle_request(q)
        if q.method == "GET" and answer.is_success:
            text = unquote(str(q.url.path)) + answer.text
            self.seen |= {i: oracle.n for i in self.h.google.calendars["primary"].events if i in text}
        new = people.one(i) if old and old.rule and answer.is_success else None
        if not old or not new:
            return answer
        a, b = old.said(), new.said()
        for f in TEXTS:
            if a[f] != b[f]:
                oracle.wrote[old.mark, f] = a[f], self.h.clock()
        for part, value in a.items():
            day, _, f = part.rpartition(" ")
            if not day or f not in ("title", "location", "notes") or a[f] == b[f] or b.get(part, b[f]) != b[f]:
                continue
            said = oracle.said.get(old.mark, {}).get(part, [])
            if not said or (s := said[-1]).side != "google" or s.after != value or s.n <= self.seen.get(i, oracle.n):
                continue
            if len(hub := self.here(old.mark)) == 1:
                oracle.raced[old.mark, part] = s.n, hub[0].get(part, hub[0][f]), INSTANT
        # Moved by us: Google puts its dates back then, with all that a person has just given one, and brings back one
        # that they have just cancelled. Or they put one back, and it is cancelled again as all that we had cancelled
        times = json.loads(q.content).keys() & {"start", "end", "recurrence"}
        if not times or a["time"] == b["time"]:
            return answer
        if self.h.setting["rewrites"] != "reported":
            self.carried(i, old, new, had)
            return answer
        for part, said in oracle.said.get(old.mark, {}).items():
            day, _, f = part.rpartition(" ")
            s = said[-1]
            if not day or s.side != "google" or s.after != a.get(part) or s.n <= self.seen.get(i, oracle.n):
                continue
            if oracle.raced.get((old.mark, part), (0,))[0] == s.n or (
                b.get(part) == s.after and (f != "gone" or s.after)
            ):
                continue
            if f != "gone" and s.after is not None and self.shows(i, old.tz, f, s.after):
                continue  # Google has it still, if only beside the series, which does not have that date any more
            if len(hub := self.here(old.mark)) == 1:
                oracle.raced[old.mark, part] = s.n, hub[0].get(part, hub[0].get(f)), INSTANT_MOVE
        return answer

    def singles(self, i: str) -> dict[str, tuple[str, str, str]]:
        """What Google itself has of the dates of a series, whatever their state: id -> (day, status, day by UTC)."""
        events = self.h.google.calendars["primary"].events
        zone = events[i]["start"].get("timeZone") or HOME if i in events else HOME
        return {
            k: (
                o.get("date") or google_local(o, zone)[:10],
                r["status"],
                (o.get("date") or google_local(o, "UTC"))[:10],
            )
            for k, r in events.items()
            if r.get("recurringEventId") == i
            for o in (r["originalStartTime"],)
        }

    def carried(self, i: str, old: Ev, new: Ev, had: dict[str, tuple[str, str, str]]) -> None:
        """We moved a series in a Google that leaves its dates what they have. Two things of the same instant are lost
        all the same, both to be seen in Google and not in what the program did. A date whose day by UTC is another one
        now is dropped by Google. And one that a person has just cancelled cannot be told from one that Google cancels
        for the move, unless another date, which no person touched in that instant, shows that it does not do that. One
        that was cancelled before shows nothing."""
        oracle = self.h.oracle
        parts, seen = oracle.said.get(old.mark, {}), self.seen.get(i, oracle.n)
        a, b, left = old.said(), new.said(), {day for day, *_ in self.singles(i).values()}
        fresh = {p[:10] for p, ss in parts.items() if " " in p for s in ss if s.side == "google" and s.n > seen}
        witness = any(day not in fresh and state != "cancelled" for day, state, _ in had.values())
        if len(hub := self.here(old.mark)) != 1:
            return
        for part, said in parts.items():
            day, _, f = part.rpartition(" ")
            s = said[-1]
            if not day or s.side != "google" or s.n <= seen or s.after != a.get(part) or s.after is None:
                continue
            if f == "gone" and not witness:
                oracle.raced[old.mark, part] = s.n, None, INSTANT_CANCEL
            elif f == "gone" and self.dropped_itself(i, day, had):
                oracle.raced[old.mark, part] = s.n, None, INSTANT_CARRIED
            elif f != "gone" and part not in b and day not in left and not self.shows(i, old.tz, f, s.after):
                oracle.raced[old.mark, part] = s.n, hub[0].get(part, hub[0].get(f)), INSTANT_CARRIED

    def shows(self, i: str, tz: str, name: str, value: Any) -> bool:
        """Whether any date of this series that lives in Google has this, on whatever day: then it is not lost there."""
        rows = [r for r in self.h.google.calendars["primary"].events.values() if r.get("recurringEventId") == i]
        rows = [r for r in rows if r["status"] != "cancelled"]
        if name == "time":
            return value in [span(google_local(r["start"], tz), google_local(r["end"], tz), tz) for r in rows]
        field_ = {"title": "summary", "location": "location", "notes": "description"}[name]
        return any(squeeze(plain(r.get(field_, "")))[:255] == value[:255] for r in rows)

    def dropped_itself(self, i: str, day: str, had: dict[str, tuple[str, str, str]]) -> bool:
        """Whether nothing of a cancelled date is left in Google: not on its day, nor where its day by UTC is now."""
        utc = {u for d, status, u in had.values() if d == day and status == "cancelled"}
        rows = [(d, u) for d, status, u in self.singles(i).values() if status == "cancelled"]
        return bool(utc) and not any(d == day or u in utc for d, u in rows)

    def here(self, mark: str) -> list[dict[str, Any]]:
        """What the wall has now of the events of this mark."""
        events = (read_hub(self.h.store, k) for k in self.h.store.all("events"))
        return [e.said() for e in events if e and e.mark == mark]

    def dropped(self, i: str, q: httpx.Request) -> httpx.Response:
        """Gives it to Outlook. When our write of a series' times or rule takes from a date what a person gave it after
        we had last read any of the event, notes that. Nothing could tell us: the write is of the version that we read,
        or Outlook had refused it, and what the dates had is gone with the answer. Graph has no way to ask for changes
        since a version without a public address (docs/family-outlook.md)."""
        p, oracle, times, blind = self.h.people["outlook"], self.h.oracle, False, False
        if q.method == "PATCH":
            times = bool(json.loads(q.content).keys() & {"start", "end", "recurrence", "isAllDay"})
            there = self.h.outlook.events.get(
                i
            )  # a write that Outlook would have refused, had we asked it to, could tell
            asked = q.headers.get("If-Match") if there else None
            blind = times and bool(asked) and asked != self.h.outlook._etag(there) and not self.h.outlook.if_match
            times = times and bool(asked) and asked == self.h.outlook._etag(there)
        old = p.one(i) if (times or blind) and i in self.h.outlook.events else None
        answer = self.inner.handle_request(q)
        # An answer with nothing but ids and versions shows nothing of a date: its series has no other version for it
        chosen = re.search(r"[?&]\$select=([^&]*)", unquote(str(q.url)))
        ids = chosen and "subject" not in chosen[1].split(",")
        if q.method == "GET" and answer.is_success and not ids:
            text = unquote(str(q.url.path)) + answer.text
            self.seen |= {x: oracle.n for x in self.h.outlook.events if x in text}
        new = p.one(i) if old and old.rule and answer.is_success else None
        if not old or not new:
            return answer
        a, b = old.said(), new.said()
        if blind:  # it said which version it was for, and Outlook did not look: what is left is of two people
            s = (oracle.said.get(old.mark, {}).get("time") or [None])[-1]
            if s and s.side == "outlook" and s.after == a["time"] != b["time"] and s.n > self.seen.get(i, oracle.n):
                oracle.raced[old.mark, "time"] = s.n, b["time"], INSTANT_BLIND
            return answer
        for part, value in a.items():
            day, _, f = part.rpartition(" ")
            if not day or part in b:
                continue
            said = oracle.said.get(old.mark, {}).get(part, [])
            if not said or (s := said[-1]).side != "outlook" or s.after != value or s.n <= self.seen.get(i, oracle.n):
                continue
            if len(hub := self.here(old.mark)) == 1:
                oracle.raced[old.mark, part] = s.n, hub[0].get(part, hub[0].get(f)), INSTANT_OUTLOOK
        return answer

    def give(self, request: httpx.Request) -> httpx.Response:
        """The service gets it. What it deletes of an event that is gone here, a person can put back there."""
        i = unquote(request.url.path if self.name == "apple" else request.url.path.rpartition("/")[2])
        p = self.h.people[self.name]
        e = p.one(i) if request.method == "DELETE" and self.version(i) and not p.locked(i) else None
        was = p.keep(e) if e else None
        answer = self.pass_on(request)
        if e and not self.version(i) and (worn := p.worn.pop(i, None)):  # a new one may come in its place, bare
            self.h.counts["deleted by us with all that a person had given it there"] += 1
            # Without If-Match a delete may hit what the program had not read yet
            known = self.name != "outlook" or self.h.outlook.if_match or p.rested.get(i) == worn
            p.bared[e.mark] = worn, known
        if e and not self.version(i) and e.mark not in self.h.here():
            p.trash.append((i, was))
            p.ours[i] = self.h.oracle.n
        return answer

    def pass_on(self, request: httpx.Request) -> httpx.Response:
        if self.name == "outlook":
            self.h.outlook.time = max(self.h.outlook.time, self.h.now)
        elif self.name == "google":
            # Only a search may lag: a list of changes that did, with a token for what it left out, could not be synced
            lag = "iCalUID=" in str(request.url) and not self.h.quiet and self.h.r.random() < 0.05
            self.h.google.lists_lag = int(lag)
            self.h.counts["Google's search lagged"] += lag
        q = httpx.Request(request.method, request.url, headers=request.headers, content=request.content)
        sent = request.extensions.get("sent")
        had = set(self.h.outlook.events) if sent and self.name == "outlook" else set()
        if self.name != "outlook":
            path = unquote(request.url.path)
            was = self.h.apple.events().get(path, ("", ""))[1] if request.method == "PUT" else ""
            answer = self.raced(q) if self.name == "google" else self.inner.handle_request(q)
            if self.name == "apple" and request.method == "PUT":  # also one that is refused for it
                text = request.content.decode()
                m = re.search(r"^SUMMARY[^:]*:(#\d+)", text, re.M)
                self.h.invalid += [(m[1] if m else "?", x) for x in (invalid(text) - invalid(was)).elements()]
            if sent:
                self.arrived(sent, answer, had)
            return answer
        i, o, oracle = unquote(request.url.path.rpartition("/")[2]), self.h.outlook, self.h.oracle
        old = o.events.get(i)
        passed = request.headers.get("If-Match") if request.method == "DELETE" and old and not o.if_match else None
        passed = old and passed and old.calendar == "cal-main" and passed != o._etag(old) and read_outlook(o, i)[i].mark
        answer = self.dropped(i, q)
        if request.method == "GET" and answer.status_code == 200 and old:
            self.read[i] = oracle.n
        if passed and answer.status_code == 204:
            oracle.unguarded[passed] = self.read.get(i, oracle.n)
        if sent:
            self.arrived(sent, answer, had)
        return answer


class Google(FakeGoogle):
    """`series_is`: how late the `updated` of a series is against that of the dates which Google changed with it. Google
    does not document it. "later" (what the fake does): the series' own is the last; "same"; "earlier"."""

    series_is, at = "later", 0.0  # `stamps` of the household; the fake has one of that name for its own tests

    def patch(self, cal: Any, old: dict[str, Any], sent: dict[str, Any], whole: bool = False) -> dict[str, Any]:
        self.at = 0.0 if self.series_is == "later" else round(max(self.now(), self._last + 0.001), 3)
        try:
            return super().patch(cal, old, sent, whole)
        finally:
            self.at = 0.0

    def _store(self, cal: Any, e: dict[str, Any]) -> dict[str, Any]:
        e = super()._store(cal, e)
        if self.at:
            at = self.at + 0.005 * (self.series_is == "earlier" and "recurringEventId" in e)
            self._last = max(at, self.at)
            text = datetime.fromtimestamp(at, UTC).isoformat(timespec="milliseconds")
            e["updated"] = text.replace("+00:00", "Z")
        return e


class Graph(OutlookFake):
    """A date that was changed says when, also where its series has no new version from it (`master_follows` off): the
    fake then says when the series was changed, and the program cannot know which of two edits is the newer."""

    def _touch(self, e: Any, day: date | None = None) -> None:
        super()._touch(e, day)
        if day in e.singles:
            e.singles[day].own["changed"] = self._clock()

    def _show(self, e: Any, zone: str, day: date | None = None) -> dict[str, Any]:
        out = super()._show(e, zone, day)
        if at := out.pop("changed", None):
            out["lastModifiedDateTime"] = self._stamp(at)
        return out

    def _delta(self, where: str, path: str, query: dict[str, str], prefer: str, zone: str) -> dict[str, Any]:
        """A first list of several pages has no version yet, and must not be taken for one that is too old."""
        oldest = self.oldest
        if query.get("$skiptoken", "").split("_")[2:3] == ["-1"]:
            self.oldest = -1
        try:
            return super()._delta(where, path, query, prefer, zone)
        finally:
            self.oldest = oldest


FOLK = ("ada", "bo", "cy")


class House:
    def __init__(self, path: Path, seed: int, options: Options) -> None:
        self.r = r = random.Random(seed)
        self.path, self.options, self.now = path, options, T0
        self.maker, self.oracle = Maker(r, options.gaps), Oracle(options.trace)
        self.oracle.clock, self.oracle.holds = self.clock, self.holds
        self.marks = 0
        self.rested_at = 0  # the revision here when all was last at rest
        self.views: dict[str, list[tuple[int, Ev]]] = {}  # an event here -> since when, and how it was
        self.called: dict[str, str] = {}  # the key of each event here that a page of ours has seen: its mark
        self.trouble = 0.0
        self.quiet = True  # nobody does anything during a request
        self.active: list[str] = []
        self.by: list[str] = []  # who is at work: the sync with a service, or people ("") during its request
        self.requests: Counter[tuple[str, str]] = Counter()
        self.faults: Counter[str] = Counter()
        self.counts: Counter[str] = Counter()
        self.unfit: Counter[str] = Counter()
        self.read_at: dict[str, int] = {}  # how many edits there had been when all of a calendar was last read
        # Of each service, whose deletes have been carried to it: the edits of that side that were read by a step before
        # its last one began. Its own, and those made here: when that one began.
        self.heard: dict[str, dict[str, int]] = {name: {} for name in options.services}
        self.differ: Counter[str] = Counter()  # not the same everywhere, for a known reason
        self.invalid: list[tuple[str, str]] = []  # what is wrong with the files that the program sent to Apple
        self.dead_here: dict[str, tuple[str, int]] = {}  # deleted here: by which screen, and at which revision
        self.last_races: dict[str, set[str]] = {}
        self.raced: set[int] = set()  # edits of an event while a write of ours was on its way to it, by their number
        self.instant: list[list[str]] = []  # one date changed in Google in the same instant as the series by us
        self.reappeared: list[list[str]] = []  # deleted, and here again after a write of ours without an answer
        self.folk: dict[str, Any] = {}  # each event a person did something to here: whose it was then
        self.taken: list[tuple[str, str, str]] = []  # what the program took from an event without being asked
        self.kept = 0  # what the program says of that; only to be shown beside it
        self.skew = {"apple": r.choice((0.0, 0.0, -40.0, 90.0))}
        self.setting = {"rewrites": r.choice(("reported", "reported", "kept", "moved", "local"))}
        self.setting["stamps"] = r.choice(("later", "same", "earlier"))
        self.google = Google(
            HOME, r.choice((0.0, 37.0, -20.0)), self.clock, self.setting["rewrites"], r.choice((7, 50, 250))
        )
        self.google.series_is = self.setting["stamps"]
        self.google.cut_keeps_exdates = seed % 2 == 1
        # How many of our writes find that somebody has just saved that event
        self.amid = float(options.fixed.get("amid", 0.04))
        # `--set apart=2`: nobody edits while the sync is at work, nor in these seconds before and after: as in a family
        # that edits a few times an hour. What is lost at all speeds is then seen by itself. Requests are still lost,
        # late, or cut off halfway, and several people still edit the same event before the next sync
        self.apart = float(options.fixed.get("apart", 0))
        self.amid = 0.0 if self.apart else self.amid
        self.setting["amid"] = str(self.amid)
        if self.apart:
            self.setting["apart"] = str(self.apart)
        # How much of what people do is saving what is there already, and the like (`everyday`). 0: none, and then a
        # seed is the run that it was before there was any of this
        self.daily = float(options.fixed.get("daily", 0.15))
        self.setting["daily"] = str(self.daily)
        set_home("Europe/Oslo")
        self.setting["services"] = " ".join(options.services)
        self.dressed = options.fixed.get("dressed", "1") == "1"  # made again without its alarm: a fault, not a count
        self.google_token = "access-0"
        self.outlook = Graph(T0, r.choice((0.0, -97.0, 30.0)))
        o = self.outlook
        o.refresh.add("rt0")
        o.page = r.choice((10, 50))
        for name in ("if_match", "keeps_deleted_readable", "drops_dates", "master_follows", "expands_both", "all_day_floats",  # noqa: E501
                     "delta_everywhere",
                     "filters_uid"):  # fmt: skip
            setattr(o, name, r.random() < 0.7)
        o.tells_series_deleted = r.random() < 0.4
        for name, value in options.fixed.items():
            if name in ("amid", "dressed", "solo", "apart", "daily"):
                pass
            elif name == "exdates":
                self.google.cut_keeps_exdates = value == "1"
            elif name in ("rewrites", "stamps"):
                setattr(self.google, "series_is" if name == "stamps" else name, value)
                self.setting[name] = value
            else:
                assert hasattr(o, name)
                setattr(o, name, value == "1")
        self.setting |= {k: v for k, v in vars(o).items() if isinstance(v, bool)}
        self.setting["exdates"] = "1" if self.google.cut_keeps_exdates else "0"
        self.apple = FakeDav(self.clock, icloud=r.random() < 0.75, page=r.choice((5, 1000)))
        inner = {
            "google": self.google.transport(),
            "outlook": self.outlook.client()._transport,
            "apple": self.apple.transport,
        }
        self.services = options.services
        self.ways = {k: Trouble(self, k, v) for k, v in inner.items()}
        self.tokens = {"access_token": "", "expires_at": 0, "refresh_token": "rt0"}
        self.open()
        self.store.apply("setup", [{"coll": "settings", "key": "family", "set": {"tz": HOME}}])
        self.store.apply("setup", [{"coll": "people", "key": k, "set": {"name": k}} for k in FOLK])
        for name in self.services:
            self.sync.add_account(name, "c", name, login=name)
        self.accounts = {a["service"]: a["key"] for a in self.sync.accounts()}
        people = {"google": InGoogle, "outlook": InOutlook, "apple": InApple}
        self.people = {name: people[name](self) for name in self.services}
        self.walls = [Wall(self, "wall"), Wall(self, "phone")]
        self.late_invitations: list[tuple[str, Ev, str]] = []
        self.shown: dict[str, str] = {}

    def clock(self) -> float:
        return self.now

    # the server

    def open(self) -> None:
        self.store = Store(self.path / "family.sqlite3", clock=self.clock, durable=False)
        real = self.store.transaction

        @contextlib.contextmanager
        def transaction() -> Iterator[Any]:
            outer = self.store._depth == 0 and self.trouble > 0
            self.kill(outer)
            with real() as db:
                before = db.total_changes
                yield db
                wrote = db.total_changes != before
                self.kill(outer)
            if wrote and self.store._depth == 0 and self.by and self.by[-1]:  # one that only read saved nothing
                self.ways[self.by[-1]].written()
            try:
                self.kill(outer)
            except Crash:
                if wrote and self.by and self.by[-1]:
                    self.ways[self.by[-1]].stopped()
                raise

        self.store.transaction = transaction  # type: ignore[method-assign]
        self.sync = Syncer(self.store, self.path, {n: self.service for n in self.services}, self.clock)

    def kill(self, may: bool) -> None:
        if may and self.r.random() < self.trouble / 120:
            self.faults["killed in the database"] += 1
            raise Crash

    def reopen(self) -> None:
        trouble, self.trouble = self.trouble, 0.0
        self.active.clear()
        self.by.clear()
        for way in self.ways.values():
            way.ended(well=False)
        self.store.close()
        self.open()
        self.look()
        self.trouble = trouble

    def service(self, a: Any) -> Any:
        adapter, way = self.adapter(a), self.ways[a.service]
        delete = adapter.delete

        def watched(remote: Any) -> None:
            way.deleting = remote.remote_id, self.row(a.service, remote.remote_id)
            try:
                delete(remote)
            finally:
                way.deleting = None

        adapter.delete = watched
        return adapter

    def row(self, service: str, i: str) -> list[Any]:
        """All that the program has written down of this event there. What it means is not looked at."""
        found = self.store._db.execute("SELECT * FROM sync_links WHERE remote_id=?", (i,)).fetchall()
        return [tuple(x) for x in found]

    def adapter(self, a: Any) -> Any:
        client = httpx.Client(transport=self.ways[a.service])
        if a.service == "google":
            return GoogleCalendar(self, "primary", client=client, sleep=self.sleep, tz=HOME)
        if a.service == "outlook":
            tokens = Tokens("client-1", self.tokens, self.save_tokens, client)
            return OutlookCalendar(tokens, tz=HOME, client=client, now=self.clock, sleep=self.sleep)
        url = f"https://{PARTITION}/1234/calendars/family/"
        return CalDav(url, USER, PASSWORD, lambda: HOME, transport=self.ways["apple"], clock=self.clock)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def save_tokens(self, tokens: dict[str, Any]) -> None:
        self.tokens = tokens

    def access(self, stale: str = "") -> str:  # Google's tokens
        if stale == self.google_token:
            self.google_token = f"access-{self.r.randrange(10**9)}"
            self.google.access_tokens[self.google_token] = float("inf")
        return self.google_token

    def expire_access(self, name: str) -> None:
        if name == "google":
            self.google.access_tokens[self.google_token] = 0
        elif name == "outlook":
            self.outlook.access.clear()

    def expire_lists(self, name: str) -> None:
        if name == "google":
            self.google.expire_tokens()
        elif name == "outlook":
            self.outlook.oldest = self.outlook.version
        else:
            self.apple.expire()

    # what happens

    def birth(self, n: int) -> float:
        return 0.9 if n < 8 else 0.25 if n < self.options.size else 0.06

    def death(self, n: int) -> float:
        return 0.32 if n < 8 else 0.33 if n < self.options.size else 0.42

    def mark(self) -> str:
        self.marks += 1
        return f"#{self.marks}"

    def holds(self, mark: str) -> dict[str, set[str]]:
        """Of an event, the dates that each side has as cancelled, also those that the series there does not reach."""
        out: dict[str, set[str]] = defaultdict(set)
        for k in self.store.all("events"):
            if (e := read_hub(self.store, k)) and e.mark == mark:
                out["hub"] |= {d for d, o in self.store.overrides(k).items() if o.get("cancelled")}
        for name, p in self.people.items():
            for e in p.all().values():
                if e.mark == mark:
                    out[name] |= p.cancels(e)
        return out

    def has_live(self, mark: str) -> bool:
        """Whether a copy made again after a delete is about: restoring the old one then is a person making a second."""
        return mark in self.oracle.said and len(self.oracle.deleted.get(mark, [])) != 1

    @contextlib.contextmanager
    def allowed(self) -> Iterator[None]:
        """What a service's own app would not let a person do is no edit."""
        try:
            yield
        except (GoogleError, Oops, KeyError, ValueError) as e:
            self.counts[f"not allowed: {type(e).__name__} {str(e)[:50]}"] += 1

    def edit(self) -> None:
        self.now += self.r.expovariate(1 / 15)
        if self.late_invitations and self.r.random() < 0.3:
            self.land(*self.late_invitations.pop())
            return
        side = self.r.choice(("wall", "phone", *self.services))
        if side in self.people:
            self.people[side].edit()
        else:
            self.walls[side == "phone"].edit()

    def look(self) -> None:
        """What a screen could have seen here, by revision: of the events whose time somebody has changed."""
        for k, mark in self.called.items():
            if "time" in self.oracle.said.get(mark, {}) and (e := read_hub(self.store, k)):
                had = self.views.setdefault(k, [])
                if not had or had[-1][1] != e:
                    had.append((self.store.rev, e))

    def _only_zone(self, op: dict[str, Any], a: Ev | None, b: Ev | None) -> None:
        """Whether whoever sent this had another zone in mind and not another time: by what their screen showed."""
        key = op["key"]
        if (
            not a
            or not b
            or a.rule
            or b.rule
            or not {"start", "tz"} <= op.get("set", {}).keys()
            or op.keys() & {"occurrence", "split"}
        ):
            return
        if (base := op.get("base", self.store.rev)) < self.rested_at:
            return  # what it showed then is not known any more
        seen = [e for rev, e in self.views.get(key, ()) if rev <= base]
        old = seen[-1] if seen else self.oracle.agreed.get(a.mark)
        if old and not old.rule and a.said()["time"] != b.said()["time"] == old.said()["time"] and old.tz != b.tz:
            self.oracle.zoned.add((self.oracle.n + 1, b.mark))  # `note` counts it now

    def said_here(self, who: str, op: dict[str, Any]) -> dict[str, Any]:
        """As POST /api/family/ops does it, and notes what it changed."""
        keys = [op["key"].partition("@")[0], *([op["to"]] if "to" in op else [])]
        for k in keys:
            keys += [d for d in self.store._splits.get(k, {}).values() if d not in keys]
        before = {k: read_hub(self.store, k) for k in keys}
        # What is said under the key that an event had before a split may be for the one that goes on
        others = {}
        if "@" in op["key"] or op.keys() & {"occurrence", "split"} or not before[keys[0]]:
            others = {k: read_hub(self.store, k) for k in self.store.all("events") if k not in keys}
        self.same_people(keys)
        dead, main = self.dead_here.get(keys[0]), keys[0]
        self.look()
        known = main in self.called
        rev = self.store.rev
        raw = self._raw(op, [*keys, *others])
        try:
            (answer,) = self.store.apply(who, [copy.deepcopy(op)], tz=HOME)
        finally:  # a server that is killed here has saved it, or it has not
            after = {k: read_hub(self.store, k) for k in keys}
            for k, e in others.items():
                if (now := read_hub(self.store, k)) != e:
                    before[k], after[k] = e, now
            if "occurrence" in op and (a := before[main]) and (b := after[main]) and a.start[:10] != b.start[:10]:
                by = date.fromisoformat(b.start[:10]) - date.fromisoformat(a.start[:10])
                self.oracle.walk(b.mark, by.days)
            self._only_zone(op, before[main], after[main])
            self.oracle.note("hub", before, after, who)
            self.folk |= {k: (self.store.get("events", k) or {}).get("people") for k, e in after.items() if e}
            self.called |= {k: e.mark for es in (before, after) for k, e in es.items() if e}
            if before[keys[0]] and not after[keys[0]] and op.get("delete") and "@" not in op["key"]:
                self.dead_here[keys[0]] = who, self.store.rev
            elif (
                dead and not before[keys[0]] and (back := after[keys[0]]) and (who == dead[0] or op["base"] >= dead[1])
            ):
                self.oracle.anew[back.mark] = back  # by one who knew that it was deleted: without what its dates had
            key, new = op["key"], after.get(op.get("to", ""))
            gone = key in self.called and not before[key] and not after[key]
            if "split" in op and new and not before[op["to"]] and gone:  # what others say of it is for the new one
                put = {{"start": "time"}.get(k, k) for k in op["set"]}
                self.oracle.went_on[self.called[key]] = new.mark, self.oracle.n, put
                self.oracle.came_from.setdefault(new.mark, self.called[key])
        again = op["coll"] == "events" and "set" in op and "split" not in op and not before[main] and known
        if again and (e := after[main]):  # a deleted event is back: what it has besides was said by others, before
            self.oracle.brought |= {
                (self.oracle.n, e.mark, f) for f in {"title", "location", "notes"} - op["set"].keys()
            }
        if raw is not None and "error" not in answer:
            day = op["key"].partition("@")[2]
            if not after[main] and main in self.called and answer.get("rev", 0) > rev:
                same = all(before[k] == after[k] for k in after)
                if same:  # it counts from when the event is there again
                    self.oracle.give_asleep(self.called[main], day, op)
            for k, x in (self._raw(op, [*keys, *others]) or {}).items():
                e = after.get(k) or others.get(k)
                if x == raw.get(k) or not e or not (b := before.get(k) or others.get(k)):
                    continue
                if day in e.spans() and "@" in op["key"]:
                    self.oracle.name_here(e.mark, day, op, e)
                if day not in e.spans():
                    self.oracle.dream(e.mark, day, op)
                elif op.get("delete"):  # the date is as its series again: what was named of it, unseen, is taken back
                    self.oracle.dreamt.pop((e.mark, day), None)
                    self.oracle.restated.pop((e.mark, day), None)
                elif (op.get("set") or {}).keys() - {"cancelled"} and e.said() == b.said():
                    # What it names is what it had: to be seen nowhere, but it is the date's own from now on
                    self.oracle.dreamt[e.mark, day] = self.oracle.dreamt.get((e.mark, day), {}) | op["set"]
                    texts = {f: squeeze(op["set"][f]) for f in TEXTS if f in op["set"]}
                    self.oracle.restated.setdefault((e.mark, day), {}).update(texts)
        if "split" in op and (was := before[op["key"]]) and new and not before[op["to"]]:
            for p in self.people.values():
                there = {i: e for i, e in p.all().items() if e.mark == was.mark}
                if len(there) > 1:  # which of them is the one that was split cannot be seen there
                    self.counts["made for this and all later dates, of one of two with a mark: not judged"] += 1
                    continue
                for i in there:
                    if i in p.worn and not p.locked(i):
                        p.passed[new.mark] = i, p.worn[i], p.rested.get(i) == p.worn[i]
        if "split" in op and (was := before[op["key"]]):  # the later dates are deleted, or another event's: not asleep
            self.oracle.stepped.add(was.mark)
            mine = {k: v for k, v in self.oracle.dreamt.items() if k[0] == was.mark and k[1] >= op["split"]}
            for k, own in mine.items():  # what was said of one of those while it was asleep goes with them
                del self.oracle.dreamt[k]
                if new:
                    self.oracle.dreamt[new.mark, k[1]] = own
        if (
            op["coll"] in ("events", "overrides")
            and self.options.trace
            and self.called.get(keys[0]) == self.options.trace
        ):
            self.tell(f"{who} said {op} -> {answer}")
        now, put = after.get(op["key"]), op.get("set") or {}
        if op["coll"] == "events" and answer.get("rev", 0) > rev and not op.keys() & {"split", "occurrence"} and now:
            for f in ("title", "location", "notes"):
                if f in put and squeeze(getattr(now, f)) != squeeze(put[f]):
                    raise Broken("not done", f"{who} said {op}, the answer was {answer}, and it is {brief(now)}")
        if answer.get("rev", 0) > rev and "error" not in answer and "kept" not in answer:
            self.at_that_time(who, op, before, after)
        if "occurrence" in op:
            self.all_dates(who, op, before[main], after[main], answer)
        if "error" in answer:
            self.counts[f"here: {answer['error'][:50]}"] += 1
        if "kept" in answer:
            self.counts["a delete gave way at once"] += 1
        return answer

    def all_dates(self, who: str, op: dict[str, Any], old: Ev | None, new: Ev | None, answer: dict[str, Any]) -> None:
        """All dates, said from one, which goes to another day. That date is there; a day of the month is as far on in
        each month, and the series ends in the month that it ended in, as far on. A rule that cannot be moved by a day
        is refused as a whole. Never is the day passed over in silence."""
        on, start = op["occurrence"], (op.get("set") or {}).get("start")
        if not old or not old.rule or not start or op["set"].get("rrule") or op["set"].get("all_day") is not None:
            return
        if len(start) != len(old.start) or on not in old.spans() or old.dates.get(on, 1) is None:
            return
        zone = op["set"].get("tz") or HOME
        to = clean(start if len(start) == 10 else convert(clean(start), zone, old.tz))[:10]
        if to == on:
            return
        parts = dict(x.split("=") for x in old.rule.split(";"))
        by = {k: v for k, v in parts.items() if k.startswith("BY")}
        a_day = parts["FREQ"] == "MONTHLY" and (
            not by
            or (by.keys() == {"BYMONTHDAY"} and "," not in by["BYMONTHDAY"])
            or (by.keys() == {"BYMONTHDAY", "BYSETPOS"} and by["BYSETPOS"] == "-1" and by["BYMONTHDAY"][:3] == "28,")
        )
        plain = a_day or (parts["FREQ"] in ("DAILY", "WEEKLY") and not by.keys() - {"BYDAY"})
        said = f"{who} said {op}, the answer was {answer}, was {brief(old)}, and is {brief(new)}"
        self.counts["all dates, to another day, looked at"] += 1
        if "error" in answer:
            self.counts["all dates, to another day: refused"] += 1
            if plain or new != old:
                raise Broken(
                    "not done", f"{'refused, but it can be moved' if plain else 'refused, but changed'}: {said}"
                )
            return
        if by.keys() >= {"BYDAY", "BYSETPOS"}:  # the last day of work, also when it is said of the first of them
            raise Broken("not done", f"not refused, and it cannot be moved by a day: {said}")
        if not new or not new.rule or to not in new.spans():
            raise Broken("not done", f"{to} is not there: {said}")
        if not a_day:
            return

        def month(day: str) -> int:
            return int(day[:4]) * 12 + int(day[5:7]) - 1

        far = month(to) - month(on)
        days, was = [*new.spans()], [*old.spans()]
        if "BYSETPOS" in by:
            want = [
                f"{m // 12}-{m % 12 + 1:02}-{min(int(to[8:]), monthrange(m // 12, m % 12 + 1)[1]):02}"
                for m in (month(d) + far for d in was)
            ]
            if [d for d in days if d <= LAST.isoformat()] != [d for d in want if d <= LAST.isoformat()]:
                raise Broken("not done", f"not the same day, or the last one, of each month: {said}")
        elif parts.keys() & {"COUNT", "UNTIL"}:
            endless = re.sub(r";(COUNT|UNTIL)=[^;]*", "", new.rule)
            stop = month(was[-1]) + far
            if days != [d for d in pattern(endless, new.start, new.tz) if month(d) <= stop]:
                raise Broken("not done", f"it does not end in the month that it ended in: {said}")

    def at_that_time(self, who: str, op: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> None:
        """Whether an edit here gave the event the very times that it named: in the home's zone, or in the one that it
        names with them (docs/family.md, Edits)."""
        put, (key, _, day) = op.get("set") or {}, op["key"].partition("@")
        named = [k for k in ("start", "end") if put.get(k)]
        if not named or not before.get(key) or op["coll"] not in ("events", "overrides"):
            return
        tz = put.get("tz") or HOME
        # A series has no `second` (docs/family.md, Clocks): its times are for every date
        second = () if op["coll"] == "events" and (e := after.get(key)) and e.rule else put.get("second", ())
        want = {k: {absolute(clean(put[k]) + x, tz) for x in (("*",) if k in second else ("", "*"))}
                for k in named}  # fmt: skip
        if len(named) == 2 and "second" not in put:  # moved on together by the clocks
            for k, v in zip(named, span(put["start"], put["end"], tz), strict=True):
                want[k].add(v)
        got: list[tuple[Any, Any]] = []
        if op["coll"] == "overrides":
            for e in after.values():
                if e and (x := e.dates.get(day)) and day in e.spans():
                    got.append(span(x["start"], x["end"], e.tz))
        elif "occurrence" in op and before[key].rule:
            day = op["occurrence"]
            if before[key].dates.get(day, 1) is None or day not in before[key].spans() or not (e := after.get(key)):
                return
            got = [v for d, v in e.spans().items() if d not in e.dates or e.dates[d]]
            got += [span(x["start"], x["end"], e.tz) for x in e.dates.values() if x]
        elif e := after.get(op.get("to", key)):
            got = [next(iter(e.spans().values()), (None, None))]
        self.counts["a time said here, looked at"] += bool(got)
        if named == ["end"] and got and all(str(max(want["end"])) < str(x[0]) for x in got):
            return  # somebody has moved the start past it since this page looked: the end goes along with that
        if got and not any(all(x[k == "end"] in want[k] for k in named) for x in got):
            raise Broken("not done", f"{who} said {op}, and it is {[*map(brief, after.values())]}, was"
                         f" {[*map(brief, before.values())]}")  # fmt: skip

    def _raw(self, op: dict[str, Any], keys: list[str]) -> dict[str, Any] | None:
        """For an edit of one date: the record of that date in each of these events, also when it is asleep."""
        if op["coll"] != "overrides":
            return None
        day = op["key"].partition("@")[2]
        return {k: copy.deepcopy(self.store.overrides(k).get(day)) for k in keys}

    def same_people(self, keys: Iterable[str]) -> None:
        """Whose an event is can only be said here: no service has a place for that."""
        for k in keys:
            if (e := read_hub(self.store, k)) and k in self.folk and e.mark not in self.oracle.deleted:
                self.counts["whose an event is, looked at"] += 1
                if (now := (self.store.get("events", k) or {}).get("people")) != self.folk[k]:
                    self.taken.append(("taken away", e.mark, f"it was for {self.folk[k]}, and is for {now}"))

    def untouched(self, there: There, ids: Iterable[str]) -> None:
        """Whether the program left alone there what is not its own."""
        for i in ids:
            if i in there.worn and (e := there.one(i)):
                self.counts["what else an event has in a service, looked at"] += 1
                if (now := there.more(i)) != (was := there.worn[i]):
                    self.taken.append(("taken away", e.mark, f"in {there.name} it had {was}, and has {now}"))

    def bare(self, there: There) -> None:
        """What we made there in the place of what we had deleted, or for "this and all later dates": whether it has the
        alarm, the colour and the like that a person had given the one before. A fault (`dressed=0`: a count). Each of
        them can be given with a new event: Google, Events, "writable" (colorId, reminders, transparency, visibility);
        Graph, event (categories, isReminderOn, reminderMinutesBeforeStart, showAs, importance, sensitivity, none of
        them read-only); in Apple the file is ours to write. So no service is an excuse."""
        events = there.all() if there.bared or there.passed else {}
        for kind, had in (
            ("made again after a delete of ours", there.bared),
            ("made for this and all later dates", {m: x[1:] for m, x in there.passed.items()}),
        ):
            for i, e in sorted(events.items()):
                if e.mark not in had:
                    continue
                was, known = had[e.mark]
                there.bared.pop(e.mark, None)
                kept = (now := there.more(i)) == was or i in there.worn
                if not kept and not known:
                    self.counts[f"{kind}, without the alarm or colour that it was given just before: not judged"] += 1
                    continue
                how = "as it was" if kept else "WITHOUT the alarm or colour that a person gave it"
                self.counts[f"{kind}, {how}"] += 1
                if kept:
                    there.worn.setdefault(i, now)  # looked at from now on
                elif self.dressed:
                    self.taken.append(("taken away", e.mark, f"in {there.name} it had {was}, {kind} it has {now}"))
        there.passed.clear()
        there.rested = {i: x for i, x in there.worn.items() if there.one(i)}

    def meanwhile(self, name: str) -> None:
        if self.quiet:
            return
        x = self.r.random()
        self.by.append("")
        if x < 0.05:
            if not self.apart:
                self.counts["edits during a request"] += 1
                self.edit()
        elif x < 0.08 and len(self.active) < 2:
            other = self.r.choice([s for s in self.services if s not in self.active] or [name])
            if other not in self.active:
                self.step(other)
        if self.by:
            self.by.pop()

    def here(self) -> set[str]:
        return {e.mark for k in self.store.all("events") if (e := read_hub(self.store, k))}

    def invite(self) -> None:
        """The same invitation, to two of the family who use two services."""
        start, end = self.maker.span(all_day=False)
        e = Ev(
            "",
            f"{self.mark()} Invitation {self.maker.words()}",
            self.maker.words(),
            self.maker.words(),
            start,
            end,
            HOME,
        )
        if absolute(clean(end), HOME) < absolute(clean(start), HOME):  # 02:30 to the second 02:15, or 02:30 to 03:00
            # in March: Google's app takes neither
            e.start, e.end = start, end = clean(start), plus(clean(start), timedelta(hours=1))
        if self.r.random() < 0.3:
            e.rule = "FREQ=WEEKLY;COUNT=5"
            # A series has the times of its own zone. Graph wants its `startDate` to be the date of `start`, in the
            # event's zone, and the second of two times could only be sent in UTC, where that can be the day before.
            e.start, e.end = clean(start), clean(end)
        uid = f"{self.marks}-invite@example.org"
        self.oracle.shared.add(e.mark)
        self.counts["invitations"] += 1
        a, *rest = self.r.sample(self.services, min(2, len(self.services)))
        self.land(a, e, uid)
        self.late_invitations += [(b, e, uid) for b in rest]

    def land(self, name: str, e: Ev, uid: str) -> None:
        there = self.people[name]
        if name == "google":
            cal = self.google.calendars["primary"]

            def do() -> str:
                i = there.create(e)
                other = {"email": "teacher@example.org"}
                may = self.r.random() < 0.3
                self.google._store(cal, cal.events[i] | {"iCalUID": uid, "organizer": other, "guestsCanModify": may})
                return i
        elif name == "outlook":

            def do() -> str:
                assert isinstance(there, InOutlook)
                body = there.body(
                    {"title": e.title, "location": e.location, "notes": e.notes, "start": e.start, "end": e.end}, HOME
                )
                if e.rule:
                    day = LONG_DAYS[date.fromisoformat(e.start[:10]).weekday()]
                    body["recurrence"] = {"pattern": {"type": "weekly", "interval": 1, "daysOfWeek": [day]},
                                          "range": {"type": "numbered", "startDate": e.start[:10], "numberOfOccurrences": 5}}  # fmt: skip # noqa: E501
                x = there.o.person_makes(
                    isOrganizer=False, attendees=[{"emailAddress": {"address": "ida@example.com"}}], **body
                )
                head = bytes.fromhex("040000008200E00074C5B7101A82E008") + bytes(24)
                x.uid = (head + b"vCal-Uid\x01\x00\x00\x00" + uid.encode() + b"\x00").hex().upper()
                return x.id
        else:

            def do() -> str:
                i = f"/1234/calendars/family/{uid}.ics"
                more = "ORGANIZER;CN=Teacher:mailto:teacher@example.org\r\nATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:ida@example.com"  # noqa: E501
                self.apple.put(write_ics(copy.deepcopy(e), uid, self.now, more), i)
                return i

        there.told([], do)

    def step(self, name: str) -> Any:
        self.active.append(name)
        self.by.append(name)
        self.counts["steps"] += 1
        began, heard = self.oracle.n, dict(self.read_at)
        self.tell(f"STEP {name}")
        try:
            report = self.sync.step(self.accounts[name])
        except Crash:
            self.tell(f"KILLED in {name}")
            raise
        self.tell(f"DONE {name} {report}")
        self.active.remove(name)
        self.by.pop()
        self.ways[name].ended(well=report.state == "ok")
        self.look()
        if report.state == "ok":
            self.read_at[name] = began
            self.heard[name] = heard | {name: began, "hub": began}
        self.kept += report.kept
        if report.state == "check":
            self.counts["asked about many deletions"] += 1
            self.sync.answer(self.accounts[name], "accept")
        return report

    def tell(self, what: str) -> None:
        """For --trace: what happened, and how the event looks on each side when that is new."""
        mark = self.options.trace
        if not mark:
            return
        print(f"     {what}")
        now = {f"hub {k[:12]}": e for k in self.store.all("events") if (e := read_hub(self.store, k))}
        for s, p in self.people.items():
            now |= {f"{s} {i[-20:]}": e for i, e in p.all().items()}
        now = {k: brief(e) for k, e in now.items() if e.mark == mark}
        for k in {**self.shown, **now}:
            if now.get(k) != self.shown.get(k):
                print(f"        {k}: {now.get(k, 'gone')}")
        self.shown = now

    def safely(self, f: Callable[..., Any], *args: Any) -> Any:
        try:
            return f(*args)
        except Crash:
            self.reopen()
            return None

    def round(self, edits: int) -> None:
        """People and the sync, all at once; then peace, and a look at everything."""
        self.trouble = self.r.choice((0.0, 0.02, 0.05, 0.15, 0.3))
        self.quiet = False
        until = sum(self.oracle.edits.values()) + edits
        while sum(self.oracle.edits.values()) < until:
            for _ in range(self.r.choice((0, 1, 1, 2, 3, 12))):
                self.safely(self.edit)
            self.now += self.apart
            self.safely(self.step, self.r.choice(self.services))
            self.now += self.apart
            if self.r.random() < 0.03:
                self.counts["lost sync tokens"] += 1
                self.expire_lists(self.r.choice(self.services))
            if self.daily and self.r.random() < 0.015:
                self.may_write(self.r.choice(self.services), False)
            if (shut := [s for s in self.services if self.ways[s].read_only]) and self.r.random() < 0.3:
                self.may_write(shut[0], True)
        for s in self.services:
            self.may_write(s, True)
        self.settle()
        self.check()
        if self.daily and (x := self.r.random()) < 0.12:
            if x < 0.05:
                self.at_peace("the home's zone changed", self.move_home)
            else:
                s = self.r.choice(self.services)
                self.at_peace(f"{s} unlinked and linked again", lambda: self.link_again(s))

    def may_write(self, name: str, may: bool) -> None:
        way = self.ways[name]
        if way.read_only is not may:
            return
        way.read_only = not may
        self.tell(f"{name} CAN {'BE WRITTEN' if may else 'ONLY BE READ'}")
        self.counts[f"everyday: {name} could only be read for a while"] += not may
        trouble, self.trouble = self.trouble, 0.0
        if may and next(a for a in self.sync.accounts() if a["service"] == name)["state"] == "login":
            self.sync.logged_in(name)  # somebody has answered the page
        self.trouble = trouble

    def move_home(self) -> None:
        set_home(self.r.choice([z for z in HOMES if z != HOME]))
        self.tell(f"HOME is {HOME}")
        self.store.apply("wall", [{"id": f"home-{self.oracle.n}-{self.now}", "coll": "settings", "key": "family",
                                   "set": {"tz": HOME}}], tz=HOME)  # fmt: skip
        for w in self.walls:
            w.look()

    def link_again(self, name: str) -> None:
        self.tell(f"UNLINKED {name}")
        self.sync.remove_account(self.accounts[name])
        self.accounts[name] = self.sync.add_account(name, "c", name, login=name)
        # An alarm of an event that was deleted before that is not remembered: nothing of that calendar is
        self.people[name].bared.clear()

    def at_peace(self, what: str, do: Callable[[], None]) -> None:
        """All is at rest and right. This changes no event: then each is where and what it was, on every side. Only
        a date with a time in a series of whole days goes by the clocks of the home (docs/family.md)."""

        def all_() -> dict[str, list[Any]]:
            out: dict[str, list[Any]] = defaultdict(list)
            hub = [e for k in self.store.all("events") if (e := read_hub(self.store, k))]
            for s, es in [("hub", hub), *((s, p.all().values()) for s, p in self.people.items())]:
                for e in es:
                    out[e.mark].append((s, frozenset(self.seen("outlook", [e]).items())))
            return {m: sorted(x, key=lambda x: (x[0], hash(x[1]))) for m, x in out.items()}

        hub = [e for k in self.store.all("events") if (e := read_hub(self.store, k))]
        odd = self.oracle.shared | self.oracle.renamed | self.oracle_skips.keys()
        odd |= {e.mark for e in hub if len(e.start) == 10 and any(x and len(x["start"]) > 10 for x in e.dates.values())}
        self.counts[f"everyday: at peace, {what}"] += 1
        was, aside = all_(), {m for m, n in Counter(e.mark for e in hub).items() if n > 1}
        do()
        self.settle()
        now = all_()
        wrong = []
        for m in sorted(was.keys() | now.keys()):
            if was.get(m) != now.get(m) and m not in odd | aside:
                a = [(s, sorted(x, key=str)[:3]) for s, x in was.get(m, []) if (s, x) not in now.get(m, [])]
                b = [(s, sorted(x, key=str)[:3]) for s, x in now.get(m, []) if (s, x) not in was.get(m, [])]
                wrong.append(("changed by nobody", m, f"{what}: it was {a}, and is {b}"))
        hub = [e for k in self.store.all("events") if (e := read_hub(self.store, k))]
        for s, p in self.people.items():
            wrong += self.compare(s, hub, p.all())
        if wrong:
            raise Different(wrong, self)
        o = self.oracle
        o.agreed = {e.mark: e for e in hub}
        o.exists = set(o.agreed)
        o.ever |= o.exists
        self.marked = {e.id: e.mark for e in hub}

    def settle(self) -> None:
        self.trouble, self.quiet = 0.0, True
        while self.late_invitations:
            self.land(*self.late_invitations.pop())
        for w in self.walls:
            w.away = False
            while w.outbox:
                w.flush()
        for way in self.ways.values():
            way.arrive(all_=True)
        calm = 0
        for i in range(24):
            self.now += 25 * 3600 if i in (0, 10) else 60  # what was refused is tried again; Outlook is read whole
            calm = calm + 1 if all([self.step(s).quiet for s in self.services]) else 0
            if calm == 3:  # the adapter for Outlook may look three times before it believes a delete
                break
        else:
            raise Broken("no peace", str([(a["service"], a["state"], a["problem"]) for a in self.sync.accounts()]))
        if self.r.random() < 0.4:  # all of it read again
            for s in self.services:
                self.expire_lists(s)

        def all_() -> dict[str, Ev]:
            hub = {f"hub {k}": read_hub(self.store, k) for k in self.store.all("events")}
            return hub | {f"{s} {i}": e for s, p in self.people.items() for i, e in p.all().items()}

        writes, rev, was = self.writes(), self.store.rev, all_()
        reports = [self.step(s) for s in self.services]
        if self.writes() != writes or self.store.rev != rev or any(x.state != "ok" for x in reports):
            # (x.failed: an event the account reports is tried again now and then)
            now = all_()
            diff = [f"{i}:\n  was {was.get(i)}\n  is {now.get(i)}" for i in {**was, **now} if was.get(i) != now.get(i)]
            what = [(x.state, x.failed) for x in reports]
            words = f"{what} {self.writes() - writes} writes, {self.store.rev - rev} here\n" + "\n".join(diff[:6])
            raise Broken("not quiet", words)

    def writes(self) -> int:
        return sum(n for (_, kind), n in self.requests.items() if kind == "write")

    # the look

    def check(self) -> None:
        store, wrong = self.store, []
        hub = [read_hub(store, k) for k in store.all("events")]
        assert all(hub)
        for old, days in store._splits.items():  # edits of the old one's later dates go to the new one, title and all
            for new in days.values():
                marks = {e.mark for e in hub if e.id == new} | {self.marked[k] for k in (old, new) if k in self.marked}
                now = next((e.mark for e in hub if e.id == new), "")
                if now and (now == self.marked.get(old) or now != self.marked.get(new, now)):
                    self.oracle.shared |= marks
                    self.oracle.renamed |= marks
        self.marked = {e.id: e.mark for e in hub}
        for mark, n in Counter(e.mark for e in hub).items():
            if n > 1 and mark not in self.oracle.renamed:
                wrong.append(("double", mark, f"{n} times in the hub"))
        for s, read in (("google", lambda: read_google(self.google)), ("outlook", lambda: read_outlook(self.outlook)),
                        ("apple", lambda: read_apple(self.apple))):  # fmt: skip
            if s in self.services:
                wrong += self.compare(s, hub, read())
        wrong += [("invalid file", mark, words) for (mark, words) in dict.fromkeys(self.invalid)]
        self.invalid.clear()
        wrong += self.look_at_wall(hub)
        for p in self.people.values():
            self.untouched(p, sorted(p.worn))
            self.bare(p)
        self.same_people(sorted(self.folk))
        self.folk = {k: v for k, v in self.folk.items() if any(e.id == k for e in hub)}
        wrong += dict.fromkeys(self.taken)
        self.taken.clear()
        by_mark = {e.mark: e for e in hub}
        with store.transaction() as db:
            rows = db.execute("SELECT key, account, remote_id, why FROM sync_links WHERE why != ''").fetchall()
        unfit: dict[str, set[str]] = defaultdict(set)
        names = {key: s for s, key in self.accounts.items()}
        rows = [(k, names[a], i, why) for k, a, i, why in rows]
        for k, s, *_ in rows:
            if e := read_hub(store, k):
                unfit[e.mark].add(s)
        wrong += self.set_aside(rows, hub)
        # What is in another calendar than those it does not fit in is judged, if nobody did anything in the latter
        skip = {
            m for m in self.oracle_skips | unfit if self.busy(m, self.oracle_skips.get(m, set()) | unfit.get(m, set()))
        }
        self.counts["events that did not fit somewhere (event-rounds)"] += len(unfit)
        self.counts["of them not judged, since somebody changed them there"] += len(skip)
        self.oracle.stored = {e.mark: store.overrides(e.id) for e in hub}
        wrong += self.oracle.verdict(by_mark, skip)
        bad = {mark for _, mark, _ in wrong}  # then it is not only that instant
        instant = [x for x in self.oracle.instant if x[0] not in bad]
        wrong += [
            ("edit lost", mark, f"{part}: {words}") for mark, part, words, _ in self.oracle.instant if mark in bad
        ]
        for *_, why in instant:
            self.oracle.limits[why] += 1
        self.instant += [[*x] for x in instant]
        excused = {}
        for i, (kind, mark, words) in enumerate(wrong):
            if kind == "back" and mark not in skip:
                why, more = self.excuse(mark, hub, words)
                wrong[i] = (kind, mark, f"{words}; {more}")
                if why:
                    excused[mark] = why
        wrong = [w for w in wrong if w[0] != "back" or w[1] not in excused]
        self.oracle_skips = self.oracle.behind = unfit
        self.oracle.exists = set(by_mark)
        self.last_said, self.last_deleted, self.last_races = self.oracle.said, self.oracle.deleted, self.oracle.races
        self.oracle.rest({e.mark: e for e in hub})
        self.oracle.new_round()
        self.views, self.rested_at = {}, self.store.rev
        self.counts["rounds"] += 1
        self.counts["events compared"] += len(hub)
        if wrong:
            raise Different(wrong, self)
        for mark, why in excused.items():
            self.once_more(mark, why)
        for way in self.ways.values():
            way.rest()

    def excuse(self, mark: str, hub: list[Ev], words: str) -> tuple[str, str]:
        """(why, words): why a deleted event may be here again. The sync never deletes on a guess (docs/family.md), and
        after a write without an answer nobody can know whether a person put it back. By our own record of what went to
        the services, never by what the program says. Empty: it is broken."""
        if mark in self.oracle.final:
            return "", "it was deleted once more before"
        if "earlier round" in words:
            return "", "all was at rest since"
        mine = [e for e in hub if e.mark == mark]
        there = {s: [e for e in p.all().values() if e.mark == mark] for s, p in self.people.items()}
        if len(mine) != 1 or any(len(x) != 1 for x in there.values()):
            return "", "not once in each place"
        was = [self.oracle.last[mark]]
        for s, (e,) in there.items():
            why, left = self.ways[s].why_back(e.id, self.oracle.deleted[mark][-1][0])
            if why:
                now = self.seen("outlook", mine)
                if left and now == self.seen("outlook", [left], True) != self.seen("outlook", was):
                    why = f"{why}, as it was when that was sent"  # older than what was deleted
                    was.append(left)
                if all(now not in (self.seen("outlook", [x]), self.seen("outlook", [x], True)) for x in was):
                    return "", f"{why} got no answer in {s}, but this is not what was deleted: {brief(was[0])}"
                return f"{s}: {why}", ""
        known = [f"{s}: {how}" for s, (e,) in there.items() if (how := self.ways[s].known.get(e.id))]
        return "", "; ".join(["no write of ours without an answer explains it", *known])

    def once_more(self, mark: str, why: str) -> None:
        """One more delete, by anyone, and it has to be gone for good."""
        by = self.r.choice(("hub", *self.services))
        self.reappeared.append([mark, why, f"deleted once more: {by}"])
        self.oracle.exists.discard(mark)
        self.oracle.final.add(mark)
        for name in (by, "hub"):  # a meeting of someone else's cannot be deleted there
            if name == "hub":
                (key,) = [k for k in self.store.all("events") if (e := read_hub(self.store, k)) and e.mark == mark]
                op = {"id": f"more-{mark[1:]}", "coll": "events", "key": key, "delete": True}
                (answer,) = self.store.apply("wall", [op], tz=HOME)
                assert "error" not in answer, answer
                break
            p = self.people[name]
            (e,) = [e for e in p.all().values() if e.mark == mark]
            if not p.locked(e.id):
                p.remove(e)
                p.trash.pop()  # nobody puts this one back
                break
        for _ in range(2):
            self.settle()
            left = ["hub"] * (mark in self.here())
            left += [s for s, p in self.people.items() if any(e.mark == mark for e in p.all().values())]
            if left:
                raise Different([("back", mark, f"deleted once more in {by}, and still in {left}; {why}")], self)
            for s in self.services:
                self.expire_lists(s)

    def busy(self, mark: str, services: set[str]) -> bool:
        """Whether somebody has done something to it there, where it did not fit."""
        o = self.oracle
        said = {s.side for ss in o.said.get(mark, {}).values() for s in ss} | {x[1] for x in o.deleted.get(mark, [])}
        return bool(services & (said | {x[1] for x in o.born.get(mark, [])})) or mark in o.touched

    def set_aside(self, rows: list[tuple[str, str, str, str]], hub: list[Ev]) -> list[tuple[str, str, str]]:
        """The program says of these that a service cannot have them, and then they need not be the same there. That is
        not for the program to say: here is what each service can surely have."""
        out, by_key = [], {e.id: e for e in hub}
        for key, s, i, why in rows:
            e = by_key.get(key)
            if not e or (i and self.people[s].one(i) and self.people[s].locked(i)):
                continue  # somebody else's meeting
            self.counts["set aside by the program, and looked at"] += 1
            if s != "outlook" or fits_outlook(e):
                out.append(("set aside", e.mark, f"{s} can have it, but the program says {why!r}: {brief(e)}"))
        return out

    oracle_skips: dict[str, set[str]] = {}  # noqa: RUF012
    marked: dict[str, str] = {}  # the mark of each event a round ago  # noqa: RUF012

    def compare(self, service: str, hub: list[Ev], there: dict[str, Ev]) -> list[tuple[str, str, str]]:
        out = []
        account = next(a for a in self.sync.accounts() if a["service"] == service)
        with self.store.transaction() as db:
            rows = db.execute(
                "SELECT key, why, remote_id FROM sync_links WHERE account=? AND why!=''", (account["key"],)
            ).fetchall()
            linked = db.execute("SELECT remote_id, key FROM sync_links WHERE account=?", (account["key"],)).fetchall()
        missing = {k for k, *_ in rows}
        ids = {i for *_, i in rows}
        alive = {e.id for e in hub}
        held = {i for i, k in linked if k in alive}
        if service == "outlook":  # somebody else's meeting: we never delete it there
            for i, e in list(there.items()):
                meeting = not self.outlook.events[i].data["isOrganizer"]
                if meeting and i not in held and e.mark in self.oracle.dropped:
                    self.oracle.limits["an invitation stays in Outlook after its delete here (event-rounds)"] += 1
                    del there[i]
        n = re.match(r"(\d+) event", account["problem"])
        if account["state"] != "ok" or (int(n[1]) if n else 0) != len(rows):
            out.append(
                ("problem", service, f"{len(rows)} do not fit, but it says {account['state']} {account['problem']!r}")
            )
        for _, why, _ in rows:
            self.unfit[f"{service}: {re.sub(r'#.*|[0-9]{4}-[0-9-]+', '…', why)[:90]}"] += 1
        marks = Counter(e.mark for e in there.values() if e.id not in ids)
        for mark, k in marks.items():
            if k > 1 and mark not in self.oracle.renamed:
                out.append(("double", mark, f"{k} times in {service}"))

        here, others = defaultdict(list), defaultdict(list)
        for e in hub:
            if e.id not in missing:
                here[e.mark].append(e)
        for e in there.values():
            if e.id not in ids:
                others[e.mark].append(e)
        for mark in here.keys() | others.keys():
            a, b = here.get(mark), others.get(mark)
            if a is None or b is None:
                out.append(("only here" if a else "only there", mark, f"not in {service if a else 'the hub'}"))
            elif (x := self.seen(service, a)) == (app := self.seen(service, b, True)):
                pass
            elif x == (y := self.seen(service, b)):  # the same series: the app may show a date longer or shorter
                self.differ[f"{service}: {self.why(b)}"] += (app - x).total()
            else:
                less, more = sorted((x - y).elements(), key=str)[:3], sorted((y - x).elements(), key=str)[:3]
                out.append(("different", mark, f"{service}: the hub has {less}, {service} {more}"))
        return out

    @staticmethod
    def seen(service: str, events: list[Ev], shown: bool = False) -> Counter[tuple[Any, ...]]:
        """All that a person sees of them, as far as this service can say it."""
        exact = service != "outlook"

        def text(x: str, cut: int | None) -> str:
            return lines(x) if exact else squeeze(x)[:cut].strip()

        rows: Counter[tuple[Any, ...]] = Counter()
        for a, b, title, place, notes in (x for e in events for x in e.occurrences(shown)):
            # HTML has no say in how much white space there is
            note = squeeze(notes) if service != "apple" else lines(notes)
            rows[a, b, text(title, 255), text(place, 255), note] += 1
        return rows

    @staticmethod
    def why(events: list[Ev]) -> str:
        if events[0].way == "alone":
            return "a date that is skipped may end an hour earlier than here (no rule is documented)"
        for e in events:
            if absolute(e.end, e.tz) - absolute(e.start, e.tz) != int(length(e.start, e.end).total_seconds()) // 60:
                return "a series from a night the clocks change has another length on all its dates (RFC 5545, 3.8.5.3)"
        return "a date during which the clocks change ends at another time (RFC 5545, 3.8.5.3)"

    def look_at_wall(self, hub: list[Ev]) -> list[tuple[str, str, str]]:
        """What the wall shows, against what is in the records, for some two months."""
        first = FIRST + timedelta(days=self.r.randrange(500))
        last = first + timedelta(days=60)
        shown = Counter(
            (e["start"], e["end"], e["title"], e["location"], e["notes"], e.get("minutes"))
            for e in View(self.store, self.clock).read(first, last)["events"]
        )
        want: Counter[tuple[Any, ...]] = Counter()
        for e in hub:
            for a, b, *texts in e.occurrences():
                a, b, minutes = on_the_wall(a, b)
                if a[:10] < last.isoformat() and (b[:10] if b[11:] != "00:00" else b[:10] + " ") > first.isoformat():
                    want[a, b, *texts, minutes] += 1
        edge = {first.isoformat(), last.isoformat()}  # which side of midnight counts is the wall's affair
        less = [x for x in (want - shown).elements() if not {x[0][:10], x[1][:10]} & edge]
        more = [x for x in (shown - want).elements() if not {x[0][:10], x[1][:10]} & edge]
        if less or more:
            mark = (less or more)[0][2].split(" ")[0]
            return [("wall", mark, f"{first}: the records say {less[:3]}, the wall {more[:3]}")]
        return []


class Different(Broken):
    def __init__(self, wrong: list[tuple[str, str, str]], house: House) -> None:
        super().__init__(wrong[0][0], "; ".join(f"[{k}] {m}: {w}" for k, m, w in wrong)[:6000])
        self.wrong = wrong
        out = []
        for mark in list(dict.fromkeys(m for _, m, _ in wrong))[:3]:
            out.append(f"--- {mark}")
            for k in house.store.all("events"):
                if (e := read_hub(house.store, k)) and e.mark == mark:
                    out.append(f"hub     {e}")
            for s, p in house.people.items():
                out += [f"{s:<8}{e}" for e in p.all().values() if e.mark == mark]
            for parts in house.last_said.get(mark, {}).values():
                out += [f"  said {s}" for s in parts]
            out += [f"  deleted {d}" for d in house.last_deleted.get(mark, [])]
        self.detail = "\n".join(x[:3000] for x in out)


def same_every_time(seed: int) -> None:
    """The ids that the sync and the pretend services make up: a seed must give the same run again."""
    r = random.Random(seed + 1)
    random.seed(seed)
    uuid.uuid4 = lambda: uuid.UUID(int=r.getrandbits(128))  # type: ignore[assignment]
    secrets.token_hex = lambda n=32: r.randbytes(n).hex()  # type: ignore[assignment]
    secrets.token_bytes = lambda n=32: r.randbytes(n)  # type: ignore[assignment]
    secrets.token_urlsafe = lambda n=32: r.randbytes(n).hex()  # type: ignore[assignment]


# -- running -----------------------------------------------------------------------------------------------------------


def alone(seed: int, options: Options) -> Options:
    """One household in ten has only Outlook, one in ten only Google or only Apple, and there most of our writes find
    that somebody has just saved that very event. With several services, or few such edits, what a missing If-Match
    does to Outlook is not seen in a hundred thousand edits. `--set solo=0`: none is like that."""
    fixed = options.fixed
    if set(options.services) != set(SERVICES) or "amid" in fixed or fixed.get("solo") == "0" or seed % 10 not in (3, 6):
        return options
    name = "outlook" if seed % 10 == 3 else ("google", "apple")[(seed // 10 + seed // 10_000) % 2]
    return replace(options, services=(name,), fixed={"amid": "0.6", "if_match": "1", **fixed})


FOLDER = "family-stress-"


def folder() -> Path:
    """For one household, with the process it belongs to in its name: who has it removes it. Those of processes that
    were killed, and could not, are removed here."""
    for old in Path(tempfile.gettempdir()).glob(f"{FOLDER}[0-9]*-*"):
        with contextlib.suppress(OSError):  # another process may be at it too
            if not _runs(int(old.name.removeprefix(FOLDER).partition("-")[0])):
                shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=f"{FOLDER}{os.getpid()}-"))


def _runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def family(seed: int, edits: int, options: Options, log: Callable[[str], None], per_round: int = 60) -> dict[str, Any]:
    """One household: rounds of edits until there are enough of them, or something is wrong."""
    path = folder()
    began = time.time()
    out: dict[str, Any] = {"seed": seed, "wrong": []}
    house = None
    same_every_time(seed)
    try:
        house = House(path, seed, alone(seed, options))
        while (done := sum(house.oracle.edits.values())) < edits:
            house.round(min(house.r.randint(5, 2 * per_round), edits - done))
            if house.counts["rounds"] % 20 == 0:
                log(f"seed {seed}: {sum(house.oracle.edits.values())} edits, {time.time() - began:.0f} s")
    except Broken as e:
        wrong = e.wrong if isinstance(e, Different) else [(e.kind, "", e.words)]
        out["wrong"] = [[*w] for w in wrong]
        out["detail"] = getattr(e, "detail", "")
    except Exception:
        out["wrong"] = [["raised", "", traceback.format_exc()[-3500:]]]
    finally:
        if house:
            o = house.oracle
            out |= {"edits": dict(o.edits), "kinds": dict(o.kinds), "faults": dict(house.faults), "counts": dict(house.counts),  # noqa: E501
                    "unfit": dict(house.unfit), "fields": o.fields, "fields nobody spoke of": dict(o.silent),
                    "contested": o.contested, "contested, by part": dict(o.judged),
                    "contested, not judged": dict(o.unjudged), "setting": house.setting,
                    "gone again": dict(o.again), "limits": dict(o.limits), "differ": dict(house.differ),
                    "instant": house.instant, "reappeared": house.reappeared, "the program says it kept": house.kept,
                    "events": len(o.ever), "raced edits": len(house.raced),
                    "raced parts": {m: sorted(ps) for m, ps in (house.last_races or o.races).items()},
                    "requests": {f"{a} {b}": n for (a, b), n in house.requests.items()}}  # fmt: skip
            with contextlib.suppress(Exception):
                house.store.close()
        shutil.rmtree(path, ignore_errors=True)
    out["seconds"] = round(time.time() - began, 1)
    return out


# The first of the two verdicts: the calendars, the wall and the phone did not show the same when all was at rest
NOT_THE_SAME = {"only here", "only there", "different", "wall", "no peace", "not quiet", "set aside", "raised"}


FINE_BUT = "fine, but for an accepted limit"
THE_SAME = "the same everywhere, but wrong: "
SAID = re.compile(r"(\d{4}-\d\d-\d\d)? ?(title|location|notes|time|gone)?")


def verdict_of(one: dict[str, Any]) -> str:
    """What became of a household. All but "fine" are broken: the two verdicts are told apart so that neither hides the
    other. The second one by what was changed in the same instant, which is while a write of ours was on its way to that
    event: the very part that is wrong, or another part of it, or nothing. The worst of all that is wrong counts."""
    if not one["wrong"]:
        return FINE_BUT if one.get("instant") else "fine"
    if any(kind in NOT_THE_SAME for kind, *_ in one["wrong"]):
        return "not the same everywhere"
    worst = 0
    for _, mark, words in one["wrong"]:
        raced = one.get("raced parts", {}).get(mark, ())
        day, name = SAID.match(words).groups()  # type: ignore[union-attr]
        parts = [x for x in (p.rpartition(" ") for p in raced)]
        very = any(not f or ((d or None) == day and name in (None, f)) for d, _, f in parts)
        worst = max(worst, 0 if very else 1 if raced else 2)
    how = (
        "that very part was edited in the same instant",
        "another part of that event was",
        "nothing was, in that event",
    )
    return THE_SAME + how[worst]


def household(seed: int, edits: int, args: argparse.Namespace, options: Options) -> dict[str, Any]:
    """One family, and what became of it in the log."""
    with (Path(args.log) / f"{args.name}.log").open("a", buffering=1) as f:

        def log(line: str) -> None:
            f.write(f"{datetime.now():%H:%M:%S} {line}\n")

        one = family(seed, edits, options, log)
        one["asked"], one["verdict"] = edits, verdict_of(one)
        made = sum(one.get("edits", {}).values())
        log(f"family {seed}: {made} of {edits} edits, {one['seconds']} s, {'BROKEN' if one['wrong'] else 'fine'}")
        if one["verdict"] != "fine":
            log(f"  {one['verdict']}")
        for w in one["wrong"]:
            log(f"  {w}")
        for w in one.get("reappeared", []):
            log(f"  reappeared after an unanswered write: {w}")
        for w in one.get("instant", []):
            log(f"  {w[3]}: {w[:3]}")
        if one["wrong"]:
            log(one.get("detail", ""))
        with (Path(args.log) / f"{args.name}.jsonl").open("a") as j:
            j.write(json.dumps(one, ensure_ascii=False) + "\n")
    return one


def shard(n: int, args: argparse.Namespace, options: Options) -> list[dict[str, Any]]:
    """Families one after another until this shard's part of the edits is made. A family that broke is over: the next
    one starts afresh, with the next seed."""
    out, left, i = [], args.edits // args.shards + (n < args.edits % args.shards), 0
    while left > 0:
        size = args.big if args.big and n == 0 and i == 0 else args.family
        one = household(args.seed * 1_000_000 + n * 10_000 + i, min(left, size), args, options)
        left -= max(sum(one.get("edits", {}).values()), 1)
        i += 1
        out.append(one)
    return out


def per_1000(n: int, raced: int) -> float | None:
    return round(1000 * n / raced, 2) if raced else None


def in_short(out: dict[str, Any]) -> str:
    """The last thing on the screen: nobody is to read how many are fine without what was lost in them."""
    n, fine = out["families"], out["families"] - out["broken families"]
    but, raced = len(out["fine, but something lost in an accepted limit"]), out[RACED]
    lines = [
        f"{fine} of {n} households fine, {but} of these with something lost in an accepted limit; {n - fine} broken"
    ]
    lines.append(f"{raced} edits in the same instant as a write of ours to that event. Lost in an accepted limit:")
    for why, (many, rate) in out["accepted limits, parts lost: how many, and for each 1,000 of those edits"].items():
        lines.append(f"  {many}, {rate} per 1,000: {why}")
    return "\n".join(lines)


RACED = "edits in the same instant as a write of ours to that event"


def summary(families: list[dict[str, Any]]) -> dict[str, Any]:
    def total(name: str) -> dict[str, int]:
        c: Counter[str] = Counter()
        for f in families:
            c.update(f.get(name, {}))
        return dict(c.most_common())

    wrong = Counter(kind for f in families for kind in {w[0] for w in f["wrong"]})
    edits = total("edits")
    raced = sum(f.get("raced edits", 0) for f in families)
    verdicts: dict[str, list[int]] = {}
    for f in families:
        verdicts.setdefault(verdict_of(f), []).append(f["seed"])
    lost = [s for k, v in verdicts.items() if k.startswith(THE_SAME) and "nothing was" not in k for s in v]
    lines = Counter(x[3] for f in families for x in f.get("instant", []))
    return {
        "families": len(families),
        "fine, and nothing lost in an accepted limit": len(verdicts.pop("fine", [])),
        "fine, but something lost in an accepted limit": verdicts.pop(FINE_BUT, []),
        "broken families": sum(bool(f["wrong"]) for f in families),
        "broken seeds": [f["seed"] for f in families if f["wrong"]],
        "wrong (families with it)": dict(wrong),
        "verdict 1, not the same everywhere at rest": verdicts.pop("not the same everywhere", []),
        "verdict 2, the same everywhere but an edit lost, back or wrong": {
            k.partition(": ")[2]: v for k, v in sorted(verdicts.items())
        },
        RACED: raced,
        "one household broken by such an instant for so many of them": raced // len(lost) if lost else None,
        "accepted limits, parts lost: how many, and for each 1,000 of those edits": {
            why: [lines[why], per_1000(lines[why], raced)] for why in ACCEPTED
        }
        | {"all of them": [lines.total(), per_1000(lines.total(), raced)]},
        "edits asked for": sum(f["asked"] for f in families),
        "edits": sum(edits.values()),
        "by source": edits,
        "kinds": total("kinds"),
        "events": sum(f.get("events", 0) for f in families),
        "parts of events edited": sum(f.get("fields", 0) for f in families),
        "parts nobody spoke of, compared with the round before": total("fields nobody spoke of"),
        "of them by two at once": sum(f.get("contested", 0) for f in families),
        "and then one of the values said, or the rules' mix": total("contested, by part"),
        "not judged": total("contested, not judged"),
        "faults": total("faults"),
        "counts": total("counts"),
        "did not fit (event-rounds)": total("unfit"),
        "lost or left by what a service does (limits)": total("limits"),
        "of these, what one date was given in the same instant": {
            "parts": sum(len(f.get("instant", [])) for f in families),
            "by household": {f["seed"]: f["instant"] for f in families if f.get("instant")},
        },
        "put back, and gone again by a delete elsewhere": total("gone again"),
        "differ: dates another length there, by the clocks (counted each round)": total("differ"),
        "reappeared after an unanswered write, and gone for good when deleted once more": {
            "events": sum(len(f.get("reappeared", [])) for f in families),
            "by household": {f["seed"]: f["reappeared"] for f in families if f.get("reappeared")},
            "why": dict(Counter(x[1] for f in families for x in f.get("reappeared", []))),
            "for comparison, what the program says it kept (edits of others included)": sum(
                f.get("the program says it kept", 0) for f in families
            ),
        },
        "identical everywhere": not any(f["wrong"] or f.get("limits") or f.get("differ") for f in families),
        "requests": total("requests"),
        "seconds": sum(f["seconds"] for f in families),
    }


def main() -> int:
    if os.environ.get("PYTHONHASHSEED") != "0":  # sets are walked in the same order each time
        os.execve(sys.executable, [sys.executable, *sys.argv], os.environ | {"PYTHONHASHSEED": "0"})
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--edits", type=int, default=2000)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--shards", type=int, default=2)
    p.add_argument("--family", type=int, default=5000, help="edits in one household")
    p.add_argument("--big", type=int, default=0, help="edits in the first household")
    p.add_argument("--one", type=int, help="only the household with this seed, with --edits edits")
    p.add_argument("--no-late", action="store_true", help="a request that timed out never arrives later")
    p.add_argument("--set", nargs="*", default=[], metavar="SWITCH=VALUE",
                   help="a switch of the pretend services, for all households: if_match=1 rewrites=reported …")  # fmt: skip  # noqa: E501
    p.add_argument("--no-gaps", action="store_true", help="no event begins or ends at a time the clocks skip")
    p.add_argument("--trace", default="", help="with --one: everything that happens to the events of this mark (#12)")
    p.add_argument("--services", default=",".join(SERVICES), help="which take part: google,apple")
    p.add_argument("--seeds", default="", metavar="FROM-TO", help="exactly these households, each with --family edits (the"  # noqa: E501
                   " first with --big) and none in the place of one that breaks; --edits and --seed do not count then")  # fmt: skip  # noqa: E501
    p.add_argument("--log", default=tempfile.gettempdir())
    args = p.parse_args()
    options = Options(dict(x.split("=") for x in args.set), not args.no_gaps, args.trace, not args.no_late)
    options.services = tuple(x for x in SERVICES if x in args.services.split(","))
    if not options.services or set(args.services.split(",")) - set(SERVICES):
        p.error(f"--services: some of {', '.join(SERVICES)}")
    Path(args.log).mkdir(parents=True, exist_ok=True)
    if args.one is not None:
        one = family(args.one, args.edits, options, print)
        print(one.pop("detail", ""))
        wrong = one.pop("wrong")
        for w in wrong:
            print("WRONG", *w)
        print(json.dumps(one, ensure_ascii=False, indent=1))
        return 1 if wrong else 0
    args.name = f"seeds-{args.seeds}" if args.seeds else f"seed-{args.seed}"
    for ending in ("jsonl", "log"):
        (Path(args.log) / f"{args.name}.{ending}").unlink(missing_ok=True)
    code = hashlib.sha256()
    for file in [Path(__file__), *sorted((ROOT / "src/chairframe/family").glob("*.py"))]:
        code.update(file.read_bytes())
    with multiprocessing.Pool(args.shards) as pool:
        if args.seeds:
            first, _, last = args.seeds.partition("-")
            seeds = range(int(first), int(last or first) + 1)
            plan = [(x, args.big if args.big and x == seeds[0] else args.family, args, options) for x in seeds]
            families = pool.starmap(household, plan, chunksize=1)
        else:
            found = pool.starmap(shard, [(n, args, options) for n in range(args.shards)])
            families = [f for fs in found for f in fs]
    out = {"command": " ".join(sys.argv[1:]), "code": code.hexdigest()[:16]} | summary(families)
    text = json.dumps(out, ensure_ascii=False, indent=1)
    (Path(args.log) / f"{args.name}-summary.json").write_text(text)
    print(text)
    print(in_short(out))
    return 1 if out["broken families"] else 0


if __name__ == "__main__":
    sys.exit(main())
