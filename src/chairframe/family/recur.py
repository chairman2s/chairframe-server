"""Repeating events and time zones (docs/family.md). No I/O here.

A rule is daily or coarser, so everything is reckoned in dates; the time of day is put on afterwards, as the wall clock
in the event's zone shows it. A window is reached by arithmetic, not by walking there from the first date.

As in Google's and Apple's calendars, the first date always counts, also when the rule itself would leave it out.

parse(rrule)                                            check a rule; raises BadRule
occurs_on(series, date), dates(series, first, last)     the pattern, without single-date changes
end_before(rrule, start, date, tz), rest_from(...)      the two halves of "this and all later dates"
moved(rrule, start, old, new)                           the series after one of its dates was moved to another day
rezoned(own, old, new)                                  the hours of a date on the clocks of another zone
same_clocks(zone, zone, year)                           two names of one zone, or two zones with the same rules
moments(start, end, tz, second)                         when it really begins and ends; twice(at, tz)
Expanded(fields, overrides, zone).window(a, b)          what a page shows; .near(day): the next one, else the last

`series` is a model.Series or a mapping with the same names.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import cached_property, lru_cache
from typing import Any
from zoneinfo import ZoneInfo

FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(2200, 12, 31)  # of what we reckon with
DAY = timedelta(days=1)
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_BYDAY = re.compile(r"^([+-]?[0-9]{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
_UNTIL = re.compile(r"^([0-9]{8})(?:T([0-9]{6})(Z?))?$")
_ZONE = re.compile(r"^[A-Za-z][A-Za-z0-9_+/-]{0,63}$")
_FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")


class BadRule(ValueError):
    """Not a rule we can follow; the text says why."""


# ---- zones ----


@lru_cache(512)
def zone(name: str) -> ZoneInfo:
    """Raises ValueError when there is no such zone."""
    if not isinstance(name, str) or not _ZONE.match(name):
        raise ValueError("no such time zone")
    try:
        return ZoneInfo(name)
    except Exception:  # not found, a folder, not a zone file
        raise ValueError(f"no such time zone: {name}") from None


@lru_cache(1024)
def same_clocks(a: str, b: str, year: int) -> bool:
    """Whether two zones show the same time, from the year before this one on: the same one under two names, or two
    that go by the same rules by now. Its noons tell: clocks change at night."""
    if a == b:
        return True
    try:
        one, other = zone(a), zone(b)
    except ValueError:
        return False
    first = datetime(min(max(year - 1, FIRST_DAY.year), LAST_DAY.year - 12), 1, 1, 12)
    days = (first + n * DAY for n in range(12 * 366))
    return all(d.replace(tzinfo=one).utcoffset() == d.replace(tzinfo=other).utcoffset() for d in days)


def _jump(at: datetime, tz: str) -> timedelta:
    """How far the clocks go forward over this time of day; negative: they go back, and it comes twice."""
    there = at.replace(tzinfo=zone(tz))
    return (there.replace(fold=1).utcoffset() or timedelta()) - (there.replace(fold=0).utcoffset() or timedelta())


def twice(at: str, tz: str) -> bool:
    return len(at) > 10 and bool(tz) and _jump(datetime.fromisoformat(at), tz) < timedelta()


def moments(start: datetime, end: datetime, tz: str, second: Collection[str] = ()) -> tuple[datetime, datetime]:
    """When an event with these times on the wall clock of `tz` begins and ends, in UTC; the end is never the earlier
    (docs/family.md, The nights the clocks change).

    A time that comes twice is the first of the two, unless `second` names it ("start", "end"), or the end would
    otherwise be before the start. A start that is skipped is later by what is skipped, and the end with it; else only
    an end that is skipped."""
    length = max(end - start, timedelta())
    if (jump := _jump(start, tz)) > timedelta():
        start, end = start + jump, end + jump
    a = _utc(start, tz, "start" in second and jump < timedelta())
    again = _jump(end, tz) < timedelta()
    b = _utc(end, tz, "end" in second and again)
    if b < a and again:
        b = _utc(end, tz, True)
    return a, b if b >= a else a + length


def ends_first(start: str, end: str, tz: str, second: Collection[str] = ()) -> bool:
    """Whether this end is before that start, and not only on the clocks, in the night they go back. Of one kind."""
    if len(start) != len(end) or end >= start:
        return len(start) == len(end) == 10 and end == start
    return len(end) == 10 or not ("end" in second or twice(end, tz))


def _utc(at: datetime, tz: str, second: bool = False) -> datetime:
    return at.replace(tzinfo=zone(tz), fold=int(second)).astimezone(UTC)


def second(start: str, end: str, tz: str, said: Collection[str] = ()) -> list[str]:
    """What an event's `second` is to be: of those `said` the ones that do come twice, and the end when it has to."""
    if len(start) == 10 or not tz:
        return []
    out = [name for name, at in (("start", start), ("end", end)) if name in said and twice(at, tz)]
    if twice(end, tz):
        a, b = datetime.fromisoformat(start), datetime.fromisoformat(end)
        begins = _utc(a, tz, "start" in out)
        if begins > _utc(b, tz, True):
            return [name for name in out if name != "end"]
        if "end" not in out and _utc(b, tz) < begins:
            out.append("end")
    return out


