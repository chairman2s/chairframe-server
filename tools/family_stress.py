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
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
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
ZONES = (HOME, HOME, HOME, HOME, "America/New_York", "Asia/Tokyo", "Europe/London")
FIRST, LAST = date(2026, 12, 1), date(2029, 2, 1)  # the years looked at
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
LONG_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SERVICES = ("google", "outlook", "apple")
NIGHTS = (date(2027, 3, 28), date(2027, 10, 31), date(2027, 10, 31))  # the clocks change
T0 = 1_798_466_400.0
DAY = timedelta(days=1)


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
    zone = re.search(r'TZID="?([^";:]+)', props)
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}T{v[9:11]}:{v[11:13]}", "UTC" if v.endswith("Z") else zone[1] if zone else HOME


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


def write_ics(e: Ev, uid: str, now: float, extra: str = "") -> str:
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")

    def when(name: str, at: str) -> str:
        if "*" in at or (e.tz == "UTC" and len(at) > 10):  # the zone's name does not tell which of the two
            return f"{name}:{convert(at, e.tz, 'UTC').replace('-', '').replace(':', '')}00Z"
        v = at.replace("-", "").replace(":", "")
        return f"{name};VALUE=DATE:{v}" if len(at) == 10 else f"{name};TZID={e.tz}:{v}00"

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
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Apple Inc.//macOS 15.0//EN", *event(whole, more)]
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

    def edit(self) -> None:
        r = self.h.r
        if r.random() < 0.06:
            self.away = not self.away
        if not self.away and r.random() < 0.8 and not self.outbox:
            self.look()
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
            if y < 0.3 and self.overrides.get(key):
                return one | {"key": f"{key}@{r.choice(sorted(self.overrides[key]))}", "delete": True}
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
        if r.random() < 0.4:
            put["title"] = title
        if r.random() < 0.25:
            put["location"] = r.choice(("", m.words()))
        if r.random() < 0.25:
            put["notes"] = m.notes()
        if r.random() < 0.3 or not put:
            put["start"], put["end"] = m.span()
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

    def edit(self) -> None:
        events = self.all()
        x, n = self.r.random(), len(events)
        if not events or x < self.h.birth(n):
            if self.r.random() < 0.08:
                self.h.invite()
                return
            with self.h.allowed():
                self.told([], lambda: self.create(self.new()))
            return
        if x < 0.32 and self.trash and self.r.random() < 0.3:
            i, was = self.trash.pop()
            mark = read_mark(was)
            if mark and all(e.mark != mark for e in events.values()) and not self.h.has_live(mark):
                self.told([i], lambda: self.restore(i, was))
            return
        e = self.r.choice(sorted(events.values(), key=lambda e: (e.mark, e.start, e.title)))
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
        made = do()
        after = {i: self.one(i) for i in [*ids, *([made] if made else [])]}
        o, back = self.h.oracle, [e.mark for i, e in after.items() if e and not before.get(i)]
        for mark in back:
            dead = o.deleted.get(mark)
            read = min(self.h.read_at.get(s, -1) for s in self.h.services)  # else a delete may be news that is older
            if dead and dead[-1][0] <= read and mark not in self.h.here():
                o.put_back[mark] = self.name, o.n + 1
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

    def all(self) -> dict[str, Ev]:
        raise NotImplementedError

    def one(self, i: str) -> Ev | None:
        raise NotImplementedError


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

    def locked(self, i: str) -> bool:
        o = self.g.calendars["primary"].events[i]
        return not o["organizer"].get("self") and not o.get("guestsCanModify")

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

    def change(self, e: Ev, put: dict[str, Any]) -> None:
        tz = put.get("tz", e.tz)
        same = put.get("rule") == e.rule != ""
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

    def remove(self, e: Ev) -> None:
        cal = self.g.calendars["primary"]
        was = [copy.deepcopy(x) for x in cal.events.values() if x["id"] == e.id or x.get("recurringEventId") == e.id]
        self.g.person.delete(e.id)
        self.trash.append((e.id, (e.mark, was)))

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

    def change(self, e: Ev, put: dict[str, Any]) -> None:
        tz = put.get("tz", e.tz)
        body = self.body(put, tz)
        if put.get("rule") == "new" or ("start" in put and put["start"][:10] != e.start[:10]):
            body["recurrence"] = self.m.graph(put["start"]) if put["rule"] and self.r.random() < 0.8 else None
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
        self.trash.append((e.id, (e.mark,)))

    def restore(self, i: str, was: Any) -> None:
        if self.o.events[i].calendar == "deleted":
            self.o.person_moves(i, "cal-main")

    def copy(self, e: Ev, title: str) -> str:
        new = self.o.person_copies(e.id)
        self.o.person_edits(new.id, subject=title)
        return new.id


