"""Events in the nights the clocks change, as every adapter has to carry them (docs/family.md)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from chairframe.family import recur
from chairframe.family.model import Series

_TIMES = ("01:30", "02:15", "02:30", "03:00", "04:00")
NIGHTS = [
    (f"{day}T{a}", f"{day}T{b}", list(second))
    for day in ("2027-10-31", "2027-03-28")
    for a in _TIMES
    for b in _TIMES
    for second in ((), ("start",), ("end",), ("start", "end"))
]


def moments(s: Series) -> list[tuple[datetime, datetime]]:
    day = "2027-10-31" if s.start < "2027-10-31" else "2027-03-28"
    own = s.overrides.get(day, {}) if s.rrule else {"start": s.start, "end": s.end, "second": s.second}
    start, end = (datetime.fromisoformat(own.get(n) or day + getattr(s, n)[10:]) for n in ("start", "end"))
    return [recur.moments(start, end, s.tz, own.get("second") or ())]


def nights(rrule: str) -> list[Series]:
    """Every pair of times, as what people say, for an event of its own or for one date of a series."""
    out = []
    for start, end, second in NIGHTS:
        if end < start and "end" not in recur.second(start, end, "Europe/Oslo", second):
            continue  # nonsense, which the store does not take either
        s = Series(title="Night", start=start, end=end, tz="Europe/Oslo", second=second)
        if rrule:
            if start[:7] != "2027-10":
                continue
            own = {"start": start, "end": end, "second": second}
            s = replace(s, start="2027-10-17T10:00", end="2027-10-17T10:45", rrule=rrule, second=[])
            s.overrides = {"2027-10-31": own}
        out.append(s)
    return out