def before_a_jump(start: str, end: str, tz: str) -> str:
    """How an end is written that is to be at that very time, when its start is in the hour that the clocks skip and
    both are moved on by it (`moments`)."""
    if min(len(start), len(end)) <= 10 or not tz or (by := _jump(datetime.fromisoformat(start), tz)) <= timedelta():
        return end
    return show(datetime.fromisoformat(end) - by, False)


def rezoned(own: Mapping[str, Any], old: str, new: str) -> dict[str, Any]:
    """What a date has of its own, its `start`, `end` and `second` on the clocks of the zone `old`, on those of `new`:
    the same moments. The only place where hours go from one zone to another, as they do when a series gets another one.
    In a series of whole days they are on the clocks of the home, and whoever calls says so; a whole day stays a day."""
    if not old or not new or old == new or not any(len(own.get(k) or "") > 10 for k in ("start", "end")):
        return dict(own)
    out, second = {k: v for k, v in own.items() if k != "second"}, []
    for k in ("start", "end"):
        if len(text := own.get(k) or "") > 10:
            at = datetime.fromisoformat(text)
            again = k in (own.get("second") or ()) and _jump(at, old) < timedelta()
            there = _utc(at, old, again).astimezone(zone(new))
            out[k] = show(there.replace(tzinfo=None, fold=0), False)
            second += [k] if there.fold else []
    return out | ({"second": second} if second else {})


def show(dt: datetime, all_day: bool) -> str:
    return dt.date().isoformat() if all_day else dt.isoformat(timespec="minutes")


# ---- rules ----


@dataclass(frozen=True, slots=True)
class Parts:
    """A rule as it is written."""

    freq: str
    interval: int = 1
    count: int | None = None
    until: str = ""
    byday: tuple[tuple[int, int], ...] = ()  # (which one, 0: every; weekday)
    bymonthday: tuple[int, ...] = ()
    byyearday: tuple[int, ...] = ()
    bymonth: tuple[int, ...] = ()
    bysetpos: tuple[int, ...] = ()
    wkst: int = 0