class InApple(There):
    name = "apple"

    def all(self) -> dict[str, Ev]:
        return read_apple(self.h.apple)

    def one(self, i: str) -> Ev | None:
        there = self.h.apple.events().get(i)
        return read_ics(i, there[1]) if there else None

    def locked(self, i: str) -> bool:
        return "ORGANIZER" in self.h.apple.events()[i][1]

    def put(self, i: str, uid: str, e: Ev, extra: str = "") -> None:
        there = pattern(e.rule, e.start, e.tz) if e.rule else ()
        e.dates = {d: x for d, x in e.dates.items() if d in there}
        e.strays = []
        self.h.apple.put(write_ics(e, uid, self.h.now + self.h.skew["apple"], extra), i)

    def uid(self, i: str) -> str:
        return _unescape(_components(self.h.apple.events()[i][1])[0]["UID"][0][1])

    def create(self, e: Ev) -> str:
        i, uid = f"/1234/calendars/family/{self.h.marks}-APPLE.ics", f"{self.h.marks:08X}-APPLE"
        alarm = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:x\r\nTRIGGER:-PT15M\r\nEND:VALARM"
        self.put(i, uid, e, alarm if self.r.random() < 0.3 else "")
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

    def remove(self, e: Ev) -> None:
        self.trash.append((e.id, (e.mark, self.h.apple.events()[e.id][1])))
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


