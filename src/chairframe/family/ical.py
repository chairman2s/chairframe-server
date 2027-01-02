"""iCalendar (RFC 5545): one calendar resource ↔ one Series, and back into the same text with everything we do not
understand left as it was. No I/O here."""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

from . import recur
from . import series as forms
from .model import Series
from .winzones import TO_IANA, TO_WINDOWS

PRODID = "-//ChairFrame//Family calendar//EN"
ZONE = "X-CHAIRFRAME-TZ"  # the event's own zone, where we had to write its start in UTC
MARK = "X-CHAIRFRAME-MADE"  # which of our creates made the file
WROTE = "X-CHAIRFRAME-WROTE"  # which of our changes was the last, see caldav.py
OUR_UID = "@chairframe"  # ends the UID of every event we made: before it is the event's key
_MAX_TEXT = 20 * 1024 * 1024


class BadCalendar(ValueError):
    """Not iCalendar, or nothing in it is an event."""


# -- the text ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Prop:
    name: str
    value: str
    params: dict[str, str] = field(default_factory=dict)  # as written, with quotes and commas


@dataclass(slots=True)
class Component:
    name: str
    props: list[Prop] = field(default_factory=list)
    children: list[Component] = field(default_factory=list)

    def get(self, name: str) -> Prop | None:
        return next((p for p in self.props if p.name == name), None)

    def all(self, name: str) -> list[Prop]:
        return [p for p in self.props if p.name == name]

    def text(self, name: str) -> str:
        p = self.get(name)
        return unescape(p.value) if p else ""

    def drop(self, *names: str) -> None:
        self.props = [p for p in self.props if p.name not in names]

    def put(self, name: str, value: str, params: dict[str, str] | None = None) -> None:
        """In the place the property had, once."""
        new = Prop(name, value, params or {})
        for i, p in enumerate(self.props):
            if p.name == name:
                self.props = [*self.props[:i], new, *(q for q in self.props[i + 1 :] if q.name != name)]
                return
        self.props.append(new)

    def copy(self) -> Component:
        return Component(
            self.name, [Prop(p.name, p.value, dict(p.params)) for p in self.props], [c.copy() for c in self.children]
        )


_NAME = re.compile(r"[A-Za-z0-9-]+")
_PARAM = re.compile(r';([A-Za-z0-9-]+)=((?:"[^"]*"|[^";:,]*)(?:,(?:"[^"]*"|[^";:,]*))*)')


def unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value, flags=re.S)


def escape(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c >= " " or c in "\n\t")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _unquote(value: str) -> str:
    return value.replace('"', "")


def parse(text: str) -> Component:
    """The VCALENDAR, tolerant of what calendars really send: bare line ends, broken lines, missing ENDs."""
    if len(text) > _MAX_TEXT:
        raise BadCalendar("too large")
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff\n ")
    lines = re.sub(r"\n[ \t]", "", text).split("\n")
    root: Component | None = None
    stack: list[Component] = []
    for line in lines:
        m = _NAME.match(line)
        if not m:
            continue
        name, at, params = m[0].upper(), m.end(), {}
        while p := _PARAM.match(line, at):
            params[p[1].upper()] = p[2]
            at = p.end()
        if line[at : at + 1] != ":":
            colon = line.find(":", at)
            if colon < 0:
                continue
            at = colon
        value = line[at + 1 :]
        if name == "BEGIN":
            c = Component(value.strip().upper())
            if stack:
                stack[-1].children.append(c)
            elif root is None:
                root = c
            stack.append(c)
        elif name == "END":
            if any(c.name == value.strip().upper() for c in stack):
                while stack.pop().name != value.strip().upper():
                    pass
        elif stack:
            stack[-1].props.append(Prop(name, value, params))
    if root is None or root.name != "VCALENDAR":
        raise BadCalendar("not an iCalendar text")
    return root


def fold(line: str) -> str:
    """At most 75 octets a line, never inside a character."""
    if len(line) <= 75 and line.isascii():
        return line
    out, size = [], 0
    for ch in line:
        n = len(ch.encode("utf-8", "replace"))
        if size + n > 75:
            out.append("\r\n ")
            size = 1
        out.append(ch)
        size += n
    return "".join(out)


