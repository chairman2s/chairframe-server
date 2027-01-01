"""Whose change is it? A date of a series can look different because a person changed it, or only because its series,
a copy that a service made of it, or we ourselves did (docs/family.md, Whose change is it). That is answered here, for
every service, and nowhere else. No I/O here.

Three states are known: what the date showed there when we last agreed, or before we wrote; what its series said then
and says now; and what we wrote. What a date *shows* is compared, with all it has from its series, since "of its own"
only says how it differs from that: a date nobody touched differs as soon as its series gets another title."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from datetime import datetime
from typing import Any

from . import recur
from .series import on_date

SAME = "same"  # it shows what it showed
OURS = "ours"  # it shows what we wrote
SERIES = "series"  # it shows what its series says since that was changed
PERSON = "person"  # nothing else explains it

TEXTS = ("title", "location", "notes")
PARTS: dict[str, tuple[str, ...]] = {
    "title": ("title",),
    "start": ("start", "end", "second"),
    "location": ("location",),
    "notes": ("notes",),
}
SOON = 5.0  # seconds: what is said of a date longer after its series was changed is a person's, also if it is as before
CANCELLED: dict[str, Any] = {"cancelled": True}


def whose(
    now: Any,
    was: Any,
    series: Any = None,
    before: Any = None,
    wrote: Collection[Any] = (),
    alike: Callable[[Any, Any], bool] = lambda a, b: a == b,
) -> str:
    """Of one part of a date. `now`, `was`: what the date shows and showed. `series`, `before`: what its series says and
    said. `wrote`: what we sent for that date, whether or not it was answered. Marks of the values do as well."""
    if alike(now, was):
        return SAME
    if any(alike(now, w) for w in wrote):
        return OURS
    if now == series != before:
        return SERIES
    return PERSON


def follows(had: Collection[str], old: Callable[[str], bool]) -> set[str]:
    """The one rule for a date whose series was changed, by us or by anybody: PARTS of the date that go with its series.
    A service can give a date that somebody saves in that instant a copy of all that the series said until then, or
    leave its changed dates as they were. So what had nothing of its own (`had`: the fields that had) in our last
    reading, and shows exactly what the series said just before (`old`), is nobody's: only another value is a person's.
    It does not count what was done to the series, by whom or how often, nor what other dates there are."""
    return {part for part, fields in PARTS.items() if not any(f in had for f in fields) and old(part)}


def same_notes(a: Any, b: Any) -> bool:
    """But for empty lines: the apps of Outlook lose one when a date is saved again."""
    return a == b or (isinstance(a, str) and isinstance(b, str) and a.split() == b.split())


def edits(
    day: str,
    now: Mapping[str, Any] | None,
    was: Mapping[str, Any] | None,
    series: Mapping[str, Any],
    before: Mapping[str, Any],
    zones: tuple[str, str] = ("", ""),
    home: str = "UTC",
) -> set[str]:
    """What a person changed of a date: names of PARTS, and "cancelled" when it was cancelled or put back. `now` and
    `was`: what it has of its own (None: nothing), with times in `zones`, else in the zone of its series. `series` and
    `before`: units of a series (sync.units): title, when, location, notes."""
    now, was = now or {}, was or {}
    if now.get("cancelled"):
        return set() if was.get("cancelled") else {"cancelled"}
    out = set()
    if was.get("cancelled"):  # what somebody puts back is as its series, but for what they gave it
        out, was, before, zones = {"cancelled"}, {}, series, (zones[0], "")
    for f in TEXTS:
        alike = same_notes if f == "notes" else lambda a, b: a == b
        s, b = series.get(f, ""), before.get(f, "")
        if whose(now.get(f, s), was.get(f, b), s, b, alike=alike) == PERSON:
            out.add(f)
    if not series.get("when") or not before.get("when"):
        return out | ({"start"} if any(now.get(f) != was.get(f) for f in PARTS["start"]) else set())
    s, b = (_moments(day, None, u["when"], "", home) for u in (series, before))
    a, c = (_moments(day, x, u["when"], z, home) for x, u, z in ((now, series, zones[0]), (was, before, zones[1])))
    if whose(a, c, s, b) == PERSON:
        out.add("start")
    return out


def cancelled_there(now: Mapping[str, Any], was: Mapping[str, Any]) -> frozenset[str]:
    """The dates that a person has cancelled in a calendar: this reading of it shows them so, and the one before did
    not. `now`, `was`: units (sync.units), without what the service only dropped (Remote.unseen). Nothing else gives
    the sync the right to cancel a date here (`_Run._edit`)."""
    dead = {n[2:] for n, own in now.items() if n.startswith("o:") and own and own.get("cancelled")}
    return frozenset(d for d in dead if not (was.get(f"o:{d}") or {}).get("cancelled"))


def only_zone(now: Mapping[str, Any], was: Mapping[str, Any], home: str = "UTC") -> bool:
    """Whether an event that does not repeat, and did not, got another zone and still begins and ends when it did. That
    is less than any move of it, and no reason to keep what somebody deletes. `now`, `was`: units (sync.units)."""
    a, b = now.get("when"), was.get("when")
    if now.get("rrule") or was.get("rrule") or not all(isinstance(x, list | tuple) and len(x) > 2 for x in (a, b)):
        return False
    if a == b or len(a[0]) == 10 or len(b[0]) == 10:
        return False
    return _whole(a, home) == _whole(b, home)


def shows(day: str, own: Mapping[str, Any], when: Any, old: Any, home: str) -> bool:
    """Whether a date with these hours of its own, in a series of `when`, is when it was by `old`."""
    return _moments(day, own, when, "", home) == _moments(day, None, old, "", home)


def _whole(when: Any, home: str) -> tuple[Any, ...]:
    own = {"start": when[0], "end": when[1], "second": when[3] if len(when) > 3 else []}
    return _moments(when[0][:10], own, when, "", home)


def _moments(day: str, own: Mapping[str, Any] | None, when: Any, zone: str, home: str) -> tuple[Any, ...]:
    """When a date begins and ends, however it is written."""
    own = own or {}
    start, end = on_date(when[0], when[1], day)
    at = own.get("start", start), own.get("end", end)
    if len(at[0]) == 10:
        return at
    tz = (zone if own.get("start") else "") or when[2] or home
    a, b = (datetime.fromisoformat(x) for x in at)
    try:
        return tuple(recur.moments(a, b, tz, own.get("second") or ()))
    except ValueError:
        return at