class Oracle:
    """What people did since all sides were last the same, event by event (by the number in its title)."""

    def __init__(self, trace: str = "") -> None:
        self.n, self.trace = 0, trace
        self.edits: Counter[str] = Counter()  # that took effect
        self.kinds: Counter[str] = Counter()
        self.ever: set[str] = set()
        self.dropped: set[str] = set()  # somebody deleted it, in any round
        self.exists: set[str] = set()  # when all were last the same
        self.last: dict[str, Ev] = {}  # each that was deleted, as it was then
        self.final: set[str] = set()  # came back, see `House.excuse`, and was deleted once more
        self.renamed: set[str] = set()  # one event's number on another
        self.shared: set[str] = set()  # not judged: invitations in two services, and what got another's number
        self.agreed: dict[str, dict[str, Any]] = {}  # of each event: what it was when all was last at rest
        self.fields = self.contested = self.silent = 0
        self.limits: Counter[str] = Counter()  # differences that are known, and are not the program's to avoid
        self.new_round()

    def new_round(self) -> None:
        self.said: dict[str, dict[str, list[Said]]] = {}
        self.deleted: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
        self.born: dict[str, list[tuple[int, str]]] = {}
        self.loose: set[tuple[str, str]] = set()
        self.echoes: set[tuple[str, str]] = set()  # a date that shows what it did, the series being changed
        self.touched: set[str] = set()  # saved without a change, which a service takes for one
        self.put_back: dict[str, tuple[str, int]] = {}  # in a calendar where the program had read that it was gone
        self.moved: dict[str, str] = {}  # what came out of a split -> what was split
        # (event, part): what a person said of one date in Google after our last read of the event and before our write
        # of the same field of its series, and what the wall had there then. From `Trouble.raced`, not the program.
        self.raced: dict[tuple[str, str], tuple[int, str]] = {}
        self.instant: list[tuple[str, str, str]] = []  # lost so, if all else about the event is right: `House.check`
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
            self.moved[new[0]] = old[0]
            if not after.get(was[0]):
                self.shared |= {
                    new[0],
                    old[0],
                }  # all of it: the new one gets every later edit of the old, title and all
        elif len(new) > 1:  # split when it had been deleted: that brought it back, with what it had here
            self.moved[new[1]] = new[0]
        for i in {**before, **after}:
            a, b = before.get(i), after.get(i)
            if a is None and b is None:
                continue
            x, y = a.said() if a else {}, b.said() if b else {}
            if x == y:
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
                self.dropped.add(mark)
                self.last[mark] = a  # type: ignore[assignment]
                self.kinds["delete"] += 1
                continue
            if a is None:
                self.final.discard(mark)
                self.born.setdefault(mark, []).append((self.n, side))
                self.ever.add(mark)
                self.kinds["create"] += 1
            else:
                self.kinds["change"] += 1
            for part in x.keys() | y.keys():
                if x.get(part) != y.get(part):
                    if side != "hub" and " " in part and x.get("time") != y.get("time"):
                        self.loose.add((mark, part))  # the series was moved: what its dates lose is the service's doing
                    name = part.rpartition(" ")[2]
                    same = a and name in ("title", "location", "notes") and x.get(part, x[name]) == y.get(part, y[name])
                    (self.echoes.add if same and name != part else self.echoes.discard)((mark, part))
                    shown = None
                    if part == "time" and side != "hub":
                        shown = (next(iter(b.spans(True).values()), None), *y[part][1:])
                    self.said.setdefault(mark, {}).setdefault(part, []).append(
                        Said(self.n, side, part, x.get(part), y.get(part), shown)
                    )
        if did:
            self.edits[who or side] += 1
        else:
            self.kinds["no effect"] += 1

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
            if where and not there and all(n < put for n, *_ in dead):
                if mark in self.unguarded:
                    self.limits["what was put back in Outlook was lost to our delete, without If-Match"] += 1
                else:
                    out.append(("lost", mark, f"put back in {where} after it was gone, and nobody deleted it since"))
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
            elif there and not self.said.get(mark) and not self.born.get(mark) and mark not in self.touched:
                out.append(("back", mark, "deleted, and changed by nobody"))
            if there and not dead:
                out += self._parts(mark, hub[mark])
                out += self._unsaid(mark, hub[mark])
        for mark in hub.keys() - self.renamed:
            if mark not in self.ever:
                out.append(("made up", mark, "nobody made it"))
            elif mark not in self.exists and mark not in self.born and mark not in self.deleted and mark not in skip:
                out.append(("back", mark, "deleted in an earlier round"))
        return out

    def _unsaid(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]]:
        """What is another than when all was last at rest, and nobody said so. Of a date: only when nobody has moved the
        series or cancelled the date, or said the same thing of the series, since all of these change what it shows."""
        was, now, parts = self.agreed.get(mark), e.said(), self.said.get(mark, {})
        if was is None or mark in self.renamed or mark in self.moved or mark in self.moved.values():
            return
        for part in {**was, **now}:
            day, _, name = part.rpartition(" ")
            if part in parts or (day and not parts.keys().isdisjoint(("time", name, f"{day} gone"))):
                continue
            self.silent += 1
            if was.get(part) != now.get(part):
                out = f"{part} was {was.get(part)!r} and is {now.get(part)!r}"
                yield "changed by nobody", mark, f"{out}; said: {sorted(parts)}"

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

    @staticmethod
    def _cut_short(parts: dict[str, list[Said]], want: Any, got: Any) -> bool:
        """Whether the series only begins later than said because people cancelled each of its dates until then. What
        there is to see is the same, and `compare` looks at that."""
        if not want[0] or not got[0] or isinstance(want[0][0], str) or want[1] != got[1] or not got[2]:
            return False
        before = [d for d in want[2] if d < got[2][0]]
        return (
            want[2][len(before) :] == got[2]
            and want[0][1] - want[0][0] == got[0][1] - got[0][0]
            and all(f"{d} gone" in parts and parts[f"{d} gone"][-1].after for d in before)
        )

    def _parts(self, mark: str, e: Ev) -> Iterator[tuple[str, str, str]] | list[tuple[str, str, str]]:
        out, now = [], e.said()
        parts = self.said.get(mark, {})
        time_sides = {s.side for s in parts.get("time", ())}
        origin = self.said.get(self.moved.get(mark, ""), {})
        for part, edits in parts.items():
            self.fields += 1
            sides = {s.side for s in edits}
            if (mark, part) in self.loose or any(s.side not in sides for ss in origin.values() for s in ss):
                self.contested += 1
                continue
            chain = all(b.before == a.after for a, b in itertools.pairwise(edits))
            if len(sides) > 1:  # back to an earlier value: whether the one who did so knew of the other, nobody can say
                values = [edits[0].before, *(s.after for s in edits)]
                chain = chain and all(v not in values[:i] for i, v in enumerate(values))
            day, _, name = part.rpartition(" ")
            if day:
                around = {s.side for p, ss in parts.items() if p.startswith(day) for s in ss}
                if (mark, part) in self.echoes:  # nobody spoke of this date: who changes it with the series may
                    around |= {s.side for s in parts.get(name, ())}
                chain = chain and len(around | time_sides) == 1
            if not chain:
                self.contested += 1
                if not day and part != "time" and now[part] not in [s.after for s in edits]:
                    out.append(("nobody's value", mark, f"{part} is {now[part]!r}, of {edits}"))
                continue
            want = edits[-1].after
            if not day:
                got = now[part]
            else:
                if day not in e.spans():
                    continue
                gone = f"{day} gone" in now
                if name == "gone":
                    got = gone or None
                elif gone:
                    continue
                else:
                    got = now.get(part)
                    if want is None or got is None:  # as the series has it
                        base = e.spans()[day] if name == "time" else now[name]
                        want, got = want or base, got or base
            if part == "time" and got != want and (got == edits[-1].shown or self._cut_short(parts, want, got)):
                continue
            if got != want and not (len(edits) == 1 and self._from_old(mark, edits[0], got)):
                at, wall = self.raced.get((mark, part), (0, ""))
                if at == edits[-1].n and (got == wall or part not in now):
                    self.instant.append((mark, part, f"it is {got!r}, not {want!r}, said in the same instant"))
                    continue
                out.append(("edit lost", mark, f"{part} is {got!r}, not {want!r}: {edits}"))
        return out


