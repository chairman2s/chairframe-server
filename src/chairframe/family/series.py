"""The canonical form of a Series: two sides that mean the same are equal in it, however a service writes them."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from . import recur
from .model import Series

_TIME = re.compile(r"\d{4}-\d\d-\d\d(T\d\d:\d\d)?")
_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_ORDER = (
    "FREQ",
    "INTERVAL",
    "BYMONTH",
    "BYWEEKNO",
    "BYYEARDAY",
    "BYMONTHDAY",
    "BYDAY",
    "BYSETPOS",
    "WKST",
    "COUNT",
    "UNTIL",
)


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")
LONGEST = {"title": 2000, "location": 2000, "notes": 100_000}  # what the store takes


def text(value: Any, name: str = "notes") -> str:
    """Spaces at the ends, line ends and the two ways to write é are not changes."""
    out = _CONTROL.sub("", str(value or "").replace("\r\n", "\n").replace("\r", "\n"))
    return unicodedata.normalize("NFC", out).strip()[: LONGEST[name]].strip()


def moment(value: Any) -> str:
    """YYYY-MM-DDTHH:MM or YYYY-MM-DD; empty when it is neither."""
    m = _TIME.match(str(value or ""))
    if not m:
        return ""
    try:
        datetime.fromisoformat(m[0])
    except ValueError:
        return ""
    return m[0]


def _until(value: str, start: str, tz: str) -> str:
    """The last date the rule may give, as YYYYMMDD. Rules are daily or coarser: the time of day adds nothing."""
    m = re.match(r"(\d{8})(?:T(\d{4})\d*(Z)?)?$", value.replace("-", "").replace(":", ""))
    if not m:
        return value
    if m[2] is None:
        return m[1]
    try:
        at = datetime.strptime(m[1] + m[2], "%Y%m%d%H%M")
    except ValueError:
        return value
    if len(start) == 10:
        return m[1]
    if m[3]:
        at = at.replace(tzinfo=UTC).astimezone(ZoneInfo(tz or "UTC")).replace(tzinfo=None)
    if at.strftime("%H:%M") < start[11:16]:
        at -= timedelta(days=1)
    return at.strftime("%Y%m%d")


@lru_cache(maxsize=4096)
def rule(value: str, start: str, tz: str = "") -> str:
    """One text for each repetition: parts in one order, defaults and what the start already says left out. Empty for
    a rule we cannot follow (more than once a day): the event is then its first date, and the service keeps the rule."""
    value = value.strip().upper().removeprefix("RRULE:")
    parts = {}
    for p in value.split(";"):
        name, eq, v = p.partition("=")
        if eq and v.strip():
            parts[name.strip()] = v.strip()
    try:
        recur.parse(value)
    except recur.BadRule:
        return ""
    for name in ("BYHOUR", "BYMINUTE", "BYSECOND"):  # a single one says what the start says
        parts.pop(name, None)
    for name in parts:
        if name.startswith("BY") and name != "BYDAY":
            parts[name] = ",".join(map(str, sorted({int(x) for x in parts[name].split(",")})))
    if "BYDAY" in parts:
        days = {re.sub(r"^\+", "", d.strip()) for d in parts["BYDAY"].split(",")}
        parts["BYDAY"] = ",".join(sorted(days, key=lambda d: (_DAYS.index(d[-2:]) if d[-2:] in _DAYS else 9, d)))
    if parts.get("INTERVAL") == "1":
        del parts["INTERVAL"]
    weeks = "INTERVAL" in parts and "BYDAY" in parts if parts["FREQ"] == "WEEKLY" else "BYWEEKNO" in parts
    if parts.get("WKST") == "MO" or not weeks:  # where a week begins only counts when weeks are counted
        parts.pop("WKST", None)
    if "UNTIL" in parts:
        parts["UNTIL"] = _until(parts["UNTIL"], start, tz)
    first = date.fromisoformat(start[:10])
    by = {k for k in parts if k.startswith("BY")}
    if parts["FREQ"] == "WEEKLY" and by == {"BYDAY"} and parts["BYDAY"] == _DAYS[first.weekday()]:
        del parts["BYDAY"]
        parts.pop("WKST", None)
    elif parts["FREQ"] == "MONTHLY" and by == {"BYMONTHDAY"} and parts["BYMONTHDAY"] == str(first.day):
        del parts["BYMONTHDAY"]
    elif parts["FREQ"] == "YEARLY" and by and by <= {"BYMONTH", "BYMONTHDAY"}:
        month, day = parts.get("BYMONTH"), parts.get("BYMONTHDAY", str(first.day))
        if month == str(first.month) and day == str(first.day):  # the day alone means that day of every month
            del parts["BYMONTH"]
            parts.pop("BYMONTHDAY", None)
    names = [n for n in _ORDER if n in parts] + sorted(n for n in parts if n not in _ORDER)
    return ";".join(f"{n}={parts[n]}" for n in names)


def rule_for_ical(value: str, start: str, tz: str) -> str:
    """The same rule as RFC 5545 wants it: UNTIL in UTC when the event has a time."""
    m = re.search(r"UNTIL=(\d{8})\b", value)
    if not m or len(start) == 10:
        return value
    last = datetime.strptime(m[1] + "235959", "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo(tz or "UTC"))
    return value.replace(m[0], f"UNTIL={last.astimezone(UTC):%Y%m%dT%H%M%SZ}")


def on_date(start: str, end: str, day: str) -> tuple[str, str]:
    """When the occurrence of a date is, by the pattern: the same clock times, as many days on."""
    move = date.fromisoformat(day) - date.fromisoformat(start[:10])
    last = date.fromisoformat(end[:10]) + move
    return day + start[10:], last.isoformat() + end[10:]


def has_date(s: Series, day: str) -> bool:
    """Whether the pattern has this date."""
    try:
        return bool(s.rrule) and recur.occurs_on(s, day)
    except ValueError:
        return False


def canon(s: Series, home: str = "UTC") -> Series | None:
    """The canonical form, with only the overrides that count now. None: it has no usable time."""
    start = moment(s.start)
    if not start:
        return None
    end, all_day = moment(s.end), len(start) == 10
    if len(end) != len(start):
        end = ""
    if all_day or not end:
        end = max(end, _next_day(start) if all_day else start)
    tz = "" if all_day else (s.tz or home)
    out = Series(text(s.title, "title"), start, end, all_day, tz, text(s.location, "location"), text(s.notes))
    out.rrule = rule(s.rrule, start, tz) if s.rrule else ""
    if not out.rrule:  # a series keeps its time of day: it is right on the other dates
        out.start, out.end, out.second = on_the_clock(start, end, tz, s.second)
    elif end < start:  # the night the clocks go back, or nonsense: as long as it is that night
        a, b = recur.moments(datetime.fromisoformat(start), datetime.fromisoformat(end), _known(tz), s.second)
        out.end = _later(start, b - a)
    for day, o in sorted(s.overrides.items()):
        if has_date(out, day) and (own := canon_override(out, day, o, home)):
            out.overrides[day] = own
    return out


def canon_override(s: Series, day: str, o: dict[str, Any], home: str) -> dict[str, Any]:
    """What a date has of its own, against a canonical series; empty: nothing. Times come both or not at all. A date
    with a time in an all-day series has it by the clocks of the home (`date_zone`)."""
    if o.get("cancelled"):
        return {"cancelled": True}
    own: dict[str, Any] = {}
    for f in ("title", "location", "notes"):
        if o.get(f) is not None and (v := text(o[f], f)) != getattr(s, f):
            own[f] = v
    pattern = on_date(s.start, s.end, day)
    start = moment(o.get("start")) or pattern[0]
    if o.get("all_day") is not None and bool(o["all_day"]) != (len(start) == 10):
        start = start[:10] if o["all_day"] else start + "T00:00"
    end = moment(o.get("end")) or (pattern[1] if start == pattern[0] else "")
    second, tz = o.get("second") or [], date_zone(s, home)
    back = len(start) > 10 and len(end) == len(start) and ("end" in second or recur.twice(end, _known(tz)))
    if len(end) != len(start) or (end < start and not back):
        end = _keep_length(start, pattern)
    if len(start) == 10 and end <= start:
        end = _next_day(start)
    when = on_the_clock(start, end, tz, second)
    if when != on_the_clock(*pattern, tz):
        own["start"], own["end"] = when[:2]
        if when[2]:
            own["second"] = when[2]
    return own


def date_zone(s: Series, home: str) -> str:
    """The zone of the times that single dates have."""
    return s.tz or home


def on_the_clock(start: str, end: str, tz: str, second: Collection[str] = ()) -> tuple[str, str, list[str]]:
    """The same moments as the clocks show them, and the `second` that says which: no time that is skipped, and none
    that needs guessing. The rule is recur.moments, as it is for what the pages show."""
    if len(start) == 10 or not tz:
        return start, end, []
    zone = _known(tz)
    a, b = recur.moments(datetime.fromisoformat(start), datetime.fromisoformat(end), zone, second)
    there = [t.astimezone(recur.zone(zone)) for t in (a, b)]
    texts = [recur.show(t.replace(tzinfo=None, fold=0), False) for t in there]
    return texts[0], texts[1], [n for n, t in zip(("start", "end"), there, strict=True) if t.fold]


def _known(tz: str) -> str:
    try:
        recur.zone(tz)
    except ValueError:
        return "UTC"
    return tz


def _later(at: str, by: timedelta) -> str:
    return (datetime.fromisoformat(at) + by).isoformat(timespec="minutes")


def _next_day(day: str) -> str:
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def _keep_length(start: str, pattern: tuple[str, str]) -> str:
    """The end for a moved start: as long as it was; an hour or a day when it was the other kind (as recur.py)."""
    if len(start) == 10:
        length = date.fromisoformat(pattern[1][:10]) - date.fromisoformat(pattern[0][:10])
        return (date.fromisoformat(start) + (length if len(pattern[0]) == 10 else timedelta(days=1))).isoformat()
    length = timedelta(hours=1)
    if len(pattern[0]) > 10:
        length = datetime.fromisoformat(pattern[1]) - datetime.fromisoformat(pattern[0])
    return (datetime.fromisoformat(start) + length).isoformat(timespec="minutes")


def outward(s: Series) -> Series:
    """As the services and the store get it: UNTIL as RFC 5545 wants it."""
    return replace(s, rrule=rule_for_ical(s.rrule, s.start, s.tz)) if s.rrule else s