def serialise(c: Component) -> str:
    lines: list[str] = []

    def walk(c: Component) -> None:
        lines.append(f"BEGIN:{c.name}")
        for p in c.props:
            params = "".join(f";{k}={v}" for k, v in p.params.items())
            lines.append(fold(f"{p.name}{params}:{p.value}"))
        for child in c.children:
            walk(child)
        lines.append(f"END:{c.name}")

    walk(c)
    return "\r\n".join(lines) + "\r\n"


# -- time zones --------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _zones() -> dict[str, str]:
    names = {z.lower(): z for z in available_timezones() if not z.startswith(("posix/", "right/"))}
    names.update({w.lower(): z for w, z in TO_IANA.items()})
    names.update({z: "UTC" for z in ("z", "gmt", "etc/utc", "etc/gmt", "utc", "zulu", "etc/zulu", "etc/uct")})
    return names


def zone_name(tzid: str, home: str = "") -> str | None:
    """The IANA name for what a calendar calls a time zone: IANA, Windows, or IANA at the end of a path
    ("/freeassociation.sourceforge.net/Europe/Oslo"). None: not known by its name. A Windows name stands for many
    zones; it is `home` when that is one of them."""
    tzid = _unquote(tzid).strip()
    zones = _zones()
    if z := zones.get(tzid.lower()):
        windows = TO_WINDOWS.get(home, "")
        return home if windows and windows.lower() == tzid.lower() and z != "UTC" else z
    parts = [p for p in tzid.split("/") if p]
    for n in (3, 2, 1):
        if len(parts) > n - 1 and (z := zones.get("/".join(parts[-n:]).lower())) and (n > 1 or len(parts) == 1):
            return z
    return None


def _offset(text: str) -> timedelta:
    m = re.fullmatch(r"([+-])(\d{2})(\d{2})(\d{2})?", text.strip())
    if not m:
        return timedelta(0)
    d = timedelta(hours=int(m[2]), minutes=int(m[3]), seconds=int(m[4] or 0))
    return -d if m[1] == "-" else d


def _zone_like(tz: Component, prefer: str) -> str | None:
    """A zone with the offsets of a VTIMEZONE nobody knows the name of: the household's own if it fits, else the
    first of a few usual ones, else any."""
    offsets = {}
    for c in tz.children:
        if (p := c.get("TZOFFSETTO")) and c.name in ("STANDARD", "DAYLIGHT"):
            offsets[c.name] = _offset(p.value)
    if not offsets:
        return None
    std = offsets.get("STANDARD", offsets.get("DAYLIGHT"))
    dst = offsets.get("DAYLIGHT", std)
    north = True
    for c in tz.children:
        if c.name == "DAYLIGHT" and (r := c.get("RRULE")) and (m := re.search(r"BYMONTH=(\d+)", r.value.upper())):
            north = int(m[1]) <= 6
    year = datetime.now(UTC).year
    want = (std, dst) if north else (dst, std)
    usual = ("Europe/Berlin", "Europe/London", "Europe/Helsinki", "America/New_York", "America/Chicago")
    for name in (prefer, *usual, *sorted(set(TO_IANA.values()))):
        try:
            z = ZoneInfo(name)
        except Exception:
            continue
        if (datetime(year, 1, 15, 12, tzinfo=z).utcoffset(), datetime(year, 7, 15, 12, tzinfo=z).utcoffset()) == want:
            return name
    return None