@lru_cache(4096)
def parse(rrule: str) -> Parts:
    if len(rrule) > 500:
        raise BadRule("rrule: too long")
    got: dict[str, str] = {}
    for part in rrule.strip().strip(";").upper().split(";"):
        name, eq, value = part.partition("=")
        if not eq or not value or name in got:
            raise BadRule(f"rrule: cannot read {part[:40]!r}")
        got[name] = value
    freq = got.pop("FREQ", "")
    if freq in ("HOURLY", "MINUTELY", "SECONDLY"):
        raise BadRule("rrule: more than once a day is not supported")
    if freq not in _FREQS:
        raise BadRule("rrule: FREQ is missing or unknown")

    def numbers(name: str, high: int, negative: bool = True) -> tuple[int, ...]:
        out = set()
        for v in got.pop(name).split(",") if name in got else ():
            if not re.fullmatch(r"[+-]?[0-9]{1,5}", v) or not 1 <= abs(int(v)) <= high or (int(v) < 0 and not negative):
                raise BadRule(f"rrule: {name} cannot be {v[:20]}")
            out.add(int(v))
        return tuple(sorted(out))

    def one(name: str, high: int) -> int | None:
        found = numbers(name, high, negative=False)
        if len(found) > 1:
            raise BadRule(f"rrule: {name} takes one number")
        return found[0] if found else None

    for name in ("BYHOUR", "BYMINUTE", "BYSECOND"):  # a single one says what the start says already
        if "," in got.pop(name, ""):
            raise BadRule("rrule: more than once a day is not supported")
    byday = set()
    for v in got.pop("BYDAY").split(",") if "BYDAY" in got else ():
        m = _BYDAY.match(v)
        if not m or (m[1] and not 1 <= abs(int(m[1])) <= 53):
            raise BadRule(f"rrule: BYDAY cannot be {v[:20]}")
        if m[1] and freq in ("DAILY", "WEEKLY"):
            raise BadRule("rrule: a numbered weekday needs MONTHLY or YEARLY")
        byday.add((int(m[1] or 0), WEEKDAYS.index(m[2])))
    until = got.pop("UNTIL", "")
    if until:
        _until(until)
    wkst = got.pop("WKST", "MO")
    if wkst not in WEEKDAYS:
        raise BadRule("rrule: WKST is not a weekday")
    parts = Parts(
        freq,
        interval=one("INTERVAL", 9999) or 1,
        count=one("COUNT", 99999),
        until=until,
        byday=tuple(sorted(byday)),
        bymonthday=numbers("BYMONTHDAY", 31),
        byyearday=numbers("BYYEARDAY", 366),
        bymonth=numbers("BYMONTH", 12, negative=False),
        bysetpos=numbers("BYSETPOS", 366),
        wkst=WEEKDAYS.index(wkst),
    )
    if parts.byyearday and freq != "YEARLY":
        raise BadRule("rrule: BYYEARDAY needs YEARLY")
    if got:
        raise BadRule(f"rrule: {next(iter(got))[:20]} is not supported")
    return parts


def _until(text: str) -> tuple[date, time | None, bool]:
    m = _UNTIL.match(text)
    try:
        if not m:
            raise ValueError
        day = datetime.strptime(m[1], "%Y%m%d").date()
        return day, datetime.strptime(m[2], "%H%M%S").time() if m[2] else None, bool(m[3])
    except ValueError:
        raise BadRule("rrule: UNTIL is not a date") from None


