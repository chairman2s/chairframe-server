"""Repetition rules of calendars (RRULE, RFC 5545): "every other Tuesday until June" as days and times.

expand() works out only the part that is asked for, so a daily event from 2009 costs no more than a new one. Times
are wall-clock times of the event's own zone; the caller turns them into instants.
"""

from __future__ import annotations

import calendar
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_BYDAY = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
_FREQ = ("YEARLY", "MONTHLY", "WEEKLY", "DAILY", "HOURLY", "MINUTELY")
_LIMITS = {
    "BYMONTH": (1, 12), "BYMONTHDAY": (-31, 31), "BYYEARDAY": (-366, 366), "BYWEEKNO": (-53, 53),
    "BYHOUR": (0, 23), "BYMINUTE": (0, 59), "BYSECOND": (0, 60), "BYSETPOS": (-366, 366),
}  # fmt: skip
MOST_TIMES = 1500  # in one day; more than one every minute is no calendar


class BadRule(ValueError):
    pass


class TooMuch(Exception):
    """A calendar that takes too long to work out."""


class Work:
    """Counts steps, so that a strange or hostile calendar cannot keep the server busy. One event that takes too many
    is a BadRule; when all of them together take too long, it is TooMuch."""

    def __init__(self, seconds: float = 20.0, one: int = 200_000) -> None:
        self._until, self._one, self._left, self._next = time.monotonic() + seconds, one, one, 0

    def begin(self) -> None:
        """The next event."""
        self._left, self._next = self._one, 0
        self.tick()

    def spend(self, n: int = 1) -> None:
        """Before the work is done and its memory taken, not after."""
        self._left -= n
        if self._left < 0:
            raise BadRule("too many times")
        self.tick(n)

    def tick(self, n: int = 1) -> None:
        """Only looks at the time."""
        self._next -= n
        if self._next <= 0:
            self._next = 2000
            if time.monotonic() > self._until:
                raise TooMuch


@dataclass(slots=True)
class Rule:
    freq: str
    interval: int = 1
    count: int | None = None
    until: str | None = None  # as written: what it means depends on the event
    wkst: int = 0
    byday: tuple[tuple[int, int], ...] = ()  # (which one or 0, weekday)
    bymonth: tuple[int, ...] = ()
    bymonthday: tuple[int, ...] = ()
    byyearday: tuple[int, ...] = ()
    byweekno: tuple[int, ...] = ()
    byhour: tuple[int, ...] = ()
    byminute: tuple[int, ...] = ()
    bysecond: tuple[int, ...] = ()
    bysetpos: tuple[int, ...] = ()

    @property
    def plain(self) -> bool:
        """Only a frequency, perhaps with weekdays: the number of times before a date is simple arithmetic."""
        return not (self.bymonth or self.bymonthday or self.byyearday or self.byweekno or self.byhour
                    or self.byminute or self.bysecond or self.bysetpos)  # fmt: skip


def parse(text: str) -> Rule:
    """The rule, or BadRule when any part of it is not understood: a rule half read gives wrong days."""
    parts: dict[str, str] = {}
    for item in text.strip().strip(";").split(";"):
        key, eq, value = item.partition("=")
        if not eq:
            raise BadRule(item)
        parts[key.strip().upper()] = value.strip().upper()
    freq = parts.pop("FREQ", "")
    if freq not in _FREQ:
        raise BadRule(freq)
    r = Rule(freq)
    try:
        for key, value in parts.items():
            if not value:
                continue  # "BYDAY=;": says nothing
            if key == "INTERVAL":
                r.interval = int(value)
            elif key == "COUNT":
                r.count = int(value)
            elif key == "UNTIL":
                r.until = value
            elif key == "WKST":
                r.wkst = DAYS[value]
            elif key == "BYDAY":
                found = [_BYDAY.match(v.strip()) for v in value.split(",") if v.strip()]
                if None in found:
                    raise BadRule(value)
                r.byday = tuple(sorted({(int(m[1] or 0), DAYS[m[2]]) for m in found if m}))
            elif key in _LIMITS:
                lo, hi = _LIMITS[key]
                numbers = tuple(sorted({int(v) for v in value.split(",") if v.strip()}))
                if any(not lo <= n <= hi or (n == 0 and lo != 0) for n in numbers):
                    raise BadRule(value)
                setattr(r, key.lower(), numbers)
            elif (key, value) in (("RSCALE", "GREGORIAN"), ("SKIP", "OMIT")):
                continue
            elif not key.startswith("X-"):
                raise BadRule(key)
    except (ValueError, KeyError) as e:
        raise BadRule(text) from e
    if r.interval < 1 or (r.count is not None and r.count < 1):
        raise BadRule(text)
    if max(1, len(r.byhour)) * max(1, len(r.byminute)) * max(1, len(r.bysecond)) > MOST_TIMES:
        raise BadRule("too many times")
    if r.freq in ("HOURLY", "MINUTELY") and (r.bysetpos or r.byweekno):
        raise BadRule(text)
    if r.freq in ("WEEKLY", "DAILY", "HOURLY", "MINUTELY") and r.byday:  # "the second Monday" says nothing here
        r.byday = tuple(sorted({(0, d) for _, d in r.byday}))
    return r