def _changes(tz: str, year: int) -> list[tuple[datetime, timedelta, timedelta, str]]:
    """(local time before the change, offset before, offset after, name after) for each change in a year."""
    z = ZoneInfo(tz)
    out = []
    t, end = datetime(year, 1, 1, tzinfo=UTC), datetime(year + 1, 1, 1, tzinfo=UTC)
    while t < end:
        u = min(t + timedelta(days=7), end)
        if t.astimezone(z).utcoffset() != u.astimezone(z).utcoffset():
            lo, hi = t, u
            while hi - lo > timedelta(minutes=1):
                mid = lo + timedelta(minutes=int((hi - lo).total_seconds() // 120))
                if mid.astimezone(z).utcoffset() == t.astimezone(z).utcoffset():
                    lo = mid
                else:
                    hi = mid
            before, after = lo.astimezone(z).utcoffset(), hi.astimezone(z).utcoffset()
            assert before is not None and after is not None
            out.append(((hi + before).replace(tzinfo=None), before, after, hi.astimezone(z).tzname() or ""))
        t = u
    return out


def _off(d: timedelta) -> str:
    s = int(d.total_seconds())
    sign, s = ("-", -s) if s < 0 else ("+", s)
    return f"{sign}{s // 3600:02}{s % 3600 // 60:02}" + (f"{s % 60:02}" if s % 60 else "")


_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


@lru_cache(maxsize=256)
def _vtimezone_text(tz: str, year: int) -> str:
    c = Component("VTIMEZONE", [Prop("TZID", tz)])

    def observance(when: datetime, before: timedelta, after: timedelta, name: str, rrule: str = "") -> None:
        o = Component("DAYLIGHT" if after > before else "STANDARD")
        o.put("DTSTART", when.strftime("%Y%m%dT%H%M%S"))
        o.put("TZOFFSETFROM", _off(before))
        o.put("TZOFFSETTO", _off(after))
        o.put("TZNAME", escape(name))
        if rrule:
            o.put("RRULE", rrule)
        c.children.append(o)

    years = [_changes(tz, y) for y in range(year, year + 12)]
    first = datetime(year, 1, 1, tzinfo=ZoneInfo(tz))
    off = first.utcoffset() or timedelta(0)
    if not any(years):
        observance(datetime(year, 1, 1), off, off, first.tzname() or "")
        return serialise(c)
    # The offset at the start of the year came from a change the year before
    if years[0]:
        observance(datetime(year, 1, 1), years[0][0][2], off, first.tzname() or "")
        c.children[-1].name = "DAYLIGHT" if first.dst() else "STANDARD"
    if all(len(y) == len(years[0]) for y in years):
        rules = []
        for i, (when, before, after, name) in enumerate(years[0]):
            same = [y[i] for y in years]
            nths = [(w.month, w.weekday(), w.time(), a) for w, _, a, _ in same]
            last = all((w + timedelta(days=7)).month != w.month for w, *_ in same)
            nth = {(w.day - 1) // 7 + 1 for w, *_ in same}
            if len(set(nths)) != 1 or not (last or len(nth) == 1):
                break
            n = -1 if last else nth.pop()
            rules.append(
                (when, before, after, name, f"FREQ=YEARLY;BYMONTH={when.month};BYDAY={n}{_DAYS[when.weekday()]}")
            )
        else:
            for r in rules:
                observance(*r)
            return serialise(c)
    for y in years:
        for when, before, after, name in y:
            observance(when, before, after, name)
    return serialise(c)


def vtimezone(tz: str, year: int) -> Component:
    """For events from that year on."""
    return parse(f"BEGIN:VCALENDAR\r\n{_vtimezone_text(tz, year)}END:VCALENDAR").children[0]


# -- a resource and its Series -----------------------------------------------------------------------------------------


@dataclass(slots=True)
class Resource:
    """What one calendar resource says. `series` is None when it holds no event (a task, a free/busy block)."""

    calendar: Component
    uid: str = ""
    updated: float = 0.0
    cancelled: bool = False  # by the organiser: the whole event
    series: Series | None = None
    mark: str = ""
    wrote: str = ""

    @property
    def key(self) -> str | None:
        return self.uid.removesuffix(OUR_UID) if self.uid.endswith(OUR_UID) else None


@dataclass(slots=True, frozen=True)
class _When:
    at: date | datetime  # local, without a zone; a date for all day
    tz: str

    @property
    def all_day(self) -> bool:
        return not isinstance(self.at, datetime)

    @property
    def second(self) -> bool:
        """Of a time that comes twice: a zone's own time is the first (RFC 5545, 3.3.5)."""
        return isinstance(self.at, datetime) and bool(self.at.fold)

    def there(self) -> _When:
        """A time the clocks skip has the offset from before (RFC 5545, 3.3.5): 02:30 is 03:30."""
        if self.all_day:
            return self
        return _When(_shift(_shift(self.at, self.tz, "UTC"), "UTC", self.tz), self.tz)

    def text(self) -> str:
        return self.at.strftime("%Y-%m-%dT%H:%M") if isinstance(self.at, datetime) else self.at.isoformat()

    def to(self, tz: str) -> _When:
        if self.tz == tz or not isinstance(self.at, datetime) or not tz:
            return self
        return _When(_shift(self.at, self.tz, tz), tz)


def _shift(at: datetime, tz: str, to: str) -> datetime:
    return at.replace(tzinfo=ZoneInfo(tz)).astimezone(ZoneInfo(to)).replace(tzinfo=None)


_VALUE = re.compile(r"(\d{4})-?(\d\d)-?(\d\d)(?:T(\d\d):?(\d\d):?(\d\d)?(Z)?)?$")


class _Reader:
    def __init__(self, calendar: Component, home: str) -> None:
        self.home = home
        self.zones: dict[str, str] = {}
        self.defined = {_unquote(c.text("TZID")): c for c in calendar.children if c.name == "VTIMEZONE"}

    def zone(self, tzid: str | None) -> str:
        if not tzid:
            return self.home
        tzid = _unquote(tzid)
        if tzid not in self.zones:
            z = zone_name(tzid, self.home)
            if z is None and (c := self.defined.get(tzid)):
                z = zone_name(c.text("X-LIC-LOCATION"), self.home) or _zone_like(c, self.home)
            self.zones[tzid] = z or self.home
        return self.zones[tzid]

    def when(self, value: str, params: dict[str, str]) -> _When | None:
        m = _VALUE.match(value.strip())
        if not m:
            return None
        try:
            if m[4] is None:
                return _When(date(int(m[1]), int(m[2]), int(m[3])), "")
            at = datetime(int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]))
        except ValueError:
            return None
        return _When(at, "UTC" if m[7] else self.zone(params.get("TZID")))

    def prop(self, c: Component, name: str) -> _When | None:
        p = c.get(name)
        return self.when(p.value, p.params) if p else None

    def dates(self, c: Component, name: str, tz: str) -> set[str]:
        out = set()
        for p in c.all(name):
            for v in p.value.split(","):
                if w := self.when(v, p.params):
                    out.add(w.to(tz).text()[:10])
        return out

    def span(self, c: Component, start: _When, once: bool = True) -> tuple[str, str, list[str]]:
        """Its start, its end and which of them are the second of a time that comes twice. A series keeps its time of
        day though the clocks skip it on the first date."""
        start = start.there() if once else start
        end = self.end(c, start, once)
        end = end.there() if once else end
        if start.all_day:  # some write the last day itself
            return start.text(), max(end.text(), (start.at + timedelta(days=1)).isoformat()), []
        second = [n for n, w in (("start", start), ("end", end)) if w.second]
        if end.text() < start.text() and not (end.second or recur.twice(end.text(), end.tz)):
            end = start
        return start.text(), end.text(), second

    def end(self, c: Component, start: _When, once: bool) -> _When:
        end = self.prop(c, "DTEND")
        if end is not None and end.all_day == start.all_day:
            end = end.to(start.tz)
        elif p := c.get("DURATION"):
            end = _after(start, p.value, once)
        else:
            end = None
        if end is None:
            end = _When(start.at + timedelta(days=1), "") if start.all_day else start
        return end


_DURATION = re.compile(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def _after(start: _When, duration: str, once: bool) -> _When | None:
    """`once`: the end of this very date. Of a series the time of day is wanted that its ordinary dates end at."""
    m = _DURATION.match(duration.strip().upper())
    if not m or m[1] == "-":
        return None
    weeks, days, hours, minutes, seconds = (int(g or 0) for g in m.groups()[1:])
    at = start.at + timedelta(weeks=weeks, days=days)
    exact = timedelta(hours=hours, minutes=minutes, seconds=seconds)
    if not isinstance(at, datetime):
        return _When(at + timedelta(days=exact.days), "")
    if not once:
        return _When(at + exact, start.tz)
    if exact:  # days are by the calendar, hours by the clock on the wall when the clocks change
        at = _shift(_shift(at, start.tz, "UTC") + exact, "UTC", start.tz)
    return _When(at, start.tz)


def _stamp(c: Component) -> float:
    for name in ("LAST-MODIFIED", "DTSTAMP"):
        if (p := c.get(name)) and (m := re.match(r"(\d{8}T\d{6})Z?$", p.value.strip())):
            try:
                return datetime.strptime(m[1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC).timestamp()
            except ValueError:
                continue
    return 0.0


def _events(calendar: Component) -> tuple[Component | None, list[Component]]:
    """The event itself and its single dates. An invitation to one date only has no event: that date is it then."""
    events = [c for c in calendar.children if c.name == "VEVENT" and c.get("DTSTART")]
    masters = [c for c in events if not c.get("RECURRENCE-ID")]
    singles = [c for c in events if c.get("RECURRENCE-ID")]
    if masters:
        return masters[0], singles
    return (singles[0], []) if singles else (None, [])


def _cancelled(c: Component) -> bool:
    return c.text("STATUS").strip().upper() == "CANCELLED"


def _clean(text: str) -> str:
    """The two ways to write é are the same text: else the place is rewritten and loses its point on the map."""
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def read(text: str, home: str = "UTC") -> Resource:
    """`home`: the household's zone, for times without one."""
    calendar = parse(text)
    res = Resource(calendar)
    master, singles = _events(calendar)
    if master is None:
        return res
    reader = _Reader(calendar, home)
    start = reader.prop(master, "DTSTART")
    if start is None:
        return res
    if (p := master.get(ZONE)) and start.tz == "UTC" and (z := zone_name(unescape(p.value), home)):
        start = start.to(z)  # one of ours, in UTC to say which of two times it is
    res.uid, res.mark, res.wrote = master.text("UID"), master.text(MARK), master.text(WROTE)
    res.updated = max(_stamp(c) for c in (master, *singles))
    res.cancelled = _cancelled(master)
    if one := master.get("RECURRENCE-ID"):  # one date of someone's series: not the same event as the series
        res.uid += f"/{one.value}"
    rule = master.get("RRULE")
    begin, end, second = reader.span(master, start, once=not master.get("RRULE"))
    s = Series(
        title=_clean(master.text("SUMMARY")),
        start=begin,
        end=end,
        all_day=start.all_day,
        tz=start.tz,
        location=_clean(master.text("LOCATION")),
        notes=_clean(master.text("DESCRIPTION")),
        second=second,
    )
    s.rrule = forms.rule(rule.value, s.start, s.tz) if rule and not master.get("RECURRENCE-ID") else ""
    res.series = s
    if not s.rrule:
        return res
    for d in reader.dates(master, "EXDATE", s.tz):
        s.overrides[d] = {"cancelled": True}
    for c in singles:
        d = _single_date(reader, c, s.tz)
        if d is None:
            continue
        if _cancelled(c):
            s.overrides[d] = {"cancelled": True}
            continue
        own = _single(reader, c, s, d, home)
        if own:
            s.overrides[d] = own
        else:
            s.overrides.pop(d, None)
    return res


def _single_date(reader: _Reader, c: Component, tz: str) -> str | None:
    w = reader.prop(c, "RECURRENCE-ID")
    return w.to(tz).text()[:10] if w else None


def _single(reader: _Reader, c: Component, s: Series, d: str, home: str) -> dict[str, Any]:
    """What this date has of its own."""
    own: dict[str, Any] = {}
    for f, name in (("title", "SUMMARY"), ("location", "LOCATION"), ("notes", "DESCRIPTION")):
        if (v := _clean(c.text(name))) != getattr(s, f):
            own[f] = v
    if start := reader.prop(c, "DTSTART"):
        start = start.to(forms.date_zone(s, home))
        *when, second = reader.span(c, start)
        pattern = forms.on_date(s.start, s.end, d)
        if (*when, second) not in ((*pattern, []), forms.on_the_clock(*pattern, s.tz)):
            own["start"], own["end"] = when
            if second:
                own["second"] = second
    return own


_STAMPS = ("LAST-MODIFIED", "DTSTAMP", "CREATED", "SEQUENCE", ZONE, MARK, WROTE)


_PLACE = ("RECURRENCE-ID", "DTSTART", "DTEND", "RRULE", "RDATE", "EXDATE")


def saved_again(now: str, before: str) -> bool:
    """Whether a file has all that it had before, to the letter, but was saved by an app since. An app may write out a
    date that has nothing of its own."""

    def all_of(c: Component, but: tuple[str, ...] = _STAMPS) -> Any:
        props = sorted((p.name, p.value, sorted(p.params.items())) for p in c.props if p.name not in but)
        return props, sorted(map(all_of, c.children))

    def says(raw: str) -> tuple[Any, float]:
        events = [c for c in parse(raw).children if c.name == "VEVENT"]
        master = next((c for c in events if not c.get("RECURRENCE-ID")), None)
        out = []
        for c in events:
            if master and c is not master and all_of(c, _STAMPS + _PLACE) == all_of(master, _STAMPS + _PLACE):
                when = [c.text(n) for n in ("DTSTART", "DTEND")]
                if when[0] == c.text("RECURRENCE-ID") and _long(*when) == _long(
                    master.text("DTSTART"), master.text("DTEND")
                ):
                    continue
            out.append(all_of(c))
        return sorted(out), max(map(_stamp, events), default=0.0)

    try:
        (new, at), (old, then) = says(now), says(before)
    except BadCalendar:
        return False
    return bool(new) and new == old and at > then


def _long(start: str, end: str) -> Any:
    """How long it is, by the clock."""
    try:
        return datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except ValueError:
        return start, end


def like(raw: str, uid: str, mark: str, now: float) -> str | None:
    """`raw` for a new event that is to have its alarms, colours and the like: under another name, and without what ties
    it to the old one or to other people. None: it cannot be."""
    try:
        calendar = parse(raw)
        master = _events(calendar)[0]
    except BadCalendar:
        return None
    if master is None or master.get("RECURRENCE-ID"):
        return None
    at = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")
    calendar.drop("METHOD")
    for c in calendar.children:
        if c.name == "VEVENT":
            c.drop("ORGANIZER", "ATTENDEE", "REQUEST-STATUS", "RELATED-TO", "SEQUENCE", "STATUS", MARK, WROTE)
            c.put("UID", escape(uid))
            c.put("CREATED", at)
    master.put(MARK, mark)
    return serialise(calendar)


def write(
    series: Series,
    uid: str,
    raw: str | None = None,
    home: str = "UTC",
    now: float | None = None,
    mark: str = "",
    wrote: str = "",
) -> str:
    """The resource with the series in it. What `raw` has that a Series does not know (alarms, guests, colours,
    attachments, the way a time is written) stays; what did not change is not touched."""
    series = replace(series, rrule=forms.rule(series.rrule, series.start, series.tz) if series.rrule else "")
    at = datetime.fromtimestamp(time.time() if now is None else now, UTC).strftime("%Y%m%dT%H%M%SZ")
    if raw is None:
        calendar = Component("VCALENDAR", [Prop("VERSION", "2.0"), Prop("PRODID", PRODID)])
        master = Component("VEVENT", [Prop("UID", escape(uid)), Prop("DTSTAMP", at), Prop("CREATED", at)])
        if mark:
            master.put(MARK, mark)
        calendar.children.append(master)
        old, singles, dates = Series(), [], {}
        reader = _Reader(calendar, home)
    else:
        res = read(raw, home)
        calendar = res.calendar
        found, singles = _events(calendar)
        if found is None or res.series is None:
            raise BadCalendar("no event to change")
        master, old = found, res.series
        reader = _Reader(calendar, home)
        dates = {id(c): _single_date(reader, c, old.tz) for c in singles}
    one_date = master.get("RECURRENCE-ID") is not None  # an invitation to one date of someone's series

    moved = _moment(old) != _moment(series)
    if series.rrule and not old.rrule and not one_date and (start := reader.prop(master, "DTSTART")):
        # A time that the clocks skip meant a later one. For a series it is the time of day of all its dates
        written = reader.span(master, start.to(series.tz), once=False)
        moved = moved or written != (series.start, series.end, series.second)
    if moved:
        _put_when(reader, master, series.start, series.end, series, second=series.second)
        if "start" in series.second and series.tz != "UTC":
            master.put(ZONE, escape(series.tz))
        else:
            master.drop(ZONE)
    _put_texts(master, old, series.title, series.location, series.notes)
    # A part that the old start said as well is left out of ours, and may say something else with the new one
    there = "" if raw is None else forms.rule(master.text("RRULE"), series.start, series.tz)
    if there != series.rrule and not one_date:
        if series.rrule:
            master.put("RRULE", forms.rule_for_ical(series.rrule, series.start, series.tz))
        else:
            master.drop("RRULE", "RDATE", "EXDATE")
    elif moved and series.rrule and "UNTIL=" in series.rrule:
        master.put("RRULE", forms.rule_for_ical(series.rrule, series.start, series.tz))
    master.put("LAST-MODIFIED", at)
    master.put("DTSTAMP", at)
    if wrote:
        master.put(WROTE, wrote)
    sequence = master.get("SEQUENCE")
    if raw is None or moved or old.rrule != series.rrule:
        n = int(sequence.value) + 1 if sequence and sequence.value.strip().isdigit() else int(raw is not None)
        master.put("SEQUENCE", str(n))

    live = {d: o for d, o in series.overrides.items() if series.rrule and forms.has_date(series, d)}
    cancelled = {d for d, o in live.items() if o.get("cancelled")}
    before = {d for d, o in old.overrides.items() if o.get("cancelled")}
    if cancelled != before or (moved and cancelled):
        _put_exdates(reader, master, series, sorted(cancelled))

    timed = series if series.tz else replace(series, tz=home or "UTC")  # as the times of single dates are
    kept: dict[str, Component] = {}
    for c in singles:
        d = dates[id(c)]
        own = live.get(d or "")
        # One that says nothing of its own here may still have an alarm or an answer of its own: it stays
        quiet = d is not None and d not in old.overrides and own is None and bool(series.rrule)
        if d and d not in kept and ((own and not own.get("cancelled")) or (quiet and forms.has_date(series, d))):
            kept[d] = c
        else:
            calendar.children = [x for x in calendar.children if x is not c]
    for d, own in sorted(live.items()):
        if own.get("cancelled") or d in kept:
            continue
        c = master.copy()
        c.drop("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID", ZONE, MARK, WROTE)
        kept[d] = c
        calendar.children.append(c)
    for d, c in kept.items():
        own = live.get(d) or {}
        pattern = forms.on_date(series.start, series.end, d)
        start, end, second = own.get("start"), own.get("end"), own.get("second") or []
        if not start:  # on a night that skips it, the time it is then: other programs would keep a skipped end
            start, end, second = forms.on_the_clock(*pattern, series.tz)
        has = _full(reader, c, timed.tz)
        want = (
            (start, end, second),
            own.get("title", series.title),
            own.get("location", series.location),
            own.get("notes", series.notes),
        )
        rid = reader.prop(c, "RECURRENCE-ID")
        new = rid is None
        right = f"{d}{series.start[10:]}"
        if new or rid.to(series.tz).text() != right or rid.all_day != series.all_day:
            c.props.insert(1, Prop("RECURRENCE-ID", "")) if new else None
            c.put("RECURRENCE-ID", *_when(reader, master, right, series))
        if has[0] != want[0] or (moved and not second and len(start) > 10 and has[4] != timed.tz):
            _put_when(reader, c, start, end, timed, master, second)
        if has[1:4] != want[1:]:
            _put_texts(c, Series(title=has[1], location=has[2], notes=has[3]), *want[1:])
        if new or has[:4] != want:
            c.put("LAST-MODIFIED", at)
            c.put("DTSTAMP", at)
    for c in calendar.children:
        if c.name == "VEVENT":
            _put_end(reader, c)
    _put_zones(calendar, series)
    return serialise(calendar)


def _moment(s: Series) -> tuple[Any, ...]:
    if s.rrule:
        return s.start, s.end, s.second, s.all_day, s.tz
    return *forms.on_the_clock(s.start, s.end, s.tz, s.second), s.all_day, s.tz


def _full(reader: _Reader, c: Component, tz: str) -> tuple[tuple[str, str, list[str]], str, str, str, str]:
    """When it is, its texts, and the zone it is written in."""
    start = reader.prop(c, "DTSTART")
    texts = _clean(c.text("SUMMARY")), _clean(c.text("LOCATION")), _clean(c.text("DESCRIPTION"))
    return (reader.span(c, start.to(tz)), *texts, start.tz) if start else (("", "", []), *texts, "")


def _put_texts(c: Component, old: Series, title: str, location: str, notes: str) -> None:
    if old.title != title:
        c.put("SUMMARY", escape(title))
    if old.location != location:
        # Apple's point on the map and Exchange's room belong to the old place
        c.drop("X-APPLE-STRUCTURED-LOCATION", "GEO", "X-MICROSOFT-LOCATIONS", "X-APPLE-TRAVEL-ADVISORY-BEHAVIOR")
        c.put("LOCATION", escape(location)) if location else c.drop("LOCATION")
    if old.notes != notes:
        c.drop("X-ALT-DESC", "STYLED-DESCRIPTION")
        c.put("DESCRIPTION", escape(notes)) if notes else c.drop("DESCRIPTION")


def _when(
    reader: _Reader, like: Component, text: str, series: Series, second: bool = False
) -> tuple[str, dict[str, str]]:
    """The value and parameters of a time, with the zone's name as this resource already writes it. The second of a
    time that comes twice has no other form than UTC."""
    if len(text) == 10:
        return text.replace("-", ""), {"VALUE": "DATE"}
    if second:
        at = datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(series.tz), fold=1).astimezone(UTC)
        return at.strftime("%Y%m%dT%H%M%SZ"), {}
    value = text.replace("-", "").replace(":", "") + "00"
    if series.tz == "UTC":
        return value + "Z", {}
    p = like.get("DTSTART")
    if p and "TZID" in p.params and reader.zone(p.params["TZID"]) == series.tz:
        return value, {"TZID": p.params["TZID"]}
    return value, {"TZID": series.tz}


def _put_when(
    reader: _Reader,
    c: Component,
    start: str,
    end: str,
    series: Series,
    like: Component | None = None,
    second: Collection[str] = (),
) -> None:
    value = _when(reader, like or c, start, series, "start" in second)
    last = _when(reader, like or c, end, series, "end" in second)
    if (d := c.get("DURATION")) and not c.get("DTEND"):
        d.name = "DTEND"
    c.put("DTEND", *last)
    c.put("DTSTART", *value)


def _put_end(reader: _Reader, c: Component) -> None:
    """DTEND must be later than DTSTART, and of the same kind (RFC 5545, 3.8.2.2), also where a person's program does
    not keep to it. A timed event without a length has none, as an all-day event of one day may (3.6.1). A series whose
    first time the clocks skip can only say how long it is."""
    start, end = reader.prop(c, "DTSTART"), reader.prop(c, "DTEND")
    if start is None or not c.get("DTEND"):
        return
    c.drop("DURATION")  # both are not allowed
    length = timedelta()
    if end and end.all_day == start.all_day:
        if (
            (end.at > start.at)
            if start.all_day
            else (_shift(end.at, end.tz, "UTC") > _shift(start.at, start.tz, "UTC"))
        ):
            return
        length = end.to(start.tz).at - start.at
    if c.get("RRULE") and length > timedelta():
        c.put("DTEND", f"PT{length // timedelta(minutes=1)}M")
        c.get("DTEND").name = "DURATION"
    else:
        c.drop("DTEND")


def _put_exdates(reader: _Reader, master: Component, series: Series, dates: list[str]) -> None:
    master.drop("EXDATE")
    for d in dates:
        master.props.append(Prop("EXDATE", *_when(reader, master, f"{d}{series.start[10:]}", series)))


def _put_zones(calendar: Component, series: Series) -> None:
    """Every zone named is defined; those no longer named go."""
    used: dict[str, int] = {}
    for c in calendar.children:
        if c.name == "VTIMEZONE":
            continue
        for p in c.props:
            if tzid := p.params.get("TZID"):
                year = int(p.value[:4]) if p.value[:4].isdigit() else 2000
                used[_unquote(tzid)] = min(used.get(_unquote(tzid), 9999), year)
    zones, have = [], set()
    for c in calendar.children:
        if c.name == "VTIMEZONE" and (tzid := _unquote(c.text("TZID"))) in used and tzid not in have:
            zones.append(c)
            have.add(tzid)
    for tzid in sorted(set(used) - have):
        if z := zone_name(tzid):
            c = vtimezone(z, max(1970, used[tzid] - 1))
            c.put("TZID", tzid)
            zones.append(c)
    calendar.children = [*zones, *(c for c in calendar.children if c.name != "VTIMEZONE")]