class Rule:
    """The dates of a rule from its first date on."""

    def __init__(self, parts: Parts, start: date, at: time | None = None, tz: str = "") -> None:
        self.p, self.start = parts, start
        self._week = start - timedelta(days=(start.weekday() - parts.wkst) % 7)
        self._month = start.year * 12 + start.month - 1
        self.until = LAST_DAY
        if parts.until:
            day, clock, utc = _until(parts.until)
            if clock is not None and at is not None and FIRST_DAY < day < LAST_DAY:
                end = datetime.combine(day, clock)
                if utc and tz:
                    end = end.replace(tzinfo=UTC).astimezone(zone(tz)).replace(tzinfo=None)
                day = end.date() if at <= end.time() else end.date() - DAY
            self.until = max(FIRST_DAY, min(day, LAST_DAY))

    @cached_property
    def last(self) -> date:
        """No date comes after this one (but the first date is always there)."""
        p, end = self.p, self.until
        if p.count is None:
            return end
        if p.freq == "DAILY" and not (p.byday or p.bymonthday or p.bymonth or p.bysetpos):
            days = (p.count - 1) * p.interval
            return min(end, self.start + timedelta(days=days)) if days < (LAST_DAY - self.start).days else end
        if p.count == 1:
            return min(end, self.start)
        seen, n = 1, 0
        while (first := self._begin(n)) is not None and first <= end:
            for d in self._period(n):
                if d > self.start:
                    seen += 1
                    if seen == p.count:
                        return min(end, d)
            n += 1
        return end

    def between(self, a: date, b: date) -> list[date]:
        """From a, before b."""
        a = max(a, self.start)
        if b <= a:
            return []
        hi = min(b - DAY, self.last)
        out = [self.start] if a == self.start else []
        n = self._index(a)
        while (first := self._begin(n)) is not None and first <= hi:
            out += [d for d in self._period(n) if a <= d <= hi and d != self.start]
            n += 1
        return out

    def next(self, day: date) -> date | None:
        """The first one on this day or later."""
        a, step = max(day, self.start), 32
        while a <= max(self.last, self.start):
            b = a + timedelta(days=min(step, (LAST_DAY - a).days + 1))
            if found := self.between(a, b):
                return found[0]
            a, step = b, step * 4
        return None

    def _index(self, d: date) -> int:
        """The period d is in, or the last before it."""
        match self.p.freq:
            case "DAILY":
                n = (d - self.start).days
            case "WEEKLY":
                n = (d - self._week).days // 7
            case "MONTHLY":
                n = d.year * 12 + d.month - 1 - self._month
            case _:
                n = d.year - self.start.year
        return n // self.p.interval

    def _begin(self, n: int) -> date | None:
        p = self.p
        n *= p.interval
        if p.freq in ("DAILY", "WEEKLY"):
            first, days = (self.start, n) if p.freq == "DAILY" else (self._week, n * 7)
            return first + timedelta(days=days) if days <= (LAST_DAY - first).days else None
        y, m = divmod(self._month + n, 12) if p.freq == "MONTHLY" else (self.start.year + n, 0)
        return date(y, m + 1, 1) if y <= LAST_DAY.year else None

    def _period(self, n: int) -> list[date]:
        p, first = self.p, self._begin(n)
        assert first is not None
        match p.freq:
            case "DAILY":
                out = [first] if self._fits(first) else []
            case "WEEKLY":
                days = {wd for _, wd in p.byday} or {self.start.weekday()}
                out = [first + timedelta(days=i) for i in range(7)]
                out = [d for d in out if d.weekday() in days and d <= LAST_DAY and self._fits(d)]
            case "MONTHLY":
                out = self.in_month(first.year, first.month) if not p.bymonth or first.month in p.bymonth else []
            case _:
                out = self.in_year(first.year)
        if p.bysetpos and out:
            size = len(out)
            at = {i - 1 if i > 0 else size + i for i in p.bysetpos}
            out = [d for i, d in enumerate(out) if i in at]
        return out

    def _fits(self, d: date) -> bool:
        p = self.p
        return (
            (not p.bymonth or d.month in p.bymonth)
            and (not p.bymonthday or _counted(d.day, monthrange(d.year, d.month)[1], p.bymonthday))
            and (not p.byday or any(wd == d.weekday() for _, wd in p.byday))
        )

    def in_month(self, y: int, m: int) -> list[date]:
        p, size = self.p, monthrange(y, m)[1]
        if not p.byday and not p.bymonthday:
            return [date(y, m, self.start.day)] if self.start.day <= size else []
        days = set(range(1, size + 1))
        if p.bymonthday:
            days &= {n if n > 0 else size + 1 + n for n in p.bymonthday}
        if p.byday:
            days &= {i + 1 for i in _weekdays(date(y, m, 1).weekday(), size, p.byday)}
        return [date(y, m, d) for d in sorted(days)]

    def in_year(self, y: int) -> list[date]:
        p, first, size = self.p, date(y, 1, 1), 365 + (monthrange(y, 2)[1] == 29)
        if p.byyearday:
            days = sorted({n if n > 0 else size + 1 + n for n in p.byyearday})
            return [d for n in days if 1 <= n <= size and self._fits(d := first + timedelta(days=n - 1))]
        if p.bymonth or (p.bymonthday and not p.byday):
            if not p.byday and not p.bymonthday:
                return [date(y, m, self.start.day) for m in p.bymonth if self.start.day <= monthrange(y, m)[1]]
            return [d for m in p.bymonth or range(1, 13) for d in self.in_month(y, m)]
        if p.byday:  # numbered within the year
            every = [first + timedelta(days=i) for i in sorted(_weekdays(first.weekday(), size, p.byday))]
            return [d for d in every if self._fits(d)]
        if self.start.day > monthrange(y, self.start.month)[1]:
            return []
        return [date(y, self.start.month, self.start.day)]


def _counted(n: int, size: int, allowed: tuple[int, ...]) -> bool:
    return n in allowed or n - size - 1 in allowed


def _weekdays(first: int, size: int, byday: tuple[tuple[int, int], ...]) -> set[int]:
    """Offsets of these weekdays in a month or year of `size` days that begins on weekday `first`."""
    out: set[int] = set()
    for n, wd in byday:
        every = range((wd - first) % 7, size, 7)
        if n == 0:
            out.update(every)
        elif abs(n) <= len(every):
            out.add(every[n - 1 if n > 0 else n])
    return out