def _week_one(year: int, wkst: int) -> date:
    """The first day of week 1: the first week with four days in the year."""
    first = date(year, 1, 1)
    into = (first.weekday() - wkst) % 7
    return first - timedelta(days=into) if into <= 3 else first + timedelta(days=7 - into)


def _in_week(d: date, numbers: tuple[int, ...], wkst: int) -> bool:
    year = d.year
    if d >= _week_one(year + 1, wkst):
        year += 1
    elif d < _week_one(year, wkst):
        year -= 1
    one = _week_one(year, wkst)
    n = (d - one).days // 7 + 1
    weeks = (_week_one(year + 1, wkst) - one).days // 7
    return n in numbers or n - weeks - 1 in numbers


def _nth(d: date, n: int, in_year: bool) -> bool:
    if in_year:
        i, size = d.timetuple().tm_yday, 366 if calendar.isleap(d.year) else 365
    else:
        i, size = d.day, calendar.monthrange(d.year, d.month)[1]
    return (i - 1) // 7 + 1 == n if n > 0 else (size - i) // 7 + 1 == -n


class _Days:
    """The days of one rule, period by period (a period is one year, month, week or day)."""

    def __init__(self, r: Rule, start: datetime) -> None:
        self.r, self.start, self.first = r, start, start.date()
        self.months, self.monthdays, self.weekdays = r.bymonth, r.bymonthday, r.byday
        if r.freq == "WEEKLY":
            self.weekdays = r.byday or ((0, start.weekday()),)
        elif r.freq in ("YEARLY", "MONTHLY") and not (r.byyearday or r.bymonthday or r.byday):
            if r.byweekno:
                self.weekdays = ((0, start.weekday()),)
            else:
                self.monthdays = (start.day,)
                if r.freq == "YEARLY" and not r.bymonth:
                    self.months = (start.month,)
        self.week0 = self.first - timedelta(days=(start.weekday() - r.wkst) % 7)

    def fits(self, d: date) -> bool:
        r = self.r
        if self.months and d.month not in self.months:
            return False
        if r.byweekno and not _in_week(d, r.byweekno, r.wkst):
            return False
        if r.byyearday:
            i, size = d.timetuple().tm_yday, 366 if calendar.isleap(d.year) else 365
            if i not in r.byyearday and i - size - 1 not in r.byyearday:
                return False
        if self.monthdays and d.day not in self.monthdays:
            size = calendar.monthrange(d.year, d.month)[1]
            if d.day - size - 1 not in self.monthdays:
                return False
        if self.weekdays:
            in_year = r.freq == "YEARLY" and not r.bymonth
            return any(w == d.weekday() and (n == 0 or _nth(d, n, in_year)) for n, w in self.weekdays)
        return True

    def period(self, day: date) -> int:
        """The number of the last period starting on or before this day (0 is the one with the start)."""
        f = self.r.freq
        if f == "YEARLY":
            n = day.year - self.first.year
        elif f == "MONTHLY":
            n = (day.year - self.first.year) * 12 + day.month - self.first.month
        elif f == "WEEKLY":
            n = (day - self.week0).days // 7
        else:
            n = (day - self.first).days
        return max(0, n // self.r.interval)

    def _weekdays(self, month: date, size: int) -> list[int]:
        """The days of a month that are "every Friday" or "the second Tuesday"."""
        first, out = month.weekday(), set()
        for n, w in self.weekdays:
            all_ = range((w - first) % 7 + 1, size + 1, 7)
            if n == 0:
                out.update(all_)
            elif abs(n) <= len(all_):
                out.add(all_[n - 1 if n > 0 else n])
        return sorted(out)

    def of(self, k: int, work: Work) -> tuple[date, list[date]] | None:
        """The first day of period k and the days in it that fit; None when the calendar ends."""
        r = self.r
        f, n = r.freq, k * r.interval
        try:
            if f == "DAILY":
                d = self.first + timedelta(days=n)
                return d, [d] if self.fits(d) else []
            if f == "WEEKLY":
                a = self.week0 + timedelta(weeks=n)
                return a, [d for i in range(7) if self.fits(d := a + timedelta(days=i))]
            if f == "MONTHLY":
                m = self.first.month - 1 + n
                a = date(self.first.year + m // 12, m % 12 + 1, 1)
                months = [a]
            else:
                a = date(self.first.year + n, 1, 1)
                months = [date(a.year, m, 1) for m in (self.months or range(1, 13))]
        except (OverflowError, ValueError):
            return None
        if a.year >= 9999:
            return None
        out = []
        for m in months:
            size = calendar.monthrange(m.year, m.month)[1]
            if self.weekdays and not self.monthdays and not (r.freq == "YEARLY" and not r.bymonth):
                days = self._weekdays(m, size)
            elif self.monthdays:
                days = sorted({x for n in self.monthdays if 1 <= (x := n if n > 0 else size + 1 + n) <= size})
            else:
                days = range(1, size + 1)
            work.spend(len(days))
            out += [d for x in days if self.fits(d := m.replace(day=x))]
        return a, out


def expand(r: Rule, start: datetime, lo: datetime, hi: datetime, until: datetime | None, work: Work) -> list[datetime]:
    """The times from lo to hi (both included), in order. The start itself always counts as the first one."""
    if until is not None and until < start:
        return []  # as other calendars do: a series that ends before it starts has nothing in it
    last = min(hi, until) if until is not None else hi
    if r.freq in ("HOURLY", "MINUTELY"):
        return _short_steps(r, start, lo, last, work)
    days = _Days(r, start)
    seconds = [min(s, 59) for s in r.bysecond] or [start.second]
    times = [(h, m, s) for h in (r.byhour or (start.hour,)) for m in (r.byminute or (start.minute,)) for s in seconds]
    out = [start] if lo <= start <= last else []
    done, k = 1, 0  # done: how many times there have been
    if lo > start:
        if r.count is None:
            k = days.period(lo.date())
        elif r.plain and r.freq in ("DAILY", "WEEKLY") and (r.freq == "WEEKLY" or not r.byday):
            k = days.period(lo.date())
            if k and r.freq == "DAILY":
                done = k
            elif k:
                week = {(w - r.wkst) % 7 for _, w in days.weekdays}
                mine = (start.weekday() - r.wkst) % 7
                done = sum(w > mine for w in week) + 1 + (k - 1) * len(week)
    while r.count is None or done < r.count:
        work.spend()
        got = days.of(k, work)
        if got is None or got[0] > last.date():
            break
        k += 1
        work.spend(len(got[1]) * len(times))
        found = [datetime(d.year, d.month, d.day, *t) for d in got[1] for t in times]
        if r.bysetpos:
            size = len(found)
            found = [found[i] for i in sorted({n - 1 if n > 0 else size + n for n in r.bysetpos}) if 0 <= i < size]
        for t in found:
            if t <= start:
                continue
            if t > last or (r.count is not None and done >= r.count):
                return out
            done += 1
            if t >= lo:
                out.append(t)
    return out


def _short_steps(r: Rule, start: datetime, lo: datetime, last: datetime, work: Work) -> list[datetime]:
    step = timedelta(hours=r.interval) if r.freq == "HOURLY" else timedelta(minutes=r.interval)
    days = _Days(r, start)
    out = [start] if lo <= start <= last else []
    done, k = 1, 0
    if r.count is None and lo > start:
        k = max(0, (lo - start) // step - 1)
    hourly = r.freq == "HOURLY"
    seconds = [min(s, 59) for s in r.bysecond] or [start.second]
    while r.count is None or done < r.count:
        work.spend()
        t0 = start + k * step
        if t0.replace(minute=0, second=0) > last:
            break
        k += 1
        if (r.byhour and t0.hour not in r.byhour) or not days.fits(t0.date()):
            continue
        if not hourly and r.byminute and t0.minute not in r.byminute:
            continue
        minutes = (r.byminute or (start.minute,)) if hourly else (t0.minute,)
        work.spend(len(minutes) * len(seconds))
        for m in minutes:
            for s in seconds:
                t = t0.replace(minute=m, second=s)
                if t <= start or t > last or (r.count is not None and done >= r.count):
                    continue
                done += 1
                if t >= lo:
                    out.append(t)
    return out