def knows(knew: dict[str, Any], s: Said) -> bool:
    """Whether a side that has these parts had heard of this edit. Of times and rules changed by two, a part. In Google
    a series whose first start is skipped begins one step earlier, on a cancelled date (docs/family-google.md)."""
    now = knew.get(s.part)
    if s.part == "time" and s.shown is not None and now == s.shown:
        return True  # just what the app shows there in which it was said, on a night the clocks skip it
    if s.part == "time" and now and s.after and now[0] and s.after[0] and s.after[2] and len(now[1]) > 0:
        early = [d for d in now[2] if d < s.after[2][0]]
        same = now[1] == s.after[1] and now[0][1] - now[0][0] == s.after[0][1] - s.after[0][0]
        if early and same and now[2][len(early) :] == s.after[2] and all(f"{d} gone" in knew for d in early):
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
    if not early or not same or there[2][len(early) :] != now[2]:
        return False
    if any(not (x := parts.get(f"{d} gone")) or x[-1].after is not True for d in early):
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


class Trouble(httpx.BaseTransport):
    """The way to a service, where things go wrong. Before each request somebody may do something.

    It keeps its own record of what our creates and deletes did there and what the program was told, for `why_back`:
    since all was last at rest."""

    def __init__(self, house: House, name: str, inner: httpx.BaseTransport) -> None:
        self.h, self.name, self.inner = house, name, inner
        self.late: list[tuple[int, httpx.Request]] = []
        self.n = 0
        self.plan: Callable[[httpx.Request], str] | None = None  # a test says what goes wrong
        self.read: dict[str, int] = {}  # each event of Outlook: how many edits there had been when it was last read
        self.rest()
        self.seen: dict[str, int] = {}  # each event of Google: how many edits there had been when it was last read
        # What the program is deleting there right now, and what it had written down of that when it began
        self.deleting: tuple[str, list[Any]] | None = None
        self.telling: list[tuple[str, Any]] = []  # answers of which nothing is written down yet
        self.listed: set[str] = set()  # in a list that the program is going through

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        h, r = self.h, self.h.r
        request.read()
        self.n += 1
        h.now += r.random()
        try:
            h.meanwhile(self.name)
        except Crash:
            if request.method == "DELETE":  # on its way, as far as the program can tell: it has no later word of it
                self.sent(request)
            raise
        self.arrive()
        login = "login.microsoftonline" in str(request.url)
        write = request.method not in ("GET", "PROPFIND", "REPORT") and not login
        h.requests[self.name, "write" if write else "read"] += 1
        sent = request.extensions["sent"] = self.sent(request) if write else None
        what = self.plan(request) if self.plan else "" if r.random() >= h.trouble else "any"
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
            self.late.append((self.n + r.randint(1, 12), request))
            raise httpx.ReadTimeout("no answer", request=request)
        if what.startswith("crash"):
            if what == "crash after":
                self.give(request)
            raise Crash
        if what == "401":
            h.expire_access(self.name)
            return self.told(request, self.give(request))
        if sent:  # an answer: it was not done
            self.telling.append(("heard", sent))
        return httpx.Response(
            int(what), headers={"Retry-After": "3"} if what == "429" else {}, json={}, request=request
        )

    def arrive(self, all_: bool = False) -> None:
        now, self.late = (
            [q for n, q in self.late if n <= self.n or all_],
            [x for x in self.late if x[0] > self.n and not all_],
        )
        for q in now:
            self.give(q)

    # our own record

    def rest(self) -> None:
        """Every request has arrived and all has been read: from here on the program knows each event there."""
        self.made: dict[str, Sent] = {}  # the create that made each event
        self.asked: dict[str, Sent] = {}  # the last delete of each
        self.known: dict[str, str] = {}  # told of when it was here too, or that its id is taken: no news later on
        self.perhaps: set[str] = set()  # in a list, and the program was stopped before it had gone through it
        # Each that had been deleted here when the program next heard of it: its version, and how many edits there were
        self.first: dict[str, tuple[str, int]] = {}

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
            sent = self.asked[i] = Sent("delete", guard, i, self.meant(i, guard))
            self.first.pop(i, None)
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
                self.made[i] = sent

    def told(self, request: httpx.Request, answer: httpx.Response) -> httpx.Response:
        """The program has this answer now. What it does not write down before it is killed, it does not know."""
        if sent := request.extensions["sent"]:
            sent.answered = True
            self.telling.append(("heard", sent))
            if sent.kind == "create" and (answer.is_success or answer.status_code in (409, 412)):
                bare = self.name == "apple" and "etag" not in answer.headers
                how = "our create was answered, but not with a version" if bare else "our create was answered"
                self.telling.append(("known", (sent.id, how)))  # it is there, or was
        some = self.made.keys() - self.known
        some |= {i for i, x in self.asked.items() if not x.heard and i not in self.first}
        if some and answer.is_success and answer.content:
            text, here = unquote(answer.text), None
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
                self.asked[i] = Sent("delete", self.version(i), i, self.h.people[self.name].one(i))
                self.first.pop(i, None)

    def ended(self, well: bool) -> None:
        """The program has come to the end of a step, or it was stopped or killed."""
        if well:
            self.known |= dict.fromkeys(self.listed, "it was told of the event before")
        else:
            self.perhaps |= self.listed
        self.listed.clear()
        self.telling.clear()

    def why_back(self, i: str, deleted: int) -> tuple[str, Ev | None]:
        """Why an event that was deleted may be here again, for all that the program could know: which write of ours got
        no answer. ("", None) if it could have known better, or if there was none. `deleted`: when, in edits."""
        made, asked, (first, n) = self.made.get(i), self.asked.get(i), self.first.get(i, ("", -1))
        if n < deleted:
            return "", None  # not told of it after the delete
        if made and i not in self.known and not asked:
            if self.name == "google" and first == made.version:
                return "", None  # Google says when it was made and last changed: nobody has put it back
            why = "a create" + ", killed before it wrote down the answer" * made.answered
            return why + ", killed while reading a list it was in" * (i in self.perhaps), made.left
        if asked and not asked.heard and first != asked.guard:
            return "a delete", asked.left
        return "", None

    def raced(self, q: httpx.Request) -> httpx.Response:
        """Gives it to Google. When it changes a series, notes each date whose own text it writes over, if a person gave
        it that text after we had last read any of the event (docs/family-google.md, What cannot be done)."""
        i, oracle, people = unquote(q.url.path.rpartition("/")[2]), self.h.oracle, self.h.people["google"]
        write = q.method in ("PATCH", "PUT")
        old = people.one(i) if write else None
        answer = self.inner.handle_request(q)
        if q.method == "GET" and answer.is_success:
            text = unquote(str(q.url.path)) + answer.text
            self.seen |= {i: oracle.n for i in self.h.google.calendars["primary"].events if i in text}
        new = people.one(i) if old and old.rule and answer.is_success else None
        if not old or not new:
            return answer
        a, b = old.said(), new.said()
        for part, value in a.items():
            day, _, f = part.rpartition(" ")
            if not day or f not in ("title", "location", "notes") or a[f] == b[f] or b.get(part, b[f]) != b[f]:
                continue
            said = oracle.said.get(old.mark, {}).get(part, [])
            if said and (s := said[-1]).side == "google" and s.after == value and s.n > self.seen.get(i, oracle.n):
                hub = [
                    e.said()
                    for k in self.h.store.all("events")
                    if (e := read_hub(self.h.store, k)) and e.mark == old.mark
                ]
                if len(hub) == 1:
                    oracle.raced[old.mark, part] = s.n, hub[0].get(part, hub[0][f])
        return answer

    def give(self, request: httpx.Request) -> httpx.Response:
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
        answer = self.inner.handle_request(q)
        if request.method == "GET" and answer.status_code == 200 and old:
            self.read[i] = oracle.n
        if passed and answer.status_code == 204:
            oracle.unguarded[passed] = self.read.get(i, oracle.n)
        if sent:
            self.arrived(sent, answer, had)
        return answer