# ---- a series ----


def _of(series: Any, name: str) -> Any:
    return series.get(name) if isinstance(series, Mapping) else getattr(series, name)


@lru_cache(8192)
def rule(rrule: str, start: str, tz: str) -> Rule:
    at = None if len(start) == 10 else time.fromisoformat(start[11:])
    return Rule(parse(rrule), date.fromisoformat(start[:10]), at, tz)


def rule_of(series: Any) -> Rule | None:
    rrule = _of(series, "rrule")
    return rule(rrule, _of(series, "start"), _of(series, "tz") or "") if rrule else None


def occurs_on(series: Any, day: date | str) -> bool:
    """Whether the pattern has this date (in the event's own zone)."""
    day = _day(day)
    r = rule_of(series)
    if r is None:
        return day == _day(_of(series, "start")[:10])
    return day == r.start or (FIRST_DAY < day < LAST_DAY and r.between(day, day + DAY) == [day])


def dates(series: Any, first: date, last: date) -> list[date]:
    """The pattern's dates from `first`, before `last`."""
    if r := rule_of(series):
        return r.between(first, last)
    day = _day(_of(series, "start")[:10])
    return [day] if first <= day < last else []


def _day(day: date | str) -> date:
    return date.fromisoformat(day) if isinstance(day, str) else day


def written(rrule: str, **new: str | None) -> str:
    """The rule with these parts put in, or (None) taken out; the rest as it was written."""
    out, new = [], dict(new)
    for part in rrule.strip().strip(";").split(";"):
        name = part.partition("=")[0].upper()
        if name not in new:
            out.append(part)
        elif (value := new.pop(name)) is not None:
            out.append(f"{name}={value}")
    return ";".join(out + [f"{k}={v}" for k, v in new.items() if v is not None])


def pattern(rrule: str) -> str:
    """The rule without its end."""
    return written(rrule, UNTIL=None, COUNT=None)


def until(day: date, timed: bool, tz: str = "") -> str:
    """UNTIL for a series whose last possible date is this one. RFC 5545 wants UTC for an event with a zone; it is the
    end of the day there, so that it holds when the time of day changes."""
    if not timed:
        return day.strftime("%Y%m%d")
    end = datetime.combine(day, time(23, 59, 59))
    if not tz:
        return end.strftime("%Y%m%dT%H%M%S")
    return end.replace(tzinfo=zone(tz)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def end_before(rrule: str, start: str, day: date | str, tz: str = "") -> str:
    """The rule, ending before this date."""
    last = min(_day(day) - DAY, rule(rrule, start, tz).until)
    return written(rrule, COUNT=None, UNTIL=until(last, len(start) > 10, tz))


def rest_from(rrule: str, start: str, day: date | str, tz: str = "") -> str:
    """The rule for a series that goes on from this date: a COUNT is what is left of it."""
    count = parse(rrule).count
    if count is None:
        return rrule
    r = rule(rrule, start, tz)
    return written(rrule, COUNT=str(max(1, count - len(r.between(r.start, _day(day))))))


def refit(rrule: str, old_start: str, old_tz: str, start: str, tz: str, days: int = 0) -> str:
    """UNTIL for the new time of day, zone or kind (all day or not), `days` later. Also puts one that came in another
    form than RFC 5545 asks for in the right one."""
    p = parse(rrule)
    if not p.until:
        return rrule
    _, clock, utc = _until(p.until)
    timed = len(start) > 10
    right = (clock is not None) == timed and (not timed or utc == bool(tz))
    if right and not days and (not timed or (old_start[10:], old_tz) == (start[10:], tz)):
        return rrule
    last = rule(rrule, old_start, old_tz).until
    last = min(LAST_DAY, max(FIRST_DAY, last) + timedelta(days=days))
    return written(rrule, UNTIL=until(last, timed, tz))


def for_people(rrule: str, start: str, tz: str) -> str:
    """The rule as the pages get it: UNTIL is the last date on the wall clock, not in UTC."""
    if not rrule or not parse(rrule).until:
        return rrule
    return written(rrule, UNTIL=until(rule(rrule, start, tz).until, len(start) > 10))


@dataclass(slots=True)
class Move:
    rrule: str  # UNTIL and COUNT are as they were: see ended
    start: date  # the new first date
    where: Callable[[date], date | None]  # the new date for one of the pattern's; None: it has none any more
    days: int = 0  # how far the days went
    # By month or year: the last day of the month or year in which it is to end, for its last date before. None: each
    # date has one in its place
    stop: Callable[[date], date] | None = None


def ended(rrule: str, start: str, tz: str, move: Move) -> tuple[str, int]:
    """The rule of a series that was moved, and how many days its UNTIL goes along. It ends in the month that it ended
    in, or as many months later as it was moved: "the 31st, ten times" that becomes "the 30th" has more dates until
    then. UNTIL goes as far as the days, unless a date would be gained or lost by that."""
    was, p = rule(rrule, start, tz), parse(rrule)
    if not move.stop or not (p.count or p.until) or was.last >= LAST_DAY:
        return move.rrule, move.days
    stop = move.stop((was.between(was.start, was.last + DAY) or [was.start])[-1])
    new = Rule(parse(pattern(move.rrule)), move.start)
    dates = new.between(move.start, stop + DAY) or [move.start]
    if p.count:
        return written(move.rrule, COUNT=str(len(dates))), 0
    last, after = was.until + timedelta(days=move.days), new.next(stop + DAY)
    if last < dates[-1] or (after and last >= after):
        last = dates[-1]
    return move.rrule, (last - was.until).days


def fits(rrule: str, day: date) -> bool:
    """Whether the rule's own days include this one, were it the first date."""
    r = Rule(parse(pattern(rrule)), day)
    return day in r._period(0)


def _or_the_last(p: Parts) -> int:
    """The day of the month of "the 30th, or the last day of a shorter month" (28, 29 and 30, the last of them). 0: the
    rule is another."""
    days, most = sorted(p.bymonthday), max(p.bymonthday, default=0)
    return most if p.bysetpos == (-1,) and not p.byday and most > 28 and days == [*range(28, most + 1)] else 0


def moved(rrule: str, start: date, old: date, new: date) -> Move | None:
    """The series after its date `old` was moved to `new`: "every Tuesday" becomes "every Wednesday", "the 15th" "the
    17th", "the second Tuesday" "the third Monday", "the 30th or the last day" "the 31st or the last day". None: a rule
    that cannot go to another day ("the last weekday of the month"), or that does not have `old`."""
    p, n = parse(rrule), (new - old).days
    if not n:
        return Move(rrule, start, lambda d: d)
    if p.freq in ("DAILY", "WEEKLY"):
        if p.bymonthday or p.bysetpos:
            return None
        change: dict[str, str | None] = {}
        if p.byday:
            change["BYDAY"] = ",".join(WEEKDAYS[d] for d in sorted((wd + n) % 7 for _, wd in p.byday))
            if p.interval > 1 and p.freq == "WEEKLY":  # which week a day belongs to must not change
                change["WKST"] = WEEKDAYS[(p.wkst + n) % 7]
        return Move(written(rrule, **change), start + timedelta(days=n), lambda d: d + timedelta(days=n), n)

    or_last = _or_the_last(p)
    if (
        (p.bysetpos and not or_last)
        or p.byyearday
        or (p.byday and (p.bymonthday or len(p.byday) > 1 or not p.byday[0][0]))
    ):
        return None
    monthly, kept = p.freq == "MONTHLY", None
    change = {}
    if p.bymonth and new.month != old.month:
        if old.month not in p.bymonth:
            return None
        change["BYMONTH"] = ",".join(str(m) for m in sorted({*p.bymonth, new.month} - {old.month}))
    size, old_size = monthrange(new.year, new.month)[1], monthrange(old.year, old.month)[1]
    if or_last:
        if old.day != min(or_last, old_size):
            return None
        days = [*range(28, new.day + 1)] if new.day > 28 else [new.day]
        change |= {"BYMONTHDAY": ",".join(map(str, days)), "BYSETPOS": "-1" if new.day > 28 else None}
    elif p.bymonthday:
        if not _counted(old.day, old_size, p.bymonthday):
            return None
        same = old.day - old_size - 1 in p.bymonthday and new.day - size - 1 in p.bymonthday  # both the last day
        if not same:
            keep = set(p.bymonthday) - {old.day, old.day - old_size - 1}
            change["BYMONTHDAY"] = ",".join(str(d) for d in sorted({*keep, new.day}))
            # Which day is which: not by their order, for the one that moves may pass another, or come to the same
            kept = keep if monthly or p.bymonth else None
    elif p.byday:
        which = p.byday[0][0]
        if monthly or p.bymonth:
            nth, back = (new.day - 1) // 7 + 1, (new.day - size - 1) // 7
        else:
            yearday, year = new.timetuple().tm_yday, 365 + (monthrange(new.year, 2)[1] == 29)
            nth, back = (yearday - 1) // 7 + 1, (yearday - year - 1) // 7
        nth = back if (which < 0 and back == which) or nth in (5, 53) else nth
        change["BYDAY"] = f"{nth}{WEEKDAYS[new.weekday()]}"
    rrule = written(rrule, **change)
    before, after = Rule(p, start), Rule(parse(rrule), new)

    def period(r: Rule, at: int) -> list[date]:
        y, m = divmod(at, 12) if monthly else (at, 0)
        if y > LAST_DAY.year:
            return []
        out = r.in_month(y, m + 1) if monthly else r.in_year(y)
        return out[-1:] if r.p.bysetpos else out

    def number(d: date) -> int:
        return d.year * 12 + d.month - 1 if monthly else d.year

    def stop(last: date) -> date:
        y, m = divmod(number(last) + far, 12) if monthly else (last.year + far, 11)
        return date(y, m + 1, monthrange(y, m + 1)[1]) if y <= LAST_DAY.year else LAST_DAY

    far = number(new) - number(old)

    def where(d: date) -> date | None:
        there = period(before, number(d))
        if d not in there:  # the first date, which is none of the rule's: in the same month as before, as that counts
            last = stop(d)
            first = last.replace(day=1) if monthly else date(last.year, 1, 1)
            return min(max(d + timedelta(days=n), first), last)
        if kept is None:
            i, then = there.index(d), period(after, number(d) + far)
            return then[i] if i < len(then) else None
        left = monthrange(d.year, d.month)[1] + 1 - d.day  # days from the end of its month
        stays = d.day in kept or -left in kept
        month = new.month if d.month == old.month and not stays else d.month
        then = [x for x in period(after, number(d) + (0 if stays else far)) if monthly or x.month == month]
        if stays and d.day not in kept:
            return next((x for x in then if monthrange(x.year, x.month)[1] + 1 - x.day == left), None)
        return next((x for x in then if x.day == (d.day if stays else new.day)), None)

    # Of several days in its first month, the one that moves may have passed the first
    begins = [x for d in {start, *period(before, number(start))} if d >= start and (x := where(d))]
    first, at = min(begins, default=None), number(start) + far
    while first is None:  # the 31st in a month without one
        at += p.interval
        found = period(after, at)
        if at > number(LAST_DAY):
            return None
        first = found[0] if found else None
    return Move(rrule, first, where, n, stop)


# ---- what a page shows ----


@dataclass(slots=True)
class Occurrence:
    date: date | None  # in the pattern; None: the event does not repeat
    start: datetime  # in the household's zone; midnight for all day
    end: datetime  # after the start by the clock too: 02:30 to the second 02:00 is 02:30 to 03:00
    all_day: bool
    change: dict[str, Any] = field(default_factory=dict)  # the single-date change on it
    begins: datetime | None = None  # in UTC; None for all day
    minutes: int | None = None  # how long it is, when the times do not say that: the clocks change in between

    def overlaps(self, a: datetime, b: datetime) -> bool:
        return self.start < b and (self.end > a or (self.start == self.end and self.start >= a))


class Expanded:
    """One event with its single-date changes, made ready for windows. `overrides` is by pattern date."""

    __slots__ = ("_length", "_moved", "_one", "_rule", "_second", "_start", "_tz", "_zone", "all_day", "overrides")

    def __init__(self, fields: Mapping[str, Any], overrides: Mapping[str, dict[str, Any]], zone_name: str) -> None:
        self.all_day = bool(fields.get("all_day"))
        self._tz, self._zone = fields.get("tz") or zone_name, zone_name
        self._start = datetime.fromisoformat(fields["start"])
        self._length = datetime.fromisoformat(fields["end"]) - self._start
        self._rule = rule_of(fields)
        self._second = () if self._rule else fields.get("second") or ()  # a series has it on its single dates only
        self._one = self._occurrence(None, {}) if self._rule is None else None
        self.overrides: dict[date, dict[str, Any]] = {}
        self._moved: list[Occurrence] = []
        if self._rule is None:
            return
        for text, change in overrides.items():
            day = date.fromisoformat(text)
            self.overrides[day] = change
            if (change.get("start") or change.get("end")) and not change.get("cancelled") and occurs_on(fields, day):
                self._moved.append(self._occurrence(day, change))

    @property
    def once(self) -> Occurrence:
        """The event itself, when it does not repeat."""
        assert self._one is not None
        return self._one

    def window(self, a: datetime, b: datetime) -> list[Occurrence]:
        """Overlapping from a, before b, both midnights in the household's zone."""
        if self._one is not None:
            return [self._one] if self._one.overlaps(a, b) else []
        assert self._rule is not None
        # Two days wider: zones are up to a day apart, and the clocks change.
        lo, hi = a.date() - self._length - 2 * DAY, b.date() + 2 * DAY
        out = [occ for occ in self._moved if occ.overlaps(a, b)]
        for day in self._rule.between(lo, hi):
            change = self.overrides.get(day) or {}
            if not (change.get("cancelled") or change.get("start") or change.get("end")):
                occ = self._occurrence(day, change)
                if occ.overlaps(a, b):
                    out.append(occ)
        return out

    def on(self, day: date) -> Occurrence | None:
        """The occurrence the pattern has on this date, moved or not; None: none, or it was taken away."""
        change = self.overrides.get(day) or {}
        if self._rule is None or change.get("cancelled") or self._rule.between(day, day + DAY) != [day]:
            return None
        return self._occurrence(day, change)

    def near(self, day: date, wanted: Callable[[Occurrence], bool] = lambda occ: True) -> Occurrence | None:
        """The next occurrence that begins on this day or later; when there is none, the last one before."""
        if self._one is not None:
            return self._one if wanted(self._one) else None
        assert self._rule is not None
        starts = [occ.start.date() for occ in self._moved]
        first = max(FIRST_DAY, min([self._rule.start, *starts]) - 2 * DAY)
        end = min(LAST_DAY, max([self._rule.last, self._rule.start, *starts]) + 2 * DAY)

        def between(a: date, b: date) -> list[Occurrence]:
            found = self.window(datetime.combine(a, time()), datetime.combine(b, time()))
            return [occ for occ in found if a <= occ.start.date() < b and wanted(occ)]

        a, step = max(day, first), 35
        while a < end:
            b = min(end, a + timedelta(days=step))
            if found := between(a, b):
                return min(found, key=lambda occ: occ.start)
            a, step = b, step * 4
        b, step = min(day, end), 35
        while b > first:
            a = max(first, b - timedelta(days=step))
            if found := between(a, b):
                return max(found, key=lambda occ: occ.start)
            b, step = a, step * 4
        return None

    def _occurrence(self, day: date | None, change: dict[str, Any]) -> Occurrence:
        start = self._start if day is None else datetime.combine(day, self._start.time())
        end, all_day, second = start + self._length, self.all_day, self._second
        new_start, new_end = change.get("start"), change.get("end")
        if new_start or new_end or change.get("all_day") is not None:
            all_day = change.get("all_day")
            if all_day is None:
                all_day = len(new_start) == 10 if new_start else self.all_day
            length = self._length if all_day == self.all_day else (DAY if all_day else timedelta(hours=1))
            start = datetime.fromisoformat(new_start) if new_start else start
            end = datetime.fromisoformat(new_end) if new_end else start + length
            if all_day:
                start, end = datetime.combine(start, time()), datetime.combine(end, time())
                end = max(end, start + DAY)
            else:
                second = change.get("second") or ()
                if end < start and not ("end" in second or _jump(end, self._tz) < timedelta()):
                    end = start + length
        if all_day:
            return Occurrence(day, start, end, True, change)
        a, b = moments(start, end, self._tz, second)
        home = zone(self._zone)
        start = a.astimezone(home).replace(tzinfo=None, fold=0)
        end = b.astimezone(home).replace(tzinfo=None, fold=0)
        if end < start:
            end = start + (b - a)
        minutes = None if end - start == b - a else (b - a) // timedelta(minutes=1)
        return Occurrence(day, start, end, False, change, a, minutes)