class Graph(OutlookFake):
    def _delta(self, where: str, path: str, query: dict[str, str], prefer: str, zone: str) -> dict[str, Any]:
        """A first list of several pages has no version yet, and must not be taken for one that is too old."""
        oldest = self.oldest
        if query.get("$skiptoken", "").split("_")[2:3] == ["-1"]:
            self.oldest = -1
        try:
            return super()._delta(where, path, query, prefer, zone)
        finally:
            self.oldest = oldest


class House:
    def __init__(self, path: Path, seed: int, options: Options) -> None:
        self.r = r = random.Random(seed)
        self.path, self.options, self.now = path, options, T0
        self.maker, self.oracle = Maker(r, options.gaps), Oracle(options.trace)
        self.marks = 0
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
        self.differ: Counter[str] = Counter()  # not the same everywhere, for a known reason
        self.invalid: list[tuple[str, str]] = []  # what is wrong with the files that the program sent to Apple
        self.instant: list[list[str]] = []  # one date changed in Google in the same instant as the series by us
        self.reappeared: list[list[str]] = []  # deleted, and here again after a write of ours without an answer
        self.kept = 0  # what the program says of that; only to be shown beside it
        self.skew = {"apple": r.choice((0.0, 0.0, -40.0, 90.0))}
        self.setting = {"rewrites": r.choice(("reported", "reported", "kept", "moved"))}
        self.google = FakeGoogle(
            HOME, r.choice((0.0, 37.0, -20.0)), self.clock, self.setting["rewrites"], r.choice((7, 50, 250))
        )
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
            if name == "rewrites":
                self.google.rewrites = self.setting["rewrites"] = value
            else:
                assert hasattr(o, name)
                setattr(o, name, value == "1")
        self.setting |= {k: v for k, v in vars(o).items() if isinstance(v, bool)}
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
        for name in self.services:
            self.sync.add_account(name, "c", name)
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
            return GoogleCalendar(self, "primary", client=client, sleep=self.sleep)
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

    def said_here(self, who: str, op: dict[str, Any]) -> dict[str, Any]:
        """As POST /api/family/ops does it, and notes what it changed."""
        keys = [op["key"].partition("@")[0], *([op["to"]] if "to" in op else [])]
        for k in keys:
            keys += [d for d in self.store._splits.get(k, {}).values() if d not in keys]
        before = {k: read_hub(self.store, k) for k in keys}
        try:
            (answer,) = self.store.apply(who, [copy.deepcopy(op)], tz=HOME)
        finally:  # a server that is killed here has saved it, or it has not
            after = {k: read_hub(self.store, k) for k in keys}
            self.oracle.note("hub", before, after, who)
            self.called |= {k: e.mark for es in (before, after) for k, e in es.items() if e}
            key, new = op["key"], after.get(op.get("to", ""))
            gone = key in self.called and not before[key] and not after[key]
            if "split" in op and new and not before[op["to"]] and gone:  # what others say of it is for the new one
                put = {{"start": "time"}.get(k, k) for k in op["set"]}
                self.oracle.went_on[self.called[key]] = new.mark, self.oracle.n, put
        if "error" in answer:
            self.counts[f"here: {answer['error'][:50]}"] += 1
        if "kept" in answer:
            self.counts["a delete gave way at once"] += 1
        return answer

    def meanwhile(self, name: str) -> None:
        if self.quiet:
            return
        x = self.r.random()
        self.by.append("")
        if x < 0.05:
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
        began = self.oracle.n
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
        if report.state == "ok":
            self.read_at[name] = began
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
            self.safely(self.step, self.r.choice(self.services))
            if self.r.random() < 0.03:
                self.counts["lost sync tokens"] += 1
                self.expire_lists(self.r.choice(self.services))
        self.settle()
        self.check()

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
        by_mark = {e.mark: e for e in hub}
        with store.transaction() as db:
            rows = db.execute("SELECT key FROM sync_links WHERE why != ''").fetchall()
        unfit = {e.mark for (k,) in rows if (e := read_hub(store, k))}
        skip = self.oracle_skips | unfit
        wrong += self.oracle.verdict(by_mark, skip)
        bad = {mark for _, mark, _ in wrong}  # then it is not only that instant
        instant = [x for x in self.oracle.instant if x[0] not in bad]
        wrong += [("edit lost", mark, f"{part}: {words}") for mark, part, words in self.oracle.instant if mark in bad]
        if instant:
            self.oracle.limits[INSTANT] += len(instant)
        self.instant += [[*x] for x in instant]
        excused = {}
        for i, (kind, mark, words) in enumerate(wrong):
            if kind == "back" and mark not in skip:
                why, more = self.excuse(mark, hub, words)
                wrong[i] = (kind, mark, f"{words}; {more}")
                if why:
                    excused[mark] = why
        wrong = [w for w in wrong if w[0] != "back" or w[1] not in excused]
        self.oracle_skips = unfit
        self.oracle.exists = set(by_mark)
        self.last_said, self.last_deleted = self.oracle.said, self.oracle.deleted
        self.oracle.agreed = {e.mark: e.said() for e in hub}
        self.oracle.new_round()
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

    oracle_skips: set[str] = set()  # noqa: RUF012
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


def family(seed: int, edits: int, options: Options, log: Callable[[str], None], per_round: int = 60) -> dict[str, Any]:
    """One household: rounds of edits until there are enough of them, or something is wrong."""
    path = Path(tempfile.mkdtemp(prefix="family-stress-"))
    began = time.time()
    out: dict[str, Any] = {"seed": seed, "wrong": []}
    house = None
    same_every_time(seed)
    try:
        house = House(path, seed, options)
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
                    "unfit": dict(house.unfit), "fields": o.fields, "fields nobody spoke of": o.silent,
                    "contested": o.contested, "setting": house.setting,
                    "limits": dict(o.limits), "differ": dict(house.differ),
                    "instant": house.instant, "reappeared": house.reappeared, "the program says it kept": house.kept,
                    "events": len(o.ever),
                    "requests": {f"{a} {b}": n for (a, b), n in house.requests.items()}}  # fmt: skip
            with contextlib.suppress(Exception):
                house.store.close()
        shutil.rmtree(path, ignore_errors=True)
    out["seconds"] = round(time.time() - began, 1)
    return out


def household(seed: int, edits: int, args: argparse.Namespace, options: Options) -> dict[str, Any]:
    """One family, and what became of it in the log."""
    with (Path(args.log) / f"{args.name}.log").open("a", buffering=1) as f:

        def log(line: str) -> None:
            f.write(f"{datetime.now():%H:%M:%S} {line}\n")

        one = family(seed, edits, options, log)
        one["asked"] = edits
        made = sum(one.get("edits", {}).values())
        log(f"family {seed}: {made} of {edits} edits, {one['seconds']} s, {'BROKEN' if one['wrong'] else 'fine'}")
        for w in one["wrong"]:
            log(f"  {w}")
        for w in one.get("reappeared", []):
            log(f"  reappeared after an unanswered write: {w}")
        for w in one.get("instant", []):
            log(f"  {INSTANT}: {w}")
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


def summary(families: list[dict[str, Any]]) -> dict[str, Any]:
    def total(name: str) -> dict[str, int]:
        c: Counter[str] = Counter()
        for f in families:
            c.update(f.get(name, {}))
        return dict(c.most_common())

    wrong = Counter(kind for f in families for kind in {w[0] for w in f["wrong"]})
    edits = total("edits")
    return {
        "families": len(families),
        "broken families": sum(bool(f["wrong"]) for f in families),
        "broken seeds": [f["seed"] for f in families if f["wrong"]],
        "wrong (families with it)": dict(wrong),
        "edits asked for": sum(f["asked"] for f in families),
        "edits": sum(edits.values()),
        "by source": edits,
        "kinds": total("kinds"),
        "events": sum(f.get("events", 0) for f in families),
        "parts of events edited": sum(f.get("fields", 0) for f in families),
        "parts nobody spoke of, compared with the round before": sum(
            f.get("fields nobody spoke of", 0) for f in families
        ),
        "of them by two at once": sum(f.get("contested", 0) for f in families),
        "faults": total("faults"),
        "counts": total("counts"),
        "did not fit (event-rounds)": total("unfit"),
        "lost or left by what a service does (limits)": total("limits"),
        INSTANT: {
            "dates' texts": sum(len(f.get("instant", [])) for f in families),
            "by household": {f["seed"]: f["instant"] for f in families if f.get("instant")},
        },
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
    return 1 if out["broken families"] else 0


if __name__ == "__main__":
    sys.exit(main())
